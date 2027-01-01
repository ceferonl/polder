# SPDX-License-Identifier: MPL-2.0
"""Tests for the local environment of the OVHcloud Lakehouse spike (#631)."""

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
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
    # Webserver and daemon build from the Dockerfile of the platform, which names no file of the demo stack.
    assert "deploy/docker" not in COMPOSE.read_text().replace("deploy/docker/dagster-webserver.Dockerfile", "")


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


@pytest.mark.parametrize(("target", "value"), [("local", ""), ("ovh", "cloud-value")])
def test_target_chooses_the_secrets(tmp_path: Path, target: str, value: str) -> None:
    """The local file is the only env file, and for ovh the cloud values are variables, which win over it."""
    env, log = stub_env(tmp_path)
    (tmp_path / "stub-bin" / "docker").write_text(
        f'#!/bin/sh\necho "$*" >> "{log}"\necho "seen=$LAKEHOUSE_SPIKE_REALM" >> "{log}"\n'
    )
    write_cloud_file(tmp_path, cloud_values())
    result = run_just("_spike-lakehouse-compose", target, "config", env=env)
    assert result.returncode == 0, result.stderr
    call, seen = log.read_text().splitlines()
    words = call.split()
    assert [Path(words[i + 1]).name for i, word in enumerate(words) if word == "--env-file"] == [LOCAL_SECRETS]
    assert seen == f"seen={value}"


AWKWARD = """a$b ${c} $$d #e f "g" 'h' i\\j \\$k"""


@pytest.mark.host_tools("docker")
def test_cloud_values_reach_containers_unchanged(tmp_path: Path) -> None:
    """Compose interpolates an env file, so a secret with a `$` must not pass through one. It starts nothing."""
    if shutil.which("docker") is None:
        pytest.skip("needs docker")
    home = tmp_path / "home"
    write_cloud_file(
        home,
        cloud_values()
        | {"LAKEHOUSE_SPIKE_WRITER_CLIENT_SECRET": AWKWARD, "LAKEHOUSE_SPIKE_READER_S3_SECRET": f" {AWKWARD} "},
    )
    env = {**os.environ, "HOME": str(home), "DOCKER_HOST": "unix:///nonexistent"}
    profiles = ("--profile", "run", "--profile", "stack")
    result = run_just("_spike-lakehouse-compose", "ovh", *profiles, "config", "--format", "json", env=env)
    assert result.returncode == 0, result.stderr
    # `config` writes each `$` of a value as `$$`.
    environments = {
        name: {key: str(value).replace("$$", "$") for key, value in spec["environment"].items()}
        for name, spec in json.loads(result.stdout)["services"].items()
        if "environment" in spec
    }
    for name in ("runner", "code-hr"):
        assert environments[name]["LAKEHOUSE_SPIKE_WRITER_CLIENT_SECRET"] == AWKWARD, name
    for name in ("runner", "api", "console", "dashboard"):
        assert environments[name]["LAKEHOUSE_SPIKE_READER_S3_SECRET"] == f" {AWKWARD} ", name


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
    assert len(values) == 9
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    generated = [value for value in values.values() if len(value) >= 32]
    assert len(generated) == 5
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


class Limited(NamedTuple):
    """A command behind the time limit of the spike. Its script writes the ID of its process group to ``pid_file``."""

    prefix: str
    pid_file: Path

    def argv(self, seconds: int, script: str) -> list[str]:
        """Return the arguments that run a shell script behind the limit, as a recipe does."""
        record = 'echo $$ > "$1.new"; mv "$1.new" "$1"; '
        return [
            "bash",
            "-c",
            f'exec {self.prefix} "$@"',
            "bash",
            str(seconds),
            "sh",
            "-c",
            record + script,
            "sh",
            str(self.pid_file),
        ]

    def group_exists(self) -> bool:
        """Return whether a process of the group is left."""
        try:
            os.killpg(int(self.pid_file.read_text()), 0)
        except ProcessLookupError:
            return False
        return True

    def group_ends(self) -> bool:
        """Return whether the group is gone within two seconds, in which the host collects an ended process."""
        end = time.monotonic() + 2
        while self.group_exists() and time.monotonic() < end:
            time.sleep(0.05)
        return not self.group_exists()


@pytest.fixture
def limited(tmp_path: Path) -> Iterator[Limited]:
    """Return the time limit, and kill what is left of its command after the test."""
    prefix = run_just("--evaluate", "_spike_lakehouse_limit")
    assert prefix.returncode == 0, prefix.stderr
    command = Limited(prefix.stdout, tmp_path / "pid")
    yield command
    if command.pid_file.exists() and command.group_exists():
        os.killpg(int(command.pid_file.read_text()), signal.SIGKILL)


# Runs its arguments in a new terminal and gives their exit code.
IN_TERMINAL = "import os, pty, sys; sys.exit(os.waitstatus_to_exitcode(pty.spawn(sys.argv[1:])))"


def test_time_limit_reads_no_terminal(limited: Limited) -> None:
    """In a terminal, a command that reads its input gets the end of the input, and does not stop for ever."""
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", IN_TERMINAL, *limited.argv(3, "cat; echo ended")],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=8,
    )
    assert result.returncode == 0, result.stdout
    assert "ended" in result.stdout


def test_time_limit_passes_piped_input(limited: Limited) -> None:
    """Input from a pipe reaches the command, because the parts mask and readers read it."""
    result = subprocess.run(  # noqa: S603
        limited.argv(5, "cat"), input="one\ntwo\n", capture_output=True, text=True, check=False, timeout=10
    )
    assert (result.returncode, result.stdout) == (0, "one\ntwo\n")


