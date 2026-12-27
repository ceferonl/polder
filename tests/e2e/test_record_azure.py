"""Offline tests for the settings of the Azure video in `e2e/record_azure.py`."""

from pathlib import Path

import pytest
from record_azure import azure_video
from stage_recorder import PreparedStage


@pytest.fixture
def platform_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Give a folder with made-up settings and accounts."""
    accounts = tmp_path / "azure/zitadel-service-accounts-kind.secrets"
    accounts.parent.mkdir()
    accounts.write_text("CLIENT_SECRET_WITH_ROLE=synthetic-secret\n", encoding="utf-8")
    (tmp_path / "azure.secrets").write_text(
        "TF_VAR_resource_group_name=synthetic-group\nTF_VAR_location=swedencentral\n", encoding="utf-8"
    )
    monkeypatch.setenv("SRDP_PLATFORM_DIR", str(tmp_path))
    monkeypatch.setenv("SRDP_DOMAIN", "demo.example.com")
    monkeypatch.setenv("SRDP_PROJECT_ID", "123")
    monkeypatch.setenv("DEMO_CLIENTS_FILE", str(accounts))
    monkeypatch.setenv("SRDP_TESTSET_TARGET", "kubernetes")
    monkeypatch.setenv("SRDP_TESTSET_GATEWAY_URL", "http://127.0.0.1:18082")
    return tmp_path


@pytest.mark.usefixtures("platform_dir")
def test_video_has_its_stages() -> None:
    video = azure_video()

    assert video.name == "integratielaag-azure"
    assert tuple(video.stages) == ("platform", "change")
    assert isinstance(video.stages["change"], PreparedStage)


@pytest.mark.usefixtures("platform_dir")
def test_private_settings_and_domain_are_known() -> None:
    """The region is public, so the video may show it."""
    known = azure_video().known

    assert {"synthetic-group", "synthetic-secret", "demo.example.com"} <= set(known.values())
    assert "swedencentral" not in known.values()
