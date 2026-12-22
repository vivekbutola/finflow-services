"""Mock payment provider: a complete, self-contained implementation of
`PaymentProvider` used for local development and the entire automated test
suite. It requires no real credentials and never talks to the network.

Deterministic test hooks (by design, not an accident of a lazy
implementation): callers that need to exercise specific outcomes select
them via the *amount's last two minor-unit digits*, documented here so
tests and local manual testing can rely on them:

    ...00-...97  -> normal: PENDING at initiation, settles on an explicit
                    `confirm`/webhook call (see below)
    ...98        -> the provider times out on `initiate_payment`
                    (raises ProviderTimeoutError)
    ...99        -> the provider immediately declines the payment
                    (status FAILED, failure_code="MOCK_DECLINED")

A payment never "simulates a real successful payment" silently: every
provider_payment_id this issues is prefixed "MOCK-" and every normalized
response's `raw_metadata` carries `{"mock": True}`, so nothing downstream
can mistake a mock confirmation for a real one.
"""

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from decimal import Decimal

from app.core.config import settings
from app.core.exceptions import (
    InvalidWebhookSignatureError,
    MalformedWebhookPayloadError,
    ProviderTimeoutError,
)
from app.providers.base import (
    NormalizedPaymentResponse,
    NormalizedRefundResponse,
    NormalizedWebhookEvent,
    PaymentProvider,
    ProviderPaymentStatus,
    ProviderRefundStatus,
)

_TIMEOUT_SENTINEL_SUFFIX = 98
_DECLINE_SENTINEL_SUFFIX = 99

_SIGNATURE_HEADER = "x-mock-signature"


@dataclass
class _MockPaymentRecord:
    provider_payment_id: str
    status: ProviderPaymentStatus
    amount_minor: int
    currency: str
    failure_code: str | None = None
    failure_message: str | None = None


@dataclass
class _MockProviderStore:
    """Process-local state. A real gateway's state of record lives on the
    gateway's own servers; this stands in for that so the mock provider can
    answer `get_payment_status` consistently and so tests can simulate a
    webhook arriving after initiation. Not persisted -- restarting the
    process forgets in-flight mock payments, which is acceptable for a
    local-dev/test-only provider."""

    payments: dict[str, _MockPaymentRecord] = field(default_factory=dict)


# Module-level so the same mock "gateway" is visible across the request that
# initiates a payment and the later request that delivers its webhook --
# exactly as a real external provider's own servers would be.
_store = _MockProviderStore()


def reset_mock_provider_state() -> None:
    """Test-only helper: clears all in-memory mock payment state between
    test cases so they don't leak into one another."""
    _store.payments.clear()


