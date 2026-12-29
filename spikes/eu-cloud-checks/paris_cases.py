# SPDX-License-Identifier: MPL-2.0
"""Pure decisions of the measurements in Paris (#619).

Uses the standard library only. ``paris.py`` does the calls.
"""

import json
import re
from dataclasses import dataclass
from typing import Literal

from cases import Reply, redact
from storage_cases import Verdict, Wait, answer, is_policy_refusal, is_success

type Attempt = Literal["open", "geblokkeerd", "onduidelijk"]

CURL_OK = "0"
CURL_TIMEOUT = "28"
HTTP_OK = "200"

OVH_HOST = re.compile(r"[\w.-]+\.ovh\.net")
UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")
# The last line of the output of curl in a pod: the HTTP status and the exit code of curl.
CURL_END = re.compile(r"(\d{3}) (\d+)\s*\Z")
S3_CODE = re.compile(r"<Code>(\w+)</Code>")
# A message in which the cluster refuses something. An overloaded or unreachable API server is no refusal.
CLUSTER_REFUSAL = re.compile(
    r"Error from server \((?!Timeout|ServerTimeout|ServiceUnavailable|InternalError|TooManyRequests)"
    r"|no matches for kind|command terminated with exit code|timed out waiting for the condition"
)

DEFAULT_CLASS = "storageclass.kubernetes.io/is-default-class"
CINDER = "cinder.csi.openstack.org"
LUKS_SUFFIX = "-luks"
NODES_IN_PLAN = 2


@dataclass(frozen=True)
class StorageClass:
    """The fields of a StorageClass that matter for the volume probe."""

    name: str
    provisioner: str
    reclaim_policy: str
    default: bool

    @property
    def relevant(self) -> bool:
        """Whether a PVC of this class makes a volume at OVHcloud that goes away with the PVC."""
        return self.provisioner == CINDER and self.reclaim_policy == "Delete"


def hide(text: str, secrets: set[str]) -> str:
    """Hide what ``cases.redact`` hides, and also the hosts of OVHcloud and every UUID."""
    text = OVH_HOST.sub("<host>", redact(text, secrets))
    return UUID.sub("<id>", text)


def not_measured(detail: str) -> Verdict:
    """Return the verdict on a probe that gave no conclusion."""
    return Verdict("niet getest", detail, decided=False)


def is_cluster_refusal(message: str) -> bool:
    """Return whether an error of kubectl is an answer of the cluster, and not a failed connection."""
    return CLUSTER_REFUSAL.search(message) is not None


# ─── NetworkPolicy ───────────────────────────────────────────────────────────


def read_attempt(output: str) -> Attempt:
    """Read one connection attempt from the end of the output of curl.

    Only a timeout counts as blocked, because Cilium drops the packets.
    A refused connection or a DNS fault has another cause than the policy.
    """
    end = CURL_END.search(output)
    if end is None:
        return "onduidelijk"
    if end.groups() == (HTTP_OK, CURL_OK):
        return "open"
    return "geblokkeerd" if end[2] == CURL_TIMEOUT else "onduidelijk"


def judge_policy(*, before: bool, after: bool, restored: bool = True) -> Verdict:
    """Judge a policy that denies everything.

    Args:
        before: Whether the client reached the server without the policy.
        after: Whether the client reached the server with the policy.
        restored: Whether the client reached the server again after the policy was removed.
    """
    if not before:
        return not_measured("de client bereikte de server ook zonder policy niet")
    if after:
        return Verdict("faalt", "de client bereikt de server ook met een policy die alles weigert")
    if not restored:
        return not_measured(
            "de verbinding kwam zonder policy niet terug, dus de blokkade kan een andere oorzaak hebben"
        )
    return Verdict("werkt", "verbinding zonder policy, time-out met de policy, en weer verbinding na het verwijderen")


# ─── Hubble ──────────────────────────────────────────────────────────────────


def find_flow(output: str, *, namespace: str, pod: str, address: str) -> str | None:
    """Return a description of the first flow from the pod to the address, or None.

    Args:
        output: The output of ``hubble observe -o json``, with one flow per line.
        namespace: The namespace of the pod.
        pod: The name of the pod.
        address: The destination address that curl reported.
    """
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        event = json.loads(line)
        flow = event.get("flow", event)
        source = flow.get("source", {})
        if (source.get("namespace"), source.get("pod_name")) != (namespace, pod):
            continue
        if flow.get("IP", {}).get("destination") != address:
            continue
        port = flow.get("l4", {}).get("TCP", {}).get("destination_port", "?")
        return f"{namespace}/{pod} naar {address}, poort {port}, {flow.get('verdict', 'zonder oordeel')}"
    return None


