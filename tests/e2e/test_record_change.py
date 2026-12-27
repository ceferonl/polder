"""Offline tests for the settings and the checks before the film in `e2e/record_change.py`."""

import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import MagicMock, create_autospec

import pytest
from change_plan import STAGES
from film import FilmSegment
from film_screen import FilmScreen
from platform_plan import PlatformCheckError
from playwright.sync_api import Browser, Page
from record_change import ChangeFilm, ChangeSettings, WebPart, change_video
from record_platform import Stage
from recording_plan import RecordingMeta
from secret_guard import SecretGuard
from stage_recorder import PreparedStage, Studio

COMMIT = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"
OTHER = "ffffffff4e5f60718293a4b5c6d7e8f901234567"
BOT = "platform-atlantis-nonprod[bot]"
DIR = "deploy/opentofu/ovhcloud/lakehouse/envs/dev"
PLAN = f"Ran Plan for dir: `{DIR}` workspace: `default`\n\n```diff\nPlan: 0 to add, 2 to change, 0 to destroy.\n```"
NO_CHANGES = PLAN.replace("Plan: 0 to add, 2 to change, 0 to destroy.", "No changes.")
APPLY = f"Ran Apply for dir: `{DIR}` workspace: `default`\n\n```diff\napply of dev finished\n```"
NUMBERED_STAGES = ("plan", "apply", "merge", "after")
READY = [{"type": "Ready", "status": "True"}]


def _comment(number: int, login: str, moment: str, body: str) -> dict[str, object]:
    return {"id": number, "user": {"login": login}, "created_at": f"2027-01-15T{moment}Z", "body": body}


TIMES = {
    "created": "08:00:00",
    "planned": "08:05:00",
    "answered": "08:15:00",
    "merged": "08:22:00",
    "reconciled": "08:22:50",
}


class FakeCamera(FilmScreen):
    """Lists the terminal pages and the parts of web pages, and returns a segment without filming."""

    def __init__(self) -> None:
        """Start without a page."""
        self.terminals: list[tuple[str, str]] = []
        self.parts: list[WebPart] = []

    def show_terminal(self, command: str, output: str) -> None:
        """List the command and its output."""
        self.terminals.append((command, output))

    def film(self, name: str, texts: tuple[str, ...], check: str, during: object = None) -> FilmSegment:  # noqa: ARG002
        """Return a segment with the given texts."""
        return FilmSegment(path=Path(f"{name}.webm"), seconds=1, texts=texts, check=check)


class FakePlatform:
    """Answers `gh` and `kubectl` like the platform after the merge, and lists the calls."""

    def __init__(self, **changes: str) -> None:
        """Store the values that differ from the platform after the merge."""
        self.calls: list[list[str]] = []
        self._times = {**TIMES, **{name: changes[name] for name in TIMES if name in changes}}
        self._sync = changes.get("sync", "1m")
        self._release = changes.get("release", "10m")
        self._applied = changes.get("applied", COMMIT)
        self._replan = changes.get("replan", "")

    def __call__(self, argv: Sequence[str]) -> str:
        """List the call and return the answer."""
        self.calls.append(list(argv))
        if argv[0] == "gh":
            return json.dumps([self._comments()] if argv[-1].endswith("/comments") else self._pull_request())
        name = argv[argv.index("get") + 2]
        status = {
            "flux2-sync": {"artifact": {"revision": f"main@sha1:{self._applied}"}},
            "apps": {"lastAppliedRevision": f"main@sha1:{self._applied}", "history": [self._history()]},
        }.get(name, {})
        interval = self._release if name == "external-dns-ingress" else self._sync
        return json.dumps(
            {"metadata": {"name": name}, "spec": {"interval": interval}, "status": {"conditions": READY, **status}}
        )

    def _comments(self) -> list[dict[str, object]]:
        later = [_comment(4, BOT, "08:18:00", self._replan)] if self._replan else []
        return [
            _comment(1, BOT, self._times["planned"], PLAN),
            _comment(2, "somebody", "08:00:00", f"atlantis apply -d {DIR}"),
            _comment(3, BOT, self._times["answered"], APPLY),
            *later,
        ]

    def _pull_request(self) -> dict[str, object]:
        return {
            "html_url": "https://example.test/pull/7",
            "created_at": f"2027-01-15T{self._times['created']}Z",
            "merged_at": f"2027-01-15T{self._times['merged']}Z",
            "merge_commit_sha": COMMIT,
        }

    def _history(self) -> dict[str, object]:
        return {
            "firstReconciled": f"2027-01-15T{self._times['reconciled']}Z",
            "lastReconciledStatus": "ReconciliationSucceeded",
            "metadata": {"revision": f"main@sha1:{self._applied}"},
        }


