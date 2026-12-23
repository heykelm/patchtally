"""API token authentication, allowlist checks, and log redaction."""
from __future__ import annotations

import hmac
import re
from typing import Iterable

SECRET_PATTERNS = (
    re.compile(r"(sk-[A-Za-z0-9_-]{8,})"),
    re.compile(r"(ghp_[A-Za-z0-9]{10,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9._-]{8,})", re.IGNORECASE),
    re.compile(r"([0-9]{6,}:[A-Za-z0-9_-]{15,})"),  # Telegram bot token pattern
)


def verify_api_token(expected: str, provided: str | None) -> bool:
    """Constant-time Bearer token check; rejects empty tokens in production."""
    if not expected.strip() or not provided or not provided.startswith("Bearer "):
        return False
    token = provided.removeprefix("Bearer ").strip()
    return hmac.compare_digest(expected.encode(), token.encode())


def check_allowlist(value: str, allowed: Iterable[str], *, label: str) -> None:
    allowed_set = set(allowed)
    if value not in allowed_set:
        raise ValueError(f"{label} '{value}' is not in allowlist")


def redact_secrets(text: str) -> str:
    """Redact common token/key patterns before logging or returning errors."""
    redacted = text
    for pattern in SECRET_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted
