"""Tests for the zero-egress repo watcher and notifications API."""
from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.watcher import NotificationStore, RepoWatcher


def _init_repo_with_violation(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
    (repo_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)
    wf = repo_dir / ".github" / "workflows" / "release.yml"
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text("name: Release\n", encoding="utf-8")


def test_watcher_emits_only_new_violations_without_spam(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo_with_violation(repo)
    sent: list[tuple[str, str]] = []
    store = NotificationStore(tmp_path / "notifications.json")
    watcher = RepoWatcher(
        project_paths={"demo": str(repo)},
        allowed_projects=("demo",),
        store=store,
        interval_s=0,
        native_notifications=True,
        notifier=lambda title, body: sent.append((title, body)) or True,
    )

    first = watcher.scan_once()
    assert first
    assert len(sent) == len(first)
    assert all(n["source"] == "DETERMINISTIC" for n in first)

    # Re-scanning the unchanged repo must not emit duplicate notifications.
    second = watcher.scan_once()
    assert second == []
    assert len(sent) == len(first)


def test_notifications_api_check_and_mark_read(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo_with_violation(repo)
    token = "n" * 40
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        api_token=token,
        allowed_projects=("demo",),
        project_paths={"demo": str(repo)},
        allowed_agents=("mock",),
        watch_interval_s=0,
        native_notifications=False,
    )
    app = create_app(settings=settings, ledger_path=tmp_path / "ledger.jsonl")
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}

    initial = client.get("/notifications", headers=headers).json()
    assert initial["items"] == []
    assert initial["unread_count"] == 0
    assert initial["egress_bytes"] == 0
    assert initial["tokens_used"] == 0

    check = client.post("/notifications/check", headers=headers).json()
    assert check["count"] >= 1
    assert check["egress_bytes"] == 0
    assert check["tokens_used"] == 0

    after = client.get("/notifications", headers=headers).json()
    assert after["unread_count"] == check["count"]

    marked = client.post("/notifications/read", json={}, headers=headers).json()
    assert marked["updated"] == check["count"]
    assert client.get("/notifications", headers=headers).json()["unread_count"] == 0
