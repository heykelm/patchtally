"""CLI integration for the optional `patchtally daemon` watcher."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from .daemon import default_state_dir, register_repo, run_daemon


def register_daemon(app: typer.Typer) -> None:
    """Register the continuous daemon command."""

    @app.command("daemon")
    def daemon_cmd(
        repo: Optional[list[Path]] = typer.Option(None, "--repo", help="Git repository to watch."),
        state_dir: Optional[Path] = typer.Option(None, "--state-dir"),
        interval: float = typer.Option(2.0, "--interval", min=0.2),
        once: bool = typer.Option(False, "--once"),
        json_output: bool = typer.Option(False, "--json"),
    ) -> None:
        """Watch registered repos and print discrepancy verdicts."""
        target_state = state_dir or default_state_dir()
        for path in repo or []:
            register_repo(target_state, path)

        def _emit(event: dict) -> None:
            if json_output:
                typer.echo(json.dumps(event, separators=(",", ":")))
            else:
                typer.echo(f"{event['status']} {event['path']}: {event['reason']}")

        events = run_daemon(target_state, interval_s=interval, once=once, on_event=_emit)
        if once and not events and not json_output:
            typer.echo("No discrepancy.")
