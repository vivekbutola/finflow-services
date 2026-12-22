import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from app.db.models.transaction import TransactionStatus


SUPPORTED_CURRENCIES: frozenset[str] = frozenset({"INR"})

_MAX_DECIMAL_PLACES = Decimal("0.01")
_MAX_AMOUNT = Decimal("999999999999999.99")
_WALLET_ID_PATTERN = r"^WAL-[0-9A-F]{12}$"


def _validate_money_precision(value: Decimal) -> Decimal:
    if not value.is_finite():
        raise ValueError("amount must be finite")

    if value <= 0:
        raise ValueError("amount must be greater than zero")

    if value > _MAX_AMOUNT:
        raise ValueError("amount exceeds supported capacity")

    quantized = value.quantize(_MAX_DECIMAL_PLACES)

    if quantized != value:
        raise ValueError(
            "amount must not have more than 2 decimal places"
        )

    return quantized


class TransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reference_id: str = Field(
        ..., min_length=1, max_length=100
    )

    from_wallet_id: str = Field(
        ..., pattern=_WALLET_ID_PATTERN
    )

    to_wallet_id: str = Field(
        ..., pattern=_WALLET_ID_PATTERN
    )

    amount: Decimal = Field(
        ...,
        gt=0,
        le=_MAX_AMOUNT,
        allow_inf_nan=False,
    )

    currency: str = Field(
        ..., min_length=3, max_length=3
    )

    @field_validator("amount")
    @classmethod
    def validate_amount(cls, v: Decimal) -> Decimal:
        return _validate_money_precision(v)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, v: str) -> str:
        if v not in SUPPORTED_CURRENCIES:
            raise ValueError("only INR currency is supported")
        return v

    @field_validator("reference_id")
    @classmethod
    def validate_reference_id(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("reference_id must not be blank")

        if v != v.strip():
            raise ValueError(
                "reference_id must not contain surrounding whitespace"
            )

        if any(ord(char) < 32 or ord(char) == 127 for char in v):
            raise ValueError(
                "reference_id must not contain control characters"
            )

        return v

    @model_validator(mode="after")
    def validate_distinct_wallets(self) -> "TransferRequest":
        if self.from_wallet_id == self.to_wallet_id:
            raise ValueError(
                "from_wallet_id and to_wallet_id must be different"
            )
        return self


class ReverseTransactionRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=255)


class TransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference_id: str
    from_wallet_id: str
    to_wallet_id: str
    amount: Decimal
    currency: str
    status: TransactionStatus
    initiated_by_user_id: uuid.UUID
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime


class TransactionListResponse(BaseModel):
    items: list[TransactionResponse]
    total: int
    page: int
    page_size: int


class TransactionAuditResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    transaction_id: uuid.UUID
    action: str
    audit_metadata: dict | None = Field(
        serialization_alias="metadata"
    )
    timestamp: datetime
