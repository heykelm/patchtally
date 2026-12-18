"""Google Gemini GenerateContentResponse usageMetadata adapter."""
from __future__ import annotations

from typing import Any

from ..ledger import LedgerEvent, TokenUsage
from .base import ConvertDefaults, build_event, extract_cost, parse_timestamp, tokens


def parse_gemini_record(
    record: dict[str, Any],
    line_number: int,
    defaults: ConvertDefaults,
) -> LedgerEvent:
    usage_raw = record.get("usageMetadata")
    if not isinstance(usage_raw, dict):
        raise ValueError("missing Gemini usageMetadata object")
    if "promptTokenCount" not in usage_raw and "candidatesTokenCount" not in usage_raw:
        raise ValueError("unrecognized Gemini usageMetadata fields")

    total_prompt = tokens(usage_raw.get("promptTokenCount", 0))
    cached_tok = tokens(usage_raw.get("cachedContentTokenCount", 0))
    if cached_tok > total_prompt:
        raise ValueError("cached tokens exceed total input")
    non_cached_in = total_prompt - cached_tok
    non_cached_in += tokens(usage_raw.get("toolUsePromptTokenCount", 0))
    out_tok = tokens(usage_raw.get("candidatesTokenCount", 0)) + tokens(
        usage_raw.get("thoughtsTokenCount", 0)
    )

    ts = parse_timestamp(record.get("timestamp") or record.get("createTime"))
    api_cost, cost_source, currency = extract_cost(record)

    return build_event(
        provider="gemini",
        line_number=line_number,
        raw_id=record.get("responseId") or record.get("id"),
        task_id=record.get("task_id") or defaults.task_id,
        run_id=record.get("run_id") or defaults.run_id,
        attempt_id=record.get("attempt_id") or defaults.attempt_id,
        agent=record.get("agent") or defaults.agent,
        model=record.get("modelVersion") or record.get("model") or defaults.model,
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
