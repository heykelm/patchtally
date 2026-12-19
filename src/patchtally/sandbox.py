import csv
import io
import json
import select
import time
from contextlib import contextmanager
import hashlib
import os
import subprocess
import uuid
from pathlib import Path

from .contract import Check
from .gitstate import Snapshot, git


def freeze(root: Path, snapshot: Snapshot, suite: Path, directory: Path):
    hashes = {}
    for name in ("base", "candidate", "acceptance", "baseline_tests"):
        (directory / name).mkdir(mode=0o755)
        (directory / name).chmod(0o755)

    def put(tree, path, data, executable=False):
        target = directory / tree / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(0o755 if executable else 0o644)
        hashes[f"{tree}/{path}"] = hashlib.sha256(data).hexdigest() + str(executable)

    for entry in git(root, "ls-tree", "-rz", snapshot.base).split(b"\0"):
        if not entry:
            continue
        meta, raw = entry.split(b"\t", 1)
        mode, _, oid = meta.split()
        if mode not in (b"100644", b"100755"):
            raise ValueError("unsupported Git link or submodule")
        path = os.fsdecode(raw)
        data = git(root, "cat-file", "blob", oid.decode())
        put("base", path, data, mode == b"100755")
        if path.startswith("tests/"):
            put("baseline_tests", path[6:], data)

    def copy(tree, source, path):
        file = source / path
        if file.resolve() != file or not file.is_file():
            raise ValueError("expected regular files without symbolic links")
        put(tree, path, file.read_bytes(), bool(file.stat().st_mode & 0o111))

    for raw in git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split(b"\0"):
        path = os.fsdecode(raw)
        if path and os.path.lexists(root / path):
            copy("candidate", root, path)
    # Check what Docker will actually see, including executable bits and deletions.
    base = {k.removeprefix("base/"): v for k, v in hashes.items() if k.startswith("base/")}
    candidate = {k.removeprefix("candidate/"): v for k, v in hashes.items() if k.startswith("candidate/")}
    changed = {p for p in base.keys() | candidate.keys() if base.get(p) != candidate.get(p)}
    if changed != set(snapshot.changed):
        raise ValueError("frozen files differ from Git scope, check working tree and Git filters")

    if not suite.is_dir() or suite.is_symlink() or suite.resolve().is_relative_to(root):
        raise ValueError("provide a trusted acceptance directory outside the repository")
    for file in suite.rglob("*"):
        if file.is_symlink() or not file.is_dir():
            copy("acceptance", suite, file.relative_to(suite).as_posix())
    return {
        tree: hashlib.sha256(repr(sorted(
            (key.split("/", 1)[1], digest) for key, digest in hashes.items()
            if key.startswith(tree + "/")
        )).encode()).hexdigest()
        for tree in ("base", "candidate", "acceptance", "baseline_tests")
    }


def _mount(source, dest):
    out = io.StringIO()
    csv.writer(out).writerow(["type=bind", f"src={source}", f"dst=/{dest}", "readonly"])
    return out.getvalue().strip()


@contextmanager
def _container(directory, image, mounts, argv, deadline):
    name = "patchtally-" + uuid.uuid4().hex
    cmd = ["docker", "run", "-i", "--rm", "--pull=never", "--name", name,
           "--network=none", "--cpus=1", "--memory=512m", "--memory-swap=512m",
           "--pids-limit=128", "--read-only", "--cap-drop=ALL",
           "--security-opt=no-new-privileges", "--user=65534:65534",
           "--tmpfs=/tmp:rw,nosuid,nodev,size=64m,mode=1777", "--workdir=/work",
           "--env=PYTEST_DISABLE_PLUGIN_AUTOLOAD=1", "--env=HOME=/tmp"]
    for source, dest in mounts:
        cmd.extend(["--mount", _mount(directory / source, dest)])
    cmd.extend(["--entrypoint", argv[0], image, *argv[1:]])
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0) as proc:
        try:
            yield proc
            proc.wait(timeout=_remaining(deadline))
        finally:
            if proc.poll() is None:
                proc.kill()
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=15)


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _lines(proc, deadline):
    pending = b""
    while True:
        if not select.select([proc.stdout], [], [], _remaining(deadline))[0]:
            raise TimeoutError
        data = os.read(proc.stdout.fileno(), 65536)
        if not data:
            if pending:
                yield pending
            return
        *lines, pending = (pending + data).split(b"\n")
        if len(pending) > 1048576:
            raise ValueError("oversized Docker output")
        yield from lines


def _send(proc, data, deadline):
    os.set_blocking(proc.stdin.fileno(), False)
    view = memoryview(data + b"\n")
    while view:
        if not select.select([], [proc.stdin], [], _remaining(deadline))[1]:
            raise TimeoutError
        view = view[os.write(proc.stdin.fileno(), view):]


def _python(script, *args):
    return ["python", "-I", "-B", "-c", Path(__file__).with_name(script).read_text(), *args]


def _call(directory, side, image, request, deadline):
    with _container(directory, image, [(side, "work")], _python("_candidate.py"), deadline) as worker:
        _send(worker, request, deadline)
        worker.stdin.close()
        lines = _lines(worker, deadline)
        value = next(lines, None)
        if value is None or next(lines, None) is not None:
            raise ValueError("expected one candidate JSON response")
    if worker.returncode:
        raise ValueError(f"candidate process exited with code {worker.returncode}")
    return json.dumps({"result": json.loads(value)}, allow_nan=False).encode()


def run(directory: Path, side: str, image: str, check: Check):
    deadline = time.monotonic() + check.timeout_s
    try:
        if check.type == "exit":
            with _container(directory, image, [(side, "work")], check.argv, deadline) as proc:
                proc.stdin.close()
                for _ in _lines(proc, deadline):
                    pass
            return subprocess.CompletedProcess(check.argv, proc.returncode, b"")

        mounts = [(tree, tree) for tree in ("acceptance", "baseline_tests")]
        argv = _python("_pytest_runner.py", check.argv[-1])
        result = b""
        with _container(directory, image, mounts, argv, deadline) as proc:
            for line in _lines(proc, deadline):
                if line.startswith(b"PATCHTALLY_CALL="):
                    reply = _call(directory, side, image, line.split(b"=", 1)[1], deadline)
                    _send(proc, reply, deadline)
                elif line.startswith(b"PATCHTALLY_RESULT="):
                    if result:
                        raise ValueError("duplicate pytest evidence")
                    result = line
        if not result:
            raise ValueError(f"missing pytest evidence (Docker exit {proc.returncode})")
        return subprocess.CompletedProcess(check.argv, proc.returncode, result)
    except (TimeoutError, subprocess.TimeoutExpired):
        raise ValueError(f"{check.id} timed out") from None
