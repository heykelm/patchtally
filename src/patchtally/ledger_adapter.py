"""Adapter converting LedgerEvent records into metrics.Run/Attempt and summaries."""
from __future__ import annotations

import json
import os
from datetime import timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from .gitstate import git
from .ledger import InvalidLine, Ledger, LedgerEvent, _filter_session_totals, summarize_costs
from .metrics import (
    Run,
    Attempt,
    by_model,
    by_strategy,
    cost_to_verified_usd,
    false_done_rate,
    first_pass_rate,
    median_attempts_to_verified,
    regression_rate,
    status_counts,
    attempts_to_verified,
    verified_rate,
)

VALID_STATUSES = {"VERIFIED", "PARTIAL", "FALSE_DONE", "REGRESSION", "UNVERIFIABLE"}


def default_ledger_path() -> Path:
    """Resolve `.git/patchtally/ledger.jsonl` via `git rev-parse --absolute-git-dir`."""
    git_dir = os.fsdecode(git(Path.cwd(), "rev-parse", "--absolute-git-dir").rstrip(b"\n"))
    return Path(git_dir) / "patchtally" / "ledger.jsonl"


def load_ledger(
    ledger_path: Path,
    *,
    must_exist: bool = False,
    strict: bool = False,
) -> tuple[list[LedgerEvent], list[InvalidLine]]:
    """Load events from a JSONL ledger without exposing raw invalid lines."""
    if ledger_path.exists() and ledger_path.is_dir():
        raise ValueError(f"ledger path is a directory: {ledger_path}")
    if must_exist and not ledger_path.exists():
        raise ValueError(f"ledger file not found: {ledger_path}")
    return Ledger(ledger_path).read_events(strict=strict)


