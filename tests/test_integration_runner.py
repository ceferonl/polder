# SPDX-License-Identifier: MPL-2.0
"""Check how the integration tests choose the runner of a recipe."""

import pytest
from tests.integration_runner import recipe_runner


def test_runner_defaults_to_just(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the variable a recipe runs with just."""
    monkeypatch.delenv("SRDP_UC3_RUNNER", raising=False)
    assert recipe_runner("SRDP_UC3_RUNNER") == ["just"]


def test_empty_runner_counts_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty value runs a recipe with just."""
    monkeypatch.setenv("SRDP_UC3_RUNNER", "")
    assert recipe_runner("SRDP_UC3_RUNNER") == ["just"]


def test_runner_uses_the_demo_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """The value demo-host runs a recipe through the lease."""
    monkeypatch.setenv("SRDP_UC3_RUNNER", "demo-host")
    assert recipe_runner("SRDP_UC3_RUNNER") == ["just", "demo-host-run"]


def test_unknown_runner_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """Another value fails, so that no recipe bypasses the lease."""
    monkeypatch.setenv("SRDP_UC3_RUNNER", "other")
    with pytest.raises(ValueError, match="'other' in SRDP_UC3_RUNNER"):
        recipe_runner("SRDP_UC3_RUNNER")
