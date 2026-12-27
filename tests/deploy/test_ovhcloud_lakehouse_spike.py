# SPDX-License-Identifier: MPL-2.0
"""Tests for the local environment of the OVHcloud Lakehouse spike (#631)."""

import os
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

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


def run_part(home: Path, target: str, part: str) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run a part of the spike with stubs, and return the result and the calls of docker and of the API script."""
    env, log = stub_env(home)
    uv = home / "stub-bin" / "uv"
    # just calls uv for its own variables, so only a call of the API script counts.
    uv.write_text(f'#!/bin/sh\ncase "$*" in *lh_api*) echo "uv $*" >> "{log}" ;; esac\n')
    uv.chmod(0o755)
    result = run_just("spike-lakehouse-run", target, part, env=env)
    return result, log.read_text() if log.exists() else ""


@pytest.mark.parametrize(("target", "part"), [("local", "nonsense"), ("ovh", "nonsense"), ("prod", "catalog")])
def test_run_refuses_unknown_target_or_part(tmp_path: Path, target: str, part: str) -> None:
    """An unknown target or part exits 2 before any call of docker or of the API."""
    result, calls = run_part(tmp_path, target, part)
    assert result.returncode == 2, result.stderr
    assert calls == ""


@pytest.mark.parametrize(
    ("part", "script"),
    [("catalog", "lh_probes.py catalog"), ("tables", "lh_probes.py tables"), ("report", "lh_report.py")],
)
def test_run_starts_the_part_in_the_runner(tmp_path: Path, part: str, script: str) -> None:
    """A local part runs in the runner and needs no cloud key."""
    result, calls = run_part(tmp_path, "local", part)
    assert result.returncode == 0, result.stderr
    assert f"/spike/{script}" in calls
    assert CLOUD_SECRETS not in calls


def test_local_schemas_calls_no_api(tmp_path: Path) -> None:
    """The local catalog creates its own schemas, so nothing runs."""
    result, calls = run_part(tmp_path, "local", "schemas")
    assert result.returncode == 0, result.stderr
    assert calls == ""


def test_run_on_ovh_checks_access_first(tmp_path: Path) -> None:
    """Without the files of the accounts, ovh stops before any call of docker or uv."""
    write_cloud_file(tmp_path, cloud_values())
    result, calls = run_part(tmp_path, "ovh", "catalog")
    assert result.returncode == 1, result.stderr
    assert "refuse:" in result.stderr
    assert calls == ""


@pytest.mark.parametrize(("through", "called"), [("catalog", False), ("api", True)])
def test_ovh_schemas_go_through_the_api_only_when_found(tmp_path: Path, through: str, *, called: bool) -> None:
    """The API gets the schema names of the runner and the lakehouse ID, only when the catalog makes no schemas."""
    write_cloud_file(tmp_path, cloud_values() | {"LAKEHOUSE_SPIKE_ID": "lake-1"})
    cfg = tmp_path / ".config" / "platform"
    (cfg / "ovhcloud-dev.secrets").write_text(
        "TF_VAR_service_name=dev\nOVH_APPLY_CLIENT_ID=i\nOVH_APPLY_CLIENT_SECRET=s\n"
    )
    (cfg / "ovhcloud.secrets").write_text("TF_VAR_service_name=demo\n")
    env, log = stub_env(tmp_path)
    (tmp_path / "stub-bin" / "docker").write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        f'*"show schemas_through") echo {through} ;;\n'
        '*"lh_workaround.py schemas") echo "bronze silver" ;;\n'
        "esac\n"
    )
    uv = tmp_path / "stub-bin" / "uv"
    uv.write_text(f'#!/bin/sh\ncase "$*" in *lh_api*) echo "$LAKEHOUSE_SPIKE_ID $*" >> "{log}" ;; esac\n')
    uv.chmod(0o755)
    result = run_just("spike-lakehouse-run", "ovh", "schemas", env=env)
    assert result.returncode == 0, result.stderr
    calls = log.read_text() if log.exists() else ""
    assert calls.endswith("lh_api.py schemas bronze silver\n") is called
    assert calls.startswith("lake-1 ") is called


@pytest.mark.parametrize("answer", ['echo "bronze silver"; exit 1', 'echo ""'])
def test_ovh_schemas_need_the_names(tmp_path: Path, answer: str) -> None:
    """A failed or empty listing of the schema names stops before the API, which deletes schemas by name."""
    write_cloud_file(tmp_path, cloud_values())
    cfg = tmp_path / ".config" / "platform"
    (cfg / "ovhcloud-dev.secrets").write_text(
        "TF_VAR_service_name=dev\nOVH_APPLY_CLIENT_ID=i\nOVH_APPLY_CLIENT_SECRET=s\n"
    )
    (cfg / "ovhcloud.secrets").write_text("TF_VAR_service_name=demo\n")
    env, log = stub_env(tmp_path)
    (tmp_path / "stub-bin" / "docker").write_text(
        f'#!/bin/sh\ncase "$*" in\n*"show schemas_through") echo api ;;\n*"lh_workaround.py schemas") {answer} ;;\nesac\n'
    )
    uv = tmp_path / "stub-bin" / "uv"
    uv.write_text(f'#!/bin/sh\ncase "$*" in *lh_api*) echo "uv $*" >> "{log}" ;; esac\n')
    uv.chmod(0o755)
    result = run_just("spike-lakehouse-run", "ovh", "schemas", env=env)
    assert result.returncode != 0
    assert not log.exists()


DUMPS = "ovhcloud-lakehouse-spike"


class StubDocker(NamedTuple):
    """What the stub docker answers about the chain container and the source."""

    container: str = ""
    """The ID of an existing chain container, or nothing when there is none."""
    created: bool = False
    """Whether that container was never started."""
    code: int = 0
    """The exit code of the chain container."""
    dump_fails: bool = False
    mask_fails: bool = False


def run_chain(
    home: Path, target: str, part: str, **docker: object
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run a chain part with a stub docker, and return the result and the calls of docker.

    Args:
        home: A temporary home.
        target: local or ovh.
        part: chain1 or chain2.
        docker: The state of the stub docker, as the fields of ``StubDocker``.
    """
    state = StubDocker(**docker)
    env, log = stub_env(home)
    (home / "stub-bin" / "docker").write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{log}"\n'
        'case "$*" in\n'
        f'ps\\ *status=created*) echo "{state.container if state.created else ""}" ;;\n'
        f'ps\\ *) echo "{state.container}" ;;\n'
        f"wait\\ *) echo {state.code} ;;\n"
        "logs\\ *) echo RAW-OUT; echo RAW-ERR >&2 ;;\n"
        f'*"lh_report.py mask"*) cat > "{home / "filtered.log"}"; echo MASKED; exit {int(state.mask_fails)} ;;\n'
        f'*pg_dump*) echo "-- a dump"; exit {int(state.dump_fails)} ;;\n'
        f'*" psql "*) cat > "{home / "loaded.sql"}" ;;\n'
        "esac\n"
    )
    uv = home / "stub-bin" / "uv"
    uv.write_text("#!/bin/sh\n")
    uv.chmod(0o755)
    if target == "ovh":
        write_cloud_file(home, cloud_values())
        cfg = home / ".config" / "platform"
        (cfg / "ovhcloud-dev.secrets").write_text(
            "TF_VAR_service_name=dev\nOVH_APPLY_CLIENT_ID=i\nOVH_APPLY_CLIENT_SECRET=s\n"
        )
        (cfg / "ovhcloud.secrets").write_text("TF_VAR_service_name=demo\n")
    result = run_just("spike-lakehouse-run", target, part, env=env)
    return result, log.read_text().splitlines() if log.exists() else []


