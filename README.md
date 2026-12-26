# rolling-cost-cap

[![CI](https://github.com/coreystevensdev/rolling-cost-cap/actions/workflows/ci.yml/badge.svg)](https://github.com/coreystevensdev/rolling-cost-cap/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/rolling-cost-cap)](https://pypi.org/project/rolling-cost-cap/)
![57 tests](https://img.shields.io/badge/tests-57-brightgreen)
![170/173 mutants killed](https://img.shields.io/badge/mutants%20killed-170%2F173-brightgreen)

A small Python library that notices when a call to a paid service, such as an AI model, costs far more than usual. Your app can then block it, send an alert or switch the feature off.

```bash
pip install rolling-cost-cap
```

It needs Python 3.10 or later and installs nothing else.

## Problem

AI services charge by how much text they read and write. One bug, such as a request that keeps repeating or a reply that runs too long, can multiply the cost, and a billing alert may arrive after the money is spent.

A fixed limit only helps so far, because "expensive" is relative. Ten cents is a warning sign when a normal call costs two cents. It is ordinary when a normal call costs eight.

## Solution

rolling-cost-cap remembers what recent calls cost and flags one that costs several times the typical amount. You can also set two fixed limits: the most a single call may cost, and a budget for the month. Only the monthly budget catches a normal-priced request that keeps repeating. The library says yes or no and names the limit that was crossed. Your app decides what to do next.

| Choice | Why |
| --- | --- |
| Compares with the middle (median) cost, not the average | One huge bill pulls an average up, so the next one looks normal. It hardly moves the median |
| Waits for five costs before comparing | One cheap first call would make the next normal call look expensive |
| Counts a cost even after flagging it | The money is already spent, so leaving it out would make the monthly total wrong |
| Sorts the recent costs on every check | Easier to prove right than a faster method, and quick enough at this size |

[Fairline](https://github.com/coreystevensdev/fairline), [TaxCite](https://github.com/coreystevensdev/taxcite) and [TitleTrace](https://github.com/coreystevensdev/titletrace) use it to limit their AI spending.

## Usage

```python
from rolling_cost_cap import CostCap

cap = CostCap(
    multiplier=3.0,         # flag a cost over 3x the median
    window=50,              # of the last 50 calls
    absolute_ceiling=1.00,  # or any single call over $1
    monthly_budget=25.00,   # or a month over $25
)

for cost in (0.02, 0.02, 0.03, 0.02, 0.02):
    cap.record(cost)        # five normal calls

decision = cap.evaluate(0.10)
print(decision.allowed, decision.trip)  # False rolling-median
print(cap.check(0.05).allowed)          # True, and nothing is recorded
```

## API

| Member | What it does |
| --- | --- |
| `evaluate(cost)` | Judges a cost, then records it. Use it after a call |
| `check(cost)` | Judges an estimate without recording it. Use it before a call |
| `record(cost)` | Records without judging, for filling in past costs |
| `median`, `monthly_spend` | The current median, and the total recorded this month |
| `reset()` | Clears the history and the monthly total |

`evaluate` and `check` return a `Decision` with `allowed`, `trip`, `observed`, `cap`, `median` and `monthly_spend`. The [engineering reference](https://github.com/coreystevensdev/rolling-cost-cap/blob/main/README-engineering-reference.md#api) explains each field.

## Benchmarks

`evaluate` on one thread, Apple M1, CPython 3.14.2, best of five runs. Repeat it with `PYTHONPATH=src python bench.py`.

| Window | Calls per second | Time per call |
| --- | ---: | ---: |
| 50 (default) | 195,000 | 5.1 µs |
| 200 | 77,500 | 12.9 µs |
| 1,000 | 15,300 | 65.3 µs |

## Testing

57 tests run on Python 3.10 to 3.14 and cover every statement and branch. Mutation testing then plants small bugs in the code to see whether the tests notice. They caught 170 of 173, and the [other three](https://github.com/coreystevensdev/rolling-cost-cap/blob/main/README-engineering-reference.md#testing) make no difference with an ordinary clock. CI fails below 100% coverage or above three survivors.

## Known limitations

- Each process keeps its own count. Four workers can together spend four times the monthly budget, and a restart starts from zero.
- Costs that creep up slowly raise the median without being flagged. The fixed limits are the backstop, and both are optional.
- `evaluate` runs after the money is spent. `check` judges an estimate first but reserves nothing, so calls made at the same moment can pass the budget together.
- Every check sorts the window again. A window in the hundreds of thousands would need an incremental two-heap median.

[The full list](https://github.com/coreystevensdev/rolling-cost-cap/blob/main/README-engineering-reference.md#known-limitations) also covers the monthly reset and saving state.

## License

[MIT](https://github.com/coreystevensdev/rolling-cost-cap/blob/main/LICENSE)
