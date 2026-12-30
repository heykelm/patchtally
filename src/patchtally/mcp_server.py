"""Zero-dependency stdio MCP server exposing PatchTally scan and verify tools."""
from __future__ import annotations

import json
import sys
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from typing import Any, TextIO

import yaml

from .contract import Scope, Task, parse
from .daemon import default_state_dir, fingerprint_repo, record_claim, run_daemon
from .gitstate import capture, git, link_violations, substantive_changes, summarize_untracked_warnings
from .leaks import redact_values, scan_leaks, secret_warnings
from .mcp_measure import MEASURE_TOOL, run_measure
from .mcp_notify import emit_notification, write_jsonrpc
from .scanner import DEFAULT_FORBIDDEN, scan_repository
from .verifier import verdict

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "patchtally", "version": version("patchtally")}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "patchtally_scan",
        "description": (
            "Zero-token, read-only local Git repository scan. Detects stacks, "
            "test directories, forbidden file violations, noisy untracked folders, "
            "and sensitive filenames. Returns counts by default."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "full": {"type": "boolean", "default": False,
                         "description": "Include local paths and potentially sensitive filenames."},
                "path": {
                    "type": "string",
                    "description": "Absolute or relative path to the Git repository.",
                },
                "base_ref": {
                    "type": "string",
                    "description": "Git base ref to compare against (default: HEAD).",
                },
            },
            "required": ["path"],
        },
    },
    {
        "name": "patchtally_verify",
        "description": (
            "Run read-only PatchTally scope verification on a local Git repository "
            "using .patchtally.yml or scan defaults. Does not execute tests."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "full": {"type": "boolean", "default": False,
                         "description": "Include local paths and potentially sensitive filenames."},
                "path": {
                    "type": "string",
                    "description": "Path to the Git repository.",
                },
                "claimed_done": {
                    "type": "boolean",
                    "description": "Whether the agent is claiming the task is complete.",
                },
                "base_ref": {
                    "type": "string",
                    "description": "Optional override for Git base ref.",
                },
            },
            "required": ["path"],
        },
    },
    MEASURE_TOOL,
]


def _run_verify_tool(args: dict[str, Any]) -> dict[str, Any]:
    target = Path(str(args["path"])).resolve(strict=True)
    root = Path(git(target, "rev-parse", "--show-toplevel").decode("utf-8", "replace").strip())
    claimed_done = bool(args.get("claimed_done", False))
    explicit_ref = args.get("base_ref")
    policy_path = root / ".patchtally.yml"
    if policy_path.is_symlink():
        raise ValueError("invalid policy")

    if policy_path.is_file():
        contract = parse(policy_path.read_text(encoding="utf-8"), benchmark=False)
        ref = str(explicit_ref or (contract.base_sha if isinstance(contract, Task) else contract.base_ref))
        snapshot = capture(root, ref, strict=False)
        scope = contract.scope
        active_untracked = [p for p in snapshot.untracked if not scope.is_ignored(p)]
        separate_untracked = bool(explicit_ref and str(explicit_ref) != "HEAD") or (
            isinstance(contract, Task) or ref != "HEAD"
        )
        scope_targets = snapshot.tracked if separate_untracked else snapshot.changed
        eligible = substantive_changes(root, snapshot) if scope.required_changed else None
        if eligible is not None and separate_untracked:
            eligible = [p for p in eligible if p in set(snapshot.tracked)]
        issues = scope.violations(scope_targets, substantive=eligible)
        issues.extend(link_violations(root, [p for p in scope_targets if not scope.is_ignored(p)]))
        warnings = summarize_untracked_warnings(active_untracked) if separate_untracked else []
        untracked_warning_count = len(active_untracked) if separate_untracked else 0
        required = [c.id for c in contract.required_checks(scope_targets)]
    else:
        ref = str(explicit_ref or "HEAD")
        scan = scan_repository(root, base_ref=ref)
        snapshot = capture(root, ref, strict=False)
        separate_untracked = bool(explicit_ref and str(explicit_ref) != "HEAD")
        scope = Scope(forbidden=list(DEFAULT_FORBIDDEN))
        scope_targets = snapshot.tracked if separate_untracked else snapshot.changed
        issues = scope.violations(scope_targets)
        issues.extend(link_violations(root, scope_targets))
        warnings = summarize_untracked_warnings(snapshot.untracked) if separate_untracked else []
        untracked_warning_count = len(snapshot.untracked) if separate_untracked else 0
        required = [c["id"] for c in scan.suggested_checks]

    leaks, secret_findings, allowed_secrets = scan_leaks(root, snapshot, untracked_env=not separate_untracked)
    issues = list(dict.fromkeys([*issues, *leaks]))
    warnings = [*warnings, *secret_warnings(secret_findings)]
    report = {
        "mode": "repo",
        "claimed_done": claimed_done,
        "violations": issues,
        "warnings": warnings,
        "untracked_warning_count": untracked_warning_count,
        "secret_findings": [item.to_dict() for item in secret_findings],
        "allowed_secrets": [item.to_dict() for item in allowed_secrets],
        "required_checks": required,
        "pending_checks": required,
        "changed": snapshot.changed,
        "tracked_changed": snapshot.tracked,
        "untracked": snapshot.untracked,
        "checks": [],
    }
    report["status"] = verdict(report, None)
    return report


