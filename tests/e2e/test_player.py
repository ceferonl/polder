"""Tests of the player page; the browser test is skipped when Chromium or ffmpeg is not installed."""

import base64
import re
import shutil
from pathlib import Path

import pytest
from player import player_page
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright
from record_session import run_tool

VTT = "WEBVTT\n\n00:00:00.000 --> 00:00:03.000\nÉén stap.\n"


def test_page_has_default_track() -> None:
    """The page shows the video with one Dutch subtitle track that is on by default."""
    page = player_page("video-test.webm", VTT)

    assert '<html lang="nl">' in page
    assert "<video controls" in page
    assert 'src="video-test.webm"' in page
    assert page.count("<track") == 1
    track = re.search(r"<track[^>]*>", page)
    assert track is not None
    assert 'kind="subtitles"' in track[0]
    assert 'srclang="nl"' in track[0]
    assert " default" in track[0]
    data = re.search(r'src="data:text/vtt;base64,([^"]+)"', track[0])
    assert data is not None
    assert base64.b64decode(data[1]).decode("utf-8") == VTT


def test_page_escapes_the_name() -> None:
    """A quote in the file name does not end the attribute."""
    page = player_page('a"b.webm', VTT)

    assert 'src="a&quot;b.webm"' in page
    assert 'a"b' not in page


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed")
def test_track_shows_on_start(tmp_path: Path) -> None:
    """Opened as a file, the page shows the subtitles when the video plays."""
    run_tool(
        [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:r=25:d=3",
            "-c:v", "libvpx", "-y", str(tmp_path / "video-test.webm"),
        ],
        60,
    )  # fmt: skip
    page_file = tmp_path / "video-test.html"
    page_file.write_text(player_page("video-test.webm", VTT), encoding="utf-8")
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except PlaywrightError:
            pytest.skip("Chromium is not installed")
        page = browser.new_page()
        page.goto(page_file.as_uri())

        page.evaluate("() => { const v = document.querySelector('video'); v.muted = true; return v.play(); }")
        page.wait_for_function(
            "() => (document.querySelector('video').textTracks[0].activeCues || []).length > 0", timeout=10_000
        )

        assert page.evaluate("() => document.querySelector('video').textTracks[0].mode") == "showing"
        browser.close()
