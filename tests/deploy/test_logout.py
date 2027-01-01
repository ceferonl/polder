# SPDX-License-Identifier: MPL-2.0
"""Check that a sign out ends the session, in Docker Compose and in the Helm chart."""

import json
import shutil
from typing import Any

import pytest
import yaml
from tests.deploy.test_chart import Manifest, assert_hardened, find, just_evaluate, pod_env, render, secret_ref
from tests.deploy.test_login_rate_limit import COMPOSE_FILE, compose_http

LOGOUT_URL = "https://auth.{domain}/oidc/v1/end_session?id_token_hint={{id_token}}"
COMPOSE_DOMAIN = "${SRDP_DOMAIN:?set it in srdp.toml, use just docker-up}"


REQUIRED_FORM = "${VALKEY_PASSWORD:?set it in deploy/docker/.env}"


def compose_file() -> dict[str, Any]:
    """Return the base Compose file, without interpolation."""
    return yaml.safe_load(COMPOSE_FILE.read_text())


def compose_services() -> dict[str, Any]:
    """Return the services of the base Compose file."""
    return compose_file()["services"]


@pytest.fixture(autouse=True)
def _helm_for_the_chart(request: pytest.FixtureRequest) -> None:
    """Skip the chart cases without helm, as test_chart.py does."""
    if "chart" in request.node.name and shutil.which("helm") is None:
        pytest.skip("needs helm")


@pytest.fixture(scope="module")
def local() -> list[Manifest]:
    """Render the chart the way `just local-deploy` does."""
    return render("values.yaml", "values-local.yaml")


def test_compose_sessions_live_in_valkey() -> None:
    proxy = compose_services()["oauth2-proxy"]
    env = proxy["environment"]
    assert env["OAUTH2_PROXY_SESSION_STORE_TYPE"] == "redis"
    assert env["OAUTH2_PROXY_REDIS_CONNECTION_URL"] == "redis://valkey:6379"
    assert proxy["depends_on"]["valkey"] == {"condition": "service_healthy"}


def test_compose_sign_out_ends_zitadel_session() -> None:
    command = compose_services()["oauth2-proxy"]["command"]
    assert f"--backend-logout-url={LOGOUT_URL.format(domain=COMPOSE_DOMAIN)}" in command


def test_compose_only_the_proxy_reaches_valkey() -> None:
    members = {name for name, s in compose_services().items() if "sessions" in s.get("networks", [])}
    assert members == {"oauth2-proxy", "valkey"}
    assert compose_services()["valkey"]["networks"] == ["sessions"]
    assert compose_file()["networks"]["sessions"] == {"name": "srdp-sessions", "internal": True}


def test_compose_only_two_services_get_the_password() -> None:
    holders = {name for name, s in compose_services().items() if "VALKEY_PASSWORD" in json.dumps(s)}
    assert holders == {"oauth2-proxy", "valkey"}


def test_compose_valkey_keeps_nothing() -> None:
    valkey = compose_services()["valkey"]
    assert valkey["command"][:9] == [
        "valkey-server",
        "--save",
        "",
        "--appendonly",
        "no",
        "--maxmemory",
        "64mb",
        "--maxmemory-policy",
        "volatile-ttl",
    ]
    assert valkey["user"] == "65532:65532"
    assert valkey["read_only"] is True
    assert "volumes" not in valkey


def test_compose_valkey_asks_for_password() -> None:
    """The healthcheck reads the reply, because valkey-cli exits 0 when the password is refused."""
    valkey = compose_services()["valkey"]
    assert valkey["command"][9:] == ["--requirepass", REQUIRED_FORM]
    assert valkey["healthcheck"]["test"] == ["CMD-SHELL", "valkey-cli ping | grep -q PONG"]


def test_compose_refuses_empty_password() -> None:
    """Each use of the password stops Compose when the value is empty."""
    proxy, valkey = (compose_services()[name] for name in ("oauth2-proxy", "valkey"))
    uses = [
        proxy["environment"]["OAUTH2_PROXY_REDIS_PASSWORD"],
        valkey["command"][-1],
        valkey["environment"]["VALKEYCLI_AUTH"],
    ]
    assert uses == [REQUIRED_FORM] * 3
    assert COMPOSE_FILE.read_text().count("${VALKEY_PASSWORD") == len(uses)


