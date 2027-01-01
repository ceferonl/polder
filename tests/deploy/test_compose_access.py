# SPDX-License-Identifier: MPL-2.0
"""Check which routes of Traefik ask for a role in Compose."""

import pytest
import yaml
from tests.deploy.test_compose import COMPOSE_FILE
from tests.deploy.test_compose_demo_host import DEMO_HOST_FILE
from tests.deploy.test_compose_login import DYNAMIC_DIR, routing
from tests.deploy.test_pinning import ComposeLoader

HR_FILE = COMPOSE_FILE.with_name("docker-compose.hr.yml")
DASHBOARD_MOUNT = "../../config/traefik/dynamic/hr-dashboard.yml:/etc/traefik/dynamic/hr-dashboard.yml:ro"
IDENTITY_HEADER = "X-Auth-Request-Access-Token"
# These two hosts take a bearer token after the login alone: the API, and OpenMetadata, which checks its own token.
BEARER_ROUTERS = {"api", "openmetadata", "openmetadata-api"}


def services(path) -> dict:
    """Return the services of one Compose file."""
    return yaml.load(path.read_text(), Loader=ComposeLoader)["services"]  # noqa: S506


@pytest.mark.parametrize(
    ("file", "router", "middlewares"),
    [
        (
            "srdp.yml",
            "dagster",
            ["zitadel-login-errors", "zitadel-auth-token", "require-platform-admin", "strip-access-token"],
        ),
        (
            "srdp.yml",
            "duckdb-ui",
            ["zitadel-login-errors", "zitadel-auth-token", "require-platform-admin", "strip-access-token"],
        ),
        ("srdp.yml", "duckdb-ui-internal", ["zitadel-auth-token", "require-platform-admin", "strip-access-token"]),
        (
            "monitoring.yml",
            "grafana",
            ["zitadel-login-errors", "zitadel-auth-token", "require-platform-admin", "strip-access-token"],
        ),
        (
            "hr-dashboard.yml",
            "streamlit-hr",
            ["zitadel-login-errors", "zitadel-auth-token", "require-hr-reader", "strip-access-token"],
        ),
        (
            "gateway.yml",
            "gravitee-portal",
            [
                "zitadel-login-errors",
                "zitadel-auth-token",
                "require-hr-reader",
                "strip-access-token",
                "no-authorization",
            ],
        ),
        # The page calls this API itself, and a background call cannot follow a redirect to the login.
        (
            "gateway.yml",
            "gravitee-portal-api",
            ["zitadel-auth-token", "require-hr-reader", "strip-access-token", "no-authorization"],
        ),
    ],
)
def test_router_asks_for_the_role(file: str, router: str, middlewares: list[str]) -> None:
    """The login comes first, then the role, and the app never sees the token."""
    assert routing(file)["routers"][router]["middlewares"] == ["no-encoded-slash", *middlewares, "no-cookies"]


def test_marquez_asks_for_the_role() -> None:
    """Marquez has the same chain as Dagster, without the slash filter that its UI cannot have."""
    routers = routing("srdp.yml")["routers"]
    assert ["no-encoded-slash", *routers["marquez"]["middlewares"]] == routers["dagster"]["middlewares"]


def test_gates_ask_for_the_right_roles() -> None:
    """hr-reader opens the HR dashboard and the developer portal, and an administrator opens everything."""
    admin = routing("srdp.yml")["middlewares"]["require-platform-admin"]["forwardAuth"]
    hr = routing("srdp.yml")["middlewares"]["require-hr-reader"]["forwardAuth"]
    assert admin["address"] == "http://api:8000/authorize?role=platform-admin"
    assert hr["address"] == "http://api:8000/authorize?role=hr-reader&role=platform-admin"
    assert admin["authRequestHeaders"] == hr["authRequestHeaders"] == ["Authorization", IDENTITY_HEADER]


def test_refusal_page_survives() -> None:
    """Only a 401 leads to the login, so the user reads which role is missing."""
    errors = routing("srdp.yml")["middlewares"]["zitadel-login-errors"]["errors"]
    assert errors["status"] == ["401"]
    assert errors["statusRewrites"] == {"401": 302}