class MockPaymentProvider(PaymentProvider):
    name = "mock"

    def __init__(self, webhook_secret: str | None = None) -> None:
        self._webhook_secret = webhook_secret or settings.PAYMENT_PROVIDER_WEBHOOK_SECRET

    async def initiate_payment(
        self,
        *,
        payment_reference: str,
        amount: Decimal,
        currency: str,
        description: str | None = None,
    ) -> NormalizedPaymentResponse:
        amount_minor = _to_minor(amount)
        suffix = amount_minor % 100

        provider_payment_id = f"MOCK-PAY-{secrets.token_hex(8).upper()}"

        if suffix == _TIMEOUT_SENTINEL_SUFFIX:
            raise ProviderTimeoutError("mock provider: simulated timeout on initiate_payment")

        if suffix == _DECLINE_SENTINEL_SUFFIX:
            record = _MockPaymentRecord(
                provider_payment_id=provider_payment_id,
                status=ProviderPaymentStatus.FAILED,
                amount_minor=amount_minor,
                currency=currency,
                failure_code="MOCK_DECLINED",
                failure_message="mock provider: simulated decline",
            )
            _store.payments[provider_payment_id] = record
            return self._to_payment_response(record)

        record = _MockPaymentRecord(
            provider_payment_id=provider_payment_id,
            status=ProviderPaymentStatus.PENDING,
            amount_minor=amount_minor,
            currency=currency,
        )
        _store.payments[provider_payment_id] = record
        return self._to_payment_response(record)

    async def get_payment_status(self, provider_payment_id: str) -> NormalizedPaymentResponse:
        record = _store.payments.get(provider_payment_id)
        if record is None:
            raise ProviderTimeoutError("Mock state unavailable. Reconcile manually.")
        return self._to_payment_response(record)

    async def initiate_refund(
        self,
        *,
        provider_payment_id: str,
        refund_reference: str,
        amount: Decimal,
        currency: str,
        reason: str | None = None,
    ) -> NormalizedRefundResponse:
        amount_minor = _to_minor(amount)
        provider_refund_id = f"MOCK-REFUND-{secrets.token_hex(8).upper()}"

        if amount_minor % 100 == _DECLINE_SENTINEL_SUFFIX:
            return NormalizedRefundResponse(
                provider_refund_id=provider_refund_id,
                status=ProviderRefundStatus.FAILED,
                failure_reason="mock provider: simulated refund decline",
                raw_metadata={"mock": True},
            )

        return NormalizedRefundResponse(
            provider_refund_id=provider_refund_id,
            status=ProviderRefundStatus.SUCCEEDED,
            raw_metadata={"mock": True},
        )

    def verify_and_parse_webhook(
        self, *, raw_body: bytes, headers: dict[str, str]
    ) -> NormalizedWebhookEvent:
        signature = headers.get(_SIGNATURE_HEADER) or headers.get(_SIGNATURE_HEADER.upper())
        if not signature or not self._is_valid_signature(raw_body, signature):
            raise InvalidWebhookSignatureError()

        try:
            body = json.loads(raw_body)
            provider_event_id = body["event_id"]
            event_type = body["event_type"]
            provider_payment_id = body.get("provider_payment_id")
            status_raw = body.get("status")
        except (KeyError, TypeError, AttributeError, UnicodeError, ValueError) as exc:
            raise MalformedWebhookPayloadError(
                "mock provider webhook payload is missing required fields"
            ) from exc

        if (not isinstance(provider_event_id, str) or not 1 <= len(provider_event_id) <= 150
                or event_type != "payment.status_updated"
                or not isinstance(provider_payment_id, str) or not 1 <= len(provider_payment_id) <= 100):
            raise MalformedWebhookPayloadError()
        try:
            status = ProviderPaymentStatus(status_raw)
        except (TypeError, ValueError) as exc:
            raise MalformedWebhookPayloadError() from exc

        return NormalizedWebhookEvent(
            provider_event_id=provider_event_id,
            event_type=event_type,
            provider_payment_id=provider_payment_id,
            status=status,
            raw_metadata={"mock": True},
        )

    # ------------------------------------------------------------------
    # Test / local-dev utilities
    # ------------------------------------------------------------------

    def record_settlement(self, event: NormalizedWebhookEvent) -> None:
        # Only accepted events may update the mock's in-process state.
        record = _store.payments.get(event.provider_payment_id)
        if record and record.status in (ProviderPaymentStatus.PENDING, ProviderPaymentStatus.PROCESSING):
            record.status = event.status

    def sign(self, raw_body: bytes) -> str:
        return hmac.new(self._webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    def _is_valid_signature(self, raw_body: bytes, signature: str) -> bool:
        expected = self.sign(raw_body)
        return signature.isascii() and hmac.compare_digest(expected, signature)

    def build_webhook_request(
        self,
        *,
        provider_payment_id: str,
        status: ProviderPaymentStatus,
        event_type: str = "payment.status_updated",
        event_id: str | None = None,
    ) -> tuple[bytes, dict[str, str]]:
        """Builds a (body, headers) pair identical in shape to what this
        provider would POST to `/api/v1/webhooks/mock` -- used by
        integration tests and by anyone manually exercising the webhook
        endpoint locally without a real gateway."""
        body = {
            "event_id": event_id or f"evt_{secrets.token_hex(12)}",
            "event_type": event_type,
            "provider_payment_id": provider_payment_id,
            "status": status.value,
        }
        raw_body = json.dumps(body).encode("utf-8")
        headers = {_SIGNATURE_HEADER: self.sign(raw_body)}
        return raw_body, headers

    @staticmethod
    def _to_payment_response(record: _MockPaymentRecord) -> NormalizedPaymentResponse:
        return NormalizedPaymentResponse(
            provider_payment_id=record.provider_payment_id,
            status=record.status,
            checkout_url=f"https://mock-provider.invalid/checkout/{record.provider_payment_id}",
            failure_code=record.failure_code,
            failure_message=record.failure_message,
            raw_metadata={"mock": True},
        )


def _to_minor(amount: Decimal) -> int:
    return int((amount * 100).to_integral_value())
