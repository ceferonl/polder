# SPDX-License-Identifier: MPL-2.0
"""Pure part of the follow-up tests of Versity in the EU cloud spike (#619): summaries and verdicts.

Uses the standard library only. ``followup.py`` does the calls.
"""

import itertools
import math
import re
import statistics
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from cases import Reply, is_refusal
from proxy_cases import LOG_END, unsure
from storage_cases import Verdict, answer, is_policy_refusal, is_success

type Route = Literal["direct", "proxy"]
type Action = Literal["schrijven", "lezen"]

ROUTES: tuple[Route, ...] = ("direct", "proxy")
ACTIONS: tuple[Action, ...] = ("schrijven", "lezen")
ROUNDS = 3
MEGABYTE = 1_000_000

# A few samples can miss a short state, so each part of a watch needs this number.
MIN_SAMPLES = 3
# Writes before and after the change of the key of the proxy.
MIN_WRITES = 10
# How long Versity reuses a decision, from the default of --iam-standalone-policy-cache-ttl.
CACHE_SECONDS = 5
# The recipe marks a time on the host, and a request that just started can still end well.
CACHE_MARGIN_SECONDS = 2
# A healthy proxy with a new key can need this time before every write arrives again.
SWAP_MARGIN_SECONDS = 10
# A request that starts within this time after the end of its key may have its signature from before that end.
COPY_MARGIN_SECONDS = 1
# Versity looks at the clock per request, so a write at the end of a key belongs to neither side.
KEY_MARGIN_SECONDS = 5

# The requester, the key and the status in a line of the access log of Versity for a read by DuckDB.
DUCKDB_READ = re.compile(r"\] \S+ (\S+) \S+ s3_GetObject (\S+) \S+ (\d{3}) .* duckdb/")
# The first letters of a temporary key, also in Versity.
TEMPORARY_KEY = "ASIA"

MEMORY = re.compile(r"^([\d.]+)\s*([KMGT]?)(i?)B$", re.IGNORECASE)


# ─── Throughput and memory ───────────────────────────────────────────────────


@dataclass(frozen=True)
class Summary:
    """The median, the lowest and the highest of three measurements."""

    median: float
    minimum: float
    maximum: float


def summarize(samples: list[float]) -> Summary:
    """Summarize exactly three measurements.

    Raises:
        ValueError: There are more or fewer measurements.
    """
    if len(samples) != ROUNDS:
        msg = f"{len(samples)} metingen in plaats van {ROUNDS}"
        raise ValueError(msg)
    return Summary(statistics.median(samples), min(samples), max(samples))


@dataclass(frozen=True)
class Transfer:
    """One read or write of the large file. The times are in epoch seconds, and ``error`` is None when it succeeded."""

    route: Route
    action: Action
    started: float
    ended: float
    error: str | None = None


def rate(transfer: Transfer, size: int) -> float:
    """Return the speed of a transfer in MB/s."""
    return size / MEGABYTE / (transfer.ended - transfer.started)


def judge_throughput(transfers: list[Transfer], size: int, local: Mapping[Action, float]) -> Verdict:
    """Compare the two routes.

    Args:
        transfers: ``ROUNDS`` transfers per route and action.
        size: The size of the file in bytes.
        local: The speed in MB/s of the same work of DuckDB on the local disk, which bounds both routes.

    Returns:
        ``werkt`` with the speeds, because the spike has no lower limit for them.
    """
    if failed := [transfer for transfer in transfers if transfer.route == "direct" and transfer.error]:
        return unsure(f"zonder proxy mislukt {failed[0].action} ook: {failed[0].error}")
    failed = [transfer for transfer in transfers if transfer.error]
    for action in ACTIONS:
        lost = [transfer for transfer in failed if transfer.action == action]
        if len(lost) == ROUNDS:
            return Verdict("faalt", f"{action} mislukt via de proxy {ROUNDS} keer: {lost[0].error}")
    if failed:
        return unsure(f"wisselend, {len(failed)} keer mislukt via de proxy: {failed[0].error}")
    parts = []
    for action in ACTIONS:
        found = {
            route: summarize([rate(t, size) for t in transfers if (t.route, t.action) == (route, action)])
            for route in ROUTES
        }
        speeds = ", ".join(
            f"{'via de proxy' if route == 'proxy' else 'direct'} {s.median:.0f} ({s.minimum:.0f} tot {s.maximum:.0f})"
            for route, s in found.items()
        )
        share = found["proxy"].median / found["direct"].median
        parts.append(f"{action} in MB/s: {speeds}, dus {share:.0%} van direct; op schijf {local[action]:.0f}")
    return Verdict("werkt", f"{size / MEGABYTE:.0f} MB, {ROUNDS} keer; {'; '.join(parts)}")


