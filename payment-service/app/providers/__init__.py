from functools import lru_cache

from app.core.config import settings
from app.core.exceptions import UnknownProviderError
from app.providers.base import PaymentProvider
from app.providers.mock_provider import MockPaymentProvider

_PROVIDERS: dict[str, type[PaymentProvider]] = {
    "mock": MockPaymentProvider,
    # A real integration (e.g. "razorpay", "stripe") registers here and
    # nowhere else -- app/services never references a concrete provider
    # class.
}


@lru_cache
def get_configured_payment_provider() -> PaymentProvider:
    """Returns the provider configured via `PAYMENT_PROVIDER`. Cached
    because providers are stateless adapters (the mock provider's in-memory
    "gateway" state intentionally lives at module scope, not on the
    instance) -- safe to share across requests within one process."""
    provider_cls = _PROVIDERS.get(settings.PAYMENT_PROVIDER)
    if provider_cls is None:
        raise UnknownProviderError(
            f"No payment provider is configured for '{settings.PAYMENT_PROVIDER}'"
        )
    return provider_cls()


def get_provider_by_name(provider_name: str) -> PaymentProvider:
    """Resolves a provider by name for inbound webhook routing
    (`/api/v1/webhooks/{provider_name}`), independent of which provider is
    currently configured as the default -- this lets the mock provider's
    webhook endpoint be exercised in tests without depending on app-wide
    settings state."""
    provider_cls = _PROVIDERS.get(provider_name)
    if provider_cls is None:
        raise UnknownProviderError(f"No payment provider is registered as '{provider_name}'")
    return provider_cls()
