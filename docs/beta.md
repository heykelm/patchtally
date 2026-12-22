# PatchTally 0.1.0b1 · Beta preview

Try PatchTally on a small Git project where you already know which files changed. The goal of this beta is to check whether the scanner flags the right files and whether the verdicts explain what happened. All features are free under [Apache-2.0](../LICENSE).

## First run

Use a checkout of this revision, Python 3.12 or newer and Git. From the project root in a POSIX shell, run the following commands.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
python -m pip show patchtally
patchtally scan
```

Look for version `0.1.0b1`. A clean checkout still prints a summary. Scan uses built-in rules and leaves your working tree unchanged. Exit 1 signals a scope violation or a critical finding when you use `--fail-on critical`. Exit 2 indicates an error. Check that the directory is a Git repository with a commit and a valid base reference.

## Try a known failure

This example creates a temporary repository with an empty file named like a private key. It uses no credentials.

```bash
demo=$(mktemp -d)
git init -q "$demo"
git -C "$demo" -c user.name=Demo -c user.email=demo@example.invalid commit --allow-empty -qm baseline
touch "$demo/example.pem"
patchtally scan "$demo"
patchtally scan "$demo" --fail-on critical
```

Both scans should flag the filename. The first exits 0 and the second exits 1. The scanner matches names and does not inspect the contents for secrets.

With Docker running, try `python examples/demo.py --check-isolation` from the project root. Expect `FALSE_DONE`, `VERIFIED`, then `UNVERIFIABLE`. The first image build may download dependencies. `patchtally verify --no-run-checks` previews scope and pending checks. Strict verification requires a [trusted task](verification.md) and a local image pinned by digest.

## Upgrading from the alpha

[MCP](mcp.md) returns counts by default. Clients that consume path lists must request `"full": true`. Review [privacy](privacy.md) before enabling this. The sensitive filename sample stops at ten entries, while `sensitive_count` includes every match. Keep the candidate unchanged during strict verification and review [known limitations](limitations.md).

## Feedback

Which critical findings were unexpected? Was the compact MCP summary enough to decide what to do next? For ordinary bugs, use the beta feedback issue template with a minimal, sanitized example. Follow the [security policy](../SECURITY.md) for suspected vulnerabilities.