@pytest.fixture
def page() -> MagicMock:
    return create_autospec(Page, instance=True)


@pytest.fixture
def camera(monkeypatch: pytest.MonkeyPatch, page: MagicMock) -> FakeCamera:
    """Give every stage a page without a browser and this camera. The parts of a web page always show."""
    camera = FakeCamera()
    stage = Stage(page, camera)
    monkeypatch.setattr("record_change.open_stage", lambda _studio, _context: stage)
    monkeypatch.setattr("record_change.show_part", lambda _stage, part: camera.parts.append(part))
    return camera


@pytest.fixture
def studio(tmp_path: Path) -> Studio:
    meta = RecordingMeta(environment="OVHcloud dev", commit="abc1234", recorded_on=date(2027, 1, 14))
    started = datetime(2027, 1, 15, 7, 30, tzinfo=UTC)
    return Studio(create_autospec(Browser, instance=True), SecretGuard({}), tmp_path, meta, started)


def _film(platform: FakePlatform, number: str = "7") -> ChangeFilm:
    return ChangeFilm(ChangeSettings(pr=number, kubeconfig=Path("/k/config")), platform)


def _documents(page: MagicMock) -> list[str]:
    """Return the local pages that the film showed, in video order."""
    return [call.args[0] for call in page.set_content.call_args_list]


def _step_details(document: str) -> list[tuple[str, str]]:
    """Return the title and the detail text of each step in a diagram."""
    return re.findall(r"<b>(.*?)</b><span>(.*?)</span>", document)


@pytest.mark.parametrize("stage", NUMBERED_STAGES)
def test_stage_needs_pr_number(stage: str) -> None:
    """Without a number the stage stops before it asks GitHub or the cluster."""
    platform = FakePlatform()

    with pytest.raises(ValueError, match=f"stage {stage} needs the number of the pull request"):
        getattr(_film(platform, ""), stage)()

    assert platform.calls == []


@pytest.mark.parametrize("number", ["retake", "0", "-7", "7a", "7\n", "../1"])
def test_number_must_be_numeric(number: str) -> None:
    with pytest.raises(ValueError, match="pr"):
        ChangeSettings(pr=number)


