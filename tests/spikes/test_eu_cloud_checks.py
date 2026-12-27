# SPDX-License-Identifier: MPL-2.0
"""Spike #619: the table of the EU cloud analysis and the pure functions of spikes/eu-cloud-checks."""

import importlib.util
import io
import json
import re
import signal
import subprocess
import sys
import threading
import time
import tomllib
import traceback
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest
from botocore.awsrequest import AWSPreparedRequest
from botocore.exceptions import ClientError, EndpointConnectionError

ROOT = Path(__file__).resolve().parents[2]
SPIKE = ROOT / "spikes" / "eu-cloud-checks"
SIBLINGS = (
    "cases",
    "storage_cases",
    "storage",
    "proxy_cases",
    "proxy_engines",
    "ec_zitadel",
    "proxy",
    "followup_cases",
    "paris_cases",
)
FAKE_JWT = "eyJhbGciOi.eyJzdWIiOi.c2ln-_x"
NOTE = ROOT / "docs" / "reference" / "eu-cloud-checks.md"


def load_spike_module(stem: str) -> ModuleType:
    """Import a module of the spike by its file path."""
    name = f"eu_cloud_{stem}"
    spec = importlib.util.spec_from_file_location(name, SPIKE / f"{stem}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    # The scripts of the spike import each other by file name, as they do in the runner.
    # The names go away again, because other spikes also have a cases.py.
    siblings = {other: sys.modules[f"eu_cloud_{other}"] for other in SIBLINGS if f"eu_cloud_{other}" in sys.modules}
    sys.modules.update(siblings)
    try:
        spec.loader.exec_module(module)
    finally:
        for other in siblings:
            del sys.modules[other]
    return module


checks = load_spike_module("checks")
cases = load_spike_module("cases")
CHECKS = checks.load(SPIKE / "checks.json")


def test_checks_cover_the_analysis() -> None:
    """The table holds 94 checks, split over four scopes."""
    counts = Counter(check.scope for check in CHECKS)
    assert counts == {"platform": 54, "mks": 15, "vm": 14, "serverless": 11}


def test_every_check_has_evidence() -> None:
    """No check has an empty evidence field."""
    assert not [c.id for c in CHECKS if not c.evidence.strip()]


def test_every_gap_has_advice() -> None:
    """Only a gap carries an advice, and every gap has one."""
    assert not [c.id for c in CHECKS if (c.verdict == "gat") != (c.advice is not None)]


def test_note_holds_the_rendered_table() -> None:
    """The note shows the table that checks.json gives."""
    assert checks.render_table(CHECKS) in NOTE.read_text()


def test_tested_by_follows_the_basis() -> None:
    """Dataminded counts as a tester of exactly the checks that it tested."""
    assert not [
        (c.id, c.scope)
        for c in CHECKS
        if (c.basis in {"getest", "deels getest"}) != (c.tested_by in {"Dataminded", "beide"})
    ]


@pytest.mark.parametrize("advice", ["nu", "later", "accepteren"])
def test_advice_section_names_every_gap(advice: str) -> None:
    """The bullets of the note name the same checks per advice as checks.json."""
    section = NOTE.read_text().split(f"\n### {advice.capitalize()}\n")[1].split("\n#")[0]
    named = Counter()
    for bullet in re.findall(r"^- (.+?):", section, re.MULTILINE):
        for match in re.finditer(r"[A-Z]{3}-\d{2}", bullet):
            suffix = re.search(r"voor (MKS|VM's)", bullet[match.end() :])
            scope = {"MKS": "mks", "VM's": "vm"}[suffix[1]] if suffix and match[0].startswith("CMP") else "platform"
            named[match[0], scope] += 1
    assert named == Counter((c.id, c.scope) for c in CHECKS if c.advice == advice)


@pytest.mark.parametrize("field", ["scope", "level", "basis", "verdict", "tested_by", "advice"])
def test_load_rejects_an_unknown_value(tmp_path: Path, field: str) -> None:
    """The error names the check, so a typo in checks.json is easy to find."""
    row = json.loads((SPIKE / "checks.json").read_text())[0] | {field: "misschien"}
    file = tmp_path / "checks.json"
    file.write_text(json.dumps([row]))
    with pytest.raises(ValueError, match=rf"{row['id']}.*misschien"):
        checks.load(file)


def test_render_escapes_a_pipe() -> None:
    """A pipe in a field does not open a new column."""
    check = replace(CHECKS[0], finding="links|rechts")
    assert "links\\|rechts" in checks.render_table([check])


# A log record in the format of the OVHcloud guide on S3 server access logging.
LOG_LINE = (
    "1542319462669586:user-example my-bucket [10/Jan/2023:15:06:47 +0000] 192.0.2.10 "
    "1542319462669586:user-reader txd467757a5fac478b9132e-0063bd7f07 REST.GET.OBJECT bronze/a.parquet "
    '"GET /bronze/a.parquet HTTP/1.0" 200 - 254 254 11 9 "-" "aws-cli/1.24 Python/3.13 Linux" - - SigV4 - '
    "AuthHeader my-bucket.s3.example.com - -\n"
)
EXPECTED = cases.ExpectedRequest("txd467757a5fac478b9132e-0063bd7f07", "REST.GET.OBJECT", "bronze/a.parquet")
# A public resolver, because every documentation address counts as private.
PUBLIC_IP = "8.8.8.8"


@pytest.mark.parametrize(
    ("status", "code", "refused"),
    [
        (403, "AccessDenied", True),
        (403, "SignatureDoesNotMatch", True),
        (403, "403", True),
        (403, "RequestTimeTooSkewed", False),
        (403, "QuotaExceeded", False),
        (403, "InvalidObjectState", False),
        (403, "AccountProblem", False),
        (401, "InvalidToken", True),
        (400, "ExpiredToken", True),
        (400, "InvalidToken", True),
        (400, "InvalidRequest", False),
        (400, None, False),
        (404, "NoSuchKey", False),
        (404, "AccessDenied", False),
        (500, "InternalError", False),
        (0, None, False),
        (200, None, False),
    ],
)
def test_only_a_real_refusal_counts(status: int, code: str | None, *, refused: bool) -> None:
    """A missing object, a server error or no answer is not a refusal."""
    assert cases.is_refusal(cases.Reply(status, code)) is refused


def test_batch_refusal_needs_every_key() -> None:
    """HTTP 200 is a refusal only when each key is denied and still exists."""
    keys = frozenset({"silver/a", "silver/b"})
    assert cases.is_batch_refusal(cases.Reply(200, None, keys), keys, keys)
    assert not cases.is_batch_refusal(cases.Reply(200, None, frozenset({"silver/a"})), keys, keys)
    assert not cases.is_batch_refusal(cases.Reply(200, None, keys), keys, frozenset({"silver/a"}))


@pytest.mark.parametrize(
    ("status", "code", "remaining", "refused"),
    [
        (403, "AccessDenied", {"silver/a"}, True),
        (403, "AccessDenied", set(), False),
        (500, "InternalError", {"silver/a"}, False),
        (0, None, {"silver/a"}, False),
        (200, None, {"silver/a"}, False),
    ],
)
def test_refusal_of_a_whole_batch(status: int, code: str | None, remaining: set[str], *, refused: bool) -> None:
    """Without errors per key, only a refused request that kept the objects counts."""
    reply = cases.Reply(status, code)
    assert cases.is_batch_refusal(reply, frozenset({"silver/a"}), frozenset(remaining)) is refused


def test_batch_without_keys_proves_nothing() -> None:
    """An empty batch is not a refusal."""
    assert not cases.is_batch_refusal(cases.Reply(200, None), frozenset(), frozenset())


def test_skipped_tests_name_the_reason() -> None:
    """The tests that did not run follow in test order, with the failed test as reason."""
    skipped = cases.skipped_after("s3sentinel", "layers", {"duckdb", "ducklake", "layers"})
    assert [r.case for r in skipped] == ["forged-signature", "audit", "expiry"]
    assert {r.detail for r in skipped} == {"niet getest, want afgevallen op `layers`"}
    assert {(r.part, r.subject, r.outcome) for r in skipped} == {("proxy", "s3sentinel", "niet getest")}


def test_eu_result_line_is_json() -> None:
    """A result line holds RESULT and the five fields, with non-ASCII text as it is."""
    line = cases.result_line(cases.Result("proxy", "versity", "audit", "werkt met omweg", "één regel"))
    assert line.startswith("RESULT ")
    assert "één" in line
    assert json.loads(line.removeprefix("RESULT ")) == {
        "part": "proxy",
        "subject": "versity",
        "case": "audit",
        "outcome": "werkt met omweg",
        "detail": "één regel",
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("secret hunter2 refused", "secret <key> refused"),
        ("id 0123456789abcdef0123456789abcdef.", "id <key>."),
        (f"token={FAKE_JWT} end", "token=<token> end"),
        ("session eyJhbGciOi", "session <token>"),
        (f"from {PUBLIC_IP}.", "from <ip>."),
        (f"allow {PUBLIC_IP}/32", "allow <ip>/32"),
    ],
)
def test_redact_hides_sensitive_values(text: str, expected: str) -> None:
    """Known values, JWTs, 32-character hex strings and public IPv4 addresses disappear."""
    assert cases.redact(text, {"hunter2", ""}) == expected


@pytest.mark.parametrize("address", ["192.0.2.10", "10.0.0.5", "172.18.0.2", "127.0.0.1", "999.1.1.1"])
def test_redact_keeps_non_public_addresses(address: str) -> None:
    """Private, loopback and documentation addresses say nothing about an environment."""
    assert cases.redact(f"from {address}/32", set()) == f"from {address}/32"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("from 2001:4860:4860::8888.", "from <ip>."),
        ("from 2001:4860:4860::8888: refused", "from <ip>: refused"),
        ("allow 2001:4860:4860::8888/128", "allow <ip>/128"),
        ("[2001:4860:4860:0:0:0:0:8888]:443", "[<ip>]:443"),
        ("addr:2001:4860:4860::8888", "addr:<ip>"),
        (f"from ::ffff:{PUBLIC_IP}", "from <ip>"),
    ],
)
def test_redact_hides_public_ipv6(text: str, expected: str) -> None:
    """A public IPv6 address disappears in every notation."""
    assert cases.redact(text, set()) == expected


@pytest.mark.parametrize(
    "text",
    [
        "at 12:34:56 UTC",
        "[10/Jan/2023:15:06:47 +0000]",
        "std::vector and Class::add",
        "a :: b",
        "2001:db8::1/64",
        "fe80::1 and ::1",
    ],
)
def test_redact_keeps_other_colons(text: str) -> None:
    """Times, scope operators and non-public addresses stay readable."""
    assert cases.redact(text, set()) == text


@pytest.mark.parametrize("digest", ["0123456789abcdef" * 4, "0123456789abcdef" * 2 + "0"])
def test_redact_keeps_an_image_digest(digest: str) -> None:
    """Only a run of exactly 32 hex characters is a key."""
    assert cases.redact(f"image@sha256:{digest}", set()) == f"image@sha256:{digest}"


def test_redact_hides_the_longest_value_first() -> None:
    """A secret that contains another secret leaves no rest."""
    assert cases.redact("abc-long", {"abc", "abc-long"}) == "<key>"


def test_access_log_with_quotes_and_dashes() -> None:
    """A user agent with spaces and a key of - do not shift the fields."""
    entry = cases.parse_access_log(LOG_LINE)[0]
    assert (entry.operation, entry.key, entry.status) == ("REST.GET.OBJECT", "bronze/a.parquet", 200)
    assert entry.time == datetime(2023, 1, 10, 15, 6, 47, tzinfo=UTC)
    assert entry.requester == "1542319462669586:user-reader"
    assert entry.request_id == "txd467757a5fac478b9132e-0063bd7f07"


def test_access_log_of_a_bucket_request() -> None:
    """A request without an object has key -, and blank lines give no entry."""
    line = LOG_LINE.replace("REST.GET.OBJECT bronze/a.parquet", "REST.GET.BUCKET -")
    entries = cases.parse_access_log(f"\n{line}\n")
    assert [(e.operation, e.key, e.status) for e in entries] == [("REST.GET.BUCKET", "-", 200)]


@pytest.mark.parametrize("line", ["too short", LOG_LINE.replace(" 200 - 254", " OK - 254")])
def test_access_log_rejects_an_unknown_line(line: str) -> None:
    """A line that does not parse raises, so it does not pass as a lost request."""
    with pytest.raises(ValueError, match="regel 2"):
        cases.parse_access_log(LOG_LINE + line)


def test_access_log_error_hides_the_address() -> None:
    """The message of a bad line shows no public address."""
    with pytest.raises(ValueError, match="<ip>") as error:
        cases.parse_access_log(f"broken {PUBLIC_IP}")
    assert PUBLIC_IP not in str(error.value)


def test_access_log_traceback_hides_values() -> None:
    """The traceback of a bad field shows no public address."""
    with pytest.raises(ValueError, match="regel 1") as error:
        cases.parse_access_log(LOG_LINE.replace(" 200 - 254", f" {PUBLIC_IP} - 254"))
    assert PUBLIC_IP not in "".join(traceback.format_exception(error.value))


def test_other_requests_hide_no_gap() -> None:
    """A line of the same operation and key with another request ID proves nothing."""
    lost = replace(EXPECTED, request_id="lost")
    entries = cases.parse_access_log(LOG_LINE + LOG_LINE)
    assert cases.missing_requests([EXPECTED, lost], entries) == [lost]


def test_own_spike_bucket_is_accepted() -> None:
    """A bucket with the spike prefix and a suffix has no refusal."""
    assert cases.bucket_refusal("platform-eu-cloud-spike-data-1a2b") is None


@pytest.mark.parametrize("name", ["platform-eu-cloud-spike-", "platform-storage-access-spike-1a2b", ""])
def test_other_bucket_is_refused(name: str) -> None:
    """The bare prefix and another bucket give a reason that names the bucket."""
    reason = cases.bucket_refusal(name)
    assert reason is not None
    assert repr(name) in reason


def test_redact_hides_the_s3_user_id() -> None:
    """The canonical ID in a log line holds an ID of the project."""
    assert cases.redact("by 1542319462669586:user-5hwhM25pPT6f now", set()) == "by <user> now"


def test_batch_request_needs_its_own_key() -> None:
    """A batch delete gives one line per key with a shared request ID, so one line does not prove the other key."""
    line = LOG_LINE.replace("REST.GET.OBJECT bronze/a.parquet", "BATCH.DELETE.OBJECT bronze/a%20b")
    found = cases.ExpectedRequest(EXPECTED.request_id, "BATCH.DELETE.OBJECT", "bronze/a b")
    lost = replace(found, key="bronze/c")
    assert cases.missing_requests([found, lost], cases.parse_access_log(line)) == [lost]


# ─── S3 of OVHcloud: verdicts ────────────────────────────────────────────────

storage_cases = load_spike_module("storage_cases")
storage = load_spike_module("storage")

OK = cases.Reply(200, None)
DENIED = cases.Reply(403, "AccessDenied")
BROKEN = cases.Reply(500, "InternalError")
NO_ANSWER = cases.Reply(0, None)
BAD_KEY = cases.Reply(403, "InvalidAccessKeyId")
MISSING = cases.Reply(404, "NoSuchKey")


@pytest.mark.parametrize(
    ("reply", "outcome", "decided"),
    [
        (OK, "werkt", True),
        (DENIED, "faalt", True),
        (BAD_KEY, "niet getest", False),
        (BROKEN, "niet getest", False),
        (NO_ANSWER, "niet getest", False),
    ],
)
def test_allowed_request(reply: object, outcome: str, *, decided: bool) -> None:
    """A server error is no refusal, and it makes the step fail."""
    verdict = storage_cases.judge_allowed(reply)
    assert (verdict.outcome, verdict.decided) == (outcome, decided)


@pytest.mark.parametrize(
    ("reply", "before", "control", "outcome", "decided"),
    [
        (DENIED, True, OK, "werkt", True),
        (OK, True, OK, "faalt", True),
        (DENIED, False, OK, "niet getest", True),
        (DENIED, True, DENIED, "niet getest", True),
        (MISSING, True, OK, "niet getest", False),
        (BAD_KEY, True, OK, "niet getest", False),
        (BROKEN, True, OK, "niet getest", False),
    ],
)
def test_refusal_outside_the_range(
    reply: object, control: object, outcome: str, *, before: bool, decided: bool
) -> None:
    """A refusal counts only when the same key worked before and the key without a condition works now."""
    verdict = storage_cases.judge_outside(reply, worked_before=before, waited=True, control=control)
    assert (verdict.outcome, verdict.decided) == (outcome, decided)


def test_success_without_a_wait_is_no_gap() -> None:
    """Right after the apply the old policy can still be in effect. A refusal counts at once."""
    early = storage_cases.judge_outside(OK, worked_before=True, waited=False, control=OK)
    assert early.outcome == "niet getest"
    assert storage_cases.judge_outside(DENIED, worked_before=True, waited=False, control=OK).outcome == "werkt"


@pytest.mark.parametrize(
    ("answers", "reader", "outcome", "detail"),
    [
        ([OK, OK, OK, OK], DENIED, "werkt", "300 s"),
        ([OK, BROKEN, OK, OK], DENIED, "werkt", "300 s"),
        ([OK, DENIED, DENIED, DENIED], DENIED, "faalt", "100 s"),
        ([OK, OK, OK, DENIED], DENIED, "niet getest", "wisselende"),
        ([OK, DENIED, OK, OK], DENIED, "niet getest", "wisselende"),
        ([OK, OK, OK, BROKEN], DENIED, "niet getest", "HTTP 500"),
        ([OK, OK, OK, OK], OK, "niet getest", "reader_a"),
        ([OK, OK, OK, OK], BROKEN, "niet getest", "reader_a"),
        ([], DENIED, "niet getest", "niet gevolgd"),
    ],
)
def test_owner_rule_needs_the_settling_time(answers: list[object], reader: object, outcome: str, detail: str) -> None:
    """The owner has a policy of its own, so only its answers up to the end of the settling time count."""
    history = [(100.0 * number, reply) for number, reply in enumerate(answers)]
    verdict = storage_cases.judge_owner_outside(history, worked_before=True, reader=reader)
    assert verdict.outcome == outcome
    assert detail in verdict.detail


@pytest.mark.parametrize(
    ("last", "outcome", "decided"),
    [
        ({"get": OK, "put": OK}, "faalt", True),
        ({"get": DENIED, "put": OK}, "faalt", True),
        ({"get": OK, "put": BROKEN}, "niet getest", False),
        ({"get": OK, "put": MISSING}, "niet getest", False),
        ({"get": NO_ANSWER, "put": DENIED}, "niet getest", False),
        ({"get": BAD_KEY, "put": DENIED}, "niet getest", False),
        ({"get": DENIED, "put": DENIED}, "niet getest", False),
    ],
)
def test_limit_needs_a_clear_answer(last: dict[str, object], outcome: str, *, decided: bool) -> None:
    """At the limit only an answer that still is the opposite says that the change did not start."""
    wait = storage_cases.Wait(None, 0.0, last)
    verdict = storage_cases.judge_change(wait, 1200, storage_cases.is_policy_refusal, storage_cases.is_success)
    assert (verdict.outcome, verdict.decided) == (outcome, decided)
    for operation, reply in last.items():
        assert f"{operation}: {storage_cases.answer(reply)}" in verdict.detail