def position(calls: list[str], text: str) -> int:
    """Return the index of the one call that holds ``text``."""
    [index] = [index for index, call in enumerate(calls) if text in call]
    return index


def write_dump(home: Path, number: int) -> None:
    """Write a source dump as the local run leaves it."""
    directory = home / ".config" / "platform" / DUMPS
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"source-{number}.sql").write_text(f"-- dump {number}\n")


@pytest.mark.parametrize("code", [0, 3])
@pytest.mark.parametrize(("target", "part"), [("local", "chain2"), ("ovh", "chain1")])
def test_chain_resumes_running_container(tmp_path: Path, target: str, part: str, code: int) -> None:
    """An existing chain container, running or ended, is only waited for, and gives the exit code."""
    write_dump(tmp_path, 1)
    result, calls = run_chain(tmp_path, target, part, container="abc123", code=code)
    assert result.returncode == code, result.stderr
    name = f"{PROJECT}-{target}-{part}"
    others = [call for call in calls if not call.startswith(("ps ", "compose "))]
    assert others == [f"wait {name}", f"logs {name}", f"rm {name}"]
    [mask] = [call for call in calls if call.startswith("compose ")]
    assert mask.endswith("/spike/lh_report.py mask")


@pytest.mark.parametrize("target", ["local", "ovh"])
def test_chain_log_is_shown_masked(tmp_path: Path, target: str) -> None:
    """Both streams of the chain log go through the filter, and only its output is shown."""
    result, _ = run_chain(tmp_path, target, "chain1", container="abc123")
    assert (tmp_path / "filtered.log").read_text() == "RAW-OUT\nRAW-ERR\n"
    assert "MASKED" in result.stdout
    assert "RAW-" not in result.stdout + result.stderr


