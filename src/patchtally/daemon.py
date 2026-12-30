"""Continuous local watcher for claimed Git trees. Zero tokens, zero egress."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from .gitstate import capture, git

_LOCK = threading.Lock()


def default_state_dir() -> Path:
    override = os.environ.get("PATCHTALLY_DAEMON_STATE")
    if override:
        return Path(override)
    try:
        git_dir = git(Path.cwd(), "rev-parse", "--absolute-git-dir").decode("utf-8", "replace").strip()
        return Path(git_dir) / "patchtally" / "daemon"
    except (OSError, ValueError):
        return Path.cwd() / ".patchtally" / "daemon"


def _state_path(state_dir: Path) -> Path:
    return Path(state_dir) / "state.json"


def _empty_state() -> dict[str, Any]:
    return {"repos": {}, "claims": {}, "emitted": {}}


def load_state(state_dir: Path) -> dict[str, Any]:
    path = _state_path(state_dir)
    if not path.is_file():
        return _empty_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_state()
    if not isinstance(raw, dict):
        return _empty_state()
    state = _empty_state()
    for key in state:
        value = raw.get(key)
        if isinstance(value, dict):
            state[key] = value
    return state


def save_state(state_dir: Path, state: dict[str, Any]) -> None:
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = _state_path(state_dir)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def repo_root(path: Path) -> Path:
    resolved = Path(path).resolve(strict=True)
    return Path(git(resolved, "rev-parse", "--show-toplevel").decode("utf-8", "replace").strip())


def fingerprint_repo(path: Path) -> str:
    root = repo_root(path)
    snapshot = capture(root, "HEAD", strict=False)
    payload = {
        "head": snapshot.head,
        "changed": snapshot.changed,
        "untracked": snapshot.untracked,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


def register_repo(state_dir: Path, path: Path | str) -> dict[str, Any]:
    root = repo_root(Path(path))
    with _LOCK:
        state = load_state(state_dir)
        entry = {"path": str(root), "registered_at": datetime.now(timezone.utc).isoformat()}
        state["repos"][str(root)] = entry
        save_state(state_dir, state)
    return entry


def record_claim(
    state_dir: Path,
    path: Path | str,
    *,
    claimed_done: bool,
    status: str,
    fingerprint: str | None = None,
) -> dict[str, Any]:
    root = repo_root(Path(path))
    digest = fingerprint or fingerprint_repo(root)
    claim = {
        "path": str(root),
        "claimed_done": bool(claimed_done),
        "status": status,
        "fingerprint": digest,
        "claimed_at": datetime.now(timezone.utc).isoformat(),
    }
    with _LOCK:
        state = load_state(state_dir)
        state["repos"][str(root)] = {"path": str(root), "registered_at": claim["claimed_at"]}
        state["claims"][str(root)] = claim
        save_state(state_dir, state)
    return claim


def _current_status(path: Path, claimed_done: bool) -> str:
    from .mcp_server import _run_verify_tool

    report = _run_verify_tool({"path": str(path), "claimed_done": claimed_done})
    return str(report["status"])


def poll_once(state_dir: Path) -> list[dict[str, Any]]:
    """Return new discrepancy events for claimed repos whose Git tree changed."""
    events: list[dict[str, Any]] = []
    with _LOCK:
        state = load_state(state_dir)
        claims = dict(state.get("claims") or {})
        emitted = dict(state.get("emitted") or {})

    for path_str, claim in claims.items():
        if not claim.get("claimed_done"):
            continue
        root = Path(path_str)
        if not root.is_dir():
            continue
        try:
            current = fingerprint_repo(root)
        except (OSError, ValueError):
            continue
        if current == claim.get("fingerprint"):
            continue
        if emitted.get(path_str) == current:
            continue
        try:
            status = _current_status(root, True)
        except (OSError, ValueError):
            status = "UNVERIFIABLE"
        # FALSE_DONE stays reserved for a contradicted completion claim.
        # A later tree change with no such contradiction is a stale claim.
        if status not in {"FALSE_DONE", "REGRESSION"}:
            status = "STALE_CLAIM"
        event = {
            "type": "verdict",
            "path": path_str,
            "claimed_done": True,
            "previous_status": claim.get("status"),
            "status": status,
            "reason": "Git tree changed after the agent claimed the task was done.",
            "fingerprint": current,
        }
        events.append(event)
        with _LOCK:
            state = load_state(state_dir)
            state["emitted"][path_str] = current
            save_state(state_dir, state)
    return events


def run_daemon(
    state_dir: Path,
    *,
    interval_s: float = 2.0,
    once: bool = False,
    on_event=None,
    stop_event: threading.Event | None = None,
) -> list[dict[str, Any]]:
    """Poll registered claimed repos until stopped. `once` returns after one pass."""
    collected: list[dict[str, Any]] = []
    stopper = stop_event or threading.Event()
    while not stopper.is_set():
        events = poll_once(state_dir)
        collected.extend(events)
        if on_event:
            for event in events:
                on_event(event)
        if once:
            break
        stopper.wait(max(0.2, float(interval_s)))
    return collected
