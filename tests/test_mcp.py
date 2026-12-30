import io
import json
import subprocess
from importlib.metadata import version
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
    assert responses[0]["result"]["serverInfo"] == {"name": "patchtally", "version": version("patchtally")}
    assert responses[0]["result"]["capabilities"] == {"tools": {}, "logging": {}}
    # tools/list
    tool_names = [t["name"] for t in responses[1]["result"]["tools"]]
    assert tool_names == ["patchtally_scan", "patchtally_verify", "patchtally_measure"]
    # patchtally_scan
    scan_data = json.loads(responses[2]["result"]["content"][0]["text"])
    assert scan_data["tokens_used"] == 0
    assert scan_data["scope_violation_count"] == 1
    # patchtally_verify with claimed_done=True + .env.local -> FALSE_DONE
    verify_data = json.loads(responses[3]["result"]["content"][0]["text"])
    assert verify_data["status"] == "FALSE_DONE"
    # unknown tool error
    assert "error" in responses[4]


def test_mcp_compact_and_full(tmp_path):
    from patchtally.mcp_server import handle_request

    repo = _make_repo(tmp_path / "private-project")
    for tool in ("patchtally_scan", "patchtally_verify"):
        for full in (None, True, "false"):
            args = {"path": str(repo)}
            if full is not None:
                args["full"] = full
            result = handle_request({"id": 1, "method": "tools/call",
                                     "params": {"name": tool, "arguments": args}})["result"]
            text = result["content"][0]["text"]
            assert result["isError"] == (full == "false")
            assert (".env.local" in text) == (full is True)
            if full is None:
                assert "private-project" not in text
                assert json.loads(text)["scope_violation_count"] == 1


def test_scan_critical_threshold(tmp_path):
    repo = _make_repo(tmp_path / "repo")
    (repo / ".env.local").unlink()
    for i in range(15):
        (repo / f"key{i}.pem").touch()
    for extra in ([], ["--json"]):
        cmd = ["scan", str(repo), *extra]
        assert runner.invoke(app, cmd).exit_code == 0
        res = runner.invoke(app, [*cmd, "--fail-on", "critical"])
        assert res.exit_code == 1
        if extra:
            data = json.loads(res.stdout)
            assert data["sensitive_count"] == 15
            assert len(data["sensitive_hits"]) == 10
    assert runner.invoke(app, ["scan", str(repo), "--fail-on", "other"]).exit_code == 2


def test_mcp_invalid_policy_does_not_disclose_contents_or_stop_server(tmp_path):
    repo = _make_repo(tmp_path / "repo")
    (repo / ".patchtally.yml").write_text("private-policy: [\n")
    call = {"id": 1, "method": "tools/call",
            "params": {"name": "patchtally_verify", "arguments": {"path": str(repo)}}}
    output = io.StringIO()
    serve_stdio(io.StringIO(json.dumps(call) + '\n{"id":2,"method":"ping"}\n'), output)
    first, second = map(json.loads, output.getvalue().splitlines())
    assert first["result"]["isError"]
    assert "private-policy" not in output.getvalue()
    assert second["result"] == {}


def _mcp_session(*messages):
    import sysconfig

    cli = Path(sysconfig.get_path("scripts")) / "patchtally"
    lines = [msg if isinstance(msg, str) else json.dumps(msg) for msg in messages]
    output = subprocess.check_output(
        [cli, "mcp"], input="\n".join(lines) + "\n", text=True, timeout=15
    )
    return [json.loads(line) for line in output.splitlines()]


def test_mcp_compact_scan_pem_files(tmp_path):
    repo = _make_repo(tmp_path / "repo")
    for i in range(512):
        (repo / f"key{i}.pem").touch()

    def scan(request_id, **options):
        return {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                "params": {"name": "patchtally_scan", "arguments": {"path": str(repo), **options}}}

    compact, full = _mcp_session(scan(1), scan(2, full=True))
    text = compact["result"]["content"][0]["text"]
    assert len(text) < 500 and ".pem" not in text and ".env.local" not in text
    assert json.loads(text)["sensitive_count"] == 512
    data = json.loads(full["result"]["content"][0]["text"])
    assert data["sensitive_count"] == 512
    assert "key0.pem" in data["untracked_files"]


