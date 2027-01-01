"""Check which pod reaches which pod under the NetworkPolicies of the Helm chart."""

import shutil
from typing import NamedTuple

import pytest
import yaml
from tests.deploy.test_chart import (
    AZURE_FILES,
    EXTERNAL_POSTGRES_FILES,
    ICEBERG_FILES,
    ICEBERG_VALUES,
    PADC_FILES,
    PADC_SCALARS,
    RENDERS,
    Manifest,
    azure_helm_args,
    render,
)
from tests.deploy.test_gitops import kustomize_build, ovhcloud

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")

# The Kubernetes run launcher gives these labels to the pod of each run.
RUN_POD = {
    "app.kubernetes.io/name": "dagster",
    "app.kubernetes.io/instance": "dagster",
    "app.kubernetes.io/part-of": "dagster",
    "app.kubernetes.io/component": "run_worker",
}
STRANGER = {"app": "stranger"}
CODE = {"srdp-dagster-user-deployments-cbs-example", "srdp-dagster-user-deployments-hr", "run"}
LAKE_APPS = {"api", "duckdb-ui", "marimo", "streamlit"}
TRAEFIK = {"srdp-traefik"}
EVERYONE = {"everyone"}

FULL = {
    ("srdp-traefik", "web"): EVERYONE,
    ("srdp-traefik", "websecure"): EVERYONE,
    ("srdp-traefik", "metrics"): {"monitoring-prometheus"},
    ("srdp-oauth2-proxy", "http"): TRAEFIK,
    ("valkey", 6379): {"srdp-oauth2-proxy"},
    ("srdp-zitadel", 8080): TRAEFIK | {"srdp-zitadel-login", "monitoring-prometheus"},
    ("srdp-zitadel-login", 3000): TRAEFIK,
    ("api", 8000): TRAEFIK,
    ("hub", 8080): TRAEFIK,
    ("marimo", 8000): TRAEFIK,
    ("streamlit", 8000): TRAEFIK,
    ("quarto", 8080): TRAEFIK,
    ("duckdb-ui", 8080): TRAEFIK,
    ("srdp-dagster-webserver-read-only", 80): TRAEFIK,
    # The HR checks in a code location start runs over GraphQL, and values-hr.yaml opens that.
    ("srdp-dagster-webserver", 80): CODE - {"run"} | {"api"},
    ("srdp-dagster-user-deployments-cbs-example", 3030): {
        "srdp-dagster-webserver",
        "srdp-dagster-webserver-read-only",
        "srdp-dagster-daemon",
    },
    ("srdp-dagster-user-deployments-hr", 3030): {
        "srdp-dagster-webserver",
        "srdp-dagster-webserver-read-only",
        "srdp-dagster-daemon",
    },
    ("marquez", 5000): CODE | {"marquez-web"},
    ("marquez-web", 3000): TRAEFIK,
    ("monitoring-grafana", 3000): TRAEFIK,
    ("monitoring-prometheus", 9090): {"monitoring-grafana"},
    ("monitoring-loki", 3100): {"monitoring-grafana", "monitoring-alloy"},
    ("db-postgresql", 9187): {"monitoring-prometheus"},
    ("db-postgresql", 5432): CODE
    | LAKE_APPS
    | {
        "srdp-zitadel",
        "srdp-zitadel-init",
        "srdp-zitadel-setup",
        "srdp-zitadel-cleanup",
        "srdp-dagster-webserver",
        "srdp-dagster-webserver-read-only",
        "srdp-dagster-daemon",
        "marquez",
        "srdp-setup",
        "hr-source-seed",
        "srdp-offsite-backup",
        "db-postgresql",
        "db-postgresql-pgdumpall",
    },
    ("garage", 3900): CODE | LAKE_APPS | {"srdp-offsite-backup"},
    ("garage", 3903): {"srdp-setup"},
}
# Ports of a Service that no pod uses.
CLOSED = {("marquez", 5001): "the admin port of Marquez"}
# Only the monitoring component reads these, and most renders leave it out. FULL has its clients.
METRICS_PORTS = {"metrics", "http-metrics"}


class Pod(NamedTuple):
    """The labels and the named ports of a pod."""

    labels: dict[str, str]
    ports: dict[str, int]


