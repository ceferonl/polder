# SPDX-License-Identifier: MPL-2.0
"""Measurements on S3 of OVHcloud itself (#619).

Usage: ``python storage.py <step>``, with step ``access-log-start``, ``access-log-check``,
``encryption``, ``logging-off`` or ``empty``, or ``python storage.py source-ip <phase>``, with phase
``allowed``, ``denied`` or ``restored``. The recipe changes the policy between the phases.

Each case prints one ``RESULT`` line. Every line passes through ``cases.redact``.
Exit 1 means that a case ended without a conclusion because of an unexpected answer.
"""

import base64
import functools
import hashlib
import json
import os
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

import boto3
import duckdb
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from cases import (
    LogEntry,
    Reply,
    Result,
    bucket_refusal,
    is_checksum_error,
    is_refusal,
    parse_access_log,
    redact,
    result_line,
)
from storage_cases import (
    STABLE_POLLS,
    Delivery,
    SavedRequest,
    Verdict,
    Wait,
    answer,
    duckdb_reply,
    is_clear,
    is_policy_refusal,
    is_success,
    judge_allowed,
    judge_change,
    judge_delivery,
    judge_encryption,
    judge_kms,
    judge_outside,
    judge_owner_outside,
    judge_requesters,
    judge_setting,
    stable_since,
)

if TYPE_CHECKING:
    from botocore.client import BaseClient


type EncryptionSettings = dict[str, list[dict[str, dict[str, str]]]]


class ResponseMetadata(TypedDict, total=False):
    """The part of a response that every answer of S3 has."""

    HTTPStatusCode: int
    RequestId: str


class S3Owner(TypedDict, total=False):
    """The owner of an object in a list."""

    ID: str


class S3Object(TypedDict, total=False):
    """An object in a list."""

    Key: str
    Owner: S3Owner


class Response(TypedDict, total=False):
    """The fields of a boto3 response that ``ask`` and its callers read."""

    ResponseMetadata: ResponseMetadata
    Contents: list[S3Object]
    ServerSideEncryptionConfiguration: EncryptionSettings


type Asked = tuple[Reply, Response]

ENV_PREFIX = "EU_CLOUD_SPIKE_"
DATA_DIR = Path("/data")
BUCKETS = ("DATA", "PROXY", "LOGS_PLAIN", "LOGS_LOCKED")
LOG_SOURCES = ("DATA", "PROXY")


@dataclass(frozen=True)
class Route:
    """A bucket, the bucket that gets its access log, and the users and the prefix of the measured requests."""

    source: str
    target: str
    users: tuple[str, ...]
    key_prefix: str


# S3 has one target per source, so two targets need two sources.
ROUTES = (
    Route("DATA", "LOGS_PLAIN", ("READER_A", "READER_B"), "bronze/access-log/"),
    Route("PROXY", "LOGS_LOCKED", ("PROXY_1", "OWNER"), "access-log/"),
)

POLL_SECONDS = 5
# A new S3 key of OVHcloud works after about two minutes.
KEY_LIMIT_SECONDS = 600
CHANGE_LIMIT_SECONDS = 1200
# The policy of the owner can start later than the one of reader_a.
SETTLE_SECONDS = 300

REQUESTS_PER_USER = 20
# The URI form is the one of the OVHcloud guide on server access logging.
LOG_DELIVERY = "URI=http://acs.amazonaws.com/groups/s3/LogDelivery"

SOURCE_PREFIX = "bronze/source-ip/"
SEED_ROWS = 3
POLLED_OPERATIONS = ("get", "put", "list")
OPERATIONS = (*POLLED_OPERATIONS, "read_parquet")

DELETE_BATCH = 1000
EMPTY_ROUNDS = 3
MAINTENANCE_ATTEMPTS = 5
ERROR_LENGTH = 400


# ─── Environment and output ──────────────────────────────────────────────────


def env(name: str) -> str:
    """Return a variable of the spike, without its prefix in ``name``.

    Raises:
        KeyError: The variable is missing or empty.
    """
    value = os.environ.get(ENV_PREFIX + name, "")
    if not value:
        msg = f"{ENV_PREFIX}{name} ontbreekt, draai de stap via just spike-eu-cloud-run"
        raise KeyError(msg)
    return value


def known_values() -> set[str]:
    """Return the keys, the secrets and the own address, which no output may show."""
    suffixes = ("_ACCESS_KEY_ID", "_SECRET_ACCESS_KEY", "_OKMS_KEY_ID", "_OWN_ADDRESS")
    return {value for name, value in os.environ.items() if name.startswith(ENV_PREFIX) and name.endswith(suffixes)}


def say(text: str) -> None:
    """Write one redacted line."""
    sys.stdout.write(redact(text, known_values()) + "\n")
    sys.stdout.flush()


def emit(subject: str, case: str, verdict: Verdict) -> None:
    """Write the RESULT line of one case."""
    # The detail is redacted before the cut, so no half of a key stays behind.
    detail = " ".join(redact(verdict.detail, known_values()).split())[:ERROR_LENGTH]
    say(result_line(Result("storage", subject, case, verdict.outcome, detail)))


