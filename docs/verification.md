# Verification & Verdicts

## The Five Verdicts

1. **REGRESSION**: A previously passing baseline test failed on the candidate. Priority 1 verdict; also triggers `false_done` when completion was claimed.
2. **FALSE_DONE**: Completion was claimed (`--claimed-done` or `claims.json`) or a specific claim was contradicted while mandatory checks or scope rules failed.
3. **UNVERIFIABLE**: Decisive proof is unavailable (Docker error, missing/ambiguous Git base, collection failure, or invalid configuration). Never treated as success.
4. **PARTIAL**: Contract is incomplete without a false completion claim or regression (for example, checks are still pending).
5. **VERIFIED**: All mandatory checks passed on the candidate with no contradictions or scope violations.

## Limits of `VERIFIED`

Local `VERIFIED` covers the configured checks run on the working tree. Strict verification additionally records the frozen snapshot and pinned image digest. It does not guarantee production readiness, security outside the test suite, or requirements not covered by acceptance tests.

## YAML Contracts & `claims.json`

- **Strict `task.yaml`**: Requires `version: 1`, `id`, `objective`, `base_sha` (ancestor of `HEAD`), digest-pinned `image@sha256:...`, `scope`, `checks` (with at least one `pytest` check targeting `/acceptance/`), and `budget`.
- **Candidate fixture & Docker isolation**: `sandbox.py` exports clean `base` and `candidate` trees (rejecting symlinks and submodules in strict trees) and mounts `/acceptance/` read-only with networking disabled.
- **Optional `claims.json`**: Agents may emit `PATCHTALLY_CLAIMS` JSON (`done`, `changed`, `passed`). Missing claims are never penalized on their own; contradicted claims yield `FALSE_DONE`.

## Acceptance test example

Supply one path under `/acceptance` or `/baseline_tests` for each pytest check and a nonempty `expected_cases` list. A passing test must call the provided fixture. The approved pytest process and each synchronous candidate function call run in separate containers. Arguments and results must be JSON values.

```python
def test_leap_day(candidate):
    assert candidate("dates", "valid", "2024-02-29") is True
```

For `acceptance/test_dates.py` use `expected_cases: ["test_dates.py::test_leap_day"]`. The `fail_to_pass` baseline requires an observed failure in a required test on the base. The [local demo](../examples/demo.py) builds a complete contract, runs the checks and validates the verdicts.

```bash
python examples/demo.py --check-isolation
```

A claim file for a change to dates.py could contain `{"done":true,"changed":["dates.py"],"passed":[]}`. Supply it with `--claims ../claims.json`. A claim does not prove that the agent ran the tests.