def pods(manifests: list[Manifest]) -> dict[str, Pod]:
    """Return the pod of each workload by name, and the pod of a Dagster run."""
    found = {"run": Pod(RUN_POD, {})}
    for m in manifests:
        if m["kind"] not in {"Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"}:
            continue
        spec = m["spec"]["jobTemplate"]["spec"] if m["kind"] == "CronJob" else m["spec"]
        template = spec["template"]
        ports = {
            p["name"]: p["containerPort"]
            for c in template["spec"]["containers"]
            for p in c.get("ports", [])
            if "name" in p
        }
        found[m["metadata"]["name"]] = Pod((template.get("metadata") or {}).get("labels") or {}, ports)
    return found


def selects(selector: Manifest, labels: dict[str, str]) -> bool:
    """Evaluate a label selector, and fail on an operator that the chart does not use."""
    for expression in selector.get("matchExpressions", []):
        assert expression["operator"] == "In"
        if labels.get(expression["key"]) not in expression["values"]:
            return False
    return all(labels.get(k) == v for k, v in selector.get("matchLabels", {}).items())


def opens(rule: Manifest, client: dict[str, str], server: Pod, port: int) -> bool:
    """Say whether one ingress rule lets this client in on this port."""
    numbers = [server.ports.get(p["port"], p["port"]) for p in rule.get("ports", [])]
    if numbers and port not in numbers:
        return False
    peers = rule.get("from")
    if not peers:
        return True
    assert all(set(peer) == {"podSelector"} for peer in peers)
    return any(selects(peer["podSelector"], client) for peer in peers)


def reaches(manifests: list[Manifest], client: dict[str, str], server: Pod, port: int | str) -> bool:
    """Say whether the policies let a pod with these labels connect, as a network plugin decides it."""
    policies = [
        m["spec"]
        for m in manifests
        if m["kind"] == "NetworkPolicy"
        and "Ingress" in m["spec"]["policyTypes"]
        and selects(m["spec"]["podSelector"], server.labels)
    ]
    if not policies:
        return True
    number = server.ports[port] if isinstance(port, str) else port
    return any(opens(rule, client, server, number) for p in policies for rule in p.get("ingress", []))


def clients(manifests: list[Manifest], name: str, port: int | str) -> set[str]:
    """Return the workloads that reach this port of a workload, or ``everyone`` when a stranger does."""
    found = pods(manifests)
    server = found[name]
    if reaches(manifests, STRANGER, server, port):
        return EVERYONE
    return {client for client, pod in found.items() if reaches(manifests, pod.labels, server, port)}


@pytest.fixture(scope="module")
def full() -> list[Manifest]:
    """Render the chart with every component of a DuckLake installation."""
    return render(
        "values.yaml",
        "values-local.yaml",
        "values-local-s3.yaml",
        "values-platform.yaml",
        "values-hr.yaml",
        set_values=(
            "quarto.enabled=true",
            "marquez.enabled=true",
            "monitoring.enabled=true",
            "zitadel-db.metrics.enabled=true",
            "offsiteBackup.enabled=true",
            "offsiteBackup.s3.bucket=backup",
            "offsiteBackup.s3.endpoint=s3.example.test",
            "offsiteBackup.s3.region=gra",
        ),
    )


@pytest.fixture(scope="module")
def iceberg() -> list[Manifest]:
    """Render the chart on Iceberg with the bundled Garage."""
    garage = ("garage.enabled=true", "ducklakeStorage.s3.bucket=ducklake")
    return render(*ICEBERG_FILES, set_values=(*ICEBERG_VALUES, *garage))


@pytest.fixture(scope="module")
def padc() -> list[Manifest]:
    """Render the chart the way pad C does."""
    return render(*PADC_FILES, set_values=PADC_SCALARS)


@pytest.mark.parametrize(("name", "port"), FULL, ids=str)
def test_only_its_clients_reach_a_service(full: list[Manifest], name: str, port: int | str) -> None:
    assert clients(full, name, port) == FULL[name, port]


def service_ports(manifests: list[Manifest]) -> set[tuple[str, int | str]]:
    """Return the workload and the target port of each Service port."""
    found = pods(manifests)
    return {
        (name, port.get("targetPort", port["port"]))
        for m in manifests
        if m["kind"] == "Service" and m["spec"].get("selector")
        for name, pod in found.items()
        if m["spec"]["selector"].items() <= pod.labels.items()
        for port in m["spec"]["ports"]
    }


