# SPDX-License-Identifier: MPL-2.0
"""Manage the spike lakehouse through OVHcloud API v2."""

import argparse
import ipaddress
import json
import logging
import re
import secrets
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, Secret, TypeAdapter, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

API_URL = "https://eu.api.ovh.com/v2"
USAGE_URL = "https://eu.api.ovh.com/v1/cloud/project/{project_id}/usage/current"
TOKEN_URL = "https://www.ovh.com/auth/oauth2/token"  # noqa: S105
REGION = "eu-west-par"
NAME_PREFIX = "srdp_spike_"
CATALOG_NAME = "srdp_spike"
STILL_WAITING = 75  # exit code

ACCOUNTS = {"writer": "DATA_OWNER", "reader": "DATA_VIEWER", "admin": "LAKEHOUSE_ADMIN"}
UNSCOPED_ROLE = "LAKEHOUSE_ADMIN"
CREDENTIAL_NAME = "spike"
CREDENTIAL_LIFETIME = timedelta(hours=24)
POLL_SECONDS = 10
REQUEST_SECONDS = 30
# Below the 540 seconds that a recipe may take.
DEFAULT_TIMEOUT = 480
SETTING_PREFIX = "LAKEHOUSE_SPIKE_"
# A resource that was in ERROR before its DELETE can show ERROR for a moment after it: 60 seconds.
ERROR_GRACE_POLLS = 6
# A schema in one of these states is being made or deleted, so it holds no old data.
BUSY_SCHEMA = frozenset({"CREATING", "CREATION_PLANNED", "DELETING"})
SETTLED = frozenset({"READY", "ERROR"})
USAGE_WORDS = re.compile("lakehouse|analytics", re.IGNORECASE)
# Fields that say what a usage line is about, unlike a name that someone chose.
KIND_FIELDS = frozenset(
    {"category", "flavor", "kind", "planCode", "product", "reference", "service", "serviceType", "type"}
)

LOG = logging.getLogger("lh_api")
# A UUID, or 32 hex digits.
_RESOURCE_ID = re.compile(r"\b(?:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|[0-9a-f]{32})\b", re.IGNORECASE)


class LakehouseError(RuntimeError):
    """An OVHcloud Lakehouse operation failed."""


class NotFoundError(LakehouseError):
    """The API has no resource at the path."""


class StillWaitingError(LakehouseError):
    """A resource is not done yet; run the command again."""


class WireModel(BaseModel):
    """Part of an API response, which never shows its input in a validation error."""

    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)


class Region(WireModel):
    """A region where a lakehouse can run."""

    name: str
    status: str
    ip_restrictions: bool = Field(alias="ipRestrictions")


class StatusReason(WireModel):
    """Why a resource is in ERROR."""

    code: str
    message: str


class CurrentState(WireModel):
    """The state of a resource, as the service computes it."""

    name: str | None = None
    status_reason: StatusReason | None = Field(default=None, alias="statusReason")
    predefined_key: str | None = Field(default=None, alias="predefinedKey")


class Identity(WireModel):
    """The identity of a role assignment."""

    id: str


class Scope(WireModel):
    """The catalog that limits a role assignment."""

    catalog_id: str = Field(alias="catalogId")


class TargetSpec(WireModel):
    """The requested specification of a resource."""

    name: str | None = None
    identity: Identity | None = None
    role_id: str | None = Field(default=None, alias="roleId")
    scope: Scope | None = None


class Resource(WireModel):
    """A resource of API v2: catalog, schema, user, role or role assignment."""

    id: str
    resource_status: str = Field(alias="resourceStatus")
    current: CurrentState = Field(alias="currentState")
    target: TargetSpec = Field(alias="targetSpec", default_factory=TargetSpec)

    @property
    def status(self) -> str:
        """The readiness of the resource, such as READY."""
        return self.resource_status

    @property
    def name(self) -> str:
        """The name of the resource, empty when it has none."""
        return self.target.name or self.current.name or ""

    @property
    def status_reason(self) -> str:
        """The code and message of the error, empty without one."""
        reason = self.current.status_reason
        return f"{reason.code}: {reason.message}" if reason else ""


class Lakehouse(Resource):
    """A managed lakehouse."""


