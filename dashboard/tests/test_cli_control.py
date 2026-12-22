import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from subprocess import TimeoutExpired

import pytest
from fastapi.testclient import TestClient

from app.agents.base import PreparedTask
from app.agents.generic import GenericAgentAdapter
from app.config import Settings
from app.database import build_engine, build_session_factory
from app.main import create_app
from app.models import TaskRecord
from app.scheduler import claim_next_task
from app.security.paths import run_safe_subprocess
from app.worker import execute_task_attempt


def test_cli_environment(tmp_path, monkeypatch):
    for name in ("ORCHESTRATOR_API_TOKEN", "POSTGRES_PASSWORD", "TELEGRAM_BOT_TOKEN",
                 "N8N_ENCRYPTION_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "PYTHONPATH"):
        monkeypatch.setenv(name, "sentinel")
    for credential in (None, "GEMINI_API_KEY", "OPENAI_API_KEY"):
        result = run_safe_subprocess(
            [sys.executable, "-c", "import json,os; print(json.dumps(dict(os.environ)))"],
            cwd=tmp_path, timeout_s=5, credential=credential)
        env = json.loads(result.stdout)
        assert env["HOME"] != os.environ["HOME"]
        assert {k for k,v in env.items() if v == "sentinel"} == ({credential} if credential else set())


def sleeper():
    # A child would write the marker even after its parent exits without group cancellation.
    code = """import subprocess,sys,time,pathlib
subprocess.Popen([sys.executable, '-c', "import time,pathlib; time.sleep(1); pathlib.Path('late').touch()"])
pathlib.Path('ready').touch()
time.sleep(10)"""
    return GenericAgentAdapter(command=[sys.executable, "-c", code])


def wait_ready(folder):
    for _ in range(150):
        if (folder / "ready").exists():
            return
        time.sleep(.02)
    pytest.fail("child failed to start")


def test_direct_cancel_and_timeout(tmp_path):
    adapter = sleeper()
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(adapter.execute, PreparedTask("demo", "", tmp_path, False))
        wait_ready(tmp_path)
        assert adapter.cancel("demo")
        with pytest.raises(InterruptedError):
            future.result(timeout=3)
    assert not adapter.cancel("demo")
    with pytest.raises(TimeoutExpired):
        adapter.execute(PreparedTask("demo", "", tmp_path, False, timeout_s=.3))
    time.sleep(1.1)
    assert not (tmp_path / "late").exists()


@pytest.mark.parametrize("reason", ["cancel", "lease", "runtime"])
def test_worker_stops_running_group(tmp_path, reason):
    settings = Settings(database_url=f"sqlite:///{tmp_path}/queue.db", api_token="operator")
    client = TestClient(create_app(settings))
    sessions = build_session_factory(build_engine(settings.database_url))
    with sessions() as db:
        db.add(TaskRecord(task_id="test", project_id="demo", objective="Wait", max_runtime=1 if reason=="runtime" else 10))
        db.commit()

    def run():
        with sessions() as db:
            task = claim_next_task(db, worker_id="local", lease_s=1 if reason=="lease" else 20)
            return execute_task_attempt(db, task=task, worker_id="local", adapter=sleeper(),
                                        workspace=tmp_path, ledger_path=tmp_path / "events.jsonl",
                                        verifier=lambda *_: pytest.fail("unexpected verification"))

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(run)
        wait_ready(tmp_path)
        if reason == "cancel":
            response = client.post("/tasks/test/cancel", headers={"Authorization":"Bearer operator"})
            assert response.json()["status"] == "CANCELLED"
        if reason == "runtime":
            assert future.result(timeout=4).status == "INFRA_ERROR"
        else:
            with pytest.raises(ValueError, match="lease lost"):
                future.result(timeout=4)
    if reason == "cancel":
        time.sleep(1.1)
        assert not (tmp_path / "late").exists()
    assert not (tmp_path / "events.jsonl").exists()


def test_reissued_lease_same_worker(tmp_path):
    from datetime import timedelta
    settings = Settings(database_url=f"sqlite:///{tmp_path}/lease.db", api_token="owner")
    create_app(settings)
    sessions = build_session_factory(build_engine(settings.database_url))
    with sessions() as db:
        db.add(TaskRecord(task_id="task", project_id="demo", objective="Test"))
        db.commit()
        task = claim_next_task(db, worker_id="local")
        with sessions() as other:
            other.get(TaskRecord, "task").locked_until += timedelta(seconds=30)
            other.commit()
        with pytest.raises(ValueError, match="lease lost"):
            execute_task_attempt(db, task=task, worker_id="local", adapter=sleeper(),
                                 workspace=tmp_path, ledger_path=tmp_path / "events.jsonl",
                                 verifier=lambda *_: pytest.fail("unexpected verification"))
