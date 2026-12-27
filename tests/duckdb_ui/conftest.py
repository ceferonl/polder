"""Fixtures for the tests of the DuckDB UI."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _own_home(monkeypatch, tmp_path) -> None:
    """Keep the notebooks of the UI out of the real home directory, and share its downloaded extensions."""
    extensions = Path.home() / ".duckdb" / "extensions"
    extensions.mkdir(parents=True, exist_ok=True)
    home = tmp_path / "home"
    (home / ".duckdb").mkdir(parents=True)
    (home / ".duckdb" / "extensions").symlink_to(extensions)
    monkeypatch.setenv("HOME", str(home))
