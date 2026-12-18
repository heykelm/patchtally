"""Generate the standalone HTML demo report from the synthetic benchmark."""
from __future__ import annotations

import argparse
from pathlib import Path

from patchtally.html_report import write_html_report
from patchtally.ledger_adapter import (
    compute_comparison,
    compute_summary_metrics,
    events_to_runs,
    load_ledger,
)

BENCH_DIR = Path(__file__).resolve().parent


def generate_demo(
    events_path: Path = BENCH_DIR / "events.jsonl",
    output_path: Path = BENCH_DIR / "demo-report.html",
) -> Path:
    events, invalid = load_ledger(events_path, must_exist=True, strict=True)
    runs, meta = events_to_runs(events)
    summary_metrics = compute_summary_metrics(runs, meta)
    strategies = compute_comparison(runs, events, by="strategy")
    models = compute_comparison(runs, events, by="model")

    report = {
        "status": "OK",
        "ledger": str(events_path),
        "invalid": len(invalid),
        "metrics": summary_metrics,
    }
    write_html_report(
        report,
        output_path,
        strategies=strategies,
        models=models,
        synthetic=True,
    )
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate PatchTally HTML demo report.")
    parser.add_argument(
        "--output",
        type=Path,
        default=BENCH_DIR / "demo-report.html",
        help="Destination HTML file path.",
    )
    args = parser.parse_args()
    out = generate_demo(output_path=args.output)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
