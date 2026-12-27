# SPDX-License-Identifier: MPL-2.0
"""docs/reference/roadmap.md orders all later work by moment and keeps its links whole."""

import re
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ROADMAP = REPO_ROOT / "docs" / "reference" / "roadmap.md"

LINK = re.compile(r"\]\(([^)\s]+)\)")
LINK_TARGET = re.compile(r"\]\([^)]*\)")
# A sentence can start with a capital, a digit, a link or code.
SENTENCE_BREAK = re.compile(r"[.!?]\s+(?=[A-ZÀ-Þ0-9\[`])")
FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
HEADING = re.compile(r"^#{1,6} (.+)$", re.MULTILINE)
OVERVIEW_LINE = re.compile(r"^(\d+\. )\[([^\]]+)\]\(#([^)]+)\)\. (.+)$", re.MULTILINE)
MOMENT = re.compile(r"\d+\. ")
EUROPE = "Volledig Europees"
# Split, so that this module does not name the removed file itself.
OLD_LIST = "keuzes-nu-" + "en-later"


def roadmap() -> str:
    """Return the text of the roadmap."""
    return ROADMAP.read_text(encoding="utf-8")


def sections(text: str) -> dict[str, str]:
    """Return the body of each `## ` section by its heading, in order."""
    parts = re.split(r"^## (.+)$", text, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def topic_rows(section: str) -> list[list[str]]:
    """Return the cells of each table row, without the header and divider rows."""
    tables = re.findall(r"(?:^\|.*\n?)+", section, flags=re.MULTILINE)
    return [
        [cell.strip() for cell in line.strip("|").split("|")] for table in tables for line in table.splitlines()[2:]
    ]


def sentences(cell: str) -> int:
    """Return the number of sentences in a table cell."""
    return len(SENTENCE_BREAK.findall(LINK_TARGET.sub("]", cell).strip())) + 1


def slug(heading: str) -> str:
    """Return the anchor of a heading."""
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def anchors(path: Path) -> set[str]:
    """Return the anchors of the headings in a Markdown file."""
    text = FENCE.sub("", path.read_text(encoding="utf-8"))
    return {slug(heading) for heading in HEADING.findall(text)}


def test_relative_links_exist() -> None:
    """Each relative link in the roadmap points to an existing file."""
    targets = [target for target in LINK.findall(roadmap()) if not target.startswith(("http", "#"))]
    assert targets
    assert [target for target in targets if not (ROADMAP.parent / target.split("#")[0]).is_file()] == []


def test_anchors_exist() -> None:
    """Each anchor in the roadmap is a heading of its target."""
    links = [link for link in LINK.findall(roadmap()) if "#" in link and not link.startswith("http")]
    assert links
    missing: list[str] = []
    for link in links:
        file_name, anchor = link.split("#", 1)
        target = ROADMAP.parent / file_name if file_name else ROADMAP
        if target.suffix == ".md" and anchor not in anchors(target):
            missing.append(link)
    assert missing == []


def test_overview_comes_first() -> None:
    """The first section of the roadmap is the overview."""
    assert next(iter(sections(roadmap()))) == "Overzicht"


def test_overview_names_each_moment() -> None:
    """The overview has one sentence for each moment, in order."""
    parts = sections(roadmap())
    lines = OVERVIEW_LINE.findall(parts.get("Overzicht", ""))
    assert lines
    assert [number + title for number, title, _, _ in lines] == [name for name in parts if MOMENT.match(name)]
    assert [anchor for _, _, anchor, _ in lines] == [slug(number + title) for number, title, _, _ in lines]
    assert [sentences(description) for *_, description in lines] == [1] * len(lines)


def test_topics_are_in_a_moment() -> None:
    """Every table lies under a moment or in the European part."""
    text = roadmap()
    intro = re.split(r"^## ", text, flags=re.MULTILINE)[0]
    assert topic_rows(intro) == []
    parts = sections(text)
    outside = [name for name, body in parts.items() if topic_rows(body) and name != EUROPE and not MOMENT.match(name)]
    assert outside == []


def test_rows_have_two_sentences() -> None:
    """No cell of a roadmap row has more than two sentences."""
    rows = topic_rows(roadmap())
    assert rows
    assert [cell for row in rows for cell in row if sentences(cell) > 2] == []


def test_sentences_counts() -> None:
    """The counter sees two sentences, and no break in a version or a link."""
    assert sentences("Een zin. Nog een zin.") == 2
    assert sentences("Eén ding. `x` wist niets. [Spike](x) toont dat. 3 nodes zijn nodig.") == 4
    assert sentences("Versie 2.0.1 op [a](b. C.md)") == 1


def test_old_list_is_gone() -> None:
    """No tracked file names the removed list of choices."""
    git = shutil.which("git")
    assert git
    # Fixed argv, no shell: every argument comes from this test module.
    result = subprocess.run(  # noqa: S603
        [git, "grep", "--files-with-matches", "-e", OLD_LIST],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # git grep exits 1 without a match, and higher on an error.
    assert result.returncode in (0, 1), result.stderr
    assert result.stdout.splitlines() == []
