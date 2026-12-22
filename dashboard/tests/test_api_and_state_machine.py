from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.state_machine import validate_transition


def _make_client(tmp_path: Path, *, token: str = "test-secret-token") -> TestClient:
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        api_token=token,
        allowed_projects=("patchtally",),
        allowed_agents=("mock", "gemini", "codex"),
    )
    app = create_app(settings, ledger_path=tmp_path / "ledger.jsonl")
    return TestClient(app)


def test_api_authentication_and_allowlists(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    assert client.get("/health").status_code == 200
    assert client.get("/tasks").status_code == 401

    headers = {"Authorization": "Bearer test-secret-token"}
    bad_proj = client.post(
        "/tasks",
        headers=headers,
        json={"project_id": "unknown-proj", "objective": "Test"},
    )
    assert bad_proj.status_code == 403

    bad_path = client.post(
        "/tasks",
        headers=headers,
        json={"project_id": "patchtally", "objective": "Test", "contract_path": "../secret.yaml"},
    )
    assert bad_path.status_code == 422


def test_task_creation_idempotency_cancel_and_retry(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    headers = {"Authorization": "Bearer test-secret-token"}

    r1 = client.post(
        "/tasks",
        headers=headers,
        json={
            "project_id": "patchtally",
            "objective": "Add CSV export",
            "idempotency_key": "idem-key-1",
        },
    )
    assert r1.status_code == 201
    t1 = r1.json()

    # Same idempotency_key returns existing task without duplicate
    r2 = client.post(
        "/tasks",
        headers=headers,
        json={
            "project_id": "patchtally",
            "objective": "Add CSV export",
            "idempotency_key": "idem-key-1",
        },
    )
    assert r2.status_code == 201
    assert r2.json()["task_id"] == t1["task_id"]

    cancel_res = client.post(f"/tasks/{t1['task_id']}/cancel", headers=headers)
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "CANCELLED"

    # Cannot retry a CANCELLED task
    retry_res = client.post(f"/tasks/{t1['task_id']}/retry", headers=headers)
    assert retry_res.status_code == 409


def test_state_machine_requires_patchtally_verified_for_completed() -> None:
    with pytest.raises(ValueError, match="VERIFIED"):
        validate_transition("VERIFYING", "COMPLETED", verification_status="FALSE_DONE")
    with pytest.raises(ValueError, match="VERIFIED"):
        validate_transition("VERIFYING", "COMPLETED", verification_status=None)
    validate_transition("VERIFYING", "COMPLETED", verification_status="VERIFIED")
