# SPDX-License-Identifier: MPL-2.0
"""Render the charts and check that a changed ConfigMap restarts the pods that read it."""

import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import pytest
from tests.deploy.test_chart import (
    CHART_DIR,
    CODE_LOCATION,
    HR_LOCATION,
    LOCAL_PLATFORM,
    PADC_FILES,
    PADC_SCALARS,
    RENDERS,
    RESOURCE_RENDERS,
    Manifest,
    find,
    render,
)
from tests.deploy.test_integration_chart import INTEGRATION_CHART, REQUIRED_VALUES, SWITCHES

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")

# A Job and a CronJob start a new pod for every run, so they always read the current ConfigMap.
LONG_RUNNING = frozenset({"Deployment", "StatefulSet", "DaemonSet"})
CONFIG_KEYS = frozenset({"configMap", "configMapRef", "configMapKeyRef"})
PROBE = "restart-probe"

CODE_LOCATION_REASON = (
    "The Dagster subchart renders this pod and cannot read a ConfigMap of the parent chart. "
    "A run pod reads the ConfigMap at its start, and docs/06-deployment.md gives the restart of the code location."
)
# The pairs of a workload and a ConfigMap that an upgrade does not restart, with the reason.
NO_RESTART = {
    (CODE_LOCATION, "srdp-ducklake-storage"): CODE_LOCATION_REASON,
    (HR_LOCATION, "srdp-ducklake-storage"): CODE_LOCATION_REASON,
    (HR_LOCATION, "srdp-uc3-lineage"): CODE_LOCATION_REASON,
}

# Together the layers of a chart render every ConfigMap template of that chart.
LAYERS = {
    CHART_DIR: (
        ((*LOCAL_PLATFORM, "values-local-s3.yaml"), ("monitoring.enabled=true",)),
        (PADC_FILES, PADC_SCALARS),
    ),
    INTEGRATION_CHART: (((), (*REQUIRED_VALUES, *SWITCHES)),),
}


class ConfigTemplate(NamedTuple):
    """One ConfigMap in a template file: the chart, the file and the position of its document."""

    chart: Path
    file: str
    document: int


def config_templates() -> Iterator[ConfigTemplate]:
    """Yield every ConfigMap that the templates of the two charts hold, without the subcharts."""
    for chart in LAYERS:
        for path in sorted((chart / "templates").glob("*.yaml")):
            for position, document in enumerate(path.read_text().split("\n---\n")):
                if re.search(r"^kind: ConfigMap$", document, re.MULTILINE):
                    yield ConfigTemplate(chart, path.name, position)


def edited_chart(template: ConfigTemplate, target: Path) -> Path:
    """Copy the chart and add one key to one ConfigMap template, as a new release of the chart would."""
    shutil.copytree(template.chart, target)
    path = target / "templates" / template.file
    documents = path.read_text().split("\n---\n")
    documents[template.document], count = re.subn(
        r"^data:\n", f"data:\n  {PROBE}: changed\n", documents[template.document], flags=re.MULTILINE
    )
    assert count == 1
    path.write_text("\n---\n".join(documents))
    return target


def pod_templates(manifests: list[Manifest]) -> dict[str, Manifest]:
    """Return the pod template of every long-running workload by its name."""
    return {m["metadata"]["name"]: m["spec"]["template"] for m in manifests if m["kind"] in LONG_RUNNING}


def config_names(node: object) -> Iterator[str]:
    """Yield the name of every ConfigMap that a pod template reads, as a volume or as env."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in CONFIG_KEYS:
                yield value["name"]
            else:
                yield from config_names(value)
    elif isinstance(node, list):
        for value in node:
            yield from config_names(value)


@pytest.mark.parametrize("template", list(config_templates()), ids=lambda t: f"{t.file}-{t.document}")
def test_changed_config_restarts_its_readers(template: ConfigTemplate, tmp_path: Path) -> None:
    """A new ConfigMap changes the pod template of each workload that reads it, and of no other workload."""
    chart = edited_chart(template, tmp_path / "chart")
    edited = set()
    for values_files, set_values in LAYERS[template.chart]:
        before = pod_templates(render(*values_files, set_values=set_values, chart=template.chart))
        manifests = render(*values_files, set_values=set_values, chart=chart)
        after = pod_templates(manifests)
        names = {m["metadata"]["name"] for m in manifests if m["kind"] == "ConfigMap" and PROBE in (m["data"] or {})}
        edited |= names
        readers = {w for w, pod in before.items() for name in config_names(pod) if name in names}
        excepted = {w for w, name in NO_RESTART if name in names}
        assert {w for w in before if before[w] != after[w]} == readers - excepted
    assert len(edited) == 1, "no layer renders this ConfigMap, so add its component to LAYERS"


@pytest.mark.parametrize("case", RESOURCE_RENDERS)
def test_config_readers_have_a_checksum(case: str) -> None:
    """Each workload that reads a ConfigMap of the chart or a subchart has a checksum, with every values layer."""
    values_files, set_values = RESOURCE_RENDERS[case]
    manifests = render(*values_files, set_values=set_values)
    rendered = {m["metadata"]["name"] for m in manifests if m["kind"] == "ConfigMap"}
    unchecked = {
        (workload, name)
        for workload, pod in pod_templates(manifests).items()
        for name in config_names(pod)
        if name in rendered and not any(key.startswith("checksum/") for key in pod["metadata"].get("annotations") or {})
    }
    assert unchecked - set(NO_RESTART) == set()


def test_marquez_restarts_on_a_new_setting() -> None:
    """The TLS mode of Postgres is in the configuration of Marquez, so it changes the checksum."""
    values_files, set_values = RENDERS["local"]
    first, second = (
        find(render(*values_files, set_values=(*set_values, *extra)), "Deployment", "marquez")["spec"]["template"]
        for extra in ((), ("global.postgresqlSslMode=verify-full",))
    )
    assert first["metadata"].get("annotations") != second["metadata"].get("annotations")


def test_alloy_restarts_on_a_new_setting() -> None:
    """The namespace is in the configuration of Alloy and nowhere else in its pod template."""
    values_files, set_values = RENDERS["local-monitoring"]
    first, second = (
        find(
            render(*values_files, set_values=set_values, extra_args=("--namespace", namespace)),
            "Deployment",
            "monitoring-alloy",
        )["spec"]["template"]
        for namespace in ("srdp", "other")
    )
    assert first != second
