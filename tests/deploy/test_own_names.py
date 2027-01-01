"""Issue #462: a name of our own has no srdp, and no old name comes back outside the history."""

import re
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from tests.deploy.test_cloud_names import tracked_lines
from tests.deploy.test_compose_integration import OverlayLoader
from tests.deploy.test_platform_release import workflow

REPO_ROOT = Path(__file__).resolve().parents[2]
HISTORY = ("docs/specs/", "docs/research/", "docs/adr/", "spikes/", "CHANGELOG.md", "DEMO-CHANGES.md")
OLD_GITOPS_FOLDER = re.compile(r"gitops/srdp\b|(?<![\w/])srdp/(base|ovhcloud|scaleway)\b|\.\./srdp/")
COMPOSE_DIR = REPO_ROOT / "deploy/docker"
OLD_CONTAINERS = frozenset(
    {
        "srdp-kafka",
        "srdp-kafka-init",
        "srdp-kafka-connect",
        "srdp-gold-event-listener",
        "srdp-gravitee-db",
        "srdp-gravitee-management-api",
        "srdp-gravitee-gateway",
        "srdp-gravitee-portal",
        "srdp-gravitee-setup",
        "srdp-soap-keys-init",
        "srdp-soap-stub",
        "srdp-camel",
        "srdp-hr-source",
        "srdp-hr-source-cdc-init",
    }
)
OLD_NETWORKS = frozenset({"srdp-gravitee", "srdp-integration"})
# Secrets are called srdp-kafka, srdp-gravitee and srdp-hr-source too, so these names are not in the pattern.
OLD_CONTAINER_IN_RECIPE = re.compile(
    r"srdp-(gold-event-listener|kafka-init|gravitee-(db|management-api|gateway|portal|setup)"
    r"|soap-(keys-init|stub)|camel|hr-source-cdc-init)\b|grep -qx srdp-kafka\b"
)

OWN_TOPICS = {
    "lakehouse.gold.materialized",
    "hr.contract.changed",
    "hr.contract.changed.dlt",
    "hr.employee.delivered",
    "hr.employee.delivery.dlt",
}
TOPIC_LISTS = {
    "deploy/docker/kafka-init.sh": r"^topic --topic ([a-z][\w.-]*)",
    "deploy/kubernetes/kafka-profile/base/topics.yaml": r"^  topicName: (\S+)",
    "deploy/opentofu/ovhcloud/integration/envs/dev-kafka/main.tf": r'^    "([^"]+)"\s*= \{ hours',
}
TOPIC_RULES = {
    "deploy/docker/kafka-init.sh": r"^(?:acl .*|  )--topic (\S+)$",
    "deploy/kubernetes/kafka-profile/base/users.yaml": r"^          name: (\S+)$",
    "deploy/opentofu/ovhcloud/integration/envs/dev-kafka/main.tf": r'topic = "([^"]+)"',
}


# A dot can also be written as [.], as in the --include pattern of a recipe.
OLD_TOPICS = re.compile(r"srdp(\.|\[\.\])(gold\1materialized|hr\1contract\1changed|uc3\1(dlt|delivered))")
OLD_IMAGES = re.compile(r"srdp-(oeapi-api|hr-dashboard|platform-setup)\b")
FIRST_RELEASE_WITH_OWN_NAMES = 23
REPORTS = ("docs/demo/testrun-azure.md", "docs/demo/testrun-scaleway.md")


@dataclass(frozen=True)
class Allowed:
    """A line that keeps an old name: its file, a pattern that the line matches and the reason."""

    path: str
    pattern: str
    reason: str


CE_TYPE = "the CloudEvents type changes with #624"
OLD_RELEASES = "old releases keep their names"
SOAP_ROUTE = "integration/camel/src/main/resources/routes/soap-contractmutatie.camel.yaml"
SOAP_ROUTE_TEST = "integration/camel/src/test/java/org/example/integration/soap/SoapRouteTest.java"
ALLOWED = (
    Allowed(SOAP_ROUTE, r"constant: srdp\.hr\.contract\.changed$", CE_TYPE),
    Allowed(SOAP_ROUTE_TEST, r'headers\.get\("ce_type"\)', CE_TYPE),
    Allowed("tests/integration/test_soap_contractmutatie.py", r"ce_type|^EVENT_TYPE = ", CE_TYPE),
    Allowed("docs/architecture/integration.md", r"eigen type, `srdp\.hr\.contract\.changed`", CE_TYPE),
    Allowed("docs/demo/soap-contractmutatie.md", r"`ce_type: srdp\.hr\.contract\.changed`", CE_TYPE),
    Allowed(
        "tests/spikes/test_camel_kafka.py", r'^(TOPIC|DLT) = "', "the test of spikes/camel-kafka, which is history"
    ),
    Allowed("docs/demo/demo-host-runbook.md", r"^OLD_TOPICS=", "the one-time cleanup of the old topics"),
    Allowed("docs/06-deployment.md", r"^The releases up to `0\.1\.0-rc\.22` have the images", OLD_RELEASES),
    Allowed("docs/06-deployment.md", r"^The release `platform-v0\.1\.0-rc\.7` has only", OLD_RELEASES),
)


def old_name_hits(pattern: re.Pattern[str]) -> list[str]:
    """Return each line outside the history and ALLOWED that matches the pattern, as path:line: text."""
    own = Path(__file__).relative_to(REPO_ROOT).as_posix()
    return [
        f"{name}:{number}: {line}"
        for name, number, line in tracked_lines()
        if name != own
        and not name.startswith(HISTORY)
        and name not in REPORTS
        and pattern.search(line)
        and not any(a.path == name and re.search(a.pattern, line) for a in ALLOWED)
    ]


