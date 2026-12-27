# SPDX-License-Identifier: MPL-2.0
"""The local kind recipes on rootless Podman: docker shim, kind config and detection."""

import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import pytest
from tests.yaml_loader import load_yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
ROOTLESS = REPO_ROOT / "deploy" / "kubernetes" / "rootless-podman"
DEFAULT_CONFIG = "deploy/kubernetes/kind-config.yaml"
PODMAN_CONFIG = "deploy/kubernetes/rootless-podman/kind-config.yaml"
SYSTEM_PATH = "/usr/bin:/bin"
BASH = shutil.which("bash") or "/bin/bash"

PODMAN = '[{"Name":"Podman Engine"}]'
DOCKER = '[{"Name":"Engine"}]'
ROOTLESS_OPTIONS = '["name=seccomp,profile=default","name=rootless"]'
ROOTFUL_OPTIONS = '["name=seccomp,profile=default"]'

KIND_ENV = ". deploy/kubernetes/rootless-podman/env.sh && "
CLUSTER_CALL = re.compile(
    r"(?<![\w./-])(?:docker|kind|kubectl|helm (?:upgrade|uninstall)) |local_secrets\.py|just _traefik-crds"
)
KIND_RECIPES = [
    "kind-load-project-images",
    "kind-up",
    "kind-down",
    "kind-load-images",
    "local-tls",
    "local-secrets",
    "local-oidc",
    "local-demo-accounts",
    "local-admin-password",
    "local-deploy",
    "local-delete",
]


class OtherHost(NamedTuple):
    """A host that is not Linux with rootless Podman."""

    system: str
    components: str
    options: str
    via_socket: bool = False


def write_stub(directory: Path, tool: str, body: str) -> None:
    """Write an executable stub for a host tool."""
    directory.mkdir(exist_ok=True)
    stub = directory / tool
    stub.write_text(f"#!/bin/sh\n{body}\n")
    stub.chmod(0o755)