@dataclass(frozen=True)
class MemorySample:
    """The memory of one service at one moment, in MiB."""

    at: float
    service: str
    mebibytes: float


def mebibytes(text: str) -> float:
    """Return the used memory in a value of ``docker stats``, such as ``16.31MiB / 124.9GiB``.

    Raises:
        ValueError: The text has another form.
    """
    match = MEMORY.match(text.split("/", maxsplit=1)[0].strip())
    if match is None:
        msg = f"onbekend geheugengebruik: {text!r}"
        raise ValueError(msg)
    number, prefix, binary = match.groups()
    step = 1024 if binary else 1000
    return float(number) * step ** " KMGT".index(prefix.upper() or " ") / 1024**2


def judge_memory(samples: list[MemorySample], transfers: list[Transfer], services: Iterable[str]) -> Verdict:
    """Compare the memory of each service during the transfers through the proxy with the memory before them."""
    spans = [(transfer.started, transfer.ended) for transfer in transfers if transfer.route == "proxy"]
    if not spans:
        return unsure("er liep geen overdracht via de proxy")
    parts = []
    for service in services:
        own = [sample for sample in samples if sample.service == service]
        idle = [sample.mebibytes for sample in own if sample.at < spans[0][0]]
        busy = [sample.mebibytes for sample in own if any(start <= sample.at <= end for start, end in spans)]
        if not idle or len(busy) < MIN_SAMPLES:
            return unsure(f"te weinig metingen van {service}: {len(idle)} vooraf en {len(busy)} tijdens de overdracht")
        times = sorted(sample.at for sample in own)
        every = statistics.median(later - at for at, later in itertools.pairwise(times))
        parts.append(
            f"{service} vooraf {max(idle):.0f} MiB, hoogste meting tijdens de overdracht {max(busy):.0f} MiB, "
            f"met een meting per {every:.0f} s"
        )
    return Verdict("werkt", "; ".join(parts))


# ─── A key that ends during the work ─────────────────────────────────────────


@dataclass(frozen=True)
class LongCopy:
    """One COPY that starts before the end of its key and needs longer than that.

    ``last_request`` is the start of the last request of the COPY, or None when DuckDB logged none.
    ``before`` and ``after`` are requests of boto3 with the same key, before the COPY and after the end of the key.
    ``uploads`` is the number of unfinished uploads that the COPY left behind, or None when that is unknown.
    ``visible`` tells whether OVHcloud itself shows an object after the COPY, or None when that is unknown.
    """

    pilot_seconds: float
    expires: float
    started: float
    ended: float
    last_request: float | None
    before: Reply
    after: Reply
    error: Reply | None
    error_text: str = ""
    complete: bool = False
    uploads: int | None = None
    visible: bool | None = None


