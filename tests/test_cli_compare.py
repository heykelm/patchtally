import json
from decimal import Decimal
from pathlib import Path

from typer.testing import CliRunner

from patchtally.cli import app

BENCH_DIR = Path(__file__).resolve().parent.parent / "examples" / "benchmark"
runner = CliRunner()


def test_compare_synthetic_benchmark_by_strategy_and_model() -> None:
    expected = json.loads(
        (BENCH_DIR / "expected_results.json").read_text(encoding="utf-8")
    )

    res_strat = runner.invoke(
        app,
        ["compare", "--by", "strategy", "--ledger", str(BENCH_DIR / "events.jsonl")],
    )
    assert res_strat.exit_code == 0
    strat_payload = json.loads(res_strat.stdout)
    assert strat_payload["status"] == "OK"
    assert set(strat_payload["groups"]) == set(expected["by_strategy"])

    for name, exp_group in expected["by_strategy"].items():
        got = strat_payload["groups"][name]
        assert got["runs"] == exp_group["runs"]
        assert got["first_pass_rate"]["first_pass_rate"] == exp_group["first_pass_success_rate"]["rate"]
        assert got["cost"]["api_usd_per_verified_runs_only"] == exp_group["api_cost_per_verified_runs_only_usd"]
        assert got["verified_runs"] == exp_group["verified_runs"]
        assert got["cost"]["api_usd_per_verified_readme"] == exp_group["api_cost_per_verified_readme_usd"]

    # Unknown cost preserved as null for economy_with_premium_review
    assert (
        strat_payload["groups"]["economy_with_premium_review"]["cost"]["api_usd_all_runs"]
        is None
    )

    res_model = runner.invoke(
        app,
        ["compare", "--by", "model", "--ledger", str(BENCH_DIR / "events.jsonl")],
    )
    assert res_model.exit_code == 0
    model_payload = json.loads(res_model.stdout)
    assert set(model_payload["groups"]) == {"economy-model", "premium-model"}
    assert model_payload["groups"]["economy-model"]["api_usd_total"] is None
    events = [json.loads(line) for line in (BENCH_DIR / "events.jsonl").read_text().splitlines()]
    for model, group in model_payload["groups"].items():
        rows = [e for e in events if e["model"] == model]
        assert any(e["api_cost"] is None for e in rows)
        assert group["api_usd_total"] is None
        for source in ("actual", "estimated"):
            amount = sum(Decimal(e["api_cost"]) for e in rows if e["cost_source"] == source)
            assert Decimal(group[source + "_api_cost"]) == amount
        assert group["tokens"]["total_tokens"] == sum(sum(e["usage"].values()) for e in rows)


def test_compare_empty_invalid_by_and_corrupted_ledger(tmp_path: Path) -> None:
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")

    res_empty = runner.invoke(app, ["compare", "--ledger", str(empty)])
    assert res_empty.exit_code == 0
    assert json.loads(res_empty.stdout)["status"] == "EMPTY"

    res_bad_by = runner.invoke(
        app, ["compare", "--by", "invalid", "--ledger", str(empty)]
    )
    assert res_bad_by.exit_code == 2
    assert json.loads(res_bad_by.stdout)["status"] == "ERROR"

    dirty = tmp_path / "dirty.jsonl"
    secret = "HIDDEN_API_SECRET"
    dirty.write_text(f'{{"secret": "{secret}"\n', encoding="utf-8")
    res_partial = runner.invoke(app, ["compare", "--ledger", str(dirty)])
    assert res_partial.exit_code == 1
    assert secret not in res_partial.stdout
    assert json.loads(res_partial.stdout)["status"] == "PARTIAL"
