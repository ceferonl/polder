# SPDX-License-Identifier: MPL-2.0
"""Pure functions of the EU cloud spike (#619): results, refusals, redaction and the access log.

Uses the standard library only, so the tests can load this file without boto3 or DuckDB.
"""

import ipaddress
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from http import HTTPStatus
from typing import Literal
from urllib.parse import unquote

Outcome = Literal["werkt", "werkt met omweg", "faalt", "niet getest"]

HARD_TESTS = ("duckdb", "ducklake", "layers", "expiry")
TEST_ORDER = ("duckdb", "ducklake", "layers", "forged-signature", "audit", "expiry")

# Name prefix of every resource of this spike.
SPIKE_BUCKET_PREFIX = "platform-eu-cloud-spike-"

# S3 and STS answer a bad or expired session token with HTTP 400 and one of these codes.
TOKEN_REFUSAL_CODES = frozenset({"ExpiredToken", "InvalidToken"})
# S3 also answers HTTP 403 with these codes, which say nothing about the rights of the key.
OTHER_403_CODES = frozenset({"AccountProblem", "InvalidObjectState", "QuotaExceeded", "RequestTimeTooSkewed"})

# S3 answers a refused checksum with one of these codes, or with a general code and a message about the checksum.
CHECKSUM_CODES = frozenset({"BadDigest", "InvalidDigest", "XAmzContentChecksumMismatch", "XAmzContentSHA256Mismatch"})
CHECKSUM_MESSAGE = re.compile(r"checksum|content-md5", re.IGNORECASE)

JWT = re.compile(r"eyJ[\w-]+(?:\.[\w-]+)*")
# An OVHcloud access key id and project id are 32 characters of lowercase hex.
HEX_32 = re.compile(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
# The canonical ID of an S3 user: the ID of the project in the storage, and the user name.
S3_USER_ID = re.compile(r"\b\d{12,}:user-\w+")
# A run with two colons or more; ipaddress decides whether it is an IPv6 address.
IPV6 = re.compile(r"(?<![0-9A-Za-z])(?<!::)[0-9A-Fa-f]*:[0-9A-Fa-f]*:[0-9A-Fa-f:.]*")
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)")

# A field of an access log line: [time], "quoted text" or a word.
LOG_FIELD = re.compile(r'\[[^\]]*\]|"[^"]*"|\S+')
# A batch delete gives one record per key, and all of them have the ID of the one request.
BATCH_OPERATION = "BATCH.DELETE.OBJECT"
LOG_TIME_FORMAT = "[%d/%b/%Y:%H:%M:%S %z]"


@dataclass(frozen=True)
class Result:
    """Outcome of one case for one subject in one part of the spike."""

    part: str
    subject: str
    case: str
    outcome: Outcome
    detail: str


@dataclass(frozen=True)
class Reply:
    """Answer of a service to one request.

    ``status`` is 0 when there is no answer.
    ``denied_keys`` are the keys that a batch request reports as ``AccessDenied``.
    ``checksum_error`` is True when the error is about the checksum of the request, and not about its purpose.
    """

    status: int
    code: str | None
    denied_keys: frozenset[str] = frozenset()
    checksum_error: bool = False


@dataclass(frozen=True)
class LogEntry:
    """One record of an S3 server access log."""

    time: datetime
    requester: str
    operation: str
    key: str
    status: int
    request_id: str


@dataclass(frozen=True)
class ExpectedRequest:
    """A request that the access log must hold."""

    request_id: str
    operation: str
    key: str


def result_line(result: Result) -> str:
    """Return the log line of a result: ``RESULT`` and the result as JSON."""
    return f"RESULT {json.dumps(asdict(result), ensure_ascii=False)}"


def _hide_public_address(match: re.Match[str]) -> str:
    """Return ``<ip>`` for a public address, else the matched text."""
    try:
        address = ipaddress.IPv4Address(match[0])
    except ValueError:
        return match[0]
    return "<ip>" if address.is_global else match[0]


def _hide_public_ipv6(match: re.Match[str]) -> str:
    """Return ``<ip>`` for a public address, else the matched text; punctuation after it stays."""
    for candidate in (match[0], match[0].rstrip(".:")):
        try:
            address = ipaddress.IPv6Address(candidate)
        except ValueError:
            continue
        return "<ip>" + match[0][len(candidate) :] if address.is_global else match[0]
    return match[0]


