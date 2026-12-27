# SPDX-License-Identifier: MPL-2.0
"""Check the OpenTofu roots and the recipes of the EU cloud spike (#619) offline, with stubs for every tool that reaches a cloud."""

import ipaddress
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import jsonschema
import pytest
import yaml

# `tofu init` writes .terraform into a directory of the repo, so the tofu tests share one
# pytest-xdist worker (`--dist loadgroup` in CI).
pytestmark = pytest.mark.xdist_group("tofu")

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE_ROOTS = REPO_ROOT / "deploy" / "opentofu" / "ovhcloud" / "eu-cloud-checks-spike"
COMPOSE_FILE = REPO_ROOT / "spikes" / "eu-cloud-checks" / "compose.yml"
SECRETS_FILE = "eu-cloud-spike.secrets"
SECRET_FILE_MODE = 0o600
TOFU_MARKER = "tofu-was-called"

# Fake values with the shape of the real ones. No output of a recipe may show them.
PROJECT = "0123456789abcdef0123456789abcdef"
OWNER_KEY = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
OWNER_SECRET = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"  # noqa: S105
APPLY_CLIENT = "EU.1111111111111111"
ADMIN_CLIENT = "EU.2222222222222222"
OWN_ADDRESS = "198.51.100.7"
OWN_IPV6 = "2001:db8:1:2::7"
ACCOUNT = "xx12345-ovh"
EMAIL = "admin@example.com"
HIDDEN = (PROJECT, OWNER_KEY, OWNER_SECRET, APPLY_CLIENT, ADMIN_CLIENT, OWN_ADDRESS, OWN_IPV6, ACCOUNT, EMAIL)

DATA_BUCKET = "platform-eu-cloud-spike-0a1b2c3d-data"
STORAGE_OUTPUT = {
    "s3_endpoint": {"value": "https://s3.rbx.io.cloud.ovh.net"},
    "s3_region": {"value": "rbx"},
    "buckets": {
        "value": {
            name: f"platform-eu-cloud-spike-0a1b2c3d-{name.replace('_', '-')}"
            for name in ("data", "proxy", "logs_plain", "logs_locked")
        }
    },
    "user_keys": {
        "value": {
            name: {"access_key_id": f"{name}-id", "secret_access_key": f"{name}-secret"}
            for name in ("owner", "reader_a", "reader_b", "proxy_2")
        }
    },
}
ACCESS_OUTPUT = {
    "okms_id": {"value": "okms-1"},
    "okms_rest_endpoint": {"value": "https://okms.example.com"},
    "okms_key_id": {"value": "key-1"},
    "eso_okms_token": {"value": "token-1"},
}
KUBECONFIG = "apiVersion: v1\nclusters: [spike]\nusers: [kubeconfig-secret]\n"
PARIS_OUTPUT = {
    "kubeconfig": {"value": KUBECONFIG},
    "kube_id": {"value": "kube-1"},
    "gateway_ip": {"value": "203.0.113.61"},
    "database_id": {"value": "database-1"},
    "secret_path": {"value": "platform-eu-cloud-spike/expiry"},
}

# The stub answers with HTTP 200 and no body for this value.
EMPTY_BODY = "<no body>"

CURL_STUB = '''#!{python} -I
"""Answer like the OVHcloud API: v1 and v2 paths, the rights of two accounts, and pages."""
import json, re, sys
from pathlib import Path

home = Path({home!r})
cloud = json.loads((home / "cloud.json").read_text())
args = sys.argv[1:]
with (home / "argv").open("a") as log:
    log.write(f"curl {{args}}\\n")
option = lambda name: [args[i + 1] for i, arg in enumerate(args) if arg == name]
url = args[-1]
if url == "https://api.ipify.org":
    sys.stdout.write((home / ("address" if "-4" in args else "address6")).read_text())
    sys.exit(0)
method = (option("-X") or ["GET"])[0]


def reply(status, body, cursor=None):
    with (home / "api-calls").open("a") as log:
        log.write(f"{{account}} {{method}} {{url}}\\n")
    for dump in option("-D"):
        page = f"x-pagination-cursor-next: {{cursor}}\\r\\n" if cursor else ""
        Path(dump).write_text(f"HTTP/2 {{status}} \\r\\n{{page}}\\r\\n")
    sys.stdout.write("" if body == {empty!r} else json.dumps(body))
    if status >= 400:
        sys.stderr.write(f"curl: (22) The requested URL returned error: {{status}}\\n")
        sys.exit(22)
    sys.exit(0)


account = "none"
if url.endswith("/auth/oauth2/token"):
    client = re.search(r"client_id=([^&]*)", sys.stdin.read())[1]
    reply(200, {{"access_token": {{{apply!r}: "bearer-apply", {admin!r}: "bearer-admin"}}[client]}})
headers = option("-H")
bearer = next(header[1:] for header in headers if header.startswith("@"))
account = Path(bearer).read_text().split()[-1].removeprefix("bearer-")
version, path = re.fullmatch(r"https://eu\\.api\\.ovh\\.com/(v1|v2)(/.*)", url).groups()
if path in cloud["fail"]:
    reply(cloud["fail"][path], {{"message": "Forbidden for {project}"}})
is_project = path.startswith(("/cloud/project/{project}/", "/publicCloud/project/{project}/"))
if account != ("apply" if is_project else "admin"):
    reply(403, {{"message": "This call has not been granted"}})
short = path.replace("/cloud/project/{project}", "").replace("/publicCloud/project/{project}", "")
if method == "POST" and (version, short) == ("v1", "/alerting"):
    (home / "alert.json").write_text(sys.stdin.read())
    reply(200, {{"id": "alert-1", "monthlyThreshold": 100}})
body = cloud[version].get(short)
if body is None:
    reply(404, {{"message": "Got an invalid (or empty) URL"}})
if version == "v2" and isinstance(body, list):
    at = int(next((h.split(": ")[1] for h in headers if h.startswith("X-Pagination-Cursor: ")), 0))
    reply(200, body[at : at + 1], at + 1 if at + 1 < len(body) else None)
reply(200, body)
'''

TOFU_STUB = '''#!{python} -I
"""Log each call, print values that must stay hidden, and let destroy empty the state file."""
import json, os, sys
from pathlib import Path

home = Path({home!r})
plan = json.loads((home / "tofu.json").read_text())
args = sys.argv[1:]
root = Path.cwd().name
with (home / "argv").open("a") as log:
    log.write(f"tofu {{args}}\\n")
with (home / "tofu-calls").open("a") as log:
    log.write(json.dumps({{"root": root, "args": args, "env": {{
        name: os.environ.get(name) for name in ("TF_VAR_allowed_cidrs", "TF_VAR_proxy_generations", "TF_VAR_service_name", "TF_VAR_apply_client_id", "OVH_CLIENT_ID", "TF_VAR_client_cidr", "TF_VAR_okms_id", "TF_VAR_secret_generation")
    }}}}) + "\\n")
if args[0] == "output":
    print(json.dumps(plan["output"].get(root, {{}})))
    sys.exit(0)
for stream in (sys.stdout, sys.stderr):
    print(plan["noise"], file=stream)
state = home / ".config" / "platform" / f"ovhcloud-eu-cloud-spike-{{root}}.tfstate"
if plan["fail"] in (args[0], f"{{root}} {{args[0]}}"):
    sys.exit(1)
if args[:2] == ["state", "rm"]:
    held = json.loads(state.read_text())
    held["resources"] = [r for r in held["resources"] if f"{{r['type']}}.{{r['name']}}" != args[2]]
    state.write_text(json.dumps(held))
if args[0] == "destroy":
    if plan["full_rounds"] > 0:
        plan["full_rounds"] -= 1
        (home / "tofu.json").write_text(json.dumps(plan))
        print(plan["full_message"], file=sys.stderr)
        sys.exit(1)
    state.write_text(json.dumps({{"version": 4, "resources": []}}))
'''

# The cluster of the spike: a PV stays in the list until its PVC is deleted. A call with another kubeconfig is logged and fails.
KUBECTL_STUB = """#!/bin/sh
printf 'kubectl %s\\n' "$*" | tee -a "{home}/argv" >> "{home}/kubectl-calls"
[ "$1 $2" = "--kubeconfig {home}/.config/platform/eu-cloud-spike/kubeconfig" ] || exit 1
cp -p "$2" "{home}/kubeconfig-seen"
case "$*" in
*readyz*) {ready} ;;
*" get pv "*)
  {list_pvs}
  if [ -e "{home}/pvc-deleted" ]; then echo '{{"items": []}}'; else echo '{{"items": [{{"spec": {{"csi": {{"volumeHandle": "vol-7"}}}}}}]}}'; fi ;;
*" delete pvc --all -n spike "*) {delete_pvc} ;;
esac
"""

DOCKER_STUB = """#!/bin/sh
printf 'docker %s\\n' "$*" | tee -a "{home}/argv" >> "{home}/docker-calls"
while [ $# -gt 0 ]; do
  [ "$1" != --env-file ] || sed 's/^/  /' "$2" >> "{home}/docker-calls"
  shift
done
exit {docker_rc}
"""


def run_just(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a just command in the repo root, or skip when just is not installed."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [just, *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env
    )


