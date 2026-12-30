import json
import sys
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
from .cli_daemon import register_daemon
from .cli_watch import register_watch
from .console import human_verdict
from .contract import Task, parse
from .initialize import generate_policy, install_hook, install_rules, save_policy
from .leaks import outgoing_violations, redact, redact_values, scan_leaks, secret_warnings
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
register_daemon(app)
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
def init(force: bool = typer.Option(False, "--force", help="Replace the existing policy."),
         rule: bool = typer.Option(False, "--install-rule", help="Add verification guidance for Claude or Cursor."),
         hook: bool = typer.Option(False, "--install-hook", help="Install a pre-push check if the hook is free.")):
    """Detect project checks and create a local policy without running them."""
    try:
        root = repo_root()
        path = root / CONFIG
        if path.is_symlink():
            raise ValueError(f"Refusing to edit symlinked {CONFIG}")
        if path.exists() and not force:
            if not rule and not hook:
                typer.echo(f"{CONFIG} already exists", err=True)
                raise typer.Exit(1)
            typer.echo(f"Kept existing {CONFIG}")
        else:
            policy, stacks, checks = generate_policy(root)
            parse(policy, benchmark=False)
            if not save_policy(path, policy, force):
                typer.echo(f"{CONFIG} already exists", err=True)
                raise typer.Exit(1)
            typer.echo(f"Detected: {', '.join(stacks) or 'Git only'}")
            typer.echo(redact(f"Configured {CONFIG}: {', '.join(checks)}"))
        if rule:
            typer.echo("Verification rule: " + ", ".join(install_rules(root)))
        if hook:
            typer.echo(install_hook(root))
    except (OSError, ValueError, yaml.YAMLError) as error:
        typer.echo(redact(str(error)), err=True)
        raise typer.Exit(2)
    typer.echo("Review the commands before running patchtally verify.")


@app.command()
def verify(task: Optional[Path] = typer.Option(None, "--task"),
           human: Optional[bool] = typer.Option(None, "--human/--json", help="Default to human output on a terminal and JSON when piped."),
           pre_push: bool = typer.Option(False, "--pre-push", hidden=True),
           claimed_done: bool = typer.Option(False, "--claimed-done"),
           run_checks: bool = typer.Option(True, "--run-checks/--no-run-checks"),
           claims: Optional[Path] = typer.Option(None, "--claims"),
           output: Optional[Path] = typer.Option(None, "--output"),
           ledger: Optional[Path] = typer.Option(None, "--ledger"),
           task_id: Optional[str] = typer.Option(None, "--task-id"),
           run_id: Optional[str] = typer.Option(None, "--run-id"),
           attempt_id: Optional[str] = typer.Option(None, "--attempt-id")):
    """Run local checks or verify a strict task in Docker."""
    checks = []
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
        leaks, secret_findings, allowed_secrets = scan_leaks(root, snapshot)
        if pre_push:
            leaks.extend(outgoing_violations(root, sys.stdin))
        issues = list(dict.fromkeys([*issues, *leaks]))
        active_untracked = [p for p in snapshot.untracked if not contract.scope.is_ignored(p)] if separate_untracked else []
        warnings = [*summarize_untracked_warnings(active_untracked), *secret_warnings(secret_findings)]
        report.update(mode="benchmark" if strict else "repo", scope=asdict(snapshot),
                      contract_sha256=sha256(raw).hexdigest(), violations=issues,
                      warnings=warnings,
                      untracked_warning_count=len(active_untracked),
                      secret_findings=[item.to_dict() for item in secret_findings],
                      allowed_secrets=[item.to_dict() for item in allowed_secrets],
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
        elif run_checks and not leaks:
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
    report = redact_values(report)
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
            report.update(status="UNVERIFIABLE", error=redact(str(error)))
            # The ledger reads the persisted report. Invalidate it on recording failure.
            try:
                write(report, output)
            except (OSError, ValueError) as write_error:
                report["report_write_error"] = redact(str(write_error))
    if human is None:
        human = sys.stdout.isatty()
    if human:
        typer.echo(human_verdict(report, checks))
    else:
        typer.echo(json.dumps(report, indent=2))
    raise typer.Exit({"VERIFIED": 0, "UNVERIFIABLE": 2}.get(report["status"], 1))
