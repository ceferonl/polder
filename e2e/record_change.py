"""Film one change from pull request to running platform in stages. The recorder only reads."""

import sys
from pathlib import Path
from typing import NamedTuple

from change_plan import (
    APPLY_COMMAND,
    CHANGE_LIMIT_SECONDS,
    CHANGE_SCENES,
    COMMENTS,
    KUSTOMIZATION,
    NEW_RELEASE_INTERVAL,
    NEW_SYNC_INTERVAL,
    OLD_RELEASE_INTERVAL,
    OLD_SYNC_INTERVAL,
    PULL_REQUEST,
    RELEASE,
    RELEASE_FILE,
    SOURCE,
    STAGES,
    SYNC_FILE,
    Comment,
    FluxObject,
    PullRequest,
    StepTimes,
    applied_plan,
    apply_answer,
    apply_command,
    change_overview,
    change_title_page,
    cut_seconds,
    fill_elapsed,
    flux_table,
    merge_of,
    plan_answer,
    read_comments,
    read_pull_request,
    reconciled_at,
)
from film import FilmSegment
from overview import overview_page
from platform_plan import PlatformCheckError, PlatformScene
from pydantic import Field
from record import SCREEN_TIMEOUT_MS
from record_platform import Stage, browser_context, show
from stage_recorder import (
    Command,
    PreparedStage,
    StagedVideo,
    StageFilm,
    StageSettings,
    Studio,
    film_page,
    film_scene,
    film_terminal,
    open_stage,
    run_command,
    run_stages,
)

VIDEO_NAME = "video-3-pr-tot-platform"
SCENES = {scene.key: scene for scene in CHANGE_SCENES}
NUMBER_PATTERN = r"^([1-9][0-9]*)?$"
DIFF_FILE = "[data-tagsearch-path='{path}']"
ADDED_LINE = "tr:has(td.blob-code-addition):has-text('{text}')"
COMMENT = "#issuecomment-{id} .timeline-comment"
COMMENT_TEXT = ".comment-body :text('{text}')"
MERGED_LABEL = "[data-component=StateLabel][data-status=pullMerged]"
MERGED_HEADER = f"[data-component=PageHeader]:has({MERGED_LABEL})"
# GitHub sets its text in 12 and 14 pixels, which is too small in a video. The space at the top is for the AI label.
# The header of a file sticks to the top of the page, and then covers the first line of the diff.
ONLY_THIS_SCRIPT = """(element) => {
  document.body.replaceChildren(element);
  element.querySelectorAll('.sticky-file-header').forEach((header) => { header.style.position = 'static'; });
  Object.assign(document.body.style, { padding: '80px 32px 32px', zoom: '1.3' });
}"""
# The lines of a diff touch each other, so the next line hides a part of the ring.
IN_FRONT_SCRIPT = "(element) => { element.style.position = 'relative'; element.style.zIndex = 1; }"


class ChangeSettings(StageSettings):
    """Settings of the video of a change, read from the environment.

    Attributes:
        pr: Number of the pull request. The stage `before` and `finish` do not need it.
        kubeconfig: Kubeconfig of dev.
    """

    pr: str = Field(default="", pattern=NUMBER_PATTERN)
    kubeconfig: Path = Field(default_factory=lambda: Path.home() / ".config/platform/kubeconfig-padc-dev.yaml")


class WebPart(NamedTuple):
    """The part of a web page that a scene shows.

    Attributes:
        url: Address of the page.
        element: Selector of the part.
        line: Selector of the elements in the part that the subtitle is about. They get a ring.
        count: How many of those elements there are.
    """

    url: str
    element: str
    line: str
    count: int = 1


