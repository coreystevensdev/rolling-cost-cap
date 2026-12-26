# Detailed engineering reference

[![CI](https://github.com/coreystevensdev/rolling-cost-cap/actions/workflows/ci.yml/badge.svg)](https://github.com/coreystevensdev/rolling-cost-cap/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/rolling-cost-cap)](https://pypi.org/project/rolling-cost-cap/)
![57 tests](https://img.shields.io/badge/tests-57-brightgreen)
![170/173 mutants killed](https://img.shields.io/badge/mutants%20killed-170%2F173-brightgreen)

A runaway-cost circuit breaker for LLM and metered API calls. Judges every observed cost against three independent layers: a rolling-median anomaly cap, an absolute per-call ceiling, and a cumulative monthly budget. No runtime dependencies, typed public API and lock-protected state. CI requires 100% coverage with branch measurement enabled.

```bash
pip install rolling-cost-cap
```

## Engineering at a glance

- Three cost checks: rolling median, per-call ceiling and monthly budget.
- Bounded deque, lock-protected state, immutable typed decisions and injectable clock; no runtime dependencies.
- Reported 100% branch coverage and 170/173 mutants killed; see testing below.
- In-process detection, not a distributed spending guarantee. Pre-call checks do not reserve funds.

[Usage](#usage) · [Testing](#testing) · [Known limitations](#known-limitations)

## Problem

Unexpected output length, retry loops or model misconfiguration can increase LLM costs sharply. Billing alerts may arrive after spending, and fixed thresholds can miss anomalies relative to normal traffic.

The core difficulty is that "expensive" is relative. $0.10 is an anomaly when your median call costs $0.02, and completely normal when it costs $0.08. A static threshold cannot express that.

## Solution

`CostCap` keeps a rolling window of recent call costs and trips when a new cost exceeds a multiple of the window's median. The median self-calibrates to your real traffic, so the same configuration works whether your calls cost fractions of a cent or dollars. Two optional fixed layers back it up: an absolute per-call ceiling and a monthly budget. Each returns a decision; the calling application must act on it.

Decision precedence: absolute ceiling, then monthly budget, then rolling median. The median layer stays dormant until `min_samples` costs have been recorded, so one cheap first call cannot set a hair-trigger baseline. A median of zero (free calls) also keeps it dormant rather than tripping on the first nonzero cost.

**Implementation:** The rolling window is a fixed-size `collections.deque`. The median is computed via `statistics.median()` on the deque (which sorts its values) each evaluation, with O(n log n) worst-case complexity; the sort-based approach was chosen over a two-heap incremental median because it is simpler to verify and the window is small. A `threading.Lock` guards all reads and writes so `evaluate` and `check` are safe to call from multiple threads or concurrent coroutines.

This design came from the cost-control layer of [InvoiceFlow](https://github.com/coreystevensdev/invoiceflow), where a separate TypeScript implementation evaluates Anthropic API costs. This package is a port of the design, not a dependency of that app, which is a Next.js project and cannot import Python.

## Usage

```python
from rolling_cost_cap import CostCap

cap = CostCap(
    multiplier=3.0,        # trip when cost > 3x rolling median
    window=50,             # median over the last 50 calls
    min_samples=5,         # median layer dormant until 5 costs recorded
    absolute_ceiling=1.00, # flag a single call over $1
    monthly_budget=25.00,  # flag costs exceeding $25/month
)

# Illustrative prices per million tokens; use your provider's actual rates.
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

`evaluate` judges the cost against the history that preceded it, then records it. Recording happens even when the decision trips, because the money is already spent and hiding real spend would make the monthly total under-count. For pre-call gating with an estimate, use `check`, which never records or reserves funds. These integration snippets assume the caller supplies `response`, `estimated_cost`, `alert` and the error/feature-control helpers:

```python
if not cap.check(estimated_cost).allowed:
    return err_budget_exceeded()
```

The monthly counter follows the wall clock (UTC by default) and resets on calendar-month rollover; the rolling history is retained. Inject a `clock` callable to control time in tests:

```python
from datetime import datetime, timezone

cap = CostCap(monthly_budget=25.0, clock=lambda: datetime(2026, 8, 1, tzinfo=timezone.utc))
```

## API

| Member | Behavior |
|---|---|
| `evaluate(cost) -> Decision` | Judge against prior history, then record. The common post-call path. |
| `check(cost) -> Decision` | Judge without recording; may roll over the monthly counter. For pre-call estimates. |
| `record(cost) -> None` | Record without judging. For backfilling history. |
| `median` | Current rolling median, or `None` with empty history. |
| `monthly_spend` | Cumulative recorded spend this calendar month. |
| `reset()` | Clear window and monthly state. |

`Decision` is a frozen dataclass: `allowed`, `trip` (`"absolute-ceiling" | "monthly-budget" | "rolling-median" | None`), `observed`, `cap`, `median`, `monthly_spend`. All fields reflect state at decision time, before the cost is recorded.

`cap` is whichever limit the cost was measured against, so what it holds depends on `trip`: the absolute ceiling, the monthly budget, or `median * multiplier` both for a rolling-median trip and for an allowed call. For an allowed decision it is `None` until the median layer arms; a fixed-limit trip can return a cap even during warm-up. Read it alongside `trip` rather than as one per-call ceiling, or a message like "cost $0.50 exceeded cap $25.00" will print a monthly budget as though it were a limit on that single call.

Costs may be `int`, `float` or `Decimal`; values are converted to floats at the boundary. This is not exact decimal accounting. Costs must be non-negative and finite, so `NaN`, infinity, negatives, `bool` and non-numeric types raise instead of being silently ignored.

## Benchmarks

Reported `evaluate` throughput on Apple M1, CPython 3.14.2, single thread, via `PYTHONPATH=src python bench.py`. The current script runs 200,000 calls per repeat and reports the best of five repeats. These figures are historical, not a performance guarantee:

| Window | Throughput | Latency |
|---|---|---|
| 50 (default) | 195,000 ops/sec | 5.1 us |
| 200 | 77,500 ops/sec | 12.9 us |
| 1,000 | 15,300 ops/sec | 65.3 us |


## Testing

The [December 11, 2026 CI run](https://github.com/coreystevensdev/rolling-cost-cap/actions/runs/48768928881) passed 57 tests per Python version (3.10 to 3.14), with all 108 statements and 26 branches covered. Mutmut 3.10.0 generated 173 mutants and 170 were killed. Three survived; the repository documents their expected equivalence for ordinary deterministic clocks: `_current_month__mutmut_2` wraps the month format in `XX` markers, and the month key is only ever compared for equality, so the mapping from months to keys stays one-to-one. `__init____mutmut_43` and `reset__mutmut_1` set the month key to `None` instead of reading the clock, which only moves the first clock read to the next call, where the rollover check zeroes a spend that is already zero. CI fails if more than three mutants survive or if any have no tests, are suspicious or segfault. Reproduce with `pip install -e '.[dev,mutation]' && mutmut run && mutmut export-cicd-stats`.

## Known limitations

- **State is in-process.** Each worker, container, or serverless instance caps independently. Each worker has its own counter; even a single worker can exceed its budget because evaluation is post-call and estimates do not reserve funds. Acceptable as an anomaly detector and defense-in-depth; not a substitute for a provider-side billing cap.
- **The rolling median can drift under a slow ramp.** Costs that grow gradually (each within `multiplier` of the current median) raise the baseline without ever tripping. The absolute ceiling is the backstop for this case.
- **`evaluate` is post-call.** It detects that money was spent; it does not prevent the spend. Real prevention lives upstream: bounded retries, `max_tokens` limits, and `check` with estimates where estimation is feasible.
- **Monthly rollover is calendar-based and UTC by default.** There is no proration and no billing-cycle alignment beyond what a custom `clock` gives you.
- **No persistence.** A process restart forgets both the window and the month-to-date spend.
- **Median lookup is O(n log n), not O(1).** `_median()` re-sorts the window on every `evaluate`/`check` call via `statistics.median`. Historical benchmark results are reported through `window=1000` (see Benchmarks); pushing window into the hundreds of thousands would need a two-heap incremental median instead.