def run_tofu(root: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run tofu in one root of the spike, or skip when tofu is not installed."""
    tofu = shutil.which("tofu")
    if tofu is None:
        pytest.skip("needs tofu")
    # Fixed argv, no shell: every argument comes from this test module.
    return subprocess.run(  # noqa: S603
        [tofu, f"-chdir={SPIKE_ROOTS / root}", *args], capture_output=True, text=True, check=False
    )


def shown(recipe: str) -> str:
    """Return the text of a recipe from just --show."""
    result = run_just("--show", recipe)
    assert result.returncode == 0, result.stderr
    return result.stdout


def config(home: Path) -> Path:
    """Return the config directory of a temporary home."""
    return home / ".config" / "platform"


def write_secrets(home: Path, name: str, **values: str) -> None:
    """Write a KEY=value file in the config directory of a temporary home."""
    config(home).mkdir(parents=True, exist_ok=True)
    (config(home) / name).write_text("".join(f"{key}={value}\n" for key, value in values.items()))


def read_secrets(home: Path) -> dict[str, str]:
    """Return the lines of the spike secrets file."""
    return dict(line.split("=", 1) for line in (config(home) / SECRETS_FILE).read_text().splitlines())


def write_stub(home: Path, name: str, text: str) -> None:
    """Write an executable to the stub directory of a temporary home."""
    bin_dir = home / "stub-bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / name).write_text(text)
    (bin_dir / name).chmod(0o755)


def stub_path(home: Path) -> dict[str, str]:
    """Return the environment with a temporary home and its stubs in front of PATH."""
    return {**os.environ, "HOME": str(home), "PATH": f"{home / 'stub-bin'}{os.pathsep}{os.environ['PATH']}"}


def refuse_env(tmp_path: Path, *, demo: bool) -> dict[str, str]:
    """Return an environment with a temporary home, the dev project and a tofu stub that marks its call."""
    write_secrets(tmp_path, "ovhcloud-dev.secrets", TF_VAR_service_name="same-project", OVH_APPLY_CLIENT_ID="x")
    if demo:
        write_secrets(tmp_path, "ovhcloud.secrets", TF_VAR_service_name="same-project")
    write_stub(tmp_path, "tofu", f'#!/bin/sh\ntouch "{tmp_path / TOFU_MARKER}"\nexit 99\n')
    return stub_path(tmp_path)


def stub_env(
    tmp_path: Path,
    *,
    alerting_status: int = 200,
    alerts: tuple[str, ...] = (),
    instances: list[str] | None = None,
    volumes: list[dict[str, str]] | None = None,
    v1: dict[str, object] | None = None,
    v2: dict[str, object] | None = None,
    fail: dict[str, int] | None = None,
    tofu: dict[str, object] | None = None,
    docker_rc: int = 0,
) -> dict[str, str]:
    """Return an environment with dummy accounts and stubs for tofu, docker, kubectl, curl and sleep.

    Without arguments the project holds dev resources only, and the spike has no state and no key lines.
    """
    write_secrets(
        tmp_path,
        "ovhcloud-dev.secrets",
        TF_VAR_service_name=PROJECT,
        TF_VAR_okms_id="okms-of-dev",
        OVH_APPLY_CLIENT_ID=APPLY_CLIENT,
        OVH_APPLY_CLIENT_SECRET="apply-secret",  # noqa: S106
    )
    write_secrets(tmp_path, "ovhcloud.secrets", TF_VAR_service_name="demo-project")
    write_secrets(
        tmp_path,
        "ovhcloud-admin.secrets",
        TF_VAR_service_name="demo-project",
        OVH_CLIENT_ID=ADMIN_CLIENT,
        OVH_CLIENT_SECRET="admin-secret",  # noqa: S106
    )
    failing = {} if alerting_status < 400 else {f"/cloud/project/{PROJECT}/alerting": alerting_status}
    dev_resource = {"currentState": {"name": "platform-dev"}, "targetSpec": {"name": "platform-dev"}}
    dev_address = {"id": "lb-dev", "currentState": {"name": "platform-dev", "location": {"region": "RBX-A"}}}
    cloud = {
        "fail": failing | (fail or {}),
        "v1": {
            "/me": {"email": EMAIL},
            "/alerting": list(alerts),
            "/instance": [{"id": f"i-{name}", "name": name} for name in ["platform-dev-node", *(instances or [])]],
            "/kube": ["kube-dev"],
            "/kube/kube-dev": {"id": "kube-dev", "name": "platform-dev"},
            "/database/service": ["db-dev"],
            "/database/service/db-dev": {"id": "db-dev", "description": "platform-dev"},
            "/volume": [
                {"id": "vol-dev", "name": "ovh-managed-kubernetes-dev1-pvc-1", "region": "RBX-A"},
                *(volumes or []),
            ],
            "/user": [{"id": 1, "description": "platform-dev plan state reader"}],
            "/me/identity/user": ["platform-dev-eso"],
            "/me/identity/group": ["DEFAULT", "platform-dev-eso"],
        }
        | (v1 or {}),
        "v2": {
            "/network": [dev_resource],
            "/gateway": [dev_resource],
            "/storage/object/bucket": [dev_resource],
            "/loadbalancer": [dev_address],
            "/publicIp/floating": [dev_address],
            "/okms/resource": [{"id": "okms-dev", "iam": {"displayName": "platform-dev"}}],
            "/iam/policy": [{"id": "policy-dev", "name": "platform-dev-apply"}],
        }
        | (v2 or {}),
    }
    (tmp_path / "cloud.json").write_text(json.dumps(cloud))
    (tmp_path / "address").write_text(OWN_ADDRESS)
    (tmp_path / "address6").write_text(OWN_IPV6)
    plan = {
        "noise": " ".join(HIDDEN),
        "output": {"storage": STORAGE_OUTPUT, "access": ACCESS_OUTPUT, "paris": PARIS_OUTPUT},
        "fail": "",
        "full_rounds": 0,
        "full_message": "Error: Error calling Delete /v2/bucket: BucketNotEmpty",
    }
    (tmp_path / "tofu.json").write_text(json.dumps(plan | (tofu or {})))
    stub_names = {"python": sys.executable, "home": str(tmp_path)}
    write_stub(
        tmp_path,
        "curl",
        CURL_STUB.format(**stub_names, empty=EMPTY_BODY, apply=APPLY_CLIENT, admin=ADMIN_CLIENT, project=PROJECT),
    )
    write_stub(tmp_path, "tofu", TOFU_STUB.format(**stub_names))
    write_stub(tmp_path, "docker", DOCKER_STUB.format(home=tmp_path, docker_rc=docker_rc))
    write_stub(tmp_path, "kubectl", "#!/bin/sh\nexit 1\n")
    write_stub(tmp_path, "sleep", f'#!/bin/sh\necho "$1" >> "{tmp_path / "sleeps"}"\n')
    return stub_path(tmp_path)


def log_of(home: Path, name: str) -> str:
    """Return the text of a stub log, or nothing when the stub was not called."""
    path = home / name
    return path.read_text() if path.exists() else ""


def tofu_calls(home: Path) -> list[str]:
    """Return the logged tofu calls as 'root command'."""
    calls = [json.loads(line) for line in log_of(home, "tofu-calls").splitlines()]
    return [f"{call['root']} {call['args'][0]}" for call in calls]


def tofu_env(home: Path, command: str) -> dict[str, str]:
    """Return the logged environment of the last call of a tofu command."""
    calls = [json.loads(line) for line in log_of(home, "tofu-calls").splitlines()]
    return [call["env"] for call in calls if call["args"][0] == command][-1]


def write_state(home: Path, root: str, resources: list[dict[str, object]]) -> None:
    """Write a local state file of one root."""
    path = config(home) / f"ovhcloud-eu-cloud-spike-{root}.tfstate"
    path.write_text(json.dumps({"version": 4, "resources": resources}))


def storage_state(*buckets: str) -> list[dict[str, object]]:
    """Return state resources with the owner key and one bucket per name."""
    instances = [
        {"index_key": name.rsplit("-", 1)[1], "attributes": {"name": name, "region": "RBX"}} for name in buckets
    ]
    key = {"access_key_id": OWNER_KEY, "secret_access_key": OWNER_SECRET}
    return [
        {
            "mode": "managed",
            "type": "ovh_cloud_project_user_s3_credential",
            "name": "owner",
            "instances": [{"attributes": key}],
        },
        {"mode": "managed", "type": "ovh_cloud_storage_object_bucket", "name": "this", "instances": instances},
    ]


def destroy(home: Path, env: dict[str, str], *, runner: bool = True) -> subprocess.CompletedProcess[str]:
    """Run the destroy recipe with or without the Compose file of the runner."""
    compose = home / "compose.yml"
    if runner:
        compose.touch()
    return run_just("--set", "spike_eu_cloud_compose", str(compose), "spike-eu-cloud-destroy", env=env)


# ─── Refusals and the budget ─────────────────────────────────────────────────


@pytest.mark.parametrize("demo", [True, False])
@pytest.mark.parametrize("recipe", ["spike-eu-cloud-budget", "spike-eu-cloud-destroy"])
def test_recipes_refuse_the_demo_project(recipe: str, demo: bool, tmp_path: Path) -> None:  # noqa: FBT001
    """A recipe stops before tofu when the project is the demo project, or the demo project is unknown."""
    result = run_just(recipe, env=refuse_env(tmp_path, demo=demo))
    assert result.returncode == 1
    assert "refuse" in result.stderr
    assert not (tmp_path / TOFU_MARKER).exists()


def test_failed_budget_alert_stops_the_run(tmp_path: Path) -> None:
    """Without an alert no tofu apply runs."""
    result = run_just("spike-eu-cloud-run", "storage", env=stub_env(tmp_path, alerting_status=403))
    assert result.returncode == 1
    assert "budget alert" in result.stderr
    assert "not built" not in result.stderr
    assert not tofu_calls(tmp_path)
    assert PROJECT not in result.stdout + result.stderr


def test_budget_creates_a_missing_alert(tmp_path: Path) -> None:
    """The alert goes to the address of the account, which only the admin account reads."""
    result = run_just("spike-eu-cloud-budget", env=stub_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert json.loads(log_of(tmp_path, "alert.json")) == {"delay": 3600, "email": EMAIL, "monthlyThreshold": 100}
    assert EMAIL not in result.stdout + result.stderr


def test_budget_keeps_an_existing_alert(tmp_path: Path) -> None:
    """With an alert the recipe creates nothing."""
    result = run_just("spike-eu-cloud-budget", env=stub_env(tmp_path, alerts=("alert-0",)))
    assert result.returncode == 0, result.stderr
    assert "budget alert exists" in result.stdout
    assert "POST" not in log_of(tmp_path, "api-calls")


def test_budget_fails_without_an_address(tmp_path: Path) -> None:
    """A failed GET /me is exit 1, and no alert without an address."""
    result = run_just("spike-eu-cloud-budget", env=stub_env(tmp_path, fail={"/me": 500}))
    assert result.returncode == 1
    assert "budget alert" in result.stderr
    assert not (tmp_path / "alert.json").exists()


@pytest.mark.parametrize("part", ["proxy", "storage", "paris"])
def test_run_checks_the_budget_first(part: str, tmp_path: Path) -> None:
    """Every part reaches the budget check, and no part applies when it fails."""
    result = run_just("spike-eu-cloud-run", part, env=stub_env(tmp_path, alerting_status=500))
    assert result.returncode == 1
    assert "budget alert" in result.stderr
    assert not any(call.endswith("apply") for call in tofu_calls(tmp_path))


def test_run_rejects_an_unknown_part(tmp_path: Path) -> None:
    """An unknown part exits 2 before any call."""
    result = run_just("spike-eu-cloud-run", "other", env=stub_env(tmp_path))
    assert result.returncode == 2
    assert not log_of(tmp_path, "api-calls")


# ─── The storage part ────────────────────────────────────────────────────────


def compose() -> dict:
    """Return the Compose file of the spike."""
    return yaml.safe_load(COMPOSE_FILE.read_text())


def test_runner_has_no_ipv6() -> None:
    """The policy names IPv4 ranges only, so an IPv6 request would look like a refusal."""
    sysctls = compose()["services"]["runner"]["sysctls"]
    assert sysctls["net.ipv6.conf.all.disable_ipv6"] == 1


def test_compose_stands_alone() -> None:
    """The project has its own name, opens no port, joins no other network and pins every image."""
    file = compose()
    assert file["name"] == "srdp-eu-cloud-spike"
    assert not [name for name, network in file.get("networks", {}).items() if (network or {}).get("external")]
    for name, service in file["services"].items():
        assert "ports" not in service, name
        assert "network_mode" not in service, name
        assert service["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in service["security_opt"], name
        if "build" in service:
            assert service["image"].startswith("eu-cloud-spike/"), name
            assert service["pull_policy"] == "never", name
        else:
            assert re.search(r"@sha256:[0-9a-f]{64}$", str(service["image"])), name


def test_compose_needs_no_key_line() -> None:
    """Compose down also runs without a secrets line, so every variable has a default."""
    assert re.findall(r"(?<!\$)\$\{\w+\}|\$\{\w+:?\?", COMPOSE_FILE.read_text()) == []


def test_runner_gets_every_key_line() -> None:
    """The runner receives each line that an apply of storage writes, and nothing of the secret store."""
    environment = compose()["services"]["runner"]["environment"]
    users = ("OWNER", "READER_A", "READER_B", "PROXY_1")
    names = {f"{user}_{part}" for user in users for part in ("ACCESS_KEY_ID", "SECRET_ACCESS_KEY")}
    names |= {f"{name}_BUCKET" for name in ("DATA", "PROXY", "LOGS_PLAIN", "LOGS_LOCKED")}
    names |= {"S3_ENDPOINT", "S3_REGION", "OKMS_KEY_ID", "OWN_ADDRESS", "CHANGED_AT", "RUN"}
    for name in names:
        assert environment[f"EU_CLOUD_SPIKE_{name}"] == f"${{EU_CLOUD_SPIKE_{name}:-}}"
    assert "EU_CLOUD_SPIKE_ESO_OKMS_TOKEN" not in environment


def events(home: Path) -> list[str]:
    """Return the applies, with their ranges, and the runner steps in order."""
    found = []
    for line in log_of(home, "events").splitlines():
        kind, _, rest = line.partition(" ")
        found.append(f"{kind} {rest.split('runner storage ')[-1]}" if kind == "docker" else line)
    return found


def storage_env(tmp_path: Path, *, docker: str = "", tofu_apply: str = "") -> dict[str, str]:
    """Return a stub environment that logs applies and runner steps in one order.

    ``docker`` and ``tofu_apply`` are shell lines that run in the stub before it ends.
    """
    env = stub_env(tmp_path, alerts=("alert-0",))
    write_stub(tmp_path, "docker", f'#!/bin/sh\necho "docker $*" >> "{tmp_path}/events"\n{docker}\nexit 0\n')
    (tmp_path / "stub-bin" / "tofu").rename(tmp_path / "stub-bin" / "tofu-stub")
    write_stub(
        tmp_path,
        "tofu",
        f"""#!/bin/sh
if [ "$1" = apply ]; then
  echo "apply $TF_VAR_allowed_cidrs" >> "{tmp_path}/events"
  {tofu_apply or ":"}
fi
exec tofu-stub "$@"
""",
    )
    return env


OWN = f'apply ["{OWN_ADDRESS}/32"]'
AWAY = 'apply ["192.0.2.10/32"]'
OWN_LINE = f"{OWN_ADDRESS}/32"


def allowed_line(home: Path) -> str:
    """Return the ranges in the secrets file."""
    return read_secrets(home)["EU_CLOUD_SPIKE_ALLOWED_CIDRS"]


def test_storage_step_applies_first(tmp_path: Path) -> None:
    """One step puts the own address in the policy, applies and runs, and prints no address."""
    result = run_just("spike-eu-cloud-run", "storage", "encryption", env=storage_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert events(tmp_path) == [OWN, "docker encryption"]
    assert allowed_line(tmp_path) == OWN_LINE
    assert OWN_ADDRESS not in result.stdout + result.stderr


@pytest.mark.parametrize("step", ["access-log-check", "logging-off", "empty"])
def test_later_steps_apply_nothing(step: str, tmp_path: Path) -> None:
    """The log check and the clean-up need no own address and no change in the cloud."""
    result = run_just("spike-eu-cloud-run", "storage", step, env=storage_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert events(tmp_path) == [f"docker {step}"]


def test_storage_runs_every_step(tmp_path: Path) -> None:
    """Without a step everything runs except the clean-up, with the log check last."""
    result = run_just("spike-eu-cloud-run", "storage", env=storage_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert events(tmp_path) == [
        OWN,
        "docker access-log-start",
        "docker source-ip allowed",
        AWAY,
        "docker source-ip denied",
        OWN,
        "docker source-ip restored",
        "docker encryption",
        "docker access-log-check",
    ]
    assert allowed_line(tmp_path) == OWN_LINE


def test_failed_step_hides_no_other(tmp_path: Path) -> None:
    """Every step runs after a failed one, and the recipe still fails."""
    env = storage_env(tmp_path, docker='case "$*" in *access-log-start*|*denied*) exit 1;; esac')
    result = run_just("spike-eu-cloud-run", "storage", env=env)
    assert result.returncode == 1
    assert events(tmp_path)[-1] == "docker access-log-check"
    assert events(tmp_path).count(OWN) == 2
    assert "access-log-start failed" in result.stderr
    assert "source-ip failed" in result.stderr


@pytest.mark.parametrize("step", ["all", "access-log-start"])
def test_log_start_needs_the_first_proxy_user(step: str, tmp_path: Path) -> None:
    """After versity:rotation the step cannot conclude, so it stops before a change and names the way back."""
    env = storage_env(tmp_path)
    write_secrets(tmp_path, SECRETS_FILE, EU_CLOUD_SPIKE_PROXY_GENERATIONS="2")
    result = run_just("spike-eu-cloud-run", "storage", step, env=env)
    assert result.returncode == 1
    assert "just spike-eu-cloud-destroy" in result.stderr
    assert not events(tmp_path)


def test_other_steps_work_after_a_rotation(tmp_path: Path) -> None:
    """Only access-log-start uses the first user of the proxy."""
    env = storage_env(tmp_path)
    write_secrets(tmp_path, SECRETS_FILE, EU_CLOUD_SPIKE_PROXY_GENERATIONS="2")
    result = run_just("spike-eu-cloud-run", "storage", "encryption", env=env)
    assert result.returncode == 0, result.stderr
    assert events(tmp_path) == [OWN, "docker encryption"]


def test_unknown_storage_step_is_refused(tmp_path: Path) -> None:
    """A typo exits 2 before any call."""
    result = run_just("spike-eu-cloud-run", "storage", "other", env=storage_env(tmp_path))
    assert result.returncode == 2
    assert not events(tmp_path)
    assert not log_of(tmp_path, "api-calls")


@pytest.mark.parametrize("answer", ["", OWN_IPV6, "300.1.1.1", "<html>192.0.2.1</html>", "192.0.2.1\n192.0.2.2"])
def test_own_address_must_be_ipv4(answer: str, tmp_path: Path) -> None:
    """Any other answer stops the recipe before a change, and the message does not show it."""
    env = storage_env(tmp_path)
    (tmp_path / "address").write_text(answer)
    result = run_just("spike-eu-cloud-run", "storage", "source-ip", env=env)
    assert result.returncode == 1
    assert "no IPv4 address" in result.stderr
    assert not answer or answer not in result.stderr
    assert not events(tmp_path)


# Runs the real script for one phase, with its data directory in the temporary home.
REAL_PHASE = """
import sys
from pathlib import Path
sys.path.insert(0, {spike!r})
import storage
storage.DATA_DIR = Path({home!r})
sys.exit(storage.main(sys.argv[1:]))
"""


def test_failed_change_restores_the_address(tmp_path: Path) -> None:
    """When the apply of the other range fails, the own address comes back, and no phase claims a change."""
    script = tmp_path / "phase.py"
    script.write_text(REAL_PHASE.format(spike=str(COMPOSE_FILE.parent), home=str(tmp_path)))
    env = storage_env(
        tmp_path,
        docker=f'case "$*" in *restored*) exec {sys.executable} "{script}" source-ip restored;; esac',
        tofu_apply='case "$TF_VAR_allowed_cidrs" in *192.0.2.10*) exit 1;; esac',
    )
    result = run_just("spike-eu-cloud-run", "storage", "source-ip", env=env | {"PYTHONDONTWRITEBYTECODE": "1"})
    assert result.returncode == 1
    assert events(tmp_path) == [OWN, "docker source-ip allowed", AWAY, OWN, "docker source-ip restored"]
    assert allowed_line(tmp_path) == OWN_LINE
    (line,) = [json.loads(line[7:]) for line in result.stdout.splitlines() if line.startswith("RESULT ")]
    assert (line["case"], line["outcome"]) == ("source-ip toestemming gaat in", "niet getest")
    assert "geen weigering" in line["detail"]


def test_phases_share_one_run_id(tmp_path: Path) -> None:
    """The phases of one run read the same control file, and a second run gets another one."""
    env = storage_env(tmp_path, docker=f'echo "$EU_CLOUD_SPIKE_RUN" >> "{tmp_path}/runs"')
    for _ in range(2):
        assert run_just("spike-eu-cloud-run", "storage", "source-ip", env=env).returncode == 0
    runs = log_of(tmp_path, "runs").splitlines()
    assert len(runs) == 6
    assert len(set(runs[:3])) == len(set(runs[3:])) == 1
    assert runs[0]
    assert runs[0] != runs[3]


def test_restore_is_tried_again(tmp_path: Path) -> None:
    """One failed apply does not leave the policy on the other range."""
    again = f'[ "$(grep -c "^apply" "{tmp_path}/events")" != 3 ] || exit 1'
    result = run_just("spike-eu-cloud-run", "storage", "source-ip", env=storage_env(tmp_path, tofu_apply=again))
    assert result.returncode == 0, result.stderr
    assert events(tmp_path)[2:] == [AWAY, "docker source-ip denied", OWN, OWN, "docker source-ip restored"]


def test_lost_restore_is_reported(tmp_path: Path) -> None:
    """After three failed applies the recipe fails and names the command that restores the policy."""
    failing = f'[ "$(grep -c "^apply" "{tmp_path}/events")" -lt 3 ] || exit 1'
    result = run_just("spike-eu-cloud-run", "storage", "source-ip", env=storage_env(tmp_path, tofu_apply=failing))
    assert result.returncode == 1
    assert "just _spike-eu-cloud-tofu storage apply" in result.stderr
    assert "docker source-ip restored" not in events(tmp_path)
    assert events(tmp_path).count(OWN) == 4
    assert allowed_line(tmp_path) == OWN_LINE


def test_interrupt_restores_the_address(tmp_path: Path) -> None:
    """A signal in the middle of the measurement does not leave the policy on the other range."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    waiting = tmp_path / "waiting"
    env = storage_env(tmp_path, docker=f'case "$*" in *denied*) touch "{waiting}"; exec /bin/sleep 60;; esac')
    # Fixed argv, no shell: every argument comes from this test module.
    with subprocess.Popen(  # noqa: S603
        [just, "spike-eu-cloud-run", "storage", "source-ip"],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        for _ in range(300):
            if waiting.exists():
                break
            time.sleep(0.1)
        assert waiting.exists()
        os.killpg(process.pid, signal.SIGINT)
        assert process.wait(timeout=30) != 0
    # The recipe itself can outlive just, so wait for its last apply.
    for _ in range(100):
        if events(tmp_path)[-1] == OWN and "OWNER_ACCESS_KEY_ID" in log_of(config(tmp_path), SECRETS_FILE):
            break
        time.sleep(0.1)
    assert events(tmp_path)[-3:] == [AWAY, "docker source-ip denied", OWN]
    assert allowed_line(tmp_path) == OWN_LINE


# ─── The owner of every tofu call ────────────────────────────────────────────


def test_apply_writes_the_storage_keys(tmp_path: Path) -> None:
    """An apply of storage writes one line per output, with mode 600, and drops the key of a removed generation."""
    env = stub_env(tmp_path)
    write_secrets(
        tmp_path,
        SECRETS_FILE,
        EU_CLOUD_SPIKE_ALLOWED_CIDRS="192.0.2.10/32,198.51.100.0/24",
        EU_CLOUD_SPIKE_PROXY_GENERATIONS="2",
        EU_CLOUD_SPIKE_PROXY_1_ACCESS_KEY_ID="old",
        EU_CLOUD_SPIKE_PROXY_1_SECRET_ACCESS_KEY="old",  # noqa: S106
    )
    result = run_just("_spike-eu-cloud-tofu", "storage", "apply", "-auto-approve", "-input=false", env=env)
    assert result.returncode == 0, result.stderr
    assert read_secrets(tmp_path) == {
        "EU_CLOUD_SPIKE_ALLOWED_CIDRS": "192.0.2.10/32,198.51.100.0/24",
        "EU_CLOUD_SPIKE_PROXY_GENERATIONS": "2",
        "EU_CLOUD_SPIKE_S3_ENDPOINT": "https://s3.rbx.io.cloud.ovh.net",
        "EU_CLOUD_SPIKE_S3_REGION": "rbx",
        "EU_CLOUD_SPIKE_DATA_BUCKET": "platform-eu-cloud-spike-0a1b2c3d-data",
        "EU_CLOUD_SPIKE_PROXY_BUCKET": "platform-eu-cloud-spike-0a1b2c3d-proxy",
        "EU_CLOUD_SPIKE_LOGS_PLAIN_BUCKET": "platform-eu-cloud-spike-0a1b2c3d-logs-plain",
        "EU_CLOUD_SPIKE_LOGS_LOCKED_BUCKET": "platform-eu-cloud-spike-0a1b2c3d-logs-locked",
        "EU_CLOUD_SPIKE_OWNER_ACCESS_KEY_ID": "owner-id",
        "EU_CLOUD_SPIKE_OWNER_SECRET_ACCESS_KEY": "owner-secret",
        "EU_CLOUD_SPIKE_READER_A_ACCESS_KEY_ID": "reader_a-id",
        "EU_CLOUD_SPIKE_READER_A_SECRET_ACCESS_KEY": "reader_a-secret",
        "EU_CLOUD_SPIKE_READER_B_ACCESS_KEY_ID": "reader_b-id",
        "EU_CLOUD_SPIKE_READER_B_SECRET_ACCESS_KEY": "reader_b-secret",
        "EU_CLOUD_SPIKE_PROXY_2_ACCESS_KEY_ID": "proxy_2-id",
        "EU_CLOUD_SPIKE_PROXY_2_SECRET_ACCESS_KEY": "proxy_2-secret",
    }
    assert (config(tmp_path) / SECRETS_FILE).stat().st_mode & 0o777 == SECRET_FILE_MODE
    assert "owner-secret" not in result.stdout + result.stderr
    sent = tofu_env(tmp_path, "apply")
    assert json.loads(sent["TF_VAR_allowed_cidrs"]) == ["192.0.2.10/32", "198.51.100.0/24"]
    assert json.loads(sent["TF_VAR_proxy_generations"]) == ["2"]
    assert sent["OVH_CLIENT_ID"] == APPLY_CLIENT


@pytest.mark.parametrize("root", ["storage", "access", "paris"])
def test_failed_budget_alert_stops_a_direct_apply(root: str, tmp_path: Path) -> None:
    """An apply through the owner recipe itself cannot skip the budget check."""
    env = stub_env(tmp_path, alerting_status=403)
    write_secrets(
        tmp_path,
        SECRETS_FILE,
        EU_CLOUD_SPIKE_ALLOWED_CIDRS="192.0.2.10/32",
        EU_CLOUD_SPIKE_CLIENT_CIDR="192.0.2.10/32",
    )
    result = run_just("_spike-eu-cloud-tofu", root, "apply", "-auto-approve", env=env)
    assert result.returncode == 1
    assert "budget alert" in result.stderr
    assert not tofu_calls(tmp_path)


def test_command_comes_before_options(tmp_path: Path) -> None:
    """An option in front of apply would hide the command from the budget check."""
    result = run_just(
        "_spike-eu-cloud-tofu", "access", "-no-color", "apply", env=stub_env(tmp_path, alerting_status=403)
    )
    assert result.returncode == 2
    assert not tofu_calls(tmp_path)


def test_destroy_needs_no_budget_check(tmp_path: Path) -> None:
    """A failing alert must never keep the resources alive."""
    env = stub_env(tmp_path, alerting_status=403)
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr


# ─── The proxy part ──────────────────────────────────────────────────────────

PROXY_LINES = {
    "EU_CLOUD_SPIKE_S3_ENDPOINT": "https://s3.rbx.io.cloud.ovh.net",
    "EU_CLOUD_SPIKE_S3_REGION": "rbx",
    "EU_CLOUD_SPIKE_PROXY_BUCKET": "platform-eu-cloud-spike-0a1b2c3d-proxy",
    "EU_CLOUD_SPIKE_PROXY_1_ACCESS_KEY_ID": "proxy-1-id",
    "EU_CLOUD_SPIKE_PROXY_1_SECRET_ACCESS_KEY": "proxy-1-secret",
}
GENERATED = {
    "ZITADEL_MASTERKEY",
    "ZITADEL_PG_PASSWORD",
    "ZITADEL_DB_PASSWORD",
    "ZITADEL_ADMIN_PASSWORD",
    "VERSITY_ROOT_ACCESS_KEY_ID",
    "VERSITY_ROOT_SECRET_ACCESS_KEY",
    "MULTISTORE_TOKEN_KEY",
    "S3SENTINEL_TOKEN_SECRET",
    "LAKEKEEPER_PG_PASSWORD",
    "LAKEKEEPER_ENCRYPTION_KEY",
}
COMMITS = {
    "multistore": "816ed4067cd8d629bfbb783aabef82f9b4b1c3ac",
    "s3sentinel": "845e67b66c5666ca4cafa3b038d7c8504d251ad3",
}
CLEAN_UP = (
    "rm --stop --force versity versity-iam multistore s3sentinel opa lakekeeper lakekeeper-migrate lakekeeper-db "
    "traefik zitadel-app zitadel-db certs"
)


def proxy_env(tmp_path: Path, docker: str = "") -> dict[str, str]:
    """Return a stub environment with the lines of an applied root storage. ``docker`` runs in the stub.

    The stub keeps what the audit reads, because a pipe without a reader breaks the log command.
    """
    read = f'case "$*" in *" audit "*) cat > "{tmp_path}/audit-input";; esac'
    env = storage_env(tmp_path, docker=f"{read}\n{docker}")
    write_secrets(tmp_path, SECRETS_FILE, **PROXY_LINES)
    return env


def compose_calls(home: Path) -> list[str]:
    """Return the Compose commands in order, with only the step and the candidate of a runner."""
    lines = [line for line in log_of(home, "events").splitlines() if line.startswith("docker compose ")]
    calls = [line.split(f"{SECRETS_FILE} ")[1] for line in lines]
    return [call.removeprefix("run --rm -T proxy-runner ").removeprefix("proxy ") for call in calls]


def test_images_build_from_a_pinned_commit() -> None:
    """A Dockerfile checks its commit, pins each base image by digest and runs on a hardened one."""
    builds = {name: service["build"] for name, service in compose()["services"].items() if "build" in service}
    assert builds.keys() == COMMITS.keys()
    for name, directory in builds.items():
        text = (COMPOSE_FILE.parent / directory / "Dockerfile").read_text()
        assert re.findall(r"^ARG COMMIT=(.*)$", text, re.MULTILINE) == [COMMITS[name]], name
        bases = re.findall(r"^FROM (\S+)", text, re.MULTILINE)
        assert all(re.search(r"@sha256:[0-9a-f]{64}$", base) for base in bases), name
        assert bases[-1].startswith("dhi.io/"), name


@pytest.mark.parametrize(
    "step", ["other", "versity:other", "versity:audit", "all:duckdb", "versity:", ":duckdb", "multistore:rotation"]
)
def test_unknown_proxy_step_is_refused(step: str, tmp_path: Path) -> None:
    """A typo exits 2 before any call."""
    result = run_just("spike-eu-cloud-run", "proxy", step, env=proxy_env(tmp_path))
    assert result.returncode == 2
    assert not log_of(tmp_path, "events")
    assert not log_of(tmp_path, "api-calls")


def test_proxy_runs_one_candidate(tmp_path: Path) -> None:
    """The setup comes before the start of the proxy, the audit reads its log, and nothing is applied."""
    result = run_just("spike-eu-cloud-run", "proxy", "versity", env=proxy_env(tmp_path))
    assert result.returncode == 0, result.stderr
    calls = compose_calls(tmp_path)
    # Both sides of the pipe start at the same time.
    assert sorted(calls[6:8]) == ["audit versity", "logs --no-color versity versity-iam"]
    assert calls[:6] + calls[8:] == [
        "up -d --wait traefik",
        "rm --stop --force versity versity-iam",
        "up -d --wait versity-iam",
        "setup versity",
        "up -d versity versity-iam",
        "knockout versity",
        "rm --stop --force versity versity-iam",
        CLEAN_UP,
    ]
    assert not tofu_calls(tmp_path)


def test_audit_reads_the_log_of_the_proxy(tmp_path: Path) -> None:
    """The audit gets the output of the log command without the fixed keys, and the terminal gets nothing."""
    script = 'case "$*" in *" logs "*) echo "raw-line proxy-1-secret";; esac'
    result = run_just("spike-eu-cloud-run", "proxy", "multistore", env=proxy_env(tmp_path, script))
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "audit-input").read_text() == "raw-line <key>\neu-cloud-spike: end of log\n"
    assert "raw-line" not in result.stdout + result.stderr


def test_failed_log_command_ends_without_the_marker(tmp_path: Path) -> None:
    """The audit still runs on a log that broke off, but it does not get the line that ends a whole log."""
    script = 'case "$*" in *" logs "*) echo raw-line; exit 1;; esac'
    result = run_just("spike-eu-cloud-run", "proxy", "multistore", env=proxy_env(tmp_path, script))
    assert result.returncode == 1
    assert (tmp_path / "audit-input").read_text() == "raw-line\n"


def test_every_proxy_logs_its_best_case() -> None:
    """Versity runs at the highest level that its documentation allows, and Multistore writes no colour codes."""
    services = compose()["services"]
    assert services["versity"]["environment"]["VGW_LOG_LEVEL"] == "debug"
    assert services["versity-iam"]["environment"]["VGW_LOG_LEVEL"] == "debug"
    assert services["multistore"]["environment"]["NO_COLOR"] == "1"


def test_single_proxy_test_skips_the_others(tmp_path: Path) -> None:
    """A step with a test runs that test in place of the knockout and the audit."""
    result = run_just("spike-eu-cloud-run", "proxy", "s3sentinel:duckdb", env=proxy_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert compose_calls(tmp_path)[2:6] == [
        "build --quiet s3sentinel",
        "setup s3sentinel",
        "up -d s3sentinel opa",
        "duckdb s3sentinel",
    ]
    assert not [call for call in compose_calls(tmp_path) if call.startswith(("knockout", "audit"))]


@pytest.mark.parametrize("failing", ["setup versity", "knockout versity", "audit versity"])
def test_failed_candidate_stops_no_other(failing: str, tmp_path: Path) -> None:
    """The other candidates still run, the recipe fails, and the containers go."""
    env = proxy_env(tmp_path, f'case "$*" in *"{failing}") exit 1;; esac')
    result = run_just("spike-eu-cloud-run", "proxy", env=env)
    assert result.returncode == 1
    assert "candidate versity" in result.stderr
    assert "candidate multistore" not in result.stderr
    calls = compose_calls(tmp_path)
    assert ("knockout versity" in calls) == (failing != "setup versity")
    assert {"audit multistore", "audit s3sentinel"} <= set(calls)
    assert calls[-1] == CLEAN_UP


def test_proxy_stops_without_zitadel(tmp_path: Path) -> None:
    """No candidate runs when the login does not start, and the containers still go."""
    env = proxy_env(tmp_path, 'case "$*" in *"--wait traefik") exit 1;; esac')
    assert run_just("spike-eu-cloud-run", "proxy", env=env).returncode == 1
    assert compose_calls(tmp_path) == ["up -d --wait traefik", CLEAN_UP]


@pytest.mark.parametrize("missing", sorted(PROXY_LINES))
def test_proxy_needs_an_applied_storage(missing: str, tmp_path: Path) -> None:
    """A missing line stops the recipe before any container starts."""
    env = proxy_env(tmp_path)
    write_secrets(tmp_path, SECRETS_FILE, **{key: value for key, value in PROXY_LINES.items() if key != missing})
    result = run_just("spike-eu-cloud-run", "proxy", env=env)
    assert result.returncode == 1
    assert f"{missing} is missing" in result.stderr
    assert not log_of(tmp_path, "events")


def test_proxy_secrets_are_made_once(tmp_path: Path) -> None:
    """The first run writes the secrets to the private file, the second keeps them, and none is printed."""
    leak = f'cat "{config(tmp_path) / SECRETS_FILE}"'
    env = proxy_env(tmp_path, leak)
    first = run_just("spike-eu-cloud-run", "proxy", "versity", env=env)
    assert first.returncode == 0, first.stderr
    made = read_secrets(tmp_path)
    assert {f"EU_CLOUD_SPIKE_{name}" for name in GENERATED} == made.keys() - PROXY_LINES.keys()
    assert len(made["EU_CLOUD_SPIKE_ZITADEL_MASTERKEY"]) == 32
    assert (config(tmp_path) / SECRETS_FILE).stat().st_mode & 0o777 == SECRET_FILE_MODE
    second = run_just("spike-eu-cloud-run", "proxy", "versity", env=env)
    assert second.returncode == 0, second.stderr
    assert read_secrets(tmp_path) == made
    output = first.stdout + first.stderr + second.stdout + second.stderr
    assert "EU_CLOUD_SPIKE_ZITADEL_MASTERKEY" in output
    assert not [name for name in GENERATED if made[f"EU_CLOUD_SPIKE_{name}"] in output]
    assert PROXY_LINES["EU_CLOUD_SPIKE_PROXY_1_SECRET_ACCESS_KEY"] not in output


TWO_KEYS = {
    name: {"access_key_id": f"{name.replace('_', '-')}-id", "secret_access_key": f"{name.replace('_', '-')}-secret"}
    for name in ("proxy_1", "proxy_2")
}


def followup_env(tmp_path: Path, *, docker: str = "", tofu_apply: str = "") -> dict[str, str]:
    """Return a stub environment in which a test in the background gives its first answers and waits for the end.

    The stub writes the key of the proxy next to every Compose command, because a container gets it from there.
    """
    marks = tmp_path / "data" / "marks"
    stub = f"""
all="$*"
echo "$EU_CLOUD_SPIKE_PROXY_ACCESS_KEY_ID ${{all##*{SECRETS_FILE} }}" >> "{tmp_path}/keys"
{docker}
case "$*" in *" followup outage-"*|*" followup rotation")
  touch "{marks}/ready"
  left=400
  while [ ! -e "{marks}/stop" ] && [ $left -gt 0 ]; do
    [ ! -e "{marks}/swap-after" ] || [ -e "{tmp_path}/no-good" ] || touch "{marks}/proxy-good"
    command -p sleep 0.05
    left=$((left - 1))
  done
  ls "{marks}" | tr '\\n' ' ' >> "{tmp_path}/marks-seen" ;;
esac"""
    applied = f'echo "$TF_VAR_proxy_generations" >> "{tmp_path}/generations"\n{tofu_apply}'
    env = storage_env(tmp_path, docker=stub, tofu_apply=applied)
    plan = json.loads((tmp_path / "tofu.json").read_text())
    plan["output"]["storage"]["user_keys"]["value"] = TWO_KEYS
    (tmp_path / "tofu.json").write_text(json.dumps(plan))
    lines = {"EU_CLOUD_SPIKE_ALLOWED_CIDRS": "192.0.2.10/32", "EU_CLOUD_SPIKE_PROXY_GENERATIONS": "1"}
    write_secrets(tmp_path, SECRETS_FILE, **PROXY_LINES, **lines)
    return env


def run_followup(home: Path, test: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run one follow-up test of Versity, with its data in the temporary home."""
    return run_just(
        "--set", "spike_eu_cloud_data", str(home / "data"), "_spike-eu-cloud-proxy", f"versity:{test}", env=env
    )


def after_setup(home: Path) -> list[str]:
    """Return the Compose commands between the start of the proxy and the clean-up."""
    calls = compose_calls(home)
    return calls[calls.index("up -d versity versity-iam") + 1 : calls.index("rm --stop --force versity versity-iam", 2)]


def test_lakekeeper_starts_for_its_own_test(tmp_path: Path) -> None:
    """The catalog runs only for the test that needs it, and the access log of the proxy goes to a step of its own."""
    script = f"""case "$*" in
*" logs --no-color versity") echo "versity-1 | line" ;;
*" followup lakekeeper-log") cat > "{tmp_path}/log-seen" ;;
esac"""
    result = run_just("spike-eu-cloud-run", "proxy", "versity:lakekeeper", env=proxy_env(tmp_path, docker=script))
    assert result.returncode == 0, result.stderr
    calls = after_setup(tmp_path)
    assert calls[:2] == ["up -d --wait lakekeeper", "followup lakekeeper"]
    assert sorted(calls[2:]) == ["followup lakekeeper-log", "logs --no-color versity"]
    assert log_of(tmp_path, "log-seen").splitlines() == ["versity-1 | line", "eu-cloud-spike: end of log"]


def test_outage_stops_one_service_at_a_time(tmp_path: Path) -> None:
    """Each service goes down and comes back while its test runs, and the test sees every mark."""
    result = run_followup(tmp_path, "outage", followup_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert after_setup(tmp_path) == [
        "followup outage-proxy",
        "kill versity",
        "up -d --no-deps --wait versity",
        "followup outage-iam",
        "kill versity-iam",
        "up -d --no-deps --wait versity-iam",
    ]
    assert log_of(tmp_path, "marks-seen") == 2 * "down-after down-before ready stop up-after up-before "
    assert not tofu_calls(tmp_path)


def test_failed_stop_measures_no_outage(tmp_path: Path) -> None:
    """The test gets no mark of a stop that did not happen, and the second service still has its turn."""
    env = followup_env(tmp_path, docker='case "$*" in *" kill versity") exit 1;; esac')
    assert run_followup(tmp_path, "outage", env).returncode == 1
    assert "down-after" not in log_of(tmp_path, "marks-seen").split("stop")[0]
    assert "kill versity-iam" in after_setup(tmp_path)


def test_failed_start_is_no_outage(tmp_path: Path) -> None:
    """When our own start fails, the test does not see a service that came back."""
    env = followup_env(tmp_path, docker='case "$*" in *" up -d --no-deps --wait versity") exit 1;; esac')
    assert run_followup(tmp_path, "outage", env).returncode == 1
    first, second = log_of(tmp_path, "marks-seen").split("up-before")[:2]
    assert "up-after" not in first
    assert "up-after" in second
    assert "kill versity-iam" in after_setup(tmp_path)


def test_throughput_samples_the_memory(tmp_path: Path) -> None:
    """While the test runs, each service gets lines with the time and its memory."""
    script = f"""case "$*" in
*" ps -q "*) echo "id-$(echo "$*" | sed 's/.* //')" ;;
"stats "*) echo "12MiB / 1GiB" ;;
*" followup throughput") while ! grep -q versity-iam "{tmp_path}/data/versity-memory.log"; do command -p sleep 0.05; done ;;
esac"""
    result = run_followup(tmp_path, "throughput", followup_env(tmp_path, docker=script))
    assert result.returncode == 0, result.stderr
    lines = log_of(tmp_path / "data", "versity-memory.log").splitlines()
    assert re.fullmatch(r"\d{10} versity 12MiB / 1GiB", lines[0])
    assert re.fullmatch(r"\d{10} versity-iam 12MiB / 1GiB", lines[1])


def test_rotation_changes_the_key_under_way(tmp_path: Path) -> None:
    """The proxy gets the new key after a direct check, and the old one is tried after its removal."""
    result = run_followup(tmp_path, "rotation", followup_env(tmp_path))
    assert result.returncode == 0, result.stderr
    calls = log_of(tmp_path, "keys").splitlines()
    first = calls.index("proxy-2-id run --rm -T proxy-runner followup key-ready")
    assert calls[first + 1 : first + 4] == [
        "proxy-2-id run --rm -T proxy-runner followup rotation",
        "proxy-2-id up -d --no-deps --wait versity",
        "proxy-1-id run --rm -T proxy-runner followup old-refused",
    ]
    assert log_of(tmp_path, "generations").splitlines() == ['["1","2"]', '["2"]']
    assert read_secrets(tmp_path)["EU_CLOUD_SPIKE_PROXY_GENERATIONS"] == "2"
    assert "proxy-2-secret" not in result.stdout + result.stderr


@pytest.mark.parametrize("failing", ["followup key-ready", "followup rotation", "up -d --no-deps --wait versity"])
def test_rotation_goes_back_after_an_error(failing: str, tmp_path: Path) -> None:
    """Before the removal of the old key, an error removes the new one again."""
    env = followup_env(tmp_path, docker=f'case "$*" in *"{failing}") exit 1;; esac')
    assert run_followup(tmp_path, "rotation", env).returncode == 1
    assert log_of(tmp_path, "generations").splitlines() == ['["1","2"]', '["1"]']
    assert read_secrets(tmp_path)["EU_CLOUD_SPIKE_PROXY_GENERATIONS"] == "1"
    assert compose_calls(tmp_path)[-1] == CLEAN_UP


def test_old_key_stays_until_the_proxy_works(tmp_path: Path) -> None:
    """A healthy proxy that cannot write yet is no reason to remove the old key."""
    env = followup_env(tmp_path)
    (tmp_path / "no-good").touch()
    assert run_followup(tmp_path, "rotation", env).returncode == 1
    assert log_of(tmp_path, "generations").splitlines() == ['["1","2"]', '["1"]']
    assert "remove-before" not in log_of(tmp_path, "marks-seen")


def test_interrupted_removal_is_finished(tmp_path: Path) -> None:
    """A signal during the removal of the old key applies the new generation again."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    waiting = tmp_path / "waiting"
    hang = f"""if [ "$TF_VAR_proxy_generations" = '["2"]' ] && [ ! -e "{waiting}" ]; then touch "{waiting}"; exec /bin/sleep 60; fi"""
    env = followup_env(tmp_path, tofu_apply=hang)
    # Fixed argv, no shell: every argument comes from this test module.
    with subprocess.Popen(  # noqa: S603
        [just, "--set", "spike_eu_cloud_data", str(tmp_path / "data"), "_spike-eu-cloud-proxy", "versity:rotation"],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        for _ in range(600):
            if waiting.exists():
                break
            time.sleep(0.1)
        assert waiting.exists()
        os.killpg(process.pid, signal.SIGINT)
        assert process.wait(timeout=30) != 0
    # The recipe itself can outlive just, so wait for its clean-up.
    for _ in range(300):
        if compose_calls(tmp_path)[-1] == CLEAN_UP:
            break
        time.sleep(0.1)
    assert log_of(tmp_path, "generations").splitlines() == ['["1","2"]', '["2"]', '["2"]']
    assert read_secrets(tmp_path)["EU_CLOUD_SPIKE_PROXY_GENERATIONS"] == "2"


@pytest.mark.parametrize(("broken", "kept"), [('["1","2"]', "1"), ('["2"]', "2")])
def test_rotation_after_a_failed_apply(broken: str, kept: str, tmp_path: Path) -> None:
    """A failed first apply goes back, and a failed removal goes on, because the old key can already be gone."""
    fail = f"""[ "$TF_VAR_proxy_generations" != '{broken}' ] || exit 1"""
    result = run_followup(tmp_path, "rotation", followup_env(tmp_path, tofu_apply=fail))
    assert result.returncode == 1
    assert read_secrets(tmp_path)["EU_CLOUD_SPIKE_PROXY_GENERATIONS"] == kept
    applied = log_of(tmp_path, "generations").splitlines()
    assert applied == (['["1","2"]', '["1"]'] if kept == "1" else ['["1","2"]', '["2"]', '["2"]', '["2"]'])
    assert ("storage apply" in result.stderr) == (kept == "2")


def test_rotation_starts_nothing_without_the_ranges(tmp_path: Path) -> None:
    """An apply without the address ranges must fail, so the generations stay as they are."""
    env = followup_env(tmp_path)
    write_secrets(tmp_path, SECRETS_FILE, **PROXY_LINES, EU_CLOUD_SPIKE_PROXY_GENERATIONS="1")
    result = run_followup(tmp_path, "rotation", env)
    assert result.returncode == 1
    assert "EU_CLOUD_SPIKE_ALLOWED_CIDRS" in result.stderr
    assert not tofu_calls(tmp_path)
    assert read_secrets(tmp_path)["EU_CLOUD_SPIKE_PROXY_GENERATIONS"] == "1"


def test_proxy_uses_the_active_generation(tmp_path: Path) -> None:
    """After a rotation the other tests go on with the key that is left."""
    env = followup_env(tmp_path)
    lines = {
        key.replace("PROXY_1", "PROXY_2"): value.replace("proxy-1", "proxy-2") for key, value in PROXY_LINES.items()
    }
    write_secrets(tmp_path, SECRETS_FILE, **lines, EU_CLOUD_SPIKE_PROXY_GENERATIONS="2")
    result = run_followup(tmp_path, "duckdb", env)
    assert result.returncode == 0, result.stderr
    assert {line.split()[0] for line in log_of(tmp_path, "keys").splitlines()} == {"proxy-2-id"}


def log_real_tool(home: Path, name: str) -> None:
    """Put a wrapper on PATH that logs the arguments of a real tool."""
    real = shutil.which(name)
    assert real
    write_stub(home, name, f'#!/bin/sh\nprintf \'{name} %s\\n\' "$*" >> "{home}/argv"\nexec {real} "$@"\n')


def test_secrets_go_through_put_only(tmp_path: Path) -> None:
    """No secret is an argument of any tool, and put replaces each key line, which shows as its sed call."""
    env = stub_env(tmp_path, tofu={"fail": "destroy"})
    for tool in ("sed", "jq"):
        log_real_tool(tmp_path, tool)
    write_secrets(
        tmp_path,
        SECRETS_FILE,
        EU_CLOUD_SPIKE_ALLOWED_CIDRS="192.0.2.10/32",
        EU_CLOUD_SPIKE_OWNER_SECRET_ACCESS_KEY="stale",  # noqa: S106
    )
    for root in ("storage", "access"):
        result = run_just("_spike-eu-cloud-tofu", root, "apply", env=env)
        assert result.returncode == 0, result.stderr
    applied = read_secrets(tmp_path)
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    # The failing destroy keeps the lines that it wrote from the state.
    assert destroy(tmp_path, env).returncode == 1
    lines = (config(tmp_path) / SECRETS_FILE).read_text().splitlines()
    kept = read_secrets(tmp_path)
    assert kept["EU_CLOUD_SPIKE_OWNER_SECRET_ACCESS_KEY"] == OWNER_SECRET
    assert len(lines) == len(kept)
    argv = log_of(tmp_path, "argv")
    assert {line.split()[0] for line in argv.splitlines()} >= {"curl", "tofu", "docker", "sed", "jq"}
    written = (applied.keys() | kept.keys()) - {"EU_CLOUD_SPIKE_ALLOWED_CIDRS"}
    assert not [key for key in written if f"/^{key}=/d" not in argv]
    issued = {value for name, value in applied.items() if name.endswith(("_ACCESS_KEY_ID", "_ACCESS_KEY", "_TOKEN"))}
    secrets = issued | {OWNER_KEY, OWNER_SECRET, "apply-secret", "admin-secret", "bearer-apply", "bearer-admin"}
    assert not [value for value in secrets if value in argv]


def test_first_apply_records_generation_one(tmp_path: Path) -> None:
    """Without a state and a line, the default generation goes to the secrets file."""
    env = stub_env(tmp_path)
    write_secrets(tmp_path, SECRETS_FILE, EU_CLOUD_SPIKE_ALLOWED_CIDRS="192.0.2.10/32")
    result = run_just("_spike-eu-cloud-tofu", "storage", "apply", env=env)
    assert result.returncode == 0, result.stderr
    assert read_secrets(tmp_path)["EU_CLOUD_SPIKE_PROXY_GENERATIONS"] == "1"
    assert json.loads(tofu_env(tmp_path, "apply")["TF_VAR_proxy_generations"]) == ["1"]


@pytest.mark.parametrize(
    ("lines", "missing"),
    [
        ({"EU_CLOUD_SPIKE_PROXY_GENERATIONS": "1"}, "EU_CLOUD_SPIKE_ALLOWED_CIDRS"),
        ({"EU_CLOUD_SPIKE_ALLOWED_CIDRS": "192.0.2.10/32"}, "EU_CLOUD_SPIKE_PROXY_GENERATIONS"),
    ],
)
def test_apply_never_resets_a_lost_value(lines: dict[str, str], missing: str, tmp_path: Path) -> None:
    """With resources in the state, a lost line stops the apply, because a default would reset it."""
    env = stub_env(tmp_path)
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    write_secrets(tmp_path, SECRETS_FILE, **lines)
    result = run_just("_spike-eu-cloud-tofu", "storage", "apply", env=env)
    assert result.returncode == 1
    assert missing in result.stderr
    assert not tofu_calls(tmp_path)


def test_apply_refuses_an_unrecorded_value(tmp_path: Path) -> None:
    """A -var for a recorded value would be gone at the next apply, so the recipe refuses it."""
    env = stub_env(tmp_path)
    result = run_just("_spike-eu-cloud-tofu", "storage", "apply", "-var", 'proxy_generations=["2"]', env=env)
    assert result.returncode == 1
    assert "EU_CLOUD_SPIKE_PROXY_GENERATIONS" in result.stderr
    assert not tofu_calls(tmp_path)


def test_access_uses_the_admin_account(tmp_path: Path) -> None:
    """Root access runs as the admin, for the apply account of dev, and keeps the checked project."""
    env = stub_env(tmp_path)
    result = run_just("_spike-eu-cloud-tofu", "access", "apply", env=env)
    assert result.returncode == 0, result.stderr
    sent = tofu_env(tmp_path, "apply")
    assert sent["OVH_CLIENT_ID"] == ADMIN_CLIENT
    assert sent["TF_VAR_apply_client_id"] == APPLY_CLIENT
    assert sent["TF_VAR_service_name"] == PROJECT
    assert read_secrets(tmp_path) == {
        "EU_CLOUD_SPIKE_OKMS_ID": "okms-1",
        "EU_CLOUD_SPIKE_OKMS_REST_ENDPOINT": "https://okms.example.com",
        "EU_CLOUD_SPIKE_OKMS_KEY_ID": "key-1",
        "EU_CLOUD_SPIKE_ESO_OKMS_TOKEN": "token-1",
    }
    assert "token-1" not in result.stdout + result.stderr


def marker(home: Path) -> Path:
    """Return the file that says that an apply of root access ran."""
    return config(home) / "eu-cloud-spike" / "access-apply-ran"


@pytest.mark.parametrize("end", ["exit 0", "exit 1", "kill -9 $$"], ids=["success", "failure", "killed"])
def test_every_access_apply_is_marked(end: str, tmp_path: Path) -> None:
    """The order of a domain can succeed at OVHcloud while the state stays empty, so the marker comes before tofu."""
    env = stub_env(tmp_path)
    write_state(tmp_path, "access", [])
    seen = tmp_path / "marker-seen"
    apply = f"[ ! -e '{marker(tmp_path)}' ] || touch '{seen}'\n{end}"
    write_stub(tmp_path, "tofu", f'#!/bin/sh\n[ "$1" = apply ] || exit 0\n{apply}\n')
    run_just("_spike-eu-cloud-tofu", "access", "apply", env=env)
    assert seen.exists()
    assert marker(tmp_path).exists()


@pytest.mark.parametrize(("root", "command"), [("access", "plan"), ("access", "destroy"), ("storage", "apply")])
def test_no_other_command_is_marked(root: str, command: str, tmp_path: Path) -> None:
    """Only an apply of root access can make a resource that the account lists show."""
    env = stub_env(tmp_path)
    write_secrets(tmp_path, SECRETS_FILE, EU_CLOUD_SPIKE_ALLOWED_CIDRS="192.0.2.10/32")
    assert run_just("_spike-eu-cloud-tofu", root, command, env=env).returncode == 0
    assert not marker(tmp_path).exists()


def test_destroy_keeps_the_marker(tmp_path: Path) -> None:
    """A destroy with an empty state does not prove that a failed order left nothing."""
    env = stub_env(tmp_path, fail={"/okms/resource": 403}, tofu={"fail": "access apply"})
    assert run_just("_spike-eu-cloud-tofu", "access", "apply", env=env).returncode != 0
    assert run_just("_spike-eu-cloud-tofu", "access", "destroy", env=env).returncode == 0
    assert run_just("_spike-eu-cloud-leftovers", env=env).returncode == 1


def test_access_destroy_forgets_the_domain(tmp_path: Path) -> None:
    """After a destroy of access no run can use the ID of the removed domain, and the storage lines stay."""
    env = stub_env(tmp_path)
    write_secrets(
        tmp_path,
        SECRETS_FILE,
        EU_CLOUD_SPIKE_OKMS_ID="x",
        EU_CLOUD_SPIKE_OKMS_KEY_ID="x",
        EU_CLOUD_SPIKE_ESO_OKMS_TOKEN="x",  # noqa: S106
        EU_CLOUD_SPIKE_DATA_BUCKET=DATA_BUCKET,
    )
    result = run_just("_spike-eu-cloud-tofu", "access", "destroy", env=env)
    assert result.returncode == 0, result.stderr
    assert read_secrets(tmp_path) == {"EU_CLOUD_SPIKE_DATA_BUCKET": DATA_BUCKET}


@pytest.mark.parametrize("command", ["init", "apply"])
def test_failing_tofu_fails_the_recipe(command: str, tmp_path: Path) -> None:
    """The pipe through redact keeps the exit code, and a failed apply writes no key lines."""
    env = stub_env(tmp_path, tofu={"fail": command})
    write_secrets(tmp_path, SECRETS_FILE, EU_CLOUD_SPIKE_ALLOWED_CIDRS="192.0.2.10/32")
    result = run_just("_spike-eu-cloud-tofu", "storage", "apply", env=env)
    assert result.returncode == 1
    assert "EU_CLOUD_SPIKE_OWNER_ACCESS_KEY_ID" not in read_secrets(tmp_path)


def test_failed_output_fails_the_apply(tmp_path: Path) -> None:
    """An apply without outputs is an error, and no empty key lines."""
    env = stub_env(tmp_path, tofu={"output": {}})
    write_secrets(tmp_path, SECRETS_FILE, EU_CLOUD_SPIKE_ALLOWED_CIDRS="192.0.2.10/32")
    result = run_just("_spike-eu-cloud-tofu", "storage", "apply", env=env)
    assert result.returncode != 0
    assert "EU_CLOUD_SPIKE_OWNER_ACCESS_KEY_ID" not in read_secrets(tmp_path)


def test_tofu_output_is_redacted(tmp_path: Path) -> None:
    """No project ID, key, client, address, account or email of tofu reaches the terminal."""
    env = stub_env(tmp_path)
    write_secrets(tmp_path, SECRETS_FILE, EU_CLOUD_SPIKE_ALLOWED_CIDRS="192.0.2.10/32")
    result = run_just("_spike-eu-cloud-tofu", "storage", "apply", env=env)
    printed = result.stdout + result.stderr
    assert "<key>" in printed
    assert not [value for value in HIDDEN if value in printed]


def test_one_recipe_calls_tofu() -> None:
    """Only _spike-eu-cloud-tofu calls tofu itself, so no other recipe can skip redact."""
    called = re.compile(r"(?<![\w-])tofu (?:init|apply|destroy|output|state|show|plan)\b")
    assert called.search(shown("_spike-eu-cloud-tofu"))
    for recipe in (
        "spike-eu-cloud-budget",
        "spike-eu-cloud-run",
        "_spike-eu-cloud-storage",
        "spike-eu-cloud-destroy",
        "_spike-eu-cloud-leftovers",
        "_spike-eu-cloud-paris-down",
    ):
        assert not called.search(shown(recipe)), recipe


# ─── Destroy ─────────────────────────────────────────────────────────────────


def test_destroy_works_without_state(tmp_path: Path) -> None:
    """A second destroy with an empty state and no key lines exits 0."""
    env = stub_env(tmp_path)
    for _ in range(2):
        result = run_just("spike-eu-cloud-destroy", env=env)
        assert result.returncode == 0, result.stderr
        assert "no leftovers" in result.stdout
    assert not tofu_calls(tmp_path)


def test_destroy_skips_an_absent_compose_file(tmp_path: Path) -> None:
    """Without buckets the absent runner is no problem."""
    env = stub_env(tmp_path)
    assert destroy(tmp_path, env, runner=False).returncode == 0
    assert not log_of(tmp_path, "docker-calls")


def test_destroy_fails_without_a_runner(tmp_path: Path) -> None:
    """Buckets in the state and no runner is an error, before any tofu call."""
    env = stub_env(tmp_path)
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    result = destroy(tmp_path, env, runner=False)
    assert result.returncode == 1
    assert "runner" in result.stderr
    assert not tofu_calls(tmp_path)


def test_destroy_empties_the_buckets_first(tmp_path: Path) -> None:
    """After a failed apply without key lines, the runner gets the owner key and the buckets from the state."""
    env = stub_env(tmp_path)
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    write_state(tmp_path, "access", [{"mode": "managed", "type": "ovh_okms", "name": "this", "instances": [{}]}])
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr
    log = log_of(tmp_path, "docker-calls")
    calls = [line for line in log.splitlines() if line.startswith("docker ")]
    assert [call.split("runner ")[-1].split(" --profile")[-1] for call in calls] == [
        " * down -v --remove-orphans",
        "storage logging-off",
        "storage empty",
    ]
    assert all("-p srdp-eu-cloud-spike" in call for call in calls)
    emptied = log.split("runner storage empty")[1]
    assert f"  EU_CLOUD_SPIKE_DATA_BUCKET={DATA_BUCKET}\n" in emptied
    assert "EU_CLOUD_SPIKE_PROXY_BUCKET" not in emptied
    assert f"  EU_CLOUD_SPIKE_OWNER_ACCESS_KEY_ID={OWNER_KEY}\n" in emptied
    assert f"  EU_CLOUD_SPIKE_OWNER_SECRET_ACCESS_KEY={OWNER_SECRET}\n" in emptied
    assert "  EU_CLOUD_SPIKE_S3_ENDPOINT=https://s3.rbx.io.cloud.ovh.net\n" in emptied
    assert tofu_calls(tmp_path) == ["storage init", "storage destroy", "access init", "access destroy"]
    assert not [value for value in HIDDEN if value in result.stdout + result.stderr]


def test_destroy_refuses_a_foreign_bucket(tmp_path: Path) -> None:
    """A bucket without the prefix of the spike is never emptied, also not when the state names it."""
    env = stub_env(tmp_path)
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET, "platform-dev-lake"))
    result = destroy(tmp_path, env)
    assert result.returncode == 1
    assert "refuse: bucket platform-dev-lake" in result.stderr
    assert "storage empty" not in log_of(tmp_path, "docker-calls")
    assert not tofu_calls(tmp_path)


