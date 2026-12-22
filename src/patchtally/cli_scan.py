"""CLI integration for `patchtally scan` (zero-token, read-only)."""
from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Optional

import typer

from .leaks import redact
from .scanner import scan_repository


class ScanThreshold(str, Enum):
    critical = "critical"


def register_scan(app: typer.Typer) -> None:
    """Register the `scan` command on the given Typer application."""

    def display(text: str, *, err: bool = False) -> None:
        typer.echo("".join(c if c.isprintable() else ascii(c)[1:-1] for c in redact(text)), err=err)

    @app.command("scan")
    def scan_cmd(
        path: Optional[Path] = typer.Argument(
            None,
            help="Path to the Git repository (defaults to current directory).",
        ),
        base_ref: str = typer.Option("HEAD", "--base-ref", help="Git base ref to compare against."),
        fail_on: Optional[ScanThreshold] = typer.Option(
            None, "--fail-on", help="Also fail on critical recommendations.",
        ),
        as_json: bool = typer.Option(False, "--json", help="Output raw JSON."),
    ) -> None:
        """Scan a local Git repository with zero tokens and suggest fixes & AI guardrails."""
        target = path or Path.cwd()
        try:
            result = scan_repository(target, base_ref=base_ref)
        except (OSError, ValueError) as exc:
            if as_json:
                typer.echo(json.dumps({"status": "ERROR", "error": redact(str(exc))}, indent=2))
            else:
                display(f"Error: {exc}", err=True)
            raise typer.Exit(2)

        critical = any(r["severity"] == "critical" for r in result.recommendations)
        exit_code = 1 if result.scope_violations or (fail_on == ScanThreshold.critical and critical) else 0
        if as_json:
            typer.echo(json.dumps(result.to_dict(), indent=2))
            raise typer.Exit(exit_code)

        display(f"PatchTally Scan · {Path(result.repo_root).name} ({result.branch} @ {result.head_sha[:7]})")
        display(f"Stacks: {', '.join(result.stacks)} | Tests: {', '.join(result.test_paths) or 'none detected'} | Tokens used: 0")
        typer.echo(
            f"Changed: {len(result.changed_files)} | Untracked: {len(result.untracked_files)} | Scope violations: {len(result.scope_violations)}"
        )

        if result.nested_repos:
            display(f"Nested Git repos: {', '.join(result.nested_repos)}")

        if result.scope_violations:
            typer.echo("\nScope violations:")
            for v in result.scope_violations:
                display(f"  - {v}")

        if result.recommendations:
            typer.echo("\nRecommended inspections & AI guardrails:")
            for rec in result.recommendations:
                display(f"  [{rec['severity'].upper()}] {rec['title']}")
                display(f"    Inspect: {rec['fix_command']}")
                display(f"    AI rule: {rec['agent_rule']}")

        if result.grouped_untracked:
            typer.echo("\nTop untracked folders/files:")
            for item in result.grouped_untracked[:8]:
                display(f"  - {item['path']} ({item['count']})")

        typer.echo("\nPaste into AGENTS.md / CLAUDE.md:")
        typer.echo(result.agent_rules_snippet)

        raise typer.Exit(exit_code)