class ChangeFilm:
    """Checks what each stage of the change shows, and films it."""

    def __init__(self, settings: ChangeSettings, command: Command) -> None:
        """Store the settings and the function that runs a program."""
        self._settings = settings
        self._command = command

    def before(self) -> StageFilm:
        """Check the old intervals, and return the film of the title page, the diagram and both intervals."""
        source = flux_table(self._kubectl(SOURCE), OLD_SYNC_INTERVAL)
        release = flux_table(self._kubectl(RELEASE), OLD_RELEASE_INTERVAL)

        def film(studio: Studio) -> list[FilmSegment]:
            stage = guest_stage(studio)
            return [
                *film_page(stage, SCENES["title"], change_title_page(studio.meta)),
                *_film_diagram(stage, SCENES["overview"]),
                *film_terminal(stage, SCENES["source"], (SOURCE.command, source), f"source: every {OLD_SYNC_INTERVAL}"),
                *film_terminal(
                    stage, SCENES["release"], (RELEASE.command, release), f"release: every {OLD_RELEASE_INTERVAL}"
                ),
            ]

        return film

    def plan(self) -> StageFilm:
        """Check the plan of Atlantis, and return the film of both changed files and the plan."""
        number = self._number("plan")
        pull = fetch_pull_request(self._command, number)
        answer = plan_answer(fetch_comments(self._command, number))
        planned = fill_elapsed(SCENES["part-plan"], cut_seconds(pull.created_at, answer.comment.created_at))
        files = f"{pull.html_url}/files"
        sync = ADDED_LINE.format(text=f'sync_interval = "{NEW_SYNC_INTERVAL}"')
        release = ADDED_LINE.format(text=f"interval: {NEW_RELEASE_INTERVAL}")
        parts = [
            WebPart(files, DIFF_FILE.format(path=SYNC_FILE), sync),
            WebPart(files, DIFF_FILE.format(path=RELEASE_FILE), release, count=2),
        ]

        def film(studio: Studio) -> list[FilmSegment]:
            stage = guest_stage(studio)
            shots = [lambda part=part: show_part(stage, part) for part in parts]
            comment = comment_part(pull, answer.comment, answer.line)
            return [
                *_film_diagram(stage, SCENES["part-proposal"]),
                *film_scene(stage, SCENES["diff"], shots, "diff: the new intervals are added lines"),
                *_film_diagram(stage, planned),
                *film_scene(stage, SCENES["plan"], [lambda: show_part(stage, comment)], f"plan: {answer.line}"),
            ]

        return film

    def apply(self) -> StageFilm:
        """Check the apply and the new interval, and return the film of the command, the answer and the interval."""
        number = self._number("apply")
        pull = fetch_pull_request(self._command, number)
        comments = fetch_comments(self._command, number)
        answer = apply_answer(comments)
        command = apply_command(comments, answer)
        applied_plan(comments, answer)
        source = flux_table(self._kubectl(SOURCE), NEW_SYNC_INTERVAL)

        def film(studio: Studio) -> list[FilmSegment]:
            stage = guest_stage(studio)
            asked = comment_part(pull, command, APPLY_COMMAND)
            answered = comment_part(pull, answer.comment, answer.line)
            return [
                *_film_diagram(stage, SCENES["part-apply"]),
                *film_scene(stage, SCENES["command"], [lambda: show_part(stage, asked)], f"command: {APPLY_COMMAND}"),
                *film_scene(stage, SCENES["applied"], [lambda: show_part(stage, answered)], f"applied: {answer.line}"),
                *film_terminal(stage, SCENES["faster"], (SOURCE.command, source), f"faster: every {NEW_SYNC_INTERVAL}"),
            ]

        return film

    def merge(self) -> StageFilm:
        """Check the merge, and return the film of the state of the pull request."""
        number = self._number("merge")
        pull = fetch_pull_request(self._command, number)
        merge = merge_of(pull)
        applied = apply_answer(fetch_comments(self._command, number)).comment.created_at
        cut_seconds(applied, merge.at)

        def film(studio: Studio) -> list[FilmSegment]:
            stage = guest_stage(studio)
            part = WebPart(pull.html_url, MERGED_HEADER, MERGED_LABEL)
            check = "merged: GitHub shows the state Merged"
            return [
                *_film_diagram(stage, SCENES["part-merge"]),
                *film_scene(stage, SCENES["merged"], [lambda: show_part(stage, part)], check),
            ]

        return film

    def after(self) -> StageFilm:
        """Check that dev runs the merge commit, and return the film of it, the new interval and all times."""
        number = self._number("after")
        pull = fetch_pull_request(self._command, number)
        merge = merge_of(pull)
        comments = fetch_comments(self._command, number)
        answer = apply_answer(comments)
        cut_seconds(answer.comment.created_at, merge.at)
        kustomization = self._kubectl(KUSTOMIZATION)
        reconciled = reconciled_at(kustomization, merge.commit)
        cut_seconds(merge.at, reconciled)
        times = StepTimes(
            plan=cut_seconds(pull.created_at, applied_plan(comments, answer).comment.created_at),
            apply=cut_seconds(pull.created_at, answer.comment.created_at),
            merge=cut_seconds(pull.created_at, merge.at),
            flux=cut_seconds(pull.created_at, reconciled),
        )
        applied = flux_table(kustomization, NEW_SYNC_INTERVAL)
        release = flux_table(self._kubectl(RELEASE), NEW_RELEASE_INTERVAL)

        def film(studio: Studio) -> list[FilmSegment]:
            stage = guest_stage(studio)
            return [
                *_film_diagram(stage, SCENES["part-flux"]),
                *film_terminal(
                    stage, SCENES["revision"], (KUSTOMIZATION.command, applied), "revision: the merge commit"
                ),
                *film_terminal(
                    stage, SCENES["updated"], (RELEASE.command, release), f"updated: every {NEW_RELEASE_INTERVAL}"
                ),
                *_film_diagram(stage, fill_elapsed(SCENES["closing"], times.flux), times),
            ]

        return film

    def _number(self, stage: str) -> str:
        return required_number(self._settings.pr, f"demo-record-change {stage}")

    def _kubectl(self, target: FluxObject) -> str:
        kubectl = ["kubectl", "--kubeconfig", str(self._settings.kubeconfig), "get", target.kind, target.name]
        return self._command([*kubectl, "--namespace", target.namespace, "-o", "json"])


