<img src="docs/assets/mark.svg" width="64" alt="">

# PatchTally

> **Don’t trust ‘Done.’ Verify it.**

**Runs before code review.** PatchTally is a deterministic, zero-LLM, zero-token verification layer that checks whether a coding agent actually did the job: declared checks pass, forbidden and out-of-scope files stay untouched, and completion claims are not `FALSE_DONE`. It also tracks honest agent reliability and cost-to-verified from local run history.

**Scan · Verify · Measure**

Measure what it takes to get AI-generated work verified.

An agent says a fix is done. Which files changed? Did the failing test actually turn green? How many attempts did it take? PatchTally answers these questions locally with Git, independent tests and a run history.

Free for everyone under [Apache-2.0](LICENSE). All features are included. No account, API key or model subscription required. See the [0.1.0b1 beta guide](docs/beta.md) for a five-minute trial and feedback instructions.

## Choose your version (`v0.1` vs `v0.2`)

PatchTally ships as **one repository** with two ways to use it — pick the one that fits your workflow:

| Version | Best for | What's included | GitHub required? |
| --- | --- | --- | --- |
| **`v0.1`** *(tag [`v0.1.0b1`](https://github.com/heykelm/patchtally/releases/tag/v0.1.0b1))* | Devs who want the lightest guardrail inside their IDE or CI | `patchtally scan`, `verify`, `mcp` (Cursor / Codex / Antigravity), `watch` (0-egress OS notifications), GitHub Action | No (optional for PR Action) |
| **`v0.2`** *(branch `feat/v0.2-init-vibecoder`)* | Vibe coders & teams who want zero-config setup and a visual local workspace | Everything in `v0.1` **plus** `patchtally init`, leak detection & redaction, read-only MCP verify, and the optional local [`dashboard/`](dashboard/README.md) (`Browse…`, 1-click local Git safety net, `Ready to ship` / `Needs review`, `Fix Handoff`, opt-in read-only CLI second opinion) | **No** (100% local) |

### Quick start — `v0.1` (CLI + MCP, zero Node)

```bash
uvx --from git+https://github.com/heykelm/patchtally.git@v0.1.0b1 patchtally scan /path/to/repo
uvx --from git+https://github.com/heykelm/patchtally.git@v0.1.0b1 patchtally watch /path/to/repo
```

### Quick start — `v0.2` (CLI + optional visual Dashboard)

```bash
git clone -b feat/v0.2-init-vibecoder https://github.com/heykelm/patchtally.git
cd patchtally/dashboard
python3 -m venv .venv && .venv/bin/pip install -e .. -e .
npm --prefix web ci && npm --prefix web run build
./start.command
```

> Open `http://127.0.0.1:8724`, paste the printed token, and click **Add repository… → Browse…** (no GitHub account required — non-Git folders get a 1-click **Enable safety net** button).

## MCP Quickstart (Cursor, Codex, Antigravity)

Connect PatchTally in under 60 seconds. These configs need no clone and no virtualenv. Install [uv](https://docs.astral.sh/uv/) so `uvx` is on `PATH`. PatchTally needs Git and Python 3.12+.

<a href="cursor://anysphere.cursor-deeplink/mcp/install?name=patchtally&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJnaXQraHR0cHM6Ly9naXRodWIuY29tL2hleWtlbG0vcGF0Y2h0YWxseS5naXQiLCJwYXRjaHRhbGx5IiwibWNwIl19"><strong>Add to Cursor</strong></a>

```
cursor://anysphere.cursor-deeplink/mcp/install?name=patchtally&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJnaXQraHR0cHM6Ly9naXRodWIuY29tL2hleWtlbG0vcGF0Y2h0YWxseS5naXQiLCJwYXRjaHRhbGx5IiwibWNwIl19
```

### Cursor (`~/.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "patchtally": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/heykelm/patchtally.git", "patchtally", "mcp"]
    }
  }
}
```

### Codex (`~/.codex/config.toml`)

```toml
[mcp_servers.patchtally]
command = "uvx"
args = ["--from", "git+https://github.com/heykelm/patchtally.git", "patchtally", "mcp"]
```

### Antigravity (`~/.gemini/config/mcp_config.json`)

```json
{
  "mcpServers": {
    "patchtally": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/heykelm/patchtally.git", "patchtally", "mcp"]
    }
  }
}
```

Once PatchTally is published on PyPI, `uvx patchtally mcp` can be used directly.

Reload the client after saving. The agent can then call `patchtally_scan` and `patchtally_verify` with the repository `path`. Compact results omit local filenames by default. See [MCP](docs/mcp.md) and [privacy](docs/privacy.md).

Use MCP verification only with trusted projects. It runs configured or detected commands locally. Use `patchtally_scan` for inspection without executing project checks.

### Global rule (paste once)

Copy these two lines into Cursor User Rules, `~/.codex/AGENTS.md`, or Antigravity global rules:

```
Before declaring any coding task finished, call patchtally_verify with claimed_done: true.
If the verdict is FALSE_DONE, fix the failing checks or scope violations before answering.
```

`.patchtally.yml` (`patchtally init`) is optional. Zero-config auto-detection works out of the box. Add `.patchtally.yml` only for custom test commands, monorepos, or extra protected paths.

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

### Secret detection in diffs

PatchTally scans **added lines only** (`+`) with zero runtime dependencies and zero network/LLM calls. Pattern design is inspired by [gitleaks](https://github.com/gitleaks/gitleaks) (MIT License — see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).

- **Detected (`high` confidence — blocking):** AWS access keys (`AKIA...`/`ASIA...`), Stripe live keys (`sk_live_...`, `rk_live_...`), GitHub tokens (`ghp_...`, `gho_...`, `github_pat_...`), Resend keys (`re_...`), Slack tokens (`xox...`), OpenAI keys (`sk-...`), private keys (`-----BEGIN ... PRIVATE KEY-----`), JWTs (`eyJ...`), Supabase `service_role` keys (`service_role` JWTs and `sb_secret_...`), and connection URLs containing a password (`postgres://user:pass@...`, `mysql://...`, `mongodb://...`, `redis://...`).
- **Detected (`medium` confidence — warning, non-blocking):** Google API keys (`AIza...`, including public browser Google Maps keys — flagged with a reminder to verify domain / HTTP referrer restrictions without blocking `verify`), and strings of at least 20 characters assigned to a credential-like name (`key`, `secret`, `token`, `password`, `passwd`, `api_key`, `auth`, `credential`) when Shannon entropy exceeds configurable thresholds (hex alphabet max 4 bits/char, base64 alphabet max 6 bits/char). Standalone strings are never flagged on entropy alone.
- **Not detected / ignored:** Deleted lines and diff context, lockfiles (`package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, etc.), minified files (`*.min.*`), `dist/` and `build/` directories, binary files, `data:image/...` base64 URIs, Supabase public `anon` JWTs, UUIDs, standalone commit SHAs, `sha512-` integrity hashes, and obvious placeholders (`xxx`, `changeme`, `your_key_here`, `example`).
- **Masking:** Full secrets are never printed or returned. Values are masked to keep at most the first 4 and last 4 characters (e.g. `sk_l…a3f9`).
- **Allowing a line explicitly:** Add `patchtally:allow-secret` as an inline comment on that line. Suppressed lines are still reported under `allowed_secrets` so reviewers can audit them.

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

In your own Git repository, start with the following commands.

```bash
patchtally init
patchtally verify --no-run-checks
# Review .patchtally.yml and project scripts before running them locally.
patchtally verify
```

Even without unit tests, PatchTally can use type checks, lint, builds or a Git whitespace check. Terminal failures include a fix prompt. Review it before sharing. Redirected output stays JSON. See [init options](docs/cli-reference.md) for editor rules and the opt-in pre-push hook.

For isolated verification, supply a [trusted task and acceptance suite](docs/verification.md) with `patchtally verify --task /trusted/task.yaml`. A verdict covers the declared checks. Read the [limitations](docs/limitations.md) before relying on it.

## 3. Measure attempts and costs

Try the bundled [synthetic benchmark](docs/benchmark.md) from the project root.

```bash
patchtally report --ledger examples/benchmark/events.jsonl --html --synthetic --output ./reports
patchtally compare --ledger examples/benchmark/events.jsonl --by strategy
```

Use [adapters](docs/adapters.md) and `patchtally import` to build your own ledger. Unknown API costs stay unknown. [Metrics](docs/metrics.md) explains how attempts and verified runs are counted.

## Optional local dashboard (`dashboard/`)

Prefer a visual interface? `dashboard/` provides an optional, local-only companion UI built on top of `patchtally scan`: native folder picker (`Browse…`), command composer, severity-grouped `Findings`, zero-secret `Fix Handoff`, zero-egress watcher, and opt-in read-only second opinions via locally installed CLIs (`codex`, `claude`, `agy`).

The core `patchtally` CLI, MCP server, and GitHub Action remain zero-Node and zero-database. See [dashboard/README.md](dashboard/README.md).

## More

[Getting started](docs/getting-started.md) · [CLI reference](docs/cli-reference.md) · [GitHub Action](docs/github-action.md) · [Architecture](docs/architecture.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)
