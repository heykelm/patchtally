import json
from decimal import Decimal
from pathlib import Path

from typer.testing import CliRunner

from examples.benchmark.generate import STRATEGIES, generate_benchmark, write_benchmark
from patchtally import metrics
from patchtally.cli import app
from patchtally.ledger import Ledger, LedgerEvent

BENCH_DIR = Path(__file__).resolve().parent.parent / "examples" / "benchmark"
runner = CliRunner()


def _to_metrics_runs(events: list[LedgerEvent]) -> list[metrics.Run]:
    runs_map: dict[str, dict] = {}
    for evt in events:
        _, strategy = evt.run_id.split("__", 1)
        run_bucket = runs_map.setdefault(
            evt.run_id,
            {"task_id": evt.task_id, "strategy": strategy, "attempts": {}},
        )
        att = run_bucket["attempts"].setdefault(
            evt.attempt_id,
            {
                "model": evt.model,
                "status": None,
                "api_cost": Decimal("0"),
                "cost_known": True,
                "input_tokens": 0,
                "output_tokens": 0,
            },
        )
        if evt.role in ("implementation", "fix"):
            att["model"] = evt.model
        if evt.status is not None:
            att["status"] = evt.status
        if evt.cost_source == "unknown" or evt.api_cost is None:
            att["cost_known"] = False
        else:
            att["api_cost"] += evt.api_cost
        att["input_tokens"] += evt.usage.total_input_tokens
        att["output_tokens"] += evt.usage.output_tokens

    result: list[metrics.Run] = []
    for run_id, rdata in runs_map.items():
        attempts = tuple(
            metrics.Attempt(
                id=att_id,
                model=adata["model"],
                status=adata["status"],
                api_cost_usd=adata["api_cost"] if adata["cost_known"] else None,
                input_tokens=adata["input_tokens"],
                output_tokens=adata["output_tokens"],
            )
            for att_id, adata in rdata["attempts"].items()
        )
        result.append(
            metrics.Run(
                id=run_id,
                task_id=rdata["task_id"],
                strategy=rdata["strategy"],
                attempts=attempts,
            )
        )
    return result


def test_deterministic_generation_matches_committed_files(tmp_path: Path) -> None:
    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"
    ev1, exp1 = write_benchmark(out1)
    ev2, exp2 = write_benchmark(out2)

    assert ev1.read_text(encoding="utf-8") == ev2.read_text(encoding="utf-8")
    assert exp1.read_text(encoding="utf-8") == exp2.read_text(encoding="utf-8")
    assert ev1.read_text(encoding="utf-8") == (BENCH_DIR / "events.jsonl").read_text(
        encoding="utf-8"
    )
    assert exp1.read_text(encoding="utf-8") == (
        BENCH_DIR / "expected_results.json"
    ).read_text(encoding="utf-8")


