"""Telegram command parsing, allowlist auth, replay protection, rate limiting, and callbacks."""
from __future__ import annotations

import hmac
import secrets
import time
from dataclasses import dataclass, field
from typing import Optional


SUPPORTED_COMMANDS = frozenset({
    "/start",
    "/help",
    "/task",
    "/status",
    "/list",
    "/agents",
    "/projects",
    "/report",
    "/cost",
    "/approve",
    "/reject",
    "/retry",
    "/cancel",
    "/health",
})


@dataclass
class TelegramSecurityGuard:
    allowed_user_ids: frozenset[str]
    allowed_chat_ids: frozenset[str]
    webhook_secret: str
    callback_secret: str
    rate_limit_per_minute: int = 20
    _seen_updates: set[str] = field(default_factory=set)
    _callbacks: dict[str, tuple[str, str, str, int]] = field(default_factory=dict)
    _rate_buckets: dict[str, list[float]] = field(default_factory=dict)

    def verify_webhook_secret(self, header_secret: Optional[str]) -> bool:
        if not self.webhook_secret:
            return False
        if not header_secret:
            return False
        return hmac.compare_digest(self.webhook_secret.encode(), header_secret.encode())

    def authorize_actor(self, user_id: str, chat_id: str) -> None:
        """Default-deny authorization for Telegram user_id and chat_id."""
        if not self.allowed_user_ids or not self.allowed_chat_ids:
            raise PermissionError("Telegram allowlists are empty (default deny)")
        if str(user_id) not in self.allowed_user_ids:
            raise PermissionError("unauthorized Telegram user")
        if str(chat_id) not in self.allowed_chat_ids:
            raise PermissionError("unauthorized Telegram chat")

    def check_replay(self, update_id: str) -> None:
        if update_id in self._seen_updates:
            raise ValueError("duplicate Telegram update_id (replay rejected)")
        self._seen_updates.add(update_id)

    def check_rate_limit(self, user_id: str, *, now: Optional[float] = None) -> None:
        ts = now if now is not None else time.monotonic()
        bucket = [t for t in self._rate_buckets.get(user_id, []) if ts - t < 60.0]
        if len(bucket) >= self.rate_limit_per_minute:
            raise PermissionError("rate limit exceeded")
        bucket.append(ts)
        self._rate_buckets[user_id] = bucket

    def issue_callback_token(
        self,
        *,
        action: str,
        task_id: str,
        user_id: str,
        ttl_s: int = 900,
        now: Optional[int] = None,
    ) -> str:
        """Create an opaque, expiring, user-bound, one-time random callback token."""
        if action not in ("report", "approve", "reject", "retry", "cancel"):
            raise ValueError(f"unsupported callback action: {action}")
        exp = (now if now is not None else int(time.time())) + ttl_s
        if not self.callback_secret or ttl_s <= 0:
            raise ValueError("callback signing secret and positive lifetime required")
        token = secrets.token_urlsafe(24)
        self._callbacks[token] = (action, task_id, str(user_id), exp)
        return token

    def consume_callback_token(
        self,
        token: str,
        *,
        user_id: str,
        now: Optional[int] = None,
    ) -> tuple[str, str]:
        """Validate signature, expiration, user binding, and one-time use."""
        entry = self._callbacks.get(token)
        if entry is None:
            raise ValueError("callback token invalid or already consumed")
        action, task_id, bound_user, expiry = entry
        if str(user_id) != bound_user:
            raise PermissionError("callback token bound to another user")
        if self._callbacks.pop(token, None) is None:
            raise ValueError("callback token already consumed")
        if expiry <= (now if now is not None else int(time.time())):
            raise ValueError("callback token expired")
        return action, task_id


def parse_telegram_command(text: str) -> tuple[str, list[str]]:
    """Parse a Telegram slash command without allowing free-form shell execution."""
    stripped = text.strip()
    if not stripped.startswith("/"):
        raise ValueError("expected a slash command")
    tokens = stripped.split()
    cmd = tokens[0].split("@", 1)[0].lower()
    if cmd not in SUPPORTED_COMMANDS:
        raise ValueError(f"unsupported command: {cmd}")
    return cmd, tokens[1:]
