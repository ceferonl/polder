"""Offline tests for the scenes of the Azure video in `e2e/azure_plan.py`."""

from azure_plan import AZURE_SCENES, change_table
from subtitles import cue_seconds, wrap_cue


def test_every_subtitle_fits_the_limits() -> None:
    for scene in AZURE_SCENES:
        for text in scene.texts:
            wrap_cue(text)
            cue_seconds(text)


def test_table_shows_both_answers() -> None:
    table = change_table("Hofstra", "Postma")

    assert "Hofstra" in table
    assert "Postma" in table
