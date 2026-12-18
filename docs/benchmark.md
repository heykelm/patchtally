# Synthetic Benchmark

> **Important:** All benchmark data in `examples/benchmark/` is **100% synthetic** (fictitious models `economy-model` and `premium-model`, fixed seed `42`). These numbers do not represent real-world performance of any commercial provider.

## Dataset Summary

- **30 tasks**: 10 bug fixes, 10 features, 5 refactorings, 5 test fixes.
- **4 strategies**: `economy_only`, `premium_only`, `economy_then_premium`, `economy_with_premium_review`.
- **120 runs**, **168 attempts**, **368 events**.
- **111 verified runs** (`92.5%` overall final success rate).
- **77 first-pass successes out of 119 evaluable first attempts** (`1` run excluded due to `UNVERIFIABLE` first attempt).
- **30 `FALSE_DONE`**, **8 `REGRESSION`**, **1,213,081 total tokens**, **3 unknown-cost events** (preserving `null` totals).

## Reproduce Locally (Offline)

```bash
python -m examples.benchmark.generate
patchtally import examples/benchmark/events.jsonl --strict --ledger /tmp/bench.jsonl
python -m examples.benchmark.generate_html_demo
```
