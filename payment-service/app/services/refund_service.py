"""Full and partial refund orchestration.

The one invariant this module exists to guarantee: the sum of all
SUCCEEDED-or-in-flight refunds against a payment can never exceed that
payment's original amount. This is enforced with a row lock on the parent
`Payment` (not just an application-level pre-check), so two concurrent
refund requests against the same payment serialize at the database level
instead of both reading "amount remaining: 100" and both succeeding.
"""

import secrets
import uuid
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.wallet_client import WalletServiceClient
from app.core.exceptions import (
    AppException,
    PaymentAccessDeniedError,
    PaymentNotFoundError,
    PaymentNotRefundableError,
    RefundAmountExceedsPaymentError,
    RefundNotFoundError,
)
from app.core.logging import get_logger
from app.core.settlement import execute_refund, ReviewRequired
from app.core.metrics import refund_outcome_total
from app.core.money import to_major_units, to_minor_units
from app.models.payment import Payment, PaymentStatus, is_transition_allowed
from app.models.refund import Refund, RefundStatus
from app.providers.base import NormalizedRefundResponse, PaymentProvider, ProviderRefundStatus
from app.repositories.payment_event_repository import PaymentEventRepository
from app.repositories.payment_repository import PaymentRepository
from app.repositories.refund_repository import RefundRepository

logger = get_logger(__name__)


def _generate_refund_reference(payment_reference: str) -> str:
    return f"{payment_reference}-RF-{secrets.token_hex(4).upper()}"


