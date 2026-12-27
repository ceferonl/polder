"""Offline check that the demo sources and docs use the word "fictief" and not "verzonnen"."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN_WORD = "verzonnen"


def test_no_invented_wording():
    """No file in e2e/ or docs/demo/ contains the word verzonnen."""
    sources = sorted((REPO_ROOT / "e2e").rglob("*.py"))
    docs = sorted((REPO_ROOT / "docs" / "demo").rglob("*.md"))
    assert sources, "no Python file found in e2e/"
    assert docs, "no Markdown file found in docs/demo/"
    hits = [
        str(path.relative_to(REPO_ROOT))
        for path in [*sources, *docs]
        if FORBIDDEN_WORD in path.read_text(encoding="utf-8").lower()
    ]
    assert not hits, f"'{FORBIDDEN_WORD}' found in: {', '.join(hits)}"
