# SPDX-License-Identifier: MPL-2.0
"""Run the HR chain of pad A on the lakehouse, and hold it against the local reference.

Run 1 empties the lake. Run 2 keeps it and the state of dlt, so it reads only what changed in the source.
It runs in the runner image, which has no ``httpx``, so it cannot import ``lh_api``.
"""

import argparse
import logging
import os
import shutil
from collections.abc import Collection, Sequence
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path

import dagster as dg
import polars as pl
import psycopg2
import pytest
from lh_report import PASSED, STEPS_FILE, Noted, Recorder, read_results
from lh_workaround import FINDINGS_FILE, Findings, apply, read_findings
from psycopg2.extensions import connection
from pydantic import BaseModel
from tests.parity import chain
from tests.parity.report import DUCKLAKE, ICEBERG, compare_runs

# The runner has projects/hr/src on its path, and ty leaves projects/ out.
from etl.routes import pad_a_assets  # ty: ignore[import-not-found]
from seed.generate import MUTATION_CONTRACT_ID  # ty: ignore[import-not-found]
from seed.settings import SourceSettings  # ty: ignore[import-not-found]
from seed.source import MUTATION_FTE_AFTER, MUTATION_FTE_BEFORE, mutate_fte  # ty: ignore[import-not-found]
from srdp.io.lake import LakeCatalog, LakeSettings, get_lake_catalog

LOG = logging.getLogger("lh_chain")

REFERENCE_REFUSED = 3  # exit code; any other one means that the check did not run
LOCAL_TARGET = "local"
DLT_DIR = "dlt"
RECORD_FILE = "run.json"
CONTRACT_TABLE = "gold.hr_contract"
# The findings that change the platform code. `s3_prefix` is a platform setting, and `dlt_fits` changes nothing.
WORKAROUNDS = ("technical_schema", "schemas_through", "writer_account", "realm_header")


class _RunRecord(BaseModel):
    """Everything of a saved run that is not a table."""

    planned: frozenset[str]
    written: frozenset[str]
    tables: list[str]
    bronze_rows: dict[str, int]
    dates: frozenset[date]


