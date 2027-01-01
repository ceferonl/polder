"""Check the limit on login attempts per client address, in Docker Compose and in the Helm chart."""

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import yaml
from tests.deploy.test_chart import find, render

REPO_ROOT = Path(__file__).resolve().parents[2]
DYNAMIC_DIR = REPO_ROOT / "config" / "traefik" / "dynamic"
CHART_VALUES = REPO_ROOT / "deploy" / "kubernetes" / "srdp-chart" / "values.yaml"
COMPOSE_FILE = REPO_ROOT / "deploy" / "docker" / "docker-compose.yml"
SETTINGS = tomllib.loads((REPO_ROOT / "srdp.toml").read_text())
DOMAIN = SETTINGS["deploy"]["domain"]
LIMIT = "login-rate-limit"
TARGETS = ("compose", "compose-platform", "chart")
ATTEMPTS = [
    ("POST", "/ui/v2/login"),
    ("POST", "/ui/v2/login/loginname"),
    ("POST", "/ui/v2/login/password"),
    ("POST", "/ui/v2/login/passkey/set"),
    ("POST", "/ui/login/password"),
    ("POST", "/v2/sessions"),
    ("PATCH", "/v2/sessions/1"),
    ("POST", "/v2beta/sessions"),
    ("PATCH", "/v2beta/sessions/1"),
    ("POST", "/zitadel.session.v2.SessionService/CreateSession"),
    ("POST", "/zitadel.session.v2beta.SessionService/SetSession"),
    ("POST", "/v2/users/1/password"),
    ("POST", "/v2beta/users/1/password"),
    ("POST", "/zitadel.user.v2.UserService/SetPassword"),
    ("POST", "/zitadel.user.v2beta.UserService/SetPassword"),
    ("PUT", "/auth/v1/users/me/password"),
    ("POST", "/zitadel.auth.v1.AuthService/UpdateMyPassword"),
]
OTHER_REQUESTS = [
    ("GET", "/ui/v2/login/loginname"),
    ("GET", "/ui/v2/login/_next/static/chunks/main.js"),
    ("GET", "/ui/console/"),
    ("GET", "/.well-known/openid-configuration"),
    ("GET", "/oauth/v2/keys"),
    ("GET", "/oauth/v2/authorize"),
    ("POST", "/oauth/v2/token"),
    ("POST", "/oauth/v2/introspect"),
    ("GET", "/oidc/v1/userinfo"),
    ("GET", "/oidc/v1/end_session"),
    ("GET", "/logout/done"),
    ("POST", "/v2/users"),
    ("GET", "/v2/sessions/1"),
    ("POST", "/zitadel.session.v2.SessionService/ListSessions"),
    ("POST", "/management/v1/projects/_search"),
    ("POST", "/zitadel.user.v2.UserService/ListUsers"),
]


class Route(NamedTuple):
    """A Traefik router: its rule, its priority, its middlewares and its service."""

    rule: str
    priority: int
    middlewares: list[str]
    service: str


def compose_http(*names: str) -> dict[str, dict[str, Any]]:
    """Merge the routers and the middlewares of these routing files."""
    merged: dict[str, dict[str, Any]] = {"routers": {}, "middlewares": {}}
    for name in names:
        text = (DYNAMIC_DIR / name).read_text().replace('{{ env "SRDP_DOMAIN" }}', DOMAIN)
        http = yaml.safe_load(re.sub(r": (\{\{.*\}\})$", r": '\1'", text, flags=re.MULTILINE))["http"]
        for kind, items in merged.items():
            items.update(http.get(kind, {}))
    return merged


def routes(target: str) -> list[Route]:
    """Return the routers of a target. Traefik takes the length of the rule as the default priority."""
    if target == "chart":
        rules = find(render("values.yaml"), "IngressRoute", "zitadel-ingressroute")["spec"]["routes"]
        return [
            Route(
                r["match"],
                r.get("priority", len(r["match"])),
                [m["name"] for m in r["middlewares"]],
                r["services"][0]["name"],
            )
            for r in rules
        ]
    files = ("srdp.yml", "login.yml") if target == "compose-platform" else ("srdp.yml",)
    routers = compose_http(*files)["routers"].values()
    return [Route(r["rule"], r.get("priority", len(r["rule"])), r["middlewares"], r["service"]) for r in routers]


def matches(rule: str, method: str, path: str) -> bool:
    """Evaluate a Traefik rule for a request to the auth host."""
    checks = {
        "Host": lambda value: value == f"auth.{DOMAIN}",
        "Method": lambda value: value == method,
        "Path": lambda value: value == path,
        "PathPrefix": path.startswith,
        "PathRegexp": lambda value: re.search(value, path) is not None,
    }
    expression = re.sub(r"(\w+)\(`([^`]*)`\)", lambda m: str(checks[m[1]](m[2])), rule)
    expression = expression.replace("&&", " and ").replace("||", " or ").replace("!", " not ")
    assert re.fullmatch(r"(True|False|and|or|not|[()\s])+", expression), expression
    # Only the words of the assert above reach eval.
    return eval(expression)  # noqa: S307


def route(target: str, method: str, path: str) -> Route:
    """Return the router that serves this request."""
    return max((r for r in routes(target) if matches(r.rule, method, path)), key=lambda r: r.priority)


def chain(target: str, method: str, path: str) -> list[str]:
    """Return the middlewares of the router that serves this request."""
    return route(target, method, path).middlewares