class IcebergSection(WireModel):
    """The Iceberg REST endpoints of a lakehouse."""

    uri: str
    token_uri: str = Field(alias="tokenUri")


class S3Section(WireModel):
    """The object storage of a lakehouse."""

    bucket: str
    endpoint: str
    region: str


class SqlSection(WireModel):
    """The SQL endpoint of a lakehouse."""

    uri: str


class CatalogEntry(WireModel):
    """A catalog as clients name it."""

    name: str
    warehouse: str | None = None
    sql_catalog: str | None = Field(default=None, alias="sqlCatalog")


class ConnectionState(WireModel):
    """The connection response; a part is absent until the region reports it."""

    realm: str | None = None
    iceberg: IcebergSection | None = None
    s3: S3Section | None = None
    sql: SqlSection | None = None
    catalogs: list[CatalogEntry] = []


class Connection(BaseModel):
    """What a client needs to reach the lakehouse, except the credentials."""

    catalog_url: str
    token_url: str
    realm: str
    warehouse: str
    sql_url: str
    sql_catalog: str
    s3_bucket: str
    s3_endpoint: str
    s3_region: str


class Credentials(BaseModel):
    """The OAuth2 pair and the S3 key of one account."""

    client_id: str
    client_secret: Secret[str]
    s3_key_id: str
    s3_secret: Secret[str]


class IssuedS3Key(WireModel):
    """The S3 key in the response that issues a credential."""

    access_key: str = Field(alias="accessKey")
    secret_key: Secret[str] = Field(alias="secretKey")


class IssuedSecrets(WireModel):
    """The secrets in the response that issues a credential."""

    client_id: str = Field(alias="clientId")
    client_secret: Secret[str] = Field(alias="clientSecret")
    s3: IssuedS3Key


class IssuedCredential(WireModel):
    """The response of a new credential."""

    credentials: IssuedSecrets


class Token(WireModel):
    """The response of a login."""

    access_token: Secret[str]


class Settings(BaseSettings):
    """The API account and the project, from the environment."""

    # An empty value counts as not set: an empty project number would mangle every redacted message.
    model_config = SettingsConfigDict(env_ignore_empty=True, hide_input_in_errors=True)

    project_id: str = Field(validation_alias="TF_VAR_service_name")
    client_id: str = Field(validation_alias="OVH_CLIENT_ID")
    client_secret: Secret[str] = Field(validation_alias="OVH_CLIENT_SECRET")
    lakehouse_id: str | None = Field(default=None, validation_alias="LAKEHOUSE_SPIKE_ID")
    allowed_ip: str | None = Field(default=None, validation_alias="LAKEHOUSE_SPIKE_ALLOWED_IP")


def _redact(text: str, project_id: str) -> str:
    """Remove the project number and IPv4 addresses from a message of the service."""
    return re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<address>", text.replace(project_id, "<project-id>"))


def _parse[Model](kind: TypeAdapter[Model], response: httpx.Response, what: str) -> Model:
    """Read a response as `kind`; the error names fields and never values."""
    try:
        return kind.validate_json(response.content)
    except ValidationError as err:
        fields = sorted({".".join(str(part) for part in error["loc"]) or error["type"] for error in err.errors()})
        msg = f"unexpected response from {what}: {', '.join(fields)}"
        # The cause holds the response, which can hold secrets.
        raise LakehouseError(msg) from None


