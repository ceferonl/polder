"""Offline tests for the settings and the checks before the film in `e2e/record_destroy.py`."""

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import create_autospec

import pytest
from destroy_plan import ACCESS_SCENES, MARKER_FILE, STAGES
from entra_session import TokenPage
from film import FilmSegment
from film_screen import FilmScreen
from platform_plan import PlatformCheckError, PlatformScene
from playwright.sync_api import Browser, Page
from pydantic import SecretStr
from record_change import WebPart
from record_destroy import DestroyFilm, DestroySettings, destroy_video
from record_platform import Access, Stage
from recording_plan import RecordingMeta
from secret_guard import SecretGuard
from stage_recorder import PreparedStage, Studio

BOT = "platform-atlantis-nonprod[bot]"
DIR = "deploy/opentofu/ovhcloud/lakehouse/envs/dev"
URL = "https://example.test/pull/7"
DOMAIN = "dev.example.test"
LINE = "Plan: 0 to add, 0 to change, 57 to destroy."
PLAN = f"Ran Plan for dir: `{DIR}` workspace: `default`\n\n```diff\n{LINE}\n```"
APPLY = f"Ran Apply for dir: `{DIR}` workspace: `default`\n\n```diff\napply of dev finished\n```"
MARKER = {"filename": MARKER_FILE, "status": "added"}


def _comment(number: int, login: str, moment: str, body: str) -> dict[str, object]:
    return {"id": number, "user": {"login": login}, "created_at": f"2026-01-15T{moment}Z", "body": body}


PLANNED = _comment(1, BOT, "08:05:00", PLAN)
COMMANDED = _comment(2, "somebody", "08:09:00", f"atlantis apply -d {DIR}")
APPLIED = _comment(3, BOT, "08:25:00", APPLY)
STOPPED_LINE = "padc-run: apply of dev failed (rc 1)"
STOPPED = _comment(
    3,
    BOT,
    "08:37:00",
    f"Ran Apply for dir: `{DIR}` workspace: `default`\n\n**Apply Error**\n```\nexit status 1: \n{STOPPED_LINE}\n\n```",
)
LATE_PLAN = _comment(
    4, BOT, "08:40:00", f"Ran Plan for dir: `{DIR}` workspace: `default`\n\n**Plan Error**\n```\nexit status 1\n```"
)
AFTER_STOP = [PLANNED, COMMANDED, STOPPED, LATE_PLAN]


class FakeCamera(FilmScreen):
    """Lists the terminal pages, and returns a segment without filming."""

    def __init__(self) -> None:
        """Start without a page."""
        self.terminals: list[tuple[str, str]] = []
        self.shown: list[object] = []

    def show_terminal(self, command: str, output: str) -> None:
        """List the command and its output."""
        self.terminals.append((command, output))

    def film(self, name: str, texts: tuple[str, ...], check: str, during: object = None) -> FilmSegment:  # noqa: ARG002
        """Return a segment with the given texts."""
        return FilmSegment(path=Path(f"{name}.webm"), seconds=1, texts=texts, check=check)


class FakePrograms:
    """Answers `gh` and `kubectl`, and lists the calls."""

    def __init__(
        self, comments: Sequence[dict[str, object]] = (PLANNED, COMMANDED, APPLIED), ready: str = "True"
    ) -> None:
        """Store the comments of the pull request and the state of the node."""
        self.calls: list[list[str]] = []
        self.files = [MARKER]
        self._comments = comments
        self._ready = ready

    def __call__(self, argv: Sequence[str]) -> str:
        """List the call and return the answer."""
        self.calls.append(list(argv))
        if argv[0] == "kubectl":
            conditions = [{"type": "Ready", "status": self._ready}]
            status = {"conditions": conditions, "nodeInfo": {"kubeletVersion": "v1.36.1"}}
            return json.dumps({"items": [{"metadata": {"name": "node-192-0-2-10"}, "status": status}]})
        if argv[-1].endswith("/comments"):
            return json.dumps([self._comments])
        if argv[-1].endswith("/files"):
            return json.dumps(self.files)
        moment = "2026-01-15T08:00:00Z"
        return json.dumps({"html_url": URL, "created_at": moment, "merged_at": None, "merge_commit_sha": None})


@pytest.fixture
def camera(monkeypatch: pytest.MonkeyPatch) -> FakeCamera:
    """Give every stage a page without a browser and this camera, which lists what each scene shows."""
    camera = FakeCamera()
    stage = Stage(create_autospec(Page, instance=True), camera)
    monkeypatch.setattr("record_destroy.guest_stage", lambda _studio: stage)
    monkeypatch.setattr("record_destroy.open_stage", lambda _studio, _context: stage)
    monkeypatch.setattr("record_destroy.show_part", lambda _stage, part: camera.shown.append(part))
    monkeypatch.setattr("record_destroy.show_line", lambda _stage, part, line: camera.shown.append((part, line)))
    monkeypatch.setattr("record_destroy.show_unknown_host", lambda _stage, url, _name: camera.shown.append(url))
    return camera


