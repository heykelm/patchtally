"""Explicit finite state machine for PatchTally orchestrated tasks."""
from __future__ import annotations

from typing import Optional

ALL_STATES = frozenset({
    "SIMULATED",
    "QUEUED",
    "PLANNING",
    "ASSIGNED",
    "RUNNING",
    "VERIFYING",
    "RETRY_PENDING",
    "UNCERTAIN",
    "AWAITING_APPROVAL",
    "COMPLETED",
    "FAILED",
    "BLOCKED",
    "CANCELLED",
})

TERMINAL_STATES = frozenset({"COMPLETED", "SIMULATED", "FAILED", "CANCELLED"})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "QUEUED": frozenset({"PLANNING", "ASSIGNED", "BLOCKED", "CANCELLED"}),
    "PLANNING": frozenset({"ASSIGNED", "BLOCKED", "FAILED", "CANCELLED"}),
    "ASSIGNED": frozenset({"FAILED", "RUNNING", "RETRY_PENDING", "BLOCKED", "CANCELLED"}),
    "RUNNING": frozenset({"VERIFYING", "RETRY_PENDING", "UNCERTAIN", "FAILED", "BLOCKED", "CANCELLED"}),
    "SIMULATED": frozenset(),
    "VERIFYING": frozenset({
        "SIMULATED",
        "COMPLETED",
        "AWAITING_APPROVAL",
        "RETRY_PENDING",
        "UNCERTAIN",
        "FAILED",
        "BLOCKED",
        "CANCELLED",
    }),
    "RETRY_PENDING": frozenset({"ASSIGNED", "QUEUED", "FAILED", "BLOCKED", "CANCELLED"}),
    "UNCERTAIN": frozenset({"RETRY_PENDING", "FAILED", "CANCELLED"}),
    "AWAITING_APPROVAL": frozenset({"COMPLETED", "FAILED", "RETRY_PENDING", "CANCELLED"}),
    "BLOCKED": frozenset({"QUEUED", "RETRY_PENDING", "CANCELLED", "FAILED"}),
    "COMPLETED": frozenset(),
    "FAILED": frozenset({"RETRY_PENDING", "QUEUED"}),
    "CANCELLED": frozenset(),
}


def validate_transition(
    current: str,
    target: str,
    *,
    verification_status: Optional[str] = None,
) -> None:
    """Enforce valid state transitions and require PatchTally VERIFIED for COMPLETED."""
    if current not in ALL_STATES or target not in ALL_STATES:
        raise ValueError(f"invalid task state: {current} -> {target}")
    if target not in ALLOWED_TRANSITIONS[current]:
        raise ValueError(f"illegal transition: {current} -> {target}")
    if target == "COMPLETED" and verification_status != "VERIFIED":
        raise ValueError(
            "cannot transition to COMPLETED without PatchTally verification_status == 'VERIFIED'"
        )
