# SPDX-License-Identifier: MPL-2.0
"""Tests for the local environment of the OVHcloud Lakehouse spike (#631)."""

import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest
import yaml
from tests.spikes.lakehouse_modules import load

lh_api = load("lh_api")

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = REPO_ROOT / "spikes" / "ovhcloud-lakehouse" / "compose.yml"
PROJECT = "srdp-ovhcloud-lakehouse"
CHECKSUMS = ("AWS_REQUEST_CHECKSUM_CALCULATION", "AWS_RESPONSE_CHECKSUM_VALIDATION")
LOCAL_SECRETS = "ovhcloud-lakehouse-spike-local.secrets"
CLOUD_SECRETS = "ovhcloud-lakehouse-spike.secrets"


def compose() -> dict:
    """Return the parsed Compose file."""
    return yaml.safe_load(COMPOSE.read_text())


def services() -> dict[str, dict]:
    """Return the services of the Compose file."""
    return compose()["services"]


def run_just(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a just command in the repo root, or skip when just is not installed."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env
    )


def stub_env(home: Path) -> tuple[dict[str, str], Path]:
    """Return an environment with a temporary home and a stub docker that logs its arguments."""
    stub_bin = home / "stub-bin"
    stub_bin.mkdir()
    log = home / "docker.log"
    stub = stub_bin / "docker"
    stub.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n')
    stub.chmod(0o755)
    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{stub_bin}{os.pathsep}{os.environ['PATH']}",
        "DOCKER_HOST": "unix:///nonexistent",
    }
    return env, log


def cloud_values() -> dict[str, str]:
    """Return a value for every key that `lh_api.py` writes for a lakehouse, without the SQL keys."""
    connection = lh_api.Connection(**dict.fromkeys(lh_api.Connection.model_fields, "cloud-value"))
    account = lh_api.Credentials(**dict.fromkeys(lh_api.Credentials.model_fields, "cloud-value"))
    lines = lh_api.settings_lines(connection, dict.fromkeys(lh_api.ACCOUNTS, account))
    return dict(line.split("=", 1) for line in lines if "_SQL_" not in line)


def write_cloud_file(home: Path, values: dict[str, str]) -> None:
    """Write the cloud secrets file in a temporary home."""
    cfg = home / ".config" / "platform"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / CLOUD_SECRETS).write_text("".join(f"{key}={value}\n" for key, value in values.items()))


def test_compose_project_is_isolated() -> None:
    """The project shares no network, volume, container name or path with another stack."""
    config = compose()
    assert config["name"] == PROJECT
    for section in ("networks", "volumes"):
        assert not [name for name, spec in config[section].items() if spec and "external" in spec]
    assert not [name for name, spec in config["services"].items() if "container_name" in spec]
    assert "deploy/docker" not in COMPOSE.read_text()


def test_ports_listen_on_loopback() -> None:
    """A published port listens on loopback only."""
    open_ports = [port for spec in services().values() for port in spec.get("ports", [])]
    assert all(str(port).startswith("127.0.0.1:") for port in open_ports), open_ports


def test_services_are_hardened() -> None:
    """No process in a container gets more privileges than it starts with."""
    for name, spec in services().items():
        assert "no-new-privileges:true" in spec.get("security_opt", []), name


def test_images_have_their_own_tag() -> None:
    """A build never overwrites an image of another stack."""
    built = {name: spec for name, spec in services().items() if "build" in spec}
    assert built
    for name, spec in built.items():
        assert spec["image"].startswith(f"{PROJECT}/"), name


def test_no_account_key_in_containers() -> None:
    """No container gets a key of the OVHcloud account."""
    for name, spec in services().items():
        assert not [key for key in spec.get("environment", {}) if key.startswith(("OVH_", "TF_VAR_"))], name


def test_checksums_are_when_required() -> None:
    """Every container asks for checksums only when S3 requires them."""
    for name, spec in services().items():
        environment = spec.get("environment", {})
        assert [environment.get(key) for key in CHECKSUMS] == ["when_required"] * 2, name


def test_unknown_target_is_refused(tmp_path: Path) -> None:
    """A target other than local or ovh stops before any docker call."""
    env, log = stub_env(tmp_path)
    result = run_just("_spike-lakehouse-compose", "prod", "up", env=env)
    assert result.returncode == 2, result.stderr
    assert not log.exists()


