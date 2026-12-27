"""Start DuckDB's built-in UI on a connection with the lake attached."""

from pathlib import Path

import duckdb

from srdp.io.extensions import load_extension, load_image_extensions
from srdp.io.lake import LakeCatalog, LakeLocations
from srdp.io.storage import sql_string


def start_ui(catalog: LakeCatalog, port: int) -> duckdb.DuckDBPyConnection:
    """Attach the lake, start the UI server on IPv6 loopback and confine its SQL to the lake.

    Args:
        catalog: The lake to attach.
        port: Port of the UI server.

    Returns:
        The connection that the UI server uses. The server stops when it closes.
    """
    conn = catalog.connect()
    notebooks = Path.home() / ".duckdb" / "extension_data" / "ui" / "ui.db"
    # The ui extension creates only the last directory of extension_data, and the page none of this path.
    notebooks.parent.mkdir(parents=True, exist_ok=True)
    load_extension(conn, "ui")
    # The page attaches this database itself, which DuckDB refuses after _confine unless it is attached already.
    conn.execute(f"ATTACH {sql_string(str(notebooks))} AS _duckdb_ui")
    conn.execute("SET ui_local_port = ?", [port])
    conn.execute("CALL start_ui_server()")
    # DuckDB refuses LOAD after _confine.
    load_image_extensions(conn)
    _confine(conn, catalog.locations)
    return conn


def _confine(conn: duckdb.DuckDBPyConnection, locations: LakeLocations) -> None:
    """Refuse every file and address outside ``locations``, and every later change of a setting."""
    conn.execute("SET allowed_directories = ?", [locations.directories])
    conn.execute("SET allowed_paths = ?", [locations.paths])
    conn.execute("SET enable_external_access = false")
    conn.execute("SET lock_configuration = true")
