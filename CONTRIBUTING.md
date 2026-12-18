# Contributing to PatchTally

Thank you for your interest in contributing to PatchTally.

## Development Setup

Requirements: Python 3.12+, Git, and Docker (for sandbox execution tests).

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[test]"
python -m pytest -q
```

## Guidelines

- Keep changes focused, well-typed, and covered by independent `pytest` tests.
- Never add runtime dependencies without discussing the trade-offs first.
- Preserve `Decimal` arithmetic for costs and `None` (`null`) for unknown values—never coerce missing costs to `0`.
- Never commit secrets, API keys, private logs, or real provider credentials.
- Use synthetic fixtures for adapter and benchmark tests.

## Pull Request Process

1. Ensure all unit tests pass (`python -m pytest -q`).
2. Update relevant documentation in `docs/` when changing CLI options or schemas.
3. Keep PRs small and explain the problem being solved.
