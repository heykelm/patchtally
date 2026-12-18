"""Pure metrics for PatchTally runs.

No dependency on ledger.py. All functions are pure and operate on in-memory
dataclasses built from journal/event data elsewhere.

Statuses: VERIFIED, PARTIAL, FALSE_DONE, REGRESSION, UNVERIFIABLE.
Costs are Decimal; an unknown cost stays None and never becomes zero.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Sequence

Status = Literal["VERIFIED", "PARTIAL", "FALSE_DONE", "REGRESSION", "UNVERIFIABLE"]
ALL_STATUSES: tuple[Status, ...] = (
    "VERIFIED",
    "PARTIAL",
    "FALSE_DONE",
    "REGRESSION",
    "UNVERIFIABLE",
)
ZERO = Decimal("0")


@dataclass(frozen=True)
class Attempt:
    id: str
    model: str
    status: Status
    api_cost_usd: Decimal | None
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Run:
    id: str
    task_id: str
    strategy: str
    attempts: tuple[Attempt, ...]


def attempts_to_verified(run: Run) -> int | None:
    """Rank (1-based) of the first VERIFIED attempt in a run, or None."""
    for index, attempt in enumerate(run.attempts, start=1):
        if attempt.status == "VERIFIED":
            return index
    return None


def first_pass_rate(runs: Sequence[Run]) -> dict[str, int | float | None]:
    """Share of eligible runs whose first attempt is VERIFIED.

    Eligible = closed runs with an evaluable first attempt. Returns numerator, denominator
    and the rate (None when no eligible run).
    """
    eligible = [run for run in runs if run.attempts and run.attempts[0].status != "UNVERIFIABLE"]
    numerator = sum(1 for run in eligible if run.attempts[0].status == "VERIFIED")
    denominator = len(eligible)
    rate: float | None = numerator / denominator if denominator else None
    return {"numerator": numerator, "denominator": denominator, "first_pass_rate": rate}


def cost_to_verified_usd(runs: Sequence[Run]) -> dict[str, Decimal | int | None]:
    """Include abandoned runs and stop each successful run at its first verification."""
    verified_count = 0
    total = ZERO
    known = True
    for run in runs:
        for attempt in run.attempts:
            if attempt.api_cost_usd is None:
                known = False
            else:
                total += attempt.api_cost_usd
            if attempt.status == "VERIFIED":
                verified_count += 1
                break
    return {
        "api_usd_total": total if known and any(r.attempts for r in runs) else None,
        "api_usd_per_verified": total / verified_count if known and verified_count else None,
        "verified_count": verified_count,
    }


def status_counts(runs: Sequence[Run]) -> dict[Status, int]:
    counts: dict[Status, int] = {status: 0 for status in ALL_STATUSES}
    for run in runs:
        for attempt in run.attempts:
            counts[attempt.status] += 1
    return counts


def _all_attempts(runs: Sequence[Run]) -> list[Attempt]:
    return [attempt for run in runs for attempt in run.attempts]


def false_done_rate(runs: Sequence[Run]) -> float | None:
    attempts = _all_attempts(runs)
    if not attempts:
        return None
    return sum(1 for attempt in attempts if attempt.status == "FALSE_DONE") / len(attempts)


def regression_rate(runs: Sequence[Run]) -> float | None:
    attempts = _all_attempts(runs)
    if not attempts:
        return None
    return sum(1 for attempt in attempts if attempt.status == "REGRESSION") / len(attempts)


def verified_rate(runs: Sequence[Run]) -> float | None:
    attempts = _all_attempts(runs)
    if not attempts:
        return None
    return sum(1 for attempt in attempts if attempt.status == "VERIFIED") / len(attempts)


def total_tokens(runs: Sequence[Run]) -> dict[str, int]:
    input_total = sum(attempt.input_tokens for attempt in _all_attempts(runs))
    output_total = sum(attempt.output_tokens for attempt in _all_attempts(runs))
    return {
        "input_tokens": input_total,
        "output_tokens": output_total,
        "total_tokens": input_total + output_total,
    }


def median_attempts_to_verified(runs: Sequence[Run]) -> float | None:
    values = sorted(
        rank for run in runs if (rank := attempts_to_verified(run)) is not None
    )
    if not values:
        return None
    mid = len(values) // 2
    if len(values) % 2 == 1:
        return float(values[mid])
    return (values[mid - 1] + values[mid]) / 2


def _new_model_bucket() -> dict:
    return {
        "attempts": 0,
        "verified": 0,
        "api_usd_total": ZERO,
        "api_usd_known": True,
    }


def by_model(runs: Sequence[Run]) -> dict[str, dict]:
    buckets: dict[str, dict] = {}
    for run in runs:
        for attempt in run.attempts:
            entry = buckets.setdefault(attempt.model, _new_model_bucket())
            entry["attempts"] += 1
            if attempt.status == "VERIFIED":
                entry["verified"] += 1
            if attempt.api_cost_usd is None:
                entry["api_usd_known"] = False
            else:
                entry["api_usd_total"] += attempt.api_cost_usd
    for entry in buckets.values():
        attempts = entry["attempts"]
        entry["verified_rate"] = entry["verified"] / attempts if attempts else None
        entry["api_usd_total"] = entry["api_usd_total"] if entry["api_usd_known"] else None
    return buckets


def _new_strategy_bucket() -> dict:
    return {
        "runs": 0,
        "verified_runs": 0,
        "attempts": 0,
        "verified": 0,
        "api_usd_total": ZERO,
        "api_usd_known": True,
    }


def by_strategy(runs: Sequence[Run]) -> dict[str, dict]:
    buckets: dict[str, dict] = {}
    for run in runs:
        entry = buckets.setdefault(run.strategy, _new_strategy_bucket())
        entry["runs"] += 1
        if any(attempt.status == "VERIFIED" for attempt in run.attempts):
            entry["verified_runs"] += 1
        for attempt in run.attempts:
            entry["attempts"] += 1
            if attempt.status == "VERIFIED":
                entry["verified"] += 1
            if attempt.api_cost_usd is None:
                entry["api_usd_known"] = False
            else:
                entry["api_usd_total"] += attempt.api_cost_usd
    for entry in buckets.values():
        attempts = entry["attempts"]
        entry["verified_rate"] = entry["verified"] / attempts if attempts else None
        entry["verified_run_rate"] = (
            entry["verified_runs"] / entry["runs"] if entry["runs"] else None
        )
        entry["api_usd_total"] = entry["api_usd_total"] if entry["api_usd_known"] else None
    return buckets