def _film_diagram(stage: Stage, scene: PlatformScene, times: StepTimes | None = None) -> list[FilmSegment]:
    if scene.moment is None:
        msg = f"scene {scene.key} has no diagram"
        raise ValueError(msg)
    return film_page(stage, scene, overview_page(change_overview(times), scene.moment))


def required_number(number: str, recipe: str) -> str:
    """Return the number of the pull request.

    Args:
        number: The number from the settings, or an empty text.
        recipe: The recipe with its stage, for the message.

    Returns:
        The number.

    Raises:
        ValueError: There is no number.
    """
    if not number:
        stage = recipe.rpartition(" ")[2]
        msg = f"stage {stage} needs the number of the pull request, run `just {recipe} <pr>`"
        raise ValueError(msg)
    return number


def fetch_pull_request(command: Command, number: str) -> PullRequest:
    """Ask GitHub for a pull request."""
    return read_pull_request(command(["gh", "api", PULL_REQUEST.format(number=number)]))


def fetch_comments(command: Command, number: str) -> list[Comment]:
    """Ask GitHub for the comments of a pull request, oldest first."""
    return read_comments(command(["gh", "api", "--paginate", "--slurp", COMMENTS.format(number=number)]))


def guest_stage(studio: Studio) -> Stage:
    """Open a page that is not signed in anywhere."""
    return open_stage(studio, browser_context(studio.browser))


def comment_part(pull: PullRequest, comment: Comment, text: str) -> WebPart:
    """Describe one comment of a pull request, with a ring around a text in it.

    Args:
        pull: The pull request.
        comment: The comment.
        text: The text, without a single quote.

    Returns:
        The part of the page of the pull request.
    """
    return WebPart(pull.html_url, COMMENT.format(id=comment.id), COMMENT_TEXT.format(text=text))


def show_part(stage: Stage, part: WebPart) -> None:
    """Open a web page, remove everything around the part, and put a ring around its lines.

    Args:
        stage: The page and its camera.
        part: The part to show.

    Raises:
        PlatformCheckError: The part has another number of lines than the subtitle says.
    """
    page, camera = stage
    show(page, part.url, f"{part.element} >> {part.line}")
    page.locator(part.element).first.evaluate(ONLY_THIS_SCRIPT, timeout=SCREEN_TIMEOUT_MS)
    lines = page.locator(part.line)
    if lines.count() != part.count:
        msg = f"the page shows {lines.count()} lines for this scene, expected {part.count}"
        raise PlatformCheckError(msg)
    for number in range(part.count):
        camera.highlight(f"{part.line} >> nth={number}")
        lines.nth(number).evaluate(IN_FRONT_SCRIPT, timeout=SCREEN_TIMEOUT_MS)
    lines.last.scroll_into_view_if_needed(timeout=SCREEN_TIMEOUT_MS)


def change_video() -> StagedVideo:
    """Read the settings and describe the video.

    Returns:
        The video with one prepared function per stage.

    Raises:
        ValidationError: A setting has a wrong value.
    """
    settings = ChangeSettings()
    film = ChangeFilm(settings, run_command)
    return StagedVideo(
        name=VIDEO_NAME,
        environment="OVHcloud dev",
        limit_seconds=CHANGE_LIMIT_SECONDS,
        output_root=settings.output_root,
        known={},
        stages={stage: PreparedStage(getattr(film, stage)) for stage in STAGES},
    )


if __name__ == "__main__":
    sys.exit(run_stages(sys.argv[1:], change_video))
