import time

from shop.inventory import fetch_stock


def test_stock_lookup_is_fast():
    # Flaky by design: depends on random latency, passes about half of the time.
    start = time.perf_counter()
    fetch_stock("MUG-001")
    elapsed = time.perf_counter() - start
    assert elapsed < 0.175, f"stock lookup took {elapsed:.3f}s (budget 0.175s)"
