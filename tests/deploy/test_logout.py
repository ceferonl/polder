# SPDX-License-Identifier: MPL-2.0
"""Check that a sign out ends the session, in Docker Compose."""

import json
from typing import Any

import yaml
from tests.deploy.test_login_rate_limit import COMPOSE_FILE, compose_http

LOGOUT_URL = "https://auth.{domain}/oidc/v1/end_session?id_token_hint={{id_token}}"
COMPOSE_DOMAIN = "${SRDP_DOMAIN:?set it in srdp.toml, use just docker-up}"


def compose_file() -> dict[str, Any]:
    """Return the base Compose file, without interpolation."""
    return yaml.safe_load(COMPOSE_FILE.read_text())


def compose_services() -> dict[str, Any]:
    """Return the services of the base Compose file."""
    return compose_file()["services"]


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
    assert valkey["command"][9:] == ["--requirepass", "${VALKEY_PASSWORD}"]
    assert valkey["healthcheck"]["test"] == ["CMD-SHELL", "valkey-cli ping | grep -q PONG"]


def test_compose_logout_page_exists() -> None:
    http = compose_http("srdp.yml")
    router = http["routers"]["zitadel-logout-done"]
    assert router["service"] == "zitadel-login"
    assert router["priority"] == 10000
    assert http["middlewares"]["zitadel-logout-done"] == {"replacePath": {"path": "/ui/v2/login/logout/done"}}