def test_destroy_ignores_a_foreign_compose_project(tmp_path: Path) -> None:
    """COMPOSE_PROJECT_NAME of the caller does not point down -v at another stack."""
    env = stub_env(tmp_path) | {"COMPOSE_PROJECT_NAME": "srdp"}
    destroy(tmp_path, env)
    assert "compose -p srdp-eu-cloud-spike " in log_of(tmp_path, "docker-calls")


def test_destroy_ignores_a_bucket_of_the_caller(tmp_path: Path) -> None:
    """Compose prefers the environment over the file, so a bucket variable of the caller must not reach it."""
    env = stub_env(tmp_path) | {"EU_CLOUD_SPIKE_DATA_BUCKET": "platform-eu-cloud-spike-other"}
    write_stub(tmp_path, "docker", f'#!/bin/sh\nenv | grep EU_CLOUD_SPIKE_ >> "{tmp_path}/docker-env"\nexit 0\n')
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert not log_of(tmp_path, "docker-env")


# tofu wraps a diagnostic at 78 columns, and each line can start with a bar.
WRAPPED_MESSAGE = (
    "\u2577\n"
    "\u2502 Error: Error waiting for bucket to be deleted\n"
    "\u2502 the bucket cannot be deleted right now, because the bucket is not\n"
    "\u2502 empty\n"
    "\u2575"
)


