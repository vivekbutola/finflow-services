import uuid
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.wallet import WalletBalanceOperationResponse


MAX_REPRESENTABLE_AMOUNT = Decimal("999999999999999.99")


class InternalBalanceOperationRequest(BaseModel):
    """Common request fields for internal financial operations."""

    model_config = ConfigDict(extra="forbid")

    amount: Decimal = Field(
        ...,
        gt=0,
        le=MAX_REPRESENTABLE_AMOUNT,
        allow_inf_nan=False,
    )
    currency: str = Field(..., min_length=3, max_length=3)
    reference_id: str = Field(..., min_length=1, max_length=100)

    @field_validator("amount")
    @classmethod
    def validate_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("amount must be finite")

        quantized = value.quantize(Decimal("0.01"))

        if quantized != value:
            raise ValueError(
                "amount must not have more than 2 decimal places"
            )

        return quantized

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        if value != "INR":
            raise ValueError("only INR currency is supported")

        return value

    @field_validator("reference_id")
    @classmethod
    def validate_reference_id(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reference_id must not be blank")

        if value != value.strip():
            raise ValueError(
                "reference_id must not contain surrounding whitespace"
            )

        return value


class InternalWalletDebitRequest(InternalBalanceOperationRequest):
    """Debit a wallet owned by the authenticated transaction initiator."""

    actor_user_id: uuid.UUID


class InternalWalletCreditRequest(InternalBalanceOperationRequest):
    """Credit a wallet through an authorized internal service."""


class InternalWalletOperationResponse(WalletBalanceOperationResponse):
    """Financial operation result with idempotency replay information."""

    owner_user_id: uuid.UUID
    replayed: bool
