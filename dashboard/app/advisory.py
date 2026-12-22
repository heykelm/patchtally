"""Read-only, zero-secret advisory triage using locally installed AI CLIs.

Runs ONLY after the deterministic `patchtally scan` finishes.
- Never reads or copies OAuth tokens, cookies, or credential files.
- Runs inside an empty temporary directory so the CLI cannot modify repo files
  or read `.env` / `auth_info` secrets.
- Always returns `source: "ADVISORY"`, never overwriting deterministic verdicts.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

ADVISORY_PROVIDERS: tuple[str, ...] = ("codex", "claude", "agy")

_MAX_SUMMARY_CHARS = 6000


def find_cli_binary(binary: str) -> Optional[str]:
    """Locate a local CLI binary via PATH or standard user/Homebrew bin dirs."""
    found = shutil.which(binary)
    if found:
        return found
    for candidate_dir in (
        Path.home() / ".local" / "bin",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
    ):
        candidate = candidate_dir / binary
        if candidate.is_file() and candidate.stat().st_mode & 0o111:
            return str(candidate)
    return None


def build_advisory_prompt(scan_result: dict, user_prompt: str = "") -> str:
    """Build a strictly sanitized, zero-secret prompt from a scan summary."""
    project_id = scan_result.get("project_id") or "repository"
    branch = scan_result.get("branch") or "HEAD"
    head_sha = (scan_result.get("head_sha") or "")[:7]
    stacks = ", ".join(scan_result.get("stacks") or []) or "unknown"
    tests = ", ".join(scan_result.get("test_paths") or []) or "none detected"
    changed = len(scan_result.get("changed_files") or [])
    untracked = len(scan_result.get("untracked_files") or [])
    violations = scan_result.get("scope_violations") or []
    recs = scan_result.get("recommendations") or []
    grouped = (scan_result.get("grouped_untracked") or [])[:12]

    lines = [
        "You are providing a brief READ-ONLY ADVISORY triage on a deterministic PatchTally Git scan.",
        "Do NOT modify files, run tools, or ask for secret values.",
        "Return at most 5 concise markdown bullet points covering:",
        "1) The highest real risk to check first,",
        "2) The safest cleanup/fix order,",
        "3) One guardrail to add to AGENTS.md / .patchtally.yml,",
        "4) Any caution before deleting or committing files.",
        "",
        f"Project: {project_id} (branch: {branch}, head: {head_sha})",
        f"Stacks: {stacks} | Test paths: {tests}",
        f"Changed files: {changed} | Untracked files: {untracked}",
    ]
    if violations:
        lines.append("Scope violation paths (names only):")
        for v in violations[:15]:
            lines.append(f"- {v}")
    if recs:
        lines.append("Deterministic findings:")
        for r in recs[:15]:
            sev = str(r.get("severity") or "info").upper()
            title = str(r.get("title") or "")
            reason = str(r.get("reason") or "")
            lines.append(f"- [{sev}] {title}: {reason}")
    if grouped:
        lines.append("Top untracked folders/files (counts only):")
        for item in grouped:
            lines.append(f"- {item.get('path')}: {item.get('count')} file(s)")
    cleaned_question = (user_prompt or "").strip()[:1000]
    if cleaned_question:
        lines.extend([
            "",
            "User focus / question:",
            cleaned_question,
        ])
    return "\n".join(lines)


def _command_for(provider: str, binary: str, prompt: str) -> list[str]:
    if provider == "codex":
        return [
            binary,
            "exec",
            "--sandbox",
            "read-only",
            "--ephemeral",
            "--skip-git-repo-check",
            "--color",
            "never",
            prompt,
        ]
    if provider == "claude":
        return [
            binary,
            "-p",
            "--tools",
            "",
            "--permission-mode",
            "plan",
            "--output-format",
            "text",
            prompt,
        ]
    if provider == "agy":
        return [
            binary,
            "-p",
            prompt,
            "--mode",
            "plan",
            "--output-format",
            "text",
            "--disable-slash-commands",
            "--print-timeout",
            "60s",
        ]
    raise ValueError(f"unsupported advisory provider: {provider}")


def run_advisory_triage(
    provider: str,
    scan_result: dict,
    *,
    user_prompt: str = "",
    timeout_s: int = 75,
) -> dict:
    """Invoke a local CLI in strict read-only mode to triage a scan summary."""
    if provider not in ADVISORY_PROVIDERS:
        return {
            "provider": provider,
            "source": "ADVISORY",
            "status": "error",
            "summary": "",
            "error": f"Unsupported advisory provider: {provider}",
            "duration_s": 0.0,
        }
    binary = find_cli_binary(provider)
    if not binary:
        return {
            "provider": provider,
            "source": "ADVISORY",
            "status": "error",
            "summary": "",
            "error": f"Local CLI '{provider}' not found on this machine.",
            "duration_s": 0.0,
        }

    prompt = build_advisory_prompt(scan_result, user_prompt=user_prompt)
    cmd = _command_for(provider, binary, prompt)
    started = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="patchtally-advisory-") as empty_cwd:
            proc = subprocess.run(
                cmd,
                cwd=empty_cwd,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
    except subprocess.TimeoutExpired:
        return {
            "provider": provider,
            "source": "ADVISORY",
            "status": "error",
            "summary": "",
            "error": f"Advisory triage timed out after {timeout_s}s.",
            "duration_s": round(time.monotonic() - started, 2),
        }
    except OSError as exc:
        return {
            "provider": provider,
            "source": "ADVISORY",
            "status": "error",
            "summary": "",
            "error": str(exc),
            "duration_s": round(time.monotonic() - started, 2),
        }

    duration = round(time.monotonic() - started, 2)
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0 or not stdout:
        err_msg = stderr.splitlines()[-1] if stderr else f"CLI exited with code {proc.returncode}"
        return {
            "provider": provider,
            "source": "ADVISORY",
            "status": "error",
            "summary": "",
            "error": err_msg[:400],
            "duration_s": duration,
        }
    return {
        "provider": provider,
        "source": "ADVISORY",
        "status": "ok",
        "summary": stdout[:_MAX_SUMMARY_CHARS],
        "error": None,
        "duration_s": duration,
    }
