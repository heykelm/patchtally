import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from patchtally.cli import CONFIG, app
from patchtally.contract import parse

runner = CliRunner()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q"], check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=t@example.invalid",
                    "commit", "--allow-empty", "-qm", "base"], check=True)
    monkeypatch.setattr("patchtally.initialize.shutil.which", lambda name: None)
    return tmp_path


def init(repo, *options):
    result = runner.invoke(app, ["init", *options])
    assert result.exit_code == 0, result.output
    return parse((repo / CONFIG).read_text(), benchmark=False).checks


@pytest.mark.parametrize("lock,manager", [
    ("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"),
    ("bun.lock", "bun"), ("package-lock.json", "npm"), (None, "npm"),
])
def test_node_without_dependencies_or_tests(repo, lock, manager):
    if lock:
        (repo / lock).touch()
    (repo / "package.json").write_text(json.dumps({"scripts": {
        "build": "next build", "lint": "eslint", "typecheck": "tsc --noEmit",
        "test": 'echo "Error: no test specified" && exit 1',
    }}))
    checks = init(repo)
    assert [c.argv for c in checks] == [[manager, "run", s] for s in ("typecheck", "lint", "build")]


def test_monorepo_inherits_manager_and_uses_project_cwd(repo):
    (repo / "package.json").write_text('{"packageManager":"pnpm@9.0.0"}')
    (repo / "yarn.lock").touch()
    for path in ["apps/web", "packages/lib", "node_modules/hidden", ".next", "other"]:
        directory = repo / path
        directory.mkdir(parents=True)
        (directory / "package.json").write_text('{"scripts":{"test":"vitest run"}}')
    (repo / "other/.git").mkdir()
    (repo / "apps/web/tsconfig.json").touch()
    checks = init(repo)
    assert [(c.cwd, c.argv) for c in checks] == [
        ("apps/web", ["pnpm", "exec", "tsc", "--noEmit"]),
        ("apps/web", ["pnpm", "run", "test"]),
        ("packages/lib", ["pnpm", "run", "test"]),
    ]
    assert len({c.id for c in checks}) == 3


def test_empty_fallback_and_explicit_force(repo):
    (repo / "package.json").write_text("invalid json")
    checks = init(repo)
    assert [c.argv for c in checks] == [["git", "diff", "--check", "HEAD", "--"]]
    result = runner.invoke(app, ["verify"])
    assert json.loads(result.stdout)["status"] == "VERIFIED"
    (repo / CONFIG).write_text("# mine")
    assert runner.invoke(app, ["init"]).exit_code == 1
    assert (repo / CONFIG).read_text() == "# mine"
    (repo / "package.json").write_text('{"scripts":{"build":"vite build"}}')
    assert init(repo, "--force")[0].argv == ["npm", "run", "build"]
    before = (repo / CONFIG).read_bytes()
    init(repo, "--force")
    assert (repo / CONFIG).read_bytes() == before


@pytest.mark.parametrize("marker", ["requirements.txt", "pyproject.toml", "pytest.ini"])
def test_python_only_runs_pytest_for_real_tests(repo, marker):
    (repo / marker).touch()
    (repo / "tests").mkdir()
    (repo / "tests/__init__.py").touch()
    (repo / ".ruff.toml").touch()
    (repo / "mypy.ini").touch()
    assert [c.argv for c in init(repo)] == [["ruff", "check", "."], ["mypy", "."]]
    (repo / "tests/test_ok.py").write_text("def test_ok(): pass")
    check = init(repo, "--force")[0]
    assert check.type == "pytest" and check.argv == ["python", "-m", "pytest"]


@pytest.mark.parametrize("toml", [True, False])
def test_shopify_tool_is_optional(repo, monkeypatch, toml):
    if toml:
        (repo / "shopify.theme.toml").touch()
    else:
        (repo / "layout").mkdir()
        (repo / "layout/theme.liquid").touch()
        (repo / "sections").mkdir()
    result = runner.invoke(app, ["init"])
    assert "shopify theme check" in result.stdout
    assert "shopify" not in (repo / CONFIG).read_text()
    monkeypatch.setattr("patchtally.initialize.shutil.which", lambda name: "/bin/shopify")
    assert init(repo, "--force")[0].argv == ["shopify", "theme", "check"]


