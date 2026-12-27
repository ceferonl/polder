"""Tests of the cropped picture of Marquez in a real Chromium, skipped when the browser is not installed."""

import base64
import struct
from collections.abc import Iterator

import marquez_picture as module
import pytest
from marquez_picture import marquez_picture
from overview import Box
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import FloatRect, Page, sync_playwright
from recording_plan import RecordingCheckError
from secret_guard import SecretGuard, SecretLeakError

NODE_WIDTH = 60
HEADER_HEIGHT = 18
GRAPH_TOP = 129
# Reads the red value of the pixels just inside and just outside the left top corner of a rectangle.
CORNER_SCRIPT = """async ([png, x, y]) => {
  const image = new Image();
  image.src = `data:image/png;base64,${png}`;
  await image.decode();
  const canvas = new OffscreenCanvas(image.width, image.height).getContext("2d");
  canvas.drawImage(image, 0, 0);
  return [1, -2].map((step) => canvas.getImageData(x + step, y + step, 1, 1).data[0]);
}"""
NODE_AND_PAGE = [0x11, 0xFF]
KNOWN_SECRET = "fictief-geheim-1"  # noqa: S105  # a made-up value


def _node(kind: str, label: str, x: int, y: int, height: int = HEADER_HEIGHT) -> str:
    """Build a node as Marquez draws it: a label group beside the rectangle, on a graph at half size."""
    return (
        f'<g transform="translate({2 * x} {2 * y})"><g>'
        f'<rect width="{2 * NODE_WIDTH}" height="{2 * height}" fill="#111"></rect>'
        f'<svg width="12" height="12" x="6" y="6"><title>Job</title></svg>'
        f'<g><text font-size="8" x="28" y="10">{kind}</text><text font-size="8" x="28" y="20">{label}</text></g>'
        "</g></g>"
    )


NODES = {
    "bronze-1": _node("DATASET", "ducklake.bronze...", 10, 200),
    "bronze-2": _node("DATASET", "ducklake.bronze...", 10, 350),
    "silver": _node("DATASET", "ducklake.silver...", 200, 180, 90),
    "gold": _node("DATASET", "ducklake.gold.h...", 500, 170, 90),
    "old job": _node("JOB", "/persons", 800, 10),
    "api": _node("DATASET", "/persons", 1000, 380),
    "file": _node("DATASET", "/upload/hr", 1130, 380),
}


def _lineage(nodes: dict[str, str], top: int = GRAPH_TOP) -> str:
    """Build the page: the name of the dataset, the graph, and the small map that repeats the graph."""
    graph = "".join(nodes.values())
    return (
        "<style>body { margin: 0 } div { position: absolute }</style>"
        '<div style="left:482px;top:96px">ducklake.gold.hr_employee</div>'
        '<div style="left:84px;top:640px"><svg width="150" height="74">'
        f'<g transform="scale(0.06)">{graph}</g></svg></div>'
        f'<div style="left:80px;top:{top}px"><svg width="1200" height="589">'
        f'<g transform="scale(0.5)">{graph}</g></svg></div>'
    )


@pytest.fixture
def page() -> Iterator[Page]:
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except PlaywrightError:
            pytest.skip("Chromium is not installed")
        yield browser.new_page(viewport={"width": 1280, "height": 720})
        browser.close()


def test_boxes_per_layer(page: Page) -> None:
    """Each layer has the whole node of each dataset, relative to the crop."""
    page.set_content(_lineage(NODES))

    boxes = marquez_picture(page, SecretGuard({})).boxes

    assert boxes == {
        "bronze": (Box(x=6, y=66, width=60, height=18), Box(x=6, y=216, width=60, height=18)),
        "silver": (Box(x=196, y=46, width=60, height=90),),
        "gold": (Box(x=496, y=36, width=60, height=90),),
        "api": (Box(x=996, y=246, width=60, height=18),),
        "file": (Box(x=1126, y=246, width=60, height=18),),
    }


def test_picture_is_cropped(page: Page) -> None:
    """The PNG has the size of the crop."""
    page.set_content(_lineage(NODES))

    png = marquez_picture(page, SecretGuard({})).png

    assert struct.unpack(">II", png[16:24]) == (1196, 300)


def test_missing_layer_stops(page: Page) -> None:
    """A layer without a dataset stops the recording, also when a job has its label."""
    page.set_content(_lineage({key: node for key, node in NODES.items() if key != "api"}))

    with pytest.raises(RecordingCheckError, match="api"):
        marquez_picture(page, SecretGuard({}))


def test_node_outside_crop_stops(page: Page) -> None:
    """A node that does not fit in the crop stops the recording."""
    page.set_content(_lineage({**NODES, "far": _node("DATASET", "ducklake.bronze...", 10, 550)}))

    with pytest.raises(RecordingCheckError, match="bronze"):
        marquez_picture(page, SecretGuard({}))


@pytest.mark.parametrize(("top", "bronze_y"), [(-160, (40, 190)), (300, (80, 230))], ids=["top", "bottom"])
def test_crop_stays_on_the_page(page: Page, top: int, bronze_y: tuple[int, int]) -> None:
    """Nodes near an edge of the page give a full picture with each rectangle on its node."""
    page.set_content(_lineage(NODES, top))

    picture = marquez_picture(page, SecretGuard({}))

    assert struct.unpack(">II", picture.png[16:24]) == (1196, 300)
    assert tuple(box.y for box in picture.boxes["bronze"]) == bronze_y
    png = base64.b64encode(picture.png).decode()
    corners = [page.evaluate(CORNER_SCRIPT, [png, box.x, box.y]) for box in picture.boxes["bronze"]]
    assert corners == [NODE_AND_PAGE, NODE_AND_PAGE]


@pytest.mark.parametrize(("width", "height"), [(1279, 720), (1280, 299)], ids=["narrow", "low"])
def test_small_viewport_stops(page: Page, width: int, height: int) -> None:
    """A viewport that is smaller than the crop stops the recording."""
    page.set_viewport_size({"width": width, "height": height})
    page.set_content(_lineage(NODES))

    with pytest.raises(RecordingCheckError, match="viewport"):
        marquez_picture(page, SecretGuard({}))


@pytest.mark.parametrize("shown", ["iemand@example.org", KNOWN_SECRET], ids=["email", "known-secret"])
def test_marquez_text_is_scanned(page: Page, monkeypatch: pytest.MonkeyPatch, shown: str) -> None:
    """Private data or a known secret in the graph stops before the screenshot."""
    monkeypatch.setattr(page, "screenshot", lambda **_: pytest.fail("a screenshot was taken"))
    page.set_content(_lineage({**NODES, "leak": _node("JOB", shown, 700, 300)}))

    with pytest.raises(SecretLeakError):
        marquez_picture(page, SecretGuard({"key": KNOWN_SECRET}))


def test_late_text_is_scanned(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    """Text that appears while the screenshot is taken gives no picture."""
    page.set_content(_lineage(NODES))
    screenshot = page.screenshot

    def late(clip: FloatRect, timeout: float) -> bytes:
        page.evaluate("() => document.body.append('iemand@example.org')")
        return screenshot(clip=clip, timeout=timeout)

    monkeypatch.setattr(page, "screenshot", late)

    with pytest.raises(SecretLeakError):
        marquez_picture(page, SecretGuard({}))


def test_unread_page_stops(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    """A page that the scan could not read gives no picture."""
    page.set_content(_lineage(NODES))
    monkeypatch.setattr(module, "scan_frame", lambda *_: False)

    with pytest.raises(RecordingCheckError, match="scan"):
        marquez_picture(page, SecretGuard({}))
