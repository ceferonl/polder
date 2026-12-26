# SPDX-License-Identifier: MPL-2.0
"""Choose how the integration tests run a recipe."""

import os

DEMO_HOST = "demo-host"


def recipe_runner(variable: str) -> list[str]:
    """Return the command that runs a recipe.

    Args:
        variable: The environment variable that selects the runner.

    Returns:
        ``just``, or ``just demo-host-run`` when the variable holds ``demo-host``.

    Raises:
        ValueError: The variable holds another value that is not empty.
    """
    value = os.environ.get(variable, "")
    if not value:
        return ["just"]
    if value != DEMO_HOST:
        msg = f"unknown value '{value}' in {variable}, use {DEMO_HOST} or leave it unset"
        raise ValueError(msg)
    return ["just", "demo-host-run"]
