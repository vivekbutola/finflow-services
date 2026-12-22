"""Core orchestration for the "add money" (ADD_MONEY) and "withdraw"
(WITHDRAWAL) payment flows.

The guiding rule throughout: **a wallet is only ever credited/debited after
a payment provider has actually confirmed the money moved** -- never from a
client-side redirect, and never from a webhook body before its signature is
verified (see app/providers/mock_provider.py / webhook_service.py). Every
transition is persisted with an audit trail entry (PaymentEvent) and is
checked against the payment state machine (app/models/payment.py) before
being applied, so a client cannot force a payment backwards (e.g. FAILED ->
SUCCEEDED) through any API surface.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.transaction_client import TransactionServiceClient
from app.clients.wallet_client import WalletServiceClient
from app.core.config import settings
from app.core.exceptions import (
    AmountLimitExceededError,
    AppException,
    ProviderTimeoutError,
    ProviderUnavailableError,
    InvalidPaymentStateTransitionError,
    PaymentAccessDeniedError,
    PaymentNotCancellableError,
    PaymentNotFoundError,
    ProviderDoesNotSupportPayoutsError,
    WithdrawalBelowMinimumError,
)
from app.core.logging import get_logger
from app.core.metrics import payment_initiated_total, payment_outcome_total
from app.core.money import to_major_units, to_minor_units
from app.models.payment import Payment, PaymentStatus, PaymentType, is_transition_allowed
from app.providers.base import NormalizedPaymentResponse, PaymentProvider, ProviderPaymentStatus
from app.repositories.payment_event_repository import PaymentEventRepository
from app.repositories.payment_repository import PaymentRepository

logger = get_logger(__name__)

_EVENT_SOURCE_API = "api"
_EVENT_SOURCE_PROVIDER = "provider_response"
_EVENT_SOURCE_WEBHOOK = "webhook"
_EVENT_SOURCE_RECONCILIATION = "reconciliation"

# Only a payout-capable provider should ever reach the withdrawal flow. The
# mock provider is deliberately NOT listed here even though its
# `initiate_refund` method could technically be repurposed -- a refund is
# not a payout, and pretending otherwise would be exactly the kind of
# "assume a provider supports payouts because it supports payments" mistake
# the spec explicitly warns against. No payout-capable provider is wired up
# yet (see README "Known Limitations"); this set exists so adding one later
# is a one-line change here, not a new code path.
_PAYOUT_CAPABLE_PROVIDERS: frozenset[str] = frozenset()


@dataclass(frozen=True)
class CheckoutDetails:
    payment: Payment
    checkout_url: str | None


class PaymentService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        provider: PaymentProvider,
        wallet_client: WalletServiceClient | None = None,
        transaction_client: TransactionServiceClient | None = None,
    ) -> None:
        self._session = session
        self._provider = provider
        self.payments = PaymentRepository(session)
        self.events = PaymentEventRepository(session)
        self.wallet_client = wallet_client or WalletServiceClient()
        self.transaction_client = transaction_client or TransactionServiceClient()

    # ------------------------------------------------------------------
    # Add money
    # ------------------------------------------------------------------

    async def initiate_add_money(
        self,
        *,
        user_id: uuid.UUID,
        amount: Decimal,
        currency: str,
        description: str | None,
        payment_reference: str,
        idempotency_key: str | None,
    ) -> CheckoutDetails:
        self._assert_within_limits(amount)

        # Verifies the wallet belongs to the authenticated user through
        # wallet-service's own API -- the endpoint physically cannot return
        # anyone else's wallet (see WalletServiceClient.get_wallet).
        wallet = await self.wallet_client.get_wallet(user_id)

        payment = await self.payments.create(
            user_id=user_id,
            wallet_id=wallet.wallet_id,
            payment_reference=payment_reference,
            provider_name=self._provider.name,
            payment_type=PaymentType.ADD_MONEY,
            amount_minor=to_minor_units(amount),
            currency=currency,
            idempotency_key=idempotency_key,
            description=description,
        )
        await self.events.log(
            payment_id=payment.id,
            event_type="PAYMENT_CREATED",
            event_source=_EVENT_SOURCE_API,
            new_status=PaymentStatus.CREATED.value,
        )
        await self._session.commit()
        payment_initiated_total.labels(payment_type=PaymentType.ADD_MONEY.value).inc()

        await self._transition(
            payment,
            target=PaymentStatus.PENDING,
            event_type="PAYMENT_PENDING",
            source=_EVENT_SOURCE_API,
        )

        try:
            provider_response = await self._provider.initiate_payment(
                payment_reference=payment.payment_reference,
                amount=amount,
                currency=currency,
                description=description,
            )
        except (ProviderTimeoutError, ProviderUnavailableError):
            await self.events.log(payment_id=payment.id, event_type="PROVIDER_OUTCOME_UNKNOWN",
                                  event_source=_EVENT_SOURCE_PROVIDER)
            await self._session.commit()
            return CheckoutDetails(payment=payment, checkout_url=None)
        except AppException as exc:
            await self._fail(payment, failure_code=exc.error_type, failure_message=str(exc.detail))
            return CheckoutDetails(payment=payment, checkout_url=None)

        return await self._apply_provider_response(payment, provider_response)

    async def _apply_provider_response(
        self, payment: Payment, response: NormalizedPaymentResponse
    ) -> CheckoutDetails:
        await self.payments.set_provider_payment_id(payment, response.provider_payment_id)
        await self.events.log(
            payment_id=payment.id,
            event_type="PROVIDER_PAYMENT_INITIATED",
            event_source=_EVENT_SOURCE_PROVIDER,
            provider_event_id=response.provider_payment_id,
            event_payload={"status": response.status.value, **response.raw_metadata},
        )
        await self._session.commit()

        if response.status == ProviderPaymentStatus.FAILED:
            await self._fail(
                payment,
                failure_code=response.failure_code or "provider_declined",
                failure_message=response.failure_message or "Payment was declined by the provider",
            )
        elif response.status == ProviderPaymentStatus.PROCESSING:
            await self._transition(
                payment,
                target=PaymentStatus.PROCESSING,
                event_type="PAYMENT_PROCESSING",
                source=_EVENT_SOURCE_PROVIDER,
            )
        # PENDING: no further local transition -- the payment stays PENDING
        # until a webhook or reconciliation sweep reports a definitive
        # outcome. SUCCEEDED is never applied directly from the synchronous
        # initiation response, only from a verified webhook/reconciliation
        # check -- see module docstring.

        return CheckoutDetails(payment=payment, checkout_url=response.checkout_url)

    async def confirm_add_money_success(
        self, payment: Payment, *, event_source: str, provider_event_id: str | None = None
    ) -> Payment:
        """Called only from a verified source: webhook_service (after
        signature verification) or the reconciliation worker (after an
        active `get_payment_status` call to the provider). Never called
        directly from an unauthenticated or unverified input."""
        payment = await self.payments.get_for_update_by_id(payment.id)
        if payment.payment_type is not PaymentType.ADD_MONEY:
            raise InvalidPaymentStateTransitionError(
                "confirm_add_money_success called for a non-ADD_MONEY payment"
            )

        if payment.status == PaymentStatus.SUCCEEDED:
            # Idempotent no-op -- a duplicate webhook or an overlapping
            # reconciliation pass must never credit the wallet twice.
            return payment

        # SUCCEEDED is reachable either directly (already PROCESSING) or via
        # one intermediate PENDING -> PROCESSING hop. Anything else (CREATED,
        # or an already-terminal status) is not a valid path to SUCCEEDED and
        # must never be forced there by an inbound webhook/reconciliation
        # check -- including a stale/out-of-order webhook arriving after the
        # payment already failed.
        can_reach_succeeded = payment.status == PaymentStatus.PROCESSING or (
            payment.status == PaymentStatus.PENDING
            and is_transition_allowed(PaymentStatus.PROCESSING, PaymentStatus.SUCCEEDED)
        )
        if not can_reach_succeeded:
            logger.warning(
                "ignored_invalid_success_confirmation",
                extra={"payment_id": str(payment.id), "current_status": payment.status.value},
            )
            raise InvalidPaymentStateTransitionError(
                f"Cannot mark payment SUCCEEDED from status '{payment.status.value}'"
            )

        if payment.status == PaymentStatus.PENDING:
            await self._transition(
                payment,
                target=PaymentStatus.PROCESSING,
                event_type="PAYMENT_PROCESSING",
                source=event_source,
                provider_event_id=provider_event_id,
            )

        # PROCESSING is a durable reservation. Reacquire after transition commit.
        payment = await self.payments.get_for_update_by_id(payment.id)
        if payment.status != PaymentStatus.PROCESSING:
            return payment

        # Credit the wallet BEFORE marking SUCCEEDED, and treat the wallet
        # credit as the durable, idempotent source of truth: wallet-service
        # itself de-duplicates on (wallet_id, reference_id)
        # (WalletServiceClient docstring), so this call is safe to repeat if
        # the process crashes between the credit and the local status
        # update below -- reconciliation/a retry will call this again and
        # wallet-service will simply replay its own prior result rather than
        # crediting twice.
        await self.wallet_client.credit(
            payment.user_id, wallet_id=payment.wallet_id,
            amount=to_major_units(payment.amount_minor),
            reference_id=payment.payment_reference,
        )
        await self.events.log(
            payment_id=payment.id,
            event_type="WALLET_CREDITED",
            event_source=event_source,
            provider_event_id=provider_event_id,
        )
        await self._transition(
            payment,
            target=PaymentStatus.SUCCEEDED,
            event_type="PAYMENT_SUCCEEDED",
            source=event_source,
            provider_event_id=provider_event_id,
            completed=True,
        )
        payment_outcome_total.labels(
            payment_type=payment.payment_type.value, outcome="succeeded"
        ).inc()

        # Best-effort mirror into transaction-service; never allowed to
        # block or fail the payment (see TransactionServiceClient).
        await self.transaction_client.record_external_transaction(
            user_id=payment.user_id,
            wallet_id=payment.wallet_id,
            direction="CREDIT",
            amount=to_major_units(payment.amount_minor),
            currency=payment.currency,
            reference_id=payment.payment_reference,
            source_reference=str(payment.id),
        )
        return payment

    async def confirm_add_money_failure(
        self,
        payment: Payment,
        *,
        failure_code: str,
        failure_message: str,
        event_source: str,
        provider_event_id: str | None = None,
    ) -> Payment:
        payment = await self.payments.get_for_update_by_id(payment.id)
        # A late decline cannot disprove an earlier credit.
        if payment.status != PaymentStatus.PENDING:
            return payment
        await self._fail(
            payment,
            failure_code=failure_code,
            failure_message=failure_message,
            source=event_source,
            provider_event_id=provider_event_id,
        )
        return payment

    # ------------------------------------------------------------------
    # Withdrawal
    # ------------------------------------------------------------------

    async def initiate_withdrawal(
        self,
        *,
        user_id: uuid.UUID,
        amount: Decimal,
        currency: str,
        description: str | None,
        payment_reference: str,
        idempotency_key: str | None,
    ) -> Payment:
        if self._provider.name not in _PAYOUT_CAPABLE_PROVIDERS:
            raise ProviderDoesNotSupportPayoutsError(
                f"Configured provider '{self._provider.name}' does not support payouts. "
                "See README 'Known Limitations' -- no payout-capable provider is wired up yet."
            )

        if amount < to_major_units(settings.MIN_WITHDRAWAL_AMOUNT_MINOR):
            raise WithdrawalBelowMinimumError()
        self._assert_within_limits(amount)

        wallet = await self.wallet_client.get_wallet(user_id)

        payment = await self.payments.create(
            user_id=user_id,
            wallet_id=wallet.wallet_id,
            payment_reference=payment_reference,
            provider_name=self._provider.name,
            payment_type=PaymentType.WITHDRAWAL,
            amount_minor=to_minor_units(amount),
            currency=currency,
            idempotency_key=idempotency_key,
            description=description,
        )
        await self.events.log(
            payment_id=payment.id,
            event_type="PAYMENT_CREATED",
            event_source=_EVENT_SOURCE_API,
            new_status=PaymentStatus.CREATED.value,
        )
        await self._session.commit()
        payment_initiated_total.labels(payment_type=PaymentType.WITHDRAWAL.value).inc()

        # Reserve the funds by debiting the wallet up front -- this is the
        # "safe debit/reservation operation" the spec requires before a
        # payout provider is ever called. wallet-service's /debit endpoint
        # rejects insufficient balance (see WalletServiceClient error map),
        # so this naturally enforces "validate wallet balance" too.
        await self._transition(
            payment,
            target=PaymentStatus.PENDING,
            event_type="PAYMENT_PENDING",
            source=_EVENT_SOURCE_API,
        )
        try:
            await self.wallet_client.debit(
                user_id, wallet_id=payment.wallet_id, amount=amount, reference_id=payment.payment_reference
            )
        except AppException as exc:
            await self._fail(payment, failure_code=exc.error_type, failure_message=str(exc.detail))
            return payment

        await self.events.log(
            payment_id=payment.id, event_type="WALLET_DEBITED", event_source=_EVENT_SOURCE_API
        )
        await self._session.commit()

        # No payout-capable provider is registered today (see guard above),
        # so this code path for actually calling the provider and handling
        # its failure (compensating with a wallet credit refund) exists and
        # is exercised by tests via a test-only payout-capable provider
        # double, but is unreachable in the shipped configuration.
        try:
            provider_response = await self._provider.initiate_payment(
                payment_reference=payment.payment_reference,
                amount=amount,
                currency=currency,
                description=description,
            )
        except AppException as exc:
            await self._compensate_failed_withdrawal(payment, original_error=str(exc.detail))
            return payment

        if provider_response.status == ProviderPaymentStatus.FAILED:
            await self._compensate_failed_withdrawal(
                payment,
                original_error=provider_response.failure_message or "provider declined payout",
            )
            return payment

        await self.payments.set_provider_payment_id(payment, provider_response.provider_payment_id)
        await self._transition(
            payment,
            target=PaymentStatus.PROCESSING,
            event_type="PAYMENT_PROCESSING",
            source=_EVENT_SOURCE_PROVIDER,
        )

        if provider_response.status == ProviderPaymentStatus.SUCCEEDED:
            await self._transition(
                payment,
                target=PaymentStatus.SUCCEEDED,
                event_type="PAYMENT_SUCCEEDED",
                source=_EVENT_SOURCE_PROVIDER,
                completed=True,
            )
            payment_outcome_total.labels(
                payment_type=PaymentType.WITHDRAWAL.value, outcome="succeeded"
            ).inc()
            await self.transaction_client.record_external_transaction(
                user_id=payment.user_id,
                wallet_id=payment.wallet_id,
                direction="DEBIT",
                amount=amount,
                currency=currency,
                reference_id=payment.payment_reference,
                source_reference=str(payment.id),
            )

        return payment

    async def _compensate_failed_withdrawal(self, payment: Payment, *, original_error: str) -> None:
        """The wallet was already debited (funds reserved) but the payout
        itself failed -- refund the wallet so money isn't stranded, then
        mark the withdrawal FAILED either way."""
        await self.events.log(
            payment_id=payment.id,
            event_type="PAYOUT_FAILED",
            event_source=_EVENT_SOURCE_PROVIDER,
            event_payload={"error": original_error},
        )
        await self._session.commit()

        try:
            await self.wallet_client.credit(
                payment.user_id, wallet_id=payment.wallet_id,
                amount=to_major_units(payment.amount_minor),
                reference_id=f"{payment.payment_reference}-COMPENSATION",
            )
            await self.events.log(
                payment_id=payment.id, event_type="WALLET_DEBIT_COMPENSATED", event_source="system"
            )
            await self._fail(
                payment,
                failure_code="payout_failed_and_compensated",
                failure_message=f"Payout failed and the reserved funds were returned: {original_error}",
                commit=False,
            )
        except AppException as comp_exc:
            await self.events.log(
                payment_id=payment.id,
                event_type="COMPENSATION_FAILED",
                event_source="system",
                event_payload={"error": str(comp_exc.detail)},
            )
            logger.error(
                "withdrawal_compensation_failed_requires_manual_reconciliation",
                extra={
                    "payment_id": str(payment.id),
                    "payment_reference": payment.payment_reference,
                    "original_error": original_error,
                    "compensation_error": str(comp_exc.detail),
                },
            )
            await self._fail(
                payment,
                failure_code="payout_failed_compensation_failed",
                failure_message=(
                    f"Payout failed and compensation also failed -- requires manual reconciliation: "
                    f"{original_error} / {comp_exc.detail}"
                ),
                commit=False,
            )
        await self._session.commit()

    # ------------------------------------------------------------------
    # Cancel
    # ------------------------------------------------------------------

    async def cancel_payment(
        self, *, payment_id: uuid.UUID, user_id: uuid.UUID, reason: str | None
    ) -> Payment:
        payment = await self.payments.get_for_update_by_id(payment_id)
        if payment is None:
            raise PaymentNotFoundError()
        if payment.user_id != user_id:
            raise PaymentAccessDeniedError()
        if payment.status != PaymentStatus.PENDING or not payment.provider_payment_id:
            raise PaymentNotCancellableError()

        await self._transition(
            payment,
            target=PaymentStatus.CANCELLED,
            event_type="PAYMENT_CANCELLED",
            source=_EVENT_SOURCE_API,
            event_payload={"reason": reason} if reason else None,
        )
        payment_outcome_total.labels(
            payment_type=payment.payment_type.value, outcome="cancelled"
        ).inc()
        return payment

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    async def get_payment(self, *, payment_id: uuid.UUID, user_id: uuid.UUID) -> Payment:
        payment = await self.payments.get_by_id(payment_id)
        if payment is None:
            raise PaymentNotFoundError()
        if payment.user_id != user_id:
            raise PaymentAccessDeniedError()
        return payment

    async def list_payments(
        self,
        *,
        user_id: uuid.UUID,
        status: PaymentStatus | None,
        payment_type: PaymentType | None,
        page: int,
        page_size: int,
    ) -> tuple[list[Payment], int]:
        return await self.payments.list_paginated(
            user_id=user_id,
            status=status,
            payment_type=payment_type,
            page=page,
            page_size=page_size,
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _assert_within_limits(self, amount: Decimal) -> None:
        if to_minor_units(amount) > settings.MAX_PAYMENT_AMOUNT_MINOR:
            raise AmountLimitExceededError(
                f"amount exceeds the maximum of {to_major_units(settings.MAX_PAYMENT_AMOUNT_MINOR)} per payment"
            )

    async def _transition(
        self,
        payment: Payment,
        *,
        target: PaymentStatus,
        event_type: str,
        source: str,
        provider_event_id: str | None = None,
        event_payload: dict | None = None,
        completed: bool = False,
    ) -> Payment:
        if not is_transition_allowed(payment.status, target):
            raise InvalidPaymentStateTransitionError(
                f"Cannot transition payment from '{payment.status.value}' to '{target.value}'"
            )
        previous = payment.status
        await self.payments.update_status(payment, status=target, completed_at_now=completed)
        await self.events.log(
            payment_id=payment.id,
            event_type=event_type,
            event_source=source,
            previous_status=previous.value,
            new_status=target.value,
            provider_event_id=provider_event_id,
            event_payload=event_payload,
        )
        await self._session.commit()
        logger.info(
            "payment_transitioned",
            extra={"payment_id": str(payment.id), "from": previous.value, "to": target.value},
        )
        return payment

    async def _fail(
        self,
        payment: Payment,
        *,
        failure_code: str,
        failure_message: str,
        source: str = _EVENT_SOURCE_PROVIDER,
        provider_event_id: str | None = None,
        commit: bool = True,
    ) -> Payment:
        if not is_transition_allowed(payment.status, PaymentStatus.FAILED):
            logger.warning(
                "ignored_fail_from_non_failable_status",
                extra={"payment_id": str(payment.id), "current_status": payment.status.value},
            )
            return payment
        previous = payment.status
        await self.payments.update_status(
            payment,
            status=PaymentStatus.FAILED,
            failure_code=failure_code,
            failure_message=failure_message,
        )
        await self.events.log(
            payment_id=payment.id,
            event_type="PAYMENT_FAILED",
            event_source=source,
            previous_status=previous.value,
            new_status=PaymentStatus.FAILED.value,
            provider_event_id=provider_event_id,
            event_payload={"failure_code": failure_code, "failure_message": failure_message},
        )
        if commit:
            await self._session.commit()
        payment_outcome_total.labels(
            payment_type=payment.payment_type.value, outcome="failed"
        ).inc()
        logger.warning(
            "payment_failed",
            extra={"payment_id": str(payment.id), "failure_code": failure_code},
        )
        return payment
