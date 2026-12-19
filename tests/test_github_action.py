import sys
import json
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_action_yml_inputs_outputs_and_no_unsafe_interpolation() -> None:
    action = _load_yaml(ROOT / "action.yml")
    assert action["runs"]["using"] == "composite"
    assert set(action["inputs"]) == {
        "task-file",
        "claimed-done",
        "claims-file",
        "output-directory",
        "python-version",
    }
    assert set(action["outputs"]) == {
        "status",
        "false-done",
        "report-path",
        "summary-path",
    }

    for step in action["runs"]["steps"]:
        run_script = step.get("run", "")
        assert "${{ inputs." not in run_script
        assert "${{ github." not in run_script
        assert not re.search(r"\beval\b", run_script)


def test_workflows_have_minimal_permissions_and_safe_triggers() -> None:
    for wf_path in [
        ROOT / ".github" / "workflows" / "ci.yml",
        ROOT / "examples" / "github" / "patchtally.yml",
    ]:
        wf = _load_yaml(wf_path)
        assert wf["permissions"] == {"contents": "read"}
        on_block = wf.get("on") or wf.get(True)
        assert "pull_request_target" not in on_block


def test_ci_workflow_covers_python_matrix_wheel_and_demo() -> None:
    ci = _load_yaml(ROOT / ".github" / "workflows" / "ci.yml")
    matrix = ci["jobs"]["test"]["strategy"]["matrix"]["python-version"]
    assert matrix == ["3.12", "3.13", "3.14"]
    assert "package-and-demo" in ci["jobs"]
    assert "docker-tests" in ci["jobs"]


def test_example_workflow_uses_fetch_depth_zero_and_artifact_upload() -> None:
    raw = (ROOT / "examples" / "github" / "patchtally.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(raw)
    steps = wf["jobs"]["verify"]["steps"]
    checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout"))
    assert checkout["with"]["fetch-depth"] == 0
    upload = next(s for s in steps if s.get("uses", "").startswith("actions/upload-artifact"))
    assert upload["if"] == "always()"


def test_action_verify_script_handles_spaces_and_unverifiable_exit(tmp_path: Path) -> None:
    action = _load_yaml(ROOT / "action.yml")
    verify_step = next(s for s in action["runs"]["steps"] if s.get("id") == "run-verify")
    script = verify_step["run"]

    repo = tmp_path / "repo with spaces"
    repo.mkdir()
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=repo)

    out_dir = tmp_path / "out dir"
    gh_out = tmp_path / "gh_output.txt"
    gh_sum = tmp_path / "gh_summary.md"
    gh_out.touch()
    gh_sum.touch()

    env = {
        **os.environ,
        "PATH": f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}",
        "INPUT_TASK_FILE": "",
        "INPUT_CLAIMED_DONE": "false",
        "INPUT_CLAIMS_FILE": "",
        "INPUT_OUTPUT_DIR": str(out_dir),
        "GITHUB_OUTPUT": str(gh_out),
        "GITHUB_STEP_SUMMARY": str(gh_sum),
    }
    proc = subprocess.run(
        ["bash", "-c", script],
        cwd=repo,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    # Repo has no commits and no .patchtally.yml -> UNVERIFIABLE (exit 2)
    assert proc.returncode == 2
    assert (out_dir / "report.json").is_file()
    report = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert report["status"] == "UNVERIFIABLE"
    out_text = gh_out.read_text(encoding="utf-8")
    assert "status=UNVERIFIABLE" in out_text
    assert "false_done=false" in out_text
    assert "UNVERIFIABLE" in gh_sum.read_text(encoding="utf-8")


def test_trusted_checkout_and_manual_docker_job():
    ci = _load_yaml(ROOT / ".github/workflows/ci.yml")
    assert "workflow_dispatch" in (ci.get("on") or ci[True])
    example = _load_yaml(ROOT / "examples/github/patchtally.yml")
    steps = example["jobs"]["verify"]["steps"]
    checkouts = {s["with"]["path"]: s["with"] for s in steps
                 if s.get("uses", "").startswith("actions/checkout@")}
    assert set(checkouts) == {"candidate", "policy", "verifier"}
    assert all(c["persist-credentials"] is False for c in checkouts.values())
    assert "base.sha" in checkouts["policy"]["ref"]
    assert "vars.PATCHTALLY_SHA" in checkouts["verifier"]["ref"]
    assert next(s for s in steps if s.get("id") == "patchtally")["uses"] == "./verifier"


def test_docker_tests_use_built_wheel_on_main_and_manual_dispatch():
    ci = _load_yaml(ROOT / ".github/workflows/ci.yml")
    assert (ci.get("on") or ci[True])["push"]["branches"] == ["main"]
    docker = ci["jobs"]["docker-tests"]
    assert docker["if"] == "github.event_name == 'workflow_dispatch' || github.event_name == 'push'"
    commands = "\n".join(s.get("run", "") for s in docker["steps"])
    assert "python -m venv" in commands
    assert commands.index("pip install dist/*.whl") < commands.index("examples/demo.py --check-isolation")


def test_package_job_checks_distributions_and_installed_cli():
    ci = _load_yaml(ROOT / ".github/workflows/ci.yml")
    steps = ci["jobs"]["package-and-demo"]["steps"]
    commands = "\n".join(s.get("run", "") for s in steps)
    assert "twine check --strict dist/*" in commands
    assert commands.index("pip install dist/*.whl") < commands.index("patchtally --help")


def test_action_rejects_stale_output_and_reports_real_failure(tmp_path):
    script = next(s["run"] for s in _load_yaml(ROOT / "action.yml")["runs"]["steps"]
                  if s.get("id") == "run-verify")
    repo = tmp_path / "candidate"
    repo.mkdir()
    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True)
    git("init", "-q")
    git("-c", "user.name=Demo", "-c", "user.email=demo@example.invalid",
        "commit", "--allow-empty", "-qm", "base")
    from patchtally.cli import DEFAULT
    (repo / ".patchtally.yml").write_text(DEFAULT)
    (repo / ".env").touch()
    out = tmp_path / "output"
    env = dict(os.environ, PATH=f"{Path(sys.executable).parent}:{os.environ['PATH']}",
               INPUT_TASK_FILE="", INPUT_CLAIMED_DONE="true", INPUT_CLAIMS_FILE="",
               INPUT_OUTPUT_DIR=str(out), GITHUB_OUTPUT=str(tmp_path / "output.txt"),
               GITHUB_STEP_SUMMARY=str(tmp_path / "summary"))
    def verify():
        return subprocess.run(["bash", "-c", script], cwd=repo, env=env).returncode
    assert verify() == 1
    assert "false_done=true" in (tmp_path / "output.txt").read_text()
    assert verify() == 2
    env["INPUT_OUTPUT_DIR"] = str(repo / "unsafe")
    assert verify() == 2
    assert not (repo / "unsafe").exists()
