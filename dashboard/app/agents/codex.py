"""Codex CLI / OpenAI adapter (never reads private ~/.codex credentials)."""
from __future__ import annotations

import json
import shutil
from typing import Any

from .base import CLIAdapter, AgentCapabilities, AgentResult, PreparedTask


class CodexAgentAdapter(CLIAdapter):
    credential = "OPENAI_API_KEY"
    name = "codex"

    def __init__(self, *, binary: str = "codex", model: str = "codex-default") -> None:
        super().__init__()
        self.binary = binary
        self.model = model

    def is_available(self) -> bool:
        return shutil.which(self.binary) is not None

    def capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            name=self.name,
            supports_headless_cli=True,
            supports_usage_json=True,
            supports_reasoning_tokens=True,
            supports_cancellation=True,
            notes=(
                "Uses documented `codex exec --json` when installed and explicitly configured; "
                "native session log parsing is UNSUPPORTED."
            ),
        )

    def execute(self, prepared: PreparedTask) -> AgentResult:
        if not self.is_available():
            return AgentResult(
                agent=self.name,
                model=self.model,
                exit_code=127,
                error_kind="infrastructure",
                error_message="codex CLI binary not found",
            )
        proc = self.run_cli(
            prepared,
            [self.binary, "exec", "--json", prepared.prompt],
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
            s = line.strip()
            if not s:
                continue
            try:
                data = json.loads(s)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict) and isinstance(data.get("usage"), dict):
                u = data["usage"]
                cached = int(u.get("cached_input_tokens", 0))
                raw_in = int(u.get("input_tokens", 0))
                return {
                    "input_tokens": max(0, raw_in - cached),
                    "cached_input_tokens": cached,
                    "output_tokens": int(u.get("output_tokens", 0)),
                    "cost_source": "unknown",
                }
        return {"cost_source": "unknown"}
