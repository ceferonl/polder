"""Tests of the GitHub pages of video 8 on local copies, skipped when Chromium is not installed."""

from collections.abc import Generator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from platform_plan import PlatformCheckError
from playwright.sync_api import Browser, BrowserContext, Route
from playwright.sync_api import Error as PlaywrightError
from record_change import WebPart, show_part
from record_destroy import show_line
from record_platform import browser_context, show_unknown_host
from recording_plan import RecordingMeta
from secret_guard import SecretGuard, SecretLeakError
from stage_recorder import Studio, film_browser, open_stage

URL = "https://example.test/pull/7"
LINE = "Plan: 0 to add, 0 to change, 57 to destroy."
UUID = "0a1b2c3d-4e5f-4071-8293-a4b5c6d7e8f9"
PAGE = f"""<!doctype html><body>
<div id="issuecomment-1"><div class="timeline-comment"><h3>platform-atlantis</h3>
  <div class="comment-body"><p>project {UUID}</p>
  <pre># ip = 192.0.2.10
{LINE}
# urn:v1:eu:resource:cloudProject:{UUID}</pre><input value="somebody@example.test"></div></div></div>
</body>"""
PART = WebPart(URL, "#issuecomment-1 .timeline-comment", f".comment-body :text('{LINE}')")


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Studio]:
    """Give a browser, with short waits."""
    monkeypatch.setattr("record_platform.SETTLE_MS", 100)
    monkeypatch.setattr("film_screen.hold_seconds", lambda _texts: 0)
    meta = RecordingMeta(environment="OVHcloud dev", commit="abc1234", recorded_on=date(2027, 1, 14))
    try:
        with film_browser() as browser:
            yield Studio(browser, SecretGuard({}), tmp_path, meta, datetime.now(tz=UTC))
    except PlaywrightError:
        pytest.skip("Chromium is not installed")


def _context(browser: Browser, body: str = PAGE) -> BrowserContext:
    def serve(route: Route) -> None:
        route.fulfill(status=200, content_type="text/html", body=body)

    context = browser_context(browser)
    context.route("**/*", serve)
    return context


def test_only_the_summary_line_shows(studio: Studio) -> None:
    """The project ID, the address, the URN and the field of the comment are gone, so the scan passes."""
    page, camera = stage = open_stage(studio, _context(studio.browser))

    show_line(stage, PART, LINE)
    segment = camera.film("planned-1", ("Dit is het plan.",), "plan")

    assert page.locator("body").inner_text().splitlines() == ["platform-atlantis", LINE]
    assert "192.0.2.10" not in page.content()
    assert UUID not in page.content()
    assert page.locator(".comment-body pre").evaluate("(line) => line.style.outlineStyle") == "solid"
    assert segment.path.stat().st_size > 0


def test_only_the_error_line_shows(studio: Studio) -> None:
    """The paths and the command around the error of a failed apply are gone."""
    error = "padc-run: apply of dev failed (rc 1)"
    body = PAGE.replace(LINE, f"running padc-run dev apply in /var/lib/atlantis: exit status 1:\n{error}")
    stage = open_stage(studio, _context(studio.browser, body))

    show_line(stage, PART._replace(line=f".comment-body :text('{error}')"), error)
    stage.camera.film("stopped-1", ("Atlantis stopte met een fout.",), "stopped")

    assert stage.page.locator("body").inner_text().splitlines() == ["platform-atlantis", error]


def test_whole_comment_is_refused(studio: Studio) -> None:
    """Without the removal, the scan of the same comment stops the film and leaves no file."""
    stage = open_stage(studio, _context(studio.browser))
    show_part(stage, PART)

    with pytest.raises(SecretLeakError, match="ipv4"):
        stage.camera.film("planned-1", ("Dit is het plan.",), "plan")

    assert list(studio.folder.glob("*.webm")) == []


def test_missing_address_shows_the_error_page(studio: Studio) -> None:
    """The `.invalid` domain never has a DNS record."""
    stage = open_stage(studio, browser_context(studio.browser))

    show_unknown_host(stage, "https://dev.invalid", "the start page")

    assert "dev.invalid" in stage.page.locator("#main-message").inner_text()


def test_address_that_opens_is_refused(studio: Studio) -> None:
    stage = open_stage(studio, _context(studio.browser))

    with pytest.raises(PlatformCheckError, match="the start page opens"):
        show_unknown_host(stage, URL, "the start page")
