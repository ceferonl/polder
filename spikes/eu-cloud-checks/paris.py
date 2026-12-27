# SPDX-License-Identifier: MPL-2.0
"""Measurements in the temporary cluster and database in Paris (#619).

Usage: ``python paris.py <step>``, with step ``network-policy``, ``volume``, ``hubble`` or ``database-zones``,
or ``python paris.py egress-ip <phase>``, with phase ``control``, ``allowed`` or ``denied``.
The recipe changes the policy of S3 between the phases, and gives ``database-zones`` the answer of the API on stdin.

Runs on the host with the standard library, because it needs kubectl. Every line passes through ``paris_cases.hide``.
Exit 1 means that a case ended without a conclusion, or that something stayed behind in the cluster.
"""

import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from http import HTTPStatus
from pathlib import Path
from typing import NoReturn, Protocol

from cases import Reply, Result, result_line
from paris_cases import (
    Attempt,
    find_flow,
    hide,
    is_cluster_refusal,
    judge_classes,
    judge_egress,
    judge_policy,
    judge_volume,
    judge_volume_type,
    judge_zones,
    not_measured,
    read_attempt,
    read_classes,
    read_reply,
    read_zones,
)
from storage_cases import STABLE_POLLS, Verdict, Wait, answer, is_policy_refusal, is_success, stable_since

ENV_PREFIX = "EU_CLOUD_SPIKE_"
MANIFESTS = Path(__file__).parent / "manifests"
NAMESPACE = "spike"
CILIUM = "daemonset/cilium"
API = "https://eu.api.ovh.com"

CALL_SECONDS = 60
# kubectl gets this much longer than the limit that it applies itself.
EXTRA_SECONDS = 30
POLL_SECONDS = 5
READY_SECONDS = 180
ROLLOUT_SECONDS = 300
POLICY_SECONDS = 60
FLOW_SECONDS = 120
BASELINE_SECONDS = 30
BOUND_SECONDS = 180
BLOCK_SECONDS = 30
GONE_SECONDS = 180
# A volume went away 13 minutes after its PVC, while the control plane was away several times.
VOLUME_GONE_SECONDS = 1200
# The API server was away for up to two minutes at a time.
RECONNECT_SECONDS = 180
AWAY = re.compile(r"Unable to connect to the server|etcdserver: request timed out")
CONTROL_SECONDS = 60
# The change of an S3 policy took 67 seconds in the measurement of source-ip.
EGRESS_SECONDS = 1200