class LakehouseApi:
    """The managed Lakehouse of one Public Cloud project.

    Each `timeout` is in seconds and covers all waits of the call.
    """

    def __init__(self, client: httpx.Client, project_id: str, sleep: Callable[[float], None] = time.sleep) -> None:
        """Store the authorised client, the project and the wait function."""
        self._client = client
        self._project_id = project_id
        self._sleep = sleep
        self._root = f"/publicCloud/project/{project_id}"
        self._houses = f"{self._root}/managedAnalytics/lakehouse"

    def region(self) -> Region:
        """Read the status and the capabilities of the region."""
        return self._get(f"{self._root}/reference/managedAnalytics/lakehouse/region/{REGION}", Region)

    def lakehouses(self) -> list[Lakehouse]:
        """List every lakehouse of the project."""
        return list(self._list(self._houses, Lakehouse))

    def create(self, name: str, allowed_ip: str | None) -> str:
        """Request a lakehouse with the spike catalog.

        Args:
            name: Name of the lakehouse.
            allowed_ip: IPv4 address that may reach it, where the region can restrict addresses.

        Returns:
            The ID of the lakehouse.

        Raises:
            LakehouseError: The region is not available, a lakehouse exists, or the address is missing or not IPv4.
        """
        region = self.region()
        if region.status != "AVAILABLE":
            msg = f"region {REGION} is {region.status}"
            raise LakehouseError(msg)
        if existing := self.lakehouses():
            msg = f"a lakehouse already exists: {', '.join(house.name for house in existing)}"
            raise LakehouseError(msg)
        spec: dict[str, object] = {"name": name, "region": REGION, "catalog": {"name": CATALOG_NAME}}
        if region.ip_restrictions:
            spec["ipRestrictionsEnabled"] = True
            spec["ipRestrictions"] = [{"ip": f"{_ipv4(allowed_ip)}/32"}]
        elif allowed_ip:
            LOG.warning("region %s cannot restrict addresses: the lakehouse is open to every address", REGION)
        return self._post(self._houses, Lakehouse, spec).id

    def wait_ready(self, lakehouse_id: str, timeout: float) -> Connection:
        """Wait until the lakehouse is READY and serves the spike catalog.

        Raises:
            LakehouseError: The lakehouse is in ERROR.
            StillWaitingError: The time is up.
        """
        path = f"{self._houses}/{lakehouse_id}"

        def connection() -> Connection | None:
            house = self._get(path, Lakehouse)
            self._check_error(house, f"lakehouse {house.name}")
            if house.status != "READY":
                return None
            return _connection(self._get(f"{path}/connection", ConnectionState))

        return self._poll(connection, time.monotonic() + timeout, f"lakehouse {lakehouse_id}")

    def create_account(self, lakehouse_id: str, name: str, role: str, timeout: float) -> Credentials:
        """Make the missing parts of a service account and issue a new credential.

        An existing user first loses its active credentials, because a secret can be read only once.

        Args:
            lakehouse_id: ID of the lakehouse.
            name: Name of the service account.
            role: Key of a predefined role, such as DATA_OWNER.
            timeout: Seconds to wait for the user and the role assignment.

        Raises:
            LakehouseError: A resource is in ERROR, or the API refuses a request.
            StillWaitingError: The time is up.
        """
        deadline = time.monotonic() + timeout
        house = f"{self._houses}/{lakehouse_id}"
        users = f"{house}/user"
        found = next((user for user in self._list(users, Resource) if user.name == name), None)
        user = found or self._post(users, Resource, {"name": name, "type": "SERVICE_ACCOUNT"})
        self._wait_ready(f"{users}/{user.id}", f"user {name}", deadline)
        if found:
            self._send("POST", f"{users}/{user.id}/credentials/revoke")
        self._assign_role(house, user.id, role, deadline)

        expires = datetime.now(UTC) + CREDENTIAL_LIFETIME
        spec = {"name": CREDENTIAL_NAME, "expiresAt": expires.isoformat(timespec="seconds"), "s3Access": True}
        issued = self._post(f"{users}/{user.id}/credential", IssuedCredential, spec).credentials
        return Credentials(
            client_id=issued.client_id,
            client_secret=issued.client_secret,
            s3_key_id=issued.s3.access_key,
            s3_secret=issued.s3.secret_key,
        )

    def reset_schemas(self, lakehouse_id: str, names: Sequence[str], timeout: float) -> None:
        """Delete the named schemas with their data and make them again, empty.

        A schema that is being made or deleted is only waited for, so a repeated call continues.
        Every other schema is deleted once it is READY or in ERROR.

        Raises:
            LakehouseError: A new schema is in ERROR.
            StillWaitingError: The time is up.
        """
        deadline = time.monotonic() + timeout
        schemas = f"{self._houses}/{lakehouse_id}/catalog/{self._catalog_id(lakehouse_id)}/schema"
        found = {schema.name: schema for schema in self._list(schemas, Resource) if schema.name in names}
        doomed = {name: schema for name, schema in found.items() if schema.status not in BUSY_SCHEMA}
        for name, schema in doomed.items():
            if schema.status not in SETTLED:
                self._wait_settled(f"{schemas}/{schema.id}", f"schema {name}", deadline)
            self._delete(f"{schemas}/{schema.id}")
        doomed |= {name: schema for name, schema in found.items() if schema.status == "DELETING"}
        for name, schema in doomed.items():
            self._wait_gone(f"{schemas}/{schema.id}", f"schema {name}", deadline)

        pending = {name: schema for name, schema in found.items() if name not in doomed}
        for name in names:
            if name not in pending:
                pending[name] = self._post(schemas, Resource, {"name": name})
        for name, schema in pending.items():
            self._wait_ready(f"{schemas}/{schema.id}", f"schema {name}", deadline)

    def delete(self, lakehouse_id: str, timeout: float) -> bool:
        """Revoke all credentials, then delete the lakehouse with its data.

        A lakehouse that is already gone counts as deleted.

        Returns:
            False when the API answered 404 for the lakehouse before it was deleted.

        Raises:
            LakehouseError: The deletion failed.
            StillWaitingError: The time is up.
        """
        deadline = time.monotonic() + timeout
        path = f"{self._houses}/{lakehouse_id}"
        try:
            house = self._get(path, Lakehouse)
            if house.status != "DELETING":
                self._revoke_all(path)
                self._delete(path)
        except NotFoundError:
            return False
        self._wait_gone(path, f"lakehouse {house.name}", deadline)
        return True

    def usage(self) -> list[str]:
        """Read the parts of the current usage whose kind is a lakehouse or analytics.

        Without one, the single line names the top-level sections of the answer.
        """
        response = self._send("GET", USAGE_URL.format(project_id=self._project_id))
        answer = _parse(TypeAdapter(object), response, "usage")
        found = list(_matching(answer))
        if not found:
            sections = ", ".join(answer) if isinstance(answer, dict) else ""
            found = [f"no lakehouse or analytics usage; top-level sections of the answer: {sections or 'none'}"]
        return [_RESOURCE_ID.sub("<id>", _redact(line, self._project_id)) for line in found]

    def _revoke_all(self, house: str) -> None:
        """Revoke the credentials of every user; a refusal does not stop the deletion."""
        try:
            for user in self._list(f"{house}/user", Resource):
                try:
                    self._send("POST", f"{house}/user/{user.id}/credentials/revoke")
                except LakehouseError as err:
                    LOG.warning("credentials of %s not revoked: %s", user.name, err)
        except LakehouseError as err:
            LOG.warning("credentials not revoked: %s", err)

    def _assign_role(self, house: str, user_id: str, role: str, deadline: float) -> None:
        """Give the user a predefined role, limited to the spike catalog when the role allows that."""
        roles = self._list(f"{house}/role", Resource)
        role_id = next((found.id for found in roles if found.current.predefined_key == role), None)
        if role_id is None:
            msg = f"the lakehouse has no predefined role {role}"
            raise LakehouseError(msg)
        catalog_id = None if role == UNSCOPED_ROLE else self._catalog_id(house.rsplit("/", 1)[1])
        assignments = f"{house}/roleAssignment"
        wanted = (user_id, role_id, catalog_id)
        assignment = next(
            (
                found
                for found in self._list(assignments, Resource)
                if found.target.identity
                and (
                    found.target.identity.id,
                    found.target.role_id,
                    found.target.scope.catalog_id if found.target.scope else None,
                )
                == wanted
            ),
            None,
        )
        if assignment is None:
            spec: dict[str, object] = {"identity": {"id": user_id, "type": "SERVICE_ACCOUNT"}, "roleId": role_id}
            if catalog_id:
                spec["scope"] = {"type": "CATALOG", "catalogId": catalog_id}
            assignment = self._post(assignments, Resource, spec)
        self._wait_ready(f"{assignments}/{assignment.id}", f"role {role}", deadline)

    def _catalog_id(self, lakehouse_id: str) -> str:
        catalogs = self._list(f"{self._houses}/{lakehouse_id}/catalog", Resource)
        catalog_id = next((catalog.id for catalog in catalogs if catalog.name == CATALOG_NAME), None)
        if catalog_id is None:
            msg = f"the lakehouse has no catalog {CATALOG_NAME}"
            raise LakehouseError(msg)
        return catalog_id

    def _poll[Found](self, look: Callable[[], Found | None], deadline: float, what: str) -> Found:
        """Call `look` at least once, until it finds something or the time is up."""
        while (found := look()) is None:
            if time.monotonic() >= deadline:
                msg = f"still waiting for {what}"
                raise StillWaitingError(msg)
            self._sleep(POLL_SECONDS)
        return found

    def _check_error(self, resource: Resource, what: str) -> None:
        if resource.status == "ERROR":
            msg = f"{what} is in ERROR: {_redact(resource.status_reason, self._project_id)}"
            raise LakehouseError(msg)

    def _wait_ready(self, path: str, what: str, deadline: float) -> None:
        def ready() -> Resource | None:
            resource = self._get(path, Resource)
            self._check_error(resource, what)
            return resource if resource.status == "READY" else None

        self._poll(ready, deadline, what)

    def _wait_settled(self, path: str, what: str, deadline: float) -> None:
        """Wait until the resource is READY or in ERROR; a time-out names the last state."""
        state = ""

        def settled() -> bool | None:
            nonlocal state
            state = self._get(path, Resource).status
            return True if state in SETTLED else None

        try:
            self._poll(settled, deadline, what)
        except StillWaitingError:
            msg = f"still waiting for {what}, which is {state}"
            raise StillWaitingError(msg) from None

    def _wait_gone(self, path: str, what: str, deadline: float) -> None:
        errors = 0

        def gone() -> bool | None:
            nonlocal errors
            try:
                resource = self._get(path, Resource)
            except NotFoundError:
                return True
            errors = errors + 1 if resource.status == "ERROR" else 0
            if errors > ERROR_GRACE_POLLS:
                self._check_error(resource, f"{what}, not deleted,")
            return None

        self._poll(gone, deadline, f"deletion of {what}")

    def _send(
        self, method: str, url: str, *, body: Mapping[str, object] | None = None, cursor: str | None = None
    ) -> httpx.Response:
        """Send one request; an error names the method, the path and the message of the service."""
        what = f"{method} {_redact(url.removeprefix(self._root), self._project_id)}"
        headers = {"X-Pagination-Cursor": cursor} if cursor else None
        try:
            response = self._client.request(method, url, json=body, headers=headers)
        except httpx.HTTPError as err:
            msg = f"{what}: {type(err).__name__}"
            raise LakehouseError(msg) from err
        if response.is_success:
            return response
        msg = f"{what}: HTTP {response.status_code} {_redact(_message(response), self._project_id)}"
        if response.status_code == httpx.codes.NOT_FOUND:
            raise NotFoundError(msg)
        raise LakehouseError(msg)

    def _get[Model](self, path: str, kind: type[Model]) -> Model:
        return _parse(TypeAdapter(kind), self._send("GET", path), path.removeprefix(self._root))

    def _list[Model](self, path: str, kind: type[Model]) -> Iterator[Model]:
        """Read every page of a list."""
        cursor = None
        while True:
            response = self._send("GET", path, cursor=cursor)
            # ty rejects a type variable in a runtime type expression.
            page = TypeAdapter(list[kind])  # ty: ignore[invalid-type-form]
            yield from _parse(page, response, path.removeprefix(self._root))
            cursor = response.headers.get("X-Pagination-Cursor-Next")
            if not cursor:
                return

    def _post[Model](self, path: str, kind: type[Model], spec: Mapping[str, object]) -> Model:
        response = self._send("POST", path, body={"targetSpec": spec})
        return _parse(TypeAdapter(kind), response, path.removeprefix(self._root))

    def _delete(self, path: str) -> None:
        """Delete a resource with the data it holds."""
        self._send("DELETE", f"{path}?force=true")