@pytest.mark.parametrize(
    "message",
    ["Error: Error calling Delete /v2/bucket: BucketNotEmpty", WRAPPED_MESSAGE, "The bucket is not\nempty"],
    ids=["code", "wrapped", "plain-wrapped"],
)
def test_destroy_retries_a_full_bucket(message: str, tmp_path: Path) -> None:
    """Logs arrive late, so a full bucket is emptied again after five minutes, also when tofu wraps the message."""
    env = stub_env(tmp_path, tofu={"full_rounds": 2, "full_message": message})
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert log_of(tmp_path, "sleeps").split() == ["300", "300"]
    assert log_of(tmp_path, "docker-calls").count("storage empty") == 3


def test_destroy_asks_for_plain_output(tmp_path: Path) -> None:
    """A colour code inside the message could hide the reason of the failure."""
    env = stub_env(tmp_path)
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    assert destroy(tmp_path, env).returncode == 0
    calls = [json.loads(line)["args"] for line in log_of(tmp_path, "tofu-calls").splitlines()]
    assert ["-no-color" in args for args in calls if args[0] == "destroy"] == [True]


def test_destroy_finishes_a_partial_destroy(tmp_path: Path) -> None:
    """With only the owner key left in the state, one tofu destroy runs and the runner does not."""
    env = stub_env(tmp_path)
    write_state(tmp_path, "storage", storage_state())
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert tofu_calls(tmp_path) == ["storage init", "storage destroy"]
    calls = [line for line in log_of(tmp_path, "docker-calls").splitlines() if line.startswith("docker ")]
    assert [call.split(" --profile ")[-1] for call in calls] == ["* down -v --remove-orphans"]


