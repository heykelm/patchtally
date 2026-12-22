"""Strict Pydantic v2 schemas for the Orchestrator API."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


TaskStatus = Literal[
    "SIMULATED",
    "QUEUED",
    "PLANNING",
    "ASSIGNED",
    "RUNNING",
    "VERIFYING",
    "RETRY_PENDING",
    "AWAITING_APPROVAL",
    "COMPLETED",
    "FAILED",
    "BLOCKED",
    "CANCELLED",
]


class CreateTaskRequest(StrictSchema):
    project_id: str = Field(min_length=1, max_length=64)
    objective: str = Field(min_length=3, max_length=4000)
    acceptance_criteria: str = Field(default="", max_length=4000)
    priority: int = Field(default=5, ge=1, le=10)
    strategy: str = Field(default="economy_then_premium", min_length=1, max_length=64)
    assigned_agent: Optional[str] = Field(default=None, max_length=64)
    base_sha: str = Field(default="HEAD", min_length=4, max_length=64)
    contract_path: Optional[str] = Field(default=None, max_length=512)
    max_attempts: int = Field(default=3, ge=1, le=10)
    max_api_cost: Decimal = Field(default=Decimal("2.00"), ge=0, allow_inf_nan=False)
    max_runtime: int = Field(default=600, ge=10, le=7200)
    idempotency_key: Optional[str] = Field(default=None, max_length=128)

    @field_validator("contract_path")
    @classmethod
    def reject_traversal(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and (".." in PathParts(value) or "\\" in value):
            raise ValueError("contract_path must not contain path traversal")
        return value


def PathParts(value: str) -> set[str]:
    return set(value.split("/"))


class TaskResponse(StrictSchema):
    task_id: str
    project_id: str
    objective: str
    acceptance_criteria: str
    priority: int
    status: str
    strategy: str
    assigned_agent: Optional[str]
    base_sha: str
    contract_path: Optional[str]
    created_at: datetime
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    max_attempts: int
    max_api_cost: str
    max_runtime: int
    attempts_count: int
    verification_status: Optional[str]
    approval_status: str
    diff_sha256: Optional[str]
    last_error: Optional[str]


class AttemptResponse(StrictSchema):
    attempt_id: str
    task_id: str
    attempt_number: int
    agent: str
    model: str
    role: str
    status: str
    verification_status: Optional[str]
    api_cost: Optional[str]
    cost_source: str
    currency: str
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    duration_s: int
    error_kind: Optional[str]
    started_at: datetime
    completed_at: Optional[datetime]


class ApprovalDecisionRequest(StrictSchema):
    decided_by: str = Field(min_length=1, max_length=128)
    diff_sha256: Optional[str] = Field(default=None, max_length=64)


class WorkerHeartbeatRequest(StrictSchema):
    worker_id: str = Field(min_length=1, max_length=64)
    hostname: str = Field(min_length=1, max_length=128)
    platform: str = Field(default="linux/arm64", max_length=64)
    capabilities: list[str] = Field(default_factory=list)
    current_task_id: Optional[str] = Field(default=None, max_length=64)