def redact(text: str, secrets: set[str]) -> str:
    """Hide known values, JWTs, 32-character hex strings, S3 user IDs and public IP addresses.

    Private, loopback and documentation addresses stay readable.

    Args:
        text: The text to log.
        secrets: Values that the text must not show.

    Returns:
        The text with ``<key>``, ``<token>``, ``<user>`` and ``<ip>`` in place of the hidden values.
    """
    for secret in sorted((value for value in secrets if value), key=len, reverse=True):
        text = text.replace(secret, "<key>")
    text = JWT.sub("<token>", text)
    text = HEX_32.sub("<key>", text)
    text = S3_USER_ID.sub("<user>", text)
    text = IPV6.sub(_hide_public_ipv6, text)
    return IPV4.sub(_hide_public_address, text)


def is_checksum_error(code: str, message: str) -> bool:
    """Return whether an error of S3 is about the checksum of the request."""
    return code in CHECKSUM_CODES or CHECKSUM_MESSAGE.search(message) is not None


def is_refusal(reply: Reply) -> bool:
    """Return whether the service refuses the request because of the credentials or their rights.

    Args:
        reply: The answer to the request.

    Returns:
        True for HTTP 401, for HTTP 403 unless its code is in ``OTHER_403_CODES``,
        and for HTTP 400 with a token error.
        False for every other answer, also for no answer and for an error about the checksum.
    """
    if reply.checksum_error:
        return False
    if reply.status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        return reply.code not in OTHER_403_CODES
    return reply.status == HTTPStatus.BAD_REQUEST and reply.code in TOKEN_REFUSAL_CODES


def is_batch_refusal(reply: Reply, keys: frozenset[str], remaining: frozenset[str]) -> bool:
    """Return whether the service refuses a batch delete for every key.

    Args:
        reply: The answer to the batch request.
        keys: The keys of the request.
        remaining: The keys that exist after the request.

    Returns:
        True when every object still exists, and the request is refused or each key is denied.
    """
    if not keys or not keys <= remaining:
        return False
    if reply.status == HTTPStatus.OK:
        return keys <= reply.denied_keys
    return is_refusal(reply)


def skipped_after(subject: str, failed: str, done: set[str]) -> list[Result]:
    """Return a ``niet getest`` result for every proxy test that did not run.

    Args:
        subject: The proxy candidate.
        failed: The test that the candidate failed.
        done: The tests that ran.

    Returns:
        The results in the order of ``TEST_ORDER``.
    """
    detail = f"niet getest, want afgevallen op `{failed}`"
    return [Result("proxy", subject, case, "niet getest", detail) for case in TEST_ORDER if case not in done]


def _parse_log_line(line: str) -> LogEntry:
    """Parse one record; the fields are in the order of the OVHcloud guide."""
    _owner, _bucket, time, _ip, requester, request_id, operation, key, _uri, status, *_ = LOG_FIELD.findall(line)
    return LogEntry(
        # The format holds %z, which the linter cannot see through the constant.
        time=datetime.strptime(time, LOG_TIME_FORMAT),  # noqa: DTZ007
        requester=requester,
        operation=operation,
        key=key,
        status=int(status),
        request_id=request_id,
    )


def parse_access_log(text: str) -> list[LogEntry]:
    """Parse the text of one or more access log objects.

    Args:
        text: The records, one per line.

    Returns:
        The entries in the order of the text. Blank lines give no entry.

    Raises:
        ValueError: A line is not an access log record.
    """
    entries = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entries.append(_parse_log_line(line))
        except ValueError:
            # The cause holds unredacted fields of the line, so the traceback must not show it.
            msg = f"regel {number} is geen access-logregel: {redact(line, set())}"
            raise ValueError(msg) from None
    return entries


def object_key(entry: LogEntry) -> str:
    """Return the key of the object, which the log can hold in encoded form."""
    return unquote(entry.key)


def missing_requests(expected: list[ExpectedRequest], entries: list[LogEntry]) -> list[ExpectedRequest]:
    """Return the expected requests that have no log entry.

    A request matches on its request ID. A key of a batch request matches on the request ID and the key.

    Args:
        expected: The requests that ran.
        entries: The entries of the access log.

    Returns:
        The missing requests in the order of ``expected``.
    """
    logged = {entry.request_id for entry in entries}
    logged_keys = {(entry.request_id, object_key(entry)) for entry in entries}
    return [
        request
        for request in expected
        if (
            (request.request_id, request.key) not in logged_keys
            if request.operation == BATCH_OPERATION
            else request.request_id not in logged
        )
    ]


def bucket_refusal(name: str) -> str | None:
    """Decide whether a bucket belongs to this spike.

    Args:
        name: The bucket name.

    Returns:
        None for the spike prefix with a suffix, else the reason for the refusal.
    """
    if not name.startswith(SPIKE_BUCKET_PREFIX) or name == SPIKE_BUCKET_PREFIX:
        return f"geweigerd: bucket {name!r} heeft niet de naam {SPIKE_BUCKET_PREFIX}<suffix>"
    return None
