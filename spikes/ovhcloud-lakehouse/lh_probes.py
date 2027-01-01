# SPDX-License-Identifier: MPL-2.0
"""Probe the Iceberg catalog of the lakehouse step by step, and keep the workarounds that a step needs.

It runs in the runner image, which has no ``httpx``, so it cannot import ``lh_api``.
"""

import argparse
import functools
import logging
import os
import re
import secrets
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from http import HTTPStatus
from pathlib import Path
from typing import Literal, NamedTuple, Protocol
from urllib.parse import SplitResult, urlsplit

import dlt
import duckdb
import requests
from lh_report import STEPS_FILE, Noted, Recorder, Step
from lh_workaround import FINDINGS_FILE, PROBE_SCHEMAS, Findings, apply, read_findings, write_findings
from pyarrow import fs
from pydantic import BaseModel, ConfigDict, Field, Secret
from pyiceberg.catalog import load_catalog

from srdp.io import iceberg, lake_dlt
from srdp.io.lake import LAKE_ALIAS, LakeSettings, get_lake_catalog
from srdp.io.storage import IcebergS3Settings, S3StorageBackend, sql_identifier

LOG = logging.getLogger("lh_probes")

TECHNICAL_FALLBACK = "srdp_lake"
TABLE = "duck_probe"
DLT_TABLE = "dlt_probe"
DLT_PIPELINE = "lh_probe"
SOURCE_VIEW = "lh_probe_source"
WRITE_CHECK = "write_check"
SQL_TABLE = "gold.hr_employee"
REQUEST_SECONDS = 60
SQL_SECONDS = 300
# The address filter takes effect within about a minute, a role within a few seconds.
SIGN_IN_SECONDS = 180
ROLE_SECONDS = 60
RETRY_SECONDS = 10

_ADDRESS_REFUSAL = "source address not allowed"
# DuckDB starts the error of the token endpoint with this.
_LOGIN_FAILED = "could not get token"
_NETWORK = re.compile(
    r"could not (?:connect|resolve|establish)|failed to connect|connection (?:refused|reset|timed out)"
    r"|timeout was reached|timed out|ssl connect",
    re.IGNORECASE,
)
_CLIENT_ERRORS = range(400, 500)
_STATUS = re.compile(r"(?:[A-Za-z]+_|HTTP )([45]\d\d)\b")
# A time-out or a rate limit says nothing about what the account may do.
_TRANSIENT = (408, 429)
# A missing or an existing object is no refusal to create or drop one.
_NO_SCHEMA_REFUSAL = (404, 409)


class ProbeError(RuntimeError):
    """A probe does not show what it has to show."""


class OptionsFailedError(ProbeError):
    """Every option of a step failed."""

    def __init__(self, errors: Sequence[str], last: str) -> None:
        """Name the error of each option, and keep the text of the last one in ``last``."""
        super().__init__("; ".join(f"option {number}: {error}" for number, error in enumerate(errors, start=1)))
        self.last = last


class Clock(NamedTuple):
    """The time that a probe waits by."""

    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


CLOCK = Clock()


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


def _status(message: str) -> int | None:
    """Return the HTTP status of a refused request in ``message``, or None when no server refused."""
    found = _STATUS.search(message)
    status = int(found[1]) if found else 0
    return status if status in _CLIENT_ERRORS and status not in _TRANSIENT else None


def is_unreachable(message: str) -> bool:
    """Tell whether the address filter or the network kept the request away."""
    return _ADDRESS_REFUSAL in message.lower() or _NETWORK.search(message) is not None


def may_pass_at_sign_in(message: str) -> bool:
    """Tell whether a sign-in can succeed later. DuckDB may drop the text of the address filter from a 403."""
    return is_unreachable(message) or (_status(message) == HTTPStatus.FORBIDDEN and "ForbiddenException" not in message)


def is_sign_in_refusal(message: str) -> bool:
    """Tell whether a server refused the login or the attach. A missing realm can give 404."""
    return not is_unreachable(message) and _status(message) is not None


def is_schema_refusal(message: str) -> bool:
    """Tell whether the catalog refused to create or drop a schema. A refused login says nothing about that."""
    if is_unreachable(message) or _LOGIN_FAILED in message.lower() or "s3://" in message:
        return False
    return _status(message) not in (None, 401, *_NO_SCHEMA_REFUSAL)