@pytest.fixture(autouse=True)
def _helm_for_the_chart(request: pytest.FixtureRequest) -> None:
    """Skip the chart cases without helm, as test_chart.py does."""
    if "chart" in request.node.name and shutil.which("helm") is None:
        pytest.skip("needs helm")


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(("method", "path"), ATTEMPTS)
def test_attempt_is_limited(target: str, method: str, path: str) -> None:
    """Each request that checks a password passes the limit."""
    assert LIMIT in chain(target, method, path)


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(("method", "path"), OTHER_REQUESTS)
def test_other_request_is_free(target: str, method: str, path: str) -> None:
    """Pages, assets, discovery, keys and token requests pass without the limit."""
    assert LIMIT not in chain(target, method, path)


@pytest.mark.parametrize("target", TARGETS)
def test_logout_page_is_rewritten(target: str) -> None:
    """A GET of the page that Zitadel shows after a logout goes to the login app."""
    assert "zitadel-logout-done" in chain(target, "GET", "/logout/done")


@pytest.mark.parametrize("target", TARGETS)
def test_post_to_logout_page_goes_to_zitadel(target: str) -> None:
    """A POST to the logout page reaches Zitadel, and not the login app."""
    served = route(target, "POST", "/logout/done")
    assert served.middlewares == ["no-encoded-slash"]
    assert served.service == ("srdp-zitadel" if target == "chart" else "zitadel")


@pytest.mark.parametrize("target", TARGETS)
def test_limited_login_keeps_its_chain(target: str) -> None:
    """A limited request to the login page keeps the other middlewares of that page."""
    limited = chain(target, "POST", "/ui/v2/login/password")
    assert [m for m in limited if m != LIMIT] == chain(target, "GET", "/ui/v2/login/password")


def test_chart_limit_has_the_srdp_values() -> None:
    """The chart counts per address of the connection, with the values of srdp.toml."""
    spec = find(render("values.yaml"), "Middleware", LIMIT)["spec"]
    assert spec == {
        "rateLimit": {
            "average": SETTINGS["login"]["attempts_per_minute"],
            "period": "1m",
            "burst": SETTINGS["login"]["attempts_burst"],
            "sourceCriterion": {"ipStrategy": {"ipv6Subnet": 64}},
        }
    }


def test_chart_limit_is_a_setting() -> None:
    """An operator changes the limit in loginRateLimit."""
    manifests = render("values.yaml", set_values=("loginRateLimit.perMinute=7", "loginRateLimit.burst=8"))
    limit = find(manifests, "Middleware", LIMIT)["spec"]["rateLimit"]
    assert (limit["average"], limit["burst"]) == (7, 8)


def test_compose_limit_matches_the_chart() -> None:
    """Compose counts in the same way. Traefik fills in the two numbers from its environment."""
    limit = compose_http("srdp.yml")["middlewares"][LIMIT]["rateLimit"]
    chart = find(render("values.yaml"), "Middleware", LIMIT)["spec"]["rateLimit"]
    assert limit == {
        **chart,
        "average": '{{ env "SRDP_LOGIN_ATTEMPTS_PER_MINUTE" }}',
        "burst": '{{ env "SRDP_LOGIN_ATTEMPTS_BURST" }}',
    }


def test_compose_defaults_match_srdp_toml() -> None:
    """A docker compose command without just gets the values of srdp.toml."""
    env = yaml.safe_load(COMPOSE_FILE.read_text())["services"]["traefik"]["environment"]
    login = SETTINGS["login"]
    assert env["SRDP_LOGIN_ATTEMPTS_PER_MINUTE"] == (
        f"${{SRDP_LOGIN_ATTEMPTS_PER_MINUTE:-{login['attempts_per_minute']}}}"
    )
    assert env["SRDP_LOGIN_ATTEMPTS_BURST"] == f"${{SRDP_LOGIN_ATTEMPTS_BURST:-{login['attempts_burst']}}}"


def test_srdp_toml_sets_both_targets(tmp_path: Path) -> None:
    """Just gives the numbers of srdp.toml to Compose as environment and to the kind deploy as chart values."""
    if shutil.which("just") is None:
        pytest.skip("needs just")
    shutil.copy(REPO_ROOT / "Justfile", tmp_path)
    toml = (REPO_ROOT / "srdp.toml").read_text()
    toml = re.sub(r"(?m)^attempts_per_minute = .*$", "attempts_per_minute = 7", toml)
    (tmp_path / "srdp.toml").write_text(re.sub(r"(?m)^attempts_burst = .*$", "attempts_burst = 8", toml))
    env = {k: v for k, v in os.environ.items() if not k.startswith("SRDP_")}
    script = 'echo "$SRDP_LOGIN_ATTEMPTS_PER_MINUTE $SRDP_LOGIN_ATTEMPTS_BURST"'
    commands = (["just", "--command", "sh", "-c", script], ["just", "--evaluate", "local_login_args"])
    # Fixed argv: every argument comes from this test.
    outputs = [
        subprocess.run(c, cwd=tmp_path, env=env, capture_output=True, text=True, check=True).stdout.strip()  # noqa: S603
        for c in commands
    ]
    assert outputs == ["7 8", "--set 'loginRateLimit.perMinute=7' --set 'loginRateLimit.burst=8'"]


def test_local_deploy_passes_the_limit() -> None:
    """Both Helm calls of the local kind deploy set the limit, so the second one keeps it."""
    calls = re.findall(r"helm upgrade .*values-local\.yaml.*", (REPO_ROOT / "Justfile").read_text())
    local_calls = [call for call in calls if "{{local_domain_args}}" in call]
    assert len(local_calls) == 2
    assert all("{{local_login_args}}" in call for call in local_calls)


def test_prod_load_balancer_keeps_the_address() -> None:
    """A load balancer reaches only nodes with a Traefik pod, so no hop replaces the address of the client."""
    service = find(render("values.yaml", "values-prod.example.yaml"), "Service", "srdp-traefik")
    assert service["spec"]["externalTrafficPolicy"] == "Local"
