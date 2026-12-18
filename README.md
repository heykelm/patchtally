# PatchTally

[![CI](https://github.com/heykelm/patchtally/actions/workflows/ci.yml/badge.svg)](https://github.com/heykelm/patchtally/actions/workflows/ci.yml)

**Did the coding agent actually fix the bug?**

PatchTally checks a Git patch against tests you control. Run it locally or in GitHub Actions. No account or model API key is required for verification.

## Try it on a leap-year bug

A scripted agent claims its date validator works. The first patch accepts one hardcoded date. The second uses a date parser. An independent test checks February 29, 2024.

| Candidate | Verdict | What happened |
| --- | --- | --- |
| Hardcoded answer | `FALSE_DONE` | The agent claimed completion while the required test still failed. |
| Date parser | `VERIFIED` | The required case failed on the base and passed on the patch. |
| Process that exits early | `UNVERIFIABLE` | The verifier could not collect valid evidence. |

On Linux or macOS with Python 3.12+, Git and Docker running, use

```bash
git clone https://github.com/heykelm/patchtally.git
cd patchtally
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python examples/demo.py --check-isolation
```

The [demo](examples/demo.py) builds a test image, creates a temporary repository and prints the directory containing each report. Review the [security guidance](SECURITY.md) before testing untrusted changes.

## Measure what it takes to get AI-generated work verified.

Compare attempts and API spend across strategies. The included benchmark uses synthetic data. To explore the report without Docker, follow the installation steps above and replace the demo command with

```bash
patchtally report --ledger examples/benchmark/events.jsonl --html --synthetic --output ./reports
patchtally compare --ledger examples/benchmark/events.jsonl --by strategy
```

Open `reports/report.html` in a browser. For local Git checks, follow [Getting started](docs/getting-started.md). To run isolated tests with simulated candidates, run `python examples/demo.py --check-isolation` with Docker running.

## Verification Example

A strict `task.yaml` specifies `base_sha` (ancestor of `HEAD`), a digest-pinned `image@sha256:...`, `scope` (`allowed`, `forbidden`, `required_changed`), and `checks` (`pytest` with `/acceptance/` suite or `exit`). See [Verification](docs/verification.md).

## JSONL Event Ledger

Use the optional [verification ledger flags](docs/cli-reference.md) to record verdicts. Import provider usage separately with matching task, run and attempt IDs. Reports summarize the supplied records. Missing attempts can bias comparisons, and a digest alone cannot authenticate a report's author. PatchTally stores usage events in an append-only local JSONL ledger (`.git/patchtally/ledger.jsonl` by default) with `event_id` deduplication and `Decimal` cost accounting:

```bash
patchtally import events.jsonl --strict
```

## Multi-Agent Comparison

Compare strategies or models across runs without double-counting session summaries or coercing unknown costs to zero:

```bash
patchtally report --output ./reports
patchtally compare --by strategy
patchtally compare --by model
```

## Interactive HTML Report

Generate a standalone, offline-capable HTML report (`src/patchtally/html_report.py`) with executive KPIs, sortable strategy tables, native SVG charts, reliability breakdown, cost transparency, and dark/print modes. A synthetic demo can be generated locally with `python -m examples.benchmark.generate_html_demo`.

## GitHub Action

Use the composite action in `action.yml` with `permissions: contents: read`, `fetch-depth: 0`, and an external trusted contract. See [GitHub Action Guide](docs/github-action.md).

## Available Adapters

Convert API usage logs (`openai`, `anthropic`, `gemini`, `generic`) into `LedgerEvent` JSONL records with `patchtally convert`. See [Adapters](docs/adapters.md).

## Metrics Explained

- **Attempts to Verified**: 1-based rank of the first `VERIFIED` attempt in a run (`null` if never verified).
- **First Pass Rate**: Evaluable runs verified on attempt 1 divided by all evaluable runs.
- **Cost per Verified Run**: Total API cost across **all** runs (including failures and abandoned runs) divided by verified runs; `null` when any cost is unknown.

See [Metrics](docs/metrics.md).

## Security and Limitations

- `VERIFIED` covers the stated checks for the tested snapshot. Production readiness still requires review.
- Strict execution requires Docker; `verify` without `--task` performs Git scope preflight only.
- See [Limitations](docs/limitations.md) and [SECURITY.md](SECURITY.md).

## Roadmap

- Additional native log adapters and CI workflow templates.
- Public reproducible benchmark tasks.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
