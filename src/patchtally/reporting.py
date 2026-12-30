import json
from pathlib import Path
from tempfile import NamedTemporaryFile


def write(report, output: Path):
    lines = [f"# PatchTally · {report['status']}", "", "    Base → Candidate"]
    for row in report.get("checks", []):
        base = row["base"]["status"] if row["base"] else "—"
        lines.append(f"    {row['id']}  {base} → {row['candidate']['status']}  ({row['status']})")
    for key in ("violations", "warnings", "contradictions", "pending_checks", "error"):
        if report.get(key):
            lines.append(f"    {key} = {json.dumps(report[key], ensure_ascii=False)}")
    write_files(report, output, "\n".join(lines))


def write_files(report, output: Path, summary: str):
    output.mkdir(parents=True, exist_ok=True)
    for name, body in [("report.json", json.dumps(report, indent=2)), ("summary.md", summary)]:
        with NamedTemporaryFile("w", dir=output, delete=False, encoding="utf-8") as file:
            file.write(body + "\n")
        Path(file.name).replace(output / name)
