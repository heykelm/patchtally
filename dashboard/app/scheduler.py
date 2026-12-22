"""Persistent task queue, atomic reservation, locks, heartbeats, and recovery."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .models import ResourceLock, TaskRecord, WorkerRecord
from .state_machine import validate_transition


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def acquire_resource_lock(
    db: Session,
    resource_key: str,
    owner_id: str,
    *,
    commit: bool = True,
    ttl_s: int = 600,
    now: Optional[datetime] = None,
) -> bool:
    check_time = now or datetime.now(timezone.utc)
    existing = db.get(ResourceLock, resource_key)
    if existing is not None:
        if existing.owner_id != owner_id and _as_utc(existing.expires_at) > check_time:
            return False
        existing.owner_id = owner_id
        existing.expires_at = check_time + timedelta(seconds=ttl_s)
    else:
        db.add(
            ResourceLock(
                resource_key=resource_key,
                owner_id=owner_id,
                expires_at=check_time + timedelta(seconds=ttl_s),
            )
        )
    if commit:
        db.commit()
    else:
        db.flush()
    return True


def release_resource_lock(db: Session, resource_key: str, owner_id: str) -> None:
    existing = db.get(ResourceLock, resource_key)
    if existing is not None and existing.owner_id == owner_id:
        db.delete(existing)
        db.commit()


def record_heartbeat(
    db: Session,
    *,
    worker_id: str,
    hostname: str,
    platform: str = "linux/arm64",
    capabilities: Optional[list[str]] = None,
    current_task_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> WorkerRecord:
    ts = now or datetime.now(timezone.utc)
    worker = db.get(WorkerRecord, worker_id)
    if worker is None:
        worker = WorkerRecord(
            worker_id=worker_id,
            hostname=hostname,
            platform=platform,
            capabilities=json.dumps(capabilities or []),
            status="busy" if current_task_id else "online",
            last_heartbeat=ts,
            current_task_id=current_task_id,
        )
        db.add(worker)
    else:
        worker.hostname = hostname
        worker.platform = platform
        if capabilities is not None:
            worker.capabilities = json.dumps(capabilities)
        worker.status = "busy" if current_task_id else "online"
        worker.last_heartbeat = ts
        worker.current_task_id = current_task_id
    db.commit()
    db.refresh(worker)
    return worker


def detect_stale_workers(
    db: Session,
    *,
    ttl_s: int = 60,
    now: Optional[datetime] = None,
) -> list[WorkerRecord]:
    """Mark workers without recent heartbeats as offline and release their running tasks."""
    check_time = now or datetime.now(timezone.utc)
    cutoff = check_time - timedelta(seconds=ttl_s)
    workers = db.scalars(
        select(WorkerRecord).where(WorkerRecord.status.in_(["online", "busy"]))
    ).all()
    stale: list[WorkerRecord] = []
    for worker in workers:
        if _as_utc(worker.last_heartbeat) < cutoff:
            worker.status = "offline"
            if worker.current_task_id:
                task = db.get(TaskRecord, worker.current_task_id)
                if task and task.locked_by == worker.worker_id and task.status in ("ASSIGNED", "RUNNING", "VERIFYING"):
                    next_status = "RETRY_PENDING" if task.status == "ASSIGNED" else "UNCERTAIN"
                    validate_transition(task.status, next_status)
                    task.status = next_status
                    task.locked_by = None
                    task.locked_until = None
                    task.last_error = (
                        f"worker {worker.worker_id} became unavailable"
                        if next_status == "RETRY_PENDING"
                        else f"worker {worker.worker_id} lost during {task.status}; manual reconciliation required"
                    )
                release_resource_lock(db, f"task:{worker.current_task_id}", worker.worker_id)
                worker.current_task_id = None
            stale.append(worker)
    if stale:
        db.commit()
    return stale


def recover_timed_out_tasks(
    db: Session,
    *,
    now: Optional[datetime] = None,
) -> list[TaskRecord]:
    """Requeue or fail tasks whose execution lock/runtime expired (restart recovery)."""
    check_time = now or datetime.now(timezone.utc)
    active = db.scalars(
        select(TaskRecord).where(TaskRecord.status.in_(["ASSIGNED", "RUNNING", "VERIFYING"]))
    ).all()
    recovered: list[TaskRecord] = []
    for task in active:
        expired_lock = task.locked_until is not None and _as_utc(task.locked_until) < check_time
        expired_runtime = (
            task.started_at is not None
            and (_as_utc(check_time) - _as_utc(task.started_at)).total_seconds() > task.max_runtime
        )
        if expired_lock or expired_runtime:
            if task.locked_by:
                release_resource_lock(db, f"task:{task.task_id}", task.locked_by)
            task.locked_by = None
            task.locked_until = None
            if expired_runtime:
                validate_transition(task.status, "FAILED")
                task.status = "FAILED"
                task.completed_at = check_time
                task.last_error = "max_runtime exceeded"
            else:
                next_status = "RETRY_PENDING" if task.status == "ASSIGNED" else "UNCERTAIN"
                validate_transition(task.status, next_status)
                task.status = next_status
                task.last_error = (
                    "worker lock expired"
                    if next_status == "RETRY_PENDING"
                    else "worker lock expired after dispatch; manual reconciliation required"
                )
            recovered.append(task)
    if recovered:
        db.commit()
    return recovered


def claim_next_task(
    db: Session,
    *,
    worker_id: str,
    max_concurrency: int = 2,
    lease_s: int = 300,
    agent: str | None = None,
    now: Optional[datetime] = None,
) -> Optional[TaskRecord]:
    """Atomically claim the highest-priority runnable task respecting concurrency and locks."""
    check_time = now or datetime.now(timezone.utc)
    # Serialize the count and claim in one short transaction.
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(7403201)"))
    elif db.get_bind().dialect.name == "sqlite":
        if not db.connection().connection.driver_connection.in_transaction:
            db.execute(text("BEGIN IMMEDIATE"))
    running_count = db.scalar(
        select(func.count()).select_from(TaskRecord).where(
            TaskRecord.status.in_(["ASSIGNED", "RUNNING", "VERIFYING"])
        )
    ) or 0
    if running_count >= max_concurrency:
        db.commit()
        return None

    candidates = db.scalars(
        select(TaskRecord)
        .where(TaskRecord.status.in_(["QUEUED", "RETRY_PENDING"]))
        .where(TaskRecord.assigned_agent == agent if agent else True)
        .execution_options(populate_existing=True)
        .order_by(TaskRecord.priority.asc(), TaskRecord.created_at.asc(), TaskRecord.task_id)
    ).all()

    for task in candidates:
        if task.locked_by and task.locked_until and _as_utc(task.locked_until) > check_time:
            continue
        if not acquire_resource_lock(
            db, f"task:{task.task_id}", worker_id, ttl_s=lease_s, now=check_time, commit=False
        ):
            continue
        validate_transition(task.status, "ASSIGNED")
        task.status = "ASSIGNED"
        task.locked_by = worker_id
        task.locked_until = check_time + timedelta(seconds=lease_s)
        if task.started_at is None:
            task.started_at = check_time
        db.commit()
        db.refresh(task)
        return task
    db.commit()
    return None
