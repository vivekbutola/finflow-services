import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment import Payment, PaymentStatus, PaymentType


class PaymentRepository:
    """Persistence layer for `payments`. No business logic or state-machine
    enforcement lives here -- that is PaymentService's job."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, payment_id: uuid.UUID) -> Payment | None:
        result = await self._session.execute(select(Payment).where(Payment.id == payment_id))
        return result.scalar_one_or_none()

    async def get_for_update_by_id(self, payment_id: uuid.UUID) -> Payment | None:
        """Pessimistic row lock, taken before any state transition so two
        concurrent requests against the same payment (e.g. a webhook and a
        reconciliation sweep arriving at the same moment) serialize at the
        database level instead of racing in application code."""
        result = await self._session.execute(
            select(Payment).where(Payment.id == payment_id).with_for_update().execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def get_by_payment_reference(self, payment_reference: str) -> Payment | None:
        result = await self._session.execute(
            select(Payment).where(Payment.payment_reference == payment_reference)
        )
        return result.scalar_one_or_none()

    async def get_by_provider_payment_id(
        self, provider_name: str, provider_payment_id: str
    ) -> Payment | None:
        result = await self._session.execute(
            select(Payment).where(
                Payment.provider_name == provider_name,
                Payment.provider_payment_id == provider_payment_id,
            )
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        user_id: uuid.UUID,
        wallet_id: str,
        payment_reference: str,
        provider_name: str,
        payment_type: PaymentType,
        amount_minor: int,
        currency: str,
        idempotency_key: str | None,
        description: str | None,
    ) -> Payment:
        payment = Payment(
            user_id=user_id,
            wallet_id=wallet_id,
            payment_reference=payment_reference,
            provider_name=provider_name,
            payment_type=payment_type,
            amount_minor=amount_minor,
            currency=currency,
            status=PaymentStatus.CREATED,
            idempotency_key=idempotency_key,
            description=description,
        )
        self._session.add(payment)
        await self._session.flush()
        return payment

    async def update_status(
        self,
        payment: Payment,
        *,
        status: PaymentStatus,
        failure_code: str | None = None,
        failure_message: str | None = None,
        completed_at_now: bool = False,
    ) -> Payment:
        # `updated_at` is set explicitly in Python rather than relying on a
        # DB-side `onupdate` expression. Under AsyncSession, a column whose
        # new value is known only to the server is marked expired after
        # flush; a later synchronous attribute access (e.g. Pydantic
        # serializing the response) then triggers an implicit lazy-load
        # refresh outside of a greenlet context, raising `MissingGreenlet`.
        # This is a real bug class that was caught and fixed the hard way in
        # transaction-service -- avoided here by never giving the ORM a
        # reason to need that refresh in the first place.
        payment.status = status
        payment.updated_at = datetime.now(UTC)
        if failure_code is not None:
            payment.failure_code = failure_code
        if failure_message is not None:
            payment.failure_message = failure_message
        if completed_at_now:
            payment.completed_at = datetime.now(UTC)
        await self._session.flush()
        return payment

    async def set_provider_payment_id(self, payment: Payment, provider_payment_id: str) -> Payment:
        payment.provider_payment_id = provider_payment_id
        payment.updated_at = datetime.now(UTC)
        await self._session.flush()
        return payment

    async def list_paginated(
        self,
        *,
        user_id: uuid.UUID,
        status: PaymentStatus | None = None,
        payment_type: PaymentType | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Payment], int]:
        filters = [Payment.user_id == user_id]
        if status is not None:
            filters.append(Payment.status == status)
        if payment_type is not None:
            filters.append(Payment.payment_type == payment_type)

        count_stmt = select(func.count()).select_from(Payment)
        for f in filters:
            count_stmt = count_stmt.where(f)
        total = (await self._session.execute(count_stmt)).scalar_one()

        list_stmt = select(Payment)
        for f in filters:
            list_stmt = list_stmt.where(f)
        list_stmt = (
            list_stmt.order_by(Payment.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        result = await self._session.execute(list_stmt)
        return list(result.scalars().all()), total

    async def list_stale_processing(self, *, older_than: datetime) -> list[Payment]:
        """Payments stuck in PENDING/PROCESSING past the staleness
        threshold -- candidates for the reconciliation sweep."""
        result = await self._session.execute(
            select(Payment)
            .where(
                Payment.status.in_([PaymentStatus.PENDING, PaymentStatus.PROCESSING]),
                Payment.updated_at < older_than,
            )
            .order_by(Payment.updated_at.asc())
        )
        return list(result.scalars().all())
