"""Single simulation worker. Only explicitly assigned mock tasks are eligible."""
import os
import platform
import socket
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .agents.mock import MockAgentAdapter
from .config import Settings
from .database import build_engine, build_session_factory
from .scheduler import claim_next_task, record_heartbeat
from .worker import execute_task_attempt


def run_once(db, ledger_path, worker_id, max_concurrency=1):
    record_heartbeat(db, worker_id=worker_id, hostname=socket.gethostname(),
                     platform=platform.machine(), capabilities=["mock"])
    task = claim_next_task(db, worker_id=worker_id, agent="mock", max_concurrency=max_concurrency)
    if task is None:
        return None
    with TemporaryDirectory() as tmp:
        return execute_task_attempt(db, task=task, worker_id=worker_id,
                                    adapter=MockAgentAdapter(), workspace=Path(tmp),
                                    ledger_path=ledger_path)


def main():
    settings = Settings.from_env()
    if os.environ.get("WORKER_MODE") != "mock" or "mock" not in settings.allowed_agents:
        raise SystemExit("Simulation disabled")
    session = build_session_factory(build_engine(settings.database_url))
    ledger = Path(os.environ["ORCHESTRATOR_LEDGER"])
    while True:
        with session() as db:
            run_once(db, ledger, socket.gethostname(), settings.max_concurrency)
        time.sleep(3)


if __name__ == "__main__":
    main()
