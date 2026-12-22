"""End-to-end test: Telegram intake -> Mock Worker -> FALSE_DONE -> VERIFIED -> Ledger -> HTML Report."""
from __future__ import annotations

import subprocess
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from patchtally.html_report import write_html_report
from patchtally.ledger import Ledger
from patchtally.ledger_adapter import compute_comparison, compute_summary_metrics, events_to_runs

from app.agents.base import AgentResult
from app.agents.mock import MockAgentAdapter
from app.config import Settings
from app.database import build_engine, build_session_factory
from app.integrations.telegram import TelegramSecurityGuard, parse_telegram_command
from app.main import create_app
from app.models import TaskRecord
from app.notifications import NotificationLog
from app.scheduler import claim_next_task
from app.worker import execute_task_attempt


def test_e2e_telegram_to_verified_html_report(tmp_path: Path) -> None:
    # 1. Real temporary Git repository for workspace isolation
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=repo)
    subprocess.check_call(["git", "config", "user.email", "e2e@example.invalid"], cwd=repo)
    subprocess.check_call(["git", "config", "user.name", "E2E"], cwd=repo)
    (repo / "calc.py").write_text("def add(a, b): return a - b\n", encoding="utf-8")
    subprocess.check_call(["git", "add", "."], cwd=repo)
    subprocess.check_call(["git", "commit", "-qm", "base"], cwd=repo)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    # 2. Simulated Telegram intake & security guard
    guard = TelegramSecurityGuard(
        allowed_user_ids=frozenset({"42"}),
        allowed_chat_ids=frozenset({"100"}),
        webhook_secret="sec",
        callback_secret="cb-sec",
    )
    assert guard.verify_webhook_secret("sec")
    guard.authorize_actor("42", "100")
    guard.check_replay("upd-e2e-1")
    cmd, args = parse_telegram_command("/task patchtally Fix add function")
    assert cmd == "/task" and args[0] == "patchtally"

    # 3. Real FastAPI task creation
    db_url = f"sqlite:///{tmp_path / 'e2e.db'}"
    ledger_path = tmp_path / "ledger.jsonl"
    settings = Settings(environment="test", database_url=db_url, api_token="tok")
    app = create_app(settings, ledger_path=ledger_path)
    client = TestClient(app)
    headers = {"Authorization": "Bearer tok"}

    create_res = client.post(
        "/tasks",
        headers=headers,
        json={
            "project_id": "patchtally",
            "objective": " ".join(args[1:]),
            "base_sha": base_sha,
            "strategy": "economy_then_premium",
        },
    )
    assert create_res.status_code == 201
    task_id = create_res.json()["task_id"]

    # 4. Simulated worker attempts: Attempt 1 -> FALSE_DONE, Attempt 2 -> VERIFIED
    notifications = NotificationLog()
    notifications.send("task_received", task_id=task_id, project_id="patchtally", objective="Fix add function")

    engine = build_engine(db_url)
    Session = build_session_factory(engine)
    mock_adapter = MockAgentAdapter(
        scripted_results=[
            AgentResult(
                agent="mock",
                model="economy-model",
                exit_code=0,
                input_tokens=400,
                cached_input_tokens=50,
                output_tokens=100,
                api_cost=Decimal("0.0010"),
                cost_source="estimated",
                provider_event_id="e2e-a1",
                diff_text="broken-patch",
                simulated_verdict="FALSE_DONE",
            ),
            AgentResult(
                agent="mock",
                model="premium-model",
                exit_code=0,
                input_tokens=600,
                cached_input_tokens=100,
                output_tokens=150,
                api_cost=Decimal("0.0120"),
                cost_source="actual",
                provider_event_id="e2e-a2",
                diff_text="fixed-patch",
                simulated_verdict="VERIFIED",
            ),
        ]
    )

    with Session() as db:
        t_claim1 = claim_next_task(db, worker_id="mock-w1")
        assert t_claim1 is not None
        att1 = execute_task_attempt(
            db,
            task=t_claim1,
            worker_id="mock-w1",
            adapter=mock_adapter,
            workspace=repo,
            ledger_path=ledger_path,
            notifications=notifications,
        )
        assert att1.verification_status is None
        assert db.get(TaskRecord, task_id).status == "RETRY_PENDING"

        t_claim2 = claim_next_task(db, worker_id="mock-w1")
        assert t_claim2 is not None
        att2 = execute_task_attempt(
            db,
            task=t_claim2,
            worker_id="mock-w1",
            adapter=mock_adapter,
            workspace=repo,
            ledger_path=ledger_path,
            notifications=notifications,
        )
        assert att2.verification_status is None
        assert db.get(TaskRecord, task_id).status == "SIMULATED"

    # 5. Real Ledger, Metrics & HTML Report generation
    events, invalid = Ledger(ledger_path).read_events(strict=True)
    assert invalid == []
    assert [event.status for event in events] == ["FALSE_DONE", "VERIFIED"]

    runs, meta = events_to_runs(events)
    summary = compute_summary_metrics(runs, meta)
    strategies = compute_comparison(runs, events, by="strategy")
    models = compute_comparison(runs, events, by="model")

    html_out = tmp_path / "e2e-report.html"
    write_html_report(
        {"status": "OK", "metrics": summary},
        html_out,
        strategies=strategies,
        models=models,
        synthetic=True,
    )
    assert html_out.is_file()
    assert "PatchTally" in html_out.read_text(encoding="utf-8")

    # 6. Simulated French Telegram notifications verified
    event_types = [m["event_type"] for m in notifications.messages]
    assert event_types == [
        "task_received",
        "task_started",
        "verification_failed",
        "retry_scheduled",
        "task_started",
        "simulation_finished",
    ]
