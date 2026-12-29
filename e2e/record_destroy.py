"""Film the destroy of dev through Atlantis in stages. The recorder only reads."""

import sys
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from pathlib import Path

from change_plan import APPLY_COMMAND, apply_command, cut_seconds
from destroy_plan import (
    ACCESS_SCENES,
    DESTROY_LIMIT_SECONDS,
    FILES,
    MARKER_FILE,
    MARKER_TEXT,
    OPTIONAL_STAGES,
    SCENES,
    STAGES,
    check_marker_only,
    destroy_closing_page,
    destroy_outcome,
    destroy_plan_answer,
    destroy_title_page,
    planned_scene,
    scene_after_cut,
    stopped_scene,
)
from entra_check import login_with_entra
from entra_session import EntraUser, load_entra_user
from film import FilmSegment
from install_plan import NODES_COMMAND, node_table
from pydantic import Field
from record import SCREEN_TIMEOUT_MS
from record_change import (
    ADDED_LINE,
    DIFF_FILE,
    NUMBER_PATTERN,
    WebPart,
    comment_part,
    fetch_comments,
    fetch_pull_request,
    guest_stage,
    required_number,
    show_part,
)
from record_platform import DNS_ERROR, Access, PlatformFilm, Stage, browser_context, show_unknown_host
from secret_guard import read_env_file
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

from oeapi import demo_http_client

VIDEO_NAME = "video-8-destroy-via-atlantis"
RECIPE = "demo-record-destroy"
COMMENT_BODY = ".comment-body"
SHOWN_LINE = f"{COMMENT_BODY} pre"
# A plan can hold project IDs, addresses and URNs, so nothing else of the comment stays on the page.
ONLY_THIS_LINE_SCRIPT = """(body, line) => {
  const shown = document.createElement('pre');
  shown.textContent = line;
  body.replaceChildren(shown);
}"""


class DestroySettings(StageSettings):
    """Settings of the video of the destroy, read from the environment.

    Attributes:
        pr: Number of the destroy pull request. The stages `before` and `cluster` and `finish` do not need it.
        left: Number of objects that a failed apply left and that were deleted by hand, or 0 when the apply finished.
        domain: Base domain of dev. Only the stages `before` and `gone` need it.
        kubeconfig: Kubeconfig of dev, for the stage `cluster`.
        entra_user_file: File with the Entra account of the demo user, for the stage `before`.
    """

    pr: str = Field(default="", pattern=NUMBER_PATTERN)
    left: int = Field(default=0, ge=0)
    domain: str = ""
    kubeconfig: Path = Field(default_factory=lambda: Path.home() / ".config/platform/kubeconfig-padc-dev.yaml")
    entra_user_file: Path = Field(default_factory=lambda: Path.home() / ".config/platform/entra-user.secrets")


