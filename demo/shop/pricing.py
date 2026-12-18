"""Order pricing."""

from decimal import ROUND_HALF_UP, Decimal


def apply_discount(price: Decimal, percent: int) -> Decimal:
    """Return the price after a percentage discount, rounded to the cent."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    # BUG (deliberate): the discount is computed on an int, so cents are lost.
    discounted = int(price) * (100 - percent) / 100
    return Decimal(discounted).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def total(prices: list[Decimal], percent: int = 0) -> Decimal:
    """Sum the prices, then apply the discount."""
    return apply_discount(sum(prices, Decimal(0)), percent)
