# SPDX-License-Identifier: MPL-2.0
"""Follow-up tests of Versity, the proxy that passed the knockout (#619).

Usage: ``python followup.py <step>``, with step ``lakekeeper``, ``long-run``, ``throughput``, ``outage-proxy``,
``outage-iam`` or ``rotation``, and the two waits of the rotation, ``key-ready`` and ``old-refused``.
Step ``lakekeeper-log`` follows ``lakekeeper``, and reads the output of ``docker compose logs`` for Versity from stdin.

Steps ``outage-*`` and ``rotation`` repeat requests while the recipe stops, starts or changes a service. The two sides
talk through empty files in ``MARKS_DIR``: the time of a file is the moment of its step, and ``stop`` ends the requests.

Each test prints one ``RESULT`` line, and saves its measurements without keys in ``DATA_DIR``.
Exit 1 means that a test ended without a conclusion, because of our own setup or an unexpected answer.
"""

import functools
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, is_dataclass, replace
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

import boto3
import duckdb
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from cases import Reply, Result, is_refusal, result_line
from followup_cases import (
    ACTIONS,
    CACHE_MARGIN_SECONDS,
    CACHE_SECONDS,
    FORBIDDEN,
    MIN_WRITES,
    NEW_WRITE,
    READ_AGAIN,
    ROUNDS,
    ROUTES,
    Action,
    LongCopy,
    MemorySample,
    Outside,
    Route,
    Sample,
    SmallWrite,
    Transfer,
    Vended,
    judge_lakekeeper,
    judge_long_copy,
    judge_long_writes,
    judge_memory,
    judge_outage,
    judge_rotation,
    judge_table_reads,
    judge_throughput,
    mebibytes,
    rate,
)
from proxy import (
    DATA_DIR,
    IAM_REGION,
    IAM_URL,
    STATE_DIR,
    hidden,
    new_key,
    new_run,
    probe,
    proxy_client,
    remember,
    say,
    short,
    wait_until_ready,
    write_private,
)
from proxy_cases import CANDIDATES, KEY_SECONDS, OBJECT_ACTIONS, role_arn, unsure
from proxy_engines import Credentials, Target, connect, direct_target, spike_bucket, use_key
from storage import ask, env, put_text, read_object, s3_client
from storage_cases import STABLE_POLLS, Verdict, answer, duckdb_reply, is_success

if TYPE_CHECKING:
    from botocore.client import BaseClient

VERSITY = CANDIDATES["versity"]
MARKS_DIR = DATA_DIR / "marks"
MEMORY_LOG = DATA_DIR / "versity-memory.log"
SERVICES = ("versity", "versity-iam")
# The prefix of the Iceberg table, for the step that reads the log.
TABLE_FILE = STATE_DIR / "versity-lakekeeper-table"

# Eight columns of eight random bytes give a file of about 1 GB that no encoding makes smaller.
LARGE_COLUMNS = 8
LARGE_ROWS = 16_000_000
LARGE_FILE = Path("/tmp/large.parquet")  # noqa: S108 - inside the container of the runner

# The longest term of a role in Versity without other settings, so that no key ends during a test about something else.
LONG_KEY_SECONDS = 3600
COPY_LEAD_SECONDS = 30
WRITES_SECONDS = 1200
WRITE_INTERVAL_SECONDS = 30
RENEW_SECONDS = 600

OUTAGE_INTERVAL_SECONDS = 0.2
ROTATION_INTERVAL_SECONDS = 0.5
WATCH_LIMIT_SECONDS = 2700
KEY_LIMIT_SECONDS = 600
KEY_POLL_SECONDS = 5

# These details hold several measurements, so they are longer than those of the knockout.
DETAIL_LENGTH = 1500

LAKEKEEPER_URL = "http://lakekeeper:8181"
LAKEKEEPER_PROJECT = "00000000-0000-0000-0000-000000000000"
LAKEKEEPER_USER = "lakekeeper"
WAREHOUSE_PREFIX = "bronze/iceberg"
ICEBERG_ROWS = 3

type Json = dict[str, object]

LakekeeperAnswer = TypedDict(
    "LakekeeperAnswer",
    {
        "bootstrapped": bool,
        "defaults": dict[str, str],
        "overrides": dict[str, str],
        "config": dict[str, str],
        "metadata-location": str,
    },
    total=False,
)


# ─── Output ──────────────────────────────────────────────────────────────────


def emit(case: str, verdict: Verdict) -> bool:
    """Write the RESULT line of one test, and return whether it has a conclusion."""
    # The redaction comes before the cut, so that no half of a key stays behind.
    detail = " ".join(hidden(verdict.detail).split())[:DETAIL_LENGTH]
    say(result_line(Result("proxy", VERSITY.name, case, verdict.outcome, detail)))
    return verdict.decided


