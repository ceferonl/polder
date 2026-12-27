"""Film the integration layer on Scaleway in stages, from a source change to the answer of the gateway."""

import sys
from functools import partial
from pathlib import Path

from film import FilmSegment
from gateway_change import SurnameChange, change_surname, read_surname
from install_plan import cut_scene
from integration_plan import workload_table
from pydantic import Field
from record import SystemClock
from record_platform import browser_context
from recording_plan import RECORDING_LIMIT_SECONDS, title_page
from scaleway_plan import GATEWAY_COMMAND, HEADING, SCALEWAY_SCENES, change_table, closing_page
from secret_guard import read_env_file
from stage_recorder import (
    PreparedStage,
    StagedVideo,
    StageFilm,
    StageSettings,
    Studio,
    film_page,
    film_terminal,
    open_stage,
    run_command,
    run_stages,
)

from oeapi import DemoSettings
from stack import Chain, RunLimits, docker_graphql
from targets import TargetSettings, target_runner

PUBLIC_SETTINGS = frozenset(
    {"SRDP_BILLING_ALERT", "TF_VAR_node_type", "TF_VAR_integration_node_count", "TF_VAR_kube_version"}
)
SCENES = {scene.key: scene for scene in SCALEWAY_SCENES}
WORKLOADS_ARGV = (
    "kubectl", "--request-timeout=10s", "--namespace=integration", "get", "deployments", "-o", "json",
)  # fmt: skip


class ScalewaySettings(StageSettings):
    """Settings of the video, read from the environment.

    Attributes:
        platform_dir: Folder with the settings of Scaleway.
    """

    platform_dir: Path = Field(default_factory=lambda: Path.home() / ".config/platform")


def film_platform(studio: Studio) -> list[FilmSegment]:
    """Film the title page and the programs of the integration layer."""
    workloads = workload_table(run_command(WORKLOADS_ARGV))
    stage = open_stage(studio, browser_context(studio.browser))
    shown = ("kubectl get deployments", workloads)
    return [
        *film_page(stage, SCENES["title"], title_page(studio.meta, HEADING)),
        *film_terminal(stage, SCENES["workloads"], shown, "workloads: every program has a ready pod"),
    ]


def _film_change(change: SurnameChange, studio: Studio) -> list[FilmSegment]:
    stage = open_stage(studio, browser_context(studio.browser))
    scene = cut_scene(SCENES["change"], change.seconds)
    shown = (GATEWAY_COMMAND, change_table(change.before, change.after))
    check = f"change: the gateway gives another surname after {change.seconds:.0f} s"
    return [
        *film_terminal(stage, scene, shown, check),
        *film_page(stage, SCENES["closing"], closing_page()),
    ]


def prepare_change() -> StageFilm:
    """Change the source, wait for the gateway, and return the function that films the result."""
    # The settings come from the environment.
    demo = DemoSettings()  # ty: ignore[missing-argument]
    target = TargetSettings()
    clock = SystemClock()
    runner = target_runner(target)
    chain = Chain(docker_graphql(runner), RunLimits(), clock)
    return partial(_film_change, change_surname(chain, runner, clock, partial(read_surname, demo, target)))


def scaleway_video() -> StagedVideo:
    """Read the settings and describe the video.

    Raises:
        ValidationError: A setting is missing or has a wrong value.
        FileNotFoundError: A secrets file is missing.
    """
    settings = ScalewaySettings()
    # The settings come from the environment.
    demo = DemoSettings()  # ty: ignore[missing-argument]
    private = {
        key: value
        for key, value in read_env_file(settings.platform_dir / "scaleway.secrets").items()
        if key not in PUBLIC_SETTINGS
    }
    return StagedVideo(
        name="integratielaag-scaleway",
        environment="Scaleway, regio Amsterdam",
        limit_seconds=RECORDING_LIMIT_SECONDS,
        output_root=settings.output_root,
        known={**private, **read_env_file(demo.clients_file), "domain": demo.domain},
        stages={"platform": film_platform, "change": PreparedStage(prepare_change)},
    )


if __name__ == "__main__":
    sys.exit(run_stages(sys.argv[1:], scaleway_video))
