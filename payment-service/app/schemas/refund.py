import uuid
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.money import to_major_units
from app.models.refund import RefundStatus

_MAX_DECIMAL_PLACES = Decimal("0.01")


class CreateRefundRequest(BaseModel):
    # Omitted entirely -> full refund of the payment's remaining refundable
    # amount. Supplied -> partial refund of exactly that amount.
    amount: Decimal | None = Field(default=None, gt=0, le=Decimal("999999999999999.99"), allow_inf_nan=False)
    reason: str | None = Field(default=None, max_length=255)

    @field_validator("amount")
    @classmethod
    def validate_amount(cls, v: Decimal | None) -> Decimal | None:
        if v is None:
            return None
        if v <= 0:
            raise ValueError("amount must be greater than zero")
        quantized = v.quantize(_MAX_DECIMAL_PLACES, rounding=ROUND_HALF_UP)
        if quantized != v:
            raise ValueError("amount must not have more than 2 decimal places")
        return quantized


class RefundResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    refund_reference: str
    provider_refund_id: str | None
    amount: Decimal
    currency: str
    status: RefundStatus
    reason: str | None
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None

    @classmethod
    def from_model(cls, refund) -> "RefundResponse":
        return cls(
            id=refund.id,
            payment_id=refund.payment_id,
            refund_reference=refund.refund_reference,
            provider_refund_id=refund.provider_refund_id,
            amount=to_major_units(refund.amount_minor),
            currency=refund.currency,
            status=refund.status,
            reason=refund.reason,
            failure_reason=refund.failure_reason,
            created_at=refund.created_at,
            updated_at=refund.updated_at,
            completed_at=refund.completed_at,
        )


class RefundListResponse(BaseModel):
    items: list[RefundResponse]
