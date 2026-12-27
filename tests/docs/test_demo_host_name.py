# SPDX-License-Identifier: MPL-2.0
"""Check that the old name of the demo host stays out of the repository."""

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# Two parts, so that this file does not match its own search.
OLD_NAME = "bee" + "link"
SCOPE = (".", ":!docs/specs", ":!docs/research")


def git_lines(*args: str) -> list[str]:
    """Return the output lines of a git command, where exit code 1 means no match."""
    done = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False)  # noqa: S603, S607
    assert done.returncode in {0, 1}, done.stderr
    return done.stdout.splitlines()


def test_no_file_holds_the_old_name() -> None:
    """No tracked file outside the two old folders holds the old name."""
    assert git_lines("grep", "-il", OLD_NAME, "--", *SCOPE) == []


def test_no_path_holds_the_old_name() -> None:
    """No tracked path holds the old name."""
    assert [path for path in git_lines("ls-files", "--", *SCOPE) if OLD_NAME in path.lower()] == []
