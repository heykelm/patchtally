"""OpenCode CLI adapter."""
from __future__ import annotations

import json
import shutil
from typing import Any

from .base import CLIAdapter, AgentCapabilities, AgentResult, PreparedTask


class OpenCodeAgentAdapter(CLIAdapter):
    name = "opencode"

    def __init__(self, *, binary: str = "opencode", model: str = "opencode-default") -> None:
        super().__init__()
        self.binary = binary
        self.model = model

    def is_available(self) -> bool:
        return shutil.which(self.binary) is not None

    def capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            name=self.name,
            supports_headless_cli=True,
            supports_usage_json=False,
            supports_reasoning_tokens=False,
            supports_cancellation=True,
            notes=(
                "Uses `opencode run`; standardized token/cost JSON output "
                "is UNSUPPORTED unless explicitly emitted."
            ),
        )

    def execute(self, prepared: PreparedTask) -> AgentResult:
        if not self.is_available():
            return AgentResult(
                agent=self.name,
                model=self.model,
                exit_code=127,
                error_kind="infrastructure",
                error_message="opencode CLI binary not found",
            )
        proc = self.run_cli(
            prepared,
            [self.binary, "run", prepared.prompt],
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
                    "cost_source": "unknown",
                }
        return {"cost_source": "unknown"}
