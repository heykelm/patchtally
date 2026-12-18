"""Tests for src/patchtally/metrics.py using fictitious data."""

from decimal import Decimal

import pytest

from patchtally.metrics import (
    Attempt,
    Run,
    attempts_to_verified,
    by_model,
    by_strategy,
    cost_to_verified_usd,
    false_done_rate,
    first_pass_rate,
    median_attempts_to_verified,
    regression_rate,
    status_counts,
    total_tokens,
    verified_rate,
)


def _attempt(
    attempt_id: str,
    model: str,
    status: str,
    api_cost_usd: str | None = None,
    input_tokens: int = 1000,
    output_tokens: int = 500,
) -> Attempt:
    return Attempt(
        id=attempt_id,
        model=model,
        status=status,  # type: ignore[arg-type]
        api_cost_usd=Decimal(api_cost_usd) if api_cost_usd is not None else None,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _run(run_id: str, strategy: str, *attempts: Attempt) -> Run:
    return Run(id=run_id, task_id="task-1", strategy=strategy, attempts=attempts)


RUN_ECONOMY_2 = _run(
    "r1",
    "economy",
    _attempt("a1", "eco", "PARTIAL", "0.10"),
    _attempt("a2", "eco", "VERIFIED", "0.45"),
)
RUN_PREMIUM_1 = _run(
    "r2",
    "premium",
    _attempt("a3", "prem", "VERIFIED", "0.55"),
)
RUN_ECONOMY_FAIL = _run(
    "r3",
    "economy",
    _attempt("a4", "eco", "FALSE_DONE", "0.05"),
    _attempt("a5", "eco", "REGRESSION", "0.20"),
)
RUN_PREMIUM_UNVERIFIABLE = _run(
    "r4",
    "premium",
    _attempt("a6", "prem", "UNVERIFIABLE", "0.00"),
)
RUN_UNKNOWN_COST_VERIFIED = _run(
    "r5",
    "economy",
    _attempt("a7", "eco", "VERIFIED", None),
)

ALL_RUNS = [RUN_ECONOMY_2, RUN_PREMIUM_1, RUN_ECONOMY_FAIL, RUN_PREMIUM_UNVERIFIABLE]


class TestAttemptsToVerified:
    def test_first_verified_rank(self):
        assert attempts_to_verified(RUN_ECONOMY_2) == 2

    def test_first_attempt_verified(self):
        assert attempts_to_verified(RUN_PREMIUM_1) == 1

    def test_no_verified_returns_none(self):
        assert attempts_to_verified(RUN_ECONOMY_FAIL) is None
        assert attempts_to_verified(RUN_PREMIUM_UNVERIFIABLE) is None

    def test_empty_run_returns_none(self):
        assert attempts_to_verified(_run("r0", "economy")) is None


class TestFirstPassRate:
    def test_basic(self):
        result = first_pass_rate(ALL_RUNS)
        assert result == {"numerator": 1, "denominator": 3, "first_pass_rate": 1 / 3}

    def test_no_eligible_returns_none(self):
        assert first_pass_rate([]) == {
            "numerator": 0,
            "denominator": 0,
            "first_pass_rate": None,
        }

    def test_runs_without_attempts_excluded(self):
        result = first_pass_rate([_run("r0", "economy"), RUN_PREMIUM_1])
        assert result == {"numerator": 1, "denominator": 1, "first_pass_rate": 1.0}


class TestCostToVerifiedUsd:
    def test_failed_run_cost_included(self):
        result = cost_to_verified_usd([RUN_PREMIUM_1, RUN_ECONOMY_FAIL])
        assert result["api_usd_per_verified"] == Decimal("0.80")

    def test_unknown_failed_run_cost(self):
        failed = _run("r6", "economy", _attempt("a8", "eco", "PARTIAL"))
        result = cost_to_verified_usd([RUN_PREMIUM_1, failed])
        assert result["api_usd_per_verified"] is None

    def test_known_costs(self):
        result = cost_to_verified_usd([RUN_ECONOMY_2, RUN_PREMIUM_1])
        assert result["verified_count"] == 2
        assert result["api_usd_total"] == Decimal("1.10")
        assert result["api_usd_per_verified"] == Decimal("0.55")

    def test_no_verified(self):
        result = cost_to_verified_usd([RUN_ECONOMY_FAIL, RUN_PREMIUM_UNVERIFIABLE])
        assert result["verified_count"] == 0
        assert result["api_usd_total"] == Decimal("0.25")
        assert result["api_usd_per_verified"] is None

    def test_unknown_cost_never_becomes_zero(self):
        result = cost_to_verified_usd([RUN_UNKNOWN_COST_VERIFIED])
        assert result["verified_count"] == 1
        assert result["api_usd_total"] is None
        assert result["api_usd_per_verified"] is None

    def test_mixed_known_unknown_becomes_unknown(self):
        result = cost_to_verified_usd([RUN_PREMIUM_1, RUN_UNKNOWN_COST_VERIFIED])
        assert result["verified_count"] == 2
        assert result["api_usd_total"] is None
        assert result["api_usd_per_verified"] is None


class TestStatusCounts:
    def test_all_statuses(self):
        counts = status_counts(ALL_RUNS)
        assert counts["VERIFIED"] == 2
        assert counts["PARTIAL"] == 1
        assert counts["FALSE_DONE"] == 1
        assert counts["REGRESSION"] == 1
        assert counts["UNVERIFIABLE"] == 1


class TestRates:
    def test_false_done_rate(self):
        assert false_done_rate(ALL_RUNS) == 1 / 6

    def test_regression_rate(self):
        assert regression_rate(ALL_RUNS) == 1 / 6

    def test_verified_rate(self):
        assert verified_rate(ALL_RUNS) == 2 / 6

    def test_empty_returns_none(self):
        assert false_done_rate([]) is None
        assert regression_rate([]) is None
        assert verified_rate([]) is None


class TestTotalTokens:
    def test_totals(self):
        result = total_tokens(ALL_RUNS)
        assert result["input_tokens"] == 6000
        assert result["output_tokens"] == 3000
        assert result["total_tokens"] == 9000

    def test_empty(self):
        assert total_tokens([]) == {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


class TestMedianAttemptsToVerified:
    def test_median(self):
        assert median_attempts_to_verified([RUN_ECONOMY_2, RUN_PREMIUM_1]) == 1.5

    def test_single(self):
        assert median_attempts_to_verified([RUN_PREMIUM_1]) == 1.0

    def test_none_when_no_verified(self):
        assert median_attempts_to_verified([RUN_ECONOMY_FAIL]) is None
        assert median_attempts_to_verified([]) is None


class TestByModel:
    def test_grouping(self):
        result = by_model(ALL_RUNS)
        assert set(result) == {"eco", "prem"}
        eco = result["eco"]
        assert eco["attempts"] == 4
        assert eco["verified"] == 1
        assert eco["verified_rate"] == 0.25
        assert eco["api_usd_total"] == Decimal("0.80")
        prem = result["prem"]
        assert prem["attempts"] == 2
        assert prem["verified"] == 1
        assert prem["api_usd_total"] == Decimal("0.55")

    def test_unknown_cost_stays_none(self):
        result = by_model([RUN_UNKNOWN_COST_VERIFIED])
        assert result["eco"]["api_usd_total"] is None
        assert result["eco"]["verified_rate"] == 1.0


class TestByStrategy:
    def test_grouping(self):
        result = by_strategy(ALL_RUNS)
        assert set(result) == {"economy", "premium"}
        economy = result["economy"]
        assert economy["runs"] == 2
        assert economy["verified_runs"] == 1
        assert economy["attempts"] == 4
        assert economy["verified"] == 1
        premium = result["premium"]
        assert premium["runs"] == 2
        assert premium["verified_runs"] == 1
        assert premium["attempts"] == 2
        assert premium["verified"] == 1

    def test_unknown_cost_stays_none(self):
        result = by_strategy([RUN_UNKNOWN_COST_VERIFIED])
        assert result["economy"]["api_usd_total"] is None
