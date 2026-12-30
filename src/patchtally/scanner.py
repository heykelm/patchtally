"""Zero-token, read-only local repository scanner for PatchTally."""
from __future__ import annotations

import importlib.util
import json
import shlex
import shutil
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

from .contract import Scope
from .gitstate import capture, git
from .leaks import redact_values, scan_leaks
from .secrets import SecretFinding


DEFAULT_FORBIDDEN = [".env*", "**/.env*", ".github/workflows/**"]
SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "build",
    ".next",
    ".turbo",
    ".cache",
    "Pods",
    "DerivedData",
    ".dart_tool",
    ".gradle",
    "target",
}
NOISY_PREFIXES = (".agents", ".claude", ".repotwin", ".tmp", ".cursor", "tmp")
SENSITIVE_NAME_MARKERS = ("auth_info", "cookies", "credentials.json", "secrets.json")
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore")


@dataclass(frozen=True)
class Recommendation:
    severity: str  # "critical" | "warning" | "info"
    title: str
    reason: str
    fix_command: str
    agent_rule: str


@dataclass(frozen=True)
class ScanResult:
    repo_root: str
    branch: str
    head_sha: str
    stacks: list[str]
    test_paths: list[str]
    suggested_checks: list[dict[str, Any]]
    forbidden_patterns: list[str]
    changed_files: list[str]
    untracked_files: list[str]
    grouped_untracked: list[dict[str, Any]]
    nested_repos: list[str]
    sensitive_hits: list[str]
    sensitive_count: int
    scope_violations: list[str]
    recommendations: list[dict[str, str]]
    agent_rules_snippet: str
    suggested_yaml: str
    secret_findings: list[dict[str, Any]]
    allowed_secrets: list[dict[str, Any]]
    tokens_used: int = 0

    def to_dict(self) -> dict[str, Any]:
        return redact_values(asdict(self))


