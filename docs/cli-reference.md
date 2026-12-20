# CLI Reference

## `patchtally scan [PATH]`

Read-only inspection using built-in patterns. Use `--base-ref REF` (default `HEAD`) and `--json` for structured output. The field `sensitive_count` includes all matching changed paths. The sample `sensitive_hits` includes up to ten. The legacy `fix_command` field contains an inspection command.

Exit 1 indicates a scope violation or, with `--fail-on critical`, any critical recommendation. Exit 2 indicates an error. Otherwise the command exits 0.

## `patchtally mcp`

Start the [stdio server](mcp.md). See [privacy](privacy.md) before using full output.

## `patchtally init`
Creates `.patchtally.yml` at the repository root without overwriting an existing file.
- Exit `0`: created.
- Exit `1`: `.patchtally.yml` already exists.
- Exit `2`: not inside a Git repository or OS error.

## `patchtally verify`
Verify candidate scope (daily `.patchtally.yml`) or execute strict Docker checks (`--task`).

In version 1 repository policies, add `when_changed: ["payments/**", "db/**"]`
to a check to require it only when any non-ignored changed path matches.
Globs are repository-relative (not relative to `cwd`) and include dotfiles.
With HEAD, untracked files count; other bases use tracked changes only.
Checks without this field always apply. Each selected check runs once in policy
order. Keep an unconditional baseline: zero selected checks yields PARTIAL.
Strict tasks reject this field. Preview IDs with `verify --no-run-checks`.
For submodules match the gitlink itself, e.g. `when_changed: ["frontend", "frontend/**"]`;
use a policy inside the submodule for finer-grained decisions.
- `--task PATH`: strict `task.yaml` outside the candidate repository.
- `--claimed-done`: assert task completion for this snapshot.
- `--claims PATH`: path to `claims.json` or agent summary with `PATCHTALLY_CLAIMS`.
- `--output PATH`: directory for `report.json` and `summary.md` (defaults to `.git/patchtally`).
- Exit `0`: `VERIFIED`, `1`: `PARTIAL`/`FALSE_DONE`/`REGRESSION`, `2`: `UNVERIFIABLE`.

### Record a verification attempt

Provide all four ledger options together. Use a fresh output directory for each attempt, outside the candidate, and keep the ledger outside the candidate as well.

```bash
patchtally verify --task ../policy/task.yaml --claimed-done \
  --ledger ../evidence/events.jsonl --output ../evidence/run-1/attempt-1 \
  --task-id dates --run-id run-1 --attempt-id attempt-1
```

Use the contract's task ID. Matching usage records supply API costs. Keep reports at their original paths for integrity checks. Ledger records include absolute report paths and should be treated as private. The report and compare commands summarize supplied events without authenticating their issuer.

## `patchtally import SOURCE`
Import JSONL events into the append-only ledger with `event_id` deduplication.
- `--strict`: reject the entire file if any line is invalid (no partial writes).
- `--ledger PATH`: custom ledger path (defaults to `.git/patchtally/ledger.jsonl`).
- Exit `0`: `IMPORTED`, `1`: `PARTIAL` (invalid lines skipped), `2`: `ERROR`.

## `patchtally report`
Compute summary metrics from the JSONL ledger.
- `--task-id ID`, `--run-id ID`: filter events.
- `--ledger PATH`, `--manifest PATH`: custom ledger or strategy manifest.
- `--html` writes a standalone report.html in the output directory or the current directory. Use `--synthetic` to mark demo data.
- `--output DIR`: write `report.json` and `summary.md`.
- Exit `0`: `OK`/`EMPTY`, `1`: `PARTIAL`, `2`: `ERROR`.

## `patchtally compare`
Compare strategies or models from the ledger.
- `--by strategy|model`: grouping dimension.
- `--task-id ID`, `--run-id ID`, `--ledger PATH`, `--manifest PATH`.
- Exit `0`: `OK`/`EMPTY`, `1`: `PARTIAL`, `2`: `ERROR`.

## `patchtally convert PROVIDER SOURCE --output OUT`

Convert provider API usage logs (`openai`, `anthropic`, `gemini`, `generic`) to `LedgerEvent` JSONL.
- `--task-id`, `--run-id`, `--attempt-id`, `--agent`, `--model`, `--strict`.
- Exit `0`: `CONVERTED`, `1`: `PARTIAL`, `2`: `ERROR`.
