"""Standalone interactive HTML report generator for PatchTally."""
from __future__ import annotations

import html
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Optional

TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "report.html"

VERDICT_DESCRIPTIONS: dict[str, str] = {
    "VERIFIED": "All contract checks passed with no contradiction.",
    "FALSE_DONE": "Agent claimed completion while mandatory checks or scope failed.",
    "REGRESSION": "Previously passing baseline check failed on candidate.",
    "PARTIAL": "Incomplete contract without an explicit false completion claim.",
    "UNVERIFIABLE": "Decisive verification proof was unavailable or invalid.",
}


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _fmt_pct(rate: Optional[float]) -> str:
    if rate is None:
        return "N/A"
    return f"{rate * 100:.1f}%"


def _chart_label(name: str) -> str:
    label = name.replace("_", " ")
    return _esc(label if len(label) <= 23 else label[:21] + "…")


def _fmt_cost_exact(value: Optional[str], currency: Optional[str] = "USD") -> str:
    if value is None:
        return "N/A"
    prefix = "$" if (currency or "USD") == "USD" else f"{_esc(currency)} "
    return f"{prefix}{_esc(value)}"


def _fmt_int(value: Optional[int]) -> str:
    if value is None:
        return "N/A"
    return f"{value:,}".replace(",", " ")


def _render_executive_summary(metrics: dict[str, Any]) -> str:
    runs = metrics.get("runs", 0)
    verified_runs = metrics.get("verified_runs", 0)
    attempts = metrics.get("attempts", 0)
    fpr = metrics.get("first_pass_rate") or {}
    fpr_rate = fpr.get("first_pass_rate")
    fpr_num = fpr.get("numerator", 0)
    fpr_den = fpr.get("denominator", 0)
    fpr_exc = fpr.get("excluded", max(0, runs - fpr_den))
    final_rate = metrics.get("verified_run_rate", verified_runs / runs if runs else None)
    median_att = metrics.get("attempts_to_verified_median")
    cost = metrics.get("cost") or {}
    cost_per_ver = cost.get("api_usd_per_verified_readme")
    currency = cost.get("currency")

    fpr_sub = f"{fpr_num} / {fpr_den} evaluable"
    if fpr_exc:
        fpr_sub += f" ({fpr_exc} excluded)"

    cards = [
        ("First Pass Success Rate", _fmt_pct(fpr_rate), fpr_sub),
        ("Final Success Rate", _fmt_pct(final_rate), f"{verified_runs} / {runs} runs verified"),
        (
            "Median Attempts to Verified",
            f"{median_att:.1f}" if median_att is not None else "N/A",
            "Among verified runs",
        ),
        (
            "API Cost per Verified Run",
            _fmt_cost_exact(cost_per_ver, currency),
            "Includes failed & abandoned runs" if cost_per_ver is not None else "Cost data unavailable",
        ),
        ("Total Runs", _fmt_int(runs), f"{_fmt_int(verified_runs)} verified"),
        ("Total Attempts", _fmt_int(attempts), f"{_fmt_int((metrics.get('tokens') or {}).get('total_tokens'))} total tokens"),
    ]
    cards_html = "\n".join(
        f'<div class="card"><div class="kpi-label">{_esc(label)}</div>'
        f'<div class="kpi-value">{_esc(val)}</div>'
        f'<div class="kpi-sub">{_esc(sub)}</div></div>'
        for label, val, sub in cards
    )
    return f'<section aria-labelledby="exec-heading"><h2 id="exec-heading">Executive Summary</h2><div class="kpi-grid">{cards_html}</div></section>'


