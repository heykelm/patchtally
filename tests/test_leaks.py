import json
import os
import shlex
import subprocess

import pytest
import yaml
from typer.testing import CliRunner

from patchtally.cli import CONFIG, app
from patchtally.mcp_server import handle_request

runner = CliRunner()


def git(*args):
    subprocess.run(["git", *args], check=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    (tmp_path / "source file").write_text("one\ntwo\nthree\n")
    git("add", ".")
    git("commit", "-qm", "base")
    assert runner.invoke(app, ["init"]).exit_code == 0
    return tmp_path


def mcp(repo, tool, full=False):
    request = {"id": 1, "method": "tools/call",
               "params": {"name": tool, "arguments": {"path": str(repo), "full": full}}}
    result = handle_request(request)["result"]
    assert not result["isError"]
    return json.loads(result["content"][0]["text"])


@pytest.mark.parametrize("filename", [".env", ".env.local", ".env.production", "web/.env.development"])
@pytest.mark.parametrize("staged", [False, True])
def test_env_names_are_blocking_even_when_empty(repo, filename, staged):
    file = repo / filename
    file.parent.mkdir(exist_ok=True)
    file.touch()
    if staged:
        git("add", filename)
        file.unlink()
    result = runner.invoke(app, ["verify", "--human", "--claimed-done"])
    assert result.exit_code == 1
    assert "FALSE_DONE" in result.stdout
    assert filename + ":1 (environment-file)" in result.stdout


def test_templates_ignored_files_and_untracked_links(repo):
    (repo / ".env.example").write_text("KEY=replace-me\n")
    (repo / ".env.sample").touch()
    (repo / ".gitignore").write_text("ignore_me\n")
    (repo / "ignore_me").write_text("ghp_" + "Z" * 36)
    (repo / "link").symlink_to("ignore_me")
    result = runner.invoke(app, ["verify", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["violations"] == []


@pytest.mark.parametrize("token,rule", [
    ("sk_live_" + "x" * 24, "stripe-live-key"),
    ("ghp_" + "Y" * 36, "github-token"),
    ("github_pat_" + "1" * 50, "github-token"),
    ("AKIA" + "A" * 16, "aws-access-key"),
    ("-----BEGIN " + "OPENSSH PRIVATE KEY-----", "private-key"),
])
def test_changed_content_is_blocking_and_redacted_on_all_surfaces(repo, token, rule):
    name = "café file.txt"
    (repo / name).write_text("line 1\n" + token + "\n")
    finding = f"{name}:2 ({rule})"
    outputs = []
    for args in (["verify"], ["verify", "--human"], ["scan", "--json"]):
        result = runner.invoke(app, args)
        assert result.exit_code == 1
        outputs.append(result.output)
        if "--human" in args:
            assert finding in result.stdout
        else:
            assert finding in str(json.loads(result.stdout))
    for tool in ("patchtally_scan", "patchtally_verify"):
        compact = mcp(repo, tool)
        assert compact["scope_violation_count"] == 1
        assert name not in str(compact)
        full = mcp(repo, tool, full=True)
        assert finding in str(full)
        outputs.extend([str(compact), str(full)])
    for report in ("report.json", "summary.md"):
        outputs.append((repo / ".git/patchtally" / report).read_text())
    assert all(token not in output for output in outputs)


def test_added_lines_only_and_independent_index(repo):
    file = repo / "source file"
    token = "sk_live_" + "Z" * 32
    file.write_text(token + "\ntwo\nthree\n")
    git("add", file.name)
    git("commit", "-qm", "baseline")
    file.write_text(token + "\ntwo\nnew line\n")
    assert runner.invoke(app, ["verify"]).exit_code == 0
    file.write_text(token + "\ntwo\nthree\n" + token + "\n")
    git("add", file.name)
    file.write_text("one\ntwo\nthree\n")
    result = runner.invoke(app, ["verify", "--no-run-checks"])
    assert json.loads(result.stdout)["violations"] == ["secret: source file:4 (stripe-live-key)"]
    assert token not in result.output
    git("add", file.name)
    assert runner.invoke(app, ["verify"]).exit_code == 0


def test_diff_hunks_multiple_files_and_binary(repo):
    token = "ghp_" + "a" * 36
    (repo / "source file").write_text(token + "\ntwo\nthree\n" + token + "\n")
    (repo / "a binary").write_bytes(b"\x00" + token.encode())
    (repo / "weird\nname").write_text(token)
    git("add", "a binary", "weird\nname")
    result = runner.invoke(app, ["verify"])
    assert json.loads(result.stdout)["violations"] == [
        "secret: source file:1 (github-token)", "secret: source file:4 (github-token)",
        "secret: weird\nname:1 (github-token)",
    ]


def test_human_fix_prompt_exact_command_cwd_tail_and_redaction(repo):
    folder = repo / "web app"
    folder.mkdir()
    (folder / "fail me.py").write_text(
        "import sys\nprint('start' + 'x'*1000, file=sys.stderr)\n"
        "print('ghp_' + 'z'*36, file=sys.stderr)\n"
        "print('unexpected value', file=sys.stderr)\nsys.exit(1)\n"
    )
    command = ["python", "fail me.py", "two words", "a'b"]
    config = yaml.safe_load((repo / CONFIG).read_text())
    config["checks"][0].update(id="lint", argv=command, cwd=folder.name)
    (repo / CONFIG).write_text(yaml.safe_dump(config))
    git("add", ".")
    git("commit", "-qm", "project")

    result = runner.invoke(app, ["verify", "--human"])
    assert result.exit_code == 1
    assert result.stdout.startswith("PARTIAL")
    assert "Fix prompt" in result.stdout
    assert "cd -- 'web app' && " + shlex.join(command) in result.stdout
    assert "unexpected value" in result.stdout and "start" not in result.stdout
    assert "[redacted]" in result.stdout
    for args in (["verify"], ["verify", "--json"]):
        data = json.loads(runner.invoke(app, args).stdout)
        assert "unexpected value" in data["checks"][0]["output_excerpt"]
        assert "z" * 36 not in str(data)
    compact = mcp(repo, "patchtally_verify")
    assert "z" * 36 not in str(compact)
    assert compact["checks_run"] == 0
    assert "lint" in compact["pending_checks"]
    assert "z" * 36 not in (repo / ".git/patchtally/report.json").read_text()


def test_leak_prevents_local_command_from_echoing_values(repo):
    (repo / ".env.local").write_text("PASSWORD=do-not-reveal")
    policy = yaml.safe_load((repo / CONFIG).read_text())
    policy["checks"][0]["argv"] = ["python", "-c", "print(open('.env.local').read()); exit(1)"]
    (repo / CONFIG).write_text(yaml.safe_dump(policy))
    result = runner.invoke(app, ["verify"])
    assert "do-not-reveal" not in result.stdout
    assert json.loads(result.stdout)["checks"] == []
    assert mcp(repo, "patchtally_verify")["checks_run"] == 0


def test_terminal_defaults_to_human_and_json_flag_overrides(repo):
    import pty
    import sysconfig

    cli = os.path.join(sysconfig.get_path("scripts"), "patchtally")
    for args in ([], ["--json"]):
        master, slave = pty.openpty()
        try:
            subprocess.run([cli, "verify", *args], stdout=slave, check=True, timeout=10)
            output = os.read(master, 8192).decode()
            if args:
                assert json.loads(output)["status"] == "VERIFIED"
            else:
                assert output.startswith("VERIFIED")
        finally:
            os.close(master)
            os.close(slave)


def test_credential_in_filename_is_hidden_in_reports_and_mcp(repo):
    token = "ghp_" + "q" * 36
    (repo / f"{token}.txt").write_text(token)
    for args in (["verify"], ["verify", "--human"], ["scan"], ["scan", "--json"]):
        result = runner.invoke(app, args)
        assert result.exit_code == 1
        assert token not in result.output
    assert token not in (repo / ".git/patchtally/report.json").read_text()
    for tool in ("patchtally_scan", "patchtally_verify"):
        assert token not in str(mcp(repo, tool, full=True))


def test_environment_template_with_real_credential_is_blocked(repo):
    token = "sk_live_" + "c" * 32
    (repo / ".env.sample").write_text(f"API_KEY={token}\n")
    result = runner.invoke(app, ["verify", "--human"])
    assert result.exit_code == 1
    assert ".env.sample:1 (stripe-live-key)" in result.stdout
    assert token not in result.output