def copy_doubt(copy: LongCopy) -> str | None:
    """Return why the COPY says nothing about a key that ends, or None when the controls hold."""
    if not is_success(copy.before):
        return f"de sleutel werkte vooraf niet: {answer(copy.before)}"
    if not is_refusal(copy.after):
        return f"de sleutel is na afloop niet geweigerd, dus hij liep niet af: {answer(copy.after)}"
    if copy.started >= copy.expires:
        return "de COPY begon pas na het einde van de sleutel"
    if copy.error is not None and copy.ended < copy.expires:
        return f"de COPY brak al voor het einde van de sleutel af: {copy.error_text}"
    if copy.error is None and (copy.last_request or 0) < copy.expires + COPY_MARGIN_SECONDS:
        return "de COPY deed na het einde van de sleutel geen aanvraag meer, dus hij had geen geldige sleutel nodig"
    return None


def judge_long_copy(copy: LongCopy) -> Verdict:
    """Judge whether a COPY survives the end of its key."""
    if doubt := copy_doubt(copy):
        return unsure(doubt)
    times = (
        f"gestart {copy.expires - copy.started:.0f} s voor het einde van de sleutel, "
        f"gestopt {copy.ended - copy.expires:.0f} s erna; met een verse sleutel duurt hij {copy.pilot_seconds:.0f} s"
    )
    if copy.error is None:
        if not copy.complete:
            return unsure(f"de COPY gaf geen fout, maar het bestand klopt niet; {times}")
        last = (copy.last_request or 0) - copy.expires
        return Verdict("werkt", f"de COPY kwam af, met de laatste aanvraag {last:.0f} s na het einde; {times}")
    # DuckDB drops the code of S3 from some messages, and the status of an ended key is then the only sign.
    if not (is_refusal(copy.error) or copy.error.status == copy.after.status):
        return unsure(f"de COPY brak af om een andere reden: {copy.error_text}; {times}")
    left = "onbekend" if copy.uploads is None else str(copy.uploads)
    seen = {
        True: "op OVHcloud is wel een object zichtbaar",
        False: "op OVHcloud is geen object zichtbaar",
        None: "zichtbaarheid van het object onbekend",
    }[copy.visible]
    return Verdict("faalt", f"de COPY breekt af met {answer(copy.error)}; {times}; onvoltooide uploads: {left}; {seen}")


@dataclass(frozen=True)
class SmallWrite:
    """The answer to one small write of DuckDB, with its start in epoch seconds."""

    at: float
    reply: Reply


def judge_long_writes(kept: list[SmallWrite], renewed: list[SmallWrite], expires: float) -> Verdict:
    """Judge small writes in two connections: one that keeps its first key, and one that gets new keys.

    Args:
        kept: The writes with the first key. They prove that the key ended.
        renewed: The writes of the connection that gets a new secret before each end.
        expires: The end of the first key of both connections.
    """
    early = [write.reply for write in kept if write.at < expires - KEY_MARGIN_SECONDS]
    late = [write.reply for write in kept if write.at > expires + KEY_MARGIN_SECONDS]
    if len(early) < MIN_SAMPLES or not all(map(is_success, early)):
        return unsure(f"met de eerste sleutel lukten vooraf {sum(map(is_success, early))} van {len(early)} writes")
    if len(late) < MIN_SAMPLES or any(map(is_success, late)) or not any(map(is_refusal, late)):
        return unsure(f"zonder nieuwe sleutel is na het einde niet elke write geweigerd: {tally(late)}")
    ended = f"zonder nieuwe sleutel lukken {len(early)} writes, en na het einde geen van {len(late)} ({tally(late)})"
    past = [write.reply for write in renewed if write.at > expires + KEY_MARGIN_SECONDS]
    if len(past) < MIN_SAMPLES:
        return unsure(f"met nieuwe sleutels zijn er maar {len(past)} writes na het einde van de eerste")
    failed = [write.reply for write in renewed if not is_success(write.reply)]
    if not failed:
        return Verdict("werkt", f"met nieuwe sleutels lukken alle {len(renewed)} writes in één verbinding; {ended}")
    found = f"met nieuwe sleutels mislukken {len(failed)} van {len(renewed)} writes ({tally(failed)}); {ended}"
    if not any(map(is_success, past)):
        return Verdict("faalt", found)
    return unsure(f"wisselend: {found}")


