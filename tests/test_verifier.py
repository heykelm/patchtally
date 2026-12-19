import json
import subprocess
import sys
from pathlib import Path

import pytest

from patchtally import sandbox
from patchtally.contract import Check
from patchtally.reporting import write
from patchtally.verifier import Claims, compare, parse_result, verdict


@pytest.fixture
def check():
    return Check(id="dates", type="pytest", argv=["pytest", "/acceptance/test_dates.py"],
                 expected_cases=["test_dates.py::test_day"], baseline="fail_to_pass",
                 timeout_s=10)


@pytest.mark.parametrize("body,status", [
    ("", "UNKNOWN"),
    ("def test_other(): pass", "UNKNOWN"),
    ("import pytest\ndef test_day(): pytest.skip()\ndef test_other(): pass", "UNKNOWN"),
    ("def test_day(candidate): assert candidate('dates', 'valid')", "FAIL"),
    ("def test_day(): pass", "UNKNOWN"),
    ("def test_day(candidate): assert not candidate('dates', 'valid')", "PASS"),
    ("def test_day(:", "UNKNOWN"),
])
def test_real_pytest(tmp_path, check, body, status):
    suite = tmp_path / "acceptance"
    suite.mkdir()
    target = suite / "test_dates.py"
    target.write_text(body)
    runner = Path(sandbox.__file__).with_name("_pytest_runner.py")
    proc = subprocess.run([sys.executable, "-I", "-B", "-c", runner.read_text(), target],
                          input=b'{"result":false}\n', capture_output=True)
    proc.stdout = proc.stdout.replace(str(tmp_path).lstrip("/").encode() + b"/", b"")
    assert parse_result(check, proc)["status"] == status


def test_regression_and_claims(check, tmp_path):
    base = {"status": "FAIL", "cases": {"old": "PASS", "new": "FAIL"}}
    candidate = {"status": "FAIL", "cases": {"old": "FAIL", "new": "PASS"}}
    report = dict(checks=[dict(id="dates", base=base, candidate=candidate,
                               status=compare(check, base, candidate))],
                  claimed_done=False, scope={"changed": []}, pending_checks=[], violations=[])
    claims = Claims(done=False, changed=[], passed=["dates"])
    report["status"] = verdict(report, claims)
    assert report["status"] == "REGRESSION" and report["false_done"]
    write(report, tmp_path)
    assert json.loads((tmp_path / "report.json").read_text()) == report
    assert "REGRESSION" in (tmp_path / "summary.md").read_text()
    report["checks"][0]["status"] = "FAIL"
    assert verdict(report, None) == "PARTIAL"
    assert verdict(report, claims) == "FALSE_DONE"
    report["checks"][0].update(status="UNKNOWN", candidate={"status": "UNKNOWN"})
    assert verdict(report, claims) == "UNVERIFIABLE"


def test_baseline(check):
    passed = {"status": "PASS", "cases": {"acceptance/test_dates.py::test_day": "PASS"}}
    failed = {"status": "FAIL", "cases": {"acceptance/test_dates.py::test_day": "FAIL"}}
    assert compare(check, failed, passed) == "PASS"
    assert compare(check, passed, passed) == "UNKNOWN"
    check.baseline = "pass_to_pass"
    assert compare(check, passed, passed) == "PASS"
    assert compare(check, failed, passed) == "UNKNOWN"
    assert compare(check, passed, {"status": "PASS", "cases": {"other": "PASS"}}) == "UNKNOWN"


def test_timeout_and_isolation(monkeypatch, check, tmp_path):
    calls = []

    class Process:
        def __init__(self, cmd, **kwargs):
            calls.append(cmd)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def poll(self):
            return None

        def kill(self):
            pass

    def timeout(*args):
        raise TimeoutError

    monkeypatch.setattr(subprocess, "Popen", Process)
    monkeypatch.setattr(sandbox, "_lines", timeout)
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    with pytest.raises(ValueError, match="timed out"):
        sandbox.run(tmp_path, "candidate", "image", check)
    run, cleanup = calls
    assert {"--network=none", "--read-only", "--cpus=1", "--memory=512m"} <= set(run)
    assert any(arg.endswith("dst=/acceptance,readonly") for arg in run)
    assert cleanup == ["docker", "rm", "-f", run[run.index("--name") + 1]]
    assert not any("dst=/work," in arg for arg in run)


def test_wrong_changed_without_done():
    report = dict(checks=[], claimed_done=False, scope={"changed": ["a"]},
                  pending_checks=[], violations=[])
    claims = Claims(done=False, changed=[], passed=[])
    assert verdict(report, claims) == "FALSE_DONE"
    assert report["false_done"]


@pytest.mark.parametrize("late_change", ["new", "revert", "delete", "mode", None])
def test_freeze_checks_both_trees(tmp_path, late_change):
    from patchtally.gitstate import capture

    repo = tmp_path / "repo"
    repo.mkdir()
    suite = tmp_path / "trusted"
    suite.mkdir()
    source = repo / "source.py"
    source.write_text("before")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=t@example.invalid",
                    "commit", "-qm", "base"], cwd=repo, check=True)
    if late_change in ("revert", None):
        source.write_text("after")
    snapshot = capture(repo, "HEAD")
    if late_change == "new":
        (repo / ".env").touch()
    elif late_change == "revert":
        source.write_text("before")
    elif late_change == "delete":
        source.unlink()
    elif late_change == "mode":
        source.chmod(0o755)
    else:
        hashes = sandbox.freeze(repo, snapshot, suite, tmp_path)
        assert hashes["candidate"] != hashes["base"]
        return
    with pytest.raises(ValueError, match="frozen files differ"):
        sandbox.freeze(repo, snapshot, suite, tmp_path)


def test_unknown_baseline_cannot_establish_comparison(check):
    check.baseline = "pass_to_pass"
    missing = {"status": "UNKNOWN", "cases": {}}
    failing = {"status": "FAIL", "cases": {"acceptance/test_dates.py::test_day": "FAIL"}}
    assert compare(check, missing, failing) == "UNKNOWN"
    assert compare(check, None, failing) == "FAIL"


def test_execute_repo_check_exit_127_unknown_and_failure_excerpt(tmp_path):
    from patchtally.verifier import execute_repo_check

    missing_bin = execute_repo_check(
        tmp_path,
        {"id": "lint", "argv": ["python", "-c", "import sys; sys.stderr.write('eslint: not found\\n'); sys.exit(127)"], "timeout_s": 10},
    )
    assert missing_bin["status"] == "UNKNOWN"
    assert missing_bin["exit_code"] == 127
    assert "eslint: not found" in missing_bin["output_excerpt"]

    long_fail = execute_repo_check(
        tmp_path,
        {"id": "unit", "argv": ["python", "-c", "print('X' * 700 + 'TAIL_ERR'); raise SystemExit(1)"], "timeout_s": 10},
    )
    assert long_fail["status"] == "FAIL"
    assert len(long_fail["output_excerpt"]) <= 500
    assert long_fail["output_excerpt"].endswith("TAIL_ERR")

    report = {
        "checks": [long_fail],
        "claimed_done": True,
        "violations": [],
        "pending_checks": [],
    }
    assert verdict(report, None) == "FALSE_DONE"
    assert report["failed_checks"] == ["unit"]
