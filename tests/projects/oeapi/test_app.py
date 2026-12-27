# SPDX-License-Identifier: MPL-2.0
"""Tests of the OEAPI API entry point."""

import importlib
import sys

import anyio
import duckdb
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import ValidationError
from tests.oeapi.conftest import ISSUER, PROJECT, ROLE_CLAIM, FakeKeys, mint

from hr_model.oeapi_source import HrOeapiSource
from srdp.api import main

SETTINGS_ENV = ("OEAPI_ISSUER", "OEAPI_PROJECT_ID", "OEAPI_JWKS_URL")
CLOSED_PORT = "1"


@pytest.fixture
def fresh_import(monkeypatch):
    """Import `api.app` anew, with no OEAPI settings in the environment."""
    for name in SETTINGS_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ODS_PG_USER", "ods_reader")
    monkeypatch.setenv("ODS_PG_PASSWORD", "synthetic")
    monkeypatch.delitem(sys.modules, "api.app", raising=False)
    return lambda: importlib.import_module("api.app")


def test_missing_setting_stops_the_app(fresh_import, monkeypatch):
    """Without OEAPI_JWKS_URL the app module does not load."""
    monkeypatch.setenv("OEAPI_ISSUER", "https://auth.example.test")
    monkeypatch.setenv("OEAPI_PROJECT_ID", "project-1")
    with pytest.raises(ValidationError):
        fresh_import()


def test_app_mounts_the_oeapi_routes(fresh_import, monkeypatch):
    """With every setting the OpenAPI document lists the OEAPI and core routes."""
    monkeypatch.setenv("OEAPI_ISSUER", "https://auth.example.test")
    monkeypatch.setenv("OEAPI_PROJECT_ID", "project-1")
    monkeypatch.setenv("OEAPI_JWKS_URL", "https://auth.example.test/oauth/v2/keys")
    paths = set(fresh_import().app.openapi()["paths"])
    assert {"/persons", "/persons/{person_id}", "/organisations", "/organisations/{organisation_id}"} <= paths
    assert "/catalog/tables" in paths
    assert isinstance(sys.modules["api.app"].source, HrOeapiSource)


@pytest.mark.parametrize(("role", "status"), [("hr-reader", 200), ("other", 403)])
def test_app_requires_hr_reader(fresh_import, monkeypatch, rsa_key: rsa.RSAPrivateKey, role: str, status: int) -> None:
    """The app serves /persons only to a token with the role hr-reader."""
    monkeypatch.setenv("OEAPI_ISSUER", ISSUER)
    monkeypatch.setenv("OEAPI_PROJECT_ID", PROJECT)
    monkeypatch.setenv("OEAPI_JWKS_URL", f"{ISSUER}/oauth/v2/keys")
    keys = FakeKeys(rsa_key)
    monkeypatch.setattr(
        jwt.PyJWKClient, "get_signing_key_from_jwt", lambda _, token: keys.get_signing_key_from_jwt(token)
    )
    app = fresh_import().app
    headers = {"Authorization": "Bearer " + mint({ROLE_CLAIM: {role: {}}}, rsa_key)}

    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
            return await http.get("/persons", params={"affiliations": "guest"}, headers=headers)

    assert anyio.run(run).status_code == status


@pytest.mark.parametrize(
    ("table", "status"),
    [("gold/hr_contract", 404), ("platinum/fte_per_ou", 404), ("silver/hr_person", 403), ("gold/other", 403)],
)
def test_hr_reader_tables(fresh_import, monkeypatch, rsa_key: rsa.RSAPrivateKey, table: str, status: int) -> None:
    """hr-reader passes the check for gold HR tables and fte_per_ou only. The empty lake then gives 404."""
    monkeypatch.setenv("OEAPI_ISSUER", ISSUER)
    monkeypatch.setenv("OEAPI_PROJECT_ID", PROJECT)
    monkeypatch.setenv("OEAPI_JWKS_URL", f"{ISSUER}/oauth/v2/keys")
    keys = FakeKeys(rsa_key)
    monkeypatch.setattr(
        jwt.PyJWKClient, "get_signing_key_from_jwt", lambda _, token: keys.get_signing_key_from_jwt(token)
    )
    lake = duckdb.connect()
    lake.execute("ATTACH ':memory:' AS ducklake")
    monkeypatch.setattr(main, "_conn", lake)
    app = fresh_import().app
    headers = {"Authorization": "Bearer " + mint({ROLE_CLAIM: {"hr-reader": {}}}, rsa_key)}

    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as http:
            return await http.get(f"/catalog/tables/{table}/preview", headers=headers)

    assert anyio.run(run).status_code == status


def test_app_starts_without_ods(fresh_import, monkeypatch):
    """With the ODS port closed the app module still loads, because the pool is built on the first request."""
    monkeypatch.setenv("OEAPI_ISSUER", "https://auth.example.test")
    monkeypatch.setenv("OEAPI_PROJECT_ID", "project-1")
    monkeypatch.setenv("OEAPI_JWKS_URL", "https://auth.example.test/oauth/v2/keys")
    monkeypatch.setenv("ODS_PG_HOST", "127.0.0.1")
    monkeypatch.setenv("ODS_PG_PORT", CLOSED_PORT)
    assert fresh_import().app is not None
