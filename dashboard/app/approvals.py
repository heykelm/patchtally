"""Immutable diff-bound human approval management."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ApprovalRecord, TaskRecord
from .state_machine import validate_transition


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def request_approval(
    db: Session,
    task: TaskRecord,
    *,
    diff_sha256: str,
    ttl_s: int = 1800,
) -> ApprovalRecord:
    """Create a pending approval bound to an immutable diff_sha256."""
    validate_transition(task.status, "AWAITING_APPROVAL")
    now = datetime.now(timezone.utc)
    record = ApprovalRecord(
        approval_id=f"apr-{uuid.uuid4().hex[:12]}",
        task_id=task.task_id,
        diff_sha256=diff_sha256,
        decision="pending",
        expires_at=now + timedelta(seconds=ttl_s),
        created_at=now,
    )
    task.status = "AWAITING_APPROVAL"
    task.approval_status = "PENDING"
    task.diff_sha256 = diff_sha256
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def invalidate_if_diff_changed(
    db: Session,
    task: TaskRecord,
    new_diff_sha256: str,
) -> int:
    """Invalidate existing approvals when the candidate diff changes."""
    if task.diff_sha256 == new_diff_sha256:
        return 0
    approvals = db.scalars(
        select(ApprovalRecord).where(
            ApprovalRecord.task_id == task.task_id,
            ApprovalRecord.decision.in_(["pending", "approved"]),
        )
    ).all()
    count = 0
    for apr in approvals:
        if apr.diff_sha256 != new_diff_sha256:
            apr.decision = "invalidated"
            count += 1
    task.diff_sha256 = new_diff_sha256
    if count:
        task.approval_status = "INVALIDATED"
    db.commit()
    return count


def decide_approval(
    db: Session,
    task: TaskRecord,
    *,
    approve: bool,
    decided_by: str,
    expected_diff_sha256: Optional[str] = None,
    now: Optional[datetime] = None,
) -> ApprovalRecord:
    """Record an approval or rejection without performing any irreversible git push/merge."""
    if task.status != "AWAITING_APPROVAL":
        raise ValueError(f"task {task.task_id} is not awaiting approval (status={task.status})")

    apr = db.scalar(
        select(ApprovalRecord)
        .where(ApprovalRecord.task_id == task.task_id, ApprovalRecord.decision == "pending")
        .order_by(ApprovalRecord.created_at.desc())
    )
    if apr is None:
        raise ValueError(f"no pending approval found for task {task.task_id}")

    check_time = now or datetime.now(timezone.utc)
    if _as_utc(apr.expires_at) < _as_utc(check_time):
        apr.decision = "expired"
        task.approval_status = "EXPIRED"
        db.commit()
        raise ValueError("approval request has expired")

    if not expected_diff_sha256 or apr.diff_sha256 != expected_diff_sha256:
        raise ValueError("the current diff fingerprint is required")
    if task.diff_sha256 != apr.diff_sha256:
        apr.decision = "invalidated"
        task.approval_status = "INVALIDATED"
        db.commit()
        raise ValueError("approval invalidated: diff_sha256 mismatch")

    apr.decided_by = decided_by
    apr.decided_at = check_time

    if approve:
        validate_transition(
            task.status,
            "COMPLETED",
            verification_status=task.verification_status,
        )
        apr.decision = "approved"
        task.approval_status = "APPROVED"
        task.status = "COMPLETED"
        task.completed_at = check_time
    else:
        validate_transition(task.status, "FAILED")
        apr.decision = "rejected"
        task.approval_status = "REJECTED"
        task.status = "FAILED"
        task.completed_at = check_time

    db.commit()
    db.refresh(apr)
    return apr