def test_token_is_stripped() -> None:
    """An empty value removes the header in Traefik."""
    headers = routing("srdp.yml")["middlewares"]["strip-access-token"]["headers"]
    assert headers == {"customRequestHeaders": {IDENTITY_HEADER: ""}}


@pytest.mark.parametrize("file", ["srdp.yml", "monitoring.yml", "hr-dashboard.yml", "gateway.yml"])
def test_no_app_receives_the_login_cookie(file: str) -> None:
    """The last middleware of every route with a login check removes all cookies."""
    chains = [router.get("middlewares", []) for router in routing(file)["routers"].values()]
    checked = [chain for chain in chains if {"zitadel-auth", "zitadel-auth-token"} & set(chain)]
    assert checked
    assert all(chain[-1] == "no-cookies" for chain in checked)


def test_cookies_are_stripped() -> None:
    """An empty value removes the header in Traefik."""
    headers = routing("srdp.yml")["middlewares"]["no-cookies"]["headers"]
    assert headers == {"customRequestHeaders": {"Cookie": ""}}


def test_middleware_names_are_unique() -> None:
    """Traefik loads the folder as one configuration, so two files never define the same middleware."""
    files = [path.name for path in DYNAMIC_DIR.glob("*.yml") if path.name != "local-tls.yml"]  # holds no routes
    names = [name for file in files for name in routing(file).get("middlewares", {})]
    assert sorted(names) == sorted(set(names))


def test_login_only_pages_take_no_bearer_token() -> None:
    """A route without a role check drops the caller's Authorization header before the login check."""
    routers = {
        name: router.get("middlewares", [])
        for path in sorted(DYNAMIC_DIR.glob("*.yml"))
        if path.name != "local-tls.yml"  # holds no routes
        for name, router in routing(path.name)["routers"].items()
    }
    login_only = {
        name: chain
        for name, chain in routers.items()
        if {"zitadel-auth", "zitadel-auth-token"} & set(chain) and not any(m.startswith("require-") for m in chain)
    }
    assert set(login_only) >= {"hub", "marimo", "streamlit", *BEARER_ROUTERS}
    for name, chain in login_only.items():
        if name not in BEARER_ROUTERS:
            assert chain[:2] == ["no-encoded-slash", "no-authorization"], name
    headers = routing("srdp.yml")["middlewares"]["no-authorization"]["headers"]
    assert headers == {"customRequestHeaders": {"Authorization": ""}}


def test_dashboard_router_wins_but_not_over_login() -> None:
    """The HR router beats the open streamlit router, and /oauth2/ on that host stays with oauth2-proxy."""
    routers = routing("srdp.yml")["routers"]
    hr = routing("hr-dashboard.yml")["routers"]["streamlit-hr"]
    assert hr["rule"] == routers["streamlit"]["rule"]
    assert hr["service"] == "streamlit"
    assert len(routers["streamlit"]["rule"]) < hr["priority"] < len(routers["oauth2-proxy"]["rule"])


def test_hr_overlay_mounts_the_gate() -> None:
    """The overlay that brings the HR dashboard also brings its gate, on the demo-host too."""
    assert DASHBOARD_MOUNT in services(HR_FILE)["traefik"]["volumes"]
    assert f"{DASHBOARD_MOUNT},z" in services(DEMO_HOST_FILE)["traefik"]["volumes"]


def test_base_api_gets_the_role_check() -> None:
    """The base stack checks roles, and starts before the project ID exists."""
    env = services(COMPOSE_FILE)["api"]["environment"]
    assert env["OEAPI_PROJECT_ID"] == "${SRDP_PROJECT_ID:-}"
    assert env["OEAPI_ISSUER"].startswith("https://auth.")
    assert env["OEAPI_JWKS_URL"] == env["OEAPI_ISSUER"] + "/oauth/v2/keys"
    assert env["OEAPI_CA_BUNDLE"] == "/etc/certs/mkcert-root-ca.pem"
