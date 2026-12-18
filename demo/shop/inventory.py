"""Stock lookups against a (simulated) remote warehouse service."""

import random
import time


def fetch_stock(sku: str) -> int:
    """Ask the warehouse how many items are left. Latency varies from call to call."""
    time.sleep(random.uniform(0.05, 0.3))  # simulated network latency
    return sum(ord(c) for c in sku) % 50