def _render_strategy_table(strategies: Optional[dict[str, Any]]) -> str:
    if not strategies:
        return ""

    rows_html = []
    for name, data in strategies.items():
        runs = data.get("runs", 0)
        attempts = data.get("attempts", 0)
        fpr = (data.get("first_pass_rate") or {}).get("first_pass_rate")
        final_rate = data.get("verified_run_rate")
        if final_rate is None and runs:
            final_rate = data.get("verified_runs", 0) / runs
        false_done = data.get("false_done_rate")
        regression = data.get("regression_rate")
        cost_obj = data.get("cost") or {}
        cost_val = cost_obj.get("api_usd_per_verified_readme")
        currency = cost_obj.get("currency")

        cells = [
            (name, name),
            (str(runs), _fmt_int(runs)),
            ("" if fpr is None else str(fpr), _fmt_pct(fpr)),
            ("" if final_rate is None else str(final_rate), _fmt_pct(final_rate)),
            (str(attempts), _fmt_int(attempts)),
            ("" if false_done is None else str(false_done), _fmt_pct(false_done)),
            ("" if regression is None else str(regression), _fmt_pct(regression)),
            ("" if cost_val is None else str(Decimal(cost_val)), _fmt_cost_exact(cost_val, currency)),
        ]
        tds = "".join(
            f'<td class="{"num" if i > 0 else ""}" data-sort-val="{_esc(sv)}">{_esc(disp)}</td>'
            for i, (sv, disp) in enumerate(cells)
        )
        rows_html.append(f"<tr>{tds}</tr>")

    headers = [
        ("Strategy", "text", False),
        ("Runs", "number", True),
        ("First Pass Rate", "number", True),
        ("Final Success Rate", "number", True),
        ("Attempts", "number", True),
        ("False Done Rate", "number", True),
        ("Regression Rate", "number", True),
        ("API Cost / Verified", "number", True),
    ]
    ths = "".join(
        f'<th class="{"num" if is_num else ""}" tabindex="0" aria-sort="none" '
        f'data-sort-key="{_esc(label)}" data-sort-type="{stype}">'
        f'{_esc(label)}<span class="sort-ind" aria-hidden="true"></span></th>'
        for label, stype, is_num in headers
    )
    return (
        '<section aria-labelledby="strat-heading">'
        '<h2 id="strat-heading">Strategy Comparison</h2>'
        '<div class="table-wrap"><table data-sortable="true">'
        f"<thead><tr>{ths}</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody>"
        "</table></div></section>"
    )


def _svg_strategy_rates(strategies: dict[str, Any]) -> str:
    row_h = 46
    top_pad = 24
    height = top_pad + len(strategies) * row_h + 16
    left_w = 190
    bar_max = 260
    bars = [
        f'<text x="{left_w}" y="14" font-size="11" fill="currentColor" opacity="0.7">Final success / First pass</text>'
    ]
    for idx, (name, data) in enumerate(strategies.items()):
        y = top_pad + idx * row_h
        runs = data.get("runs", 0)
        final_rate = data.get("verified_run_rate")
        if final_rate is None and runs:
            final_rate = data.get("verified_runs", 0) / runs
        fpr = (data.get("first_pass_rate") or {}).get("first_pass_rate")
        fw = round((final_rate or 0.0) * bar_max, 1)
        pw = round((fpr or 0.0) * bar_max, 1)
        tip_f = f"{name}: Final {_fmt_pct(final_rate)}"
        tip_p = f"{name}: First Pass {_fmt_pct(fpr)}"

        bars.append(
            f'<text x="{left_w - 10}" y="{y + 18}" text-anchor="end" font-size="12" fill="currentColor">{_chart_label(name)}</text>'
            f'<rect x="{left_w}" y="{y + 4}" width="{fw}" height="12" rx="3" fill="#4f46e5" tabindex="0" data-tip="{_esc(tip_f)}"><title>{_esc(tip_f)}</title></rect>'
            f'<text x="{left_w + fw + 6}" y="{y + 14}" font-size="11" fill="currentColor">{_esc(_fmt_pct(final_rate))}</text>'
            f'<rect x="{left_w}" y="{y + 20}" width="{pw}" height="12" rx="3" fill="#16a34a" tabindex="0" data-tip="{_esc(tip_p)}"><title>{_esc(tip_p)}</title></rect>'
            f'<text x="{left_w + pw + 6}" y="{y + 30}" font-size="11" fill="currentColor" opacity="0.8">{_esc(_fmt_pct(fpr))}</text>'
        )
    return (
        '<div class="card chart-card"><h3>Success Rates by Strategy</h3>'
        f'<svg class="chart-svg" viewBox="0 0 520 {height}" role="img" aria-label="Success rates by strategy">'
        f"{''.join(bars)}</svg></div>"
    )


