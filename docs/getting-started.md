# Getting Started

## Prerequisites

- **Python 3.12+**
- **Git** (with full commit history for `merge-base` resolution)
- **Docker** (required for `patchtally verify --task ...` sandboxed execution)

## Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[test]"
```

## First scan

Run `patchtally scan` in a Git repository with a commit. Review any flagged paths before sharing the output. See [CLI options](cli-reference.md) and [agent setup](mcp.md).

## First Verification

In a Git repository with at least one commit:

```bash
patchtally init
patchtally verify
```

`patchtally init` creates `.patchtally.yml` without overwriting an existing file. Review its commands before running them locally in a trusted project. Use `patchtally verify --no-run-checks` to preview scope, leaks and pending checks. See [the CLI reference](cli-reference.md) for editor rules, the optional Git hook and output formats.

For strict verification with Docker isolation and independent acceptance tests, pass `--task`:

```bash
patchtally verify --task /trusted/path/task.yaml --claimed-done --output ./reports
```
