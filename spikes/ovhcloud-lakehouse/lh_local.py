# SPDX-License-Identifier: MPL-2.0
"""Set up the local Polaris and store of the lakehouse spike, and print the settings of its accounts.

It runs in the runner image, which has no ``httpx``, so it cannot import ``lh_api``.
"""

import sys
from collections.abc import Callable

import requests
from pyarrow import fs
from pydantic import BaseModel, ConfigDict, Field, Secret
from pydantic_settings import BaseSettings, SettingsConfigDict

POLARIS_URL = "http://polaris:8181"
CATALOG_PATH = "/api/catalog"
TOKEN_PATH = f"{CATALOG_PATH}/v1/oauth/tokens"
MANAGEMENT_PATH = "/api/management/v1"
REALM = "POLARIS"
CATALOG_NAME = "srdp_spike"
ACCOUNTS = ("writer", "reader", "admin")
SETTING_PREFIX = "LAKEHOUSE_SPIKE_"
BUCKET = "lakehouse"
LOCATION = f"s3://{BUCKET}/warehouse/"
S3_ENDPOINT = "silo:9000"
S3_REGION = "us-east-1"
ADMIN_ROLE = "catalog_admin"
READER_ROLE = "reader"
READER_PRIVILEGES = ("TABLE_READ_DATA", "TABLE_LIST", "NAMESPACE_LIST", "NAMESPACE_READ_PROPERTIES")
REQUEST_SECONDS = 30


class LocalSettings(BaseSettings):
    """The root account of Polaris and the key of the store, read from ``LAKEHOUSE_SPIKE_LOCAL_*``."""

    model_config = SettingsConfigDict(env_prefix="LAKEHOUSE_SPIKE_LOCAL_", extra="ignore", hide_input_in_errors=True)

    root_client_id: str = Field(min_length=1)
    root_client_secret: Secret[str]
    s3_access_key_id: str = Field(min_length=1)
    s3_secret_access_key: Secret[str]


class Credentials(BaseModel):
    """The OAuth2 pair and the S3 key of one account."""

    client_id: str
    client_secret: Secret[str]
    s3_key_id: str
    s3_secret: Secret[str]


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)


class _Token(_Response):
    access_token: Secret[str]


class _Issued(_Response):
    client_id: str = Field(alias="clientId")
    client_secret: Secret[str] = Field(alias="clientSecret")


class _Principal(_Response):
    credentials: _Issued


def set_up(session: requests.Session, settings: LocalSettings) -> dict[str, Credentials]:
    """Create the catalog and one principal with its own principal role per account.

    Args:
        session: The HTTP session to Polaris.
        settings: The root account of Polaris and the key of the store.

    Returns:
        The credentials per account, which all share the key of the store.

    Raises:
        requests.HTTPError: If Polaris refuses a request.
    """
    headers = {"Authorization": f"Bearer {_login(session, settings)}"}

    def call(method: str, path: str, body: dict[str, object]) -> requests.Response:
        url = f"{POLARIS_URL}{MANAGEMENT_PATH}/{path}"
        response = session.request(method, url, json=body, headers=headers, timeout=REQUEST_SECONDS)
        response.raise_for_status()
        return response

    call("POST", "catalogs", {"catalog": _catalog()})
    call("POST", f"catalogs/{CATALOG_NAME}/catalog-roles", {"catalogRole": {"name": READER_ROLE}})
    _grant(call, ADMIN_ROLE, "CATALOG_MANAGE_CONTENT")
    for privilege in READER_PRIVILEGES:
        _grant(call, READER_ROLE, privilege)

    accounts = {}
    for name in ACCOUNTS:
        issued = _Principal.model_validate_json(call("POST", "principals", {"principal": {"name": name}}).content)
        call("POST", "principal-roles", {"principalRole": {"name": name}})
        call("PUT", f"principals/{name}/principal-roles", {"principalRole": {"name": name}})
        role = READER_ROLE if name == READER_ROLE else ADMIN_ROLE
        call("PUT", f"principal-roles/{name}/catalog-roles/{CATALOG_NAME}", {"catalogRole": {"name": role}})
        accounts[name] = Credentials(
            client_id=issued.credentials.client_id,
            client_secret=issued.credentials.client_secret,
            s3_key_id=settings.s3_access_key_id,
            s3_secret=settings.s3_secret_access_key,
        )
    return accounts


def local_settings_lines(accounts: dict[str, Credentials]) -> list[str]:
    """Format the local connection and the credentials as the `KEY=value` lines of ``lh_api``, without SQL."""
    values = {
        "CATALOG_URL": f"{POLARIS_URL}{CATALOG_PATH}",
        "TOKEN_URL": f"{POLARIS_URL}{TOKEN_PATH}",
        "REALM": REALM,
        "WAREHOUSE": CATALOG_NAME,
        "S3_BUCKET": BUCKET,
        "S3_ENDPOINT": S3_ENDPOINT,
        "S3_REGION": S3_REGION,
        "S3_USE_SSL": "false",
    }
    for account, credentials in accounts.items():
        values |= {
            f"{account.upper()}_CLIENT_ID": credentials.client_id,
            f"{account.upper()}_CLIENT_SECRET": credentials.client_secret.get_secret_value(),
            f"{account.upper()}_S3_KEY_ID": credentials.s3_key_id,
            f"{account.upper()}_S3_SECRET": credentials.s3_secret.get_secret_value(),
        }
    return [f"{SETTING_PREFIX}{key}={value}" for key, value in values.items()]


def create_bucket(settings: LocalSettings) -> None:
    """Create the bucket of the warehouse in the local store."""
    store = fs.S3FileSystem(
        access_key=settings.s3_access_key_id,
        secret_key=settings.s3_secret_access_key.get_secret_value(),
        endpoint_override=S3_ENDPOINT,
        scheme="http",
        region=S3_REGION,
        allow_bucket_creation=True,
    )
    store.create_dir(BUCKET)


def _login(session: requests.Session, settings: LocalSettings) -> str:
    form = {
        "grant_type": "client_credentials",
        "client_id": settings.root_client_id,
        "client_secret": settings.root_client_secret.get_secret_value(),
        "scope": "PRINCIPAL_ROLE:ALL",
    }
    response = session.post(f"{POLARIS_URL}{TOKEN_PATH}", data=form, timeout=REQUEST_SECONDS)
    response.raise_for_status()
    return _Token.model_validate_json(response.content).access_token.get_secret_value()


def _catalog() -> dict[str, object]:
    return {
        "type": "INTERNAL",
        "name": CATALOG_NAME,
        "properties": {"default-base-location": LOCATION},
        "storageConfigInfo": {
            "storageType": "S3",
            "allowedLocations": [LOCATION],
            "endpoint": f"http://{S3_ENDPOINT}",
            "pathStyleAccess": True,
            "region": S3_REGION,
            # The local store gives no temporary credentials.
            "stsUnavailable": True,
        },
    }


def _grant(call: Callable[[str, str, dict[str, object]], requests.Response], role: str, privilege: str) -> None:
    grant = {"type": "catalog", "privilege": privilege}
    call("PUT", f"catalogs/{CATALOG_NAME}/catalog-roles/{role}/grants", {"grant": grant})


def main() -> None:
    """Create the bucket, the catalog and the accounts, and print the settings for the secrets file."""
    settings = LocalSettings()
    create_bucket(settings)
    with requests.Session() as session:
        accounts = set_up(session, settings)
    for line in local_settings_lines(accounts):
        sys.stdout.write(f"{line}\n")


if __name__ == "__main__":
    main()
