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
LOGIN = {"zitadel-auth", "zitadel-auth-token"}
# Only the start page asks for the login alone, see the table under "Rollen" in docs/architecture/access.md.
LOGIN_ONLY = {"hub"}
# The login itself, and two services that check the token of the caller themselves.
WITHOUT_LOGIN = {
    "zitadel",
    "zitadel-login",
    "zitadel-login-https",
    "zitadel-login-attempts",
    "zitadel-login-https-attempts",
    "zitadel-password-checks",
    # The page that Zitadel shows after a logout.
    "zitadel-logout-done",
    "oeapi",
    "gravitee-gateway",
}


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
            "srdp.yml",
            "marimo",
            [
                "no-authorization",
                "zitadel-login-errors",
                "zitadel-auth-token",
                "require-platform-user",
                "strip-access-token",
            ],
        ),
        (
            "srdp.yml",
            "streamlit",
            [
                "no-authorization",
                "zitadel-login-errors",
                "zitadel-auth-token",
                "require-platform-user",
                "strip-access-token",
            ],
        ),
        # The API keeps the token, because it checks the role per route.
        ("srdp.yml", "api", ["zitadel-login-errors", "zitadel-auth-token", "require-api-role"]),
        (
            "gateway.yml",
            "gravitee-portal",
            [
                "zitadel-login-errors",
                "zitadel-auth-token",
                "require-platform-user",
                "strip-access-token",
                "no-authorization",
            ],
        ),
        # The page calls this API itself, and a background call cannot follow a redirect to the login.
        (
            "gateway.yml",
            "gravitee-portal-api",
            ["zitadel-auth-token", "require-platform-user", "strip-access-token", "no-authorization"],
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


@pytest.mark.parametrize(("router", "errors"), [("openmetadata", ["zitadel-login-errors"]), ("openmetadata-api", [])])
def test_openmetadata_asks_for_the_role(router: str, errors: list[str]) -> None:
    """OpenMetadata keeps its cookie and its own bearer token, and never sees the token of the login."""
    chain = routing("openmetadata.yml")["routers"][router]["middlewares"]
    assert chain == [
        "no-encoded-slash",
        *errors,
        "zitadel-auth-token",
        "require-platform-user",
        "strip-access-token",
    ]


@pytest.mark.parametrize(
    ("gate", "query", "headers"),
    [
        ("require-platform-admin", "role=platform-admin", ["Authorization", IDENTITY_HEADER]),
        ("require-hr-reader", "role=hr-reader&role=platform-admin", ["Authorization", IDENTITY_HEADER]),
        ("require-platform-user", "role=platform-user&role=platform-admin", [IDENTITY_HEADER]),
        ("require-api-role", "role=platform-user&role=hr-reader&role=platform-admin", [IDENTITY_HEADER]),
    ],
)
def test_gates_ask_for_the_right_roles(gate: str, query: str, headers: list[str]) -> None:
    """An administrator opens everything, and hr-reader alone opens no app that asks for the base role."""
    check = routing("srdp.yml")["middlewares"][gate]["forwardAuth"]
    assert check == {"address": f"http://api:8000/authorize?{query}", "authRequestHeaders": headers}


def all_routers() -> dict[str, dict]:
    """Return every router of the dynamic configuration, by name."""
    return {
        name: router
        for path in sorted(DYNAMIC_DIR.glob("*.yml"))
        if path.name != "local-tls.yml"  # holds no routes
        for name, router in routing(path.name)["routers"].items()
    }


def test_every_route_has_a_login_or_a_reason() -> None:
    """A new route without the login middleware fails here, until someone adds it to the list with a reason."""
    without = {
        name
        for name, router in all_routers().items()
        if not LOGIN & set(router.get("middlewares", [])) and router["service"] != "oauth2-proxy"
    }
    assert without == WITHOUT_LOGIN


def test_every_route_behind_the_login_asks_for_a_role() -> None:
    """A new route behind the login without a role check fails here."""
    chains = {name: router["middlewares"] for name, router in all_routers().items() if "middlewares" in router}
    login_only = set()
    for name, chain in chains.items():
        if not LOGIN & set(chain):
            continue
        gates = [position for position, step in enumerate(chain) if step.startswith("require-")]
        if not gates:
            login_only.add(name)
            continue
        # The gate reads the token that the login step before it sets.
        assert chain[gates[0] - 1] == "zitadel-auth-token", name
        # Only the API gets the token.
        assert ("strip-access-token" in chain[gates[0] :]) == (name != "api"), name
    assert login_only == LOGIN_ONLY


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


@pytest.mark.parametrize("router", ["hub", "marimo", "streamlit"])
def test_browser_pages_take_no_bearer_token(router: str) -> None:
    """A page for the browser drops the caller's Authorization header before the login check."""
    assert routing("srdp.yml")["routers"][router]["middlewares"][:2] == ["no-encoded-slash", "no-authorization"]
    headers = routing("srdp.yml")["middlewares"]["no-authorization"]["headers"]
    assert headers == {"customRequestHeaders": {"Authorization": ""}}


def test_dashboard_router_wins_but_not_over_login() -> None:
    """The HR router beats the streamlit router of the base stack, and /oauth2/ on that host stays with oauth2-proxy."""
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
