import json
import subprocess
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from typer.testing import CliRunner

from patchtally.cli import DEFAULT, app
from patchtally.ledger import Ledger, LedgerEvent, TokenUsage
from patchtally.ledger_adapter import events_to_runs
from patchtally.metrics import cost_to_verified_usd
from patchtally.traceability import (
    ExpectedRun,
    RunManifest,
    declare_run_abandoned,
    declare_run_start,
    evaluate_auditable_runs,
    record_verification_evidence,
)

T0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)
runner = CliRunner()


def _write_report(
    directory: Path,
    name: str,
    status: str,
    *,
    contract_sha: str = "c" * 64,
    candidate_sha: str = "a" * 64,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        json.dumps(
            {
                "status": status,
                "contract_sha256": contract_sha,
                "inputs_sha256": {"candidate": candidate_sha},
            }
        ),
        encoding="utf-8",
    )
    return path


def _usage_event(
    event_id: str,
    *,
    task_id: str = "t1",
    run_id: str = "r1",
    attempt_id: str = "a1",
    cost: Decimal | None = Decimal("0.40"),
    cost_source: str = "actual",
    offset_s: int = 0,
    role: str = "implementation",
    status: str | None = None,
) -> LedgerEvent:
    return LedgerEvent(
        event_id=event_id,
        task_id=task_id,
        run_id=run_id,
        attempt_id=attempt_id,
        timestamp=T0 + timedelta(seconds=offset_s),
        role=role,  # type: ignore[arg-type]
        agent="agent-a",
        model="economy-model",
        usage=TokenUsage(input_tokens=100, output_tokens=50),
        api_cost=cost,
        cost_source=cost_source,  # type: ignore[arg-type]
        event_kind="usage",
        status=status,
    )


