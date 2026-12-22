"""ORM models for tasks, attempts, workers, approvals, projects, and locks."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TaskRecord(Base):
    __tablename__ = "tasks"

    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(64), index=True)
    objective: Mapped[str] = mapped_column(Text)
    acceptance_criteria: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[int] = mapped_column(Integer, default=5)
    status: Mapped[str] = mapped_column(String(32), index=True, default="QUEUED")
    strategy: Mapped[str] = mapped_column(String(64), default="economy_then_premium")
    assigned_agent: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    base_sha: Mapped[str] = mapped_column(String(64), default="HEAD")
    contract_path: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    max_api_cost: Mapped[str] = mapped_column(String(32), default="2.00")
    max_runtime: Mapped[int] = mapped_column(Integer, default=600)
    attempts_count: Mapped[int] = mapped_column(Integer, default=0)
    verification_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    approval_status: Mapped[str] = mapped_column(String(32), default="NOT_REQUIRED")
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), unique=True, nullable=True)
    locked_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    diff_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class AttemptRecord(Base):
    __tablename__ = "attempts"

    attempt_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.task_id"), index=True)
    attempt_number: Mapped[int] = mapped_column(Integer)
    agent: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32), default="implementation")
    status: Mapped[str] = mapped_column(String(32), default="RUNNING")
    verification_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    api_cost: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    cost_source: Mapped[str] = mapped_column(String(16), default="unknown")
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0)
    duration_s: Mapped[int] = mapped_column(Integer, default=0)
    error_kind: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    provider_event_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    diff_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkerRecord(Base):
    __tablename__ = "workers"

    worker_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(128))
    platform: Mapped[str] = mapped_column(String(64), default="linux/arm64")
    capabilities: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(32), default="online")
    last_heartbeat: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    current_task_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class ApprovalRecord(Base):
    __tablename__ = "approvals"

    approval_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.task_id"), index=True)
    diff_sha256: Mapped[str] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(32), default="pending")
    decided_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ResourceLock(Base):
    __tablename__ = "resource_locks"

    resource_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReviewPatch(Base):
    """Read-only display evidence produced from an independently checked snapshot."""
    __tablename__ = "review_patches"

    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.task_id"), primary_key=True)
    candidate_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    patch: Mapped[str] = mapped_column(Text)
