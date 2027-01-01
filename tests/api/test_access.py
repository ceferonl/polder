# SPDX-License-Identifier: MPL-2.0
"""Role checks of the catalog routes and of the route that Traefik asks for a role."""

from itertools import chain

import anyio
import duckdb
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from tests.oeapi.conftest import ROLE_CLAIM, FakeKeys, mint, settings

from srdp.api import main
from srdp.api.access import CatalogAccess, TableRule
from srdp.oeapi.auth import TokenValidator, optional_validator

RULES = (TableRule(schema_name="gold", table="hr_*", role="hr-reader"),)
HR_ROUTE = "/catalog/tables/{schema}/{table}"
HR_TABLE = "/catalog/tables/gold/hr_employee"
OTHER_TABLE = "/catalog/tables/silver/hr_person"
GATE = "/authorize?role=platform-admin&role=hr-reader"
BASE_ROUTES = ("/catalog/schemas", "/catalog/tables", "/dagster/runs", "/dagster/assets")


@pytest.fixture(autouse=True)
def lake(monkeypatch):
    """Stand in for the lake with one gold and one silver HR table."""
    conn = duckdb.connect()
    conn.execute("ATTACH ':memory:' AS ducklake")
    for name in ("gold.hr_employee", "silver.hr_person"):
        conn.execute(f"CREATE SCHEMA ducklake.{name.split('.')[0]}")
        conn.execute(f"CREATE TABLE ducklake.{name} AS SELECT 1 AS x")
    monkeypatch.setattr(main, "_conn", conn)
    yield
    conn.close()


@pytest.fixture(autouse=True)
def dagster(monkeypatch):
    """Stand in for Dagster without runs and assets."""

    async def no_runs(_query: str, _variables: dict | None = None) -> dict:
        return {"runsOrError": {"results": []}, "assetsOrError": {"nodes": []}}

    monkeypatch.setattr(main, "dagster_graphql", no_runs)


@pytest.fixture
def app(rsa_key: rsa.RSAPrivateKey) -> FastAPI:
    """The API with the role check on, and one rule for the gold HR tables."""
    validator = TokenValidator(settings(), FakeKeys(rsa_key), "platform-admin")
    return main.create_app(access=CatalogAccess(validator, RULES))


def get(app: FastAPI, path: str, headers: dict[str, str] | None = None) -> httpx.Response:
    """Send one GET to the app."""

    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            return await client.get(path, headers=headers)

    return anyio.run(run)


def bearer(key: rsa.RSAPrivateKey, *roles: str) -> dict[str, str]:
    """Return the Authorization header of a user with these roles."""
    return {"Authorization": "Bearer " + mint({ROLE_CLAIM: {role: {} for role in roles}}, key)}


@pytest.mark.parametrize("path", [HR_TABLE, f"{HR_TABLE}/preview", GATE, *BASE_ROUTES])
def test_no_token_is_401(app: FastAPI, path: str) -> None:
    """Without a token nobody gets rows, a row count or a role."""
    assert get(app, path).status_code == 401


@pytest.mark.parametrize(
    ("path", "roles", "status"),
    [
        (HR_TABLE, (), 403),
        (HR_TABLE, ("other",), 403),
        (HR_TABLE, ("hr-reader",), 200),
        (HR_TABLE, ("platform-admin",), 200),
        (OTHER_TABLE, ("hr-reader",), 403),
        (OTHER_TABLE, ("platform-admin",), 200),
        ("/catalog/tables/GOLD/HR_EMPLOYEE", ("hr-reader",), 403),
        ("/catalog/tables/gold/nope", ("hr-reader",), 403),
        ("/catalog/tables/gold/hr_nope", ("hr-reader",), 404),
    ],
)
@pytest.mark.parametrize("suffix", ["", "/preview"])
def test_role_decides_per_table(  # noqa: PLR0917
    app: FastAPI, rsa_key: rsa.RSAPrivateKey, path: str, roles: tuple[str, ...], status: int, suffix: str
) -> None:
    """A table without a rule is for the admin, and a rule opens a table for its role too."""
    assert get(app, path + suffix, bearer(rsa_key, *roles)).status_code == status


def test_refused_preview_holds_no_rows(app: FastAPI, rsa_key: rsa.RSAPrivateKey) -> None:
    """The body of a 403 has the reason and no rows."""
    assert get(app, f"{HR_TABLE}/preview", bearer(rsa_key)).json() == {"detail": "Forbidden"}


def test_forwarded_token_counts(app: FastAPI, rsa_key: rsa.RSAPrivateKey) -> None:
    """The access token that Traefik forwards for a browser works like a bearer token."""
    token = mint({ROLE_CLAIM: {"hr-reader": {}}}, rsa_key)
    assert get(app, HR_TABLE, {"X-Auth-Request-Access-Token": token}).status_code == 200


def test_forged_forwarded_token_is_401(app: FastAPI) -> None:
    """A forwarded token signed with another key gives no access."""
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = mint({ROLE_CLAIM: {"platform-admin": {}}}, other)
    assert get(app, HR_TABLE, {"X-Auth-Request-Access-Token": token}).status_code == 401