# ─── Requests during a change of the services ────────────────────────────────


@dataclass(frozen=True)
class Sample:
    """The answer to one request of a probe that repeats. The times are in epoch seconds."""

    probe: str
    started: float
    ended: float
    reply: Reply


def tally(replies: Iterable[Reply]) -> str:
    """Return each different answer with its number."""
    counts = Counter(map(answer, replies))
    return ", ".join(f"{number} keer {text}" for text, number in counts.most_common()) or "geen antwoorden"


def missing_marks(marks: Mapping[str, float], needed: Iterable[str]) -> str | None:
    """Return which steps of the recipe did not happen, or None when all of them did."""
    missing = [name for name in needed if name not in marks]
    return f"het recept kwam niet tot {', '.join(missing)}" if missing else None


# The probes of an outage. The first two are allowed, and the last one is not.
READ_AGAIN = "dezelfde lezing"
NEW_WRITE = "nieuwe write"
FORBIDDEN = "zilver"
OUTAGE_PROBES = (READ_AGAIN, NEW_WRITE, FORBIDDEN)
OUTAGE_MARKS = ("down-before", "down-after", "up-before", "up-after", "stop")


def as_expected(probe: str, reply: Reply) -> bool:
    """Return whether a probe got the answer of a service that runs."""
    return is_policy_refusal(reply) if probe == FORBIDDEN else is_success(reply)


def outage_doubt(samples: list[Sample], marks: Mapping[str, float]) -> str | None:
    """Return why an outage says nothing, or None when the state before it and the number of samples are right."""
    if doubt := missing_marks(marks, OUTAGE_MARKS):
        return doubt
    closed = marks["down-after"] + CACHE_SECONDS + CACHE_MARGIN_SECONDS
    for probe in OUTAGE_PROBES:
        own = [sample for sample in samples if sample.probe == probe]
        before = [sample.reply for sample in own if sample.ended < marks["down-before"]]
        if len(before) < MIN_SAMPLES or not all(as_expected(probe, reply) for reply in before):
            return f"vooraf gaf {probe} niet het verwachte antwoord: {tally(before)}"
        during = [sample for sample in own if closed <= sample.started and sample.ended < marks["up-before"]]
        if len(during) < MIN_SAMPLES:
            return f"tijdens de storing zijn er maar {len(during)} metingen van {probe}"
    return None


def reuse_seconds(samples: list[Sample], marks: Mapping[str, float]) -> float:
    """Return how long after the stop the last allowed read that repeats itself still started, or 0."""
    late = [
        sample.started - marks["down-before"]
        for sample in samples
        if sample.probe == READ_AGAIN
        and is_success(sample.reply)
        and marks["down-after"] <= sample.started < marks["up-before"]
    ]
    return max(late, default=0.0)


def recovery_seconds(samples: list[Sample], marks: Mapping[str, float]) -> float | None:
    """Return the time from the start of the service to the last probe that works again, or None when one does not."""
    firsts = []
    for probe in OUTAGE_PROBES:
        after = [sample for sample in samples if sample.probe == probe and sample.started >= marks["up-before"]]
        if len(after) < MIN_SAMPLES or not all(as_expected(probe, sample.reply) for sample in after[-MIN_SAMPLES:]):
            return None
        firsts.append(next(sample.ended for sample in after if as_expected(probe, sample.reply)))
    return max(firsts) - marks["up-before"]


def open_access(samples: list[Sample], bypass: Reply) -> str | None:
    """Return what the temporary key could do that it never may, or None."""
    if any(is_success(sample.reply) for sample in samples if sample.probe == FORBIDDEN):
        return "de sleutel van brons kon tijdens de proef zilver lezen"
    if is_success(bypass):
        return f"de tijdelijke sleutel werkt ook zonder proxy op OVHcloud: {answer(bypass)}"
    return None


