# SPDX-License-Identifier: MPL-2.0
"""Check the folders that just docker-secrets makes for the tokens of Zitadel."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

JUSTFILE = Path(__file__).resolve().parents[2] / "Justfile"
JUST = shutil.which("just")
OLD_TOKEN = Path("deploy/docker/login-client.pat")
NEW_TOKEN = Path("deploy/zitadel-login/login-client.pat")

pytestmark = pytest.mark.skipif(JUST is None, reason="needs just")


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """Return an empty checkout with a stub for uv."""
    (tmp_path / "deploy" / "docker").mkdir(parents=True)
    stub = tmp_path / "bin" / "uv"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\nexit 0\n")
    stub.chmod(0o755)
    return tmp_path


def docker_secrets(checkout: Path) -> None:
    """Run the recipe docker-secrets in the checkout."""
    assert JUST is not None
    env = {**os.environ, "PATH": f"{checkout / 'bin'}:{os.environ['PATH']}"}
    # Fixed argv, no shell: every argument comes from this test module.
    subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(JUSTFILE), "--working-directory", str(checkout), "docker-secrets"],
        check=True,
        capture_output=True,
        env=env,
    )


def test_login_folder_is_readable(checkout: Path) -> None:
    """The login page runs as another user than Zitadel, so it must be able to read the folder."""
    docker_secrets(checkout)
    assert (checkout / NEW_TOKEN.parent).stat().st_mode & 0o777 == 0o755


def test_existing_token_is_copied(checkout: Path) -> None:
    """Zitadel writes the token only on its first start, so an existing stack keeps its token."""
    (checkout / OLD_TOKEN).write_text("synthetic-old")
    docker_secrets(checkout)
    assert (checkout / NEW_TOKEN).read_text() == "synthetic-old"


def test_newer_token_stays(checkout: Path) -> None:
    """A second run does not put an old token over the token that Zitadel wrote."""
    docker_secrets(checkout)
    (checkout / NEW_TOKEN).write_text("synthetic-new")
    (checkout / OLD_TOKEN).write_text("synthetic-old")
    docker_secrets(checkout)
    assert (checkout / NEW_TOKEN).read_text() == "synthetic-new"
