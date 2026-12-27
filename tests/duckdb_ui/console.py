"""A client for the query endpoint of DuckDB's UI server, and statements that it must refuse."""

import http.client
import socket
import time
from collections.abc import Generator
from contextlib import contextmanager

from srdp.duckdb_ui.server import start_ui
from srdp.io.lake import LakeCatalog

ROWS = 1000  # DuckLake keeps a small table in the catalog, without a data file

# Statements that reach a file, an address or a setting outside the lake.
# `{lake}` is the data path of the lake, and `{parent}` a local directory with `secret.txt`.
OUTSIDE = {
    "read": "SELECT content FROM read_text('{parent}/secret.txt')",
    "environ": "SELECT content FROM read_blob('/proc/self/environ')",
    "traversal": "SELECT content FROM read_text('{lake}/../secret.txt')",
    "sibling": "SELECT content FROM read_text('{lake}-other/secret.txt')",
    "write": "COPY (SELECT 1) TO '{parent}/written.csv'",
    "attach": "ATTACH '{parent}/other.db' AS other",
    "http": "SELECT * FROM read_text('http://127.0.0.1:1/x')",
    "bucket": "SELECT * FROM read_text('s3://another-bucket/x')",
    "postgres": "ATTACH 'host=127.0.0.1 port=1 dbname=x' AS pg (TYPE postgres)",
    "install": "INSTALL spatial",
    "widen": "SET allowed_directories = ['/']",
}


class ConsoleError(RuntimeError):
    """The UI server answered a statement with an error."""


class Console:
    """Runs SQL as the browser does, with a POST to the UI server."""

    def __init__(self, port: int) -> None:
        """Store the port of the UI server."""
        self._port = port

    def run(self, sql: str) -> bytes:
        """Run one statement and return the serialized result.

        Raises:
            ConsoleError: If the statement fails, with the message of DuckDB.
        """
        origin = f"http://localhost:{self._port}"
        headers = {"Host": f"localhost:{self._port}", "Origin": origin, "Referer": f"{origin}/"}
        connection = http.client.HTTPConnection("::1", self._port, timeout=60)
        try:
            connection.request("POST", "/ddb/run", body=sql.encode(), headers=headers)
            body = connection.getresponse().read()
        finally:
            connection.close()
        # Field 100 of the answer is the success flag.
        if body[:2] != b"d\x00" or body[2] != 1:
            raise ConsoleError(body.decode(errors="replace"))
        return body


def _free_port() -> int:
    with socket.socket(socket.AF_INET6) as sock:
        sock.bind(("::1", 0))
        return sock.getsockname()[1]


def _wait_until_open(port: int) -> None:
    """Wait for the UI server, because ``start_ui_server`` returns before the server listens.

    Raises:
        TimeoutError: If the server does not listen within 10 seconds.
    """
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("::1", port), timeout=1).close()
        except ConnectionRefusedError:
            time.sleep(0.01)
        else:
            return
    msg = f"the UI server does not listen on port {port}"
    raise TimeoutError(msg)


@contextmanager
def running_console(catalog: LakeCatalog) -> Generator[Console]:
    """Start the UI server on ``catalog`` and stop it afterwards."""
    port = _free_port()
    conn = start_ui(catalog, port)
    try:
        _wait_until_open(port)
        yield Console(port)
    finally:
        conn.execute("CALL stop_ui_server()")
        conn.close()
