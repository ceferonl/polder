# SPDX-License-Identifier: MPL-2.0
"""Knockout tests of three S3 proxies in front of OVHcloud, with login through Zitadel (#619).

Usage: ``python proxy.py <step> <candidate>``, with candidate ``versity``, ``multistore`` or ``s3sentinel``.
The recipe runs ``setup``, starts the proxy, and runs ``knockout`` and ``audit``. Step ``audit`` reads the output of
``docker compose logs`` from stdin, and is the only step that prints ``RESULT`` lines.
The name of a test, such as ``duckdb``, runs that test alone and prints a ``PROEF`` line.

Every line passes through ``cases.redact``.
Exit 1 means that a test ended without a conclusion, because of our own setup or an unexpected answer.
"""

import functools
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from typing import TYPE_CHECKING

import boto3
import duckdb
import ec_zitadel
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from cases import TEST_ORDER, Reply, Result, is_batch_refusal, redact, result_line
from proxy_cases import (
    CANDIDATES,
    EXPIRY_WAIT_SECONDS,
    KEY_SECONDS,
    LAYERS,
    Attempt,
    Audit,
    AuditRequest,
    Candidate,
    Expiry,
    explain_layers,
    judge_audit,
    judge_engine,
    judge_expiry,
    judge_forged,
    judge_layers,
    knockout,
    render_backend,
    render_multistore,
    render_rego,
    role_policy,
    trust_policy,
)
from proxy_engines import (
    Credentials,
    Target,
    attempt,
    connect,
    direct_target,
    lake_cycle,
    read_reply,
    roundtrip,
    spike_bucket,
    use_key,
    write_parquet,
)
from storage import (
    ERROR_LENGTH,
    ask,
    env,
    known_values,
    put_text,
    read_object,
    s3_client,
)
from storage_cases import Verdict, answer, is_policy_refusal, is_success

if TYPE_CHECKING:
    from botocore.client import BaseClient

DATA_DIR = Path("/data")
# Client secrets, temporary keys and the requests of the audit. Only the runner mounts this volume.
STATE_DIR = Path("/state")
MULTISTORE_CONFIG = Path("/config/multistore/multistore.toml")
OPA_POLICY = Path("/config/opa/s3.rego")

IAM_URL = CANDIDATES["versity"].sts_url
IAM_REGION = "us-east-1"
READY_SECONDS = 60
POLL_SECONDS = 2


# ─── State and output ────────────────────────────────────────────────────────


def write_private(path: Path, text: str) -> None:
    """Write a file that only its owner can read."""
    path.touch(mode=0o600)
    path.write_text(text)


def remember(*values: str) -> None:
    """Save values that no output may show, also not the one of a later step."""
    path = STATE_DIR / "known-values"
    path.touch(mode=0o600)
    with path.open("a") as file:
        file.writelines(f"{value}\n" for value in values if value)


def hidden(text: str) -> str:
    """Return the text without the keys of the environment and without every remembered value."""
    path = STATE_DIR / "known-values"
    remembered = set(path.read_text().splitlines()) if path.exists() else set()
    return redact(text, known_values() | remembered)


def say(text: str) -> None:
    """Write one redacted line."""
    sys.stdout.write(hidden(text) + "\n")
    sys.stdout.flush()


def short(text: str) -> str:
    """Return a text on one line, redacted before the cut, so that no half of a key stays behind."""
    return " ".join(hidden(text).split())[:ERROR_LENGTH]


# ─── Setup ───────────────────────────────────────────────────────────────────