@pytest.mark.parametrize("path", [HR_TABLE, f"{HR_TABLE}/preview", f"{OTHER_TABLE}/preview", GATE, *BASE_ROUTES])
@pytest.mark.parametrize("audience", [["other"], ["client-x"], []])
@pytest.mark.parametrize("header", ["Authorization", "X-Auth-Request-Access-Token"])
def test_foreign_audience_is_401(
    app: FastAPI, rsa_key: rsa.RSAPrivateKey, path: str, audience: list[str], header: str
) -> None:
    """A token for another audience opens no table and passes no gate, whatever roles it holds."""
    token = mint({"aud": audience, ROLE_CLAIM: {"platform-admin": {}, "hr-reader": {}}}, rsa_key)
    value = f"Bearer {token}" if header == "Authorization" else token
    response = get(app, path, {header: value})
    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}


@pytest.mark.parametrize("path", BASE_ROUTES)
@pytest.mark.parametrize(
    ("roles", "status"),
    [((), 403), (("other",), 403), (("hr-reader",), 403), (("platform-user",), 200), (("platform-admin",), 200)],
)
def test_names_and_runs_need_the_base_role(
    app: FastAPI, rsa_key: rsa.RSAPrivateKey, path: str, roles: tuple[str, ...], status: int
) -> None:
    """Names, runs and assets are for platform-user and the administrator, and not for hr-reader alone."""
    assert get(app, path, bearer(rsa_key, *roles)).status_code == status


def test_base_role_reads_no_rows(app: FastAPI, rsa_key: rsa.RSAPrivateKey) -> None:
    """platform-user sees the name of a table, and not its columns or rows."""
    assert get(app, HR_TABLE, bearer(rsa_key, "platform-user")).status_code == 403


def open_routes(app: FastAPI) -> set[str]:
    """Return the paths that answer a caller without a token with something else than 401."""
    included = [route.original_router.routes for route in app.routes if hasattr(route, "original_router")]
    paths = {route.path for route in [*app.routes, *chain.from_iterable(included)] if hasattr(route, "path")}
    assert paths >= {HR_ROUTE, *BASE_ROUTES}
    values = {"{schema}": "gold", "{table}": "hr_employee"}
    opened = set()
    for path in paths:
        url = path
        for name, value in values.items():
            url = url.replace(name, value)
        if get(app, url).status_code != 401:
            opened.add(path)
    return opened


def test_new_route_needs_a_role(app: FastAPI) -> None:
    """A new platform route without a role check fails here. Traefik asks for a role on each of these paths too."""
    docs = {"/docs", "/docs/oauth2-redirect", "/openapi.json", "/redoc"}
    # /token shows only the token of the caller, and /authorize without a role gives 422.
    assert open_routes(app) == {"/health", "/token", "/authorize", *docs}


@pytest.mark.parametrize(("roles", "status"), [((), 403), (("other",), 403), (("hr-reader",), 204)])
def test_gate_asks_for_one_role(app: FastAPI, rsa_key: rsa.RSAPrivateKey, roles: tuple[str, ...], status: int) -> None:
    """The gate lets a user pass who has one of the roles in the address."""
    assert get(app, GATE, bearer(rsa_key, *roles)).status_code == status


def test_gate_refuses_the_other_role(app: FastAPI, rsa_key: rsa.RSAPrivateKey) -> None:
    """hr-reader does not open a service for administrators."""
    response = get(app, "/authorize?role=platform-admin", bearer(rsa_key, "hr-reader"))
    assert response.status_code == 403
    assert "platform-admin" in response.text
    assert 'href="/oauth2/sign_in?rd=/"' in response.text


def test_gate_without_role_refuses(app: FastAPI, rsa_key: rsa.RSAPrivateKey) -> None:
    """An address without a role lets nobody pass."""
    assert get(app, "/authorize", bearer(rsa_key, "platform-admin")).status_code == 422


def test_gate_escapes_the_role(app: FastAPI, rsa_key: rsa.RSAPrivateKey) -> None:
    """A role name from the address cannot add markup to the page."""
    assert "<script>" not in get(app, "/authorize?role=<script>", bearer(rsa_key)).text


@pytest.mark.parametrize("path", [HR_TABLE, f"{HR_TABLE}/preview", GATE, *BASE_ROUTES])
def test_without_validator_all_is_closed(rsa_key: rsa.RSAPrivateKey, path: str) -> None:
    """An API without a project ID starts, and gives no rows and no role."""
    app = main.create_app()
    assert get(app, path, bearer(rsa_key, "platform-admin")).status_code == 503
    assert get(app, "/health").status_code == 200


def test_unreachable_keys_close_the_gate() -> None:
    """When Zitadel gives no keys, the gate answers 503."""
    keys = FakeKeys(error=jwt.PyJWKClientConnectionError("down"))
    app = main.create_app(access=CatalogAccess(TokenValidator(settings(), keys, "platform-admin")))
    assert get(app, GATE, {"Authorization": "Bearer x"}).status_code == 503


@pytest.mark.parametrize("project_id", [None, ""])
def test_no_project_id_gives_no_validator(monkeypatch: pytest.MonkeyPatch, project_id: str | None) -> None:
    """Before the setup of Zitadel there is no project ID, and the API must still start."""
    monkeypatch.delenv("OEAPI_PROJECT_ID", raising=False)
    if project_id is not None:
        monkeypatch.setenv("OEAPI_PROJECT_ID", project_id)
    assert optional_validator("platform-admin") is None


def test_project_id_gives_a_validator(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a project ID the settings of the token check are complete."""
    monkeypatch.setenv("OEAPI_PROJECT_ID", "project-1")
    monkeypatch.setenv("OEAPI_ISSUER", "https://auth.example.test")
    monkeypatch.setenv("OEAPI_JWKS_URL", "https://auth.example.test/oauth/v2/keys")
    assert isinstance(optional_validator("platform-admin"), TokenValidator)