def handle_request(message: dict[str, Any], state_dir: Path | None = None) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    if msg_id is None:
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}, "logging": {}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        if not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": "invalid params"}}
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name in ("patchtally_scan", "patchtally_verify"):
                if not isinstance(args, dict) or not isinstance(args.get("path"), str) or not args["path"]:
                    raise ValueError
                if not isinstance(args.get("base_ref", "HEAD"), str):
                    raise ValueError
                if any(type(args.get(k, False)) is not bool for k in ("full", "claimed_done")):
                    raise ValueError
            if name == "patchtally_measure":
                if not isinstance(args, dict):
                    raise ValueError
                data = run_measure(args)
            elif name == "patchtally_scan":
                scan = scan_repository(
                    Path(str(args["path"])),
                    base_ref=str(args.get("base_ref") or "HEAD"),
                )
                data = scan.to_dict() if args.get("full") else {
                    "stacks": scan.stacks,
                    "changed_count": len(scan.changed_files),
                    "untracked_count": len(scan.untracked_files),
                    "scope_violation_count": len(scan.scope_violations),
                    "sensitive_count": scan.sensitive_count,
                    "secret_count": len(scan.secret_findings),
                    "allowed_secret_count": len(scan.allowed_secrets),
                    "nested_repo_count": len(scan.nested_repos),
                    "test_path_count": len(scan.test_paths),
                    "recommendations": dict(Counter(r["severity"] for r in scan.recommendations)),
                    "tokens_used": scan.tokens_used,
                }
            elif name == "patchtally_verify":
                report = _run_verify_tool(args)
                if state_dir is not None:
                    record_claim(
                        state_dir,
                        Path(str(args["path"])),
                        claimed_done=bool(args.get("claimed_done", False)),
                        status=str(report["status"]),
                        fingerprint=fingerprint_repo(Path(str(args["path"]))),
                    )
                data = report if args.get("full") else {
                    "status": report["status"],
                    "claimed_done": report["claimed_done"],
                    "changed_count": len(report["changed"]),
                    "untracked_count": len(report["untracked"]),
                    "scope_violation_count": len(report["violations"]),
                    "secret_count": len(report.get("secret_findings", [])),
                    "allowed_secret_count": len(report.get("allowed_secrets", [])),
                    "untracked_warning_count": report.get("untracked_warning_count", len(report.get("warnings", []))),
                    "pending_check_count": len(report["pending_checks"]),
                    "pending_checks": report["pending_checks"],
                    "required_checks": report["required_checks"],
                    "checks_run": len(report["checks"]),
                    "checks_passed": sum(1 for c in report["checks"] if c["status"] == "PASS"),
                    "failed_checks": report.get("failed_checks", []),
                    "check_errors": {
                        c["id"]: c["output_excerpt"]
                        for c in report["checks"]
                        if c.get("output_excerpt")
                    },
                }
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": f"unknown tool: {name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(redact_values(data), separators=(",", ":"))}],
                    "isError": False,
                },
            }
        except (OSError, ValueError, KeyError, yaml.YAMLError):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": "Check the arguments, repository, Git reference and policy."}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"method not found: {method}"},
    }


def serve_stdio(
    stdin: TextIO = sys.stdin,
    stdout: TextIO = sys.stdout,
    *,
    daemon: bool = False,
    state_dir: Path | None = None,
    interval_s: float = 0.4,
) -> None:
    """Serve MCP requests over newline-delimited JSON-RPC stdio.

    The default mode stays request/response only. Daemon mode additionally
    watches claimed repositories and pushes verdict notifications in-session.
    """
    stop_event = None
    watcher = None
    active_state: Path | None = None
    if daemon:
        import threading

        active_state = Path(state_dir) if state_dir is not None else default_state_dir()
        active_state.mkdir(parents=True, exist_ok=True)
        stop_event = threading.Event()

        def _push(event: dict) -> None:
            emit_notification(stdout, event)

        watcher = threading.Thread(
            target=run_daemon,
            kwargs={
                "state_dir": active_state,
                "interval_s": interval_s,
                "on_event": _push,
                "stop_event": stop_event,
            },
            name="patchtally-mcp-daemon",
            daemon=True,
        )
        watcher.start()

    try:
        for raw_line in stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "parse error"},
                }
                write_jsonrpc(stdout, resp)
                continue
            response = handle_request(message, state_dir=active_state)
            if response is not None:
                write_jsonrpc(stdout, response)
    finally:
        if stop_event is not None:
            stop_event.set()
        if watcher is not None:
            watcher.join(timeout=1.0)
