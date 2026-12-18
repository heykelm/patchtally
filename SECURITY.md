# Security Policy

## Scope and Threat Model

PatchTally is designed to verify untrusted Git candidates against trusted contracts:
- Strict contracts (`task.yaml`) and `/acceptance/` test suites should live outside the candidate repository.
- Docker sandboxes run without network access, without injected credentials, and without mounting the Docker socket into the candidate container.
- Daily repo mode (`.patchtally.yml` without `--task`) is a local preflight check only and is not a security boundary.

## Reporting a Vulnerability

Please report suspected security issues privately through [GitHub private vulnerability reporting](https://github.com/heykelm/patchtally/security/advisories/new). Do not open public issues with exploit details or sensitive data.

## Handling Sensitive Data

- PatchTally avoids echoing raw file contents or raw invalid JSONL lines in CLI reports.
- Never pass API keys, tokens, or private prompts into `LedgerEvent` records.

Run strict tasks on disposable runners. Remove credentials and sensitive files from both images and working trees. Scope violations do not prevent execution. Tracked files and non-ignored untracked files can reach the candidate container. Keep the approved suite, verifier, image and policy independent from the candidate. Treat artifacts and ledger metadata as private.
