import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from patchtally.ledger import Ledger, LedgerEvent, TokenUsage
from patchtally.mcp_measure import run_measure
from patchtally.mcp_server import handle_request


def _event(
    event_id: str,
    *,
    cost: Decimal | None,
    status: str = "VERIFIED",
    attempt_id: str = "a1",
    run_id: str = "t1__economy",
) -> LedgerEvent:
    return LedgerEvent(
        event_id=event_id,
        task_id="t1",
        run_id=run_id,
        attempt_id=attempt_id,
        timestamp=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
        role="verification",
        agent="agent-a",
        model="economy",
        usage=TokenUsage(input_tokens=10, output_tokens=4),
        api_cost=cost,
        cost_source="unknown" if cost is None else "actual",
        status=status,
        event_kind="verification",
    )


def test_measure_missing_ledger_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="ledger file not found"):
        run_measure({"ledger": str(tmp_path / "missing.jsonl")})


def test_measure_empty_ledger(tmp_path: Path) -> None:
    ledger = tmp_path / "events.jsonl"
    ledger.write_text("", encoding="utf-8")
    data = run_measure({"ledger": str(ledger)})
    assert data["status"] == "EMPTY"
    assert data["tokens_used"] == 0
    assert data["cost_to_verified_usd"] is None


def test_measure_verified_and_unknown_cost(tmp_path: Path) -> None:
    ledger = tmp_path / "events.jsonl"
    store = Ledger(ledger)
    store.append(_event("e1", cost=Decimal("0.10"), attempt_id="a1", run_id="run-ok"))
    store.append(_event("e2", cost=None, status="FALSE_DONE", attempt_id="a2", run_id="run-bad"))
    data = run_measure({"ledger": str(ledger)})
    assert data["status"] == "OK"
    assert data["tokens_used"] == 0
    assert data["verified_runs"] >= 1
    unknown = run_measure({"ledger": str(ledger), "run_id": "missing"})
    assert unknown["status"] == "EMPTY"

    only_unknown = tmp_path / "unknown.jsonl"
    Ledger(only_unknown).append(_event("e3", cost=None))
    unknown_cost = run_measure({"ledger": str(only_unknown)})
    assert unknown_cost["cost_to_verified_usd"] is None


def test_mcp_measure_tool_roundtrip(tmp_path: Path) -> None:
    ledger = tmp_path / "events.jsonl"
    Ledger(ledger).append(_event("e1", cost=Decimal("0.25")))
    listed = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = [tool["name"] for tool in listed["result"]["tools"]]
    assert names == ["patchtally_scan", "patchtally_verify", "patchtally_measure"]
    result = handle_request({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "patchtally_measure", "arguments": {"ledger": str(ledger)}},
    })
    payload = json.loads(result["result"]["content"][0]["text"])
    assert payload["status"] == "OK"
    assert payload["tokens_used"] == 0
    assert payload["verified_runs"] >= 1
