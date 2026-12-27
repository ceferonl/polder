"""Offline tests for the scenes and value checks in `e2e/destroy_plan.py`."""

import base64
import json
from datetime import UTC, date, datetime
from unittest.mock import create_autospec

import pytest
from change_plan import Comment, scene_after_cut
from destroy_plan import (
    DESTROY_LIMIT_SECONDS,
    DESTROY_SCENES,
    MARKER_FILE,
    MARKER_TEXT,
    check_marker_only,
    destroy_plan_answer,
    destroy_title_page,
    planned_scene,
)
from platform_plan import PlatformCheckError
from recording_plan import SEGMENT_TAIL_SECONDS, RecordingMeta
from secret_guard import SecretGuard, private_findings
from subtitles import Narration, cue_table, hold_seconds, place_cues, wrap_cue

from srdp.setup.padc_destroy_pr import GitHub, open_destroy_pr

BOT = "platform-atlantis-nonprod[bot]"
DIR = "deploy/opentofu/ovhcloud/lakehouse/envs/dev"
LINE = "Plan: 0 to add, 0 to change, 57 to destroy."
CUT_SCENES = ("marker", "planned", "applied", "gone")
THREE_DAYS = 3 * 24 * 3600


def _comments(summary: str) -> list[Comment]:
    body = f"Ran Plan for dir: `{DIR}` workspace: `default`\n\n```diff\n{summary}\n```\n"
    moment = datetime(2027, 1, 15, 8, tzinfo=UTC)
    return [Comment.model_validate({"id": 1, "user": {"login": BOT}, "created_at": moment, "body": body})]


def _filmed() -> list[tuple[str, ...]]:
    """Return the texts of every scene with the longest cut and a large count."""
    scenes = [planned_scene(9999) if scene.key == "planned" else scene for scene in DESTROY_SCENES]
    return [(scene_after_cut(scene, THREE_DAYS) if scene.key in CUT_SCENES else scene).texts for scene in scenes]


@pytest.mark.parametrize(
    ("line", "count"),
    [
        (LINE, 57),
        ("Plan: 0 to add, 0 to change, 1 to destroy.", 1),
        ("Plan: 0 to add, 0 to change, 57 to destroy, 8 to forget.", 57),
    ],
)
def test_count_comes_from_the_plan(line: str, count: int) -> None:
    plan = destroy_plan_answer(_comments(line))

    assert (plan.answer.line, plan.count) == (line, count)


@pytest.mark.parametrize(
    "line",
    [
        "Plan: 1 to add, 0 to change, 57 to destroy.",
        "Plan: 10 to add, 0 to change, 57 to destroy.",
        "Plan: 0 to add, 2 to change, 57 to destroy.",
        "Plan: 0 to add, 0 to change, 0 to destroy.",
        "Plan: 1 to import, 0 to add, 0 to change, 57 to destroy.",
        "No changes. No objects need to be destroyed.",
        f"{LINE} 192.0.2.10",
        f"{LINE}\n{LINE}",
    ],
)
def test_other_plan_is_refused(line: str) -> None:
    """Only a plan that deletes and does nothing else fits the subtitles. The message quotes nothing of the comment."""
    with pytest.raises(PlatformCheckError, match="is not a plan that only destroys") as caught:
        destroy_plan_answer(_comments(line))

    assert "192.0.2.10" not in str(caught.value)


def test_line_holds_nothing_else_of_the_comment() -> None:
    """The text that the scene shows is the summary, also when the comment holds other values."""
    plan = destroy_plan_answer(_comments(f"  # ip = 192.0.2.10\n{LINE}\nurn:v1:eu:resource:cloudProject:abc"))

    assert plan.answer.line == LINE


@pytest.mark.parametrize(
    "files",
    [
        [],
        [{"filename": MARKER_FILE, "status": "removed"}],
        [{"filename": f"{DIR}/main.tf", "status": "added"}],
        [{"filename": MARKER_FILE, "status": "added"}, {"filename": f"{DIR}/main.tf", "status": "modified"}],
    ],
    ids=["none", "removed", "other", "extra"],
)
def test_pull_request_adds_only_the_marker(files: list[dict[str, str]]) -> None:
    check_marker_only(json.dumps([{"filename": MARKER_FILE, "status": "added"}]))

    with pytest.raises(PlatformCheckError, match="does not only add DESTROY"):
        check_marker_only(json.dumps(files))


@pytest.mark.parametrize(("count", "text"), [(1, "1 onderdeel gaat weg"), (57, "57 onderdelen gaan weg")])
def test_subtitle_names_the_count(count: int, text: str) -> None:
    assert text in planned_scene(count).texts[-1]


def test_subtitles_fit_the_limits() -> None:
    """Every subtitle, also the longest cut, fits its lines and its reading time, and the whole video its limit."""
    texts = _filmed()
    segments = [Narration(seconds=hold_seconds(group) + SEGMENT_TAIL_SECONDS, texts=group) for group in texts]

    table = cue_table(place_cues(segments))

    assert table.count("| ja |") == sum(map(len, texts))
    # A scene can have one segment per subtitle, so each one can have a tail.
    assert sum(hold_seconds(group) + len(group) * 2 * SEGMENT_TAIL_SECONDS for group in texts) < DESTROY_LIMIT_SECONDS


def test_subtitles_hold_no_private_data() -> None:
    for text in (text for group in _filmed() for text in group):
        wrap_cue(text)
        assert [*private_findings(text, "subtitle"), *SecretGuard({}).scan(text, "subtitle")] == []


def test_title_page_names_environment() -> None:
    page = destroy_title_page(
        RecordingMeta(environment="OVHcloud dev", commit="abc1234", recorded_on=date(2027, 1, 14))
    )

    assert "Omgeving: OVHcloud dev" in page
    assert "14 januari 2027" in page


def test_marker_text_matches_padc_down() -> None:
    """The ring needs the path and the first words that `just padc-down dev` writes."""
    github = create_autospec(GitHub, instance=True)
    github.get.return_value = {"object": {"sha": "0a1b"}}
    github.send.return_value = {"content": {"sha": "0a1b"}, "html_url": "https://example.test/pull/7"}

    open_destroy_pr(github, "dev", datetime(2027, 1, 15, 8, tzinfo=UTC))

    [put] = [call.args for call in github.send.call_args_list if call.args[0] == "PUT"]
    assert put[1] == f"/contents/{MARKER_FILE}"
    assert base64.b64decode(put[2]["content"]).decode().startswith(MARKER_TEXT)
