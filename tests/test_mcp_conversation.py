import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from patchtally.daemon import load_state
from patchtally.mcp_server import handle_request, serve_stdio


def _repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=path)
    subprocess.check_call(["git", "config", "user.email", "t@example.invalid"], cwd=path)
    subprocess.check_call(["git", "config", "user.name", "Test"], cwd=path)
    (path / "app.py").write_text("print('ok')\n", encoding="utf-8")
    subprocess.check_call(["git", "add", "."], cwd=path)
    subprocess.check_call(["git", "commit", "-qm", "base"], cwd=path)
    return path


class _Buffer:
    def __init__(self) -> None:
        self._lines: list[str] = []
        self._cv = threading.Condition()

    def write(self, text: str) -> int:
        with self._cv:
            for line in text.splitlines():
                if line:
                    self._lines.append(line)
            self._cv.notify_all()
        return len(text)

    def flush(self) -> None:
        return None

    def wait_for(self, predicate, timeout: float = 6.0):
        deadline = time.time() + timeout
        with self._cv:
            while True:
                for line in self._lines:
                    payload = json.loads(line)
                    if predicate(payload):
                        return payload
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise AssertionError(f"timeout waiting for MCP output: {self._lines}")
                self._cv.wait(remaining)


def test_handle_request_records_claim_in_explicit_state_dir(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    state = tmp_path / "state"
    response = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "patchtally_verify",
                "arguments": {"path": str(repo), "claimed_done": True},
            },
        },
        state_dir=state,
    )
    assert response["result"]["isError"] is False
    claims = load_state(state)["claims"]
    assert str(repo.resolve()) in claims
    assert claims[str(repo.resolve())]["claimed_done"] is True


def test_on_demand_mcp_still_lists_scan_and_verify() -> None:
    stdin = __import__("io").StringIO(
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
    )
    stdout = __import__("io").StringIO()
    serve_stdio(stdin=stdin, stdout=stdout)
    payload = json.loads(stdout.getvalue().splitlines()[0])
    names = [tool["name"] for tool in payload["result"]["tools"]]
    assert "patchtally_scan" in names
    assert "patchtally_verify" in names


def test_daemon_pushes_false_done_into_simulated_conversation(tmp_path: Path, monkeypatch) -> None:
    repo = _repo(tmp_path / "repo")
    state = tmp_path / "state"
    monkeypatch.setenv("PATCHTALLY_DAEMON_STATE", str(state))

    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "patchtally_verify",
                "arguments": {"path": str(repo), "claimed_done": True},
            },
        },
    ]
    stdin_r, stdin_w = __import__("os").pipe()
    stdin = open(stdin_r, "r", encoding="utf-8")
    stdout = _Buffer()

    thread = threading.Thread(
        target=serve_stdio,
        kwargs={"stdin": stdin, "stdout": stdout, "daemon": True, "state_dir": state, "interval_s": 0.2},
        daemon=True,
    )
    thread.start()
    with open(stdin_w, "w", encoding="utf-8") as writer:
        for request in requests:
            writer.write(json.dumps(request) + "\n")
            writer.flush()
        init = stdout.wait_for(lambda item: item.get("id") == 1)
        assert init["result"]["capabilities"]["logging"] == {}
        verify = stdout.wait_for(lambda item: item.get("id") == 3)
        verify_data = json.loads(verify["result"]["content"][0]["text"])
        assert verify_data["claimed_done"] is True

        (repo / ".env.local").write_text("SECRET=abc\n", encoding="utf-8")
        pushed = stdout.wait_for(lambda item: item.get("method") == "notifications/message")
        writer.close()

    thread.join(timeout=2)
    stdin.close()

    transcript = [
        {"role": "user", "text": "Finish the task."},
        {"role": "agent", "text": "Done."},
        {"role": "tool", "text": json.dumps(pushed["params"]["data"], separators=(",", ":"))},
    ]
    done_index = next(i for i, turn in enumerate(transcript) if turn["text"] == "Done.")
    verdict_index = next(i for i, turn in enumerate(transcript) if "FALSE_DONE" in turn["text"])
    assert verdict_index > done_index
    assert pushed["params"]["data"]["status"] == "FALSE_DONE"
    assert "success" not in transcript[-1]["text"].lower()
