"""Deterministic, zero-dependency secret scanner for Git diffs.

Pattern design is inspired by gitleaks (MIT License):
https://github.com/gitleaks/gitleaks
See THIRD_PARTY_NOTICES.md for license attribution.

No LLM or network calls are made. Full secret values are never stored or returned;
every match is masked to keep at most the first 4 and last 4 characters.
"""
from __future__ import annotations

import base64
import json
import math
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Literal

ALLOW_COMMENT = "patchtally:allow-secret"

LOCKFILES = frozenset({
    "package-lock.json",
    "npm-shrinkwrap.json",
    "shrinkwrap.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "cargo.lock",
    "poetry.lock",
    "pipfile.lock",
    "composer.lock",
    "gemfile.lock",
    "go.sum",
    "uv.lock",
    "bun.lock",
    "bun.lockb",
})

IGNORED_DIRS = frozenset({"dist", "build"})

_DATA_IMAGE_URI = re.compile(r"data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=_-]+")
_SRI_HASH = re.compile(r"^sha(?:256|384|512)-[A-Za-z0-9+/=_-]{16,}$", re.IGNORECASE)
_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_HEX_ONLY = re.compile(r"^[0-9a-fA-F]+$")
_BASE64_CHARS = re.compile(r"^[A-Za-z0-9+/=_-]+$")

_PLACEHOLDER_MARKERS = (
    "xxx",
    "changeme",
    "your_key_here",
    "your-key-here",
    "your_secret",
    "your-secret",
    "your_token",
    "your-token",
    "example",
    "placeholder",
    "replace_me",
    "replace-me",
    "replace_with",
    "replace-with",
    "dummy",
    "todo",
    "sample",
)

# Priority 1: pattern rules (ordered so specific rules run cleanly).
SECRET_PATTERNS: dict[str, re.Pattern[str]] = {
    "private-key": re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"),
    "aws-access-key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    "stripe-live-key": re.compile(r"\b(?:sk|rk)_live_[a-zA-Z0-9]{12,}\b"),
    "github-token": re.compile(r"\b(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]{20,}\b"),
    "resend-api-key": re.compile(r"\bre_[a-zA-Z0-9_]{20,}\b"),
    "google-api-key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "slack-token": re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
    "supabase-service-role-key": re.compile(r"\bsb_secret_[A-Za-z0-9_-]{16,}\b"),
    "openai-key": re.compile(r"\bsk-(?:proj-|svcacct-)?[a-zA-Z0-9_-]{32,}\b"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    "database-url-with-password": re.compile(
        r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqp|amqps)"
        r"://[^:/@\s'\"`]+:([^@\s'\"`]+)@[^\s'\"`]+"
    ),
}

# Priority 2: keyword-scoped assignment regex for entropy confirmation only.
_KEYWORD_ASSIGNMENT = re.compile(
    r"""(?i)\b[A-Za-z0-9_.-]*(?:api[_-]?key|secret|token|password|passwd|auth|credential|key)[A-Za-z0-9_.-]*\b"""
    r"""\s*(?:[:=])\s*(['"]?)([^\s'"`#,;){}\[\]]{20,})\1"""
)

# Standalone commit SHAs (40 or 64 lowercase hex chars) without quotes inside generic contexts.
_COMMIT_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


@dataclass(frozen=True)
class EntropyConfig:
    """Configurable Shannon entropy thresholds (bits per character)."""

    min_length: int = 20
    hex_threshold: float = 3.5     # Hex alphabet max is 4.0 bits/char
    base64_threshold: float = 4.5  # Base64 alphabet max is 6.0 bits/char


DEFAULT_ENTROPY = EntropyConfig()

GOOGLE_API_KEY_MESSAGE = (
    "Google API key detected; verify that this key is restricted by domain (HTTP referrer) before shipping."
)


@dataclass(frozen=True)
class SecretFinding:
    """A single redacted secret detection result."""

    file: str
    line: int
    rule: str
    confidence: Literal["high", "medium"]
    masked_value: str
    message: str | None = None

    @property
    def is_blocking(self) -> bool:
        return self.confidence == "high"

    def to_violation(self) -> str:
        return f"secret: {self.file}:{self.line} ({self.rule})"

    def to_warning(self) -> str:
        base = self.to_violation()
        return f"{base} — {self.message}" if self.message else base

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        if self.message is None:
            data.pop("message", None)
        return data


@dataclass(frozen=True)
class AllowedSecret:
    """A line explicitly suppressed with `patchtally:allow-secret`."""

    file: str
    line: int
    rule: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass
class SecretScanReport:
    findings: list[SecretFinding] = field(default_factory=list)
    allowed: list[AllowedSecret] = field(default_factory=list)


def mask_secret(value: str) -> str:
    """Mask a secret keeping at most the first 4 and last 4 characters."""
    cleaned = value.strip()
    if len(cleaned) <= 8:
        return "****"
    return f"{cleaned[:4]}…{cleaned[-4:]}"


def shannon_entropy(value: str) -> float:
    """Calculate Shannon entropy in bits per character."""
    if not value:
        return 0.0
    counts = Counter(value)
    length = len(value)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def is_ignored_path(path: str) -> bool:
    """Return True for lockfiles, minified files, and dist/build directories."""
    posix = path.replace("\\", "/")
    parts = [p for p in posix.split("/") if p]
    if not parts:
        return False
    name = parts[-1].lower()
    if name in LOCKFILES:
        return True
    if ".min." in name:
        return True
    if any(part.lower() in IGNORED_DIRS for part in parts[:-1]):
        return True
    return False