def run_case(subject: str, case: str, measure: Callable[[], Verdict], blocked: str | None = None) -> bool:
    """Measure one case and write its RESULT line, also after an error.

    Args:
        subject: The user or the bucket.
        case: The name of the case.
        measure: Does the calls and returns the verdict.
        blocked: The reason why the case cannot run, or None. The cause has a line of its own.

    Returns:
        False when the case ended without a conclusion.
    """
    if blocked is not None:
        emit(subject, case, Verdict("niet getest", blocked))
        return True
    try:
        verdict = measure()
    except Exception as err:  # noqa: BLE001 - one broken case must not hide the next ones
        verdict = Verdict("niet getest", f"onverwachte fout: {type(err).__name__}: {err}", decided=False)
    emit(subject, case, verdict)
    return verdict.decided


def label(name: str) -> str:
    """Return the name of a bucket variable as it stands in the bucket name."""
    return name.lower().replace("_", "-")


# ─── S3 at the edge ──────────────────────────────────────────────────────────


def send_md5(params: dict[str, dict], **_event: object) -> None:
    """Replace the default CRC32 checksum of a request by Content-MD5, which every S3 service knows."""
    checksum = params["context"].get("checksum", {})
    if checksum.pop("request_algorithm", None) is None:
        return
    checksum.pop("request_algorithm_header", None)
    body = params["body"]
    data = body if isinstance(body, bytes | bytearray) else str(body or "").encode()
    digest = hashlib.md5(data, usedforsecurity=False).digest()
    params["headers"]["Content-MD5"] = base64.b64encode(digest).decode()


