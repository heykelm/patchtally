# Architecture

PatchTally separates contract parsing, Git state capture, sandboxed execution, verdict evaluation, ledger storage, metrics, and reporting into focused modules under `src/patchtally/`:

- `contract.py`: Strict YAML parsing (`UniqueLoader`, `StrictModel` with `extra="forbid"`), validating `RepoPolicy` and `Task` contracts.
- `gitstate.py`: Read-only Git inspection (`--no-optional-locks`, `--no-renames`, `-z`) resolving `merge-base`, staged/unstaged changes, untracked non-ignored files, and symlink/substantive change checks.
- `sandbox.py`: Freezes `base`, `candidate`, `acceptance`, and `baseline_tests` trees and executes checks inside isolated Docker containers (`--network=none`, no injected credentials, no Docker socket).
- `claims.py` & `verifier.py`: Parses optional `claims.json` / `PATCHTALLY_CLAIMS` blocks and computes deterministic verdicts.
- `ledger.py`: Append-only JSONL event store with `event_id` deduplication and `Decimal` cost validation.
- `metrics.py` & `ledger_adapter.py`: Pure metric functions (`Run`, `Attempt`) and adapter converting `LedgerEvent` records without double-counting `session_total` events.
- `reporting.py` & `html_report.py`: Atomic `report.json`, `summary.md`, and standalone interactive HTML report generation.
- `adapters/`: Provider usage adapters (`openai`, `anthropic`, `gemini`, `generic`).
- `cli*.py`: Typer CLI entrypoints (`cli.py`, `cli_import.py`, `cli_report.py`, `cli_compare.py`, `cli_convert.py`).