def test_astra_bug1_usage_cost_preserved_with_cost_free_verification(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    evidence_dir = tmp_path / "evidence"
    rep = _write_report(evidence_dir, "r1-a1.json", "VERIFIED")

    assert ledger.append(_usage_event("u1", cost=Decimal("0.40"), offset_s=0))
    record_verification_evidence(
        ledger,
        report_path=rep,
        task_id="t1",
        run_id="r1",
        attempt_id="a1",
        timestamp=T0 + timedelta(seconds=10),
    )

    events, _ = ledger.read_events(strict=True)
    runs, _ = events_to_runs(events, auditable=True)
    assert len(runs) == 1
    assert runs[0].attempts[0].status == "VERIFIED"
    assert runs[0].attempts[0].api_cost_usd == Decimal("0.40")
    c2v = cost_to_verified_usd(runs)
    assert c2v["api_usd_total"] == Decimal("0.40")
    assert c2v["api_usd_per_verified"] == Decimal("0.40")


def test_astra_bug2_implementation_claim_cannot_override_verification(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    evidence_dir = tmp_path / "evidence"
    rep = _write_report(evidence_dir, "r1-a1.json", "FALSE_DONE")

    record_verification_evidence(
        ledger,
        report_path=rep,
        task_id="t1",
        run_id="r1",
        attempt_id="a1",
        timestamp=T0,
    )
    # Later implementation event falsely claiming VERIFIED
    ledger.append(
        _usage_event(
            "u-lie",
            cost=Decimal("0.10"),
            offset_s=30,
            role="implementation",
            status="VERIFIED",
        )
    )

    events, _ = ledger.read_events(strict=True)
    result = evaluate_auditable_runs(events)
    assert result["runs"][0].attempts[0].status == "FALSE_DONE"
    assert result["metrics"]["verified_runs"] == 0


def test_false_done_then_verified_and_explicit_abandonment(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ev_dir = tmp_path / "evidence"
    manifest = RunManifest(
        task_id="t1",
        expected_runs=(
            ExpectedRun("t1", "r1", "economy_then_premium"),
            ExpectedRun("t1", "r2", "economy_then_premium"),
        ),
    )

    # Run 1: start -> FALSE_DONE ($0.10) -> VERIFIED ($0.40)
    declare_run_start(ledger, task_id="t1", run_id="r1", timestamp=T0)
    ledger.append(_usage_event("r1-u1", run_id="r1", attempt_id="a1", cost=Decimal("0.10"), offset_s=1))
    record_verification_evidence(
        ledger,
        report_path=_write_report(ev_dir, "r1-a1.json", "FALSE_DONE"),
        task_id="t1",
        run_id="r1",
        attempt_id="a1",
        timestamp=T0 + timedelta(seconds=2),
    )
    ledger.append(_usage_event("r1-u2", run_id="r1", attempt_id="a2", cost=Decimal("0.40"), offset_s=3))
    record_verification_evidence(
        ledger,
        report_path=_write_report(ev_dir, "r1-a2.json", "VERIFIED"),
        task_id="t1",
        run_id="r1",
        attempt_id="a2",
        timestamp=T0 + timedelta(seconds=4),
    )

    events_r1, _ = ledger.read_events(strict=True)
    res_r1 = evaluate_auditable_runs(events_r1)
    assert res_r1["metrics"]["api_usd_per_verified"] == "0.50"
    assert res_r1["metrics"]["attempts_to_verified_median"] == 2.0
    assert res_r1["trust_level"] == "independent"

    # Run 2: start -> PARTIAL ($0.30) -> NOT abandoned yet -> open!
    declare_run_start(ledger, task_id="t1", run_id="r2", timestamp=T0 + timedelta(seconds=5))
    ledger.append(_usage_event("r2-u1", run_id="r2", attempt_id="a1", cost=Decimal("0.30"), offset_s=6))
    record_verification_evidence(
        ledger,
        report_path=_write_report(ev_dir, "r2-a1.json", "PARTIAL"),
        task_id="t1",
        run_id="r2",
        attempt_id="a1",
        timestamp=T0 + timedelta(seconds=7),
    )
    events_open, _ = ledger.read_events(strict=True)
    res_open = evaluate_auditable_runs(events_open, manifest=manifest)
    assert res_open["run_states"]["r2"] == "open"
    assert res_open["abandoned_runs"] == []

    # Explicit abandonment on Run 2 -> $0.80 for 1 success out of 2 runs
    declare_run_abandoned(ledger, task_id="t1", run_id="r2", timestamp=T0 + timedelta(seconds=8))
    events_all, _ = ledger.read_events(strict=True)
    res_all = evaluate_auditable_runs(events_all, manifest=manifest)
    assert res_all["run_states"] == {"r1": "closed", "r2": "abandoned"}
    assert res_all["metrics"]["verified_runs"] == 1
    assert res_all["metrics"]["api_usd_total"] == "0.80"
    assert res_all["metrics"]["api_usd_per_verified"] == "0.80"
    assert res_all["cost_complete"] is True


def test_unknown_usage_and_missing_expected_run(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ev_dir = tmp_path / "evidence"
    manifest = RunManifest(
        task_id="t1",
        expected_runs=(
            ExpectedRun("t1", "r1", "eco"),
            ExpectedRun("t1", "r2", "eco"),  # never started!
        ),
    )
    declare_run_start(ledger, task_id="t1", run_id="r1", timestamp=T0)
    record_verification_evidence(
        ledger,
        report_path=_write_report(ev_dir, "r1-a1.json", "VERIFIED"),
        task_id="t1",
        run_id="r1",
        attempt_id="a1",
        timestamp=T0 + timedelta(seconds=1),
    )

    events, _ = ledger.read_events(strict=True)
    res = evaluate_auditable_runs(events, manifest=manifest)
    assert res["metrics"]["verified_runs"] == 1
    assert res["metrics"]["api_usd_total"] is None
    assert res["metrics"]["api_usd_per_verified"] is None
    assert res["never_started_runs"] == ["r2"]
    assert res["missing_expected_runs"] == ["r2"]
    assert res["cost_complete"] is False


def test_tampered_missing_wrong_candidate_and_conflicting_evidence(tmp_path: Path) -> None:
    ev_dir = tmp_path / "evidence"
    candidate = tmp_path / "candidate"
    candidate.mkdir()

    # 1. Tampered report
    ledger1 = Ledger(tmp_path / "l1.jsonl")
    rep = _write_report(ev_dir, "tamper.json", "VERIFIED", candidate_sha="b" * 64)
    record_verification_evidence(
        ledger1, report_path=rep, task_id="t1", run_id="r1", attempt_id="a1", candidate_root=candidate
    )
    rep.write_text('{"status":"VERIFIED","tampered":true}', encoding="utf-8")
    res1 = evaluate_auditable_runs(ledger1.read_events(strict=True)[0], candidate_root=candidate)
    assert res1["metrics"]["verified_runs"] == 0
    assert res1["trust_level"] == "blocked"
    assert res1["evidence_issues"]

    # 2. Wrong candidate_sha256
    ledger2 = Ledger(tmp_path / "l2.jsonl")
    rep2 = _write_report(ev_dir, "wrong-cand.json", "VERIFIED", candidate_sha="b" * 64)
    record_verification_evidence(
        ledger2, report_path=rep2, task_id="t1", run_id="r1", attempt_id="a1", candidate_root=candidate
    )
    res2 = evaluate_auditable_runs(
        ledger2.read_events(strict=True)[0],
        candidate_root=candidate,
        expected_candidate_sha256="f" * 64,
    )
    assert res2["metrics"]["verified_runs"] == 0
    assert res2["evidence_issues"]

    # 3. Conflicting proofs on same attempt
    ledger3 = Ledger(tmp_path / "l3.jsonl")
    rep_ok = _write_report(ev_dir, "ok.json", "VERIFIED")
    rep_bad = _write_report(ev_dir, "bad.json", "FALSE_DONE")
    record_verification_evidence(
        ledger3, report_path=rep_bad, task_id="t1", run_id="r1", attempt_id="a1", timestamp=T0
    )
    record_verification_evidence(
        ledger3,
        report_path=rep_ok,
        task_id="t1",
        run_id="r1",
        attempt_id="a1",
        timestamp=T0 + timedelta(seconds=1),
    )
    res3 = evaluate_auditable_runs(ledger3.read_events(strict=True)[0])
    assert res3["metrics"]["verified_runs"] == 0
    assert res3["conflicts"]
    assert res3["trust_level"] == "blocked"

    # 4. Evidence inside candidate tree rejected
    inside = _write_report(candidate, "inside.json", "VERIFIED")
    with pytest.raises(ValueError, match="outside the candidate"):
        record_verification_evidence(
            Ledger(tmp_path / "l4.jsonl"),
            report_path=inside,
            task_id="t1",
            run_id="r1",
            attempt_id="a1",
            candidate_root=candidate,
        )


def test_reimport_same_report_is_idempotent(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    rep = _write_report(tmp_path / "evidence", "idem.json", "VERIFIED")
    ledger.append(_usage_event("u1", cost=Decimal("0.25")))

    _, first = record_verification_evidence(
        ledger, report_path=rep, task_id="t1", run_id="r1", attempt_id="a1", timestamp=T0
    )
    _, second = record_verification_evidence(
        ledger, report_path=rep, task_id="t1", run_id="r1", attempt_id="a1", timestamp=T0
    )
    assert first is True
    assert second is False

    events, _ = ledger.read_events(strict=True)
    res = evaluate_auditable_runs(events)
    assert len(res["runs"][0].attempts) == 1
    assert res["metrics"]["api_usd_total"] == "0.25"


def test_historical_legacy_events_marked_declarative(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "legacy.jsonl")
    ledger.append(
        LedgerEvent(
            event_id="leg-1",
            task_id="t1",
            run_id="r1",
            attempt_id="a1",
            timestamp=T0,
            role="implementation",
            agent="old-agent",
            model="old-model",
            usage=TokenUsage(input_tokens=50, output_tokens=20),
            api_cost=Decimal("0.10"),
            cost_source="actual",
            status="VERIFIED",
        )
    )
    res = evaluate_auditable_runs(ledger.read_events(strict=True)[0])
    assert res["trust_level"] == "declarative"


def test_cli_verify_records_external_evidence_and_rejects_inside_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=repo)
    subprocess.check_call(["git", "config", "user.email", "t@example.invalid"], cwd=repo)
    subprocess.check_call(["git", "config", "user.name", "Test"], cwd=repo)
    (repo / "src.py").write_text("v1\n", encoding="utf-8")
    (repo / ".patchtally.yml").write_text(DEFAULT, encoding="utf-8")
    subprocess.check_call(["git", "add", "."], cwd=repo)
    subprocess.check_call(["git", "commit", "-qm", "base"], cwd=repo)
    monkeypatch.chdir(repo)

    out_dir = tmp_path / "external_evidence"
    ledger_path = tmp_path / "audit_ledger.jsonl"

    res = runner.invoke(
        app,
        [
            "verify",
            "--output",
            str(out_dir),
            "--ledger",
            str(ledger_path),
            "--task-id",
            "t-cli",
            "--run-id",
            "r-cli",
            "--attempt-id",
            "a1",
        ],
    )
    assert res.exit_code == 1  # PARTIAL (preflight only)
    payload = json.loads(res.stdout)
    assert payload["ledger_appended"] is True
    assert (out_dir / "report.json").is_file()

    events, _ = Ledger(ledger_path).read_events(strict=True)
    assert len(events) == 1
    assert events[0].event_kind == "verification"
    assert events[0].status == "PARTIAL"

    def fail_recording(*args, **kwargs):
        raise OSError("ledger unavailable")

    failed_dir = tmp_path / "failed_evidence"
    with monkeypatch.context() as ctx:
        ctx.setattr("patchtally.cli.record_verification_evidence", fail_recording)
        ctx.setattr("patchtally.cli.verdict", lambda report, claim: "VERIFIED")
        failure = runner.invoke(app, [
            "verify", "--output", str(failed_dir), "--ledger", str(ledger_path),
            "--task-id", "t-cli", "--run-id", "r-cli", "--attempt-id", "a-failed",
        ])
    assert failure.exit_code == 2
    persisted = json.loads((failed_dir / "report.json").read_text())
    assert persisted == json.loads(failure.stdout)
    assert persisted["status"] == "UNVERIFIABLE"
    assert persisted["error"] == "ledger unavailable"
    assert "UNVERIFIABLE" in (failed_dir / "summary.md").read_text()

    # Output inside candidate tree must fail with UNVERIFIABLE (exit 2)
    bad_res = runner.invoke(
        app,
        [
            "verify",
            "--output",
            str(repo / "inside_report"),
            "--ledger",
            str(ledger_path),
            "--task-id",
            "t-cli",
            "--run-id",
            "r-cli",
            "--attempt-id",
            "a2",
        ],
    )
    assert bad_res.exit_code == 2
    assert json.loads(bad_res.stdout)["status"] == "UNVERIFIABLE"

    assert not (repo / "inside_report").exists()
    for extra in (["--ledger", str(ledger_path)], ["--attempt-id", "a3"]):
        incomplete = runner.invoke(app, ["verify", *extra])
        assert incomplete.exit_code == 2
        assert "--ledger" in json.loads(incomplete.stdout)["error"]
    assert len(Ledger(ledger_path).read_events(strict=True)[0]) == 1


def test_auditable_mode_requires_evidence_even_with_verification_role():
    event = _usage_event("declaration", run_id="run", attempt_id="a1",
                         role="verification", status="VERIFIED")
    result = evaluate_auditable_runs([event])
    assert result["metrics"]["verified_runs"] == 0
    assert not result["cost_complete"]
