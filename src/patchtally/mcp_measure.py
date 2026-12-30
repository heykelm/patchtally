"""Read-only MCP measure tool over a local PatchTally ledger."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .ledger_adapter import (
    compute_comparison,
    compute_summary_metrics,
    default_ledger_path,
    events_to_runs,
    load_ledger,
)

MEASURE_TOOL: dict[str, Any] = {
    "name": "patchtally_measure",
    "description": (
        "Zero-token, read-only reliability and cost-to-verified summary from a "
        "local PatchTally JSONL ledger. Does not call a model or write events."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "ledger": {
                "type": "string",
                "description": "Path to a PatchTally JSONL ledger. Defaults to the current repo ledger.",
            },
            "task_id": {"type": "string", "description": "Optional task filter."},
            "run_id": {"type": "string", "description": "Optional run filter."},
            "by": {
                "type": "string",
                "enum": ["strategy", "model"],
                "description": "Optional comparison grouping.",
            },
        },
    },
}


def run_measure(args: dict[str, Any]) -> dict[str, Any]:
    """Return compact ledger metrics. Unknown costs stay null."""
    if not isinstance(args, dict):
        raise ValueError("invalid measure arguments")
    ledger_arg = args.get("ledger")
    if ledger_arg is None or ledger_arg == "":
        ledger_path = default_ledger_path()
    elif isinstance(ledger_arg, str):
        ledger_path = Path(ledger_arg)
    else:
        raise ValueError("ledger must be a string path")
    if not ledger_path.is_file():
        raise ValueError("ledger file not found")

    events, invalid = load_ledger(ledger_path)
    task_id = args.get("task_id")
    run_id = args.get("run_id")
    if task_id is not None and not isinstance(task_id, str):
        raise ValueError("task_id must be a string")
    if run_id is not None and not isinstance(run_id, str):
        raise ValueError("run_id must be a string")
    if task_id:
        events = [event for event in events if event.task_id == task_id]
    if run_id:
        events = [event for event in events if event.run_id == run_id]

    by = args.get("by")
    if by is not None and by not in ("strategy", "model"):
        raise ValueError("by must be strategy or model")

    if not events:
        payload: dict[str, Any] = {
            "status": "EMPTY",
            "tokens_used": 0,
            "runs": 0,
            "attempts": 0,
            "verified_runs": 0,
            "false_done_rate": None,
            "verified_rate": None,
            "first_pass_rate": None,
            "cost_to_verified_usd": None,
            "invalid_lines": len(invalid),
        }
        if by:
            payload["comparison"] = {}
        return payload

    runs, meta = events_to_runs(events)
    metrics = compute_summary_metrics(runs, meta)
    first = metrics["first_pass_rate"]
    payload = {
        "status": "OK",
        "tokens_used": 0,
        "runs": metrics["runs"],
        "attempts": metrics["attempts"],
        "verified_runs": metrics["verified_runs"],
        "false_done_rate": metrics["false_done_rate"],
        "verified_rate": metrics["verified_rate"],
        "first_pass_rate": first["first_pass_rate"] if isinstance(first, dict) else first,
        "cost_to_verified_usd": metrics["cost"]["api_usd_per_verified_readme"],
        "invalid_lines": len(invalid),
    }
    if by:
        payload["comparison"] = compute_comparison(runs, events, by=by)
    return payload
