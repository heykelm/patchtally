import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from patchtally.ledger import (
    Ledger,
    LedgerEvent,
    TokenUsage,
    summarize_costs,
)


def _make_event(
    event_id: str = "evt-1",
    *,
    task_id: str = "parse-leap-day",
    run_id: str = "run-1",
    attempt_id: str = "att-1",
    agent: str = "agent-a",
    model: str = "economy",
    role: str = "implementation",
    input_tokens: int = 1000,
    cached_input_tokens: int = 200,
    output_tokens: int = 300,
    api_cost: Decimal | None = Decimal("0.10"),
    cost_source: str = "actual",
    currency: str = "USD",
    session_total: bool = False,
) -> LedgerEvent:
    return LedgerEvent(
        event_id=event_id,
        task_id=task_id,
        run_id=run_id,
        attempt_id=attempt_id,
        timestamp=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
        role=role,
        agent=agent,
        model=model,
        usage=TokenUsage(
            input_tokens=input_tokens,
            cached_input_tokens=cached_input_tokens,
            output_tokens=output_tokens,
        ),
        api_cost=api_cost,
        cost_source=cost_source,
        currency=currency,
        session_total=session_total,
    )


def test_append_only_jsonl_and_deduplication_by_event_id(tmp_path: Path) -> None:
    ledger_path = tmp_path / "nested" / "ledger.jsonl"
    ledger = Ledger(ledger_path)

    evt1 = _make_event("evt-1", api_cost=Decimal("0.10"), cost_source="actual")
    evt2 = _make_event("evt-2", api_cost=Decimal("0.20"), cost_source="actual")

    assert ledger.append(evt1) is True
    first_snapshot = ledger_path.read_text(encoding="utf-8")

    # Duplicate event_id must not be appended or rewrite existing file
    assert ledger.append(evt1) is False
    assert ledger_path.read_text(encoding="utf-8") == first_snapshot

    assert ledger.append(evt2) is True
    lines = ledger_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0] == first_snapshot.rstrip("\n")

    events, invalid = ledger.read_events()
    assert invalid == []
    assert [e.event_id for e in events] == ["evt-1", "evt-2"]


