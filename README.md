# rolling-cost-cap

[![CI](https://github.com/coreystevensdev/rolling-cost-cap/actions/workflows/ci.yml/badge.svg)](https://github.com/coreystevensdev/rolling-cost-cap/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/rolling-cost-cap)](https://pypi.org/project/rolling-cost-cap/)
![57 tests](https://img.shields.io/badge/tests-57-brightgreen)
![170/173 mutants killed](https://img.shields.io/badge/mutants%20killed-170%2F173-brightgreen)

rolling-cost-cap is a typed Python library for detecting unusual costs in LLM and metered API calls. It evaluates an absolute per-call ceiling, a monthly budget and a rolling-median threshold, in that order. It has no runtime dependencies and uses a lock to protect its in-memory state. The ceiling and monthly budget are optional; decisions are signals for the caller, not automatic spending enforcement.

[PyPI package](https://pypi.org/project/rolling-cost-cap/) · Python 3.10+ · MIT license

```bash
pip install rolling-cost-cap
```

## How it works

The rolling median uses a bounded deque of recent costs. An anomaly is detected when a cost exceeds the median multiplied by the configured threshold. The median check remains inactive until the minimum sample count is reached and whenever the median is zero.

The design originated in [InvoiceFlow](https://github.com/coreystevensdev/invoiceflow), which uses a separate TypeScript implementation.

## Usage

```python
from rolling_cost_cap import CostCap

cap = CostCap(
    multiplier=3.0,
    window=50,
    min_samples=5,
    absolute_ceiling=1.00,
    monthly_budget=25.00,
)

# Seed the rolling history with five observed costs.
for _ in range(5):
    cap.record(0.02)

# Check an estimate before a call; this does not reserve funds.
print(cap.check(0.10).allowed)  # False

# After a call, evaluate and record the actual cost (even if it trips).
decision = cap.evaluate(0.10)
print(decision.allowed, decision.trip)  # False rolling-median
```

Use a shared instance for each budget you want to track, with costs in a consistent currency. The caller decides whether to block a request, alert or disable a feature. See the [engineering reference](https://github.com/coreystevensdev/rolling-cost-cap/blob/main/README-engineering-reference.md#usage) for an LLM integration example and injectable-clock usage.

## API

| Member | Behavior |
|---|---|
| `evaluate(cost) -> Decision` | Judge against prior history, then record. The common post-call path. |
| `check(cost) -> Decision` | Judge without recording; may reset the monthly counter on rollover. |
| `record(cost) -> None` | Record without judging. For backfilling history. |
| `median` | Current rolling median, or `None` with empty history. |
| `monthly_spend` | Cumulative recorded spend this calendar month. |
| `reset()` | Clear window and monthly state. |

`Decision` is a frozen dataclass: `allowed`, `trip` (`"absolute-ceiling" | "monthly-budget" | "rolling-median" | None`), `observed`, `cap`, `median`, `monthly_spend`. All fields reflect state at decision time, before the cost is recorded.

`Decision.cap` is the breached limit, or the armed rolling-median threshold for an allowed decision; otherwise it is `None`. Interpret it with the trip reason.

Costs accept non-negative, finite `int`, `float` or `Decimal` values (excluding booleans). Inputs are converted to floats, so the library is not an exact decimal accounting ledger.

## Benchmarks

Reported single-thread `evaluate` benchmark on Apple M1 / CPython 3.14.2 (best of five repeats, 200,000 calls each). Reproduce with `PYTHONPATH=src python bench.py`; actual performance varies:

| Window | Throughput | Latency |
|---|---|---|
| 50 (default) | 195,000 ops/sec | 5.1 us |
| 200 | 77,500 ops/sec | 12.9 us |
| 1,000 | 15,300 ops/sec | 65.3 us |


## Testing

The [December 11, 2026 CI run](https://github.com/coreystevensdev/rolling-cost-cap/actions/runs/48768928881) passed 57 tests per Python version (3.10 to 3.14), covering all 108 statements and 26 branches. Mutation testing (mutmut 3.10.0) killed 170 of 173 mutants. CI requires 100% coverage with branch measurement enabled and allows at most three survivors.

```bash
pip install -e '.[dev,mutation]'
pytest --cov
mutmut run
mutmut export-cicd-stats
```

## Known limitations

- State is process-local and resets on restart; there is no distributed budget enforcement.
- Gradually increasing costs can raise the rolling baseline without triggering the median threshold.
- `evaluate` runs after spending occurs. `check` evaluates estimates without reserving funds, so concurrent calls can exceed a budget.
- Monthly spend resets on calendar rollover (UTC by default); rolling cost history persists across months.
- Median calculation sorts the bounded window on each evaluation, with O(n log n) complexity.

## Documentation

[Detailed engineering reference](https://github.com/coreystevensdev/rolling-cost-cap/blob/main/README-engineering-reference.md) · [License](https://github.com/coreystevensdev/rolling-cost-cap/blob/main/LICENSE)
