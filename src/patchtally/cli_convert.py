"""CLI integration for `patchtally convert`."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from .adapters import ADAPTERS, ConvertDefaults, convert_records, write_events_atomic


def _emit(payload: dict, exit_code: int) -> None:
    typer.echo(json.dumps(payload, indent=2))
    raise typer.Exit(exit_code)


def register_convert(app: typer.Typer) -> None:
    """Register the `convert` command on the given Typer application."""

    @app.command("convert")
    def convert_cmd(
        provider: str = typer.Argument(
            ...,
            help="Log format adapter: openai, anthropic, gemini, or generic.",
        ),
        source: Path = typer.Argument(..., help="Input JSON or JSONL file."),
        output: Path = typer.Option(..., "--output", help="Output LedgerEvent JSONL file."),
        task_id: Optional[str] = typer.Option(None, "--task-id", help="Default task_id."),
        run_id: Optional[str] = typer.Option(None, "--run-id", help="Default run_id."),
        attempt_id: Optional[str] = typer.Option(None, "--attempt-id", help="Default attempt_id."),
        agent: Optional[str] = typer.Option(None, "--agent", help="Default agent name."),
        model: Optional[str] = typer.Option(None, "--model", help="Default model name."),
        strict: bool = typer.Option(
            False,
            "--strict",
            help="Reject the entire conversion if any record is invalid.",
        ),
    ) -> None:
        """Convert provider usage logs into PatchTally LedgerEvent JSONL."""
        parser = ADAPTERS.get(provider)
        if parser is None:
            _emit(
                {
                    "status": "ERROR",
                    "provider": provider,
                    "converted": 0,
                    "duplicates": 0,
                    "invalid": 0,
                    "invalid_lines": [],
                    "output": str(output),
                    "error": f"unsupported adapter: {provider}",
                },
                exit_code=2,
            )

        try:
            if not source.exists() or not source.is_file():
                raise ValueError(f"source file not found: {source}")
            if output.exists() and output.is_dir():
                raise ValueError(f"output path is a directory: {output}")
            if output.exists() and source.samefile(output):
                raise ValueError("source and output files must be different")

            defaults = ConvertDefaults(
                task_id=task_id,
                run_id=run_id,
                attempt_id=attempt_id,
                agent=agent,
                model=model,
            )
            result = convert_records(source, parser, defaults, strict=strict)
            write_events_atomic(result.events, output)
        except (OSError, ValueError, RecursionError) as error:
            _emit(
                {
                    "status": "ERROR",
                    "provider": provider,
                    "converted": 0,
                    "duplicates": 0,
                    "invalid": 0,
                    "invalid_lines": [],
                    "output": str(output),
                    "error": str(error),
                },
                exit_code=2,
            )

        invalid_lines = [
            {"line_number": item.line_number, "error": item.error}
            for item in result.invalid
        ]
        if invalid_lines:
            _emit(
                {
                    "status": "PARTIAL",
                    "provider": provider,
                    "converted": len(result.events),
                    "duplicates": result.duplicates,
                    "invalid": len(invalid_lines),
                    "invalid_lines": invalid_lines,
                    "output": str(output),
                },
                exit_code=1,
            )

        _emit(
            {
                "status": "CONVERTED",
                "provider": provider,
                "converted": len(result.events),
                "duplicates": result.duplicates,
                "invalid": 0,
                "invalid_lines": [],
                "output": str(output),
            },
            exit_code=0,
        )
