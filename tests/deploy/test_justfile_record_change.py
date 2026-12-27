# SPDX-License-Identifier: MPL-2.0
"""Run the recipes of the change video and the destroy video with a stub of uv and a fake home, offline."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")
TIMEOUT_SECONDS = 60
RECORDER_STUB = """#!/bin/sh
all="$*"
case "$all" in *"--group recording"*) ;; *) exit 0 ;; esac
echo "${SRDP_DOMAIN-unset}" > "$HOME/domain"
echo "${SRDP_LEFT-unset}" > "$HOME/left"
echo "pr=$SRDP_PR ${SSL_CERT_FILE-unset} $PYTHONPATH ${all##*openlineage }" >> "$HOME/seen"
"""

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Give a fake home, next to a folder with the stub of uv."""
    stub = tmp_path / "bin/uv"
    stub.parent.mkdir()
    stub.write_text(RECORDER_STUB)
    stub.chmod(0o755)
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


def run_recipe(home: Path, *args: str, recipe: str = "demo-record-change") -> subprocess.CompletedProcess[str]:
    """Run the recipe in the repo root with the stub and the fake home."""
    assert JUST is not None
    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": f"{home.parent / 'bin'}{os.pathsep}{os.environ['PATH']}",
        "SSL_CERT_FILE": "/synthetic/ca.pem",
    }
    return subprocess.run(  # noqa: S603
        [JUST, recipe, *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=TIMEOUT_SECONDS,
    )


@pytest.mark.parametrize(
    ("args", "number", "passed"),
    [
        (("before",), "", "before"),
        (("before", "", "retake"), "", "before retake"),
        (("plan", "42"), "42", "plan"),
        (("after", "42", "retake"), "42", "after retake"),
        (("finish",), "", "finish"),
    ],
    ids=["before", "before-retake", "plan", "after-retake", "finish"],
)
def test_recorder_gets_stage_and_number(home: Path, args: tuple[str, ...], number: str, passed: str) -> None:
    result = run_recipe(home, *args)

    prefix = f"pr={number} unset projects/hr/src:e2e"
    assert result.returncode == 0, result.stderr
    assert (home / "seen").read_text().splitlines() == [
        f"{prefix} playwright install chromium",
        f"{prefix} python e2e/record_change.py {passed}",
    ]


@pytest.mark.parametrize(
    "args",
    [("plan",), ("apply", ""), ("merge", "retake"), ("after", "0"), ("plan", "#42"), ("before", "retake")],
    ids="-".join,
)
def test_wrong_number_stops_before_the_browser(home: Path, args: tuple[str, ...]) -> None:
    """The recipe says how to call it, and does not start the browser install or the recorder."""
    result = run_recipe(home, *args)

    assert result.returncode == 2
    assert "is no number of a pull request" in result.stderr
    assert not (home / "seen").exists()


@pytest.mark.parametrize(
    ("args", "number", "passed"),
    [
        (("before",), "", "before"),
        (("before", "", "retake"), "", "before retake"),
        (("cluster",), "", "cluster"),
        (("plan", "42"), "42", "plan"),
        (("apply", "42", "retake"), "42", "apply retake"),
        (("gone", "42"), "42", "gone"),
        (("finish",), "", "finish"),
    ],
    ids=["before", "before-retake", "cluster", "plan", "apply-retake", "gone", "finish"],
)
def test_destroy_gets_stage_number_and_domain(home: Path, args: tuple[str, ...], number: str, passed: str) -> None:
    """The domain follows `padc_zone`, so a new zone changes the video too."""
    assert JUST is not None
    zone = subprocess.run(  # noqa: S603
        [JUST, "--evaluate", "padc_zone"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.strip()

    result = run_recipe(home, *args, recipe="demo-record-destroy")

    assert result.returncode == 0, result.stderr
    last = (home / "seen").read_text().splitlines()[-1]
    assert last == f"pr={number} unset projects/hr/src:e2e python e2e/record_destroy.py {passed}"
    domain = (home / "domain").read_text().strip()
    assert domain.startswith("dev.")
    assert domain.endswith(f".{zone}")


@pytest.mark.parametrize("args", [("plan",), ("apply", ""), ("gone",), ("before", "retake")], ids="-".join)
def test_destroy_with_wrong_number_stops(home: Path, args: tuple[str, ...]) -> None:
    """The recipe says how to call it, and does not start the browser install or the recorder."""
    result = run_recipe(home, *args, recipe="demo-record-destroy")

    assert result.returncode == 2
    assert "just demo-record-destroy <stage> <pr>" in result.stderr
    assert not (home / "seen").exists()


@pytest.mark.parametrize(
    ("args", "left", "passed"),
    [
        (("apply", "42"), "0", "apply"),
        (("apply", "42", "", "3"), "3", "apply"),
        (("gone", "42", "retake", "3"), "3", "gone retake"),
    ],
    ids=["finished", "stopped", "stopped-retake"],
)
def test_destroy_passes_the_number_left(home: Path, args: tuple[str, ...], left: str, passed: str) -> None:
    """The fourth argument is the number of objects that a failed apply left."""
    result = run_recipe(home, *args, recipe="demo-record-destroy")

    assert result.returncode == 0, result.stderr
    assert (home / "left").read_text().strip() == left
    assert (home / "seen").read_text().splitlines()[-1].endswith(f"python e2e/record_destroy.py {passed}")


@pytest.mark.parametrize("args", [("apply", "42", "", "drie"), ("apply", "42", "", "0"), ("plan", "42", "", "3")])
def test_destroy_refuses_a_wrong_number_left(home: Path, args: tuple[str, ...]) -> None:
    """Only apply and gone take a number above zero."""
    result = run_recipe(home, *args, recipe="demo-record-destroy")

    assert result.returncode == 2
    assert "number of objects" in result.stderr
    assert not (home / "seen").exists()
