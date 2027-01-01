# SPDX-License-Identifier: MPL-2.0
"""Which role reads which lake table, and the role check that Traefik asks for. Every failure denies access."""

from fnmatch import fnmatchcase
from html import escape
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict

from srdp.oeapi.auth import HTTP_FORBIDDEN, HTTP_UNAVAILABLE, OeapiProblemError, TokenValidator

ADMIN_ROLE = "platform-admin"
# The role of every colleague. hr-reader does not replace it, so a role for outsiders opens no app of the platform.
BASE_ROLE = "platform-user"
FORWARDED_TOKEN_HEADER = "x-auth-request-access-token"  # noqa: S105  # header name
HTTP_NO_CONTENT = 204


class TableRule(BaseModel):
    """Opens the tables of one schema for a role. `table` can hold the wildcard `*`."""

    model_config = ConfigDict(frozen=True)

    schema_name: str
    table: str
    role: str


class CatalogAccess:
    """Check the role of a request, for a lake table or for a set of roles."""

    def __init__(self, validator: TokenValidator | None, rules: tuple[TableRule, ...] = ()) -> None:
        """Store the token validator, or None to refuse every request, and the table rules."""
        self._validator = validator
        self._rules = rules

    def table_roles(self, schema: str, table: str) -> frozenset[str]:
        """Return the roles that read a table: the administrator, and the role of each rule that matches."""
        matches = {r.role for r in self._rules if r.schema_name == schema and fnmatchcase(table, r.table)}
        return frozenset({ADMIN_ROLE, *matches})

    def authorize(self, request: Request, roles: frozenset[str]) -> None:
        """Allow the request only for a valid token with one of the roles.

        The token is the bearer token, or else the access token that Traefik forwards for a browser.

        Args:
            request: The incoming request.
            roles: The roles of which the user needs one.

        Raises:
            HTTPException: 401 for a missing or invalid token, 403 for a missing role, 503 when the check cannot run.
        """
        if self._validator is None:
            raise HTTPException(status_code=HTTP_UNAVAILABLE, detail="Role check not configured")
        forwarded = request.headers.get(FORWARDED_TOKEN_HEADER)
        authorization = request.headers.get("authorization") or (f"Bearer {forwarded}" if forwarded else None)
        try:
            self._validator.authorize_any(authorization, roles)
        except OeapiProblemError as err:
            raise HTTPException(status_code=err.status, detail=err.title, headers=err.headers) from err


def require_table_role(request: Request, schema: str, table: str) -> None:
    """Allow the request only for a role that reads the table in its path."""
    access: CatalogAccess = request.app.state.access
    access.authorize(request, access.table_roles(schema, table))


def require_base_role(request: Request) -> None:
    """Allow the request only for the base role of the platform or for an administrator."""
    access: CatalogAccess = request.app.state.access
    access.authorize(request, frozenset({BASE_ROLE, ADMIN_ROLE}))


def require_admin_role(request: Request) -> None:
    """Allow the request only for an administrator."""
    access: CatalogAccess = request.app.state.access
    access.authorize(request, frozenset({ADMIN_ROLE}))


def _refused_page(roles: frozenset[str]) -> str:
    """Return the page for a user without the role. A new role is only in a new token, so it links to the login."""
    names = " of ".join(f"<code>{escape(role)}</code>" for role in sorted(roles))
    return f"""<!doctype html>
<html lang="nl"><head><meta charset="utf-8"><title>Geen toegang</title></head>
<body>
<h1>Geen toegang</h1>
<p>Je hebt de rol {names} nodig. Een beheerder kent die toe in Zitadel.</p>
<p>Heb je de rol net gekregen? <a href="/oauth2/sign_in?rd=/">Log opnieuw in</a>.</p>
</body></html>"""


router = APIRouter()


@router.get("/authorize", include_in_schema=False)
def authorize(request: Request, role: Annotated[list[str], Query(min_length=1)]) -> Response:
    """Answer the forwardAuth of Traefik: 204 when the user has one of the roles.

    Args:
        request: The incoming request, with the token.
        role: The roles of which the user needs one.

    Returns:
        An empty 204, or a 403 with a page that names the roles.

    Raises:
        HTTPException: 401 for a missing or invalid token, 503 when the check cannot run.
    """
    roles = frozenset(role)
    access: CatalogAccess = request.app.state.access
    try:
        access.authorize(request, roles)
    except HTTPException as err:
        if err.status_code != HTTP_FORBIDDEN:
            raise
        return HTMLResponse(_refused_page(roles), status_code=HTTP_FORBIDDEN)
    return Response(status_code=HTTP_NO_CONTENT)