def test_go_and_rust_without_unit_tests(repo):
    (repo / "Cargo.toml").touch()
    (repo / "go.mod").touch()
    assert [c.argv for c in init(repo)] == [["cargo", "check"], ["go", "test", "./..."]]


def test_rules_and_hook_keep_user_files_and_are_repeatable(repo):
    claude = repo / "CLAUDE.md"
    claude.write_bytes(b"my rules\r\nkeep this")
    rules = repo / ".cursor/rules"
    rules.mkdir(parents=True)
    (rules / "personal.mdc").write_text("personal")
    cursor = rules / "patchtally.mdc"
    cursor.write_text("custom instructions\n")
    init(repo)
    policy = (repo / CONFIG).read_bytes()
    flags = ["--install-rule", "--install-hook"]
    init(repo, *flags)
    hook = repo / ".git/hooks/pre-push"
    assert hook.stat().st_mode & 0o111 and "patchtally verify" in hook.read_text()
    assert (rules / "personal.mdc").read_text() == "personal"
    assert cursor.read_text().startswith("custom instructions\n")
    assert claude.read_bytes().startswith(b"my rules\r\nkeep this\r\n")
    files = [claude, cursor, hook]
    before = [f.read_bytes() for f in files]
    claude.write_bytes(before[0].replace(b"Before claiming completion", b"Old text"))
    init(repo, *flags)
    assert before == [f.read_bytes() for f in files]
    assert (repo / CONFIG).read_bytes() == policy
    hook.write_text("#!/bin/sh\nexit 9\n")
    init(repo, "--force", *flags)
    assert hook.read_text() == "#!/bin/sh\nexit 9\n"


def test_rule_and_force_do_not_follow_links(repo):
    target = repo / "user-file"
    target.write_text("mine")
    (repo / CONFIG).symlink_to(target)
    assert runner.invoke(app, ["init", "--force"]).exit_code == 2
    (repo / CONFIG).unlink()
    (repo / "CLAUDE.md").symlink_to(target)
    assert runner.invoke(app, ["init", "--install-rule"]).exit_code == 2
    assert target.read_text() == "mine"


def test_pre_push_blocks_outgoing_commit_after_worktree_is_clean(repo):
    init(repo, "--install-hook")
    before = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    token = "ghp_" + "b" * 36
    (repo / "app.js").write_text("token = " + token)
    subprocess.run(["git", "add", "."], check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=t@example.invalid",
                    "commit", "-qm", "change"], check=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    env = dict(os.environ, PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    for remote in (before, "0" * len(head)):
        proc = subprocess.run([repo / ".git/hooks/pre-push"], text=True, env=env,
                              input=f"refs/heads/main {head} refs/heads/main {remote}\n",
                              capture_output=True, timeout=15)
        assert proc.returncode == 1, proc.stderr
        assert "app.js:1 (github-token)" in proc.stdout
        assert token not in proc.stdout + proc.stderr


def test_python_declared_tools_without_venv(repo):
    (repo / "pyproject.toml").write_text(
        '[project.optional-dependencies]\ndev = ["ruff>=0.9", "mypy==1.10"]\n'
    )
    assert [c.id for c in init(repo)] == ["ruff", "mypy"]


def test_node_tsc_script_and_local_binary(repo):
    (repo / "package.json").write_text('{"scripts":{"tsc":"tsc"}}')
    assert init(repo)[0].argv == ["npm", "run", "tsc", "--", "--noEmit"]
    (repo / "package.json").write_text("{}")
    (repo / "tsconfig.json").touch()
    (repo / "node_modules/.bin").mkdir(parents=True)
    (repo / "node_modules/.bin/tsc").touch()
    assert init(repo, "--force")[0].argv == ["node_modules/.bin/tsc", "--noEmit"]


def test_init_before_first_commit_and_cursor_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q"], check=True)
    (tmp_path / ".cursor").mkdir()
    init(tmp_path, "--install-rule")
    rule = tmp_path / ".cursor/rules/patchtally.mdc"
    assert rule.read_text().startswith("---\nalwaysApply: true\n---\n")
    init(tmp_path, "--install-rule")
    assert rule.read_text().count("patchtally verify") == 1
    assert not (tmp_path / "CLAUDE.md").exists()
    assert runner.invoke(app, ["verify"]).exit_code == 2
