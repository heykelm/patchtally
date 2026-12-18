"""Auditable run lifecycle, verification evidence linkage, and conflict detection.

Note on trust boundary: a SHA-256 hash alone proves byte integrity against a
recorded digest, NOT the identity of the producer. Reports stored outside the
candidate's writable directory are required for independent verification, while
imported events without verifiable provenance remain declarative.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from .ledger import Ledger, LedgerEvent, TokenUsage
from .ledger_adapter import VALID_STATUSES, events_to_runs
from .metrics import (
    Attempt,
    Run,
    attempts_to_verified,
    cost_to_verified_usd,
    first_pass_rate,
    median_attempts_to_verified,
)


@dataclass(frozen=True)
class ExpectedRun:
    task_id: str
    run_id: str
    strategy: str


@dataclass(frozen=True)
class RunManifest:
    task_id: str
    expected_runs: tuple[ExpectedRun, ...]

    def strategy_map(self) -> dict[str, str]:
        return {r.run_id: r.strategy for r in self.expected_runs}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _deterministic_verification_event_id(
    task_id: str,
    run_id: str,
    attempt_id: str,
    report_sha256: str,
) -> str:
    payload = f"verification|{task_id}|{run_id}|{attempt_id}|{report_sha256}"
    return "ver-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def declare_run_start(
    ledger: Ledger,
    *,
    task_id: str,
    run_id: str,
    attempt_id: str = "lifecycle-start",
    agent: str = "patchtally",
    model: str = "orchestrator",
    timestamp: Optional[datetime] = None,
) -> bool:
    """Record run startup before any agent invocation."""
    event = LedgerEvent(
        event_id=f"life-start-{task_id}-{run_id}",
        task_id=task_id,
        run_id=run_id,
        attempt_id=attempt_id,
        timestamp=timestamp or datetime.now(timezone.utc),
        role="implementation",
        agent=agent,
        model=model,
        usage=TokenUsage(),
        api_cost=None,
        cost_source="unknown",
        event_kind="lifecycle",
        lifecycle_event="run_started",
        status=None,
    )
    return ledger.append(event)


def declare_run_abandoned(
    ledger: Ledger,
    *,
    task_id: str,
    run_id: str,
    attempt_id: str = "lifecycle-abandoned",
    agent: str = "patchtally",
    model: str = "orchestrator",
    timestamp: Optional[datetime] = None,
) -> bool:
    """Explicitly mark a run as abandoned (a PARTIAL attempt alone is not abandoned)."""
    event = LedgerEvent(
        event_id=f"life-abandoned-{task_id}-{run_id}",
        task_id=task_id,
        run_id=run_id,
        attempt_id=attempt_id,
        timestamp=timestamp or datetime.now(timezone.utc),
        role="verification",
        agent=agent,
        model=model,
        usage=TokenUsage(),
        api_cost=None,
        cost_source="unknown",
        event_kind="lifecycle",
        lifecycle_event="run_abandoned",
        status=None,
    )
    return ledger.append(event)


def record_verification_evidence(
    ledger: Ledger,
    *,
    report_path: Path,
    task_id: str,
    run_id: str,
    attempt_id: str,
    agent: str = "patchtally",
    model: str = "verifier",
    timestamp: Optional[datetime] = None,
    candidate_root: Optional[Path] = None,
) -> tuple[LedgerEvent, bool]:
    """Persist a deterministic verification event linked to an external report.json."""
    resolved = Path(report_path).resolve(strict=True)
    if candidate_root is not None and resolved.is_relative_to(Path(candidate_root).resolve()):
        raise ValueError("verification evidence must be stored outside the candidate tree")

    raw_report = json.loads(resolved.read_text(encoding="utf-8"))
    verdict = str(raw_report.get("status") or "")
    if verdict not in VALID_STATUSES:
        raise ValueError(f"unsupported verification verdict: {verdict}")

    report_digest = _sha256_file(resolved)
    contract_digest = raw_report.get("contract_sha256")
    inputs_sha = raw_report.get("inputs_sha256") or {}
    candidate_digest = inputs_sha.get("candidate") if isinstance(inputs_sha, dict) else None

    event = LedgerEvent(
        event_id=_deterministic_verification_event_id(task_id, run_id, attempt_id, report_digest),
        task_id=task_id,
        run_id=run_id,
        attempt_id=attempt_id,
        timestamp=timestamp or datetime.now(timezone.utc),
        role="verification",
        agent=agent,
        model=model,
        usage=TokenUsage(),
        api_cost=None,
        cost_source="unknown",
        event_kind="verification",
        status=verdict,
        report_path=str(resolved),
        report_sha256=report_digest,
        contract_sha256=contract_digest,
        candidate_sha256=candidate_digest,
    )
    appended = ledger.append(event)
    return event, appended


def verify_evidence_integrity(
    event: LedgerEvent,
    *,
    candidate_root: Optional[Path] = None,
    expected_contract_sha256: Optional[str] = None,
    expected_candidate_sha256: Optional[str] = None,
) -> tuple[bool, Optional[str]]:
    """Validate that a verification event matches its stored report outside candidate_root."""
    if not event.report_path or not event.report_sha256:
        return False, "missing report provenance"
    path = Path(event.report_path)
    if not path.is_file():
        return False, f"evidence file missing: {path}"
    resolved = path.resolve()
    if candidate_root is not None and resolved.is_relative_to(Path(candidate_root).resolve()):
        return False, "evidence file resides inside candidate tree"

    actual_digest = _sha256_file(resolved)
    if actual_digest != event.report_sha256:
        return False, "evidence report_sha256 mismatch (file altered)"

    try:
        report = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, "unreadable evidence report"

    if not isinstance(report, dict):
        return False, "invalid evidence report"
    if report.get("task_id") not in (None, event.task_id):
        return False, "evidence task mismatch"
    inputs = report.get("inputs_sha256") or {}
    if not isinstance(inputs, dict):
        return False, "invalid input hashes"
    if (event.contract_sha256 != report.get("contract_sha256")
            or event.candidate_sha256 != inputs.get("candidate")):
        return False, "evidence fingerprints differ from ledger"
    if event.status == "VERIFIED" and not (event.candidate_sha256 and event.contract_sha256):
        return False, "missing verified snapshot or contract fingerprint"
    if report.get("status") != event.status:
        return False, "evidence status does not match event status"
    if expected_contract_sha256 and report.get("contract_sha256") != expected_contract_sha256:
        return False, "evidence contract_sha256 mismatch"
    if expected_candidate_sha256:
        cand = (report.get("inputs_sha256") or {}).get("candidate")
        if cand != expected_candidate_sha256:
            return False, "evidence candidate_sha256 mismatch"
    return True, None


def evaluate_auditable_runs(
    events: list[LedgerEvent],
    *,
    manifest: Optional[RunManifest] = None,
    candidate_root: Optional[Path] = None,
    expected_contract_sha256: Optional[str] = None,
    expected_candidate_sha256: Optional[str] = None,
) -> dict[str, Any]:
    """Evaluate runs in auditable mode with evidence verification and lifecycle tracking."""
    validated_events: list[LedgerEvent] = []
    evidence_issues: list[dict[str, str]] = []
    declarative_only = False

    for evt in events:
        if evt.event_kind == "verification":
            ok, reason = verify_evidence_integrity(
                evt,
                candidate_root=candidate_root,
                expected_contract_sha256=expected_contract_sha256,
                expected_candidate_sha256=expected_candidate_sha256,
            )
            if not ok:
                evidence_issues.append({"event_id": evt.event_id, "reason": reason or "invalid evidence"})
                validated_events.append(
                    evt.model_copy(update={"status": "UNVERIFIABLE"})
                )
                continue
        elif evt.event_kind is None and evt.status == "VERIFIED":
            declarative_only = True
        validated_events.append(evt)

    strategy_map = manifest.strategy_map() if manifest is not None else {}
    runs, meta = events_to_runs(validated_events, manifest=strategy_map, auditable=True)

    started_runs = set(meta.get("started_runs", ()))
    abandoned_runs = set(meta.get("abandoned_runs", ()))
    observed_runs = {(r.task_id, r.id) for r in runs}

    run_states: dict[str, str] = {}
    never_started: list[str] = []
    open_runs: list[str] = []
    missing_expected_runs: list[str] = []

    if manifest is not None:
        for exp in manifest.expected_runs:
            key = (exp.task_id, exp.run_id)
            if key in abandoned_runs:
                run_states[exp.run_id] = "abandoned"
            elif any(r.task_id == exp.task_id and r.id == exp.run_id and attempts_to_verified(r) is not None for r in runs):
                run_states[exp.run_id] = "closed"
            elif key in started_runs or key in observed_runs:
                run_states[exp.run_id] = "open"
                open_runs.append(exp.run_id)
            else:
                run_states[exp.run_id] = "never_started"
                never_started.append(exp.run_id)
                missing_expected_runs.append(exp.run_id)
    else:
        for r in runs:
            key = (r.task_id, r.id)
            if key in abandoned_runs:
                run_states[r.id] = "abandoned"
            elif attempts_to_verified(r) is not None:
                run_states[r.id] = "closed"
            else:
                run_states[r.id] = "open"
                open_runs.append(r.id)

    c2v = cost_to_verified_usd(runs)
    fpr = first_pass_rate([r for r in runs if (r.task_id, r.id) not in meta["incomplete_runs"]])
    cost_complete = (
        c2v["api_usd_total"] is not None
        and not open_runs
        and not meta["incomplete_runs"]
        and not missing_expected_runs
        and not meta["conflicts"]
        and not evidence_issues
    )

    # Check if there is any verified attempt without independent verification provenance
    has_independent_verified = any(
        e.event_kind == "verification" and e.status == "VERIFIED"
        for e in validated_events
    )
    if meta["conflicts"] or evidence_issues:
        trust_level = "blocked"
    elif declarative_only or not has_independent_verified:
        trust_level = "declarative"
    else:
        trust_level = "independent"

    return {
        "runs": runs,
        "run_states": run_states,
        "never_started_runs": never_started,
        "open_runs": open_runs,
        "abandoned_runs": sorted(r_id for _, r_id in abandoned_runs),
        "missing_expected_runs": missing_expected_runs,
        "conflicts": meta["conflicts"],
        "evidence_issues": evidence_issues,
        "trust_level": trust_level,
        "cost_complete": cost_complete,
        "metrics": {
            "runs_observed": len(runs),
            "runs_expected": len(manifest.expected_runs) if manifest else len(runs),
            "verified_runs": c2v["verified_count"],
            "first_pass_rate": fpr,
            "attempts_to_verified_median": median_attempts_to_verified(runs),
            "api_usd_total": str(c2v["api_usd_total"]) if c2v["api_usd_total"] is not None else None,
            "api_usd_per_verified": (
                str(c2v["api_usd_per_verified"]) if c2v["api_usd_per_verified"] is not None else None
            ),
        },
    }