def _is_placeholder(value: str) -> bool:
    lower = value.lower()
    if lower.startswith("<") and lower.endswith(">"):
        return True
    if lower.startswith("${") and lower.endswith("}"):
        return True
    if lower in ("pass", "password", "secret", "token", "key", "none", "null", "true", "false"):
        return True
    return any(marker in lower for marker in _PLACEHOLDER_MARKERS)


def _decode_jwt_role(token: str) -> str | None:
    """Decode the JWT payload segment (no network, no signature check) and return `role`."""
    parts = token.split(".")
    if len(parts) < 2:
        return None
    segment = parts[1]
    padded = segment + "=" * ((4 - len(segment) % 4) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if isinstance(payload, dict) and isinstance(payload.get("role"), str):
        return payload["role"].strip().lower()
    return None


def _is_excluded_entropy_value(value: str) -> bool:
    if _UUID.match(value):
        return True
    if _SRI_HASH.match(value):
        return True
    if _COMMIT_SHA.match(value):
        return True
    if _is_placeholder(value):
        return True
    if value.startswith(("http://", "https://", "data:image/")):
        return True
    return False


def _entropy_matches(value: str, config: EntropyConfig) -> bool:
    if len(value) < config.min_length:
        return False
    if _is_excluded_entropy_value(value):
        return False
    entropy = shannon_entropy(value)
    if _HEX_ONLY.match(value):
        return entropy >= config.hex_threshold
    if _BASE64_CHARS.match(value):
        return entropy >= config.base64_threshold
    return entropy >= config.base64_threshold


def scan_line(
    file: str,
    line_number: int,
    raw_line: str,
    *,
    entropy: EntropyConfig = DEFAULT_ENTROPY,
) -> tuple[list[SecretFinding], list[AllowedSecret]]:
    """Scan a single added line for pattern rules and keyword+entropy secrets."""
    if "\x00" in raw_line:
        return [], []
    # Strip embedded base64 data:image URIs so they never trigger false positives.
    text = _DATA_IMAGE_URI.sub("", raw_line)
    is_allowed = ALLOW_COMMENT in raw_line

    findings: list[SecretFinding] = []
    allowed: list[AllowedSecret] = []
    matched_spans: list[tuple[int, int]] = []

    def _record(
        rule: str,
        confidence: Literal["high", "medium"],
        value: str,
        span: tuple[int, int],
        *,
        message: str | None = None,
    ) -> None:
        matched_spans.append(span)
        if is_allowed:
            allowed.append(AllowedSecret(file=file, line=line_number, rule=rule))
        else:
            findings.append(
                SecretFinding(
                    file=file,
                    line=line_number,
                    rule=rule,
                    confidence=confidence,
                    masked_value=mask_secret(value),
                    message=message,
                )
            )

    # Priority 1: pattern rules.
    for rule, pattern in SECRET_PATTERNS.items():
        for match in pattern.finditer(text):
            # Avoid double-reporting an OpenAI-style key already matched by Stripe/etc.
            if any(match.start() >= s and match.end() <= e for s, e in matched_spans):
                continue
            raw_match = match.group(0)
            if rule == "database-url-with-password":
                pwd = match.group(1)
                if _is_placeholder(pwd):
                    continue
                _record(rule, "high", pwd, match.span())
            elif rule == "jwt":
                role = _decode_jwt_role(raw_match)
                if role == "anon":
                    # Supabase public anon keys are intentionally client-side.
                    matched_spans.append(match.span())
                    continue
                if role == "service_role":
                    _record("supabase-service-role-key", "high", raw_match, match.span())
                else:
                    _record("jwt", "high", raw_match, match.span())
            elif rule == "google-api-key":
                _record(rule, "medium", raw_match, match.span(), message=GOOGLE_API_KEY_MESSAGE)
            else:
                _record(rule, "high", raw_match, match.span())

    # Priority 2: entropy confirmation ONLY when assigned to a credential-like keyword.
    for match in _KEYWORD_ASSIGNMENT.finditer(text):
        value = match.group(2)
        vspan = match.span(2)
        if any(not (vspan[1] <= s or vspan[0] >= e) for s, e in matched_spans):
            continue
        if _entropy_matches(value, entropy):
            _record("high-entropy-secret", "medium", value, vspan)

    return findings, allowed


def scan_added_lines(
    path: str,
    lines: Iterable[tuple[int, bytes]],
    *,
    entropy: EntropyConfig = DEFAULT_ENTROPY,
) -> SecretScanReport:
    """Scan added lines for a single repository path, skipping ignored files/binaries."""
    report = SecretScanReport()
    if is_ignored_path(path):
        return report
    for number, raw in lines:
        if b"\x00" in raw:
            continue
        text = raw.decode("utf-8", "replace")
        found, suppressed = scan_line(path, number, text, entropy=entropy)
        report.findings.extend(found)
        report.allowed.extend(suppressed)
    return report


def redact_secrets(text: str) -> str:
    """Redact any high-confidence secret pattern present in arbitrary text."""
    if SECRET_PATTERNS["private-key"].search(text):
        return "[private key output redacted]"
    for rule, pattern in SECRET_PATTERNS.items():
        if rule == "database-url-with-password":
            text = pattern.sub(lambda m: m.group(0).replace(f":{m.group(1)}@", ":[redacted]@"), text)
        elif rule == "jwt":
            def _mask_jwt(m: re.Match[str]) -> str:
                tok = m.group(0)
                return tok if _decode_jwt_role(tok) == "anon" else "[redacted]"
            text = pattern.sub(_mask_jwt, text)
        else:
            text = pattern.sub("[redacted]", text)
    return text
