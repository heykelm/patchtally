import json
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from patchtally.cli import app
from patchtally.ledger import Ledger

runner = CliRunner()


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args],
        cwd=root,
        text=True,
        stderr=subprocess.PIPE,
    ).strip()


def _event_dict(
    event_id: str = "evt-1",
    *,
    api_cost: str = "0.123456789",
    cost_source: str = "actual",
) -> dict:
    return {
        "event_id": event_id,
        "task_id": "parse-leap-day",
        "run_id": "run-1",
        "attempt_id": "att-1",
        "timestamp": "2026-12-18T12:00:00Z",
        "role": "implementation",
        "agent": "agent-a",
        "model": "economy",
        "usage": {
            "input_tokens": 100,
            "cached_input_tokens": 20,
            "output_tokens": 50,
        },
        "api_cost": api_cost,
        "currency": "USD",
        "cost_source": cost_source,
    }


@pytest.fixture
def git_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_import_valid_into_default_git_ledger(git_repo: Path) -> None:
    source = git_repo / "events.jsonl"
    source.write_text(
        json.dumps(_event_dict("e1")) + "\n" + json.dumps(_event_dict("e2")) + "\n",
        encoding="utf-8",
    )

    result = runner.invoke(app, ["import", str(source)])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    expected_ledger = git_repo.resolve() / ".git" / "patchtally" / "ledger.jsonl"
    assert payload == {
        "status": "IMPORTED",
        "imported": 2,
        "duplicates": 0,
        "invalid": 0,
        "invalid_lines": [],
        "ledger": str(expected_ledger),
    }
    assert expected_ledger.is_file()


def test_import_empty_file(git_repo: Path) -> None:
    source = git_repo / "empty.jsonl"
    source.write_text("", encoding="utf-8")

    result = runner.invoke(app, ["import", str(source)])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "IMPORTED"
    assert payload["imported"] == 0
    assert payload["duplicates"] == 0
    assert payload["invalid"] == 0
    assert payload["invalid_lines"] == []


def test_import_duplicates_within_same_file(git_repo: Path) -> None:
    source = git_repo / "dups.jsonl"
    row = json.dumps(_event_dict("dup-1"))
    source.write_text(f"{row}\n{row}\n{row}\n", encoding="utf-8")

    result = runner.invoke(app, ["import", str(source)])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "IMPORTED"
    assert payload["imported"] == 1
    assert payload["duplicates"] == 2
    assert payload["invalid"] == 0


def test_reimport_is_idempotent(git_repo: Path) -> None:
    source = git_repo / "events.jsonl"
    source.write_text(json.dumps(_event_dict("idem-1")) + "\n", encoding="utf-8")

    first = runner.invoke(app, ["import", str(source)])
    assert first.exit_code == 0
    assert json.loads(first.stdout)["imported"] == 1

    second = runner.invoke(app, ["import", str(source)])
    assert second.exit_code == 0
    payload = json.loads(second.stdout)
    assert payload["status"] == "IMPORTED"
    assert payload["imported"] == 0
    assert payload["duplicates"] == 1
    assert payload["invalid"] == 0


def test_import_malformed_json_partial_and_no_secret_leak(git_repo: Path) -> None:
    source = git_repo / "malformed.jsonl"
    secret = "sk-live-super-secret-value"
    source.write_text(
        f'{{"broken": "{secret}"\n' + json.dumps(_event_dict("ok-1")) + "\n",
        encoding="utf-8",
    )

    result = runner.invoke(app, ["import", str(source)])
    assert result.exit_code == 1
    assert secret not in result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "PARTIAL"
    assert payload["imported"] == 1
    assert payload["invalid"] == 1
    assert len(payload["invalid_lines"]) == 1
    assert payload["invalid_lines"][0]["line_number"] == 1
    assert "raw" not in payload["invalid_lines"][0]


def test_import_invalid_event_partial_and_no_secret_leak(git_repo: Path) -> None:
    source = git_repo / "invalid_event.jsonl"
    secret = "TOP_SECRET_TOKEN_XYZ"
    bad_event = _event_dict("bad-1")
    bad_event["cost_source"] = "unknown"
    bad_event["secret_field"] = secret
    source.write_text(
        json.dumps(bad_event) + "\n" + json.dumps(_event_dict("ok-2")) + "\n",
        encoding="utf-8",
    )

    result = runner.invoke(app, ["import", str(source)])
    assert result.exit_code == 1
    assert secret not in result.stdout
    payload = json.loads(result.stdout)
    assert payload["status"] == "PARTIAL"
    assert payload["imported"] == 1
    assert payload["invalid"] == 1
    assert payload["invalid_lines"][0]["line_number"] == 1


def test_import_strict_rejects_partial_write(git_repo: Path) -> None:
    ledger_path = git_repo / ".git" / "patchtally" / "ledger.jsonl"
    source = git_repo / "mixed.jsonl"
    source.write_text(
        json.dumps(_event_dict("valid-1")) + "\n{bad json\n",
        encoding="utf-8",
    )

    result = runner.invoke(app, ["import", str(source), "--strict"])
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR"
    assert payload["imported"] == 0
    assert not ledger_path.exists()


