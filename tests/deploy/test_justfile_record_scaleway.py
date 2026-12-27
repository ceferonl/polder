# SPDX-License-Identifier: MPL-2.0
"""Check that the recipe of the Scaleway video refuses to start without a running environment, offline."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


def test_recorder_needs_the_scaleway_settings(tmp_path: Path) -> None:
    assert JUST is not None
    result = subprocess.run(  # noqa: S603
        [JUST, "demo-record-scaleway", "platform"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
        timeout=60,
    )

    assert result.returncode == 1
    assert "scaleway.secrets not found" in result.stderr
