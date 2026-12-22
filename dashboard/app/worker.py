"""Worker execution loop integrating agent adapters and PatchTally verification."""
from __future__ import annotations

import hashlib
import logging
import subprocess
from dataclasses import replace
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy.orm import Session

from patchtally.ledger import Ledger, LedgerEvent, TokenUsage

from .agents.mock import MockAgentAdapter
from .agents.base import AgentAdapter, AgentContext, AgentResult
from .approvals import request_approval
from .budget import evaluate_budget
from .models import AttemptRecord, ReviewPatch, TaskRecord
from .integrations.verification import review_patch
from .notifications import NotificationLog
from .scheduler import release_resource_lock, _as_utc
from .state_machine import validate_transition

VerifierFn = Callable[[TaskRecord, AgentResult, Path], tuple[str, str]]


def default_mock_verifier(
    task: TaskRecord,
    agent_result: AgentResult,
    workspace: Path,
) -> tuple[str, str]:
    """Deterministic simulated verifier used in mock/test runs when Docker is absent."""
    verdict = agent_result.simulated_verdict or "PARTIAL"
    diff_hash = hashlib.sha256(
        f"{task.task_id}:{agent_result.diff_text}".encode("utf-8")
    ).hexdigest()
    return verdict, diff_hash


def execute_task_attempt(
    db: Session,
    *,
    task: TaskRecord,
    worker_id: str,
    adapter: AgentAdapter,
    workspace: Path,
    ledger_path: Path,
    verifier: VerifierFn = default_mock_verifier,
    require_approval: bool = False,
    notifications: Optional[NotificationLog] = None,
) -> AttemptRecord:
    """Execute one attempt for a claimed task, verify via PatchTally, and update ledger/state."""
    simulated = verifier is default_mock_verifier
    if simulated and not isinstance(adapter, MockAgentAdapter):
        raise ValueError("live agents require an independent verifier")
    if simulated and require_approval:
        raise ValueError("simulated results cannot enter approval")
    lease_end = _as_utc(task.locked_until) if task.locked_until else None

    def owns_lease(expected):
        return (task.status == expected and task.locked_by == worker_id
                and task.locked_until is not None and _as_utc(task.locked_until) == lease_end
                and lease_end > datetime.now(timezone.utc))

    def check_lease(expected):
        db.refresh(task, with_for_update=True)
        if not owns_lease(expected):
            raise ValueError("task cancelled or worker lease lost")
    check_lease("ASSIGNED")
    now = datetime.now(timezone.utc)

    prior_attempts = [
        {
            "api_cost": a.api_cost,
            "cost_source": a.cost_source,
            "error_kind": a.error_kind,
        }
        for a in db.query(AttemptRecord).filter(AttemptRecord.task_id == task.task_id).all()
    ]
    budget_check = evaluate_budget(
        max_attempts=task.max_attempts,
        max_api_cost=Decimal(task.max_api_cost),
        max_runtime_s=task.max_runtime,
        attempts=prior_attempts,
        max_unknown_cost_attempts=task.max_attempts if isinstance(adapter, MockAgentAdapter) else 1,
        elapsed_runtime_s=int((now - _as_utc(task.started_at or now)).total_seconds()),
    )
    if not budget_check.allowed:
        validate_transition(task.status, "FAILED")
        task.status = "FAILED"
        task.completed_at = now
        task.last_error = budget_check.reason
        task.locked_by = task.locked_until = None
        release_resource_lock(db, f"task:{task.task_id}", worker_id)
        db.commit()
        if notifications:
            notifications.send("budget_reached", task_id=task.task_id, reason=budget_check.reason)
        raise ValueError(budget_check.reason or "budget exceeded")

    validate_transition(task.status, "RUNNING")
    task.status = "RUNNING"
    attempt_num = task.attempts_count + 1
    db.commit()

    if notifications:
        notifications.send(
            "task_started",
            task_id=task.task_id,
            agent=adapter.name,
            attempt=attempt_num,
        )

    context = AgentContext(
        task_id=task.task_id,
        objective=task.objective,
        acceptance_criteria=task.acceptance_criteria,
        workspace=workspace,
        base_sha=task.base_sha,
        attempt_number=attempt_num,
        previous_error=task.last_error,
    )
    def monitor_lease():
        # End the read transaction on each poll so cancellation can commit.
        db.refresh(task)
        try:
            if not owns_lease("RUNNING"):
                raise InterruptedError("task cancelled or worker lease lost")
        finally:
            db.commit()

    remaining = task.max_runtime - (datetime.now(timezone.utc) - _as_utc(task.started_at or now)).total_seconds()
    prepared = replace(adapter.prepare_task(context), timeout_s=remaining, check_active=monitor_lease)
    try:
        agent_result = adapter.execute(prepared)
    except subprocess.TimeoutExpired:
        agent_result = AgentResult(agent=adapter.name, model="unknown", exit_code=124,
                                   error_kind="infrastructure", error_message="runtime exceeded")
    except Exception:
        agent_result = AgentResult(agent=adapter.name, model="unknown", exit_code=1,
                                   error_kind="infrastructure", error_message="adapter execution failed")
    check_lease("RUNNING")

    # Infrastructure failure does NOT consume a functional attempt
    if agent_result.error_kind == "infrastructure":
        att_id = f"{task.task_id}__a{attempt_num}_infra_{uuid.uuid4().hex[:6]}"
        record = AttemptRecord(
            attempt_id=att_id,
            task_id=task.task_id,
            attempt_number=attempt_num,
            agent=adapter.name,
            model=agent_result.model,
            role="implementation" if attempt_num == 1 else "fix",
            status="INFRA_ERROR",
            verification_status="UNVERIFIABLE",
            api_cost=str(agent_result.api_cost) if agent_result.api_cost is not None else None,
            cost_source=agent_result.cost_source,
            input_tokens=agent_result.input_tokens,
            cached_input_tokens=agent_result.cached_input_tokens,
            output_tokens=agent_result.output_tokens,
            reasoning_tokens=agent_result.reasoning_tokens,
            duration_s=agent_result.duration_s,
            error_kind="infrastructure",
            started_at=now,
            completed_at=datetime.now(timezone.utc),
        )
        validate_transition(task.status, "BLOCKED")
        task.status = "BLOCKED"
        task.last_error = ("runtime exceeded" if agent_result.exit_code == 124 else "infrastructure error")
        task.locked_by = None
        task.locked_until = None
        release_resource_lock(db, f"task:{task.task_id}", worker_id)
        db.add(record)
        db.commit()
        return record

    validate_transition(task.status, "VERIFYING")
    task.status = "VERIFYING"
    db.commit()

    try:
        verdict_status, diff_sha256 = verifier(task, agent_result, workspace)
    except Exception:
        verdict_status, diff_sha256 = "UNVERIFIABLE", None
    check_lease("VERIFYING")
    if verdict_status == "VERIFIED" and (not diff_sha256 or agent_result.exit_code != 0):
        verdict_status = "UNVERIFIABLE"
    if not simulated and verdict_status == "VERIFIED" and task.base_sha != "HEAD":
        try:
            patch = review_patch(workspace.resolve(), task.base_sha, diff_sha256)
        except Exception as exc:
            logging.getLogger(__name__).warning("Review patch unavailable (%s)", type(exc).__name__)
            if require_approval:
                verdict_status = "UNVERIFIABLE"
        else:
            db.merge(ReviewPatch(task_id=task.task_id, candidate_sha256=diff_sha256, patch=patch))
        check_lease("VERIFYING")
    completed_at = datetime.now(timezone.utc)
    task.attempts_count = attempt_num
    task.verification_status = None if simulated else verdict_status
    task.diff_sha256 = diff_sha256

    att_id = f"{task.task_id}__a{attempt_num}"
    record = AttemptRecord(
        attempt_id=att_id,
        task_id=task.task_id,
        attempt_number=attempt_num,
        agent=adapter.name,
        model=agent_result.model,
        role="implementation" if attempt_num == 1 else "fix",
        status="SIMULATED" if simulated else verdict_status,
        verification_status=None if simulated else verdict_status,
        api_cost=str(agent_result.api_cost) if agent_result.api_cost is not None else None,
        cost_source=agent_result.cost_source,
        input_tokens=agent_result.input_tokens,
        cached_input_tokens=agent_result.cached_input_tokens,
        output_tokens=agent_result.output_tokens,
        reasoning_tokens=agent_result.reasoning_tokens,
        duration_s=agent_result.duration_s,
        error_kind="functional" if verdict_status != "VERIFIED" else None,
        provider_event_id=agent_result.provider_event_id,
        diff_sha256=diff_sha256,
        started_at=now,
        completed_at=completed_at,
    )
    db.add(record)

    # Record in PatchTally append-only LedgerEvent JSONL
    ledger = Ledger(ledger_path)
    ledger.append(
        LedgerEvent(
            event_id=agent_result.provider_event_id or f"{att_id}__e1",
            task_id=task.task_id,
            run_id=f"{task.task_id}__{task.strategy}",
            attempt_id=att_id,
            timestamp=completed_at,
            role="implementation" if attempt_num == 1 else "fix",
            agent=adapter.name,
            model=agent_result.model,
            usage=TokenUsage(
                input_tokens=agent_result.input_tokens,
                cached_input_tokens=agent_result.cached_input_tokens,
                output_tokens=agent_result.output_tokens,
            ),
            api_cost=agent_result.api_cost,
            currency="USD",
            cost_source=agent_result.cost_source,
            status=verdict_status,
        )
    )

    task.locked_by = None
    task.locked_until = None
    release_resource_lock(db, f"task:{task.task_id}", worker_id)

    if verdict_status == "UNVERIFIABLE":
        validate_transition(task.status, "BLOCKED")
        task.status = "BLOCKED"
        task.last_error = "verification unavailable"
    elif verdict_status == "VERIFIED":
        if simulated:
            validate_transition(task.status, "SIMULATED")
            task.status = "SIMULATED"
            task.completed_at = completed_at
            if notifications:
                notifications.send("simulation_finished", task_id=task.task_id)
        elif require_approval:
            request_approval(db, task, diff_sha256=diff_sha256)
            if notifications:
                notifications.send("approval_required", task_id=task.task_id, diff_sha256=diff_sha256)
        else:
            validate_transition(task.status, "COMPLETED", verification_status=verdict_status)
            task.status = "COMPLETED"
            task.completed_at = completed_at
            if notifications:
                notifications.send(
                    "task_completed",
                    task_id=task.task_id,
                    attempts_count=attempt_num,
                    cost=str(agent_result.api_cost) if agent_result.api_cost is not None else "N/A",
                )
    else:
        task.last_error = f"verification returned {verdict_status}"
        if notifications:
            notifications.send("verification_failed", task_id=task.task_id, verdict=verdict_status)
        if attempt_num < task.max_attempts:
            validate_transition(task.status, "RETRY_PENDING")
            task.status = "RETRY_PENDING"
            if notifications:
                notifications.send(
                    "retry_scheduled",
                    task_id=task.task_id,
                    attempt=attempt_num + 1,
                    max_attempts=task.max_attempts,
                )
        else:
            validate_transition(task.status, "FAILED")
            task.status = "FAILED"
            task.completed_at = completed_at

    db.commit()
    db.refresh(record)
    return record
