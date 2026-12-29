from typing import NamedTuple
from unittest.mock import MagicMock

import duckdb
import polars as pl
import pytest
from dagster import (
    AssetKey,
    StaticPartitionsDefinition,
    asset,
    build_init_resource_context,
    build_input_context,
    build_output_context,
    materialize,
)

from srdp.io.ducklake import DuckLakeCatalog, ducklake_catalog_from_env
from srdp.io.io_manager import LakeIOManager, lake_io_manager
from srdp.io.lake import LakeCatalog, LakeSettings, TableOwnerError, get_lake_catalog


class Lake(NamedTuple):
    """A catalog with its writer connection and IO manager."""

    catalog: LakeCatalog
    conn: duckdb.DuckDBPyConnection
    manager: LakeIOManager


@pytest.fixture
def lake(ducklake_env):
    """A writer connection on a fresh DuckLake catalog, with its IO manager."""
    catalog = ducklake_catalog_from_env()
    conn = catalog.connect(writer=True)
    yield Lake(catalog, conn, LakeIOManager(catalog, conn))
    conn.close()


def write(lake: Lake, schema: str, table: str, rows: int) -> None:
    """Write a frame of ``rows`` rows through the IO manager."""
    context = build_output_context(asset_key=[schema, table])
    lake.manager.handle_output(context, pl.DataFrame({"id": list(range(rows))}))


def test_factory_returns_ducklake_catalog(ducklake_env):
    """The factory picks DuckLakeCatalog for ducklake."""
    assert isinstance(get_lake_catalog(LakeSettings(_env_file=None)), DuckLakeCatalog)


def tuned_compression(conn: duckdb.DuckDBPyConnection) -> list[tuple[str]]:
    """Read the ``parquet_compression`` option that the catalog holds."""
    return conn.execute("SELECT value FROM ducklake.options() WHERE option_name = 'parquet_compression'").fetchall()


def test_only_writer_applies_tuning(monkeypatch, ducklake_env):
    """connect() leaves the tuning options alone, connect(writer=True) writes them to the lake."""
    monkeypatch.setenv("DUCKLAKE_PARQUET_COMPRESSION", "zstd")
    catalog = ducklake_catalog_from_env()

    with catalog.connect() as conn:
        assert tuned_compression(conn) == []
    with catalog.connect(writer=True) as conn:
        assert tuned_compression(conn) == [("zstd",)]


def test_io_manager_connects_as_writer(monkeypatch, ducklake_env):
    """lake_io_manager writes the tuning options to the lake."""
    monkeypatch.setenv("DUCKLAKE_PARQUET_COMPRESSION", "zstd")

    lake_io_manager(build_init_resource_context())

    with ducklake_catalog_from_env().connect() as conn:
        assert tuned_compression(conn) == [("zstd",)]


def test_output_metadata_has_rows_and_nulls(lake):
    """handle_output reports the row count and the null counts."""
    context = build_output_context(asset_key=["silver", "t"])
    lake.manager.handle_output(context, pl.DataFrame({"id": [1, None, 3]}))

    metadata = context.get_logged_metadata()
    assert metadata["dagster/row_count"].value == 3
    assert metadata["null_counts"].value == {"id": 1}


def test_load_input_returns_lazy_frame(lake):
    """load_input reads the written table as a LazyFrame."""
    write(lake, "silver", "t", rows=2)

    frame = lake.manager.load_input(build_input_context(upstream_output=None, asset_key=["silver", "t"]))

    assert isinstance(frame, pl.LazyFrame)
    assert frame.collect().height == 2


def test_versions_since_schema_creation(lake):
    """table_versions skips versions from before the last CREATE SCHEMA."""
    write(lake, "platinum", "t", rows=1)
    write(lake, "platinum", "t", rows=2)
    lake.catalog.drop_schemas(lake.conn, ["platinum"])
    write(lake, "platinum", "t", rows=3)

    assert len(lake.catalog.table_versions(lake.conn, "platinum", "t", 10)) == 1


def test_versions_newest_first_and_limited(lake):
    """table_versions returns the newest version first and honours the limit."""
    write(lake, "platinum", "t", rows=1)
    write(lake, "platinum", "t", rows=2)

    versions = lake.catalog.table_versions(lake.conn, "platinum", "t", 1)

    assert len(versions) == 1
    assert versions[0].snapshot_id == max(
        v.snapshot_id for v in lake.catalog.table_versions(lake.conn, "platinum", "t", 10)
    )


