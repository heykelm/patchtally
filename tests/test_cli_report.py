import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from patchtally.cli import app

BENCH_DIR = Path(__file__).resolve().parent.parent / "examples" / "benchmark"
runner = CliRunner()


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args], cwd=root, text=True, stderr=subprocess.PIPE
    ).strip()


def _write_events(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(r) + "\n" for r in rows),
        encoding="utf-8",
    )


def _sample_event(
    event_id: str,
    *,
    task_id: str = "t1",
    run_id: str = "t1__economy_only",
    attempt_id: str = "a1",
    status: str = "VERIFIED",
    api_cost: str | None = "0.25",
    cost_source: str = "actual",
) -> dict:
    return {
        "event_id": event_id,
        "task_id": task_id,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "timestamp": "2026-01-15T09:00:00Z",
        "role": "verification",
        "agent": "verifier",
        "model": "economy-model",
        "usage": {"input_tokens": 100, "cached_input_tokens": 10, "output_tokens": 20},
        "api_cost": api_cost,
        "currency": "USD",
        "cost_source": cost_source,
        "status": status,
    }


def test_report_default_git_ledger_and_output_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(tmp_path, "init", "-q", "-b", "main")
    subdir = tmp_path / "sub"
    subdir.mkdir()
    monkeypatch.chdir(subdir)

    ledger = tmp_path / ".git" / "patchtally" / "ledger.jsonl"
    _write_events(
        ledger,
        [
            _sample_event("e1", task_id="t1", run_id="t1__eco", status="VERIFIED"),
            _sample_event("e2", task_id="t2", run_id="t2__eco", status="FALSE_DONE"),
        ],
    )

    out_dir = tmp_path / "reports"
    result = runner.invoke(app, ["report", "--output", str(out_dir)])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "OK"
    assert payload["metrics"]["runs"] == 2
    assert payload["metrics"]["verified_runs"] == 1
    assert payload["metrics"]["false_done_rate"] == 0.5
    assert (out_dir / "report.json").is_file()
    assert (out_dir / "summary.md").is_file()
    assert "PatchTally Report" in (out_dir / "summary.md").read_text(encoding="utf-8")


def test_report_task_and_run_filters(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    _write_events(
        ledger,
        [
            _sample_event("e1", task_id="t1", run_id="r1", status="VERIFIED"),
            _sample_event("e2", task_id="t2", run_id="r2", status="PARTIAL"),
        ],
    )

    res_task = runner.invoke(
        app, ["report", "--ledger", str(ledger), "--task-id", "t1"]
    )
    assert res_task.exit_code == 0
    assert json.loads(res_task.stdout)["metrics"]["runs"] == 1
    assert json.loads(res_task.stdout)["metrics"]["verified_runs"] == 1

    res_run = runner.invoke(
        app, ["report", "--ledger", str(ledger), "--run-id", "r2"]
    )
    assert res_run.exit_code == 0
    assert json.loads(res_run.stdout)["metrics"]["verified_runs"] == 0


def test_report_empty_invalid_and_missing_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")

    res_empty = runner.invoke(app, ["report", "--ledger", str(empty)])
    assert res_empty.exit_code == 0
    assert json.loads(res_empty.stdout)["status"] == "EMPTY"

    dirty = tmp_path / "dirty.jsonl"
    secret = "SECRET_LEAK_GUARD"
    dirty.write_text(
        f'{{"broken": "{secret}"\n' + json.dumps(_sample_event("e1")) + "\n",
        encoding="utf-8",
    )
    res_partial = runner.invoke(app, ["report", "--ledger", str(dirty)])
    assert res_partial.exit_code == 1
    assert secret not in res_partial.stdout
    assert json.loads(res_partial.stdout)["status"] == "PARTIAL"

    res_missing = runner.invoke(
        app, ["report", "--ledger", str(tmp_path / "missing.jsonl")]
    )
    assert res_missing.exit_code == 2
    assert json.loads(res_missing.stdout)["status"] == "ERROR"


def test_report_on_synthetic_benchmark() -> None:
    expected = json.loads(
        (BENCH_DIR / "expected_results.json").read_text(encoding="utf-8")
    )
    res = runner.invoke(
        app, ["report", "--ledger", str(BENCH_DIR / "events.jsonl")]
    )
    assert res.exit_code == 0
    payload = json.loads(res.stdout)
    assert payload["status"] == "OK"
    assert payload["metrics"]["runs"] == expected["runs_count"]
    assert payload["metrics"]["verified_runs"] == expected["overall"]["verified_runs"]
    assert payload["metrics"]["cost"]["api_usd_all_runs"] is None
    assert payload["metrics"]["cost"]["has_unknown_cost"] is True


def test_output_cannot_overwrite_ledger(tmp_path):
    source = tmp_path / "report.json"
    original = json.dumps(_sample_event("e1"))
    source.write_text(original)
    result = runner.invoke(app, ["report", "--ledger", str(source), "--output", str(tmp_path)])
    assert result.exit_code == 2
    assert source.read_text() == original


@pytest.mark.parametrize("command", ["report", "compare"])
def test_private_key_not_in_report(tmp_path, command):
    source = tmp_path / "ledger.jsonl"
    source.write_text(json.dumps({"PRIVATE_KEY": "PRIVATE_VALUE"}))
    result = runner.invoke(app, [command, "--ledger", str(source)])
    assert result.exit_code == 1
    assert "PRIVATE" not in result.stdout


def test_html_benchmark_in_output_directory(tmp_path):
    result = runner.invoke(app, ["report", "--html", "--synthetic", "--output", str(tmp_path),
                                 "--ledger", str(BENCH_DIR / "events.jsonl")])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == json.loads((tmp_path / "report.json").read_text())
    assert (tmp_path / "report.html").read_bytes() == (BENCH_DIR / "demo-report.html").read_bytes()
    assert "synthétiques" in (tmp_path / "summary.md").read_text()


def test_filtered_html_without_output(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["report", "--html", "--ledger", str(BENCH_DIR / "events.jsonl"),
                                 "--run-id", "bug-01__economy_only"])
    assert result.exit_code == 0
    content = (tmp_path / "report.html").read_text()
    assert "economy_only" in content and "premium_only" not in content
    assert "Synthetic Data" not in content
    assert "Highest final success" not in content
    assert not (tmp_path / "report.json").exists()


def test_html_refuses_input_collision(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "report.html"
    source.write_text("{}")
    result = runner.invoke(app, ["report", "--html", "--ledger", str(source)])
    assert result.exit_code == 2
    assert source.read_text() == "{}"
