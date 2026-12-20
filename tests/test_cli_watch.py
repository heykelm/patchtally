"""Tests for `patchtally watch` zero-egress watcher CLI."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from patchtally.cli import app
from patchtally.cli_watch import watch_once


def _init_repo(repo: Path, *, with_violation: bool = False) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    if with_violation:
        wf = repo / ".github" / "workflows" / "ci.yml"
        wf.parent.mkdir(parents=True, exist_ok=True)
        wf.write_text("name: CI\n", encoding="utf-8")


def test_watch_once_emits_only_new_alerts(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo, with_violation=True)
    sent: list[tuple[str, str]] = []

    alerts, seen = watch_once(
        repo,
        seen=set(),
        notify=True,
        notifier=lambda title, body: sent.append((title, body)) or True,
    )
    assert alerts
    assert len(sent) == len(alerts)

    # Second sweep without changes must stay silent (no spam).
    alerts_again, _ = watch_once(
        repo,
        seen=seen,
        notify=True,
        notifier=lambda title, body: sent.append((title, body)) or True,
    )
    assert alerts_again == []
    assert len(sent) == len(alerts)


def test_watch_cli_once_json_clean_and_violation(tmp_path: Path) -> None:
    runner = CliRunner()
    clean = tmp_path / "clean"
    _init_repo(clean, with_violation=False)
    res_clean = runner.invoke(app, ["watch", str(clean), "--once", "--no-notify", "--json"])
    assert res_clean.exit_code == 0
    payload_clean = json.loads(res_clean.stdout)
    assert payload_clean["count"] == 0
    assert payload_clean["egress_bytes"] == 0
    assert payload_clean["tokens_used"] == 0

    dirty = tmp_path / "dirty"
    _init_repo(dirty, with_violation=True)
    res_dirty = runner.invoke(app, ["watch", str(dirty), "--once", "--no-notify", "--json"])
    assert res_dirty.exit_code == 1
    payload_dirty = json.loads(res_dirty.stdout)
    assert payload_dirty["count"] >= 1
    assert payload_dirty["egress_bytes"] == 0
    assert payload_dirty["tokens_used"] == 0