def test_compose_logout_page_exists() -> None:
    http = compose_http("srdp.yml")
    router = http["routers"]["zitadel-logout-done"]
    assert router["service"] == "zitadel-login"
    assert router["priority"] == 10000
    assert router["rule"].endswith("&& Path(`/logout/done`) && Method(`GET`)")
    assert http["middlewares"]["zitadel-logout-done"] == {"replacePath": {"path": "/ui/v2/login/logout/done"}}


def test_chart_sessions_live_in_valkey(local: list[Manifest]) -> None:
    env = pod_env(local, "Deployment", "srdp-oauth2-proxy")
    assert env["OAUTH2_PROXY_SESSION_STORE_TYPE"]["value"] == "redis"
    assert env["OAUTH2_PROXY_REDIS_CONNECTION_URL"]["value"] == "redis://valkey:6379"
    assert secret_ref(env, "OAUTH2_PROXY_REDIS_PASSWORD") == ("srdp-valkey", "password")


def test_chart_logout_url_follows_the_domain() -> None:
    """The domain is set once, so no cloud overlay needs the logout URL."""
    manifests = render("values.yaml", set_values=("global.domain=dev.example.test",))
    [proxy] = find(manifests, "Deployment", "srdp-oauth2-proxy")["spec"]["template"]["spec"]["containers"]
    assert f"--backend-logout-url={LOGOUT_URL.format(domain='dev.example.test')}" in proxy["args"]


def test_chart_valkey_matches_compose(local: list[Manifest]) -> None:
    spec = find(local, "Deployment", "valkey")["spec"]
    [container] = spec["template"]["spec"]["containers"]
    compose = compose_services()["valkey"]
    assert container["image"] == compose["image"]
    assert container["args"][:-1] == compose["command"][:-1]
    assert container["args"][-1] == "$(VALKEY_PASSWORD)"
    assert container["readinessProbe"]["timeoutSeconds"] == 3
    assert compose["healthcheck"]["timeout"] == "3s"
    assert spec["strategy"] == {"type": "Recreate"}
    assert_hardened(spec["template"]["spec"])


def test_chart_only_valkey_gets_its_password(local: list[Manifest]) -> None:
    env = pod_env(local, "Deployment", "valkey")
    for name in ("VALKEY_PASSWORD", "VALKEYCLI_AUTH"):
        assert secret_ref(env, name) == ("srdp-valkey", "password")
    holders = {m["metadata"]["name"] for m in local if m["kind"] == "Deployment" and "srdp-valkey" in json.dumps(m)}
    assert holders == {"srdp-oauth2-proxy", "valkey"}


def valkey_objects(manifests: list[Manifest]) -> list[str]:
    """Return the kind of every object of Valkey."""
    return [m["kind"] for m in manifests if m["metadata"]["name"].endswith("valkey")]


def test_chart_cookie_store_needs_no_valkey() -> None:
    """Going back to the cookie store also removes Valkey."""
    assert valkey_objects(render("values.yaml", set_values=("oauth2-proxy.sessionStorage.type=cookie",))) == []


def test_chart_without_proxy_has_no_valkey() -> None:
    """The traefik stage of production turns oauth2-proxy off."""
    stage = tuple(just_evaluate("prod_traefik_only_args"))
    assert valkey_objects(render("values-prod.example.yaml", set_values=stage)) == []


def test_chart_logout_page_exists(local: list[Manifest]) -> None:
    routes = find(local, "IngressRoute", "zitadel-ingressroute")["spec"]["routes"]
    [route] = [r for r in routes if "Path(`/logout/done`)" in r["match"]]
    assert route["match"].endswith("&& Path(`/logout/done`) && Method(`GET`)")
    assert route["services"] == [{"name": "srdp-zitadel-login", "port": 3000}]
    assert [m["name"] for m in route["middlewares"]] == ["no-encoded-slash", "zitadel-logout-done"]
    assert find(local, "Middleware", "zitadel-logout-done")["spec"] == {
        "replacePath": {"path": "/ui/v2/login/logout/done"}
    }