def test_destroy_stops_after_ninety_minutes(tmp_path: Path) -> None:
    """A bucket that never stays empty ends in exit 1, and the key lines stay for the next run."""
    env = stub_env(tmp_path, tofu={"full_rounds": 1000})
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    result = destroy(tmp_path, env)
    assert result.returncode == 1
    assert "90 minutes" in result.stderr
    assert log_of(tmp_path, "sleeps").split() == ["300"] * 18
    assert read_secrets(tmp_path)["EU_CLOUD_SPIKE_OWNER_ACCESS_KEY_ID"] == OWNER_KEY


def test_destroy_stops_on_another_error(tmp_path: Path) -> None:
    """Any other tofu error is final: no retry, no removed key lines and no success."""
    env = stub_env(tmp_path, tofu={"fail": "destroy"})
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    result = destroy(tmp_path, env)
    assert result.returncode == 1
    assert not log_of(tmp_path, "sleeps")
    assert "EU_CLOUD_SPIKE_OWNER_ACCESS_KEY_ID" in read_secrets(tmp_path)
    assert "no leftovers" not in result.stdout


def test_destroy_fails_when_emptying_fails(tmp_path: Path) -> None:
    """A failed runner stops the recipe before tofu destroy."""
    env = stub_env(tmp_path, docker_rc=1)
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    result = destroy(tmp_path, env)
    assert result.returncode == 1
    assert not tofu_calls(tmp_path)


