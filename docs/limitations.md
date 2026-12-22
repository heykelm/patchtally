# Known Limitations

1. **Daily mode vs strict mode**: Local verification runs project commands with your permissions. Use `--no-run-checks` for preflight in daily mode.
2. **Docker prerequisite**: Strict contract execution requires a local Docker daemon and pre-pulled digest-pinned images.
3. **Git prerequisites**: Requires a repository with at least one commit and sufficient history (`fetch-depth: 0` in CI) to resolve `merge-base`.
4. **Schema limits**: `LedgerEvent` (`extra="forbid"`) does not include a `strategy` field; `ledger_adapter` resolves strategy from `--manifest` or `<task_id>__<strategy>` `run_id` suffixes, otherwise `"unknown"`.
5. **Usage and evidence**. Conversion requires a separate verdict event for success metrics.
6. **Adapters**: Current adapters target documented API usage JSON/JSONL payloads, not unverified native CLI session logs.
7. **Statistical scope**: Small task samples illustrate workflow behavior only and must not be generalized as universal model benchmarks.
8. **Working tree stability**. Keep the candidate unchanged during strict verification. PatchTally compares the paths that differ between the frozen trees with Git's change list, including executable bits. Git filters, line-ending conversion or a sparse checkout can cause a mismatch and stop verification. The report hashes identify the frozen inputs.