def _message(response: httpx.Response) -> str:
    """Take only the `message` field of an error body, which can hold more."""
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("message", "")) if isinstance(body, dict) else ""


def _ipv4(address: str | None) -> str:
    if not address:
        msg = "the region restricts addresses: give your IPv4 address with --allowed-ip"
        raise LakehouseError(msg)
    try:
        return str(ipaddress.IPv4Address(address))
    except ValueError:
        msg = "--allowed-ip is not an IPv4 address"
        # The cause holds the address.
        raise LakehouseError(msg) from None


def _connection(state: ConnectionState) -> Connection | None:
    """Return the connection once every part and the spike catalog are present."""
    catalog = next((entry for entry in state.catalogs if entry.name == CATALOG_NAME), None)
    if not (state.iceberg and state.s3 and state.sql and state.realm and catalog):
        return None
    if not (catalog.warehouse and catalog.sql_catalog):
        return None
    endpoint = state.s3.endpoint
    return Connection(
        catalog_url=state.iceberg.uri,
        token_url=state.iceberg.token_uri,
        realm=state.realm,
        warehouse=catalog.warehouse,
        sql_url=state.sql.uri,
        sql_catalog=catalog.sql_catalog,
        s3_bucket=state.s3.bucket,
        s3_endpoint=urlsplit(endpoint).netloc or endpoint,
        s3_region=state.s3.region,
    )


