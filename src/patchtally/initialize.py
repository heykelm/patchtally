"""Generate a local policy from project metadata without running project code."""
import json
import os
import re
import shlex
import shutil
import stat
import tomllib
from pathlib import Path
from tempfile import NamedTemporaryFile

from .gitstate import git
from .scanner import SKIP_DIRS, _is_placeholder_npm_test, _iter_scan_dirs, _render_suggested_yaml

LOCKFILES = {
    "pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "bun.lock": "bun",
    "bun.lockb": "bun", "package-lock.json": "npm", "npm-shrinkwrap.json": "npm",
}


def _text(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def _package(directory: Path) -> dict:
    try:
        package = json.loads(_text(directory / "package.json") or "{}")
    except json.JSONDecodeError:
        return {}
    return package if isinstance(package, dict) else {}


def _manager(directory: Path, root: Path, package: dict) -> str:
    while True:
        declared = str(package.get("packageManager", "")).split("@")[0]
        if declared in LOCKFILES.values():
            return declared
        for filename, manager in LOCKFILES.items():
            if (directory / filename).is_file():
                return manager
        if directory == root:
            return "npm"
        directory = directory.parent
        package = _package(directory)


def _node_commands(directory: Path, root: Path, manager: str, package: dict):
    scripts = package.get("scripts")
    scripts = scripts if isinstance(scripts, dict) else {}
    for name in ("typecheck", "lint", "build", "test"):
        script = scripts.get(name)
        if isinstance(script, str) and script.strip() and not (
            name == "test" and _is_placeholder_npm_test(script)
        ):
            yield name, [manager, "run", name]
        elif name == "typecheck" and isinstance(scripts.get("tsc"), str) and scripts["tsc"].strip():
            separator = ["--"] if manager == "npm" else []
            yield name, [manager, "run", "tsc", *separator, "--noEmit"]
        elif name == "typecheck" and (directory / "tsconfig.json").is_file():
            # Never ask a package runner to download a missing compiler.
            binary = Path("node_modules/.bin/tsc")
            installed = next((p / binary for p in (directory, root) if (p / binary).is_file()), None)
            if installed:
                yield name, [os.path.relpath(installed, directory), "--noEmit"]
            elif manager == "yarn":
                yield name, ["yarn", "tsc", "--noEmit"]
            elif manager == "pnpm":
                yield name, ["pnpm", "exec", "tsc", "--noEmit"]
            else:
                yield name, [str(binary), "--noEmit"]


def _dependencies(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _dependencies(child)
    elif isinstance(value, list):
        for item in value:
            yield from _dependencies(item)
    elif isinstance(value, str):
        yield value


def _python_commands(directory: Path):
    try:
        project = tomllib.loads(_text(directory / "pyproject.toml"))
    except tomllib.TOMLDecodeError:
        project = {}
    tools = project.get("tool", {})
    dependencies = _text(directory / "requirements.txt").splitlines()
    metadata = project.get("project", {})
    if isinstance(metadata, dict):
        for field in ("dependencies", "optional-dependencies"):
            dependencies.extend(_dependencies(metadata.get(field)))
    dependencies.extend(_dependencies(project.get("dependency-groups")))
    poetry = tools.get("poetry") if isinstance(tools, dict) else None
    if isinstance(poetry, dict):
        for field in ("dependencies", "dev-dependencies", "group"):
            dependencies.extend(_dependencies(poetry.get(field)))
    venv = directory / ".venv/bin"
    python = ".venv/bin/python" if (venv / "python").is_file() else "python"
    if _has_tests(directory):
        yield "pytest", [python, "-m", "pytest"]
    for name, args in (("ruff", ["check", "."]), ("mypy", ["."])):
        local = venv / name
        configured = (
            (isinstance(tools, dict) and name in tools)
            or any((directory / f).is_file() for f in (f"{name}.toml", f".{name}.toml", f"{name}.ini", f".{name}.ini"))
            or any(re.match(rf"(?i)^\s*{name}(?:$|[\s<>=!~\[])", dep) for dep in dependencies)
        )
        if local.is_file():
            yield name, [f".venv/bin/{name}", *args]
        elif configured or shutil.which(name):
            yield name, [name, *args]


def _has_tests(directory: Path) -> bool:
    for folder, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")
                   and not (Path(folder) / d / ".git").exists()]
        if any(f.endswith("_test.py") or (f.startswith("test_") and f.endswith(".py")) for f in files):
            return True
    return False


def generate_policy(root: Path) -> tuple[str, list[str], list[str]]:
    stacks = set()
    checks = []

    for directory in _iter_scan_dirs(root, skip_repos=True):
        rel = directory.relative_to(root).as_posix()
        commands = []
        if (directory / "package.json").is_file():
            package = _package(directory)
            manager = _manager(directory, root, package)
            stacks.add(f"Node ({manager})")
            commands.extend(_node_commands(directory, root, manager, package))
        if any((directory / name).is_file() for name in ("pyproject.toml", "pytest.ini", "requirements.txt")):
            stacks.add("Python")
            commands.extend(_python_commands(directory))
        if (directory / "shopify.theme.toml").is_file() or (
            (directory / "sections").is_dir() and (directory / "layout/theme.liquid").is_file()
        ):
            if shutil.which("shopify"):
                stacks.add("Shopify")
                commands.append(("theme", ["shopify", "theme", "check"]))
            else:
                stacks.add("Shopify (install Shopify CLI for 'shopify theme check')")
        if (directory / "Cargo.toml").is_file():
            stacks.add("Rust")
            commands.append(("cargo", ["cargo", "check"]))
        if (directory / "go.mod").is_file():
            stacks.add("Go")
            commands.append(("go", ["go", "test", "./..."]))
        for name, argv in commands:
            check = {
                "id": name if rel == "." else f"{name}:{rel}",
                "type": "pytest" if name == "pytest" else "exit",
                "argv": argv, "baseline": "candidate_only",
                "timeout_s": 300 if name == "build" else 180,
            }
            if rel != ".":
                check["cwd"] = rel
            checks.append(check)

    if not checks:
        # Keep the legacy pending id for --no-run-checks. This is a real Git check.
        checks.append({"id": "tests", "type": "exit", "argv": ["git", "diff", "--check", "HEAD", "--"],
                       "baseline": "candidate_only", "timeout_s": 30})
    policy = _render_suggested_yaml([".github/workflows/**"], checks)
    summary = [
        (f"{c['cwd']}: " if "cwd" in c else "") + shlex.join(c["argv"]) for c in checks
    ]
    if checks[0]["id"] == "tests":
        summary[0] += " (no project checks)"
    return policy, sorted(stacks), summary


RULE = (
    "Before claiming completion, run `patchtally verify` and review the verdict. <!-- patchtally:start -->\n"
    "If it fails, fix the reported issues and rerun verification. <!-- patchtally:end -->"
)
HOOK = "#!/bin/sh\n# PatchTally pre-push\nexec patchtally verify --human --pre-push\n"


def _replace(path: Path, data: bytes) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Refusing to replace non-regular file: {path}")
    mode = stat.S_IMODE(path.stat().st_mode)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        tmp.chmod(mode)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def save_policy(path: Path, text: str, force: bool) -> bool:
    if force and path.exists():
        _replace(path, text.encode())
    else:
        try:
            with path.open("x", encoding="utf-8") as file:
                file.write(text)
        except FileExistsError:
            return False
    return True


def install_rules(root: Path) -> list[str]:
    cursor = root / ".cursor/rules"
    if cursor.parent.is_symlink() or cursor.is_symlink():
        raise ValueError("Refusing to follow symlinked Cursor rules")
    paths = []
    claude = root / "CLAUDE.md"
    if claude.exists() or claude.is_symlink() or not cursor.parent.exists():
        paths.append(claude)
    if cursor.parent.exists():
        cursor.mkdir(exist_ok=True)
        paths.append(cursor / "patchtally.mdc")
    for path in paths:
        prefix = "---\nalwaysApply: true\n---\n" if path.suffix == ".mdc" else ""
        if not path.exists():
            with path.open("x", encoding="utf-8") as f:
                f.write(prefix + RULE + "\n")
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Refusing to edit {path}")
        original = path.read_bytes()
        newline = b"\r\n" if b"\r\n" in original else b"\n"
        rule = RULE.encode().replace(b"\n", newline)
        if b"<!-- patchtally:" in original:
            pattern = rb"(?m)^[^\n]*<!-- patchtally:start -->\r?\n[^\n]*<!-- patchtally:end -->(?=\r?$)"
            updated, count = re.subn(pattern, rule, original)
            if count != 1:
                raise ValueError(f"Ambiguous PatchTally rule in {path}")
        else:
            separator = newline if original and not original.endswith(b"\n") else b""
            updated = original + separator + rule + newline
        if updated != original:
            _replace(path, updated)
    return [p.relative_to(root).as_posix() for p in paths]


def install_hook(root: Path) -> str:
    raw = git(root, "rev-parse", "--path-format=absolute", "--git-path", "hooks/pre-push")
    path = Path(os.fsdecode(raw.rstrip(b"\n")))
    if path.is_symlink() or path.exists():
        return "Kept existing pre-push hook"
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    git_dir = Path(os.fsdecode(common.rstrip(b"\n")))
    if not (path.resolve().is_relative_to(root) or path.resolve().is_relative_to(git_dir)):
        raise ValueError("Refusing to install a shared pre-push hook outside this repository")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        file.write(HOOK)
    path.chmod(0o755)
    return "Installed pre-push hook"
