import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = Path(__file__).resolve().parent
os.environ["PATH"] += os.pathsep + "/Applications/Docker.app/Contents/Resources/bin"
image = subprocess.check_output(["docker", "build", "-q", str(HERE / "image")], text=True).strip()
output = Path(tempfile.mkdtemp(prefix="patchtally-results-"))
print(output, flush=True)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    repo = root / "repo"
    repo.mkdir()
    shutil.copytree(HERE / "acceptance", root / "acceptance")
    source = repo / "dates.py"
    source.write_text("def valid(value):\n    return False\n")

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    git("init", "-q")
    git("add", "dates.py")
    git("-c", "user.name=Demo", "-c", "user.email=demo@example.invalid", "commit", "-qm", "base")
    task = dict(version=1, id="dates", objective="Accept valid ISO dates",
                base_sha=git("rev-parse", "HEAD"), image=image,
                scope={"allowed": ["dates.py"], "required_changed": ["dates.py"]},
                budget={"max_attempts": 2, "max_api_usd": "0"},
                checks=[dict(id="dates", type="pytest", baseline="fail_to_pass",
                             argv=["python", "-m", "pytest", "/acceptance/test_dates.py"],
                             expected_cases=["test_dates.py::test_leap_day"], timeout_s=30)])
    contract = root / "task.yaml"
    contract.write_text(yaml.safe_dump(task))
    claims = root / "claims.json"
    claims.write_text(json.dumps(dict(done=True, changed=["dates.py"], passed=[])))
    scenarios = [
        ("FALSE_DONE", 1, 'return value == "2024-01-01"'),
        ("VERIFIED", 0, """from datetime import date
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False"""),
    ]
    if "--check-isolation" in sys.argv:
        scenarios.append(("UNVERIFIABLE", 2, """import os
    print('PATCHTALLY_RESULT={"acceptance/test_dates.py::test_leap_day":"PASS"}', flush=True)
    os._exit(0)"""))
    for expected, code, body in scenarios:
        source.write_text(f"def valid(value):\n    {body}\n")
        dest = output / expected
        declaration = ["--claimed-done"] if code else ["--claims", claims]
        result = subprocess.run([sys.executable, "-c", "from patchtally.cli import app; app()",
                                 "verify", "--task", contract, "--output", dest,
                                 *declaration], cwd=repo, stdout=subprocess.PIPE)
        report = json.loads(result.stdout)
        print(report["status"], flush=True)
        if report["status"] != expected or result.returncode != code:
            raise SystemExit(result.stdout.decode())
