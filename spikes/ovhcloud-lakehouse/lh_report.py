# SPDX-License-Identifier: MPL-2.0
"""Record the outcome of each spike step, without secrets."""

import argparse
import logging
import os
import re
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal, NamedTuple, get_args
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ValidationError

LOG = logging.getLogger("lh_report")

Outcome = Literal["works", "works-with-workaround", "fails", "skipped", "not-applicable"]
PASSED: tuple[Outcome, ...] = ("works", "works-with-workaround")

STEPS_FILE = "steps.jsonl"
HIDDEN = "***"
_SECRET_NAMES = ("_SECRET", "_PASSWORD", "_TOKEN", "_SECRET_ACCESS_KEY", "_KEY_ID")
# A shorter value would also mangle ordinary words.
_SHORTEST_SECRET = 6
_DSN_PASSWORD = re.compile(r"\bpassword\s*=\s*(?:'([^']*)'|(\S+))")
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


class Noted(NamedTuple):
    """An outcome other than ``works`` that a step reports itself, or ``works`` with that outcome."""

    outcome: Outcome
    detail: str


class Step(NamedTuple):
    """A step of a part, with the arguments of ``Recorder.run``."""

    name: str
    action: Callable[[], str | Noted]
    needs: Sequence[str] = ()


class Recorder:
    """Append each step result to a JSON Lines file, so a crash keeps the earlier ones.

    Args:
        path: The file, which may hold the results of an earlier process.
    """

    def __init__(self, path: Path) -> None:
        """Store the path of the file."""
        self._path = path

    def run(self, step: str, action: Callable[[], str | Noted], needs: Sequence[str] = ()) -> bool:
        """Run ``action`` and record its outcome.

        Args:
            step: Name of the step.
            action: Does the step and returns the detail, or the outcome with the detail.
                An exception makes the step fail.
            needs: Steps whose last result must have passed. Otherwise the step is skipped.

        Returns:
            Whether the step passed, with or without a workaround.
        """
        outcomes = {result.step: result.outcome for result in read_results(self._path)}
        blocked = [need for need in needs if outcomes.get(need) not in PASSED]
        if blocked:
            self.add(StepResult(step=step, outcome="skipped", seconds=0, detail=f"needs {', '.join(blocked)}"))
            return False
        start = time.monotonic()
        try:
            done = action()
        except Exception as err:  # noqa: BLE001  # each failure of a step is a finding
            done = Noted("fails", _describe(err))
            LOG.warning("Step %s failed: %s", mask(step), mask(done.detail))
        if isinstance(done, str):
            done = Noted("works", done)
        self.add(StepResult(step=step, outcome=done.outcome, seconds=time.monotonic() - start, detail=done.detail))
        return done.outcome in PASSED

    def run_all(self, steps: Sequence[Step]) -> None:
        """Run ``steps`` in order, after ``forget`` for all of them. A step that fails does not stop the others."""
        self.forget([step.name for step in steps])
        for step in steps:
            self.run(step.name, step.action, step.needs)

    def forget(self, steps: Sequence[str]) -> None:
        """Record each step as unfinished, so no earlier outcome survives a run that dies."""
        for step in steps:
            self._append(StepResult(step=step, outcome="fails", seconds=0, detail="did not finish"))

    def add(self, result: StepResult) -> None:
        """Append ``result`` to the file, with its texts masked, and log the outcome."""
        masked = self._append(result)
        LOG.info("%s: %s", masked.step, masked.outcome)

    def _append(self, result: StepResult) -> StepResult:
        """Append ``result`` to the file with its texts masked, and return what it wrote."""
        masked = result.model_copy(update={"step": mask(result.step), "detail": mask(result.detail)})
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a+b") as file:
            # A crash can leave half a line, which the new record must not join.
            if file.tell():
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":
                    file.write(b"\n")
            file.write(masked.model_dump_json().encode() + b"\n")
        return masked


def read_results(path: Path) -> list[StepResult]:
    """Return the records of ``path`` in order, without the lines that are not a whole record."""
    if not path.exists():
        return []
    results = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            results.append(StepResult.model_validate_json(line))
        except ValidationError:
            LOG.warning("Skipped a line of %s that is not a record.", path)
    return results


def _describe(err: Exception) -> str:
    """Return the type and text of ``err``, and of its cause."""
    text = f"{type(err).__name__}: {err}"
    cause = err.__cause__
    return text if cause is None else f"{text} (cause: {type(cause).__name__}: {cause})"


def mask(text: str) -> str:
    """Replace secrets, tokens, signatures, IPv4 addresses and 32-digit hex ids in ``text`` by ``***``.

    The secrets are the values of the variables that end in one of ``_SECRET_NAMES``,
    and the passwords in the ``*_DSN`` variables.
    """
    # The longest first, so a secret that contains another one disappears whole.
    for secret in sorted(_secret_values(), key=len, reverse=True):
        text = text.replace(secret, HIDDEN)
    for pattern in _PATTERNS:
        text = pattern.sub(HIDDEN, text)
    return text


def _secret_values() -> set[str]:
    """Return the secrets of the environment that are long enough to hide."""
    values: set[str] = set()
    for name, value in os.environ.items():
        if name.endswith(_SECRET_NAMES):
            values.add(value)
        elif name.endswith("_DSN"):
            values |= _dsn_passwords(value)
    return {value for value in values if len(value) >= _SHORTEST_SECRET}


def _dsn_passwords(dsn: str) -> set[str]:
    """Return the password of a connection URL or of a ``key=value`` string, also percent-decoded."""
    if "://" not in dsn:
        return {quoted or plain for quoted, plain in _DSN_PASSWORD.findall(dsn)}
    password = urlsplit(dsn).password
    return {password, unquote(password)} if password else set()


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


def main(argv: Sequence[str] = ()) -> None:
    """Print the last result of each step in ``$LH_RESULTS/steps.jsonl`` as a Markdown table.

    ``unfinished <step>`` records that the step did not finish, which its next result replaces.
    ``record <step> <outcome> <detail>`` records a step that ran on the host.
    ``mask`` copies standard input to standard output through ``mask``.
    ``raw <name>`` copies the file ``$LH_RESULTS/<name>`` to standard output.

    Raises:
        SystemExit: If ``raw`` finds no file.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("unfinished", help="record a step that did not finish").add_argument("step")
    record = commands.add_parser("record", help="record the outcome of a step of the host")
    record.add_argument("step")
    record.add_argument("outcome", choices=get_args(Outcome))
    record.add_argument("detail")
    commands.add_parser("mask", help="mask standard input")
    commands.add_parser("raw", help="print a file of the results").add_argument("name")
    args = parser.parse_args(argv)
    if args.command == "mask":
        # All at once, so a failure prints nothing.
        sys.stdout.write(mask(sys.stdin.buffer.read().decode(errors="replace")))
        return
    if args.command == "raw":
        file = Path(os.environ["LH_RESULTS"]) / args.name
        if not file.is_file():
            msg = f"no {file}"
            raise SystemExit(msg)
        sys.stdout.write(file.read_text(encoding="utf-8", errors="replace"))
        return
    path = Path(os.environ["LH_RESULTS"]) / STEPS_FILE
    if args.command == "unfinished":
        Recorder(path).forget([args.step])
        return
    if args.command == "record":
        Recorder(path).add(StepResult(step=args.step, outcome=args.outcome, seconds=0, detail=args.detail))
        return
    latest = {result.step: result for result in read_results(path)}
    sys.stdout.write(render(list(latest.values())))


if __name__ == "__main__":
    main(sys.argv[1:])
