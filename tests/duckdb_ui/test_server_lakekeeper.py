"""Tests for the SQL that the DuckDB UI runs on a lake in Garage, as DuckLake and as Iceberg.

They need the Iceberg probe stack, see ``just iceberg-probe-up`` and ``just iceberg-probe-test``.
"""

import uuid

import pytest
from iceberg_probe_client import TOKEN_URL
from tests.duckdb_ui.console import OUTSIDE, ROWS, Console, ConsoleError, running_console
from tests.lakekeeper import delete_files, iceberg_settings, probe_bucket, s3_settings

from srdp.io.ducklake import DuckLakeCatalog
from srdp.io.iceberg import IcebergSettings
from srdp.io.storage import S3StorageBackend

pytestmark = pytest.mark.lakekeeper

NEIGHBOUR = "neighbour.txt"
CREATE = f"CREATE TABLE ducklake.main.orders AS SELECT range AS id FROM range({ROWS})"


@pytest.fixture
def ducklake_console(lakekeeper, ducklake_settings):
    """A UI server with the reader key on a DuckLake in Garage, and the root of its data files."""
    prefix = f"test-{uuid.uuid4().hex[:12]}"
    bucket = probe_bucket(lakekeeper)
    writer, reader = (
        DuckLakeCatalog(ducklake_settings, S3StorageBackend(s3_settings(lakekeeper, account, prefix)))
        for account in ("writer", "reader")
    )
    try:
        with writer.connect() as conn:
            conn.execute(CREATE)
        with running_console(reader) as console:
            yield console, S3StorageBackend(s3_settings(lakekeeper, "reader", prefix)).get_base_path()
    finally:
        delete_files(bucket, prefix)


@pytest.fixture
def iceberg_console(iceberg_lake):
    """A UI server with the reader account on an Iceberg warehouse, and the root of its data files."""
    with iceberg_lake.writer.connect() as conn:
        iceberg_lake.writer.ensure_schema(conn, "main")
        conn.execute(CREATE)
    with running_console(iceberg_lake.reader) as console:
        yield console, f"s3://{iceberg_lake.root}/"


@pytest.fixture(params=["ducklake_console", "iceberg_console"])
def console_and_root(request) -> tuple[Console, str]:
    """The console on each lake format, with the root of the data files."""
    return request.getfixturevalue(request.param)


def test_console_reads_the_bucket(console_and_root) -> None:
    """The data files in the bucket stay readable."""
    console, _ = console_and_root
    assert b"499500" in console.run("SELECT sum(id)::VARCHAR FROM ducklake.main.orders")


@pytest.mark.parametrize("name", ["environ", "http", "bucket", "widen"])
def test_console_stays_in_the_bucket(console_and_root, name) -> None:
    """A statement that reaches outside the lake is refused."""
    console, _ = console_and_root
    refusal = "configuration has been locked" if name == "widen" else "Permission Error"
    with pytest.raises(ConsoleError, match=refusal):
        console.run(OUTSIDE[name])


def test_console_stays_in_its_prefix(console_and_root) -> None:
    """Another prefix in the bucket of the lake is refused, also for the reader key of the lake."""
    console, root = console_and_root
    neighbour = f"{root.rstrip('/')}-{NEIGHBOUR}"
    with pytest.raises(ConsoleError, match="Permission Error"):
        console.run(f"SELECT * FROM read_text('{neighbour}')")


def _login(settings: IcebergSettings, token_url: str) -> str:
    """Return a statement that makes DuckDB ask ``token_url`` for a token."""
    secret = settings.client_secret.get_secret_value() if settings.client_secret else ""
    return (
        f"CREATE TEMPORARY SECRET again (TYPE iceberg, CLIENT_ID '{settings.client_id}', CLIENT_SECRET '{secret}', "
        f"OAUTH2_SERVER_URI '{token_url}', OAUTH2_SCOPE '{settings.oauth2_scope}')"
    )


def test_console_gets_a_new_token(iceberg_console, lakekeeper) -> None:
    """The token endpoint stays reachable, because a token expires while the console runs."""
    console, _ = iceberg_console
    console.run(_login(iceberg_settings(lakekeeper, "reader", "unused"), TOKEN_URL))


def test_console_logs_in_nowhere_else(iceberg_console, lakekeeper) -> None:
    """Another token endpoint is refused."""
    console, _ = iceberg_console
    with pytest.raises(ConsoleError, match="disabled by configuration"):
        console.run(_login(iceberg_settings(lakekeeper, "reader", "unused"), f"{TOKEN_URL}/other"))
