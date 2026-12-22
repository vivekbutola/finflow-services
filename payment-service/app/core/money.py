"""Conversion helpers between the API's human-facing Decimal amounts (major
units, e.g. rupees) and the integer minor units (e.g. paise) that
`Payment.amount_minor`/`Refund.amount_minor` store. All arithmetic here is
exact `Decimal`/`int` -- float never appears anywhere in this module, or
anywhere money is handled in this codebase."""

from decimal import ROUND_HALF_UP, Decimal

_MINOR_UNITS_PER_MAJOR = 100
_TWO_DP = Decimal("0.01")


def to_minor_units(amount: Decimal) -> int:
    quantized = amount.quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    return int(quantized * _MINOR_UNITS_PER_MAJOR)


def to_major_units(amount_minor: int) -> Decimal:
    return (Decimal(amount_minor) / _MINOR_UNITS_PER_MAJOR).quantize(_TWO_DP)