SEED_KEY = "bronze/source-ip/seed.txt"
READERS = ("reader_a", "reader_b")
OBJECT_KINDS = "networkpolicy,pod,persistentvolumeclaim,secret"
CLASS_NAME = re.compile(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?")
# Room for two literal errors, because the Hubble line holds the answer without and with the setting.
ERROR_LENGTH = 800
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class KubectlError(Exception):
    """A call of kubectl that failed or did not end in time."""


class Kubectl(Protocol):
    """Runs kubectl on the cluster of the spike."""

    def __call__(self, args: list[str], *, stdin: str = "", limit: float = CALL_SECONDS) -> str:
        """Return the output of kubectl, or raise ``KubectlError``."""
        ...


@dataclass(frozen=True)
class Measurement:
    """The verdict on one case for one subject."""

    subject: str
    case: str
    verdict: Verdict


# ─── Environment and output ──────────────────────────────────────────────────


def env(name: str) -> str:
    """Return a variable of the spike, without its prefix in ``name``.

    Raises:
        KeyError: The variable is missing or empty.
    """
    value = os.environ.get(ENV_PREFIX + name, "")
    if not value:
        msg = f"{ENV_PREFIX}{name} ontbreekt, draai de stap via just spike-eu-cloud-run paris"
        raise KeyError(msg)
    return value


def known_values() -> set[str]:
    """Return the values of the environment that no output may show."""
    suffixes = (
        "_ACCESS_KEY_ID",
        "_SECRET_ACCESS_KEY",
        "_BUCKET",
        "_IP",
        "_KUBE_ID",
        "_DATABASE_ID",
        "_PROJECT",
    )
    return {value for name, value in os.environ.items() if name.startswith(ENV_PREFIX) and name.endswith(suffixes)}


def say(text: str) -> None:
    """Write one line without hidden values."""
    sys.stdout.write(hide(text, known_values()) + "\n")
    sys.stdout.flush()


def emit(found: Measurement) -> None:
    """Write the RESULT line of one case."""
    # The detail is hidden before the cut, so no half of a key stays behind.
    detail = " ".join(hide(found.verdict.detail, known_values()).split())[:ERROR_LENGTH]
    say(result_line(Result("paris", found.subject, found.case, found.verdict.outcome, detail)))


# ─── Calls ───────────────────────────────────────────────────────────────────


def run_kubectl(args: list[str], *, stdin: str = "", limit: float = CALL_SECONDS) -> str:
    """Run kubectl with the kubeconfig of the spike, and repeat it while the control plane is away.

    Raises:
        KubectlError: The call failed, or the control plane stayed away for ``RECONNECT_SECONDS``.
    """
    start = time.time()
    while True:
        try:
            return call_kubectl(args, stdin=stdin, limit=limit)
        except KubectlError as err:
            if AWAY.search(str(err)) is None or time.time() - start >= RECONNECT_SECONDS:
                raise
            say(f"het cluster is even weg, opnieuw: {err}")
        time.sleep(POLL_SECONDS)


def call_kubectl(args: list[str], *, stdin: str, limit: float) -> str:
    """Run kubectl one time, and stop it after ``limit`` seconds.

    Raises:
        KubectlError: The call failed or did not end in time.
    """
    command = ["kubectl", "--kubeconfig", env("KUBECONFIG"), *args]
    try:
        # Fixed argv, no shell: the arguments come from this module and from names in the cluster.
        done = subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=limit, check=False)  # noqa: S603
    except subprocess.TimeoutExpired:
        msg = f"kubectl gaf na {limit:.0f} s geen antwoord: {' '.join(args)}"
        raise KubectlError(msg) from None
    if done.returncode != 0:
        raise KubectlError(done.stderr.strip() or f"kubectl eindigde met exit {done.returncode}: {' '.join(args)}")
    return done.stdout


def read_api(path: str) -> str:
    """Return the body of a GET on the API of OVHcloud. The token stays in the header file of the recipe.

    Raises:
        ConnectionError: The API answered with an error, or not at all.
    """
    command = ["curl", "-sS", "--fail-with-body", "--max-time", "30", "-H", f"@{env('API_HEADER')}", API + path]
    done = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603 - fixed argv, no shell
    if done.returncode != 0:
        msg = f"de API gaf een fout: {done.stderr.strip()} {done.stdout.strip()}"
        raise ConnectionError(msg)
    return done.stdout


def prepare_namespace(kubectl: Kubectl) -> None:
    """Make the namespace of the spike, and wait for the account that a pod needs."""
    namespace = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": NAMESPACE}}
    kubectl(["apply", "-f", "-"], stdin=json.dumps(namespace))
    wait_for(kubectl, "create", "serviceaccount/default", limit=CALL_SECONDS)


def wait_for(kubectl: Kubectl, condition: str, *target: str, limit: int) -> None:
    """Wait in the namespace of the spike until the target has a condition."""
    args = ["-n", NAMESPACE, "wait", f"--for={condition}", *target, f"--timeout={limit}s"]
    kubectl(args, limit=limit + EXTRA_SECONDS)


def wait_for_pods(kubectl: Kubectl, probe: str) -> None:
    """Wait until every pod of a probe is ready."""
    wait_for(kubectl, "condition=Ready", "pod", "-l", f"probe={probe}", limit=READY_SECONDS)


def exec_in(kubectl: Kubectl, pod: str, script: str, *args: str) -> str:
    """Run a shell script in a pod of the spike and return its output. A call that breaks off has no output."""
    try:
        return kubectl(["-n", NAMESPACE, "exec", pod, "--", "sh", "-c", script, "sh", *args])
    except KubectlError as err:
        say(f"geen antwoord uit {pod}: {err}")
        return ""


def poll[T](ask: Callable[[], T], wanted: Callable[[T], bool], *, since: float, limit: float) -> tuple[float | None, T]:
    """Ask until ``STABLE_POLLS`` answers in a row are wanted. An answer counts from the moment that it is there.

    Args:
        ask: Does the request.
        wanted: Whether an answer is the wanted one.
        since: The time of the change in epoch seconds.
        limit: The number of seconds after ``since`` at which the polls stop.

    Returns:
        The seconds from ``since`` to the first of those answers, or None at the limit, and the last answer.
    """
    samples: list[tuple[float, bool]] = []
    while True:
        last = ask()
        moment = time.time() - since
        samples.append((moment, wanted(last)))
        elapsed = stable_since(samples, STABLE_POLLS)
        if elapsed is not None or moment >= limit:
            return elapsed, last
        time.sleep(POLL_SECONDS)