def test_destroy_reports_a_failed_compose_down(tmp_path: Path) -> None:
    """The cloud goes first: the teardown runs on, and the recipe still ends in exit 1."""
    env = stub_env(tmp_path, docker_rc=1)
    write_state(tmp_path, "access", [{"mode": "managed", "type": "ovh_okms", "name": "this", "instances": [{}]}])
    result = destroy(tmp_path, env)
    assert result.returncode == 1
    assert "docker compose down failed" in result.stderr
    assert "access destroy" in tofu_calls(tmp_path)


def test_destroy_fails_on_an_unreadable_state(tmp_path: Path) -> None:
    """A state file that is no JSON is an error, and no empty state."""
    env = stub_env(tmp_path)
    (config(tmp_path) / "ovhcloud-eu-cloud-spike-storage.tfstate").write_text("{broken")
    result = destroy(tmp_path, env)
    assert result.returncode == 1
    assert "no leftovers" not in result.stdout


def test_destroy_removes_only_key_lines(tmp_path: Path) -> None:
    """After destroy no line of the spike is left, and another line stays."""
    env = stub_env(tmp_path)
    write_secrets(
        tmp_path,
        SECRETS_FILE,
        EU_CLOUD_SPIKE_OWNER_ACCESS_KEY_ID="x",
        EU_CLOUD_SPIKE_PROXY_GENERATIONS="1,2",
        EU_CLOUD_SPIKE_ALLOWED_CIDRS="192.0.2.10/32",
        UNRELATED_KEY="u",
    )
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert read_secrets(tmp_path) == {"UNRELATED_KEY": "u"}
    assert not list(config(tmp_path).glob("*.bak"))


# ─── Paris ───────────────────────────────────────────────────────────────────

PARIS_LINES = {
    "EU_CLOUD_SPIKE_CLIENT_CIDR": "192.0.2.10/32",
    "EU_CLOUD_SPIKE_OKMS_ID": "okms-1",
    "EU_CLOUD_SPIKE_SECRET_GENERATION": "2",
}
NETWORK: dict[str, object] = {
    "mode": "managed",
    "type": "ovh_cloud_network_private_vrack",
    "name": "this",
    "instances": [{}],
}
CLUSTER: dict[str, object] = {
    "mode": "managed",
    "type": "ovh_cloud_project_kube",
    "name": "this",
    "instances": [{"attributes": {"kubeconfig": KUBECONFIG}}],
}
EXPIRY: dict[str, object] = {
    "mode": "managed",
    "type": "ovh_okms_secret",
    "name": "expiry",
    "instances": [{"index_key": 0}],
}
DOMAIN: dict[str, object] = {"mode": "managed", "type": "ovh_okms", "name": "this", "instances": [{}]}
# Records its process ID, ignores SIGALRM as kubectl does, and leaves a file when nothing stops it for ten seconds.
HANG = (
    'echo $$ >> "$HOME/hanging"; '
    """exec perl -e '$SIG{ALRM} = "IGNORE"; sleep 10; open F, ">", "$ENV{HOME}/not-stopped"'"""
)


def write_cluster(
    home: Path, *, ready: str = ":", list_pvs: str = ":", delete_pvc: str = 'touch "$HOME/pvc-deleted"'
) -> None:
    """Write a kubectl stub. Each argument is the shell command for one kind of call."""
    text = KUBECTL_STUB.format(home=home, ready=ready, list_pvs=list_pvs, delete_pvc=delete_pvc)
    write_stub(home, "kubectl", text)


def kubeconfig_file(home: Path) -> Path:
    """Return the path of the kubeconfig of the spike."""
    return config(home) / "eu-cloud-spike" / "kubeconfig"


def recorded_volumes(home: Path) -> str:
    """Return the recorded volume IDs, or nothing without the file."""
    return log_of(config(home) / "eu-cloud-spike", "pv-volumes.txt")


def test_paris_apply_writes_its_lines(tmp_path: Path) -> None:
    """The kubeconfig goes to a private file and never to the terminal, and the other outputs become key lines."""
    env = stub_env(tmp_path)
    write_secrets(tmp_path, SECRETS_FILE, **PARIS_LINES)
    result = run_just("_spike-eu-cloud-tofu", "paris", "apply", "-auto-approve", env=env)
    assert result.returncode == 0, result.stderr
    assert read_secrets(tmp_path) == PARIS_LINES | {
        "EU_CLOUD_SPIKE_PARIS_KUBE_ID": "kube-1",
        "EU_CLOUD_SPIKE_PARIS_GATEWAY_IP": "203.0.113.61",
        "EU_CLOUD_SPIKE_PARIS_DATABASE_ID": "database-1",
        "EU_CLOUD_SPIKE_PARIS_SECRET_PATH": "platform-eu-cloud-spike/expiry",
    }
    assert kubeconfig_file(tmp_path).read_text().strip() == KUBECONFIG.strip()
    assert kubeconfig_file(tmp_path).stat().st_mode & 0o777 == SECRET_FILE_MODE
    assert "kubeconfig-secret" not in result.stdout + result.stderr
    sent = tofu_env(tmp_path, "apply")
    assert sent["TF_VAR_client_cidr"] == "192.0.2.10/32"
    assert sent["TF_VAR_okms_id"] == "okms-1"
    assert sent["TF_VAR_secret_generation"] == "2"  # noqa: S105
    assert sent["OVH_CLIENT_ID"] == APPLY_CLIENT


def test_paris_never_uses_the_dev_domain(tmp_path: Path) -> None:
    """Without a domain of the spike the first apply has no okms_id, although the file of dev sets one."""
    outputs = {"paris": PARIS_OUTPUT | {"secret_path": {"value": None}}}
    env = stub_env(tmp_path, tofu={"output": outputs})
    write_secrets(
        tmp_path,
        SECRETS_FILE,
        EU_CLOUD_SPIKE_CLIENT_CIDR="192.0.2.10/32",
        EU_CLOUD_SPIKE_PARIS_SECRET_PATH="old",  # noqa: S106
    )
    result = run_just("_spike-eu-cloud-tofu", "paris", "apply", env=env)
    assert result.returncode == 0, result.stderr
    assert tofu_env(tmp_path, "apply")["TF_VAR_okms_id"] is None
    assert read_secrets(tmp_path)["EU_CLOUD_SPIKE_SECRET_GENERATION"] == "0"  # noqa: S105
    assert "EU_CLOUD_SPIKE_PARIS_SECRET_PATH" not in read_secrets(tmp_path)


@pytest.mark.parametrize("missing", sorted(PARIS_LINES))
def test_paris_apply_never_resets_a_lost_value(missing: str, tmp_path: Path) -> None:
    """With a secret in the state, each lost line stops the apply."""
    env = stub_env(tmp_path)
    write_state(tmp_path, "paris", [CLUSTER, EXPIRY])
    write_secrets(tmp_path, SECRETS_FILE, **{key: value for key, value in PARIS_LINES.items() if key != missing})
    result = run_just("_spike-eu-cloud-tofu", "paris", "apply", env=env)
    assert result.returncode == 1
    assert missing in result.stderr
    assert not tofu_calls(tmp_path)


@pytest.mark.parametrize("name", ["client_cidr", "okms_id", "secret_generation"])
def test_paris_apply_refuses_a_var(name: str, tmp_path: Path) -> None:
    """A -var is gone at the next apply, so the recipe refuses it."""
    env = stub_env(tmp_path)
    write_secrets(tmp_path, SECRETS_FILE, **PARIS_LINES)
    result = run_just("_spike-eu-cloud-tofu", "paris", "apply", "-var", f"{name}=1", env=env)
    assert result.returncode == 1
    assert "refuse" in result.stderr
    assert not tofu_calls(tmp_path)


def test_paris_volumes_go_before_the_cluster(tmp_path: Path) -> None:
    """The volumes are recorded, their PVCs deleted, and only then the cluster goes, all through the own kubeconfig."""
    env = stub_env(tmp_path)
    env["KUBECONFIG"] = str(tmp_path / "dev-kubeconfig")
    write_cluster(tmp_path)
    write_state(tmp_path, "paris", [NETWORK, CLUSTER])
    result = run_just("_spike-eu-cloud-paris-down", env=env)
    assert result.returncode == 0, result.stderr
    argv = log_of(tmp_path, "argv")
    steps = [" get pv ", " delete pvc --all -n spike ", " delete namespace spike ", "tofu ['destroy'"]
    places = [argv.index(step) for step in steps]
    assert places == sorted(places)
    assert argv.rindex(" get pv ") < places[-1]
    calls = log_of(tmp_path, "kubectl-calls").splitlines()
    assert all(call.startswith(f"kubectl --kubeconfig {kubeconfig_file(tmp_path)} ") for call in calls)
    assert log_of(tmp_path, "kubeconfig-seen").strip() == KUBECONFIG.strip()
    assert (tmp_path / "kubeconfig-seen").stat().st_mode & 0o777 == SECRET_FILE_MODE
    assert recorded_volumes(tmp_path) == "vol-7\n"
    assert not kubeconfig_file(tmp_path).exists()


def test_destroy_keeps_the_ids_of_a_left_volume(tmp_path: Path) -> None:
    """The file with volume IDs stays while the leftover check still finds one of them, and goes after a clean run."""
    env = stub_env(tmp_path, volumes=[{"id": "vol-7", "name": "renamed", "region": "RBX-A"}])
    write_cluster(tmp_path)
    write_state(tmp_path, "paris", [CLUSTER])
    result = destroy(tmp_path, env)
    assert result.returncode == 1
    assert "vol-7" in result.stderr
    assert recorded_volumes(tmp_path) == "vol-7\n"
    env = stub_env(tmp_path)
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert not (config(tmp_path) / "eu-cloud-spike" / "pv-volumes.txt").exists()
    assert tofu_calls(tmp_path).count("paris destroy") == 1


def test_destroy_goes_on_without_the_cluster_api(tmp_path: Path) -> None:
    """A cluster that does not answer is destroyed, and nothing is deleted inside it."""
    env = stub_env(tmp_path)
    write_cluster(tmp_path, ready="exit 1")
    write_state(tmp_path, "paris", [CLUSTER])
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert "paris destroy" in tofu_calls(tmp_path)
    assert "delete" not in log_of(tmp_path, "kubectl-calls")


@pytest.mark.parametrize(
    ("hanging", "code"), [("ready", 0), ("list_pvs", 1), ("delete_pvc", 1)], ids=["ready", "list", "delete"]
)
def test_paris_stops_a_hanging_kubectl(hanging: str, code: int, tmp_path: Path) -> None:
    """Every kubectl call has a limit, and tofu destroy still runs. Volumes that may still be there end in exit 1."""
    env = stub_env(tmp_path)
    write_cluster(tmp_path, **{hanging: HANG})
    write_state(tmp_path, "paris", [CLUSTER])
    # The real _limit, with one second in place of the number of the recipe.
    limit = run_just("--evaluate", "_limit").stdout
    short = tmp_path / "short-limit"
    short.write_text(f'shift\nexec {limit} 1 "$@"\n')
    result = run_just("--set", "_limit", f"sh '{short}'", "_spike-eu-cloud-paris-down", env=env)
    assert result.returncode == code, result.stderr
    pids = log_of(tmp_path, "hanging").split()
    assert pids
    assert not (tmp_path / "not-stopped").exists()
    assert not [pid for pid in pids if Path(f"/proc/{pid}").exists()]
    assert "paris destroy" in tofu_calls(tmp_path)


def test_destroy_after_a_half_failed_apply(tmp_path: Path) -> None:
    """Without a cluster in the state no kubectl runs, also not with an old kubeconfig or without key lines."""
    env = stub_env(tmp_path)
    write_cluster(tmp_path)
    write_state(tmp_path, "paris", [NETWORK])
    kubeconfig_file(tmp_path).parent.mkdir()
    kubeconfig_file(tmp_path).write_text("old")
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert not log_of(tmp_path, "kubectl-calls")
    assert tofu_calls(tmp_path) == ["paris init", "paris destroy"]
    assert tofu_env(tmp_path, "destroy")["TF_VAR_okms_id"] is None
    assert not kubeconfig_file(tmp_path).exists()


@pytest.mark.parametrize("cause", ["tofu", "volumes", "state"])
def test_failed_paris_stops_no_other_root(cause: str, tmp_path: Path) -> None:
    """The other roots are destroyed after each kind of failure, and the recipe ends in exit 1."""
    env = stub_env(tmp_path, tofu={"fail": "paris destroy" if cause == "tofu" else ""})
    write_cluster(tmp_path, delete_pvc=":" if cause == "volumes" else 'touch "$HOME/pvc-deleted"')
    write_state(tmp_path, "paris", [CLUSTER])
    if cause == "state":
        (config(tmp_path) / "ovhcloud-eu-cloud-spike-paris.tfstate").write_text("{broken")
    write_state(tmp_path, "storage", storage_state(DATA_BUCKET))
    write_state(tmp_path, "access", [DOMAIN])
    result = destroy(tmp_path, env)
    assert result.returncode == 1
    assert "teardown of Paris failed" in result.stderr
    assert {"storage destroy", "access destroy"} <= set(tofu_calls(tmp_path))
    assert ("paris destroy" in tofu_calls(tmp_path)) == (cause != "state")


@pytest.mark.parametrize("paris_fails", [True, False])
def test_failed_leftover_check_gives_the_advice(paris_fails: bool, tmp_path: Path) -> None:  # noqa: FBT001
    """The advice to run again also comes when the leftover check fails, with the failure of Paris when there is one."""
    env = stub_env(
        tmp_path, instances=["platform-eu-cloud-spike-node"], tofu={"fail": "paris destroy" if paris_fails else ""}
    )
    write_cluster(tmp_path)
    write_state(tmp_path, "paris", [CLUSTER])
    result = destroy(tmp_path, env)
    assert result.returncode == 1
    assert "platform-eu-cloud-spike-node" in result.stderr
    assert "the leftover check failed (rc 1), run this recipe again" in result.stderr
    assert ("the teardown of Paris failed (rc 1), run this recipe again" in result.stderr) is paris_fails


def test_paris_forgets_the_secret_of_a_gone_domain(tmp_path: Path) -> None:
    """After a failed teardown the domain is gone, and its secret must not block the next destroy of Paris."""
    env = stub_env(tmp_path, tofu={"fail": "paris destroy"})
    write_cluster(tmp_path)
    write_state(tmp_path, "paris", [CLUSTER, EXPIRY])
    write_state(tmp_path, "access", [DOMAIN])
    assert destroy(tmp_path, env).returncode == 1
    assert "paris state" not in tofu_calls(tmp_path)
    (tmp_path / "tofu-calls").unlink()
    env = stub_env(tmp_path)
    write_cluster(tmp_path)
    result = destroy(tmp_path, env)
    assert result.returncode == 0, result.stderr
    assert tofu_calls(tmp_path) == ["paris init", "paris state", "paris init", "paris destroy"]


# ─── Leftovers ───────────────────────────────────────────────────────────────


def test_destroy_fails_on_leftovers(tmp_path: Path) -> None:
    """An instance of the spike is reported, and one of dev is not."""
    env = stub_env(tmp_path, instances=["platform-eu-cloud-spike-node"])
    result = run_just("spike-eu-cloud-destroy", env=env)
    assert result.returncode == 1
    assert "platform-eu-cloud-spike-node" in result.stderr
    assert "platform-dev" not in result.stderr


def test_leftovers_find_a_csi_volume(tmp_path: Path) -> None:
    """MKS names a PVC volume without the prefix of the spike."""
    name = "ovh-managed-kubernetes-abc123-pvc-0f1e2d3c"
    env = stub_env(tmp_path, volumes=[{"id": "v1", "name": name, "region": "EU-WEST-PAR"}])
    result = run_just("spike-eu-cloud-destroy", env=env)
    assert result.returncode == 1
    assert name in result.stderr
    assert "vol-dev" not in result.stderr


