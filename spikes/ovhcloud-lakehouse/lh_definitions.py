# SPDX-License-Identifier: MPL-2.0
"""The hr code location on the managed lakehouse, without the lineage sensor.

The code server, the runs and their step processes each load this module, so each one applies the workarounds.
"""

import os
from pathlib import Path

import dagster as dg
from lh_workaround import FINDINGS_FILE, apply, read_findings

from srdp.lineage.sensor import LINEAGE_SENSOR_NAME

apply(read_findings(Path(os.environ["LH_RESULTS"]) / FINDINGS_FILE), "writer")

# After apply, because the module builds its definitions while it loads. ty leaves projects/ out.
from etl import definitions as platform  # noqa: E402  # ty: ignore[unresolved-import]


def _without_lineage_sensor(definitions: dg.Definitions) -> dg.Definitions:
    """Return ``definitions`` without the sensor that sends runs to Marquez, which the stack does not have."""
    return dg.Definitions(
        assets=definitions.assets,
        asset_checks=definitions.asset_checks,
        jobs=definitions.jobs,
        schedules=definitions.schedules,
        sensors=[sensor for sensor in definitions.sensors or [] if sensor.name != LINEAGE_SENSOR_NAME],
        resources=definitions.resources,
    )


# Dagster refuses a module with two Definitions, so only the module of the platform is imported.
defs = _without_lineage_sensor(platform.defs)
