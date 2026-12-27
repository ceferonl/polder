"""Offline check that the demo sources and docs use the word "fictief" and not "verzonnen"."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN_WORD = "verzonnen"


def test_no_invented_wording():
    """No file in e2e/ or docs/demo/ contains the word verzonnen."""
    files = sorted([*(REPO_ROOT / "e2e").rglob("*.py"), *(REPO_ROOT / "docs" / "demo").rglob("*.md")])
    hits = [
        str(path.relative_to(REPO_ROOT)) for path in files if FORBIDDEN_WORD in path.read_text(encoding="utf-8").lower()
    ]
    assert not hits, f"'{FORBIDDEN_WORD}' found in: {', '.join(hits)}"
