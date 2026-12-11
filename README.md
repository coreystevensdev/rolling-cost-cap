# rolling-cost-cap

[![CI](https://github.com/coreystevensdev/rolling-cost-cap/actions/workflows/ci.yml/badge.svg)](https://github.com/coreystevensdev/rolling-cost-cap/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/rolling-cost-cap)](https://pypi.org/project/rolling-cost-cap/)
![57 tests](https://img.shields.io/badge/tests-57-brightgreen)
![170/173 mutants killed](https://img.shields.io/badge/mutants%20killed-170%2F173-brightgreen)

rolling-cost-cap is a typed Python library for detecting unusual costs in LLM and metered API calls. It evaluates an absolute per-call ceiling, a monthly budget and a rolling-median threshold, in that order. It has no runtime dependencies and uses a lock to protect its in-memory state.

[PyPI package](https://pypi.org/project/rolling-cost-cap/)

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
    multiplier=3.0,        # trip when cost > 3x rolling median
    window=50,             # median over the last 50 calls
    min_samples=5,         # median layer dormant until 5 costs recorded
    absolute_ceiling=1.00, # flag a single call over $1
    monthly_budget=25.00,  # flag costs exceeding monthly budget
)

# After each API call, compute the observed cost and evaluate it
usage = response.usage
cost = (usage.input_tokens / 1e6) * 3.00 + (usage.output_tokens / 1e6) * 15.00

decision = cap.evaluate(cost)
if not decision.allowed:
    match decision.trip:
        case "absolute-ceiling":
            alert(f"single call cost ${decision.observed:.2f}")
        case "rolling-median":
            alert(f"cost {decision.observed / decision.median:.0f}x the median")
        case "monthly-budget":
            disable_feature_until_next_month()
```

`evaluate` judges the cost against the history that preceded it, then records it. Rejected observed costs are also recorded to keep the monthly total accurate. For pre-call gating with an estimate, use `check`, which never records:

```python
if not cap.check(estimated_cost).allowed:
    return err_budget_exceeded()
```

The monthly window follows the wall clock (UTC by default) and resets on calendar-month rollover. Inject a `clock` callable to control time in tests:

```python
from datetime import datetime, timezone

cap = CostCap(monthly_budget=25.0, clock=lambda: datetime(2026, 8, 1, tzinfo=timezone.utc))
```

## API

| Member | Behavior |
|---|---|
| `evaluate(cost) -> Decision` | Judge against prior history, then record. The common post-call path. |
| `check(cost) -> Decision` | Judge without recording. For pre-call estimates. |
| `record(cost) -> None` | Record without judging. For backfilling history. |
| `median` | Current rolling median, or `None` with empty history. |
| `monthly_spend` | Cumulative recorded spend this calendar month. |
| `reset()` | Clear window and monthly state. |

`Decision` is a frozen dataclass: `allowed`, `trip` (`"absolute-ceiling" | "monthly-budget" | "rolling-median" | None`), `observed`, `cap`, `median`, `monthly_spend`. All fields reflect state at decision time, before the cost is recorded.

`cap` is whichever limit the cost was measured against, so what it holds depends on `trip`: the absolute ceiling, the monthly budget, or `median * multiplier` both for a rolling-median trip and for an allowed call. It is `None` until the median layer arms. Interpret this field together with the trip reason.

Costs may be `int`, `float` or `Decimal`; it is converted once at the boundary and the rolling window stays float. Costs must be non-negative and finite, so `NaN`, infinity, negatives, `bool` and non-numeric types raise instead of being silently ignored.

## Benchmarks

`evaluate` throughput on an Apple M1, CPython 3.14.2, single thread, via
`PYTHONPATH=src python bench.py`. Best of five repeats after a warm-up pass,
and three separate invocations agreed within 2%:

| Window | Throughput | Latency |
|---|---|---|
| 50 (default) | 195,000 ops/sec | 5.1 us |
| 200 | 77,500 ops/sec | 12.9 us |
| 1,000 | 15,300 ops/sec | 65.3 us |


## Testing

The repository reports 57 tests, 100% branch coverage and 170 of 173 mutants killed using mutmut 3.10.0. CI enforces full branch coverage and allows at most three surviving mutants. The surviving mutations are documented in the engineering reference.

```bash
pip install -e '.[dev,mutation]'
mutmut run
mutmut export-cicd-stats
```

## Known limitations

- State is process-local and resets on restart; there is no distributed budget enforcement.
- Gradually increasing costs can raise the rolling baseline without triggering the median threshold.
- `evaluate` runs after spending occurs. `check` evaluates estimates without reserving funds, so concurrent calls can exceed a budget.
- Monthly rollover follows the calendar in UTC by default, with an injectable clock.
- Median calculation sorts the bounded window on each evaluation, with O(n log n) complexity.

## Documentation

[Detailed engineering reference](README-engineering-reference.md)
