"""Attach the lake and serve DuckDB's built-in UI through the proxy."""

import asyncio
import logging

from srdp.duckdb_ui.proxy import DuckDBUISettings, serve
from srdp.duckdb_ui.server import start_ui
from srdp.io.lake import LakeSettings, get_lake_catalog

logging.basicConfig(level=logging.INFO)

settings = DuckDBUISettings()
conn = start_ui(get_lake_catalog(LakeSettings()), settings.upstream_port)

asyncio.run(serve(settings))
