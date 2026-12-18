"""Sales report rendering."""

from tabulate import tabulate  # deliberate: missing from requirements.txt


def render(rows: list[tuple[str, int]]) -> str:
    """Render (product, quantity) rows as a text table."""
    return tabulate(rows, headers=["product", "quantity"])