# ─── Clean-up ────────────────────────────────────────────────────────────────


def attempt(errors: list[str], call: Callable[[], object]) -> None:
    """Do one step of a clean-up, and keep its error, so that the next step also runs."""
    try:
        call()
    except KubectlError as err:
        # Without the CRD the cluster has no object of that kind.
        if "the server doesn't have a resource type" not in str(err):
            errors.append(str(err))


def remove_objects(kubectl: Kubectl, probe: str) -> list[str]:
    """Delete every object of a probe in the namespace of the spike and return the errors."""
    errors: list[str] = []
    limit = GONE_SECONDS
    args = [
        "-n",
        NAMESPACE,
        "delete",
        OBJECT_KINDS,
        "-l",
        f"probe={probe}",
        "--ignore-not-found",
        f"--timeout={limit}s",
    ]
    attempt(errors, lambda: kubectl(args, limit=limit + EXTRA_SECONDS))
    return errors


def left_volumes(kubectl: Kubectl) -> list[str]:
    """Return the names of the PVs that belong to a PVC of the spike."""
    items = json.loads(kubectl(["get", "persistentvolume", "-o", "json"]))["items"]
    return [
        item["metadata"]["name"] for item in items if (item["spec"].get("claimRef") or {}).get("namespace") == NAMESPACE
    ]


def remove_volumes(kubectl: Kubectl) -> list[str]:
    """Delete the PVCs of the volume probe, wait until their PVs are gone too, and return the errors."""
    errors = remove_objects(kubectl, "volume")
    start = time.time()
    while True:
        try:
            left = left_volumes(kubectl)
        except KubectlError as err:
            problem = str(err)
        else:
            if not left:
                return errors
            problem = f"{len(left)} volume(s) staan er nog"
        if time.time() - start >= VOLUME_GONE_SECONDS:
            return [*errors, problem]
        time.sleep(POLL_SECONDS)


def restart_cilium(kubectl: Kubectl) -> None:
    """Restart the Cilium agent, which reads its settings at the start, and wait until it runs."""
    kubectl(["-n", "kube-system", "rollout", "restart", CILIUM])
    kubectl(
        ["-n", "kube-system", "rollout", "status", CILIUM, f"--timeout={ROLLOUT_SECONDS}s"],
        limit=ROLLOUT_SECONDS + EXTRA_SECONDS,
    )


def restore_cilium(kubectl: Kubectl) -> list[str]:
    """Remove the setting of the Hubble probe and its pod, and return the errors.

    Cilium restarts only when there was a setting to remove.
    """
    errors = remove_objects(kubectl, "hubble")
    setting = ["ciliumnodeconfigs.cilium.io", "-l", "probe=hubble"]

    def remove_setting() -> None:
        # The output of the delete is no proof, because a repeated delete finds nothing.
        if kubectl(["-n", "kube-system", "get", *setting, "-o", "name"]).strip():
            kubectl(["-n", "kube-system", "delete", *setting, "--ignore-not-found"])
            restart_cilium(kubectl)

    attempt(errors, remove_setting)
    return errors


# ─── NetworkPolicy ───────────────────────────────────────────────────────────


