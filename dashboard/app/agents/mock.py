"""Deterministic mock agent adapter for offline tests and benchmarks."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Callable, Optional

from .base import AgentAdapter, AgentCapabilities, AgentContext, AgentResult, PreparedTask


class MockAgentAdapter(AgentAdapter):
    name = "mock"

    def __init__(
        self,
        *,
        model: str = "economy-model",
        scripted_results: Optional[list[AgentResult]] = None,
        handler: Optional[Callable[[PreparedTask], AgentResult]] = None,
    ) -> None:
        self.model = model
        self._scripted = list(scripted_results or [])
        self._handler = handler
        self.cancelled: list[str] = []

    def is_available(self) -> bool:
        return True

    def capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            name=self.name,
            supports_headless_cli=True,
            supports_usage_json=True,
            supports_reasoning_tokens=True,
            supports_cancellation=True,
            notes="Offline deterministic mock adapter; makes zero external API calls.",
        )

    def execute(self, prepared: PreparedTask) -> AgentResult:
        if self._handler is not None:
            return self._handler(prepared)
        if self._scripted:
            return self._scripted.pop(0)
        return AgentResult(
            agent=self.name,
            model=self.model,
            exit_code=0,
            duration_s=2,
            input_tokens=500,
            cached_input_tokens=100,
            output_tokens=120,
            api_cost=Decimal("0.0010"),
            cost_source="estimated",
            diff_text=f"mock-diff:{prepared.task_id}",
            simulated_verdict="VERIFIED",
        )

    def cancel(self, task_id: str) -> bool:
        self.cancelled.append(task_id)
        return True

    def collect_usage(self, raw_output: str) -> dict[str, Any]:
        return {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "cost_source": "unknown"}
