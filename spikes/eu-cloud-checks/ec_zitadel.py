# SPDX-License-Identifier: MPL-2.0
"""Project and machine accounts of the EU cloud spike (#619) in Zitadel, after ``spikes/lakekeeper-authz/lk_zitadel.py``."""

import base64
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ZITADEL_URL = "https://zitadel"
CA_BUNDLE = Path("/tls/bundle.crt")
ADMIN_PAT = Path("/zitadel-pat/admin.pat")
PROJECT = "eu-cloud-spike"
TEXT_EQUALS = "TEXT_QUERY_METHOD_EQUALS"
TIMEOUT_SECONDS = 30
TOKEN_TRIES = 20
TOKEN_WAIT = 0.5

type Json = dict[str, object]


@dataclass(frozen=True)
class Account:
    """A machine user that logs in with client credentials. ``subject`` is the ``sub`` claim of its tokens."""

    name: str
    client_id: str
    client_secret: str = field(repr=False)
    subject: str


def _send(request: urllib.request.Request) -> Json:
    """Send a request and return the JSON object of the answer.

    Raises:
        RuntimeError: Zitadel refuses the request.
    """
    context = ssl.create_default_context(cafile=str(CA_BUNDLE))
    try:
        # The URL starts with the fixed ZITADEL_URL.
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=context) as response:  # noqa: S310
            return json.load(response)
    except urllib.error.HTTPError as err:
        msg = f"Zitadel {request.get_method()} {request.selector}: HTTP {err.code} {err.read().decode()[:300]}"
        raise RuntimeError(msg) from err


def _admin(method: str, path: str, body: Json) -> Json:
    """Call the management API with the PAT of the spike admin."""
    headers = {"Authorization": f"Bearer {ADMIN_PAT.read_text().strip()}", "Content-Type": "application/json"}
    data = json.dumps(body).encode()
    return _send(urllib.request.Request(f"{ZITADEL_URL}{path}", data=data, headers=headers, method=method))  # noqa: S310


def _search(path: str, query: Json) -> list[Json]:
    """Return the results of a search in the management API."""
    found = _admin("POST", path, {"queries": [query]}).get("result", [])
    return found if isinstance(found, list) else []


def ensure_project() -> str:
    """Return the ID of the spike project, and create the project when it is missing."""
    found = _search("/management/v1/projects/_search", {"nameQuery": {"name": PROJECT, "method": TEXT_EQUALS}})
    if found:
        return str(found[0]["id"])
    return str(_admin("POST", "/management/v1/projects", {"name": PROJECT})["id"])


def ensure_account(name: str) -> Account:
    """Create a machine user with JWT access tokens when it is missing, and give it a new client secret."""
    found = _search("/management/v1/users/_search", {"userNameQuery": {"userName": name, "method": TEXT_EQUALS}})
    if found:
        user = str(found[0]["id"])
    else:
        body: Json = {"userName": name, "name": name, "accessTokenType": "ACCESS_TOKEN_TYPE_JWT"}
        user = str(_admin("POST", "/management/v1/users/machine", body)["userId"])
    secret = _admin("PUT", f"/management/v1/users/{user}/secret", {})
    # The sub claim in a token of a machine user is its user ID.
    return Account(name, str(secret["clientId"]), str(secret["clientSecret"]), subject=user)


def access_token(account: Account, project: str) -> str:
    """Return an access token of an account, and try again while Zitadel does not know a new secret yet.

    Args:
        account: The account that logs in.
        project: The ID of the project that the audience must hold.

    Raises:
        RuntimeError: Zitadel gives no token.
    """
    pair = f"{urllib.parse.quote(account.client_id)}:{urllib.parse.quote(account.client_secret)}"
    scope = f"openid urn:zitadel:iam:org:project:id:{project}:aud"
    request = urllib.request.Request(  # noqa: S310 - fixed https URL of the spike network
        f"{ZITADEL_URL}/oauth/v2/token",
        data=urllib.parse.urlencode({"grant_type": "client_credentials", "scope": scope}).encode(),
        headers={
            "Authorization": f"Basic {base64.b64encode(pair.encode()).decode()}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    for left in reversed(range(TOKEN_TRIES)):
        try:
            return str(_send(request)["access_token"])
        except RuntimeError:
            if left == 0:
                raise
            time.sleep(TOKEN_WAIT)
    msg = "TOKEN_TRIES must be at least 1"
    raise ValueError(msg)
