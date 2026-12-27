# SPDX-License-Identifier: MPL-2.0
"""Pure decisions of the S3 measurements of the EU cloud spike (#619).

Uses the standard library only. ``storage.py`` does the calls.
"""

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus

from cases import ExpectedRequest, LogEntry, Outcome, Reply, is_refusal, missing_requests, object_key

# After this time a request without a log line counts as lost.
LOG_LIMIT_SECONDS = 3 * 3600
# The answers of S3 can differ for a moment while a change spreads, so a conclusion needs this many equal polls.
STABLE_POLLS = 3
# With these codes S3 does not know the key, so the refusal says nothing about the policy.
KEY_ERROR_CODES = frozenset({"InvalidAccessKeyId", "SignatureDoesNotMatch"})
# The key field of a request on a bucket.
NO_KEY = "-"

HTTP_STATUS = re.compile(r"\bHTTP (\d{3})\b")
# DuckDB puts the code of S3 in the paragraph after the status, such as "(HTTP 403 Forbidden)\n\nAccessDenied: ...".
ERROR_CODE = re.compile(r"\(HTTP \d{3}[^)]*\)\s+(\w+): ")


@dataclass(frozen=True)
class Verdict:
    """Outcome of one case. ``decided`` is False when an unexpected answer kept the case from a conclusion."""

    outcome: Outcome
    detail: str
    decided: bool = True


@dataclass(frozen=True)
class Wait:
    """Duration of a change in seconds, or None at the limit, the time of the first poll and the last answers."""

    elapsed: float | None
    first_poll: float
    last: dict[str, Reply]


@dataclass(frozen=True)
class SavedRequest:
    """A request that ran while access logging was on. ``time`` is in epoch seconds."""

    request_id: str
    user: str
    operation: str
    key: str
    time: float


@dataclass(frozen=True)
class Delivery:
    """Access logging from one bucket to another.

    ``refusal`` is the reason when the setting is not on.
    ``planned`` is the number of requests that the start wanted to do.
    ``owners`` holds the canonical ID per user, for the users whose ID is known.
    """

    source: str
    target: str
    prefix: str
    set_at: float
    refusal: str | None
    requests: list[SavedRequest]
    owners: dict[str, str]
    planned: int


def is_success(reply: Reply) -> bool:
    """Return whether the status is a 2xx."""
    return HTTPStatus.OK <= reply.status < HTTPStatus.MULTIPLE_CHOICES


def answer(reply: Reply) -> str:
    """Return the status and the literal error code."""
    if reply.status == 0:
        return "geen antwoord"
    text = f"HTTP {reply.status} {reply.code or ''}".strip()
    return f"{text} (over de checksum van de aanvraag)" if reply.checksum_error else text


def is_clear(reply: Reply) -> bool:
    """Return whether the answer says something about the purpose of the request, also when S3 did not accept it."""
    if reply.checksum_error:
        return False
    # NotImplemented comes with HTTP 501, and says that S3 does not know the feature.
    return 0 < reply.status < HTTPStatus.INTERNAL_SERVER_ERROR or reply.code == "NotImplemented"


def is_policy_refusal(reply: Reply) -> bool:
    """Return whether S3 knows the key and refuses what it asks."""
    return is_refusal(reply) and reply.code not in KEY_ERROR_CODES


def undecided(reply: Reply) -> Verdict:
    """Return the verdict on an answer that is neither a success nor a refusal."""
    return Verdict("niet getest", f"onverwacht antwoord: {answer(reply)}", decided=False)


def judge_setting(reply: Reply, setting: str) -> Verdict:
    """Judge a change of a bucket; an answer of S3 that it does not accept the setting is also an outcome."""
    if is_success(reply):
        return Verdict("werkt", f"{setting}: {answer(reply)}")
    if not is_clear(reply):
        return undecided(reply)
    return Verdict("faalt", f"S3 weigert {setting}: {answer(reply)}")


def duckdb_reply(message: str) -> Reply:
    """Return the HTTP status and the S3 error code in an error message of DuckDB."""
    status = HTTP_STATUS.search(message)
    code = ERROR_CODE.search(message)
    return Reply(int(status[1]) if status else 0, code[1] if code else None)


# ─── Source address ──────────────────────────────────────────────────────────


def judge_allowed(reply: Reply) -> Verdict:
    """Judge a request that the policy allows."""
    if is_success(reply):
        return Verdict("werkt", answer(reply))
    if is_policy_refusal(reply):
        return Verdict("faalt", f"geweigerd, terwijl de policy dit toestaat: {answer(reply)}")
    return undecided(reply)


