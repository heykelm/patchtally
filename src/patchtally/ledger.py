"""Append-only local JSONL ledger with deduplication and Decimal cost tracking."""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field, StrictBool, ValidationError, field_validator, model_serializer, model_validator

from .contract import StrictModel, Text

Role = Literal["implementation", "review", "fix", "verification"]
CostSource = Literal["actual", "estimated", "unknown"]
EventKind = Literal["lifecycle", "usage", "verification"]
LifecycleEvent = Literal["run_started", "run_abandoned"]


class TokenUsage(StrictModel):
    input_tokens: int = Field(default=0, strict=True, ge=0)
    cached_input_tokens: int = Field(default=0, strict=True, ge=0)
    output_tokens: int = Field(default=0, strict=True, ge=0)

    @property
    def total_input_tokens(self) -> int:
        return self.input_tokens + self.cached_input_tokens

    @property
    def total_tokens(self) -> int:
        return self.total_input_tokens + self.output_tokens


class LedgerEvent(StrictModel):
    event_id: Text
    task_id: Text
    run_id: Text
    attempt_id: Text
    timestamp: datetime
    role: Role = "implementation"
    agent: Text
    model: Text
    usage: TokenUsage = Field(default_factory=TokenUsage)
    api_cost: Optional[Decimal] = Field(default=None, ge=0, allow_inf_nan=False)
    currency: Text = "USD"
    cost_source: CostSource = "unknown"
    session_total: StrictBool = False
    status: Optional[Text] = None
    event_kind: Optional[EventKind] = None
    lifecycle_event: Optional[LifecycleEvent] = None
    report_path: Optional[Text] = None
    report_sha256: Optional[Text] = None
    contract_sha256: Optional[Text] = None
    candidate_sha256: Optional[Text] = None

    @model_serializer(mode="wrap")
    def _serialize_compact(self, handler):
        data = handler(self)
        for key in (
            "event_kind",
            "lifecycle_event",
            "report_path",
            "report_sha256",
            "contract_sha256",
            "candidate_sha256",
        ):
            if data.get(key) is None:
                data.pop(key, None)
        return data

    @field_validator("api_cost", mode="before")
    @classmethod
    def reject_float_cost(cls, value):
        if isinstance(value, float):
            raise ValueError("api_cost must be Decimal, int, or str, not float")
        return value

    @model_validator(mode="after")
    def validate_cost_provenance(self):
        if self.cost_source == "unknown" and self.api_cost is not None:
            raise ValueError("api_cost must be null when cost_source is unknown")
        if self.cost_source in ("actual", "estimated") and self.api_cost is None:
            raise ValueError(f"api_cost is required when cost_source is {self.cost_source}")
        return self


class InvalidImportLine(ValueError):
    def __init__(self, number: int):
        self.number = number
        super().__init__(f"invalid import line {number}")


class InvalidLine(StrictModel):
    line_number: int = Field(strict=True, ge=1)
    raw: str
    error: str


class ImportResult(StrictModel):
    imported: int = Field(strict=True, ge=0)
    duplicates: int = Field(strict=True, ge=0)
    invalid: list[InvalidLine] = Field(default_factory=list)


class CostSummary(StrictModel):
    input_tokens: int = Field(strict=True, ge=0)
    cached_input_tokens: int = Field(strict=True, ge=0)
    output_tokens: int = Field(strict=True, ge=0)
    actual_api_cost: Optional[Decimal] = None
    estimated_api_cost: Optional[Decimal] = None
    known_api_cost: Optional[Decimal] = None
    has_unknown_cost: bool
    cost_source: CostSource
    currency: Optional[str] = None


class AttemptSummary(StrictModel):
    task_id: str
    run_id: str
    attempt_id: str
    agent: str
    models: list[str]
    events_count: int = Field(strict=True, ge=0)
    cost: CostSummary