def plain(value: object) -> object:
    """Return a dataclass or a set as a value that JSON knows.

    Raises:
        TypeError: The value is something else.
    """
    if isinstance(value, frozenset):
        return sorted(value)
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    msg = f"geen waarde voor JSON: {type(value).__name__}"
    raise TypeError(msg)


def save(name: str, measurements: object) -> None:
    """Save the measurements of a test, which hold times and answers only."""
    text = json.dumps(measurements, ensure_ascii=False, indent=1, default=plain)
    (DATA_DIR / f"versity-{name}.json").write_text(text + "\n")


def long_key(layer: str = "bronze") -> Credentials:
    """Return a temporary key with the longest term."""
    return new_key(VERSITY, layer, LONG_KEY_SECONDS)


# ─── The large file ──────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LargeFile:
    """The synthetic Parquet file on the disk of the runner. ``checksum`` is the result of ``read_large``."""

    size: int
    checksum: tuple[int, ...]


def read_large(con: duckdb.DuckDBPyConnection, url: str) -> tuple[int, ...]:
    """Read every value of the large file, and return the number of rows and a checksum per column."""
    sums = ", ".join(f"bit_xor(c{number})" for number in range(LARGE_COLUMNS))
    row = con.execute(f"SELECT count(*), {sums} FROM read_parquet(?)", [url]).fetchone()  # noqa: S608 - fixed names
    return tuple(row or ())


def write_large(con: duckdb.DuckDBPyConnection, url: str) -> None:
    """Write the large file to another place with COPY."""
    # Both paths come from this file.
    con.execute(f"COPY (FROM read_parquet('{LARGE_FILE}')) TO '{url}' (FORMAT parquet, COMPRESSION uncompressed)")


def make_large_file() -> LargeFile:
    """Make the synthetic file of about 1 GB."""
    columns = ", ".join(f"hash(range * {LARGE_COLUMNS} + {number}) AS c{number}" for number in range(LARGE_COLUMNS))
    with duckdb.connect() as con:
        con.execute(
            f"COPY (SELECT {columns} FROM range({LARGE_ROWS})) TO '{LARGE_FILE}' "  # noqa: S608 - constants only
            "(FORMAT parquet, COMPRESSION uncompressed)"
        )
        return LargeFile(LARGE_FILE.stat().st_size, read_large(con, str(LARGE_FILE)))


def url_of(key: str) -> str:
    """Return the address of a key in the bucket of the spike."""
    return f"s3://{spike_bucket()}/{key}"


def uploads_of(client: "BaseClient", key: str) -> tuple[Reply, list[str]]:
    """Return the answer of OVHcloud, and the IDs of the unfinished uploads of exactly this key."""
    reply, response = ask(lambda: client.list_multipart_uploads(Bucket=spike_bucket(), Prefix=key))
    return reply, [found["UploadId"] for found in response.get("Uploads", []) if found["Key"] == key]


def abort_uploads(client: "BaseClient", key: str) -> list[Reply]:
    """Abort the unfinished uploads of one key, and return the answers of OVHcloud."""
    listed, uploads = uploads_of(client, key)
    return [
        listed,
        *(
            ask(functools.partial(client.abort_multipart_upload, Bucket=spike_bucket(), Key=key, UploadId=upload))[0]
            for upload in uploads
        ),
    ]


def remove(keys: list[str]) -> None:
    """Remove large files and their unfinished uploads on OVHcloud itself, because they cost the most of this spike.

    A refusal gives a line and no error, so that the measurements before it stay.
    """
    client = s3_client("PROXY", attempts=3)
    for key in keys:
        deleted, _ = ask(functools.partial(client.delete_object, Bucket=spike_bucket(), Key=key))
        for reply in (deleted, *abort_uploads(client, key)):
            if not is_success(reply):
                say(f"{key} is niet opgeruimd: {answer(reply)}")


# ─── Throughput ──────────────────────────────────────────────────────────────


def transfer(route: Route, action: Action, key: str, file: LargeFile) -> Transfer:
    """Read or write the large file over one route, in a new connection with a new key.

    Args:
        route: Through the proxy, or straight to OVHcloud.
        action: ``schrijven`` writes ``key``, and ``lezen`` reads it.
        key: The key on OVHcloud.
        file: The file on disk, for the check of what was read.
    """
    target = direct_target() if route == "direct" else Target(VERSITY.s3_url, long_key())
    error = None
    with connect(target) as con:
        started = time.time()
        try:
            if action == "schrijven":
                write_large(con, url_of(key))
            elif read_large(con, url_of(key)) != file.checksum:
                error = "de gelezen waarden kloppen niet"
        except duckdb.Error as err:
            error = short(str(err))
        ended = time.time()
    return Transfer(route, action, started, ended, error)


