"""Tests for PatchTally Orchestrator v0.2 endpoints (providers, scan history, findings)."""
from __future__ import annotations

import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _init_temp_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
    (repo_dir / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    subprocess.run(["git", "add", "pyproject.toml"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)
    # Create an untracked workflow file so the scanner produces a critical scope violation.
    wf = repo_dir / ".github" / "workflows" / "ci.yml"
    wf.parent.mkdir(parents=True, exist_ok=True)
    wf.write_text("name: CI\n", encoding="utf-8")


def _make_client(tmp_path: Path, repo_dir: Path) -> tuple[TestClient, dict[str, str]]:
    token = "t" * 40
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        api_token=token,
        allowed_projects=("demo",),
        project_paths={"demo": str(repo_dir)},
        allowed_agents=("mock",),
    )
    app = create_app(settings=settings, ledger_path=tmp_path / "ledger.jsonl")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def test_providers_reports_deterministic_first_without_secrets(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    client, headers = _make_client(tmp_path, repo)

    resp = client.get("/providers", headers=headers)
    assert resp.status_code == 200
    providers = resp.json()
    assert providers[0]["id"] == "deterministic"
    assert providers[0]["default"] is True
    assert providers[0]["tokens"] == "0 tokens"
    ids = {p["id"] for p in providers}
    assert {"deterministic", "codex", "claude", "agy", "gemini", "opencode", "mock"} <= ids


def test_advisory_triage_endpoint_preserves_deterministic_source(tmp_path: Path, monkeypatch) -> None:
    from app.api import routes as routes_mod

    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    client, headers = _make_client(tmp_path, repo)

    def fake_advisory(provider: str, scan_result: dict, *, user_prompt: str = "") -> dict:
        assert scan_result["source"] == "DETERMINISTIC"
        return {
            "provider": provider,
            "source": "ADVISORY",
            "status": "ok",
            "summary": f"- Check .github/workflows/ci.yml first. {user_prompt}".strip(),
            "error": None,
            "duration_s": 0.4,
        }

    monkeypatch.setattr(routes_mod, "run_advisory_triage", fake_advisory)

    scan = client.post(
        "/scan",
        json={"project_id": "demo", "advisory_provider": "agy", "user_prompt": "Check CI risk"},
        headers=headers,
    ).json()
    assert scan["source"] == "DETERMINISTIC"
    assert scan["user_prompt"] == "Check CI risk"
    assert scan["advisory"]["source"] == "ADVISORY"
    assert scan["advisory"]["provider"] == "agy"
    assert scan["advisory"]["status"] == "ok"
    assert "Check CI risk" in scan["advisory"]["summary"]

    res = client.post(
        f"/scans/{scan['scan_id']}/advisory",
        json={"provider": "codex"},
        headers=headers,
    )
    assert res.status_code == 200
    updated = res.json()
    assert updated["source"] == "DETERMINISTIC"
    assert updated["advisory"]["provider"] == "codex"

    bad = client.post(
        f"/scans/{scan['scan_id']}/advisory",
        json={"provider": "unknown-cli"},
        headers=headers,
    )
    assert bad.status_code == 422


def test_scan_persists_history_and_findings(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    client, headers = _make_client(tmp_path, repo)

    assert client.get("/scans", headers=headers).json() == []
    assert client.get("/findings", headers=headers).json() == []

    scan_resp = client.post("/scan", json={"project_id": "demo"}, headers=headers)
    assert scan_resp.status_code == 200
    scan = scan_resp.json()
    assert scan["scan_id"].startswith("scn-")
    assert scan["source"] == "DETERMINISTIC"
    assert scan["tokens_used"] == 0
    assert scan["scope_violations"]

    scans = client.get("/scans", headers=headers).json()
    assert len(scans) == 1
    assert scans[0]["scan_id"] == scan["scan_id"]
    assert scans[0]["violation_count"] >= 1

    detail = client.get(f"/scans/{scan['scan_id']}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["scan_id"] == scan["scan_id"]

    findings = client.get("/findings", headers=headers).json()
    assert findings
    assert all(f["source"] == "DETERMINISTIC" for f in findings)
    assert findings[0]["severity"] == "critical"

    projects = client.get("/projects", headers=headers).json()
    assert projects[0]["has_git"] is True
    assert projects[0]["last_scan_id"] == scan["scan_id"]
    assert projects[0]["last_violation_count"] >= 1


def test_get_missing_scan_returns_404(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    client, headers = _make_client(tmp_path, repo)
    assert client.get("/scans/scn-missing", headers=headers).status_code == 404


def test_add_local_project_registers_and_scans(tmp_path: Path) -> None:
    base_repo = tmp_path / "base"
    extra_repo = tmp_path / "custom-app"
    _init_temp_repo(base_repo)
    _init_temp_repo(extra_repo)
    client, headers = _make_client(tmp_path, base_repo)

    bad = client.post("/projects", json={"path": str(tmp_path / "nope")}, headers=headers)
    assert bad.status_code == 422

    added = client.post("/projects", json={"path": str(extra_repo)}, headers=headers)
    assert added.status_code == 201
    assert added.json()["project_id"] == "custom-app"
    assert added.json()["has_git"] is True

    projects = {p["project_id"] for p in client.get("/projects", headers=headers).json()}
    assert "custom-app" in projects

    scan = client.post("/scan", json={"project_id": "custom-app"}, headers=headers)
    assert scan.status_code == 200
    assert scan.json()["project_id"] == "custom-app"


def test_init_git_project_for_non_git_folder(tmp_path: Path) -> None:
    base_repo = tmp_path / "base"
    plain_folder = tmp_path / "my-shop"
    _init_temp_repo(base_repo)
    plain_folder.mkdir()
    (plain_folder / ".env").write_text("SECRET=do-not-commit\n", encoding="utf-8")
    (plain_folder / "index.html").write_text("<h1>Shop</h1>\n", encoding="utf-8")

    client, headers = _make_client(tmp_path, base_repo)
    resp = client.post("/projects/init-git", json={"path": str(plain_folder)}, headers=headers)
    assert resp.status_code == 201
    assert resp.json()["project_id"] == "my-shop"
    assert (plain_folder / ".git").exists()
    assert (plain_folder / ".gitignore").exists()
    assert ".env" in (plain_folder / ".gitignore").read_text(encoding="utf-8")

    scan = client.post("/scan", json={"project_id": "my-shop"}, headers=headers)
    assert scan.status_code == 200
    assert scan.json()["project_id"] == "my-shop"
