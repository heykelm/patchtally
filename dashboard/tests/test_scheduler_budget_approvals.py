from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.approvals import decide_approval, invalidate_if_diff_changed, request_approval
from app.budget import evaluate_budget
from app.database import Base, build_engine, build_session_factory
from app.models import TaskRecord
from app.scheduler import (
    acquire_resource_lock,
    claim_next_task,
    detect_stale_workers,
    record_heartbeat,
    recover_timed_out_tasks,
)


def _make_db(tmp_path: Path):
    engine = build_engine(f"sqlite:///{tmp_path / 'sched.db'}")
    Base.metadata.create_all(bind=engine)
    return build_session_factory(engine)


def test_concurrency_locks_stale_worker_and_timeout_recovery(tmp_path: Path) -> None:
    Session = _make_db(tmp_path)
    now = datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc)

    with Session() as db:
        db.add(TaskRecord(task_id="t1", project_id="patchtally", objective="Task 1", priority=1, created_at=now))
        db.add(TaskRecord(task_id="t2", project_id="patchtally", objective="Task 2", priority=2, created_at=now))
        db.commit()

        claimed1 = claim_next_task(db, worker_id="w1", max_concurrency=1, lease_s=60, now=now)
        assert claimed1 is not None and claimed1.task_id == "t1"
        # Concurrency limit = 1 blocks second claim
        assert claim_next_task(db, worker_id="w2", max_concurrency=1, lease_s=60, now=now) is None
        # Resource lock prevents w2 from stealing t1
        assert acquire_resource_lock(db, "task:t1", "w2", now=now) is False

        # Heartbeat from w1 working on t1, then w1 goes stale
        record_heartbeat(db, worker_id="w1", hostname="pi-1", current_task_id="t1", now=now)
        stale = detect_stale_workers(db, ttl_s=30, now=now + timedelta(seconds=90))
        assert [w.worker_id for w in stale] == ["w1"]
        assert db.get(TaskRecord, "t1").status == "RETRY_PENDING"

        # Timeout recovery marks t2 FAILED if max_runtime exceeded
        t2 = db.get(TaskRecord, "t2")
        t2.status = "RUNNING"
        t2.started_at = now
        t2.max_runtime = 100
        db.commit()
        recovered = recover_timed_out_tasks(db, now=now + timedelta(seconds=200))
        assert [t.task_id for t in recovered] == ["t2"]
        assert db.get(TaskRecord, "t2").status == "FAILED"


def test_budget_infra_error_and_unknown_cost() -> None:
    attempts = [
        {"api_cost": None, "cost_source": "unknown", "error_kind": "infrastructure"},
        {"api_cost": "0.50", "cost_source": "actual", "error_kind": "functional"},
    ]
    res = evaluate_budget(
        max_attempts=2,
        max_api_cost=Decimal("1.00"),
        max_runtime_s=600,
        attempts=attempts,
    )
    assert not res.allowed and res.reason == "unknown cost limit reached"
    assert res.functional_attempts_used == 1
    assert res.has_unknown_cost is True
    assert res.spent_known_usd is None


def test_approval_expiration_and_diff_invalidation(tmp_path: Path) -> None:
    Session = _make_db(tmp_path)
    now = datetime.now(timezone.utc)
    with Session() as db:
        task = TaskRecord(
            task_id="t-apr",
            project_id="patchtally",
            objective="Needs approval",
            status="VERIFYING",
            verification_status="VERIFIED",
        )
        db.add(task)
        db.commit()

        apr = request_approval(db, task, diff_sha256="sha-v1", ttl_s=60)
        assert task.status == "AWAITING_APPROVAL"

        # Expired approval fails
        with pytest.raises(ValueError, match="expired"):
            decide_approval(
                db,
                task,
                approve=True,
                decided_by="user-1",
                now=now + timedelta(seconds=120),
            )

        # New approval invalidated if diff changes
        task.status = "VERIFYING"
        db.commit()
        request_approval(db, task, diff_sha256="sha-v2", ttl_s=600)
        assert invalidate_if_diff_changed(db, task, "sha-v3") == 1
        assert task.approval_status == "INVALIDATED"


def test_stale_worker_after_dispatch_becomes_uncertain_no_auto_retry(tmp_path: Path) -> None:
    Session = _make_db(tmp_path)
    now = datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc)
    with Session() as db:
        t = TaskRecord(
            task_id="t-uncertain",
            project_id="patchtally",
            objective="In-flight provider call",
            status="RUNNING",
            started_at=now,
            max_runtime=600,
            locked_by="mac-1",
            locked_until=now + timedelta(seconds=60),
            created_at=now,
        )
        db.add(t)
        db.commit()
        record_heartbeat(db, worker_id="mac-1", hostname="mac", current_task_id="t-uncertain", now=now)

        # Worker disconnects after dispatch -> UNCERTAIN (never auto-retried)
        detect_stale_workers(db, ttl_s=30, now=now + timedelta(seconds=90))
        refreshed = db.get(TaskRecord, "t-uncertain")
        assert refreshed.status == "UNCERTAIN"
        assert claim_next_task(db, worker_id="mac-2", now=now + timedelta(seconds=95)) is None

        # Lock expiration during VERIFYING also transitions to UNCERTAIN
        refreshed.status = "VERIFYING"
        refreshed.locked_by = "mac-2"
        refreshed.locked_until = now + timedelta(seconds=100)
        db.commit()
        recover_timed_out_tasks(db, now=now + timedelta(seconds=150))
        assert db.get(TaskRecord, "t-uncertain").status == "UNCERTAIN"
        assert claim_next_task(db, worker_id="mac-3", now=now + timedelta(seconds=160)) is None
