"""Compose-only timer for the API's fixed simulation. No database or ledger access."""
import os
import time
from http.client import HTTPConnection


def main():
    token = os.environ["ORCHESTRATOR_WORKER_TOKEN"]
    if len(token.strip()) < 32 or token.startswith("replace-with"):
        raise SystemExit("Configure a separate simulation worker credential")
    while True:
        conn = HTTPConnection("orchestrator-api", 8000, timeout=15)
        try:
            conn.request("POST", "/workers/simulate", headers={"Authorization": "Bearer " + token})
            response = conn.getresponse()
            response.read()
            if response.status != 200:
                raise RuntimeError(f"Simulation unavailable ({response.status})")
        finally:
            conn.close()
        time.sleep(3)


if __name__ == "__main__":
    main()