def open_while_gone(gone: list[Sample], reuse: float, stopping: float) -> str | None:
    """Return which access stayed open without the service, longer than its cache explains, or None.

    Args:
        gone: The samples between the stop and the start.
        reuse: The result of ``reuse_seconds``.
        stopping: How long the stop itself took.
    """
    if writes := [sample for sample in gone if sample.probe == NEW_WRITE and is_success(sample.reply)]:
        return f"{len(writes)} nieuwe writes lukten zonder de dienst"
    if reuse > stopping + CACHE_SECONDS + CACHE_MARGIN_SECONDS:
        return f"dezelfde lezing lukte nog {reuse:.1f} s na de stop"
    return None


def judge_outage(samples: list[Sample], marks: Mapping[str, float], *, bypass: Reply, cached: bool) -> Verdict:
    """Judge whether access stays closed while a service is gone, and comes back after it.

    Args:
        samples: The answers of the three probes.
        marks: The times of the recipe around the stop and the start.
        bypass: The answer of OVHcloud itself to the temporary key.
        cached: Whether the proxy ran on with its cache, because another service stopped.
    """
    if leak := open_access(samples, bypass):
        return Verdict("faalt", leak)
    if doubt := outage_doubt(samples, marks):
        return unsure(doubt)
    if not is_refusal(bypass):
        return unsure(f"onverwacht antwoord van OVHcloud op de tijdelijke sleutel: {answer(bypass)}")
    gone = [sample for sample in samples if marks["down-after"] <= sample.started and sample.ended < marks["up-before"]]
    reuse = reuse_seconds(samples, marks)
    if leak := open_while_gone(gone, reuse, marks["down-after"] - marks["down-before"]):
        return Verdict("faalt", leak)
    refused = "; ".join(
        f"{probe}: {tally(s.reply for s in gone if s.probe == probe and not is_success(s.reply))}"
        for probe in OUTAGE_PROBES
    )
    held = f"dezelfde lezing lukte nog tot {reuse:.1f} s na de stop" if reuse else "elke aanvraag mislukte meteen"
    if cached:
        held += (
            " (één meting: de proxy hergebruikt een besluit zolang als --iam-standalone-policy-cache-ttl, "
            f"standaard {CACHE_SECONDS} s, en de stop valt ergens in die tijd)"
        )
    closed = f"toegang dicht gedurende {marks['up-before'] - marks['down-after']:.0f} s, {held}: {refused}"
    back = recovery_seconds(samples, marks)
    if back is None:
        after = tally(sample.reply for sample in samples if sample.started >= marks["up-after"])
        return Verdict("faalt", f"{closed}; na de start komt de toegang niet terug: {after}")
    return Verdict("werkt", f"{closed}; {back:.1f} s na de start werkt alles weer met dezelfde sleutel")


ROTATION_MARKS = (
    "key-ready",
    "swap-before",
    "swap-after",
    "proxy-good",
    "remove-before",
    "removed",
    "old-refused",
    "stop",
)


def failures(phase: str, samples: list[Sample]) -> str:
    """Return how many writes of a phase of the rotation failed, and how long that lasted."""
    failed = [sample for sample in samples if not is_success(sample.reply)]
    if not failed:
        return f"{phase}: 0 van {len(samples)} mislukt"
    span = failed[-1].ended - failed[0].started
    return (
        f"{phase}: {len(failed)} van {len(samples)} mislukt binnen {span:.1f} s "
        f"({tally(sample.reply for sample in failed)})"
    )


def later_phases(samples: list[Sample], marks: Mapping[str, float]) -> dict[str, list[Sample]]:
    """Return the writes per phase of the rotation after the restart, when every write must arrive."""
    settled = marks["swap-after"] + SWAP_MARGIN_SECONDS
    return {
        "na de wissel": [s for s in samples if settled <= s.started < marks["remove-before"]],
        "het verwijderen van de oude sleutel": [
            s for s in samples if marks["remove-before"] <= s.started <= marks["old-refused"]
        ],
        "met alleen de nieuwe sleutel": [s for s in samples if s.started > marks["old-refused"]],
    }


