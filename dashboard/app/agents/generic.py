"""Generic extensible adapter (supports custom CLI, NVIDIA, Grok, etc.)."""
from __future__ import annotations

import json
from typing import Any, Sequence

from .base import CLIAdapter, AgentCapabilities, AgentResult, PreparedTask


class GenericAgentAdapter(CLIAdapter):
    name = "generic"

    def __init__(
        self,
        *,
        name: str = "generic",
        command: Sequence[str] = (),
        model: str = "generic-model",
    ) -> None:
        super().__init__()
        self.name = name
        self.command = tuple(command)
        self.model = model

    def is_available(self) -> bool:
        return bool(self.command)

    def capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            name=self.name,
            supports_headless_cli=bool(self.command),
            supports_usage_json=True,
            supports_reasoning_tokens=False,
            supports_cancellation=True,
            notes="Extensible subprocess adapter for custom providers (e.g., NVIDIA, Grok).",
        )

    def execute(self, prepared: PreparedTask) -> AgentResult:
        if not self.command:
            return AgentResult(
                agent=self.name,
                model=self.model,
                exit_code=127,
                error_kind="infrastructure",
                error_message=f"no command configured for adapter {self.name}",
            )
        proc = self.run_cli(
            prepared,
            [*self.command, prepared.prompt],
        )
        usage = self.collect_usage(proc.stdout)
        return self.normalize_result(
            {
                "agent": self.name,
                "model": self.model,
                "exit_code": proc.returncode,
                **usage,
                "error_kind": "infrastructure" if proc.returncode >= 125 else None,
            }
        )

    def collect_usage(self, raw_output: str) -> dict[str, Any]:
        for line in reversed(raw_output.splitlines()):
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict) and "input_tokens" in data:
                return {
                    "input_tokens": int(data.get("input_tokens", 0)),
                    "cached_input_tokens": int(data.get("cached_input_tokens", 0)),
                    "output_tokens": int(data.get("output_tokens", 0)),
                    "api_cost": data.get("api_cost"),
                    "cost_source": data.get("cost_source", "unknown"),
                }
        return {"cost_source": "unknown"}
