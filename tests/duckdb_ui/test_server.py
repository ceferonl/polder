"""Tests for the SQL that the DuckDB UI runs, through its own HTTP endpoint."""

from pathlib import Path

import duckdb
import pytest
from tests.containers import docker
from tests.duckdb_ui.console import OUTSIDE, ROWS, Console, ConsoleError, running_console

from srdp.io.extensions import EXTENSIONS
from srdp.io.lake import LakeSettings, get_lake_catalog

SUM = "SELECT sum(id)::VARCHAR FROM ducklake.main.orders"
REFUSALS = {
    "install": "disabled",
    "widen": "configuration has been locked",
}


@pytest.fixture
def lake_dir(tmp_path):
    """The data directory of the lake, with files that are not part of the lake next to it."""
    (tmp_path / "secret.txt").write_text("synthetic-secret")
    (tmp_path / "lake-other").mkdir()
    (tmp_path / "lake-other" / "secret.txt").write_text("synthetic-secret")
    return tmp_path / "lake"


@pytest.fixture
def console(ducklake_settings, lake_dir):
    """A UI server on a DuckLake with one table that has a data file."""
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect() as conn:
        conn.execute(f"CREATE TABLE ducklake.main.orders AS SELECT range AS id FROM range({ROWS})")
    assert list(lake_dir.rglob("*.parquet"))
    with running_console(catalog) as running:
        yield running


def test_console_reads_the_lake(console: Console) -> None:
    """The data files of the lake stay readable."""
    assert b"499500" in console.run(SUM)


@pytest.mark.parametrize("name", OUTSIDE)
def test_console_stays_in_the_lake(console: Console, lake_dir, name: str) -> None:
    """A statement that reaches outside the lake is refused."""
    statement = OUTSIDE[name].format(parent=lake_dir.parent, lake=lake_dir)
    with pytest.raises(ConsoleError, match=REFUSALS.get(name, "Permission Error")):
        console.run(statement)


def test_console_reconnects_to_postgres(console: Console, postgres, ducklake_settings) -> None:
    """A new catalog connection is allowed after Postgres closed the old ones."""
    console.run(SUM)
    database = ducklake_settings.pg_db
    sql = f"SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = '{database}'"
    closed = docker("exec", postgres.name, "psql", "-U", "postgres", "-tAc", sql)
    assert int(closed.stdout) > 0
    assert b"499500" in console.run(SUM)


@pytest.fixture
def baked_directory(monkeypatch) -> None:
    """Point the lake at a directory that holds the platform extensions and ``excel``, as in an image."""
    with duckdb.connect() as conn:
        for name in (*EXTENSIONS, "ui", "excel"):
            conn.execute(f"INSTALL {name}")
        query = "SELECT install_path FROM duckdb_extensions() WHERE extension_name = 'excel'"
        [(path,)] = conn.execute(query).fetchall()
    monkeypatch.setenv("DUCKLAKE_EXTENSION_DIRECTORY", str(Path(path).parents[2]))


@pytest.mark.usefixtures("baked_directory")
def test_extra_image_extension_works(console: Console) -> None:
    """An extension that only the build argument DUCKDB_EXTENSIONS adds is usable."""
    assert b"1,234" in console.run("SELECT excel_text(1234, '#,##0')")


def test_browser_keeps_its_notebooks(console: Console) -> None:
    """The page attaches its own database at start, and saves the notebooks in it."""
    console.run("ATTACH IF NOT EXISTS '~/.duckdb/extension_data/ui/ui.db' AS _duckdb_ui")
    console.run("CREATE TABLE _duckdb_ui.main.notebooks AS SELECT 'my notebook' AS name")
    # FORCE waits for a write transaction that is still open, where a plain CHECKPOINT fails.
    console.run("FORCE CHECKPOINT _duckdb_ui")
    assert b"my notebook" in console.run("SELECT name FROM _duckdb_ui.main.notebooks")