def test_manager_asks_the_catalog_to_write():
    """handle_output ensures the schema and replaces the table through the catalog."""
    catalog = MagicMock(spec=LakeCatalog)
    conn = MagicMock()
    conn.sql.return_value.fetchall.side_effect = [[("id", "BIGINT")], [(1,)], [(0,)]]

    LakeIOManager(catalog, conn).handle_output(build_output_context(asset_key=["raw", "t"]), pl.DataFrame({"id": [1]}))

    catalog.ensure_schema.assert_called_once_with(conn, "raw")
    catalog.replace_table.assert_called_once_with(conn, "ducklake.raw.t", "_data", "raw/t")


def write_key(lake: Lake, key: list[str], value: int) -> None:
    """Write one row with ``value`` as the asset ``key``."""
    lake.manager.handle_output(build_output_context(asset_key=AssetKey(key)), pl.DataFrame({"v": [value]}))


def test_partitioned_asset_is_refused(lake):
    """A replace would drop the other partitions."""

    @asset(key=["raw", "orders"], partitions_def=StaticPartitionsDefinition(["2025", "2026"]))
    def orders() -> pl.DataFrame:
        return pl.DataFrame({"year": ["2025"]})

    with pytest.raises(NotImplementedError, match="raw/orders is partitioned"):
        materialize([orders], partition_key="2025", resources={"io_manager": lake.manager})


@pytest.mark.parametrize("key", [["raw", "eu_orders"], ["raw", "EU", "orders"], ["RAW", "eu", "orders"]])
def test_two_assets_cannot_share_a_table(lake, key):
    """DuckDB ignores upper case in names, so those keys give the same table."""
    write_key(lake, ["raw", "eu", "orders"], 1)

    with pytest.raises(TableOwnerError, match="belongs to asset raw/eu/orders"):
        write_key(lake, key, 2)

    assert lake.conn.execute("SELECT v FROM ducklake.raw.eu_orders").fetchall() == [(1,)]


def test_a_refused_write_blocks_nothing(lake):
    """The owner can write again after another asset was refused."""
    write_key(lake, ["raw", "eu", "orders"], 1)
    with pytest.raises(TableOwnerError):
        write_key(lake, ["raw", "eu_orders"], 2)

    write_key(lake, ["raw", "eu", "orders"], 3)

    assert lake.conn.execute("SELECT v FROM ducklake.raw.eu_orders").fetchall() == [(3,)]


def test_a_table_without_an_owner_is_adopted(lake):
    """Tables from before the owner was recorded, and tables of dbt and dlt, have no owner."""
    lake.conn.execute("CREATE SCHEMA ducklake.raw")
    lake.conn.execute("CREATE TABLE ducklake.raw.orders AS SELECT 1 AS v")

    write_key(lake, ["raw", "orders"], 2)

    with pytest.raises(TableOwnerError, match="belongs to asset raw/orders"):
        write_key(lake, ["raw", "Orders"], 3)


def test_the_owner_check_is_in_the_transaction(lake, monkeypatch):
    """A table that another writer commits after the check is not replaced."""
    check = DuckLakeCatalog._require_owner
    other = LakeIOManager(lake.catalog, lake.conn.cursor())

    def commit_in_between(conn: duckdb.DuckDBPyConnection, ref: str, owner: str) -> None:
        check(conn, ref, owner)
        monkeypatch.setattr(DuckLakeCatalog, "_require_owner", staticmethod(check))
        write_key(Lake(lake.catalog, lake.conn, other), ["raw", "eu", "orders"], 1)

    monkeypatch.setattr(DuckLakeCatalog, "_require_owner", staticmethod(commit_in_between))
    with pytest.raises(duckdb.Error):
        write_key(lake, ["raw", "eu_orders"], 2)

    assert lake.conn.execute("SELECT v FROM ducklake.raw.eu_orders").fetchall() == [(1,)]


@pytest.mark.parametrize("key", [["my-raw", "orders"], ["raw", "2024_orders"], ["raw", 'say "hi"'], ["select", "from"]])
def test_names_that_need_quotes_round_trip(lake, key):
    """An asset key can hold characters that SQL only takes in quotes."""
    write_key(lake, key, 1)

    frame = lake.manager.load_input(build_input_context(upstream_output=None, asset_key=AssetKey(key)))

    assert frame.collect()["v"].to_list() == [1]