def compose_names(path: Path) -> set[str]:
    """Return each container name and each network name that a Compose file sets."""
    config = yaml.load(path.read_text(), Loader=OverlayLoader)  # noqa: S506
    parts = ((config.get("services") or {}, "container_name"), (config.get("networks") or {}, "name"))
    return {entry[key] for entries, key in parts for entry in entries.values() if entry and entry.get(key)}


def test_no_old_gitops_folder() -> None:
    """The folder is deploy/gitops/lakehouse, and no file names the old folder."""
    assert not (REPO_ROOT / "deploy/gitops/srdp").exists()
    assert (REPO_ROOT / "deploy/gitops/lakehouse/base/helmchart.yaml").is_file()
    assert old_name_hits(OLD_GITOPS_FOLDER) == []


def test_compose_has_no_old_name() -> None:
    """No Compose file gives a container or a network an old name."""
    names = {name for path in COMPOSE_DIR.glob("docker-compose*.yml") for name in compose_names(path)}
    assert names & (OLD_CONTAINERS | OLD_NETWORKS) == set()


def test_integration_compose_has_own_names() -> None:
    """In the integration overlay only the UC3 names still start with srdp, until #694."""
    names = compose_names(COMPOSE_DIR / "docker-compose.integration.yml")
    assert "integration-kafka" in names
    assert [name for name in sorted(names) if name.startswith("srdp-") and "uc3" not in name] == []


def test_recipes_name_new_containers() -> None:
    """The Justfile and e2e name no old container."""
    lines = tracked_lines("Justfile", "e2e")
    assert [f"{name}:{number}: {line}" for name, number, line in lines if OLD_CONTAINER_IN_RECIPE.search(line)] == []


@pytest.mark.parametrize(("path", "pattern"), TOPIC_LISTS.items())
def test_topic_list_has_own_topics(path: str, pattern: str) -> None:
    """Compose, Strimzi and OpenTofu make the same five topics next to the CDC topics, without srdp."""
    topics = set(re.findall(pattern, (REPO_ROOT / path).read_text(), re.MULTILINE))
    assert {topic for topic in topics if not topic.startswith("hr-cdc.")} == OWN_TOPICS


@pytest.mark.parametrize(("path", "pattern"), TOPIC_RULES.items())
def test_each_topic_has_access_rules(path: str, pattern: str) -> None:
    """Each own topic is in an access rule: it occurs outside the list of topics too."""
    assert set(re.findall(pattern, (REPO_ROOT / path).read_text(), re.MULTILINE)) >= OWN_TOPICS


def test_strimzi_cluster_has_own_name() -> None:
    """The Kafka profile, its clients and the recipes name the cluster integration. The Secret srdp-kafka is elsewhere."""
    roots = ("deploy/kubernetes/kafka-profile", "deploy/kubernetes/integration-in-cluster", "Justfile", "e2e")
    lines = tracked_lines(*roots)
    assert [f"{name}:{number}: {line}" for name, number, line in lines if "srdp-kafka" in line] == []


def test_release_images_have_own_names() -> None:
    """The release builds no image with srdp in its name."""
    images = workflow()["env"]["PROJECT_IMAGES"].split()
    assert {"oeapi-api", "hr-dashboard", "platform-setup"} <= set(images)
    assert [image for image in images if image.startswith("srdp")] == []


def test_pins_are_one_release() -> None:
    """Every pin names one release, because the topics of the charts and of the images must match."""
    pins = {
        f"{name}:{number}": found[1]
        for name, number, line in tracked_lines("deploy/gitops", "Justfile")
        if (found := re.search(r'(?:^  version: |_platform_version := )"(0\.1\.0-rc\.\d+)"', line))
    }
    assert len(pins) == 8
    assert len(set(pins.values())) == 1
    assert int(next(iter(pins.values())).rsplit(".", 1)[1]) >= FIRST_RELEASE_WITH_OWN_NAMES


@pytest.mark.parametrize("pattern", [OLD_TOPICS, OLD_IMAGES], ids=["topics", "images"])
def test_no_old_name_in_repo(pattern: re.Pattern[str]) -> None:
    """Outside the history, the dated reports and the allowed lines, no file names an old topic or image."""
    assert old_name_hits(pattern) == []


@pytest.mark.parametrize("allowed", ALLOWED, ids=lambda a: a.path)
def test_allowed_line_still_exists(allowed: Allowed) -> None:
    """Each exception still covers a line with an old name, so a solved one leaves the list."""
    lines = (REPO_ROOT / allowed.path).read_text().splitlines()
    assert [x for x in lines if re.search(allowed.pattern, x) and (OLD_TOPICS.search(x) or OLD_IMAGES.search(x))]


@pytest.mark.parametrize(
    "convention",
    [
        "`src/srdp`",
        "`srdp.toml`",
        "`SRDP_`",
        "`*.srdp.localhost`",
        "`srdp-chart`",
        "`srdp-traefik`",
        "`integration/srdp-*`",
        "`srdp-lake-compare`",
        "`srdp-dagster-code-hr`",
        "Volumes `srdp-*`",
        "`srdp.asset`",
        "`.srdp`",
    ],
)
def test_reference_lists_convention(convention: str) -> None:
    """docs/reference/srdp.md names each convention that keeps srdp."""
    text = (REPO_ROOT / "docs/reference/srdp.md").read_text()
    section = text.split("## Waar `srdp` in een naam blijft", 1)[1].split("\n## ", 1)[0]
    assert convention in section


def test_instructions_hold_the_rule() -> None:
    """The naming rules point to the list of conventions."""
    text = (REPO_ROOT / ".github/instructions/names.instructions.md").read_text()
    assert "docs/reference/srdp.md" in text
    assert "`5512ad0`" in text
