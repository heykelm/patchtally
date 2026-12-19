"""Zero-dependency stdio MCP server exposing PatchTally scan and verify tools."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from .contract import Task, parse
from .gitstate import capture, git, link_violations, substantive_changes
from .scanner import scan_repository
from .verifier import verdict

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "patchtally", "version": "0.1.0a1"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "patchtally_scan",
        "description": (
            "Zero-token, read-only local Git repository scan. Detects stacks, "
            "test directories, forbidden file violations, noisy untracked folders, "
            "actionable fix commands, and AGENTS.md guardrail rules."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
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
            "using .patchtally.yml (or a provided task file) and report verdict & violations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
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
]


def _run_verify_tool(args: dict[str, Any]) -> dict[str, Any]:
    target = Path(str(args["path"])).resolve(strict=True)
    root = Path(git(target, "rev-parse", "--show-toplevel").decode("utf-8", "replace").strip())
    claimed_done = bool(args.get("claimed_done", False))
    policy_path = root / ".patchtally.yml"
    if policy_path.is_file():
        contract = parse(policy_path.read_text(encoding="utf-8"), benchmark=False)
        ref = str(args.get("base_ref") or (contract.base_sha if isinstance(contract, Task) else contract.base_ref))
        snapshot = capture(root, ref, strict=False)
        eligible = substantive_changes(root, snapshot) if contract.scope.required_changed else None
        issues = contract.scope.violations(snapshot.changed, substantive=eligible)
        issues.extend(link_violations(root, snapshot.changed))
        pending = [c.id for c in contract.checks]
    else:
        scan = scan_repository(root, base_ref=str(args.get("base_ref") or "HEAD"))
        issues = scan.scope_violations
        pending = [c["id"] for c in scan.suggested_checks]
        snapshot = capture(root, str(args.get("base_ref") or "HEAD"), strict=False)

    report = {
        "mode": "repo",
        "claimed_done": claimed_done,
        "violations": issues,
        "pending_checks": pending,
        "changed": snapshot.changed,
        "untracked": snapshot.untracked,
        "checks": [],
    }
    report["status"] = verdict(report, None)
    return report


def handle_request(message: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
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
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "patchtally_scan":
                data = scan_repository(
                    Path(str(args["path"])),
                    base_ref=str(args.get("base_ref") or "HEAD"),
                ).to_dict()
            elif name == "patchtally_verify":
                data = _run_verify_tool(args)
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
                    "content": [{"type": "text", "text": json.dumps(data, indent=2)}],
                    "isError": False,
                },
            }
        except (OSError, ValueError, KeyError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"method not found: {method}"},
    }


def serve_stdio(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    """Serve MCP requests over newline-delimited JSON-RPC stdio."""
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
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()
            continue
        response = handle_request(message)
        if response is not None:
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()
