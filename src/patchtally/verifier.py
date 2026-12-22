import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from . import sandbox
from .claims import Claims
from .contract import Task
from .leaks import redact


def _required_nodes(check):
    suite = check.argv[-1].split("/")[1] + "/"
    return [suite + key.removeprefix(suite) for key in check.expected_cases]


def parse_result(check, proc):
    code = proc.returncode
    result = {"exit_code": code, "status": "UNKNOWN", "cases": {}}
    if check.type == "exit":
        if 0 <= code < 125:
            result["status"] = "PASS" if code == 0 else "FAIL"
        return result
    lines = [line for line in proc.stdout.splitlines() if line.startswith(b"PATCHTALLY_RESULT=")]
    if code not in (0, 1) or len(lines) != 1:
        return result
    cases = json.loads(lines[0].split(b"=", 1)[1])
    if not isinstance(cases, dict) or not cases or any(
        value not in ("PASS", "FAIL", "SKIP") for value in cases.values()
    ):
        return result
    result["cases"] = cases
    if not check.expected_cases:
        return result
    for node in _required_nodes(check):
        if cases.get(node) not in ("PASS", "FAIL"):
            result["error"] = f"missing or skipped: {node}"
            return result
    if code == 1 and "FAIL" in cases.values():
        result["status"] = "FAIL"
    elif code == 0 and "PASS" in cases.values() and "FAIL" not in cases.values():
        result["status"] = "PASS"
    return result


def compare(check, base, candidate):
    current = candidate["status"]
    if base is None:
        return current
    previous = base["status"]
    if check.type == "pytest":
        before, after = base["cases"], candidate["cases"]
        if any(before.get(k) == "PASS" and v == "FAIL" for k, v in after.items()):
            return "REGRESSION"
        if any(after.get(k) not in ("PASS", "FAIL") for k, v in before.items() if v != "SKIP"):
            return "UNKNOWN"
    elif previous == "PASS" and current == "FAIL":
        return "REGRESSION"
    if previous == "UNKNOWN":
        return "UNKNOWN"
    if current == "FAIL":
        return "FAIL"
    expected = "PASS" if check.baseline == "pass_to_pass" else "FAIL"
    if check.type == "pytest" and check.baseline == "fail_to_pass":
        if not any(before.get(node) == "FAIL" for node in _required_nodes(check)):
            return "UNKNOWN"
    if previous != expected:
        return "UNKNOWN"
    return current


def verdict(report, claims):
    checks = report["checks"]
    states = {c["status"] for c in checks}
    failed = {c["id"] for c in checks if c["candidate"]["status"] == "FAIL" or c["status"] == "REGRESSION"}
    contradicted = []
    if claims:
        if set(claims.changed) != set(report["scope"]["changed"]):
            contradicted.append("changed")
        contradicted.extend(sorted(failed.intersection(claims.passed)))
    if report["claimed_done"] and (report["violations"] or failed):
        contradicted.append("done")
    report.update(
        false_done=bool(contradicted),
        contradictions=contradicted,
        failed_checks=sorted(failed),
    )
    if "REGRESSION" in states:
        return "REGRESSION"
    if contradicted:
        return "FALSE_DONE"
    if "UNKNOWN" in states or "error" in report:
        return "UNVERIFIABLE"
    if not checks or report["violations"] or report["pending_checks"] or "FAIL" in states:
        return "PARTIAL"
    return "VERIFIED"


def _failure_snippet(stdout: bytes, stderr: bytes, *, limit: int = 500) -> str:
    raw = stderr if stderr.strip() else stdout
    text = redact(raw.decode("utf-8", "replace").strip())
    if not text:
        return ""
    if len(text) <= limit:
        return text
    return "..." + text[-(limit - 3):]


def execute_repo_check(root: Path, check: dict[str, Any]) -> dict[str, Any]:
    """Run one repository check in its configured relative cwd and return its status."""
    cid = str(check["id"])
    argv = list(check["argv"])
    cwd_rel = check.get("cwd")
    workdir = (root / cwd_rel).resolve() if cwd_rel else root
    if not workdir.is_relative_to(root) or not workdir.is_dir():
        return {"id": cid, "status": "UNKNOWN", "base": None, "candidate": {"status": "UNKNOWN"}, "exit_code": None}
    if argv[0] == "python":
        argv[0] = sys.executable
    timeout_s = int(check.get("timeout_s") or 180)
    try:
        proc = subprocess.run(
            argv,
            cwd=workdir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_s,
        )
        if proc.returncode == 0:
            status = "PASS"
        elif proc.returncode == 127:
            status = "UNKNOWN"
        else:
            status = "FAIL"
        result: dict[str, Any] = {
            "id": cid,
            "status": status,
            "base": None,
            "candidate": {"status": status},
            "exit_code": proc.returncode,
        }
        if status in ("FAIL", "UNKNOWN"):
            snippet = _failure_snippet(proc.stdout, proc.stderr)
            if snippet:
                result["output_excerpt"] = snippet
        return result
    except OSError as exc:
        return {
            "id": cid,
            "status": "UNKNOWN",
            "base": None,
            "candidate": {"status": "UNKNOWN"},
            "exit_code": None,
            "output_excerpt": redact(str(exc))[:500],
        }
    except subprocess.TimeoutExpired:
        return {
            "id": cid,
            "status": "UNKNOWN",
            "base": None,
            "candidate": {"status": "UNKNOWN"},
            "exit_code": None,
            "output_excerpt": f"timed out after {timeout_s}s",
        }


def execute_repo_checks(root: Path, checks: list[dict[str, Any]], report: dict[str, Any]) -> None:
    """Execute repository checks locally and update report checks and pending_checks."""
    results = [execute_repo_check(root, chk) for chk in checks]
    report["checks"] = results
    report["pending_checks"] = []


def execute(task: Task, root, snapshot, suite, report):
    with TemporaryDirectory() as tmp:
        directory = Path(tmp).resolve()
        report["inputs_sha256"] = sandbox.freeze(root, snapshot, suite, directory)
        if task.scope.required_changed:
            substantive = []
            for path in snapshot.changed:
                before = directory / "base" / path
                after = directory / "candidate" / path
                original = before.read_bytes() if before.is_file() else b""
                if after.is_file() and original.split() != after.read_bytes().split():
                    substantive.append(path)
            for issue in task.scope.violations(snapshot.changed, substantive=substantive):
                if issue not in report["violations"]:
                    raise ValueError("required changes differ from Git preflight")
        for check in task.checks:
            def observe(side):
                try:
                    return parse_result(check, sandbox.run(directory, side, task.image, check))
                except (ValueError, OSError, RecursionError, subprocess.TimeoutExpired) as exc:
                    return {"status": "UNKNOWN", "cases": {}, "error": str(exc)}

            base = None if check.baseline == "candidate_only" else observe("base")
            candidate = observe("candidate")
            report["checks"].append({"id": check.id, "baseline": check.baseline,
                                     "base": base, "candidate": candidate,
                                     "status": compare(check, base, candidate)})
            report["pending_checks"].remove(check.id)