def test_all_events_validate_and_ids_are_consistent() -> None:
    lines = (BENCH_DIR / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [LedgerEvent.model_validate(json.loads(line)) for line in lines]

    assert len(events) == 368
    assert len({e.event_id for e in events}) == len(events)
    assert len({e.task_id for e in events}) == 30
    assert len({e.run_id for e in events}) == 120

    # Every task_id is evaluated under all 4 strategies
    strategies_by_task: dict[str, set[str]] = {}
    for evt in events:
        task_id, strategy = evt.run_id.split("__", 1)
        assert task_id == evt.task_id
        strategies_by_task.setdefault(task_id, set()).add(strategy)
    assert all(s == set(STRATEGIES) for s in strategies_by_task.values())

    # Required statuses and cost provenances are all represented
    statuses = {e.status for e in events if e.status is not None}
    assert statuses == {"VERIFIED", "PARTIAL", "FALSE_DONE", "REGRESSION", "UNVERIFIABLE"}
    assert {e.cost_source for e in events} == {"actual", "estimated", "unknown"}


def test_cli_import_and_idempotent_reimport(tmp_path: Path) -> None:
    events_file = BENCH_DIR / "events.jsonl"
    ledger_file = tmp_path / "bench_ledger.jsonl"

    first = runner.invoke(
        app, ["import", str(events_file), "--strict", "--ledger", str(ledger_file)]
    )
    assert first.exit_code == 0
    first_payload = json.loads(first.stdout)
    assert first_payload["status"] == "IMPORTED"
    assert first_payload["imported"] == 368
    assert first_payload["duplicates"] == 0
    assert first_payload["invalid"] == 0

    second = runner.invoke(
        app, ["import", str(events_file), "--ledger", str(ledger_file)]
    )
    assert second.exit_code == 0
    second_payload = json.loads(second.stdout)
    assert second_payload["status"] == "IMPORTED"
    assert second_payload["imported"] == 0
    assert second_payload["duplicates"] == 368


def test_expected_results_and_unknown_cost_preservation() -> None:
    expected = json.loads(
        (BENCH_DIR / "expected_results.json").read_text(encoding="utf-8")
    )
    assert expected["synthetic"] is True
    assert expected["tasks_count"] == 30
    assert expected["runs_count"] == 120
    assert expected["events_count"] == 368
    assert set(expected["by_strategy"]) == set(STRATEGIES)

    # Unknown cost must stay None (null), never coerced to 0
    review_strat = expected["by_strategy"]["economy_with_premium_review"]
    assert review_strat["cost_provenance_counts"]["unknown"] > 0
    assert review_strat["api_cost_all_runs_usd"] is None
    assert review_strat["api_cost_per_verified_readme_usd"] is None
    assert expected["overall"]["api_cost_all_runs_usd"] is None


def test_comparison_with_metrics_module(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.import_jsonl(BENCH_DIR / "events.jsonl", strict=True)
    events, invalid = ledger.read_events(strict=True)
    assert invalid == []

    runs = _to_metrics_runs(events)
    expected = json.loads(
        (BENCH_DIR / "expected_results.json").read_text(encoding="utf-8")
    )

    # Global metrics comparison
    assert metrics.first_pass_rate(runs)["first_pass_rate"] == expected["overall"]["first_pass_success_rate"]["rate"]
    assert metrics.median_attempts_to_verified(runs) == expected["overall"]["attempts_to_verified_median"]
    assert metrics.false_done_rate(runs) == expected["overall"]["false_done_rate"]
    assert metrics.regression_rate(runs) == expected["overall"]["regression_rate"]
    assert metrics.verified_rate(runs) == expected["overall"]["verified_rate"]
    assert metrics.status_counts(runs) == expected["overall"]["status_counts"]

    tok = metrics.total_tokens(runs)
    assert tok["input_tokens"] == (
        expected["overall"]["tokens"]["input_tokens"]
        + expected["overall"]["tokens"]["cached_input_tokens"]
    )
    assert tok["output_tokens"] == expected["overall"]["tokens"]["output_tokens"]
    assert tok["total_tokens"] == expected["overall"]["tokens"]["total_tokens"]

    # Per-strategy comparison with metrics.by_strategy and cost_to_verified_usd
    strat_metrics = metrics.by_strategy(runs)
    for strategy in STRATEGIES:
        exp_s = expected["by_strategy"][strategy]
        got_s = strat_metrics[strategy]
        assert got_s["runs"] == exp_s["runs"]
        assert got_s["verified_runs"] == exp_s["verified_runs"]
        assert got_s["attempts"] == exp_s["attempts"]
        assert got_s["verified"] == exp_s["status_counts"]["VERIFIED"]
        assert got_s["verified_rate"] == exp_s["verified_rate"]

        exp_total = (
            Decimal(exp_s["api_cost_all_runs_usd"])
            if exp_s["api_cost_all_runs_usd"] is not None
            else None
        )
        assert got_s["api_usd_total"] == exp_total

        strat_runs = [r for r in runs if r.strategy == strategy]
        c2v = metrics.cost_to_verified_usd(strat_runs)
        exp_c2v = (
            Decimal(exp_s["api_cost_per_verified_readme_usd"])
            if exp_s["api_cost_per_verified_readme_usd"] is not None
            else None
        )
        actual = c2v["api_usd_per_verified"]
        assert (actual.quantize(Decimal("0.000001")) if actual is not None else None) == exp_c2v
        first = metrics.first_pass_rate(strat_runs)
        assert first["denominator"] == exp_s["first_pass_success_rate"]["denominator"]
        assert first["first_pass_rate"] == exp_s["first_pass_success_rate"]["rate"]
