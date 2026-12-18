from decimal import Decimal
from pathlib import Path

import pytest

from patchtally.adapters import (
    ADAPTERS,
    ConvertDefaults,
    convert_records,
    parse_anthropic_record,
    parse_gemini_record,
    parse_generic_record,
    parse_openai_record,
)
from patchtally.ledger import LedgerEvent

EX_DIR = Path(__file__).resolve().parent.parent / "examples" / "adapters"
DEFAULTS = ConvertDefaults(task_id="t1", run_id="r1", attempt_id="a1", agent="tester")


@pytest.mark.parametrize(
    "provider,filename,expected_counts",
    [
        ("openai", "openai.jsonl", [(1000, 500, 250), (600, 200, 120)]),
        ("anthropic", "anthropic.jsonl", [(1000, 400, 180), (600, 0, 110)]),
        ("gemini", "gemini.jsonl", [(900, 300, 250), (700, 0, 140)]),
        ("generic", "generic.jsonl", [(1000, 200, 150), (400, 0, 90)]),
    ],
)
def test_provider_examples_convert_with_cache_and_no_invented_verdict(
    provider: str,
    filename: str,
    expected_counts: list[tuple[int, int, int]],
) -> None:
    result = convert_records(EX_DIR / filename, ADAPTERS[provider], DEFAULTS, strict=True)
    assert result.invalid == []
    assert result.duplicates == 0
    assert len(result.events) == 2
    for evt, (inp, cached, out) in zip(result.events, expected_counts):
        assert isinstance(evt, LedgerEvent)
        assert evt.status is None
        assert evt.usage.input_tokens == inp
        assert evt.usage.cached_input_tokens == cached
        assert evt.usage.output_tokens == out


def test_unknown_cost_and_decimal_precision(tmp_path: Path) -> None:
    src = tmp_path / "oa.jsonl"
    src.write_text(
        '{"id":"o1","created":1768467600,"model":"m","usage":{"input_tokens":10,"output_tokens":5}}\n'
        '{"id":"o2","created":1768467601,"model":"m","usage":{"input_tokens":10,"output_tokens":5},"cost":"0.123456789","cost_source":"actual"}\n',
        encoding="utf-8",
    )
    res = convert_records(src, parse_openai_record, DEFAULTS, strict=True)
    assert res.events[0].api_cost is None
    assert res.events[0].cost_source == "unknown"
    assert res.events[1].api_cost == Decimal("0.123456789")
    assert res.events[1].cost_source == "actual"


def test_privacy_drops_prompts_responses_and_secrets(tmp_path: Path) -> None:
    src = tmp_path / "secret.jsonl"
    src.write_text(
        '{"id":"s1","created_at":"2026-01-15T09:00:00Z","model":"m","prompt":"SECRET_PROMPT","completion":"SECRET_RESP","api_key":"sk-secret","usage":{"input_tokens":10,"output_tokens":5}}\n',
        encoding="utf-8",
    )
    res = convert_records(src, parse_anthropic_record, DEFAULTS, strict=True)
    dumped = res.events[0].model_dump_json()
    assert "SECRET_PROMPT" not in dumped
    assert "SECRET_RESP" not in dumped
    assert "sk-secret" not in dumped


def test_deduplication_and_deterministic_ids(tmp_path: Path) -> None:
    src = tmp_path / "dup.jsonl"
    line = '{"createTime":"2026-01-15T09:00:00Z","modelVersion":"gem","usageMetadata":{"promptTokenCount":10,"candidatesTokenCount":5}}\n'
    src.write_text(line + line, encoding="utf-8")

    r1 = convert_records(src, parse_gemini_record, DEFAULTS, strict=True)
    r2 = convert_records(src, parse_gemini_record, DEFAULTS, strict=True)
    assert len(r1.events) == 2
    assert r1.duplicates == 0  # different line_number -> deterministic per line unless id given
    assert r1.events[0].event_id == r2.events[0].event_id

    src_with_id = tmp_path / "dup_id.jsonl"
    line_id = '{"responseId":"g-1","createTime":"2026-01-15T09:00:00Z","modelVersion":"gem","usageMetadata":{"promptTokenCount":10,"candidatesTokenCount":5}}\n'
    src_with_id.write_text(line_id + line_id, encoding="utf-8")
    r3 = convert_records(src_with_id, parse_gemini_record, DEFAULTS, strict=True)
    assert len(r3.events) == 1
    assert r3.duplicates == 1


def test_missing_required_metadata_fails(tmp_path: Path) -> None:
    src = tmp_path / "no_meta.jsonl"
    src.write_text(
        '{"event_id":"g1","timestamp":"2026-01-15T09:00:00Z","model":"m","input_tokens":1,"output_tokens":1}\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="task_id, run_id, and attempt_id are required"):
        convert_records(src, parse_generic_record, ConvertDefaults(), strict=True)


@pytest.mark.parametrize("bad", [True, -1, None, "PRIVATE_VALUE", 3.5, {}, []])
def test_bad_token_data_does_not_leak(tmp_path, bad):
    import json
    source = tmp_path / "bad.json"
    source.write_text(json.dumps({"input_tokens": bad, "model": "m", "timestamp": 1}))
    result = convert_records(source, parse_generic_record, DEFAULTS)
    assert not result.events and result.invalid[0].error == "invalid usage record"


def test_cache_must_fit_total_and_cost_requires_provenance(tmp_path):
    src = tmp_path / "bad.jsonl"
    src.write_text('{"model":"m","created":1,"usage":{"input_tokens":2,"input_tokens_details":{"cached_tokens":3}}}\n'
                   '{"model":"m","created":2,"usage":{"input_tokens":3},"cost":"1"}\n')
    result = convert_records(src, parse_openai_record, DEFAULTS)
    assert len(result.invalid) == 2 and not result.events


def test_pretty_printed_object_and_gemini_tools(tmp_path):
    src = tmp_path / "pretty.json"
    src.write_text('{\n  "timestamp":1, "model":"m",\n  "usageMetadata":{"promptTokenCount":50,'
                   '"cachedContentTokenCount":10,"toolUsePromptTokenCount":4}\n}')
    event, = convert_records(src, parse_gemini_record, DEFAULTS, strict=True).events
    assert event.usage.total_input_tokens == 54
