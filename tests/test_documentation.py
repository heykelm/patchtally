import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_DOCS = [
    ROOT / "docs" / "beta.md",
    ROOT / "docs" / "privacy.md",
    ROOT / "docs" / "mcp.md",
    ROOT / "README.md",
    ROOT / "CONTRIBUTING.md",
    ROOT / "SECURITY.md",
    ROOT / "CHANGELOG.md",
    ROOT / "CODE_OF_CONDUCT.md",
    ROOT / "docs" / "getting-started.md",
    ROOT / "docs" / "cli-reference.md",
    ROOT / "docs" / "architecture.md",
    ROOT / "docs" / "verification.md",
    ROOT / "docs" / "metrics.md",
    ROOT / "docs" / "adapters.md",
    ROOT / "docs" / "github-action.md",
    ROOT / "docs" / "benchmark.md",
    ROOT / "docs" / "limitations.md",
    ROOT / "docs" / "release-checklist.md",
]


def test_all_required_documentation_files_exist() -> None:
    for doc in REQUIRED_DOCS:
        assert doc.is_file(), f"Missing documentation file: {doc}"
        assert doc.read_text(encoding="utf-8").strip()


def test_readme_public_positioning_and_no_forbidden_claims() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Measure what it takes to get AI-generated work verified." in text
    assert "img.shields.io" not in text
    assert "pypi.org/project" not in text
    assert "heykelm/patchtally" in text
    assert "examples/demo.py --check-isolation" in text


def test_no_private_paths_or_invented_emails_in_public_docs() -> None:
    for doc in REQUIRED_DOCS:
        text = doc.read_text(encoding="utf-8")
        assert "/Users/" not in text
        assert "/home/" not in text
        assert "security@" not in text


def test_benchmark_doc_numbers_and_synthetic_disclaimer() -> None:
    text = (ROOT / "docs" / "benchmark.md").read_text(encoding="utf-8")
    assert "synthetic" in text.lower()
    for token in ("30 tasks", "120 runs", "168 attempts", "368 events", "111 verified runs", "77"):
        assert token in text


def test_relative_markdown_links_resolve() -> None:
    link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
    for doc in REQUIRED_DOCS:
        text = doc.read_text(encoding="utf-8")
        for target in link_re.findall(text):
            if target.startswith(("http://", "https://", "#")):
                continue
            target_path = target.split("#", 1)[0]
            resolved = (doc.parent / target_path).resolve()
            assert resolved.exists(), f"Broken link {target} in {doc}"
