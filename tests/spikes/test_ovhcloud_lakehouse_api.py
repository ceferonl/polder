# SPDX-License-Identifier: MPL-2.0
"""Spike #631: the client for the managed Lakehouse in OVHcloud API v2."""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from tests.spikes.lakehouse_modules import load

lh_api = load("lh_api")

PROJECT = "project-test"
ADDRESS = "192.0.2.10"
ROOT = f"/v2/publicCloud/project/{PROJECT}"
REGION_PATH = "/reference/managedAnalytics/lakehouse/region/eu-west-par"
HOUSES = "/managedAnalytics/lakehouse"
HOUSE = f"{HOUSES}/lh-1"
USERS = f"{HOUSE}/user"
ROLES = f"{HOUSE}/role"
ASSIGNMENTS = f"{HOUSE}/roleAssignment"
CATALOGS = f"{HOUSE}/catalog"
SCHEMAS = f"{CATALOGS}/cat-1/schema"

type Reply = httpx.Response | dict | list | Callable[[httpx.Request], httpx.Response]


class FakeApi:
    """Play scripted replies per route; the last reply of a route repeats."""

    def __init__(self) -> None:
        """Start without routes and calls."""
        self.routes: dict[tuple[str, str], list[Reply]] = {}
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[tuple[str, dict]] = []

    def on(self, method: str, path: str, *replies: Reply) -> None:
        """Script the replies of a route."""
        self.routes[method, path] = list(replies)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer a request and record it."""
        if request.url.host == "www.ovh.com":
            return httpx.Response(200, json={"access_token": "token"})
        path = request.url.path.removeprefix(ROOT)
        query = f"?{request.url.query.decode()}" if request.url.query else ""
        self.calls.append((request.method, path + query))
        if request.content:
            self.bodies.append((path, json.loads(request.content)["targetSpec"]))
        replies = self.routes.get((request.method, path))
        if replies is None:
            return httpx.Response(500, json={"message": f"unscripted {request.method} {path}"})
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if isinstance(reply, httpx.Response):
            return reply
        if isinstance(reply, dict | list):
            return httpx.Response(200, json=reply)
        return reply(request)

    def client(self) -> httpx.Client:
        """Make a client that talks to this fake."""
        return httpx.Client(transport=httpx.MockTransport(self), base_url=lh_api.API_URL)

    def posts(self) -> list[str]:
        """The paths of the POST requests."""
        return [path for method, path in self.calls if method == "POST"]

    def body(self, path: str) -> dict:
        """The first target specification sent to a path."""
        return next(body for where, body in self.bodies if where == path)


GONE = httpx.Response(404, json={"message": "not found"})


def resource(ident: str, name: str, status: str = "READY", reason: str | None = None, **extra: object) -> dict:
    state: dict = {"name": name, "statusReason": None, **extra}
    if reason:
        state["statusReason"] = {"code": "OPERATION_FAILED", "message": reason}
    return {"id": ident, "resourceStatus": status, "currentState": state, "targetSpec": {"name": name}}


def assignment(status: str, role: str = "role-owner", catalog: str | None = "cat-1") -> dict:
    scope = {"type": "CATALOG", "catalogId": catalog} if catalog else None
    identity = {"id": "u-1", "type": "SERVICE_ACCOUNT"}
    return {
        "id": "ra-1",
        "resourceStatus": status,
        "currentState": {"statusReason": {"code": "OPERATION_FAILED", "message": "no grant"}},
        "targetSpec": {"identity": identity, "roleId": role, "scope": scope},
    }


def connection(*parts: str, catalogs: bool = False) -> dict:
    sections = {
        "iceberg": {"uri": "https://catalog.example.com/api", "tokenUri": "https://catalog.example.com/token"},
        "s3": {"bucket": "bucket-1", "endpoint": "https://s3.example.com", "region": "eu-west-par"},
        "sql": {"uri": "https://sql.example.com"},
    }
    catalog = {"name": "srdp_spike", "warehouse": "wh-1", "sqlCatalog": "lh.srdp_spike"}
    return {
        "realm": "realm-1",
        "catalogs": [catalog] if catalogs else [],
        **{part: sections[part] for part in parts},
    }


def issued(number: int = 1) -> dict:
    return {
        "credentials": {
            "clientId": f"client-{number}",
            "clientSecret": f"hidden-client-{number}",
            "s3": {"accessKey": f"access-{number}", "secretKey": f"hidden-s3-{number}"},
        }
    }


def region(*, restrictions: bool = True, status: str = "AVAILABLE") -> dict:
    return {"name": "eu-west-par", "status": status, "ipRestrictions": restrictions}


def creatable(fake: FakeApi, *, restrictions: bool = True) -> None:
    fake.on("GET", REGION_PATH, region(restrictions=restrictions))
    fake.on("GET", HOUSES, [])
    fake.on("POST", HOUSES, resource("lh-1", "srdp_spike_abc", "CREATING"))


def account_routes(fake: FakeApi) -> None:
    fake.on("GET", USERS, [])
    fake.on("POST", USERS, resource("u-1", "writer", "CREATING"))
    fake.on("GET", f"{USERS}/u-1", resource("u-1", "writer"))
    fake.on(
        "GET",
        ROLES,
        [
            resource("role-owner", "Data Owner", predefinedKey="DATA_OWNER"),
            resource("role-viewer", "Data Viewer", predefinedKey="DATA_VIEWER"),
            resource("role-admin", "Lakehouse Admin", predefinedKey="LAKEHOUSE_ADMIN"),
        ],
    )
    fake.on("GET", CATALOGS, [resource("cat-1", "srdp_spike")])
    fake.on("GET", ASSIGNMENTS, [])
    fake.on("POST", ASSIGNMENTS, assignment("CREATING"))
    fake.on("GET", f"{ASSIGNMENTS}/ra-1", assignment("READY"))
    fake.on("POST", f"{USERS}/u-1/credential", issued())
    fake.on("POST", f"{USERS}/u-1/credentials/revoke", [])


@pytest.fixture
def fake() -> FakeApi:
    return FakeApi()


@pytest.fixture
def api(fake: FakeApi) -> "lh_api.LakehouseApi":
    return lh_api.LakehouseApi(fake.client(), PROJECT, sleep=lambda _: None)


@pytest.fixture
def cli(fake: FakeApi, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> Callable[..., int]:
    monkeypatch.setenv("TF_VAR_service_name", PROJECT)
    monkeypatch.setenv("OVH_CLIENT_ID", "app")
    monkeypatch.setenv("OVH_CLIENT_SECRET", "hidden-app")
    monkeypatch.delenv("LAKEHOUSE_SPIKE_ID", raising=False)
    monkeypatch.setattr(lh_api, "new_client", fake.client)
    monkeypatch.setattr(lh_api.time, "sleep", lambda _: None)
    caplog.set_level(logging.INFO)
    return lambda *argv: lh_api.main(list(argv))


def test_up_refuses_existing_lakehouse(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    creatable(fake)
    fake.on("GET", HOUSES, [resource("lh-0", "other")])

    with pytest.raises(lh_api.LakehouseError, match="already exists"):
        api.create("srdp_spike_abc", ADDRESS)

    assert fake.posts() == []


def test_up_refuses_unavailable_region(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    creatable(fake)
    fake.on("GET", REGION_PATH, region(status="UNAVAILABLE"))

    with pytest.raises(lh_api.LakehouseError, match="UNAVAILABLE"):
        api.create("srdp_spike_abc", ADDRESS)

    assert fake.posts() == []


@pytest.mark.parametrize("options", [[], ["--allowed-ip", "2001:db8::1"]])
def test_up_needs_ipv4_address(fake: FakeApi, cli: Callable[..., int], options: list[str]) -> None:
    """A region with restrictions takes no lakehouse without one IPv4 address."""
    creatable(fake)

    assert cli("up", *options) == 1
    assert fake.posts() == []


def test_up_prints_id_before_waiting(
    fake: FakeApi, cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    creatable(fake)
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc", "ERROR", "broken"))

    assert cli("up", "--allowed-ip", ADDRESS) == 1
    assert capsys.readouterr().out == "LAKEHOUSE_SPIKE_ID=lh-1\n"


def test_up_prints_settings_of_three_accounts(
    fake: FakeApi, cli: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    """Stdout holds only KEY=value lines, with the lakehouse endpoints and every account."""
    creatable(fake)
    account_routes(fake)
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc"))
    fake.on("GET", f"{HOUSE}/connection", connection("iceberg", "s3", "sql", catalogs=True))
    fake.on("POST", f"{USERS}/u-1/credential", issued(1), issued(2), issued(3))

    assert cli("up", "--allowed-ip", ADDRESS) == 0

    lines = capsys.readouterr().out.splitlines()
    settings = dict(line.split("=", 1) for line in lines)
    expected = {
        "ID": "lh-1",
        "CATALOG_URL": "https://catalog.example.com/api",
        "TOKEN_URL": "https://catalog.example.com/token",
        "REALM": "realm-1",
        "WAREHOUSE": "wh-1",
        "SQL_URL": "https://sql.example.com",
        "SQL_CATALOG": "lh.srdp_spike",
        "S3_BUCKET": "bucket-1",
        "S3_ENDPOINT": "s3.example.com",
        "S3_REGION": "eu-west-par",
        "S3_USE_SSL": "true",
    }
    for number, account in enumerate(("WRITER", "READER", "ADMIN"), start=1):
        expected[f"{account}_CLIENT_ID"] = f"client-{number}"
        expected[f"{account}_CLIENT_SECRET"] = f"hidden-client-{number}"
        expected[f"{account}_S3_KEY_ID"] = f"access-{number}"
        expected[f"{account}_S3_SECRET"] = f"hidden-s3-{number}"
    assert settings == {f"LAKEHOUSE_SPIKE_{key}": value for key, value in expected.items()}


def test_wait_ready_polls_until_connection(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    ready = resource("lh-1", "srdp_spike_abc")
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc", "CREATING"), ready)
    fake.on(
        "GET",
        f"{HOUSE}/connection",
        connection("s3", "sql"),
        connection("iceberg", "s3", "sql"),
        connection("iceberg", "s3", "sql", catalogs=True),
    )

    result = api.wait_ready("lh-1", timeout=60)

    assert result.warehouse == "wh-1"
    assert fake.calls.count(("GET", HOUSE)) == 4


def test_wait_ready_reports_error_status(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc", "ERROR", "no capacity"))

    with pytest.raises(lh_api.LakehouseError, match=r"OPERATION_FAILED.*no capacity"):
        api.wait_ready("lh-1", timeout=60)


def test_wait_ready_times_out(fake: FakeApi, api: "lh_api.LakehouseApi", cli: Callable[..., int]) -> None:
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc", "CREATING"))
    fake.on("GET", HOUSES, [resource("lh-1", "srdp_spike_abc", "CREATING")])

    with pytest.raises(lh_api.StillWaitingError):
        api.wait_ready("lh-1", timeout=0)
    assert cli("--timeout", "0", "resume") == 75


@pytest.mark.parametrize("restrictions", [True, False])
def test_ip_restriction_follows_region(fake: FakeApi, api: "lh_api.LakehouseApi", *, restrictions: bool) -> None:
    creatable(fake, restrictions=restrictions)

    api.create("srdp_spike_abc", ADDRESS)

    expected: dict[str, object] = {"name": "srdp_spike_abc", "region": "eu-west-par", "catalog": {"name": "srdp_spike"}}
    if restrictions:
        expected |= {"ipRestrictionsEnabled": True, "ipRestrictions": [{"ip": f"{ADDRESS}/32"}]}
    assert fake.body(HOUSES) == expected


@pytest.mark.parametrize(
    ("role", "scope"),
    [
        ("DATA_OWNER", {"type": "CATALOG", "catalogId": "cat-1"}),
        ("DATA_VIEWER", {"type": "CATALOG", "catalogId": "cat-1"}),
        ("LAKEHOUSE_ADMIN", None),
    ],
)
def test_admin_role_has_no_scope(fake: FakeApi, api: "lh_api.LakehouseApi", role: str, scope: dict | None) -> None:
    account_routes(fake)

    api.create_account("lh-1", "writer", role, timeout=60)

    assert fake.body(ASSIGNMENTS).get("scope") == scope
    assert fake.body(USERS) == {"name": "writer", "type": "SERVICE_ACCOUNT"}


def test_credentials_expire_in_24_hours(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    account_routes(fake)

    api.create_account("lh-1", "writer", "DATA_OWNER", timeout=60)

    body = fake.body(f"{USERS}/u-1/credential")
    ahead = datetime.fromisoformat(body["expiresAt"]) - datetime.now(UTC)
    assert timedelta(hours=23, minutes=59) < ahead <= timedelta(hours=24)
    assert body["s3Access"] is True
    assert body["name"] == "spike"


def test_account_waits_for_user_and_role(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    account_routes(fake)
    states = {"user": "CREATING", "role": "CREATING"}

    def becomes_ready(kind: str, reply: Callable[[str], dict]) -> Callable[[httpx.Request], httpx.Response]:
        def answer(_: httpx.Request) -> httpx.Response:
            status, states[kind] = states[kind], "READY"
            return httpx.Response(200, json=reply(status))

        return answer

    def credential(_: httpx.Request) -> httpx.Response:
        if states != {"user": "READY", "role": "READY"}:
            return httpx.Response(409, json={"message": "not ready"})
        return httpx.Response(200, json=issued())

    fake.on("GET", f"{USERS}/u-1", becomes_ready("user", lambda status: resource("u-1", "writer", status)))
    fake.on("GET", f"{ASSIGNMENTS}/ra-1", becomes_ready("role", assignment))
    fake.on("POST", f"{USERS}/u-1/credential", credential)

    result = api.create_account("lh-1", "writer", "DATA_OWNER", timeout=60)

    assert result.client_id == "client-1"
    assert fake.calls.count(("GET", f"{USERS}/u-1")) == 2
    assert fake.calls.count(("GET", f"{ASSIGNMENTS}/ra-1")) == 2


@pytest.mark.parametrize(
    ("path", "reply", "reason"),
    [
        (f"{USERS}/u-1", resource("u-1", "writer", "ERROR", "no identity"), "no identity"),
        (f"{ASSIGNMENTS}/ra-1", assignment("ERROR"), "no grant"),
    ],
)
def test_account_error_is_reported(
    fake: FakeApi, api: "lh_api.LakehouseApi", path: str, reply: dict, reason: str
) -> None:
    account_routes(fake)
    fake.on("GET", path, reply)

    with pytest.raises(lh_api.LakehouseError, match=reason):
        api.create_account("lh-1", "writer", "DATA_OWNER", timeout=60)


def test_resume_creates_only_missing_parts(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    account_routes(fake)
    fake.on("GET", USERS, [resource("u-1", "writer", "CREATING")])
    fake.on("GET", f"{USERS}/u-1", resource("u-1", "writer", "CREATING"), resource("u-1", "writer"))
    fake.on("GET", ASSIGNMENTS, [assignment("READY")])

    api.create_account("lh-1", "writer", "DATA_OWNER", timeout=60)

    assert fake.posts() == [f"{USERS}/u-1/credentials/revoke", f"{USERS}/u-1/credential"]
    last_get = max(index for index, call in enumerate(fake.calls) if call == ("GET", f"{USERS}/u-1"))
    assert fake.calls.index(("POST", f"{USERS}/u-1/credentials/revoke")) > last_get


def test_resume_repairs_missing_role(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    account_routes(fake)
    fake.on("GET", USERS, [resource("u-1", "writer")])

    api.create_account("lh-1", "writer", "DATA_OWNER", timeout=60)

    assert fake.posts() == [f"{USERS}/u-1/credentials/revoke", ASSIGNMENTS, f"{USERS}/u-1/credential"]


def test_reset_schemas_waits_and_forces(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    fake.on("GET", CATALOGS, [resource("cat-1", "srdp_spike")])
    fake.on("GET", SCHEMAS, [resource("s-1", "bronze")])
    fake.on("DELETE", f"{SCHEMAS}/s-1", resource("s-1", "bronze", "DELETING"))
    fake.on("GET", f"{SCHEMAS}/s-1", resource("s-1", "bronze", "DELETING"), GONE)
    fake.on("POST", SCHEMAS, resource("s-2", "bronze", "CREATING"))
    fake.on("GET", f"{SCHEMAS}/s-2", resource("s-2", "bronze", "CREATING"), resource("s-2", "bronze"))

    api.reset_schemas("lh-1", ["bronze"], timeout=60)

    assert fake.calls[2:] == [
        ("DELETE", f"{SCHEMAS}/s-1?force=true"),
        ("GET", f"{SCHEMAS}/s-1"),
        ("GET", f"{SCHEMAS}/s-1"),
        ("POST", SCHEMAS),
        ("GET", f"{SCHEMAS}/s-2"),
        ("GET", f"{SCHEMAS}/s-2"),
    ]
    assert fake.body(SCHEMAS) == {"name": "bronze"}

    fake.on("GET", SCHEMAS, [])
    fake.on("GET", f"{SCHEMAS}/s-2", resource("s-2", "bronze", "ERROR", "no room"))
    with pytest.raises(lh_api.LakehouseError, match="no room"):
        api.reset_schemas("lh-1", ["bronze"], timeout=60)


def test_reset_schemas_times_out(fake: FakeApi, api: "lh_api.LakehouseApi", cli: Callable[..., int]) -> None:
    fake.on("GET", HOUSES, [resource("lh-1", "srdp_spike_abc")])
    fake.on("GET", CATALOGS, [resource("cat-1", "srdp_spike")])
    fake.on("GET", SCHEMAS, [resource("s-1", "bronze", "CREATING")])
    fake.on("GET", f"{SCHEMAS}/s-1", resource("s-1", "bronze", "CREATING"))

    with pytest.raises(lh_api.StillWaitingError):
        api.reset_schemas("lh-1", ["bronze"], timeout=0)
    assert cli("--timeout", "0", "schemas", "bronze") == 75
    assert [method for method, _ in fake.calls if method != "GET"] == []


def test_destroy_revokes_then_deletes(fake: FakeApi, cli: Callable[..., int], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAKEHOUSE_SPIKE_ID", "lh-1")
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc"), resource("lh-1", "srdp_spike_abc", "DELETING"), GONE)
    fake.on("GET", USERS, [resource("u-1", "writer"), resource("u-2", "reader")])
    fake.on("POST", f"{USERS}/u-1/credentials/revoke", [])
    fake.on("POST", f"{USERS}/u-2/credentials/revoke", [])
    fake.on("DELETE", HOUSE, resource("lh-1", "srdp_spike_abc", "DELETING"))
    fake.on("GET", HOUSES, [])

    assert cli("destroy") == 0

    assert fake.calls == [
        ("GET", HOUSE),
        ("GET", USERS),
        ("POST", f"{USERS}/u-1/credentials/revoke"),
        ("POST", f"{USERS}/u-2/credentials/revoke"),
        ("DELETE", f"{HOUSE}?force=true"),
        ("GET", HOUSE),
        ("GET", HOUSE),
        ("GET", HOUSES),
    ]


def test_destroy_deletes_after_failed_revoke(fake: FakeApi, cli: Callable[..., int]) -> None:
    """A refused revocation does not keep the lakehouse alive."""
    fake.on("GET", HOUSES, [resource("lh-1", "srdp_spike_abc")], [])
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc", "ERROR"), GONE)
    fake.on("GET", USERS, httpx.Response(409, json={"message": "lakehouse in error"}))
    fake.on("DELETE", HOUSE, resource("lh-1", "srdp_spike_abc", "DELETING"))

    assert cli("destroy") == 0
    assert ("DELETE", f"{HOUSE}?force=true") in fake.calls


def test_destroy_finds_lakehouse_by_name(fake: FakeApi, cli: Callable[..., int]) -> None:
    """Without an ID, every lakehouse with the prefix goes, also from a second page."""
    other = resource("lh-9", "production")
    first = httpx.Response(
        200, json=[resource("lh-1", "srdp_spike_abc"), other], headers={"X-Pagination-Cursor-Next": "next"}
    )
    fake.on("GET", HOUSES, first, [resource("lh-2", "srdp_spike_def")], [other])
    for ident, name in (("lh-1", "srdp_spike_abc"), ("lh-2", "srdp_spike_def")):
        fake.on("GET", f"{HOUSES}/{ident}", resource(ident, name, "DELETING"), GONE)

    assert cli("destroy") == 0

    assert [call for call in fake.calls if call[0] != "GET"] == []
    assert ("GET", f"{HOUSES}/lh-2") in fake.calls
    assert ("GET", f"{HOUSES}/lh-9") not in fake.calls


def test_destroy_twice_succeeds(fake: FakeApi, cli: Callable[..., int], monkeypatch: pytest.MonkeyPatch) -> None:
    fake.on("GET", HOUSES, [])
    assert cli("destroy") == 0

    monkeypatch.setenv("LAKEHOUSE_SPIKE_ID", "lh-1")
    fake.on("GET", HOUSE, GONE)
    assert cli("destroy") == 0


def test_destroy_goes_on_by_name_when_the_id_is_gone(
    fake: FakeApi, cli: Callable[..., int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale ID does not hide another spike lakehouse."""
    monkeypatch.setenv("LAKEHOUSE_SPIKE_ID", "lh-1")
    fake.on("GET", HOUSE, GONE)
    other = f"{HOUSES}/lh-2"
    fake.on("GET", HOUSES, [resource("lh-2", "srdp_spike_def"), resource("lh-9", "production")], [])
    fake.on("GET", other, resource("lh-2", "srdp_spike_def"), GONE)
    fake.on("GET", f"{other}/user", [])
    fake.on("DELETE", other, resource("lh-2", "srdp_spike_def", "DELETING"))

    assert cli("destroy") == 0
    assert [path for method, path in fake.calls if method == "DELETE"] == [f"{other}?force=true"]


