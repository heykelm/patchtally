"""Zero-egress repository watcher with native OS notifications (`patchtally watch`)."""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import typer

from .scanner import scan_repository


def send_native_notification(title: str, body: str) -> bool:
    """Send a best-effort local desktop notification (no network egress)."""
    system = platform.system()
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')[:80]
    safe_body = body.replace("\\", "\\\\").replace('"', '\\"')[:200]
    try:
        if system == "Darwin":
            osascript = shutil.which("osascript")
            if not osascript:
                return False
            script = f'display notification "{safe_body}" with title "{safe_title}"'
            proc = subprocess.run([osascript, "-e", script], capture_output=True, timeout=5, check=False)
            return proc.returncode == 0
        if system == "Linux":
            notify_send = shutil.which("notify-send")
            if not notify_send:
                return False
            proc = subprocess.run([notify_send, title[:80], body[:200]], capture_output=True, timeout=5, check=False)
            return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
    return False


def watch_once(
    repo_path: Path,
    *,
    seen: set[str],
    base_ref: str = "HEAD",
    notify: bool = True,
    notifier: Optional[Callable[[str, str], bool]] = None,
) -> tuple[list[dict], set[str]]:
    """Run one read-only scan and return only NEW violations/critical findings."""
    result = scan_repository(repo_path, base_ref=base_ref).to_dict()
    repo_name = repo_path.resolve().name or "repository"
    current: set[str] = set()
    alerts: list[dict] = []

    for path in result.get("scope_violations") or []:
        key = f"violation:{path}"
        current.add(key)
        if key not in seen:
            alerts.append({
                "severity": "critical",
                "fingerprint": key,
                "title": f"{repo_name}: protected file touched",
                "body": str(path),
                "detected_at": datetime.now(timezone.utc).isoformat(),
            })

    for rec in result.get("recommendations") or []:
        if str(rec.get("severity") or "").lower() != "critical":
            continue
        title = str(rec.get("title") or "Critical finding")
        key = f"critical:{title}"
        current.add(key)
        if key not in seen:
            alerts.append({
                "severity": "critical",
                "fingerprint": key,
                "title": f"{repo_name}: {title}",
                "body": str(rec.get("reason") or title),
                "detected_at": datetime.now(timezone.utc).isoformat(),
            })

    if notify and alerts:
        emit = notifier or send_native_notification
        for alert in alerts:
            emit(alert["title"], alert["body"])

    return alerts, current


def register_watch(app: typer.Typer) -> None:
    @app.command("watch")
    def watch(
        path: Path = typer.Argument(Path("."), help="Local Git repository path to watch."),
        interval: int = typer.Option(15, "--interval", "-i", min=2, help="Polling interval in seconds."),
        base_ref: str = typer.Option("HEAD", "--base-ref", help="Git base ref to compare against."),
        no_notify: bool = typer.Option(False, "--no-notify", help="Disable native OS desktop notifications."),
        once: bool = typer.Option(False, "--once", help="Run a single check and exit (1 if new alerts)."),
        json_output: bool = typer.Option(False, "--json", help="Emit alerts as JSON."),
    ) -> None:
        """Watch a local repo (0 tokens, 0 egress) and notify on new violations."""
        repo = path.resolve()
        if not repo.is_dir():
            typer.echo(f"Error: directory not found: {repo}", err=True)
            raise typer.Exit(code=2)

        seen: set[str] = set()
        if once:
            try:
                alerts, _ = watch_once(repo, seen=seen, base_ref=base_ref, notify=not no_notify)
            except (OSError, ValueError) as exc:
                typer.echo(f"Error: {exc}", err=True)
                raise typer.Exit(code=2)
            if json_output:
                typer.echo(json.dumps({
                    "repo": str(repo),
                    "alerts": alerts,
                    "count": len(alerts),
                    "egress_bytes": 0,
                    "tokens_used": 0,
                }, indent=2))
            elif alerts:
                for a in alerts:
                    typer.echo(f"[CRITICAL] {a['title']} — {a['body']}")
            else:
                typer.echo(f"OK — no new critical violations in {repo.name} (0 tokens, 0 egress).")
            if alerts:
                raise typer.Exit(code=1)
            return

        if not json_output:
            mode = "terminal only" if no_notify else "terminal + native notifications"
            typer.echo(f"Watching {repo.name} every {interval}s ({mode}, 0 tokens, 0 egress). Ctrl+C to stop.")
        try:
            while True:
                try:
                    alerts, seen = watch_once(repo, seen=seen, base_ref=base_ref, notify=not no_notify)
                    if alerts:
                        if json_output:
                            typer.echo(json.dumps({"alerts": alerts, "egress_bytes": 0, "tokens_used": 0}))
                        else:
                            for a in alerts:
                                typer.echo(f"[CRITICAL] {a['title']} — {a['body']}")
                except (OSError, ValueError) as exc:
                    typer.echo(f"Warning: {exc}", err=True)
                time.sleep(interval)
        except KeyboardInterrupt:
            if not json_output:
                typer.echo("Stopped.")