def judge_outside(reply: Reply, *, worked_before: bool, waited: bool, control: Reply) -> Verdict:
    """Judge a request from an address outside the allowed ranges.

    Args:
        reply: The answer to the request.
        worked_before: Whether the same request worked from an allowed address.
        waited: Whether the polls ended with the refusal or at their limit, so that the policy had its time to spread.
        control: The answer to the same request with a key that has no address condition.
    """
    if not worked_before:
        return Verdict("niet getest", "dezelfde aanvraag slaagde niet vanaf het toegestane adres")
    if not is_success(control):
        return Verdict("niet getest", f"de sleutel zonder adresregel slaagt niet: {answer(control)}")
    if is_policy_refusal(reply):
        return Verdict("werkt", f"geweigerd buiten allowed_cidrs: {answer(reply)}")
    if is_success(reply) and not waited:
        return Verdict("niet getest", "nog toegelaten, maar op het ingaan van de policy is niet gewacht")
    if is_success(reply):
        return Verdict("faalt", f"toegelaten buiten allowed_cidrs: {answer(reply)}")
    return undecided(reply)


def judge_owner_outside(history: list[tuple[float, Reply]], *, worked_before: bool, reader: Reply) -> Verdict:
    """Judge whether an implicit refusal does not hold for the bucket owner, as the IAM guide says.

    The owner has a policy of its own, which can start later than the one of the reader.

    Args:
        history: The answers to the owner during the settling time, each with its time in seconds since the start.
        worked_before: Whether the same request worked from an allowed address.
        reader: The answer to the same request with a key of another user under the same condition.
    """
    missing = None
    if not worked_before:
        missing = "dezelfde aanvraag slaagde niet vanaf het toegestane adres"
    elif not history:
        missing = "de eigenaar is niet gevolgd na een weigering van reader_a"
    elif not is_policy_refusal(reader):
        missing = f"reader_a is zelf niet geweigerd: {answer(reader)}"
    if missing:
        return Verdict("niet getest", missing)
    seconds, last = history[-1]
    since = stable_since([(moment, is_policy_refusal(reply)) for moment, reply in history], STABLE_POLLS)
    if since is not None:
        turn = min(moment for moment, reply in history if is_policy_refusal(reply))
        detail = f"de regel klopt niet, de eigenaar is geweigerd vanaf {turn:.0f} s na reader_a: {answer(last)}"
        return Verdict("faalt", detail)
    if any(is_policy_refusal(reply) for _, reply in history):
        return Verdict(
            "niet getest", f"wisselende antwoorden aan de eigenaar, het laatste: {answer(last)}", decided=False
        )
    if is_success(last):
        detail = f"de regel klopt, de eigenaar komt er {seconds:.0f} s na de weigering van reader_a nog in"
        return Verdict("werkt", f"{detail}: {answer(last)}")
    return undecided(last)


def stable_since(samples: list[tuple[float, bool]], needed: int) -> float | None:
    """Return the time of the first of the last ``needed`` samples when all of them are True, else None."""
    last = samples[-needed:]
    if len(last) < needed or not all(changed for _, changed in last):
        return None
    return last[0][0]


def judge_change(
    wait: Wait, limit: float, wanted: Callable[[Reply], bool], opposite: Callable[[Reply], bool]
) -> Verdict:
    """Judge how long a change of the policy took, counted from the end of the apply.

    Args:
        wait: The result of the polls.
        limit: The time after which the polls stopped, in seconds.
        wanted: Whether an answer shows the new policy.
        opposite: Whether an answer shows the old policy.
    """
    if wait.elapsed is None:
        last = ", ".join(f"{operation}: {answer(reply)}" for operation, reply in wait.last.items())
        pending = [reply for reply in wait.last.values() if not wanted(reply)]
        if pending and all(opposite(reply) for reply in pending):
            return Verdict("faalt", f"na {limit:.0f} s nog niet ingegaan, laatste antwoorden: {last}")
        return Verdict("niet getest", f"onduidelijk na {limit:.0f} s, laatste antwoorden: {last}", decided=False)
    if wait.elapsed <= wait.first_poll:
        return Verdict(
            "werkt", f"binnen {wait.elapsed:.0f} s na de apply, al bij de eerste meting, met {', '.join(wait.last)}"
        )
    detail = f"{wait.elapsed:.0f} s na de apply, eerste meting na {wait.first_poll:.0f} s, met {', '.join(wait.last)}"
    return Verdict("werkt", detail)


# ─── Encryption ──────────────────────────────────────────────────────────────


def judge_encryption(stored: str | None, wanted: str | None) -> Verdict:
    """Judge the encryption that S3 reports for an object; without ``wanted`` any encryption counts."""
    if stored is None:
        return Verdict("faalt", "S3 meldt geen versleuteling voor dit object")
    if wanted is not None and stored != wanted:
        return Verdict("faalt", f"ServerSideEncryption is {stored}, verwacht {wanted}")
    return Verdict("werkt", f"ServerSideEncryption is {stored}")


def judge_kms(reply: Reply, stored: str | None, used_key: str | None, wanted_key: str) -> Verdict:
    """Judge a write with a customer key.

    Args:
        reply: The answer to the write.
        stored: The encryption that S3 reports for the object.
        used_key: The key that S3 reports for the object: an ID or an ARN.
        wanted_key: The ID of the customer key.
    """
    if is_success(reply):
        verdict = judge_encryption(stored, "aws:kms")
        if verdict.outcome != "werkt" or used_key == wanted_key or (used_key or "").endswith(f"/{wanted_key}"):
            return verdict
        reason = "noemt een andere sleutel" if used_key else "noemt geen sleutel"
        return Verdict("niet getest", f"S3 meldt aws:kms maar {reason}, dus de klantsleutel is niet bewezen")
    if not is_clear(reply):
        return undecided(reply)
    if reply.code == "NotImplemented":
        return Verdict("faalt", f"OVHcloud kent geen klantsleutels: {answer(reply)}")
    return Verdict("niet getest", f"een fout over de sleutel of het recht beslist verschil 1 niet: {answer(reply)}")