@pytest.mark.parametrize(("target", "files"), [("local", [LOCAL_SECRETS]), ("ovh", [LOCAL_SECRETS, CLOUD_SECRETS])])
def test_target_chooses_env_files(tmp_path: Path, target: str, files: list[str]) -> None:
    """The local file always loads, and for ovh the cloud file loads after it."""
    env, log = stub_env(tmp_path)
    write_cloud_file(tmp_path, cloud_values())
    result = run_just("_spike-lakehouse-compose", target, "config", env=env)
    assert result.returncode == 0, result.stderr
    words = log.read_text().split()
    assert [Path(words[i + 1]).name for i, word in enumerate(words) if word == "--env-file"] == files


@pytest.mark.parametrize(("command", "code", "called"), [("up", 2, False), ("down", 0, True)])
def test_ovh_without_cloud_file(tmp_path: Path, command: str, *, code: int, called: bool) -> None:
    """Without the cloud file only down runs, because a run would use the local lake as ovh."""
    env, log = stub_env(tmp_path)
    result = run_just("_spike-lakehouse-compose", "ovh", "--profile", "run", command, env=env)
    assert result.returncode == code, result.stderr
    assert log.exists() is called


@pytest.mark.parametrize("empty", [None, "LAKEHOUSE_SPIKE_READER_S3_SECRET"])
def test_ovh_refuses_partial_cloud_file(tmp_path: Path, empty: str | None) -> None:
    """A key without a value in the cloud file stops before docker, and only its name is shown."""
    env, log = stub_env(tmp_path)
    values = {"LAKEHOUSE_SPIKE_ID": "cloud-value"} if empty is None else cloud_values() | {empty: ""}
    write_cloud_file(tmp_path, values)
    result = run_just("_spike-lakehouse-compose", "ovh", "--profile", "run", "run", "runner", env=env)
    assert result.returncode == 2, result.stderr
    assert not log.exists()
    missing = set(cloud_values()) if empty is None else {empty}
    assert {key for key in cloud_values() if key in result.stderr} == missing
    assert "just spike-lakehouse-up resume" in result.stderr
    assert "cloud-value" not in result.stdout + result.stderr


def test_ovh_down_runs_with_partial_cloud_file(tmp_path: Path) -> None:
    """A half-made lakehouse can still be taken down."""
    env, log = stub_env(tmp_path)
    write_cloud_file(tmp_path, {"LAKEHOUSE_SPIKE_ID": "cloud-value"})
    result = run_just("_spike-lakehouse-compose", "ovh", "--profile", "run", "down", env=env)
    assert result.returncode == 0, result.stderr
    assert log.exists()


@pytest.mark.parametrize("key", ["LAKEHOUSE_SPIKE_SQL_URL", "LAKEHOUSE_SPIKE_SQL_CATALOG"])
def test_runner_gets_the_sql_endpoint(key: str) -> None:
    """The runner gets the SQL endpoint, and an empty value when the target has none."""
    assert services()["runner"]["environment"][key] == f"${{{key}:-}}"


def test_secret_recipe_keeps_existing_lines(tmp_path: Path) -> None:
    """The recipe adds the missing secrets, keeps the other lines and prints no value."""
    env, _ = stub_env(tmp_path)
    secrets = tmp_path / ".config" / "platform" / LOCAL_SECRETS
    secrets.parent.mkdir(parents=True)
    # No newline at the end: an appended line must not merge with this one.
    secrets.write_text("LAKEHOUSE_SPIKE_REALM=kept\nLAKEHOUSE_SPIKE_LOCAL_PG_PASSWORD=existing")
    first = run_just("_spike-lakehouse-secret", env=env)
    assert first.returncode == 0, first.stderr
    written = secrets.read_text()
    values = dict(line.split("=", 1) for line in written.splitlines())
    assert values["LAKEHOUSE_SPIKE_REALM"] == "kept"
    assert values["LAKEHOUSE_SPIKE_LOCAL_PG_PASSWORD"] == "existing"  # noqa: S105 - a test value
    assert len(values) == 7
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    generated = [value for value in values.values() if len(value) >= 32]
    assert len(generated) == 3
    assert not [value for value in generated if value in first.stdout + first.stderr]
    assert run_just("_spike-lakehouse-secret", env=env).returncode == 0
    assert secrets.read_text() == written


def test_time_limit_stops_the_whole_group() -> None:
    """A command over its limit exits 75 and leaves no child process behind."""
    prefix = run_just("--evaluate", "_spike_lakehouse_limit")
    assert prefix.returncode == 0, prefix.stderr
    started = time.monotonic()
    # A child that survives would hold the output pipe open until its sleep ends.
    result = subprocess.run(  # noqa: S603
        ["bash", "-c", f"{prefix.stdout} 1 sh -c 'sleep 30 & sleep 30; wait'"],  # noqa: S607
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 75
    assert time.monotonic() - started < 15