def probe_network_policy(kubectl: Kubectl) -> list[Measurement]:
    """Connect from a client to a server without a policy, with a policy that denies all, and without it again."""
    manifest = str(MANIFESTS / "network-policy.yaml")
    remove_objects(kubectl, "network-policy")
    kubectl(["apply", "-f", manifest, "-l", "part=pods"])
    wait_for_pods(kubectl, "network-policy")
    # The address of the pod leaves DNS out of the measurement.
    server = kubectl(["-n", NAMESPACE, "get", "pod", "policy-server", "-o", "jsonpath={.status.podIP}"]).strip()
    script = 'curl -s -o /dev/null -w \'%{http_code}\' --max-time 5 "$1"; echo " $?"'

    def settle(wanted: Attempt) -> tuple[float, Attempt]:
        """Poll until the wanted answer holds, and return the seconds and the stable answer, if there is one."""
        answers: list[Attempt] = []

        def ask() -> Attempt:
            answers.append(read_attempt(exec_in(kubectl, "policy-client", script, f"http://{server}:8080/")))
            return answers[-1]

        elapsed, last = poll(ask, lambda found: found == wanted, since=time.time(), limit=POLICY_SECONDS)
        if elapsed is not None:
            return elapsed, last
        return POLICY_SECONDS, last if len(set(answers[-STABLE_POLLS:])) == 1 else "onduidelijk"

    def verdict() -> Verdict:
        _, before = settle("open")
        if before == "onduidelijk":
            return not_measured("de verbinding was ook zonder policy niet stabiel, of curl gaf een andere fout")
        if before != "open":
            return judge_policy(before=False, after=False)
        kubectl(["apply", "-f", manifest, "-l", "part=policy"])
        blocked_after, after = settle("geblokkeerd")
        if after == "onduidelijk":
            return not_measured(
                "met de policy was de uitkomst niet stabiel, of curl gaf een andere fout dan een time-out"
            )
        kubectl(["-n", NAMESPACE, "delete", "networkpolicy/deny-all"])
        back_after, restored = settle("open")
        found = judge_policy(before=True, after=after == "open", restored=restored == "open")
        if found.outcome != "werkt":
            return found
        return replace(
            found, detail=f"{found.detail}; geblokkeerd na {blocked_after:.0f} s, terug na {back_after:.0f} s"
        )

    return [Measurement("cilium", "network-policy", verdict())]


# ─── Hubble ──────────────────────────────────────────────────────────────────


def agent_error(kubectl: Kubectl) -> str:
    """Return the last line about Hubble with an error or a warning in the log of the agent, or an empty text."""
    try:
        log = kubectl(["-n", "kube-system", "logs", CILIUM, "-c", "cilium-agent", "--tail=5000"])
    except KubectlError:
        return ""
    lines = [line for line in log.splitlines() if "hubble" in line.lower() and re.search(r"level=(error|warn)", line)]
    return f"; log van de agent: {lines[-1]}" if lines else ""


def refused(err: KubectlError, doing: str) -> Verdict:
    """Judge an error while Hubble is turned on or read; only an answer of the cluster is a result."""
    if is_cluster_refusal(str(err)):
        return Verdict("faalt", f"{doing}: {err}")
    return not_measured(f"{doing}: {err}")


def watch_flows(kubectl: Kubectl, limit: float) -> Verdict:
    """Make traffic from the pod to S3 until Hubble shows it, or until ``limit`` seconds passed."""
    script = 'curl -4 -s -o /dev/null -w \'%{remote_ip} %{http_code}\' --max-time 10 "$1"; echo " $?"'
    observe = ["-n", "kube-system", "exec", CILIUM, "-c", "cilium-agent", "--"]
    observe += ["hubble", "observe", "--namespace", NAMESPACE, "--last", "50", "-o", "json"]
    start = time.time()
    while True:
        verdict = not_measured("de pod kreeg geen antwoord van het bekende adres, dus er was geen verkeer om te zien")
        address, _, rest = exec_in(kubectl, "hubble-client", script, env("S3_ENDPOINT")).partition(" ")
        # Any HTTP status proves that both sides spoke.
        if address and read_reply(rest).status:
            try:
                flow = find_flow(kubectl(observe), namespace=NAMESPACE, pod="hubble-client", address=address)
            except KubectlError as err:
                verdict = refused(err, "hubble observe")
            else:
                if flow is not None:
                    return Verdict("werkt", f"hubble observe toont {flow}")
                verdict = Verdict("faalt", "hubble observe antwoordt, maar toont geen stroom van de pod naar het adres")
        if time.time() - start >= limit:
            return verdict
        time.sleep(POLL_SECONDS)


