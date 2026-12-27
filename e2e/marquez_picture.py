"""Take a cropped picture of the lineage in Marquez, with the rectangles of the nodes per layer."""

from collections.abc import Mapping

from overview import Box, Picture
from playwright.sync_api import FloatRect, Page, ViewportSize
from pydantic import BaseModel
from record import SCREEN_TIMEOUT_MS, scan_frame
from recording_plan import RecordingCheckError
from secret_guard import Finding, SecretGuard, private_findings

# Marquez cuts a long label, so a node belongs to a layer by the start of its label.
NODE_PREFIXES: Mapping[str, tuple[str, ...]] = {
    "bronze": ("ducklake.bronze",),
    "silver": ("ducklake.silve",),
    "gold": ("ducklake.gold",),
    "api": ("/persons",),
    "file": ("/upload/hr",),
}
CROP_LEFT = 84
CROP_WIDTH = 1196
CROP_HEIGHT = 300
PLACE = "Marquez picture"
# The widest drawing is the graph. The small map below it repeats every node.
# The group of a node holds its rectangle, and the labels are in a group inside it.
NODES_SCRIPT = """() => {
  const width = (element) => element.getBoundingClientRect().width;
  const [graph] = [...document.querySelectorAll("svg")].sort((a, b) => width(b) - width(a));
  return [...(graph?.querySelectorAll("text") ?? [])].flatMap((text) => {
    const node = text.closest("g:has(> rect)");
    if (!node?.textContent.includes("DATASET")) return [];
    const { x, y, width, height } = node.getBoundingClientRect();
    return [{ label: text.textContent.trim(), box: { x, y, width, height } }];
  });
}"""


class _Node(BaseModel, frozen=True):
    """A text of a dataset in the graph, with the rectangle of the whole node on the page."""

    label: str
    box: Box


def _scan(page: Page, guard: SecretGuard) -> None:
    """Scan every frame, because a scan of the film reads no text in a picture."""

    def find(text: str, place: str) -> list[Finding]:
        return [*guard.scan(text, place), *private_findings(text, place)]

    if not all(scan_frame(frame, find, PLACE) for frame in page.frames):
        msg = f"{PLACE}: the scan could not read the page"
        raise RecordingCheckError(msg)


def _layer_boxes(page: Page) -> dict[str, tuple[Box, ...]]:
    """Return the rectangles on the page per layer."""
    nodes = [_Node.model_validate(raw) for raw in page.evaluate(NODES_SCRIPT)]
    layers = {
        key: tuple(node.box for node in nodes if node.label.startswith(prefixes))
        for key, prefixes in NODE_PREFIXES.items()
    }
    if missing := [key for key, boxes in layers.items() if not boxes]:
        msg = f"{PLACE}: no node for {', '.join(missing)}"
        raise RecordingCheckError(msg)
    return layers


def _crop(layers: Mapping[str, tuple[Box, ...]], viewport: ViewportSize | None) -> FloatRect:
    """Return the part of the viewport to show, with the nodes as near to the middle of its height as fits.

    Raises:
        RecordingCheckError: The viewport is smaller than the crop.
    """
    # Playwright cuts a screenshot at the edge of the viewport without an error.
    if viewport is None or viewport["width"] < CROP_LEFT + CROP_WIDTH or viewport["height"] < CROP_HEIGHT:
        msg = f"{PLACE}: the crop does not fit in the viewport {viewport}"
        raise RecordingCheckError(msg)
    boxes = [box for found in layers.values() for box in found]
    middle = (min(box.y for box in boxes) + max(box.y + box.height for box in boxes)) / 2
    top = min(max(round(middle - CROP_HEIGHT / 2), 0), viewport["height"] - CROP_HEIGHT)
    return {"x": CROP_LEFT, "y": top, "width": CROP_WIDTH, "height": CROP_HEIGHT}


def _in_crop(key: str, box: Box, crop: FloatRect) -> Box:
    """Return the rectangle relative to the crop.

    Raises:
        RecordingCheckError: The rectangle is not completely in the crop.
    """
    moved = Box(x=box.x - crop["x"], y=box.y - crop["y"], width=box.width, height=box.height)
    if min(moved.x, moved.y) < 0 or moved.x + moved.width > CROP_WIDTH or moved.y + moved.height > CROP_HEIGHT:
        msg = f"{PLACE}: a node of {key} is outside the crop"
        raise RecordingCheckError(msg)
    return moved


def marquez_picture(page: Page, guard: SecretGuard) -> Picture:
    """Take the picture of the lineage that the page shows.

    Args:
        page: The page with the lineage in Marquez.
        guard: The guard that scans the page before and after the screenshot.

    Returns:
        The cropped screenshot, with the rectangles of the datasets per key of `NODE_PREFIXES`.

    Raises:
        RecordingCheckError: A layer has no node, a node is outside the crop, the viewport is smaller than
            the crop, or a scan could not read the page.
        SecretLeakError: The page shows a secret or private data.
    """
    _scan(page, guard)
    layers = _layer_boxes(page)
    crop = _crop(layers, page.viewport_size)
    boxes = {key: tuple(_in_crop(key, box, crop) for box in found) for key, found in layers.items()}
    png = page.screenshot(clip=crop, timeout=SCREEN_TIMEOUT_MS)
    _scan(page, guard)
    return Picture(png=png, boxes=boxes)