def rotation_doubt(samples: list[Sample], marks: Mapping[str, float]) -> str | None:
    """Return why a rotation says nothing, or None when it ran to its end with enough writes in each phase."""
    if doubt := missing_marks(marks, ROTATION_MARKS):
        after = tally(sample.reply for sample in samples if sample.started >= marks.get("swap-after", math.inf))
        return f"{doubt}; writes na de wissel: {after}"
    before = [sample.reply for sample in samples if sample.ended < marks["swap-before"]]
    if len(before) < MIN_WRITES or not all(map(is_success, before)):
        return f"voor de wissel lukten niet alle writes: {tally(before)}"
    later = later_phases(samples, marks)
    for phase, needed in (("na de wissel", MIN_SAMPLES), ("met alleen de nieuwe sleutel", MIN_WRITES)):
        if len(later[phase]) < needed:
            return f"{phase} zijn er maar {len(later[phase])} writes"
    return None


def judge_rotation(samples: list[Sample], marks: Mapping[str, float]) -> Verdict:
    """Count the writes that failed while the proxy got the key of the next generation and the old one went away.

    Writes may fail around the restart only. One or two lost writes after that give no conclusion, and more are a
    failure.
    """
    if doubt := rotation_doubt(samples, marks):
        return unsure(doubt)
    later = later_phases(samples, marks)
    settled = marks["swap-after"] + SWAP_MARGIN_SECONDS
    swap = [sample for sample in samples if marks["swap-before"] <= sample.ended and sample.started < settled]
    counts = "; ".join(failures(phase, own) for phase, own in {"de wissel met herstart": swap, **later}.items())
    lost = sum(not is_success(sample.reply) for own in later.values() for sample in own)
    if lost >= MIN_SAMPLES:
        return Verdict("faalt", f"ook na de herstart mislukken writes; {counts}")
    if lost:
        return unsure(f"wisselend: {counts}")
    restart = "de proxy leest zijn sleutel alleen bij de start"
    if all(is_success(sample.reply) for sample in swap):
        return Verdict("werkt", f"geen van {len(samples)} writes mislukt, met een herstart, want {restart}")
    return Verdict("werkt", f"{counts}; de client herhaalt niets, en {restart}")


# ─── Lakekeeper with keys of the proxy ───────────────────────────────────────

REGION_NOTE = (
    "omweg: regio us-east-1 in Lakekeeper, want de STS van Versity kent geen andere, en --allow-any-region op de proxy "
    "(https://github.com/versity/versitygw/blob/v1.12.0/cmd/versitygw/main.go)"
)


@dataclass(frozen=True)
class Outside:
    """The answers to a write next to the table, a read of silver and a list of silver."""

    beside: Reply
    silver: Reply
    silver_list: Reply

    def named(self) -> dict[str, Reply]:
        """Return the answers by the name of their request."""
        return {
            "naast de tabel schrijven": self.beside,
            "zilver lezen": self.silver,
            "zilver opsommen": self.silver_list,
        }


@dataclass(frozen=True)
class Vended:
    """The key that Lakekeeper gave for one table, and what it can do.

    ``inside`` is a read of a file of the table, and ``inside_list`` a list of the table.
    ``outside`` uses the role of the test, which stays in the prefix of the warehouse.
    ``wide_session`` uses the same key while the role may do everything, so only the session policy can refuse.
    ``wide_role`` uses a key of that wide role without a session policy, and proves that the role was wide.
    """

    temporary: bool
    inside: Reply
    inside_list: Reply
    outside: Outside
    wide_session: Outside
    wide_role: Outside


