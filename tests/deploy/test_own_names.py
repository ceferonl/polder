"""Issue #462: a name of our own has no srdp, and no old name comes back outside the history."""

import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from tests.deploy.test_cloud_names import tracked_lines

REPO_ROOT = Path(__file__).resolve().parents[2]
HISTORY = ("docs/specs/", "docs/research/", "docs/adr/", "spikes/", "CHANGELOG.md", "DEMO-CHANGES.md")
OLD_GITOPS_FOLDER = re.compile(r"gitops/srdp\b|(?<![\w/])srdp/(base|ovhcloud|scaleway)\b|\.\./srdp/")


@dataclass(frozen=True)
class Allowed:
    """A line that keeps an old name: its file, a pattern that the line matches and the reason."""

    path: str
    pattern: str
    reason: str


ALLOWED: tuple[Allowed, ...] = ()


def old_name_hits(pattern: re.Pattern[str]) -> list[str]:
    """Return each line outside the history and ALLOWED that matches the pattern, as path:line: text."""
    own = Path(__file__).relative_to(REPO_ROOT).as_posix()
    return [
        f"{name}:{number}: {line}"
        for name, number, line in tracked_lines()
        if name != own
        and not name.startswith(HISTORY)
        and pattern.search(line)
        and not any(a.path == name and re.search(a.pattern, line) for a in ALLOWED)
    ]


def test_no_old_gitops_folder() -> None:
    """The folder is deploy/gitops/lakehouse, and no file names the old folder."""
    assert not (REPO_ROOT / "deploy/gitops/srdp").exists()
    assert (REPO_ROOT / "deploy/gitops/lakehouse/base/helmchart.yaml").is_file()
    assert old_name_hits(OLD_GITOPS_FOLDER) == []


@pytest.mark.parametrize(
    "convention",
    [
        "`src/srdp`",
        "`srdp.toml`",
        "`SRDP_`",
        "`*.srdp.localhost`",
        "`srdp-chart`",
        "`srdp-traefik`",
        "`integration/srdp-*`",
        "`srdp-lake-compare`",
        "`srdp-dagster-code-hr`",
        "Volumes `srdp-*`",
        "`srdp.asset`",
        "`.srdp`",
    ],
)
def test_reference_lists_convention(convention: str) -> None:
    """docs/reference/srdp.md names each convention that keeps srdp."""
    text = (REPO_ROOT / "docs/reference/srdp.md").read_text()
    section = text.split("## Waar `srdp` in een naam blijft", 1)[1].split("\n## ", 1)[0]
    assert convention in section


def test_instructions_hold_the_rule() -> None:
    """The naming rules point to the list of conventions."""
    text = (REPO_ROOT / ".github/instructions/names.instructions.md").read_text()
    assert "docs/reference/srdp.md" in text
    assert "`5512ad0`" in text
