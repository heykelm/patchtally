# Release Checklist

Complete the preflight checks before any upload. Each publication step requires separate maintainer authorization.

- [ ] **License selection**: Choose and add the final `LICENSE` file (e.g., Apache-2.0).
- [ ] **PyPI name check**: Confirm `patchtally` availability on PyPI and TestPyPI.
- [ ] **Remote repository**: Create the public GitHub repository and update project URLs in `pyproject.toml`.
- [ ] **Independent security review**: Audit `sandbox.py`, `gitstate.py`, `action.yml`, and `html_report.py`.
- [ ] **GitHub Actions validation**: Run `.github/workflows/ci.yml` on GitHub across Python 3.12, 3.13, and 3.14.
- [ ] **Build wheel & sdist**: Run `python -m build` and inspect `dist/`.
- [ ] **Clean-environment install**: Install the built wheel in a fresh `venv` and run `patchtally --help`.
- [ ] **HTML template check**: Verify `patchtally/templates/report.html` is bundled inside the wheel.
- [ ] **Example validation**: Re-run `examples/benchmark/generate.py`, `generate_html_demo.py`, and adapter examples.
- [ ] **TestPyPI upload**: Upload to TestPyPI and verify installation.
- [ ] **PyPI upload**: Publish the release artifact to PyPI.
- [ ] **Git tag & GitHub Release**: Tag the release commit and publish release notes from `CHANGELOG.md`.
