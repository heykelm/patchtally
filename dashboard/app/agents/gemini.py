"""Gemini CLI adapter (never extracts browser cookies or private OAuth files)."""
from __future__ import annotations

import json
import shutil
from typing import Any

from .base import CLIAdapter, AgentCapabilities, AgentResult, PreparedTask


class GeminiAgentAdapter(CLIAdapter):
    credential = "GEMINI_API_KEY"
    name = "gemini"

    def __init__(self, *, binary: str = "gemini", model: str = "gemini-default") -> None:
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
                "Uses documented `gemini -p ... --output-format json`; "
                "API billing from subscription plans is UNSUPPORTED."
            ),
        )

    def execute(self, prepared: PreparedTask) -> AgentResult:
        if not self.is_available():
            return AgentResult(
                agent=self.name,
                model=self.model,
                exit_code=127,
                error_kind="infrastructure",
                error_message="gemini CLI binary not found",
            )
        proc = self.run_cli(
            prepared,
            [self.binary, "-p", prepared.prompt, "--output-format", "json"],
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
        try:
            data = json.loads(raw_output)
        except json.JSONDecodeError:
            return {"cost_source": "unknown"}
        if isinstance(data, dict) and isinstance(data.get("usageMetadata"), dict):
            u = data["usageMetadata"]
            prompt_tok = int(u.get("promptTokenCount", 0))
            cached = int(u.get("cachedContentTokenCount", 0))
            return {
                "input_tokens": max(0, prompt_tok - cached),
                "cached_input_tokens": cached,
                "output_tokens": int(u.get("candidatesTokenCount", 0)),
                "reasoning_tokens": int(u.get("thoughtsTokenCount", 0)),
                "cost_source": "unknown",
            }
        return {"cost_source": "unknown"}
