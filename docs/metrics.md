# Metrics & Cost Accounting

## Core Metrics

- **Attempts to Verified**: 1-based rank of the first `VERIFIED` attempt in a run (`null` if no attempt was verified). Aggregated across a strategy using the median of verified runs.
- **First Pass Rate**: Evaluable runs whose first attempt is `VERIFIED`, divided by all evaluable runs (runs with `UNVERIFIABLE` first attempts or zero attempts are excluded from the denominator and reported separately).
- **Verified Run Rate (Final Success Rate)**: Runs that eventually reached `VERIFIED` divided by total runs.
- **False Done Rate / Regression Rate / Verified Rate**: Counts of `FALSE_DONE`, `REGRESSION`, or `VERIFIED` attempts divided by total attempts.
- **API Cost per Verified Run**: Total `Decimal` API cost across **all** runs in the group (failures and abandoned attempts included) divided by the number of verified runs. Note: `metrics.cost_to_verified_usd()` includes abandoned runs. The adapter exposes both (`api_usd_per_verified_readme` and `api_usd_per_verified_runs_only`).

## Cost Provenance & Deduplication

- **`actual`**: Explicitly billed API cost (`Decimal`).
- **`estimated`**: Estimated cost (`Decimal`).
- **`unknown`**: Missing cost (`null` / `None`). Unknown costs are never coerced to `0`; any aggregate containing an unknown cost event reports `null` (`N/A`) for total cost.
- **Currencies**: Mixed currencies cannot be summed and raise an error.
- **Deduplication**: Events are deduplicated by `event_id`. Summary events with `session_total: true` are ignored whenever granular events exist for the same `(task_id, run_id, attempt_id)`.

## Statistical Limits

Small task counts (e.g., 5–30 tasks) show directional trade-offs only. Do not generalize rates from small samples or single-run observations.
