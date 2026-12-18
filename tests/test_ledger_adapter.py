from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from patchtally.ledger import LedgerEvent, TokenUsage
from patchtally.ledger_adapter import (
    compute_comparison,
    compute_summary_metrics,
    events_to_runs,
    load_strategy_manifest,
)


def _evt(
    event_id: str,
    *,
    task_id: str = "t1",
    run_id: str = "t1__economy_only",
    attempt_id: str = "a1",
    role: str = "implementation",
    model: str = "economy-model",
    input_tokens: int = 100,
    cached_input_tokens: int = 20,
    output_tokens: int = 30,
    api_cost: Decimal | None = Decimal("0.05"),
    cost_source: str = "actual",
    currency: str = "USD",
    session_total: bool = False,
    status: str | None = None,
) -> LedgerEvent:
    return LedgerEvent(
        event_id=event_id,
        task_id=task_id,
        run_id=run_id,
        attempt_id=attempt_id,
        timestamp=datetime(2026, 1, 15, 9, 0, tzinfo=timezone.utc),
        role=role,  # type: ignore[arg-type]
        agent="agent-a",
        model=model,
        usage=TokenUsage(
            input_tokens=input_tokens,
            cached_input_tokens=cached_input_tokens,
            output_tokens=output_tokens,
        ),
        api_cost=api_cost,
        cost_source=cost_source,  # type: ignore[arg-type]
        currency=currency,
        session_total=session_total,
        status=status,
    )


def test_events_to_runs_avoids_session_total_double_count() -> None:
    events = [
        _evt("e1", role="implementation", api_cost=Decimal("0.10")),
        _evt("e2", role="verification", api_cost=Decimal("0.02"), status="VERIFIED"),
        _evt(
            "e-sess",
            role="implementation",
            api_cost=Decimal("0.12"),
            session_total=True,
            status="VERIFIED",
        ),
    ]
    runs, meta = events_to_runs(events)
    assert len(runs) == 1
    assert runs[0].strategy == "economy_only"
    assert len(runs[0].attempts) == 1
    assert runs[0].attempts[0].api_cost_usd == Decimal("0.12")
    assert meta["events_count"] == 2
    assert meta["actual_api_cost"] == "0.12"
    assert meta["estimated_api_cost"] is None


def test_unknown_cost_stays_none_and_distinguishes_actual_estimated() -> None:
    events = [
        _evt("e1", attempt_id="a1", api_cost=Decimal("0.10"), cost_source="actual", status="PARTIAL"),
        _evt("e2", attempt_id="a2", api_cost=Decimal("0.20"), cost_source="estimated", status="VERIFIED"),
        _evt("e3", run_id="t1__premium_only", attempt_id="a3", api_cost=None, cost_source="unknown", status="VERIFIED"),
    ]
    runs, meta = events_to_runs(events)
    summary = compute_summary_metrics(runs, meta)

    assert meta["actual_api_cost"] == "0.10"
    assert meta["estimated_api_cost"] == "0.20"
    assert meta["has_unknown_cost"] is True
    assert summary["cost"]["api_usd_all_runs"] is None
    assert summary["cost"]["api_usd_per_verified_readme"] is None
    assert summary["cost"]["api_usd_per_verified_runs_only"] is None


def test_mixed_currencies_raise_error() -> None:
    events = [
        _evt("e1", currency="USD", status="VERIFIED"),
        _evt("e2", run_id="t1__other", currency="EUR", status="VERIFIED"),
    ]
    with pytest.raises(ValueError, match="mixed currencies"):
        events_to_runs(events)


def test_unclassified_attempts_not_invented_and_strategy_manifest(tmp_path: Path) -> None:
    manifest_file = tmp_path / "manifest.json"
    manifest_file.write_text('{"run-plain": "custom_strat"}', encoding="utf-8")
    manifest = load_strategy_manifest(manifest_file)

    events = [
        _evt("e1", run_id="run-plain", attempt_id="a1", status=None),
        _evt("e2", run_id="run-plain", attempt_id="a2", status="VERIFIED"),
        _evt("e3", run_id="no-suffix", attempt_id="a3", status="PARTIAL"),
    ]
    runs, meta = events_to_runs(events, manifest=manifest)
    assert meta["skipped_unclassified_attempts"] == 1
    assert [r.strategy for r in runs] == ["custom_strat", "unknown"]


def test_compute_comparison_by_strategy_and_model() -> None:
    events = [
        _evt("e1", run_id="t1__eco", model="economy-model", api_cost=Decimal("0.10"), status="FALSE_DONE"),
        _evt("e2", run_id="t1__prem", model="premium-model", api_cost=Decimal("0.50"), status="VERIFIED"),
    ]
    runs, _ = events_to_runs(events)

    by_strat = compute_comparison(runs, events, by="strategy")
    assert by_strat["eco"]["false_done_rate"] == 1.0
    assert by_strat["prem"]["verified_run_rate"] == 1.0
    assert by_strat["prem"]["cost"]["api_usd_per_verified_readme"] == "0.500000"

    by_mod = compute_comparison(runs, events, by="model")
    assert by_mod["economy-model"]["false_done_rate"] == 1.0
    assert by_mod["premium-model"]["verified_rate"] == 1.0
    assert by_mod["premium-model"]["api_usd_total"] == "0.50"


def test_attempt_order_by_timestamp():
    first = _evt("e1", attempt_id="a1", status="PARTIAL")
    second = _evt("e2", attempt_id="a2", status="VERIFIED")
    second.timestamp = second.timestamp.replace(hour=10)
    runs, meta = events_to_runs([second, first])
    summary = compute_summary_metrics(runs, meta)
    assert summary["first_pass_rate"]["numerator"] == 0
    assert summary["attempts_to_verified_median"] == 2


def test_non_usd_amount_not_exported_as_dollars():
    events = [_evt("e1", currency="EUR", status="VERIFIED")]
    runs, meta = events_to_runs(events)
    cost = compute_summary_metrics(runs, meta)["cost"]
    assert cost["currency"] == "EUR" and cost["actual_api_cost"] == "0.05"
    assert cost["api_usd_all_runs"] is None
    assert compute_comparison(runs, events, by="model")["economy-model"]["api_usd_total"] is None


def test_review_only_model_keeps_own_cost_and_no_verdict():
    events = [_evt("e1", status="VERIFIED"),
              _evt("e2", role="review", model="reviewer", api_cost=Decimal("0.12"))]
    runs, _ = events_to_runs(events)
    groups = compute_comparison(runs, events, by="model")
    assert groups["reviewer"]["verified_rate"] is None
    assert groups["reviewer"]["api_usd_total"] == "0.12"
    assert groups["economy-model"]["api_usd_total"] == "0.05"
