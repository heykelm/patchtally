"""Extensible registry of orchestrator agent adapters."""
from .base import AgentAdapter, AgentCapabilities, AgentContext, AgentResult, PreparedTask, build_minimal_prompt
from .codex import CodexAgentAdapter
from .gemini import GeminiAgentAdapter
from .generic import GenericAgentAdapter
from .mock import MockAgentAdapter
from .opencode import OpenCodeAgentAdapter

AGENT_REGISTRY: dict[str, type[AgentAdapter]] = {
    "mock": MockAgentAdapter,
    "codex": CodexAgentAdapter,
    "gemini": GeminiAgentAdapter,
    "opencode": OpenCodeAgentAdapter,
    "generic": GenericAgentAdapter,
}


def get_adapter(name: str, **kwargs) -> AgentAdapter:
    cls = AGENT_REGISTRY.get(name)
    if cls is None:
        raise ValueError(f"unknown agent adapter: {name}")
    return cls(**kwargs)


__all__ = [
    "AGENT_REGISTRY",
    "AgentAdapter",
    "AgentCapabilities",
    "AgentContext",
    "AgentResult",
    "CodexAgentAdapter",
    "GeminiAgentAdapter",
    "GenericAgentAdapter",
    "MockAgentAdapter",
    "OpenCodeAgentAdapter",
    "PreparedTask",
    "build_minimal_prompt",
    "get_adapter",
]