@pytest.fixture
def studio(tmp_path: Path) -> Studio:
    meta = RecordingMeta(environment="OVHcloud dev", commit="abc1234", recorded_on=date(2026, 1, 14))
    started = datetime(2026, 1, 15, 6, 0, tzinfo=UTC)
    return Studio(create_autospec(Browser, instance=True), SecretGuard({}), tmp_path, meta, started)


@pytest.fixture
def user_file(tmp_path: Path) -> Path:
    """Give a file with a synthetic Entra account."""
    path = tmp_path / "entra-user.secrets"
    path.write_text("ENTRA_USER_DEMO=demo@example.org\nENTRA_PASSWORD_DEMO=synthetic-password\n")
    path.chmod(0o600)
    return path


def _film(programs: FakePrograms, **settings: object) -> DestroyFilm:
    values = {"pr": "7", "domain": DOMAIN, "kubeconfig": Path("/k/config"), **settings}
    return DestroyFilm(DestroySettings.model_validate(values), programs)


def _texts(segments: Sequence[FilmSegment]) -> dict[str, tuple[str, ...]]:
    return {segment.path.stem: segment.texts for segment in segments}


@pytest.mark.parametrize("stage", ["plan", "apply", "gone"])
def test_stage_needs_pr_number(stage: str) -> None:
    programs = FakePrograms()

    with pytest.raises(ValueError, match=f"run `just demo-record-destroy {stage} <pr>`"):
        getattr(_film(programs, pr=""), stage)()

    assert programs.calls == []


@pytest.mark.parametrize("stage", ["before", "gone"])
def test_stage_needs_domain(stage: str, user_file: Path) -> None:
    with pytest.raises(ValueError, match="needs SRDP_DOMAIN"):
        getattr(_film(FakePrograms(), domain="", entra_user_file=user_file), stage)()


def test_video_has_optional_stages(monkeypatch: pytest.MonkeyPatch, user_file: Path) -> None:
    """The video has a fixed order, name and limit, and knows the values of the Entra account."""
    monkeypatch.setenv("SRDP_ENTRA_USER_FILE", str(user_file))

    video = destroy_video()

    assert tuple(video.stages) == STAGES
    assert video.optional == ("cluster", "gone")
    assert all(isinstance(stage, PreparedStage) for stage in video.stages.values())
    assert (video.name, video.limit_seconds) == ("video-8-destroy-via-atlantis", 180)
    assert set(video.known.values()) == {"demo@example.org", "synthetic-password"}


