"""FastAPI endpoints for the PatchTally multi-agent orchestrator."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import threading
import uuid
from contextlib import contextmanager

from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from patchtally.html_report import render_html_report
from patchtally.ledger import Ledger
from patchtally.ledger_adapter import compute_comparison, compute_summary_metrics, events_to_runs
from patchtally.scanner import scan_repository

from ..advisory import ADVISORY_PROVIDERS, find_cli_binary, run_advisory_triage
from ..integrations.telegram import TelegramSecurityGuard, parse_telegram_command
from ..agents import AGENT_REGISTRY
from ..approvals import decide_approval
from ..config import Settings
from ..mock_worker import run_once
from ..models import AttemptRecord, TaskRecord, WorkerRecord, ReviewPatch
from ..scheduler import record_heartbeat, release_resource_lock
from ..schemas import (
    ApprovalDecisionRequest,
    AttemptResponse,
    CreateTaskRequest,
    TaskResponse,
    WorkerHeartbeatRequest,
)
from ..security.auth import check_allowlist, verify_api_token
from ..state_machine import validate_transition
from ..watcher import NotificationStore, RepoWatcher


def create_router(
    *,
    settings: Settings,
    get_db,
    ledger_path: Path,
    notification_store: Optional[NotificationStore] = None,
    watcher: Optional[RepoWatcher] = None,
) -> APIRouter:
    router = APIRouter()
    scans_path = ledger_path.parent / "scans.json"
    scans_lock = threading.Lock()
    projects_path = ledger_path.parent / "projects.json"
    projects_lock = threading.Lock()
    notif_store = notification_store or NotificationStore(ledger_path.parent / "notifications.json")

    def _load_extra_projects() -> dict[str, str]:
        if not projects_path.is_file():
            return {}
        try:
            raw = json.loads(projects_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v) for k, v in raw.items() if k and v}

    def _save_extra_projects(mapping: dict[str, str]) -> None:
        projects_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = projects_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(mapping, indent=2), encoding="utf-8")
        os.replace(tmp, projects_path)

    def _all_project_paths() -> dict[str, str]:
        merged = dict(settings.project_paths)
        merged.update(_load_extra_projects())
        return merged

    def _all_allowed_projects() -> tuple[str, ...]:
        seen: list[str] = list(settings.allowed_projects)
        for pid in _load_extra_projects():
            if pid not in seen:
                seen.append(pid)
        return tuple(seen)
    guard = TelegramSecurityGuard(
        frozenset(settings.telegram_allowed_user_ids),
        frozenset(settings.telegram_allowed_chat_ids),
        settings.telegram_webhook_secret, settings.callback_signing_secret,
    )

    def require_auth(authorization: Optional[str] = Header(default=None)) -> None:
        if not verify_api_token(settings.api_token, authorization):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid or missing API token",
            )

    def require_worker(authorization: Optional[str] = Header(default=None)):
        if not verify_api_token(settings.worker_token, authorization):
            raise HTTPException(401, "worker credential required")

    def require_intake(authorization: Optional[str] = Header(default=None)):
        if not verify_api_token(settings.intake_token, authorization):
            raise HTTPException(401, "intake credential required")

    @router.get("/limits", dependencies=[Depends(require_auth)])
    def limits():
        return dict(max_attempts=min(10, settings.default_max_attempts),
                    max_api_cost=str(settings.default_max_api_cost),
                    max_runtime=min(7200, settings.default_max_runtime_s))

    def revision():
        with contextmanager(get_db)() as db:
            return db.execute(select(
                TaskRecord.task_id, TaskRecord.status, TaskRecord.attempts_count,
                TaskRecord.approval_status, TaskRecord.diff_sha256,
            ).order_by(TaskRecord.task_id)).all()

    @router.get("/events", dependencies=[Depends(require_auth)])
    async def events(request: Request):
        async def watch():
            previous = None
            while not await request.is_disconnected():
                current = await run_in_threadpool(revision)
                yield "data: refresh\n\n" if current != previous else ": heartbeat\n\n"
                previous = current
                await asyncio.sleep(2)

        return StreamingResponse(watch(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @router.get("/tasks/{task_id}/diff", dependencies=[Depends(require_auth)])
    def diff(task_id: str, db: Session = Depends(get_db)):
        task = db.get(TaskRecord, task_id)
        evidence = (db.get(ReviewPatch, (task_id, task.diff_sha256))
                    if task and task.diff_sha256 else None)
        if not evidence:
            raise HTTPException(404, "no review patch available")
        return {"sha256": evidence.candidate_sha256, "patch": evidence.patch}

    @router.get("/health")
    def health(db: Session = Depends(get_db)) -> dict:
        workers = db.scalars(select(WorkerRecord)).all()
        online = sum(1 for w in workers if w.status in ("online", "busy"))
        return {
            "status": "ok",
            "environment": settings.environment,
            "workers_online": online,
            "workers_total": len(workers),
        }

    @router.post("/tasks", response_model=TaskResponse, status_code=201, dependencies=[Depends(require_auth)])
    def create_task(payload: CreateTaskRequest, db: Session = Depends(get_db)):
        try:
            check_allowlist(payload.project_id, settings.allowed_projects, label="project")
            if payload.assigned_agent:
                check_allowlist(payload.assigned_agent, settings.allowed_agents, label="agent")
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        if payload.idempotency_key:
            existing = db.scalar(
                select(TaskRecord).where(TaskRecord.idempotency_key == payload.idempotency_key)
            )
            if existing is not None:
                return _task_to_response(existing)

        if (payload.max_attempts > settings.default_max_attempts
                or payload.max_api_cost > settings.default_max_api_cost
                or payload.max_runtime > settings.default_max_runtime_s):
            raise HTTPException(422, "task exceeds operator limits")
        task = TaskRecord(
            task_id=f"tsk-{uuid.uuid4().hex[:10]}",
            project_id=payload.project_id,
            objective=payload.objective,
            acceptance_criteria=payload.acceptance_criteria,
            priority=payload.priority,
            status="QUEUED",
            strategy=payload.strategy,
            assigned_agent=payload.assigned_agent,
            base_sha=payload.base_sha,
            contract_path=payload.contract_path,
            max_attempts=payload.max_attempts,
            max_api_cost=str(payload.max_api_cost),
            max_runtime=payload.max_runtime,
            idempotency_key=payload.idempotency_key,
        )
        db.add(task)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            if payload.idempotency_key:
                existing = db.scalar(select(TaskRecord).where(
                    TaskRecord.idempotency_key == payload.idempotency_key))
                if existing:
                    return _task_to_response(existing)
            raise
        db.refresh(task)
        return _task_to_response(task)

    @router.post("/telegram/intake", dependencies=[Depends(require_intake)])
    def telegram_intake(update: dict, db: Session = Depends(get_db),
                        x_telegram_bot_api_secret_token: Optional[str] = Header(default=None)):
        if (not guard.webhook_secret or guard.webhook_secret.startswith("replace-with")
                or not guard.verify_webhook_secret(x_telegram_bot_api_secret_token)):
            raise HTTPException(403, "invalid webhook secret")
        try:
            message = update["message"]
            actor = str(message["from"]["id"])
            chat = str(message["chat"]["id"])
            guard.authorize_actor(actor, chat)
            guard.check_rate_limit(actor)
            key = update["update_id"]
            if type(key) is not int or key < 0:
                raise ValueError()
            cmd, args = parse_telegram_command(message["text"])
            if cmd != "/task" or len(args) < 2:
                raise ValueError()
            payload = CreateTaskRequest(project_id=args[0], objective=" ".join(args[1:]),
                                        assigned_agent="mock", strategy="simulation",
                                        idempotency_key=f"tg:{chat}:{actor}:{key}")
        except PermissionError:
            raise HTTPException(403, "actor denied or request limit reached") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise HTTPException(422, "expected /task PROJECT OBJECTIVE") from None
        task = create_task(payload, db)
        return {"chat_id": chat, "task_id": task.task_id, "status": task.status,
                "synthetic": True}

    @router.get("/tasks", response_model=list[TaskResponse], dependencies=[Depends(require_auth)])
    def list_tasks(
        project_id: Optional[str] = None,
        status_filter: Optional[str] = None,
        db: Session = Depends(get_db),
    ):
        stmt = select(TaskRecord).order_by(TaskRecord.created_at.desc())
        if project_id:
            stmt = stmt.where(TaskRecord.project_id == project_id)
        if status_filter:
            stmt = stmt.where(TaskRecord.status == status_filter)
        return [_task_to_response(t) for t in db.scalars(stmt).all()]

    @router.get("/tasks/{task_id}", response_model=TaskResponse, dependencies=[Depends(require_auth)])
    def get_task(task_id: str, db: Session = Depends(get_db)):
        task = db.get(TaskRecord, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        return _task_to_response(task)

    @router.post("/tasks/{task_id}/cancel", response_model=TaskResponse, dependencies=[Depends(require_auth)])
    def cancel_task(task_id: str, db: Session = Depends(get_db)):
        task = db.get(TaskRecord, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        try:
            validate_transition(task.status, "CANCELLED")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if task.locked_by:
            release_resource_lock(db, f"task:{task.task_id}", task.locked_by)
        task.status = "CANCELLED"
        task.locked_by = None
        task.locked_until = None
        task.completed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(task)
        return _task_to_response(task)

    @router.post("/tasks/{task_id}/retry", response_model=TaskResponse, dependencies=[Depends(require_auth)])
    def retry_task(task_id: str, db: Session = Depends(get_db)):
        task = db.get(TaskRecord, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        try:
            validate_transition(task.status, "RETRY_PENDING")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        task.status = "RETRY_PENDING"
        task.completed_at = None
        db.commit()
        db.refresh(task)
        return _task_to_response(task)

    @router.post("/tasks/{task_id}/approve", response_model=TaskResponse, dependencies=[Depends(require_auth)])
    def approve_task(
        task_id: str,
        payload: ApprovalDecisionRequest,
        db: Session = Depends(get_db),
    ):
        task = db.get(TaskRecord, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        try:
            decide_approval(
                db,
                task,
                approve=True,
                decided_by="operator",
                expected_diff_sha256=payload.diff_sha256,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _task_to_response(task)

    @router.post("/tasks/{task_id}/reject", response_model=TaskResponse, dependencies=[Depends(require_auth)])
    def reject_task(
        task_id: str,
        payload: ApprovalDecisionRequest,
        db: Session = Depends(get_db),
    ):
        task = db.get(TaskRecord, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        try:
            decide_approval(
                db,
                task,
                approve=False,
                decided_by="operator",
                expected_diff_sha256=payload.diff_sha256,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _task_to_response(task)

    @router.get("/tasks/{task_id}/attempts", response_model=list[AttemptResponse], dependencies=[Depends(require_auth)])
    def list_attempts(task_id: str, db: Session = Depends(get_db)):
        task = db.get(TaskRecord, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        attempts = db.scalars(
            select(AttemptRecord)
            .where(AttemptRecord.task_id == task_id)
            .order_by(AttemptRecord.attempt_number.asc())
        ).all()
        return [
            AttemptResponse(
                attempt_id=a.attempt_id,
                task_id=a.task_id,
                attempt_number=a.attempt_number,
                agent=a.agent,
                model=a.model,
                role=a.role,
                status=a.status,
                verification_status=a.verification_status,
                api_cost=a.api_cost,
                cost_source=a.cost_source,
                currency=a.currency,
                input_tokens=a.input_tokens,
                cached_input_tokens=a.cached_input_tokens,
                output_tokens=a.output_tokens,
                reasoning_tokens=a.reasoning_tokens,
                duration_s=a.duration_s,
                error_kind=a.error_kind,
                started_at=a.started_at,
                completed_at=a.completed_at,
            )
            for a in attempts
        ]

    @router.get("/tasks/{task_id}/report", dependencies=[Depends(require_auth)])
    def get_task_report(task_id: str, format: str = "json", db: Session = Depends(get_db)):
        task = db.get(TaskRecord, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        events, _ = Ledger(ledger_path).read_events(strict=False)
        task_events = [e for e in events if e.task_id == task_id]
        runs, meta = events_to_runs(task_events)
        summary = compute_summary_metrics(runs, meta)
        simulated = task.assigned_agent == "mock" or any(e.agent == "mock" for e in task_events)
        report = {"synthetic": simulated, "status": "OK" if runs else "EMPTY", "task_id": task_id, "metrics": summary}
        if format == "html":
            strategies = compute_comparison(runs, task_events, by="strategy") if runs else None
            models = compute_comparison(runs, task_events, by="model") if runs else None
            return {"task_id": task_id, "html": render_html_report(report, strategies=strategies, models=models, synthetic=simulated)}
        return report

    def _load_scans() -> list[dict]:
        if not scans_path.is_file():
            return []
        try:
            raw = json.loads(scans_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return raw if isinstance(raw, list) else []

    def _save_scans(entries: list[dict]) -> None:
        scans_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = scans_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(entries[:50], indent=2), encoding="utf-8")
        os.replace(tmp, scans_path)

    def _scan_summary(entry: dict) -> dict:
        return {
            "scan_id": entry["scan_id"],
            "project_id": entry["project_id"],
            "branch": entry.get("branch", ""),
            "head_sha": entry.get("head_sha", ""),
            "scanned_at": entry["scanned_at"],
            "stacks": entry.get("stacks", []),
            "changed_count": entry.get("changed_count", 0),
            "untracked_count": entry.get("untracked_count", 0),
            "violation_count": entry.get("violation_count", 0),
            "finding_count": entry.get("finding_count", 0),
            "source": "DETERMINISTIC",
            "tokens_used": 0,
            "advisory_provider": entry.get("advisory_provider"),
            "advisory_status": entry.get("advisory_status"),
        }

    def _findings_from_scan(entry: dict) -> list[dict]:
        result = entry.get("result") or {}
        recs = result.get("recommendations") or []
        findings: list[dict] = []
        for idx, rec in enumerate(recs):
            severity = str(rec.get("severity") or "info").lower()
            if severity not in ("critical", "warning", "info"):
                severity = "info"
            findings.append({
                "finding_id": f"{entry['scan_id']}-{idx}",
                "scan_id": entry["scan_id"],
                "project_id": entry["project_id"],
                "scanned_at": entry["scanned_at"],
                "branch": entry.get("branch", ""),
                "head_sha": entry.get("head_sha", ""),
                "source": "DETERMINISTIC",
                "severity": severity,
                "title": str(rec.get("title") or "Finding"),
                "reason": str(rec.get("reason") or ""),
                "fix_command": str(rec.get("fix_command") or ""),
                "agent_rule": str(rec.get("agent_rule") or ""),
            })
        return findings

    @router.get("/agents", dependencies=[Depends(require_auth)])
    def list_agents() -> list[dict]:
        items = []
        for name, cls in AGENT_REGISTRY.items():
            inst = cls()
            caps = inst.capabilities()
            items.append({
                "name": name,
                "allowed": name in settings.allowed_agents,
                "available": inst.is_available(),
                "detected_cli": shutil.which(name) is not None if name != "mock" else False,
                "supports_headless_cli": caps.supports_headless_cli,
                "supports_usage_json": caps.supports_usage_json,
                "notes": caps.notes,
            })
        return items

    @router.get("/providers", dependencies=[Depends(require_auth)])
    def list_providers() -> list[dict]:
        # Presence checks only — never reads or copies OAuth tokens or credential files.
        cli_specs = [
            ("codex", "Codex CLI", "openai", "Uses your existing Codex CLI login in read-only sandbox (never reads ~/.codex tokens)."),
            ("claude", "Claude Code CLI", "anthropic", "Uses your existing Claude Code login with all tools disabled (read-only plan mode)."),
            ("agy", "Antigravity CLI", "google", "Uses your local Antigravity CLI (`agy`) in read-only `--mode plan`."),
            ("gemini", "Gemini CLI", "google", "Uses your existing Gemini CLI login or GEMINI_API_KEY."),
            ("opencode", "OpenCode CLI", "opencode", "Uses local OpenCode CLI when installed and enabled."),
        ]
        providers: list[dict] = [
            {
                "id": "deterministic",
                "label": "PatchTally Local Engine",
                "kind": "deterministic",
                "vendor": "patchtally",
                "detected": True,
                "advisory_supported": False,
                "allowed": True,
                "default": True,
                "tokens": "0 tokens",
                "auth_hint": "Local Git & static rules only. No API key required.",
            }
        ]
        for binary, label, vendor, hint in cli_specs:
            detected = find_cli_binary(binary) is not None
            advisory_supported = binary in ADVISORY_PROVIDERS
            providers.append({
                "id": binary,
                "label": label,
                "kind": "local_cli",
                "vendor": vendor,
                "detected": detected,
                "advisory_supported": advisory_supported,
                "allowed": advisory_supported and detected,
                "default": False,
                "tokens": "Uses local CLI plan" if (advisory_supported and detected) else "Advisory opt-in",
                "auth_hint": hint,
            })
        providers.append({
            "id": "mock",
            "label": "Simulator (mock)",
            "kind": "simulator",
            "vendor": "patchtally",
            "detected": True,
            "advisory_supported": False,
            "allowed": "mock" in settings.allowed_agents,
            "default": False,
            "tokens": "0 tokens (synthetic)",
            "auth_hint": "Runs synthetic demo missions for testing the queue.",
        })
        return providers

    @router.get("/projects", dependencies=[Depends(require_auth)])
    def list_projects() -> list[dict]:
        scans = _load_scans()
        latest_by_project: dict[str, dict] = {}
        for entry in scans:
            pid = entry.get("project_id")
            if pid and pid not in latest_by_project:
                latest_by_project[pid] = entry
        all_paths = _all_project_paths()
        items = []
        for p in _all_allowed_projects():
            raw_path = all_paths.get(p)
            has_git = bool(raw_path and (Path(raw_path) / ".git").exists())
            latest = latest_by_project.get(p)
            items.append({
                "project_id": p,
                "allowed": True,
                "scan_available": bool(raw_path),
                "has_git": has_git,
                "last_scan_at": latest["scanned_at"] if latest else None,
                "last_scan_id": latest["scan_id"] if latest else None,
                "last_violation_count": latest.get("violation_count", 0) if latest else None,
                "last_finding_count": latest.get("finding_count", 0) if latest else None,
            })
        return items

    @router.post("/projects/browse", dependencies=[Depends(require_auth)])
    def browse_project_folder() -> dict:
        import platform
        import subprocess

        if platform.system() != "Darwin":
            return {
                "path": "",
                "name": "",
                "has_git": False,
                "cancelled": False,
                "supported": False,
                "detail": "Native folder picker is currently supported on macOS; paste a folder path instead.",
            }
        osascript = shutil.which("osascript")
        if not osascript:
            return {
                "path": "",
                "name": "",
                "has_git": False,
                "cancelled": False,
                "supported": False,
                "detail": "osascript not found; paste a folder path instead.",
            }
        proc = subprocess.run(
            [
                osascript,
                "-e",
                'POSIX path of (choose folder with prompt "Select a local Git repository")',
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            return {"path": "", "name": "", "has_git": False, "cancelled": True, "supported": True}
        chosen = proc.stdout.strip().rstrip("/")
        if not chosen:
            return {"path": "", "name": "", "has_git": False, "cancelled": True, "supported": True}
        target = Path(chosen)
        return {
            "path": str(target),
            "name": target.name,
            "has_git": (target / ".git").exists(),
            "cancelled": False,
            "supported": True,
        }

    @router.post("/projects/init-git", status_code=201, dependencies=[Depends(require_auth)])
    def init_git_project(payload: dict) -> dict:
        import subprocess

        raw = str(payload.get("path") or "").strip()
        if not raw:
            raise HTTPException(status_code=422, detail="repository path is required")
        target = Path(raw).expanduser().resolve()
        if not target.is_dir():
            raise HTTPException(status_code=422, detail=f"directory not found: {target}")
        if not (target / ".git").exists():
            # Create a minimal .gitignore if missing so secrets/dependencies are not staged by accident.
            gitignore = target / ".gitignore"
            if not gitignore.exists():
                gitignore.write_text(
                    ".env\n.env.*\n!.env.example\nnode_modules/\n.venv/\n__pycache__/\ndist/\nbuild/\n",
                    encoding="utf-8",
                )
            subprocess.run(["git", "init", "-b", "main"], cwd=target, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "local@patchtally.dev"], cwd=target, check=True)
            subprocess.run(["git", "config", "user.name", "PatchTally Local"], cwd=target, check=True)
            subprocess.run(["git", "add", ".gitignore"], cwd=target, check=False, capture_output=True)
            subprocess.run(
                ["git", "commit", "--allow-empty", "-m", "chore: initialize local PatchTally safety net"],
                cwd=target,
                check=False,
                capture_output=True,
            )
        project_id = str(payload.get("project_id") or target.name).strip()
        if not project_id or "," in project_id or "=" in project_id or "/" in project_id:
            raise HTTPException(status_code=422, detail="invalid project name")
        with projects_lock:
            extra = _load_extra_projects()
            extra[project_id] = str(target)
            _save_extra_projects(extra)
        if watcher is not None:
            watcher.project_paths[project_id] = str(target)
        return {
            "project_id": project_id,
            "allowed": True,
            "scan_available": True,
            "has_git": True,
            "last_scan_at": None,
            "last_scan_id": None,
            "last_violation_count": None,
            "last_finding_count": None,
        }

    @router.post("/projects", status_code=201, dependencies=[Depends(require_auth)])
    def add_project(payload: dict) -> dict:
        raw = str(payload.get("path") or "").strip()
        if not raw:
            raise HTTPException(status_code=422, detail="repository path is required")
        target = Path(raw).expanduser().resolve()
        if not target.is_dir():
            raise HTTPException(status_code=422, detail=f"directory not found: {target}")
        if not (target / ".git").exists():
            raise HTTPException(status_code=422, detail="selected folder is not a Git repository (.git missing)")
        project_id = str(payload.get("project_id") or target.name).strip()
        if not project_id or "," in project_id or "=" in project_id or "/" in project_id:
            raise HTTPException(status_code=422, detail="invalid project name")
        with projects_lock:
            extra = _load_extra_projects()
            extra[project_id] = str(target)
            _save_extra_projects(extra)
        if watcher is not None:
            watcher.project_paths[project_id] = str(target)
        return {
            "project_id": project_id,
            "allowed": True,
            "scan_available": True,
            "has_git": True,
            "last_scan_at": None,
            "last_scan_id": None,
            "last_violation_count": None,
            "last_finding_count": None,
        }

    @router.post("/scan", dependencies=[Depends(require_auth)])
    def scan_project(payload: dict) -> dict:
        project_id = str(payload.get("project_id") or "").strip()
        allowed_projects = _all_allowed_projects()
        all_paths = _all_project_paths()
        try:
            check_allowlist(project_id, allowed_projects, label="project")
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        raw_path = all_paths.get(project_id)
        if not raw_path:
            raise HTTPException(
                status_code=404,
                detail=f"no local repo path configured for project '{project_id}'",
            )
        base_ref = str(payload.get("base_ref") or "HEAD").strip() or "HEAD"
        advisory_provider = str(payload.get("advisory_provider") or "").strip().lower()
        user_prompt = str(payload.get("user_prompt") or "").strip()[:1000]
        if advisory_provider == "deterministic":
            advisory_provider = ""
        if advisory_provider and advisory_provider not in ADVISORY_PROVIDERS:
            raise HTTPException(
                status_code=422,
                detail=f"unsupported advisory provider '{advisory_provider}'",
            )
        try:
            result = scan_repository(Path(raw_path), base_ref=base_ref).to_dict()
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        scan_id = f"scn-{uuid.uuid4().hex[:10]}"
        scanned_at = datetime.now(timezone.utc).isoformat()
        result["scan_id"] = scan_id
        result["project_id"] = project_id
        result["scanned_at"] = scanned_at
        result["mode"] = "real_local_scan"
        result["source"] = "DETERMINISTIC"
        result["tokens_used"] = 0
        if user_prompt:
            result["user_prompt"] = user_prompt
        advisory = None
        if advisory_provider:
            advisory = run_advisory_triage(advisory_provider, result, user_prompt=user_prompt)
            result["advisory"] = advisory
        entry = {
            "scan_id": scan_id,
            "project_id": project_id,
            "branch": result.get("branch", ""),
            "head_sha": result.get("head_sha", ""),
            "scanned_at": scanned_at,
            "stacks": result.get("stacks", []),
            "changed_count": len(result.get("changed_files") or []),
            "untracked_count": len(result.get("untracked_files") or []),
            "violation_count": len(result.get("scope_violations") or []),
            "finding_count": len(result.get("recommendations") or []),
            "advisory_provider": advisory["provider"] if advisory else None,
            "advisory_status": advisory["status"] if advisory else None,
            "result": result,
        }
        with scans_lock:
            existing = _load_scans()
            _save_scans([entry, *existing])
        return result

    @router.post("/scans/{scan_id}/advisory", dependencies=[Depends(require_auth)])
    def run_scan_advisory(scan_id: str, payload: dict) -> dict:
        provider = str(payload.get("provider") or "").strip().lower()
        user_prompt = str(payload.get("user_prompt") or "").strip()[:1000]
        if provider not in ADVISORY_PROVIDERS:
            raise HTTPException(status_code=422, detail=f"unsupported advisory provider '{provider}'")
        with scans_lock:
            entries = _load_scans()
            target = next((e for e in entries if e.get("scan_id") == scan_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="scan not found")
        advisory = run_advisory_triage(provider, target["result"], user_prompt=user_prompt)
        with scans_lock:
            entries = _load_scans()
            for entry in entries:
                if entry.get("scan_id") == scan_id:
                    entry["result"]["advisory"] = advisory
                    if user_prompt:
                        entry["result"]["user_prompt"] = user_prompt
                    entry["advisory_provider"] = advisory["provider"]
                    entry["advisory_status"] = advisory["status"]
                    _save_scans(entries)
                    return entry["result"]
        raise HTTPException(status_code=404, detail="scan not found")

    @router.get("/scans", dependencies=[Depends(require_auth)])
    def list_scans(project_id: Optional[str] = None) -> list[dict]:
        entries = _load_scans()
        if project_id:
            entries = [e for e in entries if e.get("project_id") == project_id]
        return [_scan_summary(e) for e in entries]

    @router.get("/scans/{scan_id}", dependencies=[Depends(require_auth)])
    def get_scan(scan_id: str) -> dict:
        for entry in _load_scans():
            if entry.get("scan_id") == scan_id:
                return entry["result"]
        raise HTTPException(status_code=404, detail="scan not found")

    @router.get("/findings", dependencies=[Depends(require_auth)])
    def list_findings(
        project_id: Optional[str] = None,
        scan_id: Optional[str] = None,
    ) -> list[dict]:
        entries = _load_scans()
        if scan_id:
            selected = [e for e in entries if e.get("scan_id") == scan_id]
        else:
            seen: set[str] = set()
            selected = []
            for entry in entries:
                pid = entry.get("project_id")
                if not pid or pid in seen:
                    continue
                if project_id and pid != project_id:
                    continue
                seen.add(pid)
                selected.append(entry)
        severity_rank = {"critical": 0, "warning": 1, "info": 2}
        all_findings: list[dict] = []
        for entry in selected:
            all_findings.extend(_findings_from_scan(entry))
        all_findings.sort(key=lambda f: (severity_rank.get(f["severity"], 3), f["title"].lower()))
        return all_findings

    @router.get("/notifications", dependencies=[Depends(require_auth)])
    def list_notifications() -> dict:
        items = notif_store.list_all()
        unread = sum(1 for item in items if not item.get("read"))
        return {
            "items": items,
            "unread_count": unread,
            "watcher_enabled": bool(watcher and watcher.enabled),
            "watcher_interval_s": watcher.interval_s if watcher else 0,
            "native_notifications": bool(watcher and watcher.native_notifications),
            "egress_bytes": 0,
            "tokens_used": 0,
        }

    @router.post("/notifications/read", dependencies=[Depends(require_auth)])
    def mark_notifications_read(payload: Optional[dict] = None) -> dict:
        nid = (payload or {}).get("notification_id")
        updated = notif_store.mark_read(str(nid) if nid else None)
        return {"updated": updated}

    @router.post("/notifications/check", dependencies=[Depends(require_auth)])
    def trigger_watcher_check() -> dict:
        active_watcher = watcher or RepoWatcher(
            project_paths=_all_project_paths(),
            allowed_projects=_all_allowed_projects(),
            store=notif_store,
            interval_s=0,
            native_notifications=settings.native_notifications,
        )
        created = active_watcher.scan_once()
        return {"created": created, "count": len(created), "egress_bytes": 0, "tokens_used": 0}

    @router.get("/metrics", dependencies=[Depends(require_auth)])
    def get_metrics() -> dict:
        records, _ = Ledger(ledger_path).read_events(strict=False)
        events = [event for event in records if event.agent != "mock"]
        runs, meta = events_to_runs(events)
        summary = compute_summary_metrics(runs, meta)
        strategies = compute_comparison(runs, events, by="strategy") if runs else {}
        models = compute_comparison(runs, events, by="model") if runs else {}
        return {"contains_simulations": len(records) != len(events), "excluded_simulations": len(records) - len(events), "overall": summary, "by_strategy": strategies, "by_model": models}

    @router.post("/workers/simulate", dependencies=[Depends(require_worker)])
    def simulate(db: Session = Depends(get_db)):
        # No client-controlled command, task id, cost or verdict.
        if "mock" not in settings.allowed_agents:
            raise HTTPException(403, "simulation disabled")
        attempt = run_once(db, ledger_path, "simulation-api", settings.max_concurrency)
        return {"processed": attempt is not None}

    @router.post("/workers/heartbeat", dependencies=[Depends(require_worker)])
    def worker_heartbeat(payload: WorkerHeartbeatRequest, db: Session = Depends(get_db)) -> dict:
        worker = record_heartbeat(
            db,
            worker_id=payload.worker_id,
            hostname=payload.hostname,
            platform=payload.platform,
            capabilities=payload.capabilities,
            current_task_id=payload.current_task_id,
        )
        return {"worker_id": worker.worker_id, "status": worker.status}

    return router


def _task_to_response(task: TaskRecord) -> TaskResponse:
    return TaskResponse(
        task_id=task.task_id,
        project_id=task.project_id,
        objective=task.objective,
        acceptance_criteria=task.acceptance_criteria,
        priority=task.priority,
        status=task.status,
        strategy=task.strategy,
        assigned_agent=task.assigned_agent,
        base_sha=task.base_sha,
        contract_path=task.contract_path,
        created_at=task.created_at,
        started_at=task.started_at,
        completed_at=task.completed_at,
        max_attempts=task.max_attempts,
        max_api_cost=task.max_api_cost,
        max_runtime=task.max_runtime,
        attempts_count=task.attempts_count,
        verification_status=task.verification_status,
        approval_status=task.approval_status,
        diff_sha256=task.diff_sha256,
        last_error=task.last_error,
    )
