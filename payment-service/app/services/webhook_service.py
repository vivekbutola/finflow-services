"""Provider webhook ingestion.

Two independent layers of duplicate/replay protection, both required:

1. Signature verification (`provider.verify_and_parse_webhook`) happens
   first, against the raw, unparsed request body -- a payload is never
   trusted, parsed into domain objects, or acted on before its signature is
   confirmed.
2. A unique constraint on `(provider_name, provider_event_id)` in
   `webhook_events` -- this, not an application-level check, is what makes
   a duplicate delivery of the *same* event safe to receive twice: the
   second delivery hits the constraint and is short-circuited before any
   payment state is touched a second time (see WebhookEventRepository /
   the `IntegrityError` handling below).

A webhook's claimed status is applied through the exact same
`PaymentService.confirm_add_money_success/_failure` state-machine-checked
path used by reconciliation -- there is no separate, looser code path a
webhook can use to force an invalid transition.
"""

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import (AppException, InvalidPaymentStateTransitionError, MalformedWebhookPayloadError)
from app.core.logging import get_logger
from app.core.metrics import webhook_received_total
from app.models.payment import PaymentType
from app.models.webhook_event import WebhookEvent, WebhookProcessingStatus
from app.providers.base import PaymentProvider, ProviderPaymentStatus
from app.repositories.webhook_event_repository import WebhookEventRepository
from app.services.payment_service import PaymentService

logger = get_logger(__name__)


class WebhookService:
    def __init__(self, session: AsyncSession, *, payment_service: PaymentService) -> None:
        self._session = session
        self.webhook_events = WebhookEventRepository(session)
        self.payment_service = payment_service

    async def process_webhook(
        self, *, provider: PaymentProvider, raw_body: bytes, headers: dict[str, str]
    ) -> WebhookEvent:
        # Signature verification BEFORE anything else -- raises
        # InvalidWebhookSignatureError / MalformedWebhookPayloadError if the
        # payload cannot be trusted, and nothing below this line ever runs
        # on an unverified body.
        normalized = provider.verify_and_parse_webhook(raw_body=raw_body, headers=headers)

        try:
            event = await self.webhook_events.create(
                provider_name=provider.name,
                provider_event_id=normalized.provider_event_id,
                event_type=normalized.event_type,
                payment_id=None,
                raw_payload=_safe_json(raw_body),
            )
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            if "ux_webhook_events_provider_name_event_id" not in str(exc.orig):
                raise
            # Duplicate delivery of an event we've already recorded -- ack
            # it without touching payment state a second time.
            existing = await self.webhook_events.get_by_provider_event_id(
                provider.name, normalized.provider_event_id
            )
            if existing is None or existing.raw_payload != _safe_json(raw_body):
                raise MalformedWebhookPayloadError("Event identifier mismatch")
            if existing.processing_status in (WebhookProcessingStatus.PROCESSED, WebhookProcessingStatus.IGNORED):
                webhook_received_total.labels(provider_name=provider.name, outcome="duplicate").inc()
                return existing
            event = existing

        if normalized.provider_payment_id is None or normalized.status is None:
            await self.webhook_events.mark_ignored(
                event, reason="webhook did not include a payment id/status to act on"
            )
            await self._session.commit()
            webhook_received_total.labels(provider_name=provider.name, outcome="ignored").inc()
            return event

        payment = await self.payment_service.payments.get_by_provider_payment_id(
            provider.name, normalized.provider_payment_id
        )
        if payment is None:
            await self.webhook_events.mark_failed(
                event,
                failure_reason=f"no payment found for provider_payment_id={normalized.provider_payment_id}",
            )
            await self._session.commit()
            webhook_received_total.labels(
                provider_name=provider.name, outcome="unknown_payment"
            ).inc()
            logger.warning(
                "webhook_for_unknown_payment",
                extra={
                    "provider_name": provider.name,
                    "provider_payment_id": normalized.provider_payment_id,
                },
            )
            return event

        event.payment_id = payment.id
        from app.providers.mock_provider import MockPaymentProvider
        if isinstance(provider, MockPaymentProvider):
            provider.record_settlement(normalized)

        try:
            if (
                normalized.status == ProviderPaymentStatus.SUCCEEDED
                and payment.payment_type == PaymentType.ADD_MONEY
            ):
                await self.payment_service.confirm_add_money_success(
                    payment, event_source="webhook", provider_event_id=normalized.provider_event_id
                )
            elif (
                normalized.status == ProviderPaymentStatus.FAILED
                and payment.payment_type == PaymentType.ADD_MONEY
            ):
                await self.payment_service.confirm_add_money_failure(
                    payment,
                    failure_code="provider_webhook_failed",
                    failure_message="Payment failed per provider webhook",
                    event_source="webhook",
                    provider_event_id=normalized.provider_event_id,
                )
            # PROCESSING/PENDING webhook updates and WITHDRAWAL payment types
            # are intentionally not acted on here -- withdrawals settle
            # synchronously in PaymentService.initiate_withdrawal in the
            # current (no-live-payout-provider) configuration, and a
            # PENDING/PROCESSING webhook carries no new terminal information
            # worth applying.
        except InvalidPaymentStateTransitionError:
            await self.webhook_events.mark_ignored(event, reason="Stale transition")
            await self._session.commit()
            return event
        except AppException as exc:
            await self.webhook_events.mark_failed(event, failure_reason=exc.error_type)
            await self._session.commit()
            from app.core.exceptions import WalletServiceUnavailableError
            raise WalletServiceUnavailableError("Settlement unconfirmed. Retry the same event.") from exc

        event.failure_reason = None
        await self.webhook_events.mark_processed(event)
        await self._session.commit()
        webhook_received_total.labels(provider_name=provider.name, outcome="processed").inc()
        return event


def _safe_json(raw_body: bytes) -> dict | None:
    import json

    try:
        return json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