# ─── Egress address ──────────────────────────────────────────────────────────


def read_reply(output: str) -> Reply:
    """Read the answer of S3 from the body, the HTTP status and the exit code that curl leaves."""
    end = CURL_END.search(output)
    if end is None or end[2] != CURL_OK:
        return Reply(0, None)
    code = S3_CODE.search(output)
    return Reply(int(end[1]), code[1] if code else None)


def judge_egress(wait: Wait, *, allowed: bool) -> Verdict:
    """Judge the polls of one policy, with the last answers of ``reader_a`` and of the control ``reader_b``.

    Args:
        wait: The result of the polls.
        allowed: Whether the policy holds the address of the gateway, or another address.
    """
    reader, control = wait.last["reader_a"], wait.last["reader_b"]
    answers = f"reader_a: {answer(reader)}, reader_b zonder adresvoorwaarde: {answer(control)}"
    policy = "alleen het adres van de gateway" if allowed else "alleen een ander adres"
    if wait.elapsed is not None:
        return Verdict("werkt", f"policy met {policy}, {wait.elapsed:.0f} s na de apply, {answers}")
    opposite = is_policy_refusal(reader) if allowed else is_success(reader)
    if is_success(control) and opposite:
        return Verdict("faalt", f"policy met {policy}, laatste antwoorden: {answers}")
    return not_measured(f"onduidelijk met een policy met {policy}, laatste antwoorden: {answers}")


# ─── Volumes ─────────────────────────────────────────────────────────────────


def read_classes(output: str) -> list[StorageClass]:
    """Read the StorageClasses from the JSON of kubectl."""
    return [
        StorageClass(
            name=item["metadata"]["name"],
            provisioner=item["provisioner"],
            reclaim_policy=item.get("reclaimPolicy", "Delete"),
            default=item["metadata"].get("annotations", {}).get(DEFAULT_CLASS) == "true",
        )
        for item in json.loads(output)["items"]
    ]


def judge_classes(classes: list[StorageClass]) -> Verdict:
    """Name every StorageClass and the default."""
    if not classes:
        return not_measured("het cluster heeft geen StorageClass")
    names = ", ".join(f"{item.name} ({item.reclaim_policy})" for item in classes)
    default = ", ".join(item.name for item in classes if item.default) or "geen"
    return Verdict("werkt", f"standaard: {default}; aanwezig: {names}")


def judge_volume(volume_type: str, *, encrypted: bool, source: str = "encryption.enabled in API v2") -> Verdict:
    """Judge whether a volume is encrypted, and name the source of that answer."""
    if encrypted:
        return Verdict("werkt", f"type {volume_type}, versleuteld volgens {source}")
    return Verdict("faalt", f"type {volume_type}, niet versleuteld volgens {source}")


def judge_volume_type(volume_type: str, missing: str) -> Verdict:
    """Judge a volume by its type in version 1 of the API, which names LUKS.

    Args:
        volume_type: The type in version 1.
        missing: The reason why version 2 did not decide.
    """
    source = f"het type in API v1, want {missing}"
    return judge_volume(volume_type, encrypted=volume_type.endswith(LUKS_SUFFIX), source=source)


# ─── Database ────────────────────────────────────────────────────────────────


def read_zones(output: str) -> list[str]:
    """Return the zone of every node in the answer of the API, with an empty text for a node without one.

    Raises:
        ValueError: The answer is no service with nodes, such as an error message.
    """
    try:
        nodes = json.loads(output)["currentState"]["nodes"]
        return [(node.get("location") or {}).get("availabilityZone") or "" for node in nodes]
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        msg = f"de API gaf geen lijst met nodes: {output.strip() or 'geen antwoord'}"
        raise ValueError(msg) from err


def judge_zones(zones: list[str]) -> Verdict:
    """Judge whether the nodes of the database are in different zones."""
    if len(zones) < NODES_IN_PLAN:
        return not_measured(f"de API toont {len(zones)} node(s), verwacht zijn er {NODES_IN_PLAN}")
    if not all(zones):
        return not_measured(f"de API noemt voor {zones.count('')} van de {len(zones)} nodes geen zone")
    outcome = "werkt" if len(set(zones)) > 1 else "faalt"
    return Verdict(outcome, f"{len(zones)} nodes, zones: {', '.join(zones)}")