def is_catalog_denial(message: str, catalog_url: str) -> bool:
    """Tell whether the catalog itself denied a request for lack of rights. A bucket also answers 403."""
    return (
        f"Request to '{catalog_url.rstrip('/')}" in message
        and "Forbidden_403" in message
        and "ForbiddenException" in message
    )


def is_bucket_denial(message: str) -> bool:
    """Tell whether the bucket denied a request for lack of rights."""
    return "ACCESS_DENIED" in message or "AccessDenied" in message


def try_in_order(
    attempt: Callable[[Findings], str | None], options: Sequence[Findings], refused: Callable[[str], bool]
) -> tuple[Findings, Noted]:
    """Try each of ``options`` until one works, and go to the next one only after a refusal.

    Args:
        attempt: Does the step with the given findings, and may return a remark for the detail.
        options: The current findings first, then each workaround.
        refused: Tells whether an error text is a refusal.

    Returns:
        The findings that work, and the outcome with the remark and the first error.

    Raises:
        OptionsFailedError: If more than one option failed, with the error of each.
        Exception: What ``attempt`` raised, when the first option is the only one that was tried.
    """
    errors: list[str] = []
    for findings in options:
        try:
            note = attempt(findings)
        except Exception as err:
            errors.append(f"{type(err).__name__}: {err}")
            if findings != options[-1] and refused(str(err)):
                continue
            if len(errors) == 1:
                raise
            raise OptionsFailedError(errors, str(err)) from None
        else:
            break
    notes = [note] if note else []
    if errors:
        return findings, Noted("works-with-workaround", "; ".join([*notes, f"first error: {errors[0]}"]))
    return findings, Noted("works", "; ".join(notes))


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------


def patiently(
    attempt: Callable[[Findings], str | None], passing: Callable[[str], bool], seconds: float, clock: Clock
) -> Callable[[Findings], str | None]:
    """Return ``attempt``, repeated while ``passing`` holds for its error.

    All calls of the result share the ``seconds``, which start now. Then the last error stands.
    """
    deadline = clock.now() + seconds

    def repeated(findings: Findings) -> str | None:
        while True:
            try:
                return attempt(findings)
            except Exception as err:
                if not passing(str(err)) or clock.now() + RETRY_SECONDS > deadline:
                    raise
            clock.sleep(RETRY_SECONDS)

    return repeated


def sign_in(
    findings: Findings, attempt: Callable[[Findings], str | None], realm: str, clock: Clock = CLOCK
) -> tuple[Findings, Noted]:
    """Sign in, and after a refusal once more with the header of ``realm``.

    It waits while the address filter or the network keeps the request away, also on a 403 that says nothing more.
    The header counts only when the login without it still fails after the login with it worked.
    """
    waiting = patiently(attempt, may_pass_at_sign_in, SIGN_IN_SECONDS, clock)
    options = [findings]
    if realm:
        options.append(findings.model_copy(update={"realm_header": True}))
    found, noted = try_in_order(waiting, options, is_sign_in_refusal)
    if found == findings:
        return found, noted
    try:
        waiting(findings)
    except Exception as err:
        if not is_sign_in_refusal(str(err)):
            raise
        return found, noted
    return findings, Noted("works", f"the realm header is not needed; {noted.detail}")


def _role_wait(
    attempt: Callable[[Findings], str | None], first: Findings, clock: Clock
) -> Callable[[Findings], str | None]:
    """Repeat a refused ``first`` option for a while, because its role may not be active yet."""
    waiting = patiently(attempt, is_schema_refusal, ROLE_SECONDS, clock)
    return lambda findings: (waiting if findings == first else attempt)(findings)


def schema_step(path: Path, attempt: Callable[[Findings], str | None], clock: Clock | None = None) -> Noted:
    """Do a schema change as writer and after a refusal as admin, and keep in ``path`` what works.

    With a ``clock``, a refusal of the first account counts only when it stays.
    When the catalog refuses both, the findings say that the schemas go through the API, and the step fails.
    """
    findings = read_findings(path)
    options = [findings]
    if findings.writer_account == "writer":
        options.append(findings.model_copy(update={"writer_account": "admin"}))
    if clock:
        attempt = _role_wait(attempt, findings, clock)
    try:
        found, noted = try_in_order(attempt, options, is_schema_refusal)
    except Exception as err:
        if is_schema_refusal(err.last if isinstance(err, OptionsFailedError) else str(err)):
            write_findings(path, findings.model_copy(update={"schemas_through": "api"}))
        raise
    write_findings(path, found)
    return noted