def test_mcp_process_recovers_after_invalid_json():
    error, ping = _mcp_session("not json", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert error["error"]["code"] == -32700
    assert ping["id"] == 1 and ping["result"] == {}


def test_mcp_verify_leaves_policy_pending_and_ignores_untracked_on_base_ref(tmp_path: Path) -> None:
    from patchtally.mcp_server import handle_request

    repo = tmp_path / "mono"
    repo.mkdir()
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=repo)
    subprocess.check_call(["git", "config", "user.email", "t@example.invalid"], cwd=repo)
    subprocess.check_call(["git", "config", "user.name", "Test"], cwd=repo)
    (repo / "sub" / "tests").mkdir(parents=True)
    (repo / "sub" / "tests" / "test_ok.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n",
        encoding="utf-8",
    )
    (repo / ".patchtally.yml").write_text(
        "version: 1\n"
        "base_ref: HEAD\n"
        "scope:\n"
        "  ignore:\n"
        "    - 'scratch/**'\n"
        "  forbidden:\n"
        "    - '.env*'\n"
        "checks:\n"
        "  - id: sub_unit\n"
        "    type: exit\n"
        "    cwd: sub\n"
        "    argv: ['python', '-m', 'unittest', 'discover', '-s', 'tests']\n"
        "    baseline: candidate_only\n"
        "    timeout_s: 30\n",
        encoding="utf-8",
    )
    subprocess.check_call(["git", "add", "."], cwd=repo)
    subprocess.check_call(["git", "commit", "-qm", "base"], cwd=repo)
    (repo / "sub" / "feature.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.check_call(["git", "add", "sub/feature.py"], cwd=repo)
    subprocess.check_call(["git", "commit", "-qm", "feat"], cwd=repo)

    # Pre-existing untracked files (ignored + non-ignored .env.local)
    (repo / "scratch").mkdir()
    (repo / "scratch" / "note.md").write_text("tmp\n", encoding="utf-8")
    (repo / ".env.local").write_text("SECRET=1\n", encoding="utf-8")

    resp = handle_request({
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "patchtally_verify",
            "arguments": {"path": str(repo), "base_ref": "HEAD~1", "claimed_done": True},
        },
    })
    data = json.loads(resp["result"]["content"][0]["text"])
    assert data["status"] == "PARTIAL"
    assert data["pending_checks"] == ["sub_unit"]
    assert data["checks_run"] == data["checks_passed"] == 0
    assert data["scope_violation_count"] == 0
    assert data["untracked_warning_count"] == 1


def test_mcp_verify_zero_checks_returns_partial_never_verified(tmp_path: Path) -> None:
    from patchtally.mcp_server import handle_request

    repo = tmp_path / "empty_checks"
    repo.mkdir()
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=repo)
    subprocess.check_call(["git", "config", "user.email", "t@example.invalid"], cwd=repo)
    subprocess.check_call(["git", "config", "user.name", "Test"], cwd=repo)
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    subprocess.check_call(["git", "add", "."], cwd=repo)
    subprocess.check_call(["git", "commit", "-qm", "base"], cwd=repo)

    resp = handle_request({
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "patchtally_verify",
            "arguments": {"path": str(repo), "claimed_done": True},
        },
    })
    data = json.loads(resp["result"]["content"][0]["text"])
    assert data["checks_run"] == 0
    assert data["status"] == "PARTIAL"


def test_mcp_verify_groups_untracked_warnings_and_reports_pending_checks(tmp_path: Path) -> None:
    from patchtally.mcp_server import handle_request

    repo = tmp_path / "mono_warn"
    repo.mkdir()
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=repo)
    subprocess.check_call(["git", "config", "user.email", "t@example.invalid"], cwd=repo)
    subprocess.check_call(["git", "config", "user.name", "Test"], cwd=repo)
    (repo / ".patchtally.yml").write_text(
        "version: 1\n"
        "base_ref: HEAD\n"
        "scope:\n"
        "  forbidden: []\n"
        "checks:\n"
        "  - id: fail_unit\n"
        "    type: exit\n"
        "    argv: ['python', '-c', 'import sys; sys.stderr.write(\"boom_err_line\\n\"); sys.exit(1)']\n"
        "    baseline: candidate_only\n"
        "    timeout_s: 30\n",
        encoding="utf-8",
    )
    subprocess.check_call(["git", "add", "."], cwd=repo)
    subprocess.check_call(["git", "commit", "-qm", "base"], cwd=repo)
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    subprocess.check_call(["git", "add", "a.txt"], cwd=repo)
    subprocess.check_call(["git", "commit", "-qm", "feat"], cwd=repo)

    (repo / "scratch").mkdir()
    for i in range(30):
        (repo / "scratch" / f"f{i}.txt").write_text("x\n", encoding="utf-8")
    for d in range(25):
        (repo / f"dir{d:02d}").mkdir()
        (repo / f"dir{d:02d}" / "x.txt").write_text("x\n", encoding="utf-8")

    resp = handle_request({
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "patchtally_verify",
            "arguments": {"path": str(repo), "base_ref": "HEAD~1", "claimed_done": True, "full": True},
        },
    })
    full_data = json.loads(resp["result"]["content"][0]["text"])
    assert full_data["status"] == "PARTIAL"
    assert full_data["pending_checks"] == ["fail_unit"]
    assert full_data["checks"] == []
    assert full_data["untracked_warning_count"] == 55
    assert len(full_data["warnings"]) == 20
    assert full_data["warnings"][0] == "untracked: scratch/ (30 files)"

    compact_resp = handle_request({
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "patchtally_verify",
            "arguments": {"path": str(repo), "base_ref": "HEAD~1", "claimed_done": True},
        },
    })
    compact = json.loads(compact_resp["result"]["content"][0]["text"])
    assert compact["failed_checks"] == []
    assert compact["check_errors"] == {}
    assert compact["pending_checks"] == ["fail_unit"]
    assert compact["untracked_warning_count"] == 55