def size_error(done: Transfer, key: str, file: LargeFile) -> Transfer:
    """Return a write with an error when the file on OVHcloud differs more than one percent in size."""
    if done.error is not None:
        return done
    size = s3_client("PROXY", attempts=3).head_object(Bucket=spike_bucket(), Key=key)["ContentLength"]
    if abs(size - file.size) > file.size / 100:
        return replace(done, error=f"het geschreven bestand is {size} bytes in plaats van {file.size}")
    return done


def local_speeds(file: LargeFile) -> dict[Action, float]:
    """Return the speed in MB/s of the same work on the disk of the runner."""
    copy = LARGE_FILE.with_name("copy.parquet")
    works = {"schrijven": lambda con: write_large(con, str(copy)), "lezen": lambda con: read_large(con, str(copy))}
    speeds = {}
    with duckdb.connect() as con:
        for action in ACTIONS:
            started = time.time()
            works[action](con)
            speeds[action] = rate(Transfer("direct", action, started, time.time()), file.size)
    copy.unlink()
    return speeds


def read_memory(text: str) -> list[MemorySample]:
    """Parse the lines of the recipe: the time, the service, and the used memory from ``docker stats``."""
    samples = []
    for line in text.splitlines():
        at, service, used = line.split(" ", 2)
        samples.append(MemorySample(float(at), service, mebibytes(used)))
    return samples


def measure_transfers(file: LargeFile) -> list[Transfer]:
    """Read and write the same file three times per route, and swap the first route every round."""
    run = f"bronze/{new_run('throughput')}"
    source = f"{run}/source.parquet"
    keys = [source]
    transfers: list[Transfer] = []
    try:
        with connect(direct_target()) as con:
            write_large(con, url_of(source))
        for number in range(ROUNDS):
            order = ROUTES if number % 2 == 0 else ROUTES[::-1]
            for route in order:
                key = f"{run}/{route}-{number}.parquet"
                keys.append(key)
                transfers.append(size_error(transfer(route, "schrijven", key, file), key, file))
            transfers.extend(transfer(route, "lezen", source, file) for route in order)
    finally:
        remove(keys)
    return transfers


def memory_samples() -> list[MemorySample]:
    """Return the memory that the recipe measured. The last line can still be half written, so it does not count."""
    return read_memory(MEMORY_LOG.read_text().rpartition("\n")[0]) if MEMORY_LOG.exists() else []


def throughput() -> bool:
    """Measure the speed of both routes, and the memory of Versity in that time."""
    file = make_large_file()
    local = local_speeds(file)
    transfers = measure_transfers(file)
    save("throughput", {"size": file.size, "local": local, "transfers": transfers})
    judged = emit("throughput", judge_throughput(transfers, file.size, local))
    return finish("geheugen", lambda: judge_memory(memory_samples(), transfers, SERVICES), memory_samples) and judged


# ─── A key that ends during the work ─────────────────────────────────────────


def left_behind(key: str) -> tuple[int | None, bool | None]:
    """Return the number of unfinished uploads of a key and whether it is an object. None means that OVHcloud does not tell."""
    client = s3_client("PROXY", attempts=3)
    listed, uploads = uploads_of(client, key)
    head, _ = ask(lambda: client.head_object(Bucket=spike_bucket(), Key=key))
    visible = is_success(head) if is_success(head) or head.status == HTTPStatus.NOT_FOUND else None
    return len(uploads) if is_success(listed) else None, visible


def sleep_until(moment: float) -> None:
    """Wait until a time in epoch seconds."""
    time.sleep(max(0.0, moment - time.time()))


@dataclass(frozen=True)
class CopyRun:
    """One COPY of the large file: its times, the start of its last request, and the error text of DuckDB or None."""

    started: float
    ended: float
    last_request: float | None
    error: str | None


def logged_copy(con: duckdb.DuckDBPyConnection, key: str) -> CopyRun:
    """Write the large file, and read from the log of DuckDB when its last request started.

    The end of the COPY does not tell that, because S3 can need long to put the parts of a large file together.
    """
    con.execute("CALL enable_logging('HTTP')")
    error = None
    started = time.time()
    try:
        write_large(con, url_of(key))
    except duckdb.Error as err:
        error = str(err)
    ended = time.time()
    row = con.execute("SELECT max(epoch(request.start_time)) FROM duckdb_logs_parsed('HTTP')").fetchone()
    return CopyRun(started, ended, row[0] if row else None, error)


