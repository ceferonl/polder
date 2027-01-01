# SPDX-License-Identifier: MPL-2.0
"""Start a reader of the platform on the managed lakehouse: the API, the SQL console or the HR dashboard.

``report`` renders the dashboard one time and writes its report as CSV to standard output.
Each image has the packages of its own reader only, so each function imports what it needs.
"""

import argparse
import hmac
import os
import runpy
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from lh_workaround import FINDINGS_FILE, apply, read_findings

if TYPE_CHECKING:
    from fastapi import FastAPI

API_PORT = 8000
CONSOLE_SCRIPT = "/app/serve.py"
# Relative to /app, the working directory of the dashboard image.
REPORT_APP = "report/app.py"
REPORT_SECONDS = 120
DASHBOARD_ARGUMENTS = (
    "--server.address=0.0.0.0",
    "--server.port=8000",
    "--server.headless=true",
    "--browser.gatherUsageStats=false",
)


def api_app(token: str) -> "FastAPI":
    """Return the SRDP API, which opens the lake tables for ``token`` only.

    The stack has no Zitadel, so one static token takes the place of the role check.
    """
    from srdp.api.access import ADMIN_ROLE, CatalogAccess  # noqa: PLC0415
    from srdp.api.main import create_app  # noqa: PLC0415  # it reads the technical schema, so after apply
    from srdp.oeapi.auth import HTTP_UNAUTHORIZED, OeapiProblemError, TokenValidator  # noqa: PLC0415

    class StaticTokenValidator(TokenValidator):
        """Accept one bearer token in place of a token of Zitadel."""

        def __init__(self, expected: str) -> None:
            """Store the accepted token."""
            self._expected = f"Bearer {expected}".encode()
            self._required_role = ADMIN_ROLE

        def authorize_any(self, authorization: str | None, allowed: frozenset[str]) -> None:  # noqa: ARG002
            """Allow the request only with the accepted token, which has every role.

            Raises:
                OeapiProblemError: 401 for a missing or other token.
            """
            if not hmac.compare_digest((authorization or "").encode(), self._expected):
                raise OeapiProblemError(HTTP_UNAUTHORIZED, "Unauthorized", {"WWW-Authenticate": "Bearer"})

    return create_app(access=CatalogAccess(StaticTokenValidator(token)))


def _serve_api() -> None:
    import uvicorn  # noqa: PLC0415

    token = os.environ["LAKEHOUSE_SPIKE_API_TOKEN"]
    if not token:
        msg = "LAKEHOUSE_SPIKE_API_TOKEN is empty"
        raise SystemExit(msg)
    uvicorn.run(api_app(token), host="0.0.0.0", port=API_PORT)  # noqa: S104  # published on loopback only


def _serve_console() -> None:
    runpy.run_path(CONSOLE_SCRIPT, run_name="__main__")


def _serve_dashboard() -> None:
    from streamlit.web import cli  # noqa: PLC0415

    # In this process, because the workarounds do not reach a subprocess.
    sys.argv = ["streamlit", "run", REPORT_APP, *DASHBOARD_ARGUMENTS]
    cli.main()


def _write_report() -> None:
    from streamlit.testing.v1 import AppTest  # noqa: PLC0415

    page = AppTest.from_file(str(Path.cwd() / REPORT_APP), default_timeout=REPORT_SECONDS).run()
    if page.exception:
        msg = f"the dashboard raised: {'; '.join(error.message for error in page.exception)}"
        raise SystemExit(msg)
    from report.__main__ import main as write_csv  # noqa: PLC0415  # ty: ignore[unresolved-import]

    write_csv()


def main(argv: list[str] | None = None) -> None:
    """Apply the findings of ``$LH_RESULTS`` for a reader and start the part."""
    parts = {"api": _serve_api, "console": _serve_console, "dashboard": _serve_dashboard, "report": _write_report}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=list(parts))
    part = parser.parse_args(argv).part
    apply(read_findings(Path(os.environ["LH_RESULTS"]) / FINDINGS_FILE), "reader")
    parts[part]()


if __name__ == "__main__":
    main()