def test_destroy_stops_on_another_error_for_the_id(
    fake: FakeApi, cli: Callable[..., int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a 404 says that the stored ID is stale."""
    monkeypatch.setenv("LAKEHOUSE_SPIKE_ID", "lh-1")
    fake.on("GET", HOUSE, httpx.Response(500, json={"message": "broken"}))
    fake.on("GET", HOUSES, [])

    assert cli("destroy") == 1
    assert [method for method, _ in fake.calls if method != "GET"] == []


def test_destroy_reports_another_after_the_id(
    fake: FakeApi, cli: Callable[..., int], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Next to the stored ID, another spike lakehouse is reported and not deleted."""
    monkeypatch.setenv("LAKEHOUSE_SPIKE_ID", "lh-1")
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc"), GONE)
    fake.on("GET", USERS, [])
    fake.on("DELETE", HOUSE, resource("lh-1", "srdp_spike_abc", "DELETING"))
    fake.on("GET", HOUSES, [resource("lh-2", "srdp_spike_def")])

    assert cli("destroy") == 1
    assert "still exists: srdp_spike_def" in caplog.text
    assert [path for method, path in fake.calls if method == "DELETE"] == [f"{HOUSE}?force=true"]


@pytest.mark.parametrize("stored", [None, "lh-1"])
def test_destroy_reports_a_lakehouse_without_name(
    fake: FakeApi,
    cli: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    stored: str | None,
) -> None:
    """Without a name it may be the spike lakehouse, so it counts as left and is never deleted by name."""
    if stored:
        monkeypatch.setenv("LAKEHOUSE_SPIKE_ID", stored)
    fake.on("GET", HOUSE, GONE)
    fake.on("GET", HOUSES, [resource("lh-7", "")])

    assert cli("destroy") == 1
    assert "still exists: a lakehouse without a name" in caplog.text
    assert [method for method, _ in fake.calls if method != "GET"] == []


def test_up_takes_the_address_from_the_environment(
    fake: FakeApi, cli: Callable[..., int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The address can stay out of the arguments, which the process list shows."""
    creatable(fake)
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc", "ERROR", "broken"))
    monkeypatch.setenv("LAKEHOUSE_SPIKE_ALLOWED_IP", ADDRESS)

    assert cli("up") == 1
    [spec] = [spec for path, spec in fake.bodies if path == HOUSES]
    assert spec["ipRestrictions"] == [{"ip": f"{ADDRESS}/32"}]


@pytest.mark.parametrize("after", ["READY", "ERROR"])
def test_destroy_reports_leftover(
    fake: FakeApi, cli: Callable[..., int], caplog: pytest.LogCaptureFixture, after: str
) -> None:
    """A failed deletion, or a lakehouse that is still listed, fails with its name."""
    left = resource("lh-1", "srdp_spike_abc", after)
    fake.on("GET", HOUSES, [left])
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc"), GONE if after == "READY" else left)
    fake.on("GET", USERS, [])
    fake.on("DELETE", HOUSE, resource("lh-1", "srdp_spike_abc", "DELETING"))

    assert cli("destroy") == 1
    assert "still exists: srdp_spike_abc" in caplog.text


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(500, json={"message": f"failed for {PROJECT} from {ADDRESS}", **issued()}),
        {"credentials": {"clientSecret": "hidden-client-1", "s3": {"secretKey": "hidden-s3-1"}}},
        httpx.Response(200, text="hidden-client-1"),
    ],
)
def test_errors_hide_secrets(fake: FakeApi, api: "lh_api.LakehouseApi", reply: Reply) -> None:
    """No secret, project number or address shows in the message of an error."""
    account_routes(fake)
    fake.on("POST", f"{USERS}/u-1/credential", reply)

    with pytest.raises(lh_api.LakehouseError) as caught:
        api.create_account("lh-1", "writer", "DATA_OWNER", timeout=60)

    message = str(caught.value)
    assert "credential" in message
    for hidden in ("hidden-", PROJECT, ADDRESS):
        assert hidden not in message


def test_check_only_reads(fake: FakeApi, cli: Callable[..., int], caplog: pytest.LogCaptureFixture) -> None:
    fake.on("GET", REGION_PATH, region())
    fake.on("GET", HOUSES, [resource("lh-1", "srdp_spike_abc")])

    assert cli("check") == 0

    assert {method for method, _ in fake.calls} == {"GET"}
    assert "AVAILABLE" in caplog.text
    assert "srdp_spike_abc" in caplog.text


def test_usage_shows_only_lakehouse_lines(
    fake: FakeApi, cli: Callable[..., int], caplog: pytest.LogCaptureFixture
) -> None:
    usage = {
        "resourcesUsage": [
            {"type": "lakehouse-compute", "totalPrice": 1.5},
            {"type": "volume", "totalPrice": 9.0},
        ]
    }
    fake.on("GET", f"/v1/cloud/project/{PROJECT}/usage/current", usage)

    assert cli("usage") == 0

    assert "lakehouse-compute" in caplog.text
    assert "volume" not in caplog.text


@pytest.mark.parametrize("start", ["UPDATING", "OUT_OF_SYNC", "SUSPENDED", "UNKNOWN"])
@pytest.mark.parametrize("settled", ["READY", "ERROR"])
def test_reset_schemas_remakes_an_unsettled(
    fake: FakeApi, api: "lh_api.LakehouseApi", start: str, settled: str
) -> None:
    """A schema that is neither being made nor deleted loses its data once it settles."""
    fake.on("GET", CATALOGS, [resource("cat-1", "srdp_spike")])
    fake.on("GET", SCHEMAS, [resource("s-1", "bronze", start)])
    fake.on(
        "GET",
        f"{SCHEMAS}/s-1",
        resource("s-1", "bronze", start),
        resource("s-1", "bronze", settled),
        GONE,
    )
    fake.on("DELETE", f"{SCHEMAS}/s-1", resource("s-1", "bronze", "DELETING"))
    fake.on("POST", SCHEMAS, resource("s-2", "bronze", "CREATING"))
    fake.on("GET", f"{SCHEMAS}/s-2", resource("s-2", "bronze"))

    api.reset_schemas("lh-1", ["bronze"], timeout=60)

    assert fake.calls[2:6] == [
        ("GET", f"{SCHEMAS}/s-1"),
        ("GET", f"{SCHEMAS}/s-1"),
        ("DELETE", f"{SCHEMAS}/s-1?force=true"),
        ("GET", f"{SCHEMAS}/s-1"),
    ]
    assert fake.posts() == [SCHEMAS]


def test_unsettled_schema_names_its_state(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    fake.on("GET", CATALOGS, [resource("cat-1", "srdp_spike")])
    fake.on("GET", SCHEMAS, [resource("s-1", "bronze", "OUT_OF_SYNC")])
    fake.on("GET", f"{SCHEMAS}/s-1", resource("s-1", "bronze", "OUT_OF_SYNC"))

    with pytest.raises(lh_api.StillWaitingError, match=r"bronze.*OUT_OF_SYNC"):
        api.reset_schemas("lh-1", ["bronze"], timeout=0)
    assert [method for method, _ in fake.calls if method != "GET"] == []


def test_reset_schemas_in_error_and_deleting(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    """A schema in ERROR is deleted, one in DELETING is only waited for, and both are made again."""
    fake.on("GET", CATALOGS, [resource("cat-1", "srdp_spike")])
    fake.on("GET", SCHEMAS, [resource("s-1", "bronze", "ERROR"), resource("s-2", "silver", "DELETING")])
    fake.on("DELETE", f"{SCHEMAS}/s-1", resource("s-1", "bronze", "DELETING"))
    fake.on("GET", f"{SCHEMAS}/s-1", GONE)
    fake.on("GET", f"{SCHEMAS}/s-2", resource("s-2", "silver", "DELETING"), GONE)
    fake.on("POST", SCHEMAS, resource("s-3", "bronze", "CREATING"), resource("s-4", "silver", "CREATING"))
    fake.on("GET", f"{SCHEMAS}/s-3", resource("s-3", "bronze"))
    fake.on("GET", f"{SCHEMAS}/s-4", resource("s-4", "silver"))

    api.reset_schemas("lh-1", ["bronze", "silver"], timeout=60)

    assert [path for method, path in fake.calls if method == "DELETE"] == [f"{SCHEMAS}/s-1?force=true"]
    assert [spec["name"] for _, spec in fake.bodies] == ["bronze", "silver"]


def test_destroy_tolerates_a_short_error(fake: FakeApi, cli: Callable[..., int]) -> None:
    """A lakehouse in ERROR can still show ERROR just after its DELETE."""
    broken = resource("lh-1", "srdp_spike_abc", "ERROR")
    fake.on("GET", HOUSES, [broken], [])
    fake.on("GET", HOUSE, broken, broken, broken, GONE)
    fake.on("GET", USERS, [])
    fake.on("DELETE", HOUSE, resource("lh-1", "srdp_spike_abc", "DELETING"))

    assert cli("destroy") == 0


def test_error_that_stays_is_not_deleted(fake: FakeApi, api: "lh_api.LakehouseApi") -> None:
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc", "ERROR", "stuck"))
    fake.on("GET", USERS, [])
    fake.on("DELETE", HOUSE, resource("lh-1", "srdp_spike_abc", "DELETING"))

    with pytest.raises(lh_api.LakehouseError, match=r"not deleted.*stuck"):
        api.delete("lh-1", timeout=600)

    after = fake.calls[fake.calls.index(("DELETE", f"{HOUSE}?force=true")) + 1 :]
    assert after == [("GET", HOUSE)] * (lh_api.ERROR_GRACE_POLLS + 1)


def test_destroy_by_name_deletes_a_ready_one(fake: FakeApi, cli: Callable[..., int]) -> None:
    fake.on("GET", HOUSES, [resource("lh-1", "srdp_spike_abc")], [])
    fake.on("GET", HOUSE, resource("lh-1", "srdp_spike_abc"), GONE)
    fake.on("GET", USERS, [])
    fake.on("DELETE", HOUSE, resource("lh-1", "srdp_spike_abc", "DELETING"))

    assert cli("destroy") == 0
    assert [path for method, path in fake.calls if method == "DELETE"] == [f"{HOUSE}?force=true"]


@pytest.mark.parametrize("name", ["TF_VAR_service_name", "OVH_CLIENT_ID", "OVH_CLIENT_SECRET"])
def test_empty_setting_is_refused(
    fake: FakeApi,
    cli: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    name: str,
) -> None:
    monkeypatch.setenv(name, "")

    assert cli("check") == 1
    assert f"set {name}" in caplog.text
    assert fake.calls == []


def test_usage_selects_on_kind_not_name(
    fake: FakeApi, cli: Callable[..., int], caplog: pytest.LogCaptureFixture
) -> None:
    """A bucket with lakehouse in its name is storage, and a section named after the lakehouse counts."""
    usage = {
        "hourlyUsage": {
            "storage": [{"bucketName": "srdp-lakehouse-data", "name": "analytics-1", "type": "storage-standard"}],
            "lakehouse": [{"quantity": 7.5}],
        },
        "monthlyUsage": {"instance": [{"reference": "b3-8", "planCode": "data-analytics.b3-8", "name": "x"}]},
    }
    fake.on("GET", f"/v1/cloud/project/{PROJECT}/usage/current", usage)

    assert cli("usage") == 0

    assert '{"lakehouse": [{"quantity": 7.5}]}' in caplog.text
    assert "data-analytics.b3-8" in caplog.text
    assert "srdp-lakehouse-data" not in caplog.text


def test_usage_without_match_names_the_sections(
    fake: FakeApi, cli: Callable[..., int], caplog: pytest.LogCaptureFixture
) -> None:
    usage = {"hourlyUsage": {"storage": [{"bucketName": "my-lakehouse"}]}, "resourcesUsage": [], "totalPrice": 9}
    fake.on("GET", f"/v1/cloud/project/{PROJECT}/usage/current", usage)

    assert cli("usage") == 0

    assert "no lakehouse or analytics usage" in caplog.text
    assert "hourlyUsage, resourcesUsage, totalPrice" in caplog.text
    assert "my-lakehouse" not in caplog.text


def test_usage_shows_no_resource_id(fake: FakeApi, cli: Callable[..., int], caplog: pytest.LogCaptureFixture) -> None:
    ids = ["0f8fad5b-d9cb-469f-a165-70867728950e", "a" * 32]
    usage = {"resourcesUsage": [{"type": "lakehouse-compute", "resourceId": ids[0], "planId": ids[1]}]}
    fake.on("GET", f"/v1/cloud/project/{PROJECT}/usage/current", usage)

    assert cli("usage") == 0

    assert "lakehouse-compute" in caplog.text
    assert not [value for value in ids if value in caplog.text]
