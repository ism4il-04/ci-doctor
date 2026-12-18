from decimal import Decimal

import pytest

from shop.pricing import apply_discount, total


def test_no_discount():
    assert apply_discount(Decimal("10.00"), 0) == Decimal("10.00")


def test_discount_keeps_cents():
    # Fails: apply_discount truncates the price to an int before discounting.
    assert apply_discount(Decimal("19.99"), 10) == Decimal("17.99")


def test_total():
    assert total([Decimal("5"), Decimal("5")], 50) == Decimal("5.00")


def test_invalid_percent():
    with pytest.raises(ValueError):
        apply_discount(Decimal("1"), 120)
