# SPDX-License-Identifier: MPL-2.0
"""Keep what the spike found out about the managed lakehouse, and apply it to the platform code of a process."""

import argparse
import functools
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import duckdb
from lh_report import Noted
from pydantic import BaseModel, Field

from srdp.io import lake
from srdp.io.storage import sql_string

PROBE_SCHEMAS = ("spike_probe", "spike_probe_two")
FINDINGS_FILE = "findings.json"
REALM_VARIABLE = "LAKEHOUSE_SPIKE_REALM"
REALM_HEADER = "Polaris-Realm"
_ACCOUNT_FIELDS = ("CLIENT_ID", "CLIENT_SECRET", "S3_KEY_ID", "S3_SECRET")
# The findings that change the platform code. `s3_prefix` is a platform setting, and `dlt_fits` changes nothing.
WORKAROUNDS = ("technical_schema", "schemas_through", "writer_account", "realm_header")


class Findings(BaseModel):
    """Where the managed lakehouse differs from what the platform expects."""

    s3_prefix: str | None = None
    technical_schema: str = Field(default="_lake", pattern=r"^[a-z_][a-z0-9_]*$")
    schemas_through: Literal["catalog", "api"] = "catalog"
    writer_account: Literal["writer", "admin"] = "writer"
    realm_header: bool = False
    dlt_fits: bool = True


def read_findings(path: Path) -> Findings:
    """Read the findings from ``path``.

    Raises:
        FileNotFoundError: If no probe has written them.
    """
    if not path.exists():
        msg = f"no findings at {path}; run `just spike-lakehouse-run <target> catalog` first"
        raise FileNotFoundError(msg)
    return Findings.model_validate_json(path.read_text(encoding="utf-8"))


def write_findings(path: Path, findings: Findings) -> None:
    """Write ``findings`` to ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(findings.model_dump_json(indent=2) + "\n", encoding="utf-8")


def judge_passed(findings: Findings, detail: str) -> Noted:
    """Return the outcome of a step that passed, which names the workarounds that it needed."""
    if findings.s3_prefix:
        detail = f"{detail}; setting s3_prefix {findings.s3_prefix!r}"
    if not findings.dlt_fits:
        detail = f"{detail}; dlt_fits is false"
    defaults = Findings()
    workarounds = [name for name in WORKAROUNDS if getattr(findings, name) != getattr(defaults, name)]
    if workarounds:
        return Noted("works-with-workaround", f"{detail}; workarounds: {', '.join(workarounds)}")
    return Noted("works", detail)


def all_schemas(findings: Findings) -> tuple[str, ...]:
    """Return every schema of the spike: the lakehouse layers, the technical schema and the probe schemas."""
    # The images of the apps have no seed, and ty leaves projects/ out.
    from seed.lakehouse import LAKEHOUSE_SCHEMAS  # noqa: PLC0415  # ty: ignore[import-not-found]

    return (*LAKEHOUSE_SCHEMAS, findings.technical_schema, *PROBE_SCHEMAS)


def apply(findings: Findings, account: Literal["writer", "reader"]) -> None:
    """Set the keys of ``account`` and patch the platform code of this process as ``findings`` asks.

    A later call replaces the patches of an earlier one.

    Args:
        findings: The differences to work around.
        account: Whether this process writes the lake or only reads it.

    Raises:
        RuntimeError: If ``srdp.api.main`` is loaded, because it has already read the technical schema.
        KeyError: If a key of the account, or the realm for ``realm_header``, is not set.
    """
    if "srdp.api.main" in sys.modules:
        msg = "apply must run before srdp.api.main is imported"
        raise RuntimeError(msg)
    from srdp.io import iceberg  # noqa: PLC0415  # not every host command needs PyArrow

    name = findings.writer_account if account == "writer" else "reader"
    keys = {f"ICEBERG_{field}": os.environ[f"LAKEHOUSE_SPIKE_{name.upper()}_{field}"] for field in _ACCOUNT_FIELDS}
    realm = os.environ[REALM_VARIABLE] if findings.realm_header else None
    os.environ.update(keys, ICEBERG_S3_PREFIX=findings.s3_prefix or "")
    for module in (lake, iceberg):
        # The constant has a literal type, and this patch replaces it.
        module.TECHNICAL_SCHEMA = findings.technical_schema  # ty: ignore[invalid-assignment]

    by_api = findings.schemas_through == "api"
    _patch(iceberg.IcebergCatalog, "ensure_schema", _skip_schema if by_api else None)
    _patch(iceberg, "_drop_schema", _drop_tables_only if by_api else None)
    _patch(iceberg, "_login_sql", None if realm is None else functools.partial(_login_with_realm, realm))
    if account == "reader":
        return
    from srdp.io import lake_dlt  # noqa: PLC0415  # the images of the apps have no dlt

    _patch(lake_dlt.IcebergRestClient, "get_open_table_catalog", _open_without_namespace if by_api else None)
    _patch(lake_dlt, "iceberg_catalog_config", None if realm is None else functools.partial(_config_with_realm, realm))


def _patch(owner: object, name: str, replacement: Callable[..., object] | None) -> None:
    """Replace a function by ``replacement``, which gets the original first. None puts the original back."""
    current = getattr(owner, name)
    original = getattr(current, "__wrapped__", current)
    if replacement is None:
        setattr(owner, name, original)
        return

    def patched(*args: object, **kwargs: object) -> object:
        return replacement(original, *args, **kwargs)

    setattr(owner, name, functools.update_wrapper(patched, original))


def _skip_schema(_original: object, *_args: object) -> None:
    """Create no schema, because API v2 did."""


def _drop_tables_only(_original: object, conn: duckdb.DuckDBPyConnection, schema: str) -> None:
    """Drop the tables of ``schema`` and keep the schema."""
    from srdp.io import iceberg  # noqa: PLC0415

    for table in iceberg._table_names(conn, schema):  # noqa: SLF001
        iceberg._drop_table(conn, schema, table)  # noqa: SLF001


def _login_with_realm(realm: str, original: Callable[..., str], settings: object) -> str:
    """Add the realm header to the statement that creates the login."""
    header = f"EXTRA_HTTP_HEADERS MAP {{'{REALM_HEADER}': {sql_string(realm)}}}"
    return f"{original(settings).removesuffix(')')}, {header})"


def _open_without_namespace(
    original: Callable[..., object], client: object, table_format: str, catalog_name: str | None = None
) -> object:
    """Return the REST catalog of a dlt client and create no namespace."""
    if table_format != "iceberg":
        return original(client, table_format, catalog_name)
    return client._rest_catalog  # noqa: SLF001  # ty: ignore[missing-attribute]


def _config_with_realm(realm: str, original: Callable[..., dict], target: object) -> dict:
    """Add the realm header to the PyIceberg properties."""
    return {**original(target), f"header.{REALM_HEADER}": realm}


def _show(value: object) -> str:
    """Return a finding as a shell script reads it."""
    if value is None:
        return ""
    return str(value).lower() if isinstance(value, bool) else str(value)


def main(argv: list[str] | None = None) -> None:
    """Print one finding, or the names of all schemas, from ``$LH_RESULTS/findings.json``."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="print one finding").add_argument("field", choices=list(Findings.model_fields))
    commands.add_parser("schemas", help="print the schema names")
    args = parser.parse_args(argv)
    findings = read_findings(Path(os.environ["LH_RESULTS"]) / FINDINGS_FILE)
    if args.command == "show":
        output = _show(getattr(findings, args.field))
    else:
        output = " ".join(all_schemas(findings))
    sys.stdout.write(output + "\n")


if __name__ == "__main__":
    main()
