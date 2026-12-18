# Verify a pull request

Use a GitHub-hosted Linux runner. Configure an accessible verifier repository and trusted policy before enabling the example.

1. Copy the workflow to the target repository's `.github/workflows/` directory. Review and protect the workflow and policy.
2. Set repository variables `PATCHTALLY_REPOSITORY` (public owner/repository), `PATCHTALLY_SHA` (reviewed 40-character commit) and `PATCHTALLY_IMAGE` (public image pinned by SHA-256, with Python and pytest).
3. Commit `.patchtally-ci/task.yaml` and `.patchtally-ci/acceptance/` to the base branch. Use `base_sha: "__BASE_SHA__"` and `image: "__IMAGE__"` in the template. Set the scope, objective, budget and required test IDs. See the [verification guide](../../docs/verification.md).
4. The example verifies the PR merge commit. The candidate, base policy and verifier occupy separate checkouts. The workflow asserts completion on each run. Remove that input if a PR does not represent a completion claim.
5. The job summary shows the verdict. Download the report artifact even on verification failure.

A PR can propose changes to the workflow itself. Enforce an independently maintained required workflow before using the result as a merge gate. Use ephemeral runners, read-only permissions and no secrets. Avoid privileged triggers and persistent self-hosted runners.
