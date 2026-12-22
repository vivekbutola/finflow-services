"""Provider-independent payment gateway abstraction.

Every real or mock payment gateway integration implements `PaymentProvider`.
Business logic in `app/services` never imports a concrete provider -- it
receives one through dependency injection (see `app/providers/__init__.py`'s
`get_payment_provider` and `app/api/v1/dependencies.py`) and only ever calls
through this interface. Swapping in Razorpay or Stripe later means writing
one new class here; nothing in `app/services`, `app/repositories`, or
`app/api` changes.
"""

import enum
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any


class ProviderPaymentStatus(str, enum.Enum):
    """A payment provider's status, normalized to a small vocabulary that
    every provider implementation must map its own status strings into.
    This is deliberately smaller than FinFlow's own PaymentStatus state
    machine -- PaymentService is responsible for translating a provider
    status into a valid local transition, including rejecting one that
    isn't (e.g. a provider telling us "succeeded" for a payment we already
    marked FAILED is logged and ignored, never blindly applied)."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class ProviderRefundStatus(str, enum.Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class NormalizedPaymentResponse:
    """A provider's payment-initiation or status-check response, normalized
    into FinFlow's internal shape. Every field here is safe to persist into
    `Payment`/`PaymentEvent` -- a provider adapter must never let raw,
    unsanitized provider payloads (which could carry card data) reach this
    dataclass; `raw_metadata` is for non-sensitive, provider-specific
    context only (e.g. a checkout URL, a payment method type)."""

    provider_payment_id: str
    status: ProviderPaymentStatus
    checkout_url: str | None = None
    failure_code: str | None = None
    failure_message: str | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NormalizedRefundResponse:
    provider_refund_id: str
    status: ProviderRefundStatus
    failure_reason: str | None = None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NormalizedWebhookEvent:
    """A verified, parsed webhook payload, normalized into the minimum
    shape PaymentService needs to act on it. `verify_and_parse_webhook`
    is responsible for signature verification *before* this is ever
    constructed -- a NormalizedWebhookEvent must never be built from an
    unverified payload."""

    provider_event_id: str
    event_type: str
    provider_payment_id: str | None
    status: ProviderPaymentStatus | None
    raw_metadata: dict[str, Any] = field(default_factory=dict)


class PaymentProvider(ABC):
    """Common interface every payment gateway adapter implements."""

    name: str

    @abstractmethod
    async def initiate_payment(
        self,
        *,
        payment_reference: str,
        amount: Decimal,
        currency: str,
        description: str | None = None,
    ) -> NormalizedPaymentResponse:
        """Starts a payment with the provider. Must be safe to call at most
        once per `payment_reference` from the caller's side -- providers
        that support their own idempotency keys should be passed
        `payment_reference` as that key."""

    @abstractmethod
    async def get_payment_status(self, provider_payment_id: str) -> NormalizedPaymentResponse:
        """Actively verifies a payment's status with the provider. Used by
        the reconciliation sweep and, where appropriate, before trusting a
        webhook's claimed status."""

    @abstractmethod
    async def initiate_refund(
        self,
        *,
        provider_payment_id: str,
        refund_reference: str,
        amount: Decimal,
        currency: str,
        reason: str | None = None,
    ) -> NormalizedRefundResponse:
        """Starts a refund with the provider. `refund_reference` should be
        passed as the provider's own idempotency key where supported."""

    @abstractmethod
    def verify_and_parse_webhook(
        self, *, raw_body: bytes, headers: dict[str, str]
    ) -> NormalizedWebhookEvent:
        """Verifies the webhook's signature against `raw_body` (the exact
        bytes received, not a re-serialized copy) and returns a normalized
        event. Raises InvalidWebhookSignatureError if verification fails.
        This must never trust a status claimed by the payload without
        first verifying the signature -- signature verification is not
        optional and must not be skippable via configuration in anything
        but a non-production environment."""