def long_copy(file: LargeFile, pilot: CopyRun) -> LongCopy:
    """Start one COPY shortly before its key ends, so that the key ends between its first and its last request.

    Args:
        file: The file on disk.
        pilot: The same COPY with a key that does not end.
    """
    needs = (pilot.last_request or pilot.ended) - pilot.started
    lead = min(COPY_LEAD_SECONDS, needs / 2)
    key = f"bronze/{new_run('long-copy')}/copy.parquet"
    credentials = new_key(VERSITY, "bronze", KEY_SECONDS)
    complete = False
    try:
        with connect(Target(VERSITY.s3_url, credentials)) as con:
            sleep_until(credentials.expires - lead - 1)
            before = probe(VERSITY, credentials)
            sleep_until(credentials.expires - lead)
            run = logged_copy(con, key)
        if run.error is None:
            with connect(direct_target()) as con:
                complete = read_large(con, url_of(key)) == file.checksum
        sleep_until(credentials.expires + 1)
        after = probe(VERSITY, credentials)
        uploads, visible = left_behind(key)
    finally:
        remove([key])
    return LongCopy(
        pilot_seconds=pilot.ended - pilot.started,
        expires=credentials.expires,
        started=run.started,
        ended=run.ended,
        last_request=run.last_request,
        before=before,
        after=after,
        error=None if run.error is None else duckdb_reply(run.error),
        error_text=short(run.error or ""),
        complete=complete,
        uploads=uploads,
        visible=visible,
    )


def small_write(con: duckdb.DuckDBPyConnection, key: str) -> SmallWrite:
    """Write a few rows with DuckDB and return the answer of S3."""
    at = time.time()
    try:
        # The bucket passed bucket_refusal, and the key comes from this file.
        con.execute(f"COPY (SELECT range AS id FROM range({ICEBERG_ROWS})) TO '{url_of(key)}' (FORMAT parquet)")  # noqa: S608
    except duckdb.Error as err:
        return SmallWrite(at, duckdb_reply(str(err)))
    return SmallWrite(at, Reply(200, None))


