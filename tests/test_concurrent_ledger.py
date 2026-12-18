from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier

from patchtally.ledger import Ledger, LedgerEvent


def test_concurrent_append_and_import(tmp_path):
    path = tmp_path / "shared.jsonl"
    source = tmp_path / "source.jsonl"
    event = LedgerEvent(event_id="same", task_id="demo", run_id="demo", attempt_id="a1",
                        timestamp=datetime.now(timezone.utc), agent="demo", model="demo")
    source.write_text(event.model_dump_json() + "\n")
    barrier = Barrier(8)

    def write(n):
        ledger = Ledger(path)
        barrier.wait(timeout=5)
        if n % 2:
            return ledger.import_jsonl(source, strict=True).imported
        return ledger.append(event)

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(write, range(8))) == 1
    assert len(path.read_text().splitlines()) == 1
    assert Ledger(path).read_events(strict=True)[0] == [event]