class RefundService:
    def __init__(self, session: AsyncSession, *, provider: PaymentProvider, wallet: WalletServiceClient) -> None:
        self.wallet = wallet
        self._session = session
        self._provider = provider
        self.payments = PaymentRepository(session)
        self.refunds = RefundRepository(session)
        self.events = PaymentEventRepository(session)

    async def initiate_refund(
        self,
        *,
        payment_id: uuid.UUID,
        user_id: uuid.UUID,
        amount: Decimal | None,
        reason: str | None,
        idempotency_key: str | None,
    ) -> Refund:
        # Row lock on the parent payment for the whole operation -- this is
        # what actually makes the "never exceed the original amount"
        # invariant safe under concurrency, not merely the pre-check below.
        payment = await self.payments.get_for_update_by_id(payment_id)
        if payment is None:
            raise PaymentNotFoundError()
        if payment.user_id != user_id:
            raise PaymentAccessDeniedError()
        if not payment.is_refundable() or payment.payment_type.value != "ADD_MONEY" or not payment.provider_payment_id:
            raise PaymentNotRefundableError()

        already_committed_minor = await self.refunds.sum_succeeded_and_pending_amount_minor(
            payment.id
        )
        remaining_minor = payment.amount_minor - already_committed_minor

        if amount is None:
            requested_minor = remaining_minor
            if requested_minor <= 0:
                raise RefundAmountExceedsPaymentError(
                    "This payment has already been fully refunded"
                )
        else:
            requested_minor = to_minor_units(amount)
            if requested_minor > remaining_minor:
                raise RefundAmountExceedsPaymentError(
                    f"Requested refund of {amount} exceeds the remaining refundable amount of "
                    f"{to_major_units(remaining_minor)}"
                )

        refund = await self.refunds.create(
            payment_id=payment.id,
            refund_reference=_generate_refund_reference(payment.payment_reference),
            amount_minor=requested_minor,
            currency=payment.currency,
            reason=reason,
            idempotency_key=idempotency_key,
        )
        await self.events.log(
            payment_id=payment.id,
            event_type="REFUND_INITIATED",
            event_source="api",
            event_payload={
                "refund_id": str(refund.id),
                "amount_minor": requested_minor,
                "reason": reason,
            },
        )

        # PARTIALLY_REFUNDED is only applied once the refund actually
        # succeeds with the provider (see _settle below); at initiation time
        # the payment moves to REFUND_PENDING (or straight to REFUNDED only
        # once settled -- see the correction inside _settle), never assumed
        # successful up front.
        if is_transition_allowed(payment.status, PaymentStatus.REFUND_PENDING):
            await self.payments.update_status(payment, status=PaymentStatus.REFUND_PENDING)
        await self._session.commit()

        try:
            provider_response = await execute_refund(
                self.wallet, self._provider, payment, refund.refund_reference,
                to_major_units(requested_minor), reason,
            )
        except ReviewRequired as exc:
            return await self._pending(payment, refund, str(exc))
        except AppException as exc:
            return await self._settle_failed(payment, refund, failure_reason=exc.error_type)
        return await self._settle(payment, refund, provider_response)

    async def _pending(self, payment, refund, action):
        await self.events.log(payment_id=payment.id, event_type=action, event_source="refund",
                              event_payload={"refund_id": str(refund.id)})
        await self._session.commit()
        return refund

    async def _settle(
        self,
        payment: Payment,
        refund: Refund,
        response: NormalizedRefundResponse,
    ) -> Refund:
        if response.status == ProviderRefundStatus.FAILED:
            return await self._settle_failed(
                payment,
                refund,
                failure_reason=response.failure_reason or "provider declined refund",
            )

        await self.refunds.update_status(
            refund,
            status=RefundStatus.SUCCEEDED,
            provider_refund_id=response.provider_refund_id,
            completed_at_now=True,
        )
        await self.events.log(
            payment_id=payment.id,
            event_type="REFUND_SUCCEEDED",
            event_source="provider_response",
            event_payload={
                "refund_id": str(refund.id),
                "provider_refund_id": response.provider_refund_id,
            },
        )

        total_refunded_minor = await self.refunds.sum_succeeded_and_pending_amount_minor(payment.id)
        final_status = (
            PaymentStatus.REFUNDED
            if total_refunded_minor >= payment.amount_minor
            else PaymentStatus.PARTIALLY_REFUNDED
        )
        if is_transition_allowed(payment.status, final_status):
            await self.payments.update_status(payment, status=final_status)
        await self._session.commit()

        refund_outcome_total.labels(outcome="succeeded").inc()
        logger.info(
            "refund_succeeded",
            extra={"refund_id": str(refund.id), "payment_id": str(payment.id)},
        )
        return refund

    async def _settle_failed(
        self, payment: Payment, refund: Refund, *, failure_reason: str
    ) -> Refund:
        await self.refunds.update_status(
            refund, status=RefundStatus.FAILED, failure_reason=failure_reason
        )
        await self.events.log(
            payment_id=payment.id,
            event_type="REFUND_FAILED",
            event_source="provider_response",
            event_payload={"refund_id": str(refund.id), "error": failure_reason},
        )

        # Roll the payment's status back to what it should be given what has
        # actually succeeded so far (possibly nothing) -- never leave it
        # stuck in REFUND_PENDING with no in-flight refund behind it.
        total_succeeded_minor = await self.refunds.sum_succeeded_and_pending_amount_minor(
            payment.id
        )
        if total_succeeded_minor <= 0:
            rollback_status = PaymentStatus.SUCCEEDED
        elif total_succeeded_minor >= payment.amount_minor:
            rollback_status = PaymentStatus.REFUNDED
        else:
            rollback_status = PaymentStatus.PARTIALLY_REFUNDED
        if is_transition_allowed(payment.status, rollback_status):
            await self.payments.update_status(payment, status=rollback_status)
        await self._session.commit()

        refund_outcome_total.labels(outcome="failed").inc()
        logger.warning(
            "refund_failed",
            extra={
                "refund_id": str(refund.id),
                "payment_id": str(payment.id),
                "reason": failure_reason,
            },
        )
        return refund

    async def get_refund(self, *, refund_id: uuid.UUID, user_id: uuid.UUID) -> Refund:
        refund = await self.refunds.get_by_id(refund_id)
        if refund is None:
            raise RefundNotFoundError()
        payment = await self.payments.get_by_id(refund.payment_id)
        if payment is None or payment.user_id != user_id:
            raise RefundNotFoundError()
        return refund

    async def list_refunds_for_payment(
        self, *, payment_id: uuid.UUID, user_id: uuid.UUID
    ) -> list[Refund]:
        payment = await self.payments.get_by_id(payment_id)
        if payment is None:
            raise PaymentNotFoundError()
        if payment.user_id != user_id:
            raise PaymentAccessDeniedError()
        return await self.refunds.list_for_payment(payment_id)