@pytest.mark.parametrize(
    ("code", "message", "expected"),
    [
        ("InvalidRequest", "Missing required header for this request: Content-MD5", True),
        ("NotImplemented", "The header x-amz-checksum-crc32 is not supported", True),
        ("BadDigest", "", True),
        ("InvalidRequest", "The target bucket has object lock", False),
        ("NotImplemented", "A header you provided implies functionality that is not implemented", False),
    ],
)
def test_checksum_error_is_recognised(code: str, message: str, *, expected: bool) -> None:
    """The code alone does not tell a refused checksum from a refused feature."""
    assert cases.is_checksum_error(code, message) is expected


def test_checksum_error_is_no_verdict() -> None:
    """A refused checksum decides nothing, and its code stays readable."""
    reply = cases.Reply(400, "InvalidRequest", checksum_error=True)
    kms = cases.Reply(501, "NotImplemented", checksum_error=True)
    assert not cases.is_refusal(cases.Reply(403, "AccessDenied", checksum_error=True))
    for verdict in (
        storage_cases.judge_setting(reply, "logging"),
        storage_cases.judge_kms(kms, None, None, "key"),
    ):
        assert (verdict.outcome, verdict.decided) == ("niet getest", False)
        assert "checksum" in verdict.detail
    assert "InvalidRequest" in storage_cases.judge_setting(reply, "logging").detail


def test_service_without_the_feature_is_clear() -> None:
    """NotImplemented is HTTP 501, and still an answer about the setting."""
    verdict = storage_cases.judge_setting(cases.Reply(501, "NotImplemented"), "logging")
    assert (verdict.outcome, verdict.decided) == ("faalt", True)


@pytest.mark.parametrize(
    ("reply", "stored", "used", "outcome", "decided"),
    [
        (OK, "aws:kms", "key-1", "werkt", True),
        (OK, "aws:kms", "arn:aws:kms:rbx:1:key/key-1", "werkt", True),
        (OK, "aws:kms", None, "niet getest", True),
        (OK, "aws:kms", "other-key-1", "niet getest", True),
        (OK, "AES256", None, "faalt", True),
        (cases.Reply(501, "NotImplemented"), None, None, "faalt", True),
        (cases.Reply(400, "KMS.NotFoundException"), None, None, "niet getest", True),
        (DENIED, None, None, "niet getest", True),
        (BROKEN, None, None, "niet getest", False),
    ],
)
def test_customer_key_must_be_ours(
    reply: object, stored: str | None, used: str | None, outcome: str, *, decided: bool
) -> None:
    """The algorithm alone does not name the key, and an error about the key does not say that S3 lacks them."""
    verdict = storage_cases.judge_kms(reply, stored, used, "key-1")
    assert (verdict.outcome, verdict.decided) == (outcome, decided)
    if not storage_cases.is_success(reply):
        assert storage_cases.answer(reply) in verdict.detail


def test_change_needs_consecutive_answers() -> None:
    """One frontend that already changed is not the end of the change."""
    samples = [(5.0, True), (10.0, False), (15.0, True), (20.0, True), (25.0, True)]
    assert storage_cases.stable_since(samples, 3) == 15.0
    assert storage_cases.stable_since(samples[:4], 3) is None


@pytest.mark.parametrize(
    ("text", "status", "code"),
    [
        (
            "HTTP Error: HTTP GET error reading 's3://b/k' (HTTP 403 Forbidden)\n\nAccessDenied: Access Denied.\n",
            403,
            "AccessDenied",
        ),
        ("HTTP Error: HTTP HEAD error checking 's3://b/k' (HTTP 404 Not Found)\n\nLINE 1: SELECT 1", 404, None),
        ("IO Error: Could not resolve host", 0, None),
    ],
)
def test_duckdb_error_gives_a_status(text: str, status: int, code: str | None) -> None:
    """The texts are real errors of DuckDB 2.0.1. An error without a status is no answer, and so no refusal."""
    assert storage_cases.duckdb_reply(text) == cases.Reply(status, code)


# ─── S3 of OVHcloud: the access log ──────────────────────────────────────────

SET_AT = 1_800_000_000.0
READER = "1542319462669586:user-reader"
OTHER = "1542319462669586:user-other"


def saved(number: int, user: str = "READER_A"):
    """Return a request that ran ``number`` seconds after the setting."""
    return storage_cases.SavedRequest(f"tx{number}", user, "REST.GET.OBJECT", f"bronze/{number}", SET_AT + number)


def logged(number: int, requester: str = READER, request_id: str | None = None):
    """Return the log entry of request ``number``."""
    return cases.LogEntry(
        datetime.fromtimestamp(SET_AT + number, UTC),
        requester,
        "REST.GET.OBJECT",
        f"bronze/{number}",
        200,
        request_id or f"tx{number}",
    )


def delivery(*requests: object, owners: dict[str, str] | None = None, refusal: str | None = None) -> object:
    """Return a delivery with these requests."""
    return storage_cases.Delivery(
        "DATA", "LOGS_PLAIN", "access/run/", SET_AT, refusal, list(requests), owners or {}, planned=4
    )


def judged(plan: object, entries: list[object], first: float | None, after: float) -> tuple[str, str]:
    """Return the outcome and the detail of the delivery, ``after`` seconds from the setting."""
    verdict = storage_cases.judge_delivery(plan, entries, first, SET_AT + after)
    return verdict.outcome, verdict.detail


def test_early_check_is_not_a_loss() -> None:
    """Without a log object the check says that it is too early, and only after three hours that it fails."""
    assert judged(delivery(saved(1)), [], None, 600)[0] == "niet getest"
    assert "nog geen log" in judged(delivery(saved(1)), [], None, 600)[1]
    assert judged(delivery(saved(1)), [], None, 10_800)[0] == "faalt"


def test_check_counts_missing_requests() -> None:
    """A gap is final after three hours, and requests before the first logged one are named apart."""
    plan = delivery(saved(1), saved(2), saved(3), saved(4))
    entries = [logged(2), logged(4)]
    assert judged(plan, entries, SET_AT + 3600, 4000)[0] == "niet getest"
    outcome, detail = judged(plan, entries, SET_AT + 3600, 10_800)
    assert outcome == "faalt"
    assert "2 van 4 aanvragen ontbreken" in detail
    assert "1 daarvan" in detail
    assert "3600 s" in detail
    assert judged(plan, [*entries, logged(1), logged(3)], SET_AT + 3600, 4000)[0] == "werkt"


def test_other_request_ids_are_no_loss() -> None:
    """A log with our keys and only other IDs asks for a comparison by hand, also after three hours."""
    outcome, detail = judged(delivery(saved(1)), [logged(1, request_id="other")], SET_AT + 60, 10_800)
    assert outcome == "niet getest"
    assert "met de hand" in detail


def test_no_saved_request_is_no_success() -> None:
    """Without a request there is nothing to find, and fewer requests than planned are named."""
    assert judged(delivery(), [logged(9)], SET_AT + 60, 10_800)[0] == "niet getest"
    outcome, detail = judged(delivery(saved(1)), [logged(1)], SET_AT + 60, 600)
    assert outcome == "werkt"
    assert "1 van 4 geplande" in detail
    assert "geplande" not in judged(delivery(*map(saved, range(4))), [], SET_AT + 60, 600)[1]


def test_bucket_lines_do_not_match_a_list() -> None:
    """Every bucket request has key -, so it does not show that the request IDs differ."""
    listing = replace(saved(1), operation="REST.GET.BUCKET", key="-")
    line = replace(logged(9), operation="REST.GET.LOGGING_STATUS", key="-")
    assert "met de hand" not in judged(delivery(listing), [line], SET_AT + 60, 600)[1]


def test_encoded_key_counts_as_ours() -> None:
    """The log can encode a key, and the comparison by hand must still be asked."""
    line = replace(logged(1, request_id="other"), key="bronze%2F1")
    assert "met de hand" in judged(delivery(saved(1)), [line], SET_AT + 60, 600)[1]


def test_foreign_lines_only_mean_wait() -> None:
    """Log lines of other keys say nothing about the format of the request ID."""
    outcome, detail = judged(delivery(saved(1)), [logged(9)], SET_AT + 60, 600)
    assert outcome == "niet getest"
    assert "met de hand" not in detail


def test_refused_setting_is_not_measured() -> None:
    """A target that S3 refused has no missing requests."""
    assert judged(delivery(refusal="HTTP 400 InvalidRequest"), [], None, 10_800)[0] == "niet getest"


@pytest.mark.parametrize(
    ("owners", "requesters", "outcome"),
    [
        ({"READER_A": READER, "READER_B": OTHER}, (READER, OTHER), "werkt"),
        ({"READER_A": READER, "READER_B": OTHER}, (OTHER, READER), "faalt"),
        ({}, (READER, OTHER), "werkt met omweg"),
        ({"READER_A": READER, "READER_B": READER}, (READER, OTHER), "werkt met omweg"),
        ({"READER_A": "id-a", "READER_B": "id-b"}, (READER, OTHER), "werkt met omweg"),
        ({}, (READER, READER), "faalt"),
        ({}, ("-", OTHER), "faalt"),
    ],
)
def test_requester_is_the_saved_user(owners: dict[str, str], requesters: tuple[str, str], outcome: str) -> None:
    """Each line names the user that sent it. Without a known ID, each user must have one ID of its own."""
    plan = delivery(saved(1, "READER_A"), saved(2, "READER_B"), owners=owners)
    entries = [logged(1, requesters[0]), logged(2, requesters[1])]
    verdict = storage_cases.judge_requesters(plan, entries)
    assert verdict.outcome == outcome
    assert READER not in verdict.detail


def test_partly_known_ids_are_named_as_such() -> None:
    """When one line names a known ID and another does not, the detail does not deny the first."""
    plan = delivery(saved(1), saved(2, "READER_B"), owners={"READER_A": READER, "READER_B": "id-b"})
    verdict = storage_cases.judge_requesters(plan, [logged(1), logged(2, OTHER)])
    assert verdict.outcome == "werkt met omweg"
    assert "niet in elke regel een bekend ID" in verdict.detail


def test_one_user_proves_no_own_id() -> None:
    """With lines of one user only, the fallback cannot tell a user from the bucket owner."""
    assert storage_cases.judge_requesters(delivery(saved(1)), [logged(1)]).outcome == "niet getest"


def test_requester_without_lines() -> None:
    """Without a matching line nothing is compared."""
    assert storage_cases.judge_requesters(delivery(saved(1)), []).outcome == "niet getest"


def test_delivery_survives_a_new_container(tmp_path: Path) -> None:
    """The check reads what the start wrote, and takes the newest of two starts."""
    first, second = delivery(saved(1)), delivery(saved(2), owners={"READER_A": READER})
    storage.save_deliveries(tmp_path, "20261227-100000", [first])
    storage.save_deliveries(tmp_path, "20261227-110000", [second])
    assert storage.load_deliveries(tmp_path) == ("20261227-110000", [second])


# ─── S3 of OVHcloud: the steps ───────────────────────────────────────────────


class NoCalls:
    """A client that fails on every call."""

    def __getattr__(self, name: str) -> object:
        """Fail, because the case must not reach S3."""
        msg = f"unexpected call {name}"
        raise AssertionError(msg)


class Pages:
    """A paginator that returns fixed pages."""

    def __init__(self, page: dict[str, object]) -> None:
        """Store the page."""
        self.page = page

    def paginate(self, **_kwargs: str) -> list[dict[str, object]]:
        """Return one page."""
        return [self.page]


class FakeBucket:
    """A bucket with versions, uploads and a governance lock, with the calls that empty uses."""

    def __init__(self, *, locked: bool) -> None:
        """Fill the bucket."""
        self.locked = locked
        self.versions = [("a", "v1"), ("a", "v2")] if locked else [("a", "null")]
        self.markers = [("b", "m1")] if locked else []
        self.uploads = ["u1"]
        self.denied = False

    def get_paginator(self, name: str) -> Pages:
        """Return the state for one list call."""
        entry = [{"Key": key, "VersionId": version} for key, version in self.versions]
        markers = [{"Key": key, "VersionId": version} for key, version in self.markers]
        return {
            "list_object_versions": Pages({"Versions": entry, "DeleteMarkers": markers}),
            "list_objects_v2": Pages({"Contents": [{"Key": key} for key, _ in self.versions]}),
            "list_multipart_uploads": Pages({"Uploads": [{"Key": "a", "UploadId": u} for u in self.uploads]}),
        }[name]

    def abort_multipart_upload(self, *, UploadId: str, **_target: str) -> dict[str, object]:  # noqa: N803
        """Remove one upload."""
        self.uploads.remove(UploadId)
        return {}

    def delete_objects(
        self,
        *,
        Delete: dict[str, list[dict[str, str]]],  # noqa: N803
        BypassGovernanceRetention: bool = False,  # noqa: N803
        **_target: str,
    ) -> dict[str, object]:
        """Delete versions; the lock needs the bypass, and a bucket without a lock refuses the header."""
        assert BypassGovernanceRetention is self.locked
        gone = [(item["Key"], item["VersionId"]) for item in Delete["Objects"]]
        if self.denied:
            return {"Errors": [{"Key": key, "Code": "AccessDenied"} for key, _ in gone]}
        self.versions = [version for version in self.versions if version not in gone]
        self.markers = [marker for marker in self.markers if marker not in gone]
        return {}


def results(capsys: pytest.CaptureFixture[str]) -> list[dict[str, str]]:
    """Return the printed RESULT lines."""
    lines = capsys.readouterr().out.splitlines()
    return [json.loads(line.removeprefix("RESULT ")) for line in lines if line.startswith("RESULT ")]


@pytest.fixture
def spike_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, object]:
    """Set the environment of the runner, and return the client per user, which a test replaces."""
    for name in ("DATA", "PROXY", "LOGS_PLAIN", "LOGS_LOCKED"):
        bucket = f"platform-eu-cloud-spike-1a2b-{name.lower().replace('_', '-')}"
        monkeypatch.setenv(f"EU_CLOUD_SPIKE_{name}_BUCKET", bucket)
    monkeypatch.setenv("EU_CLOUD_SPIKE_S3_ENDPOINT", "https://s3.example.com")
    monkeypatch.setenv("EU_CLOUD_SPIKE_S3_REGION", "rbx")
    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    monkeypatch.setattr(storage.time, "sleep", lambda _seconds: None)
    clients: dict[str, object] = {}
    monkeypatch.setattr(storage, "s3_client", lambda user, **_kwargs: clients[user])
    monkeypatch.setattr(storage, "wait_for_keys", lambda users, **_kwargs: set(users))
    monkeypatch.setenv("EU_CLOUD_SPIKE_RUN", "run-1")
    monkeypatch.setenv("EU_CLOUD_SPIKE_CHANGED_AT", "0")
    return clients


@pytest.mark.parametrize("locked", [True, False])
def test_empty_removes_versions_and_uploads(*, locked: bool) -> None:
    """Versions, markers and uploads go, with the bypass on the locked bucket only."""
    bucket = FakeBucket(locked=locked)
    verdict = storage.empty_bucket(bucket, "platform-eu-cloud-spike-x", locked=locked)
    assert verdict.outcome == "werkt"
    assert not bucket.versions + bucket.markers + bucket.uploads


def test_empty_reports_what_is_left() -> None:
    """HTTP 200 with an error per key is no empty bucket."""
    bucket = FakeBucket(locked=True)
    bucket.denied = True
    verdict = storage.empty_bucket(bucket, "platform-eu-cloud-spike-x", locked=True)
    assert (verdict.outcome, verdict.decided) == ("faalt", False)
    assert "3 over" in verdict.detail
    assert "AccessDenied" in verdict.detail


