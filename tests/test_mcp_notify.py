import io

from patchtally.mcp_notify import emit_notification, verdict_notification


def test_verdict_notification_shape() -> None:
    payload = verdict_notification({
        "status": "FALSE_DONE",
        "path": "/tmp/demo",
        "claimed_done": True,
        "reason": "tree changed",
        "secret": "sk_live_should_not_leak",
    })
    assert "id" not in payload
    assert payload["method"] == "notifications/message"
    assert payload["params"]["data"]["status"] == "FALSE_DONE"
    assert "secret" not in payload["params"]["data"]


def test_emit_notification_writes_one_line() -> None:
    stdout = io.StringIO()
    emit_notification(stdout, {"status": "FALSE_DONE", "path": "/tmp/demo", "claimed_done": True})
    lines = stdout.getvalue().splitlines()
    assert len(lines) == 1
    assert "FALSE_DONE" in lines[0]
