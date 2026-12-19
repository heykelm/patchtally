# Changelog

All notable changes to PatchTally are documented in this file.

## [Unreleased] - 0.1.0a1

### Changed
- MCP now returns compact counts by default. Pass `full: true` for detailed paths.
- Scanner recommendations use inspection commands and report exact sensitive path totals.

### Added
- Local scan with optional `--fail-on critical` and two read-only MCP tools.
- Optional per-attempt verification evidence and serialized ledger writes on POSIX.
- Strict YAML contract parser (`contract.py`) and read-only Git state capture (`gitstate.py`).
- Isolated Docker sandbox execution (`sandbox.py`) and verdict engine (`verifier.py`).
- Append-only JSONL ledger with `event_id` deduplication and `Decimal` cost tracking (`ledger.py`).
- Pure metrics module (`metrics.py`) and ledger adapter (`ledger_adapter.py`).
- CLI commands: `init`, `verify`, `import`, `report`, `compare`, plus `convert`.
- Standalone interactive HTML report generator (`html_report.py`, `templates/report.html`).
- Log adapters for OpenAI, Anthropic, Gemini, and generic JSON/JSONL usage payloads (`adapters/`).
- Synthetic 30-task / 120-run benchmark suite (`examples/benchmark/`).
- GitHub Composite Action (`action.yml`) and CI workflow (`.github/workflows/ci.yml`).