def _filter_session_totals(events: list[LedgerEvent]) -> list[LedgerEvent]:
    """Drop session_total summaries when granular events exist for the same attempt."""
    has_granular = {
        (e.task_id, e.run_id, e.attempt_id)
        for e in events
        if not e.session_total
    }
    return [
        e for e in events
        if not (e.session_total and (e.task_id, e.run_id, e.attempt_id) in has_granular)
    ]


def summarize_costs(events: list[LedgerEvent]) -> CostSummary:
    """Aggregate token usage and Decimal API costs without conflating provenance."""
    filtered = _filter_session_totals(events)
    if not filtered:
        return CostSummary(
            input_tokens=0,
            cached_input_tokens=0,
            output_tokens=0,
            actual_api_cost=None,
            estimated_api_cost=None,
            known_api_cost=None,
            has_unknown_cost=True,
            cost_source="unknown",
            currency=None,
        )

    currencies = {e.currency for e in filtered}
    if len(currencies) > 1:
        raise ValueError(f"mixed currencies in ledger aggregation: {sorted(currencies)}")
    currency = next(iter(currencies))

    input_tokens = sum(e.usage.input_tokens for e in filtered)
    cached_input_tokens = sum(e.usage.cached_input_tokens for e in filtered)
    output_tokens = sum(e.usage.output_tokens for e in filtered)

    actual_costs = [e.api_cost for e in filtered if e.cost_source == "actual" and e.api_cost is not None]
    estimated_costs = [e.api_cost for e in filtered if e.cost_source == "estimated" and e.api_cost is not None]
    has_unknown = any(e.cost_source == "unknown" for e in filtered)

    actual_sum = sum(actual_costs, Decimal("0")) if actual_costs else None
    estimated_sum = sum(estimated_costs, Decimal("0")) if estimated_costs else None

    if actual_sum is not None or estimated_sum is not None:
        known_sum = (actual_sum or Decimal("0")) + (estimated_sum or Decimal("0"))
    else:
        known_sum = None

    if has_unknown:
        overall_source: CostSource = "unknown"
    elif estimated_sum is not None:
        overall_source = "estimated"
    else:
        overall_source = "actual"

    return CostSummary(
        input_tokens=input_tokens,
        cached_input_tokens=cached_input_tokens,
        output_tokens=output_tokens,
        actual_api_cost=actual_sum,
        estimated_api_cost=estimated_sum,
        known_api_cost=known_sum,
        has_unknown_cost=has_unknown,
        cost_source=overall_source,
        currency=currency,
    )


