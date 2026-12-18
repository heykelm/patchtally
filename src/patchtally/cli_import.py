"""CLI integration for `patchtally import`."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from .ledger_adapter import default_ledger_path
from .ledger import InvalidImportLine, Ledger


def _emit(payload: dict, exit_code: int) -> None:
    typer.echo(json.dumps(payload, indent=2))
    raise typer.Exit(exit_code)


def register_import(app: typer.Typer) -> None:
    """Register the `import` command on the given Typer application."""

    @app.command("import")
    def import_events(
        source: Path = typer.Argument(..., help="Path to the JSONL events file."),
        strict: bool = typer.Option(
            False,
            "--strict",
            help="Reject the entire import if any line is invalid.",
        ),
        ledger: Optional[Path] = typer.Option(
            None,
            "--ledger",
            help="Custom ledger JSONL path (defaults to .git/patchtally/ledger.jsonl).",
        ),
    ) -> None:
        """Import JSONL events into the append-only PatchTally ledger."""
        ledger_path: Optional[Path] = None
        try:
            ledger_path = ledger if ledger is not None else default_ledger_path()
            if not source.exists() or not source.is_file():
                raise ValueError(f"source file not found: {source}")
            if ledger_path.exists() and ledger_path.is_dir():
                raise ValueError(f"ledger path is a directory: {ledger_path}")
            if ledger_path.exists() and source.samefile(ledger_path):
                raise ValueError("source and destination ledger must be different files")

            result = Ledger(ledger_path).import_jsonl(source, strict=strict)
        except (OSError, ValueError, RecursionError) as error:
            invalid = []
            if isinstance(error, InvalidImportLine):
                invalid.append({"line_number": error.number, "error": "invalid event"})
            _emit({
                "status": "ERROR", "imported": 0, "duplicates": 0,
                "invalid": len(invalid), "invalid_lines": invalid,
                "ledger": str(ledger_path) if ledger_path is not None else None,
                "error": str(error),
            }, exit_code=2)

        invalid = [{"line_number": item.line_number, "error": "invalid event"}
                   for item in result.invalid]
        _emit({
            "status": "PARTIAL" if invalid else "IMPORTED",
            "imported": result.imported, "duplicates": result.duplicates,
            "invalid": len(invalid), "invalid_lines": invalid,
            "ledger": str(ledger_path),
        }, exit_code=1 if invalid else 0)
