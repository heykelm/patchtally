"""Generic normalized AI usage log adapter."""
from __future__ import annotations

from typing import Any

from ..ledger import LedgerEvent, TokenUsage
from .base import ConvertDefaults, build_event, extract_cost, parse_timestamp, tokens


def parse_generic_record(
    record: dict[str, Any],
    line_number: int,
    defaults: ConvertDefaults,
) -> LedgerEvent:
    usage_raw = record.get("usage")
    if isinstance(usage_raw, dict) and any(k in usage_raw for k in ("input_tokens", "cached_input_tokens", "output_tokens")):
        in_tok = tokens(usage_raw.get("input_tokens", 0))
        cached_tok = tokens(usage_raw.get("cached_input_tokens", 0))
        out_tok = tokens(usage_raw.get("output_tokens", 0))
    elif any(k in record for k in ("input_tokens", "output_tokens", "cached_input_tokens")):
        in_tok = tokens(record.get("input_tokens", 0))
        cached_tok = tokens(record.get("cached_input_tokens", 0))
        out_tok = tokens(record.get("output_tokens", 0))
    else:
        raise ValueError("missing token usage fields")

    ts = parse_timestamp(record.get("timestamp") or record.get("created_at"))
    api_cost, cost_source, currency = extract_cost(record)

    return build_event(
        provider="generic",
        line_number=line_number,
        raw_id=record.get("event_id") or record.get("id"),
        task_id=record.get("task_id") or defaults.task_id,
        run_id=record.get("run_id") or defaults.run_id,
        attempt_id=record.get("attempt_id") or defaults.attempt_id,
        agent=record.get("agent") or defaults.agent,
        model=record.get("model") or defaults.model,
        timestamp=ts,
        usage=TokenUsage(
            input_tokens=in_tok,
            cached_input_tokens=cached_tok,
            output_tokens=out_tok,
        ),
        role=record.get("role"),
        api_cost=api_cost,
        cost_source=cost_source,
        currency=currency,
        session_total=record.get("session_total", False),
    )