def test_import_missing_source_returns_error(git_repo: Path) -> None:
    result = runner.invoke(app, ["import", str(git_repo / "missing.jsonl")])
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR"
    assert payload["imported"] == 0
    assert "error" in payload


def test_import_custom_ledger_and_decimal_precision(tmp_path: Path) -> None:
    source = tmp_path / "events.jsonl"
    custom_ledger = tmp_path / "nested" / "dir" / "custom.jsonl"
    precise_cost = "0.1234567890123456789"
    source.write_text(
        json.dumps(_event_dict("dec-1", api_cost=precise_cost)) + "\n",
        encoding="utf-8",
    )

    result = runner.invoke(
        app, ["import", str(source), "--ledger", str(custom_ledger)]
    )
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "IMPORTED"
    assert payload["ledger"] == str(custom_ledger)

    events, invalid = Ledger(custom_ledger).read_events()
    assert invalid == []
    assert len(events) == 1
    assert events[0].api_cost == Decimal(precise_cost)


def test_import_from_git_subdirectory(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    subdir = git_repo / "packages" / "sub"
    subdir.mkdir(parents=True)
    monkeypatch.chdir(subdir)

    source = subdir / "events.jsonl"
    source.write_text(json.dumps(_event_dict("sub-1")) + "\n", encoding="utf-8")

    result = runner.invoke(app, ["import", "events.jsonl"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    expected_ledger = git_repo.resolve() / ".git" / "patchtally" / "ledger.jsonl"
    assert payload["status"] == "IMPORTED"
    assert payload["ledger"] == str(expected_ledger)
    assert expected_ledger.is_file()


def test_import_outside_git_repo_default_fails_and_custom_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "events.jsonl"
    source.write_text(json.dumps(_event_dict("ext-1")) + "\n", encoding="utf-8")

    fail_res = runner.invoke(app, ["import", str(source)])
    assert fail_res.exit_code == 2
    assert json.loads(fail_res.stdout)["status"] == "ERROR"

    custom = tmp_path / "out" / "ledger.jsonl"
    ok_res = runner.invoke(app, ["import", str(source), "--ledger", str(custom)])
    assert ok_res.exit_code == 0
    assert json.loads(ok_res.stdout)["status"] == "IMPORTED"
    assert custom.is_file()


def test_import_preserves_existing_ledger_events(git_repo: Path) -> None:
    custom = git_repo / "ledger.jsonl"

    first_src = git_repo / "first.jsonl"
    first_src.write_text(json.dumps(_event_dict("old-1")) + "\n", encoding="utf-8")
    assert runner.invoke(app, ["import", str(first_src), "--ledger", str(custom)]).exit_code == 0
    initial_line = custom.read_text(encoding="utf-8").splitlines()[0]

    second_src = git_repo / "second.jsonl"
    second_src.write_text(json.dumps(_event_dict("new-1")) + "\n", encoding="utf-8")
    res = runner.invoke(app, ["import", str(second_src), "--ledger", str(custom)])
    assert res.exit_code == 0

    lines = custom.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[0] == initial_line
    events, _ = Ledger(custom).read_events()
    assert [e.event_id for e in events] == ["old-1", "new-1"]


def test_import_rejects_identical_source_and_destination(git_repo: Path) -> None:
    ledger_path = git_repo / "ledger.jsonl"
    ledger_path.write_text(json.dumps(_event_dict("same-1")) + "\n", encoding="utf-8")
    before = ledger_path.read_text(encoding="utf-8")

    result = runner.invoke(
        app, ["import", str(ledger_path), "--ledger", str(ledger_path)]
    )
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload["status"] == "ERROR"
    assert ledger_path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("flags,code", [([], 1), (["--strict"], 2)])
def test_invalid_field_name_is_private(git_repo, flags, code):
    source = git_repo / "events.jsonl"
    source.write_text(json.dumps({**_event_dict(), "PRIVATE_FIELD": "value"}))
    result = runner.invoke(app, ["import", str(source), *flags])
    assert result.exit_code == code
    assert "PRIVATE_FIELD" not in result.stdout
    assert json.loads(result.stdout)["invalid_lines"][0]["line_number"] == 1


def test_hardlink_source_is_rejected(git_repo):
    source = git_repo / "source.jsonl"
    source.write_text(json.dumps(_event_dict()))
    dest = git_repo / "alias.jsonl"
    dest.hardlink_to(source)
    result = runner.invoke(app, ["import", str(source), "--ledger", str(dest)])
    assert result.exit_code == 2


def test_append_after_unterminated_record(git_repo):
    source = git_repo / "source.jsonl"
    dest = git_repo / "ledger.jsonl"
    dest.write_text(json.dumps(_event_dict("first")))
    source.write_text(json.dumps(_event_dict("second")))
    result = runner.invoke(app, ["import", str(source), "--ledger", str(dest)])
    assert result.exit_code == 0
    events, _ = Ledger(dest).read_events(strict=True)
    assert [event.event_id for event in events] == ["first", "second"]