def _svg_strategy_costs(strategies: dict[str, Any]) -> str:
    row_h = 38
    top_pad = 16
    height = top_pad + len(strategies) * row_h + 12
    left_w = 190
    bar_max = 220

    numeric_costs = [
        float(Decimal(d["cost"]["api_usd_per_verified_readme"]))
        for d in strategies.values()
        if (d.get("cost") or {}).get("api_usd_per_verified_readme") is not None
    ]
    max_cost = max(numeric_costs) if numeric_costs else 1.0
    if max_cost <= 0:
        max_cost = 1.0

    bars = []
    for idx, (name, data) in enumerate(strategies.items()):
        y = top_pad + idx * row_h
        cost_obj = data.get("cost") or {}
        raw_cost = cost_obj.get("api_usd_per_verified_readme")
        currency = cost_obj.get("currency")
        if raw_cost is None:
            tip = f"{name}: Cost unavailable (unknown cost)"
            bars.append(
                f'<text x="{left_w - 10}" y="{y + 18}" text-anchor="end" font-size="12" fill="currentColor">{_chart_label(name)}</text>'
                f'<rect x="{left_w}" y="{y + 6}" width="4" height="16" rx="2" fill="#94a3b8" tabindex="0" data-tip="{_esc(tip)}"><title>{_esc(tip)}</title></rect>'
                f'<text x="{left_w + 10}" y="{y + 18}" font-size="11" fill="var(--warning)">N/A (unknown cost)</text>'
            )
        else:
            val = float(Decimal(raw_cost))
            w = max(4.0, round((val / max_cost) * bar_max, 1))
            label = _fmt_cost_exact(raw_cost, currency)
            tip = f"{name}: {label} per verified run"
            bars.append(
                f'<text x="{left_w - 10}" y="{y + 18}" text-anchor="end" font-size="12" fill="currentColor">{_chart_label(name)}</text>'
                f'<rect x="{left_w}" y="{y + 6}" width="{w}" height="16" rx="3" fill="#0284c7" tabindex="0" data-tip="{_esc(tip)}"><title>{_esc(tip)}</title></rect>'
                f'<text x="{left_w + w + 6}" y="{y + 18}" font-size="11" fill="currentColor">{_esc(label)}</text>'
            )
    return (
        '<div class="card chart-card"><h3>API Cost per Verified Run</h3>'
        f'<svg class="chart-svg" viewBox="0 0 520 {height}" role="img" aria-label="API cost per verified run">'
        f"{''.join(bars)}</svg></div>"
    )


