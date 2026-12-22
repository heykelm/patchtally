"""Configuration for the PatchTally multi-agent orchestrator."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal


def _split_csv(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _parse_project_paths(value: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for item in value.split(","):
        if "=" not in item:
            continue
        key, raw_path = item.split("=", 1)
        key = key.strip()
        raw_path = raw_path.strip()
        if key and raw_path:
            mapping[key] = raw_path
    return mapping


@dataclass(frozen=True)
class Settings:
    environment: str = "development"
    database_url: str = "sqlite:///./orchestrator.db"
    api_token: str = ""
    worker_token: str = ""
    intake_token: str = ""
    allowed_projects: tuple[str, ...] = ("patchtally",)
    project_paths: dict[str, str] = field(default_factory=dict)
    allowed_agents: tuple[str, ...] = ("mock",)
    max_concurrency: int = 2
    default_max_attempts: int = 3
    default_max_api_cost: Decimal = Decimal("2.00")
    default_max_runtime_s: int = 600
    worker_heartbeat_ttl_s: int = 60
    approval_ttl_s: int = 1800
    telegram_webhook_secret: str = ""
    telegram_allowed_user_ids: tuple[str, ...] = ()
    telegram_allowed_chat_ids: tuple[str, ...] = ()
    callback_signing_secret: str = ""
    watch_interval_s: int = 0
    native_notifications: bool = False

    def __post_init__(self):
        tokens = [k for k in (self.api_token, self.worker_token, self.intake_token) if k]
        if len(set(tokens)) != len(tokens):
            raise ValueError("use distinct role credentials")
        if self.environment == "production" and any(
            len(k.strip()) < 32 or k.startswith("replace-with") for k in tokens
        ):
            raise ValueError("invalid production role credential")

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ.get("ORCHESTRATOR_ENVIRONMENT", "development")
        token = os.environ.get("ORCHESTRATOR_API_TOKEN", "")
        if env == "production" and (len(token.strip()) < 32 or token.startswith("replace-with")):
            raise ValueError("ORCHESTRATOR_API_TOKEN must be configured in production")
        return cls(
            environment=env,
            database_url=os.environ.get("ORCHESTRATOR_DATABASE_URL", "sqlite:///./orchestrator.db"),
            api_token=token,
            worker_token=os.getenv("ORCHESTRATOR_WORKER_TOKEN", ""),
            intake_token=os.getenv("ORCHESTRATOR_INTAKE_TOKEN", ""),
            allowed_projects=_split_csv(os.environ.get("ORCHESTRATOR_ALLOWED_PROJECTS", "")),
            project_paths=_parse_project_paths(os.environ.get("ORCHESTRATOR_PROJECT_PATHS", "")),
            allowed_agents=_split_csv(
                os.environ.get("ORCHESTRATOR_ALLOWED_AGENTS", "mock")
            ),
            max_concurrency=int(os.environ.get("ORCHESTRATOR_MAX_CONCURRENCY", "2")),
            default_max_attempts=int(os.environ.get("ORCHESTRATOR_DEFAULT_MAX_ATTEMPTS", "3")),
            default_max_api_cost=Decimal(
                os.environ.get("ORCHESTRATOR_DEFAULT_MAX_API_COST_USD", "2.00")
            ),
            default_max_runtime_s=int(os.environ.get("ORCHESTRATOR_DEFAULT_MAX_RUNTIME_S", "600")),
            worker_heartbeat_ttl_s=int(os.environ.get("ORCHESTRATOR_HEARTBEAT_TTL_S", "60")),
            approval_ttl_s=int(os.environ.get("ORCHESTRATOR_APPROVAL_TTL_S", "1800")),
            telegram_webhook_secret=os.environ.get("TELEGRAM_WEBHOOK_SECRET", ""),
            telegram_allowed_user_ids=_split_csv(os.environ.get("TELEGRAM_ALLOWED_USER_IDS", "")),
            telegram_allowed_chat_ids=_split_csv(os.environ.get("TELEGRAM_ALLOWED_CHAT_IDS", "")),
            callback_signing_secret=os.environ.get("CALLBACK_SIGNING_SECRET", ""),
            watch_interval_s=int(os.environ.get("ORCHESTRATOR_WATCH_INTERVAL_S", "0")),
            native_notifications=os.environ.get("ORCHESTRATOR_NATIVE_NOTIFICATIONS", "0") in ("1", "true", "yes"),
        )
