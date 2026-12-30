"""Local checks for newly introduced credentials. Findings never store raw secret values."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable

from .gitstate import Snapshot, git
from .secrets import (
    DEFAULT_ENTROPY,
    SECRET_PATTERNS,
    AllowedSecret,
    EntropyConfig,
    SecretFinding,
    redact_secrets,
    scan_added_lines,
)

# Backwards-compatible alias used by existing callers/tests.
RULES = SECRET_PATTERNS
HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
DIFF = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-relative",
        "--diff-filter=AMT", "--raw", "-z", "--patch", "-U0")


def redact(text: str) -> str:
    return redact_secrets(text)


def redact_values(value):
    """Also protect credentials embedded in paths, check identifiers and errors."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {redact(key): redact_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_values(item) for item in value]
    return value


def _find_details(
    path: str,
    lines: Iterable[tuple[int, bytes]],
    *,
    env: bool = True,
    entropy: EntropyConfig = DEFAULT_ENTROPY,
) -> tuple[list[str], list[SecretFinding], list[AllowedSecret]]:
    violations: list[str] = []
    name = Path(path).name
    if env and (name == ".env" or name.startswith(".env.")) and name not in (".env.example", ".env.sample"):
        violations.append(f"forbidden: {path}")
    scanned = scan_added_lines(path, lines, entropy=entropy)
    violations.extend(item.to_violation() for item in scanned.findings if item.is_blocking)
    return violations, scanned.findings, scanned.allowed


def _added_lines(patch: bytes):
    number = None
    for line in patch.split(b"\n"):
        if match := HUNK.match(line):
            number = int(match[1])
        elif number is not None and line.startswith(b"+"):
            yield number, line[1:]
            number += 1
        elif number is not None and line.startswith(b" "):
            number += 1


def _diff_findings_details(
    data: bytes,
    *,
    entropy: EntropyConfig = DEFAULT_ENTROPY,
) -> tuple[list[str], list[SecretFinding], list[AllowedSecret]]:
    violations: list[str] = []
    findings: list[SecretFinding] = []
    allowed: list[AllowedSecret] = []
    if not data:
        return violations, findings, allowed
    # --raw -z supplies exact paths even for quoted, non-ASCII and multiline names.
    header, separator, body = data.partition(b"\0\0")
    fields = header.split(b"\0")
    if not separator or len(fields) % 2:
        raise ValueError("Invalid Git diff metadata")
    patches = iter(body.split(b"\ndiff --git "))
    for meta, raw_path in zip(fields[::2], fields[1::2]):
        if meta.endswith(b" T"):
            next(patches, None)  # Git emits a deletion followed by an addition for a type change.
        patch = next(patches, None)
        if patch is None:
            raise ValueError("Missing Git diff data")
        v, f, a = _find_details(os.fsdecode(raw_path), _added_lines(patch), entropy=entropy)
        violations.extend(v)
        findings.extend(f)
        allowed.extend(a)
    if next(patches, None) is not None:
        raise ValueError("Unexpected Git diff data")
    return violations, findings, allowed


def _diff_findings(data: bytes):
    violations, _, _ = _diff_findings_details(data)
    return violations


def scan_leaks(
    root: Path,
    snapshot: Snapshot,
    *,
    untracked_env: bool = True,
    entropy: EntropyConfig = DEFAULT_ENTROPY,
) -> tuple[list[str], list[SecretFinding], list[AllowedSecret]]:
    """Return (violation_strings, structured_findings, allowed_lines)."""
    violations, findings, allowed = _diff_findings_details(
        git(root, "diff", *DIFF, snapshot.base, "--"),
        entropy=entropy,
    )
    # The index can contain a credential already removed from the working file.
    v_idx, f_idx, a_idx = _diff_findings_details(
        git(root, "diff", "--cached", *DIFF, "HEAD", "--"),
        entropy=entropy,
    )
    violations.extend(v_idx)
    findings.extend(f_idx)
    allowed.extend(a_idx)
    for path in snapshot.untracked:
        file = root / path
        if not file.is_file() or file.resolve() != file:
            continue
        with file.open("rb") as stream:
            binary = b"\0" in stream.peek(8192)[:8192]
            lines = () if binary else enumerate(stream, 1)
            v, f, a = _find_details(path, lines, env=untracked_env, entropy=entropy)
            violations.extend(v)
            findings.extend(f)
            allowed.extend(a)

    dedup_violations = list(dict.fromkeys(violations))
    dedup_findings = list(dict.fromkeys(findings))
    dedup_allowed = list(dict.fromkeys(allowed))
    return dedup_violations, dedup_findings, dedup_allowed


def secret_warnings(findings: Iterable[SecretFinding]) -> list[str]:
    """Return warning strings for non-blocking (medium-confidence) secret findings."""
    return list(dict.fromkeys(item.to_warning() for item in findings if not item.is_blocking))


def leak_violations(root: Path, snapshot: Snapshot, *, untracked_env: bool = True) -> list[str]:
    violations, _, _ = scan_leaks(root, snapshot, untracked_env=untracked_env)
    return violations


def outgoing_violations(root: Path, updates: Iterable[str]) -> list[str]:
    """Git passes one local ref, local oid, remote ref and remote oid per push."""
    commits = set()
    for update in updates:
        _, local, _, remote = update.split()
        if not all(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", oid) for oid in (local, remote)):
            raise ValueError("Invalid pre-push object ID")
        if not local.strip("0"):
            continue
        exclude = [f"^{remote}"] if remote.strip("0") else ["--not", "--remotes"]
        commits.update(git(root, "rev-list", local, *exclude, "--").decode().splitlines())
    findings = []
    for commit in sorted(commits):
        data = git(root, "diff-tree", "--root", "-r", "--no-commit-id", "--diff-merges=first-parent",
                   *DIFF, commit, "--")
        findings.extend(_diff_findings(data))
    return list(dict.fromkeys(findings))
