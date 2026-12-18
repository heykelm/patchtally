"""OpenAI Chat Completions and Responses API usage adapter."""
from __future__ import annotations

from typing import Any

from ..ledger import LedgerEvent, TokenUsage
from .base import ConvertDefaults, build_event, extract_cost, parse_timestamp, tokens


def parse_openai_record(
    record: dict[str, Any],
    line_number: int,
    defaults: ConvertDefaults,
) -> LedgerEvent:
    usage_raw = record.get("usage")
    if not isinstance(usage_raw, dict):
        raise ValueError("missing OpenAI usage object")

    # Supports both Chat Completions (prompt_tokens/completion_tokens)
    # and Responses API (input_tokens/output_tokens).
    if "input_tokens" in usage_raw or "output_tokens" in usage_raw:
        total_in = tokens(usage_raw.get("input_tokens", 0))
        out_tok = tokens(usage_raw.get("output_tokens", 0))
        details = usage_raw.get("input_tokens_details") or {}
    elif "prompt_tokens" in usage_raw or "completion_tokens" in usage_raw:
        total_in = tokens(usage_raw.get("prompt_tokens", 0))
        out_tok = tokens(usage_raw.get("completion_tokens", 0))
        details = usage_raw.get("prompt_tokens_details") or {}
    else:
        raise ValueError("unrecognized OpenAI usage fields")

    if not isinstance(details, dict):
        raise ValueError("invalid token details")
    cached_tok = tokens(details.get("cached_tokens", 0))
    if cached_tok > total_in:
        raise ValueError("cached tokens exceed total input")
    non_cached_in = total_in - cached_tok

    ts = parse_timestamp(
        record.get("timestamp") or record.get("created_at") or record.get("created")
    )
    api_cost, cost_source, currency = extract_cost(record)

    return build_event(
        provider="openai",
        line_number=line_number,
        raw_id=record.get("id") or record.get("response_id"),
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
