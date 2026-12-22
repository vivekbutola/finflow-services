from decimal import Decimal

from app.core.money import to_major_units, to_minor_units


def test_to_minor_units_converts_rupees_to_paise() -> None:
    assert to_minor_units(Decimal("100.50")) == 10050


def test_to_minor_units_rounds_half_up() -> None:
    assert to_minor_units(Decimal("10.005")) == 1001


def test_to_major_units_converts_paise_to_rupees() -> None:
    assert to_major_units(10050) == Decimal("100.50")


def test_round_trip_is_exact() -> None:
    original = Decimal("4999.99")
    assert to_major_units(to_minor_units(original)) == original