def _svg_verdict_distribution(metrics: dict[str, Any]) -> str:
    counts = metrics.get("status_counts") or {}
    total = sum(counts.values())
    if total == 0:
        return ""
    palette = [
        ("VERIFIED", "#16a34a"),
        ("PARTIAL", "#d97706"),
        ("FALSE_DONE", "#dc2626"),
        ("REGRESSION", "#991b1b"),
        ("UNVERIFIABLE", "#64748b"),
    ]
    bar_w = 480
    x = 20.0
    segs = []
    legend = []
    for idx, (status, color) in enumerate(palette):
        cnt = counts.get(status, 0)
        w = (cnt / total) * bar_w if cnt else 0.0
        tip = f"{status}: {cnt} ({cnt / total * 100:.1f}%)"
        if w > 0:
            segs.append(
                f'<rect x="{x:.1f}" y="18" width="{w:.1f}" height="24" fill="{color}" tabindex="0" data-tip="{_esc(tip)}"><title>{_esc(tip)}</title></rect>'
            )
            x += w
        lx = 20 + (idx % 3) * 165
        ly = 62 + (idx // 3) * 20
        legend.append(
            f'<rect x="{lx}" y="{ly - 9}" width="10" height="10" rx="2" fill="{color}"/>'
            f'<text x="{lx + 15}" y="{ly}" font-size="11" fill="currentColor">{_esc(status)}: {cnt}</text>'
        )
    return (
        '<div class="card chart-card"><h3>Verdict Distribution</h3>'
        '<svg class="chart-svg" viewBox="0 0 520 102" role="img" aria-label="Verdict distribution">'
        f"{''.join(segs)}{''.join(legend)}</svg></div>"
    )


def _svg_token_breakdown(metrics: dict[str, Any]) -> str:
    tok = metrics.get("tokens") or {}
    total = tok.get("total_tokens", 0)
    if total == 0:
        return ""
    parts = [
        ("Input", tok.get("input_tokens", 0), "#4f46e5"),
        ("Cached Input", tok.get("cached_input_tokens", 0), "#0ea5e9"),
        ("Output", tok.get("output_tokens", 0), "#10b981"),
    ]
    bar_w = 480
    x = 20.0
    segs = []
    legend = []
    for idx, (label, cnt, color) in enumerate(parts):
        w = (cnt / total) * bar_w if cnt else 0.0
        tip = f"{label}: {_fmt_int(cnt)} ({cnt / total * 100:.1f}%)"
        if w > 0:
            segs.append(
                f'<rect x="{x:.1f}" y="18" width="{w:.1f}" height="24" fill="{color}" tabindex="0" data-tip="{_esc(tip)}"><title>{_esc(tip)}</title></rect>'
            )
            x += w
        lx = 20 + idx * 165
        legend.append(
            f'<rect x="{lx}" y="58" width="10" height="10" rx="2" fill="{color}"/>'
            f'<text x="{lx + 15}" y="67" font-size="11" fill="currentColor">{_esc(label)}: {_esc(_fmt_int(cnt))}</text>'
        )
    return (
        '<div class="card chart-card"><h3>Token Breakdown</h3>'
        '<svg class="chart-svg" viewBox="0 0 520 90" role="img" aria-label="Token breakdown">'
        f"{''.join(segs)}{''.join(legend)}</svg></div>"
    )


def _render_charts(metrics: dict[str, Any], strategies: Optional[dict[str, Any]]) -> str:
    charts = []
    if strategies:
        charts.append(_svg_strategy_rates(strategies))
        charts.append(_svg_strategy_costs(strategies))
    verdict_svg = _svg_verdict_distribution(metrics)
    if verdict_svg:
        charts.append(verdict_svg)
    token_svg = _svg_token_breakdown(metrics)
    if token_svg:
        charts.append(token_svg)
    if not charts:
        return ""
    return (
        '<section aria-labelledby="charts-heading">'
        '<h2 id="charts-heading">Visual Analysis</h2>'
        f'<div class="charts-grid">{"".join(charts)}</div>'
        "</section>"
    )


def _render_model_table(models: Optional[dict[str, Any]], currency: Optional[str]) -> str:
    if not models:
        return ""
    rows = []
    for name, data in models.items():
        tok_total = (data.get("tokens") or {}).get("total_tokens")
        actual_cost = data.get("actual_api_cost")
        est_cost = data.get("estimated_api_cost")
        total_cost = data.get("api_usd_total")
        if actual_cost is not None or est_cost is not None:
            cost_disp = f"Actual {_fmt_cost_exact(actual_cost, currency)} / Est. {_fmt_cost_exact(est_cost, currency)}"
        else:
            cost_disp = _fmt_cost_exact(total_cost, currency)

        rows.append(
            "<tr>"
            f"<td>{_esc(name)}</td>"
            f'<td class="num">{_esc(_fmt_int(data.get("attempts", 0)))}</td>'
            f'<td class="num">{_esc(_fmt_pct(data.get("verified_rate")))}</td>'
            f'<td class="num">{_esc(_fmt_int(tok_total))}</td>'
            f'<td class="num">{_esc(cost_disp)}</td>'
            f'<td class="num">{_esc(_fmt_pct(data.get("regression_rate")))}</td>'
            "</tr>"
        )
    return (
        '<section aria-labelledby="model-heading">'
        '<h2 id="model-heading">Model Comparison</h2>'
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Model</th><th class=\"num\">Attempts</th><th class=\"num\">Attempt Success Rate</th>"
        "<th class=\"num\">Tokens Consumed</th><th class=\"num\">API Cost</th><th class=\"num\">Regression Rate</th>"
        "</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody>"
        "</table></div></section>"
    )


def _render_reliability(metrics: dict[str, Any]) -> str:
    attempts = metrics.get("attempts", 0)
    if not attempts:
        return ""
    counts = metrics.get("status_counts") or {}
    cards = []
    for verdict in ("VERIFIED", "FALSE_DONE", "REGRESSION", "PARTIAL", "UNVERIFIABLE"):
        cnt = counts.get(verdict, 0)
        pct = _fmt_pct(cnt / attempts if attempts else None)
        pill_cls = f"pill-{verdict.lower()}"
        cards.append(
            '<div class="card">'
            f'<span class="verdict-pill {pill_cls}">{_esc(verdict)}</span>'
            f'<div class="kpi-value">{_esc(_fmt_int(cnt))}</div>'
            f'<div class="kpi-sub">{_esc(pct)} of attempts — {_esc(VERDICT_DESCRIPTIONS[verdict])}</div>'
            "</div>"
        )
    return (
        '<section aria-labelledby="rel-heading">'
        '<h2 id="rel-heading">Reliability Analysis</h2>'
        f'<div class="verdict-grid">{"".join(cards)}</div>'
        "</section>"
    )


def _render_cost_transparency_and_findings(
    metrics: dict[str, Any],
    strategies: Optional[dict[str, Any]],
) -> str:
    cost = metrics.get("cost") or {}
    prov = cost.get("provenance_counts") or {}
    actual_ev = prov.get("actual", 0)
    est_ev = prov.get("estimated", 0)
    unk_ev = prov.get("unknown", 0)
    total_ev = actual_ev + est_ev + unk_ev
    coverage = _fmt_pct((actual_ev + est_ev) / total_ev) if total_ev else "N/A"
    currency = cost.get("currency") or "N/A"

    cost_rows = [
        ("Actual API Costs", _fmt_cost_exact(cost.get("actual_api_cost"), cost.get("currency"))),
        ("Estimated API Costs", _fmt_cost_exact(cost.get("estimated_api_cost"), cost.get("currency"))),
        ("Unknown Cost Events", _fmt_int(unk_ev)),
        ("Cost Coverage", f"{coverage} ({actual_ev + est_ev} / {total_ev} events)" if total_ev else "N/A"),
        ("Currency", currency),
    ]
    cost_html = "".join(
        f'<div class="cost-row"><span>{_esc(k)}</span><strong>{_esc(v)}</strong></div>'
        for k, v in cost_rows
    )

    findings = _compute_key_findings(metrics, strategies)
    findings_html = "".join(f"<li>{_esc(item)}</li>" for item in findings)

    return (
        '<section class="two-col" aria-label="Cost Transparency and Key Findings">'
        '<div class="card"><h2>Cost Transparency</h2>'
        f'<div class="cost-rows">{cost_html}</div></div>'
        '<div class="card"><h2>Key Findings</h2>'
        f'<ul class="findings">{findings_html}</ul></div>'
        "</section>"
    )


def _compute_key_findings(
    metrics: dict[str, Any],
    strategies: Optional[dict[str, Any]],
) -> list[str]:
    runs = metrics.get("runs", 0)
    if runs == 0:
        return ["No verification runs recorded in this report."]

    findings: list[str] = []
    if strategies:
        eligible = {
            name: d for name, d in strategies.items() if name != "unknown" and d.get("runs", 0) >= 3
        }
        if len(eligible) < 2:
            findings.append("A comparison requires at least two strategies with three or more runs each.")
        else:
            best_final = max(
                eligible.items(),
                key=lambda kv: (
                    kv[1].get("verified_run_rate")
                    if kv[1].get("verified_run_rate") is not None
                    else -1.0
                ),
            )
            final_rate = best_final[1].get("verified_run_rate")
            if final_rate is not None:
                findings.append(
                    f"Highest final success rate: {best_final[0]} ({_fmt_pct(final_rate)} across {best_final[1]['runs']} runs)."
                )

            rates = {
                name: first["first_pass_rate"]
                for name, data in eligible.items()
                if (first := data.get("first_pass_rate"))
                and first.get("denominator", 0) >= 3 and first.get("first_pass_rate") is not None
            }
            if len(rates) >= 2:
                best = max(rates.values())
                names = ", ".join(name for name, rate in rates.items() if rate == best)
                findings.append(f"Highest first-pass success rate: {names} ({_fmt_pct(best)}).")

            measurable_cost = [
                (name, d)
                for name, d in eligible.items()
                if (d.get("cost") or {}).get("api_usd_per_verified_readme") is not None
                and d.get("verified_runs", 0) > 0
                and (d.get("cost") or {}).get("currency") == "USD"
            ]
            if len(measurable_cost) >= 2:
                cheapest_name, cheapest_data = min(
                    measurable_cost,
                    key=lambda kv: Decimal(kv[1]["cost"]["api_usd_per_verified_readme"]),
                )
                c_obj = cheapest_data["cost"]
                findings.append(
                    f"Lowest measurable API cost per verified run: {cheapest_name} "
                    f"({_fmt_cost_exact(c_obj['api_usd_per_verified_readme'], c_obj.get('currency'))})."
                )
            else:
                findings.append("Too few strategies have comparable API costs.")

    counts = metrics.get("status_counts") or {}
    if counts.get("FALSE_DONE", 0) or counts.get("REGRESSION", 0):
        findings.append(
            f"Reliability risks observed: {counts.get('FALSE_DONE', 0)} FALSE_DONE and "
            f"{counts.get('REGRESSION', 0)} REGRESSION attempts."
        )
    unk = ((metrics.get("cost") or {}).get("provenance_counts") or {}).get("unknown", 0)
    if unk:
        findings.append(
            f"{unk} events lack cost data. The overall cost is unavailable."
        )
    return findings


def render_html_report(
    report: dict[str, Any],
    *,
    strategies: Optional[dict[str, Any]] = None,
    models: Optional[dict[str, Any]] = None,
    synthetic: bool = False,
) -> str:
    """Render a standalone, interactive HTML report from PatchTally JSON outputs."""
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    metrics = report.get("metrics") or {}
    currency = (metrics.get("cost") or {}).get("currency")

    if metrics.get("runs", 0) == 0 and not strategies and not models:
        main_html = (
            '<section class="card"><h2>No Data Available</h2>'
            "<p>This report contains zero verification runs. Import events or run verification to populate metrics.</p>"
            "</section>"
        )
    else:
        sections = [
            _render_executive_summary(metrics),
            _render_strategy_table(strategies),
            _render_charts(metrics, strategies),
            _render_model_table(models, currency),
            _render_reliability(metrics),
            _render_cost_transparency_and_findings(metrics, strategies),
        ]
        main_html = "\n".join(s for s in sections if s)

    if report.get("status") == "PARTIAL":
        main_html = ('<p class="badge">Partial report · Invalid records or missing verdicts</p>' + main_html)
    synthetic_badge = '<span class="badge">Synthetic Data</span>' if synthetic else ""
    synthetic_footer = (
        "<p><strong>Synthetic benchmark:</strong> Results use simulated models and synthetic tasks; "
        "do not attribute these metrics to real-world providers.</p>"
        if synthetic
        else ""
    )

    return (
        template.replace("{{SYNTHETIC_BADGE}}", synthetic_badge)
        .replace("{{SYNTHETIC_FOOTER}}", synthetic_footer)
        .replace("{{MAIN_CONTENT}}", main_html)
    )


def write_html_report(
    report: dict[str, Any],
    output: Path,
    *,
    strategies: Optional[dict[str, Any]] = None,
    models: Optional[dict[str, Any]] = None,
    synthetic: bool = False,
) -> None:
    """Atomically write the rendered HTML report to `output`."""
    content = render_html_report(
        report,
        strategies=strategies,
        models=models,
        synthetic=synthetic,
    )
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=output_path.parent, delete=False, encoding="utf-8") as handle:
        handle.write(content)
    Path(handle.name).replace(output_path)