def _matching(node: object) -> Iterator[str]:
    """Yield each outermost object or section that is about a lakehouse or analytics.

    An object is when one of its ``KIND_FIELDS`` says so, a section when its key does.
    """
    if isinstance(node, dict):
        if any(
            key in KIND_FIELDS and isinstance(value, str) and USAGE_WORDS.search(value) for key, value in node.items()
        ):
            yield json.dumps(node)
            return
        for key, value in node.items():
            if USAGE_WORDS.search(key) and value not in (None, [], {}):
                yield json.dumps({key: value})
            else:
                yield from _matching(value)
    elif isinstance(node, list):
        for child in node:
            yield from _matching(child)


def settings_lines(connection: Connection, accounts: Mapping[str, Credentials]) -> list[str]:
    """Format the connection and the credentials as `KEY=value` lines."""
    values = {key.upper(): value for key, value in connection.model_dump().items()}
    values["S3_USE_SSL"] = "true"
    for account, credentials in accounts.items():
        values |= {
            f"{account.upper()}_CLIENT_ID": credentials.client_id,
            f"{account.upper()}_CLIENT_SECRET": credentials.client_secret.get_secret_value(),
            f"{account.upper()}_S3_KEY_ID": credentials.s3_key_id,
            f"{account.upper()}_S3_SECRET": credentials.s3_secret.get_secret_value(),
        }
    return [f"{SETTING_PREFIX}{key}={value}" for key, value in values.items()]


