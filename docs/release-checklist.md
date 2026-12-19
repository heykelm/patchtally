# Release checklist

## Local beta candidate

- [x] Apache-2.0 license and repository links for heykelm/patchtally.
- [ ] Run `python -m pytest -q` on Python 3.12, 3.13 and 3.14 against the final code.
- [ ] Build from a clean checkout with `python -m build` and run `python -m twine check --strict dist/*`.
- [ ] Inspect both archives for unintended files and confirm the wheel includes the HTML template.
- [ ] In a fresh virtual environment install the wheel, run `patchtally --help`, scan a repository and generate the synthetic HTML report.
- [ ] Run `python examples/demo.py --check-isolation` with the installed wheel and confirm FALSE_DONE, VERIFIED and UNVERIFIABLE.

## Production

- [ ] Confirm all CI jobs on the intended release commit, including the Docker demo.
- [ ] Exercise the composite Action in a separate repository on a real pull request with a trusted contract. Check failed and successful reports.
- [ ] Obtain independent review of Git snapshots, Docker isolation, the Action, MCP data exposure and HTML output. Resolve blocking findings.
- [ ] Review compatibility, limitations, version and changelog. Record the commit and artifact hashes.
- [ ] Agree on the release audience and obtain authorization before publishing a tag or GitHub release.

## Optional PyPI distribution

- [ ] Check the project name and publishing permissions. Verify metadata, documentation links and assets.
- [ ] With authorization, test installation from TestPyPI before publishing the reviewed artifacts on PyPI.