def test_missing_user_stops_before_the_browser(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        _film(FakePrograms(), entra_user_file=tmp_path / "absent").before()


def test_before_signs_in_off_camera(
    camera: FakeCamera, studio: Studio, user_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scenes of video 2 get the domain of the settings, the token and both pages, and show nothing of the login."""
    logins: list[tuple[str, str]] = []
    filmed: list[tuple[Access, str]] = []

    def login(_context: object, domain: str, user: object) -> TokenPage:
        logins.append((domain, type(user).__name__))
        return TokenPage(signed_in_as="demo", token=SecretStr("synthetic-token"))

    class FakePlatformFilm:
        def __init__(self, access: Access, domain: str, _http: object, _meta: object) -> None:
            self._access, self._domain = access, domain

        def film(self, scene: PlatformScene) -> list[FilmSegment]:
            filmed.append((self._access, self._domain))
            return [FilmSegment(path=Path(f"{scene.key}-1.webm"), seconds=1, texts=scene.texts, check="")]

    monkeypatch.setattr("record_destroy.login_with_entra", login)
    monkeypatch.setattr("record_destroy.PlatformFilm", FakePlatformFilm)

    segments = _film(FakePrograms(), pr="", entra_user_file=user_file).before()(studio)

    assert logins == [(DOMAIN, "EntraUser")]
    assert [segment.path.stem for segment in segments] == ["title-1", "login-1", "cut-1", "hub-1", "api-1"]
    assert {domain for _, domain in filmed} == {DOMAIN}
    assert filmed[0][0].token.get_secret_value() == "synthetic-token"
    assert [segment.texts for segment in segments[1:]] == [scene.texts for scene in ACCESS_SCENES]
    assert camera.terminals == []


def test_cluster_shows_no_node_name(camera: FakeCamera, studio: Studio) -> None:
    """The name of a node can hold an address, so the table has a number."""
    programs = FakePrograms()

    _film(programs, pr="").cluster()(studio)

    assert programs.calls == [["kubectl", "--kubeconfig", "/k/config", "get", "nodes", "-o", "json"]]
    [(command, output)] = camera.terminals
    assert command == "kubectl get nodes"
    assert [line.split() for line in output.splitlines()] == [["NODE", "STATUS", "VERSION"], ["1", "Ready", "v1.36.1"]]


def test_cluster_needs_ready_nodes() -> None:
    with pytest.raises(PlatformCheckError, match="node 1 is not ready"):
        _film(FakePrograms(ready="False")).cluster()


def test_plan_films_marker_and_summary(camera: FakeCamera, studio: Studio) -> None:
    """The stage shows the file and only the summary line of the comment, with both cuts and the count."""
    segments = _film(FakePrograms(comments=[PLANNED])).plan()(studio)

    marker, planned = camera.shown
    assert marker == WebPart(
        f"{URL}/files",
        f"[data-tagsearch-path='{DIR}/DESTROY']",
        "tr:has(td.blob-code-addition):has-text('Destroy van dev via Atlantis')",
    )
    assert planned == (WebPart(URL, "#issuecomment-1 .timeline-comment", f".comment-body :text('{LINE}')"), LINE)
    texts = _texts(segments)
    assert texts["marker-1"][0] == "Hier is ongeveer 120 minuten geknipt."
    assert texts["planned-1"][0] == "Hier is ongeveer 5 minuten geknipt."
    assert texts["planned-1"][-1] == "Er komt niets bij, en 57 onderdelen gaan weg."


def test_plan_refuses_another_change() -> None:
    programs = FakePrograms(comments=[PLANNED])
    programs.files = [MARKER, {"filename": f"{DIR}/main.tf", "status": "modified"}]

    with pytest.raises(PlatformCheckError, match="does not only add DESTROY"):
        _film(programs).plan()


def test_plan_refuses_older_pull_request(camera: FakeCamera, studio: Studio) -> None:
    """The pull request must be newer than the film of the running dev."""
    late = studio._replace(started_at=datetime(2026, 1, 15, 9, 0, tzinfo=UTC))

    with pytest.raises(PlatformCheckError, match="not in the order of the video"):
        _film(FakePrograms(comments=[PLANNED])).plan()(late)


def test_apply_films_command_and_answer(camera: FakeCamera, studio: Studio) -> None:
    segments = _film(FakePrograms()).apply()(studio)

    asked, answered = camera.shown
    assert asked == WebPart(URL, "#issuecomment-2 .timeline-comment", ".comment-body :text('atlantis apply')")
    line = "apply of dev finished"
    assert answered == (WebPart(URL, "#issuecomment-3 .timeline-comment", f".comment-body :text('{line}')"), line)
    assert _texts(segments)["applied-1"][0] == "Hier is ongeveer 20 minuten geknipt."


def test_apply_needs_a_destroy_plan() -> None:
    """The answer of an apply of another plan is refused."""
    other = _comment(1, BOT, "08:05:00", PLAN.replace("0 to change", "2 to change"))

    with pytest.raises(PlatformCheckError, match="is not a plan that only destroys"):
        _film(FakePrograms(comments=[other, COMMANDED, APPLIED])).apply()


def test_gone_films_the_missing_address(camera: FakeCamera, studio: Studio) -> None:
    """The stage opens the start page of the settings after the apply, and closes the video."""
    segments = _film(FakePrograms()).gone()(studio)

    assert camera.shown == [f"https://{DOMAIN}"]
    assert [segment.path.stem for segment in segments] == ["gone-1", "closing-1"]
    assert "geknipt" in segments[0].texts[0]
    assert segments[1].texts == ("Het voorstel, het plan en de uitvoering blijven op GitHub te lezen.",)


def test_gone_needs_the_apply() -> None:
    """The drain removes the address before the destroy, so the stage first looks for the answer of the apply."""
    with pytest.raises(PlatformCheckError, match="no apply answer"):
        _film(FakePrograms(comments=[PLANNED, COMMANDED])).gone()


def test_apply_films_a_stopped_destroy(camera: FakeCamera, studio: Studio) -> None:
    """The scene shows the error line and tells which part went by hand, also with a failed plan after it."""
    segments = _film(FakePrograms(comments=AFTER_STOP), left="3").apply()(studio)

    _, answered = camera.shown
    selector = f".comment-body :text('{STOPPED_LINE}')"
    assert answered == (WebPart(URL, "#issuecomment-3 .timeline-comment", selector), STOPPED_LINE)
    assert _texts(segments)["stopped-1"] == (
        "Hier is ongeveer 32 minuten geknipt.",
        "Atlantis stopte met een fout: 54 van de 57 onderdelen waren weg.",
        "De laatste 3 onderdelen zijn daarna met de hand verwijderd.",
    )


@pytest.mark.parametrize("stage", ["apply", "gone"])
def test_stopped_destroy_needs_the_option(stage: str) -> None:
    with pytest.raises(PlatformCheckError, match="apply answer of Atlantis is an error"):
        getattr(_film(FakePrograms(comments=AFTER_STOP)), stage)()


def test_gone_after_a_stopped_destroy(camera: FakeCamera, studio: Studio) -> None:
    """The closing subtitle does not say that the pull request holds the whole execution."""
    segments = _film(FakePrograms(comments=AFTER_STOP), left="3").gone()(studio)

    assert camera.shown == [f"https://{DOMAIN}"]
    texts = _texts(segments)
    assert texts["gone-1"][1:] == ("Het adres van de startpagina bestaat niet meer.",)
    assert texts["closing_stopped-1"] == ("Het voorstel, het plan en de foutmelding blijven op GitHub te lezen.",)


def test_number_left_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SRDP_LEFT", "3")

    assert DestroySettings().left == 3
