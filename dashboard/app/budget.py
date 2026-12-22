"""Budget, attempt, and runtime enforcement with Decimal precision."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Optional


@dataclass(frozen=True)
class BudgetCheckResult:
    allowed: bool
    reason: Optional[str]
    spent_known_usd: Optional[Decimal]
    has_unknown_cost: bool
    functional_attempts_used: int


def evaluate_budget(
    *,
    max_attempts: int,
    max_api_cost: Decimal,
    max_runtime_s: int,
    attempts: Iterable[dict],
    elapsed_runtime_s: int = 0,
    max_unknown_cost_attempts: int = 1,
) -> BudgetCheckResult:
    """Check if another attempt is allowed under attempt, Decimal cost, and runtime limits.

    Infrastructure failures (`error_kind == 'infrastructure'`) do NOT consume
    a functional development attempt. Unknown costs remain unknown and are
    never coerced to zero.
    """
    att_list = list(attempts)
    functional_used = sum(
        1 for a in att_list if a.get("error_kind") != "infrastructure"
    )
    has_unknown = any(
        a.get("cost_source") == "unknown" or a.get("api_cost") is None
        for a in att_list
    )
    if has_unknown and sum(
        a.get("cost_source") == "unknown" or a.get("api_cost") is None for a in att_list
    ) >= max_unknown_cost_attempts:
        return BudgetCheckResult(False, "unknown cost limit reached", None, True, functional_used)

    known_costs = [
        Decimal(str(a["api_cost"]))
        for a in att_list
        if a.get("api_cost") is not None
    ]
    spent_known = sum(known_costs, Decimal("0")) if not has_unknown else None

    if functional_used >= max_attempts:
        return BudgetCheckResult(
            allowed=False,
            reason="max_attempts reached",
            spent_known_usd=spent_known,
            has_unknown_cost=has_unknown,
            functional_attempts_used=functional_used,
        )

    known_sum = sum(known_costs, Decimal("0"))
    if known_sum >= max_api_cost and att_list:
        return BudgetCheckResult(
            allowed=False,
            reason="max_api_cost exceeded",
            spent_known_usd=spent_known,
            has_unknown_cost=has_unknown,
            functional_attempts_used=functional_used,
        )

    if elapsed_runtime_s >= max_runtime_s:
        return BudgetCheckResult(
            allowed=False,
            reason="max_runtime exceeded",
            spent_known_usd=spent_known,
            has_unknown_cost=has_unknown,
            functional_attempts_used=functional_used,
        )

    return BudgetCheckResult(
        allowed=True,
        reason=None,
        spent_known_usd=spent_known,
        has_unknown_cost=has_unknown,
        functional_attempts_used=functional_used,
    )