def probe_hubble(kubectl: Kubectl) -> list[Measurement]:
    """Look for a flow of a pod to a known address, first without our setting and then with it."""
    manifest = str(MANIFESTS / "hubble.yaml")

    def with_setting() -> Verdict:
        try:
            kubectl(["apply", "-f", manifest, "-l", "part=config"])
            restart_cilium(kubectl)
        except KubectlError as err:
            found = refused(err, "Hubble aanzetten")
            return replace(found, detail=found.detail + agent_error(kubectl))
        found = watch_flows(kubectl, FLOW_SECONDS)
        return replace(found, detail=found.detail + agent_error(kubectl)) if found.outcome == "faalt" else found

    def verdict() -> Verdict:
        # A killed run can leave the setting behind, and that is no baseline.
        if errors := restore_cilium(kubectl):
            return not_measured(f"een oude instelling is niet weg: {'; '.join(errors)}")
        kubectl(["apply", "-f", manifest, "-l", "part=client"])
        wait_for_pods(kubectl, "hubble")
        before = watch_flows(kubectl, BASELINE_SECONDS)
        if before.outcome == "werkt":
            return Verdict("werkt", f"Hubble stond al aan, de instelling zelf is niet gemeten: {before.detail}")
        if before.outcome == "niet getest":
            return not_measured(f"zonder instelling was er geen duidelijke uitkomst: {before.detail}")
        after = with_setting()
        return replace(after, detail=f"zonder instelling: {before.detail}; met instelling: {after.detail}")

    return [Measurement("cilium", "hubble", verdict())]


# ─── Egress address ──────────────────────────────────────────────────────────


def start_reader(kubectl: Kubectl) -> None:
    """Start the pod with the keys of both readers. The keys go to kubectl on stdin, and to curl in a file."""
    remove_objects(kubectl, "egress-ip")
    keys = {
        reader: f'user = "{env(f"{reader.upper()}_ACCESS_KEY_ID")}:{env(f"{reader.upper()}_SECRET_ACCESS_KEY")}"\n'
        for reader in READERS
    }
    metadata = {"name": "egress-keys", "namespace": NAMESPACE, "labels": {"probe": "egress-ip"}}
    secret = {"apiVersion": "v1", "kind": "Secret", "metadata": metadata, "stringData": keys}
    kubectl(["create", "-f", "-"], stdin=json.dumps(secret))
    kubectl(["apply", "-f", str(MANIFESTS / "egress.yaml")])
    wait_for_pods(kubectl, "egress-ip")


def ask_s3(kubectl: Kubectl, reader: str) -> Reply:
    """Read the test object from the pod with the key of one reader. A call that breaks off is no answer."""
    host = env("S3_ENDPOINT").removeprefix("https://")
    script = (
        'curl -4 -s --max-time 10 -K "/keys/$1" --aws-sigv4 "aws:amz:$2:s3" -w \'\\n%{http_code}\' "$3"; echo " $?"'
    )
    url = f"https://{env('DATA_BUCKET')}.{host}/{SEED_KEY}"
    return read_reply(exec_in(kubectl, "egress-client", script, reader, env("S3_REGION"), url))


def probe_egress_control(kubectl: Kubectl) -> list[Measurement]:
    """Prove that the pod can read the object with a key that has no address condition."""
    # Without this address the next phases have no policy to measure.
    env("GATEWAY_IP")
    start_reader(kubectl)
    elapsed, last = poll(lambda: ask_s3(kubectl, "reader_b"), is_success, since=time.time(), limit=CONTROL_SECONDS)
    if elapsed is not None:
        verdict = Verdict("werkt", f"de pod leest het testobject zonder adresvoorwaarde: {answer(last)}")
    elif last.status == HTTPStatus.NOT_FOUND:
        verdict = not_measured("het testobject ontbreekt, draai eerst just spike-eu-cloud-run storage source-ip")
    else:
        verdict = not_measured(f"de pod kan het testobject niet lezen: {answer(last)}")
    return [Measurement("reader_b", "egress-ip controle", verdict)]


def probe_egress(kubectl: Kubectl, *, allowed: bool) -> list[Measurement]:
    """Read the object under the changed policy, until the answer of reader_a is the expected one."""
    case = "egress-ip adres van de gateway" if allowed else "egress-ip ander adres"
    proof = Path(env("EGRESS_PROOF"))
    if not allowed and not proof.exists():
        verdict = not_measured("de pod was met het adres van de gateway niet toegelaten, dus een weigering zegt niets")
        return [Measurement("reader_a", case, verdict)]
    if not os.environ.get(f"{ENV_PREFIX}CHANGED_AT"):
        return [Measurement("reader_a", case, not_measured("de apply van de policy mislukte"))]
    start_reader(kubectl)
    wanted = is_success if allowed else is_policy_refusal
    elapsed, last = poll(
        lambda: {reader: ask_s3(kubectl, reader) for reader in READERS},
        lambda replies: wanted(replies["reader_a"]) and is_success(replies["reader_b"]),
        since=float(env("CHANGED_AT")),
        limit=EGRESS_SECONDS,
    )
    if allowed and elapsed is not None:
        proof.touch()
    return [Measurement("reader_a", case, judge_egress(Wait(elapsed, 0.0, last), allowed=allowed))]


