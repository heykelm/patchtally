"""Shared conversion pipeline for PatchTally AI log adapters."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Callable, Optional

from ..ledger import CostSource, LedgerEvent, Role, TokenUsage

VALID_ROLES = {"implementation", "review", "fix", "verification"}


@dataclass(frozen=True)
class ConvertDefaults:
    task_id: Optional[str] = None
    run_id: Optional[str] = None
    attempt_id: Optional[str] = None
    agent: Optional[str] = None
    model: Optional[str] = None


@dataclass(frozen=True)
class ConvertIssue:
    line_number: int
    error: str


@dataclass(frozen=True)
class ConvertResult:
    events: list[LedgerEvent]
    duplicates: int
    invalid: list[ConvertIssue]


def tokens(value: Any) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("invalid token count")
    return value


def parse_timestamp(value: Any) -> datetime:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text)
    raise ValueError("missing or invalid timestamp")


def extract_cost(record: dict[str, Any]) -> tuple[Optional[Decimal], CostSource, str]:
    raw_cost = record.get("api_cost", record.get("cost_usd", record.get("cost")))
    currency = record.get("currency", "USD")
    if not isinstance(currency, str) or not (currency.isascii() and currency.isalpha() and len(currency) == 3):
        raise ValueError("invalid currency")
    currency = currency.upper()
    if "cost_usd" in record and currency != "USD":
        raise ValueError("inconsistent currency")
    raw_source = record.get("cost_source")

    if raw_cost is None:
        if raw_source not in (None, "unknown"):
            raise ValueError("missing amount or invalid cost source")
        return None, "unknown", currency

    if isinstance(raw_cost, float):
        raise ValueError("cost must be a decimal string or integer, not float")
    try:
        dec = Decimal(str(raw_cost))
    except InvalidOperation as exc:
        raise ValueError("invalid decimal cost") from exc

    if raw_source not in ("actual", "estimated"):
        raise ValueError("explicit cost provenance required")
    return dec, raw_source, currency


def deterministic_event_id(
    provider: str,
    line_number: int,
    task_id: str,
    run_id: str,
    attempt_id: str,
    model: str,
    timestamp: datetime,
    usage: TokenUsage,
) -> str:
    payload = (
        f"{provider}|{line_number}|{task_id}|{run_id}|{attempt_id}|"
        f"{model}|{timestamp.isoformat()}|{usage.input_tokens}|"
        f"{usage.cached_input_tokens}|{usage.output_tokens}"
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"{provider}-{digest}"


def build_event(
    *,
    provider: str,
    line_number: int,
    raw_id: Optional[str],
    task_id: Optional[str],
    run_id: Optional[str],
    attempt_id: Optional[str],
    agent: Optional[str],
    model: Optional[str],
    timestamp: datetime,
    usage: TokenUsage,
    role: Optional[str],
    api_cost: Optional[Decimal],
    cost_source: CostSource,
    currency: str,
    session_total: bool = False,
) -> LedgerEvent:
    if not task_id or not run_id or not attempt_id:
        raise ValueError("task_id, run_id, and attempt_id are required")
    if raw_id is not None and not isinstance(raw_id, str):
        raise ValueError("invalid event id")
    if role not in (None, "assistant", *VALID_ROLES):
        raise ValueError("unsupported event role")
    resolved_agent = agent or provider
    if not model:
        raise ValueError("model is required")
    resolved_role: Role = role if role in VALID_ROLES else "implementation"  # type: ignore[assignment]
    event_id = (
        str(raw_id).strip()
        if raw_id and str(raw_id).strip()
        else deterministic_event_id(
            provider, line_number, task_id, run_id, attempt_id, model, timestamp, usage
        )
    )
    return LedgerEvent(
        event_id=event_id,
        task_id=task_id,
        run_id=run_id,
        attempt_id=attempt_id,
        timestamp=timestamp,
        role=resolved_role,
        agent=resolved_agent,
        model=model,
        usage=usage,
        api_cost=api_cost,
        currency=currency,
        cost_source=cost_source,
        session_total=session_total,
        status=None,
    )


def _iter_records(source: Path) -> list[tuple[int, Any]]:
    raw = source.read_text(encoding="utf-8")
    stripped = raw.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        data = json.loads(stripped)
        if not isinstance(data, list):
            raise ValueError("JSON root array expected")
        return [(idx, item) for idx, item in enumerate(data, start=1)]
    if stripped.startswith("{"):
        try:
            return [(1, json.loads(stripped))]
        except json.JSONDecodeError:
            pass

    items: list[tuple[int, Any]] = []
    for line_no, line in enumerate(raw.splitlines(), start=1):
        s = line.strip()
        if not s:
            continue
        try:
            items.append((line_no, json.loads(s)))
        except json.JSONDecodeError as exc:
            items.append((line_no, exc))
    return items


def convert_records(
    source: Path,
    parser: Callable[[dict[str, Any], int, ConvertDefaults], LedgerEvent],
    defaults: ConvertDefaults,
    *,
    strict: bool = False,
) -> ConvertResult:
    events: list[LedgerEvent] = []
    invalid: list[ConvertIssue] = []
    seen_ids: set[str] = set()
    duplicates = 0

    for line_no, item in _iter_records(source):
        try:
            if isinstance(item, Exception):
                raise item
            if not isinstance(item, dict):
                raise ValueError("record must be a JSON object")
            event = parser(item, line_no, defaults)
        except (ValueError, TypeError, OverflowError, OSError, ArithmeticError, RecursionError) as exc:
            msg = "invalid JSON" if isinstance(exc, json.JSONDecodeError) else "invalid usage record"
            if str(exc) == "task_id, run_id, and attempt_id are required":
                msg = str(exc)
            if strict:
                raise ValueError(f"invalid record at line {line_no}: {msg}") from None
            invalid.append(ConvertIssue(line_number=line_no, error=msg))
            continue

        if event.event_id in seen_ids:
            duplicates += 1
            continue
        seen_ids.add(event.event_id)
        events.append(event)

    return ConvertResult(events=events, duplicates=duplicates, invalid=invalid)


def write_events_atomic(events: list[LedgerEvent], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=output.parent, delete=False, encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event.model_dump(mode="json"), ensure_ascii=False) + "\n")
    Path(handle.name).replace(output)
