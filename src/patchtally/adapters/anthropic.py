"""Anthropic Messages API usage adapter."""
from __future__ import annotations

from typing import Any

from ..ledger import LedgerEvent, TokenUsage
from .base import ConvertDefaults, build_event, extract_cost, parse_timestamp, tokens


def parse_anthropic_record(
    record: dict[str, Any],
    line_number: int,
    defaults: ConvertDefaults,
) -> LedgerEvent:
    usage_raw = record.get("usage")
    if not isinstance(usage_raw, dict):
        raise ValueError("missing Anthropic usage object")
    if "input_tokens" not in usage_raw and "output_tokens" not in usage_raw:
        raise ValueError("unrecognized Anthropic usage fields")

    # In Anthropic Messages API, input_tokens is non-cached; cache_read_input_tokens
    # is cached input; cache_creation_input_tokens is non-cached cache write.
    non_cached_in = tokens(usage_raw.get("input_tokens", 0)) + tokens(
        usage_raw.get("cache_creation_input_tokens", 0)
    )
    cached_tok = tokens(usage_raw.get("cache_read_input_tokens", 0))
    out_tok = tokens(usage_raw.get("output_tokens", 0))

    ts = parse_timestamp(record.get("timestamp") or record.get("created_at"))
    api_cost, cost_source, currency = extract_cost(record)

    return build_event(
        provider="anthropic",
        line_number=line_number,
        raw_id=record.get("id") or record.get("message_id"),
        task_id=record.get("task_id") or defaults.task_id,
        run_id=record.get("run_id") or defaults.run_id,
        attempt_id=record.get("attempt_id") or defaults.attempt_id,
        agent=record.get("agent") or defaults.agent,
        model=record.get("model") or defaults.model,
        timestamp=ts,
        usage=TokenUsage(
            input_tokens=non_cached_in,
            cached_input_tokens=cached_tok,
            output_tokens=out_tok,
        ),
        role=record.get("role"),
        api_cost=api_cost,
        cost_source=cost_source,
        currency=currency,
        session_total=record.get("session_total", False),
    )
