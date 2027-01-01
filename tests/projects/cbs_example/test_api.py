# SPDX-License-Identifier: MPL-2.0
"""Role check of the ingest route of the example project."""

import importlib.util
from pathlib import Path
from types import ModuleType

import anyio
import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from tests.oeapi.conftest import ROLE_CLAIM, FakeKeys, mint, settings

from srdp.api.access import ADMIN_ROLE, CatalogAccess
from srdp.oeapi.auth import TokenValidator

APP = Path(__file__).resolve().parents[3] / "projects" / "cbs-example" / "api" / "app.py"
INCOME = {"rows": [{"province": "Utrecht", "avg_disposable_income_k_eur": 50.1}]}


@pytest.fixture
def cbs_api(monkeypatch: pytest.MonkeyPatch, rsa_key: rsa.RSAPrivateKey) -> ModuleType:
    """Load the app with the role check on, and a Dagster that starts every run."""
    monkeypatch.delenv("OEAPI_PROJECT_ID", raising=False)
    spec = importlib.util.spec_from_file_location("cbs_example_api", APP)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    async def launch(_query: str, _variables: dict) -> dict:
        return {"launchRun": {"__typename": "LaunchRunSuccess", "run": {"runId": "run-1"}}}

    monkeypatch.setattr(module, "dagster_graphql", launch)
    module.app.state.access = CatalogAccess(TokenValidator(settings(), FakeKeys(rsa_key), ADMIN_ROLE))
    return module


def post_income(module: ModuleType, headers: dict[str, str]) -> httpx.Response:
    """Send one income row to the app."""

    async def run() -> httpx.Response:
        transport = httpx.ASGITransport(app=module.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            return await client.post("/ingest/income", json=INCOME, headers=headers)

    return anyio.run(run)


@pytest.mark.parametrize(
    ("role", "status"), [("other", 403), ("hr-reader", 403), ("platform-user", 403), ("platform-admin", 200)]
)
def test_ingest_needs_the_admin_role(cbs_api: ModuleType, rsa_key: rsa.RSAPrivateKey, role: str, status: int) -> None:
    """The route writes to the lake, so the base role is not enough."""
    token = mint({ROLE_CLAIM: {role: {}}}, rsa_key)
    response = post_income(cbs_api, {"Authorization": f"Bearer {token}"})
    assert response.status_code == status
    assert (response.json().get("run_id") == "run-1") == (status == 200)


def test_ingest_without_token_is_401(cbs_api: ModuleType) -> None:
    """A call from inside the network also needs a token."""
    assert post_income(cbs_api, {}).status_code == 401
