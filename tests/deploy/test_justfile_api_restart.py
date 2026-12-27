# SPDX-License-Identifier: MPL-2.0
"""Check that docker-oidc gives a running API the project ID, with a stub for docker."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")

STUB = """#!/bin/sh
case "$*" in
  "ps "*) echo "$STUB_ID" ;;
  *config_files*) echo "/srv/docker-compose.yml,/srv/docker-compose.hr.yml" ;;
  *Config.Image*) echo "ghcr.io/example/srdp-api:0.4.0" ;;
  *Config.Env*) printf 'A=1\\nOEAPI_PROJECT_ID=%s\\n' "$STUB_PROJECT" ;;
  *) echo "$SRDP_VERSION $COMPOSE_FILE $*" >> "$STUB_LOG" ;;
esac
"""


@pytest.fixture
def restart(tmp_path: Path):
    """Run the recipe in a copy of the Justfile, and return the Compose calls."""
    shutil.copy(REPO_ROOT / "Justfile", tmp_path)
    shutil.copy(REPO_ROOT / "srdp.toml", tmp_path)
    env_file = tmp_path / "deploy" / "docker" / ".env"
    env_file.parent.mkdir(parents=True)
    env_file.write_text("SRDP_PROJECT_ID=p1\n")
    stub = tmp_path / "bin" / "docker"
    stub.parent.mkdir()
    stub.write_text(STUB)
    stub.chmod(0o755)
    log = tmp_path / "log"

    def run(container: str, project: str) -> list[str]:
        assert JUST is not None
        env = {k: v for k, v in os.environ.items() if k != "COMPOSE_FILE"}
        env |= {"PATH": f"{stub.parent}:{env['PATH']}", "STUB_ID": container, "STUB_PROJECT": project}
        subprocess.run(  # noqa: S603
            [JUST, "--justfile", str(tmp_path / "Justfile"), "_api-restart"],
            env={**env, "STUB_LOG": str(log)},
            check=True,
            capture_output=True,
        )
        return log.read_text().splitlines() if log.exists() else []

    return run


def test_new_project_id_restarts_the_api(restart) -> None:
    """The API starts again with its own version and overlays."""
    assert restart("abc", "") == [
        "0.4.0 /srv/docker-compose.yml:/srv/docker-compose.hr.yml compose up -d --no-deps --no-build api"
    ]


@pytest.mark.parametrize(("container", "project"), [("", ""), ("abc", "p1")])
def test_nothing_restarts_without_need(restart, container: str, project: str) -> None:
    """No API, or an API with the right project ID, stays as it is."""
    assert restart(container, project) == []