def s3_client(user: str, *, attempts: int = 1) -> "BaseClient":
    """Return an S3 client for a user such as ``READER_A``; one attempt keeps one request ID per call."""
    client = boto3.client(
        "s3",
        endpoint_url=env("S3_ENDPOINT"),
        region_name=env("S3_REGION"),
        aws_access_key_id=env(f"{user}_ACCESS_KEY_ID"),
        aws_secret_access_key=env(f"{user}_SECRET_ACCESS_KEY"),
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual"},
            connect_timeout=5,
            read_timeout=30,
            retries={"total_max_attempts": attempts, "mode": "standard"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    client.meta.events.register("before-call.s3", send_md5)
    return client


def ask(call: Callable[[], Response]) -> Asked:
    """Do one request and return its answer, also when S3 refuses it or does not answer."""
    try:
        response = call()
    except ClientError as err:
        status = err.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        error = err.response.get("Error", {})
        checksum_error = is_checksum_error(error.get("Code", ""), error.get("Message", ""))
        return Reply(status, error.get("Code"), checksum_error=checksum_error), err.response
    except BotoCoreError:
        return Reply(0, None), {}
    return Reply(response["ResponseMetadata"]["HTTPStatusCode"], None), response


def put_text(client: "BaseClient", bucket: str, key: str, **options: str) -> Response:
    """Write a small synthetic object. A bucket with object lock asks for the MD5 checksum."""
    body = f"synthetic object {key}\n".encode()
    md5 = base64.b64encode(hashlib.md5(body, usedforsecurity=False).digest()).decode()
    return client.put_object(Bucket=bucket, Key=key, Body=body, ContentMD5=md5, **options)


def read_object(client: "BaseClient", bucket: str, key: str) -> Response:
    """Read an object to the end, so that the whole request succeeds."""
    response = client.get_object(Bucket=bucket, Key=key)
    response["Body"].read()
    return response


def key_probe(user: str, owner_bucket: str) -> Reply:
    """Do a request that the policy of the user allows, and return the answer."""
    client = s3_client(user)
    if user.startswith("READER"):
        return ask(lambda: client.list_objects_v2(Bucket=env("DATA_BUCKET"), Prefix="bronze/", MaxKeys=1))[0]
    bucket = env(f"{owner_bucket if user == 'OWNER' else 'PROXY'}_BUCKET")
    return ask(lambda: client.list_objects_v2(Bucket=bucket, MaxKeys=1))[0]


def key_error(user: str, owner_bucket: str) -> Verdict | None:
    """Wait until a key works in ``STABLE_POLLS`` polls in a row, and return a verdict when it does not.

    The wait never ends on a success: a key that starts to work at the limit gets the polls that it needs.
    """
    deadline = time.time() + KEY_LIMIT_SECONDS
    successes = 0
    while True:
        reply = key_probe(user, owner_bucket)
        successes = successes + 1 if is_success(reply) else 0
        if successes == STABLE_POLLS:
            return None
        if not successes and time.time() >= deadline:
            detail = f"werkt niet {STABLE_POLLS} keer na elkaar binnen {KEY_LIMIT_SECONDS} s, laatste: {answer(reply)}"
            clear = is_clear(reply)
            return Verdict("faalt" if clear else "niet getest", detail, decided=False)
        time.sleep(POLL_SECONDS)


def wait_for_keys(users: tuple[str, ...], owner_bucket: str = "PROXY") -> set[str]:
    """Wait until every key works, with ``KEY_LIMIT_SECONDS`` for each key.

    Args:
        users: The users of the step.
        owner_bucket: The bucket variable on which the step uses the owner.

    Returns:
        The users whose key works. Each other key gets a RESULT line.
    """
    working = set()
    for user in users:
        if (error := key_error(user, owner_bucket)) is None:
            working.add(user)
        else:
            emit(user.lower(), "sleutel", error)
    return working


def blocked_by_key(user: str, working: set[str]) -> str | None:
    """Return the reason to skip a case of a user whose key does not work."""
    return None if user in working else f"de sleutel van {user.lower()} werkte niet"


# ─── Source address ──────────────────────────────────────────────────────────


def write_seed() -> Verdict:
    """Write the objects that every user reads. The owner writes them, so that it owns bucket and object."""
    client = s3_client("OWNER")
    bucket = env("DATA_BUCKET")
    put_text(client, bucket, f"{SOURCE_PREFIX}seed.txt")
    with tempfile.TemporaryDirectory() as directory, duckdb.connect() as con:
        path = Path(directory) / "seed.parquet"
        con.sql("SELECT range AS id FROM range(?)", params=[SEED_ROWS]).write_parquet(str(path))
        client.put_object(Bucket=bucket, Key=f"{SOURCE_PREFIX}seed.parquet", Body=path.read_bytes())
    return Verdict("werkt", f"tekst en Parquet met {SEED_ROWS} rijen geschreven")


def ask_duckdb(user: str) -> Reply:
    """Read the Parquet file with DuckDB in a new connection, so that no cache answers.

    Raises:
        ValueError: The file has another number of rows than the seed.
    """
    endpoint = env("S3_ENDPOINT")
    with duckdb.connect() as con:
        con.execute("INSTALL httpfs")
        con.execute("LOAD httpfs")
        con.execute(
            "CREATE SECRET (TYPE s3, KEY_ID ?, SECRET ?, REGION ?, ENDPOINT ?, URL_STYLE 'vhost', USE_SSL ?)",
            [
                env(f"{user}_ACCESS_KEY_ID"),
                env(f"{user}_SECRET_ACCESS_KEY"),
                env("S3_REGION"),
                endpoint.split("://", 1)[1],
                endpoint.startswith("https://"),
            ],
        )
        url = f"s3://{env('DATA_BUCKET')}/{SOURCE_PREFIX}seed.parquet"
        try:
            row = con.execute("SELECT count(*) FROM read_parquet(?)", [url]).fetchone()
        except duckdb.Error as err:
            return duckdb_reply(str(err))
    if row != (SEED_ROWS,):
        msg = f"DuckDB telt {row}, verwacht {SEED_ROWS} rijen"
        raise ValueError(msg)
    return Reply(200, None)


def ask_operation(user: str, operation: str) -> Reply:
    """Do one operation on the data bucket and return the answer."""
    if operation == "read_parquet":
        return ask_duckdb(user)
    client = s3_client(user)
    bucket = env("DATA_BUCKET")
    calls: dict[str, Callable[[], Response]] = {
        "get": lambda: read_object(client, bucket, f"{SOURCE_PREFIX}seed.txt"),
        "put": lambda: put_text(client, bucket, f"{SOURCE_PREFIX}put-{user.lower()}.txt"),
        "list": lambda: client.list_objects_v2(Bucket=bucket, Prefix=SOURCE_PREFIX),
    }
    return ask(calls[operation])[0]


def wait_for_change(
    poll: Callable[[], dict[str, Reply]], wanted: Callable[[Reply], bool], *, since: float, limit: float
) -> Wait:
    """Poll until every answer is the wanted one in ``STABLE_POLLS`` polls in a row.

    Args:
        poll: Does the requests and returns the answer per operation.
        wanted: Whether an answer shows the change.
        since: The time of the change in epoch seconds.
        limit: The number of seconds after ``since`` at which the polls stop.
    """
    samples: list[tuple[float, bool]] = []
    while True:
        moment = time.time() - since
        replies = poll()
        samples.append((moment, all(wanted(reply) for reply in replies.values())))
        elapsed = stable_since(samples, STABLE_POLLS)
        if elapsed is not None or moment >= limit:
            return Wait(elapsed, samples[0][0], replies)
        time.sleep(POLL_SECONDS)


def poll_reader(operations: list[str]) -> dict[str, Reply]:
    """Return the answer to each operation of reader_a."""
    return {operation: ask_operation("READER_A", operation) for operation in operations}


def follow_owner() -> tuple[dict[str, list[tuple[float, Reply]]], dict[str, Exception]]:
    """Poll the owner during the settling time, or until it is refused for every operation.

    Returns:
        The answers per operation, each with its time in seconds since the start,
        and the error per operation that broke off. The other operations go on after an error.
    """
    start = time.time()
    history: dict[str, list[tuple[float, Reply]]] = {operation: [] for operation in OPERATIONS}
    errors: dict[str, Exception] = {}
    while True:
        moment = time.time() - start
        for operation in history.keys() - errors.keys():
            try:
                history[operation].append((moment, ask_operation("OWNER", operation)))
            except Exception as err:  # noqa: BLE001 - the case of this operation reports the error
                errors[operation] = err
        refused = [
            stable_since([(at, is_policy_refusal(reply)) for at, reply in history[operation]], STABLE_POLLS) is not None
            for operation in history.keys() - errors.keys()
        ]
        if moment >= SETTLE_SECONDS or all(refused):
            return history, errors
        time.sleep(POLL_SECONDS)


@dataclass(frozen=True)
class Control:
    """What the earlier phases of one source-ip run proved.

    ``worked`` holds ``USER operation`` for each request that worked from the allowed address.
    ``refused`` is True when reader_a was refused after the change.
    """

    worked: tuple[str, ...] = ()
    refused: bool = False

    def polled(self) -> list[str]:
        """Return the operations of reader_a that can show a change, because they worked from the allowed address."""
        return [operation for operation in POLLED_OPERATIONS if self.allows("READER_A", operation)]

    def allows(self, user: str, operation: str) -> bool:
        """Return whether the request worked from the allowed address."""
        return f"{user} {operation}" in self.worked


def control_file() -> Path:
    """Return the control file of this run."""
    return DATA_DIR / f"source-ip-{env('RUN')}.json"


def save_control(control: Control) -> None:
    """Write the control for the next phase of this run."""
    control_file().write_text(json.dumps(asdict(control)))


def load_control() -> Control:
    """Return the control of this run, which is empty when the allowed phase wrote none."""
    if not control_file().exists():
        return Control()
    row = json.loads(control_file().read_text())
    return Control(tuple(row["worked"]), row["refused"])


def source_ip_allowed() -> bool:
    """Measure every operation while the policy names the own address, and save which ones work."""
    users = ("READER_A", "READER_B", "OWNER")
    working = wait_for_keys(users, owner_bucket="DATA")
    fine = working == set(users)
    fine &= run_case("owner", "source-ip testbestanden", write_seed, blocked_by_key("OWNER", working))
    worked: list[str] = []

    def measure(user: str, operation: str) -> Verdict:
        reply = ask_operation(user, operation)
        if is_success(reply):
            worked.append(f"{user} {operation}")
        return judge_allowed(reply)

    for user in users:
        for operation in OPERATIONS:
            case = f"source-ip {operation} binnen allowed_cidrs"
            blocked = blocked_by_key(user, working)
            fine &= run_case(user.lower(), case, functools.partial(measure, user, operation), blocked)
    save_control(Control(tuple(worked)))
    return fine


@dataclass(frozen=True)
class OwnerPolls:
    """What the runner saw of the owner; ``skipped`` is the reason when it did not follow the owner."""

    history: dict[str, list[tuple[float, Reply]]]
    errors: dict[str, Exception]
    skipped: str | None = None


def measure_outside(operation: str, control: Control, owner_polls: OwnerPolls, *, waited: bool) -> bool:
    """Measure one operation as every user while the policy names another address."""

    @functools.cache
    def reply_of(user: str) -> Reply:
        """Ask once per user, because a verdict also needs the answer to another user."""
        return ask_operation(user, operation)

    def reader() -> Verdict:
        before = control.allows("READER_A", operation)
        return judge_outside(reply_of("READER_A"), worked_before=before, waited=waited, control=reply_of("READER_B"))

    def owner() -> Verdict:
        if operation in owner_polls.errors:
            raise owner_polls.errors[operation]
        before = control.allows("OWNER", operation)
        return judge_owner_outside(owner_polls.history[operation], worked_before=before, reader=reply_of("READER_A"))

    case = f"source-ip {operation} buiten allowed_cidrs"
    no_control = "dezelfde aanvraag slaagde niet vanaf het toegestane adres"
    blocked = None if control.allows("READER_B", operation) else no_control
    fine = run_case("reader_b", case, lambda: judge_allowed(reply_of("READER_B")), blocked)
    fine &= run_case("reader_a", case, reader)
    return fine & run_case("owner", case, owner, owner_polls.skipped)


def source_ip_denied() -> bool:
    """Measure how fast the refusal starts, follow the owner, and measure every operation after that."""
    control = load_control()
    operations = control.polled()
    waits: list[Wait] = []

    def change() -> Verdict:
        poll = functools.partial(poll_reader, operations)
        since = float(env("CHANGED_AT"))
        waits.append(wait_for_change(poll, is_policy_refusal, since=since, limit=CHANGE_LIMIT_SECONDS))
        return judge_change(waits[0], CHANGE_LIMIT_SECONDS, is_policy_refusal, is_success)

    blocked = (
        None if operations else "geen get, put of list van reader_a slaagde in deze run vanaf het toegestane adres"
    )
    fine = run_case("reader_a", "source-ip weigering gaat in", change, blocked)
    if not waits:
        polls = OwnerPolls({}, {}, "op de weigering van reader_a is niet gewacht, dus de eigenaar is niet gevolgd")
    elif waits[0].elapsed is None:
        reason = f"reader_a is niet stabiel geweigerd binnen {CHANGE_LIMIT_SECONDS} s, dus de eigenaar is niet gevolgd"
        polls = OwnerPolls({}, {}, reason)
    else:
        save_control(replace(control, refused=True))
        polls = OwnerPolls(*follow_owner())
    for operation in OPERATIONS:
        fine &= measure_outside(operation, control, polls, waited=bool(waits))
    return fine


def source_ip_restored() -> bool:
    """Measure how fast the own address works again."""
    control = load_control()

    def change() -> Verdict:
        poll = functools.partial(poll_reader, control.polled())
        wait = wait_for_change(poll, is_success, since=float(env("CHANGED_AT")), limit=CHANGE_LIMIT_SECONDS)
        return judge_change(wait, CHANGE_LIMIT_SECONDS, is_success, is_policy_refusal)

    blocked = None if control.refused else "deze run zag geen weigering van reader_a, dus niets kwam terug"
    return run_case("reader_a", "source-ip toestemming gaat in", change, blocked)


# ─── Access log ──────────────────────────────────────────────────────────────


def save_deliveries(directory: Path, run: str, deliveries: list[Delivery]) -> None:
    """Write the settings and requests of one start, for a check in a later container."""
    text = json.dumps([asdict(delivery) for delivery in deliveries], indent=2)
    (directory / f"access-log-{run}.json").write_text(text)


def load_deliveries(directory: Path) -> tuple[str, list[Delivery]]:
    """Return the run and the deliveries of the newest start.

    Raises:
        FileNotFoundError: No start was saved.
    """
    files = sorted(directory.glob("access-log-*.json"))
    if not files:
        msg = "geen bewaarde aanvragen, draai eerst access-log-start"
        raise FileNotFoundError(msg)
    rows = json.loads(files[-1].read_text())
    deliveries = [
        replace(Delivery(**row), requests=[SavedRequest(**request) for request in row["requests"]]) for row in rows
    ]
    return files[-1].stem.removeprefix("access-log-"), deliveries


def set_logging(client: "BaseClient", source: str, target: str, prefix: str) -> tuple[Reply, str]:
    """Let S3 deliver the access log of one bucket to another.

    Returns:
        The answer to the last request, and the setting that this request made.
    """
    grants = {"GrantWrite": LOG_DELIVERY, "GrantReadACP": LOG_DELIVERY}
    status = {"LoggingEnabled": {"TargetBucket": env(f"{target}_BUCKET"), "TargetPrefix": prefix}}
    reply, _ = ask(lambda: client.put_bucket_acl(Bucket=env(f"{target}_BUCKET"), **grants))
    if not is_success(reply):
        return reply, "de ACL voor LogDelivery"
    reply, _ = ask(lambda: client.put_bucket_logging(Bucket=env(f"{source}_BUCKET"), BucketLoggingStatus=status))
    return reply, f"logging van bucket {source.lower()}"


def send_requests(user: str, bucket: str, prefix: str) -> list[SavedRequest]:
    """Do puts, gets and lists in turn as one user, and return the ones that worked, with their request IDs."""
    client = s3_client(user)
    saved = []
    for number in range(REQUESTS_PER_USER):
        key = f"{prefix}{user.lower()}-{number // 3:02d}.txt"
        operation, logged_key, call = (
            ("REST.PUT.OBJECT", key, functools.partial(put_text, client, bucket, key)),
            ("REST.GET.OBJECT", key, functools.partial(read_object, client, bucket, key)),
            ("REST.GET.BUCKET", "-", functools.partial(client.list_objects_v2, Bucket=bucket, Prefix=prefix)),
        )[number % 3]
        moment = time.time()
        reply, response = ask(call)
        request_id = response.get("ResponseMetadata", {}).get("RequestId")
        if is_success(reply) and request_id:
            saved.append(SavedRequest(request_id, user, operation, logged_key, moment))
        else:
            say(f"{user.lower()} {operation}: {answer(reply)}, request-ID {'aanwezig' if request_id else 'ontbreekt'}")
    return saved


def object_owners(bucket: str, prefix: str, users: tuple[str, ...]) -> dict[str, str]:
    """Return the canonical ID per user: S3 names the writer of an object as its owner. Best effort."""
    reply, response = ask(lambda: s3_client(users[0]).list_objects_v2(Bucket=bucket, Prefix=prefix, FetchOwner=True))
    if not is_success(reply):
        return {}
    owners = {item["Key"]: item.get("Owner", {}).get("ID") for item in response.get("Contents", [])}
    found = {user: owners.get(f"{prefix}{user.lower()}-00.txt") for user in users}
    return {user: owner for user, owner in found.items() if owner}


def start_delivery(route: Route, run: str, working: set[str]) -> tuple[Delivery, bool]:
    """Turn on one delivery and do its requests.

    Returns:
        What the check needs, and whether every case reached a conclusion.
    """
    bucket = env(f"{route.source}_BUCKET")
    key_prefix = f"{route.key_prefix}{run}/"
    settings: list[tuple[Reply, str]] = []
    requests: list[SavedRequest] = []

    def turn_on() -> Verdict:
        settings.append(set_logging(s3_client("OWNER"), route.source, route.target, f"access/{run}/"))
        return judge_setting(*settings[0])

    def send(user: str) -> Verdict:
        saved = send_requests(user, bucket, key_prefix)
        requests.extend(saved)
        complete = len(saved) == REQUESTS_PER_USER
        detail = f"{len(saved)} van {REQUESTS_PER_USER} aanvragen gelukt, met request-ID"
        return Verdict("werkt" if complete else "faalt", detail, decided=complete)

    refusal = blocked_by_key("OWNER", working)
    fine = run_case(label(route.target), "access-log instelling", turn_on, refusal)
    set_at = time.time()
    if refusal is None and not settings:
        refusal = "de instelling gaf een onverwachte fout"
    elif settings and not is_success(settings[0][0]):
        refusal = answer(settings[0][0])
    for user in route.users:
        blocked = blocked_by_key(user, working) if refusal is None else f"logging staat niet aan: {refusal}"
        case = f"access-log aanvragen op {label(route.source)}"
        fine &= run_case(user.lower(), case, functools.partial(send, user), blocked)
    owners = object_owners(bucket, key_prefix, route.users) if requests else {}
    planned = REQUESTS_PER_USER * len(route.users)
    return Delivery(route.source, route.target, f"access/{run}/", set_at, refusal, requests, owners, planned), fine


def access_log_start() -> bool:
    """Turn on access logging to both targets, do a known number of requests and save their request IDs."""
    users = ("OWNER", "READER_A", "READER_B", "PROXY_1")
    working = wait_for_keys(users)
    fine = working == set(users)
    run = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    deliveries = []
    for route in ROUTES:
        delivery, decided = start_delivery(route, run, working)
        fine &= decided
        deliveries.append(delivery)
        # Save after each route, so an error in the next one loses nothing.
        save_deliveries(DATA_DIR, run, deliveries)
    return fine


def read_log(client: "BaseClient", delivery: Delivery, directory: Path) -> tuple[str, float | None]:
    """Copy the log objects of a delivery to a directory.

    Returns:
        The text of all objects, and the time of the first object in epoch seconds.
    """
    bucket = env(f"{delivery.target}_BUCKET")
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=delivery.prefix)
    objects = [item for page in pages for item in page.get("Contents", [])]
    directory.mkdir(parents=True, exist_ok=True)
    texts = []
    for item in objects:
        text = client.get_object(Bucket=bucket, Key=item["Key"])["Body"].read().decode()
        (directory / item["Key"].rsplit("/", 1)[1]).write_text(text)
        texts.append(text if text.endswith("\n") else text + "\n")
    return "".join(texts), min((item["LastModified"].timestamp() for item in objects), default=None)


def check_delivery(client: "BaseClient", delivery: Delivery, directory: Path, blocked: str | None) -> bool:
    """Measure the completeness and the users of one delivery."""

    @functools.cache
    def log() -> tuple[list[LogEntry], float | None]:
        if delivery.refusal is not None:
            return [], None
        text, first = read_log(client, delivery, directory)
        try:
            return parse_access_log(text), first
        except ValueError as err:
            # A line in an unknown format can hold an address or an ID that redact does not know.
            msg = f"{str(err).partition(':')[0]}, zie de bewaarde logobjecten"
            raise ValueError(msg) from None

    subject = label(delivery.target)
    fine = run_case(subject, "access-log volledigheid", lambda: judge_delivery(delivery, *log(), time.time()), blocked)
    return fine & run_case(subject, "access-log requester", lambda: judge_requesters(delivery, log()[0]), blocked)


def access_log_check() -> bool:
    """Compare the logs that arrived so far with the saved requests. Changes nothing, so it can run again."""
    try:
        run, deliveries = load_deliveries(DATA_DIR)
    except FileNotFoundError as err:
        emit("access-log", "access-log volledigheid", Verdict("niet getest", str(err), decided=False))
        return False
    blocked = blocked_by_key("OWNER", wait_for_keys(("OWNER",)))
    fine = blocked is None
    client = s3_client("OWNER", attempts=MAINTENANCE_ATTEMPTS)
    for delivery in deliveries:
        fine &= check_delivery(client, delivery, DATA_DIR / f"access-log-{run}" / label(delivery.target), blocked)
    say(f"logobjecten staan in .data/eu-cloud-spike/access-log-{run}/")
    return fine


# ─── Encryption ──────────────────────────────────────────────────────────────


def has_no_default(reply: Reply) -> bool:
    """Return whether S3 says that the bucket has no default encryption. OVHcloud answers HTTP 400 and AWS HTTP 404."""
    return reply.code == "ServerSideEncryptionConfigurationNotFoundError"


def new_object_encryption(client: "BaseClient", bucket: str, key: str) -> str | None:
    """Write an object without encryption headers and return the encryption that S3 reports for it, or None."""
    put_text(client, bucket, key)
    return client.head_object(Bucket=bucket, Key=key).get("ServerSideEncryption")


def measure_kms(client: "BaseClient", bucket: str, key_id: str) -> Verdict:
    """Write an object with a customer key of OKMS. Without a key ID there is no call to S3."""
    if not key_id:
        return Verdict("niet getest", "EU_CLOUD_SPIKE_OKMS_KEY_ID is leeg")
    key = "bronze/encryption/kms.txt"
    reply, _ = ask(lambda: put_text(client, bucket, key, ServerSideEncryption="aws:kms", SSEKMSKeyId=key_id))
    if not is_success(reply):
        return judge_kms(reply, None, None, key_id)
    head = client.head_object(Bucket=bucket, Key=key)
    return judge_kms(reply, head.get("ServerSideEncryption"), head.get("SSEKMSKeyId"), key_id)


def restore_encryption(client: "BaseClient", bucket: str, previous: EncryptionSettings | None) -> Verdict:
    """Put back the default encryption of a bucket, or remove it when there was none, and read it back."""
    if previous:
        client.put_bucket_encryption(Bucket=bucket, ServerSideEncryptionConfiguration=previous)
    else:
        client.delete_bucket_encryption(Bucket=bucket)
    now, found = ask(lambda: client.get_bucket_encryption(Bucket=bucket))
    current = found.get("ServerSideEncryptionConfiguration")
    if not is_success(now) and not has_no_default(now):
        return Verdict("niet getest", f"de standaard is niet terug te lezen: {answer(now)}", decided=False)
    if current != previous:
        detail = f"de standaard is niet zoals vooraf: {json.dumps(current)}"
        return Verdict("faalt", detail, decided=False)
    return Verdict("werkt", "teruggelezen: de standaard van de bucket is weer zoals vooraf")


def encryption() -> bool:
    """Read the encryption of new objects, before and after AES256 as the default, and try a customer key."""
    blocked = blocked_by_key("OWNER", wait_for_keys(("OWNER",), owner_bucket="DATA"))
    fine = blocked is None
    client = s3_client("OWNER")
    bucket = env("DATA_BUCKET")
    prefix = "bronze/encryption/"
    reply, response = ask(lambda: client.get_bucket_encryption(Bucket=bucket)) if fine else (Reply(0, None), {})
    previous = response.get("ServerSideEncryptionConfiguration")
    # Without a clear answer the step cannot put the old default back, so it does not change it.
    changeable = is_success(reply) or has_no_default(reply)
    if blocked is None:
        say(f"standaard van de bucket vooraf: {json.dumps(previous) if previous else answer(reply)}")

    before: list[str] = []

    def first() -> Verdict:
        stored = new_object_encryption(client, bucket, f"{prefix}new.txt")
        before.append(stored or "geen")
        return judge_encryption(stored, None)

    def with_default() -> Verdict:
        if not changeable:
            return Verdict("niet getest", f"de huidige standaard is onbekend: {answer(reply)}", decided=False)
        rule = {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}
        settings = {"Rules": [rule]}
        put, _ = ask(lambda: client.put_bucket_encryption(Bucket=bucket, ServerSideEncryptionConfiguration=settings))
        if not is_success(put):
            return judge_setting(put, "AES256 als standaard")
        verdict = judge_encryption(new_object_encryption(client, bucket, f"{prefix}default.txt"), "AES256")
        return replace(verdict, detail=f"{verdict.detail}, vooraf: {before[0] if before else 'onbekend'}")

    def restore_default() -> Verdict:
        if not changeable:
            return Verdict("niet getest", "de standaard is niet gewijzigd")
        return restore_encryption(client, bucket, previous)

    fine &= run_case("owner", "encryption nieuw object", first, blocked)
    fine &= run_case("owner", "encryption AES256 als standaard", with_default, blocked)
    key_id = os.environ.get(f"{ENV_PREFIX}OKMS_KEY_ID", "")
    fine &= run_case("owner", "encryption klantsleutel", lambda: measure_kms(client, bucket, key_id), blocked)
    # A second run must see a new object without our default again.
    return fine & run_case("owner", "encryption standaard hersteld", restore_default, blocked)


# ─── Clean-up ────────────────────────────────────────────────────────────────


def spike_buckets(names: tuple[str, ...]) -> Iterator[tuple[str, str]]:
    """Return the name and the bucket of every variable that is not empty."""
    for name in names:
        if bucket := os.environ.get(f"{ENV_PREFIX}{name}_BUCKET", ""):
            yield name, bucket


def wait_for_owner(bucket: str) -> Reply:
    """Wait until S3 accepts the owner key for a bucket, and return the last answer.

    An absent bucket also ends the wait, because S3 then accepted the key.
    """
    client = s3_client("OWNER")
    start = time.time()
    while True:
        # A list of versions has no address condition in the policy of the owner.
        reply, _ = ask(lambda: client.list_object_versions(Bucket=bucket, MaxKeys=1))
        if is_success(reply) or reply.code == "NoSuchBucket" or time.time() - start >= KEY_LIMIT_SECONDS:
            return reply
        time.sleep(POLL_SECONDS)


def clean_bucket(bucket: str, clean: Callable[["BaseClient"], Verdict]) -> Verdict:
    """Run a clean-up on a bucket of this spike. Another bucket gets no request."""
    if refusal := bucket_refusal(bucket):
        return Verdict("faalt", refusal, decided=False)
    reply = wait_for_owner(bucket)
    if reply.code == "NoSuchBucket":
        return Verdict("werkt", "de bucket bestaat niet meer")
    if not is_success(reply):
        return Verdict("faalt", f"de sleutel van de eigenaar werkt niet: {answer(reply)}", decided=False)
    return clean(s3_client("OWNER", attempts=MAINTENANCE_ATTEMPTS))


def bucket_entries(client: "BaseClient", bucket: str) -> list[dict[str, str]]:
    """Return every version, delete marker and object without a version as a delete entry."""
    versions = [
        {"Key": item["Key"], "VersionId": item["VersionId"]}
        for page in client.get_paginator("list_object_versions").paginate(Bucket=bucket)
        for item in [*page.get("Versions", []), *page.get("DeleteMarkers", [])]
    ]
    known = {entry["Key"] for entry in versions}
    try:
        pages = list(client.get_paginator("list_objects_v2").paginate(Bucket=bucket))
    except ClientError as err:
        # The policy allows this list on the data bucket from the allowed address only.
        if not is_refusal(Reply(err.response["ResponseMetadata"]["HTTPStatusCode"], err.response["Error"]["Code"])):
            raise
        return versions
    plain = [{"Key": item["Key"]} for page in pages for item in page.get("Contents", []) if item["Key"] not in known]
    return versions + plain


def abort_uploads(client: "BaseClient", bucket: str) -> int:
    """Abort every multipart upload and return their number."""
    pages = client.get_paginator("list_multipart_uploads").paginate(Bucket=bucket)
    uploads = [upload for page in pages for upload in page.get("Uploads", [])]
    for upload in uploads:
        client.abort_multipart_upload(Bucket=bucket, Key=upload["Key"], UploadId=upload["UploadId"])
    return len(uploads)


def empty_bucket(client: "BaseClient", bucket: str, *, locked: bool) -> Verdict:
    """Delete every version, marker, object and upload, and count what is left.

    Args:
        client: A client of the owner.
        bucket: The bucket.
        locked: Whether the bucket has a governance lock. S3 refuses the bypass header on another bucket.
    """
    options = {"BypassGovernanceRetention": True} if locked else {}
    uploads = abort_uploads(client, bucket)
    entries = bucket_entries(client, bucket)
    found = len(entries)
    codes: set[str] = set()
    for _ in range(EMPTY_ROUNDS):
        # A log can arrive during the clean-up, so look again after each round.
        if not entries:
            break
        codes = set()
        for start in range(0, len(entries), DELETE_BATCH):
            batch = {"Objects": entries[start : start + DELETE_BATCH], "Quiet": True}
            response = client.delete_objects(Bucket=bucket, Delete=batch, **options)
            codes |= {error.get("Code", "onbekend") for error in response.get("Errors", [])}
        entries = bucket_entries(client, bucket)
    detail = f"{found} gevonden, {len(entries)} over, {uploads} uploads afgebroken"
    if entries:
        return Verdict("faalt", f"{detail}, fouten: {', '.join(sorted(codes)) or 'geen'}", decided=False)
    return Verdict("werkt", detail)


def empty() -> bool:
    """Empty every bucket of the spike as its owner. The sources go first, because their logs fill the others."""
    fine = True
    for name, bucket in spike_buckets(BUCKETS):
        clean = functools.partial(empty_bucket, bucket=bucket, locked=name == "LOGS_LOCKED")
        case = f"empty {label(name)}"
        fine &= run_case("owner", case, functools.partial(clean_bucket, bucket, clean))
    return fine


def turn_off(client: "BaseClient", bucket: str) -> Verdict:
    """Turn off the access log of a bucket and read the setting back."""
    client.put_bucket_logging(Bucket=bucket, BucketLoggingStatus={})
    if "LoggingEnabled" in client.get_bucket_logging(Bucket=bucket):
        return Verdict("faalt", "logging staat nog aan", decided=False)
    return Verdict("werkt", "logging staat uit")


def logging_off() -> bool:
    """Turn off the access logs of the spike."""
    fine = True
    for name, bucket in spike_buckets(LOG_SOURCES):
        clean = functools.partial(turn_off, bucket=bucket)
        fine &= run_case("owner", f"logging-off {label(name)}", functools.partial(clean_bucket, bucket, clean))
    return fine


# ─── Entry point ─────────────────────────────────────────────────────────────


# A step returns False when a case ended without a conclusion.
STEPS: dict[str, Callable[[], bool]] = {
    "source-ip allowed": source_ip_allowed,
    "source-ip denied": source_ip_denied,
    "source-ip restored": source_ip_restored,
    "access-log-start": access_log_start,
    "access-log-check": access_log_check,
    "encryption": encryption,
    "logging-off": logging_off,
    "empty": empty,
}


def main(arguments: list[str]) -> int:
    """Run one step.

    Returns:
        0, 1 when a case or the step itself ended without a conclusion, or 2 for an unknown step.
    """
    name = " ".join(arguments)
    if name not in STEPS:
        say(f"onbekende stap {name!r}, kies uit: {', '.join(STEPS)}")
        return 2
    say(f"VERSIONS duckdb {duckdb.__version__}, boto3 {boto3.__version__}, stap {name}")
    try:
        fine = STEPS[name]()
    except Exception as err:  # noqa: BLE001 - a step that breaks off gives one clear line without a traceback
        emit("runner", name, Verdict("niet getest", f"stap afgebroken: {type(err).__name__}: {err}", decided=False))
        return 1
    return 0 if fine else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
