import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from patchtally.cli import DEFAULT, app
from patchtally.contract import Scope
from patchtally.gitstate import capture, repo_root

runner = CliRunner()


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=root,
        text=True,
        stderr=subprocess.PIPE,
    ).strip()


def _init_repo(root: Path) -> Path:
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.invalid")
    _git(root, "config", "user.name", "Test")
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("v1\n", encoding="utf-8")
    (root / ".gitignore").write_text("*.tmp\nignored_dir/\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "initial")
    return root


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    return _init_repo(tmp_path)


def test_deleted_files_unstaged_and_staged(git_repo: Path) -> None:
    (git_repo / "extra.py").write_text("extra\n", encoding="utf-8")
    _git(git_repo, "add", "extra.py")
    _git(git_repo, "commit", "-qm", "add extra")

    # Unstaged deletion
    (git_repo / "src" / "app.py").unlink()
    # Staged deletion
    _git(git_repo, "rm", "-q", "extra.py")

    snap = capture(git_repo, "HEAD")
    assert snap.changed == ["extra.py", "src/app.py"]
    assert snap.untracked == []


def test_renamed_file_exposes_both_paths_staged_and_committed(git_repo: Path) -> None:
    base_sha = _git(git_repo, "rev-parse", "HEAD")

    _git(git_repo, "mv", "src/app.py", "src/renamed.py")
    snap_staged = capture(git_repo, "HEAD")
    assert snap_staged.changed == ["src/app.py", "src/renamed.py"]
    assert snap_staged.untracked == []

    _git(git_repo, "commit", "-qm", "rename app")
    snap_committed = capture(git_repo, base_sha)
    assert snap_committed.base == base_sha
    assert snap_committed.changed == ["src/app.py", "src/renamed.py"]
    assert snap_committed.untracked == []


def test_manual_rename_delete_plus_untracked(git_repo: Path) -> None:
    content = (git_repo / "src" / "app.py").read_text(encoding="utf-8")
    (git_repo / "src" / "app.py").unlink()
    (git_repo / "src" / "app_copy.py").write_text(content, encoding="utf-8")

    snap = capture(git_repo, "HEAD")
    assert snap.changed == ["src/app.py", "src/app_copy.py"]
    assert snap.untracked == ["src/app_copy.py"]


def test_staged_and_unstaged_modifications_read_only(git_repo: Path) -> None:
    (git_repo / "unstaged.py").write_text("u1\n", encoding="utf-8")
    _git(git_repo, "add", "unstaged.py")
    _git(git_repo, "commit", "-qm", "add unstaged")

    # Staged modification
    (git_repo / "src" / "app.py").write_text("v2\n", encoding="utf-8")
    _git(git_repo, "add", "src/app.py")
    # Unstaged modification
    (git_repo / "unstaged.py").write_text("u2\n", encoding="utf-8")
    # Staged new file
    (git_repo / "added.py").write_text("new\n", encoding="utf-8")
    _git(git_repo, "add", "added.py")

    status_before = _git(git_repo, "status", "--porcelain")
    snap = capture(git_repo, "HEAD")
    status_after = _git(git_repo, "status", "--porcelain")

    assert status_before == status_after
    assert snap.changed == ["added.py", "src/app.py", "unstaged.py"]
    assert snap.untracked == []


def test_unicode_and_whitespace_filenames(git_repo: Path) -> None:
    tracked_dir = git_repo / "données"
    tracked_dir.mkdir()
    tracked_file = tracked_dir / "résumé final.txt"
    tracked_file.write_text("v1\n", encoding="utf-8")
    _git(git_repo, "add", str(tracked_file.relative_to(git_repo)))
    _git(git_repo, "commit", "-qm", "add unicode file")

    tracked_file.write_text("v2\n", encoding="utf-8")
    untracked_dir = git_repo / "café été"
    untracked_dir.mkdir()
    (untracked_dir / "nouveau fichier.py").write_text("x = 1\n", encoding="utf-8")
    (git_repo / "日本語 ファイル.md").write_text("# titre\n", encoding="utf-8")

    snap = capture(git_repo, "HEAD")
    assert snap.untracked == [
        "café été/nouveau fichier.py",
        "日本語 ファイル.md",
    ]
    assert snap.changed == [
        "café été/nouveau fichier.py",
        "données/résumé final.txt",
        "日本語 ファイル.md",
    ]


def test_ignored_and_untracked_files(git_repo: Path) -> None:
    (git_repo / "debug.tmp").write_text("ignored\n", encoding="utf-8")
    (git_repo / "ignored_dir").mkdir()
    (git_repo / "ignored_dir" / "secret.log").write_text("ignored\n", encoding="utf-8")
    (git_repo / "notes.txt").write_text("untracked\n", encoding="utf-8")
    (git_repo / "src" / "helper.py").write_text("untracked\n", encoding="utf-8")

    snap = capture(git_repo, "HEAD")
    assert snap.untracked == ["notes.txt", "src/helper.py"]
    assert snap.changed == ["notes.txt", "src/helper.py"]


def test_branch_switch_and_merge_base(git_repo: Path) -> None:
    common_base = _git(git_repo, "rev-parse", "HEAD")

    _git(git_repo, "checkout", "-qb", "feature")
    (git_repo / "feat.py").write_text("feature\n", encoding="utf-8")
    _git(git_repo, "add", "feat.py")
    _git(git_repo, "commit", "-qm", "feature commit")
    feature_head = _git(git_repo, "rev-parse", "HEAD")

    _git(git_repo, "checkout", "-q", "main")
    (git_repo / "main_only.py").write_text("main\n", encoding="utf-8")
    _git(git_repo, "add", "main_only.py")
    _git(git_repo, "commit", "-qm", "main commit")

    _git(git_repo, "checkout", "-q", "feature")

    # Non-strict mode uses merge-base(main, feature) == common_base
    snap = capture(git_repo, "main", strict=False)
    assert snap.base == common_base
    assert snap.head == feature_head
    assert snap.changed == ["feat.py"]

    # Strict mode rejects non-ancestor target ref
    with pytest.raises(ValueError, match="ambiguous or unrelated base"):
        capture(git_repo, "main", strict=True)

    # Strict mode accepts explicit ancestor SHA
    snap_strict = capture(git_repo, common_base, strict=True)
    assert snap_strict.base == common_base
    assert snap_strict.changed == ["feat.py"]


def test_ambiguous_crisscross_merge_base_raises(git_repo: Path) -> None:
    _git(git_repo, "checkout", "-qb", "b1")
    (git_repo / "b1.txt").write_text("1\n", encoding="utf-8")
    _git(git_repo, "add", "b1.txt")
    _git(git_repo, "commit", "-qm", "b1")

    _git(git_repo, "checkout", "-q", "main")
    _git(git_repo, "checkout", "-qb", "b2")
    (git_repo / "b2.txt").write_text("2\n", encoding="utf-8")
    _git(git_repo, "add", "b2.txt")
    _git(git_repo, "commit", "-qm", "b2")

    # Crisscross merge produces two merge-bases between b1 and b2
    b1_sha = _git(git_repo, "rev-parse", "b1")
    b2_sha = _git(git_repo, "rev-parse", "b2")
    _git(git_repo, "checkout", "-q", "b1")
    _git(git_repo, "merge", "--no-ff", "-qm", "merge b2", b2_sha)
    _git(git_repo, "checkout", "-q", "b2")
    _git(git_repo, "merge", "--no-ff", "-qm", "merge b1", b1_sha)

    with pytest.raises(ValueError, match="ambiguous or unrelated base"):
        capture(git_repo, "b1")


def test_unrelated_orphan_branch_raises(git_repo: Path) -> None:
    _git(git_repo, "checkout", "--orphan", "orphan")
    _git(git_repo, "rm", "-rfq", ".")
    (git_repo / "orphan.txt").write_text("alone\n", encoding="utf-8")
    _git(git_repo, "add", "orphan.txt")
    _git(git_repo, "commit", "-qm", "orphan")

    with pytest.raises(ValueError, match="Git merge-base failed"):
        capture(git_repo, "main")


@pytest.mark.parametrize("bad_ref", ["nonexistent-ref", "--help", "HEAD^{tree}"])
def test_invalid_git_reference_raises(git_repo: Path, bad_ref: str) -> None:
    with pytest.raises(ValueError):
        capture(git_repo, bad_ref)


def test_symlinks_tracked_untracked_and_broken(git_repo: Path) -> None:
    untracked_link = git_repo / "link_untracked.py"
    os.symlink("src/app.py", untracked_link)

    staged_link = git_repo / "link_staged.py"
    os.symlink("src/app.py", staged_link)
    _git(git_repo, "add", "link_staged.py")

    broken_link = git_repo / "link_broken"
    os.symlink("/nonexistent/outside/target", broken_link)

    snap = capture(git_repo, "HEAD")
    assert snap.untracked == ["link_broken", "link_untracked.py"]
    assert snap.changed == ["link_broken", "link_staged.py", "link_untracked.py"]


def test_repo_without_commits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "README.txt").write_text("hello\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Git rev-parse failed"):
        capture(tmp_path, "HEAD")

    monkeypatch.chdir(tmp_path)
    assert repo_root() == tmp_path.resolve()

    (tmp_path / ".patchtally.yml").write_text(DEFAULT, encoding="utf-8")
    result = runner.invoke(app, ["verify"])
    assert result.exit_code == 2
    assert json.loads(result.stdout)["status"] == "UNVERIFIABLE"


