"""Deterministic synthetic benchmark generator for PatchTally.

Generates 30 development tasks across 4 categories and 4 strategies (120 runs)
using fictitious model names (`economy-model`, `premium-model`) and a fixed seed.
All generated events strictly conform to `patchtally.ledger.LedgerEvent`.
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from patchtally.ledger import LedgerEvent, TokenUsage

SEED = 42
BASE_TIME = datetime(2026, 1, 15, 9, 0, 0, tzinfo=timezone.utc)

CATEGORIES: list[tuple[str, str, int]] = [
    ("bug", "bug_fix", 10),
    ("feat", "feature", 10),
    ("refac", "refactor", 5),
    ("test", "test_fix", 5),
]

STRATEGIES: tuple[str, ...] = (
    "economy_only",
    "premium_only",
    "economy_then_premium",
    "economy_with_premium_review",
)

MODEL_RATES_PER_1K: dict[str, tuple[Decimal, Decimal, Decimal]] = {
    # (input_non_cached, cached_input, output) in USD per 1k tokens
    "economy-model": (Decimal("0.0005"), Decimal("0.0001"), Decimal("0.0015")),
    "premium-model": (Decimal("0.0030"), Decimal("0.0006"), Decimal("0.0150")),
}


def _compute_cost(
    model: str,
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
) -> Decimal:
    in_rate, cache_rate, out_rate = MODEL_RATES_PER_1K[model]
    cost = (
        Decimal(input_tokens) * in_rate
        + Decimal(cached_input_tokens) * cache_rate
        + Decimal(output_tokens) * out_rate
    ) / Decimal("1000")
    return cost.quantize(Decimal("0.000001"))


def _build_tasks() -> list[dict[str, str]]:
    tasks: list[dict[str, str]] = []
    for prefix, category, count in CATEGORIES:
        for idx in range(1, count + 1):
            tasks.append({"task_id": f"{prefix}-{idx:02d}", "category": category})
    return tasks


def _plan_attempts(
    task_index: int,
    strategy: str,
    rng: random.Random,
) -> list[dict[str, Any]]:
    """Return deterministic attempt specs for (task_index, strategy)."""
    hard = (task_index % 3 == 0) or (task_index % 5 == 0)
    roll = rng.random()

    if strategy == "economy_only":
        if not hard and roll < 0.72:
            return [{"model": "economy-model", "status": "VERIFIED", "review": False}]
        if task_index == 29:
            return [{"model": "economy-model", "status": "UNVERIFIABLE", "review": False}]
        if hard and roll < 0.45:
            return [
                {"model": "economy-model", "status": "FALSE_DONE", "review": False},
                {"model": "economy-model", "status": "REGRESSION", "review": False},
                {"model": "economy-model", "status": "PARTIAL", "review": False},
            ]
        return [
            {"model": "economy-model", "status": "FALSE_DONE" if hard else "PARTIAL", "review": False},
            {"model": "economy-model", "status": "VERIFIED", "review": False},
        ]

    if strategy == "premium_only":
        if task_index == 30:
            return [{"model": "premium-model", "status": "UNVERIFIABLE", "review": False}]
        if not hard or roll < 0.82:
            return [{"model": "premium-model", "status": "VERIFIED", "review": False}]
        if roll < 0.94:
            return [
                {"model": "premium-model", "status": "PARTIAL", "review": False},
                {"model": "premium-model", "status": "VERIFIED", "review": False},
            ]
        return [
            {"model": "premium-model", "status": "REGRESSION", "review": False},
            {"model": "premium-model", "status": "PARTIAL", "review": False},
        ]

    if strategy == "economy_then_premium":
        if not hard and roll < 0.68:
            return [{"model": "economy-model", "status": "VERIFIED", "review": False}]
        if task_index == 28:
            return [
                {"model": "economy-model", "status": "FALSE_DONE", "review": False},
                {"model": "premium-model", "status": "PARTIAL", "review": False},
            ]
        return [
            {"model": "economy-model", "status": "FALSE_DONE" if hard else "PARTIAL", "review": False},
            {"model": "premium-model", "status": "VERIFIED", "review": False},
        ]

    # economy_with_premium_review
    if not hard or roll < 0.78:
        return [{"model": "economy-model", "status": "VERIFIED", "review": True}]
    if roll < 0.92:
        return [
            {"model": "economy-model", "status": "PARTIAL", "review": True},
            {"model": "economy-model", "status": "VERIFIED", "review": True},
        ]
    return [
        {"model": "economy-model", "status": "REGRESSION", "review": True},
        {"model": "economy-model", "status": "FALSE_DONE", "review": True},
    ]


def generate_benchmark() -> tuple[list[LedgerEvent], dict[str, Any]]:
    """Generate deterministic events and independently computed expected metrics."""
    rng = random.Random(SEED)
    tasks = _build_tasks()
    events: list[LedgerEvent] = []
    runs_meta: list[dict[str, Any]] = []
    clock_offset_s = 0

    for t_idx, task in enumerate(tasks, start=1):
        task_id = task["task_id"]
        for strategy in STRATEGIES:
            run_id = f"{task_id}__{strategy}"
            attempt_specs = _plan_attempts(t_idx, strategy, rng)
            attempt_records: list[dict[str, Any]] = []

            for a_idx, spec in enumerate(attempt_specs, start=1):
                attempt_id = f"{run_id}__a{a_idx}"
                model = spec["model"]
                status = spec["status"]
                has_review = spec["review"]

                # Determine cost provenance for this attempt
                # Keep one run in economy_with_premium_review with unknown cost
                # to exercise null-cost preservation.
                if strategy == "economy_with_premium_review" and t_idx == 27 and a_idx == 1:
                    provenance = "unknown"
                elif (t_idx + a_idx) % 4 == 0:
                    provenance = "estimated"
                else:
                    provenance = "actual"

                attempt_events: list[LedgerEvent] = []

                # 1) Primary implementation or fix event
                role = "implementation" if a_idx == 1 else "fix"
                in_tok = rng.randint(1800, 6500)
                cached_tok = rng.randint(200, 1500)
                out_tok = rng.randint(350, 1400)
                cost = None if provenance == "unknown" else _compute_cost(model, in_tok, cached_tok, out_tok)
                clock_offset_s += 30
                attempt_events.append(
                    LedgerEvent(
                        event_id=f"{attempt_id}__e1_{role}",
                        task_id=task_id,
                        run_id=run_id,
                        attempt_id=attempt_id,
                        timestamp=BASE_TIME + timedelta(seconds=clock_offset_s),
                        role=role,
                        agent="patch-agent",
                        model=model,
                        usage=TokenUsage(
                            input_tokens=in_tok,
                            cached_input_tokens=cached_tok,
                            output_tokens=out_tok,
                        ),
                        api_cost=cost,
                        currency="USD",
                        cost_source=provenance,
                        status=None,
                    )
                )

                # 2) Optional premium review event
                if has_review:
                    rev_in = rng.randint(1200, 3000)
                    rev_cached = rng.randint(100, 800)
                    rev_out = rng.randint(200, 600)
                    rev_cost = (
                        None
                        if provenance == "unknown"
                        else _compute_cost("premium-model", rev_in, rev_cached, rev_out)
                    )
                    clock_offset_s += 20
                    attempt_events.append(
                        LedgerEvent(
                            event_id=f"{attempt_id}__e2_review",
                            task_id=task_id,
                            run_id=run_id,
                            attempt_id=attempt_id,
                            timestamp=BASE_TIME + timedelta(seconds=clock_offset_s),
                            role="review",
                            agent="review-agent",
                            model="premium-model",
                            usage=TokenUsage(
                                input_tokens=rev_in,
                                cached_input_tokens=rev_cached,
                                output_tokens=rev_out,
                            ),
                            api_cost=rev_cost,
                            currency="USD",
                            cost_source=provenance,
                            status=None,
                        )
                    )

                # 3) Verification event carrying final attempt status
                ver_in = rng.randint(300, 800)
                ver_cached = 0
                ver_out = rng.randint(80, 200)
                ver_cost = (
                    None
                    if provenance == "unknown"
                    else _compute_cost("economy-model", ver_in, ver_cached, ver_out)
                )
                clock_offset_s += 10
                attempt_events.append(
                    LedgerEvent(
                        event_id=f"{attempt_id}__e3_verify",
                        task_id=task_id,
                        run_id=run_id,
                        attempt_id=attempt_id,
                        timestamp=BASE_TIME + timedelta(seconds=clock_offset_s),
                        role="verification",
                        agent="verifier",
                        model="economy-model",
                        usage=TokenUsage(
                            input_tokens=ver_in,
                            cached_input_tokens=ver_cached,
                            output_tokens=ver_out,
                        ),
                        api_cost=ver_cost,
                        currency="USD",
                        cost_source=provenance,
                        status=status,
                    )
                )

                events.extend(attempt_events)
                attempt_records.append(
                    {
                        "attempt_id": attempt_id,
                        "primary_model": model,
                        "status": status,
                        "events": attempt_events,
                    }
                )

            runs_meta.append(
                {
                    "run_id": run_id,
                    "task_id": task_id,
                    "category": task["category"],
                    "strategy": strategy,
                    "attempts": attempt_records,
                }
            )

    expected = _compute_expected_results(tasks, runs_meta, events)
    return events, expected


def _summarize_group(group_runs: list[dict[str, Any]]) -> dict[str, Any]:
    total_runs = len(group_runs)
    verified_runs = [
        r for r in group_runs if any(a["status"] == "VERIFIED" for a in r["attempts"])
    ]
    all_attempts = [a for r in group_runs for a in r["attempts"]]
    total_attempts = len(all_attempts)

    first_pass_num = sum(
        1 for r in group_runs if r["attempts"] and r["attempts"][0]["status"] == "VERIFIED"
    )
    eligible = sum(1 for r in group_runs if r["attempts"]
                   and r["attempts"][0]["status"] != "UNVERIFIABLE")
    first_pass_rate = first_pass_num / eligible if eligible else None

    ranks = sorted(
        next(i for i, a in enumerate(r["attempts"], start=1) if a["status"] == "VERIFIED")
        for r in verified_runs
    )
    if not ranks:
        median_rank: float | None = None
    elif len(ranks) % 2 == 1:
        median_rank = float(ranks[len(ranks) // 2])
    else:
        mid = len(ranks) // 2
        median_rank = (ranks[mid - 1] + ranks[mid]) / 2

    statuses = ("VERIFIED", "PARTIAL", "FALSE_DONE", "REGRESSION", "UNVERIFIABLE")
    status_counts = {
        s: sum(1 for a in all_attempts if a["status"] == s) for s in statuses
    }

    all_events = [e for a in all_attempts for e in a["events"]]
    in_tok = sum(e.usage.input_tokens for e in all_events)
    cached_tok = sum(e.usage.cached_input_tokens for e in all_events)
    out_tok = sum(e.usage.output_tokens for e in all_events)

    has_unknown_all = any(e.cost_source == "unknown" or e.api_cost is None for e in all_events)
    if has_unknown_all or not all_events:
        total_cost_all: Decimal | None = None
        cost_per_verified_readme: Decimal | None = None
    else:
        total_cost_all = sum((e.api_cost for e in all_events if e.api_cost is not None), Decimal("0"))
        cost_per_verified_readme = (
            (total_cost_all / Decimal(len(verified_runs))).quantize(Decimal("0.000001"))
            if verified_runs
            else None
        )

    verified_events = [e for r in verified_runs for a in r["attempts"] for e in a["events"]]
    has_unknown_ver = any(e.cost_source == "unknown" or e.api_cost is None for e in verified_events)
    if has_unknown_ver or not verified_runs:
        cost_per_verified_only: Decimal | None = None
    else:
        ver_sum = sum((e.api_cost for e in verified_events if e.api_cost is not None), Decimal("0"))
        cost_per_verified_only = ver_sum / Decimal(len(verified_runs))

    return {
        "runs": total_runs,
        "verified_runs": len(verified_runs),
        "attempts": total_attempts,
        "events": len(all_events),
        "first_pass_success_rate": {
            "numerator": first_pass_num,
            "denominator": eligible,
            "excluded": total_runs - eligible,
            "rate": first_pass_rate,
        },
        "attempts_to_verified_median": median_rank,
        "false_done_rate": status_counts["FALSE_DONE"] / total_attempts if total_attempts else None,
        "regression_rate": status_counts["REGRESSION"] / total_attempts if total_attempts else None,
        "verified_rate": status_counts["VERIFIED"] / total_attempts if total_attempts else None,
        "status_counts": status_counts,
        "tokens": {
            "input_tokens": in_tok,
            "cached_input_tokens": cached_tok,
            "output_tokens": out_tok,
            "total_tokens": in_tok + cached_tok + out_tok,
        },
        "api_cost_all_runs_usd": str(total_cost_all) if total_cost_all is not None else None,
        "api_cost_per_verified_readme_usd": (
            str(cost_per_verified_readme) if cost_per_verified_readme is not None else None
        ),
        "api_cost_per_verified_runs_only_usd": (
            str(cost_per_verified_only) if cost_per_verified_only is not None else None
        ),
        "cost_provenance_counts": {
            "actual": sum(1 for e in all_events if e.cost_source == "actual"),
            "estimated": sum(1 for e in all_events if e.cost_source == "estimated"),
            "unknown": sum(1 for e in all_events if e.cost_source == "unknown"),
        },
    }


def _compute_expected_results(
    tasks: list[dict[str, str]],
    runs_meta: list[dict[str, Any]],
    events: list[LedgerEvent],
) -> dict[str, Any]:
    by_strategy = {
        strategy: _summarize_group([r for r in runs_meta if r["strategy"] == strategy])
        for strategy in STRATEGIES
    }
    return {
        "synthetic": True,
        "seed": SEED,
        "tasks_count": len(tasks),
        "runs_count": len(runs_meta),
        "events_count": len(events),
        "tasks": tasks,
        "overall": _summarize_group(runs_meta),
        "by_strategy": by_strategy,
    }


def write_benchmark(output_dir: Path) -> tuple[Path, Path]:
    events, expected = generate_benchmark()
    output_dir.mkdir(parents=True, exist_ok=True)

    events_path = output_dir / "events.jsonl"
    with events_path.open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event.model_dump(mode="json"), ensure_ascii=False) + "\n")

    expected_path = output_dir / "expected_results.json"
    expected_path.write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
    return events_path, expected_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate PatchTally synthetic benchmark.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Directory to write events.jsonl and expected_results.json.",
    )
    args = parser.parse_args()
    events_path, expected_path = write_benchmark(args.output_dir)
    print(f"Wrote {events_path} and {expected_path}")


if __name__ == "__main__":
    main()
