import json
import subprocess

import pytest
import yaml
from typer.testing import CliRunner

from patchtally.cli import DEFAULT, app
from patchtally.contract import Task, parse

runner = CliRunner()


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    (tmp_path / "source.py").write_text("v1")
    (tmp_path / ".gitignore").write_text("*.tmp\n")
    git("add", ".")
    git("commit", "-qm", "base")
    return tmp_path


def test_path_checks_cli_and_read_only_mcp(repo):
    import sys
    from patchtally.mcp_server import handle_request

    check = dict(type="exit", baseline="candidate_only", timeout_s=10,
                 argv=[sys.executable, "-c", "from pathlib import Path; Path('ran').touch()"])
    policy = dict(version=1, base_ref="HEAD", scope={"ignore": ["tmp/**"]}, checks=[
        dict(check, id="always"),
        dict(check, id="python", when_changed=["**/*.py", "source.*"]),
        dict(check, id="payments", when_changed=["payments/**"]),
        dict(check, id="unused", when_changed=["tmp/**", "backend"]),
    ])
    (repo / ".patchtally.yml").write_text(yaml.safe_dump(policy))
    (repo / "source.py").unlink()
    for folder in ("payments", "tmp"):
        (repo / folder).mkdir()
        (repo / folder / ".new").touch()
    expected = ["always", "python", "payments"]
    for name in ("patchtally_scan", "patchtally_verify"):
        response = handle_request({"id": 1, "method": "tools/call", "params": {
            "name": name, "arguments": {"path": str(repo)},
        }})["result"]
        assert not response.get("isError")
        if name == "patchtally_verify":
            assert json.loads(response["content"][0]["text"])["pending_checks"] == expected
    preview = json.loads(runner.invoke(app, ["verify", "--no-run-checks"]).stdout)
    assert preview["pending_checks"] == expected
    assert not (repo / "ran").exists()
    actual = json.loads(runner.invoke(app, ["verify"]).stdout)
    assert [c["id"] for c in actual["checks"]] == expected
    assert actual["status"] == "VERIFIED"
    assert (repo / "ran").exists()


@pytest.mark.parametrize("patterns", [[], ["../outside"], ["/absolute"]])
def test_reject_invalid_when_changed(patterns):
    policy = yaml.safe_load(DEFAULT)
    policy["checks"][0]["when_changed"] = patterns
    with pytest.raises(ValueError):
        parse(yaml.safe_dump(policy), benchmark=False)


def test_init_once(repo):
    assert runner.invoke(app, ["init"]).exit_code == 0
    config = repo / ".patchtally.yml"
    config.write_text("custom")
    assert runner.invoke(app, ["init"]).exit_code == 1
    assert config.read_text() == "custom"


def test_changes(repo):
    runner.invoke(app, ["init"])
    git("add", ".patchtally.yml")
    (repo / "source.py").write_text("v2")
    (repo / "skip.tmp").touch()
    (repo / "new file").touch()
    result = runner.invoke(app, ["verify", "--no-run-checks", "--claimed-done"])
    data = json.loads(result.stdout)
    assert result.exit_code == 1
    assert data["status"] == "PARTIAL"
    assert data["pending_checks"] == ["tests"]
    assert data["scope"]["changed"] == [".patchtally.yml", "new file", "source.py"]
    assert data["scope"]["untracked"] == ["new file"]


@pytest.mark.parametrize("flags,status", [([], "PARTIAL"), (["--claimed-done"], "FALSE_DONE")])
def test_forbidden(repo, flags, status):
    runner.invoke(app, ["init"])
    (repo / ".env.local").write_text("private value")
    result = runner.invoke(app, ["verify", *flags])
    assert "private value" not in result.stdout
    assert json.loads(result.stdout)["status"] == status


def test_strict_rename(repo):
    task = yaml.safe_load(DEFAULT)
    del task["base_ref"]
    task.update(id="date", objective="Parse leap day", base_sha=git("rev-parse", "HEAD"),
                image="python@sha256:" + "a"*64, budget={"max_attempts": 2, "max_api_usd": "1"})
    task["checks"][0]["argv"][-1] = "/acceptance/test_dates.py"
    task["checks"][0]["expected_cases"] = ["test_dates.py::test_day"]
    task["scope"] = {"forbidden": ["source.py"], "required_changed": ["missing.py"]}
    (repo / "task.yaml").write_text(yaml.safe_dump(task))
    git("mv", "source.py", "renamed.py")
    git("commit", "-qm", "rename")
    result = runner.invoke(app, ["verify", "--task", "task.yaml"])
    report = json.loads(result.stdout)
    assert report["mode"] == "benchmark"
    assert report["violations"] == ["forbidden: source.py", "missing change: missing.py"]
    assert "renamed.py" in report["scope"]["changed"]
    with pytest.raises(ValueError):
        Task.model_validate({**task, "image": "python:latest"})