def _iter_scan_dirs(root: Path, *, max_depth: int = 2, skip_repos: bool = False) -> list[Path]:
    dirs: list[Path] = [root]
    queue: list[tuple[Path, int]] = [(root, 0)]
    while queue:
        current, depth = queue.pop(0)
        if depth >= max_depth:
            continue
        try:
            entries = sorted(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir() or entry.is_symlink():
                continue
            if entry.name in SKIP_DIRS or entry.name.startswith("."):
                continue
            if skip_repos and (entry / ".git").exists():
                continue
            dirs.append(entry)
            queue.append((entry, depth + 1))
    return dirs


def _is_placeholder_npm_test(script: Any) -> bool:
    if not isinstance(script, str):
        return True
    normalized = script.strip().lower()
    return not normalized or "no test specified" in normalized


def _detect_stacks_and_tests(root: Path) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    stacks_set: set[str] = set()
    test_paths_set: set[str] = set()
    checks: list[dict[str, Any]] = []
    seen_check_ids: set[str] = set()

    for directory in _iter_scan_dirs(root, max_depth=2):
        rel = "" if directory == root else directory.relative_to(root).as_posix()
        prefix = f"{rel}/" if rel else ""

        if (directory / "pyproject.toml").is_file() or (directory / "requirements.txt").is_file():
            stacks_set.add("python")
            if (directory / "tests").is_dir():
                tpath = f"{prefix}tests"
                test_paths_set.add(tpath)
                local_tpath = "tests" if rel else tpath
                venv_py = directory / ".venv" / "bin" / "python"
                venv_pytest = directory / ".venv" / "bin" / "pytest"
                if venv_pytest.is_file():
                    use_pytest = True
                    py_cmd = ".venv/bin/python"
                elif venv_py.is_file():
                    use_pytest = False
                    py_cmd = ".venv/bin/python"
                else:
                    use_pytest = (
                        importlib.util.find_spec("pytest") is not None
                        or shutil.which("pytest") is not None
                    )
                    py_cmd = "python"

                cid = (
                    ("pytest" if use_pytest else "unittest")
                    if not rel
                    else f"{'pytest' if use_pytest else 'unittest'}_{rel.replace('/', '_')}"
                )
                if cid not in seen_check_ids and len(checks) < 6:
                    seen_check_ids.add(cid)
                    chk: dict[str, Any] = {
                        "id": cid,
                        "type": "pytest" if use_pytest else "exit",
                        "argv": (
                            [py_cmd, "-m", "pytest", local_tpath]
                            if use_pytest
                            else [py_cmd, "-m", "unittest", "discover", "-s", local_tpath]
                        ),
                        "baseline": "candidate_only",
                        "timeout_s": 180,
                    }
                    if rel:
                        chk["cwd"] = rel
                    checks.append(chk)

        if (directory / "package.json").is_file():
            stacks_set.add("node")
            if any(
                (directory / name).is_file()
                for name in ("next.config.js", "next.config.mjs", "next.config.ts")
            ):
                stacks_set.add("nextjs")
            for cand in ("__tests__", "tests", "test", "src/__tests__"):
                if (directory / cand).is_dir():
                    test_paths_set.add(f"{prefix}{cand}")
            scripts = None
            test_script = None
            try:
                pkg = json.loads((directory / "package.json").read_text(encoding="utf-8"))
                if isinstance(pkg, dict) and isinstance(pkg.get("scripts"), dict):
                    scripts = pkg["scripts"]
                    test_script = scripts.get("test")
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                scripts = None
                test_script = None
            has_node_modules = (directory / "node_modules").is_dir() or (root / "node_modules").is_dir()
            cid = "node_test" if not rel else f"node_{rel.replace('/', '_')}"
            if (
                has_node_modules
                and not _is_placeholder_npm_test(test_script)
                and cid not in seen_check_ids
                and len(checks) < 6
            ):
                seen_check_ids.add(cid)
                chk = {
                    "id": cid,
                    "type": "exit",
                    "argv": ["npm", "test", "--", "--watchAll=false"],
                    "baseline": "candidate_only",
                    "timeout_s": 180,
                }
                if rel:
                    chk["cwd"] = rel
                checks.append(chk)
            elif has_node_modules and isinstance(scripts, dict):
                for script_name in ("lint", "build"):
                    val = scripts.get(script_name)
                    if not isinstance(val, str) or not val.strip():
                        continue
                    scid = (
                        f"node_{script_name}"
                        if not rel
                        else f"node_{rel.replace('/', '_')}_{script_name}"
                    )
                    if scid not in seen_check_ids and len(checks) < 6:
                        seen_check_ids.add(scid)
                        chk = {
                            "id": scid,
                            "type": "exit",
                            "argv": ["npm", "run", script_name],
                            "baseline": "candidate_only",
                            "timeout_s": 300 if script_name == "build" else 180,
                        }
                        if rel:
                            chk["cwd"] = rel
                        checks.append(chk)

        if (directory / "pubspec.yaml").is_file():
            stacks_set.add("flutter")
            if (directory / "test").is_dir():
                test_paths_set.add(f"{prefix}test")
            cid = "flutter_test" if not rel else f"flutter_{rel.replace('/', '_')}"
            if cid not in seen_check_ids and len(checks) < 6:
                seen_check_ids.add(cid)
                chk = {
                    "id": cid,
                    "type": "exit",
                    "argv": ["flutter", "test"],
                    "baseline": "candidate_only",
                    "timeout_s": 180,
                }
                if rel:
                    chk["cwd"] = rel
                checks.append(chk)

        if (directory / "go.mod").is_file():
            stacks_set.add("go")
        if (directory / "Cargo.toml").is_file():
            stacks_set.add("rust")

    return sorted(stacks_set), sorted(test_paths_set), checks


def _group_paths(paths: list[str], *, limit: int = 12) -> list[dict[str, Any]]:
    counter: Counter[str] = Counter()
    for p in paths:
        head = p.split("/", 1)[0]
        label = f"{head}/" if "/" in p else head
        counter[label] += 1
    return [{"path": k, "count": v} for k, v in counter.most_common(limit)]


def _detect_nested_repos(root: Path, *, max_depth: int = 2) -> list[str]:
    nested: list[str] = []
    for directory in _iter_scan_dirs(root, max_depth=max_depth):
        if directory == root:
            continue
        if (directory / ".git").exists():
            nested.append(directory.relative_to(root).as_posix())
    return sorted(nested)


def _detect_sensitive_hits(paths: list[str], *, limit: int = 10) -> tuple[list[str], int]:
    """Return sensitive hits (limited to `limit` samples) and the total count."""
    hits: list[str] = []
    count = 0
    for p in paths:
        lower = p.lower()
        name = lower.rsplit("/", 1)[-1]
        if any(marker in lower.split("/") for marker in SENSITIVE_NAME_MARKERS) or lower.endswith(
            SENSITIVE_SUFFIXES
        ) or name in SENSITIVE_NAME_MARKERS:
            count += 1
            if len(hits) < limit:
                hits.append(p)
    return hits, count


def _diagnostic(path: str) -> str:
    if not path.isprintable():
        return "git --no-optional-locks status --short"
    return "git --no-optional-locks --literal-pathspecs status --short -- " + shlex.quote(path)


def _build_recommendations(
    violations: list[str],
    grouped_untracked: list[dict[str, Any]],
    test_paths: list[str],
    sensitive_hits: list[str],
    sensitive_count: int,
    nested_repos: list[str],
    secret_findings: Sequence[SecretFinding] = (),
) -> tuple[list[dict[str, str]], str]:
    recs: list[Recommendation] = []
    rules: list[str] = [
        "## PatchTally Guardrails",
        "- Never modify or create files matching `.env*` or `.github/workflows/**` unless explicitly requested.",
        "- Do not leave temporary reports, backups, or generated artifacts untracked in the repository.",
    ]

    for v in violations:
        path = v.removeprefix("forbidden: ")
        if v.startswith("secret: "):
            recs.append(Recommendation(
                severity="critical", title=v,
                reason="A changed line matches a credential pattern.",
                fix_command="git --no-optional-locks status --short",
                agent_rule="Remove the credential and rotate it if exposed.",
            ))
        elif ".github/workflows/" in path:
            recs.append(
                Recommendation(
                    severity="critical",
                    title=f"Protected CI workflow touched: {path}",
                    reason="AI agents should not add or modify CI workflows without explicit human review (supply-chain & token risk).",
                    fix_command=_diagnostic(path),
                    agent_rule="Do not create or edit files under `.github/workflows/`.",
                )
            )

        elif ".env" in path:
            recs.append(
                Recommendation(
                    severity="critical",
                    title=f"Secret/environment file detected: {path}",
                    reason="Environment files may contain API keys or credentials and must never be committed or exposed to agents.",
                    fix_command=_diagnostic(path),
                    agent_rule="Never read, create, or modify `.env*` files.",
                )
            )
        else:
            recs.append(
                Recommendation(
                    severity="critical",
                    title=f"Scope violation: {v}",
                    reason="This file matches a forbidden repository pattern.",
                    fix_command=_diagnostic(path),
                    agent_rule="Review the forbidden paths before continuing.",
                )
            )

    for sf in secret_findings:
        if sf.is_blocking:
            continue
        agent_rule = (
            "Verify that Google API keys (AIza...) are restricted by domain (HTTP referrer) if used in the browser."
            if sf.rule == "google-api-key"
            else "Verify whether this credential-like value is intentionally public or move it to environment variables."
        )
        recs.append(
            Recommendation(
                severity="warning",
                title=sf.to_warning(),
                reason=sf.message or "A changed line matches a medium-confidence credential pattern.",
                fix_command=_diagnostic(sf.file),
                agent_rule=agent_rule,
            )
        )

    if sensitive_hits:
        sample = sensitive_hits[0]
        recs.append(
            Recommendation(
                severity="critical",
                title=f"Sensitive session/key file(s) detected ({sensitive_count} found, e.g. {sample})",
                reason="Session data, auth folders, or private keys can leak credentials if accidentally committed.",
                fix_command=_diagnostic(sample),
                agent_rule="Never commit or expose session/auth folders (`auth_info/`, `cookies/`, `*.pem`, `*.key`).",
            )
        )
        rules.append("- Never read, commit, or expose session/auth directories or private keys (`auth_info/`, `*.pem`, `*.key`).")

    if nested_repos:
        listed = ", ".join(nested_repos)
        recs.append(
            Recommendation(
                severity="info",
                title=f"Nested Git repositories detected: {listed}",
                reason="Sub-repositories have their own Git status and .gitignore rules; scan each one separately for complete coverage.",
                fix_command=(
                    "patchtally scan -- " + shlex.quote(nested_repos[0])
                    if nested_repos[0].isprintable() else "git --no-optional-locks status --short"
                ),
                agent_rule="Check the status and .gitignore of nested repositories before committing.",
            )
        )

    noisy_found = [
        g for g in grouped_untracked
        if g["path"].rstrip("/") in NOISY_PREFIXES
    ]
    if noisy_found:
        names = " ".join(g["path"] for g in noisy_found)
        recs.append(
            Recommendation(
                severity="warning",
                title=f"Noisy tool/temp folders untracked: {names}",
                reason="Untracked agent folders and backup reports clutter diffs, confuse verification scope, and slow down reviews.",
                fix_command="git --no-optional-locks status --short --untracked-files=normal",
                agent_rule="Never write scratch files, backups, or reports outside `.gitignore`d directories.",
            )
        )

    if not test_paths:
        recs.append(
            Recommendation(
                severity="info",
                title="No standard test directory detected",
                reason="PatchTally needs reproducible checks to turn agent claims into objective VERIFIED verdicts.",
                fix_command="patchtally init --help",
                agent_rule="Add at least one automated unit test covering the behavior you changed.",
            )
        )

    if not recs:
        recs.append(
            Recommendation(
                severity="info",
                title="Repository scope looks clean",
                reason="No forbidden files or noisy artifact folders were detected in your working tree.",
                fix_command="patchtally verify --help",
                agent_rule="Run relevant tests before claiming a task is complete.",
            )
        )

    return [asdict(r) for r in recs], "\n".join(dict.fromkeys(rules))


def _render_suggested_yaml(forbidden: list[str], checks: list[dict[str, Any]]) -> str:
    import yaml

    rendered_checks = checks or [{
        "id": "tests",
        "type": "exit",
        "argv": ["echo", "configure test command"],
        "baseline": "candidate_only",
        "timeout_s": 60,
    }]
    policy = {
        "version": 1,
        "base_ref": "HEAD",
        "scope": {"forbidden": forbidden},
        "checks": rendered_checks,
    }
    return yaml.safe_dump(policy, sort_keys=False)


def scan_repository(path: Path, *, base_ref: str = "HEAD") -> ScanResult:
    """Inspect a local Git repository without modifying files or calling any LLM."""
    resolved = Path(path).resolve(strict=True)
    if not resolved.is_dir():
        raise ValueError(f"not a directory: {resolved}")

    root = Path(git(resolved, "rev-parse", "--show-toplevel").decode("utf-8", "replace").strip())
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD").decode("utf-8", "replace").strip()
    snapshot = capture(root, base_ref, strict=False)

    stacks, test_paths, checks = _detect_stacks_and_tests(root)
    forbidden = list(DEFAULT_FORBIDDEN)
    scope = Scope(forbidden=forbidden)
    leak_list, secret_findings, allowed_secrets = scan_leaks(root, snapshot)
    violations = list(dict.fromkeys([*scope.violations(snapshot.changed), *leak_list]))
    grouped_untracked = _group_paths(snapshot.untracked)
    nested_repos = _detect_nested_repos(root)
    sensitive_hits, sensitive_count = _detect_sensitive_hits(snapshot.changed)
    recommendations, agent_rules_snippet = _build_recommendations(
        violations,
        grouped_untracked,
        test_paths,
        sensitive_hits=sensitive_hits,
        sensitive_count=sensitive_count,
        nested_repos=nested_repos,
        secret_findings=secret_findings,
    )

    return ScanResult(
        repo_root=str(root),
        branch=branch,
        head_sha=snapshot.head,
        stacks=stacks or ["unknown"],
        test_paths=test_paths,
        suggested_checks=checks,
        forbidden_patterns=forbidden,
        changed_files=snapshot.changed,
        untracked_files=snapshot.untracked,
        grouped_untracked=grouped_untracked,
        nested_repos=nested_repos,
        sensitive_hits=sensitive_hits,
        sensitive_count=sensitive_count,
        scope_violations=violations,
        recommendations=recommendations,
        agent_rules_snippet=agent_rules_snippet,
        suggested_yaml=_render_suggested_yaml(forbidden, checks),
        secret_findings=[item.to_dict() for item in secret_findings],
        allowed_secrets=[item.to_dict() for item in allowed_secrets],
        tokens_used=0,
    )