class DestroyFilm:
    """Checks what each stage of the destroy shows, and films it."""

    def __init__(self, settings: DestroySettings, command: Command) -> None:
        """Store the settings and the function that runs a program."""
        self._settings = settings
        self._command = command

    def before(self) -> StageFilm:
        """Read the Entra account, and return the film of the title page, the login, the start page and the API."""
        domain = self._domain()
        user = load_entra_user(self._settings.entra_user_file)

        def film(studio: Studio) -> list[FilmSegment]:
            access = _sign_in(studio, domain, user)
            segments = film_page(access.guest, SCENES["title"], destroy_title_page(studio.meta))
            with demo_http_client() as http:
                platform = PlatformFilm(access, domain, http, studio.meta)
                for scene in ACCESS_SCENES:
                    segments.extend(platform.film(scene))
            return segments

        return film

    def cluster(self) -> StageFilm:
        """Check that every node is ready, and return the film of the nodes."""
        kubectl = ["kubectl", "--kubeconfig", str(self._settings.kubeconfig), "get", "nodes", "-o", "json"]
        nodes = node_table(self._command(kubectl))

        def film(studio: Studio) -> list[FilmSegment]:
            return film_terminal(
                guest_stage(studio), SCENES["nodes"], (NODES_COMMAND, nodes), "nodes: every node is Ready"
            )

        return film

    def plan(self) -> StageFilm:
        """Check the pull request and its destroy plan, and return the film of the file and the plan."""
        number = self._number("plan")
        pull = fetch_pull_request(self._command, number)
        check_marker_only(self._command(["gh", "api", FILES.format(number=number)]))
        answer, count = destroy_plan_answer(fetch_comments(self._command, number))
        planned = scene_after_cut(planned_scene(count), cut_seconds(pull.created_at, answer.comment.created_at))
        marker = WebPart(
            f"{pull.html_url}/files", DIFF_FILE.format(path=MARKER_FILE), ADDED_LINE.format(text=MARKER_TEXT)
        )
        summary = comment_part(pull, answer.comment, answer.line)

        def film(studio: Studio) -> list[FilmSegment]:
            opened = scene_after_cut(SCENES["marker"], cut_seconds(studio.started_at, pull.created_at))
            stage = guest_stage(studio)
            return [
                *film_scene(stage, opened, [lambda: show_part(stage, marker)], "marker: DESTROY is the only file"),
                *film_scene(
                    stage, planned, [lambda: show_line(stage, summary, answer.line)], f"planned: {answer.line}"
                ),
            ]

        return film

    def apply(self) -> StageFilm:
        """Check the apply of the destroy plan, and return the film of the command and the answer.

        After a failed apply, the scene of the answer also names the objects that went by hand.
        """
        number = self._number("apply")
        pull = fetch_pull_request(self._command, number)
        comments = fetch_comments(self._command, number)
        left = self._settings.left
        plan, answer = destroy_outcome(comments, left)
        ended = stopped_scene(plan.count, left) if left else SCENES["applied"]
        seconds = cut_seconds(plan.answer.comment.created_at, answer.comment.created_at)
        asked = comment_part(pull, apply_command(comments, answer), APPLY_COMMAND)
        answered = comment_part(pull, answer.comment, answer.line)

        def film(studio: Studio) -> list[FilmSegment]:
            stage = guest_stage(studio)
            return [
                *film_scene(stage, SCENES["command"], [lambda: show_part(stage, asked)], f"command: {APPLY_COMMAND}"),
                *film_scene(
                    stage,
                    scene_after_cut(ended, seconds),
                    [lambda: show_line(stage, answered, answer.line)],
                    f"{ended.key}: {answer.line}",
                ),
            ]

        return film

    def gone(self) -> StageFilm:
        """Check the outcome of the destroy, and return the film of the missing address and the closing page."""
        number = self._number("gone")
        url = f"https://{self._domain()}"
        left = self._settings.left
        ended = destroy_outcome(fetch_comments(self._command, number), left).answer.comment.created_at
        scene = scene_after_cut(SCENES["gone"], cut_seconds(ended, datetime.now(tz=UTC)))
        closing = SCENES["closing_stopped" if left else "closing"]

        def film(studio: Studio) -> list[FilmSegment]:
            stage = guest_stage(studio)
            shots = [lambda: show_unknown_host(stage, url, "the start page of dev")]
            return [
                *film_scene(stage, scene, shots, f"gone: {DNS_ERROR} for the start page"),
                *film_page(stage, closing, destroy_closing_page(left)),
            ]

        return film

    def _number(self, stage: str) -> str:
        return required_number(self._settings.pr, f"{RECIPE} {stage}")

    def _domain(self) -> str:
        if not self._settings.domain:
            msg = f"this stage needs SRDP_DOMAIN, run it with `just {RECIPE}`"
            raise ValueError(msg)
        return self._settings.domain


def _no_mesh() -> AbstractContextManager[Stage]:
    msg = "the video of the destroy has no scene over the mesh"
    raise NotImplementedError(msg)


def _sign_in(studio: Studio, domain: str, user: EntraUser) -> Access:
    """Sign in off camera, and open a guest page and a page of the signed-in user."""
    context = studio.browser.new_context()
    token = login_with_entra(context, domain, user).token
    state = context.storage_state()
    context.close()
    known = studio._replace(guard=studio.guard.with_values({"token": token.get_secret_value()}))
    member = open_stage(known, browser_context(studio.browser, state))
    return Access(guest_stage(known), member, token, _no_mesh)


def show_line(stage: Stage, part: WebPart, line: str) -> None:
    """Show a comment with only one line of its text, and a ring around that line.

    Args:
        stage: The page and its camera.
        part: The comment, with the selector of the line.
        line: The line. The rest of the text leaves the page.

    Raises:
        PlatformCheckError: The comment does not hold the line one time.
    """
    show_part(stage, part)
    stage.page.locator(COMMENT_BODY).evaluate(ONLY_THIS_LINE_SCRIPT, line, timeout=SCREEN_TIMEOUT_MS)
    stage.camera.highlight(SHOWN_LINE)


def destroy_video() -> StagedVideo:
    """Read the settings and describe the video.

    Returns:
        The video with one prepared function per stage.

    Raises:
        ValidationError: A setting has a wrong value.
    """
    settings = DestroySettings()
    film = DestroyFilm(settings, run_command)
    user_file = settings.entra_user_file
    return StagedVideo(
        name=VIDEO_NAME,
        environment="OVHcloud dev",
        limit_seconds=DESTROY_LIMIT_SECONDS,
        output_root=settings.output_root,
        known=read_env_file(user_file) if user_file.is_file() else {},
        stages={stage: PreparedStage(getattr(film, stage)) for stage in STAGES},
        optional=OPTIONAL_STAGES,
    )


if __name__ == "__main__":
    sys.exit(run_stages(sys.argv[1:], destroy_video))
