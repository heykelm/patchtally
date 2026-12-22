from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import Base, build_engine, build_session_factory
from app.main import create_app
from app.mock_worker import run_once
from app.models import TaskRecord
from app.scheduler import claim_next_task
from app.security.auth import check_allowlist, verify_api_token
from app.worker import execute_task_attempt
from app.agents.codex import CodexAgentAdapter


def test_empty_permissions():
    assert not verify_api_token("", None)
    assert not verify_api_token("key", "key")
    with pytest.raises(ValueError):
        check_allowlist("patchtally", [], label="project")


def test_telegram_to_worker(tmp_path: Path):
    ledger = tmp_path / "events.jsonl"
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'pilot.db'}", api_token="test", intake_token="intake",
                        telegram_allowed_user_ids=("42",), telegram_allowed_chat_ids=("10",),
                        telegram_webhook_secret="secret")
    client = TestClient(create_app(settings, ledger_path=ledger))
    headers = {"Authorization": "Bearer test"}
    body = {"update_id": 25, "message": {"chat": {"id": 10}, "from": {"id": 11},
                                         "text": "/task patchtally Test simulation"}}
    def send():
        return client.post("/telegram/intake", headers={**headers, "Authorization":"Bearer intake"}, json=body)
    assert send().status_code == 403
    headers["X-Telegram-Bot-Api-Secret-Token"] = "secret"
    assert send().status_code == 403
    body["message"]["from"]["id"] = 42
    body["message"]["chat"]["id"] = 100
    assert send().status_code == 403
    body["message"]["chat"]["id"] = 10
    task_id = send().json()["task_id"]
    assert send().json()["task_id"] == task_id
    assert len(client.get("/tasks", headers=headers).json()) == 1
    with build_session_factory(build_engine(settings.database_url))() as db:
        run_once(db, ledger, "simulation")
        assert run_once(db, ledger, "simulation") is None
    task = client.get("/tasks/" + task_id, headers=headers).json()
    assert task["status"] == "SIMULATED" and task["verification_status"] is None
    result = client.get(f"/tasks/{task_id}/report?format=html", headers=headers)
    assert "Synthetic Data" in result.json()["html"]


def test_competing_claims_and_live_agent_guard(tmp_path):
    engine = build_engine(f"sqlite:///{tmp_path / 'claims.db'}")
    Base.metadata.create_all(engine)
    session = build_session_factory(engine)
    with session() as db:
        db.add(TaskRecord(task_id="task", project_id="demo", objective="Test"))
        db.commit()
        assert run_once(db, tmp_path / "events.jsonl", "simulation") is None
    barrier = Barrier(2)
    def claim(worker):
        with session() as db:
            barrier.wait(timeout=10)
            return bool(claim_next_task(db, worker_id=worker))

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(claim, ["one", "two"])) == 1
    with session() as db:
        task = db.get(TaskRecord, "task")
        with pytest.raises(ValueError, match="independent verifier"):
            execute_task_attempt(db, task=task, worker_id=task.locked_by,
                                 adapter=CodexAgentAdapter(), workspace=tmp_path,
                                 ledger_path=tmp_path / "events.jsonl")


def test_roles_and_metrics(tmp_path):
    from datetime import datetime, timezone
    from patchtally.ledger import Ledger, LedgerEvent

    settings = Settings(database_url=f"sqlite:///{tmp_path}/roles.db", api_token="operator",
                        worker_token="worker", intake_token="intake")
    path = tmp_path / "events.jsonl"
    client = TestClient(create_app(settings, ledger_path=path))
    client.headers["Authorization"] = "Bearer operator"
    before = client.get("/metrics").json()
    Ledger(path).append(LedgerEvent(event_id="demo", task_id="demo", run_id="demo",
                                   attempt_id="demo", timestamp=datetime.now(timezone.utc),
                                   status="VERIFIED", agent="mock", model="demo"))
    after = client.get("/metrics").json()
    assert after["excluded_simulations"] == 1 and before["overall"] == after["overall"]
    payload = {"worker_id":"test", "hostname":"local"}
    assert client.post("/workers/heartbeat", json=payload).status_code == 401
    assert client.post("/telegram/intake", json={}).status_code == 401
    for role in ["worker", "intake"]:
        client.headers["Authorization"] = "Bearer " + role
        assert client.get("/tasks").status_code == 401
        expected = 200 if role == "worker" else 401
        assert client.post("/workers/heartbeat", json=payload).status_code == expected


def test_http_simulation_scope(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path}/queue.db", api_token="owner",
                        worker_token="worker")
    client = TestClient(create_app(settings, ledger_path=tmp_path / "sim.jsonl"))
    client.headers["Authorization"] = "Bearer owner"
    task = client.post("/tasks", json={"project_id":"patchtally","objective":"Simulate",
                                      "assigned_agent":"mock"}).json()
    assert client.post("/workers/simulate").status_code == 401
    worker = {"Authorization":"Bearer worker"}
    assert client.post("/workers/simulate", headers=worker).json() == {"processed":True}
    assert client.post("/workers/simulate", headers=worker).json() == {"processed":False}
    assert client.get("/tasks/" + task["task_id"]).json()["status"] == "SIMULATED"
