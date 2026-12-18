# GitHub Action

`action.yml` defines a GitHub Composite Action that installs PatchTally from `$GITHUB_ACTION_PATH` and runs `patchtally verify`.

## Inputs & Outputs

- **Inputs**: `task-file`, `claimed-done`, `claims-file`, `output-directory`, `python-version`.
- **Outputs**: `status`, `false-done`, `report-path`, `summary-path`.

## Security Checklist

- Use `permissions: contents: read`.
- Never use `pull_request_target` for untrusted PR verification.
- Checkout with `fetch-depth: 0` so Git `merge-base` and `base_sha` are available.
- Preload the digest-pinned Docker image (`image@sha256:...`) before invoking the action.
- Keep `task.yaml` and `/acceptance/` outside the candidate repository.
- Inputs are passed via `env:` variables (no direct `${{ inputs.* }}` interpolation in `run:` scripts).
- `UNVERIFIABLE` never exits with code `0`.

See `examples/github/patchtally.yml` and `examples/github/README.md`.

[Configure the example workflow](../examples/github/README.md) before use. The action expects a fresh output directory outside the candidate. A relative path uses the runner temporary directory. `PATCHTALLY_CANDIDATE` selects the checkout to verify and defaults to the current directory. Use absolute paths for external contracts and claims. Never run a local action copied from a PR checkout.

An omitted task file selects daily preflight, which cannot return VERIFIED. Setup failures can stop the job before report files are written. A completed verification preserves exit codes 0, 1 and 2. Use an artifact upload step with `if: always()`. Review the [GitHub guidance on secure use](https://docs.github.com/en/actions/reference/security/secure-use) before rollout.