def small_writes() -> tuple[list[SmallWrite], list[SmallWrite], float]:
    """Write in two connections for ``WRITES_SECONDS``: one keeps its key, and one gets a new secret in time.

    Returns:
        The writes of both connections, and the end of their first key.
    """
    run = f"bronze/{new_run('long-writes')}"
    first = new_key(VERSITY, "bronze", KEY_SECONDS)
    begin = time.time()
    renewals = 0
    kept, renewed = [], []
    with connect(Target(VERSITY.s3_url, first)) as old, connect(Target(VERSITY.s3_url, first)) as new:
        for number in range(WRITES_SECONDS // WRITE_INTERVAL_SECONDS + 1):
            sleep_until(begin + number * WRITE_INTERVAL_SECONDS)
            if number * WRITE_INTERVAL_SECONDS >= (renewals + 1) * RENEW_SECONDS:
                renewals += 1
                use_key(new, Target(VERSITY.s3_url, new_key(VERSITY, "bronze", KEY_SECONDS)))
            kept.append(small_write(old, f"{run}/kept-{number}.parquet"))
            renewed.append(small_write(new, f"{run}/renewed-{number}.parquet"))
    return kept, renewed, first.expires


def long_run() -> bool:
    """Do one long COPY and a series of small writes past the end of their keys, at the same time."""
    file = make_large_file()
    pilot_key = f"bronze/{new_run('long-pilot')}.parquet"
    try:
        with connect(Target(VERSITY.s3_url, long_key())) as con:
            pilot = logged_copy(con, pilot_key)
    finally:
        remove([pilot_key])
    if pilot.error is not None:
        reason = f"dezelfde COPY mislukt ook met een verse sleutel: {short(pilot.error)}"
        copied = [emit(case, unsure(reason)) for case in ("long-run-copy", "long-run-writes")]
        return all(copied)
    with ThreadPoolExecutor(max_workers=2) as pool:
        copying = pool.submit(long_copy, file, pilot)
        writing = pool.submit(small_writes)
    # Each half prints its own result, also when the other one broke off.
    return all(
        [
            finish("long-run-copy", lambda: judge_long_copy(copying.result()), copying.result),
            finish("long-run-writes", lambda: judge_long_writes(*writing.result()), writing.result),
        ]
    )


def finish(case: str, judge: Callable[[], Verdict], measured: Callable[[], object]) -> bool:
    """Judge, save and print one half of a step, also when it broke off."""
    try:
        save(case, measured())
        verdict = judge()
    except Exception as err:  # noqa: BLE001 - one broken half must not hide the other one
        verdict = unsure(f"onverwachte fout: {type(err).__name__}: {err}")
    return emit(case, verdict)


# ─── Requests during a change of the services ────────────────────────────────


def read_marks() -> dict[str, float]:
    """Return the time of each step of the recipe."""
    return {path.name: path.stat().st_mtime for path in MARKS_DIR.iterdir()}


def watch(probes: Mapping[str, Callable[[], Reply]], interval: float) -> list[Sample]:
    """Repeat every probe until the recipe writes the mark ``stop``, and write ``ready`` after ``MIN_WRITES`` rounds.

    Every probe has its own thread, so that a slow answer to one does not delay another.
    """
    halt = threading.Event()
    deadline = time.time() + WATCH_LIMIT_SECONDS
    ready = threading.Barrier(len(probes), action=(MARKS_DIR / "ready").touch)

    def repeat(name: str, call: Callable[[], Reply]) -> list[Sample]:
        samples: list[Sample] = []
        try:
            while not (halt.is_set() or (MARKS_DIR / "stop").exists() or time.time() > deadline):
                started = time.time()
                reply = call()
                samples.append(Sample(name, started, time.time(), reply))
                if len(samples) == MIN_WRITES:
                    ready.wait()
                time.sleep(interval)
        finally:
            halt.set()
            ready.abort()
        return samples

    with ThreadPoolExecutor(max_workers=len(probes)) as pool:
        futures = [pool.submit(repeat, name, call) for name, call in probes.items()]
    return [sample for future in futures for sample in future.result()]


def writer(client: "BaseClient", prefix: str) -> Callable[[], Reply]:
    """Return a probe that writes a new key every time, so that no earlier decision fits."""
    return lambda: ask(lambda: put_text(client, spike_bucket(), f"{prefix}/{new_run('write')}.txt"))[0]


def mark_streak(call: Callable[[], Reply], *, after: str, mark: str) -> Callable[[], Reply]:
    """Return a probe that writes a mark after ``MIN_WRITES`` good answers in a row since another mark."""
    streak = 0

    def probe_and_count() -> Reply:
        nonlocal streak
        counts = (MARKS_DIR / after).exists()
        reply = call()
        streak = streak + 1 if counts and is_success(reply) else 0
        if streak == MIN_WRITES and not (MARKS_DIR / mark).exists():
            (MARKS_DIR / mark).touch()
        return reply

    return probe_and_count


def outage(case: str) -> bool:
    """Read, write and try silver with one key while the recipe stops and starts a service."""
    bucket, run = spike_bucket(), new_run("outage")
    direct = s3_client("PROXY")
    objects = {layer: f"{layer}/{run}/read.txt" for layer in ("bronze", "silver")}
    for key in objects.values():
        put_text(direct, bucket, key)
    credentials = long_key()
    clients = {name: proxy_client(VERSITY, credentials) for name in (READ_AGAIN, NEW_WRITE, FORBIDDEN)}
    bypass_client = proxy_client(replace(VERSITY, s3_url=env("S3_ENDPOINT")), credentials)
    bypass, _ = ask(lambda: read_object(bypass_client, bucket, objects["bronze"]))
    samples = watch(
        {
            READ_AGAIN: lambda: ask(lambda: read_object(clients[READ_AGAIN], bucket, objects["bronze"]))[0],
            NEW_WRITE: writer(clients[NEW_WRITE], f"bronze/{run}"),
            FORBIDDEN: lambda: ask(lambda: read_object(clients[FORBIDDEN], bucket, objects["silver"]))[0],
        },
        OUTAGE_INTERVAL_SECONDS,
    )
    marks = read_marks()
    save(case, {"marks": marks, "bypass": bypass, "samples": samples})
    return emit(case, judge_outage(samples, marks, bypass=bypass, cached=case == "outage-iam"))


def rotation() -> bool:
    """Write through the proxy while the recipe gives it the key of the next generation and removes the old one."""
    client = proxy_client(VERSITY, long_key())
    write = mark_streak(writer(client, f"bronze/{new_run('rotation')}"), after="swap-after", mark="proxy-good")
    samples = watch({"write": write}, ROTATION_INTERVAL_SECONDS)
    marks = read_marks()
    save("rotation", {"marks": marks, "samples": samples})
    return emit("rotation", judge_rotation(samples, marks))


def wait_for_key(mark: str, wanted: Callable[[Reply], bool]) -> bool:
    """Write straight to OVHcloud with the key of the environment until the answer is as wanted, and write the mark."""
    write = writer(s3_client("PROXY"), f"bronze/{new_run('key')}")
    started = time.time()
    streak, reply = 0, Reply(0, None)
    while time.time() - started < KEY_LIMIT_SECONDS or streak:
        reply = write()
        streak = streak + 1 if wanted(reply) else 0
        if streak == STABLE_POLLS:
            (MARKS_DIR / mark).touch()
            say(f"{mark} na {time.time() - started:.0f} s: {answer(reply)}")
            return True
        time.sleep(KEY_POLL_SECONDS)
    say(f"{mark} niet binnen {KEY_LIMIT_SECONDS} s, laatste antwoord: {answer(reply)}")
    return False


# ─── Lakekeeper ──────────────────────────────────────────────────────────────


def iam_client() -> "BaseClient":
    """Return a client of the IAM service of Versity with the root account."""
    return boto3.client(
        "iam",
        endpoint_url=IAM_URL,
        region_name=IAM_REGION,
        aws_access_key_id=env("VERSITY_ROOT_ACCESS_KEY_ID"),
        aws_secret_access_key=env("VERSITY_ROOT_SECRET_ACCESS_KEY"),
    )


def set_role_policy(policy: Json) -> None:
    """Replace the rights of the role that Lakekeeper assumes."""
    iam_client().put_role_policy(RoleName=LAKEKEEPER_USER, PolicyName="warehouse", PolicyDocument=json.dumps(policy))


def setup_lakekeeper_user() -> Credentials:
    """Make a user of Versity for Lakekeeper with a new access key, and the role that it assumes for a table."""
    iam = iam_client()
    name = LAKEKEEPER_USER
    if name in {user["UserName"] for user in iam.list_users()["Users"]}:
        for old in iam.list_access_keys(UserName=name)["AccessKeyMetadata"]:
            iam.delete_access_key(UserName=name, AccessKeyId=old["AccessKeyId"])
        user = iam.get_user(UserName=name)["User"]["Arn"]
    else:
        user = iam.create_user(UserName=name)["User"]["Arn"]
    trust = json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [{"Effect": "Allow", "Principal": {"AWS": user}, "Action": "sts:AssumeRole"}],
        }
    )
    if name in {role["RoleName"] for role in iam.list_roles()["Roles"]}:
        iam.update_assume_role_policy(RoleName=name, PolicyDocument=trust)
    else:
        iam.create_role(RoleName=name, AssumeRolePolicyDocument=trust)
    policy = warehouse_policy(spike_bucket())
    iam.put_user_policy(UserName=name, PolicyName="warehouse", PolicyDocument=json.dumps(policy))
    set_role_policy(policy)
    key = iam.create_access_key(UserName=name)["AccessKey"]
    remember(key["AccessKeyId"], key["SecretAccessKey"])
    return Credentials(key["AccessKeyId"], key["SecretAccessKey"])