def new_client() -> httpx.Client:
    """Make the HTTP client for the OVHcloud API."""
    return httpx.Client(base_url=API_URL, timeout=REQUEST_SECONDS)


def _login(client: httpx.Client, settings: Settings) -> Secret[str]:
    """Get an access token for the API account."""
    form = {
        "grant_type": "client_credentials",
        "client_id": settings.client_id,
        "client_secret": settings.client_secret.get_secret_value(),
        "scope": "all",
    }
    try:
        response = client.post(TOKEN_URL, data=form)
    except httpx.HTTPError as err:
        msg = f"login failed: {type(err).__name__}"
        raise LakehouseError(msg) from err
    if not response.is_success:
        msg = f"login failed: HTTP {response.status_code}"
        raise LakehouseError(msg)
    return _parse(TypeAdapter(Token), response, "login").access_token


def _emit(line: str) -> None:
    sys.stdout.write(f"{line}\n")
    sys.stdout.flush()


def _find_id(api: LakehouseApi, settings: Settings) -> str:
    """Take the ID from the environment, else the one lakehouse with the name prefix."""
    if settings.lakehouse_id:
        return settings.lakehouse_id
    houses = [house for house in api.lakehouses() if house.name.startswith(NAME_PREFIX)]
    if len(houses) != 1:
        msg = f"expected one lakehouse named {NAME_PREFIX}*, found {len(houses)}"
        raise LakehouseError(msg)
    return houses[0].id


def _provision(api: LakehouseApi, lakehouse_id: str, deadline: float) -> None:
    """Wait for the lakehouse, make the accounts and print the settings."""
    connection = api.wait_ready(lakehouse_id, _left(deadline))
    accounts = {name: api.create_account(lakehouse_id, name, role, _left(deadline)) for name, role in ACCOUNTS.items()}
    for line in settings_lines(connection, accounts):
        _emit(line)


