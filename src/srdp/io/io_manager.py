"""Dagster IO manager that persists asset outputs as lake tables, whatever the table format."""

import logging

import duckdb
import polars as pl
from dagster import (
    InitResourceContext,
    InputContext,
    IOManager,
    MetadataValue,
    OutputContext,
    TableColumn,
    TableSchema,
    io_manager,
)

from srdp.io.lake import LakeCatalog, LakeSettings, get_lake_catalog, quoted_ref, table_ref

logger = logging.getLogger(__name__)

_SOURCE_VIEW = "_data"


class LakeIOManager(IOManager):
    """Dagster IO manager that persists asset outputs as tables of a ``LakeCatalog``.

    Asset key path segments are resolved with ``table_ref``. Outputs replace the
    table, so partitioned assets are refused. Inputs are returned as ``pl.LazyFrame``, so operations are pushed
    down to DuckDB at ``.collect()`` time.

    Args:
        catalog: The lake variant that creates and replaces the tables.
        conn: A DuckDB connection with the catalog attached for writing.
    """

    def __init__(self, catalog: LakeCatalog, conn: duckdb.DuckDBPyConnection) -> None:
        """Store the catalog and the connection."""
        self._catalog = catalog
        self._conn = conn

    def handle_output(self, context: OutputContext, obj: pl.DataFrame | pl.LazyFrame) -> None:
        """Write a Polars DataFrame or LazyFrame to a lake table.

        DuckDB evaluates a LazyFrame plan itself, so the data never fully
        materialises in Python memory. The output metadata gets the schema,
        the row count and the null counts of every column.

        Args:
            context: Dagster output context containing the asset key.
            obj: The Polars DataFrame or LazyFrame to persist.

        Raises:
            NotImplementedError: If the asset is partitioned, because a replace would drop the other partitions.
            TableOwnerError: If another asset wrote the table.
        """
        owner = context.asset_key.to_user_string()
        if context.has_asset_partitions:
            msg = f"{owner} is partitioned, and LakeIOManager replaces whole tables"
            raise NotImplementedError(msg)
        ref = table_ref(list(context.asset_key.path))
        schema = ref.split(".", 2)[1]
        self._catalog.ensure_schema(self._conn, schema)
        self._conn.register(_SOURCE_VIEW, obj)
        try:
            self._catalog.replace_table(self._conn, ref, _SOURCE_VIEW, owner)
        finally:
            self._conn.unregister(_SOURCE_VIEW)

        quoted_table = quoted_ref(ref)
        described = self._conn.sql(f"DESCRIBE {quoted_table}").fetchall()
        row_count = self._conn.sql(f"SELECT COUNT(*) FROM {quoted_table}").fetchall()[0][0]  # noqa: S608

        column_names = [col_name for col_name, *_ in described]
        quoted = [name.replace('"', '""') for name in column_names]
        null_count_exprs = ", ".join(f'COUNT(*) FILTER (WHERE "{q}" IS NULL)' for q in quoted)
        null_counts_row = self._conn.sql(f"SELECT {null_count_exprs} FROM {quoted_table}").fetchall()[0]  # noqa: S608
        null_counts = dict(zip(column_names, null_counts_row, strict=True))

        context.add_output_metadata(
            {
                "dagster/row_count": row_count,
                "dagster/column_schema": TableSchema(
                    columns=[TableColumn(name=col_name, type=col_type) for col_name, col_type, *_ in described],
                ),
                "null_counts": MetadataValue.json(null_counts),
            },
        )
        logger.info("Wrote %d rows to %s.", row_count, ref)

    def load_input(self, context: InputContext) -> pl.LazyFrame:
        """Load a lake table as a Polars LazyFrame.

        Args:
            context: Dagster input context containing the upstream asset key.

        Returns:
            A lazy view of the table. Call ``.collect()`` to materialise.
        """
        ref = table_ref(list(context.asset_key.path))
        result = self._conn.sql(f"SELECT * FROM {quoted_ref(ref)}").pl(lazy=True)  # noqa: S608
        logger.info("Loaded lazy frame from %s.", ref)
        return result


@io_manager
def lake_io_manager(_init_context: InitResourceContext) -> LakeIOManager:
    """Dagster IO manager factory. The ``LAKE_FORMAT`` environment variable selects the table format.

    Register under the ``"io_manager"`` key, so it is every asset's default.
    """
    catalog = get_lake_catalog(LakeSettings())
    return LakeIOManager(catalog, catalog.connect(writer=True))