def warehouse_policy(bucket: str) -> Json:
    """Return the rights of Lakekeeper and of its role: everything in the prefix of the warehouse."""
    arn = f"arn:aws:s3:::{bucket}"
    return {
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": list(OBJECT_ACTIONS), "Resource": f"{arn}/{WAREHOUSE_PREFIX}/*"},
            {"Effect": "Allow", "Action": "s3:GetBucketLocation", "Resource": arn},
            {
                "Effect": "Allow",
                "Action": "s3:ListBucket",
                "Resource": arn,
                "Condition": {"StringLike": {"s3:prefix": f"{WAREHOUSE_PREFIX}/*"}},
            },
        ],
    }


def wide_policy(bucket: str) -> Json:
    """Return rights on the whole bucket, for the part that measures the session policy of Lakekeeper alone."""
    arn = f"arn:aws:s3:::{bucket}"
    actions = [*OBJECT_ACTIONS, "s3:ListBucket", "s3:GetBucketLocation"]
    return {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": actions, "Resource": [arn, f"{arn}/*"]}],
    }


def assumed_key(user: Credentials) -> Credentials:
    """Call ``AssumeRole`` with boto3 as Lakekeeper does, but without a session policy.

    Raises:
        BotoCoreError: There is no answer.
        ClientError: The STS refuses.
    """
    sts = boto3.client(
        "sts",
        endpoint_url=VERSITY.sts_url,
        region_name=IAM_REGION,
        aws_access_key_id=user.key_id,
        aws_secret_access_key=user.secret,
        config=Config(retries={"total_max_attempts": 1}),
    )
    found = sts.assume_role(RoleArn=role_arn(LAKEKEEPER_USER), RoleSessionName="control")["Credentials"]
    remember(found["AccessKeyId"], found["SecretAccessKey"], found["SessionToken"])
    return Credentials(found["AccessKeyId"], found["SecretAccessKey"], found["SessionToken"])


def assume_as_user(user: Credentials) -> str | None:
    """Write with a key of ``AssumeRole``, and return the error or None."""
    try:
        key = assumed_key(user)
    except (BotoCoreError, ClientError) as err:
        return str(err)
    client = proxy_client(VERSITY, key)
    reply, _ = ask(lambda: put_text(client, spike_bucket(), f"{WAREHOUSE_PREFIX}/{new_run('control')}.txt"))
    return None if is_success(reply) else f"schrijven met de sleutel van AssumeRole: {answer(reply)}"


def lakekeeper_call(method: str, path: str, body: Json | None = None) -> LakekeeperAnswer:
    """Call Lakekeeper and return its JSON answer.

    Raises:
        RuntimeError: Lakekeeper refuses the request.
    """
    request = urllib.request.Request(  # noqa: S310 - fixed http URL of the spike network
        f"{LAKEKEEPER_URL}{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Iceberg-Access-Delegation": "vended-credentials"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as err:
        msg = f"HTTP {err.code} {err.read().decode()}"
        raise RuntimeError(msg) from err


def create_warehouse(name: str, user: Credentials) -> None:
    """Make a warehouse on the proxy that gives temporary keys. Lakekeeper checks both endpoints first."""
    if not lakekeeper_call("GET", "/management/v1/info").get("bootstrapped"):
        lakekeeper_call("POST", "/management/v1/bootstrap", {"accept-terms-of-use": True})
    profile: Json = {
        "type": "s3",
        "bucket": spike_bucket(),
        "key-prefix": f"{WAREHOUSE_PREFIX}/{name}",
        "endpoint": VERSITY.s3_url,
        "sts-endpoint": VERSITY.sts_url,
        # The STS of Versity knows this region only, and the profile has no other setting for it.
        "region": IAM_REGION,
        "path-style-access": True,
        "flavor": "s3-compat",
        "sts-enabled": True,
        "sts-role-arn": role_arn(LAKEKEEPER_USER),
        # Without this switch a client could still work when no temporary key comes.
        "remote-signing-enabled": False,
    }
    credential = {
        "type": "s3",
        "credential-type": "access-key",
        "aws-access-key-id": user.key_id,
        "aws-secret-access-key": user.secret,
    }
    body: Json = {
        "warehouse-name": name,
        "project-id": LAKEKEEPER_PROJECT,
        "storage-profile": profile,
        "storage-credential": credential,
        "delete-profile": {"type": "hard"},
    }
    lakekeeper_call("POST", "/management/v1/warehouse", body)


def iceberg_cycle(name: str) -> None:
    """Make, fill and read an Iceberg table with DuckDB, which gets its key from Lakekeeper.

    Raises:
        ValueError: The rows are not right.
    """
    with duckdb.connect() as con:
        con.execute("INSTALL iceberg; LOAD iceberg; INSTALL httpfs; LOAD httpfs")
        con.execute(
            f"ATTACH '{name}' AS lake (TYPE iceberg, ENDPOINT '{LAKEKEEPER_URL}/catalog', "
            "AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'vended_credentials')"
        )
        con.execute("CREATE SCHEMA lake.spike")
        con.execute("CREATE TABLE lake.spike.numbers (id BIGINT)")
        con.execute(f"INSERT INTO lake.spike.numbers SELECT range FROM range({ICEBERG_ROWS})")  # noqa: S608
        row = con.execute("SELECT count(*), sum(id) FROM lake.spike.numbers").fetchone()
    if row != (ICEBERG_ROWS, sum(range(ICEBERG_ROWS))):
        msg = f"DuckDB leest {row} in plaats van {ICEBERG_ROWS} rijen"
        raise ValueError(msg)


def list_prefix(client: "BaseClient", prefix: str) -> Reply:
    """List a prefix and return the answer."""
    return ask(lambda: client.list_objects_v2(Bucket=spike_bucket(), Prefix=prefix))[0]


def try_outside(client: "BaseClient", warehouse: str, silver: str) -> Outside:
    """Try a write next to the table, a read of silver and a list of silver."""
    bucket = spike_bucket()
    return Outside(
        beside=ask(lambda: put_text(client, bucket, f"{warehouse}/{new_run('beside')}.txt"))[0],
        silver=ask(lambda: read_object(client, bucket, silver))[0],
        silver_list=list_prefix(client, "silver/"),
    )


def vended_key(name: str, user: Credentials) -> Vended:
    """Ask Lakekeeper for the key of the table, and try it inside and outside that table."""
    config = lakekeeper_call("GET", f"/catalog/v1/config?warehouse={name}")
    prefix = (config["defaults"] | config["overrides"])["prefix"]
    table = lakekeeper_call("GET", f"/catalog/v1/{prefix}/namespaces/spike/tables/numbers")
    given = table["config"]
    key = Credentials(given["s3.access-key-id"], given["s3.secret-access-key"], given.get("s3.session-token", ""))
    remember(key.key_id, key.secret, key.session_token)
    bucket = spike_bucket()
    metadata = table["metadata-location"].removeprefix(f"s3://{bucket}/")
    silver = f"silver/{new_run('vended')}.txt"
    put_text(s3_client("PROXY"), bucket, silver)
    client = proxy_client(VERSITY, key)
    warehouse = f"{WAREHOUSE_PREFIX}/{name}"
    # The metadata lies in <table>/metadata/, and the data in <table>/data/.
    location = metadata.rpartition("/metadata/")[0] + "/"
    write_private(TABLE_FILE, location)
    inside = ask(lambda: read_object(client, bucket, metadata))[0]
    inside_list = list_prefix(client, location)
    outside = try_outside(client, warehouse, silver)
    set_role_policy(wide_policy(bucket))
    try:
        time.sleep(CACHE_SECONDS + CACHE_MARGIN_SECONDS)
        wide_session = try_outside(client, warehouse, silver)
        wide_role = try_outside(proxy_client(VERSITY, assumed_key(user)), warehouse, silver)
    finally:
        set_role_policy(warehouse_policy(bucket))
    return Vended(
        temporary=bool(key.session_token) and key.key_id != user.key_id,
        inside=inside,
        inside_list=inside_list,
        outside=outside,
        wide_session=wide_session,
        wide_role=wide_role,
    )


def lakekeeper() -> bool:
    """Use an Iceberg table through the proxy with keys that Lakekeeper gets with ``AssumeRole``."""
    TABLE_FILE.unlink(missing_ok=True)
    user = setup_lakekeeper_user()
    control = assume_as_user(user)
    name = new_run("warehouse")
    errors: dict[str, str | None] = {}
    vended = None
    if control is None:
        steps = {
            "het warehouse van Lakekeeper": functools.partial(create_warehouse, name, user),
            "de Iceberg-tabel in DuckDB": functools.partial(iceberg_cycle, name),
        }
        for step, work in steps.items():
            try:
                work()
            except (RuntimeError, ValueError, duckdb.Error) as err:
                errors[step] = str(err)
                break
            errors[step] = None
        else:
            vended = vended_key(name, user)
    return emit("lakekeeper", judge_lakekeeper(control, errors, vended))


def lakekeeper_log() -> bool:
    """Look in the access log of Versity for the keys that DuckDB used on the Iceberg table."""
    # Read stdin in every case, because `docker compose logs` fails when nobody reads it.
    text = sys.stdin.read()
    if not TABLE_FILE.exists():
        return emit("lakekeeper-log", unsure("stap lakekeeper kwam niet tot een tabel"))
    return emit("lakekeeper-log", judge_table_reads(text, TABLE_FILE.read_text()))


# ─── Steps ───────────────────────────────────────────────────────────────────

TESTS: dict[str, Callable[[], bool]] = {
    "lakekeeper": lakekeeper,
    "long-run": long_run,
    "throughput": throughput,
    "outage-proxy": functools.partial(outage, "outage-proxy"),
    "outage-iam": functools.partial(outage, "outage-iam"),
    "rotation": rotation,
}
# These steps make no request through the proxy, so they do not wait for it.
WITHOUT_PROXY: dict[str, Callable[[], bool]] = {
    "key-ready": functools.partial(wait_for_key, "key-ready", is_success),
    "old-refused": functools.partial(wait_for_key, "old-refused", is_refusal),
    "lakekeeper-log": lakekeeper_log,
}


def main(arguments: list[str]) -> int:
    """Run one step.

    Returns:
        0, 1 when the step ended without a conclusion, or 2 for unknown arguments.
    """
    match arguments:
        case [step] if step in TESTS | WITHOUT_PROXY:
            pass
        case _:
            say(f"kies een stap uit {', '.join(TESTS | WITHOUT_PROXY)}")
            return 2
    say(f"VERSIONS duckdb {duckdb.__version__}, boto3 {boto3.__version__}, stap {step}")
    try:
        if step in WITHOUT_PROXY:
            return 0 if WITHOUT_PROXY[step]() else 1
        wait_until_ready(VERSITY)
        return 0 if TESTS[step]() else 1
    except Exception as err:  # noqa: BLE001 - a step that breaks off gives one clear line without a traceback
        emit(step, unsure(f"stap afgebroken: {type(err).__name__}: {err}"))
        return 1


if __name__ == "__main__":
    os.umask(0o022)
    sys.exit(main(sys.argv[1:]))
