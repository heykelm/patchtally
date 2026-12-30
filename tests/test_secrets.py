"""Tests for deterministic, zero-dependency secret detection in diffs."""
from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from patchtally.cli import app
from patchtally.mcp_server import handle_request
from patchtally.secrets import (
    GOOGLE_API_KEY_MESSAGE,
    EntropyConfig,
    mask_secret,
    scan_added_lines,
    scan_line,
)

runner = CliRunner()


def _fake_jwt(role: str) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(
        json.dumps({"iss": "supabase", "role": role, "sub": "test-user"}).encode()
    ).decode().rstrip("=")
    sig = "SignaturePart1234567890"
    return f"{header}.{payload}.{sig}"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")
    assert runner.invoke(app, ["init"]).exit_code == 0
    return tmp_path


@pytest.mark.parametrize(
    "line,expected_rule,expected_confidence,raw_secret",
    [
        (f'AWS = "{"AKIA" + "1234567890ABCDEF"}"', "aws-access-key", "high", "AKIA" + "1234567890ABCDEF"),
        (f'STRIPE = "{"sk_live_" + "FakeStripeKey1234567890"}"', "stripe-live-key", "high", "sk_live_" + "FakeStripeKey1234567890"),
        (f'STRIPE_R = "{"rk_live_" + "FakeStripeRKey1234567890"}"', "stripe-live-key", "high", "rk_live_" + "FakeStripeRKey1234567890"),
        (f'GH = "{"ghp_" + "FakeGitHubToken1234567890abcdef"}"', "github-token", "high", "ghp_" + "FakeGitHubToken1234567890abcdef"),
        (f'GHO = "{"gho_" + "FakeGitHubOAuth1234567890abcdef"}"', "github-token", "high", "gho_" + "FakeGitHubOAuth1234567890abcdef"),
        (f'GHP = "{"github_pat_" + "FakeFineGrained1234567890abcdef"}"', "github-token", "high", "github_pat_" + "FakeFineGrained1234567890abcdef"),
        (f'RESEND = "{"re_" + "FakeResendApiKey1234567890ab"}"', "resend-api-key", "high", "re_" + "FakeResendApiKey1234567890ab"),
        (f'GOOGLE = "{"AIza" + "SyFakeGoogleApiKey12345678901234567"}"', "google-api-key", "medium", "AIza" + "SyFakeGoogleApiKey12345678901234567"),
        (f'SLACK = "{"xoxb-" + "1234567890-1234567890-FakeSlack"}"', "slack-token", "high", "xoxb-" + "1234567890-1234567890-FakeSlack"),
        ("-----BEGIN " + "RSA PRIVATE KEY-----", "private-key", "high", "-----BEGIN " + "RSA PRIVATE KEY-----"),
        (f'JWT = "{_fake_jwt("authenticated")}"', "jwt", "high", _fake_jwt("authenticated")),
        (f'SB = "{_fake_jwt("service_role")}"', "supabase-service-role-key", "high", _fake_jwt("service_role")),
        (f'SB2 = "{"sb_secret_" + "FakeSupabaseSecretKey123456"}"', "supabase-service-role-key", "high", "sb_secret_" + "FakeSupabaseSecretKey123456"),
        (
            'DATABASE_URL = "postgres://appuser:' + "SuPerS3cr3tP4ss!" + '@db.example.local:5432/app"',
            "database-url-with-password",
            "high",
            "SuPerS3cr3tP4ss!",
        ),
    ],
)
def test_pattern_rules_true_positives_and_masking(
    line: str, expected_rule: str, expected_confidence: str, raw_secret: str
) -> None:
    findings, allowed = scan_line("src/config.py", 12, line)
    assert allowed == []
    assert any(f.rule == expected_rule and f.confidence == expected_confidence for f in findings)
    finding = next(f for f in findings if f.rule == expected_rule)
    assert finding.file == "src/config.py"
    assert finding.line == 12
    assert raw_secret not in finding.masked_value
    assert finding.masked_value == mask_secret(raw_secret)
    if len(raw_secret) > 8:
        assert finding.masked_value.startswith(raw_secret[:4])
        assert finding.masked_value.endswith(raw_secret[-4:])
        assert "…" in finding.masked_value


