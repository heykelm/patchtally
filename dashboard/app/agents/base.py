"""Base interface and token-saving context policy for CLI/API agent adapters."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Literal, Optional
from threading import Event, Lock

from ..security.paths import run_safe_subprocess


MAX_CONTEXT_CHARS = 12000
MAX_FILES_LISTED = 30


@dataclass(frozen=True)
class AgentCapabilities:
    name: str
    supports_headless_cli: bool
    supports_usage_json: bool
    supports_reasoning_tokens: bool
    supports_cancellation: bool
    notes: str = ""


@dataclass(frozen=True)
class AgentContext:
    task_id: str
    objective: str
    acceptance_criteria: str
    workspace: Path
    base_sha: str = "HEAD"
    attempt_number: int = 1
    target_files: tuple[str, ...] = ()
    relevant_snippets: tuple[str, ...] = ()
    git_diff_summary: str = ""
    previous_error: Optional[str] = None
    previous_attempts_summary: str = ""


@dataclass(frozen=True)
class PreparedTask:
    task_id: str
    prompt: str
    workspace: Path
    truncated: bool
    timeout_s: float = 600
    check_active: Optional[Callable[[], None]] = None


@dataclass(frozen=True)
class AgentResult:
    agent: str
    model: str
    exit_code: int
    duration_s: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    api_cost: Optional[Decimal] = None
    cost_source: Literal["actual", "estimated", "unknown"] = "unknown"
    provider_event_id: Optional[str] = None
    changed_files: tuple[str, ...] = ()
    diff_text: str = ""
    error_kind: Optional[Literal["functional", "infrastructure"]] = None
    error_message: Optional[str] = None
    simulated_verdict: Optional[str] = None


def build_minimal_prompt(context: AgentContext, *, max_chars: int = MAX_CONTEXT_CHARS) -> tuple[str, bool]:
    """Assemble a bounded, token-frugal prompt without dumping the full repository."""
    parts = [
        f"Task: {context.task_id} (attempt {context.attempt_number})",
        f"Objective: {context.objective}",
    ]
    if context.acceptance_criteria:
        parts.append(f"Acceptance Criteria:\n{context.acceptance_criteria}")
    if context.target_files:
        listed = ", ".join(context.target_files[:MAX_FILES_LISTED])
        parts.append(f"Target Files: {listed}")
    if context.relevant_snippets:
        parts.append("Relevant Snippets:\n" + "\n---\n".join(context.relevant_snippets[:5]))
    if context.git_diff_summary:
        parts.append(f"Git Diff Summary:\n{context.git_diff_summary[:2500]}")
    if context.previous_error:
        parts.append(f"Previous Error:\n{context.previous_error[:1000]}")
    if context.previous_attempts_summary:
        parts.append(f"Previous Attempts:\n{context.previous_attempts_summary[:1000]}")

    prompt = "\n\n".join(parts)
    if len(prompt) > max_chars:
        return prompt[: max_chars - 15] + "\n...[truncated]", True
    return prompt, False


class AgentAdapter(ABC):
    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the CLI binary or configured endpoint is available."""

    @abstractmethod
    def capabilities(self) -> AgentCapabilities:
        """Declare supported and UNSUPPORTED capabilities explicitly."""

    def prepare_task(self, context: AgentContext) -> PreparedTask:
        prompt, truncated = build_minimal_prompt(context)
        return PreparedTask(
            task_id=context.task_id,
            prompt=prompt,
            workspace=context.workspace,
            truncated=truncated,
        )

    @abstractmethod
    def execute(self, prepared: PreparedTask) -> AgentResult:
        """Execute the prepared task without shell=True."""

    @abstractmethod
    def cancel(self, task_id: str) -> bool:
        """Attempt clean cancellation of an active task."""

    @abstractmethod
    def collect_usage(self, raw_output: str) -> dict[str, Any]:
        """Extract token usage and explicit cost without inventing missing values."""

    def collect_artifacts(self, workspace: Path) -> list[str]:
        """Return modified file paths in workspace without reading secrets."""
        return []

    def normalize_result(self, raw: dict[str, Any]) -> AgentResult:
        """Normalize an adapter payload into AgentResult (never inferring VERIFIED)."""
        raw_cost = raw.get("api_cost")
        cost = Decimal(str(raw_cost)) if raw_cost is not None else None
        source = raw.get("cost_source", "unknown")
        if cost is None:
            source = "unknown"
        return AgentResult(
            agent=str(raw.get("agent") or self.name),
            model=str(raw.get("model") or "unknown"),
            exit_code=int(raw.get("exit_code", 0)),
            duration_s=int(raw.get("duration_s", 0)),
            input_tokens=int(raw.get("input_tokens", 0)),
            cached_input_tokens=int(raw.get("cached_input_tokens", 0)),
            output_tokens=int(raw.get("output_tokens", 0)),
            reasoning_tokens=int(raw.get("reasoning_tokens", 0)),
            api_cost=cost,
            cost_source=source,
            provider_event_id=raw.get("provider_event_id"),
            changed_files=tuple(raw.get("changed_files") or ()),
            diff_text=str(raw.get("diff_text") or ""),
            error_kind=raw.get("error_kind"),
            error_message=raw.get("error_message"),
            simulated_verdict=raw.get("simulated_verdict"),
        )


class CLIAdapter(AgentAdapter):
    credential = None

    def __init__(self):
        self._active = {}
        self._lock = Lock()

    def run_cli(self, prepared: PreparedTask, argv: list[str]):
        cancelled = Event()
        with self._lock:
            if prepared.task_id in self._active:
                raise RuntimeError("task already running")
            self._active[prepared.task_id] = cancelled

        def check_active():
            if cancelled.is_set():
                raise InterruptedError("agent cancelled")
            if prepared.check_active:
                prepared.check_active()

        try:
            return run_safe_subprocess(
                argv, cwd=prepared.workspace, timeout_s=prepared.timeout_s,
                credential=self.credential, check_active=check_active,
            )
        finally:
            with self._lock:
                del self._active[prepared.task_id]

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            event = self._active.get(task_id)
            if event is None:
                return False
            event.set()
            return True