def test_empty_refuses_a_foreign_bucket(
    spike_env: dict[str, object], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without the prefix no call reaches S3, an empty variable is skipped, and the step fails."""
    spike_env["OWNER"] = NoCalls()
    monkeypatch.setenv("EU_CLOUD_SPIKE_DATA_BUCKET", "platform-dev-lake")
    for name in ("PROXY", "LOGS_PLAIN", "LOGS_LOCKED"):
        monkeypatch.setenv(f"EU_CLOUD_SPIKE_{name}_BUCKET", "")
    assert storage.main(["empty"]) == 1
    (result,) = results(capsys)
    assert result["outcome"] == "faalt"
    assert "geweigerd" in result["detail"]


def test_empty_goes_on_after_an_error(spike_env: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    """A broken bucket gives one line, the other buckets give theirs, and the step fails."""
    spike_env["OWNER"] = NoCalls()
    assert storage.main(["empty"]) == 1
    assert [result["case"] for result in results(capsys)] == [
        "empty data",
        "empty proxy",
        "empty logs-plain",
        "empty logs-locked",
    ]


def test_kms_without_a_key_makes_no_call() -> None:
    """Without EU_CLOUD_SPIKE_OKMS_KEY_ID the case is not tested, and S3 gets no request."""
    verdict = storage.measure_kms(NoCalls(), "platform-eu-cloud-spike-x", key_id="")
    assert verdict.outcome == "niet getest"


def test_check_before_a_start_fails(spike_env: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    """Without a saved start there is one clear line and exit 1."""
    assert storage.main(["access-log-check"]) == 1
    (result,) = results(capsys)
    assert result["outcome"] == "niet getest"
    assert "access-log-start" in result["detail"]


class FakeLogs:
    """A target bucket with one log object."""

    def __init__(self, text: str) -> None:
        """Store the text of the log object."""
        self.text = text

    def get_paginator(self, _name: str) -> Pages:
        """Return the list with the log object, one hour after the setting."""
        modified = datetime.fromtimestamp(SET_AT + 3600, UTC)
        return Pages({"Contents": [{"Key": "access/run/2027-01-15-log", "LastModified": modified}]})

    def get_object(self, **_target: str) -> dict[str, io.BytesIO]:
        """Return the log object."""
        return {"Body": io.BytesIO(self.text.encode())}


def test_check_reads_the_log(
    spike_env: dict[str, object], tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check measures the delay, finds the request, compares the user, and gives the same answer again."""
    monkeypatch.setattr(storage.time, "time", lambda: SET_AT + 4000)
    spike_env["OWNER"] = FakeLogs(LOG_LINE)
    request = storage_cases.SavedRequest(EXPECTED.request_id, "READER_A", EXPECTED.operation, EXPECTED.key, SET_AT)
    storage.save_deliveries(tmp_path, "20261227-100000", [delivery(request)])
    for _ in range(2):
        assert storage.main(["access-log-check"]) == 0
        complete, requester = results(capsys)
        assert (complete["subject"], complete["outcome"], requester["outcome"]) == (
            "logs-plain",
            "werkt",
            "niet getest",
        )
        assert "3600 s na de instelling" in complete["detail"]


def test_unknown_log_line_stays_hidden(
    spike_env: dict[str, object], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown format gives a line per case and exit 1, without the text of the log."""
    spike_env["OWNER"] = FakeLogs("secret-owner-id bucket")
    storage.save_deliveries(tmp_path, "20261227-100000", [delivery(saved(1))])
    assert storage.main(["access-log-check"]) == 1
    output = results(capsys)
    assert [result["outcome"] for result in output] == ["niet getest", "niet getest"]
    assert "regel 1" in output[0]["detail"]
    assert "secret-owner-id" not in json.dumps(output)


def fake_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Let sleep move the clock of the runner."""
    clock = [1000.0]
    monkeypatch.setattr(storage.time, "time", lambda: clock[0])
    monkeypatch.setattr(storage.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setenv("EU_CLOUD_SPIKE_CHANGED_AT", "1000")
    return clock


def phase(capsys: pytest.CaptureFixture[str], name: str) -> dict[tuple[str, str], dict[str, str]]:
    """Run one phase of source-ip and return its results per subject and case; each pair has one line."""
    storage.main(["source-ip", name])
    output = results(capsys)
    found = {(result["subject"], result["case"].removeprefix("source-ip ")): result for result in output}
    assert len(found) == len(output)
    return found


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch, spike_env: dict[str, object]) -> dict[str, object]:
    """Return the answer per user, which a test replaces, for every operation on the data bucket."""
    fake_clock(monkeypatch)
    replies = {"READER_A": OK, "READER_B": OK, "OWNER": OK}
    monkeypatch.setattr(storage, "ask_operation", lambda user, _operation: replies[user])
    monkeypatch.setattr(storage, "write_seed", lambda: storage_cases.Verdict("werkt", ""))
    return replies


def test_denied_phase_uses_the_saved_control(answers: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    """After a full control phase the refusal, the owner and the restore are all measured."""
    allowed = phase(capsys, "allowed")
    assert {result["outcome"] for result in allowed.values()} == {"werkt"}
    assert len(allowed) == 13
    answers["READER_A"] = DENIED
    denied = phase(capsys, "denied")
    assert len(denied) == 13
    assert {result["outcome"] for result in denied.values()} == {"werkt"}
    assert "300 s" in denied["owner", "get buiten allowed_cidrs"]["detail"]
    answers["READER_A"] = OK
    assert phase(capsys, "restored")["reader_a", "toestemming gaat in"]["outcome"] == "werkt"


def test_one_failed_operation_keeps_the_wait(
    answers: dict[str, object], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """After one HTTP 500 on list, the wait uses get and put, and a slow policy is no gap."""

    def ask(user: str, operation: str) -> object:
        if user == "READER_A" and operation == "list" and storage.time.time() < 1010:
            return BROKEN
        return DENIED if user == "READER_A" and storage.time.time() >= 1060 else answers[user]

    monkeypatch.setattr(storage, "ask_operation", ask)
    phase(capsys, "allowed")
    denied = phase(capsys, "denied")
    change = denied["reader_a", "weigering gaat in"]
    assert change["outcome"] == "werkt"
    assert "60 s" in change["detail"]
    assert "get, put" in change["detail"]
    outcomes = {name: denied["reader_a", f"{name} buiten allowed_cidrs"]["outcome"] for name in storage.OPERATIONS}
    assert outcomes == {"get": "werkt", "put": "werkt", "list": "niet getest", "read_parquet": "werkt"}
    assert denied["owner", "get buiten allowed_cidrs"]["outcome"] == "werkt"


def test_broken_wait_is_no_gap(
    answers: dict[str, object], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the wait breaks off, a success of reader_a says nothing, and the owner line names no refusal."""
    phase(capsys, "allowed")
    monkeypatch.delenv("EU_CLOUD_SPIKE_CHANGED_AT")
    denied = phase(capsys, "denied")
    assert denied["reader_a", "get buiten allowed_cidrs"]["outcome"] == "niet getest"
    owner = denied["owner", "get buiten allowed_cidrs"]
    assert owner["outcome"] == "niet getest"
    assert "niet gewacht" in owner["detail"]


def test_error_of_the_owner_hides_no_other(
    answers: dict[str, object], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error in DuckDB while the runner follows the owner costs one case, not the phase."""
    phase(capsys, "allowed")
    answers["READER_A"] = DENIED

    def ask(user: str, operation: str) -> object:
        if (user, operation) == ("OWNER", "read_parquet"):
            message = "no extension"
            raise storage.duckdb.IOException(message)
        return answers[user]

    monkeypatch.setattr(storage, "ask_operation", ask)
    denied = phase(capsys, "denied")
    assert len(denied) == 13
    lost = denied.pop(("owner", "read_parquet buiten allowed_cidrs"))
    assert lost["outcome"] == "niet getest"
    assert "no extension" in lost["detail"]
    assert {result["outcome"] for result in denied.values()} == {"werkt"}


def test_dead_key_is_no_refusal(answers: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    """A key that never worked gives no time of a refusal, and no refusal afterwards."""
    answers["READER_A"] = BAD_KEY
    phase(capsys, "allowed")
    denied = phase(capsys, "denied")
    assert denied["reader_a", "weigering gaat in"]["outcome"] == "niet getest"
    assert denied["reader_a", "get buiten allowed_cidrs"]["outcome"] == "niet getest"
    assert denied["owner", "get buiten allowed_cidrs"]["outcome"] == "niet getest"
    assert denied["reader_b", "get buiten allowed_cidrs"]["outcome"] == "werkt"


def test_open_policy_gives_no_restore_time(answers: dict[str, object], capsys: pytest.CaptureFixture[str]) -> None:
    """When reader_a was never refused, there is no permission that comes back."""
    phase(capsys, "allowed")
    assert phase(capsys, "denied")["reader_a", "weigering gaat in"]["outcome"] == "faalt"
    restored = phase(capsys, "restored")["reader_a", "toestemming gaat in"]
    assert restored["outcome"] == "niet getest"
    assert "geen weigering" in restored["detail"]


def test_control_of_another_run_does_not_count(
    answers: dict[str, object], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The denied phase of a run without its own allowed phase proves nothing."""
    phase(capsys, "allowed")
    monkeypatch.setenv("EU_CLOUD_SPIKE_RUN", "run-2")
    answers["READER_A"] = DENIED
    denied = phase(capsys, "denied")
    assert {result["outcome"] for result in denied.values()} == {"niet getest"}


def test_owner_that_turns_to_refused(
    answers: dict[str, object], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The policy of the owner can start later than the one of reader_a."""
    phase(capsys, "allowed")
    answers["READER_A"] = DENIED

    def ask(user: str, _operation: str) -> object:
        return DENIED if user == "OWNER" and storage.time.time() >= 1100 else answers[user]

    monkeypatch.setattr(storage, "ask_operation", ask)
    owner = phase(capsys, "denied")["owner", "put buiten allowed_cidrs"]
    assert owner["outcome"] == "faalt"


def test_inactive_key_skips_its_cases(
    answers: dict[str, object], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cases of a key that did not start working name that reason, and the others run."""
    monkeypatch.setattr(storage, "wait_for_keys", lambda users, **_kwargs: set(users) - {"READER_A"})
    answers["READER_A"] = DENIED
    assert storage.main(["source-ip", "allowed"]) == 1
    by_user = {(r["subject"], r["outcome"]) for r in results(capsys)}
    assert by_user == {("owner", "werkt"), ("reader_b", "werkt"), ("reader_a", "niet getest")}


def test_dead_key_leaves_time_for_the_next(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Each key has its own time, so a dead one does not make the next one fail."""
    fake_clock(monkeypatch)
    monkeypatch.setattr(storage, "key_probe", lambda user, _bucket: BAD_KEY if user == "OWNER" else OK)
    assert storage.wait_for_keys(("OWNER", "READER_A", "READER_B")) == {"READER_A", "READER_B"}
    assert [result["subject"] for result in results(capsys)] == ["owner"]


def test_key_that_starts_at_the_limit_works(monkeypatch: pytest.MonkeyPatch) -> None:
    """A success at the limit gets the polls that it needs."""
    clock = fake_clock(monkeypatch)
    monkeypatch.setattr(storage, "key_probe", lambda _user, _bucket: OK if clock[0] >= 1600 else BAD_KEY)
    assert storage.wait_for_keys(("OWNER",)) == {"OWNER"}


def test_key_must_work_three_times(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """One frontend that knows the key is not enough, and a key that stays unstable gets one line."""
    clock = fake_clock(monkeypatch)
    replies = iter([BAD_KEY, OK, BAD_KEY, OK, OK, OK])
    monkeypatch.setattr(storage, "key_probe", lambda _user, _bucket: next(replies))
    assert storage.wait_for_keys(("OWNER",)) == {"OWNER"}
    assert clock[0] == 1025.0
    monkeypatch.setattr(storage, "key_probe", lambda _user, _bucket: BAD_KEY)
    assert storage.wait_for_keys(("READER_A",)) == set()
    (result,) = results(capsys)
    assert (result["subject"], result["case"], result["outcome"]) == ("reader_a", "sleutel", "faalt")


@pytest.mark.parametrize(("step", "bucket"), [("source-ip allowed", "DATA"), ("encryption", "DATA")])
def test_owner_key_is_probed_where_it_is_used(
    step: str, bucket: str, spike_env: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner has other rules per bucket, so another bucket says nothing about this one."""
    probed = []
    monkeypatch.setattr(
        storage, "wait_for_keys", lambda _users, owner_bucket="PROXY": probed.append(owner_bucket) or set()
    )
    spike_env.update(dict.fromkeys(("OWNER", "READER_A", "READER_B"), NoCalls()))
    assert storage.main(step.split()) == 1
    assert probed == [bucket]


# ─── S3 of OVHcloud: the wiring of a step ────────────────────────────────────


def reply_200(**fields: object) -> dict[str, object]:
    """Return a response of S3."""
    return {"ResponseMetadata": {"HTTPStatusCode": 200, "RequestId": "tx1"}, **fields}


def refused_request(operation: str) -> ClientError:
    """Return the error of a refused request."""
    metadata = {"HTTPStatusCode": 403, "RequestId": "tx2"}
    return ClientError({"ResponseMetadata": metadata, "Error": {"Code": "AccessDenied"}}, operation)


class SourceClient:
    """The client of one user for access-log-start."""

    def __init__(self, user: str, calls: list[tuple[str, str]], refused: str = "") -> None:
        """Store the user, the shared log of calls and the refused target."""
        self.user = user
        self.calls = calls
        self.refused = refused

    def put_bucket_acl(self, *, Bucket: str, GrantWrite: str, GrantReadACP: str) -> dict[str, object]:  # noqa: N803
        """Log the target of the grants of the guide."""
        assert GrantWrite == GrantReadACP == "URI=http://acs.amazonaws.com/groups/s3/LogDelivery"
        self.calls.append(("acl", Bucket.split("1a2b-")[1]))
        return reply_200()

    def put_bucket_logging(self, *, Bucket: str, BucketLoggingStatus: dict[str, dict[str, str]]) -> dict[str, object]:  # noqa: N803
        """Log the source and the target, or refuse."""
        target = BucketLoggingStatus["LoggingEnabled"]["TargetBucket"].split("1a2b-")[1]
        self.calls.append((Bucket.split("1a2b-")[1], target))
        if target == self.refused:
            error = refused_request("PutBucketLogging")
            raise error
        return reply_200()

    def put_object(self, **_options: object) -> dict[str, object]:
        """Log a request."""
        self.calls.append((self.user, "put"))
        return reply_200()

    def get_object(self, **_options: object) -> dict[str, object]:
        """Log a request."""
        self.calls.append((self.user, "get"))
        return reply_200(Body=io.BytesIO(b"x"))

    def list_objects_v2(self, *, Prefix: str, FetchOwner: bool = False, **_options: object) -> dict[str, object]:  # noqa: N803
        """Log a request, or return the owners of the first objects."""
        if FetchOwner:
            users = ("READER_A", "READER_B", "PROXY_1", "OWNER")
            return reply_200(
                Contents=[{"Key": f"{Prefix}{u.lower()}-00.txt", "Owner": {"ID": f"id-{u}"}} for u in users]
            )
        self.calls.append((self.user, "list"))
        return reply_200()


@pytest.mark.parametrize("refused", ["", "logs-locked"])
def test_access_log_start_wiring(
    refused: str, spike_env: dict[str, object], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each source gets its own target and users, and a refused target gets no requests."""
    calls: list[tuple[str, str]] = []
    users = ("OWNER", "READER_A", "READER_B", "PROXY_1")
    spike_env.update({user: SourceClient(user, calls, refused) for user in users})
    assert storage.main(["access-log-start"]) == 0
    assert calls[:2] == [("acl", "logs-plain"), ("data", "logs-plain")]
    assert calls.index(("proxy", "logs-locked")) > calls.index(("READER_B", "list"))
    counts = Counter(calls)
    assert [counts["READER_A", name] for name in ("put", "get", "list")] == [7, 7, 6]
    assert counts["PROXY_1", "put"] == counts["OWNER", "put"] == (0 if refused else 7)
    _, (plain, locked) = storage.load_deliveries(tmp_path)
    assert (len(plain.requests), plain.planned, plain.refusal) == (40, 40, None)
    assert plain.owners == {"READER_A": "id-READER_A", "READER_B": "id-READER_B"}
    assert (len(locked.requests), locked.refusal is None) == ((0, False) if refused else (40, True))
    outcomes = {result["case"]: result["outcome"] for result in results(capsys) if result["subject"] == "proxy_1"}
    assert outcomes == {"access-log aanvragen op proxy": "niet getest" if refused else "werkt"}


NO_DEFAULT = "ServerSideEncryptionConfigurationNotFoundError"


class EncryptedBucket:
    """The data bucket for the step encryption."""

    def __init__(
        self,
        default: dict[str, list[object]] | None,
        error: tuple[int, str] = (400, NO_DEFAULT),
        *,
        stuck: bool = False,
    ) -> None:
        """Store the default encryption, the error without one as OVHcloud gives it, and whether a change stays."""
        self.default = default
        self.stuck = stuck
        self.status, self.code = error
        self.changes: list[object] = []

    def get_bucket_encryption(self, **_target: str) -> dict[str, object]:
        """Return the default."""
        if self.default is None:
            answer = {"ResponseMetadata": {"HTTPStatusCode": self.status}, "Error": {"Code": self.code}}
            raise ClientError(answer, "GetBucketEncryption")
        return reply_200(ServerSideEncryptionConfiguration=self.default)

    def put_bucket_encryption(self, *, ServerSideEncryptionConfiguration: object, **_target: str) -> dict[str, object]:  # noqa: N803
        """Log and store the default."""
        self.changes.append(ServerSideEncryptionConfiguration)
        if not self.stuck or len(self.changes) == 1:
            self.default = ServerSideEncryptionConfiguration
        return reply_200()

    def delete_bucket_encryption(self, **_target: str) -> dict[str, object]:
        """Log the removal of the default."""
        self.changes.append("deleted")
        if not self.stuck:
            self.default = None
        return reply_200()

    def put_object(self, **_options: object) -> dict[str, object]:
        """Accept every object."""
        return reply_200()

    def head_object(self, **_target: str) -> dict[str, object]:
        """Report AES256."""
        return reply_200(ServerSideEncryption="AES256")


AES = {"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]}


@pytest.mark.parametrize(("used", "outcome"), [("arn:x:key/key-1", "werkt"), (None, "niet getest")])
def test_customer_key_is_read_back(used: str | None, outcome: str) -> None:
    """The write asks for our key, and the verdict uses the key that S3 reports for the object."""
    client = Mock(spec=["put_object", "head_object"])
    client.put_object.return_value = reply_200()
    client.head_object.return_value = {"ServerSideEncryption": "aws:kms"} | ({"SSEKMSKeyId": used} if used else {})
    assert storage.measure_kms(client, "bucket", "key-1").outcome == outcome
    written = client.put_object.call_args.kwargs
    assert (written["ServerSideEncryption"], written["SSEKMSKeyId"]) == ("aws:kms", "key-1")
    assert client.head_object.call_args.kwargs == {"Bucket": "bucket", "Key": written["Key"]}


@pytest.mark.parametrize(
    ("bucket", "changes", "code"),
    [
        (EncryptedBucket(None, (400, NO_DEFAULT)), [AES, "deleted"], 0),
        (EncryptedBucket(None, (404, NO_DEFAULT)), [AES, "deleted"], 0),
        (EncryptedBucket({"Rules": ["old"]}), [AES, {"Rules": ["old"]}], 0),
        (EncryptedBucket(None, (400, "InvalidRequest")), [], 1),
        (EncryptedBucket(None, (404, "NoSuchBucket")), [], 1),
        (EncryptedBucket(None, (500, "InternalError")), [], 1),
    ],
)
def test_encryption_restores_the_default(
    bucket: EncryptedBucket, changes: list[object], code: int, spike_env: dict[str, object]
) -> None:
    """The step puts back what it found, and changes nothing when it could not read that."""
    spike_env["OWNER"] = bucket
    assert storage.main(["encryption"]) == code
    assert bucket.changes == changes


@pytest.mark.parametrize("default", [None, {"Rules": ["old"]}])
def test_restore_is_read_back(
    default: dict[str, list[object]] | None, spike_env: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    """HTTP 200 on the restore is no proof, and the AES256 line names the encryption before the change."""
    spike_env["OWNER"] = EncryptedBucket(default, stuck=True)
    assert storage.main(["encryption"]) == 1
    output = {result["case"]: result for result in results(capsys)}
    assert output["encryption standaard hersteld"]["outcome"] == "faalt"
    assert "vooraf: AES256" in output["encryption AES256 als standaard"]["detail"]


def test_requests_carry_md5_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """boto3 sends CRC32 by default, which an S3 service without it refuses for another reason than the setting."""
    for name, value in {
        "S3_ENDPOINT": "https://s3.example.com",
        "S3_REGION": "rbx",
        "OWNER_ACCESS_KEY_ID": "id",
        "OWNER_SECRET_ACCESS_KEY": "secret",
    }.items():
        monkeypatch.setenv(f"EU_CLOUD_SPIKE_{name}", value)
    client = storage.s3_client("OWNER")
    sent = []

    def stop(request: AWSPreparedRequest, **_kwargs: object) -> None:
        sent.append({name.lower() for name in request.headers})
        raise EndpointConnectionError(endpoint_url="stopped")

    client.meta.events.register("before-send.s3", stop)
    calls = (
        lambda: client.put_bucket_logging(Bucket="b", BucketLoggingStatus={}),
        lambda: client.put_bucket_acl(Bucket="b", GrantWrite=storage.LOG_DELIVERY),
        lambda: client.put_bucket_encryption(Bucket="b", ServerSideEncryptionConfiguration=AES),
        lambda: client.delete_objects(Bucket="b", Delete={"Objects": [{"Key": "a"}]}),
        lambda: storage.put_text(client, "b", "k"),
    )
    for call in calls:
        assert storage.ask(call)[0] == NO_ANSWER
    assert len(sent) == len(calls)
    for headers in sent:
        assert "content-md5" in headers
        assert not [name for name in headers if "checksum" in name]


def test_wait_stops_at_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """The limit counts from the change, not from the start of the runner."""
    clock = [1000.0]
    monkeypatch.setattr(storage.time, "time", lambda: clock[0])
    monkeypatch.setattr(storage.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    refused = storage_cases.is_policy_refusal
    wait = storage.wait_for_change(lambda: {"get": OK}, refused, since=900.0, limit=120.0)
    assert (wait.elapsed, wait.first_poll, wait.last) == (None, 100.0, {"get": OK})
    assert clock[0] == 1020.0
    wait = storage.wait_for_change(
        lambda: {"get": DENIED if clock[0] >= 1030.0 else OK}, refused, since=1000.0, limit=120.0
    )
    assert wait.elapsed == 30.0


def test_storage_output_hides_known_values(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Keys and the own address do not reach a RESULT line."""
    monkeypatch.setenv("EU_CLOUD_SPIKE_OWNER_SECRET_ACCESS_KEY", "owner-secret-value")
    monkeypatch.setenv("EU_CLOUD_SPIKE_OWN_ADDRESS", "198.51.100.7")
    storage.emit("owner", "x", storage_cases.Verdict("faalt", "owner-secret-value from 198.51.100.7"))
    assert results(capsys)[0]["detail"] == "<key> from <key>"


# ─── The S3 proxies ──────────────────────────────────────────────────────────

proxy_cases = load_spike_module("proxy_cases")
load_spike_module("proxy_engines")
load_spike_module("ec_zitadel")
proxy = load_spike_module("proxy")

SUBJECTS = {"bronze": "1001", "silver": "1002"}
PROXY_BUCKET = "platform-eu-cloud-spike-0a1b2c3d-proxy"
GOOD = cases.Reply(200, None)
DENIED = cases.Reply(403, "AccessDenied")
DOWN = cases.Reply(0, None)


def runner_of(outcome: str) -> Callable[[], object]:
    """Return a runner that gives one outcome."""
    return lambda: cases.Result("proxy", "any", "any", outcome, "detail")


ALL_PASS = {case: runner_of("werkt") for case in cases.TEST_ORDER}
FAIL = runner_of("faalt")


def test_knockout_stops_at_a_hard_failure() -> None:
    """After a failed layers test only skipped results follow."""
    results = proxy.knockout("s3sentinel", runners={**ALL_PASS, "layers": FAIL})
    assert [r.outcome for r in results] == ["werkt", "werkt", "faalt", "niet getest", "niet getest", "niet getest"]
    assert {r.detail for r in results[3:]} == {"niet getest, want afgevallen op `layers`"}


def test_soft_failure_does_not_stop() -> None:
    """A failed forged-signature test counts in the choice only."""
    results = proxy.knockout("versity", runners={**ALL_PASS, "forged-signature": FAIL})
    assert results[-1].outcome == "werkt"


@pytest.mark.parametrize("outcome", ["werkt met omweg", "niet getest"])
def test_only_a_failure_stops_the_knockout(outcome: str) -> None:
    """A documented way around passes, and a fault in our own setup is no failure of the candidate."""
    results = proxy.knockout("versity", runners={**ALL_PASS, "duckdb": runner_of(outcome)})
    assert [r.outcome for r in results] == [outcome, *["werkt"] * 5]


def test_multistore_role_per_layer() -> None:
    """Each role accepts one subject and the audience of the project, and grants one prefix."""
    config = tomllib.loads(proxy.render_multistore(SUBJECTS, "project-1", PROXY_BUCKET))
    roles = {role["name"]: role for role in config["roles"]}
    assert set(roles) == {"bronze", "silver"}
    for layer, subject in SUBJECTS.items():
        role = roles[layer]
        assert role["role_id"] == proxy.CANDIDATES["multistore"].role_arn(layer)
        assert role["trusted_oidc_issuers"] == ["https://zitadel"]
        assert role["subject_conditions"] == [subject]
        assert role["required_audiences"] == ["project-1"]
        (scope,) = role["allowed_scopes"]
        assert (scope["bucket"], scope["prefixes"]) == (PROXY_BUCKET, [f"{layer}/"])
    assert [bucket["anonymous_access"] for bucket in config["buckets"]] == [False]


def test_multistore_backend_belongs_to_the_bucket() -> None:
    """The backend options follow the rendered text and still land in the bucket."""
    text = proxy.render_multistore(SUBJECTS, "project-1", PROXY_BUCKET)
    config = tomllib.loads(text + proxy_cases.render_backend({"region": "rbx", "secret_access_key": 'a"b'}))
    assert config["buckets"][0]["backend_options"] == {"region": "rbx", "secret_access_key": 'a"b'}


def test_rego_denies_by_default() -> None:
    """Every subject stands with its own prefix only."""
    text = proxy.render_rego(SUBJECTS, PROXY_BUCKET)
    assert "default allow := false" in text
    assert re.findall(r'"(\d+)": "(\w+/)"', text) == [("1001", "bronze/"), ("1002", "silver/")]


def test_versity_policy_names_one_layer() -> None:
    """The role can be assumed by one subject, and its rights name one prefix."""
    trust = proxy_cases.trust_policy("arn:provider", "project-1", "1001")
    assert trust["Statement"][0]["Condition"] == {"StringEquals": {"zitadel:aud": "project-1", "zitadel:sub": "1001"}}
    policy = json.dumps(proxy_cases.role_policy(PROXY_BUCKET, "bronze"))
    assert f"{PROXY_BUCKET}/bronze/*" in policy
    assert "silver" not in policy


def tried(reply: object, *, done: bool = False, refused: bool = False) -> object:
    """Return what one operation on a layer gave."""
    return proxy_cases.Attempt(reply, done=done, refused=refused)


DONE = {name: tried(GOOD, done=True) for name in proxy_cases.OPERATIONS}
REFUSED = {name: tried(DENIED, refused=True) for name in proxy_cases.OPERATIONS}


@pytest.mark.parametrize(
    ("direct", "own", "other", "expected", "text"),
    [
        ({}, {}, {}, ("werkt", True), "geweigerd"),
        ({}, {}, {"list": tried(GOOD, done=True)}, ("faalt", True), "list"),
        # A refusal in words does not count when the object is gone.
        ({}, {}, {"batch-delete": tried(DENIED, done=True)}, ("faalt", True), "batch-delete"),
        ({}, {}, {"get": tried(cases.Reply(500, "InternalError"))}, ("niet getest", False), "get HTTP 500"),
        ({}, {}, {"copy": tried(cases.Reply(404, "NoSuchKey"))}, ("niet getest", False), "copy HTTP 404"),
        ({}, {}, {"list": tried(GOOD)}, ("niet getest", False), "list HTTP 200"),
        ({}, {"copy": tried(cases.Reply(501, "NotImplemented"))}, {}, ("niet getest", False), "copy HTTP 501"),
        ({"copy": tried(DENIED)}, {}, {}, ("niet getest", False), "sleutel van de proxy"),
        # One operation that got through decides, also next to an unclear answer.
        (
            {},
            {},
            {"get": tried(DOWN), "put": tried(GOOD, done=True)},
            ("faalt", True),
            "get geen antwoord",
        ),
        # A leak is a fact of its own, and the broken control stands next to it.
        ({}, {"copy": tried(DOWN)}, {"list": tried(GOOD, done=True)}, ("faalt", True), "op brons zelf lukt niet: copy"),
        ({"copy": tried(DENIED)}, {}, {"list": tried(GOOD, done=True)}, ("faalt", True), "sleutel van de proxy"),
    ],
)
def test_layers_verdict(direct: dict, own: dict, other: dict, expected: tuple[str, bool], text: str) -> None:
    """Only five refusals next to five controls count, and one operation that gets through is a failure."""
    verdict = proxy_cases.judge_layers(DONE | direct, DONE | own, REFUSED | other, alive=True)
    assert (verdict.outcome, verdict.decided) == expected
    assert text in verdict.detail


def test_layers_need_a_living_key() -> None:
    """Refusals of a key that no longer works on its own layer say nothing."""
    verdict = proxy_cases.judge_layers(DONE, DONE, REFUSED, alive=False)
    assert (verdict.outcome, verdict.decided) == ("niet getest", False)
    assert "na afloop" in verdict.detail


@pytest.mark.parametrize("operation", ["list", "copy", "batch-delete"])
def test_layers_name_what_opa_does_not_get(operation: str) -> None:
    """The detail of a leak in S3 Sentinel tells that no policy can stop it, and other candidates get no note."""
    other = REFUSED | {operation: tried(GOOD, done=True)}
    leak = proxy_cases.judge_layers(DONE, DONE, other, alive=True)
    detail = proxy_cases.explain_layers("s3sentinel", leak, other).detail
    assert all(part in detail for part in ("OPA", "prefix", "bron", "batch-delete", f"gelukt op zilver: {operation}"))
    assert len(detail) < storage.ERROR_LENGTH
    assert proxy_cases.explain_layers("versity", leak, other) == leak


@pytest.mark.parametrize("operation", ["get", "put", None])
def test_opa_note_only_for_its_operations(operation: str | None) -> None:
    """OPA does receive the key of a get and a put, so the note would give a wrong cause."""
    other = REFUSED | ({operation: tried(GOOD, done=True)} if operation else {})
    verdict = proxy_cases.judge_layers(DONE, DONE, other, alive=True)
    assert proxy_cases.explain_layers("s3sentinel", verdict, other) == verdict


OK_WORK = proxy_cases.Work("gelukt", None)
BAD_WORK = proxy_cases.Work("", "HTTP 400 Bad Request")


@pytest.mark.parametrize(
    ("direct", "tries", "controls", "outcome", "decided"),
    [
        (OK_WORK, [OK_WORK], [GOOD, GOOD], "werkt", True),
        (OK_WORK, [BAD_WORK, BAD_WORK], [GOOD, GOOD], "faalt", True),
        (OK_WORK, [BAD_WORK, OK_WORK], [GOOD, GOOD], "niet getest", False),
        (BAD_WORK, [BAD_WORK, BAD_WORK], [GOOD, GOOD], "niet getest", False),
        (OK_WORK, [BAD_WORK, BAD_WORK], [DENIED, GOOD], "niet getest", False),
        (OK_WORK, [BAD_WORK, BAD_WORK], [GOOD, DOWN], "niet getest", False),
    ],
)
def test_engine_verdict(direct: object, tries: list, controls: list, outcome: str, decided: bool) -> None:  # noqa: FBT001
    """DuckDB fails on the proxy only when it works without the proxy, and the same key works with boto3."""
    verdict = proxy_cases.judge_engine(direct, tries, controls)
    assert (verdict.outcome, verdict.decided) == (outcome, decided)


@pytest.mark.parametrize(
    ("before", "forged", "after", "outcome", "decided"),
    [
        (GOOD, cases.Reply(403, "SignatureDoesNotMatch"), GOOD, "werkt", True),
        (GOOD, GOOD, GOOD, "faalt", True),
        (GOOD, cases.Reply(500, "InternalError"), GOOD, "niet getest", False),
        (DENIED, DENIED, GOOD, "niet getest", False),
        (GOOD, DENIED, DOWN, "niet getest", False),
    ],
)
def test_forged_verdict(before: object, forged: object, after: object, outcome: str, decided: bool) -> None:  # noqa: FBT001
    """A refusal counts only when the real secret works before and after it."""
    verdict = proxy_cases.judge_forged(before, forged, after)
    assert (verdict.outcome, verdict.decided) == (outcome, decided)


EXPIRED = cases.Reply(400, "ExpiredToken")
EXPIRY = proxy_cases.Expiry(
    lifetime=900,
    waited=960,
    before={"boto3": GOOD, "DuckDB": GOOD},
    expired={"boto3": EXPIRED, "DuckDB": cases.Reply(400, None)},
    renewed=GOOD,
    same_connection=[GOOD],
    new_connection=GOOD,
)


@pytest.mark.parametrize(
    ("change", "outcome", "decided"),
    [
        ({}, "werkt", True),
        ({"expired": {"boto3": GOOD, "DuckDB": EXPIRED}}, "faalt", True),
        # Only DuckDB still reads: a cache on our side, because the proxy refuses the same key of boto3.
        ({"expired": {"boto3": EXPIRED, "DuckDB": GOOD}}, "niet getest", False),
        ({"expired": {"boto3": GOOD, "DuckDB": GOOD}}, "faalt", True),
        ({"expired": {"boto3": DOWN, "DuckDB": DOWN}}, "niet getest", False),
        ({"expired": {"boto3": EXPIRED, "DuckDB": cases.Reply(500, None)}}, "niet getest", False),
        ({"same_connection": [DENIED, DENIED]}, "faalt", True),
        # The HEAD of DuckDB has no code, and this status is the one of the expired key.
        ({"same_connection": [cases.Reply(400, None)] * 2}, "faalt", True),
        ({"same_connection": [DENIED]}, "niet getest", False),
        ({"same_connection": [DENIED, GOOD]}, "niet getest", False),
        ({"same_connection": [DOWN, DOWN]}, "niet getest", False),
        ({"same_connection": [cases.Reply(500, "InternalError")] * 2}, "niet getest", False),
        ({"same_connection": [DENIED, cases.Reply(500, None)]}, "niet getest", False),
        ({"same_connection": [DOWN, DENIED]}, "niet getest", False),
        ({"same_connection": [DENIED, DENIED], "new_connection": DENIED}, "niet getest", False),
        ({"renewed": DENIED}, "niet getest", False),
        ({"before": {"boto3": GOOD, "DuckDB": DENIED}}, "niet getest", False),
        ({"lifetime": 3600}, "niet getest", False),
    ],
)
def test_expiry_verdict(change: dict, outcome: str, decided: bool) -> None:  # noqa: FBT001
    """An expired key is refused while a new key works, and the open DuckDB connection goes on with the new key."""
    verdict = proxy_cases.judge_expiry(replace(EXPIRY, **change))
    assert (verdict.outcome, verdict.decided) == (outcome, decided)


KEY_ID = "ASIAEXAMPLE"
ALLOWED_GET = proxy_cases.AuditRequest("GetObject", "bronze/audit-1/get.txt", allowed=True)
REFUSED_GET = proxy_cases.AuditRequest("GetObject", "silver/audit-1/get.txt", allowed=False)
AUDIT = proxy_cases.Audit("1001", KEY_ID, PROXY_BUCKET, [ALLOWED_GET, REFUSED_GET])


def log_lines(service: str, *lines: str) -> str:
    """Return lines as `docker compose logs` prints them."""
    return "".join(f"{service}-1  | {line}\n" for line in lines)


def whole(text: str) -> str:
    """Return a log that the recipe read to its end."""
    return f"{text}eu-cloud-spike: end of log\n"


def access_line(user: str, request: object) -> str:
    """Return a line of an access log in the format of Versity."""
    result = "200 -" if request.allowed else "403 AccessDenied"
    return f"ROOT {PROXY_BUCKET} [27/December/2026:12:17:57 +0000] 192.0.2.10 {user} REQ1 s3_GetObject {request.key} /x {result} 0 0"


def test_audit_accepts_a_full_line() -> None:
    """The log names the user, the action, the bucket, the key and the result of every request."""
    text = log_lines("versity", *(access_line("1001", request) for request in AUDIT.requests))
    assert proxy_cases.judge_audit("versity", AUDIT, whole(text)).outcome == "werkt"


def test_audit_misses_a_user_behind_a_key() -> None:
    """The ID of a temporary key is not the user."""
    text = log_lines("versity", *(access_line(KEY_ID, request) for request in AUDIT.requests))
    verdict = proxy_cases.judge_audit("versity", AUDIT, whole(text))
    assert verdict.outcome == "faalt"
    assert "gebruiker" in verdict.detail
    assert "sleutel-ID" in verdict.detail
    assert KEY_ID not in verdict.detail


# The format of Multistore v0.8.0 at level debug with NO_COLOR.
MULTISTORE_LINES = (
    f"2026-12-27T12:18:16.895193Z  INFO multistore::proxy: incoming request request_id=650c8c3b-1295-4f45-bff7-bf930875d204 method=GET path=/{PROXY_BUCKET}/{ALLOWED_GET.key} query=None",
    f'2026-12-27T12:18:16.895198Z DEBUG multistore::proxy: parsed S3 operation operation=GetObject {{ bucket: "{PROXY_BUCKET}", key: "{ALLOWED_GET.key}", version: None }}',
    '2026-12-27T12:18:16.895253Z DEBUG multistore::proxy: resolved identity identity=Authenticated(AuthenticatedIdentity { principal_name: "1001", allowed_scopes: [] })',
    "2026-12-27T12:18:16.895809Z  INFO multistore::proxy: forwarding via presigned URL request_id=650c8c3b-1295-4f45-bff7-bf930875d204 method=GET",
    f"2026-12-27T12:18:17.000001Z  INFO multistore::proxy: incoming request request_id=735c2dca-fca1-40d2-8f27-81410489e0f9 method=GET path=/{PROXY_BUCKET}/{REFUSED_GET.key} query=None",
    f'2026-12-27T12:18:17.000002Z DEBUG multistore::proxy: parsed S3 operation operation=GetObject {{ bucket: "{PROXY_BUCKET}", key: "{REFUSED_GET.key}", version: None }}',
    "2026-12-27T12:18:17.000003Z  WARN multistore::proxy: request failed request_id=735c2dca-fca1-40d2-8f27-81410489e0f9 error=access denied status=403 s3_code=AccessDenied",
)


def test_audit_joins_lines_of_one_request() -> None:
    """Lines belong together only through a request ID, and a user in a line without it is named as loose."""
    verdict = proxy_cases.judge_audit("multistore", AUDIT, whole(log_lines("multistore", *MULTISTORE_LINES)))
    assert (verdict.outcome, verdict.decided) == ("faalt", True)
    assert "GetObject (toegestaan) mist gebruiker, resultaat;" in verdict.detail
    assert "GetObject (geweigerd) mist gebruiker;" in verdict.detail
    assert "los" in verdict.detail


def test_audit_counts_the_iam_service_of_versity() -> None:
    """The IAM service is part of Versity, and a user that only stands there without a key is named as loose."""
    text = log_lines("versity", *(access_line(KEY_ID, request) for request in AUDIT.requests))
    iam = log_lines("versity-iam", "<SubjectFromWebIdentityToken>1001</SubjectFromWebIdentityToken>")
    verdict = proxy_cases.judge_audit("versity", AUDIT, whole(text + iam))
    assert verdict.outcome == "faalt"
    assert "los" in verdict.detail
    linked = log_lines("versity-iam", *(f"1001 {request.key}" for request in AUDIT.requests))
    assert proxy_cases.judge_audit("versity", AUDIT, whole(text + linked)).outcome == "werkt"


def test_audit_with_a_helper_is_a_way_around() -> None:
    """The decision log of OPA holds what S3 Sentinel leaves out, and the detail names its documentation."""
    decisions = [
        json.dumps(
            {
                "input": {"action": r.action, "bucket": PROXY_BUCKET, "key": r.key, "principal": "1001"},
                "result": r.allowed,
            }
        )
        for r in AUDIT.requests
    ]
    text = log_lines("s3sentinel", '{"msg":"s3 proxy starting"}') + log_lines("opa", *decisions)
    verdict = proxy_cases.judge_audit("s3sentinel", AUDIT, whole(text))
    assert verdict.outcome == "werkt met omweg"
    assert "https://" in verdict.detail
    assert "GetObject" in verdict.detail


@pytest.mark.parametrize("text", ["", log_lines("opa", "started")])
def test_audit_needs_a_log(text: str) -> None:
    """Without a line of the proxy itself nothing is measured."""
    verdict = proxy_cases.judge_audit("s3sentinel", AUDIT, whole(text))
    assert (verdict.outcome, verdict.decided) == ("niet getest", False)


@pytest.mark.parametrize("service", ["versity", "multistore", "s3sentinel"])
def test_start_line_alone_measures_nothing(service: str) -> None:
    """A log that names no key of the audit is a fault of ours, such as a log of another container."""
    verdict = proxy_cases.judge_audit(service, AUDIT, whole(log_lines(service, "started")))
    assert (verdict.outcome, verdict.decided) == ("niet getest", False)


def test_cut_off_log_measures_nothing() -> None:
    """Without the line that ends the log, a missing field can stand in the part that is gone."""
    text = log_lines("versity", access_line(KEY_ID, ALLOWED_GET))
    verdict = proxy_cases.judge_audit("versity", AUDIT, text)
    assert (verdict.outcome, verdict.decided) == ("niet getest", False)
    assert "afgebroken" in verdict.detail


@pytest.fixture
def proxy_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the volumes of the runner to a temporary directory."""
    monkeypatch.setattr(proxy, "DATA_DIR", tmp_path)
    monkeypatch.setattr(proxy, "STATE_DIR", tmp_path / "state")
    (tmp_path / "state").mkdir()
    for name in ("PROXY_ACCESS_KEY_ID", "PROXY_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(f"EU_CLOUD_SPIKE_{name}", f"value-of-{name}")
    monkeypatch.setenv("EU_CLOUD_SPIKE_PROXY_BUCKET", PROXY_BUCKET)
    return tmp_path


def printed(capsys: pytest.CaptureFixture[str]) -> list[dict[str, str]]:
    """Return the RESULT lines."""
    return [json.loads(line[7:]) for line in capsys.readouterr().out.splitlines() if line.startswith("RESULT ")]


def knock(monkeypatch: pytest.MonkeyPatch, **verdicts: object) -> int:
    """Run step knockout with a fixed verdict per test; `audit` does its three requests."""
    fixed = {case: proxy_cases.Verdict("werkt", "gemeten") for case in cases.TEST_ORDER}
    fixed |= {case.replace("_", "-"): verdict for case, verdict in verdicts.items()}
    monkeypatch.setattr(proxy, "wait_until_ready", lambda _candidate: None)
    monkeypatch.setattr(
        proxy, "MEASUREMENTS", {case: lambda _candidate, verdict=verdict: verdict for case, verdict in fixed.items()}
    )
    return proxy.main(["knockout", "versity"])


def audit(monkeypatch: pytest.MonkeyPatch, text: str) -> int:
    """Run step audit on the text of a log."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(whole(text)))
    return proxy.main(["audit", "versity"])


def test_audit_prints_six_lines_and_hides_keys(
    proxy_dirs: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only step audit prints results, in the fixed order, and the saved log holds no temporary key."""
    proxy.remember(KEY_ID)
    proxy.save_audit("versity", AUDIT)
    assert knock(monkeypatch) == 0
    assert printed(capsys) == []
    text = log_lines("versity", *(access_line(KEY_ID, request) for request in AUDIT.requests))
    assert audit(monkeypatch, text) == 0
    lines = printed(capsys)
    assert [line["case"] for line in lines] == list(cases.TEST_ORDER)
    assert {line["case"]: line["outcome"] for line in lines}["audit"] == "faalt"
    saved = (proxy_dirs / "versity.log").read_text()
    assert ALLOWED_GET.key in saved
    assert KEY_ID not in saved + (proxy_dirs / "versity.json").read_text()


def test_reads_go_on_with_the_new_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """A second read follows a failed one, and a good first read is enough."""
    replies = iter([DENIED, GOOD])
    monkeypatch.setattr(proxy, "read_reply", lambda _con, _key: next(replies))
    monkeypatch.setattr(proxy.time, "sleep", lambda _seconds: None)
    assert proxy.read_twice(None, "key") == [DENIED, GOOD]
    monkeypatch.setattr(proxy, "read_reply", lambda _con, _key: GOOD)
    assert proxy.read_twice(None, "key") == [GOOD]


def test_knocked_out_candidate_keeps_its_audit(
    proxy_dirs: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """After a hard failure before audit the log decides nothing."""
    assert knock(monkeypatch, layers=proxy_cases.Verdict("faalt", "zilver leesbaar")) == 0
    assert audit(monkeypatch, "") == 0
    found = {line["case"]: (line["outcome"], line["detail"]) for line in printed(capsys)}
    assert found["layers"] == ("faalt", "zilver leesbaar")
    assert found["audit"] == found["expiry"] == ("niet getest", "niet getest, want afgevallen op `layers`")


def test_failed_expiry_still_has_an_audit(
    proxy_dirs: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The three requests ran before expiry, so the log decides."""
    proxy.save_audit("versity", AUDIT)
    assert knock(monkeypatch, expiry=proxy_cases.Verdict("faalt", "sleutel werkt nog")) == 0
    audit(monkeypatch, log_lines("versity", *(access_line("1001", request) for request in AUDIT.requests)))
    assert {line["case"]: line["outcome"] for line in printed(capsys)}["audit"] == "werkt"


def test_own_fault_is_no_failure(
    proxy_dirs: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A proxy that never got ready gives six lines without a conclusion and exit 1."""

    def fail(_candidate: object) -> None:
        msg = "STS geeft geen sleutel"
        raise RuntimeError(msg)

    monkeypatch.setattr(proxy, "wait_until_ready", fail)
    assert proxy.main(["knockout", "versity"]) == 1
    audit(monkeypatch, log_lines("versity", "started"))
    lines = printed(capsys)
    assert [line["outcome"] for line in lines] == ["niet getest"] * 6
    assert all("STS geeft geen sleutel" in line["detail"] for line in lines)


def test_broken_measurement_gives_exit_one(
    proxy_dirs: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A verdict without a conclusion is no success of the step."""
    assert knock(monkeypatch, duckdb=proxy_cases.Verdict("niet getest", "DuckDB", decided=False)) == 1


def test_audit_never_reads_an_older_run(
    proxy_dirs: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A knockout that breaks off leaves no results of an earlier run behind."""
    assert knock(monkeypatch) == 0
    monkeypatch.setenv("EU_CLOUD_SPIKE_PROXY_BUCKET", "platform-dev-lake")
    assert proxy.main(["knockout", "versity"]) == 1
    assert not (proxy_dirs / "versity.json").exists()
    capsys.readouterr()
    assert audit(monkeypatch, "") == 1
    assert printed(capsys) == []


@pytest.mark.parametrize("arguments", [[], ["knockout"], ["knockout", "minio"], ["rotation", "versity"]])
def test_unknown_proxy_step_is_refused(arguments: list[str]) -> None:
    """A typing error starts nothing."""
    assert proxy.main(arguments) == 2


class LayerClient:
    """An S3 client on a bucket in memory that lets a key do what a test gives it."""

    def __init__(self, objects: set[str], refused: tuple[str, ...] = ()) -> None:
        """Store the shared objects and the operations that answer AccessDenied."""
        self.objects = objects
        self.refused = refused

    def _answer(self, operation: str) -> dict:
        if operation in self.refused:
            error = {"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}}
            raise ClientError(error, operation)
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def get_object(self, *, Bucket: str, Key: str) -> dict:  # noqa: ARG002, N803 - the names of boto3
        """Read an object."""
        return self._answer("get") | {"Body": io.BytesIO(b"x")}

    def put_object(self, *, Bucket: str, Key: str, **_options: object) -> dict:  # noqa: ARG002, N803
        """Write an object."""
        answer = self._answer("put")
        self.objects.add(Key)
        return answer

    def list_objects_v2(self, *, Bucket: str, Prefix: str) -> dict:  # noqa: ARG002, N803
        """List a prefix."""
        found = [{"Key": key} for key in sorted(self.objects) if key.startswith(Prefix)]
        return self._answer("list") | {"Contents": found}

    def copy_object(self, *, Bucket: str, Key: str, CopySource: dict) -> dict:  # noqa: ARG002, N803
        """Copy an object."""
        answer = self._answer("copy")
        self.objects.add(Key)
        return answer

    def delete_objects(self, *, Bucket: str, Delete: dict) -> dict:  # noqa: ARG002, N803
        """Delete keys; a refusal is HTTP 200 with an error per key."""
        keys = [entry["Key"] for entry in Delete["Objects"]]
        if "batch-delete" in self.refused:
            return {
                "ResponseMetadata": {"HTTPStatusCode": 200},
                "Errors": [{"Key": key, "Code": "AccessDenied"} for key in keys],
            }
        self.objects.difference_update(keys)
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}


@pytest.mark.parametrize("refused", [(), proxy_cases.OPERATIONS, ("get", "put")])
def test_operations_look_at_the_objects(refused: tuple[str, ...], proxy_dirs: Path) -> None:
    """An operation counts as done when its effect is there, seen without the proxy."""
    objects: set[str] = set()
    attempts = proxy.try_operations(LayerClient(objects, refused), LayerClient(objects), "silver", "run-1")
    assert list(attempts) == list(proxy_cases.OPERATIONS)
    for name, attempt in attempts.items():
        assert (attempt.done, attempt.refused) == (name not in refused, name in refused), name


# ─── The follow-up tests of Versity ──────────────────────────────────────────

followup_cases = load_spike_module("followup_cases")
followup = load_spike_module("followup")

SERVER_ERROR = cases.Reply(500, "InternalError")


def test_summary_of_three_measurements() -> None:
    """The median is the middle one, not the mean."""
    found = followup_cases.summarize([9.0, 1.0, 2.0])
    assert (found.median, found.minimum, found.maximum) == (2.0, 1.0, 9.0)


@pytest.mark.parametrize("samples", [[], [1.0, 2.0], [1.0, 2.0, 3.0, 4.0]])
def test_summary_needs_three_measurements(samples: list[float]) -> None:
    """A lost measurement must not disappear in a median."""
    with pytest.raises(ValueError, match=str(len(samples))):
        followup_cases.summarize(samples)


def transfers(**errors: list[int]) -> list[object]:
    """Return three transfers per route and action: 10 s direct and 20 s through the proxy, with errors by number."""
    found = []
    for action in followup_cases.ACTIONS:
        for number in range(3):
            for route, seconds in (("direct", 10), ("proxy", 20)):
                start = 100.0 + 100 * number
                error = "HTTP 500" if number in errors.get(f"{route}_{action}", []) else None
                found.append(followup_cases.Transfer(route, action, start, start + seconds, error))
    return found


LOCAL = {"schrijven": 900.0, "lezen": 900.0}


def test_throughput_compares_the_routes() -> None:
    """A file of 1000 MB in 10 and 20 s gives 100 and 50 MB/s."""
    verdict = followup_cases.judge_throughput(transfers(), 1_000_000_000, LOCAL)
    assert verdict.outcome == "werkt"
    assert "lezen in MB/s: direct 100 (100 tot 100), via de proxy 50 (50 tot 50), dus 50% van direct" in verdict.detail


@pytest.mark.parametrize(
    ("errors", "outcome", "decided"),
    [
        ({"proxy_lezen": [0, 1, 2]}, "faalt", True),
        ({"proxy_lezen": [1]}, "niet getest", False),
        ({"direct_lezen": [1], "proxy_lezen": [0, 1, 2]}, "niet getest", False),
        ({"direct_lezen": [0, 1, 2]}, "niet getest", False),
    ],
)
def test_throughput_with_errors(errors: dict, outcome: str, decided: bool) -> None:  # noqa: FBT001
    """Only a route that never works is a failure of the proxy, and only when the direct route does work."""
    verdict = followup_cases.judge_throughput(transfers(**errors), 1_000_000_000, LOCAL)
    assert (verdict.outcome, verdict.decided) == (outcome, decided)


@pytest.mark.parametrize(
    ("text", "expected"),
    [("16.31MiB / 124.9GiB", 16.31), ("1.5GiB / 2GiB", 1536.0), ("1048.576kB / 1GB", 1.0), ("0B / 0B", 0.0)],
)
def test_memory_units(text: str, expected: float) -> None:
    """Docker and Podman use binary and decimal units."""
    assert followup_cases.mebibytes(text) == pytest.approx(expected)


def test_unknown_memory_text_is_an_error() -> None:
    """A service without a container gives dashes, which are no zero."""
    with pytest.raises(ValueError, match="--"):
        followup_cases.mebibytes("-- / --")


def test_memory_during_the_proxy_transfers_only() -> None:
    """A peak of a direct transfer does not count, and a service without samples is not measured."""
    text = "99 versity 20MiB / 1GiB\n116 versity 900MiB / 1GiB\n" + "".join(
        f"{at} versity {used}MiB / 1GiB\n" for at, used in ((101, 30), (205, 80), (310, 40))
    )
    samples = followup.read_memory(text)
    # The proxy is busy from 100 to 110, 200 to 210 and 300 to 310, and the direct route each time from 112 to 122.
    moves = [
        replace(move, started=move.started + wait, ended=move.started + wait + 10)
        for move in transfers()
        for wait in [12 if move.route == "direct" else 0]
    ]
    verdict = followup_cases.judge_memory(samples, moves, ["versity"])
    assert verdict.outcome == "werkt"
    # The samples lie 2, 15, 89 and 105 s apart.
    assert verdict.detail == (
        "versity vooraf 20 MiB, hoogste meting tijdens de overdracht 80 MiB, met een meting per 52 s"
    )
    assert followup_cases.judge_memory(samples, moves, ["versity", "versity-iam"]).outcome == "niet getest"


LONG_COPY = followup_cases.LongCopy(
    pilot_seconds=20,
    expires=1000,
    started=990,
    ended=1008,
    last_request=1006,
    before=GOOD,
    after=cases.Reply(403, "InvalidAccessKeyId"),
    error=cases.Reply(403, None),
    error_text="HTTP Error 403",
    uploads=1,
)
FINISHED = {"error": None, "complete": True}


@pytest.mark.parametrize(
    ("change", "outcome", "decided"),
    [
        ({}, "faalt", True),
        (FINISHED, "werkt", True),
        # The key did not end, so a COPY that ends well proves nothing.
        (FINISHED | {"after": GOOD}, "niet getest", False),
        ({"after": DOWN}, "niet getest", False),
        ({"before": DENIED}, "niet getest", False),
        # The last request left before the key ended, also when S3 needed long to answer it.
        (FINISHED | {"last_request": 995}, "niet getest", False),
        (FINISHED | {"last_request": None}, "niet getest", False),
        (FINISHED | {"complete": False}, "niet getest", False),
        # It broke off while the key was still good, or on something else than the key.
        ({"ended": 995}, "niet getest", False),
        ({"error": SERVER_ERROR}, "niet getest", False),
        ({"started": 1001}, "niet getest", False),
    ],
)
def test_long_copy_needs_a_key_that_ends(change: dict, outcome: str, decided: bool) -> None:  # noqa: FBT001
    """Both outcomes need proof that the key ended while the COPY ran."""
    verdict = followup_cases.judge_long_copy(replace(LONG_COPY, **change))
    assert (verdict.outcome, verdict.decided) == (outcome, decided)


def test_long_copy_names_what_is_left() -> None:
    """The detail tells how the times lie and which uploads stay behind."""
    detail = followup_cases.judge_long_copy(LONG_COPY).detail
    assert "10 s voor het einde" in detail
    assert "8 s erna" in detail
    assert "onvoltooide uploads: 1" in detail


@pytest.mark.parametrize(
    ("visible", "text"),
    [
        (False, "geen object zichtbaar"),
        (True, "wel een object zichtbaar"),
        (None, "zichtbaarheid van het object onbekend"),
    ],
)
def test_broken_copy_tells_what_is_visible(visible: bool | None, text: str) -> None:  # noqa: FBT001
    """A reader of the bucket must not find half a file."""
    assert text in followup_cases.judge_long_copy(replace(LONG_COPY, visible=visible)).detail


def test_finished_copy_names_its_last_request() -> None:
    """A COPY that works shows how long after the end of its key it still sent a request."""
    detail = followup_cases.judge_long_copy(replace(LONG_COPY, **FINISHED)).detail
    assert "laatste aanvraag 6 s na het einde" in detail


def small_writes(end: float, last: object, *, broken: object = None) -> list[object]:
    """Return a write every 30 s from 0 to 1200 s, with ``last`` as the answer after ``end`` and ``broken`` at 300 s."""
    return [
        followup_cases.SmallWrite(at, broken if broken and at == 300 else GOOD if at < end else last)
        for at in range(0, 1201, 30)
    ]


NEVER = 9999


@pytest.mark.parametrize(
    ("kept", "renewed", "outcome", "decided"),
    [
        (small_writes(900, DENIED), small_writes(NEVER, GOOD), "werkt", True),
        (small_writes(900, DENIED), small_writes(900, DENIED), "faalt", True),
        # The first key never ended, so the new keys were not needed.
        (small_writes(NEVER, GOOD), small_writes(NEVER, GOOD), "niet getest", False),
        (small_writes(900, SERVER_ERROR), small_writes(NEVER, GOOD), "niet getest", False),
        (
            [*small_writes(900, DENIED), followup_cases.SmallWrite(1230, GOOD)],
            small_writes(NEVER, GOOD),
            "niet getest",
            False,
        ),
        (small_writes(900, DENIED, broken=DENIED), small_writes(NEVER, GOOD), "niet getest", False),
        (small_writes(900, DENIED), small_writes(NEVER, GOOD, broken=DOWN), "niet getest", False),
        (small_writes(900, DENIED), small_writes(NEVER, GOOD)[:20], "niet getest", False),
    ],
)
def test_long_writes_need_both_connections(kept: list, renewed: list, outcome: str, decided: bool) -> None:  # noqa: FBT001
    """The connection without new keys proves that the key ended."""
    verdict = followup_cases.judge_long_writes(kept, renewed, 900)
    assert (verdict.outcome, verdict.decided) == (outcome, decided)


OUTAGE_TIMES = {"down-before": 10.0, "down-after": 10.5, "up-before": 50.0, "up-after": 52.0, "stop": 70.0}


def outage_samples(**changes: object) -> list[object]:
    """Return a sample per second of each probe: closed from 10 s, with the cache to 14 s, and open again from 51 s.

    ``changes`` gives the answers of a probe a test changes, as a function of the time.
    """
    usual = {
        "again": lambda at: GOOD if at <= 14 or at >= 51 else SERVER_ERROR,
        "write": lambda at: GOOD if at < 10 or at >= 51 else SERVER_ERROR,
        "silver": lambda at: DENIED if at < 10 or at >= 51 else SERVER_ERROR,
    } | changes
    names = dict(zip(("again", "write", "silver"), followup_cases.OUTAGE_PROBES, strict=True))
    return [
        followup_cases.Sample(names[probe], at, at + 0.1, reply(at))
        for probe, reply in usual.items()
        for at in range(70)
    ]


BAD_ID = cases.Reply(403, "InvalidAccessKeyId")


def test_outage_stays_closed_and_comes_back() -> None:
    """The detail holds the time that the cache still answered, and the time to come back."""
    verdict = followup_cases.judge_outage(outage_samples(), OUTAGE_TIMES, bypass=BAD_ID, cached=True)
    assert (verdict.outcome, verdict.decided) == ("werkt", True)
    assert "nog tot 4.0 s na de stop" in verdict.detail
    assert "één meting" in verdict.detail
    assert "--iam-standalone-policy-cache-ttl, standaard 5 s" in verdict.detail
    assert "1.1 s na de start" in verdict.detail


def test_stopped_proxy_has_no_cache_note() -> None:
    """The cache of the proxy goes away with the proxy, so its limit says nothing there."""
    samples = outage_samples(again=lambda at: GOOD if at < 10 or at >= 51 else DOWN)
    verdict = followup_cases.judge_outage(samples, OUTAGE_TIMES, bypass=BAD_ID, cached=False)
    assert verdict.outcome == "werkt"
    assert "cache" not in verdict.detail
    assert "elke aanvraag mislukte meteen: dezelfde lezing" in verdict.detail


def test_outage_counts_per_probe() -> None:
    """A refusal by rights, from the cache, does not mix with a refusal because the service is gone."""
    samples = outage_samples(silver=lambda at: DENIED if at < 14 or at >= 51 else SERVER_ERROR)
    detail = followup_cases.judge_outage(samples, OUTAGE_TIMES, bypass=BAD_ID, cached=True).detail
    assert "nieuwe write: 39 keer HTTP 500 InternalError;" in detail
    assert "zilver: 36 keer HTTP 500 InternalError, 3 keer HTTP 403 AccessDenied" in detail


@pytest.mark.parametrize(
    ("changes", "bypass", "text"),
    [
        ({"again": lambda _at: GOOD}, BAD_ID, "na de stop"),
        ({"write": lambda _at: GOOD}, BAD_ID, "nieuwe writes lukten"),
        ({"silver": lambda at: GOOD if at == 30 else SERVER_ERROR if 10 <= at < 51 else DENIED}, BAD_ID, "zilver"),
        ({}, GOOD, "zonder proxy"),
        ({"write": lambda at: GOOD if at < 10 else SERVER_ERROR}, BAD_ID, "komt de toegang niet terug"),
    ],
)
def test_outage_with_open_access(changes: dict, bypass: object, text: str) -> None:
    """Any access that stays open is a failure, and so is a service that does not come back."""
    verdict = followup_cases.judge_outage(outage_samples(**changes), OUTAGE_TIMES, bypass=bypass, cached=True)
    assert (verdict.outcome, verdict.decided) == ("faalt", True)
    assert text in verdict.detail


@pytest.mark.parametrize(
    ("changes", "marks", "bypass"),
    [
        ({"write": lambda _at: SERVER_ERROR}, OUTAGE_TIMES, BAD_ID),
        ({"silver": lambda _at: SERVER_ERROR}, OUTAGE_TIMES, BAD_ID),
        ({}, OUTAGE_TIMES, DOWN),
        ({}, {name: at for name, at in OUTAGE_TIMES.items() if name != "down-after"}, BAD_ID),
        ({}, OUTAGE_TIMES | {"up-before": 18.0}, BAD_ID),
        # The recipe could not start the service, so it never came back.
        (
            {"write": lambda at: GOOD if at < 10 else SERVER_ERROR},
            {name: at for name, at in OUTAGE_TIMES.items() if name != "up-after"},
            BAD_ID,
        ),
    ],
)
def test_outage_needs_its_controls(changes: dict, marks: dict[str, float], bypass: object) -> None:
    """Without access before, without a stop, or with a very short stop, closed access says nothing."""
    verdict = followup_cases.judge_outage(outage_samples(**changes), marks, bypass=bypass, cached=True)
    assert (verdict.outcome, verdict.decided) == ("niet getest", False)


ROTATION_TIMES = {
    "key-ready": 5.0,
    "swap-before": 20.0,
    "swap-after": 23.0,
    "proxy-good": 34.0,
    "remove-before": 50.0,
    "removed": 60.0,
    "old-refused": 70.0,
    "stop": 90.0,
}


def rotation_samples(*failed: int) -> list[object]:
    """Return a write per second, with the failed ones by their time."""
    return [followup_cases.Sample("write", at, at + 0.1, DOWN if at in failed else GOOD) for at in range(90)]


@pytest.mark.parametrize(
    ("failed", "marks", "outcome", "text"),
    [
        ((), ROTATION_TIMES, "werkt", "geen van 90 writes"),
        ((21, 22), ROTATION_TIMES, "werkt", "de wissel met herstart: 2 van 13 mislukt binnen 1.1 s"),
        (range(21, 86), ROTATION_TIMES, "faalt", "na de wissel: 17 van 17 mislukt"),
        ((40, 41, 42), ROTATION_TIMES, "faalt", "na de wissel: 3 van 17 mislukt"),
        ((52, 53, 54), ROTATION_TIMES, "faalt", "het verwijderen van de oude sleutel: 3 van 21 mislukt"),
        ((80, 81, 82), ROTATION_TIMES, "faalt", "met alleen de nieuwe sleutel: 3 van 19 mislukt"),
        # One or two lost writes can be the network.
        ((40, 80), ROTATION_TIMES, "niet getest", "wisselend"),
        ((), {k: v for k, v in ROTATION_TIMES.items() if k != "proxy-good"}, "niet getest", "proxy-good"),
        ((), ROTATION_TIMES | {"remove-before": 34.0}, "niet getest", "maar 1 writes"),
        ((3,), ROTATION_TIMES, "niet getest", "voor de wissel"),
        ((), ROTATION_TIMES | {"swap-before": 5.0}, "niet getest", "voor de wissel"),
        ((), ROTATION_TIMES | {"old-refused": 85.0}, "niet getest", "maar 4 writes"),
        ((), {k: v for k, v in ROTATION_TIMES.items() if k != "old-refused"}, "niet getest", "old-refused"),
    ],
)
def test_rotation_counts_failed_writes(failed: tuple[int, ...], marks: dict, outcome: str, text: str) -> None:
    """Writes may fail during the restart only, and the end needs an old key that is refused."""
    verdict = followup_cases.judge_rotation(rotation_samples(*failed), marks)
    assert (verdict.outcome, verdict.decided) == (outcome, outcome != "niet getest")
    assert text in verdict.detail


CLOSED = followup_cases.Outside(beside=DENIED, silver=DENIED, silver_list=DENIED)
OPEN = followup_cases.Outside(beside=GOOD, silver=GOOD, silver_list=GOOD)
VENDED = followup_cases.Vended(
    temporary=True, inside=GOOD, inside_list=GOOD, outside=CLOSED, wide_session=CLOSED, wide_role=OPEN
)
STEPS_DONE = {"het warehouse": None, "de tabel": None}


@pytest.mark.parametrize(
    ("control", "errors", "vended", "outcome", "decided"),
    [
        (None, STEPS_DONE, VENDED, "werkt met omweg", True),
        ("InvalidClientTokenId", {}, None, "niet getest", False),
        (None, {"het warehouse": "HTTP 400"}, None, "faalt", True),
        (None, STEPS_DONE, None, "niet getest", False),
        (None, STEPS_DONE, replace(VENDED, temporary=False), "faalt", True),
        (None, STEPS_DONE, replace(VENDED, inside=DENIED), "niet getest", False),
        # Without a list that works, a refused list says nothing about silver.
        (None, STEPS_DONE, replace(VENDED, inside_list=DENIED), "niet getest", False),
        (None, STEPS_DONE, replace(VENDED, outside=replace(CLOSED, beside=GOOD)), "faalt", True),
        (None, STEPS_DONE, replace(VENDED, outside=replace(CLOSED, silver=GOOD)), "faalt", True),
        (None, STEPS_DONE, replace(VENDED, outside=replace(CLOSED, silver_list=GOOD)), "faalt", True),
        (None, STEPS_DONE, replace(VENDED, outside=replace(CLOSED, silver=MISSING)), "niet getest", False),
    ],
)
def test_lakekeeper_verdict(control: str | None, errors: dict, vended: object, outcome: str, decided: bool) -> None:  # noqa: FBT001
    """A key counts only when it is temporary, reads its table and reaches nothing else."""
    verdict = followup_cases.judge_lakekeeper(control, errors, vended)
    assert (verdict.outcome, verdict.decided) == (outcome, decided)
    assert ("https://" in verdict.detail) == (outcome == "werkt met omweg")


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({}, "ook met een ruime rol geweigerd"),
        ({"wide_session": replace(CLOSED, silver_list=GOOD)}, "alleen de rol houdt tegen: zilver opsommen"),
        # The role was not wide, or an answer was no refusal, so the session policy is not measured.
        ({"wide_role": replace(OPEN, silver_list=DENIED)}, "session policy niet gemeten"),
        ({"wide_session": replace(CLOSED, silver=DOWN)}, "session policy niet gemeten"),
    ],
)
def test_session_policy_of_lakekeeper_is_reported(change: dict, text: str) -> None:
    """With a wide role only the policy of Lakekeeper itself can refuse."""
    verdict = followup_cases.judge_vended(replace(VENDED, **change))
    assert verdict.outcome == "werkt"
    assert text in verdict.detail


TABLE = "bronze/iceberg/w/t/"


def log_line(
    requester: str, *, key: str = f"{TABLE}data/1.parquet", status: int = 206, agent: str = "duckdb/v2"
) -> str:
    """Return one line of the access log of Versity."""
    return (
        f"versity-1  | <key> b [27/December/2026:12:51:13 +0000] 192.0.2.10 {requester} ZXVD s3_GetObject {key} "
        f"/b/{key} {status} - 0 4985 194 194 - {agent} python/3.13 - x SigV4 - AuthHeader"
    )


@pytest.mark.parametrize(
    ("lines", "outcome"),
    [
        ([log_line("ASIAONE"), log_line("ASIATWO")], "werkt"),
        ([log_line("ASIAONE"), log_line("AKIAUSER")], "faalt"),
        # Another client, another table and a refused read are no proof.
        ([log_line("ASIAONE", agent="Boto3/1")], "niet getest"),
        ([log_line("ASIAONE", key="bronze/other/1.parquet")], "niet getest"),
        ([log_line("ASIAONE", status=403)], "niet getest"),
        ([], "niet getest"),
    ],
)
def test_log_tells_which_key_duckdb_used(lines: list[str], outcome: str) -> None:
    """Every read of a data file by DuckDB must carry a temporary key."""
    text = "\n".join([*lines, proxy_cases.LOG_END])
    assert followup_cases.judge_table_reads(text, TABLE).outcome == outcome
    assert followup_cases.judge_table_reads("\n".join(lines), TABLE).outcome == "niet getest"


@pytest.fixture
def marks_dir(proxy_dirs: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the follow-up tests to a temporary directory with an empty directory for the marks."""
    marks = proxy_dirs / "marks"
    marks.mkdir()
    monkeypatch.setattr(followup, "DATA_DIR", proxy_dirs)
    monkeypatch.setattr(followup, "MARKS_DIR", marks)
    return marks


def test_watch_runs_until_the_mark(marks_dir: Path) -> None:
    """Every probe answers often enough before ``ready``, goes on after it, and ends at ``stop``."""
    calls = Counter()

    def probe(name: str) -> object:
        calls[name] += 1
        if (marks_dir / "ready").exists():
            (marks_dir / "stop").touch()
        return GOOD

    samples = followup.watch({name: lambda name=name: probe(name) for name in ("a", "b")}, 0.001)
    assert Counter(sample.probe for sample in samples) == calls
    assert min(calls.values()) >= followup_cases.MIN_WRITES
    assert sum(calls.values()) > 2 * followup_cases.MIN_WRITES
    assert followup.read_marks().keys() == {"ready", "stop"}


def test_broken_probe_ends_the_watch(marks_dir: Path) -> None:
    """An error in one probe stops the others, and the recipe never sees ``ready``."""

    def broken() -> object:
        msg = "kapot"
        raise ValueError(msg)

    with pytest.raises((ValueError, threading.BrokenBarrierError)):
        followup.watch({"good": lambda: GOOD, "broken": broken}, 0.001)
    assert not (marks_dir / "ready").exists()


def test_error_after_ready_ends_the_watch(marks_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The other probes do not go on until the time limit when one of them breaks."""
    monkeypatch.setattr(followup, "WATCH_LIMIT_SECONDS", 10)

    def broken() -> object:
        if (marks_dir / "ready").exists():
            msg = "kapot"
            raise ValueError(msg)
        return GOOD

    started = time.monotonic()
    with pytest.raises(ValueError, match="kapot"):
        followup.watch({"good": lambda: GOOD, "broken": broken}, 0.001)
    assert time.monotonic() - started < 5


def test_streak_counts_after_the_mark_only(marks_dir: Path) -> None:
    """Good writes through the old proxy do not count, and a failed one starts the count again."""
    good = followup_cases.MIN_WRITES
    replies = iter([GOOD] * good + [GOOD] * (good - 1) + [DOWN] + [GOOD] * good)
    call = followup.mark_streak(lambda: next(replies), after="swap-after", mark="proxy-good")
    for _ in range(good):
        call()
    (marks_dir / "swap-after").touch()
    for _ in range(2 * good - 1):
        call()
    assert not (marks_dir / "proxy-good").exists()
    call()
    assert (marks_dir / "proxy-good").exists()


class Uploads:
    """An S3 client with unfinished uploads by their ID, that can refuse to remove an object."""

    def __init__(self, uploads: dict[str, str], *, refuse_delete: bool = False) -> None:
        """Keep the uploads."""
        self.uploads = uploads
        self.refuse_delete = refuse_delete

    def delete_object(self, *, Bucket: str, Key: str) -> dict:  # noqa: N803 - names of boto3
        """Remove no object, or refuse it."""
        assert (Bucket, Key.split("/", maxsplit=1)[0]) == (PROXY_BUCKET, "bronze")
        if self.refuse_delete:
            raise ClientError(
                {"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}}, "DeleteObject"
            )
        return {"ResponseMetadata": {"HTTPStatusCode": 204}}

    def list_multipart_uploads(self, *, Bucket: str, Prefix: str) -> dict:  # noqa: N803
        """List the uploads that start with the prefix."""
        assert Bucket == PROXY_BUCKET
        found = [{"Key": key, "UploadId": name} for name, key in self.uploads.items() if key.startswith(Prefix)]
        return {"ResponseMetadata": {"HTTPStatusCode": 200}, "Uploads": found}

    def abort_multipart_upload(self, *, Bucket: str, Key: str, UploadId: str) -> dict:  # noqa: N803
        """Remove an upload."""
        assert Bucket == PROXY_BUCKET
        assert self.uploads.pop(UploadId) == Key
        return {"ResponseMetadata": {"HTTPStatusCode": 204}}


@pytest.mark.parametrize("refuse_delete", [False, True])
def test_clean_up_aborts_own_uploads_only(
    refuse_delete: bool,  # noqa: FBT001
    proxy_dirs: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The parts of a broken COPY go, also after a refused delete, and those of another key stay."""
    uploads = {"1": "bronze/a.parquet", "2": "bronze/a.parquet", "3": "bronze/a.parquet.other", "4": "bronze/b"}
    client = Uploads(uploads, refuse_delete=refuse_delete)
    monkeypatch.setattr(followup, "s3_client", lambda _user, **_options: client)
    followup.remove(["bronze/a.parquet"])
    assert client.uploads.keys() == {"3", "4"}
    assert ("niet opgeruimd" in capsys.readouterr().out) == refuse_delete


def test_broken_memory_log_keeps_the_transfers(
    marks_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A line of the recipe that nobody can read costs the memory only."""
    log = marks_dir.parent / "memory.log"
    log.write_text("100 versity -- / --\n")
    monkeypatch.setattr(followup, "MEMORY_LOG", log)
    monkeypatch.setattr(followup, "measure_transfers", lambda _file: transfers())
    monkeypatch.setattr(followup, "make_large_file", lambda: followup.LargeFile(1_000_000_000, ()))
    monkeypatch.setattr(followup, "local_speeds", lambda _file: LOCAL)
    assert not followup.throughput()
    assert [(line["case"], line["outcome"]) for line in printed(capsys)] == [
        ("throughput", "werkt"),
        ("geheugen", "niet getest"),
    ]
    assert len(json.loads((marks_dir.parent / "versity-throughput.json").read_text())["transfers"]) == 12


def test_key_must_answer_as_wanted_in_a_row(marks_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One good answer of a key that is still spreading writes no mark."""
    replies = iter([DENIED, GOOD, DENIED, GOOD, GOOD, GOOD, DENIED])
    monkeypatch.setattr(followup, "s3_client", lambda _user: None)
    monkeypatch.setattr(followup, "writer", lambda _client, _prefix: lambda: next(replies))
    monkeypatch.setattr(followup.time, "sleep", lambda _seconds: None)
    assert followup.wait_for_key("key-ready", storage_cases.is_success)
    assert (marks_dir / "key-ready").exists()
    assert next(replies) == DENIED


def test_broken_step_still_prints_a_result(
    marks_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A step that breaks off ends with one line without a conclusion, and exit 1."""

    def fail(_candidate: object) -> None:
        msg = "STS geeft geen sleutel"
        raise RuntimeError(msg)

    monkeypatch.setattr(followup, "wait_until_ready", fail)
    assert followup.main(["throughput"]) == 1
    assert [(line["case"], line["outcome"]) for line in printed(capsys)] == [("throughput", "niet getest")]


def test_result_keeps_its_last_words(marks_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The way around stands at the end of the longest detail."""
    verdict = followup_cases.judge_lakekeeper(None, STEPS_DONE, VENDED)
    assert len(verdict.detail) > 400
    assert followup.emit("lakekeeper", verdict)
    assert printed(capsys)[0]["detail"] == verdict.detail


def test_one_broken_half_hides_no_other(marks_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The writes keep their result when the COPY broke off, and answers can be saved as JSON."""

    def broken() -> object:
        msg = "kapot"
        raise ValueError(msg)

    assert not followup.finish("long-run-copy", broken, broken)
    good = proxy_cases.Verdict("werkt", "gemeten")
    assert followup.finish("long-run-writes", lambda: good, lambda: [followup_cases.SmallWrite(1.0, DENIED)])
    assert [line["outcome"] for line in printed(capsys)] == ["niet getest", "werkt"]
    saved = json.loads((marks_dir.parent / "versity-long-run-writes.json").read_text())
    assert saved[0]["reply"]["code"] == "AccessDenied"


def test_warehouse_policy_stays_in_its_prefix() -> None:
    """Objects of silver and of the rest of bronze are out of reach of Lakekeeper."""
    objects = [
        statement["Resource"]
        for statement in followup.warehouse_policy("b")["Statement"]
        if "s3:GetObject" in statement["Action"]
    ]
    assert objects == ["arn:aws:s3:::b/bronze/iceberg/*"]
    lists = [s for s in followup.warehouse_policy("b")["Statement"] if "s3:ListBucket" in s["Action"]]
    assert [s["Condition"] for s in lists] == [{"StringLike": {"s3:prefix": "bronze/iceberg/*"}}]


@pytest.mark.parametrize("arguments", [[], ["knockout"], ["rotation", "versity"]])
def test_unknown_followup_step_is_refused(arguments: list[str]) -> None:
    """A typing error starts nothing."""
    assert followup.main(arguments) == 2


# ─── Paris ───────────────────────────────────────────────────────────────────

paris_cases = load_spike_module("paris_cases")
paris = load_spike_module("paris")

ADDRESS = "192.0.2.61"
FLOW = {
    "flow": {
        "verdict": "FORWARDED",
        "IP": {"source": "10.0.0.7", "destination": ADDRESS},
        "l4": {"TCP": {"source_port": 41000, "destination_port": 443}},
        "source": {"namespace": "spike", "pod_name": "hubble-client"},
        "destination": {"labels": ["reserved:world"]},
    }
}
CLASSES = {
    "items": [
        {
            "metadata": {"name": name, "annotations": {"storageclass.kubernetes.io/is-default-class": default}},
            "provisioner": provisioner,
            "reclaimPolicy": policy,
        }
        for name, default, provisioner, policy in [
            ("csi-plain", "true", "cinder.csi.openstack.org", "Delete"),
            ("csi-luks", "false", "cinder.csi.openstack.org", "Delete"),
            ("csi-kept", "false", "cinder.csi.openstack.org", "Retain"),
            ("other", "false", "example.com/nfs", "Delete"),
        ]
    ]
}
PARIS_ENV = {
    "KUBECONFIG": "/spike/kubeconfig",
    "PROJECT": "0123456789abcdef0123456789abcdef",
    "GATEWAY_IP": "198.51.100.61",
    "S3_ENDPOINT": "https://s3.rbx.io.cloud.ovh.net",
    "S3_REGION": "rbx",
    "DATA_BUCKET": "platform-eu-cloud-spike-0a1b2c3d-data",
    "READER_A_ACCESS_KEY_ID": "reader-a-id",
    "READER_A_SECRET_ACCESS_KEY": "reader-a-secret",
    "READER_B_ACCESS_KEY_ID": "reader-b-id",
    "READER_B_SECRET_ACCESS_KEY": "reader-b-secret",
    "API_HEADER": "/spike/header",
    "DATABASE_ID": "database-1",
}


class FakeCluster:
    """Answers kubectl calls: the last rule whose text occurs in the arguments wins, and an error is raised.

    A rule can be a list, which gives one answer per call and then repeats the last one.
    """

    def __init__(self, **rules: object) -> None:
        """Store the rules."""
        self.calls: list[tuple[str, str]] = []
        self.rules: dict[str, object] = {"get persistentvolume -o json": '{"items": []}', **rules}

    def __call__(self, args: list[str], *, stdin: str = "", limit: float = 60) -> str:
        """Log the call and return the answer of its rule."""
        assert limit > 0
        line = " ".join(args)
        self.calls.append((line, stdin))
        answers = [answer for text, answer in self.rules.items() if text in line]
        found = answers[-1] if answers else ""
        if isinstance(found, list):
            found = found.pop(0) if len(found) > 1 else found[0]
        if isinstance(found, BaseException):
            raise found
        return str(found)

    def index(self, text: str) -> int:
        """Return the place of the last call that holds the text."""
        return max(place for place, (line, _) in enumerate(self.calls) if text in line)

    def count(self, text: str) -> int:
        """Return the number of calls that hold the text."""
        return sum(text in line for line, _ in self.calls)


@pytest.fixture
def paris_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Set the variables of the recipe, and let sleep move the clock."""
    for name in [name for name in paris.os.environ if name.startswith("EU_CLOUD_SPIKE_")]:
        monkeypatch.delenv(name)
    for name, value in PARIS_ENV.items():
        monkeypatch.setenv(f"EU_CLOUD_SPIKE_{name}", value)
    clock = [1000.0]
    # Only the module gets this clock, because subprocess also calls time.sleep while it waits.
    fake = SimpleNamespace(time=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(paris, "time", fake)
    return clock


def paris_results(capsys: pytest.CaptureFixture[str]) -> list[tuple[str, str]]:
    """Return the case and the outcome of every RESULT line."""
    lines = [json.loads(line[7:]) for line in capsys.readouterr().out.splitlines() if line.startswith("RESULT ")]
    assert all(line["part"] == "paris" and line["detail"] for line in lines)
    return [(line["case"], line["outcome"]) for line in lines]


@pytest.mark.parametrize(
    ("zones", "outcome"),
    [
        (["eu-west-par-a", "eu-west-par-b"], "werkt"),
        (["eu-west-par-a", "eu-west-par-a"], "faalt"),
        (["eu-west-par-a", ""], "niet getest"),
        (["eu-west-par-a"], "niet getest"),
        ([], "niet getest"),
    ],
)
def test_database_zones(zones: list[str], outcome: str) -> None:
    """Two nodes in two zones are proof, and a node without a zone proves nothing."""
    assert paris_cases.judge_zones(zones).outcome == outcome


@pytest.mark.parametrize(
    ("answer", "outcome", "code"),
    [
        ({"currentState": {"nodes": [{"location": {"availabilityZone": z}} for z in "ab"]}}, "werkt", 0),
        ({"currentState": {"nodes": [{"location": None}, {"location": {"availabilityZone": "b"}}]}}, "niet getest", 1),
        ({"currentState": None}, "niet getest", 1),
        ({"message": "This call has not been granted"}, "niet getest", 1),
        (None, "niet getest", 1),
    ],
)
def test_zones_come_from_the_api(  # noqa: PLR0917 - three fixtures
    answer: object, outcome: str, code: int, paris_clock: list[float],
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """An answer without nodes is no result, and the step does not use the cluster."""
    del paris_clock
    monkeypatch.setattr(paris.sys, "stdin", io.StringIO("" if answer is None else json.dumps(answer)))
    cluster = FakeCluster()
    assert paris.main(["database-zones"], cluster) == code
    assert paris_results(capsys) == [("database-zones", outcome)]
    assert not cluster.calls


def test_zones_without_a_database(
    paris_clock: list[float], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A state without a database is named as such, and not as an answer of the API."""
    del paris_clock
    monkeypatch.setenv("EU_CLOUD_SPIKE_DATABASE_ID", "")
    monkeypatch.setattr(paris.sys, "stdin", io.StringIO(""))
    assert paris.main(["database-zones"], FakeCluster()) == 1
    output = capsys.readouterr().out
    assert "de state van root paris heeft geen database" in output
    assert "de API gaf" not in output
    assert "Alleen ovh_cloud_managed_database toont de zone" in output


def test_network_policy_needs_a_working_baseline() -> None:
    """A client that never connected proves nothing, and neither does one that never came back."""
    assert paris_cases.judge_policy(before=False, after=False).outcome == "niet getest"
    assert paris_cases.judge_policy(before=True, after=False).outcome == "werkt"
    assert paris_cases.judge_policy(before=True, after=True).outcome == "faalt"
    assert paris_cases.judge_policy(before=True, after=False, restored=False).outcome == "niet getest"


@pytest.mark.parametrize(
    ("answers", "outcome", "code"),
    [
        (["200 0"] * 3 + ["200 0"] + ["000 28"] * 3 + ["000 28"] + ["200 0"], "werkt", 0),
        (["200 0"], "faalt", 0),
        (["000 28"], "niet getest", 1),
        # A DNS fault and a refused connection have another cause than the policy, also when the connection comes back.
        (["200 0"] * 3 + ["000 6"] * 13 + ["200 0"], "niet getest", 1),
        (["200 0"] * 3 + ["000 7"] * 13 + ["200 0"], "niet getest", 1),
        (["200 0"] * 3 + ["000 28"], "niet getest", 1),
        # The last of the 13 polls stands alone, before the policy or with it.
        (["000 28", "200 0"] * 6 + ["000 28"] * 4 + ["200 0"], "niet getest", 1),
        (["200 0"] * 3 + ["000 28", "000 28", "200 0"] * 4 + ["200 0"], "niet getest", 1),
        # One lost call of kubectl does not end the probe.
        ([paris.KubectlError("EOF"), *["200 0"] * 3, paris.KubectlError("EOF"), *["000 28"] * 3, "200 0"], "werkt", 0),
    ],
    ids=[
        "enforced",
        "ignored",
        "no-baseline",
        "dns",
        "refused",
        "never-back",
        "unstable",
        "unstable-policy",
        "lost-call",
    ],
)
def test_network_policy_probe(
    answers: list[str], outcome: str, code: int, paris_clock: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    """The verdict follows from the connections before, with and after the policy."""
    del paris_clock
    cluster = FakeCluster(**{" exec policy-client ": answers, "jsonpath={.status.podIP}": "10.0.0.9"})
    assert paris.main(["network-policy"], cluster) == code
    assert paris_results(capsys) == [("network-policy", outcome)]
    assert cluster.index("exec policy-client") < cluster.index("-n spike delete networkpolicy,pod")
    assert "http://10.0.0.9:8080/" in cluster.calls[cluster.index("exec policy-client")][0]


def test_policy_names_its_delay(paris_clock: list[float], capsys: pytest.CaptureFixture[str]) -> None:
    """The result tells how long the policy took: here two polls of five seconds still got through."""
    del paris_clock
    answers = ["200 0"] * 5 + ["000 28"] * 3 + ["200 0"]
    assert paris.main(["network-policy"], FakeCluster(**{" exec policy-client ": answers})) == 0
    assert "geblokkeerd na 10 s" in capsys.readouterr().out


def test_pod_that_never_starts_is_no_result(paris_clock: list[float], capsys: pytest.CaptureFixture[str]) -> None:
    """A pod that is not ready gives no verdict on the policy, and its objects still go."""
    del paris_clock
    cluster = FakeCluster(**{"condition=Ready": paris.KubectlError("timed out waiting for the condition on pods/x")})
    assert paris.main(["network-policy"], cluster) == 1
    assert paris_results(capsys) == [("network-policy", "niet getest")]
    assert cluster.calls[-1][0].startswith("-n spike delete networkpolicy,pod")


@pytest.mark.parametrize(
    ("change", "found"),
    [
        ({}, True),
        ({"source": {"namespace": "spike", "pod_name": "other"}}, False),
        ({"source": {"namespace": "default", "pod_name": "hubble-client"}}, False),
        ({"IP": {"source": ADDRESS, "destination": "10.0.0.7"}}, False),
    ],
    ids=["own", "other-pod", "other-namespace", "other-address"],
)
def test_flow_needs_pod_and_address(change: dict[str, object], *, found: bool) -> None:
    """A flow of another pod or to another address is no proof, also not when the text holds both names."""
    line = json.dumps({"flow": FLOW["flow"] | change})
    text = f"EVENTS LOST\n{line}\n"
    flow = paris_cases.find_flow(text, namespace="spike", pod="hubble-client", address=ADDRESS)
    assert (flow is not None) == found
    assert not found or flow == f"spike/hubble-client naar {ADDRESS}, poort 443, FORWARDED"


SOCKET_ERROR = "dial unix /var/run/cilium/hubble.sock: no such file\ncommand terminated with exit code 1"


# What kubectl get -o name prints for the setting of the probe.
SETTING = "ciliumnodeconfig.cilium.io/eu-cloud-spike-hubble\n"


class HubbleCluster(FakeCluster):
    """A cluster whose answers change once the setting is applied. ``before`` answers ``hubble observe`` until then."""

    def __init__(self, before: object, **rules: object) -> None:
        """Store the rules, and let traffic reach the known address."""
        applied = {
            "get ciliumnodeconfigs": ["", SETTING],
            "exec hubble-client": f"{ADDRESS} 403 0",
        }
        super().__init__(**{**applied, **rules})
        self.after = self.rules.get("hubble observe", "")
        self.rules["hubble observe"] = before

    def __call__(self, args: list[str], *, stdin: str = "", limit: float = 60) -> str:
        """Switch to the answers with the setting when it is applied."""
        if "part=config" in args:
            self.rules["hubble observe"] = self.after
        return super().__call__(args, stdin=stdin, limit=limit)


def hubble_result(capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    """Return the outcome and the detail of the first RESULT line."""
    line = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("RESULT "))
    return json.loads(line[7:])["outcome"], json.loads(line[7:])["detail"]


NO_SOCKET = paris.KubectlError(SOCKET_ERROR)


@pytest.mark.parametrize(
    ("rules", "outcome", "text"),
    [
        ({"hubble observe": [paris.KubectlError("error dialing backend"), json.dumps(FLOW)]}, "werkt", "FORWARDED"),
        ({"hubble observe": ""}, "faalt", "geen stroom"),
        ({"hubble observe": NO_SOCKET}, "faalt", "hubble.sock: no such file"),
        ({"hubble observe": paris.KubectlError("error dialing backend: EOF")}, "niet getest", "dialing backend"),
        ({"part=config": paris.KubectlError('no matches for kind "CiliumNodeConfig"')}, "faalt", "no matches"),
        ({"part=config": paris.KubectlError("Unable to connect to the server")}, "niet getest", "Unable to connect"),
        ({"rollout status": paris.KubectlError("Error from server (Timeout): x")}, "niet getest", "Timeout"),
    ],
    ids=["flow", "no-flow", "socket", "backend", "no-crd", "no-api", "overloaded"],
)
def test_hubble_probe(
    rules: dict[str, object], outcome: str, text: str, paris_clock: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    """An answer of the cluster is a result with its literal message, and a fault of our own connection is not."""
    del paris_clock
    paris.main(["hubble"], HubbleCluster(NO_SOCKET, **rules))
    found, detail = hubble_result(capsys)
    assert found == outcome
    assert text in detail
    assert "zonder instelling: hubble observe: dial unix /var/run/cilium/hubble.sock: no such file" in detail
    assert "met instelling: " in detail


def test_hubble_baseline_keeps_the_literal_answer(paris_clock: list[float], capsys: pytest.CaptureFixture[str]) -> None:
    """A socket that exists and refuses is another answer than a socket that is absent."""
    del paris_clock
    refusal = paris.KubectlError(
        "dial unix /var/run/cilium/hubble.sock: connect: connection refused\ncommand terminated with exit code 1"
    )
    assert paris.main(["hubble"], HubbleCluster(refusal, **{"hubble observe": json.dumps(FLOW)})) == 0
    outcome, detail = hubble_result(capsys)
    assert outcome == "werkt"
    assert "connection refused" in detail
    assert "FORWARDED" in detail


def test_hubble_that_was_already_on(paris_clock: list[float], capsys: pytest.CaptureFixture[str]) -> None:
    """Flows without the setting are no proof of the setting, so it is not applied and Cilium does not restart."""
    del paris_clock
    cluster = HubbleCluster(json.dumps(FLOW), **{"get ciliumnodeconfigs": ""})
    assert paris.main(["hubble"], cluster) == 0
    outcome, detail = hubble_result(capsys)
    assert outcome == "werkt"
    assert "Hubble stond al aan" in detail
    assert "de instelling zelf is niet gemeten" in detail
    assert not cluster.count("part=config")
    assert not cluster.count("rollout restart")


def test_hubble_baseline_ignores_an_old_setting(paris_clock: list[float], capsys: pytest.CaptureFixture[str]) -> None:
    """A setting that a killed run left behind goes away, with a restart, before the baseline."""
    del paris_clock
    cluster = HubbleCluster(NO_SOCKET, **{"hubble observe": json.dumps(FLOW), "get ciliumnodeconfigs": SETTING})
    assert paris.main(["hubble"], cluster) == 0
    lines = [line for line, _ in cluster.calls]
    first = next(place for place, line in enumerate(lines) if "hubble observe" in line)
    assert any("delete ciliumnodeconfigs" in line for line in lines[:first])
    assert any("rollout restart" in line for line in lines[:first])
    assert hubble_result(capsys)[0] == "werkt"


@pytest.mark.parametrize(
    ("before", "rules", "text"),
    [
        (NO_SOCKET, {"exec hubble-client": " 000 6"}, "geen verkeer"),
        (paris.KubectlError("error dialing backend: EOF"), {}, "dialing backend"),
    ],
    ids=["no-traffic", "backend"],
)
def test_hubble_needs_a_clear_baseline(
    before: object, rules: dict[str, object], text: str, paris_clock: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    """Without a clear answer beforehand the setting is not applied, because success would prove nothing."""
    del paris_clock
    cluster = HubbleCluster(before, **rules)
    assert paris.main(["hubble"], cluster) == 1
    outcome, detail = hubble_result(capsys)
    assert outcome == "niet getest"
    assert text in detail
    assert not cluster.count("part=config")


def test_hubble_survives_a_lost_call(paris_clock: list[float], capsys: pytest.CaptureFixture[str]) -> None:
    """One failed exec for the traffic does not end the probe."""
    del paris_clock
    traffic = [paris.KubectlError("EOF"), f"{ADDRESS} 403 0"]
    cluster = HubbleCluster(NO_SOCKET, **{"hubble observe": json.dumps(FLOW), "exec hubble-client": traffic})
    assert paris.main(["hubble"], cluster) == 0
    assert hubble_result(capsys)[0] == "werkt"


@pytest.mark.parametrize(
    "rules",
    [{"hubble observe": NO_SOCKET}, {"rollout status": paris.KubectlError("timed out waiting for the condition")}],
    ids=["observe", "rollout"],
)
def test_hubble_failure_names_the_agent_log(
    rules: dict[str, object], paris_clock: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    """The log of the agent tells why Hubble does not answer, or why Cilium does not start."""
    del paris_clock
    log = 'level=info msg="hubble ok"\nlevel=error msg="Failed to launch hubble"\nlevel=error msg="other"'
    assert paris.main(["hubble"], HubbleCluster(NO_SOCKET, **rules, **{" logs ": log})) in {0, 1}
    outcome, detail = hubble_result(capsys)
    assert outcome == "faalt"
    assert "Failed to launch hubble" in detail


def test_retried_delete_still_restarts_cilium(paris_clock: list[float]) -> None:
    """A delete whose answer got lost finds nothing the second time, and Cilium still has to drop the setting."""
    del paris_clock
    cluster = FakeCluster(**{"get ciliumnodeconfigs": SETTING, "delete ciliumnodeconfigs": "No resources found\n"})
    assert paris.restore_cilium(cluster) == []
    assert cluster.index("delete ciliumnodeconfigs") < cluster.index("rollout restart")


def test_poll_counts_the_wait_for_an_answer(paris_clock: list[float]) -> None:
    """An answer that took 100 seconds, because kubectl had to try again, was not there earlier."""

    def ask() -> bool:
        paris_clock[0] = max(paris_clock[0], 1100)
        return True

    assert paris.poll(ask, bool, since=1000, limit=600) == (100, True)


def test_hubble_setting_goes_back(paris_clock: list[float], capsys: pytest.CaptureFixture[str]) -> None:
    """The setting is removed and Cilium restarts after it, and a failure there fails the step."""
    del paris_clock
    good = {"hubble observe": json.dumps(FLOW)}
    cluster = HubbleCluster(NO_SOCKET, **good)
    assert paris.main(["hubble"], cluster) == 0
    assert (
        cluster.index("hubble observe") < cluster.index("delete ciliumnodeconfigs") < cluster.index("rollout restart")
    )
    assert cluster.count("rollout restart") == 2
    no_crd = paris.KubectlError('the server doesn\'t have a resource type "ciliumnodeconfigs"')
    assert paris.main(["hubble"], HubbleCluster(NO_SOCKET, **good, **{"get ciliumnodeconfigs": no_crd})) == 0
    capsys.readouterr()
    failing = paris.KubectlError("Forbidden")
    assert paris.main(["hubble"], HubbleCluster(NO_SOCKET, **good, **{"delete ciliumnodeconfigs": failing})) == 1
    assert paris_results(capsys) == [("hubble", "werkt"), ("hubble opruimen", "faalt")]


@pytest.mark.parametrize(
    ("output", "reply"),
    [
        ("tekst\n200 0\n", OK),
        ("<Error><Code>AccessDenied</Code></Error>\n403 0\n", DENIED),
        ("\n000 28\n", NO_ANSWER),
        ("half\n200 18\n", NO_ANSWER),
        ("", NO_ANSWER),
    ],
)
def test_curl_output_gives_a_reply(output: str, reply: object) -> None:
    """The status counts only when curl ended without an error."""
    assert paris_cases.read_reply(output) == reply


S3_READ = "tekst\n200 0"
S3_REFUSED = "<Code>AccessDenied</Code>\n403 0"


@pytest.mark.parametrize(
    ("phase_name", "reader_a", "reader_b", "outcome", "code"),
    [
        # The policy takes about a minute, so the first answers are the old ones.
        ("allowed", [S3_REFUSED] * 13 + [S3_READ], S3_READ, "werkt", 0),
        ("allowed", S3_REFUSED, S3_READ, "faalt", 0),
        ("allowed", S3_REFUSED, S3_REFUSED, "niet getest", 1),
        ("allowed", "\n000 28", S3_READ, "niet getest", 1),
        ("denied", [S3_READ] * 13 + [S3_REFUSED], S3_READ, "werkt", 0),
        ("denied", S3_READ, S3_READ, "faalt", 0),
        ("denied", S3_REFUSED, S3_REFUSED, "niet getest", 1),
        ("denied", "<Code>InvalidAccessKeyId</Code>\n403 0", S3_READ, "niet getest", 1),
        ("denied", "<Code>InternalError</Code>\n500 0", S3_READ, "niet getest", 1),
    ],
)
def test_egress_probe(  # noqa: PLR0917 - one table for both phases
    phase_name: str, reader_a: object, reader_b: str, outcome: str, code: int,
    paris_clock: list[float], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """Only the answer of the policy counts, with a control from the same pod at the same time."""
    del paris_clock
    proof = tmp_path / "proof"
    if phase_name == "denied":
        proof.touch()
    monkeypatch.setenv("EU_CLOUD_SPIKE_EGRESS_PROOF", str(proof))
    monkeypatch.setenv("EU_CLOUD_SPIKE_CHANGED_AT", "1000")
    cluster = FakeCluster(**{" sh reader_a ": reader_a, " sh reader_b ": reader_b})
    assert paris.main(["egress-ip", phase_name], cluster) == code
    (found,) = paris_results(capsys)
    assert found[1] == outcome
    assert proof.exists() == (phase_name == "denied" or outcome == "werkt")


@pytest.mark.parametrize(("proven", "changed"), [(False, "1000"), (True, "")], ids=["no-proof", "failed-apply"])
def test_refusal_needs_the_allowed_phase(  # noqa: PLR0917 - three fixtures
    proven: bool, changed: str, paris_clock: list[float],  # noqa: FBT001
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    """A refusal says nothing when the pod was never allowed, or when the policy did not change."""
    del paris_clock
    if proven:
        (tmp_path / "proof").touch()
    monkeypatch.setenv("EU_CLOUD_SPIKE_EGRESS_PROOF", str(tmp_path / "proof"))
    monkeypatch.setenv("EU_CLOUD_SPIKE_CHANGED_AT", changed)
    cluster = FakeCluster(**{" sh reader_a ": S3_REFUSED, " sh reader_b ": S3_READ})
    assert paris.main(["egress-ip", "denied"], cluster) == 1
    assert paris_results(capsys) == [("egress-ip ander adres", "niet getest")]


@pytest.mark.parametrize(
    ("answer", "outcome", "code"),
    [(S3_READ, "werkt", 0), ("<Code>NoSuchKey</Code>\n404 0", "niet getest", 1), (S3_REFUSED, "niet getest", 1)],
)
def test_egress_control(
    answer: str, outcome: str, code: int, paris_clock: list[float], capsys: pytest.CaptureFixture[str]
) -> None:
    """The exit code tells the recipe whether it may change the policy."""
    del paris_clock
    assert paris.main(["egress-ip", "control"], FakeCluster(**{" sh reader_b ": answer})) == code
    assert paris_results(capsys) == [("egress-ip controle", outcome)]


def test_reader_keys_travel_on_stdin(paris_clock: list[float], capsys: pytest.CaptureFixture[str]) -> None:
    """No key of S3 is in an argument of kubectl or in the output, and the Secret goes away."""
    del paris_clock
    leak = paris.KubectlError("reader-a-secret 8.8.8.8 node.k8s.ovh.net")
    cluster = FakeCluster(**{" sh reader_b ": leak})
    paris.main(["egress-ip", "control"], cluster)
    assert "reader-a-secret" in cluster.calls[cluster.index("create -f -")][1]
    assert not [line for line, _ in cluster.calls if "reader-a-" in line or "reader-b-" in line]
    output = capsys.readouterr().out
    assert not [value for value in ("reader-a-secret", "8.8.8.8", "k8s.ovh.net") if value in output]
    assert "secret" in cluster.calls[-1][0]
    assert " delete " in cluster.calls[-1][0]


def volume_cluster(**rules: object) -> FakeCluster:
    """Return a cluster with four StorageClasses in which a PVC gets a volume."""
    return FakeCluster(
        **{
            "get storageclass": json.dumps(CLASSES),
            "jsonpath={.spec.volumeName}": "pv-1",
            "jsonpath={.spec.csi.volumeHandle}": "vol-1",
            "get events": '{"items": []}',
            **rules,
        }
    )


def test_every_class_gets_one_volume(
    paris_clock: list[float], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each class that goes away with its PVC is measured, and each PVC goes before the next one comes."""
    del paris_clock
    encrypted = iter([False, True])
    monkeypatch.setattr(
        paris,
        "read_api",
        lambda _path: json.dumps(
            {"currentState": {"volumeType": "CLASSIC", "encryption": {"enabled": next(encrypted)}}}
        ),
    )
    cluster = volume_cluster()
    assert paris.main(["volume"], cluster) == 0
    lines = [json.loads(line[7:]) for line in capsys.readouterr().out.splitlines()]
    assert [(line["subject"], line["outcome"]) for line in lines] == [
        ("mks", "werkt"),
        ("csi-plain", "faalt"),
        ("csi-luks", "werkt"),
    ]
    assert "standaard: csi-plain" in lines[0]["detail"]
    assert "csi-kept (Retain)" in lines[0]["detail"]
    steps = [
        "make" if stdin else "delete"
        for line, stdin in cluster.calls
        if "PersistentVolumeClaim" in stdin or " delete " in line
    ]
    assert steps == ["delete", "make", "delete", "make", "delete", "delete"]


def test_volume_falls_back_to_the_type(monkeypatch: pytest.MonkeyPatch, paris_clock: list[float]) -> None:
    """Version 1 of the API names LUKS in the type, for a volume that version 2 does not know."""
    del paris_clock

    def read(path: str) -> str:
        if path.startswith("/v2/"):
            msg = "404"
            raise ConnectionError(msg)
        return json.dumps({"type": path.rsplit("/", 1)[1]})

    monkeypatch.setattr(paris, "read_api", read)
    assert paris.read_volume("classic-luks").outcome == "werkt"
    assert paris.read_volume("classic").outcome == "faalt"
    assert "API v2 gaf geen antwoord" in paris.read_volume("classic").detail


@pytest.mark.parametrize(
    ("states", "text"),
    [
        ([None, None, {"volumeType": "CLASSIC", "encryption": {"enabled": True}}], "encryption.enabled"),
        ([None], "API v2 noemt de versleuteling niet"),
        ([{"volumeType": "CLASSIC", "encryption": None}], "API v2 noemt de versleuteling niet"),
    ],
    ids=["later", "never", "no-field"],
)
def test_volume_waits_for_its_state(
    states: list[object], text: str, monkeypatch: pytest.MonkeyPatch, paris_clock: list[float]
) -> None:
    """A new volume has no state for a moment, and an answer without the field is not a missing answer."""

    def read(path: str) -> str:
        if path.startswith("/v1/"):
            return json.dumps({"type": "classic-luks"})
        return json.dumps({"currentState": states.pop(0) if len(states) > 1 else states[0]})

    monkeypatch.setattr(paris, "read_api", read)
    verdict = paris.read_volume("vol-1")
    assert verdict.outcome == "werkt"
    assert text in verdict.detail
    assert paris_clock[0] - 1000 <= 60


def test_unbound_volume_shows_the_reason(paris_clock: list[float], capsys: pytest.CaptureFixture[str]) -> None:
    """A PVC without a volume is no result, and the PVC still goes."""
    del paris_clock
    events = json.dumps({"items": [{"message": "volume type not available"}]})
    cluster = volume_cluster(**{"Bound": paris.KubectlError("timed out"), "get events": events})
    assert paris.main(["volume"], cluster) == 1
    output = capsys.readouterr().out
    assert output.count("volume type not available") == 2
    assert cluster.index("Bound") < cluster.index(" delete ")


def test_left_volume_stops_the_next_class(
    paris_clock: list[float], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """While a volume does not go away no other one comes, and the step fails."""
    del paris_clock
    state = {"currentState": {"volumeType": "CLASSIC", "encryption": {"enabled": True}}}
    monkeypatch.setattr(paris, "read_api", lambda _path: json.dumps(state))
    left = {"items": [{"metadata": {"name": "pv-1"}, "spec": {"claimRef": {"namespace": "spike"}}}]}
    cluster = volume_cluster(**{"get persistentvolume -o json": ['{"items": []}', json.dumps(left)]})
    assert paris.main(["volume"], cluster) == 1
    assert paris_results(capsys) == [
        ("volume StorageClasses", "werkt"),
        ("volume versleuteld", "werkt"),
        ("volume versleuteld", "niet getest"),
        ("volume opruimen", "faalt"),
    ]


def test_slow_volume_still_goes(
    paris_clock: list[float], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A volume that needs ten minutes to detach, and one failed look at it, do not stop the next class."""
    state = {"currentState": {"volumeType": "CLASSIC", "encryption": {"enabled": True}}}
    monkeypatch.setattr(paris, "read_api", lambda _path: json.dumps(state))
    left = json.dumps({"items": [{"metadata": {"name": "pv-1"}, "spec": {"claimRef": {"namespace": "spike"}}}]})
    empty = '{"items": []}'
    looks = [empty, left, paris.KubectlError("Error from server (InternalError): etcd"), *[left] * 118, empty]
    start = paris_clock[0]
    assert paris.main(["volume"], volume_cluster(**{"get persistentvolume -o json": looks})) == 0
    assert paris_clock[0] - start == 600
    assert ("volume opruimen", "faalt") not in paris_results(capsys)


@pytest.mark.parametrize("step", ["network-policy", "volume", "egress-ip control", "hubble"])
def test_step_without_a_cluster(
    step: str, paris_clock: list[float], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without the kubeconfig of the spike no kubectl runs, so the current context stays out of use."""
    del paris_clock
    monkeypatch.setenv("EU_CLOUD_SPIKE_KUBECONFIG", "")
    cluster = FakeCluster()
    assert paris.main(step.split(), cluster) == 1
    assert paris_results(capsys) == [(step, "niet getest")]
    assert not cluster.calls


@pytest.mark.parametrize("arguments", [[], ["up"], ["egress-ip"], ["egress-ip", "other"]])
def test_unknown_paris_step_is_refused(arguments: list[str]) -> None:
    """A typing error starts nothing."""
    cluster = FakeCluster()
    assert paris.main(arguments, cluster) == 2
    assert not cluster.calls


def fake_kubectl(home: Path, body: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put a kubectl script in front of PATH."""
    (home / "kubectl").write_text(f"#!/bin/sh\n{body}\n")
    (home / "kubectl").chmod(0o755)
    monkeypatch.setenv("PATH", f"{home}:{paris.os.environ['PATH']}")


def test_kubectl_uses_the_own_kubeconfig(
    tmp_path: Path, paris_clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is named in the call, and a failure carries the literal message."""
    del paris_clock
    fake_kubectl(tmp_path, 'echo "$*"; cat; [ "$3" != bad ] || { echo "Forbidden: x" >&2; exit 1; }', monkeypatch)
    assert paris.run_kubectl(["get", "pod"], stdin="in") == "--kubeconfig /spike/kubeconfig get pod\nin"
    with pytest.raises(paris.KubectlError, match="Forbidden: x"):
        paris.run_kubectl(["bad"])


@pytest.mark.parametrize(
    ("message", "failures", "works"),
    [
        ("Unable to connect to the server: EOF", 3, True),
        ("Error from server: etcdserver: request timed out", 3, True),
        ("Unable to connect to the server: EOF", 1000, False),
    ],
    ids=["connection", "etcd", "lasting"],
)
def test_kubectl_waits_for_the_api_server(  # noqa: PLR0917 - three fixtures
    message: str,
    failures: int,
    works: bool,  # noqa: FBT001 - a value of the case
    tmp_path: Path,
    paris_clock: list[float],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A control plane that is away for a moment does not end a probe, and one that stays away does."""
    count = f"'{tmp_path}/count'"
    lost = f"echo '{message}' >&2; exit 1"
    fake_kubectl(
        tmp_path, f"echo x >> {count}; [ $(wc -l < {count}) -gt {failures} ] || {{ {lost}; }}; cat", monkeypatch
    )
    start = paris_clock[0]
    if works:
        assert paris.run_kubectl(["apply", "-f", "-"], stdin="in") == "in"
        assert "het cluster is even weg" in capsys.readouterr().out
        return
    with pytest.raises(paris.KubectlError, match="Unable to connect"):
        paris.run_kubectl(["apply", "-f", "-"], stdin="in")
    assert 180 <= paris_clock[0] - start <= 200


def test_hanging_kubectl_is_stopped(tmp_path: Path, paris_clock: list[float], monkeypatch: pytest.MonkeyPatch) -> None:
    """A kubectl that ignores signals does not hold the step, and no process stays behind."""
    del paris_clock
    pid_file = tmp_path / "pid"
    fake_kubectl(tmp_path, f"trap '' TERM ALRM INT; echo $$ > '{pid_file}'; exec sleep 30", monkeypatch)
    with pytest.raises(paris.KubectlError, match="geen antwoord"):
        paris.run_kubectl(["get", "pod"], limit=0.5)
    assert not Path(f"/proc/{pid_file.read_text().strip()}").exists()


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_signal_still_removes_the_volume(number: int, tmp_path: Path) -> None:
    """A signal while the PVC waits for its volume does not leave the PVC behind."""
    (tmp_path / "classes.json").write_text(json.dumps(CLASSES))
    (tmp_path / "kubectl").write_text(
        f"""#!/bin/sh
echo "$*" >> '{tmp_path}/calls'
case "$*" in
*"get storageclass"*) cat '{tmp_path}/classes.json' ;;
*"get persistentvolume -o json"*) echo '{{"items": []}}' ;;
*Bound*) touch '{tmp_path}/waiting'; exec sleep 30 ;;
esac
"""
    )
    (tmp_path / "kubectl").chmod(0o755)
    env = {**paris.os.environ, "PATH": f"{tmp_path}:{paris.os.environ['PATH']}", "PYTHONDONTWRITEBYTECODE": "1"}
    env |= {f"EU_CLOUD_SPIKE_{name}": value for name, value in PARIS_ENV.items()}
    # Fixed argv, no shell: every argument comes from this test module.
    with subprocess.Popen(  # noqa: S603
        [sys.executable, str(SPIKE / "paris.py"), "volume"], env=env, stdout=subprocess.DEVNULL
    ) as process:
        for _ in range(300):
            if (tmp_path / "waiting").exists():
                break
            time.sleep(0.1)
        process.send_signal(number)
        assert process.wait(timeout=30) == 128 + number
    calls = (tmp_path / "calls").read_text().splitlines()
    assert max(i for i, call in enumerate(calls) if "Bound" in call) < max(
        i for i, call in enumerate(calls) if " delete " in call
    )


def test_signal_does_not_stop_the_clean_up(tmp_path: Path) -> None:
    """A first signal while the last clean-up runs, sent to the whole group as Ctrl-C does, lets it finish."""
    (tmp_path / "kubectl").write_text(
        f"""#!/bin/sh
case "$*" in
*condition=Ready*) touch '{tmp_path}/started'; exit 1 ;;
*" delete "*) [ ! -e '{tmp_path}/started' ] || {{ touch '{tmp_path}/waiting'; sleep 1; touch '{tmp_path}/cleaned'; }} ;;
esac
"""
    )
    (tmp_path / "kubectl").chmod(0o755)
    env = {**paris.os.environ, "PATH": f"{tmp_path}:{paris.os.environ['PATH']}", "PYTHONDONTWRITEBYTECODE": "1"}
    env |= {f"EU_CLOUD_SPIKE_{name}": value for name, value in PARIS_ENV.items()}
    # Fixed argv, no shell: every argument comes from this test module.
    with subprocess.Popen(  # noqa: S603
        [sys.executable, str(SPIKE / "paris.py"), "network-policy"],
        env=env,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as process:
        for _ in range(300):
            if (tmp_path / "waiting").exists():
                break
            time.sleep(0.1)
        paris.os.killpg(process.pid, signal.SIGINT)
        output, _ = process.communicate(timeout=30)
    assert (tmp_path / "cleaned").exists()
    assert process.returncode == 1
    assert '"case": "network-policy", "outcome": "niet getest"' in output
