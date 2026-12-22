import subprocess

import pytest
from fastapi.testclient import TestClient
from patchtally.gitstate import capture
from patchtally.sandbox import freeze

from app.agents.mock import MockAgentAdapter
from app.config import Settings
from app.database import build_engine, build_session_factory
from app.integrations.verification import review_patch
from app.main import create_app
from app.models import TaskRecord
from app.scheduler import claim_next_task
from app.worker import execute_task_attempt


def test_dashboard_auth_and_limits(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path}/pilot.db", api_token="test",
                        default_max_attempts=2)
    client = TestClient(create_app(settings))
    for url in ("/limits", "/events", "/tasks/unknown/diff"):
        assert client.get(url).status_code == 401
    client.headers["Authorization"] = "Bearer test"
    assert client.get("/limits").json()["max_attempts"] == 2
    assert client.get("/tasks/unknown/diff").status_code == 404


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_review_snapshot_and_decision(tmp_path, decision):
    repo = tmp_path.resolve() / "source"
    repo.mkdir()
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()
    git("init", "-q")
    source = repo / "source.txt"
    source.write_text("before\n")
    git("add", "source.txt")
    git("-c", "user.name=Demo", "-c", "user.email=demo@example.invalid", "commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    source.write_text("after\n")
    (repo / "extra.txt").write_text("new file\n")
    suite = tmp_path / "suite"
    suite.mkdir()
    digest = freeze(repo, capture(repo, base), suite.resolve(), tmp_path)["candidate"]
    settings = Settings(database_url=f"sqlite:///{tmp_path}/dashboard.db", api_token="test")
    client = TestClient(create_app(settings))
    client.headers["Authorization"] = "Bearer test"
    with build_session_factory(build_engine(settings.database_url))() as db:
        db.add(TaskRecord(task_id="review", project_id="demo", objective="Test",
                          base_sha=base, assigned_agent="mock"))
        db.commit()
        task = claim_next_task(db, worker_id="local")
        execute_task_attempt(db, task=task, worker_id="local", adapter=MockAgentAdapter(),
                             workspace=repo, ledger_path=tmp_path / "ledger.jsonl",
                             verifier=lambda *_: ("VERIFIED", digest), require_approval=True)
    source.write_text("different\n")
    with pytest.raises(ValueError, match="changed"):
        review_patch(repo, base, digest)
    evidence = client.get("/tasks/review/diff").json()
    assert evidence["sha256"] == digest
    assert "+after" in evidence["patch"] and "+new file" in evidence["patch"]
    url = f"/tasks/review/{decision}"
    assert client.post(url, json={"decided_by":"dashboard","diff_sha256":"stale"}).status_code == 409
    result = client.post(url, json={"decided_by":"dashboard","diff_sha256":digest})
    assert result.json()["status"] == ("COMPLETED" if decision == "approve" else "FAILED")
    assert source.read_text() == "different\n"


def test_scan_endpoint_real_git_repo(tmp_path):
    repo = tmp_path.resolve() / "demo-repo"
    repo.mkdir()
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=repo)
    subprocess.check_call(["git", "config", "user.email", "t@example.invalid"], cwd=repo)
    subprocess.check_call(["git", "config", "user.name", "Test"], cwd=repo)
    (repo / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    (repo / "tests").mkdir()
    subprocess.check_call(["git", "add", "."], cwd=repo)
    subprocess.check_call(["git", "commit", "-qm", "base"], cwd=repo)
    (repo / ".env.local").write_text("SECRET=1\n", encoding="utf-8")

    settings = Settings(
        database_url=f"sqlite:///{tmp_path}/scan.db",
        api_token="test",
        allowed_projects=("demo", "unconfigured"),
        project_paths={"demo": str(repo)},
    )
    client = TestClient(create_app(settings))
    assert client.post("/scan", json={"project_id": "demo"}).status_code == 401
    client.headers["Authorization"] = "Bearer test"
    assert client.post("/scan", json={"project_id": "evil"}).status_code == 403
    assert client.post("/scan", json={"project_id": "unconfigured"}).status_code == 404

    res = client.post("/scan", json={"project_id": "demo"})
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "real_local_scan"
    assert data["tokens_used"] == 0
    assert "python" in data["stacks"]
    assert "forbidden: .env.local" in data["scope_violations"]
