import uuid
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import settings
from app.core.money import to_major_units
from app.models.payment import PaymentStatus, PaymentType

_MAX_DECIMAL_PLACES = Decimal("0.01")


def _validate_money_precision(value: Decimal) -> Decimal:
    if value <= 0:
        raise ValueError("amount must be greater than zero")
    quantized = value.quantize(_MAX_DECIMAL_PLACES, rounding=ROUND_HALF_UP)
    if quantized != value:
        raise ValueError("amount must not have more than 2 decimal places")
    return quantized


class CreatePaymentRequest(BaseModel):
    payment_type: PaymentType
    amount: Decimal = Field(..., gt=0, le=Decimal("999999999999999.99"), allow_inf_nan=False)
    currency: str = Field(..., min_length=3, max_length=3)
    description: str | None = Field(default=None, max_length=255)

    @field_validator("amount")
    @classmethod
    def validate_amount(cls, v: Decimal) -> Decimal:
        return _validate_money_precision(v)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        v = v.upper()
        if v != "INR" or v not in settings.SUPPORTED_CURRENCIES:
            raise ValueError(f"currency must be one of {settings.SUPPORTED_CURRENCIES}")
        return v


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    wallet_id: str
    payment_reference: str
    provider_name: str
    provider_payment_id: str | None
    payment_type: PaymentType
    amount: Decimal
    currency: str
    status: PaymentStatus
    checkout_url: str | None = None
    description: str | None
    failure_code: str | None
    failure_message: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None

    @classmethod
    def from_model(cls, payment, *, checkout_url: str | None = None) -> "PaymentResponse":
        return cls(
            id=payment.id,
            user_id=payment.user_id,
            wallet_id=payment.wallet_id,
            payment_reference=payment.payment_reference,
            provider_name=payment.provider_name,
            provider_payment_id=payment.provider_payment_id,
            payment_type=payment.payment_type,
            amount=to_major_units(payment.amount_minor),
            currency=payment.currency,
            status=payment.status,
            checkout_url=checkout_url,
            description=payment.description,
            failure_code=payment.failure_code,
            failure_message=payment.failure_message,
            created_at=payment.created_at,
            updated_at=payment.updated_at,
            completed_at=payment.completed_at,
        )


class PaymentListResponse(BaseModel):
    items: list[PaymentResponse]
    total: int
    page: int
    page_size: int


class PaymentStatusResponse(BaseModel):
    id: uuid.UUID
    status: PaymentStatus
    failure_code: str | None
    failure_message: str | None
    updated_at: datetime


class CancelPaymentRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=255)
