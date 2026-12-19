<img src="docs/assets/mark.svg" width="64" alt="">

# PatchTally

**Scan · Verify · Measure**

Measure what it takes to get AI-generated work verified.

An agent says a fix is done. Which files changed? Did the failing test actually turn green? How many attempts did it take? PatchTally answers these questions locally with Git, independent tests and a run history.

Free for everyone under [Apache-2.0](LICENSE). All features are included. No account, API key or model subscription required. See the [0.1.0b1 beta guide](docs/beta.md) for a five-minute trial and feedback instructions.

![Terminal demo showing an incomplete fix, a verified fix and an interrupted check](docs/assets/demo.gif)

## Install from source

Use Python 3.12+ and Git. The commands below assume a POSIX shell and access to the repository.

```bash
git clone https://github.com/heykelm/patchtally.git
cd patchtally
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

## 1. Scan a working tree

```bash
patchtally scan
patchtally scan /path/to/repo --fail-on critical --json
```

Inspect changed paths, untracked files and likely test directories. A modified CI workflow or a new unignored `.env.local` triggers exit code 1. Add `--fail-on critical` to also catch warnings classified as critical, such as a new private key filename. Scan uses built-in rules. It never calls a model.

Connect an agent through [MCP](docs/mcp.md) for compact summaries. Check [what gets shared](docs/privacy.md) before requesting full output.

## 2. Verify a fix

From this checkout, try the scripted example with Docker running. The first image build may need internet access.

```bash
python examples/demo.py --check-isolation
```

| Verdict | What happens in this example |
| --- | --- |
| `FALSE_DONE` | The agent claims success while a leap-day test still fails. |
| `VERIFIED` | The same test fails on the base commit and passes after the fix. |
| `UNVERIFIABLE` | The candidate exits before the test runner can finish. |

In your own repository, `patchtally init` creates a policy. Plain `patchtally verify` previews scope and pending checks. For actual test execution, supply a [trusted task and acceptance suite](docs/verification.md) with `patchtally verify --task /trusted/task.yaml`. A verdict covers the declared checks. Read the [limitations](docs/limitations.md) before relying on it.

## 3. Measure attempts and costs

Try the bundled [synthetic benchmark](docs/benchmark.md) from the project root.

```bash
patchtally report --ledger examples/benchmark/events.jsonl --html --synthetic --output ./reports
patchtally compare --ledger examples/benchmark/events.jsonl --by strategy
```

Use [adapters](docs/adapters.md) and `patchtally import` to build your own ledger. Unknown API costs stay unknown. [Metrics](docs/metrics.md) explains how attempts and verified runs are counted.

## More

[Getting started](docs/getting-started.md) · [CLI reference](docs/cli-reference.md) · [GitHub Action](docs/github-action.md) · [Architecture](docs/architecture.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)
