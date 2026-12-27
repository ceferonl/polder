"""Scenes, subtitle texts, local pages and value checks of the video of the destroy of dev through Atlantis."""

import re
from collections.abc import Sequence
from typing import NamedTuple

from change_plan import (
    APPLY,
    CHANGE_SCENES,
    PLAN,
    PROJECT_DIR,
    Answer,
    Comment,
    apply_answer,
    check_directory,
    newest_answer,
    newest_attempt,
)
from install_plan import parse_answer
from platform_plan import PLATFORM_SCENES, PlatformCheckError, PlatformScene
from pydantic import BaseModel, ConfigDict, RootModel
from recording_plan import RecordingMeta, local_page, title_page
from stage_film import cut_text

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
APPLY_ERROR = "**Apply Error**"
# `padc-run` prints this line when `tofu apply` started and did not finish.
STOPPED_LINE = re.compile(r"^padc-run: apply of dev failed \(rc \d+\)$", re.MULTILINE)

_PLATFORM = {scene.key: scene for scene in PLATFORM_SCENES}
_CHANGE = {scene.key: scene for scene in CHANGE_SCENES}
# The scenes of video 2 that need no mesh.
ACCESS_SCENES = tuple(_PLATFORM[key] for key in ("login", "cut", "hub", "api"))

DESTROY_SCENES: tuple[PlatformScene, ...] = (
    PlatformScene(
        key="title",
        texts=(
            "Deze video toont hoe de ontwikkelomgeving in de cloud wordt afgebroken.",
            "Eerst draait alles nog, en alle gegevens zijn fictief.",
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
        key="stopped",
        texts=("Atlantis stopte met een fout.",),
    ),
    PlatformScene(
        key="gone",
        texts=("Het adres van de startpagina bestaat niet meer.",),
    ),
    PlatformScene(
        key="closing",
        texts=("Het voorstel, het plan en de uitvoering blijven op GitHub te lezen.",),
    ),
    PlatformScene(
        key="closing_stopped",
        texts=("Het voorstel, het plan en de foutmelding blijven op GitHub te lezen.",),
    ),
)
SCENES = {scene.key: scene for scene in DESTROY_SCENES}


class DestroyPlan(NamedTuple):
    """The plan of Atlantis and the number of objects that it deletes."""

    answer: Answer
    count: int


class Outcome(NamedTuple):
    """The answer of Atlantis to the destroy, and the plan that it carried out."""

    plan: DestroyPlan
    answer: Answer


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


def destroy_closing_page(left: int) -> str:
    """Build the closing page.

    Args:
        left: Number of objects that a failed apply left and that were deleted by hand, or 0.

    Returns:
        A complete HTML document.
    """
    how = "deels met de hand" if left else "via een pull request"
    return local_page(f"<h1>De ontwikkelomgeving is afgebroken, {how}</h1>")


def scene_after_cut(scene: PlatformScene, seconds: float) -> PlatformScene:
    """Return the scene with a first subtitle that names the length of the cut before it."""
    return scene.model_copy(update={"texts": (cut_text(seconds), *scene.texts)})


def planned_scene(count: int) -> PlatformScene:
    """Return the scene of the plan with a last subtitle that names the number of deleted objects."""
    deleted = "1 onderdeel gaat weg" if count == 1 else f"{count} onderdelen gaan weg"
    scene = SCENES["planned"]
    return scene.model_copy(update={"texts": (*scene.texts, f"Er komt niets bij, en {deleted}.")})


def stopped_scene(total: int, left: int) -> PlatformScene:
    """Return the scene of a failed apply, with the part that it deleted and the part that went by hand.

    Args:
        total: Number of objects in the plan.
        left: Number of objects that the apply left.

    Returns:
        The scene.
    """
    gone = total - left
    verb = "was" if gone == 1 else "waren"
    rest = "Het laatste onderdeel is" if left == 1 else f"De laatste {left} onderdelen zijn"
    texts = (
        f"Atlantis stopte met een fout: {gone} van de {total} onderdelen {verb} weg.",
        f"{rest} daarna met de hand verwijderd.",
    )
    return SCENES["stopped"].model_copy(update={"texts": texts})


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


def _stopped_answer(comments: Sequence[Comment]) -> Answer:
    """Return the newest apply of Atlantis, if `tofu apply` started and failed."""
    comment = newest_attempt(comments, APPLY)
    check_directory(comment, APPLY)
    found = STOPPED_LINE.search(comment.body)
    if APPLY_ERROR not in comment.body or found is None:
        msg = "the newest apply answer of Atlantis is not a failed apply of dev"
        raise PlatformCheckError(msg)
    return Answer(comment, found[0])


def destroy_outcome(comments: Sequence[Comment], left: int) -> Outcome:
    """Return the newest apply of the destroy and the plan before it.

    A plan after the apply does not count, because it fails when the cluster is gone.

    Args:
        comments: Comments of the pull request, oldest first.
        left: Number of objects that a failed apply left and that were deleted by hand, or 0 for an apply that finished.

    Returns:
        The plan and the answer with its line.

    Raises:
        PlatformCheckError: There is no apply, it has another outcome than `left` says, the plan before it does not
            only destroy, or the plan has no more objects than `left`.
    """
    answer = _stopped_answer(comments) if left else apply_answer(comments)
    plan = destroy_plan_answer([item for item in comments if item.created_at <= answer.comment.created_at])
    if left >= plan.count:
        msg = f"{left} of {plan.count} objects cannot be left after an apply that deleted a part"
        raise PlatformCheckError(msg)
    return Outcome(plan, answer)
