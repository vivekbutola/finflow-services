import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.webhook_event import WebhookEvent, WebhookProcessingStatus


class WebhookEventRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_provider_event_id(
        self, provider_name: str, provider_event_id: str
    ) -> WebhookEvent | None:
        result = await self._session.execute(
            select(WebhookEvent).where(
                WebhookEvent.provider_name == provider_name,
                WebhookEvent.provider_event_id == provider_event_id,
            )
        )
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        provider_name: str,
        provider_event_id: str,
        event_type: str,
        payment_id: uuid.UUID | None,
        raw_payload: dict | None,
    ) -> WebhookEvent:
        event = WebhookEvent(
            provider_name=provider_name,
            provider_event_id=provider_event_id,
            event_type=event_type,
            payment_id=payment_id,
            raw_payload=raw_payload,
            processing_status=WebhookProcessingStatus.RECEIVED,
        )
        self._session.add(event)
        await self._session.flush()
        return event

    async def mark_processed(self, event: WebhookEvent) -> WebhookEvent:
        event.processing_status = WebhookProcessingStatus.PROCESSED
        event.processed_at = datetime.now(UTC)
        await self._session.flush()
        return event

    async def mark_failed(self, event: WebhookEvent, *, failure_reason: str) -> WebhookEvent:
        event.processing_status = WebhookProcessingStatus.FAILED
        event.processed_at = datetime.now(UTC)
        event.failure_reason = failure_reason
        await self._session.flush()
        return event

    async def mark_ignored(self, event: WebhookEvent, *, reason: str) -> WebhookEvent:
        event.processing_status = WebhookProcessingStatus.IGNORED
        event.processed_at = datetime.now(UTC)
        event.failure_reason = reason
        await self._session.flush()
        return event
