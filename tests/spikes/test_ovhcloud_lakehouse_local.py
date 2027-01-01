# SPDX-License-Identifier: MPL-2.0
import json as json_module

import requests
from tests.spikes.lakehouse_modules import load

lh_api = load("lh_api")
lh_local = load("lh_local")

SETTINGS = lh_local.LocalSettings(
    root_client_id="root",
    root_client_secret="root-value",  # noqa: S106 - a test value
    s3_access_key_id="s3-id",
    s3_secret_access_key="s3-value",  # noqa: S106 - a test value
)


class Polaris:
    """A session to a Polaris that records each management call."""

    def __init__(self) -> None:
        """Start without calls."""
        self.calls: list[tuple[str, str, dict]] = []

    def post(self, _url: str, **_: object) -> requests.Response:
        """Issue a token."""
        return answer({"access_token": "token"})

    def request(self, method: str, url: str, *, json: dict, **_: object) -> requests.Response:
        """Record a management call, and issue a credential for a principal."""
        path = url.removeprefix(f"{lh_local.POLARIS_URL}/api/management/v1/")
        self.calls.append((method, path, json))
        if path != "principals":
            return answer({})
        name = json["principal"]["name"]
        return answer({"credentials": {"clientId": f"id-{name}", "clientSecret": name}})


def answer(body: dict) -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response._content = json_module.dumps(body).encode()
    return response


def grants(polaris: Polaris, role: str) -> set[str]:
    path = f"catalogs/srdp_spike/catalog-roles/{role}/grants"
    return {body["grant"]["privilege"] for _, called, body in polaris.calls if called == path}


def test_reader_only_gets_read_privileges() -> None:
    polaris = Polaris()
    lh_local.set_up(polaris, SETTINGS)
    assert grants(polaris, "reader") == {"TABLE_READ_DATA", "TABLE_LIST", "NAMESPACE_LIST", "NAMESPACE_READ_PROPERTIES"}
    assert grants(polaris, "catalog_admin") == {"CATALOG_MANAGE_CONTENT"}
    roles = {
        path.split("/")[1]: body["catalogRole"]["name"]
        for method, path, body in polaris.calls
        if method == "PUT" and path.startswith("principal-roles/")
    }
    assert roles == {"writer": "catalog_admin", "reader": "reader", "admin": "catalog_admin"}


def test_lines_mirror_the_cloud_settings() -> None:
    accounts = lh_local.set_up(Polaris(), SETTINGS)
    lines = lh_local.local_settings_lines(accounts)
    local = dict(line.removeprefix(lh_api.SETTING_PREFIX).split("=", 1) for line in lines)
    connection = lh_api.Connection(
        **{name: local.get(name.upper(), "") for name in lh_api.Connection.model_fields},
    )
    cloud = lh_api.settings_lines(connection, {name: lh_api.Credentials(**vars(accounts[name])) for name in accounts})
    expected = [line for line in cloud if "_SQL_" not in line]
    assert lines == [line.replace("_S3_USE_SSL=true", "_S3_USE_SSL=false") for line in expected]
    assert tuple(accounts) == tuple(lh_api.ACCOUNTS)
    assert local["WAREHOUSE"] == lh_api.CATALOG_NAME
    assert local["READER_CLIENT_ID"] == "id-reader"
