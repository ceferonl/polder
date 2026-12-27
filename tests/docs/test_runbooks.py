"""Tests for the operator runbooks under docs/."""

import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_HOST_RUNBOOK = REPO_ROOT / "docs" / "demo" / "demo-host-runbook.md"


def _nav_files(nav: list) -> list[str]:
    files: list[str] = []
    for item in nav:
        if isinstance(item, str):
            files.append(item)
        elif isinstance(item, dict):
            for value in item.values():
                files.extend(_nav_files(value) if isinstance(value, list) else [value])
    return files


@pytest.mark.parametrize("name", ["11-operator-mesh.md", "12-leaked-s3-key.md"])
def test_runbook_in_nav(name: str) -> None:
    """Each operator runbook exists and has an entry in the zensical.toml nav."""
    config = tomllib.loads((REPO_ROOT / "zensical.toml").read_text(encoding="utf-8"))
    assert (REPO_ROOT / "docs" / name).is_file()
    assert name in _nav_files(config["project"]["nav"])


def test_demo_host_runbook_names_only_keys() -> None:
    """The runbook reads the SSH alias and the owner path from their settings."""
    text = DEMO_HOST_RUNBOOK.read_text()
    assert "~/.config/platform/demo-host.conf" in text
    assert "repositories/polder-stack" not in text
    lines = text.splitlines()
    for command in ("git clone ", "sed -n 's/^COMPOSE_PROFILES="):
        line = next(line for line in lines if line.strip().startswith(command))
        assert "$(just --evaluate stack_owner)" in line, command


def test_demo_host_tunnel_needs_the_alias() -> None:
    """Every tunnel command stops when the SSH alias is not set."""
    tunnels = [line for line in DEMO_HOST_RUNBOOK.read_text().splitlines() if "sudo ssh" in line]
    assert tunnels
    assert all("${DEMO_HOST_SSH_ALIAS:?}" in line for line in tunnels)
