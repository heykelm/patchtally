import io
import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from patchtally.cli import app
from patchtally.mcp_server import serve_stdio

runner = CliRunner()


def _make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=path)
    subprocess.check_call(["git", "config", "user.email", "t@example.invalid"], cwd=path)
    subprocess.check_call(["git", "config", "user.name", "Test"], cwd=path)
    (path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    (path / "tests").mkdir()
    (path / "tests" / "test_demo.py").write_text("def test_ok(): assert True\n", encoding="utf-8")
    subprocess.check_call(["git", "add", "."], cwd=path)
    subprocess.check_call(["git", "commit", "-qm", "base"], cwd=path)
    (path / ".env.local").write_text("SECRET=abc\n", encoding="utf-8")
    return path


def test_cli_scan_human_and_json(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "repo")

    res_json = runner.invoke(app, ["scan", str(repo), "--json"])
    assert res_json.exit_code == 1  # forbidden .env.local violation
    data = json.loads(res_json.stdout)
    assert data["tokens_used"] == 0
    assert "python" in data["stacks"]
    assert "forbidden: .env.local" in data["scope_violations"]
    assert "PatchTally Guardrails" in data["agent_rules_snippet"]

    res_human = runner.invoke(app, ["scan", str(repo)])
    assert res_human.exit_code == 1
    assert "Scope violations:" in res_human.stdout
    assert "AGENTS.md" in res_human.stdout


def test_mcp_stdio_roundtrip(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path / "mcp-repo")
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "patchtally_scan", "arguments": {"path": str(repo)}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "patchtally_verify",
                "arguments": {"path": str(repo), "claimed_done": True},
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "does_not_exist", "arguments": {}},
        },
    ]
    stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    stdout = io.StringIO()
    serve_stdio(stdin=stdin, stdout=stdout)

    responses = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert len(responses) == 5  # notification produces no response

    # initialize
    assert responses[0]["result"]["serverInfo"]["name"] == "patchtally"
    # tools/list
    tool_names = [t["name"] for t in responses[1]["result"]["tools"]]
    assert tool_names == ["patchtally_scan", "patchtally_verify"]
    # patchtally_scan
    scan_data = json.loads(responses[2]["result"]["content"][0]["text"])
    assert scan_data["tokens_used"] == 0
    assert "forbidden: .env.local" in scan_data["scope_violations"]
    # patchtally_verify with claimed_done=True + .env.local -> FALSE_DONE
    verify_data = json.loads(responses[3]["result"]["content"][0]["text"])
    assert verify_data["status"] == "FALSE_DONE"
    # unknown tool error
    assert "error" in responses[4]
