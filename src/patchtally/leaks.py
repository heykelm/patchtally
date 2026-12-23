"""Local checks for newly introduced credentials. Findings never store matched text."""
import os
import re
from pathlib import Path
from typing import Iterable

from .gitstate import Snapshot, git

RULES = {
    "private-key": re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"),
    "stripe-live-key": re.compile(r"sk_live_[a-zA-Z0-9]{12,}"),
    "github-token": re.compile(r"(?:gh[pousr]_|github_pat_)[a-zA-Z0-9_]{20,}"),
    "aws-access-key": re.compile(r"(?:AKIA|ASIA)[A-Z0-9]{16}"),
    "openai-key": re.compile(r"sk-(?:proj-|svcacct-)?[a-zA-Z0-9_-]{32,}"),
}
HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
DIFF = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-relative",
        "--diff-filter=AMT", "--raw", "-z", "--patch", "-U0")


def redact(text: str) -> str:
    if RULES["private-key"].search(text):
        return "[private key output redacted]"
    for rule in RULES.values():
        text = rule.sub("[redacted]", text)
    return text


def redact_values(value):
    """Also protect credentials embedded in paths, check identifiers and errors."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {redact(key): redact_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_values(item) for item in value]
    return value


def _find(path: str, lines: Iterable[tuple[int, bytes]], *, env: bool = True):
    name = Path(path).name
    if env and (name == ".env" or name.startswith(".env.")) and name not in (".env.example", ".env.sample"):
        yield f"forbidden: {path}"
    for number, line in lines:
        text = line.decode("utf-8", "replace")
        for rule, pattern in RULES.items():
            if pattern.search(text):
                yield f"secret: {path}:{number} ({rule})"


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


def _diff_findings(data: bytes):
    if not data:
        return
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
        yield from _find(os.fsdecode(raw_path), _added_lines(patch))
    if next(patches, None) is not None:
        raise ValueError("Unexpected Git diff data")


def leak_violations(root: Path, snapshot: Snapshot, *, untracked_env: bool = True) -> list[str]:
    findings = list(_diff_findings(git(root, "diff", *DIFF, snapshot.base, "--")))
    # The index can contain a credential already removed from the working file.
    findings.extend(_diff_findings(git(root, "diff", "--cached", *DIFF, "HEAD", "--")))
    for path in snapshot.untracked:
        file = root / path
        if not file.is_file() or file.resolve() != file:
            continue
        with file.open("rb") as stream:
            binary = b"\0" in stream.peek(8192)[:8192]
            lines = () if binary else enumerate(stream, 1)
            findings.extend(_find(path, lines, env=untracked_env))
    return list(dict.fromkeys(findings))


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
