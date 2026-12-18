"""Runs only approved tests. The candidate filesystem is never mounted here."""
import json
import sys

import pytest


class Cases:
    def __init__(self):
        self.results = {}
        self.called = set()
        self.errors = set()

    @pytest.fixture
    def candidate(self, request):
        def call(module, function, *args, **kwargs):
            key = request.node.nodeid
            payload = json.dumps([module, function, args, kwargs], allow_nan=False)
            print("\nPATCHTALLY_CALL=" + payload, flush=True)
            response = json.loads(sys.stdin.readline())
            if "result" not in response:
                self.errors.add(key)
                pytest.fail("invalid candidate response")
            self.called.add(key)
            return response["result"]
        return call

    def pytest_runtest_logreport(self, report):
        key = report.nodeid
        if key in self.errors or (report.failed and key not in self.called):
            self.results[key] = "ERROR"
        elif report.failed:
            self.results[key] = "FAIL" if report.when == "call" else "ERROR"
        elif report.skipped or hasattr(report, "wasxfail"):
            self.results[key] = "SKIP"
        elif report.when == "call":
            self.results[key] = "PASS" if key in self.called else "ERROR"


if __name__ == "__main__":
    cases = Cases()
    code = pytest.main(["-s", "-q", "-p", "no:cacheprovider", "-c", "/dev/null",
                        "--rootdir=/", *sys.argv[1:]], plugins=[cases])
    print("\nPATCHTALLY_RESULT=" + json.dumps(cases.results), flush=True)
    sys.exit(code)