def _destroy(api: LakehouseApi, settings: Settings, deadline: float) -> None:
    """Delete the spike lakehouse and report one that is left.

    The stored ID names the only target. Without one, or when the API answers 404 for it, the name prefix does.
    A lakehouse without a name can be the spike lakehouse, so it counts as left.
    """
    stored = settings.lakehouse_id
    targets = {stored} if stored else set()
    if not (stored and api.delete(stored, _left(deadline))):
        named = [house.id for house in api.lakehouses() if house.name.startswith(NAME_PREFIX)]
        targets.update(named)
        for lakehouse_id in named:
            if lakehouse_id != stored:
                _delete_named(api, lakehouse_id, deadline)
    left = [
        house.name or "a lakehouse without a name"
        for house in api.lakehouses()
        if house.id in targets or house.name.startswith(NAME_PREFIX) or not house.name
    ]
    if left:
        msg = f"still exists: {', '.join(left)}"
        raise LakehouseError(msg)
    LOG.info("no spike lakehouse is left")


def _delete_named(api: LakehouseApi, lakehouse_id: str, deadline: float) -> None:
    """Delete a lakehouse found by name; a refusal does not stop the others."""
    try:
        api.delete(lakehouse_id, _left(deadline))
    except StillWaitingError:
        raise
    except LakehouseError as err:
        # No traceback: the cause of the error can hold the project number.
        LOG.error("lakehouse %s not deleted: %s", lakehouse_id, err)  # noqa: TRY400


def _left(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds to wait, then exit 75")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="show the region status and the lakehouses")
    up = commands.add_parser("up", help="create the lakehouse and its accounts, print the settings")
    up.add_argument("--allowed-ip", help="your public IPv4 address, else LAKEHOUSE_SPIKE_ALLOWED_IP")
    commands.add_parser("resume", help="continue `up` and print the settings")
    schemas = commands.add_parser("schemas", help="delete and recreate schemas")
    schemas.add_argument("names", nargs="+")
    commands.add_parser("destroy", help="delete the spike lakehouse")
    commands.add_parser("usage", help="show the lakehouse usage of this month")
    return parser


def _run(args: argparse.Namespace, api: LakehouseApi, settings: Settings) -> None:
    deadline = time.monotonic() + args.timeout
    match args.command:
        case "check":
            region = api.region()
            LOG.info("region %s: %s, address restrictions: %s", region.name, region.status, region.ip_restrictions)
            LOG.info("lakehouses: %s", ", ".join(house.name for house in api.lakehouses()) or "none")
        case "up":
            allowed_ip = args.allowed_ip or settings.allowed_ip
            lakehouse_id = api.create(f"{NAME_PREFIX}{secrets.token_hex(3)}", allowed_ip)
            _emit(f"{SETTING_PREFIX}ID={lakehouse_id}")
            _provision(api, lakehouse_id, deadline)
        case "resume":
            lakehouse_id = _find_id(api, settings)
            _emit(f"{SETTING_PREFIX}ID={lakehouse_id}")
            _provision(api, lakehouse_id, deadline)
        case "schemas":
            api.reset_schemas(_find_id(api, settings), args.names, _left(deadline))
        case "destroy":
            _destroy(api, settings, deadline)
        case "usage":
            for line in api.usage():
                LOG.info("%s", line)


def main(argv: list[str] | None = None) -> int:
    """Run one command; exit 75 means that a resource is not done yet."""
    logging.basicConfig(format="%(message)s", stream=sys.stderr)
    LOG.setLevel(logging.INFO)
    args = _parser().parse_args(argv)
    try:
        settings = Settings()
    except ValidationError as err:
        LOG.error("set %s", ", ".join(str(error["loc"][0]) for error in err.errors()))  # noqa: TRY400
        return 1
    try:
        with new_client() as client:
            client.headers["Authorization"] = f"Bearer {_login(client, settings).get_secret_value()}"
            _run(args, LakehouseApi(client, settings.project_id, sleep=time.sleep), settings)
    except StillWaitingError as err:
        LOG.warning("%s: run the command again", err)
        return STILL_WAITING
    except LakehouseError as err:
        LOG.error("%s", err)  # noqa: TRY400
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
