import subprocess
from pathlib import Path

from patchtally.daemon import fingerprint_repo, poll_once, record_claim, register_repo


def _repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=path)
    subprocess.check_call(["git", "config", "user.email", "t@example.invalid"], cwd=path)
    subprocess.check_call(["git", "config", "user.name", "Test"], cwd=path)
    (path / "README.md").write_text("demo\n", encoding="utf-8")
    subprocess.check_call(["git", "add", "."], cwd=path)
    subprocess.check_call(["git", "commit", "-qm", "base"], cwd=path)
    return path


def test_daemon_emits_discrepancy_once(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    state = tmp_path / "state"
    register_repo(state, repo)
    record_claim(
        state,
        repo,
        claimed_done=True,
        status="PARTIAL",
        fingerprint=fingerprint_repo(repo),
    )
    (repo / ".env.local").write_text("SECRET=abc\n", encoding="utf-8")
    first = poll_once(state)
    assert len(first) == 1
    assert first[0]["status"] == "FALSE_DONE"
    assert first[0]["claimed_done"] is True
    assert poll_once(state) == []


def test_daemon_marks_clean_tree_change_as_stale_claim(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    state = tmp_path / "state"
    register_repo(state, repo)
    record_claim(
        state,
        repo,
        claimed_done=True,
        status="PARTIAL",
        fingerprint=fingerprint_repo(repo),
    )
    (repo / "notes.txt").write_text("later edit\n", encoding="utf-8")
    events = poll_once(state)
    assert len(events) == 1
    assert events[0]["status"] == "STALE_CLAIM"


def test_daemon_ignores_unclaimed_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    state = tmp_path / "state"
    register_repo(state, repo)
    record_claim(
        state,
        repo,
        claimed_done=False,
        status="PARTIAL",
        fingerprint=fingerprint_repo(repo),
    )
    (repo / ".env.local").write_text("SECRET=abc\n", encoding="utf-8")
    assert poll_once(state) == []