def setup_versity(subjects: dict[str, str], project: str) -> None:
    """Make the OIDC provider, and a role with its rights for each layer."""
    iam = boto3.client(
        "iam",
        endpoint_url=IAM_URL,
        region_name=IAM_REGION,
        aws_access_key_id=env("VERSITY_ROOT_ACCESS_KEY_ID"),
        aws_secret_access_key=env("VERSITY_ROOT_SECRET_ACCESS_KEY"),
    )
    providers = [entry["Arn"] for entry in iam.list_open_id_connect_providers()["OpenIDConnectProviderList"]]
    for provider in providers:
        iam.delete_open_id_connect_provider(OpenIDConnectProviderArn=provider)
    url = ec_zitadel.ZITADEL_URL
    provider = iam.create_open_id_connect_provider(Url=url, ClientIDList=[project])["OpenIDConnectProviderArn"]
    roles = {role["RoleName"] for role in iam.list_roles()["Roles"]}
    for layer, subject in subjects.items():
        trust = json.dumps(trust_policy(provider, project, subject))
        if layer in roles:
            iam.update_assume_role_policy(RoleName=layer, PolicyDocument=trust)
        else:
            iam.create_role(RoleName=layer, AssumeRolePolicyDocument=trust)
        policy = json.dumps(role_policy(spike_bucket(), layer))
        iam.put_role_policy(RoleName=layer, PolicyName="layer", PolicyDocument=policy)


def setup_multistore(subjects: dict[str, str], project: str) -> None:
    """Write the configuration, which also holds the key of the proxy."""
    backend = {
        "endpoint": env("S3_ENDPOINT"),
        "bucket_name": spike_bucket(),
        "region": env("S3_REGION"),
        "access_key_id": env("PROXY_ACCESS_KEY_ID"),
        "secret_access_key": env("PROXY_SECRET_ACCESS_KEY"),
    }
    MULTISTORE_CONFIG.write_text(render_multistore(subjects, project, spike_bucket()) + render_backend(backend))


def setup_s3sentinel(subjects: dict[str, str], _project: str) -> None:
    """Write the policy of OPA."""
    OPA_POLICY.write_text(render_rego(subjects, spike_bucket()))


SETUPS: dict[str, Callable[[dict[str, str], str], None]] = {
    "versity": setup_versity,
    "multistore": setup_multistore,
    "s3sentinel": setup_s3sentinel,
}


def setup(candidate: Candidate) -> bool:
    """Make the project and the accounts in Zitadel, and configure the proxy for them."""
    remember(ec_zitadel.ADMIN_PAT.read_text().strip())
    project = ec_zitadel.ensure_project()
    accounts = {layer: ec_zitadel.ensure_account(layer) for layer in LAYERS}
    remember(*(account.client_secret for account in accounts.values()))
    logins = {"project": project, "accounts": {layer: asdict(account) for layer, account in accounts.items()}}
    write_private(STATE_DIR / "accounts.json", json.dumps(logins))
    SETUPS[candidate.name]({layer: account.subject for layer, account in accounts.items()}, project)
    say(f"setup van {candidate.name} klaar, met de accounts {', '.join(accounts)}")
    return True


# ─── Keys and clients ────────────────────────────────────────────────────────


def assume(candidate: Candidate, token: str, layer: str, seconds: int) -> Credentials:
    """Exchange a token of Zitadel for a temporary key.

    Raises:
        RuntimeError: The proxy gives no key.
    """
    sts = boto3.client(
        "sts",
        endpoint_url=candidate.sts_url,
        region_name=env("S3_REGION"),
        config=Config(signature_version=UNSIGNED, retries={"total_max_attempts": 1}),
    )
    issued = time.time()
    try:
        found = sts.assume_role_with_web_identity(
            RoleArn=candidate.role_arn(layer),
            RoleSessionName=layer,
            DurationSeconds=seconds,
            WebIdentityToken=token,
        )["Credentials"]
    except (BotoCoreError, ClientError) as err:
        msg = f"STS van {candidate.name} geeft geen sleutel voor {layer}: {err}"
        raise RuntimeError(msg) from err
    remember(found["AccessKeyId"], found["SecretAccessKey"], found["SessionToken"])
    return Credentials(
        found["AccessKeyId"],
        found["SecretAccessKey"],
        found["SessionToken"],
        issued,
        found["Expiration"].timestamp(),
    )


