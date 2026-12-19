"""Read the candidate without staging or modifying the user's files."""
import os
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path


def git(root: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "--no-optional-locks", *args], cwd=root,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if proc.returncode:
        raise ValueError(f"Git {args[0]} failed: check repository, HEAD and base reference")
    return proc.stdout


def repo_root(start: Path | None = None) -> Path:
    return Path(os.fsdecode(git(start or Path.cwd(), "rev-parse", "--show-toplevel").rstrip(b"\n")))


@dataclass(frozen=True)
class Snapshot:
    base: str
    head: str
    changed: list[str]
    untracked: list[str]
    tracked: list[str] = field(default_factory=list)


def capture(root: Path, ref: str, *, strict: bool = False) -> Snapshot:
    root = repo_root(root)
    head = git(root, "rev-parse", "--verify", "HEAD").decode().strip()
    target = git(root, "rev-parse", "--verify", "--end-of-options",
                 ref + "^{commit}").decode().strip()
    bases = git(root, "merge-base", "--all", target, head).decode().splitlines()
    if len(bases) != 1 or (strict and target != bases[0]):
        raise ValueError("ambiguous or unrelated base")
    if git(root, "ls-files", "-u", "-z"):
        raise ValueError("unresolved Git conflicts")
    # Disabling rename detection exposes both paths to the scope checks.
    diff = git(root, "diff", "--no-ext-diff", "--no-renames", "--name-only",
               "-z", bases[0], "--")
    others = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    untracked = sorted(os.fsdecode(p) for p in others.split(b"\0") if p)
    paths = {os.fsdecode(p) for p in diff.split(b"\0") if p}
    tracked = sorted(paths)
    return Snapshot(bases[0], head, sorted(paths.union(untracked)), untracked, tracked)


def link_violations(root: Path, changed: list[str]) -> list[str]:
    issues = []
    for path in changed:
        link = root / path
        if not link.is_symlink():
            continue
        try:
            target = link.resolve()
        except (OSError, RuntimeError):
            issues.append(f"unresolvable symlink: {path}")
        else:
            if not target.is_relative_to(root):
                issues.append(f"external symlink: {path}")
    return issues


def substantive_changes(root: Path, snapshot: Snapshot) -> list[str]:
    blobs = {}
    for entry in git(root, "ls-tree", "-rz", snapshot.base).split(b"\0"):
        if entry:
            meta, name = entry.split(b"\t", 1)
            mode, _, oid = meta.split()
            if mode in (b"100644", b"100755"):
                blobs[os.fsdecode(name)] = oid.decode()
    paths = []
    for path in snapshot.changed:
        file = root / path
        if not file.is_file() or file.resolve() != file:
            continue
        before = git(root, "cat-file", "blob", blobs[path]) if path in blobs else b""
        after = file.read_bytes()
        if before.split() != after.split():
            paths.append(path)
    return paths


def summarize_untracked_warnings(untracked: list[str], *, limit: int = 20) -> list[str]:
    """Group untracked paths by top-level directory and cap the returned warnings."""
    if not untracked:
        return []
    counts: Counter[str] = Counter()
    for path in untracked:
        head = path.split("/", 1)[0]
        label = f"{head}/" if "/" in path else head
        counts[label] += 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]
    warnings: list[str] = []
    for label, count in ordered:
        if label.endswith("/"):
            unit = "file" if count == 1 else "files"
            warnings.append(f"untracked: {label} ({count} {unit})")
        else:
            warnings.append(f"untracked: {label}")
    return warnings