def test_failed_mask_shows_no_log(tmp_path: Path) -> None:
    """Without a working filter no raw log appears, and the exit code of the container stays."""
    result, calls = run_chain(tmp_path, "local", "chain1", container="abc123", code=3, mask_fails=True)
    assert result.returncode == 3, result.stderr
    assert "RAW-" not in result.stdout + result.stderr
    assert "not shown" in result.stderr
    assert f"rm {PROJECT}-local-chain1" in calls


def test_created_container_is_replaced(tmp_path: Path) -> None:
    """A container that never started gives no result, so the chain starts again."""
    result, calls = run_chain(tmp_path, "local", "chain1", container="abc123", created=True)
    assert result.returncode == 0, result.stderr
    name = f"{PROJECT}-local-chain1"
    assert calls.index(f"rm {name}") < position(calls, f"run -d --name {name}") < calls.index(f"wait {name}")


@pytest.mark.parametrize(("target", "first"), [("local", "mutate-fte"), ("ovh", "psql")])
def test_new_chain_forgets_the_old_outcome(tmp_path: Path, target: str, first: str) -> None:
    """Before anything can fail, the step is recorded as unfinished."""
    write_dump(tmp_path, 2)
    result, calls = run_chain(tmp_path, target, "chain2")
    assert result.returncode == 0, result.stderr
    assert position(calls, "lh_report.py unfinished chain-2") < position(calls, first)


def test_new_local_chain_two(tmp_path: Path) -> None:
    """Without a container, run 2 changes the source, dumps it privately and starts the chain."""
    result, calls = run_chain(tmp_path, "local", "chain2")
    assert result.returncode == 0, result.stderr
    name = f"{PROJECT}-local-chain2"
    start = position(calls, f"run -d --name {name} runner /spike/lh_chain.py 2")
    assert position(calls, "lh_chain.py mutate-fte") < position(calls, "pg_dump --clean --if-exists") < start
    assert start < position(calls, f"wait {name}")
    directory = tmp_path / ".config" / "platform" / DUMPS
    assert (directory / "source-2.sql").read_text() == "-- a dump\n"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert [(path.name, stat.S_IMODE(path.stat().st_mode)) for path in directory.iterdir()] == [("source-2.sql", 0o600)]


def test_new_local_chain_one_keeps_the_source(tmp_path: Path) -> None:
    """Run 1 dumps the source as it is."""
    result, calls = run_chain(tmp_path, "local", "chain1")
    assert result.returncode == 0, result.stderr
    assert not [call for call in calls if "mutate-fte" in call]
    assert (tmp_path / ".config" / "platform" / DUMPS / "source-1.sql").exists()


def test_failed_dump_leaves_no_file(tmp_path: Path) -> None:
    """A failed pg_dump leaves no half dump and starts no chain."""
    result, calls = run_chain(tmp_path, "local", "chain1", dump_fails=True)
    assert result.returncode != 0
    assert list((tmp_path / ".config" / "platform" / DUMPS).iterdir()) == []
    assert not [call for call in calls if "lh_chain.py" in call]


def test_ovh_chain_needs_the_dump(tmp_path: Path) -> None:
    """Without the dump of the local run, ovh stops before it touches the source or the lake."""
    write_dump(tmp_path, 1)
    result, calls = run_chain(tmp_path, "ovh", "chain2")
    assert result.returncode == 1, result.stderr
    assert "source-2.sql is missing" in result.stderr
    assert [call for call in calls if not call.startswith("ps ")] == []


def test_ovh_chain_loads_the_dump_first(tmp_path: Path) -> None:
    """On ovh the source gets the dump of the same run, and no change of its own."""
    write_dump(tmp_path, 2)
    result, calls = run_chain(tmp_path, "ovh", "chain2")
    assert result.returncode == 0, result.stderr
    assert position(calls, "psql -v ON_ERROR_STOP=1") < position(calls, "lh_chain.py 2")
    assert (tmp_path / "loaded.sql").read_text() == "-- dump 2\n"
    assert not [call for call in calls if "mutate-fte" in call or "pg_dump" in call]
