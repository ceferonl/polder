# SPDX-License-Identifier: MPL-2.0
"""Check that the recipes that recreate oauth2-proxy also start Valkey, with stub tools."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")
RECIPES = ("docker-oidc", "demo-accounts")

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


def recipe_calls(tmp_path: Path, recipe: str) -> list[str]:
    """Run the recipe in a copy of the Justfile, and return the calls of uv and docker in order."""
    shutil.copy(REPO_ROOT / "Justfile", tmp_path)
    shutil.copy(REPO_ROOT / "srdp.toml", tmp_path)
    (tmp_path / "deploy" / "docker").mkdir(parents=True)
    (tmp_path / "deploy" / "docker" / ".env").write_text("")
    stubs = tmp_path / "bin"
    stubs.mkdir()
    log = tmp_path / "log"
    for name in ("uv", "docker", "mkcert"):
        stub = stubs / name
        stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n')
        stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "COMPOSE_FILE"}
    env["PATH"] = f"{stubs}{os.pathsep}{env['PATH']}"
    assert JUST is not None
    # Fixed argv: every argument comes from this test module.
    subprocess.run(  # noqa: S603
        [JUST, "--justfile", str(tmp_path / "Justfile"), recipe], env=env, check=True, capture_output=True
    )
    return [line for line in log.read_text().splitlines() if line.startswith(("uv ", "docker "))]


def first(calls: list[str], *words: str) -> int:
    """Return the index of the first call that holds all these words."""
    return next(i for i, call in enumerate(calls) if all(word in call.split() for word in words))


@pytest.mark.parametrize("recipe", RECIPES)
def test_valkey_starts_before_the_proxy(tmp_path: Path, recipe: str) -> None:
    """The recipe waits for a healthy Valkey, and then recreates oauth2-proxy."""
    calls = recipe_calls(tmp_path, recipe)
    assert first(calls, "up", "--wait", "valkey") < first(calls, "up", "oauth2-proxy")


@pytest.mark.parametrize("recipe", RECIPES)
def test_password_exists_before_compose(tmp_path: Path, recipe: str) -> None:
    """The recipe fills deploy/docker/.env before it calls Compose."""
    calls = recipe_calls(tmp_path, recipe)
    assert first(calls, "compose", "deploy/docker/.env.example") < first(calls, "up", "valkey")