@pytest.mark.parametrize("case", RENDERS)
def test_each_service_port_has_a_client(case: str) -> None:
    """A new Service needs a policy for its clients, or a reason in CLOSED."""
    values_files, set_values = RENDERS[case]
    manifests = render(*values_files, set_values=set_values)
    unreachable = {
        (name, port)
        for name, port in service_ports(manifests)
        if port not in METRICS_PORTS and not clients(manifests, name, port)
    }
    assert unreachable - CLOSED.keys() == set()


@pytest.mark.parametrize("case", RENDERS)
def test_a_stranger_reaches_only_the_entry(case: str) -> None:
    """Also a pod without a policy of its own refuses traffic."""
    values_files, set_values = RENDERS[case]
    manifests = render(*values_files, set_values=set_values)
    assert not reaches(manifests, STRANGER, Pod({"app": "new-workload"}, {}), 8080)
    open_ports = {(name, port) for name, port in service_ports(manifests) if clients(manifests, name, port) == EVERYONE}
    assert open_ports == {("srdp-traefik", "web"), ("srdp-traefik", "websecure")}


def test_only_lakekeeper_reaches_openfga(iceberg: list[Manifest]) -> None:
    assert clients(iceberg, "openfga", 8081) == {"lakekeeper"}


def test_lake_clients_reach_lakekeeper(iceberg: list[Manifest]) -> None:
    assert clients(iceberg, "lakekeeper", 8181) == CODE | LAKE_APPS | {"lakekeeper-init"}


def test_iceberg_servers_reach_their_stores(iceberg: list[Manifest]) -> None:
    """Lakekeeper and OpenFGA keep their state in Postgres, and Lakekeeper writes table metadata to the bucket."""
    assert {"lakekeeper", "openfga"} <= clients(iceberg, "db-postgresql", 5432)
    assert "lakekeeper" in clients(iceberg, "garage", 3900)


def test_prometheus_reaches_the_exporter() -> None:
    """With an external Postgres the chart runs an exporter of its own."""
    files = ("values.yaml", *EXTERNAL_POSTGRES_FILES)
    extra = ("monitoring.enabled=true", "monitoring.postgresExporter.enabled=true")
    assert clients(render(*files, set_values=extra), "monitoring-postgres-exporter", 9187) == {"monitoring-prometheus"}


def test_a_replica_copies_the_primary() -> None:
    """The replica of the production example reads from the primary."""
    manifests = render("values-prod.example.yaml")
    assert "db-postgresql-read" in clients(manifests, "db-postgresql-primary", 5432)


def test_padc_closes_the_read_write_webserver(padc: list[Manifest]) -> None:
    """On pad C only the private Traefik of the deployment reaches it, through a policy outside the chart."""
    assert clients(padc, "srdp-dagster-webserver", 80) == set()
    assert clients(padc, "srdp-dagster-webserver-read-only", 80) == TRAEFIK | {"api"}


def test_hr_checks_start_runs_on_azure() -> None:
    """Azure has no private Traefik, and the test set sends GraphQL from the HR pod."""
    manifests = render(*AZURE_FILES, extra_args=azure_helm_args())
    assert clients(manifests, "srdp-dagster-webserver", 80) == CODE - {"run"}


def test_chart_and_git_share_no_policy_name(padc: list[Manifest]) -> None:
    """Flux applies the policies of dev from git, and Helm refuses an object that it did not make."""
    chart = {m["metadata"]["name"] for m in padc if m["kind"] == "NetworkPolicy"}
    git = {
        m["metadata"]["name"]
        for m in yaml.safe_load_all(kustomize_build(ovhcloud("dev/apps")))
        if m["kind"] == "NetworkPolicy" and m["metadata"]["namespace"] == "srdp"
    }
    assert "dagster-webserver-read-write" in git
    assert chart & git == set()


def test_entry_reaches_the_only_webserver() -> None:
    """Without the read-only webserver the route of Dagster goes to the read-write one."""
    manifests = render(
        "values.yaml", "values-local.yaml", set_values=("dagster.dagsterWebserver.enableReadOnly=false",)
    )
    assert clients(manifests, "srdp-dagster-webserver", 80) == TRAEFIK | {"api"}


def test_code_cannot_start_runs_by_default() -> None:
    manifests = render("values.yaml")
    assert clients(manifests, "srdp-dagster-webserver", 80) == {"api"}


def test_network_policies_can_be_turned_off() -> None:
    manifests = render("values.yaml", set_values=("networkPolicies.enabled=false",))
    assert clients(manifests, "api", 8000) == EVERYONE