class Ledger:
    """Append-only local JSONL ledger stored on disk."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    @contextmanager
    def _write_lock(self):
        import fcntl

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_name(self.path.name + ".lock").open("ab") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def _existing_event_ids(self) -> set[str]:
        events, _ = self.read_events(strict=False)
        return {event.event_id for event in events}

    def _append_raw(self, events: list[LedgerEvent]) -> None:
        if not events:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        needs_separator = False
        if self.path.exists() and self.path.stat().st_size:
            with self.path.open("rb") as existing:
                existing.seek(-1, 2)
                needs_separator = existing.read(1) != b"\n"
        with self.path.open("a", encoding="utf-8") as handle:
            if needs_separator:
                handle.write("\n")
            for event in events:
                payload = event.model_dump(mode="json")
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def append(self, event: LedgerEvent) -> bool:
        """Append a single event if its event_id is not already present."""
        with self._write_lock():
            if event.event_id in self._existing_event_ids():
                return False
            self._append_raw([event])
            return True

    def record_attempt(
        self,
        *,
        event_id: str,
        task_id: str,
        run_id: str,
        attempt_id: str,
        agent: str,
        model: str,
        role: Role = "implementation",
        timestamp: Optional[datetime] = None,
        input_tokens: int = 0,
        cached_input_tokens: int = 0,
        output_tokens: int = 0,
        api_cost: Optional[Decimal] = None,
        currency: str = "USD",
        cost_source: CostSource = "unknown",
        session_total: bool = False,
        status: Optional[str] = None,
    ) -> bool:
        """Validate and append an attempt event for a task and agent."""
        event = LedgerEvent(
            event_id=event_id,
            task_id=task_id,
            run_id=run_id,
            attempt_id=attempt_id,
            timestamp=timestamp or datetime.now(timezone.utc),
            role=role,
            agent=agent,
            model=model,
            usage=TokenUsage(
                input_tokens=input_tokens,
                cached_input_tokens=cached_input_tokens,
                output_tokens=output_tokens,
            ),
            api_cost=api_cost,
            currency=currency,
            cost_source=cost_source,
            session_total=session_total,
            status=status,
        )
        return self.append(event)

    def read_events(self, *, strict: bool = False) -> tuple[list[LedgerEvent], list[InvalidLine]]:
        """Read and deduplicate valid events from the JSONL file."""
        if not self.path.exists():
            return [], []

        events: list[LedgerEvent] = []
        invalid: list[InvalidLine] = []
        seen_ids: set[str] = set()

        with self.path.open("r", encoding="utf-8") as handle:
            for line_number, raw_line in enumerate(handle, start=1):
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    data = json.loads(stripped)
                    if not isinstance(data, dict):
                        raise ValueError("JSONL line must be a JSON object")
                    event = LedgerEvent.model_validate(data)
                except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                    if strict:
                        raise ValueError(f"invalid ledger line {line_number}: {exc}") from exc
                    invalid.append(
                        InvalidLine(line_number=line_number, raw=raw_line.rstrip("\n"), error=str(exc))
                    )
                    continue

                if event.event_id in seen_ids:
                    continue
                seen_ids.add(event.event_id)
                events.append(event)

        return events, invalid

    def import_jsonl(self, source: Path, *, strict: bool = False) -> ImportResult:
        """Import events from an external JSONL file with event_id deduplication."""
        with self._write_lock():
            return self._import_locked(source, strict=strict)

    def _import_locked(self, source: Path, *, strict: bool) -> ImportResult:
        seen_ids = self._existing_event_ids()
        to_append: list[LedgerEvent] = []
        invalid: list[InvalidLine] = []
        duplicates = 0

        with Path(source).open("r", encoding="utf-8") as handle:
            for line_number, raw_line in enumerate(handle, start=1):
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    data = json.loads(stripped)
                    if not isinstance(data, dict):
                        raise ValueError("JSONL line must be a JSON object")
                    event = LedgerEvent.model_validate(data)
                except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                    if strict:
                        raise InvalidImportLine(line_number) from None
                    invalid.append(
                        InvalidLine(line_number=line_number, raw=raw_line.rstrip("\n"), error=str(exc))
                    )
                    continue

                if event.event_id in seen_ids:
                    duplicates += 1
                    continue
                seen_ids.add(event.event_id)
                to_append.append(event)

        self._append_raw(to_append)
        return ImportResult(imported=len(to_append), duplicates=duplicates, invalid=invalid)

    def summarize_task(self, task_id: str) -> list[AttemptSummary]:
        """Summarize attempts for a given task_id, preserving insertion order."""
        events, _ = self.read_events(strict=False)
        grouped: dict[tuple[str, str], list[LedgerEvent]] = {}
        for event in events:
            if event.task_id == task_id:
                grouped.setdefault((event.run_id, event.attempt_id), []).append(event)

        summaries: list[AttemptSummary] = []
        for (run_id, attempt_id), group in grouped.items():
            models = list(dict.fromkeys(e.model for e in group))
            summaries.append(
                AttemptSummary(
                    task_id=task_id,
                    run_id=run_id,
                    attempt_id=attempt_id,
                    agent=group[0].agent,
                    models=models,
                    events_count=len(group),
                    cost=summarize_costs(group),
                )
            )
        return summaries

    def summarize_by_agent(self, task_id: Optional[str] = None) -> dict[str, CostSummary]:
        """Aggregate token usage and costs grouped by agent."""
        events, _ = self.read_events(strict=False)
        grouped: dict[str, list[LedgerEvent]] = {}
        for event in events:
            if task_id is None or event.task_id == task_id:
                grouped.setdefault(event.agent, []).append(event)
        return {agent: summarize_costs(group) for agent, group in grouped.items()}
