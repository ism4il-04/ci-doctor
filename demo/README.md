# CI-Doctor demo

A tiny shop package with **deliberate** CI failures, used to show CI-Doctor at work.
It is excluded from the main project's lint and tests.

| Job | What breaks | Expected `classify_failure` category |
|---|---|---|
| `failing-test` | `apply_discount` truncates the price to an int, so `test_discount_keeps_cents` fails | `test_failure` |
| `missing-dependency` | `shop/report.py` imports `tabulate`, which is not in `requirements.txt` | `missing_dependency` |
| `flaky-test` | `test_stock_lookup_is_fast` depends on random latency and passes about half the time | `test_failure`, then `flaky_test_suspected` once the same commit has also passed |

## Run it

1. On GitHub: **Actions > Demo (failing on purpose) > Run workflow**, pick a scenario.
2. Ask Claude (with CI-Doctor configured): *"Why did the last build of <owner>/ci-doctor fail?"*

To see the flaky detection, run the `flaky-test` scenario several times on the same
commit until one run passes and one fails, then classify the failed run.

## Run it locally

```bash
cd demo
pip install -r requirements.txt
pytest
```
