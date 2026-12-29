"""The comparison of the clouds judges every environment and gives every deviation a place."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
NOTE = REPO_ROOT / "docs" / "research" / "2026-12-29-vergelijking-clouds.md"
DEPLOY = REPO_ROOT / "docs" / "architecture" / "deploy.md"
ENVIRONMENTS = ["OVHcloud", "Azure", "Developer platform (op papier)", "Scaleway"]
COMPONENT_HEADER = ["Onderdeel", *ENVIRONMENTS, "Advies"]
LINK_HEADER = ["Koppeling", *ENVIRONMENTS]
DEVIATION_HEADER = ["Afwijking", "Gezien op", "Plek", "Reden", "Issue"]
RUN_VERDICTS = ("Werkte", "Omweg", "Faalde", "Niet getest")
PLACES = {"kern", "deployment per provider", "instelling"}
RUN_PULL_REQUESTS = ("452", "456", "652", "657")


def section(path: Path, heading: str) -> str:
    """Return the text under a heading, up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert heading in lines, f"{path.name} has no heading {heading!r}"
    body: list[str] = []
    for line in lines[lines.index(heading) + 1 :]:
        if re.match(rf"#{{1,{level}}} ", line):
            break
        body.append(line)
    return "\n".join(body)


def table(text: str) -> list[list[str]]:
    """Return the cells of the first table in a text, without the separator row."""
    rows: list[list[str]] = []
    for line in text.splitlines():
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif rows:
            break
    assert len(rows) > 2, "the text has no table with rows"
    return [rows[0], *rows[2:]]


def assert_judged(heading: str, header: list[str]) -> None:
    """Every row under the heading fills each column and judges each environment."""
    rows = table(section(NOTE, heading))
    assert rows[0] == header
    for row in rows[1:]:
        assert len(row) == len(header), row
        assert all(row), row
        cells = dict(zip(header, row, strict=True))
        for environment in ENVIRONMENTS:
            expected = "Op papier" if environment == "Developer platform (op papier)" else RUN_VERDICTS
            assert cells[environment].startswith(expected), f"{row[0]}, {environment}: {cells[environment]}"


def test_components_are_judged() -> None:
    """Every component has a verdict per environment and an advice."""
    assert_judged("## Onderdelen", COMPONENT_HEADER)


def test_links_are_judged() -> None:
    """Every link has a verdict per environment."""
    assert_judged("## Koppelingen", LINK_HEADER)


def test_deviations_have_a_place() -> None:
    """Every deviation belongs to the core, a provider deployment or the institution."""
    rows = table(section(NOTE, "## Afwijkingen en hun plek"))
    assert rows[0] == DEVIATION_HEADER
    for row in rows[1:]:
        assert row[DEVIATION_HEADER.index("Plek")] in PLACES, row


def test_core_deviations_name_an_issue() -> None:
    """Every deviation of the core names an issue."""
    rows = table(section(NOTE, "## Afwijkingen en hun plek"))
    core = [row for row in rows[1:] if row[DEVIATION_HEADER.index("Plek")] == "kern"]
    assert core
    for row in core:
        assert re.search(r"#\d+", row[DEVIATION_HEADER.index("Issue")]), row


def test_deploy_links_the_comparison() -> None:
    """The deploy document links the note and the pull requests of the test runs."""
    clouds = section(DEPLOY, "### Clouds")
    assert NOTE.name in clouds
    for number in RUN_PULL_REQUESTS:
        assert f"/pull/{number}" in clouds
