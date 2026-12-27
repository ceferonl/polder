# SPDX-License-Identifier: MPL-2.0
"""Check that the recipe of the Azure video refuses to start without a running environment, offline."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUST = shutil.which("just")

pytestmark = pytest.mark.skipif(JUST is None, reason="just is not installed")


def test_recorder_needs_the_azure_settings(tmp_path: Path) -> None:
    assert JUST is not None
    result = subprocess.run(  # noqa: S603
        [JUST, "demo-record-azure", "platform"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(tmp_path)},
        check=False,
        timeout=60,
    )

    assert result.returncode == 2
    assert "azure.secrets not found" in result.stderr


KUBECTL = """#!/bin/sh
case "$*" in
  *"get configmap"*) echo 123 ;;
  port-forward*)
    echo started >> "$STUB_DIR/forwards"
    echo "Forwarding from 127.0.0.1:18082 -> 8082"
    if [ "$(wc -l < "$STUB_DIR/forwards")" -eq 1 ]; then echo "lost connection to pod" >&2; exit 1; fi
    trap 'echo ended >> "$STUB_DIR/ended"; exit 0' TERM
    n=0; while [ "$n" -lt 300 ]; do sleep 0.1; n=$((n + 1)); done ;;
esac
"""
TOFU = """#!/bin/sh
case "$*" in *output*) echo '"demo.example.com"' ;; esac
"""
UV = """#!/bin/sh
case "$*" in
  *record_azure.py*)
    n=0
    until [ "$(wc -l < "$STUB_DIR/forwards")" -ge 2 ] || [ "$n" -ge 100 ]; do sleep 0.1; n=$((n + 1)); done
    cp "$STUB_DIR/forwards" "$STUB_DIR/forwards-during-film" ;;
esac
"""
SETTINGS = (
    "ARM_SUBSCRIPTION_ID TF_VAR_resource_group_name TF_VAR_budget_amount TF_VAR_budget_contact_email "
    "TF_VAR_api_authorized_cidrs TF_VAR_dns_zone TF_VAR_dns_subdomain TF_VAR_kube_version"
)


def test_lost_forward_starts_again(tmp_path: Path) -> None:
    """The gateway stays reachable when kubectl loses its connection, and no forward outlives the recipe."""
    assert JUST is not None
    cfg = tmp_path / ".config/platform"
    cfg.mkdir(parents=True)
    (cfg / "azure.secrets").write_text("".join(f"{key}=x\n" for key in SETTINGS.split()), encoding="utf-8")
    (cfg / "azure-dns.secrets").write_text("OVH_ENDPOINT=x\nOVH_CLIENT_ID=x\nOVH_CLIENT_SECRET=x\n", encoding="utf-8")
    (cfg / "kubeconfig-azure.yaml").write_text("synthetic\n", encoding="utf-8")
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, script in {"kubectl": KUBECTL, "tofu": TOFU, "uv": UV}.items():
        (stubs / name).write_text(script, encoding="utf-8")
        (stubs / name).chmod(0o755)

    result = subprocess.run(  # noqa: S603
        [JUST, "demo-record-azure", "platform"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(tmp_path), "STUB_DIR": str(tmp_path), "PATH": f"{stubs}:{os.environ['PATH']}"},
        check=False,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "forwards-during-film").read_text(encoding="utf-8").count("started") == 2
    assert "the forward to the gateway ended" in result.stderr
    assert (tmp_path / "ended").exists()