def test_leftovers_find_a_recorded_volume(tmp_path: Path) -> None:
    """A volume ID of pv-volumes.txt counts, whatever its name and region are."""
    env = stub_env(tmp_path, volumes=[{"id": "vol-7", "name": "renamed", "region": "RBX-A"}])
    recorded = config(tmp_path) / "eu-cloud-spike" / "pv-volumes.txt"
    recorded.parent.mkdir()
    recorded.write_text("vol-7\n")
    result = run_just("_spike-eu-cloud-leftovers", env=env)
    assert result.returncode == 1
    assert "vol-7" in result.stderr


SPIKE_NAME = "platform-eu-cloud-spike-x"
SPIKE_V2 = {"currentState": {"name": SPIKE_NAME}, "targetSpec": {"name": SPIKE_NAME}}
DEV_V2 = {"currentState": {"name": "platform-dev"}, "targetSpec": {"name": "platform-dev"}}
PARIS_SPEC = {"location": {"region": "EU-WEST-PAR"}}
DEV_LB = {"id": "lb-dev", "currentState": {"name": "platform-dev", "location": {"region": "RBX-A"}}}
DEV_OKMS = {"id": "okms-dev", "iam": {"displayName": "platform-dev"}}


# Each v2 list has the leftover on its second page.
@pytest.mark.parametrize(
    ("version", "resources"),
    [
        ("v1", {"/kube": ["k1"], "/kube/k1": {"id": "k1", "name": SPIKE_NAME}}),
        ("v1", {"/database/service": ["d1"], "/database/service/d1": {"id": "d1", "description": SPIKE_NAME}}),
        ("v1", {"/user": [{"id": 2, "description": SPIKE_NAME}]}),
        ("v1", {"/me/identity/user": [SPIKE_NAME]}),
        ("v1", {"/me/identity/group": [SPIKE_NAME]}),
        ("v2", {"/network": [DEV_V2, SPIKE_V2]}),
        ("v2", {"/gateway": [DEV_V2, SPIKE_V2]}),
        ("v2", {"/storage/object/bucket": [DEV_V2, SPIKE_V2]}),
        ("v2", {"/loadbalancer": [DEV_LB, {"id": SPIKE_NAME, "currentState": None, "targetSpec": PARIS_SPEC}]}),
        ("v2", {"/publicIp/floating": [DEV_LB, {"id": "192.0.2.1", "currentState": {"id": SPIKE_NAME} | PARIS_SPEC}]}),
        ("v2", {"/okms/resource": [DEV_OKMS, {"id": "o1", "iam": {"displayName": SPIKE_NAME}}]}),
        ("v2", {"/iam/policy": [{"id": "p0", "name": "platform-dev-apply"}, {"id": "p1", "name": SPIKE_NAME}]}),
    ],
    ids=[
        "kube",
        "database",
        "user",
        "identity-user",
        "identity-group",
        "network",
        "gateway",
        "bucket",
        "load-balancer",
        "floating-ip",
        "okms",
        "policy",
    ],
)
def test_leftovers_cover_every_kind(version: str, resources: dict[str, object], tmp_path: Path) -> None:
    """Each kind of resource with the prefix is reported by name."""
    env = stub_env(tmp_path, v1=resources) if version == "v1" else stub_env(tmp_path, v2=resources)
    result = run_just("_spike-eu-cloud-leftovers", env=env)
    assert result.returncode == 1
    assert SPIKE_NAME in result.stderr


PROJECT_V1 = f"/cloud/project/{PROJECT}"
PROJECT_V2 = f"/publicCloud/project/{PROJECT}"


@pytest.mark.parametrize(
    "path",
    [
        *(
            f"{PROJECT_V1}/{name}"
            for name in ("instance", "kube", "kube/kube-dev", "database/service", "volume", "user")
        ),
        f"{PROJECT_V1}/database/service/db-dev",
        *(
            f"{PROJECT_V2}/{name}"
            for name in ("network", "gateway", "storage/object/bucket", "loadbalancer", "publicIp/floating")
        ),
    ],
)
def test_failed_read_is_no_empty_list(path: str, tmp_path: Path) -> None:
    """A failed API call is exit 1, without the message that nothing is left and without the project ID."""
    result = run_just("_spike-eu-cloud-leftovers", env=stub_env(tmp_path, fail={path: 500}))
    assert result.returncode == 1
    assert "no leftovers" not in result.stdout
    assert "cannot read" in result.stderr
    assert PROJECT not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "answer", [{}, {"message": "odd"}, "", EMPTY_BODY], ids=["empty-object", "object", "text", "no-body"]
)
@pytest.mark.parametrize("path", ["/instance", "/user", "/kube", "/database/service", "/volume"])
def test_odd_answer_is_no_empty_list(path: str, answer: object, tmp_path: Path) -> None:
    """An answer of the project that is no list is an error, also with HTTP 200."""
    result = run_just("_spike-eu-cloud-leftovers", env=stub_env(tmp_path, v1={path: answer}))
    assert result.returncode == 1
    assert "no leftovers" not in result.stdout
    assert f"cannot read {path[1:]}" in result.stderr


@pytest.mark.parametrize("answer", [{}, {"id": "x", "name": "", "description": ""}, [], EMPTY_BODY], ids=repr)
@pytest.mark.parametrize("path", ["/kube/kube-dev", "/database/service/db-dev"])
def test_detail_needs_its_name(path: str, answer: object, tmp_path: Path) -> None:
    """A cluster or database without a name can be the one of the spike."""
    result = run_just("_spike-eu-cloud-leftovers", env=stub_env(tmp_path, v1={path: answer}))
    assert result.returncode == 1
    assert "no leftovers" not in result.stdout
    assert f"cannot read {path[1:]}" in result.stderr


def test_leftovers_need_a_region(tmp_path: Path) -> None:
    """A load balancer without a region can stand in Paris, so the list is not reliable."""
    env = stub_env(tmp_path, v2={"/loadbalancer": [{"id": "lb-1", "currentState": None, "targetSpec": None}]})
    result = run_just("_spike-eu-cloud-leftovers", env=env)
    assert result.returncode != 0
    assert "no leftovers" not in result.stdout


ACCOUNT_LISTS = [
    ("/okms/resource", "OKMS domains"),
    ("/iam/policy", "IAM policies"),
    ("/me/identity/user", "local users"),
    ("/me/identity/group", "local groups"),
]
UNREADABLE = [
    *(({"fail": {path: 403}}, name, "Forbidden for <project-id>") for path, name in ACCOUNT_LISTS),
    ({"v2": {"/okms/resource": []}}, "OKMS domains", "platform-dev is not in it"),
    ({}, "IAM policies", "a list without rights is short and gives no error"),
    ({"v1": {"/me/identity/user": {"message": "odd"}}}, "local users", "the answer is no list"),
]


def write_marker(home: Path) -> None:
    """Write the marker of an apply of root access."""
    marker(home).parent.mkdir(parents=True, exist_ok=True)
    marker(home).touch()


@pytest.mark.parametrize(("cloud", "name", "reason"), UNREADABLE)
def test_unread_list_fails_with_the_marker(
    cloud: dict[str, dict[str, object]], name: str, reason: str, tmp_path: Path
) -> None:
    """An apply of root access ran, so a list that cannot be judged can hide a resource."""
    env = stub_env(tmp_path, **cloud)
    write_marker(tmp_path)
    result = run_just("_spike-eu-cloud-leftovers", env=env)
    assert result.returncode == 1
    assert "no leftovers" not in result.stdout
    assert f"cannot check {name}: " in result.stderr
    assert reason in result.stderr
    assert PROJECT not in result.stdout + result.stderr
    assert marker(tmp_path).exists()


@pytest.mark.parametrize(("cloud", "name", "reason"), UNREADABLE)
def test_unread_list_is_named_without_the_marker(
    cloud: dict[str, dict[str, object]], name: str, reason: str, tmp_path: Path
) -> None:
    """No apply of root access is recorded, so the check goes on and says what it did not check."""
    result = run_just("_spike-eu-cloud-leftovers", env=stub_env(tmp_path, **cloud))
    assert result.returncode == 0, result.stderr
    *lines, last = result.stdout.splitlines()
    (unread,) = [line for line in lines if line.startswith(f"not checked: {name}, ")]
    assert reason in unread
    assert unread.endswith("; no record that root access made an OVHcloud resource")
    assert last.startswith("no leftovers in the project, account lists not checked: ")
    assert name in last
    assert PROJECT not in result.stdout + result.stderr