def test_unresolved_conflicts_raise(git_repo: Path) -> None:
    _git(git_repo, "checkout", "-qb", "side")
    (git_repo / "src" / "app.py").write_text("side\n", encoding="utf-8")
    _git(git_repo, "commit", "-am", "side")

    _git(git_repo, "checkout", "-q", "main")
    (git_repo / "src" / "app.py").write_text("main\n", encoding="utf-8")
    _git(git_repo, "commit", "-am", "main")

    proc = subprocess.run(
        ["git", "merge", "side"],
        cwd=git_repo,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.returncode != 0

    with pytest.raises(ValueError, match="unresolved Git conflicts"):
        capture(git_repo, "HEAD")


def test_scope_violations_forbidden_outside_and_missing(git_repo: Path) -> None:
    (git_repo / ".env.local").write_text("SECRET=123\n", encoding="utf-8")
    (git_repo / "docs").mkdir()
    (git_repo / "docs" / "notes.md").write_text("note\n", encoding="utf-8")
    (git_repo / "src" / "app.py").write_text("v2\n", encoding="utf-8")

    snap = capture(git_repo, "HEAD")
    scope = Scope(
        allowed=["src/**"],
        forbidden=[".env*"],
        required_changed=["src/app.py", "src/missing.py"],
    )
    assert scope.violations(snap.changed) == [
        "forbidden: .env.local",
        "outside scope: docs/notes.md",
        "missing change: src/missing.py",
    ]


def test_scope_violations_forbidden_overrides_allowed_and_catches_rename(
    git_repo: Path,
) -> None:
    _git(git_repo, "mv", "src/app.py", "src/new_app.py")
    (git_repo / ".env").write_text("TOKEN=abc\n", encoding="utf-8")

    snap = capture(git_repo, "HEAD")
    scope = Scope(allowed=["**"], forbidden=["src/app.py", ".env*"])
    assert scope.violations(snap.changed) == [
        "forbidden: .env",
        "forbidden: src/app.py",
    ]


def test_cli_verify_scope_violation_flags_false_done(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(git_repo)
    assert runner.invoke(app, ["init"]).exit_code == 0
    _git(git_repo, "add", ".patchtally.yml")
    _git(git_repo, "commit", "-qm", "add policy")

    (git_repo / ".env.prod").write_text("SECRET_KEY=topsecret\n", encoding="utf-8")

    res_partial = runner.invoke(app, ["verify"])
    assert res_partial.exit_code == 1
    data_partial = json.loads(res_partial.stdout)
    assert data_partial["status"] == "PARTIAL"
    assert data_partial["violations"] == ["forbidden: .env.prod"]

    res_false_done = runner.invoke(app, ["verify", "--claimed-done"])
    assert res_false_done.exit_code == 1
    data_false_done = json.loads(res_false_done.stdout)
    assert data_false_done["status"] == "FALSE_DONE"
    assert data_false_done["violations"] == ["forbidden: .env.prod"]
    assert "topsecret" not in res_false_done.stdout


def test_capture_from_subdirectory_uses_repo_paths(git_repo):
    src = git_repo / "src"
    (src / "app.py").write_text("v2")
    (src / "new.py").touch()
    (git_repo / "outside.py").touch()
    snap = capture(src, "HEAD")
    assert snap == capture(git_repo, "HEAD")
    assert snap.untracked == ["outside.py", "src/new.py"]


def test_external_link_is_reported_before_execution(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    _init_repo(root)
    monkeypatch.chdir(root)
    (root / ".patchtally.yml").write_text(DEFAULT)
    (tmp_path / "private").write_text("external data")
    (root / "link").symlink_to("../private")
    (root / "local").symlink_to("src/app.py")
    result = runner.invoke(app, ["verify", "--claimed-done"])
    report = json.loads(result.stdout)
    assert report["violations"] == ["external symlink: link"]
    assert report["status"] == "FALSE_DONE"
    assert "external data" not in result.stdout
