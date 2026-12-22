from decimal import Decimal, InvalidOperation

from app.core.exceptions import (
    InvalidAmountError,
    InvalidReferenceError,
    UnsupportedCurrencyError,
)


SUPPORTED_CURRENCY = "INR"
MONEY_PRECISION = Decimal("0.01")
MAX_REPRESENTABLE_AMOUNT = Decimal("999999999999999.99")
MAX_REFERENCE_LENGTH = 100


def validate_amount(amount: Decimal) -> Decimal:
    """Validate and normalize a financial operation amount."""

    if not isinstance(amount, Decimal):
        raise InvalidAmountError("Amount must be a Decimal.")

    if not amount.is_finite():
        raise InvalidAmountError("Amount must be finite.")

    if amount <= 0:
        raise InvalidAmountError("Amount must be greater than zero.")

    if amount > MAX_REPRESENTABLE_AMOUNT:
        raise InvalidAmountError("Amount exceeds supported capacity.")

    try:
        normalized = amount.quantize(MONEY_PRECISION)
    except InvalidOperation as exc:
        raise InvalidAmountError("Invalid amount precision.") from exc

    if normalized != amount:
        raise InvalidAmountError(
            "Amount must not have more than two decimal places."
        )

    return normalized


def validate_currency(currency: str) -> str:
    """Enforce the platform's currently supported currency."""

    if currency != SUPPORTED_CURRENCY:
        raise UnsupportedCurrencyError("Only INR is supported.")

    return currency


def validate_reference_id(reference_id: str) -> str:
    """Validate a financial operation idempotency reference."""

    if not isinstance(reference_id, str):
        raise InvalidReferenceError("Reference ID must be a string.")

    if not reference_id.strip():
        raise InvalidReferenceError("Reference ID must not be blank.")

    if len(reference_id) > MAX_REFERENCE_LENGTH:
        raise InvalidReferenceError("Reference ID exceeds 100 characters.")

    if reference_id != reference_id.strip():
        raise InvalidReferenceError(
            "Reference ID must not contain surrounding whitespace."
        )

    if any(ord(char) < 32 or ord(char) == 127 for char in reference_id):
        raise InvalidReferenceError(
            "Reference ID must not contain control characters."
        )

    return reference_id


def validate_resulting_balance(balance: Decimal) -> Decimal:
    """Ensure a resulting wallet balance remains within supported limits."""

    if not isinstance(balance, Decimal) or not balance.is_finite():
        raise InvalidAmountError("Invalid resulting wallet balance.")

    if balance < 0:
        raise InvalidAmountError("Wallet balance cannot be negative.")

    if balance > MAX_REPRESENTABLE_AMOUNT:
        raise InvalidAmountError(
            "Resulting wallet balance exceeds supported capacity."
        )

    try:
        normalized = balance.quantize(MONEY_PRECISION)
    except InvalidOperation as exc:
        raise InvalidAmountError("Invalid balance precision.") from exc

    if normalized != balance:
        raise InvalidAmountError(
            "Wallet balance must not have more than two decimal places."
        )

    return normalized