def test_entropy_rule_requires_keyword_and_uses_configurable_thresholds() -> None:
    high_entropy_b64 = "aB3dE5fG7hJ9kL2mN4pQ6rS8tU0vW1xY"
    # Standalone string (no keyword) must NOT be flagged.
    findings, _ = scan_line("data.py", 1, f'x = "{high_entropy_b64}"')
    assert findings == []

    # Assigned to a credential-like keyword -> flagged with medium confidence.
    findings, _ = scan_line("data.py", 2, f'api_key = "{high_entropy_b64}"')
    assert len(findings) == 1
    assert findings[0].rule == "high-entropy-secret"
    assert findings[0].confidence == "medium"
    assert high_entropy_b64 not in findings[0].masked_value

    # Thresholds are configurable.
    strict = EntropyConfig(min_length=20, hex_threshold=3.99, base64_threshold=5.9)
    assert scan_line("data.py", 3, f'api_key = "{high_entropy_b64}"', entropy=strict)[0] == []

    # Hex-only secret uses hex threshold (max 4.0 bits/char).
    hex_secret = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
    findings_hex, _ = scan_line("data.py", 4, f'auth_token = "{hex_secret}"')
    assert len(findings_hex) == 1
    assert findings_hex[0].confidence == "medium"
    assert hex_secret not in findings_hex[0].masked_value


@pytest.mark.parametrize(
    "path,line",
    [
        ("package-lock.json", b'api_key = "' + b"sk_live_" + b'FakeStripeKey1234567890"'),
        ("yarn.lock", b'token = "' + b"ghp_" + b'FakeGitHubToken1234567890abcdef"'),
        ("pnpm-lock.yaml", b'aws = "' + b"AKIA" + b'1234567890ABCDEF"'),
        ("static/app.min.js", b'k = "' + b"sk_live_" + b'FakeStripeKey1234567890"'),
        ("dist/bundle.js", b'k = "' + b"sk_live_" + b'FakeStripeKey1234567890"'),
        ("build/output.js", b'k = "' + b"sk_live_" + b'FakeStripeKey1234567890"'),
        ("app.bin", b"\x00" + b"sk_live_" + b"FakeStripeKey1234567890"),
        ("logo.html", b'<img src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==">'),
        ("config.py", b'request_key = "550e8400-e29b-41d4-a716-446655440000"'),
        ("config.py", b'commit_key = "c88f189abcdef0123456789abcdef0123456789a"'),
        ("index.html", b'integrity_key = "sha512-abcdefghijklmnopqrstuvwxyz0123456789ABCDEF=="'),
        ("config.py", b'api_key = "changeme_your_key_here_example_xxx"'),
        ("config.py", b'DATABASE_URL = "postgres://user:password@localhost:5432/db"'),
    ],
)
def test_false_positives_ignored(path: str, line: bytes) -> None:
    report = scan_added_lines(path, [(1, line)])
    assert report.findings == []


def test_supabase_anon_jwt_is_ignored() -> None:
    anon_jwt = _fake_jwt("anon")
    findings, _ = scan_line("web/client.ts", 5, f'export const SUPABASE_ANON_KEY = "{anon_jwt}";')
    assert findings == []


def test_deleted_line_is_not_flagged(repo: Path) -> None:
    secret = "sk_live_" + "FakeDeletedKey1234567890"
    (repo / "app.py").write_text(f'STRIPE_KEY = "{secret}"\n', encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-qm", "preexisting")

    # Remove the secret line — deleted lines must NOT be reported.
    (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    res = runner.invoke(app, ["verify", "--json", "--no-run-checks"])
    data = json.loads(res.stdout)
    assert data["violations"] == []
    assert data["secret_findings"] == []
    assert secret not in res.output


def test_allow_secret_comment_suppresses_and_reports(repo: Path) -> None:
    secret = "AKIA" + "1234567890ABCDEF"
    (repo / "app.py").write_text(f'DEMO = "{secret}"  # patchtally:allow-secret\n', encoding="utf-8")

    res_scan = runner.invoke(app, ["scan", "--json"])
    assert res_scan.exit_code == 0
    scan_data = json.loads(res_scan.stdout)
    assert scan_data["secret_findings"] == []
    assert scan_data["allowed_secrets"] == [{"file": "app.py", "line": 1, "rule": "aws-access-key"}]
    assert secret not in res_scan.output

    mcp_res = handle_request({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "patchtally_verify", "arguments": {"path": str(repo), "full": True}},
    })
    payload = json.loads(mcp_res["result"]["content"][0]["text"])
    assert payload["secret_findings"] == []
    assert payload["allowed_secrets"] == [{"file": "app.py", "line": 1, "rule": "aws-access-key"}]
    assert secret not in json.dumps(payload)


def test_secret_blocks_verify_and_never_leaks_full_value(repo: Path) -> None:
    secret = "re_" + "FakeResendKey1234567890abcdef"
    (repo / "app.py").write_text(f'RESEND = "{secret}"\n', encoding="utf-8")

    res_verify = runner.invoke(app, ["verify", "--json"])
    assert res_verify.exit_code == 1
    assert secret not in res_verify.output
    data = json.loads(res_verify.stdout)
    assert data["status"] == "PARTIAL"
    assert len(data["secret_findings"]) == 1
    sf = data["secret_findings"][0]
    assert sf == {
        "file": "app.py",
        "line": 1,
        "rule": "resend-api-key",
        "confidence": "high",
        "masked_value": mask_secret(secret),
    }

    mcp_scan = handle_request({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "patchtally_scan", "arguments": {"path": str(repo), "full": False}},
    })
    compact = json.loads(mcp_scan["result"]["content"][0]["text"])
    assert compact["secret_count"] == 1
    assert secret not in json.dumps(compact)


