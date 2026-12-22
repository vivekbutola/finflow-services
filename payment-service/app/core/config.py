from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # --- App ---
    APP_NAME: str = "payment-service"
    APP_ENV: str = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"

    # --- Database ---
    DATABASE_URL: str = Field(..., description="postgresql+asyncpg://user:pass@host:port/db")
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: int = 30
    DB_ECHO: bool = False

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, v: str) -> str:
        if not v.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use the 'postgresql+asyncpg://' driver scheme")
        return v

    # --- Redis (optional: caching, soft locks, rate limiting only —
    # never the authoritative store for payment/idempotency state) ---
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_CONNECT_TIMEOUT_SECONDS: float = 1.0
    REDIS_SOCKET_TIMEOUT_SECONDS: float = 1.0

    JWT_SECRET_KEY: str = Field(..., min_length=32)
    JWT_ALGORITHM: Literal["HS256"] = "HS256"
    JWT_ISSUER: str = "auth-service"
    JWT_AUDIENCE: str = "fintech-platform"

    # --- wallet-service integration ---
    WALLET_SERVICE_BASE_URL: str = Field(..., pattern=r"^https?://[^/?#@ ]+/?$")
    WALLET_SERVICE_TIMEOUT_SECONDS: float = 5.0
    WALLET_SERVICE_INTERNAL_API_KEY: str = Field(..., min_length=32)
    ENABLE_MOCK_CHECKOUT: bool = False

    # --- Payment provider configuration ---
    # "mock" is the only provider implemented out of the box (see
    # app/providers/mock_provider.py); real gateways plug into the same
    # PaymentProvider interface (app/providers/base.py) without requiring
    # any change to the business logic in app/services.
    PAYMENT_PROVIDER: str = "mock"
    PAYMENT_PROVIDER_WEBHOOK_SECRET: str = Field(..., min_length=32)
    PAYMENT_PROVIDER_TIMEOUT_SECONDS: float = 10.0

    # --- Business rules ---
    # Only INR is actually usable end-to-end today: wallet-service's wallets
    # table hardcodes a `currency = 'INR'` CHECK constraint, so a credit in
    # any other currency would be rejected downstream regardless of what
    # this service allows at its own boundary. Kept configurable/extensible
    # (a small reference set, not a bare ISO-4217 format check) for when
    # wallet-service supports more currencies, exactly as transaction-service
    # already does for the analogous case.
    SUPPORTED_CURRENCIES: list[str] = ["INR"]
    MAX_PAYMENT_AMOUNT_MINOR: int = 100_000_000  # ₹10,00,000 per payment
    MIN_WITHDRAWAL_AMOUNT_MINOR: int = 10000  # ₹100
    IDEMPOTENCY_KEY_TTL_HOURS: int = 24
    RECONCILIATION_STALE_AFTER_MINUTES: int = 15

    # --- CORS ---
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]

    # --- Logging ---
    LOG_LEVEL: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