def technical_schema_step(path: Path, attempt: Callable[[Findings], str | None], clock: Clock = CLOCK) -> Noted:
    """Create the technical schema, and after a refusal that stays the one with a plain name."""
    findings = read_findings(path)
    fallback = findings.model_copy(update={"technical_schema": TECHNICAL_FALLBACK})
    if findings.schemas_through == "api":
        write_findings(path, fallback)
        return Noted("not-applicable", f"schemas go through the API, which creates {TECHNICAL_FALLBACK}")
    found, noted = try_in_order(_role_wait(attempt, findings, clock), [findings, fallback], is_schema_refusal)
    write_findings(path, found)
    return noted


def _connect(findings: Findings, account: Literal["writer", "reader"] = "writer") -> duckdb.DuckDBPyConnection:
    """Apply ``findings`` for the account and attach the lake."""
    apply(findings, account)
    return get_lake_catalog(LakeSettings()).connect(writer=account == "writer")


def _schemas(conn: duckdb.DuckDBPyConnection) -> list[str]:
    """List the schemas of the lake."""
    query = "SELECT schema_name FROM duckdb_schemas() WHERE database_name = ?"
    return [name for (name,) in conn.execute(query, [LAKE_ALIAS]).fetchall()]


def _show_catalog(findings: Findings) -> None:
    with _connect(findings) as conn:
        _schemas(conn)
        query = "SELECT database_name FROM duckdb_databases() WHERE database_name = ?"
        if not conn.execute(query, [LAKE_ALIAS]).fetchall():
            msg = f"DuckDB does not list the database {LAKE_ALIAS} after the attach"
            raise ProbeError(msg)


def _create_schema(schema: str, findings: Findings) -> None:
    """Create ``schema`` and check that the catalog lists it."""
    with _connect(findings) as conn:
        conn.execute(f"CREATE SCHEMA {LAKE_ALIAS}.{schema}")
    with _connect(findings) as conn:
        if schema not in _schemas(conn):
            msg = f"{schema} is not in the catalog after its creation"
            raise ProbeError(msg)


def _create_technical_schema(findings: Findings) -> str | None:
    """Create the technical schema, or keep one that exists: it can hold the version registers of a chain run."""
    with _connect(findings) as conn:
        if findings.technical_schema in _schemas(conn):
            return f"{findings.technical_schema} existed, so the catalog accepts the name"
    _create_schema(findings.technical_schema, findings)
    return None


def _drop_schema(schema: str, findings: Findings) -> None:
    with _connect(findings) as conn:
        iceberg._drop_schema(conn, schema)  # noqa: SLF001
    with _connect(findings) as conn:
        if schema in _schemas(conn):
            msg = f"{schema} is still in the catalog after its removal"
            raise ProbeError(msg)


def catalog_part(recorder: Recorder, path: Path) -> None:
    """Sign in and find out which account can make which schema. It starts from the default findings."""
    write_findings(path, Findings())
    # A schema that is there already proves nothing about the right to create one, so each run takes a new name.
    schema = f"{PROBE_SCHEMAS[0]}_{secrets.token_hex(4)}"

    def signed_in() -> Noted:
        found, noted = sign_in(read_findings(path), _show_catalog, os.environ.get("LAKEHOUSE_SPIKE_REALM", ""))
        write_findings(path, found)
        return noted

    def schema_created() -> Noted:
        noted = schema_step(path, functools.partial(_create_schema, schema), CLOCK)
        return Noted(noted.outcome, "; ".join(filter(None, [schema, noted.detail])))

    drop = functools.partial(_drop_schema, schema)
    steps = [
        Step("sign-in", signed_in),
        Step("schema-create", schema_created, needs=["sign-in"]),
        Step("schema-drop", lambda: schema_step(path, drop), needs=["schema-create"]),
        Step("technical-schema", lambda: technical_schema_step(path, _create_technical_schema), needs=["sign-in"]),
    ]
    recorder.run_all(steps)


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------