def run_keeping_lake(catalog: LakeCatalog, route: Sequence[dg.AssetsDefinition], dlt_dir: Path) -> chain.RouteRun:
    """Run ``chain.run_route`` and keep the tables that the lake already has."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(chain, "drop_schemas", lambda _catalog: None)
        return chain.run_route(catalog, route, dlt_dir)


def run_number(
    number: int, catalog: LakeCatalog, route: Sequence[dg.AssetsDefinition], dlt_dir: Path
) -> chain.RouteRun:
    """Run the chain for the first time, on an empty lake, or for the second time, on the lake of run 1."""
    run = chain.run_route if number == 1 else run_keeping_lake
    return run(catalog, route, dlt_dir)


def save_run(directory: Path, run: chain.RouteRun) -> None:
    """Write each table of ``run`` as Parquet and the rest as JSON."""
    directory.mkdir(parents=True, exist_ok=True)
    for name, frame in run.tables.items():
        frame.write_parquet(directory / f"{name}.parquet")
    record = _RunRecord(
        planned=run.planned,
        written=run.written,
        tables=sorted(run.tables),
        bronze_rows=run.bronze_rows,
        dates=run.dates,
    )
    (directory / RECORD_FILE).write_text(record.model_dump_json(indent=2), encoding="utf-8")


def load_run(directory: Path) -> chain.RouteRun:
    """Read a run that ``save_run`` wrote.

    Raises:
        FileNotFoundError: If ``directory`` holds no run.
    """
    record = _RunRecord.model_validate_json((directory / RECORD_FILE).read_text(encoding="utf-8"))
    tables = {name: pl.read_parquet(directory / f"{name}.parquet") for name in record.tables}
    return chain.RouteRun(
        planned=record.planned,
        written=record.written,
        tables=tables,
        bronze_rows=record.bronze_rows,
        dates=record.dates,
    )


def compare(reference: chain.RouteRun, run: chain.RouteRun) -> list[str]:
    """Return how ``run`` differs from ``reference``, and what makes one of the two incomplete."""
    problems = compare_runs("pad A", reference, run).problems
    return [problem.replace(DUCKLAKE, "the local reference").replace(ICEBERG, "this run") for problem in problems]


def judge(number: int, run: chain.RouteRun, results: Path, findings: Findings) -> Noted:
    """Judge run ``number`` of the target whose results are in ``results``.

    The local run is the reference, so it only has to be complete, and its run 2 has to show the changed fte.
    Every other target is held against the saved local run of the same number.
    For run 2, both this target and the local reference must show the change of the fte between their runs.

    Raises:
        FileNotFoundError: If a local run that the judgement needs was not saved.
    """
    local = results.name == LOCAL_TARGET
    local_results = results.parent / LOCAL_TARGET
    reference = run if local else _load_saved(local_results / f"run{number}")
    if problems := compare(reference, run):
        return Noted("fails", "; ".join(problems))
    rows = sum(frame.height for frame in run.tables.values())
    detail = f"{len(run.tables)} gold and platinum tables, {rows} rows"
    if number == 2:  # noqa: PLR2004  # the second run
        changed, change = _fte_change(results, run)
        if not changed:
            return Noted("fails", change)
        if not local:
            changed, reference_change = _fte_change(local_results, reference)
            if not changed:
                return Noted("fails", f"the local reference: {reference_change}")
        detail = f"{detail}; {change}"
    if findings.s3_prefix:
        detail = f"{detail}; setting s3_prefix {findings.s3_prefix!r}"
    if not findings.dlt_fits:
        detail = f"{detail}; dlt_fits is false"
    defaults = Findings()
    workarounds = [name for name in WORKAROUNDS if getattr(findings, name) != getattr(defaults, name)]
    if workarounds:
        return Noted("works-with-workaround", f"{detail}; workarounds: {', '.join(workarounds)}")
    return Noted("works", detail)


def _load_saved(directory: Path) -> chain.RouteRun:
    """Read a saved run, and say how to make it when it is missing."""
    if not (directory / RECORD_FILE).exists():
        msg = f"no saved run at {directory}; `just spike-lakehouse-local` makes the local runs, and chain1 comes first"
        raise FileNotFoundError(msg)
    return load_run(directory)


def _fte_change(results: Path, second: chain.RouteRun) -> tuple[bool, str]:
    """Return whether gold shows the change of ``seed mutate-fte`` from run 1 in ``results`` to ``second``, in words."""
    before = _changed_fte(_load_saved(results / "run1"))
    after = _changed_fte(second)
    shown = [", ".join(map(str, rows)) or "no current row" for rows in (before, after)]
    change = f"fte of contract {MUTATION_CONTRACT_ID}: {shown[0]} in run 1, {shown[1]} in run 2"
    return before == [MUTATION_FTE_BEFORE] and after == [MUTATION_FTE_AFTER], change


def _changed_fte(run: chain.RouteRun) -> list[Decimal]:
    """Return the fte of each current gold row of the contract that ``seed mutate-fte`` changes."""
    current = run.tables[CONTRACT_TABLE].filter(pl.col("contract_id") == MUTATION_CONTRACT_ID, pl.col("is_current"))
    return current["fte"].to_list()


def reference_problems(results: Path, today: date, dumps: Collection[str]) -> list[str]:
    """Return why the local rehearsal cannot serve as reference, empty when it can.

    Args:
        results: The results of the local target.
        today: The UTC date that both runs must have.
        dumps: The file names of the source dumps that exist.

    Returns:
        One line per problem of a run, an outcome or a dump.
    """
    outcomes = {result.step: result.outcome for result in read_results(results / STEPS_FILE)}
    problems = []
    for number in (1, 2):
        record = results / f"run{number}" / RECORD_FILE
        if not record.exists():
            problems.append(f"run{number} has no saved run")
        elif (dates := _RunRecord.model_validate_json(record.read_text(encoding="utf-8")).dates) != {today}:
            problems.append(f"run{number} is of {', '.join(map(str, sorted(dates)))}, not only of today {today}")
        if (outcome := outcomes.get(f"chain-{number}")) not in PASSED:
            problems.append(f"step chain-{number} has outcome {outcome or 'none'}")
        if f"source-{number}.sql" not in dumps:
            problems.append(f"the dump source-{number}.sql is missing")
    return problems


def mutate_once(conn: connection) -> None:
    """Run ``seed mutate-fte``, unless an earlier call of the recipe already did."""
    with conn, conn.cursor() as cur:
        cur.execute("SELECT fte FROM contract WHERE contract_id = %s", (MUTATION_CONTRACT_ID,))
        row = cur.fetchone()
    if row is None or row[0] != MUTATION_FTE_AFTER:
        mutate_fte(conn)


def _chain_step(number: int, results: Path) -> Noted:
    """Run the chain for the ``number``th time, save the run and judge it."""
    findings = read_findings(results / FINDINGS_FILE)
    directory = results / f"run{number}"
    # A run that fails must not leave an earlier result behind, which a later step would take for this one.
    shutil.rmtree(directory, ignore_errors=True)
    if number == 1:
        shutil.rmtree(results / DLT_DIR, ignore_errors=True)
    apply(findings, "writer")
    catalog = get_lake_catalog(LakeSettings())
    run = run_number(number, catalog, pad_a_assets(SourceSettings(), catalog), results / DLT_DIR)
    save_run(directory, run)
    return judge(number, run, results, findings)


def main(argv: list[str] | None = None) -> None:
    """Run the chain once and record the step ``chain-<number>`` in ``$LH_RESULTS``, or change the source.

    ``reference <dump names>`` checks the local rehearsal of today.

    Raises:
        SystemExit: With code ``REFERENCE_REFUSED``, if ``reference`` finds a problem.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("1", "2", "mutate-fte", "reference"))
    parser.add_argument("dumps", nargs="*", help="the source dumps that exist, for reference")
    args = parser.parse_args(argv)
    action = args.action
    logging.basicConfig(format="%(message)s")
    logging.getLogger("lh_report").setLevel(logging.INFO)
    if action == "reference":
        problems = reference_problems(Path(os.environ["LH_RESULTS"]), datetime.now(UTC).date(), args.dumps)
        for problem in problems:
            LOG.error("%s", problem)
        if problems:
            raise SystemExit(REFERENCE_REFUSED)
        return
    if action == "mutate-fte":
        with closing(psycopg2.connect(SourceSettings().dsn.get_secret_value())) as conn:
            mutate_once(conn)
        return
    number = int(action)
    results = Path(os.environ["LH_RESULTS"])
    Recorder(results / STEPS_FILE).run(f"chain-{number}", partial(_chain_step, number, results))


if __name__ == "__main__":
    main()