# The command ignores TERM itself, or it ends while its child ignores TERM.
STUBBORN = ['trap "" TERM; exec sleep 20', '(trap "" TERM; exec sleep 20) & wait']


@pytest.mark.parametrize("script", STUBBORN, ids=["command", "child"])
def test_time_limit_kills_a_stubborn_group(limited: Limited, script: str) -> None:
    """A process that ignores TERM is gone after the limit."""
    result = subprocess.run(  # noqa: S603
        limited.argv(1, script), stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, timeout=10
    )
    assert result.returncode == 75, result.stderr
    assert "time limit reached" in result.stderr
    assert limited.group_ends()


@pytest.mark.parametrize("sent", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_signal_kills_a_stubborn_group(limited: Limited, sent: signal.Signals) -> None:
    """A signal to the prefix ends a command that ignores TERM, and the exit code is 130."""
    script = 'trap "" TERM; : > "$1.ready"; exec sleep 20'
    ready = limited.pid_file.with_name("pid.ready")
    with subprocess.Popen(limited.argv(15, script), stdin=subprocess.DEVNULL) as process:  # noqa: S603
        end = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < end:
            time.sleep(0.05)
        process.send_signal(sent)
        assert process.wait(timeout=8) == 130
    assert limited.group_ends()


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
    assert calls.endswith(" schemas bronze silver\n") is called
    assert calls.startswith("lake-1 ") is called


def schema_stubs(home: Path, code: int) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the part `schemas` on ovh with an API script that ends with ``code``."""
    write_cloud_file(home, cloud_values())
    cfg = home / ".config" / "platform"
    (cfg / "ovhcloud-dev.secrets").write_text(
        "TF_VAR_service_name=dev\nOVH_APPLY_CLIENT_ID=i\nOVH_APPLY_CLIENT_SECRET=s\n"
    )
    (cfg / "ovhcloud.secrets").write_text("TF_VAR_service_name=demo\n")
    env, log = stub_env(home)
    (home / "stub-bin" / "docker").write_text(
        f'#!/bin/sh\necho "$*" >> "{log}"\n'
        'case "$*" in\n*"show schemas_through") echo api ;;\n*"lh_workaround.py schemas") echo "bronze silver" ;;\nesac\n'
    )
    uv = home / "stub-bin" / "uv"
    uv.write_text(f'#!/bin/sh\ncase "$*" in *lh_api*) echo "uv $*" >> "{log}"; exit {code} ;; esac\n')
    uv.chmod(0o755)
    result = run_just("spike-lakehouse-run", "ovh", "schemas", env=env)
    return result, log.read_text().splitlines()


@pytest.mark.parametrize(("code", "outcome"), [(0, "works-with-workaround"), (1, "fails"), (75, None)])
def test_ovh_schemas_record_the_step(tmp_path: Path, code: int, outcome: str | None) -> None:
    """The step says whether the API made the schemas. Until then it is unfinished, so no older pass stays."""
    result, calls = schema_stubs(tmp_path, code)
    assert result.returncode == code, result.stderr
    assert position(calls, "lh_report.py unfinished schemas-api") < position(calls, "lh_api.py")
    records = [call.split("lh_report.py record ")[1] for call in calls if "lh_report.py record " in call]
    assert [record.split()[:2] for record in records] == ([["schemas-api", outcome]] if outcome else [])
    [api] = [call for call in calls if "lh_api.py" in call]
    assert int(api.split("--timeout ")[1].split()[0]) <= 420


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
    load_code: int = 0
    """The exit code of psql, which loads the dump."""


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
        f'*" psql "*) cat > "{home / "loaded.sql"}"; exit {state.load_code} ;;\n'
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


START_OVER = (
    "start over with: just spike-lakehouse-destroy, then just spike-lakehouse-local, then just spike-lakehouse-up"
)


def test_ovh_chain_needs_the_dump(tmp_path: Path) -> None:
    """Without the dump of the local run, ovh stops before it touches the source or the lake."""
    write_dump(tmp_path, 1)
    result, calls = run_chain(tmp_path, "ovh", "chain2")
    assert result.returncode == 1, result.stderr
    assert "source-2.sql is missing" in result.stderr
    # The local rehearsal refuses while the cloud file names a lakehouse, so the lakehouse goes first.
    assert START_OVER in result.stderr
    assert [call for call in calls if not call.startswith("ps ")] == []


@pytest.mark.parametrize("code", [2, 3])
def test_ovh_failed_load_is_a_failure(tmp_path: Path, code: int) -> None:
    """A failed load of the dump never passes as the usage error 2, so the lakehouse is named."""
    write_dump(tmp_path, 1)
    result, calls = run_chain(tmp_path, "ovh", "chain1", load_code=code)
    assert result.returncode == 1, result.stderr
    assert "still runs" in result.stderr
    assert not [call for call in calls if "run -d" in call]


def test_ovh_chain_loads_the_dump_first(tmp_path: Path) -> None:
    """On ovh the source gets the dump of the same run, and no change of its own."""
    write_dump(tmp_path, 2)
    result, calls = run_chain(tmp_path, "ovh", "chain2")
    assert result.returncode == 0, result.stderr
    assert position(calls, "psql -v ON_ERROR_STOP=1") < position(calls, "lh_chain.py 2")
    assert (tmp_path / "loaded.sql").read_text() == "-- dump 2\n"
    assert not [call for call in calls if "mutate-fte" in call or "pg_dump" in call]


REPORT = "ovhcloud-lakehouse-spike-report"
CLOUD_STUB_SECRET = "stub-client-secret-value"  # noqa: S105 - a test value
OWN_ADDRESS = "192.0.2.10"
RECIPES = [
    ("spike-lakehouse-check",),
    ("spike-lakehouse-up",),
    ("spike-lakehouse-up", "resume"),
    ("spike-lakehouse-destroy",),
    ("spike-lakehouse-run", "ovh", "catalog"),
]


class Cloud(NamedTuple):
    """A temporary home with the access files of both projects, and stubs that log every call."""

    home: Path
    env: dict[str, str]
    log: Path

    @property
    def cfg(self) -> Path:
        """The settings directory of the temporary home."""
        return self.home / ".config" / "platform"

    def calls(self) -> list[str]:
        """Return the calls of docker, curl and the API script, in order."""
        return self.log.read_text().splitlines() if self.log.exists() else []

    def stub(self, tool: str, body: str) -> None:
        """Replace a stub tool; the shell body runs after the call is logged."""
        path = self.home / "stub-bin" / tool
        # just calls uv for its own variables, so only a call of the API script counts.
        guard = 'case "$*" in *lh_api*) ;; *) exit 0 ;; esac\n' if tool == "uv" else ""
        path.write_text(f'#!/bin/sh\n{guard}echo "{tool} $*" >> "{self.log}"\n{body}\n')
        path.chmod(0o755)


@pytest.fixture
def cloud(tmp_path: Path) -> Cloud:
    """Make the access files and the stubs for the recipes that touch OVHcloud."""
    env, _ = stub_env(tmp_path)
    result = Cloud(tmp_path, env, tmp_path / "calls.log")
    result.cfg.mkdir(parents=True)
    (result.cfg / "ovhcloud-dev.secrets").write_text(
        "TF_VAR_service_name=dev\nOVH_APPLY_CLIENT_ID=i\nOVH_APPLY_CLIENT_SECRET=s\n"
    )
    (result.cfg / "ovhcloud.secrets").write_text("TF_VAR_service_name=demo\n")
    result.stub("docker", "")
    result.stub("uv", "")
    result.stub("curl", f"printf {OWN_ADDRESS}")
    return result


def api_prints(cloud: Cloud, code: int, *extra: str, before: str = "") -> None:
    """Let the stub API script run `before`, print the ID and a secret, and end with `code`."""
    lines = ["LAKEHOUSE_SPIKE_ID=lake-1", f"LAKEHOUSE_SPIKE_WRITER_CLIENT_SECRET={CLOUD_STUB_SECRET}", *extra]
    cloud.stub("uv", f"{before}\n" + "".join(f"echo '{line}'\n" for line in lines) + f"exit {code}")


def run_signalled(cloud: Cloud, *recipe: str) -> subprocess.CompletedProcess[str]:
    """Run a recipe in its own process group, which one of its stubs signals, as Ctrl-C does.

    A stub that runs in another group finds the ID of this group in ``RECIPE_GROUP``.
    """
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        ["/bin/sh", "-c", 'export RECIPE_GROUP=$$; exec "$@"', "sh", just, *recipe],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=cloud.env,
        start_new_session=True,
        timeout=60,
    )


def stored(cloud: Cloud) -> dict[str, str]:
    """Return the keys of the cloud secrets file."""
    path = cloud.cfg / CLOUD_SECRETS
    return dict(line.split("=", 1) for line in path.read_text().splitlines()) if path.exists() else {}


def write_all(cloud: Cloud) -> list[Path]:
    """Write both secrets files and both dumps, as a spike that ran leaves them."""
    write_cloud_file(cloud.home, cloud_values() | {"LAKEHOUSE_SPIKE_ID": "lake-1"})
    local = cloud.cfg / LOCAL_SECRETS
    local.write_text("LAKEHOUSE_SPIKE_REALM=kept\n")
    write_dump(cloud.home, 1)
    write_dump(cloud.home, 2)
    return [cloud.cfg / CLOUD_SECRETS, local, cloud.cfg / DUMPS]


@pytest.mark.parametrize("recipe", RECIPES)
def test_cloud_recipes_refuse_demo_project(cloud: Cloud, recipe: tuple[str, ...]) -> None:
    """With the demo project as spike project, nothing is called."""
    (cloud.cfg / "ovhcloud.secrets").write_text("TF_VAR_service_name=dev\n")
    result = run_just(*recipe, env=cloud.env)
    assert result.returncode == 1, result.stderr
    assert "refuse" in result.stderr
    assert cloud.calls() == []


def test_check_only_reads(cloud: Cloud) -> None:
    """The check shows the region, the lakehouses and the usage, and creates nothing."""
    result = run_just("spike-lakehouse-check", env=cloud.env)
    assert result.returncode == 0, result.stderr
    assert [call.split("lh_api.py ")[1] for call in cloud.calls()] == ["check", "usage"]


def test_up_needs_local_reference(cloud: Cloud) -> None:
    """A refused local reference stops `up` before anything is created."""
    write_dump(cloud.home, 1)
    cloud.stub("docker", 'case "$*" in *"lh_chain.py reference"*) exit 3 ;; esac')
    result = run_just("spike-lakehouse-up", env=cloud.env)
    assert result.returncode == 1, result.stderr
    assert "just spike-lakehouse-local" in result.stderr
    assert "may be running" not in result.stderr
    [check] = cloud.calls()
    assert check.endswith("/spike/lh_chain.py reference source-1.sql")


@pytest.mark.parametrize(("code", "expected", "said"), [(1, 1, "could not run"), (75, 75, "not done yet")])
def test_up_reference_check_that_did_not_run(cloud: Cloud, code: int, expected: int, said: str) -> None:
    """A check that fails or waits says so, and does not claim that there is no reference."""
    cloud.stub("docker", f"exit {code}")
    result = run_just("spike-lakehouse-up", env=cloud.env)
    assert result.returncode == expected, result.stderr
    assert said in result.stderr
    assert "no local reference" not in result.stderr
    assert not [call for call in cloud.calls() if "lh_api.py" in call]


def test_up_creates_after_the_check(cloud: Cloud) -> None:
    """The reference is checked first, then the lakehouse is made for the own address only, and each line stored."""
    write_dump(cloud.home, 1)
    write_dump(cloud.home, 2)
    api_prints(cloud, 0, before=f'echo "address=$LAKEHOUSE_SPIKE_ALLOWED_IP" >> "{cloud.log}"')
    result = run_just("spike-lakehouse-up", env=cloud.env)
    assert result.returncode == 0, result.stderr
    check, curl, api, address = cloud.calls()
    assert check.endswith("lh_chain.py reference source-1.sql source-2.sql")
    assert curl == "curl -4 -sSf --max-time 10 https://api.ipify.org"
    # The address is not an argument, which the process list would show.
    assert api.endswith(" up")
    assert OWN_ADDRESS not in api
    assert address == f"address={OWN_ADDRESS}"
    assert stored(cloud) == {
        "LAKEHOUSE_SPIKE_ID": "lake-1",
        "LAKEHOUSE_SPIKE_WRITER_CLIENT_SECRET": CLOUD_STUB_SECRET,
    }
    assert stat.S_IMODE((cloud.cfg / CLOUD_SECRETS).stat().st_mode) == 0o600
    assert "may be running" not in result.stderr


def test_up_without_own_address(cloud: Cloud) -> None:
    """Without the own address the API script decides, which stops when the region restricts addresses."""
    cloud.stub("curl", "exit 6")
    result = run_just("spike-lakehouse-up", env=cloud.env)
    assert result.returncode == 0, result.stderr
    assert cloud.calls()[-1].endswith(" up")


@pytest.mark.parametrize("code", [1, 75])
def test_up_stores_id_when_creation_fails_later(cloud: Cloud, code: int) -> None:
    """The ID is stored, the exit code stays, and the message says how to go on and how to remove."""
    api_prints(cloud, code)
    result = run_just("spike-lakehouse-up", env=cloud.env)
    assert result.returncode == code, result.stderr
    assert stored(cloud)["LAKEHOUSE_SPIKE_ID"] == "lake-1"
    for text in ("may be running", "just spike-lakehouse-up resume", "just spike-lakehouse-destroy"):
        assert text in result.stderr


@pytest.mark.parametrize("sent", ["INT", "TERM"])
def test_up_interrupted_after_the_id(cloud: Cloud, sent: str) -> None:
    """An interrupted `up` keeps the ID and says that the lakehouse may be running."""
    # The signal goes to the whole process group, as Ctrl-C does.
    cloud.stub("uv", f"echo LAKEHOUSE_SPIKE_ID=lake-1\nsleep 1\nkill -{sent} 0\nsleep 5")
    result = run_signalled(cloud, "spike-lakehouse-up")
    assert result.returncode != 0
    assert stored(cloud) == {"LAKEHOUSE_SPIKE_ID": "lake-1"}
    assert "just spike-lakehouse-destroy" in result.stderr


@pytest.mark.parametrize("sent", ["INT", "TERM", "HUP"])
def test_destroy_interrupted(cloud: Cloud, sent: str) -> None:
    """An interrupted `destroy` keeps every file and says that the lakehouse may still exist."""
    files = write_all(cloud)
    cloud.stub("uv", f"sleep 1\nkill -{sent} 0\nsleep 5")
    result = run_signalled(cloud, "spike-lakehouse-destroy")
    assert result.returncode != 0
    assert "may still exist" in result.stderr
    assert all(path.exists() for path in files)


@pytest.mark.parametrize("sent", ["INT", "TERM", "HUP"])
def test_run_interrupted_names_destroy(cloud: Cloud, sent: str) -> None:
    """An interrupted part on ovh says that the lakehouse still runs."""
    write_cloud_file(cloud.home, cloud_values())
    cloud.stub(
        "docker",
        'case "$*" in\n*"show schemas_through") echo api ;;\n*"lh_workaround.py schemas") echo bronze ;;\nesac',
    )
    # The API script runs outside the time limit, so its signal reaches the group of the recipe.
    cloud.stub("uv", f"sleep 1\nkill -{sent} 0\nsleep 5")
    result = run_signalled(cloud, "spike-lakehouse-run", "ovh", "schemas")
    assert result.returncode != 0
    assert "still runs" in result.stderr


@pytest.mark.parametrize("code", [0, 1])
def test_up_prints_no_secret(cloud: Cloud, code: int) -> None:
    """Neither a value of the API script nor the own address is shown, also not for a line it should not print."""
    api_prints(cloud, code, "unexpected stub-unexpected-value")
    result = run_just("spike-lakehouse-up", env=cloud.env)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    for value in (CLOUD_STUB_SECRET, "stub-unexpected-value", "lake-1", OWN_ADDRESS):
        assert value not in output
    assert stored(cloud)["LAKEHOUSE_SPIKE_ID"] == "lake-1"


def test_resume_skips_the_reference(cloud: Cloud) -> None:
    """`resume` continues with the stored ID, without the check and without a new lakehouse."""
    write_cloud_file(cloud.home, {"LAKEHOUSE_SPIKE_ID": "lake-1"})
    cloud.stub("uv", f'echo "id=$LAKEHOUSE_SPIKE_ID" >> "{cloud.log}"')
    result = run_just("spike-lakehouse-up", "resume", env=cloud.env)
    assert result.returncode == 0, result.stderr
    api, seen = cloud.calls()
    assert api.endswith(" resume")
    assert seen == "id=lake-1"


def test_up_without_reference_names_destroy(cloud: Cloud) -> None:
    """With a lakehouse in the cloud file, the local rehearsal would refuse, so the lakehouse goes first."""
    write_all(cloud)
    cloud.stub("docker", 'case "$*" in *"lh_chain.py reference"*) exit 3 ;; esac')
    result = run_just("spike-lakehouse-up", env=cloud.env)
    assert result.returncode == 1, result.stderr
    assert START_OVER in result.stderr


def test_up_refuses_unknown_mode(cloud: Cloud) -> None:
    """A mode other than new or resume calls nothing."""
    result = run_just("spike-lakehouse-up", "again", env=cloud.env)
    assert result.returncode == 2, result.stderr
    assert cloud.calls() == []


def test_destroy_works_without_secrets_file(cloud: Cloud) -> None:
    """Without the cloud file the lakehouse is still looked for, and the environment taken down."""
    result = run_just("spike-lakehouse-destroy", env=cloud.env)
    assert result.returncode == 0, result.stderr
    [api] = [call for call in cloud.calls() if "lh_api.py" in call]
    assert api.endswith(" destroy")
    assert any("down -v --remove-orphans" in call for call in cloud.calls())


def test_destroy_order(cloud: Cloud) -> None:
    """First the lakehouse is deleted, which stops the cost, then come the copies, the environment and the files."""
    files = write_all(cloud)
    cloud.stub(
        "docker",
        'case "$*" in\n'
        '*"lh_report.py raw"*) echo RAW ;;\n'
        "*lh_report.py) echo TABLE ;;\n"
        f'*" down "*) ls "{cloud.cfg}" >> "{cloud.log}" ;;\n'
        "esac",
    )
    result = run_just("spike-lakehouse-destroy", env=cloud.env)
    assert result.returncode == 0, result.stderr
    calls = cloud.calls()
    copies = [index for index, call in enumerate(calls) if "lh_report.py" in call]
    [api] = [index for index, call in enumerate(calls) if "lh_api.py" in call]
    [down] = [index for index, call in enumerate(calls) if " down -v " in call]
    assert len(copies) == 6
    assert api < min(copies)
    assert max(copies) < down
    # Six copies of 30 seconds and the removal of 60 must still fit in the 540 seconds of a recipe.
    assert int(calls[api].split("--timeout ")[1].split()[0]) <= 300 - 7 * 2
    assert "-p srdp-ovhcloud-lakehouse " in calls[down]
    assert {CLOUD_SECRETS, LOCAL_SECRETS, DUMPS} <= set(calls[down + 1 :])
    assert not [path for path in files if path.exists()]
    report = cloud.cfg / REPORT
    assert stat.S_IMODE(report.stat().st_mode) == 0o700
    names = sorted(path.name.split("Z-", 1)[1] for path in report.iterdir())
    assert names == sorted(
        f"{target}-{name}" for target in ("local", "ovh") for name in ("steps.jsonl", "findings.json", "report.md")
    )


def test_failed_report_copy_does_not_stop(cloud: Cloud) -> None:
    """A copy that fails gives a warning and leaves no empty file, and the clean-up goes on."""
    files = write_all(cloud)
    cloud.stub("docker", 'case "$*" in *lh_report.py*) exit 1 ;; esac')
    result = run_just("spike-lakehouse-destroy", env=cloud.env)
    assert result.returncode == 0, result.stderr
    assert "warning" in result.stderr
    assert list((cloud.cfg / REPORT).iterdir()) == []
    assert not [path for path in files if path.exists()]


@pytest.mark.parametrize(("code", "text"), [(1, "may still exist"), (75, "run just spike-lakehouse-destroy again")])
def test_leftover_keeps_secrets(cloud: Cloud, code: int, text: str) -> None:
    """A delete that fails or still waits copies nothing and keeps every file and the environment."""
    files = write_all(cloud)
    cloud.stub("uv", f"exit {code}")
    result = run_just("spike-lakehouse-destroy", env=cloud.env)
    assert result.returncode == code, result.stderr
    assert text in result.stderr
    assert all(path.exists() for path in files)
    assert not (cloud.cfg / REPORT).exists()
    [api] = cloud.calls()
    assert "lh_api.py" in api


def test_destroy_goes_on_after_a_wait(cloud: Cloud) -> None:
    """A repeat after exit 75 copies the reports and removes the rest."""
    files = write_all(cloud)
    cloud.stub("uv", "exit 75")
    assert run_just("spike-lakehouse-destroy", env=cloud.env).returncode == 75
    cloud.stub("uv", "")
    result = run_just("spike-lakehouse-destroy", env=cloud.env)
    assert result.returncode == 0, result.stderr
    assert len(list((cloud.cfg / REPORT).iterdir())) == 6
    assert not [path for path in files if path.exists()]


@pytest.mark.parametrize("during", ["lh_report.py", " down "])
@pytest.mark.parametrize("sent", ["INT", "TERM", "HUP"])
def test_destroy_interrupted_after_the_delete(cloud: Cloud, sent: str, during: str) -> None:
    """After the delete, an interrupted `destroy` says that only the clean-up is left, and keeps every file."""
    files = write_all(cloud)
    # The stub runs in the group of the time limit, so it names the group of the recipe.
    cloud.stub("docker", f'case "$*" in *"{during}"*) kill -s {sent} -- "-$RECIPE_GROUP"; sleep 5 ;; esac')
    result = run_signalled(cloud, "spike-lakehouse-destroy")
    assert result.returncode != 0
    assert "the lakehouse is deleted" in result.stderr
    assert "may still exist" not in result.stderr
    assert all(path.exists() for path in files)
    assert len([call for call in cloud.calls() if during in call]) == 1


@pytest.mark.parametrize("code", [1, 75])
def test_failed_destroy_keeps_the_stored_id(cloud: Cloud, code: int) -> None:
    """The ID is the only handle that needs no name, so no failure removes it."""
    write_all(cloud)
    before = stored(cloud)
    cloud.stub("uv", f"exit {code}")
    run_just("spike-lakehouse-destroy", env=cloud.env)
    assert stored(cloud) == before
    assert before["LAKEHOUSE_SPIKE_ID"] == "lake-1"


@pytest.mark.parametrize(("code", "said"), [(0, False), (1, True), (2, False), (3, True), (75, False)])
def test_failed_run_names_destroy(cloud: Cloud, code: int, *, said: bool) -> None:
    """A failed part on ovh says that the lakehouse still runs and how to remove it."""
    write_cloud_file(cloud.home, cloud_values())
    cloud.stub("docker", f"exit {code}")
    result = run_just("spike-lakehouse-run", "ovh", "catalog", env=cloud.env)
    assert result.returncode == code, result.stderr
    assert ("still runs" in result.stderr) is said
    assert ("just spike-lakehouse-destroy" in result.stderr) is said


def test_failed_local_run_names_nothing(cloud: Cloud) -> None:
    """A local part costs nothing."""
    cloud.stub("docker", "exit 1")
    result = run_just("spike-lakehouse-run", "local", "catalog", env=cloud.env)
    assert result.returncode == 1, result.stderr
    assert "spike-lakehouse-destroy" not in result.stderr


STACK_READERS = ("api", "console", "dashboard")
LAKE_PREFIXES = ("ICEBERG_", "LAKEHOUSE_SPIKE_WRITER", "LAKEHOUSE_SPIKE_ADMIN", "LAKEHOUSE_SPIKE_READER")


def stack_services() -> list[str]:
    """Return the services of the profile stack."""
    return [name for name, spec in services().items() if "stack" in spec.get("profiles", [])]


def variables(name: str) -> list[str]:
    """Return every variable name of a service and every variable that one of its values reads."""
    environment = services()[name]["environment"]
    return [*environment, *re.findall(r"\$\{(\w+)", " ".join(map(str, environment.values())))]


@pytest.mark.parametrize("name", STACK_READERS)
def test_readers_get_no_writer_key(name: str) -> None:
    """A reader gets the key of the reader only, and nothing of the root account of the local lake."""
    assert not [key for key in variables(name) if "WRITER" in key or "ADMIN" in key or "_LOCAL_ROOT_" in key]
    assert not [key for key in variables(name) if key.startswith("LAKEHOUSE_SPIKE_LOCAL_S3")]
    assert "LAKEHOUSE_SPIKE_READER_S3_SECRET" in variables(name)


def test_only_the_code_location_writes() -> None:
    """Only the code location gets the keys that write, and webserver and daemon get no key of the lake."""
    assert set(stack_services()) == {"stack-db", "code-hr", "webserver", "daemon", *STACK_READERS}
    writers = [name for name in stack_services() if "LAKEHOUSE_SPIKE_WRITER_S3_SECRET" in variables(name)]
    assert writers == ["code-hr"]
    for name in ("webserver", "daemon", "stack-db"):
        assert not [key for key in variables(name) if key.startswith(LAKE_PREFIXES)], name


def test_tmpfs_has_no_owner_option() -> None:
    """Podman refuses the tmpfs options uid and gid."""
    mounts = [mount for spec in services().values() for mount in spec.get("tmpfs", [])]
    assert mounts
    assert not [mount for mount in mounts if "uid=" in mount or "gid=" in mount]


def test_stack_ports() -> None:
    """Webserver, API, console and dashboard are on the four ports of the stack."""
    ports = {name: services()[name].get("ports", []) for name in stack_services()}
    assert {name: port.split(":")[1] for name, published in ports.items() for port in published} == {
        "webserver": "23630",
        "api": "23631",
        "console": "23632",
        "dashboard": "23633",
    }


@pytest.mark.parametrize(("target", "action"), [("prod", "up"), ("local", "start"), ("ovh", "nonsense")])
def test_stack_refuses_unknown_arguments(tmp_path: Path, target: str, action: str) -> None:
    """An unknown target or action exits 2 before any call of docker."""
    env, log = stub_env(tmp_path)
    result = run_just("spike-lakehouse-stack", target, action, env=env)
    assert result.returncode == 2, result.stderr
    assert not log.exists()


def test_stack_down_removes_the_stack_only(cloud: Cloud) -> None:
    """`down` removes every service of the stack and its volumes, and nothing else."""
    result = run_just("spike-lakehouse-stack", "local", "down", env=cloud.env)
    assert result.returncode == 0, result.stderr
    [remove] = [call for call in cloud.calls() if " rm " in f" {call} " and call.startswith("docker compose")]
    assert remove.split(" rm --stop --force --volumes ")[1].split() == stack_services()
    [volumes] = [call for call in cloud.calls() if call.startswith("docker volume")]
    assert volumes == f"docker volume rm --force {PROJECT}_compute-logs {PROJECT}_dlt-state"
    assert not [call for call in cloud.calls() if " down " in call]


@pytest.mark.parametrize(("code", "said"), [(1, True), (2, False), (75, False)])
def test_failed_stack_names_destroy(cloud: Cloud, code: int, *, said: bool) -> None:
    """A failed action on ovh says that the lakehouse still runs."""
    write_cloud_file(cloud.home, cloud_values())
    cloud.stub("docker", f"exit {code}")
    result = run_just("spike-lakehouse-stack", "ovh", "up", env=cloud.env)
    assert result.returncode == code, result.stderr
    assert ("still runs" in result.stderr) is said


LAKE_SERVICES = ("code-hr", "api", "console", "dashboard")


def target_answers(targets: dict[str, str]) -> str:
    """Return the cases of a stub docker in which each service of the stack names the target in ``targets``.

    A service that is not in ``targets`` does not run, so the call fails.
    """
    return "".join(
        f'*"exec -T {name} python -c"*) '
        + (f"echo /var/lib/parity/{targets[name]} ;;\n" if name in targets else "exit 1 ;;\n")
        for name in LAKE_SERVICES
    )


def check_stub(cloud: Cloud, find: int, finish: int = 0, report: int = 0) -> None:
    """Let the stub docker answer the calls of `check` of a local stack with these exit codes."""
    cloud.stub(
        "docker",
        'case "$*" in\n' + target_answers(dict.fromkeys(LAKE_SERVICES, "local")) + ""
        f'*"lh_stack_checks.py find"*) echo run-1; exit {find} ;;\n'
        f'*"lh_stack_checks.py finish"*) exit {finish} ;;\n'
        f'*"lh_start.py report"*) echo CSV; exit {report} ;;\n'
        f'*"lh_stack_checks.py readers"*) cat > "{cloud.home / "report.csv"}" ;;\n'
        "esac",
    )


def test_stack_check_order(cloud: Cloud) -> None:
    """The schedule stops once the run exists, then the check waits for the run and reads the report."""
    check_stub(cloud, find=0)
    result = run_just("spike-lakehouse-stack", "local", "check", env=cloud.env)
    assert result.returncode == 0, result.stderr
    calls = "\n".join(cloud.calls())
    order = ["checks.py find", "schedule stop chain_schedule", "checks.py finish run-1", "lh_start.py report"]
    assert [calls.index(text) for text in order] == sorted(calls.index(text) for text in order)
    assert (cloud.home / "report.csv").read_text() == "CSV\n"


@pytest.mark.parametrize(("find", "finish", "code", "stops"), [(75, 0, 75, 0), (4, 0, 0, 0), (0, 75, 75, 1)])
def test_stack_check_waits_or_ends(cloud: Cloud, find: int, finish: int, *, code: int, stops: int) -> None:
    """A wait exits 75, and a broken code location ends the check with its steps recorded."""
    check_stub(cloud, find=find, finish=finish)
    result = run_just("spike-lakehouse-stack", "local", "check", env=cloud.env)
    assert result.returncode == code, result.stderr
    assert len([call for call in cloud.calls() if "schedule stop" in call]) == stops
    assert not [call for call in cloud.calls() if "checks.py readers" in call]


def test_failed_report_gives_no_csv(cloud: Cloud) -> None:
    """A report that failed gives the check nothing, also when it printed something."""
    check_stub(cloud, find=0, report=1)
    result = run_just("spike-lakehouse-stack", "local", "check", env=cloud.env)
    assert result.returncode == 0, result.stderr
    assert (cloud.home / "report.csv").read_text() == "\n"


def test_failed_report_gives_its_last_log_line(cloud: Cloud) -> None:
    """The last masked line of the log takes the place of the report, without the line of just."""
    check_stub(cloud, find=0, report=1)
    body = (cloud.home / "stub-bin" / "docker").read_text()
    body = body.replace(
        "echo CSV; exit 1",
        "echo CSV; printf 'first\\nlogin refused\\n\\nerror: Recipe `x` failed with exit code 1\\n' >&2; exit 1",
    ).replace('case "$*" in\n', 'case "$*" in\n*"lh_report.py mask"*) sed s/refused/MASKED/ ;;\n', 1)
    (cloud.home / "stub-bin" / "docker").write_text(body)
    result = run_just("spike-lakehouse-stack", "local", "check", env=cloud.env)
    assert result.returncode == 0, result.stderr
    assert (cloud.home / "report.csv").read_text() == "login MASKED\n"


def test_report_over_its_time_waits(cloud: Cloud) -> None:
    """A report that ran out of time is no failed report: run the check again."""
    check_stub(cloud, find=0, report=75)
    result = run_just("spike-lakehouse-stack", "local", "check", env=cloud.env)
    assert result.returncode == 75, result.stderr
    assert not [call for call in cloud.calls() if "checks.py readers" in call]


@pytest.mark.parametrize(
    ("asked", "targets"),
    [
        ("ovh", dict.fromkeys(LAKE_SERVICES, "local")),
        ("local", dict.fromkeys(LAKE_SERVICES, "ovh")),
        ("local", dict.fromkeys(LAKE_SERVICES, "local") | {"console": "ovh"}),
        ("local", dict.fromkeys(("code-hr", "api", "console"), "local")),
    ],
    ids=["local stack as ovh", "ovh stack as local", "one reader of ovh", "dashboard does not run"],
)
def test_check_refuses_another_stack(cloud: Cloud, asked: str, targets: dict[str, str]) -> None:
    """A stack that is not wholly of the asked target is not checked, and its old outcomes go first."""
    write_cloud_file(cloud.home, cloud_values())
    cloud.stub("docker", 'case "$*" in\n' + target_answers(targets) + "esac")
    result = run_just("spike-lakehouse-stack", asked, "check", env=cloud.env)
    assert result.returncode == 1, result.stderr
    assert f"just spike-lakehouse-stack {asked} up" in result.stderr
    calls = cloud.calls()
    checks = [call.split("lh_stack_checks.py ")[1] for call in calls if "lh_stack_checks.py" in call]
    assert checks == ["forget"]
    assert not [call for call in calls if "schedule" in call or "lh_start.py" in call]


def test_stack_up_starts_from_nothing(cloud: Cloud) -> None:
    """`up` removes the earlier stack with its volumes and marks after the build, and before its own mark."""
    result = run_just("spike-lakehouse-stack", "local", "up", env=cloud.env)
    assert result.returncode == 0, result.stderr
    calls = cloud.calls()
    order = [" build ", " rm --stop --force --volumes ", "docker volume rm", "checks.py unmark", "checks.py mark"]
    positions = [position(calls, text) for text in [*order, " up -d "]]
    assert positions == sorted(positions)


def test_stack_down_removes_the_marks(cloud: Cloud) -> None:
    """After `down` no mark of an earlier stack is left."""
    result = run_just("spike-lakehouse-stack", "local", "down", env=cloud.env)
    assert result.returncode == 0, result.stderr
    assert position(cloud.calls(), "checks.py unmark") > position(cloud.calls(), " rm --stop ")


@pytest.mark.parametrize(
    "recipe", [("spike-lakehouse-local", "start"), ("spike-lakehouse-destroy",), ("spike-lakehouse-down",)]
)
def test_whole_environment_includes_the_stack(cloud: Cloud, recipe: tuple[str, ...]) -> None:
    """A recipe that empties the environment also removes the services of the stack."""
    run_just(*recipe, env=cloud.env)
    [down] = [call for call in cloud.calls() if " down -v " in call]
    assert "--profile stack" in down


def test_down_removes_local_without_cloud(cloud: Cloud) -> None:
    """Without access files and cloud calls, every profile of the project goes, with its local secrets and dumps."""
    cloud_file, local, dumps = write_all(cloud)
    write_cloud_file(cloud.home, cloud_values())
    before = cloud_file.read_bytes()
    (cloud.cfg / "ovhcloud-dev.secrets").unlink()
    (cloud.cfg / "ovhcloud.secrets").unlink()
    result = run_just("spike-lakehouse-down", env=cloud.env)
    assert result.returncode == 0, result.stderr
    [down] = cloud.calls()
    words = down.split()
    assert down.startswith(f"docker compose -p {PROJECT} ")
    assert down.endswith(" down -v --remove-orphans")
    profiles = {words[i + 1] for i, word in enumerate(words) if word == "--profile"}
    assert profiles == {name for spec in services().values() for name in spec.get("profiles", [])}
    assert not local.exists()
    assert not dumps.exists()
    assert cloud_file.read_bytes() == before
    assert "cloud-value" not in result.stdout + result.stderr


@pytest.mark.parametrize("code", [0, 1])
def test_down_leaves_no_new_secrets_file(cloud: Cloud, code: int) -> None:
    """Without secrets files, also a failed removal leaves no local file that the recipe made."""
    cloud.stub("docker", f"exit {code}")
    result = run_just("spike-lakehouse-down", env=cloud.env)
    assert result.returncode == code, result.stderr
    assert len(cloud.calls()) == 1
    assert not (cloud.cfg / LOCAL_SECRETS).exists()
    assert not (cloud.cfg / CLOUD_SECRETS).exists()


def test_failed_down_keeps_the_files(cloud: Cloud) -> None:
    """While the volumes are left, their secrets and the dumps stay."""
    files = write_all(cloud)
    write_cloud_file(cloud.home, cloud_values())
    cloud.stub("docker", "exit 1")
    result = run_just("spike-lakehouse-down", env=cloud.env)
    assert result.returncode == 1, result.stderr
    assert " down -v " in cloud.calls()[0]
    assert all(path.exists() for path in files)


# The recipes that remove the results without a copy. Without a step, spike-lakehouse-local begins with start.
REMOVERS = [("spike-lakehouse-down",), ("spike-lakehouse-local", "start"), ("spike-lakehouse-local",)]


@pytest.mark.parametrize("recipe", REMOVERS)
def test_removal_refuses_while_lakehouse_is_named(cloud: Cloud, recipe: tuple[str, ...]) -> None:
    """A stored lakehouse ID stops the recipe before it removes anything, and no value is shown."""
    files = write_all(cloud)
    before = (cloud.cfg / CLOUD_SECRETS).read_bytes()
    result = run_just(*recipe, env=cloud.env)
    assert result.returncode == 1, result.stderr
    assert "the cloud secrets file still names a lakehouse" in result.stderr
    assert "just spike-lakehouse-destroy" in result.stderr
    assert cloud.calls() == []
    assert all(path.exists() for path in files)
    assert (cloud.cfg / CLOUD_SECRETS).read_bytes() == before
    for value in ("lake-1", "cloud-value"):
        assert value not in result.stdout + result.stderr


@pytest.mark.parametrize("recipe", REMOVERS)
def test_removal_refuses_unreadable_cloud_file(cloud: Cloud, recipe: tuple[str, ...]) -> None:
    """A cloud file that cannot be read can hold an ID, so nothing is removed."""
    # A directory fails to read for every user, also for root.
    (cloud.cfg / CLOUD_SECRETS).mkdir()
    result = run_just(*recipe, env=cloud.env)
    assert result.returncode == 1, result.stderr
    assert "cannot read" in result.stderr
    assert cloud.calls() == []


@pytest.mark.parametrize(
    ("recipe", "script"),
    [
        (("spike-lakehouse-local", "catalog"), "lh_probes.py catalog"),
        (("spike-lakehouse-local", "tables"), "lh_probes.py tables"),
        (("spike-lakehouse-local", "chain1"), "lh_chain.py 1"),
        (("spike-lakehouse-local", "chain2"), "lh_chain.py 2"),
        (("spike-lakehouse-up",), "lh_chain.py reference"),
    ],
)
def test_other_steps_run_beside_a_lakehouse(cloud: Cloud, recipe: tuple[str, ...], script: str) -> None:
    """A stored lakehouse ID stops no recipe that keeps the results."""
    write_all(cloud)
    cloud.stub("docker", 'case "$*" in wait*) echo 0 ;; esac')
    result = run_just(*recipe, env=cloud.env)
    assert result.returncode == 0, result.stderr
    assert [call for call in cloud.calls() if script in call]
    assert not [call for call in cloud.calls() if " down " in call]