def derive_prefix(locations: Mapping[str, str], bucket: str) -> str | None:
    """Return the key prefix above the schema directories, when every table has the same one.

    Args:
        locations: Per schema the location of one of its tables.
        bucket: Bucket of the warehouse.

    Returns:
        The prefix without slashes at the ends, empty at the root of the bucket.
        None when a location is not ``s3://<bucket>/<prefix>/<schema>/<table>`` or the prefixes differ.
    """
    prefixes = set()
    for schema, location in locations.items():
        parts = urlsplit(location)
        segments = parts.path.strip("/").split("/")
        if parts.scheme not in ("s3", "s3a") or parts.netloc != bucket or segments[-2:-1] != [schema]:
            return None
        prefixes.add("/".join(segments[:-2]))
    return prefixes.pop() if len(prefixes) == 1 else None


def count_files(filesystem: fs.FileSystem, directories: Sequence[str]) -> int:
    """Count the files below ``directories``. A directory that is not there has none."""
    return sum(
        info.type == fs.FileType.File
        for directory in directories
        for info in filesystem.get_file_info(fs.FileSelector(directory, allow_not_found=True, recursive=True))
    )


def judge_reset(before: int, after: int, kept: int) -> str:
    """Judge a reset by the files of dlt before and after it.

    Args:
        before: Files of the dlt table before the reset.
        after: Files of dlt after the reset.
        kept: Files of the DuckDB tables after the reset.

    Raises:
        ProbeError: If there were no files to delete, or files are left.
    """
    if not before:
        msg = "no files under the dlt table before the reset, so the reset proves nothing"
        raise ProbeError(msg)
    if after:
        msg = f"the reset leaves {after} file(s) of dlt"
        raise ProbeError(msg)
    return f"{before} files of the dlt table before, 0 after; {kept} files of DuckDB tables stay, version registers included"


def reader_write_catalog(count: Callable[[], int], insert: Callable[[], object], catalog_url: str) -> str:
    """Show that the catalog denies the write of the reader.

    Args:
        count: Counts the rows of the table.
        insert: Writes a row with the login of the reader and the S3 key of the writer.
        catalog_url: Address of the catalog, which the denial must come from.

    Raises:
        ProbeError: If the write succeeds, fails for another reason, or changes the rows.
    """
    before = count()
    try:
        insert()
    except Exception as err:  # noqa: BLE001  # the text of any error decides
        if not is_catalog_denial(str(err), catalog_url):
            msg = f"not a refusal of the catalog: {type(err).__name__}: {err}"
            raise ProbeError(msg) from None
        refusal = str(err)
    else:
        msg = "the reader may write: the INSERT succeeded"
        raise ProbeError(msg)
    if (after := count()) != before:
        msg = f"the catalog refused, but the table has {after} rows instead of {before}"
        raise ProbeError(msg)
    return f"still {after} rows; {refusal}"


def reader_write_bucket(put: Callable[[], object], remove: Callable[[], object]) -> str:
    """Show that the bucket denies a new object of the reader.

    Args:
        put: Writes an object with the key of the reader.
        remove: Deletes that object, when the bucket accepts it.

    Raises:
        ProbeError: If the write succeeds or fails for another reason.
    """
    try:
        put()
    except Exception as err:  # noqa: BLE001  # the text of any error decides
        if not is_bucket_denial(str(err)):
            msg = f"not a refusal of the bucket: {type(err).__name__}: {err}"
            raise ProbeError(msg) from None
        return str(err)
    msg = "the reader may write: the PutObject succeeded"
    try:
        remove()
    except Exception as err:  # noqa: BLE001  # the write is the finding, also when the object stays
        msg = f"{msg}, and the object stays: {err}"
        raise ProbeError(msg) from None
    raise ProbeError(msg)


def reader_with_writer_key() -> iceberg.IcebergCatalog:
    """Return the catalog with the login of the reader and the S3 key that the process now has.

    DuckDB writes the data files before the commit, so with the key of the reader the bucket would refuse first.
    """
    login = iceberg.IcebergSettings(
        client_id=os.environ["LAKEHOUSE_SPIKE_READER_CLIENT_ID"],
        client_secret=Secret(os.environ["LAKEHOUSE_SPIKE_READER_CLIENT_SECRET"]),
    )
    return iceberg.IcebergCatalog(login, IcebergS3Settings())


