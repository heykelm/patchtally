"""CLI integration for `patchtally report`."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from . import reporting
from .html_report import write_html_report
from .ledger_adapter import (
    compute_comparison,
    compute_summary_metrics,
    default_ledger_path,
    events_to_runs,
    load_ledger,
    load_strategy_manifest,
)


def _summary_md(report: dict) -> str:
    data = report["metrics"]
    first = data["first_pass_rate"]
    rate = first["first_pass_rate"]
    success = "Non évaluable" if rate is None else (
        f"{first['numerator']} sur {first['denominator']} ({rate:.1%})"
    )
    cost = data["cost"]
    amount = cost["api_usd_per_verified_readme"]
    price = f"{amount} USD" if amount is not None else "Indisponible"
    lines = [
        f"# PatchTally Report · {report['status']}", "",
        "| Tentatives jusqu’à validation (médiane) | Réussite au premier essai | Coût API par réussite |",
        "|---|---|---|",
        f"| {data['attempts_to_verified_median'] or '—'} | {success} | {price} |", "",
        f"**{data['verified_runs']} sur {data['runs']}** exécutions validées "
        f"en {data['attempts']} tentatives.", "",
        f"Tokens consommés au total · {data['tokens']['total_tokens']}", "",
    ]
    counts = cost["provenance_counts"]
    lines.append(f"Événements par type de coût · {counts['actual']} déclarés, "
                 f"{counts['estimated']} estimés, {counts['unknown']} inconnus.")
    if report.get("synthetic"):
        lines.insert(1, "\n**Données synthétiques**")
    if report["status"] == "PARTIAL":
        lines.extend(["", f"Lignes invalides · {report['invalid']}  ",
                      f"Tentatives sans verdict · {report['skipped_unclassified_attempts']}"])
    return "\n".join(lines)


def _emit(payload: dict, exit_code: int) -> None:
    typer.echo(json.dumps(payload, indent=2))
    raise typer.Exit(exit_code)


def register_report(app: typer.Typer) -> None:
    """Register the `report` command on the given Typer application."""

    @app.command("report")
    def report_cmd(
        task_id: Optional[str] = typer.Option(None, "--task-id", help="Filter by task_id."),
        run_id: Optional[str] = typer.Option(None, "--run-id", help="Filter by run_id."),
        ledger: Optional[Path] = typer.Option(
            None,
            "--ledger",
            help="Custom ledger JSONL path (defaults to .git/patchtally/ledger.jsonl).",
        ),
        output: Optional[Path] = typer.Option(
            None,
            "--output",
            help="Directory where report.json and summary.md are written.",
        ),
        html: bool = typer.Option(False, "--html", help="Write report.html in --output or the current directory."),
        synthetic: bool = typer.Option(False, "--synthetic", help="Label simulated benchmark data."),
        manifest: Optional[Path] = typer.Option(
            None,
            "--manifest",
            help="Optional JSON manifest mapping run_id to strategy.",
        ),
    ) -> None:
        """Generate a metrics report from the PatchTally JSONL ledger."""
        ledger_path: Optional[Path] = None
        try:
            ledger_path = ledger if ledger is not None else default_ledger_path()
            events, invalid = load_ledger(ledger_path, must_exist=ledger is not None)
            strategy_map = load_strategy_manifest(manifest)

            filtered = [
                e for e in events
                if (task_id is None or e.task_id == task_id)
                and (run_id is None or e.run_id == run_id)
            ]
            runs, meta = events_to_runs(filtered, manifest=strategy_map)
            metrics_payload = compute_summary_metrics(runs, meta)
        except (OSError, ValueError, RecursionError, ArithmeticError) as error:
            _emit(
                {
                    "status": "ERROR",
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

        report = {
            "status": status,
            "ledger": str(ledger_path),
            "filters": {"task_id": task_id, "run_id": run_id},
            "invalid": len(invalid_lines),
            "invalid_lines": invalid_lines,
            "skipped_unclassified_attempts": meta["skipped_unclassified_attempts"],
            "metrics": metrics_payload,
        }

        if synthetic:
            report["synthetic"] = True
        if output is not None or html:
            try:
                directory = output or Path.cwd()
                names = ["report.json", "summary.md"] if output else []
                if html:
                    names.append("report.html")
                targets = {(directory / name).resolve() for name in names}
                if any(path.resolve() in targets for path in (ledger_path, manifest) if path):
                    raise ValueError("report output would overwrite an input file")
                if html:
                    html_path = directory / "report.html"
                    report["html"] = str(html_path)
                    write_html_report(
                        report, html_path, synthetic=synthetic,
                        strategies=compute_comparison(runs, filtered, by="strategy"),
                        models=compute_comparison(runs, filtered, by="model"),
                    )
                if output is not None:
                    reporting.write_files(report, directory, _summary_md(report))
            except (OSError, ValueError, ArithmeticError) as error:
                _emit(
                    {
                        "status": "ERROR",
                        "ledger": str(ledger_path),
                        "error": str(error),
                    },
                    exit_code=2,
                )

        _emit(report, exit_code=exit_code)
