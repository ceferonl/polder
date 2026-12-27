"""Offline tests for the source change in `e2e/gateway_change.py`."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from unittest.mock import create_autospec

import pytest
from gateway_change import change_surname

from stack import Chain, StackError


class FakeClock:
    """A clock that moves one second per reading."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        """Move the time."""
        self.now += seconds

    def monotonic(self) -> float:
        """Return the next second."""
        self.now += 1
        return self.now


@pytest.fixture
def seeds(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the seed commands and leave the schedule alone."""
    commands: list[str] = []

    @contextmanager
    def stopped(_chain: Chain) -> Generator[frozenset[str]]:
        yield frozenset({"old"})

    monkeypatch.setattr("gateway_change.stopped_schedule", stopped)
    monkeypatch.setattr("gateway_change.seed_with_cdc", lambda _runner, _clock, command: commands.append(command))
    return commands


def _run(answers: Sequence[str | None]) -> tuple[str, str]:
    chain = create_autospec(Chain, instance=True)
    chain.materialize.side_effect = ["run-1", "run-2"]
    left = iter(answers)
    change = change_surname(chain, lambda _argv, _stdin: b"", FakeClock(), lambda: next(left))
    return change.before, change.after


def test_change_returns_both_surnames(seeds: list[str]) -> None:
    assert _run(["Hofstra", "Postma"]) == ("Hofstra", "Postma")
    assert seeds == ["cdc-toggle"]


def test_deleted_person_is_loaded_again(seeds: list[str]) -> None:
    """The last step of the test set deletes the person that the video changes."""
    assert _run([None, "Hofstra", "Postma"]) == ("Hofstra", "Postma")
    assert seeds == ["reset", "init", "cdc-toggle"]


@pytest.mark.usefixtures("seeds")
@pytest.mark.parametrize("after", ["Hofstra", None])
def test_unchanged_answer_is_an_error(after: str | None) -> None:
    with pytest.raises(StackError, match="gateway"):
        _run(["Hofstra", after])
