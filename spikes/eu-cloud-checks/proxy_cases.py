# SPDX-License-Identifier: MPL-2.0
"""Pure part of the S3 proxy tests of the EU cloud spike (#619): candidates, their configuration and the verdicts.

Uses the standard library only. ``proxy.py`` does the calls.
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from cases import HARD_TESTS, TEST_ORDER, Reply, Result, is_refusal, skipped_after
from storage_cases import Verdict, answer, is_success

ISSUER = "https://zitadel"
LAYERS = ("bronze", "silver")
OPERATIONS = ("get", "put", "list", "copy", "batch-delete")
# The shortest term that Versity and Multistore give.
KEY_SECONDS = 900
EXPIRY_WAIT_SECONDS = 960
# The clock of the proxy and that of the runner are one clock, so this covers the call only.
LIFETIME_MARGIN_SECONDS = 5

MULTISTORE_ACTIONS = (
    "get_object",
    "head_object",
    "put_object",
    "delete_object",
    "list_bucket",
    "create_multipart_upload",
    "upload_part",
    "complete_multipart_upload",
    "abort_multipart_upload",
)
MULTISTORE_MAX_SECONDS = 3600
OBJECT_ACTIONS = (
    "s3:GetObject",
    "s3:PutObject",
    "s3:DeleteObject",
    "s3:AbortMultipartUpload",
    "s3:ListMultipartUploadParts",
)

REGO = """package s3

import rego.v1

default allow := false

prefixes := {{
{prefixes}
}}

# A copy names its target only, because S3 Sentinel does not send the source.
allow if {{
	input.bucket == {bucket}
	startswith(input.key, prefixes[input.principal])
}}

# S3 Sentinel sends no prefix of a list and no keys of a batch delete, so a policy can only allow them for the whole
# bucket or for nobody. Without them DuckDB has no glob, and DuckLake cannot clean up.
allow if {{
	input.bucket == {bucket}
	prefixes[input.principal]
	input.action in {{"ListObjects", "ListObjectsV2", "DeleteObjects"}}
}}
"""

LOG_PREFIX = re.compile(r"^(\S+?)-\d+\s+\| ?(.*)$")
REQUEST_ID = re.compile(r"\brequest_id=([\w-]+)")
ALLOWED = re.compile(r'\bstatus=200\b| 200 - |"result": ?true')
DENIED = re.compile(r'\bstatus=403\b| 403 |AccessDenied|\bdenied\b|"result": ?false')
# The recipe writes this line after the log, and only when the log command succeeds.
LOG_END = "eu-cloud-spike: end of log"
# The services that a candidate consists of. OPA is a product of its own.
OWN_SERVICES = {"versity": ("versity", "versity-iam")}
# Why a candidate lets one of these operations through, when its policy cannot stop them.
BLIND_OPERATIONS = ("list", "copy", "batch-delete")
LAYER_NOTES = {
    "s3sentinel": "OPA krijgt van S3 Sentinel geen prefix van een lijst, geen bron van een kopie en geen keys van een "
    "batch-delete, dus geen policy kan die per laag weigeren"
}
# The documentation of a log beside the one of the proxy.
WAYS_AROUND = {"s3sentinel": "https://www.openpolicyagent.org/docs/management-decision-logs"}


# ─── Candidates and their configuration ──────────────────────────────────────


@dataclass(frozen=True)
class Candidate:
    """An S3 proxy. Its name is also the name of its Compose service."""

    name: str
    s3_url: str
    sts_url: str
    role_arn: Callable[[str], str]


def role_arn(layer: str) -> str:
    """Return the ARN of the role of a layer. Versity makes this form, and boto3 asks for at least 20 characters."""
    return f"arn:aws:iam::000000000000:role/{layer}"


CANDIDATES: dict[str, Candidate] = {
    candidate.name: candidate
    for candidate in (
        Candidate("versity", "http://versity:7070", "http://versity-iam:7080", role_arn),
        # The server registers its STS on this path only.
        Candidate("multistore", "http://multistore:8080", "http://multistore:8080/.sts", role_arn),
        # S3 Sentinel ignores the role, and decides on the subject.
        Candidate("s3sentinel", "http://s3sentinel:8080", "http://s3sentinel:8090", role_arn),
    )
}


def render_multistore(subjects: Mapping[str, str], audience: str, bucket: str) -> str:
    """Return the configuration of Multistore, with one role per layer.

    The bucket comes last, so that ``render_backend`` can follow it.

    Args:
        subjects: The ``sub`` claim per layer.
        audience: The ID of the Zitadel project.
        bucket: The bucket on OVHcloud, which keeps its name.
    """
    # A JSON string or list of strings is also valid TOML.
    roles = [
        f"""[[roles]]