def _ref(schema: str, table: str) -> str:
    return f"{LAKE_ALIAS}.{schema}.{table}"


def _count(conn: duckdb.DuckDBPyConnection, ref: str) -> int:
    row = conn.execute(f"SELECT count(*) FROM {ref}").fetchone()  # noqa: S608
    return row[0] if row else 0


def _writer_count(path: Path, ref: str) -> int:
    with _connect(read_findings(path)) as conn:
        return _count(conn, ref)


def _expect(what: str, got: object, wanted: object) -> None:
    if got != wanted:
        msg = f"{what}: {got} instead of {wanted}"
        raise ProbeError(msg)


def _probe_tables(conn: duckdb.DuckDBPyConnection) -> list[tuple[str, str]]:
    """List the tables of the probe schemas."""
    return [(schema, table) for schema in PROBE_SCHEMAS for table in iceberg._table_names(conn, schema)]  # noqa: SLF001


def _locations(path: Path, tables: Sequence[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Ask the catalog where each table lives, as a path without the scheme."""
    apply(read_findings(path), "writer")
    target = get_lake_catalog(LakeSettings()).dlt_credentials()
    catalog = load_catalog("lh_probe", **lake_dlt.iceberg_catalog_config(target))  # ty: ignore[invalid-argument-type]
    return {table: catalog.load_table(table).location() for table in tables}


def _without_scheme(location: str) -> str:
    return location.split("://", 1)[1].rstrip("/")


def _owner(schema: str) -> str:
    """Return the asset key that owns the probe table of ``schema``."""
    return f"{schema}/{TABLE}"


def _create_tables(path: Path) -> str:
    findings = read_findings(path)
    with _connect(findings) as conn:
        # An earlier run can have left a table, which would have more versions.
        for schema in PROBE_SCHEMAS:
            iceberg._drop_table(conn, schema, TABLE)  # noqa: SLF001
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect(writer=True) as conn:
        conn.execute(f"CREATE TEMP VIEW {SOURCE_VIEW} AS SELECT range AS id, 'row ' || range AS name FROM range(1, 4)")  # noqa: S608
        for schema in PROBE_SCHEMAS:
            catalog.ensure_schema(conn, schema)
            catalog.replace_table(conn, _ref(schema, TABLE), SOURCE_VIEW, _owner(schema))
    for schema in PROBE_SCHEMAS:
        _expect(f"rows in {schema}.{TABLE}", _writer_count(path, _ref(schema, TABLE)), 3)
    return f"3 rows in {TABLE} of {' and '.join(PROBE_SCHEMAS)}"


def _find_location(path: Path) -> str:
    tables = [(schema, TABLE) for schema in PROBE_SCHEMAS]
    locations = {schema: location for (schema, _), location in _locations(path, tables).items()}
    bucket = IcebergS3Settings().bucket
    prefix = derive_prefix(locations, bucket)
    findings = read_findings(path)
    write_findings(path, findings.model_copy(update={"s3_prefix": prefix, "dlt_fits": prefix is not None}))
    if prefix is None:
        msg = f"no shared prefix above the schema directories: {', '.join(locations.values())}"
        raise ProbeError(msg)
    return f"prefix {prefix!r}, from {', '.join(locations.values())}"


def _replace_table(path: Path) -> str:
    ref = _ref(PROBE_SCHEMAS[0], TABLE)
    findings = read_findings(path)
    apply(findings, "writer")
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect(writer=True) as conn:
        conn.execute(
            f"CREATE TEMP VIEW {SOURCE_VIEW} AS SELECT range AS id, 'new ' || range AS name, range * 10 AS extra "  # noqa: S608
            "FROM range(1, 3)"
        )
        catalog.replace_table(conn, ref, SOURCE_VIEW, _owner(PROBE_SCHEMAS[0]))
    with _connect(findings) as conn:
        rows = conn.execute(f"SELECT id, name, extra FROM {ref} ORDER BY id").fetchall()  # noqa: S608
    _expect("rows after the replace", rows, [(1, "new 1", 10), (2, "new 2", 20)])
    return "2 rows with a new column"


def _read_versions(path: Path) -> str:
    schema = PROBE_SCHEMAS[0]
    findings = read_findings(path)
    with _connect(findings) as conn:
        versions = get_lake_catalog(LakeSettings()).table_versions(conn, schema, TABLE, 10)
        last = iceberg._last_snapshot(conn, _ref(schema, TABLE))  # noqa: SLF001
    _expect("versions", len(versions), 2)
    _expect("first version", versions[0].snapshot_id, last)
    if versions[0].snapshot_time <= versions[1].snapshot_time:
        msg = "the versions are not newest first"
        raise ProbeError(msg)
    return "2 versions, the newest first"


def _load_with_dlt(path: Path, rows: int) -> None:
    """Load ``rows`` rows with an incremental ``id``, from an empty working folder."""
    apply(read_findings(path), "writer")
    target = lake_dlt.dlt_destination(get_lake_catalog(LakeSettings()))
    data = [{"id": number, "name": f"row {number}"} for number in range(1, rows + 1)]
    resource = dlt.resource(data, name=DLT_TABLE, write_disposition="append")
    resource.apply_hints(incremental=dlt.sources.incremental("id"))
    with tempfile.TemporaryDirectory() as folder:
        pipeline = dlt.pipeline(
            pipeline_name=DLT_PIPELINE,
            pipelines_dir=folder,
            destination=target.destination,
            dataset_name=PROBE_SCHEMAS[0],
        )
        # dlt takes None for table_format, but annotates the parameter without it.
        pipeline.run(resource, table_format=target.table_format)  # ty: ignore[invalid-argument-type]


def _dlt_ids(path: Path) -> list[int]:
    with _connect(read_findings(path)) as conn:
        query = f"SELECT id FROM {_ref(PROBE_SCHEMAS[0], DLT_TABLE)} ORDER BY id"  # noqa: S608
        return [number for (number,) in conn.execute(query).fetchall()]


def _first_load(path: Path) -> str:
    # The table and the state of an earlier run would hold back every row.
    with _connect(read_findings(path)) as conn:
        get_lake_catalog(LakeSettings()).drop_dlt_tables(conn, PROBE_SCHEMAS[0], [DLT_TABLE], DLT_PIPELINE)
    _load_with_dlt(path, 3)
    _expect("ids after the first load", _dlt_ids(path), [1, 2, 3])
    return "3 rows"


def _resumed_load(path: Path) -> str:
    _load_with_dlt(path, 4)
    _expect("ids after the second load", _dlt_ids(path), [1, 2, 3, 4])
    return "4 rows after a load from an empty folder, so dlt read its state from the lake"


def _reader_reads(path: Path) -> str:
    with _connect(read_findings(path)) as conn:
        written = {_ref(*table): _count(conn, _ref(*table)) for table in _probe_tables(conn)}
    if not written:
        msg = "the writer sees no probe table"
        raise ProbeError(msg)
    with _connect(read_findings(path), "reader") as conn:
        read = {ref: _count(conn, ref) for ref in written}
    _expect("rows that the reader counts", read, written)
    return ", ".join(f"{ref}: {rows}" for ref, rows in read.items())


def _reader_insert(path: Path) -> str:
    ref = _ref(PROBE_SCHEMAS[0], TABLE)
    apply(read_findings(path), "writer")
    catalog = reader_with_writer_key()
    url = iceberg.IcebergSettings().catalog_url
    with catalog.connect() as conn:
        # The login and the read work, so a refusal of the INSERT is about the write.
        _count(conn, ref)
        insert = f"INSERT INTO {ref} SELECT * FROM {ref} LIMIT 1"  # noqa: S608
        return reader_write_catalog(lambda: _writer_count(path, ref), lambda: conn.execute(insert), url)


def _reader_put(path: Path) -> Noted | str:
    if os.environ["LAKEHOUSE_SPIKE_TARGET"] == "local":
        return Noted("not-applicable", "the local store has one key for every account")
    probe_table = (PROBE_SCHEMAS[0], TABLE)
    # Where the data is: a refusal elsewhere in the bucket says nothing about the tables.
    key = f"{_without_scheme(_locations(path, [probe_table])[probe_table])}/{WRITE_CHECK}"
    ca_cert_file = iceberg.IcebergSettings().ca_cert_file
    apply(read_findings(path), "reader")
    reader = iceberg.warehouse_filesystem(IcebergS3Settings(), ca_cert_file)

    def put() -> None:
        with reader.open_output_stream(key) as stream:
            stream.write(b"x")

    def remove() -> None:
        apply(read_findings(path), "writer")
        iceberg.warehouse_filesystem(IcebergS3Settings(), ca_cert_file).delete_file(key)

    refusal = reader_write_bucket(put, remove)
    return f"PutObject below the location of {TABLE}, {key}: {refusal}"


def tables_part(recorder: Recorder, path: Path) -> None:
    """Write, read and reset tables with DuckDB and dlt, and try to write with the reader."""
    listed: dict[str, list[str]] = {}
    before = 0

    def files(directories: Sequence[str]) -> int:
        apply(read_findings(path), "writer")
        filesystem = iceberg.warehouse_filesystem(IcebergS3Settings(), iceberg.IcebergSettings().ca_cert_file)
        return count_files(filesystem, directories)

    def reset() -> str:
        nonlocal before
        findings = read_findings(path)
        with _connect(findings) as conn:
            tables = _probe_tables(conn)
            # Without both tables of DuckDB, the reset would prove less than it says.
            if missing := [f"{schema}.{TABLE}" for schema in PROBE_SCHEMAS if (schema, TABLE) not in tables]:
                msg = f"the listing before the reset lacks {', '.join(missing)}"
                raise ProbeError(msg)
            locations = _locations(path, tables)
        base = _without_scheme(S3StorageBackend(IcebergS3Settings()).get_base_path())
        dlt_table = (PROBE_SCHEMAS[0], DLT_TABLE)
        listed["dlt"] = [f"{base}/{PROBE_SCHEMAS[0]}"]
        listed["duckdb"] = [f"{base}/{findings.technical_schema}"]
        for table, location in locations.items():
            listed["dlt" if table == dlt_table else "duckdb"].append(_without_scheme(location))
        before = files([_without_scheme(locations[dlt_table])]) if dlt_table in locations else 0
        with _connect(findings) as conn:
            get_lake_catalog(LakeSettings()).drop_schemas(conn, PROBE_SCHEMAS)
        with _connect(findings) as conn:
            _expect("tables after the reset", _probe_tables(conn), [])
        return f"{len(locations)} tables gone"

    def reset_files() -> str:
        # A DuckDB table below the schema directory of dlt goes with that directory.
        kept = [directory for directory in listed["duckdb"] if not directory.startswith(f"{listed['dlt'][0]}/")]
        return judge_reset(before, files(listed["dlt"]), files(kept))

    steps = [
        Step("table-create", lambda: _create_tables(path), needs=["sign-in"]),
        Step("table-location", lambda: _find_location(path), needs=["table-create"]),
        Step("table-replace", lambda: _replace_table(path), needs=["table-create"]),
        Step("version-read", lambda: _read_versions(path), needs=["table-replace"]),
        Step("dlt-load", lambda: _first_load(path), needs=["table-location"]),
        Step("dlt-resume", lambda: _resumed_load(path), needs=["dlt-load"]),
        Step("reader-reads", lambda: _reader_reads(path), needs=["table-create"]),
        Step("reader-write-catalog", lambda: _reader_insert(path), needs=["reader-reads"]),
        Step("reader-write-bucket", lambda: _reader_put(path), needs=["reader-reads"]),
        Step("reset", reset, needs=["table-create"]),
        Step("reset-files", reset_files, needs=["reset", "dlt-load"]),
    ]
    recorder.run_all(steps)


# ---------------------------------------------------------------------------
# SQL endpoint
# ---------------------------------------------------------------------------


class _Answer(Protocol):
    content: bytes

    def raise_for_status(self) -> None:
        """Raise for a refused request."""


class _Http(Protocol):
    def post(self, url: str, **options: object) -> _Answer:
        """Send a statement."""

    def get(self, url: str, **options: object) -> _Answer:
        """Read the next page."""


class _SqlError(BaseModel):
    model_config = ConfigDict(extra="ignore")

    message: str = ""


class _Page(BaseModel):
    """One answer of the statement protocol."""

    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)

    next_uri: str | None = Field(default=None, alias="nextUri")
    data: list[list[object]] = []
    error: _SqlError | None = None


def _origin(url: SplitResult) -> tuple[str, str | None, int | None]:
    return url.scheme, url.hostname, url.port or {"https": 443, "http": 80}.get(url.scheme)


def sql_rows(session: _Http, url: str, statement: str, auth: tuple[str, str]) -> list[list[object]]:
    """Run ``statement`` on the SQL endpoint and return its rows.

    Args:
        session: Sends the requests.
        url: Address of the endpoint. The password goes only to this scheme, host and port.
        statement: The query.
        auth: Client ID and secret for Basic authentication.

    Raises:
        ProbeError: If the endpoint reports an error, points to another host or takes too long.
        requests.HTTPError: If it refuses a request.
    """
    options = {"auth": auth, "timeout": REQUEST_SECONDS, "allow_redirects": False}
    response = session.post(f"{url.rstrip('/')}/v1/statement", data=statement.encode(), **options)
    deadline = time.monotonic() + SQL_SECONDS
    rows: list[list[object]] = []
    while True:
        response.raise_for_status()
        page = _Page.model_validate_json(response.content)
        if page.error:
            msg = f"the SQL endpoint reports: {page.error.message}"
            raise ProbeError(msg)
        rows += page.data
        if page.next_uri is None:
            return rows
        if _origin(urlsplit(page.next_uri)) != _origin(urlsplit(url)):
            msg = "the SQL endpoint points to another host, which gets no password"
            raise ProbeError(msg)
        if time.monotonic() >= deadline:
            msg = f"the query is not done after {SQL_SECONDS} seconds"
            raise ProbeError(msg)
        response = session.get(page.next_uri, **options)


def _sql_endpoint(path: Path) -> Noted | str:
    if os.environ["LAKEHOUSE_SPIKE_TARGET"] == "local":
        return Noted("not-applicable", "the local setup has no SQL endpoint")
    url, sql_catalog = os.environ["LAKEHOUSE_SPIKE_SQL_URL"], os.environ["LAKEHOUSE_SPIKE_SQL_CATALOG"]
    if not url or not sql_catalog:
        msg = "LAKEHOUSE_SPIKE_SQL_URL and LAKEHOUSE_SPIKE_SQL_CATALOG are not set"
        raise ProbeError(msg)
    auth = (os.environ["LAKEHOUSE_SPIKE_READER_CLIENT_ID"], os.environ["LAKEHOUSE_SPIKE_READER_CLIENT_SECRET"])
    statement = f"SELECT count(*) FROM {sql_identifier(sql_catalog)}.{SQL_TABLE}"  # noqa: S608
    with requests.Session() as session:
        rows = sql_rows(session, url, statement, auth)
    with _connect(read_findings(path), "reader") as conn:
        count = _count(conn, f"{LAKE_ALIAS}.{SQL_TABLE}")
    _expect(f"rows of {SQL_TABLE}", rows, [[count]])
    if not count:
        msg = f"{SQL_TABLE} has no rows, so the two engines agree on nothing"
        raise ProbeError(msg)
    return f"{rows[0][0]} rows of {SQL_TABLE}, the same as DuckDB"


def sql_part(recorder: Recorder, path: Path) -> None:
    """Read a gold table through the SQL endpoint of the lakehouse."""
    recorder.run_all([Step("sql-endpoint", lambda: _sql_endpoint(path), needs=["sign-in"])])


PARTS = {"catalog": catalog_part, "tables": tables_part, "sql": sql_part}


def main(argv: list[str] | None = None) -> None:
    """Run one part and record its steps in ``$LH_RESULTS``. A step that fails does not stop the others."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=list(PARTS))
    args = parser.parse_args(argv)
    logging.basicConfig(format="%(message)s")
    logging.getLogger("lh_report").setLevel(logging.INFO)
    results = Path(os.environ["LH_RESULTS"])
    PARTS[args.part](Recorder(results / STEPS_FILE), results / FINDINGS_FILE)


if __name__ == "__main__":
    main()