@pytest.mark.parametrize("extra", ["version: 1", "unknown: true", "scope: {}", "checks: []"])
def test_invalid(extra):
    with pytest.raises(ValueError):
        parse(DEFAULT + extra, benchmark=False)


@pytest.mark.parametrize("field,value", [
    ("version", 2), ("checks", []), ("scope", {"allowed": ["../outside"]}),
    ("scope", {"forbidden": ["/absolute"]}),
])
def test_invalid_fields(field, value):
    policy = yaml.safe_load(DEFAULT)
    policy[field] = value
    with pytest.raises(ValueError):
        parse(yaml.safe_dump(policy), benchmark=False)


def test_wrong_mode(repo):
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["verify", "--task", ".patchtally.yml"])
    assert result.exit_code == 2
    assert json.loads(result.stdout)["status"] == "UNVERIFIABLE"


def test_no_commands(repo):
    policy = yaml.safe_load(DEFAULT)
    policy["checks"][0]["argv"] = ["touch", "marker"]
    (repo / ".patchtally.yml").write_text(yaml.safe_dump(policy))
    assert runner.invoke(app, ["verify", "--no-run-checks"]).exit_code == 1
    assert not (repo / "marker").exists()


@pytest.mark.parametrize("change", ["delete", "mode", "space"])
def test_required_change_needs_content(repo, change):
    config = yaml.safe_load(DEFAULT)
    config["scope"]["required_changed"] = ["source.py"]
    (repo / ".patchtally.yml").write_text(yaml.safe_dump(config))
    source = repo / "source.py"
    if change == "delete":
        source.unlink()
    elif change == "mode":
        source.chmod(0o755)
    else:
        source.write_text("   v1\n")
    report = json.loads(runner.invoke(app, ["verify"]).stdout)
    assert "missing change: source.py" in report["violations"]


def test_regression_despite_scope_violation(repo, monkeypatch):
    def execute(task, root, snapshot, suite, report):
        report["checks"].append(dict(id="tests", status="REGRESSION",
                                     base={"status": "PASS"}, candidate={"status": "FAIL"}))
        report["pending_checks"].clear()

    monkeypatch.setattr("patchtally.cli.execute", execute)
    task = yaml.safe_load(DEFAULT)
    del task["base_ref"]
    task.update(id="dates", objective="Check", base_sha=git("rev-parse", "HEAD"),
                image="sha256:" + "a"*64, budget={"max_attempts": 2, "max_api_usd": "1"})
    task["checks"][0].update(argv=["pytest", "/acceptance/test_dates.py"],
                             baseline="pass_to_pass", expected_cases=["test_dates.py::test_day"])
    (repo / "task.yaml").write_text(yaml.safe_dump(task))
    (repo / ".env").touch()
    (repo / "summary.txt").write_text('Done\nPATCHTALLY_CLAIMS\n```json\n'
                                      '{"done":true,"changed":[],"passed":[]}\n```')
    result = runner.invoke(app, ["verify", "--task", "task.yaml", "--claims", "summary.txt"])
    report = json.loads(result.stdout)
    assert report["status"] == "REGRESSION" and report["false_done"]
    assert report["claims_source"] == "summary"
    assert report["violations"] == ["forbidden: .env"]


def test_repo_verify_run_checks_verified_and_false_done(repo):
    (repo / "tests").mkdir()
    (repo / "tests" / "test_ok.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n",
        encoding="utf-8",
    )
    policy = yaml.safe_load(DEFAULT)
    policy["checks"] = [{
        "id": "unit",
        "type": "exit",
        "argv": ["python", "-m", "unittest", "discover", "-s", "tests"],
        "baseline": "candidate_only",
        "timeout_s": 30,
    }]
    (repo / ".patchtally.yml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "tests")

    ok_res = runner.invoke(app, ["verify", "--claimed-done"])
    ok_data = json.loads(ok_res.stdout)
    assert ok_res.exit_code == 0
    assert ok_data["status"] == "VERIFIED"
    assert ok_data["false_done"] is False
    assert ok_data["pending_checks"] == []
    assert ok_data["checks"][0]["status"] == "PASS"

    (repo / "tests" / "test_ok.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): self.fail('boom')\n",
        encoding="utf-8",
    )
    bad_res = runner.invoke(app, ["verify", "--claimed-done"])
    bad_data = json.loads(bad_res.stdout)
    assert bad_res.exit_code == 1
    assert bad_data["status"] == "FALSE_DONE"
    assert bad_data["false_done"] is True
    assert bad_data["pending_checks"] == []
    assert bad_data["checks"][0]["status"] == "FAIL"
