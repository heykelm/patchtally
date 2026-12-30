"""In-session MCP notifications for pushed PatchTally verdicts."""
from __future__ import annotations

import json
import threading
from typing import Any, TextIO

from .leaks import redact_values

STDOUT_LOCK = threading.Lock()
SAFE_KEYS = ("type", "status", "path", "claimed_done", "reason", "previous_status", "fingerprint")


def verdict_notification(event: dict[str, Any]) -> dict[str, Any]:
    """Build a JSON-RPC notification with no request id."""
    data = {key: event[key] for key in SAFE_KEYS if key in event}
    data.setdefault("type", "verdict")
    data = redact_values(data)
    level = "warning" if data.get("status") in {"FALSE_DONE", "REGRESSION", "PARTIAL", "STALE_CLAIM"} else "info"
    return {
        "jsonrpc": "2.0",
        "method": "notifications/message",
        "params": {"level": level, "logger": "patchtally", "data": data},
    }


def write_jsonrpc(stdout: TextIO, payload: dict[str, Any]) -> None:
    """Write one compact JSON-RPC line while holding the shared stdout lock."""
    line = json.dumps(payload, separators=(",", ":"))
    with STDOUT_LOCK:
        stdout.write(line + "\n")
        stdout.flush()


def emit_notification(stdout: TextIO, event: dict[str, Any]) -> dict[str, Any]:
    """Emit one verdict notification into the active MCP session."""
    payload = verdict_notification(event)
    write_jsonrpc(stdout, payload)
    return payload
