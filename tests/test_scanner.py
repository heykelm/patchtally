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
