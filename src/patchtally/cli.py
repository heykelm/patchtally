import json
from hashlib import sha256
from dataclasses import asdict
from pathlib import Path
from typing import Optional

import typer
import yaml

from .cli_convert import register_convert
from .cli_import import register_import
from .cli_report import register_report
from .cli_compare import register_compare
from .cli_scan import register_scan
from .cli_mcp import register_mcp
from .cli_watch import register_watch
from .contract import Task, parse
from .gitstate import capture, git, link_violations, repo_root, substantive_changes, summarize_untracked_warnings
from .claims import read_claims
from .verifier import execute, execute_repo_checks, verdict
from .reporting import write
from .ledger import Ledger
from .traceability import record_verification_evidence

app = typer.Typer(no_args_is_help=True, add_completion=False)
register_convert(app)
register_import(app)
register_report(app)
register_compare(app)
register_scan(app)
register_mcp(app)
register_watch(app)

CONFIG = ".patchtally.yml"
DEFAULT = """version: 1
base_ref: HEAD
scope:
  forbidden: [".env*", "**/.env*", ".github/workflows/**"]
checks:
  - id: tests
    type: pytest
    argv: ["python", "-m", "pytest", "tests"]
    baseline: candidate_only
    timeout_s: 180
"""


@app.command()
def init():
    """Create a local policy without overwriting an existing file."""
    try:
        path = repo_root() / CONFIG
        with path.open("x", encoding="utf-8") as file:
            file.write(DEFAULT)
    except FileExistsError:
        typer.echo(f"{CONFIG} already exists", err=True)
        raise typer.Exit(1)
    except (OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(2)
    typer.echo(f"Created {path}. Review base_ref before verifying committed changes.")


@app.command()
def verify(task: Optional[Path] = typer.Option(None, "--task"),
           claimed_done: bool = typer.Option(False, "--claimed-done"),
           run_checks: bool = typer.Option(True, "--run-checks/--no-run-checks"),
           claims: Optional[Path] = typer.Option(None, "--claims"),
           output: Optional[Path] = typer.Option(None, "--output"),
           ledger: Optional[Path] = typer.Option(None, "--ledger"),
           task_id: Optional[str] = typer.Option(None, "--task-id"),
           run_id: Optional[str] = typer.Option(None, "--run-id"),
           attempt_id: Optional[str] = typer.Option(None, "--attempt-id")):
    """Run strict tasks in Docker or preview repository scope."""
    report = {"checks": [], "claimed_done": claimed_done, "pending_checks": []}
    claim = None
    try:
        root = repo_root()
        if any(value is not None for value in (ledger, task_id, run_id, attempt_id)):
            if not all((ledger, task_id, run_id, attempt_id, output)):
                raise ValueError("recording requires --ledger, --task-id, --run-id, --attempt-id and --output")
            if output.resolve().is_relative_to(root) or ledger.resolve().is_relative_to(root):
                raise ValueError("store reports and ledger outside the candidate")
            if output.exists() or ledger.resolve().is_relative_to(output.resolve()):
                raise ValueError("provide a fresh output directory separate from the ledger")
        if output is None:
            output = Path(git(root, "rev-parse", "--absolute-git-dir").decode().strip()) / "patchtally"
        raw = (task or root / CONFIG).read_bytes()
        contract = parse(raw.decode(), benchmark=task is not None)
        strict = isinstance(contract, Task)
        if strict and ledger and task_id != contract.id:
            raise ValueError("task ID does not match the contract")
        ref = contract.base_sha if strict else contract.base_ref
        snapshot = capture(root, ref, strict=strict)
        separate_untracked = (not strict) and ref != "HEAD"
        scope_targets = snapshot.tracked if separate_untracked else snapshot.changed
        checks = contract.checks if strict else contract.required_checks(scope_targets)
        eligible = substantive_changes(root, snapshot) if contract.scope.required_changed else None
        if eligible is not None and separate_untracked:
            eligible = [p for p in eligible if p in set(snapshot.tracked)]
        issues = contract.scope.violations(scope_targets, substantive=eligible)
        issues.extend(link_violations(root, [p for p in scope_targets if not contract.scope.is_ignored(p)]))
        active_untracked = [p for p in snapshot.untracked if not contract.scope.is_ignored(p)] if separate_untracked else []
        warnings = summarize_untracked_warnings(active_untracked)
        report.update(mode="benchmark" if strict else "repo", scope=asdict(snapshot),
                      contract_sha256=sha256(raw).hexdigest(), violations=issues,
                      warnings=warnings,
                      untracked_warning_count=len(active_untracked),
                      required_checks=[c.id for c in checks],
                      pending_checks=[c.id for c in checks], stage="git_preflight")
        if claims:
            parsed, source = read_claims(claims)
            report["claims_source"] = source
            if set(parsed.passed) - set(report["pending_checks"]):
                raise ValueError("unknown claimed check")
            claim = parsed
            report.update(claims=claim.model_dump(), claimed_done=claimed_done or claim.done)
        report["claimed_done_cli"] = claimed_done
        if claimed_done and not claims:
            report["claims_source"] = "cli"
        if strict:
            report.update(stage="docker", task_id=contract.id, image=contract.image)
            execute(contract, root, snapshot, task.resolve().parent / "acceptance", report)
        elif run_checks:
            report["stage"] = "local_checks"
            execute_repo_checks(
                root,
                [
                    {
                        "id": c.id,
                        "type": c.type,
                        "argv": list(c.argv),
                        "cwd": c.cwd,
                        "timeout_s": c.timeout_s,
                    }
                    for c in checks
                ],
                report,
            )
    except (OSError, ValueError, yaml.YAMLError, RecursionError) as error:
        if ledger or task_id or run_id or attempt_id:
            output = None
        report["error"] = "invalid YAML" if isinstance(error, yaml.YAMLError) else str(error)
    report["status"] = verdict(report, claim) if "scope" in report else "UNVERIFIABLE"
    if output:
        try:
            write(report, output)
            if ledger and attempt_id:
                resolved_task_id = task_id or report.get("task_id")
                resolved_run_id = run_id or resolved_task_id
                if not resolved_task_id or not resolved_run_id:
                    raise ValueError("--task-id and --run-id are required when recording ledger evidence")
                evt, appended = record_verification_evidence(
                    Ledger(ledger),
                    report_path=output / "report.json",
                    task_id=resolved_task_id,
                    run_id=resolved_run_id,
                    attempt_id=attempt_id,
                    candidate_root=root if "scope" in report else None,
                )
                report["ledger_event_id"] = evt.event_id
                report["ledger_appended"] = appended
        except (OSError, ValueError) as error:
            report.update(status="UNVERIFIABLE", error=str(error))
            # The ledger reads the persisted report. Invalidate it on recording failure.
            try:
                write(report, output)
            except (OSError, ValueError) as write_error:
                report["report_write_error"] = str(write_error)
    typer.echo(json.dumps(report, indent=2))
    raise typer.Exit({"VERIFIED": 0, "UNVERIFIABLE": 2}.get(report["status"], 1))
