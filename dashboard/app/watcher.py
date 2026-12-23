"""Zero-egress local repository watcher with optional native macOS notifications.

Polls configured local Git repositories using `patchtally.scanner.scan_repository`
(0 LLM tokens, 0 bytes network egress). Emits a notification only when a NEW scope
violation or critical finding appears for a repository (no duplicate spam).
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from patchtally.scanner import scan_repository

_MAX_NOTIFICATIONS = 100


def _send_native_notification(title: str, body: str) -> bool:
    """Send a best-effort native macOS notification via osascript (no network)."""
    if platform.system() != "Darwin":
        return False
    osascript = shutil.which("osascript")
    if not osascript:
        return False
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')[:80]
    safe_body = body.replace("\\", "\\\\").replace('"', '\\"')[:200]
    script = f'display notification "{safe_body}" with title "{safe_title}"'
    try:
        proc = subprocess.run(
            [osascript, "-e", script],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class NotificationStore:
    """Thread-safe JSON-backed notification log stored beside the orchestrator ledger."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def list_all(self) -> list[dict]:
        with self._lock:
            return self._load_unlocked()

    def _load_unlocked(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return raw if isinstance(raw, list) else []

    def _save_unlocked(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(items[:_MAX_NOTIFICATIONS], indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def add(
        self,
        *,
        project_id: str,
        severity: str,
        title: str,
        body: str,
        fingerprint: str,
        source: str = "DETERMINISTIC",
    ) -> dict:
        item = {
            "notification_id": f"ntf-{uuid.uuid4().hex[:10]}",
            "project_id": project_id,
            "severity": severity,
            "title": title,
            "body": body,
            "fingerprint": fingerprint,
            "source": source,
            "read": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            items = self._load_unlocked()
            self._save_unlocked([item, *items])
        return item

    def mark_read(self, notification_id: Optional[str] = None) -> int:
        with self._lock:
            items = self._load_unlocked()
            updated = 0
            for item in items:
                if notification_id is None or item.get("notification_id") == notification_id:
                    if not item.get("read"):
                        item["read"] = True
                        updated += 1
            if updated:
                self._save_unlocked(items)
            return updated


class RepoWatcher:
    """Periodic zero-token watcher that notifies on NEW violations only."""

    def __init__(
        self,
        *,
        project_paths: dict[str, str],
        allowed_projects: tuple[str, ...],
        store: NotificationStore,
        interval_s: int = 0,
        native_notifications: bool = False,
        notifier: Optional[Callable[[str, str], bool]] = None,
    ) -> None:
        self.project_paths = {
            k: v for k, v in project_paths.items() if (not allowed_projects or k in allowed_projects) and v
        }
        self.store = store
        self.interval_s = max(0, int(interval_s))
        self.native_notifications = native_notifications
        self._notifier = notifier or _send_native_notification
        self._seen: dict[str, set[str]] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._scan_lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.interval_s > 0 and bool(self.project_paths)

    def start(self) -> None:
        if not self.enabled or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="patchtally-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        # Run first check shortly after startup, then every interval_s.
        if self._stop.wait(2.0):
            return
        while not self._stop.is_set():
            try:
                self.scan_once()
            except Exception:
                pass
            if self._stop.wait(float(self.interval_s)):
                break

    def scan_once(self) -> list[dict]:
        """Scan all configured repositories once and emit notifications for new violations."""
        created: list[dict] = []
        with self._scan_lock:
            for project_id, raw_path in self.project_paths.items():
                path = Path(raw_path)
                if not path.is_dir():
                    continue
                try:
                    result = scan_repository(path, base_ref="HEAD").to_dict()
                except (OSError, ValueError):
                    continue
                current_keys: set[str] = set()
                new_items: list[tuple[str, str, str, str]] = []

                for v in result.get("scope_violations") or []:
                    key = f"violation:{v}"
                    current_keys.add(key)
                    if key not in self._seen.get(project_id, set()):
                        new_items.append(
                            (
                                "critical",
                                f"{project_id}: protected file touched",
                                str(v),
                                key,
                            )
                        )

                for rec in result.get("recommendations") or []:
                    if str(rec.get("severity") or "").lower() != "critical":
                        continue
                    title = str(rec.get("title") or "Critical finding")
                    key = f"critical:{title}"
                    current_keys.add(key)
                    if key not in self._seen.get(project_id, set()):
                        new_items.append(
                            (
                                "critical",
                                f"{project_id}: {title}",
                                str(rec.get("reason") or title),
                                key,
                            )
                        )

                self._seen[project_id] = current_keys
                for severity, title, body, key in new_items:
                    item = self.store.add(
                        project_id=project_id,
                        severity=severity,
                        title=title,
                        body=body,
                        fingerprint=key,
                        source="DETERMINISTIC",
                    )
                    created.append(item)
                    if self.native_notifications:
                        self._notifier(title, body)
        return created