# ─── Volumes ─────────────────────────────────────────────────────────────────


def read_volume(volume: str) -> Verdict:
    """Read the type and the encryption of a volume from the API.

    Version 2 can know a new volume without its state, so it gets a moment.
    Version 1 has no field for the encryption, and only gives the type.
    """
    project = env("PROJECT")
    start = time.time()
    while True:
        missing = "API v2 noemt de versleuteling niet"
        try:
            block = json.loads(read_api(f"/v2/publicCloud/project/{project}/storage/block/volume/{volume}"))
            state = block["currentState"]
            return judge_volume(state["volumeType"], encrypted=state["encryption"]["enabled"])
        except (KeyError, TypeError):
            pass
        except (ConnectionError, ValueError) as err:
            missing = "API v2 gaf geen antwoord"
            say(f"{missing}: {err}")
        if time.time() - start >= BLOCK_SECONDS:
            break
        time.sleep(POLL_SECONDS)
    volume_type = json.loads(read_api(f"/v1/cloud/project/{project}/volume/{volume}"))["type"]
    return judge_volume_type(volume_type, missing)


def measure_volume(kubectl: Kubectl, name: str) -> Verdict:
    """Make a volume of one StorageClass and read what OVHcloud made."""
    if not CLASS_NAME.fullmatch(name):
        return not_measured("de naam van de StorageClass past niet in het manifest")
    manifest = (MANIFESTS / "volume.yaml").read_text().replace("STORAGE_CLASS_NAME", name)
    claim = f"volume-{name}"
    try:
        kubectl(["apply", "-f", "-"], stdin=manifest)
        wait_for(kubectl, "jsonpath={.status.phase}=Bound", f"persistentvolumeclaim/{claim}", limit=BOUND_SECONDS)
        fields = ["-n", NAMESPACE, "get", "persistentvolumeclaim", claim, "-o", "jsonpath={.spec.volumeName}"]
        volume = kubectl(
            ["get", "persistentvolume", kubectl(fields).strip(), "-o", "jsonpath={.spec.csi.volumeHandle}"]
        )
        return read_volume(volume.strip())
    except (KubectlError, ConnectionError, ValueError, KeyError) as err:
        return not_measured(f"{err}{warnings_of(kubectl, claim)}")


def warnings_of(kubectl: Kubectl, name: str) -> str:
    """Return the last warning of the cluster about an object, or an empty text."""
    fields = f"involvedObject.name={name},type=Warning"
    try:
        events = kubectl(["-n", NAMESPACE, "get", "events", "--field-selector", fields, "-o", "json"])
    except KubectlError:
        return ""
    messages = [item.get("message", "") for item in json.loads(events)["items"]]
    return f"; melding van het cluster: {messages[-1]}" if messages else ""


def probe_volume(kubectl: Kubectl) -> list[Measurement]:
    """List the StorageClasses, and make and remove one volume per class that OVHcloud provisions."""
    # A volume that nobody can read from the API is not worth its price.
    env("API_HEADER")
    classes = read_classes(kubectl(["get", "storageclass", "-o", "json"]))
    found = [Measurement("mks", "volume StorageClasses", judge_classes(classes))]
    blocked = bool(remove_volumes(kubectl))
    for name in [item.name for item in classes if item.relevant]:
        verdict = not_measured("een eerder volume is niet weg, dus er komt geen nieuw volume bij")
        if not blocked:
            try:
                verdict = measure_volume(kubectl, name)
            finally:
                blocked = bool(remove_volumes(kubectl))
        found.append(Measurement(name, "volume versleuteld", verdict))
    if len(found) == 1:
        verdict = not_measured("geen StorageClass maakt een volume bij OVHcloud dat met de PVC verdwijnt")
        found.append(Measurement("mks", "volume versleuteld", verdict))
    return found


# ─── Database ────────────────────────────────────────────────────────────────