role_id = {json.dumps(role_arn(layer))}
name = {json.dumps(layer)}
trusted_oidc_issuers = {json.dumps([ISSUER])}
required_audiences = {json.dumps([audience])}
subject_conditions = {json.dumps([subject])}
max_session_duration_secs = {MULTISTORE_MAX_SECONDS}

[[roles.allowed_scopes]]
bucket = {json.dumps(bucket)}
prefixes = {json.dumps([f"{layer}/"])}
actions = {json.dumps(MULTISTORE_ACTIONS)}
"""
        for layer, subject in subjects.items()
    ]
    buckets = f"""[[buckets]]
name = {json.dumps(bucket)}
backend_type = "s3"
anonymous_access = false
allowed_roles = {json.dumps([role_arn(layer) for layer in subjects])}
"""
    return "\n".join([*roles, buckets])


def render_backend(options: Mapping[str, str]) -> str:
    """Return the backend options of the last bucket. They hold the key of the proxy."""
    lines = [f"{name} = {json.dumps(value)}" for name, value in options.items()]
    return "\n".join(["", "[buckets.backend_options]", *lines, ""])


def render_rego(subjects: Mapping[str, str], bucket: str) -> str:
    """Return the policy of OPA for S3 Sentinel, with one prefix per subject."""
    prefixes = "\n".join(f'\t{json.dumps(subject)}: "{layer}/",' for layer, subject in subjects.items())
    return REGO.format(prefixes=prefixes, bucket=json.dumps(bucket))


def trust_policy(provider: str, audience: str, subject: str) -> dict[str, object]:
    """Return the trust policy of a Versity role: one subject, and a token for the project."""
    host = ISSUER.removeprefix("https://")
    statement = {
        "Effect": "Allow",
        "Principal": {"Federated": provider},
        "Action": "sts:AssumeRoleWithWebIdentity",
        "Condition": {"StringEquals": {f"{host}:aud": audience, f"{host}:sub": subject}},
    }
    return {"Version": "2012-10-17", "Statement": [statement]}


def role_policy(bucket: str, layer: str) -> dict[str, object]:
    """Return the rights of a Versity role: the objects of one layer, and a list of that prefix."""
    arn = f"arn:aws:s3:::{bucket}"
    statements = [
        {"Effect": "Allow", "Action": list(OBJECT_ACTIONS), "Resource": f"{arn}/{layer}/*"},
        {
            "Effect": "Allow",
            "Action": "s3:ListBucket",
            "Resource": arn,
            "Condition": {"StringLike": {"s3:prefix": f"{layer}/*"}},
        },
    ]
    return {"Version": "2012-10-17", "Statement": statements}


# ─── The knockout ────────────────────────────────────────────────────────────


def knockout(candidate: str, runners: Mapping[str, Callable[[], Result]]) -> list[Result]:
    """Run the tests in their order, and stop at a hard test that fails.

    Args:
        candidate: The name of the proxy.
        runners: The test per name. The one of ``audit`` only does its requests.

    Returns:
        One result per test. ``niet getest`` does not stop the run, because it says nothing about the candidate.
    """
    results: list[Result] = []
    for case in TEST_ORDER:
        result = runners[case]()
        results.append(result)
        if case in HARD_TESTS and result.outcome == "faalt":
            return results + skipped_after(candidate, case, set(TEST_ORDER[: len(results)]))
    return results


# ─── Verdicts ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Attempt:
    """One operation on a layer. ``done`` is its effect, seen without the proxy where that is possible."""

    reply: Reply
    done: bool
    refused: bool


@dataclass(frozen=True)
class Work:
    """What a piece of work in DuckDB gave: a text, or the error that ended it."""

    text: str
    error: str | None


@dataclass(frozen=True)
class Expiry:
    """The answers before and after the end of a key. ``lifetime`` and ``waited`` are in seconds.

    ``renewed`` is a request of boto3 with a new key.
    ``same_connection`` and ``new_connection`` are reads of DuckDB with that new key.
    ``same_connection`` holds a second read when the first one failed.
    """

    lifetime: float
    waited: float
    before: dict[str, Reply]
    expired: dict[str, Reply]
    renewed: Reply
    same_connection: list[Reply]
    new_connection: Reply


def unsure(detail: str) -> Verdict:
    """Return the verdict on a measurement that says nothing about the candidate."""
    return Verdict("niet getest", detail, decided=False)


def describe(attempts: Mapping[str, Attempt]) -> str:
    """Return every operation with its answer."""
    return ", ".join(
        f"{name} {answer(attempt.reply)}{' met AccessDenied per key' if attempt.reply.denied_keys else ''}"
        for name, attempt in attempts.items()
    )


def judge_layers(
    direct: Mapping[str, Attempt], own: Mapping[str, Attempt], other: Mapping[str, Attempt], *, alive: bool
) -> Verdict:
    """Judge what a key of bronze can do in silver. An operation that got through decides, also next to a broken control.

    Args:
        direct: The operations on silver with the key of the proxy, without the proxy.
        own: The operations on bronze through the proxy.
        other: The operations on silver through the proxy.
        alive: Whether the key still worked on bronze afterwards.
    """
    broken = [
        f"{label}: {describe(failed)}"
        for label, attempts in (
            ("de sleutel van de proxy kan dit zelf al niet", direct),
            ("op brons zelf lukt niet", own),
        )
        if (failed := {name: attempt for name, attempt in attempts.items() if not attempt.done})
    ]
    through = {name: attempt for name, attempt in other.items() if attempt.done}
    refused = {name: attempt for name, attempt in other.items() if attempt.refused and not attempt.done}
    unclear = {name: attempt for name, attempt in other.items() if name not in through and name not in refused}
    parts = [
        f"{label}: {describe(attempts)}"
        for label, attempts in (("gelukt op zilver", through), ("onduidelijk", unclear), ("geweigerd", refused))
        if attempts
    ]
    if through:
        return Verdict("faalt", "; ".join([*parts, *broken]))
    if broken:
        return unsure("; ".join(broken))
    if unclear:
        return unsure("; ".join(parts))
    if not alive:
        return unsure("de sleutel van brons werkte na afloop niet meer, dus de weigeringen zeggen niets")
    return Verdict("werkt", "; ".join([*parts, "op brons lukken alle vijf"]))


def explain_layers(candidate: str, verdict: Verdict, other: Mapping[str, Attempt]) -> Verdict:
    """Return a verdict of ``judge_layers`` with the known reason why one of ``BLIND_OPERATIONS`` got through."""
    if candidate not in LAYER_NOTES or not any(other[name].done for name in BLIND_OPERATIONS):
        return verdict
    return replace(verdict, detail=f"{verdict.detail}; {LAYER_NOTES[candidate]}")


def judge_engine(direct: Work, tries: list[Work], controls: list[Reply]) -> Verdict:
    """Judge work of DuckDB through the proxy.

    Args:
        direct: The same work without the proxy.
        tries: The work through the proxy, a second time when the first one failed.
        controls: Requests of boto3 with the same key, before and after the tries.
    """
    if direct.error is not None:
        return unsure(f"zonder proxy lukt het ook niet: {direct.error}")
    last = tries[-1]
    if len(tries) == 1 and last.error is None:
        return Verdict("werkt", last.text)
    if last.error is None:
        return unsure(f"wisselend, de tweede keer lukte het wel: {tries[0].error}")
    if not all(is_success(reply) for reply in controls):
        return unsure(f"de sleutel werkt ook met boto3 niet ({', '.join(map(answer, controls))}): {last.error}")
    return Verdict("faalt", f"{len(tries)} keer mislukt, zonder proxy en met boto3 lukt het wel: {last.error}")


def judge_forged(before: Reply, forged: Reply, after: Reply) -> Verdict:
    """Judge a real session token with a wrong secret key, between two requests with the real secret key."""
    if not (is_success(before) and is_success(after)):
        return unsure(f"de echte sleutel werkte niet: {answer(before)} vooraf, {answer(after)} erna")
    if is_success(forged):
        return Verdict("faalt", f"de proxy controleert de handtekening niet: {answer(forged)}")
    if is_refusal(forged):
        return Verdict("werkt", f"geweigerd: {answer(forged)}")
    return unsure(f"onverwacht antwoord: {answer(forged)}")


def expiry_doubt(expiry: Expiry) -> str | None:
    """Return why a refusal of the old key would say nothing, or None when all controls hold."""
    if not all(is_success(reply) for reply in expiry.before.values()):
        texts = ", ".join(f"{client} {answer(reply)}" for client, reply in expiry.before.items())
        return f"de sleutel werkte vooraf niet: {texts}"
    if expiry.lifetime > KEY_SECONDS + LIFETIME_MARGIN_SECONDS:
        return f"de proxy gaf een sleutel van {expiry.lifetime:.0f} s, gevraagd was {KEY_SECONDS} s"
    if not is_success(expiry.renewed):
        return f"een nieuwe sleutel werkt ook niet, dus de weigering zegt niets: {answer(expiry.renewed)}"
    return None


def refuses_key(reply: Reply, known: Reply) -> bool:
    """Return whether an answer to DuckDB refuses its key, given the refusal of an expired key to boto3.

    DuckDB asks with HEAD first, and that answer has no body with a code. The same status is then the same refusal.
    """
    return is_refusal(reply) or (reply.code is None and reply.status == known.status)


def judge_new_key(expiry: Expiry, refused: str) -> Verdict:
    """Judge how DuckDB goes on with a new key, after a refusal of the old one."""
    if is_success(expiry.same_connection[0]):
        return Verdict("werkt", f"{refused}; dezelfde verbinding van DuckDB gaat verder met een nieuwe sleutel")
    if not is_success(expiry.new_connection):
        return unsure(f"{refused}; DuckDB werkt met de nieuwe sleutel nergens: {answer(expiry.new_connection)}")
    reasons = ", ".join(map(answer, expiry.same_connection))
    if len(expiry.same_connection) > 1 and all(
        refuses_key(reply, expiry.expired["boto3"]) for reply in expiry.same_connection
    ):
        return Verdict("faalt", f"{refused}; DuckDB kan alleen in een nieuwe verbinding verder: {reasons}")
    return unsure(f"{refused}; dezelfde verbinding van DuckDB geeft geen herhaalde weigering: {reasons}")


def judge_expiry(expiry: Expiry) -> Verdict:
    """Judge the end of a key and the way on with a new one."""
    if doubt := expiry_doubt(expiry):
        return unsure(doubt)
    texts = ", ".join(f"{client} {answer(reply)}" for client, reply in expiry.expired.items())
    boto, duck = expiry.expired["boto3"], expiry.expired["DuckDB"]
    if is_success(boto):
        return Verdict("faalt", f"de sleutel van {KEY_SECONDS} s werkt na {expiry.waited:.0f} s nog: {texts}")
    if is_refusal(boto) and is_success(duck):
        return unsure(
            f"alleen DuckDB leest na {expiry.waited:.0f} s nog, wat op een cache aan onze kant wijst: {texts}"
        )
    if not is_refusal(boto) or not refuses_key(duck, boto):
        return unsure(f"onverwacht antwoord na {expiry.waited:.0f} s: {texts}")
    refused = f"na {expiry.waited:.0f} s geweigerd: {texts}"
    return judge_new_key(expiry, refused)


# ─── The audit log ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class AuditRequest:
    """A request that the log must show. The key is unique, so its lines belong to this request."""

    action: str
    key: str
    allowed: bool


@dataclass(frozen=True)
class Audit:
    """The requests of ``audit``, with the user that did them, as the ``sub`` claim and as the ID of its key."""

    subject: str
    key_id: str
    bucket: str
    requests: list[AuditRequest]


def lines_by_service(text: str) -> dict[str, list[str]]:
    """Return the lines of ``docker compose logs`` per service."""
    services: dict[str, list[str]] = {}
    for line in text.splitlines():
        if match := LOG_PREFIX.match(line):
            services.setdefault(match[1], []).append(match[2])
    return services


def lines_of(request: AuditRequest, lines: list[str]) -> str:
    """Return the lines that name the key, and the lines with the same request ID."""
    ids = {found for line in lines if request.key in line for found in REQUEST_ID.findall(line)}
    return "\n".join(line for line in lines if request.key in line or not ids.isdisjoint(REQUEST_ID.findall(line)))


def missing_fields(audit: Audit, request: AuditRequest, lines: list[str]) -> list[str]:
    """Return what the log does not name for one request."""
    text = lines_of(request, lines)
    result = ALLOWED if request.allowed else DENIED
    found = {
        "gebruiker": re.search(rf"\b{re.escape(audit.subject)}\b", text) is not None,
        "actie": request.action in text,
        "bucket": audit.bucket in text,
        "key": request.key in text,
        "resultaat": result.search(text) is not None,
    }
    return [name for name, present in found.items() if not present]


def gaps(audit: Audit, lines: list[str]) -> list[str]:
    """Return a text per request that the log does not show in full."""
    texts = []
    for request in audit.requests:
        if missing := missing_fields(audit, request, lines):
            kind = "toegestaan" if request.allowed else "geweigerd"
            texts.append(f"{request.action} ({kind}) mist {', '.join(missing)}")
    return texts


def log_doubt(candidate: str, audit: Audit, text: str) -> str | None:
    """Return why a missing field in the log would say nothing, or None when the log is usable."""
    if text.splitlines()[-1:] != [LOG_END]:
        return "het lezen van het log is afgebroken, dus wat ontbreekt zegt niets"
    if candidate not in lines_by_service(text):
        return f"het log van {candidate} is leeg"
    if not any(request.key in text for request in audit.requests):
        return (
            "geen enkele key van de aanvragen staat in het log: het product logt geen keys, of dit is het verkeerde log"
        )
    return None


def judge_audit(candidate: str, audit: Audit, text: str) -> Verdict:
    """Judge whether the log names the user, the action, the bucket, the key and the result of every request.

    Args:
        candidate: The name of the proxy.
        audit: The requests that ran.
        text: The output of ``docker compose logs`` for the proxy and its helper, with ``LOG_END`` as its last line.

    Returns:
        ``werkt met omweg`` when only the log of the helper completes the picture.
    """
    if doubt := log_doubt(candidate, audit, text):
        return unsure(doubt)
    services = lines_by_service(text)
    lines = [line for service in OWN_SERVICES.get(candidate, (candidate,)) for line in services.get(service, [])]
    everything = [line for found in services.values() for line in found]
    own = gaps(audit, lines)
    if not own:
        return Verdict("werkt", f"{len(audit.requests)} aanvragen met gebruiker, actie, bucket, key en resultaat")
    if candidate in WAYS_AROUND and not gaps(audit, everything):
        return Verdict(
            "werkt met omweg",
            f"alleen compleet met het beslislog van OPA ({WAYS_AROUND[candidate]}), dat de beslissing geeft en niet het "
            f"antwoord van S3; het eigen log: {'; '.join(own)}",
        )
    if not any("gebruiker" in gap for gap in own):
        return Verdict("faalt", "; ".join(own))
    notes = []
    if any(audit.key_id in lines_of(request, lines) for request in audit.requests):
        notes.append("bij de aanvraag staat wel de tijdelijke sleutel-ID")
    if any(audit.subject in line for line in lines):
        notes.append("de gebruiker staat wel los in het log, in een regel zonder key of request-ID")
    return Verdict("faalt", "; ".join([*own, *notes]))
