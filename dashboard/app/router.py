"""Deterministic routing, escalation, and historical performance ranking."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional


DEFAULT_CATEGORY_AGENTS: dict[str, tuple[str, ...]] = {
    "documentation": ("gemini", "mock"),
    "tests": ("gemini", "opencode", "mock"),
    "standard": ("gemini", "mock"),
    "simple_fix": ("gemini", "opencode", "mock"),
    "architecture": ("codex", "mock"),
    "critical_review": ("codex", "gemini", "mock"),
}

STRATEGIES = (
    "economy_only",
    "premium_only",
    "economy_then_premium",
    "economy_with_premium_review",
    "manual",
    "historical",
)


@dataclass(frozen=True)
class RoutingDecision:
    strategy: str
    agent: str
    tier: str  # "economy" | "premium"
    reviewer: Optional[str] = None
    reason: str = ""


def select_agent_for_attempt(
    *,
    strategy: str,
    task_category: str = "standard",
    attempt_number: int = 1,
    available_agents: set[str],
    manual_agent: Optional[str] = None,
    historical_stats: Optional[dict[str, dict[str, Any]]] = None,
    min_observations: int = 5,
    economy_agent: str = "gemini",
    premium_agent: str = "codex",
    max_economy_attempts: int = 2,
    max_total_attempts: int = 3,
    allow_premium_escalation: bool = True,
) -> RoutingDecision:
    """Select the next agent deterministically under escalation and availability rules."""
    if attempt_number > max_total_attempts:
        raise ValueError("max_total_attempts exceeded")

    if strategy == "manual":
        if not manual_agent or manual_agent not in available_agents:
            raise ValueError(f"manual agent '{manual_agent}' unavailable")
        return RoutingDecision(strategy=strategy, agent=manual_agent, tier="economy", reason="manual assignment")

    if strategy == "economy_only":
        chosen = _pick_first(DEFAULT_CATEGORY_AGENTS.get(task_category, (economy_agent,)), available_agents)
        return RoutingDecision(strategy=strategy, agent=chosen, tier="economy", reason="economy_only policy")

    if strategy == "premium_only":
        if premium_agent not in available_agents:
            raise ValueError(f"premium agent '{premium_agent}' unavailable")
        return RoutingDecision(strategy=strategy, agent=premium_agent, tier="premium", reason="premium_only policy")

    if strategy == "economy_then_premium":
        if attempt_number <= max_economy_attempts:
            chosen = _pick_first((economy_agent, "opencode", "mock"), available_agents)
            return RoutingDecision(strategy=strategy, agent=chosen, tier="economy", reason="economy attempt")
        if not allow_premium_escalation:
            raise ValueError("premium escalation not authorized")
        if premium_agent not in available_agents:
            raise ValueError(f"escalation agent '{premium_agent}' unavailable")
        return RoutingDecision(strategy=strategy, agent=premium_agent, tier="premium", reason="escalated to premium")

    if strategy == "economy_with_premium_review":
        chosen = _pick_first((economy_agent, "opencode", "mock"), available_agents)
        reviewer = next((a for a in (premium_agent, "codex", "mock") if a in available_agents and a != chosen), None)
        return RoutingDecision(
            strategy=strategy,
            agent=chosen,
            tier="economy",
            reviewer=reviewer,
            reason="economy implementation with independent reviewer",
        )

    if strategy == "historical":
        if historical_stats:
            candidates = [
                (name, stats)
                for name, stats in historical_stats.items()
                if name in available_agents and stats.get("runs", 0) >= min_observations
            ]
            if candidates:
                # Never rank unknown cost as free: penalize None cost below measurable costs
                best_name, _ = max(
                    candidates,
                    key=lambda kv: (
                        kv[1].get("verified_run_rate") or 0.0,
                        -(float(Decimal(kv[1]["api_usd_per_verified"])) if kv[1].get("api_usd_per_verified") is not None else 1e9),
                    ),
                )
                return RoutingDecision(strategy=strategy, agent=best_name, tier="economy", reason="historical ranking")
        # Deterministic fallback when sample size is insufficient
        fallback = _pick_first(DEFAULT_CATEGORY_AGENTS.get(task_category, (economy_agent,)), available_agents)
        return RoutingDecision(strategy=strategy, agent=fallback, tier="economy", reason="insufficient history fallback")

    raise ValueError(f"unknown routing strategy: {strategy}")


def _pick_first(preferred: tuple[str, ...], available: set[str]) -> str:
    for candidate in preferred:
        if candidate in available:
            return candidate
    if available:
        return sorted(available)[0]
    raise ValueError("no available agent")