def probe_database_zones(_kubectl: Kubectl) -> list[Measurement]:
    """Read the zone of every node from the answer of the API on stdin."""
    say(
        "NOTITIE niet gemeten, uit het schema van provider ovh/ovh 2.27.0: onze root gebruikt "
        "ovh_cloud_project_database, en die toont geen zone. Alleen ovh_cloud_managed_database toont de zone per node, "
        "als uitvoer. Beide hebben alleen een regio als invoer, dus OpenTofu kan de zone niet afdwingen."
    )
    if os.environ.get(f"{ENV_PREFIX}DATABASE_ID"):
        verdict = judge_zones(read_zones(sys.stdin.read()))
    else:
        verdict = not_measured("de state van root paris heeft geen database")
    return [Measurement("postgresql", "database-zones", verdict)]


# ─── Entry point ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Step:
    """A probe and what removes its changes. Without ``clean_up`` the probe does not use the cluster."""

    probe: Callable[[Kubectl], list[Measurement]]
    clean_up: Callable[[Kubectl], list[str]] | None = None


def egress_step(probe: Callable[[Kubectl], list[Measurement]]) -> Step:
    """Return a phase of egress-ip with its clean-up."""
    return Step(probe, lambda kubectl: remove_objects(kubectl, "egress-ip"))


STEPS = {
    "network-policy": Step(probe_network_policy, lambda kubectl: remove_objects(kubectl, "network-policy")),
    "volume": Step(probe_volume, remove_volumes),
    "egress-ip control": egress_step(probe_egress_control),
    "egress-ip allowed": egress_step(lambda kubectl: probe_egress(kubectl, allowed=True)),
    "egress-ip denied": egress_step(lambda kubectl: probe_egress(kubectl, allowed=False)),
    "hubble": Step(probe_hubble, restore_cilium),
    "database-zones": Step(probe_database_zones),
}


def stop(number: int, _frame: object) -> NoReturn:
    """End the step after a signal, so that its clean-up runs."""
    ignore_signals()
    sys.exit(128 + number)


def ignore_signals() -> None:
    """Ignore further signals in this process. Only the handlers of this script change.

    A kubectl that starts after this call inherits that for SIGINT and SIGHUP.
    SIGTERM can still end that kubectl, because a Go program handles SIGTERM itself.
    """
    for each in STOP_SIGNALS:
        if signal.getsignal(each) is stop:
            signal.signal(each, signal.SIG_IGN)


def run_step(name: str, kubectl: Kubectl) -> list[Measurement]:
    """Run one probe and its clean-up, and return the results of both."""
    step = STEPS[name]
    found: list[Measurement] = []
    errors: list[str] = []
    if step.clean_up is not None and not os.environ.get(f"{ENV_PREFIX}KUBECONFIG"):
        reason = "de state van root paris heeft geen cluster, draai eerst just spike-eu-cloud-run paris up"
        return [Measurement("mks", name, not_measured(reason))]
    try:
        if step.clean_up is not None:
            prepare_namespace(kubectl)
        found = step.probe(kubectl)
    except Exception as err:  # noqa: BLE001 - a probe that breaks off gives one clear line without a traceback
        found = [Measurement("mks", name, not_measured(f"stap afgebroken: {type(err).__name__}: {err}"))]
    finally:
        ignore_signals()
        if step.clean_up is not None:
            errors = step.clean_up(kubectl)
        # After a signal there is no RESULT line, so the errors also get a line of their own.
        for error in errors:
            say(f"opruimen mislukt: {error}")
    if errors:
        found.append(Measurement("mks", f"{name} opruimen", Verdict("faalt", "; ".join(errors), decided=False)))
    return found


def main(arguments: list[str], kubectl: Kubectl = run_kubectl) -> int:
    """Run one step.

    Returns:
        0, 1 when a case ended without a conclusion or the clean-up failed, or 2 for an unknown step.
    """
    name = " ".join(arguments)
    if name not in STEPS:
        say(f"onbekende stap {name!r}, kies uit: {', '.join(STEPS)}")
        return 2
    found = run_step(name, kubectl)
    for measurement in found:
        emit(measurement)
    return 0 if all(measurement.verdict.decided for measurement in found) else 1


if __name__ == "__main__":
    for each_signal in STOP_SIGNALS:
        signal.signal(each_signal, stop)
    sys.exit(main(sys.argv[1:]))
