"""Scenes, subtitle texts, local pages and value checks of the video of the destroy of dev through Atlantis."""

import re
from collections.abc import Sequence
from typing import NamedTuple

from change_plan import CHANGE_SCENES, PLAN, PROJECT_DIR, Answer, Comment, newest_answer
from install_plan import parse_answer
from platform_plan import PLATFORM_SCENES, PlatformCheckError, PlatformScene
from pydantic import BaseModel, ConfigDict, RootModel
from recording_plan import RecordingMeta, local_page, title_page

STAGES = ("before", "cluster", "plan", "apply", "gone")
OPTIONAL_STAGES = ("cluster", "gone")
DESTROY_LIMIT_SECONDS = 180
FILES = "repos/{{owner}}/{{repo}}/pulls/{number}/files"
MARKER_FILE = f"{PROJECT_DIR}/DESTROY"
# The first words of the file that `just padc-down dev` writes.
MARKER_TEXT = "Destroy van dev via Atlantis"
ADDED = "added"
# `padc-run` accepts a plan that also forgets objects, because that changes nothing in the cloud.
DESTROY_LINE = re.compile(
    r"^Plan: 0 to add, 0 to change, ([1-9]\d*) to destroy(?:, \d+ to forget)?\.$",
    re.MULTILINE,
)

_PLATFORM = {scene.key: scene for scene in PLATFORM_SCENES}
_CHANGE = {scene.key: scene for scene in CHANGE_SCENES}
# The scenes of video 2 that need no mesh.
ACCESS_SCENES = tuple(_PLATFORM[key] for key in ("login", "cut", "hub", "api"))

DESTROY_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            "Deze video toont hoe de ontwikkelomgeving in de cloud wordt afgebroken.",
            "Eerst draait alles nog, en alle gegevens zijn verzonnen.",
        ),
    ),
    *ACCESS_SCENES,
    PlatformScene(
        key="nodes",
        texts=("Op deze servers in de cloud draait het platform.",),
    ),
    PlatformScene(
        key="marker",
        texts=(
            "Dit voorstel op GitHub voegt één bestand toe, met de naam DESTROY.",
            "Dat bestand zegt dat de ontwikkelomgeving weg mag.",
        ),
    ),
    PlatformScene(
        key="planned",
        texts=("Het programma Atlantis rekent uit wat er in de cloud verandert.",),
    ),
    _CHANGE["command"],
    _CHANGE["applied"],
    PlatformScene(
        key="gone",
        texts=("Het adres van de startpagina bestaat niet meer.",),
    ),
    _CHANGE["closing"],
)
SCENES = {scene.key: scene for scene in DESTROY_SCENES}


class DestroyPlan(NamedTuple):
    """The plan of Atlantis and the number of objects that it deletes."""

    answer: Answer
    count: int


class _File(BaseModel):
    filename: str
    status: str


class _Files(RootModel[list[_File]]):
    model_config = ConfigDict(hide_input_in_errors=True)


def destroy_title_page(meta: RecordingMeta) -> str:
    """Build the title page.

    Args:
        meta: Environment, commit and date of the recording.

    Returns:
        A complete HTML document.
    """
    return title_page(meta, "Een omgeving afbreken via een pull request")


def destroy_closing_page() -> str:
    """Build the closing page."""
    return local_page("<h1>De ontwikkelomgeving is afgebroken via een pull request</h1>")


def planned_scene(count: int) -> PlatformScene:
    """Return the scene of the plan with a last subtitle that names the number of deleted objects."""
    deleted = "1 onderdeel gaat weg" if count == 1 else f"{count} onderdelen gaan weg"
    scene = SCENES["planned"]
    return scene.model_copy(update={"texts": (*scene.texts, f"Er komt niets bij, en {deleted}.")})


def check_marker_only(answer: str) -> None:
    """Check that a pull request adds the file `DESTROY` of dev and changes nothing else.

    Args:
        answer: Answer of GitHub for the files of the pull request.

    Raises:
        PlatformCheckError: The pull request changes something else, or the answer has another shape.
    """
    files = parse_answer(answer, _Files, "gh").root
    if files != [_File(filename=MARKER_FILE, status=ADDED)]:
        msg = "the pull request does not only add DESTROY of dev"
        raise PlatformCheckError(msg)


def destroy_plan_answer(comments: Sequence[Comment]) -> DestroyPlan:
    """Return the newest plan of Atlantis, if it only destroys.

    Args:
        comments: Comments of the pull request, oldest first.

    Returns:
        The comment, its summary line and the number of objects that the plan deletes.

    Raises:
        PlatformCheckError: There is no plan, or the newest one failed, is for another directory, or adds,
            changes or imports something. The message quotes nothing of the comment.
    """
    comment = newest_answer(comments, PLAN)
    found = list(DESTROY_LINE.finditer(comment.body))
    if len(found) != 1:
        msg = "the newest plan answer of Atlantis is not a plan that only destroys"
        raise PlatformCheckError(msg)
    return DestroyPlan(Answer(comment, found[0][0]), int(found[0][1]))
