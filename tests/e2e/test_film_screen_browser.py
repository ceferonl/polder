"""Tests of `FilmScreen` in a real Chromium, skipped when the browser is not installed."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from film_screen import FilmScreen, RingError
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright
from record import scan_frame
from secret_guard import SecretGuard, SecretLeakError, private_findings

FLASH_SCRIPT = """() => {
  document.body.textContent = "host 10.0.0.1";
  setTimeout(() => { document.body.textContent = "schoon"; }, 1500);
}"""
SHADOW_SCRIPT = """(inner) => {
  const host = document.body.appendChild(document.createElement("div"));
  host.attachShadow({ mode: "open" }).innerHTML = inner;
}"""
FRESH_GRID = "[role=grid]:not([data-stale])"
FORM_KEY = "k0123456789abcdef0123456789abcdef"


def _grid(values: tuple[str, str], stale: str = "") -> str:
    rows = "".join(
        f"<div role='row'><div role='rowheader'>{number}</div>"
        f"<div role='gridcell'>100042-1</div><div role='gridcell'> {value} </div></div>"
        for number, value in enumerate(values, start=1)
    )
    return f"<div role='grid' {stale}>{rows}</div>"


GRIDS = _grid(("0.6000", "1.0000"), "data-stale") + _grid(("0.6000", "1.0000"))


@pytest.fixture
def page() -> Iterator[Page]:
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except PlaywrightError:
            pytest.skip("Chromium is not installed")
        yield browser.new_page()
        browser.close()


def _film(page: Page, folder: Path, html: str) -> None:
    page.set_content(html)
    FilmScreen(page, SecretGuard({}), folder).film("01", ("Stap een.",), "gezien")


def test_clean_page_is_filmed(page: Page, tmp_path: Path) -> None:
    """A clean page gives a video file."""
    _film(page, tmp_path, "<style>p::after { content: '' }</style><p>schoon</p>")

    assert (tmp_path / "01.webm").stat().st_size > 0


@pytest.mark.parametrize(
    "shown",
    [
        "<input placeholder='iemand@example.org'>",
        "<textarea placeholder='iemand@example.org'></textarea>",
    ],
    ids=["input", "textarea"],
)
def test_placeholder_is_found(page: Page, tmp_path: Path, shown: str) -> None:
    """A visible placeholder counts as shown."""
    with pytest.raises(SecretLeakError, match="email in 01 field"):
        _film(page, tmp_path, shown)


def test_hidden_form_key_is_skipped(page: Page) -> None:
    """The hidden form key of the Zitadel login page is no account id."""
    page.set_content(f"<input type='hidden' name='$ACTION_KEY' value='{FORM_KEY}'>")

    assert scan_frame(page.main_frame, private_findings, "01")


@pytest.mark.parametrize(
    "field",
    ["type='text' name='$ACTION_KEY'", "type='hidden' name='tenant'"],
    ids=["visible", "other-name"],
)
def test_other_hash_field_is_found(page: Page, field: str) -> None:
    """A visible field, and a hidden field with another name, still count."""
    page.set_content(f"<input {field} value='{FORM_KEY}'>")

    with pytest.raises(SecretLeakError, match="account id in 01 field"):
        scan_frame(page.main_frame, private_findings, "01")


@pytest.mark.parametrize(
    ("shadow", "place"),
    [
        ("iemand@example.org", "text"),
        ("<p>iemand@example.org</p>", "text"),
        ("<input value='iemand@example.org'>", "field"),
    ],
    ids=["text-node", "element", "field"],
)
def test_shadow_root_is_read(page: Page, tmp_path: Path, shadow: str, place: str) -> None:
    """Text and fields inside an open shadow root count as shown."""
    page.set_content("<body></body>")
    page.evaluate(SHADOW_SCRIPT, shadow)

    with pytest.raises(SecretLeakError, match=f"email in 01 {place}"):
        FilmScreen(page, SecretGuard({}), tmp_path).film("01", ("Stap een.",), "gezien")


def test_value_that_disappears_is_found(page: Page, tmp_path: Path) -> None:
    """An address that shows during a pause and goes away stops the film."""
    page.set_content("<body>schoon</body>")
    screen = FilmScreen(page, SecretGuard({}), tmp_path)

    def during() -> None:
        page.evaluate(FLASH_SCRIPT)
        screen.pause(3)

    with pytest.raises(SecretLeakError, match="ipv4"):
        screen.film("01", ("Stap een.",), "gezien", during=during)

    assert list(tmp_path.iterdir()) == []


def _ringed(page: Page) -> list[tuple[bool, str, str]]:
    """Give stale grid, role and text of every element with an outline."""
    return [
        tuple(found)
        for found in page.evaluate(
            """() => [...document.querySelectorAll("*")]
              .filter((element) => element.style.outline)
              .map((element) => [
                element.closest("[role=grid]").hasAttribute("data-stale"),
                element.getAttribute("role"),
                element.textContent.trim(),
              ])"""
        )
    ]


@pytest.mark.parametrize(("value", "text"), [(0.6, "0.6000"), (1.0, "1.0000")], ids=["fraction", "row-number"])
def test_ring_matches_the_number(page: Page, tmp_path: Path, value: float, text: str) -> None:
    """Only the grid cell with that number in the fresh grid gets a ring, never a row number."""
    page.set_content(GRIDS)

    FilmScreen(page, SecretGuard({}), tmp_path).ring_number(FRESH_GRID, value)

    assert _ringed(page) == [(False, "gridcell", text)]
    assert page.locator("[style*=outline]").evaluate("(cell) => cell.style.outlineOffset") == "-2px"


def test_ring_marks_every_expected_cell(page: Page, tmp_path: Path) -> None:
    """All cells with the number get a ring when that many are expected."""
    page.set_content(_grid(("1.0000", "1")))

    FilmScreen(page, SecretGuard({}), tmp_path).ring_number(FRESH_GRID, 1.0, count=2)

    assert [text for _, _, text in _ringed(page)] == ["1.0000", "1"]


@pytest.mark.parametrize(
    ("values", "value", "found"),
    [(("0.6000", "1.0000"), 0.8, 0), (("1.0000", "1.0000"), 1.0, 2)],
    ids=["missing", "twice"],
)
def test_ring_needs_the_exact_count(
    page: Page, tmp_path: Path, values: tuple[str, str], value: float, found: int
) -> None:
    """Another number of matches is an error and leaves no ring."""
    page.set_content(_grid(values))

    with pytest.raises(RingError, match=f"value {value} in .*: expected 1 cells, found {found}"):
        FilmScreen(page, SecretGuard({}), tmp_path).ring_number(FRESH_GRID, value)

    assert _ringed(page) == []
