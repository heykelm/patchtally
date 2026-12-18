from pathlib import Path

from examples.benchmark.generate_html_demo import generate_demo
from patchtally.html_report import render_html_report, write_html_report
from patchtally.ledger_adapter import (
    compute_comparison,
    compute_summary_metrics,
    events_to_runs,
    load_ledger,
)

BENCH_DIR = Path(__file__).resolve().parent.parent / "examples" / "benchmark"


def _sample_report(
    *,
    runs: int = 4,
    verified_runs: int = 3,
    attempts: int = 5,
    cost_per_verified: str | None = "0.15",
) -> dict:
    return {
        "status": "OK",
        "metrics": {
            "runs": runs,
            "verified_runs": verified_runs,
            "attempts": attempts,
            "first_pass_rate": {
                "numerator": 2,
                "denominator": runs,
                "excluded": 0,
                "first_pass_rate": 2 / runs if runs else None,
            },
            "attempts_to_verified_median": 1.0 if verified_runs else None,
            "false_done_rate": 1 / attempts if attempts else None,
            "regression_rate": 0.0 if attempts else None,
            "verified_rate": verified_runs / attempts if attempts else None,
            "status_counts": {
                "VERIFIED": verified_runs,
                "PARTIAL": 1 if attempts > verified_runs else 0,
                "FALSE_DONE": 1 if attempts > verified_runs + 1 else 0,
                "REGRESSION": 0,
                "UNVERIFIABLE": 0,
            },
            "tokens": {
                "input_tokens": 1000,
                "cached_input_tokens": 200,
                "total_input_tokens": 1200,
                "output_tokens": 300,
                "total_tokens": 1500,
            },
            "cost": {
                "currency": "USD",
                "actual_api_cost": "0.45" if cost_per_verified else None,
                "estimated_api_cost": None,
                "has_unknown_cost": cost_per_verified is None,
                "provenance_counts": {
                    "actual": 4 if cost_per_verified else 3,
                    "estimated": 0,
                    "unknown": 0 if cost_per_verified else 1,
                },
                "api_usd_all_runs": "0.45" if cost_per_verified else None,
                "api_usd_per_verified_readme": cost_per_verified,
                "api_usd_per_verified_runs_only": cost_per_verified,
            },
        },
    }


def test_valid_and_deterministic_html_generation() -> None:
    report = _sample_report()
    html1 = render_html_report(report)
    html2 = render_html_report(report)
    assert html1 == html2
    assert html1.startswith("<!DOCTYPE html>")
    assert "</html>" in html1
    assert "Engineering Intelligence Report" in html1


def test_empty_report_renders_cleanly() -> None:
    empty = {"status": "EMPTY", "metrics": {"runs": 0, "verified_runs": 0, "attempts": 0}}
    out = render_html_report(empty)
    assert "No Data Available" in out
    assert "Strategy Comparison" not in out
    assert "Model Comparison" not in out


def test_partial_data_hides_missing_strategies_and_models() -> None:
    out = render_html_report(_sample_report(), strategies=None, models=None)
    assert "Executive Summary" in out
    assert "Reliability Analysis" in out
    assert "Strategy Comparison" not in out
    assert "Model Comparison" not in out


def test_unknown_costs_display_na_never_zero() -> None:
    out = render_html_report(_sample_report(cost_per_verified=None))
    assert "N/A" in out
    assert "Cost data unavailable" in out


def test_synthetic_vs_non_synthetic_badges() -> None:
    report = _sample_report()
    syn = render_html_report(report, synthetic=True)
    real = render_html_report(report, synthetic=False)
    assert "Synthetic Data" in syn
    assert "Synthetic benchmark:" in syn
    assert "Synthetic Data" not in real
    assert "Synthetic benchmark:" not in real


def test_html_and_js_escaping_prevents_xss() -> None:
    xss_name = '<script>alert("xss")</script>'
    strategies = {
        xss_name: {
            "runs": 4,
            "verified_runs": 3,
            "verified_run_rate": 0.75,
            "attempts": 5,
            "first_pass_rate": {"first_pass_rate": 0.5},
            "false_done_rate": 0.2,
            "regression_rate": 0.0,
            "cost": {"api_usd_per_verified_readme": "0.10", "currency": "USD"},
        }
    }
    models = {
        xss_name: {
            "attempts": 5,
            "verified_rate": 0.6,
            "tokens": {"total_tokens": 1000},
            "api_usd_total": "0.30",
            "regression_rate": 0.0,
        }
    }
    out = render_html_report(_sample_report(), strategies=strategies, models=models)
    assert '<script>alert("xss")</script>' not in out
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in out


def test_no_external_resources_or_eval() -> None:
    out = render_html_report(_sample_report())
    assert "http://" not in out
    assert "https://" not in out
    assert "eval(" not in out


def test_write_html_report_creates_file(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "report.html"
    write_html_report(_sample_report(), target, synthetic=False)
    assert target.is_file()
    content = target.read_text(encoding="utf-8")
    assert "PatchTally" in content


def test_benchmark_demo_report_metrics_and_charts(tmp_path: Path) -> None:
    demo_path = generate_demo(output_path=tmp_path / "demo.html")
    content = demo_path.read_text(encoding="utf-8")

    # All 4 SVG chart titles present
    assert "Success Rates by Strategy" in content
    assert "API Cost per Verified Run" in content
    assert "Verdict Distribution" in content
    assert "Token Breakdown" in content
    assert content.count("<svg") >= 5  # logo + 4 charts

    # Exact benchmark figures from ledger_adapter
    assert "77 / 119 evaluable" in content
    assert "92.5%" in content
    assert "111 / 120 runs verified" in content
    assert "1 213 081" in content
    assert "Synthetic Data" in content

    # Verify committed demo-report.html matches deterministic output
    committed_demo = (BENCH_DIR / "demo-report.html").read_text(encoding="utf-8")
    assert content == committed_demo
