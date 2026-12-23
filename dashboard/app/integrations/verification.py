"""Use an operator-selected contract, never a path supplied in a chat message."""
import json
import logging
from ..security.auth import redact_secrets
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from patchtally.contract import parse
from patchtally.gitstate import git


def strict_verifier(contract: Path):
    contract = contract.resolve(strict=True)
    raw = contract.read_bytes()
    policy = parse(raw.decode(), benchmark=True)

    def verify(task, result, workspace):
        root = workspace.resolve(strict=True)
        if (contract.is_relative_to(root) or contract.read_bytes() != raw
                or task.base_sha != policy.base_sha or task.base_sha == "HEAD"
                or git(root, "rev-parse", "--show-toplevel").decode().strip() != str(root)):
            raise ValueError("untrusted contract or unexpected workspace")
        with TemporaryDirectory() as output:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", "from patchtally.cli import app; app()",
                 "verify", "--task", contract, "--output", output, "--claimed-done"],
                cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=task.max_runtime,
            )
            if proc.stderr:
                # Do not log arbitrary output from a candidate, even after redaction.
                diagnostic = redact_secrets(proc.stderr.decode(errors="replace")).lower()
                cause = next((msg for msg in ("permission denied", "cannot connect to the docker daemon",
                              "no such image", "timed out", "no space left on device")
                              if msg in diagnostic), "unclassified verifier diagnostic")
                logging.getLogger(__name__).warning("Verifier exit %s: %s", proc.returncode, cause)
            report = json.loads(proc.stdout)
            status = report["status"]
            codes = {"VERIFIED": 0, "FALSE_DONE": 1, "REGRESSION": 1, "PARTIAL": 1}
            if status not in codes or proc.returncode != codes[status]:
                raise ValueError("missing verification evidence")
            if report["mode"] != "benchmark" or report["scope"]["base"] != policy.base_sha:
                raise ValueError("base mismatch")
            if status == "VERIFIED" and (report["pending_checks"] or not report["checks"]):
                raise ValueError("incomplete verification")
            return status, report["inputs_sha256"]["candidate"]

    return verify


def review_patch(root: Path, base_sha: str, candidate_sha256: str) -> str:
    """Compare frozen regular files, including untracked files, without Git hooks."""
    from patchtally.gitstate import capture
    from patchtally.sandbox import freeze

    with TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        suite = folder / "empty-suite"
        suite.mkdir()
        hashes = freeze(root, capture(root, base_sha, strict=True), suite, folder)
        if hashes["candidate"] != candidate_sha256:
            raise ValueError("candidate changed since verification")
        with (folder / "review.patch").open("w+b") as output:
            result = subprocess.run(
                ["git", "diff", "--no-index", "--no-ext-diff", "--no-textconv",
                 "--no-color", "--no-renames", "--", "base", "candidate"],
                cwd=folder, stdout=output, stderr=subprocess.DEVNULL, timeout=15,
            )
            if result.returncode != 1 or output.tell() > 256 * 1024:
                raise ValueError("empty, unreadable or oversized diff")
            output.seek(0)
            patch = output.read().decode("utf-8")
            if any(line.startswith("Binary files ") for line in patch.splitlines()):
                raise ValueError("binary diff requires separate inspection")
            return patch
