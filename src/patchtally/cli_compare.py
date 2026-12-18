"""CLI integration for `patchtally compare`."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from .ledger_adapter import (
    compute_comparison,
    default_ledger_path,
    events_to_runs,
    load_ledger,
    load_strategy_manifest,
)


def _emit(payload: dict, exit_code: int) -> None:
    typer.echo(json.dumps(payload, indent=2))
    raise typer.Exit(exit_code)


def register_compare(app: typer.Typer) -> None:
    """Register the `compare` command on the given Typer application."""

    @app.command("compare")
    def compare_cmd(
        by: str = typer.Option(
            "strategy",
            "--by",
            help="Comparison dimension: 'strategy' or 'model'.",
        ),
        task_id: Optional[str] = typer.Option(None, "--task-id", help="Filter by task_id."),
        run_id: Optional[str] = typer.Option(None, "--run-id"),
        ledger: Optional[Path] = typer.Option(
            None,
            "--ledger",
            help="Custom ledger JSONL path (defaults to .git/patchtally/ledger.jsonl).",
        ),
        manifest: Optional[Path] = typer.Option(
            None,
            "--manifest",
            help="Optional JSON manifest mapping run_id to strategy.",
        ),
    ) -> None:
        """Compare models or strategies from the PatchTally JSONL ledger."""
        ledger_path: Optional[Path] = None
        try:
            if by not in ("strategy", "model"):
                raise ValueError(f"invalid --by value: {by} (expected 'strategy' or 'model')")
            ledger_path = ledger if ledger is not None else default_ledger_path()
            events, invalid = load_ledger(ledger_path, must_exist=ledger is not None)
            strategy_map = load_strategy_manifest(manifest)

            filtered = [
                e for e in events
                if (task_id is None or e.task_id == task_id)
                and (run_id is None or e.run_id == run_id)
            ]
            runs, meta = events_to_runs(filtered, manifest=strategy_map)
            groups = compute_comparison(runs, filtered, by=by)
        except (OSError, ValueError, RecursionError, ArithmeticError) as error:
            _emit(
                {
                    "status": "ERROR",
                    "by": by,
                    "ledger": str(ledger_path) if ledger_path is not None else None,
                    "error": str(error),
                },
                exit_code=2,
            )

        invalid_lines = [
            {"line_number": item.line_number, "error": "invalid event"}
            for item in invalid
        ]
        if invalid_lines or meta["skipped_unclassified_attempts"]:
            status = "PARTIAL"
            exit_code = 1
        elif not runs:
            status = "EMPTY"
            exit_code = 0
        else:
            status = "OK"
            exit_code = 0

        _emit(
            {
                "status": status,
                "by": by,
                "ledger": str(ledger_path),
                "filters": {"task_id": task_id, "run_id": run_id},
                "invalid": len(invalid_lines),
                "invalid_lines": invalid_lines,
                "skipped_unclassified_attempts": meta["skipped_unclassified_attempts"],
                "groups": groups,
            },
            exit_code=exit_code,
        )
