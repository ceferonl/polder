# SPDX-License-Identifier: MPL-2.0
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal

import dagster as dg
import psycopg2
from tests.lake_connection import connect_lake

from etl import platinum
from seed import source
from srdp.io.ducklake import DuckLakeSettings

ROOT_UNIT = "DH"
MUTATED_UNIT = "TEC-ICT"
MUTATED_FACULTY = "TEC"
CURRENT_UNITS = 21
FTE_DELTA = Decimal("0.4")


def _materialize(defs: dg.Definitions) -> dg.ExecuteInProcessResult:
    return dg.materialize(list(defs.assets), resources=defs.resources, raise_on_error=True)


def _query(settings: DuckLakeSettings, sql: str) -> list[tuple]:
    with connect_lake(settings) as conn:
        return conn.execute(sql).fetchall()


def _fte_per_unit(settings: DuckLakeSettings) -> dict[str, tuple[int, Decimal]]:
    rows = _query(settings, "SELECT org_unit_id, active_employees, total_fte FROM ducklake.platinum.fte_per_ou")
    return {unit: (employees, fte) for unit, employees, fte in rows}


def test_chain_fills_platinum(chain_defs, ducklake_settings, monkeypatch):
    """After one run platinum holds one row per current unit, with the UTC date of the run."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return datetime(2026, 12, 25, 23, 59, tzinfo=UTC)

    monkeypatch.setattr(platinum, "datetime", Clock)

    _materialize(chain_defs)

    rows = _query(
        ducklake_settings,
        "SELECT count(*), min(reference_date), max(reference_date) FROM ducklake.platinum.fte_per_ou",
    )
    assert rows == [(CURRENT_UNITS, date(2026, 12, 25), date(2026, 12, 25))]


def test_mutate_fte_changes_fte_per_ou(chain_defs, ducklake_settings, source_dsn):
    """mutate-fte raises total_fte of TEC-ICT and its ancestors by 0.4; head count stays."""
    _materialize(chain_defs)
    before = _fte_per_unit(ducklake_settings)
    with closing(psycopg2.connect(source_dsn)) as conn:
        source.mutate_fte(conn)

    _materialize(chain_defs)

    after = _fte_per_unit(ducklake_settings)
    changed = {unit for unit in after if after[unit] != before[unit]}
    assert changed == {MUTATED_UNIT, MUTATED_FACULTY, ROOT_UNIT}
    assert after[MUTATED_UNIT][1] - before[MUTATED_UNIT][1] == FTE_DELTA
    assert after[MUTATED_UNIT][0] == before[MUTATED_UNIT][0]
