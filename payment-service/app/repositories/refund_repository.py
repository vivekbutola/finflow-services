import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.refund import Refund, RefundStatus


class RefundRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, refund_id: uuid.UUID) -> Refund | None:
        result = await self._session.execute(select(Refund).where(Refund.id == refund_id))
        return result.scalar_one_or_none()

    async def get_by_refund_reference(self, refund_reference: str) -> Refund | None:
        result = await self._session.execute(
            select(Refund).where(Refund.refund_reference == refund_reference)
        )
        return result.scalar_one_or_none()

    async def list_for_payment(self, payment_id: uuid.UUID) -> list[Refund]:
        result = await self._session.execute(
            select(Refund).where(Refund.payment_id == payment_id).order_by(Refund.created_at.asc())
        )
        return list(result.scalars().all())

    async def sum_succeeded_and_pending_amount_minor(self, payment_id: uuid.UUID) -> int:
        """Total already refunded or in-flight for this payment -- PENDING
        and PROCESSING refunds count too, so a second refund request cannot
        race past the original amount while the first is still being
        confirmed with the provider."""
        result = await self._session.execute(
            select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(
                Refund.payment_id == payment_id,
                Refund.status.in_(
                    [RefundStatus.PENDING, RefundStatus.PROCESSING, RefundStatus.SUCCEEDED]
                ),
            )
        )
        return int(result.scalar_one())

    async def create(
        self,
        *,
        payment_id: uuid.UUID,
        refund_reference: str,
        amount_minor: int,
        currency: str,
        reason: str | None,
        idempotency_key: str | None,
    ) -> Refund:
        refund = Refund(
            payment_id=payment_id,
            refund_reference=refund_reference,
            amount_minor=amount_minor,
            currency=currency,
            status=RefundStatus.PENDING,
            reason=reason,
            idempotency_key=idempotency_key,
        )
        self._session.add(refund)
        await self._session.flush()
        return refund

    async def update_status(
        self,
        refund: Refund,
        *,
        status: RefundStatus,
        provider_refund_id: str | None = None,
        failure_reason: str | None = None,
        completed_at_now: bool = False,
    ) -> Refund:
        refund.status = status
        refund.updated_at = datetime.now(UTC)
        if provider_refund_id is not None:
            refund.provider_refund_id = provider_refund_id
        if failure_reason is not None:
            refund.failure_reason = failure_reason
        if completed_at_now:
            refund.completed_at = datetime.now(UTC)
        await self._session.flush()
        return refund
