import subprocess
from pathlib import Path

from patchtally.scanner import scan_repository


def _git(root: Path, *args: str) -> None:
    subprocess.check_call(["git", *args], cwd=root)


def test_scan_python_repo_detects_stack_tests_and_violations(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_ok.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")

    (tmp_path / ".env.local").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / "new_file.py").write_text("x = 1\n", encoding="utf-8")

    result = scan_repository(tmp_path)
    assert result.tokens_used == 0
    assert result.branch == "main"
    assert "python" in result.stacks
    assert "tests" in result.test_paths
    assert "new_file.py" in result.untracked_files
    assert "forbidden: .env.local" in result.scope_violations
    assert "pytest" in result.suggested_yaml


def test_scan_node_nextjs_and_flutter_detection(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "package.json").write_text('{"name":"web"}\n', encoding="utf-8")
    (tmp_path / "next.config.mjs").write_text("export default {}\n", encoding="utf-8")
    (tmp_path / "pubspec.yaml").write_text("name: app\n", encoding="utf-8")
    (tmp_path / "test").mkdir()
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")

    result = scan_repository(tmp_path)
    assert "node" in result.stacks
    assert "nextjs" in result.stacks
    assert "flutter" in result.stacks
    assert "test" in result.test_paths
    assert result.scope_violations == []


def test_scan_monorepo_subdirectories_and_recommendations(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "apps" / "web").mkdir(parents=True)
    (tmp_path / "apps" / "web" / "package.json").write_text('{"name":"web"}\n', encoding="utf-8")
    (tmp_path / "apps" / "web" / "next.config.ts").write_text("export default {}\n", encoding="utf-8")
    (tmp_path / "apps" / "mobile").mkdir(parents=True)
    (tmp_path / "apps" / "mobile" / "pubspec.yaml").write_text("name: app\n", encoding="utf-8")
    (tmp_path / "apps" / "mobile" / "test").mkdir()
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")

    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
    (tmp_path / ".repotwin").mkdir()
    (tmp_path / ".repotwin" / "report.html").write_text("hi\n", encoding="utf-8")

    result = scan_repository(tmp_path)
    assert "node" in result.stacks
    assert "nextjs" in result.stacks
    assert "flutter" in result.stacks
    assert "apps/mobile/test" in result.test_paths
    assert any(g["path"] == ".repotwin/" for g in result.grouped_untracked)
    assert any(r["severity"] == "critical" for r in result.recommendations)
    assert "PatchTally Guardrails" in result.agent_rules_snippet


def test_scan_detects_nested_git_repos_and_sensitive_sessions(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "README.md").write_text("root\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")

    # Nested Git repo
    sub = tmp_path / "backend"
    sub.mkdir()
    _git(sub, "init", "-q", "-b", "main")

    # Sensitive session/key files
    auth_dir = tmp_path / "scratch" / "auth_info"
    auth_dir.mkdir(parents=True)
    (auth_dir / "session.json").write_text("{}\n", encoding="utf-8")
    (tmp_path / "private.key").write_text("dummy\n", encoding="utf-8")

    result = scan_repository(tmp_path)
    assert "backend" in result.nested_repos
    assert any("auth_info" in p for p in result.sensitive_hits)
    assert any("private.key" in p for p in result.sensitive_hits)
    assert any("Sensitive session/key" in r["title"] for r in result.recommendations)
    assert any("Nested Git repositories" in r["title"] for r in result.recommendations)


def test_diagnostics_use_literal_read_only_paths():
    import shlex
    from patchtally.scanner import _diagnostic

    for path in ["-key's $ sample.pem", ":(glob)*.key", "a; b.pem"]:
        assert shlex.split(_diagnostic(path)) == [
            "git", "--no-optional-locks", "--literal-pathspecs", "status", "--short", "--", path
        ]
    assert _diagnostic("a\nb.key") == "git --no-optional-locks status --short"


def test_scan_skips_placeholder_npm_test_and_prefers_unittest_when_no_pytest_in_venv(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "node_modules").mkdir()
    (tmp_path / "web" / "package.json").write_text(
        '{"name":"web","scripts":{"lint":"next lint","test":"echo \\"Error: no test specified\\" && exit 1"}}\n',
        encoding="utf-8",
    )
    (tmp_path / "pyapp").mkdir()
    (tmp_path / "pyapp" / "requirements.txt").write_text("requests\n", encoding="utf-8")
    (tmp_path / "pyapp" / "tests").mkdir()
    (tmp_path / "pyapp" / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / "pyapp" / ".venv" / "bin" / "python").write_text("#!/bin/sh\n", encoding="utf-8")
    _git(tmp_path, "add", "web", "pyapp/requirements.txt")
    _git(tmp_path, "commit", "-qm", "base")

    result = scan_repository(tmp_path)
    check_ids = [c["id"] for c in result.suggested_checks]
    assert "node_web" not in check_ids
    assert "node_web_lint" in check_ids
    assert "unittest_pyapp" in check_ids
    chk = next(c for c in result.suggested_checks if c["id"] == "unittest_pyapp")
    assert chk["cwd"] == "pyapp"
    assert chk["argv"] == [".venv/bin/python", "-m", "unittest", "discover", "-s", "tests"]


def test_scan_skips_js_checks_when_node_modules_missing(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text(
        '{"name":"web","scripts":{"lint":"next lint","build":"next build","test":"vitest"}}\n',
        encoding="utf-8",
    )
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")

    result = scan_repository(tmp_path)
    assert "node" in result.stacks
    assert result.suggested_checks == []