# ─── Access log ──────────────────────────────────────────────────────────────


def describe_gap(requests: list[SavedRequest], lost: set[str]) -> str:
    """Return how many requests have no log line, and how many of those ran before the first one that has."""
    found = [request.time for request in requests if request.request_id not in lost]
    if not found:
        return "nog geen regel van onze aanvragen"
    early = sum(request.request_id in lost and request.time < min(found) for request in requests)
    return f"{len(lost)} van {len(requests)} aanvragen ontbreken, {early} daarvan van voor de eerste gelogde aanvraag"


def judge_delivery(plan: Delivery, entries: list[LogEntry], first_log: float | None, now: float) -> Verdict:
    """Judge the delay and the completeness of one delivery.

    Args:
        plan: The setting and its requests.
        entries: The log entries in the target bucket.
        first_log: The time of the first log object in epoch seconds, or None without one.
        now: The time of the check in epoch seconds.
    """
    if plan.refusal is not None or not plan.requests:
        reason = f"logging staat niet aan: {plan.refusal}" if plan.refusal else "geen aanvraag met request-ID bewaard"
        return Verdict("niet getest", reason)
    age = now - plan.set_at
    final = age >= LOG_LIMIT_SECONDS
    if first_log is None:
        if final:
            return Verdict("faalt", f"na {age:.0f} s nog geen logobject")
        return Verdict("niet getest", f"nog geen log na {age:.0f} s, draai access-log-check later opnieuw")
    delay = f"eerste logobject {first_log - plan.set_at:.0f} s na de instelling, gemeten na {age:.0f} s"
    if len(plan.requests) < plan.planned:
        delay = f"{len(plan.requests)} van {plan.planned} geplande aanvragen gelukt; {delay}"
    expected = [ExpectedRequest(request.request_id, request.operation, request.key) for request in plan.requests]
    lost = {request.request_id for request in missing_requests(expected, entries)}
    if not lost:
        return Verdict("werkt", f"alle {len(expected)} aanvragen staan in het log; {delay}")
    # A line with our key and another ID means that the log uses another ID. Every bucket request has key -.
    same_keys = {object_key(entry) for entry in entries} & {request.key for request in expected} - {NO_KEY}
    if len(lost) == len(expected) and same_keys:
        return Verdict("niet getest", f"geen enkel request-ID komt overeen, vergelijk een regel met de hand; {delay}")
    return Verdict("faalt" if final else "niet getest", f"{describe_gap(plan.requests, lost)}; {delay}")


def judge_own_ids(seen: dict[str, set[str]]) -> Verdict:
    """Judge whether each user has exactly one ID in the log that no other user has."""
    if len(seen) == 1:
        return Verdict(
            "niet getest", "het log noemt niet in elke regel een bekend ID, en heeft regels van maar een gebruiker"
        )
    names = [name for found in seen.values() for name in found]
    shared = sorted(user for user, found in seen.items() if len(found) > 1 or names.count(min(found)) > 1)
    if shared:
        return Verdict("faalt", f"geen eigen ID in het log voor {', '.join(shared)}")
    detail = f"het log noemt niet in elke regel een bekend ID, en geeft elk van {len(seen)} gebruikers een eigen ID"
    return Verdict("werkt met omweg", detail)


def judge_requesters(plan: Delivery, entries: list[LogEntry]) -> Verdict:
    """Judge whether each log line names the user that sent the request.

    When the log names none of the known IDs, each user must have exactly one ID that no other user has.
    """
    users = {request.request_id: request.user for request in plan.requests}
    seen: defaultdict[str, set[str]] = defaultdict(set)
    lines = [entry for entry in entries if entry.request_id in users]
    for entry in lines:
        seen[users[entry.request_id]].add(entry.requester)
    if not seen:
        return Verdict("niet getest", "geen logregel van onze aanvragen om te vergelijken")
    if any(NO_KEY in found for found in seen.values()):
        return Verdict("faalt", "een regel noemt geen gebruiker")
    # Equal IDs are the one of the bucket owner, and name no user.
    owners = plan.owners if len(set(plan.owners.values())) == len(plan.owners) > 1 else {}
    others = {user: {owner for name, owner in owners.items() if name != user} for user in seen}
    wrong = sorted(user for user, found in seen.items() if found & others[user])
    if wrong:
        return Verdict("faalt", f"requester klopt niet voor {', '.join(wrong)}")
    if all(found == {owners.get(user)} for user, found in seen.items()):
        return Verdict("werkt", f"{len(lines)} regels noemen de gebruiker van de aanvraag")
    return judge_own_ids(seen)
