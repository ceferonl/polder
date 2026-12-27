# SPDX-License-Identifier: MPL-2.0
"""DuckDB and DuckLake on an S3 endpoint, for the proxy tests of the EU cloud spike (#619)."""

import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field

import duckdb
from cases import Reply, bucket_refusal
from proxy_cases import Work
from storage import env, s3_client
from storage_cases import duckdb_reply

ROWS = 1000
LAKE_INSERTS = 3


@dataclass(frozen=True)
class Credentials:
    """A key for S3. A temporary key has a session token. The times are in epoch seconds."""

    key_id: str
    secret: str = field(repr=False)
    session_token: str = field(repr=False, default="")
    issued: float = 0
    expires: float = 0


@dataclass(frozen=True)
class Target:
    """An S3 endpoint with a key for it: a proxy, or OVHcloud itself."""

    url: str
    credentials: Credentials


def spike_bucket() -> str:
    """Return the bucket behind the proxies.

    Raises:
        ValueError: The bucket is not one of this spike.
    """
    bucket = env("PROXY_BUCKET")
    if refusal := bucket_refusal(bucket):
        raise ValueError(refusal)
    return bucket


def direct_target() -> Target:
    """Return OVHcloud itself with the key of the proxy."""
    return Target(env("S3_ENDPOINT"), Credentials(env("PROXY_ACCESS_KEY_ID"), env("PROXY_SECRET_ACCESS_KEY")))


def objects_on_ovhcloud(prefix: str) -> set[str]:
    """Return the keys under a prefix, read without the proxy.

    Raises:
        ClientError: OVHcloud refuses the list.
    """
    pages = s3_client("PROXY", attempts=3).get_paginator("list_objects_v2")
    return {
        item["Key"]
        for page in pages.paginate(Bucket=spike_bucket(), Prefix=prefix)
        for item in page.get("Contents", [])
    }


def use_key(con: duckdb.DuckDBPyConnection, target: Target) -> None:
    """Give a connection the key of a target, in place of an earlier one."""
    scheme, host = target.url.split("://", 1)
    con.execute(
        "CREATE OR REPLACE SECRET spike (TYPE s3, KEY_ID ?, SECRET ?, SESSION_TOKEN ?, REGION ?, ENDPOINT ?, "
        "URL_STYLE 'path', USE_SSL ?)",
        [
            target.credentials.key_id,
            target.credentials.secret,
            target.credentials.session_token,
            env("S3_REGION"),
            host,
            scheme == "https",
        ],
    )


def connect(target: Target) -> duckdb.DuckDBPyConnection:
    """Return a DuckDB connection on a target that reads every file from S3 again."""
    con = duckdb.connect()
    con.execute("INSTALL httpfs")
    con.execute("LOAD httpfs")
    con.execute("SET enable_external_file_cache = false")
    use_key(con, target)
    return con


def write_parquet(con: duckdb.DuckDBPyConnection, key: str) -> None:
    """Write a synthetic Parquet file with COPY."""
    # The bucket passed bucket_refusal, and the key comes from this file.
    con.execute(f"COPY (SELECT range AS id FROM range({ROWS})) TO 's3://{spike_bucket()}/{key}' (FORMAT parquet)")  # noqa: S608


def read_parquet(con: duckdb.DuckDBPyConnection, key: str) -> None:
    """Read the file of ``write_parquet``.

    Raises:
        ValueError: The file has other rows.
    """
    url = f"s3://{spike_bucket()}/{key}"
    row = con.execute("SELECT count(*), sum(id) FROM read_parquet(?)", [url]).fetchone()
    if row != (ROWS, sum(range(ROWS))):
        msg = f"DuckDB leest {row} in plaats van {ROWS} rijen"
        raise ValueError(msg)


def roundtrip(target: Target, prefix: str) -> str:
    """Write a Parquet file with DuckDB, look for it on OVHcloud, and read it back."""
    key = f"{prefix}/roundtrip.parquet"
    with connect(target) as con:
        write_parquet(con, key)
        if objects_on_ovhcloud(f"{prefix}/") != {key}:
            msg = "het bestand staat niet op OVHcloud"
            raise ValueError(msg)
        read_parquet(con, key)
    return f"{ROWS} rijen geschreven met COPY en gelezen met read_parquet"


def lake_sum(con: duckdb.DuckDBPyConnection) -> int:
    """Return the sum of the synthetic table in DuckLake."""
    row = con.execute("SELECT sum(id) FROM lake.numbers").fetchone()
    return int(row[0]) if row else 0


def lake_cycle(target: Target, prefix: str) -> str:
    """Write, read, merge and clean up a DuckLake table, and count its files on OVHcloud.

    Raises:
        ValueError: The rows are not right, or the clean-up removes no file.
    """
    expected = sum(range(1, LAKE_INSERTS + 1))
    with tempfile.TemporaryDirectory() as directory, connect(target) as con:
        con.execute("INSTALL ducklake")
        con.execute("LOAD ducklake")
        # Without this limit the catalog itself holds small inserts, and S3 gets no file.
        con.execute(
            f"ATTACH 'ducklake:{directory}/catalog.ducklake' AS lake "
            f"(DATA_PATH 's3://{spike_bucket()}/{prefix}/', DATA_INLINING_ROW_LIMIT 0)"
        )
        con.execute("CREATE TABLE lake.numbers (id BIGINT)")
        for number in range(1, LAKE_INSERTS + 1):
            con.execute("INSERT INTO lake.numbers VALUES (?)", [number])
        first = lake_sum(con)
        con.execute("CALL ducklake_merge_adjacent_files('lake')")
        con.execute("CALL ducklake_expire_snapshots('lake', older_than => now())")
        before = len(objects_on_ovhcloud(f"{prefix}/"))
        con.execute("CALL ducklake_cleanup_old_files('lake', cleanup_all => true)")
        after = len(objects_on_ovhcloud(f"{prefix}/"))
        last = lake_sum(con)
    found = (
        f"som {first} en na het opruimen {last}, verwacht {expected}; bestanden op OVHcloud van {before} naar {after}"
    )
    if (first, last) != (expected, expected) or not 0 < after < before:
        raise ValueError(found)
    return found


def attempt(work: Callable[[Target, str], str], target: Target, prefix: str) -> Work:
    """Do work in DuckDB and return its text or its error."""
    try:
        return Work(work(target, prefix), None)
    except (duckdb.Error, ValueError) as err:
        return Work("", f"{type(err).__name__}: {err}")


def read_reply(con: duckdb.DuckDBPyConnection, key: str) -> Reply:
    """Read a Parquet file with DuckDB and return the answer of S3."""
    try:
        read_parquet(con, key)
    except duckdb.Error as err:
        return duckdb_reply(str(err))
    return Reply(200, None)
