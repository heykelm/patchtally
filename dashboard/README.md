# PatchTally Local Dashboard (Optional Companion UI)

An optional, **100% local-first** companion interface for PatchTally.

It wraps the deterministic `patchtally scan` engine in a clean web workspace with:
- **Zero-repo-preloading startup**: starts empty; add only the repositories you want via the native folder picker (`Browse…`).
- **Command composer (`What should we verify today?`)**: run a **0-token deterministic Git check**, or optionally request a **read-only second opinion (`ADVISORY`)** from locally installed CLIs (`codex`, `claude`, `agy`).
- **Findings split view**: severity filtering, keyboard navigation (`↑`/`↓`, `/`), copy-paste fix commands, and `AGENTS.md` guardrails.
- **Fix Handoff**: build a clean, zero-secret prompt (only actionable `Critical`/`Warning` items — never file contents or credentials) to paste into your IDE agent.
- **Zero-egress watcher & notifications**: polls only repositories you explicitly added and emits alerts for *new* critical violations (with optional native macOS notifications).
- **Command palette (`⌘K`)** and **Dark / Light theme**.

> **Note:** The core `patchtally` CLI, MCP server, and GitHub Action at the repository root have **no Node.js, React, or database dependency**. This dashboard is completely optional.

## Security Boundary

- **Deterministic first**: `source: "DETERMINISTIC"` verdicts always come from local Git state and static rules (0 tokens, 0 bytes network egress).
- **Read-only advisory**: optional CLI second opinions (`codex`, `claude`, `agy`) run in an **empty temporary directory** using a sanitized summary only (paths, counts, rule titles — never `.env` values or file contents).
- **No OAuth token copying**: CLI detection checks binary presence only (`PATH`, `~/.local/bin`, `/opt/homebrew/bin`, `/usr/local/bin`).
- **Local-only binding**: `start.command` binds to `127.0.0.1:8724` with a fresh random Bearer token generated at every launch.

## Quick Start

From the `dashboard/` directory (Python 3.12+ and Node.js 20+ required):

```bash
# 1. Create a local virtualenv and install PatchTally + dashboard backend
python3 -m venv .venv
.venv/bin/pip install -e .. -e .

# 2. Build the frontend once
npm --prefix web ci
npm --prefix web run build

# 3. Launch (macOS: double-click start.command or run in terminal)
./start.command
```

Copy the access token printed in the terminal, open `http://127.0.0.1:8724`, sign in, and click **Add repository… → Browse…** to select any local Git repository.

## Running Tests

```bash
.venv/bin/python -m pytest tests -q
```
