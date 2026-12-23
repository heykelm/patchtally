"""Path traversal protection and safe subprocess execution without shell=True."""
from __future__ import annotations

import os
import signal
import subprocess
import time
from contextlib import suppress
from tempfile import TemporaryDirectory
from typing import Callable
from pathlib import Path
from typing import Sequence


def resolve_within_base(base: Path, target: str) -> Path:
    """Resolve `target` under `base`, rejecting path traversal and symlinks escaping base."""
    if "\\" in target or ".." in target.split("/"):
        raise ValueError("path traversal detected")
    base_resolved = base.resolve()
    candidate = (base_resolved / target).resolve()
    if not candidate.is_relative_to(base_resolved):
        raise ValueError("target path escapes allowed base directory")
    return candidate


def run_safe_subprocess(
    argv: Sequence[str], *, cwd: Path, timeout_s: float,
    check_active: Callable[[], None] = lambda: None,
    credential: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a bounded POSIX process group with an ephemeral CLI profile."""
    if not argv or timeout_s <= 0:
        raise ValueError("invalid command or timeout")
    if credential not in (None, "GEMINI_API_KEY", "OPENAI_API_KEY"):
        raise ValueError("unsupported provider credential")
    deadline = time.monotonic() + timeout_s
    with TemporaryDirectory(prefix="patchtally-cli-") as home:
        env = {"HOME": home, "TMPDIR": home, "LANG": "C.UTF-8",
               "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}
        if credential and os.environ.get(credential):
            env[credential] = os.environ[credential]
        check_active()
        proc = subprocess.Popen(
            list(argv), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            start_new_session=True,
        )
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout_s)
                try:
                    stdout, stderr = proc.communicate(timeout=min(left, 0.25))
                    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
                except subprocess.TimeoutExpired:
                    check_active()
        finally:
            # Descendants may keep running after the CLI exits or closes its pipes.
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            proc.stdout.close()
            proc.stderr.close()