@pytest.fixture
def podman_socket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A Unix socket at the place of the rootless Podman socket, as a DOCKER_HOST value."""
    directory = tmp_path / "run" / "podman"
    directory.mkdir(parents=True)
    # A relative name stays below the length limit of a socket path.
    monkeypatch.chdir(directory)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind("podman.sock")
        yield f"unix://{directory}/podman.sock"


def stub_host(tmp_path: Path, system: str, components: str, options: str, host: str = "") -> None:
    """Stub uname, and a docker whose server answers only when DOCKER_HOST equals ``host``."""
    write_stub(tmp_path / "stubs", "uname", f"echo {system}")
    write_stub(
        tmp_path / "stubs",
        "docker",
        f'[ "${{DOCKER_HOST:-}}" = "{host}" ] || exit 1\n'
        f"case \"$1\" in version) echo '{components}' ;; info) echo '{options}' ;; esac",
    )


def source_env(tmp_path: Path, times: int = 1, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Source env.sh in a strict bash, and return the environment that it leaves."""
    env = {
        "PATH": f"{tmp_path / 'stubs'}:{SYSTEM_PATH}",
        "HOME": str(tmp_path / "home"),
        "XDG_RUNTIME_DIR": str(tmp_path / "run"),
        **(extra or {}),
    }
    source = ". deploy/kubernetes/rootless-podman/env.sh && " * times
    result = subprocess.run(  # noqa: PLW1510, S603
        [BASH, "-c", f"set -euo pipefail; {source}env -0"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    return dict(entry.split("=", 1) for entry in result.stdout.split("\0") if entry)


def run_shim(tmp_path: Path, command: str, output: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
    """Run the shim before a fake docker that prints the output, and its arguments on stderr."""
    write_stub(
        tmp_path / "stubs",
        "docker",
        f"echo \"$* buildkit=$DOCKER_BUILDKIT\" >&2\nprintf '%s' '{output}'\nexit {returncode}",
    )
    env = {"PATH": f"{ROOTLESS / 'bin'}:{tmp_path / 'stubs'}:{SYSTEM_PATH}", "HOME": str(tmp_path)}
    return subprocess.run(  # noqa: PLW1510, S603
        [ROOTLESS / "bin" / "docker", command, "--format", "{{json .}}"], env=env, capture_output=True, text=True
    )


def test_shim_changes_only_cpushares(tmp_path: Path) -> None:
    result = run_shim(tmp_path, "info", '{"CPUShares":false,"CPUSet":false,"Name":"x"}')

    assert result.stdout == '{"CPUShares":true,"CPUSet":false,"Name":"x"}'


def test_shim_passes_other_commands(tmp_path: Path) -> None:
    assert run_shim(tmp_path, "ps", '{"CPUShares":false}').stdout == '{"CPUShares":false}'


@pytest.mark.parametrize("command", ["info", "ps"])
def test_shim_keeps_arguments_and_exit_code(tmp_path: Path, command: str) -> None:
    result = run_shim(tmp_path, command, "{}", returncode=3)

    assert result.returncode == 3
    assert result.stderr == f"{command} --format {{{{json .}}}} buildkit=0\n"


def test_rootless_podman_selects_the_shim(tmp_path: Path, podman_socket: str) -> None:
    """The plain docker call fails, so the Podman socket becomes DOCKER_HOST."""
    stub_host(tmp_path, "Linux", PODMAN, ROOTLESS_OPTIONS, host=podman_socket)

    env = source_env(tmp_path)

    assert env["SRDP_KIND_CONFIG"] == PODMAN_CONFIG
    assert env["KUBECONFIG"] == f"{tmp_path}/home/.kube/srdp-kind.yaml"
    assert env["SRDP_ZITADEL_ADDRESS"] == "127.0.0.2"
    assert env["PATH"].split(":")[0] == str(ROOTLESS / "bin")
    assert env["DOCKER_HOST"] == podman_socket
    assert [name for name in env if name.startswith("_srdp_")] == []


@pytest.mark.parametrize(
    "host",
    [
        pytest.param(OtherHost("Darwin", PODMAN, ROOTLESS_OPTIONS), id="macos"),
        pytest.param(OtherHost("Linux", DOCKER, ROOTFUL_OPTIONS), id="docker"),
        pytest.param(OtherHost("Linux", DOCKER, ROOTLESS_OPTIONS), id="rootless-docker"),
        pytest.param(OtherHost("Linux", PODMAN, ROOTFUL_OPTIONS, via_socket=True), id="rootful-podman"),
        pytest.param(OtherHost("Linux", "", ""), id="no-server"),
    ],
)
def test_other_hosts_keep_their_setup(tmp_path: Path, podman_socket: str, host: OtherHost) -> None:
    """A Podman socket exists on every host, and only rootless Podman may change the environment."""
    answers_on = podman_socket if host.via_socket else ""
    stub_host(tmp_path, host.system, host.components, host.options, host=answers_on)
    if not host.components:
        write_stub(tmp_path / "stubs", "docker", "exit 1")

    env = source_env(tmp_path)

    assert env["SRDP_KIND_CONFIG"] == DEFAULT_CONFIG
    assert env["PATH"] == f"{tmp_path / 'stubs'}:{SYSTEM_PATH}"
    assert not {"KUBECONFIG", "DOCKER_HOST", "SRDP_ZITADEL_ADDRESS"} & env.keys()


def test_working_docker_wins_from_podman_socket(tmp_path: Path, podman_socket: str) -> None:
    """Docker answers without DOCKER_HOST, so the socket stays unused."""
    stub_host(tmp_path, "Linux", PODMAN, ROOTLESS_OPTIONS)

    env = source_env(tmp_path)

    assert env["SRDP_KIND_CONFIG"] == PODMAN_CONFIG
    assert "DOCKER_HOST" not in env


def test_preset_docker_host_keeps_its_value(tmp_path: Path, podman_socket: str) -> None:
    """The server answers only on the preset DOCKER_HOST, and the Podman socket stays unused."""
    preset = "unix:///preset/podman.sock"
    stub_host(tmp_path, "Linux", PODMAN, ROOTLESS_OPTIONS, host=preset)

    env = source_env(tmp_path, extra={"DOCKER_HOST": preset})

    assert env["DOCKER_HOST"] == preset
    assert env["SRDP_KIND_CONFIG"] == PODMAN_CONFIG


def test_sourcing_twice_adds_one_path_entry(tmp_path: Path) -> None:
    stub_host(tmp_path, "Linux", PODMAN, ROOTLESS_OPTIONS)

    env = source_env(tmp_path, times=2)

    assert env["PATH"].split(":").count(str(ROOTLESS / "bin")) == 1


def test_own_kubeconfig_path_can_be_set(tmp_path: Path) -> None:
    stub_host(tmp_path, "Linux", PODMAN, ROOTLESS_OPTIONS)

    env = source_env(tmp_path, extra={"SRDP_KIND_KUBECONFIG": "/elsewhere/kind.yaml"})

    assert env["KUBECONFIG"] == "/elsewhere/kind.yaml"


def test_cluster_uses_its_own_loopback_address() -> None:
    default = load_yaml((REPO_ROOT / DEFAULT_CONFIG).read_text())
    podman = load_yaml((REPO_ROOT / PODMAN_CONFIG).read_text())
    mappings = podman["nodes"][0]["extraPortMappings"]

    assert podman["name"] == default["name"] == "srdp"
    assert [(m["containerPort"], m["hostPort"]) for m in mappings] == [
        (m["containerPort"], m["hostPort"]) for m in default["nodes"][0]["extraPortMappings"]
    ]
    assert {m["listenAddress"] for m in mappings} == {"127.0.0.2"}
    assert "containerdConfigPatches" not in podman


def run_just(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run just with only the stubs, uv and the system directories on PATH."""
    uv = tmp_path / "uv" / "uv"
    if not uv.exists():
        uv.parent.mkdir()
        uv.symlink_to(shutil.which("uv") or "uv")
    env = {
        "PATH": f"{tmp_path / 'stubs'}:{uv.parent}:{SYSTEM_PATH}",
        "HOME": str(tmp_path / "home"),
        "XDG_RUNTIME_DIR": str(tmp_path / "run"),
        "UV_PYTHON": sys.executable,
    }
    result = subprocess.run(  # noqa: PLW1510, S603
        [shutil.which("just") or "just", *args], cwd=REPO_ROOT, env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    return result


def recipe_calls(tmp_path: Path, host: OtherHost | None, recipe: str, clusters: str = "") -> list[str]:
    """Run a recipe against stubs of every host tool, on rootless Podman when no host is given.

    ``kind get clusters`` prints ``clusters``.
    Each call is logged as ``<tool> <arguments> | <KUBECONFIG> | <first PATH entry>``.
    """
    host = host or OtherHost("Linux", PODMAN, ROOTLESS_OPTIONS)
    stubs = tmp_path / "stubs"
    log = f'echo "$(basename "$0") $* | ${{KUBECONFIG:-}} | ${{PATH%%:*}}" >> "{tmp_path / "calls.log"}"'
    write_stub(stubs, "uname", f"echo {host.system}")
    write_stub(
        stubs,
        "docker",
        f"{log}\ncase \"$1\" in version) echo '{host.components}' ;; info) echo '{host.options}' ;; esac",
    )
    write_stub(stubs, "kind", f'{log}\ncase "$1 $2" in "get clusters") echo "{clusters}" ;; esac')
    for tool in ("kubectl", "helm", "mkcert"):
        write_stub(stubs, tool, log)
    run_just(tmp_path, recipe)
    return (tmp_path / "calls.log").read_text().splitlines()


def test_kind_up_uses_the_podman_setup(tmp_path: Path) -> None:
    """Rootless Podman gets its own kind config and kubeconfig, and the docker shim."""
    calls = recipe_calls(tmp_path, None, "kind-up")

    setup = f"{tmp_path}/home/.kube/srdp-kind.yaml | {ROOTLESS / 'bin'}"
    assert f"kind create cluster --config {PODMAN_CONFIG} | {setup}" in calls
    assert f"kubectl config use-context kind-srdp | {setup}" in calls


@pytest.mark.parametrize(
    "host",
    [
        pytest.param(OtherHost("Darwin", PODMAN, ROOTLESS_OPTIONS), id="macos"),
        pytest.param(OtherHost("Linux", DOCKER, ROOTFUL_OPTIONS), id="docker"),
    ],
)
def test_kind_up_is_unchanged_elsewhere(tmp_path: Path, host: OtherHost) -> None:
    """Hosts with macOS or Docker Engine keep the default config, kubeconfig and docker."""
    calls = recipe_calls(tmp_path, host, "kind-up")

    # An empty field between the bars means that KUBECONFIG is not set.
    assert [call.rsplit(" | ", 1)[0] for call in calls if call.startswith(("kind create", "kubectl"))] == [
        f"kind create cluster --config {DEFAULT_CONFIG} | ",
        "kubectl config use-context kind-srdp | ",
    ]
    assert str(ROOTLESS / "bin") not in [call.rsplit(" | ", 1)[1] for call in calls]


def test_kind_up_reuses_an_existing_cluster(tmp_path: Path) -> None:
    """``kind get clusters`` prints srdp, so no cluster is created and the context is still selected."""
    calls = [call.split(" | ", 1)[0] for call in recipe_calls(tmp_path, None, "kind-up", clusters="srdp")]

    assert "kind get clusters" in calls
    assert not [call for call in calls if call.startswith("kind create")]
    assert "kubectl config use-context kind-srdp" in calls


def test_kind_down_uses_the_podman_setup(tmp_path: Path) -> None:
    """The cluster is deleted through the own kubeconfig."""
    calls = recipe_calls(tmp_path, None, "kind-down")

    setup = f"{tmp_path}/home/.kube/srdp-kind.yaml | {ROOTLESS / 'bin'}"
    assert f"kind delete cluster --name srdp | {setup}" in calls


@pytest.mark.parametrize("recipe", KIND_RECIPES)
def test_every_cluster_call_loads_the_kind_env(tmp_path: Path, recipe: str) -> None:
    """Each recipe line that reaches the cluster starts with env.sh, also the lines of its dependencies."""
    script = run_just(tmp_path, "--dry-run", recipe).stderr.replace("\\\n", " ")
    calls = [line for line in script.splitlines() if not line.startswith("#") and CLUSTER_CALL.search(line)]

    assert calls
    assert [line for line in calls if not line.removeprefix("@").startswith(KIND_ENV)] == []


def test_traefik_crds_keeps_the_callers_cluster(tmp_path: Path) -> None:
    """The prod recipes share this recipe, so it must not select the kind cluster."""
    script = run_just(tmp_path, "--dry-run", "_traefik-crds").stderr

    assert "kubectl apply" in script
    assert "env.sh" not in script
