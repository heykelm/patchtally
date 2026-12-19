# PatchTally

**Stop your AI from saying "Done!" when it broke your repo.**

*Measure what it takes to get AI-generated work verified.*

PatchTally is a local-first, zero-API-key guardrail for developers and vibe coders using AI coding agents (Antigravity, Codex, Claude Code, Gemini CLI, Cursor, OpenCode). It inspects your Git repository in under a second with **0 tokens**, catches forbidden file edits and untracked bloat, and plugs directly into your IDE via MCP.

---

## Requirements

- Python **3.12+**
- **Git**
- **Docker** *(optional — only needed for strict sandboxed contract execution)*

## Install from source

```bash
git clone https://github.com/heykelm/patchtally.git
cd patchtally
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[test]"
```

## v0.1 Quickstart (0 tokens, 0 API keys, read-only)

### 1. Scan any repository instantly

```bash
patchtally scan
# or point to another repo:
patchtally scan /path/to/your-repo
# or machine-readable output:
patchtally scan --json
```

`patchtally scan` never modifies files and never calls an LLM. It detects:
- Stacks across root and monorepo subdirectories (`python`, `node`, `nextjs`, `flutter`, `go`, `rust`).
- Existing test directories (`tests/`, `__tests__/`, `test/`, `src/__tests__/`).
- Protected/forbidden file violations (`.env*`, `**/.env*`, `.github/workflows/**`).
- Grouped untracked clutter (temp folders, agent backups, generated artifacts).
- Copy-paste fix commands and a ready-to-paste `AGENTS.md` / `CLAUDE.md` guardrail block.

Example output (anonymized):

```text
$ patchtally scan
PatchTally Scan · my-app (main @ 4ac4e83)
Stacks: flutter, nextjs, node | Tests: backend/tests, flutter/test | Tokens used: 0
Changed: 6036 | Untracked: 6028 | Scope violations: 1
Nested Git repos: backend, frontend

Scope violations:
  - forbidden: .github/workflows/ci-draft.yml

Recommended fixes & AI guardrails:
  [CRITICAL] Protected CI workflow touched: .github/workflows/ci-draft.yml
    Fix: git status --short -- .github/workflows/ci-draft.yml && git diff -- .github/workflows/ci-draft.yml
    AI rule: Do not create or edit files under `.github/workflows/`.
  [CRITICAL] Sensitive session/key file(s) detected (1 found, e.g. scratch/auth_info/session.json)
    Fix: git ls-files -- scratch/auth_info/session.json  # ensure empty, then add its folder to .gitignore
    AI rule: Never commit or expose session/auth folders (`auth_info/`, `cookies/`, `*.pem`, `*.key`).
```

### 2. Connect the MCP server (works with every AI subscription)

Zero extra dependencies. Add this once to your IDE / agent MCP config:

```json
{
  "mcpServers": {
    "patchtally": {
      "command": "patchtally",
      "args": ["mcp"]
    }
  }
}
```

Your agent automatically gets two **read-only** tools:
- `patchtally_scan` — inspect the repo, violations, noisy folders, and suggested fixes.
- `patchtally_verify` — check scope rules and report `FALSE_DONE` / `PARTIAL` before claiming completion.

**Trust boundary:** The MCP intentionally exposes read-only tools only. Ledger writes (`import`) and strict independent certification (`verify --task`) stay outside the MCP so the agent cannot grade its own homework.

---

## Advanced / v0.2 features (already in the CLI)

- **Git preflight & strict Docker verification**: `patchtally init` and `patchtally verify [--task task.yaml] [--claimed-done]` with five verdicts (`VERIFIED`, `FALSE_DONE`, `REGRESSION`, `PARTIAL`, `UNVERIFIABLE`). Try the offline isolation demo: `python examples/demo.py --check-isolation`.
- **Auditable cost & attempt ledger**: `patchtally import`, `patchtally report`, `patchtally compare --by strategy|model` with `event_id` deduplication, `Decimal` API costs (unknown costs remain `null`, never `0`), and standalone HTML reports (`src/patchtally/html_report.py`).
- **Usage log adapters**: `patchtally convert openai|anthropic|gemini|generic` for documented API usage JSON/JSONL payloads.
- **GitHub Composite Action**: `action.yml` with `permissions: contents: read` and `fetch-depth: 0`.

See [docs/](docs/getting-started.md) for full CLI reference, architecture, verification rules, metrics, adapters, and known limitations.

## Tests

```bash
python -m pytest -q
```

## License

[Apache-2.0](LICENSE)
