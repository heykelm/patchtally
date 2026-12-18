import json
from pathlib import Path

from typer.testing import CliRunner

from patchtally.cli import app

EX_DIR = Path(__file__).resolve().parent.parent / "examples" / "adapters"
runner = CliRunner()


def test_cli_convert_and_import_roundtrip(tmp_path: Path) -> None:
    out_events = tmp_path / "events.jsonl"
    ledger_path = tmp_path / "ledger.jsonl"

    res_conv = runner.invoke(
        app,
        [
            "convert",
            "openai",
            str(EX_DIR / "openai.jsonl"),
            "--output",
            str(out_events),
            "--task-id",
            "t1",
            "--run-id",
            "r1",
            "--attempt-id",
            "a1",
            "--strict",
        ],
    )
    assert res_conv.exit_code == 0
    conv_payload = json.loads(res_conv.stdout)
    assert conv_payload["status"] == "CONVERTED"
    assert conv_payload["converted"] == 2

    res_imp = runner.invoke(
        app,
        ["import", str(out_events), "--strict", "--ledger", str(ledger_path)],
    )
    assert res_imp.exit_code == 0
    assert json.loads(res_imp.stdout)["imported"] == 2


def test_cli_convert_errors_and_strict_mode(tmp_path: Path) -> None:
    bad_src = tmp_path / "bad.jsonl"
    out = tmp_path / "out.jsonl"
    bad_src.write_text(
        "{invalid json\n"
        '{"id":"ok1","created":1768467600,"model":"m","usage":{"input_tokens":5,"output_tokens":2}}\n',
        encoding="utf-8",
    )

    # Normal mode -> PARTIAL (exit 1), 1 converted
    res_partial = runner.invoke(
        app,
        [
            "convert",
            "openai",
            str(bad_src),
            "--output",
            str(out),
            "--task-id",
            "t1",
            "--run-id",
            "r1",
            "--attempt-id",
            "a1",
        ],
    )
    assert res_partial.exit_code == 1
    assert json.loads(res_partial.stdout)["status"] == "PARTIAL"
    assert json.loads(res_partial.stdout)["converted"] == 1

    # Strict mode -> ERROR (exit 2), no output written
    strict_out = tmp_path / "strict_out.jsonl"
    res_strict = runner.invoke(
        app,
        [
            "convert",
            "openai",
            str(bad_src),
            "--output",
            str(strict_out),
            "--task-id",
            "t1",
            "--run-id",
            "r1",
            "--attempt-id",
            "a1",
            "--strict",
        ],
    )
    assert res_strict.exit_code == 2
    assert json.loads(res_strict.stdout)["status"] == "ERROR"
    assert not strict_out.exists()

    # Refuses source == output
    res_same = runner.invoke(
        app,
        ["convert", "openai", str(bad_src), "--output", str(bad_src)],
    )
    assert res_same.exit_code == 2
    assert json.loads(res_same.stdout)["status"] == "ERROR"

    # Unsupported adapter
    res_unk = runner.invoke(
        app,
        ["convert", "unknown_provider", str(bad_src), "--output", str(out)],
    )
    assert res_unk.exit_code == 2