def test_record_attempt_by_task_and_agent(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")

    assert ledger.record_attempt(
        event_id="e1",
        task_id="task-1",
        run_id="r1",
        attempt_id="a1",
        agent="claude-code",
        model="economy",
        role="implementation",
        input_tokens=10000,
        cached_input_tokens=2000,
        output_tokens=1500,
        api_cost=Decimal("0.10"),
        cost_source="estimated",
        status="FALSE_DONE",
    )
    assert ledger.record_attempt(
        event_id="e2",
        task_id="task-1",
        run_id="r1",
        attempt_id="a2",
        agent="codex",
        model="premium",
        role="fix",
        input_tokens=30000,
        cached_input_tokens=0,
        output_tokens=4500,
        api_cost=Decimal("0.45"),
        cost_source="actual",
        status="VERIFIED",
    )

    attempts = ledger.summarize_task("task-1")
    assert len(attempts) == 2
    assert attempts[0].agent == "claude-code"
    assert attempts[0].cost.estimated_api_cost == Decimal("0.10")
    assert attempts[0].cost.actual_api_cost is None
    assert attempts[1].agent == "codex"
    assert attempts[1].cost.actual_api_cost == Decimal("0.45")

    by_agent = ledger.summarize_by_agent("task-1")
    assert set(by_agent) == {"claude-code", "codex"}
    assert by_agent["claude-code"].input_tokens == 10000
    assert by_agent["claude-code"].cached_input_tokens == 2000
    assert by_agent["codex"].output_tokens == 4500


def test_import_jsonl_generic_and_reimport_without_duplicates(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    source = tmp_path / "external.jsonl"

    rows = [
        {
            "event_id": "imp-1",
            "task_id": "t1",
            "run_id": "r1",
            "attempt_id": "a1",
            "timestamp": "2026-12-18T10:00:00Z",
            "role": "implementation",
            "agent": "agent-x",
            "model": "m1",
            "usage": {"input_tokens": 500, "cached_input_tokens": 100, "output_tokens": 50},
            "api_cost": "0.10",
            "currency": "USD",
            "cost_source": "actual",
        },
        {
            "event_id": "imp-2",
            "task_id": "t1",
            "run_id": "r1",
            "attempt_id": "a1",
            "timestamp": "2026-12-18T10:05:00Z",
            "role": "review",
            "agent": "agent-x",
            "model": "m1",
            "usage": {"input_tokens": 300, "cached_input_tokens": 0, "output_tokens": 40},
            "api_cost": "0.20",
            "currency": "USD",
            "cost_source": "actual",
        },
        # Duplicate inside the same import file
        {
            "event_id": "imp-1",
            "task_id": "t1",
            "run_id": "r1",
            "attempt_id": "a1",
            "timestamp": "2026-12-18T10:00:00Z",
            "role": "implementation",
            "agent": "agent-x",
            "model": "m1",
            "usage": {"input_tokens": 500, "cached_input_tokens": 100, "output_tokens": 50},
            "api_cost": "0.10",
            "currency": "USD",
            "cost_source": "actual",
        },
    ]
    source.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    first = ledger.import_jsonl(source)
    assert first.imported == 2
    assert first.duplicates == 1
    assert first.invalid == []

    # Re-importing the exact same file yields 0 new events
    second = ledger.import_jsonl(source)
    assert second.imported == 0
    assert second.duplicates == 3
    assert second.invalid == []


def test_decimal_precision_and_float_rejection() -> None:
    e1 = _make_event("d1", api_cost=Decimal("0.10"), cost_source="actual")
    e2 = _make_event("d2", api_cost=Decimal("0.20"), cost_source="actual")
    summary = summarize_costs([e1, e2])

    assert summary.actual_api_cost == Decimal("0.30")
    assert summary.known_api_cost == Decimal("0.30")
    assert summary.cost_source == "actual"
    assert summary.has_unknown_cost is False

    with pytest.raises(ValidationError):
        LedgerEvent(
            event_id="bad-float",
            task_id="t1",
            run_id="r1",
            attempt_id="a1",
            timestamp=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
            agent="a",
            model="m",
            api_cost=0.1,  # type: ignore[arg-type]
            cost_source="actual",
        )


def test_cost_provenance_actual_estimated_unknown_and_mixed() -> None:
    # Unknown cost must have api_cost=None, never 0
    with pytest.raises(ValidationError):
        _make_event("bad-unknown", api_cost=Decimal("0"), cost_source="unknown")

    # Actual/estimated cost must provide api_cost
    with pytest.raises(ValidationError):
        _make_event("bad-actual", api_cost=None, cost_source="actual")

    unknown_evt = _make_event("u1", api_cost=None, cost_source="unknown")
    unknown_summary = summarize_costs([unknown_evt])
    assert unknown_summary.actual_api_cost is None
    assert unknown_summary.estimated_api_cost is None
    assert unknown_summary.known_api_cost is None
    assert unknown_summary.has_unknown_cost is True
    assert unknown_summary.cost_source == "unknown"

    actual_evt = _make_event("a1", api_cost=Decimal("0.15"), cost_source="actual")
    estimated_evt = _make_event("e1", api_cost=Decimal("0.25"), cost_source="estimated")

    mixed_known = summarize_costs([actual_evt, estimated_evt])
    assert mixed_known.actual_api_cost == Decimal("0.15")
    assert mixed_known.estimated_api_cost == Decimal("0.25")
    assert mixed_known.known_api_cost == Decimal("0.40")
    assert mixed_known.has_unknown_cost is False
    assert mixed_known.cost_source == "estimated"

    mixed_with_unknown = summarize_costs([actual_evt, unknown_evt])
    assert mixed_with_unknown.actual_api_cost == Decimal("0.15")
    assert mixed_with_unknown.known_api_cost == Decimal("0.15")
    assert mixed_with_unknown.has_unknown_cost is True
    assert mixed_with_unknown.cost_source == "unknown"


def test_session_total_not_double_counted_when_granular_events_exist() -> None:
    call_1 = _make_event(
        "c1", input_tokens=100, cached_input_tokens=0, output_tokens=20,
        api_cost=Decimal("0.05"), cost_source="actual",
    )
    call_2 = _make_event(
        "c2", input_tokens=200, cached_input_tokens=50, output_tokens=30,
        api_cost=Decimal("0.10"), cost_source="actual",
    )
    session_summary_evt = _make_event(
        "sess-1", input_tokens=300, cached_input_tokens=50, output_tokens=50,
        api_cost=Decimal("0.15"), cost_source="actual", session_total=True,
    )

    summary = summarize_costs([call_1, call_2, session_summary_evt])
    assert summary.input_tokens == 300
    assert summary.cached_input_tokens == 50
    assert summary.output_tokens == 50
    assert summary.actual_api_cost == Decimal("0.15")

    # When only session_total exists for an attempt, it IS counted
    only_session = summarize_costs([session_summary_evt])
    assert only_session.actual_api_cost == Decimal("0.15")


def test_mixed_currencies_raise_error() -> None:
    usd = _make_event("c-usd", api_cost=Decimal("1.00"), cost_source="actual", currency="USD")
    eur = _make_event("c-eur", api_cost=Decimal("1.00"), cost_source="actual", currency="EUR")
    with pytest.raises(ValueError, match="mixed currencies"):
        summarize_costs([usd, eur])


def test_token_usage_validation_and_totals() -> None:
    usage = TokenUsage(input_tokens=1200, cached_input_tokens=300, output_tokens=500)
    assert usage.total_input_tokens == 1500
    assert usage.total_tokens == 2000

    with pytest.raises(ValidationError):
        TokenUsage(input_tokens=-1)


def test_invalid_lines_handling_tolerant_and_strict(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    source = tmp_path / "dirty.jsonl"

    valid_row = json.dumps({
        "event_id": "ok-1",
        "task_id": "t1",
        "run_id": "r1",
        "attempt_id": "a1",
        "timestamp": "2026-12-18T12:00:00Z",
        "agent": "agent-a",
        "model": "m1",
        "usage": {"input_tokens": 10, "output_tokens": 5},
        "cost_source": "unknown",
    })
    source.write_text(
        "\n"
        "{not valid json\n"
        "[1, 2, 3]\n"
        + json.dumps({"event_id": "missing-fields"}) + "\n"
        + valid_row + "\n",
        encoding="utf-8",
    )

    result = ledger.import_jsonl(source, strict=False)
    assert result.imported == 1
    assert result.duplicates == 0
    assert [err.line_number for err in result.invalid] == [2, 3, 4]

    events, read_invalid = ledger.read_events()
    assert read_invalid == []
    assert [e.event_id for e in events] == ["ok-1"]

    with pytest.raises(ValueError, match="invalid import line 2"):
        ledger.import_jsonl(source, strict=True)

    # Direct corruption in ledger file is handled by read_events(strict=False / strict=True)
    with ledger.path.open("a", encoding="utf-8") as handle:
        handle.write("corrupted line\n")

    valid_events, ledger_invalid = ledger.read_events(strict=False)
    assert [e.event_id for e in valid_events] == ["ok-1"]
    assert len(ledger_invalid) == 1
    assert ledger_invalid[0].line_number == 2

    with pytest.raises(ValueError, match="invalid ledger line 2"):
        ledger.read_events(strict=True)