def test_every_unread_list_is_named(tmp_path: Path) -> None:
    """The last line names each list that was not checked."""
    env = stub_env(tmp_path, fail={path: 403 for path, _ in ACCOUNT_LISTS})
    result = run_just("_spike-eu-cloud-leftovers", env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("not checked: ") == 5
    assert result.stdout.splitlines()[-1] == (
        "no leftovers in the project, account lists not checked: OKMS domains, IAM policies, local users, local groups"
    )


def test_failed_admin_login_checks_no_account_list(tmp_path: Path) -> None:
    """Without the admin account no account list is read, and the project still is."""
    env = stub_env(tmp_path)
    (config(tmp_path) / "ovhcloud-admin.secrets").unlink()
    result = run_just("_spike-eu-cloud-leftovers", env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1].endswith("OKMS domains, IAM policies, local users, local groups")


@pytest.mark.parametrize(
    "cloud",
    [
        {"v2": {"/iam/policy": [{"id": "p1", "name": SPIKE_NAME}]}, "fail": {"/okms/resource": 403}},
        {"v2": {"/okms/resource": [{"id": "o1", "iam": {"displayName": SPIKE_NAME}}]}},
    ],
    ids=["other-list", "same-list"],
)
def test_unread_list_hides_no_hit(cloud: dict[str, dict[str, object]], tmp_path: Path) -> None:
    """A hit is exit 1 without the marker too, also in a list that is not reliable."""
    result = run_just("_spike-eu-cloud-leftovers", env=stub_env(tmp_path, **cloud))
    assert result.returncode == 1
    assert SPIKE_NAME in result.stderr
    assert "no leftovers" not in result.stdout


def test_clean_lists_leave_the_policies_unchecked(tmp_path: Path) -> None:
    """The answer cannot prove that the list of policies is complete, so the last line names it and no other list."""
    result = run_just("_spike-eu-cloud-leftovers", env=stub_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "no leftovers in the project, account lists not checked: IAM policies"


def test_marker_needs_a_check_by_hand(tmp_path: Path) -> None:
    """After an apply of root access the message names the file to remove when nothing is left."""
    env = stub_env(tmp_path)
    write_marker(tmp_path)
    result = run_just("_spike-eu-cloud-leftovers", env=env)
    assert result.returncode == 1
    assert f"remove {marker(tmp_path)}" in result.stderr
    marker(tmp_path).unlink()
    assert run_just("_spike-eu-cloud-leftovers", env=env).returncode == 0


def test_leftovers_only_read(tmp_path: Path) -> None:
    """The check sends nothing but GET, apart from the two logins."""
    result = run_just("_spike-eu-cloud-leftovers", env=stub_env(tmp_path))
    assert result.returncode == 0, result.stderr
    methods = {
        line.split()[1] for line in log_of(tmp_path, "api-calls").splitlines() if "/auth/oauth2/token" not in line
    }
    assert methods == {"GET"}


# ─── The roots ───────────────────────────────────────────────────────────────


def test_no_root_owns_the_vrack_link() -> None:
    """Destroying a vRack link of the spike would cut dev off from its network."""
    text = "".join(path.read_text() for path in SPIKE_ROOTS.rglob("*.tf"))
    assert "ovh_vrack_cloudproject" not in text
    assert "modules/network" not in text


def test_policies_name_no_version_actions() -> None:
    """OVHcloud refuses a policy with these actions, and tofu validate does not see it."""
    text = (SPIKE_ROOTS / "storage/main.tf").read_text()
    assert "s3:DeleteObjectVersion" not in text
    assert "s3:GetObjectVersion" not in text


def test_lock_mode_is_never_compliance() -> None:
    """A bucket with a compliance lock cannot be emptied."""
    assert "compliance" not in (SPIKE_ROOTS / "storage/main.tf").read_text().lower()


def test_buckets_outlive_no_owner_key() -> None:
    """Each bucket depends on the key and the policy of the owner, so destroy removes those last."""
    text = (SPIKE_ROOTS / "storage/main.tf").read_text()
    buckets = re.findall(r'^resource "ovh_cloud_storage_object_bucket" .*?^\}', text, re.DOTALL | re.MULTILINE)
    assert buckets
    for bucket in buckets:
        depends = re.search(r"depends_on = \[(.*?)\]", bucket, re.DOTALL)
        assert depends
        assert "ovh_cloud_project_user_s3_credential.owner," in depends[1]
        assert "ovh_cloud_project_user_s3_policy.owner," in depends[1]


@pytest.mark.host_tools("tofu")
@pytest.mark.parametrize(("root", "passed"), [("access", 1), ("storage", 5), ("paris", 5)])
def test_root_is_valid(root: str, passed: int) -> None:
    """Each root validates against the provider, and its own tests on the policies pass."""
    init = run_tofu(root, "init", "-backend=false", "-input=false", "-lockfile=readonly")
    assert init.returncode == 0, init.stderr
    validate = run_tofu(root, "validate")
    assert validate.returncode == 0, validate.stderr
    result = run_tofu(root, "test")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(rf"\b{passed} passed\b", result.stdout), result.stdout


def test_paris_overlaps_no_environment() -> None:
    """The spike shares the vRack with dev, so its VLAN and its addresses are its own."""
    vlan = re.compile(r"^\s*vlan_id\s*=\s*(\d+)$", re.MULTILINE)
    subnet = re.compile(r'"(\d+\.\d+\.\d+\.\d+/\d+)"')
    text = (SPIKE_ROOTS / "paris/main.tf").read_text()
    (spike_vlan,), (spike_subnet,) = vlan.findall(text), subnet.findall(text)
    environments = sorted((REPO_ROOT / "deploy/opentofu/ovhcloud/lakehouse/envs").glob("*/main.tf"))
    assert {path.parent.name for path in environments} >= {"dev", "stage", "prod"}
    for path in environments:
        used = path.read_text()
        vlans, subnets = vlan.findall(used), subnet.findall(used)
        assert vlans, path
        assert subnets, path
        assert spike_vlan not in vlans, path
        for cidr in subnets:
            assert not ipaddress.ip_network(spike_subnet).overlaps(ipaddress.ip_network(cidr)), path


def test_node_pool_waits_for_the_restrictions() -> None:
    """OVHcloud refuses a change of the restrictions while a node pool installs."""
    text = (SPIKE_ROOTS / "paris/main.tf").read_text()
    pool = re.search(r'^resource "ovh_cloud_project_kube_nodepool" .*?^\}', text, re.DOTALL | re.MULTILINE)
    assert pool
    assert "depends_on = [ovh_cloud_project_kube_iprestrictions.this]" in pool[0]


def test_database_waits_for_the_gateway() -> None:
    """The database and the gateway share a subnet, and dev makes and removes them in this order too."""
    text = (SPIKE_ROOTS / "paris/main.tf").read_text()
    database = re.search(r'^module "postgres" .*?^\}', text, re.DOTALL | re.MULTILINE)
    assert database
    assert "depends_on = [ovh_cloud_gateway.this]" in database[0]


@pytest.mark.host_tools("tofu")
def test_paris_database_has_two_nodes() -> None:
    """The database of the module gets two nodes in the subnet of the spike, and destroy can remove it."""
    init = run_tofu("paris", "init", "-backend=false", "-input=false", "-lockfile=readonly")
    assert init.returncode == 0, init.stderr
    result = run_tofu("paris", "test", "-json", "-verbose")
    assert result.returncode == 0, result.stdout
    states = [event["test_state"] for event in map(json.loads, result.stdout.splitlines()) if "test_state" in event]
    module = states[0]["values"]["root_module"]["child_modules"][0]
    (database,) = [r["values"] for r in module["resources"] if r["type"] == "ovh_cloud_project_database"]
    assert database["description"] == "platform-eu-cloud-spike"
    assert database["plan"] == "production"
    assert database["flavor"] == "b3-8"
    assert database["deletion_protection"] is False
    assert [node["region"] for node in database["nodes"]] == ["EU-WEST-PAR", "EU-WEST-PAR"]
    assert [rule["ip"] for rule in database["ip_restrictions"]] == ["10.61.0.0/20"]


# ─── The probes in Paris ─────────────────────────────────────────────────────

GATEWAY_LINE = "203.0.113.61/32"
GATEWAY = f'apply ["{GATEWAY_LINE}"]'
PARIS_STATE: list[dict[str, object]] = [
    {
        "mode": "managed",
        "type": kind,
        "name": "this",
        "instances": [{"attributes": attributes}],
    }
    for kind, attributes in {
        "ovh_cloud_project_kube": {"id": "kube-1", "kubeconfig": KUBECONFIG},
        "ovh_cloud_gateway": {"id": "gateway-1", "current_state": {"external_ip": "203.0.113.61"}},
        "ovh_cloud_project_database": {"id": "database-1"},
    }.items()
]
STORAGE_LINES = {
    "EU_CLOUD_SPIKE_ALLOWED_CIDRS": OWN_LINE,
    "EU_CLOUD_SPIKE_DATA_BUCKET": DATA_BUCKET,
    "EU_CLOUD_SPIKE_READER_A_ACCESS_KEY_ID": "reader-a-id",
    "EU_CLOUD_SPIKE_READER_A_SECRET_ACCESS_KEY": "reader-a-secret",
}
DATABASE_PATH = "/managedDatabase/postgresql/database-1"
DATABASE = {"currentState": {"nodes": [{"location": {"availabilityZone": f"eu-west-par-{zone}"}} for zone in "ab"]}}
ROOM = {"maxInstances": 3, "usedInstances": 0, "maxCores": 6, "usedCores": 0}
READY_PROJECT: dict[str, object] = {
    "/vrack": {"id": "pn-1", "name": "vrack"},
    "/network/private": [{"name": "platform-dev", "vlanId": 10}],
    "/capabilities/kube/regions": ["RBX-A", "EU-WEST-PAR"],
    "/quota": [{"region": "RBX-A", "instance": {}}, {"region": "EU-WEST-PAR", "instance": ROOM}],
}


def paris_env(
    tmp_path: Path, *, script: str = "", tofu_apply: str = "", v1: dict[str, object] | None = None
) -> dict[str, str]:
    """Return a stub environment with an applied Paris and storage, in which ``uv`` logs each run of paris.py.

    ``script`` holds shell lines that run in place of paris.py.
    """
    env = storage_env(tmp_path, tofu_apply=tofu_apply)
    cloud = json.loads((tmp_path / "cloud.json").read_text())
    cloud["v1"] |= READY_PROJECT | (v1 or {})
    cloud["v2"][DATABASE_PATH] = DATABASE
    (tmp_path / "cloud.json").write_text(json.dumps(cloud))
    write_state(tmp_path, "paris", PARIS_STATE)
    write_secrets(tmp_path, SECRETS_FILE, **STORAGE_LINES)
    uv = shutil.which("uv")
    write_stub(
        tmp_path,
        "uv",
        f"""#!/bin/sh
case "$*" in *paris.py*) ;; *) exec {uv} "$@" ;; esac
echo "uv $*" >> "{tmp_path}/argv"
shift 4
echo "probe $*" >> "{tmp_path}/events"
env > "{tmp_path}/probe-env"
{script}
case "$*" in database-zones) cat > /dev/null ;; esac
exit 0
""",
    )
    return env


def run_paris(env: dict[str, str], *step: str) -> subprocess.CompletedProcess[str]:
    """Run a step of part paris."""
    return run_just("spike-eu-cloud-run", "paris", *step, env=env)


def test_paris_runs_every_probe(tmp_path: Path) -> None:
    """Without a step every probe runs, Hubble last, and no apply of root paris."""
    result = run_paris(paris_env(tmp_path))
    assert result.returncode == 0, result.stderr
    assert events(tmp_path) == [
        "probe network-policy",
        "probe volume",
        "probe egress-ip control",
        GATEWAY,
        "probe egress-ip allowed",
        AWAY,
        "probe egress-ip denied",
        OWN,
        "probe database-zones",
        "probe hubble",
    ]
    assert "paris apply" not in tofu_calls(tmp_path)
    assert allowed_line(tmp_path) == OWN_LINE


def test_probe_reads_the_state_of_paris(tmp_path: Path) -> None:
    """The IDs come from the state, so a probe also works after an apply that failed before its outputs."""
    env = paris_env(tmp_path) | {"KUBECONFIG": str(tmp_path / "dev-kubeconfig")}
    result = run_paris(env, "volume")
    assert result.returncode == 0, result.stderr
    seen = dict(line.split("=", 1) for line in log_of(tmp_path, "probe-env").splitlines() if "=" in line)
    assert seen["EU_CLOUD_SPIKE_KUBECONFIG"] == str(kubeconfig_file(tmp_path))
    assert seen["EU_CLOUD_SPIKE_GATEWAY_IP"] == "203.0.113.61"
    assert seen["EU_CLOUD_SPIKE_DATABASE_ID"] == "database-1"
    assert seen["EU_CLOUD_SPIKE_READER_A_SECRET_ACCESS_KEY"] == "reader-a-secret"  # noqa: S105
    assert kubeconfig_file(tmp_path).read_text().strip() == KUBECONFIG.strip()
    assert kubeconfig_file(tmp_path).stat().st_mode & 0o777 == SECRET_FILE_MODE
    assert "reader-a-secret" not in log_of(tmp_path, "argv")
    assert not Path(seen["EU_CLOUD_SPIKE_API_HEADER"]).exists()


def test_probe_without_a_cluster_gets_no_kubeconfig(tmp_path: Path) -> None:
    """An old kubeconfig does not count when the state holds no cluster."""
    env = paris_env(tmp_path)
    write_state(tmp_path, "paris", [NETWORK])
    kubeconfig_file(tmp_path).parent.mkdir()
    kubeconfig_file(tmp_path).write_text("old")
    assert run_paris(env, "hubble").returncode == 0
    assert "EU_CLOUD_SPIKE_KUBECONFIG=\n" in log_of(tmp_path, "probe-env")


def test_failed_probe_hides_no_other(tmp_path: Path) -> None:
    """The later probes run after a failed one, and the recipe still fails."""
    result = run_paris(paris_env(tmp_path, script='case "$*" in *volume*) exit 1;; esac'))
    assert result.returncode == 1
    assert "step volume failed" in result.stderr
    assert events(tmp_path)[-1] == "probe hubble"


def test_egress_without_control_changes_nothing(tmp_path: Path) -> None:
    """When the pod cannot read the object anyway, the policy of S3 stays as it is."""
    result = run_paris(paris_env(tmp_path, script='case "$*" in *control*) exit 1;; esac'), "egress-ip")
    assert result.returncode == 1
    assert events(tmp_path) == ["probe egress-ip control"]


@pytest.mark.parametrize("phase", ["allowed", "denied"])
def test_failed_egress_phase_restores_the_address(phase: str, tmp_path: Path) -> None:
    """The own address comes back after a phase that broke off."""
    env = paris_env(tmp_path, script=f'case "$*" in *{phase}*) exit 1;; esac')
    assert run_paris(env, "egress-ip").returncode == 1
    assert events(tmp_path)[-1] == OWN
    assert allowed_line(tmp_path) == OWN_LINE


def test_failed_egress_apply_has_no_change_time(tmp_path: Path) -> None:
    """After a failed apply the script hears that there was no change, and the own address comes back."""
    env = paris_env(
        tmp_path,
        script=f'echo "$*=$EU_CLOUD_SPIKE_CHANGED_AT" >> "{tmp_path}/times"',
        tofu_apply='case "$TF_VAR_allowed_cidrs" in *192.0.2.10*) exit 1;; esac',
    )
    run_paris(env, "egress-ip")
    times = log_of(tmp_path, "times").splitlines()
    assert re.fullmatch(r"egress-ip allowed=\d+", times[1])
    assert times[2] == "egress-ip denied="
    assert events(tmp_path)[-1] == OWN


def test_interrupted_egress_restores_the_address(tmp_path: Path) -> None:
    """A signal in the middle of the measurement does not leave the policy on another range."""
    just = shutil.which("just")
    if just is None:
        pytest.skip("needs just")
    waiting = tmp_path / "waiting"
    env = paris_env(tmp_path, script=f'case "$*" in *denied*) touch "{waiting}"; exec /bin/sleep 60;; esac')
    # Fixed argv, no shell: every argument comes from this test module.
    with subprocess.Popen(  # noqa: S603
        [just, "spike-eu-cloud-run", "paris", "egress-ip"],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as process:
        for _ in range(300):
            if waiting.exists():
                break
            time.sleep(0.1)
        assert waiting.exists()
        os.killpg(process.pid, signal.SIGINT)
        assert process.wait(timeout=30) != 0
    # The recipe itself can outlive just, so wait for its last apply.
    for _ in range(100):
        if events(tmp_path)[-1] == OWN and "OWNER_ACCESS_KEY_ID" in log_of(config(tmp_path), SECRETS_FILE):
            break
        time.sleep(0.1)
    assert events(tmp_path)[-3:] == [AWAY, "probe egress-ip denied", OWN]
    assert allowed_line(tmp_path) == OWN_LINE


@pytest.mark.parametrize(("status", "outcome"), [(200, "werkt"), (404, "niet getest")])
def test_zones_pass_from_the_api_to_the_script(status: int, outcome: str, tmp_path: Path) -> None:
    """The real script judges the answer of the API, and an error there is no result."""
    env = paris_env(tmp_path, script=f'exec {sys.executable} "{COMPOSE_FILE.parent}/paris.py" "$@"')
    if status != 200:
        cloud = json.loads((tmp_path / "cloud.json").read_text())
        cloud["fail"][f"/publicCloud/project/{PROJECT}{DATABASE_PATH}"] = status
        (tmp_path / "cloud.json").write_text(json.dumps(cloud))
    result = run_paris(env, "database-zones")
    (line,) = [json.loads(line[7:]) for line in result.stdout.splitlines() if line.startswith("RESULT ")]
    assert (line["case"], line["outcome"]) == ("database-zones", outcome)
    assert result.returncode == (0 if outcome == "werkt" else 1)
    assert PROJECT not in result.stdout + result.stderr


def test_up_applies_with_the_own_address(tmp_path: Path) -> None:
    """The cluster accepts the own address only, and the apply runs no probe."""
    env = paris_env(tmp_path)
    write_state(tmp_path, "paris", [])
    result = run_paris(env, "up")
    assert result.returncode == 0, result.stderr
    assert tofu_calls(tmp_path) == ["paris init", "paris apply", "paris output"]
    assert tofu_env(tmp_path, "apply")["TF_VAR_client_cidr"] == OWN_LINE
    assert not [event for event in events(tmp_path) if event.startswith("probe")]
    assert OWN_ADDRESS not in result.stdout + result.stderr


@pytest.mark.parametrize("step", ["check", "up"])
@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ({"/vrack": None}, "vRack"),
        ({"/network/private": [{"name": "other", "vlanId": 619}]}, "VLAN 619"),
        ({"/capabilities/kube/regions": ["RBX-A"]}, "MKS"),
        ({"/quota": [{"region": "EU-WEST-PAR", "instance": ROOM | {"usedCores": 5}}]}, "quota"),
        ({"/quota": []}, "quota"),
    ],
    ids=["vrack", "vlan", "region", "cores", "no-quota"],
)
def test_check_stops_before_an_apply(answers: dict[str, object], message: str, step: str, tmp_path: Path) -> None:
    """Each missing condition is named, and nothing is made."""
    env = paris_env(tmp_path, v1=answers)
    write_state(tmp_path, "paris", [])
    result = run_paris(env, step)
    assert result.returncode == 1
    assert message in result.stderr
    assert not tofu_calls(tmp_path)
    assert not [call for call in log_of(tmp_path, "api-calls").splitlines() if " POST " in call and "token" not in call]


def test_second_up_ignores_its_own_use(tmp_path: Path) -> None:
    """After a half-failed apply the own network and node do not block the next one."""
    own: dict[str, object] = {
        "/network/private": [{"name": "platform-eu-cloud-spike", "vlanId": 619}],
        "/quota": [{"region": "EU-WEST-PAR", "instance": ROOM | {"usedInstances": 3}}],
    }
    result = run_paris(paris_env(tmp_path, v1=own), "check")
    assert result.returncode == 0, result.stderr
    assert not tofu_calls(tmp_path)


def test_unknown_paris_step_is_refused(tmp_path: Path) -> None:
    """A typo exits 2 before any call."""
    assert run_paris(paris_env(tmp_path), "other").returncode == 2
    assert not log_of(tmp_path, "api-calls")


MANIFESTS = COMPOSE_FILE.parent / "manifests"
SCHEMA = REPO_ROOT / "tests/deploy/schemas/kubernetes-json-schema/source/v1.19.0/_definitions.json"
KINDS = {
    "Pod": "io.k8s.api.core.v1.Pod",
    "PersistentVolumeClaim": "io.k8s.api.core.v1.PersistentVolumeClaim",
    "NetworkPolicy": "io.k8s.api.networking.v1.NetworkPolicy",
}
CUSTOM_KINDS = {"CiliumNodeConfig"}


def manifest_objects() -> list[tuple[str, dict]]:
    """Return every object of the manifests with the stem of its file."""
    return [
        (path.stem, item)
        for path in sorted(MANIFESTS.glob("*.yaml"))
        for item in yaml.safe_load_all(path.read_text().replace("STORAGE_CLASS_NAME", "csi-x"))
    ]


def test_manifests_follow_the_kubernetes_schema() -> None:
    """Every object is valid, and an unknown field is an error."""
    definitions = json.loads(SCHEMA.read_text())["definitions"]
    for definition in definitions.values():
        if "properties" in definition:
            definition.setdefault("additionalProperties", False)
    checked = set()
    for _, item in manifest_objects():
        if item["kind"] in CUSTOM_KINDS:
            continue
        checked.add(item["kind"])
        jsonschema.validate(item, {"$ref": f"#/definitions/{KINDS[item['kind']]}", "definitions": definitions})
    assert checked == set(KINDS)


def test_manifest_objects_can_be_cleaned_up() -> None:
    """Each object is in the namespace of the spike with the label of its probe, on which the clean-up selects."""
    probes = {"egress": "egress-ip"}
    for stem, item in manifest_objects():
        assert item["metadata"]["labels"]["probe"] == probes.get(stem, stem)
        cilium = item["kind"] == "CiliumNodeConfig"
        assert item["metadata"]["namespace"] == ("kube-system" if cilium else "spike")
        for container in item["spec"].get("containers", []):
            assert re.search(r"@sha256:[0-9a-f]{64}$", container["image"])
