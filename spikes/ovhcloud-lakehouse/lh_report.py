# SPDX-License-Identifier: MPL-2.0
"""Record the outcome of each spike step, without secrets."""

import logging
import os
import re
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

LOG = logging.getLogger("lh_report")

Outcome = Literal["works", "works-with-workaround", "fails", "skipped", "not-applicable"]
PASSED: tuple[Outcome, ...] = ("works", "works-with-workaround")

HIDDEN = "***"
_PATTERNS = (
    re.compile(r"(?<=Bearer )[^\s'\",;]+"),
    re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+"),
    re.compile(r"(?<=X-Amz-Signature=)[^&\s'\"]+"),
    re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),  # an IPv4 address
    re.compile(r"\b[0-9a-f]{32}\b"),  # a project number or an S3 key id
)


class StepResult(BaseModel):
    """The outcome of one step."""

    step: str
    outcome: Outcome
    seconds: float
    detail: str = ""


class Recorder:
    """Append each step result to a JSON Lines file, so a crash keeps the earlier ones.

    Args:
        path: The file, which may hold the results of an earlier process.
    """

    def __init__(self, path: Path) -> None:
        """Store the path of the file."""
        self._path = path

    def run(self, step: str, action: Callable[[], str], needs: Sequence[str] = ()) -> bool:
        """Run ``action`` and record its outcome.

        Args:
            step: Name of the step.
            action: Does the step and returns the detail. An exception makes the step fail.
            needs: Steps whose last result must have passed. Otherwise the step is skipped.

        Returns:
            Whether the step works.
        """
        outcomes = self._outcomes()
        blocked = [need for need in needs if outcomes.get(need) not in PASSED]
        if blocked:
            self.add(StepResult(step=step, outcome="skipped", seconds=0, detail=f"needs {', '.join(blocked)}"))
            return False
        start = time.monotonic()
        try:
            outcome, detail = "works", action()
        except Exception as err:  # noqa: BLE001  # each failure of a step is a finding
            outcome, detail = "fails", f"{type(err).__name__}: {err}"
            LOG.warning("Step %s failed: %s", mask(step), mask(detail))
        self.add(StepResult(step=step, outcome=outcome, seconds=time.monotonic() - start, detail=detail))
        return outcome == "works"

    def add(self, result: StepResult) -> None:
        """Append ``result`` to the file, with its texts masked."""
        masked = result.model_copy(update={"step": mask(result.step), "detail": mask(result.detail)})
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as file:
            file.write(masked.model_dump_json() + "\n")

    def _outcomes(self) -> dict[str, Outcome]:
        """Return the last recorded outcome of each step."""
        if not self._path.exists():
            return {}
        lines = self._path.read_text(encoding="utf-8").splitlines()
        return {result.step: result.outcome for result in map(StepResult.model_validate_json, lines)}


def mask(text: str) -> str:
    """Replace tokens, signatures, IPv4 addresses, 32-digit hex ids and ``*_SECRET`` values in ``text`` by ``***``."""
    secrets = [value for name, value in os.environ.items() if name.endswith("_SECRET") and value]
    # The longest first, so a secret that contains another one disappears whole.
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, HIDDEN)
    for pattern in _PATTERNS:
        text = pattern.sub(HIDDEN, text)
    return text


def render(results: Sequence[StepResult]) -> str:
    """Return ``results`` as a Markdown table."""
    rows = [
        f"| {_cell(result.step)} | {result.outcome} | {result.seconds:.1f} | {_cell(result.detail)} |"
        for result in results
    ]
    return "\n".join(["| Step | Outcome | Seconds | Detail |", "|---|---|---|---|", *rows]) + "\n"


def _cell(text: str) -> str:
    """Return ``text`` on one line, with no pipe that ends the cell."""
    return " ".join(text.splitlines()).replace("|", "\\|")