def load_strategy_manifest(manifest_path: Optional[Path]) -> dict[str, str]:
    """Load optional run_id -> strategy mapping from a JSON manifest."""
    if manifest_path is None:
        return {}
    if not manifest_path.exists() or not manifest_path.is_file():
        raise ValueError(f"manifest file not found: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    mapping = data.get("run_strategies", data) if isinstance(data, dict) else None
    if not isinstance(mapping, dict) or not all(
        key.strip() and isinstance(value, str) and value.strip()
        for key, value in mapping.items()
    ):
        raise ValueError("expected a run_id to strategy mapping")
    return mapping


def _resolve_strategy(task_id: str, run_id: str, manifest: dict[str, str]) -> str:
    if run_id in manifest:
        return manifest[run_id]
    if run_id.startswith(task_id + "__"):
        suffix = run_id.removeprefix(task_id + "__")
        if suffix:
            return suffix
    return "unknown"


def _dec_str(value: Optional[Decimal]) -> Optional[str]:
    return str(value) if value is not None else None


def events_to_runs(
    events: list[LedgerEvent],
    *,
    manifest: Optional[dict[str, str]] = None,
    auditable: bool = False,
) -> tuple[list[Run], dict[str, Any]]:
    """Convert LedgerEvent list into metrics.Run objects and provenance metadata."""
    events = sorted(events, key=lambda e: e.timestamp if e.timestamp.tzinfo
                    else e.timestamp.replace(tzinfo=timezone.utc))
    filtered = _filter_session_totals(events)

    started_runs: set[tuple[str, str]] = set()
    abandoned_runs: set[tuple[str, str]] = set()
    non_lifecycle: list[LedgerEvent] = []
    for evt in filtered:
        if evt.event_kind == "lifecycle":
            if evt.lifecycle_event == "run_started":
                started_runs.add((evt.task_id, evt.run_id))
            elif evt.lifecycle_event == "run_abandoned":
                abandoned_runs.add((evt.task_id, evt.run_id))
            continue
        non_lifecycle.append(evt)

    if non_lifecycle:
        currencies = {e.currency for e in non_lifecycle}
        if len(currencies) > 1:
            raise ValueError("mixed currencies in ledger")
        currency: Optional[str] = next(iter(currencies))
    else:
        currency = None

    strategy_map = manifest or {}
    grouped: dict[tuple[str, str], dict[str, list[LedgerEvent]]] = {}
    for evt in non_lifecycle:
        run_bucket = grouped.setdefault((evt.task_id, evt.run_id), {})
        run_bucket.setdefault(evt.attempt_id, []).append(evt)

    runs: list[Run] = []
    skipped_unclassified = 0
    incomplete_runs: set[tuple[str, str]] = set()
    conflicts: list[dict[str, Any]] = []
    cost_events_all: list[LedgerEvent] = []

    for (task_id, run_id), attempts_map in grouped.items():
        attempts: list[Attempt] = []
        for attempt_id, att_events in attempts_map.items():
            primary_model: Optional[str] = None
            in_tokens = 0
            out_tokens = 0

            for evt in att_events:
                if primary_model is None or evt.role in ("implementation", "fix"):
                    primary_model = evt.model
                in_tokens += evt.usage.total_input_tokens
                out_tokens += evt.usage.output_tokens

            # Separate billable usage events from cost-free verification events
            usage_events = [e for e in att_events if e.event_kind == "usage"]
            legacy_events = [e for e in att_events if e.event_kind is None]
            att_cost_events = usage_events if usage_events else legacy_events
            cost_events_all.extend(att_cost_events)

            if not att_cost_events:
                cost_known = False
                cost_sum = Decimal("0")
            else:
                cost_known = True
                cost_sum = Decimal("0")
                for evt in att_cost_events:
                    if evt.cost_source == "unknown" or evt.api_cost is None:
                        cost_known = False
                    else:
                        cost_sum += evt.api_cost

            # Verification events take strict priority over implementation claims
            ver_events = [
                e for e in att_events
                if (e.event_kind == "verification" or (not auditable and e.role == "verification"))
                and e.status in VALID_STATUSES
            ]
            if ver_events:
                unique_ver = {e.status for e in ver_events}
                if len(unique_ver) > 1:
                    conflicts.append({
                        "task_id": task_id,
                        "run_id": run_id,
                        "attempt_id": attempt_id,
                        "statuses": sorted(s for s in unique_ver if s is not None),
                    })
                    status: Optional[str] = "UNVERIFIABLE"
                else:
                    status = next(iter(unique_ver))
            elif auditable:
                status = None
            else:
                status = None
                for evt in att_events:
                    if evt.status in VALID_STATUSES:
                        status = evt.status

            if status is None:
                skipped_unclassified += 1
                incomplete_runs.add((task_id, run_id))
                continue

            attempts.append(
                Attempt(
                    id=attempt_id,
                    model=primary_model or "unknown",
                    status=status,  # type: ignore[arg-type]
                    api_cost_usd=cost_sum if cost_known else None,
                    input_tokens=in_tokens,
                    output_tokens=out_tokens,
                )
            )

        if attempts:
            runs.append(
                Run(
                    id=run_id,
                    task_id=task_id,
                    strategy=_resolve_strategy(task_id, run_id, strategy_map),
                    attempts=tuple(attempts),
                )
            )

    costs = summarize_costs(cost_events_all)
    meta = {
        "currency": currency,
        "events_count": len(non_lifecycle),
        "skipped_unclassified_attempts": skipped_unclassified,
        "incomplete_runs": incomplete_runs,
        "started_runs": started_runs,
        "abandoned_runs": abandoned_runs,
        "conflicts": conflicts,
        "cached_input_tokens": sum(e.usage.cached_input_tokens for e in non_lifecycle),
        "non_cached_input_tokens": sum(e.usage.input_tokens for e in non_lifecycle),
        "output_tokens": sum(e.usage.output_tokens for e in non_lifecycle),
        "actual_api_cost": _dec_str(costs.actual_api_cost),
        "estimated_api_cost": _dec_str(costs.estimated_api_cost),
        "has_unknown_cost": costs.has_unknown_cost,
        "cost_provenance_counts": {
            source: sum(e.cost_source == source for e in cost_events_all)
            for source in ("actual", "estimated", "unknown")
        },
    }
    return runs, meta


def compute_summary_metrics(runs: list[Run], meta: dict[str, Any]) -> dict[str, Any]:
    """Compute README + metrics.py metrics for a list of Runs."""
    complete = [r for r in runs if (r.task_id, r.id) not in meta["incomplete_runs"]]
    fpr = first_pass_rate(complete)
    verified = [r for r in runs if attempts_to_verified(r) is not None]
    verified_count = len(verified)
    total_input = meta["non_cached_input_tokens"] + meta["cached_input_tokens"]
    all_runs_cost = per_verified_readme = winners_only = None
    if meta["currency"] == "USD" and not meta["skipped_unclassified_attempts"]:
        costs = cost_to_verified_usd(runs)
        all_runs_cost = costs["api_usd_total"]
        if costs["api_usd_per_verified"] is not None:
            per_verified_readme = costs["api_usd_per_verified"].quantize(Decimal("0.000001"))
        winners_only = cost_to_verified_usd(verified)["api_usd_per_verified"]

    return {
        "runs": len(runs),
        "verified_runs": verified_count,
        "verified_run_rate": verified_count / len(runs) if runs else None,
        "attempts": sum(len(r.attempts) for r in runs),
        "first_pass_rate": fpr,
        "attempts_to_verified_median": median_attempts_to_verified(complete),
        "false_done_rate": false_done_rate(runs),
        "regression_rate": regression_rate(runs),
        "verified_rate": verified_rate(runs),
        "status_counts": status_counts(runs),
        "tokens": {
            "input_tokens": meta["non_cached_input_tokens"],
            "cached_input_tokens": meta["cached_input_tokens"],
            "total_input_tokens": total_input,
            "output_tokens": meta["output_tokens"],
            "total_tokens": total_input + meta["output_tokens"],
        },
        "cost": {
            "currency": meta["currency"],
            "actual_api_cost": meta["actual_api_cost"],
            "estimated_api_cost": meta["estimated_api_cost"],
            "has_unknown_cost": meta["has_unknown_cost"],
            "provenance_counts": meta["cost_provenance_counts"],
            "api_usd_all_runs": _dec_str(all_runs_cost),
            "api_usd_per_verified_readme": _dec_str(per_verified_readme),
            "api_usd_per_verified_runs_only": _dec_str(winners_only),
        },
    }


def compute_comparison(
    runs: list[Run],
    events: list[LedgerEvent],
    *,
    by: str,
) -> dict[str, dict[str, Any]]:
    """Compare performance and Decimal costs grouped by `strategy` or `model`."""
    if by not in ("strategy", "model"):
        raise ValueError(f"unsupported comparison key: {by} (expected 'strategy' or 'model')")

    filtered = _filter_session_totals(events)
    if by == "strategy":
        raw_groups = by_strategy(runs)
        out: dict[str, dict[str, Any]] = {}
        for strategy, base_stats in raw_groups.items():
            strat_runs = [r for r in runs if r.strategy == strategy]
            strat_run_ids = {(r.task_id, r.id) for r in strat_runs}
            strat_events = [e for e in filtered if (e.task_id, e.run_id) in strat_run_ids]
            _, meta = events_to_runs(strat_events)
            summary = compute_summary_metrics(strat_runs, meta)
            out[strategy] = {
                **summary,
                "verified_run_rate": base_stats["verified_run_rate"],
            }
        return out

    # by == "model"
    raw_models = by_model(runs)
    out = {}
    for model_name in sorted({e.model for e in filtered}):
        model_events = [e for e in filtered if e.model == model_name]
        costs = summarize_costs(model_events)
        attempts = [a for r in runs for a in r.attempts if a.model == model_name]
        stats = raw_models.get(model_name, {})
        total_input = costs.input_tokens + costs.cached_input_tokens
        out[model_name] = {
            "attempts": len(attempts),
            "verified": stats.get("verified", 0),
            "verified_rate": stats.get("verified_rate"),
            "false_done_rate": (sum(a.status == "FALSE_DONE" for a in attempts)
                                / len(attempts) if attempts else None),
            "regression_rate": (sum(a.status == "REGRESSION" for a in attempts)
                                / len(attempts) if attempts else None),
            "tokens": {
                "total_input_tokens": total_input,
                "output_tokens": costs.output_tokens,
                "total_tokens": total_input + costs.output_tokens,
            },
            "currency": costs.currency,
            "actual_api_cost": _dec_str(costs.actual_api_cost),
            "estimated_api_cost": _dec_str(costs.estimated_api_cost),
            "has_unknown_cost": costs.has_unknown_cost,
            "api_usd_total": (_dec_str(costs.known_api_cost)
                              if costs.currency == "USD" and not costs.has_unknown_cost else None),
        }
    return out