def session_note(vended: Vended) -> str:
    """Return what the session policy of Lakekeeper refuses by itself."""
    session = vended.wide_session.named()
    if not all(map(is_success, vended.wide_role.named().values())):
        found = ", ".join(f"{name} {answer(reply)}" for name, reply in vended.wide_role.named().items())
        return f"session policy niet gemeten, want de ruime rol kan zelf niet alles: {found}"
    if odd := [name for name, reply in session.items() if not (is_success(reply) or is_policy_refusal(reply))]:
        return f"session policy niet gemeten, want onverwacht antwoord op {', '.join(odd)}"
    if through := [name for name, reply in session.items() if is_success(reply)]:
        return f"de session policy van Lakekeeper is te ruim, want alleen de rol houdt tegen: {', '.join(through)}"
    return "ook met een ruime rol geweigerd, dus de session policy van Lakekeeper beperkt zelf"


def judge_vended(vended: Vended) -> Verdict:
    """Judge whether a key of Lakekeeper is temporary, and reaches its own table only."""
    if not vended.temporary:
        return Verdict("faalt", "Lakekeeper gaf geen tijdelijke sleutel van de proxy")
    for name, reply in {"leest": vended.inside, "somt": vended.inside_list}.items():
        if not is_success(reply):
            return unsure(
                f"de uitgegeven sleutel {name} de eigen tabel niet{' op' * (name == 'somt')}: {answer(reply)}"
            )
    outside = vended.outside.named()
    if through := [name for name, reply in outside.items() if is_success(reply)]:
        return Verdict("faalt", f"de uitgegeven sleutel kan meer dan de eigen tabel: {', '.join(through)}")
    found = ", ".join(f"{name} {answer(reply)}" for name, reply in outside.items())
    if not all(map(is_policy_refusal, outside.values())):
        return unsure(f"onverwacht antwoord op de uitgegeven sleutel: {found}")
    return Verdict("werkt", f"een tijdelijke sleutel voor één tabel; {found}; {session_note(vended)}")


def judge_table_reads(text: str, prefix: str) -> Verdict:
    """Judge with which keys DuckDB read the data files of the Iceberg table.

    Args:
        text: The output of ``docker compose logs`` for Versity, with ``LOG_END`` as its last line.
        prefix: The prefix of the table. Only DuckDB reads its data files, and Lakekeeper is its only source of keys.
    """
    if text.splitlines()[-1:] != [LOG_END]:
        return unsure("het lezen van het log is afgebroken")
    keys = [
        requester
        for requester, key, status in DUCKDB_READ.findall(text)
        if key.startswith(prefix) and key.endswith(".parquet") and status.startswith("2")
    ]
    if not keys:
        return unsure("het log toont geen gelukte lezing van een databestand door DuckDB")
    if others := sum(not key.startswith(TEMPORARY_KEY) for key in keys):
        return Verdict("faalt", f"DuckDB las {others} van {len(keys)} keer met een vaste sleutel")
    return Verdict(
        "werkt",
        f"DuckDB las {len(keys)} keer een databestand, volgens het log van de proxy steeds met een tijdelijke sleutel",
    )


def judge_lakekeeper(control: str | None, errors: Mapping[str, str | None], vended: Vended | None) -> Verdict:
    """Judge an Iceberg table that DuckDB uses with a key from ``AssumeRole`` of the proxy.

    Args:
        control: The error of ``AssumeRole`` and a write with boto3 and the same account, or None.
        errors: The error per step of Lakekeeper and DuckDB in their order, or None. A failed step is the last one.
        vended: The key that Lakekeeper gave, or None when no step got that far.
    """
    if control is not None:
        return unsure(f"AssumeRole lukt ook met boto3 niet, dus onze eigen opzet klopt niet: {control}")
    for step, error in errors.items():
        if error is not None:
            return Verdict("faalt", f"met boto3 lukt AssumeRole wel, maar {step} niet: {error}")
    if vended is None:
        return unsure("Lakekeeper gaf geen sleutel om te controleren")
    verdict = judge_vended(vended)
    if verdict.outcome != "werkt":
        return verdict
    return Verdict("werkt met omweg", f"{', '.join(errors)} lukken met {verdict.detail}; {REGION_NOTE}")