def test_google_api_key_is_medium_warning_and_does_not_block_verify(repo: Path) -> None:
    maps_key = "AIza" + "SyPublicBrowserMapsKey1234567890123"
    (repo / "maps.ts").write_text(
        f'export const NEXT_PUBLIC_GOOGLE_MAPS_KEY = "{maps_key}";\n',
        encoding="utf-8",
    )

    # Scan succeeds (even with --fail-on critical), signals medium finding + domain restriction warning.
    for scan_args in (["scan", "--json"], ["scan", "--fail-on", "critical", "--json"]):
        res_scan = runner.invoke(app, scan_args)
        assert res_scan.exit_code == 0
        assert maps_key not in res_scan.output
        scan_data = json.loads(res_scan.stdout)
        assert scan_data["scope_violations"] == []
        assert scan_data["secret_findings"] == [{
            "file": "maps.ts",
            "line": 1,
            "rule": "google-api-key",
            "confidence": "medium",
            "masked_value": mask_secret(maps_key),
            "message": GOOGLE_API_KEY_MESSAGE,
        }]
        assert any(
            rec["severity"] == "warning"
            and "google-api-key" in rec["title"]
            and "domain" in rec["reason"].lower()
            for rec in scan_data["recommendations"]
        )

    res_scan_human = runner.invoke(app, ["scan"])
    assert res_scan_human.exit_code == 0
    assert maps_key not in res_scan_human.output
    assert "[WARNING]" in res_scan_human.stdout
    assert "domain" in res_scan_human.stdout.lower()

    # Verify runs checks and reaches VERIFIED without being blocked by the medium finding.
    res_verify = runner.invoke(app, ["verify", "--json", "--claimed-done"])
    assert res_verify.exit_code == 0
    assert maps_key not in res_verify.output
    verify_data = json.loads(res_verify.stdout)
    assert verify_data["status"] == "VERIFIED"
    assert verify_data["violations"] == []
    assert any(
        "google-api-key" in w and "domain" in w.lower()
        for w in verify_data["warnings"]
    )
    assert verify_data["secret_findings"] == [{
        "file": "maps.ts",
        "line": 1,
        "rule": "google-api-key",
        "confidence": "medium",
        "masked_value": mask_secret(maps_key),
        "message": GOOGLE_API_KEY_MESSAGE,
    }]

    res_verify_human = runner.invoke(app, ["verify", "--human"])
    assert res_verify_human.exit_code == 0
    assert maps_key not in res_verify_human.output
    assert "VERIFIED" in res_verify_human.stdout
    assert "Warning:" in res_verify_human.stdout
    assert "domain" in res_verify_human.stdout.lower()

    # MCP surfaces report 0 scope violations, 1 secret finding, and non-blocking warning details.
    mcp_scan = handle_request({
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/call",
        "params": {"name": "patchtally_scan", "arguments": {"path": str(repo), "full": False}},
    })
    compact_scan = json.loads(mcp_scan["result"]["content"][0]["text"])
    assert compact_scan["scope_violation_count"] == 0
    assert compact_scan["secret_count"] == 1
    assert maps_key not in json.dumps(compact_scan)

    mcp_verify = handle_request({
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {"name": "patchtally_verify", "arguments": {"path": str(repo), "claimed_done": True, "full": True}},
    })
    full_verify = json.loads(mcp_verify["result"]["content"][0]["text"])
    assert full_verify["violations"] == []
    assert full_verify["status"] != "FALSE_DONE"
    assert any("google-api-key" in w and "domain" in w.lower() for w in full_verify["warnings"])
    assert maps_key not in json.dumps(full_verify)
