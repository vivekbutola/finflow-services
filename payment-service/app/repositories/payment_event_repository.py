import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment_event import PaymentEvent


class PaymentEventRepository:
    """Append-only persistence layer for `payment_events`. No update or
    delete method is exposed, matching the immutable-audit-trail convention
    established by transaction-service's TransactionAuditRepository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def log(
        self,
        *,
        payment_id: uuid.UUID,
        event_type: str,
        event_source: str,
        previous_status: str | None = None,
        new_status: str | None = None,
        provider_event_id: str | None = None,
        event_payload: dict | None = None,
    ) -> PaymentEvent:
        entry = PaymentEvent(
            payment_id=payment_id,
            event_type=event_type,
            event_source=event_source,
            previous_status=previous_status,
            new_status=new_status,
            provider_event_id=provider_event_id,
            event_payload=event_payload,
        )
        self._session.add(entry)
        await self._session.flush()
        return entry

    async def list_for_payment(self, payment_id: uuid.UUID) -> list[PaymentEvent]:
        result = await self._session.execute(
            select(PaymentEvent)
            .where(PaymentEvent.payment_id == payment_id)
            .order_by(PaymentEvent.created_at.asc())
        )
        return list(result.scalars().all())