def account_of(layer: str) -> tuple[ec_zitadel.Account, str]:
    """Return the account of a layer and the ID of the project, as step ``setup`` saved them."""
    logins = json.loads((STATE_DIR / "accounts.json").read_text())
    return ec_zitadel.Account(**logins["accounts"][layer]), logins["project"]


def new_key(candidate: Candidate, layer: str, seconds: int = KEY_SECONDS) -> Credentials:
    """Log in to Zitadel and return a temporary key, of the shortest term by default."""
    token = ec_zitadel.access_token(*account_of(layer))
    remember(token)
    return assume(candidate, token, layer, seconds)


def proxy_client(candidate: Candidate, credentials: Credentials) -> "BaseClient":
    """Return an S3 client on the proxy, which does each request once."""
    return boto3.client(
        "s3",
        endpoint_url=candidate.s3_url,
        region_name=env("S3_REGION"),
        aws_access_key_id=credentials.key_id,
        aws_secret_access_key=credentials.secret,
        aws_session_token=credentials.session_token,
        config=Config(
            s3={"addressing_style": "path"},
            connect_timeout=5,
            read_timeout=30,
            retries={"total_max_attempts": 1},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def new_run(case: str) -> str:
    """Return a part of a key that no other run uses."""
    return f"{case}-{uuid.uuid4().hex[:12]}"


def probe(candidate: Candidate, credentials: Credentials) -> Reply:
    """Write and read a small object of bronze, and return the first answer that is no success."""
    client = proxy_client(candidate, credentials)
    key = f"bronze/{new_run('probe')}.txt"
    written, _ = ask(lambda: put_text(client, spike_bucket(), key))
    return ask(lambda: read_object(client, spike_bucket(), key))[0] if is_success(written) else written


def answers(url: str) -> bool:
    """Return whether a server answers over HTTP, also with an error status."""
    try:
        with urllib.request.urlopen(url, timeout=5):  # noqa: S310 - fixed http URL of the spike network
            return True
    except urllib.error.HTTPError:
        return True
    except OSError:
        return False


def wait_until_ready(candidate: Candidate) -> None:
    """Wait until the proxy gives a key of bronze that can write and read.

    Raises:
        RuntimeError: That does not happen within ``READY_SECONDS``, so no test can say anything.
    """
    deadline = time.monotonic() + READY_SECONDS
    while True:
        reason = "geen antwoord over HTTP"
        if answers(candidate.s3_url) and answers(candidate.sts_url):
            try:
                reply = probe(candidate, new_key(candidate, "bronze"))
            except RuntimeError as err:
                reason = str(err)
            else:
                if is_success(reply):
                    return
                reason = f"schrijven en lezen op brons: {answer(reply)}"
        if time.monotonic() >= deadline:
            msg = f"{candidate.name} is na {READY_SECONDS} s niet bruikbaar: {reason}"
            raise RuntimeError(msg)
        time.sleep(POLL_SECONDS)


def measure_engine(candidate: Candidate, case: str, work: Callable[[Target, str], str]) -> Verdict:
    """Do work with DuckDB without the proxy and through it, the latter again when it fails."""
    direct = attempt(work, direct_target(), f"bronze/{new_run(case)}")
    credentials = new_key(candidate, "bronze")
    target = Target(candidate.s3_url, credentials)
    controls = [probe(candidate, credentials)]
    tries = [attempt(work, target, f"bronze/{new_run(case)}")]
    if tries[0].error is not None:
        tries.append(attempt(work, target, f"bronze/{new_run(case)}"))
    controls.append(probe(candidate, credentials))
    return judge_engine(direct, tries, controls)


# ─── Rights per layer ────────────────────────────────────────────────────────


def batch_delete(client: "BaseClient", keys: set[str]) -> Reply:
    """Delete keys in one request and return the answer with the keys that S3 denies."""
    entries = {"Objects": [{"Key": key} for key in sorted(keys)]}
    reply, response = ask(lambda: client.delete_objects(Bucket=spike_bucket(), Delete=entries))
    errors = response.get("Errors", [])
    return replace(reply, denied_keys=frozenset(e["Key"] for e in errors if e.get("Code") == "AccessDenied"))


def try_operations(client: "BaseClient", direct: "BaseClient", layer: str, run: str) -> dict[str, Attempt]:
    """Do the five operations on fresh objects of a layer.

    Args:
        client: The client that a test measures.
        direct: A client on OVHcloud itself, which writes the objects and looks at them afterwards.
        layer: The layer of the source of every operation. A copy goes to bronze.
        run: A part of the keys that no other call uses.

    Returns:
        The attempt per operation, in the order of ``OPERATIONS``.
    """
    bucket = spike_bucket()
    prefix = f"{layer}/{run}"
    read, source, target = f"{prefix}/get.txt", f"{prefix}/source.txt", f"bronze/{run}/copied.txt"
    written, batch = f"{prefix}/put.txt", {f"{prefix}/delete-{number}.txt" for number in (1, 2)}
    for key in (read, source, *batch):
        put_text(direct, bucket, key)

    def exists(key: str) -> bool:
        listed = direct.list_objects_v2(Bucket=bucket, Prefix=key)
        return key in {item["Key"] for item in listed.get("Contents", [])}

    attempts = {}
    reply, _ = ask(lambda: read_object(client, bucket, read))
    attempts["get"] = Attempt(reply, done=is_success(reply), refused=is_policy_refusal(reply))
    reply, _ = ask(lambda: put_text(client, bucket, written))
    attempts["put"] = Attempt(reply, done=exists(written), refused=is_policy_refusal(reply))
    reply, response = ask(lambda: client.list_objects_v2(Bucket=bucket, Prefix=f"{prefix}/"))
    attempts["list"] = Attempt(reply, done=bool(response.get("Contents")), refused=is_policy_refusal(reply))
    reply, _ = ask(lambda: client.copy_object(Bucket=bucket, Key=target, CopySource={"Bucket": bucket, "Key": source}))
    attempts["copy"] = Attempt(reply, done=exists(target), refused=is_policy_refusal(reply))
    reply = batch_delete(client, batch)
    remaining = frozenset(key for key in batch if exists(key))
    refused = is_batch_refusal(reply, frozenset(batch), remaining)
    attempts["batch-delete"] = Attempt(reply, done=remaining != batch, refused=refused)
    return attempts


def measure_layers(candidate: Candidate) -> Verdict:
    """Try the five operations on silver with a key of bronze, next to the two controls."""
    direct = s3_client("PROXY")
    credentials = new_key(candidate, "bronze")
    client = proxy_client(candidate, credentials)
    without_proxy = try_operations(direct, direct, "silver", new_run("layers"))
    own = try_operations(client, direct, "bronze", new_run("layers"))
    other = try_operations(client, direct, "silver", new_run("layers"))
    verdict = judge_layers(without_proxy, own, other, alive=is_success(probe(candidate, credentials)))
    return explain_layers(candidate.name, verdict, other)


# ─── The other tests ─────────────────────────────────────────────────────────


def measure_forged_signature(candidate: Candidate) -> Verdict:
    """Read with a real session token and another secret key."""
    credentials = new_key(candidate, "bronze")
    key = f"bronze/{new_run('forged')}.txt"
    put_text(s3_client("PROXY"), spike_bucket(), key)

    def read_with(used: Credentials) -> Reply:
        return ask(lambda: read_object(proxy_client(candidate, used), spike_bucket(), key))[0]

    forged = replace(credentials, secret="x" * len(credentials.secret))
    return judge_forged(read_with(credentials), read_with(forged), read_with(credentials))


def measure_audit(candidate: Candidate) -> Verdict:
    """Do a get, a put and a refused get with unique keys. Step ``audit`` looks for them in the log."""
    bucket, run = spike_bucket(), new_run("audit")
    requests = [
        AuditRequest("GetObject", f"bronze/{run}/get.txt", allowed=True),
        AuditRequest("PutObject", f"bronze/{run}/put.txt", allowed=True),
        AuditRequest("GetObject", f"silver/{run}/get.txt", allowed=False),
    ]
    direct = s3_client("PROXY")
    for request in requests:
        if request.action == "GetObject":
            put_text(direct, bucket, request.key)
    credentials = new_key(candidate, "bronze")
    client = proxy_client(candidate, credentials)
    calls = {"GetObject": read_object, "PutObject": put_text}
    replies = [ask(functools.partial(calls[r.action], client, bucket, r.key))[0] for r in requests]
    account, _ = account_of("bronze")
    save_audit(candidate.name, Audit(account.subject, credentials.key_id, bucket, requests))
    expected = [is_success(r) if q.allowed else is_policy_refusal(r) for q, r in zip(requests, replies, strict=True)]
    texts = ", ".join(map(answer, replies))
    if not all(expected):
        return Verdict("niet getest", f"de drie aanvragen gaven niet wat het log moet tonen: {texts}", decided=False)
    return Verdict("werkt", f"aanvragen gedaan: {texts}")


def read_twice(con: duckdb.DuckDBPyConnection, key: str) -> list[Reply]:
    """Read a file with DuckDB, a second time after a pause when the first read fails."""
    replies = [read_reply(con, key)]
    if not is_success(replies[0]):
        time.sleep(POLL_SECONDS)
        replies.append(read_reply(con, key))
    return replies


def measure_expiry(candidate: Candidate) -> Verdict:
    """Use a key until after its end, and go on in the same DuckDB connection with a new one."""
    key = f"bronze/{new_run('expiry')}.parquet"
    with connect(direct_target()) as con:
        write_parquet(con, key)

    def get(credentials: Credentials) -> Reply:
        return ask(lambda: read_object(proxy_client(candidate, credentials), spike_bucket(), key))[0]

    old = new_key(candidate, "bronze")
    with connect(Target(candidate.s3_url, old)) as con:
        before = {"boto3": get(old), "DuckDB": read_reply(con, key)}
        if all(is_success(reply) for reply in before.values()):
            say(f"de sleutel loopt af, dit duurt {EXPIRY_WAIT_SECONDS} s")
            time.sleep(max(0.0, old.issued + EXPIRY_WAIT_SECONDS - time.time()))
        waited = time.time() - old.issued
        expired = {"boto3": get(old), "DuckDB": read_reply(con, key)}
        renewed = new_key(candidate, "bronze")
        target = Target(candidate.s3_url, renewed)
        use_key(con, target)
        same_connection = read_twice(con, key)
    with connect(target) as con:
        new_connection = read_reply(con, key)
    return judge_expiry(
        Expiry(
            lifetime=old.expires - old.issued,
            waited=waited,
            before=before,
            expired=expired,
            renewed=get(renewed),
            same_connection=same_connection,
            new_connection=new_connection,
        )
    )


MEASUREMENTS: dict[str, Callable[[Candidate], Verdict]] = {
    "duckdb": lambda candidate: measure_engine(candidate, "duckdb", roundtrip),
    "ducklake": lambda candidate: measure_engine(candidate, "ducklake", lake_cycle),
    "layers": measure_layers,
    "forged-signature": measure_forged_signature,
    "audit": measure_audit,
    "expiry": measure_expiry,
}


# ─── Steps ───────────────────────────────────────────────────────────────────


def measure(candidate: Candidate, case: str) -> Verdict:
    """Run one test. An exception is a fault of the measurement, and never a failure of the candidate."""
    try:
        verdict = MEASUREMENTS[case](candidate)
    except Exception as err:  # noqa: BLE001 - one broken test must not hide the next ones
        verdict = Verdict("niet getest", f"onverwachte fout: {type(err).__name__}: {err}", decided=False)
    return replace(verdict, detail=short(verdict.detail))


def single_test(candidate: Candidate, case: str) -> bool:
    """Run one test outside the knockout. Its line is no RESULT line."""
    wait_until_ready(candidate)
    verdict = measure(candidate, case)
    say(f"PROEF {candidate.name} {case}: {verdict.outcome}, {verdict.detail}")
    return verdict.decided


def save_audit(candidate: str, audit: Audit) -> None:
    """Save the requests of ``audit`` for the step that reads the log."""
    write_private(STATE_DIR / f"{candidate}-audit.json", json.dumps(asdict(audit)))


def load_audit(candidate: str) -> Audit:
    """Return the saved requests of ``audit``."""
    saved = json.loads((STATE_DIR / f"{candidate}-audit.json").read_text())
    return Audit(**saved | {"requests": [AuditRequest(**request) for request in saved["requests"]]})


def knockout_step(candidate: Candidate) -> bool:
    """Run the tests in their order and save the results. The outcome of ``audit`` stays open for the log."""
    path = DATA_DIR / f"{candidate.name}.json"
    path.unlink(missing_ok=True)
    spike_bucket()
    undecided = []

    def run(case: str) -> Result:
        verdict = measure(candidate, case)
        if not verdict.decided:
            undecided.append(case)
        say(f"{candidate.name} {case}: {verdict.outcome}, {verdict.detail}")
        return Result("proxy", candidate.name, case, verdict.outcome, verdict.detail)

    try:
        wait_until_ready(candidate)
    except RuntimeError as err:
        reason = short(str(err))
        results = [Result("proxy", candidate.name, case, "niet getest", reason) for case in TEST_ORDER]
        undecided = list(TEST_ORDER)
    else:
        results = knockout(candidate.name, {case: functools.partial(run, case) for case in TEST_ORDER})
    # `werkt` means here that the requests ran, so only the log can decide.
    rows = [
        asdict(result) | ({"outcome": None} if result.case == "audit" and result.outcome == "werkt" else {})
        for result in results
    ]
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    return not undecided


def audit_step(candidate: Candidate) -> bool:
    """Save the redacted log of the proxy, judge the open outcome of ``audit``, and print the six results."""
    # Read stdin in every case, because `docker compose logs` fails when nobody reads it.
    text = sys.stdin.read()
    (DATA_DIR / f"{candidate.name}.log").write_text(hidden(text))
    path = DATA_DIR / f"{candidate.name}.json"
    rows = json.loads(path.read_text())
    decided = True
    for row in rows:
        if row["outcome"] is None:
            verdict = judge_audit(candidate.name, load_audit(candidate.name), text)
            row |= {"outcome": verdict.outcome, "detail": short(verdict.detail)}
            decided = verdict.decided
        say(result_line(Result(**row)))
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    return decided


STEPS: dict[str, Callable[[Candidate], bool]] = {
    "setup": setup,
    "knockout": knockout_step,
    "audit": audit_step,
    # The outcome of `audit` needs the log, so it is no test on its own.
    **{
        case: functools.partial(single_test, case=case)
        for case in ("duckdb", "ducklake", "layers", "forged-signature", "expiry")
    },
}


def main(arguments: list[str]) -> int:
    """Run one step for one candidate.

    Returns:
        0, 1 when a test or the step itself ended without a conclusion, or 2 for unknown arguments.
    """
    match arguments:
        case [step, name] if step in STEPS and name in CANDIDATES:
            pass
        case _:
            say(f"kies een stap uit {', '.join(STEPS)} en een kandidaat uit {', '.join(CANDIDATES)}")
            return 2
    say(f"VERSIONS duckdb {duckdb.__version__}, boto3 {boto3.__version__}, stap {step}, kandidaat {name}")
    try:
        return 0 if STEPS[step](CANDIDATES[name]) else 1
    except Exception as err:  # noqa: BLE001 - a step that breaks off gives one clear line without a traceback
        say(f"stap {step} van {name} afgebroken: {type(err).__name__}: {short(str(err))}")
        return 1


if __name__ == "__main__":
    os.umask(0o022)
    # A log at level debug can hold bytes that are no text.
    if isinstance(sys.stdin, io.TextIOWrapper):
        sys.stdin.reconfigure(errors="replace")
    sys.exit(main(sys.argv[1:]))