def test_every_stage_checks_before_the_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every stage has a preparation, and the video has the fixed order, name and limit."""
    monkeypatch.delenv("SRDP_PR", raising=False)

    video = change_video()

    assert tuple(video.stages) == STAGES
    assert all(isinstance(stage, PreparedStage) for stage in video.stages.values())
    assert video.name == "video-3-pr-tot-platform"
    assert video.limit_seconds == 180


def test_number_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SRDP_PR", "42")

    assert ChangeSettings().pr == "42"


def test_before_films_the_old_intervals(camera: FakeCamera, studio: Studio) -> None:
    """This stage needs no number and asks only the cluster."""
    platform = FakePlatform(sync="2m", release="30m")

    segments = _film(platform, "").before()(studio)

    kubectl = ["kubectl", "--kubeconfig", "/k/config", "get"]
    assert platform.calls == [
        [*kubectl, "gitrepository", "flux2-sync", "--namespace", "flux-system", "-o", "json"],
        [*kubectl, "helmrelease", "external-dns-ingress", "--namespace", "external-dns", "-o", "json"],
    ]
    assert [output.splitlines()[1].split() for _, output in camera.terminals] == [
        ["flux2-sync", "2m", "Ready", "0a1b2c3d"],
        ["external-dns-ingress", "30m", "Ready"],
    ]
    assert [segment.path.stem for segment in segments] == ["title-1", "overview-1", "source-1", "release-1"]


def test_before_refuses_a_changed_cluster() -> None:
    """A cluster that already has the change is no starting point."""
    with pytest.raises(PlatformCheckError, match="flux2-sync has interval 1m, this stage needs 2m"):
        _film(FakePlatform(), "").before()


@pytest.mark.parametrize(
    ("stage", "moments"),
    [
        ("plan", {"planned": "07:59:00"}),
        ("merge", {"merged": "08:14:00"}),
        ("after", {"reconciled": "08:21:00"}),
        ("after", {"reconciled": "07:59:00"}),
        ("after", {"planned": "07:59:00"}),
        ("after", {"answered": "08:22:20"}),
    ],
    ids=["plan", "merge", "flux", "before-start", "plan-after", "apply-after-merge"],
)
def test_stage_refuses_wrong_order(stage: str, moments: dict[str, str]) -> None:
    """A step that is not after the step before it stops the stage."""
    with pytest.raises(PlatformCheckError, match="order"):
        getattr(_film(FakePlatform(**moments)), stage)()


@pytest.mark.parametrize("stage", ["apply", "after"])
def test_apply_needs_an_earlier_plan(stage: str) -> None:
    """A plan that came after the apply is not the plan that Atlantis applied."""
    with pytest.raises(PlatformCheckError, match="no plan answer"):
        getattr(_film(FakePlatform(answered="08:04:00")), stage)()


@pytest.mark.parametrize("replan", [NO_CHANGES, PLAN], ids=["no-changes", "same-counts"])
def test_after_keeps_the_applied_plan(camera: FakeCamera, studio: Studio, page: MagicMock, replan: str) -> None:
    """A plan between the apply and the merge does not change the times on the closing page."""
    _film(FakePlatform(replan=replan)).after()(studio)

    assert _step_details(_documents(page)[-1]) == [
        ("Voorstel", "GitHub, start"),
        ("Plan", "Atlantis, na 5 minuten"),
        ("Uitvoeren", "Atlantis, na 15 minuten"),
        ("Samenvoegen", "GitHub, na 22 minuten"),
        ("Bijgewerkt", "Flux, na 23 minuten"),
    ]


@pytest.mark.parametrize("replan", [NO_CHANGES, PLAN], ids=["no-changes", "same-counts"])
def test_apply_ignores_a_later_plan(camera: FakeCamera, studio: Studio, replan: str) -> None:
    """A plan after the apply does not stop a retake of the stage."""
    segments = _film(FakePlatform(replan=replan)).apply()(studio)

    assert [segment.path.stem for segment in segments] == ["part-apply-1", "command-1", "applied-1", "faster-1"]


def test_total_runs_from_pull_request_to_flux(camera: FakeCamera, studio: Studio, page: MagicMock) -> None:
    """The closing heading and subtitle name the time from the pull request to Flux."""
    platform = FakePlatform(
        created="10:00:00", planned="10:02:00", answered="10:07:00", merged="10:14:00", reconciled="10:15:10"
    )

    segments = _film(platform).after()(studio)

    assert segments[-1].texts[0] == "Van voorstel tot bijgewerkt platform duurde het 15 minuten."
    closing = _documents(page)[-1]
    assert "<h1>Van voorstel tot platform in 15 minuten</h1>" in closing
    assert _step_details(closing) == [
        ("Voorstel", "GitHub, start"),
        ("Plan", "Atlantis, na 2 minuten"),
        ("Uitvoeren", "Atlantis, na 7 minuten"),
        ("Samenvoegen", "GitHub, na 14 minuten"),
        ("Bijgewerkt", "Flux, na 15 minuten"),
    ]


def test_plan_names_its_own_time(camera: FakeCamera, studio: Studio) -> None:
    """The step of the plan names the time from the pull request to the plan."""
    segments = _film(FakePlatform()).plan()(studio)

    texts = {filmed.path.stem: filmed.texts for filmed in segments}
    assert texts["part-plan-1"] == ("Het plan volgt 5 minuten na het voorstel.",)
    assert list(texts) == ["part-proposal-1", "diff-1", "diff-2", "part-plan-1", "plan-1"]


@pytest.mark.parametrize("stage", STAGES)
def test_no_placeholder_shows(camera: FakeCamera, studio: Studio, page: MagicMock, stage: str) -> None:
    """No page and no subtitle shows the placeholder, and only the closing page shows times."""
    old = {"sync": "2m", "release": "30m"} if stage == "before" else {}

    segments = getattr(_film(FakePlatform(**old)), stage)()(studio)

    documents = _documents(page)
    shown = [*documents, *(text for filmed in segments for text in filmed.texts)]
    assert not any("{elapsed}" in text or "geknipt" in text for text in shown)
    timed = documents[:-1] if stage == "after" else documents
    assert not any(", na " in document for document in timed)


@pytest.mark.parametrize(
    ("stage", "parts"),
    [
        (
            "plan",
            [
                WebPart(
                    "https://example.test/pull/7/files",
                    "[data-tagsearch-path='deploy/opentofu/ovhcloud/lakehouse/envs/dev/main.tf']",
                    "tr:has(td.blob-code-addition):has-text('sync_interval = \"1m\"')",
                    1,
                ),
                WebPart(
                    "https://example.test/pull/7/files",
                    "[data-tagsearch-path='deploy/gitops/clusters/ovhcloud/dev/apps/external-dns-values.yaml']",
                    "tr:has(td.blob-code-addition):has-text('interval: 10m')",
                    2,
                ),
                WebPart(
                    "https://example.test/pull/7",
                    "#issuecomment-1 .timeline-comment",
                    ".comment-body :text('Plan: 0 to add, 2 to change, 0 to destroy.')",
                    1,
                ),
            ],
        ),
        (
            "apply",
            [
                WebPart(
                    "https://example.test/pull/7",
                    "#issuecomment-2 .timeline-comment",
                    ".comment-body :text('atlantis apply')",
                    1,
                ),
                WebPart(
                    "https://example.test/pull/7",
                    "#issuecomment-3 .timeline-comment",
                    ".comment-body :text('apply of dev finished')",
                    1,
                ),
            ],
        ),
        (
            "merge",
            [
                WebPart(
                    "https://example.test/pull/7",
                    "[data-component=PageHeader]:has([data-component=StateLabel][data-status=pullMerged])",
                    "[data-component=StateLabel][data-status=pullMerged]",
                    1,
                ),
            ],
        ),
        ("after", []),
    ],
    ids=["plan", "apply", "merge", "after"],
)
def test_stage_films_the_named_parts(camera: FakeCamera, studio: Studio, stage: str, parts: list[WebPart]) -> None:
    """Each stage shows the files, comments and label that its subtitles name, in that order."""
    getattr(_film(FakePlatform()), stage)()(studio)

    assert camera.parts == parts


def test_apply_films_the_new_interval(camera: FakeCamera, studio: Studio) -> None:
    segments = _film(FakePlatform()).apply()(studio)

    [(command, output)] = camera.terminals
    assert command == "kubectl get gitrepository flux2-sync --namespace flux-system"
    assert output.splitlines()[1].split() == ["flux2-sync", "1m", "Ready", "0a1b2c3d"]
    assert [segment.path.stem for segment in segments] == ["part-apply-1", "command-1", "applied-1", "faster-1"]


def test_apply_waits_for_the_new_interval() -> None:
    with pytest.raises(PlatformCheckError, match="flux2-sync has interval 2m, this stage needs 1m"):
        _film(FakePlatform(sync="2m")).apply()


def test_after_films_merge_commit_and_release(camera: FakeCamera, studio: Studio) -> None:
    segments = _film(FakePlatform()).after()(studio)

    assert [output.splitlines()[1].split() for _, output in camera.terminals] == [
        ["apps", "1m", "Ready", "0a1b2c3d"],
        ["external-dns-ingress", "10m", "Ready"],
    ]
    assert [segment.path.stem for segment in segments] == ["part-flux-1", "revision-1", "updated-1", "closing-1"]


def test_merge_shows_its_step_first(camera: FakeCamera, studio: Studio) -> None:
    """The diagram of the step comes before the state of the pull request."""
    segments = _film(FakePlatform()).merge()(studio)

    assert [segment.path.stem for segment in segments] == ["part-merge-1", "merged-1"]


def test_after_needs_the_merge_commit() -> None:
    """A cluster on another commit is refused, also when the intervals are right."""
    with pytest.raises(PlatformCheckError, match="apps is on ffffffff"):
        _film(FakePlatform(applied=OTHER)).after()
