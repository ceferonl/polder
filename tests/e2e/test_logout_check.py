# SPDX-License-Identifier: MPL-2.0
"""Report of `logout-check` when the setup fails, without a browser."""

import logging
from pathlib import Path

import logout_check
import pytest


def test_setup_failure_fails_every_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A missing viewer file gives six FAIL lines and exit code 1."""
    for name in ("DEBUG", "PWDEBUG", "SSL_CERT_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SRDP_DOMAIN", "example.test")
    monkeypatch.setenv("LOGOUT_CHECK_VIEWER_FILE", str(tmp_path / "missing.secrets"))
    caplog.set_level(logging.INFO, logger="logout_check")

    code = logout_check.main()

    lines = [record.getMessage() for record in caplog.records if record.name == "logout_check"]
    assert code == 1
    assert [line.split(":")[0] for line in lines] == [
        "FAIL copy works before logout",
        "FAIL silent return without logout",
        "FAIL copy refused after logout",
        "FAIL password after logout",
        "FAIL second click after a lost session",
        "FAIL wave stays below the login limit",
    ]
