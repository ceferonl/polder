# SPDX-License-Identifier: MPL-2.0
"""Run the HR chain of pad A on the lakehouse, and hold it against the local reference.

Run 1 empties the lake. Run 2 keeps it and the state of dlt, so it reads only what changed in the source.
It runs in the runner image, which has no ``httpx``, so it cannot import ``lh_api``.
"""

import argparse
import logging
import os
import shutil
from collections.abc import Sequence
from datetime import date
from functools import partial
from pathlib import Path

import dagster as dg
import polars as pl
import pytest
from lh_report import STEPS_FILE, Noted, Recorder
from lh_workaround import FINDINGS_FILE, Findings, apply, read_findings
from pydantic import BaseModel
from tests.parity import chain
from tests.parity.report import DUCKLAKE, ICEBERG, compare_runs

# The runner has projects/hr/src on its path, and ty leaves projects/ out.
from etl.routes import pad_a_assets  # ty: ignore[import-not-found]
from seed.generate import MUTATION_CONTRACT_ID  # ty: ignore[import-not-found]
from seed.settings import SourceSettings  # ty: ignore[import-not-found]
from srdp.io.lake import LakeCatalog, LakeSettings, get_lake_catalog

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

    Raises:
        FileNotFoundError: If a local run that the judgement needs was not saved.
    """
    local = results.name == LOCAL_TARGET
    reference = run if local else _load_local(results.parent / LOCAL_TARGET / f"run{number}")
    if problems := compare(reference, run):
        return Noted("fails", "; ".join(problems))
    rows = sum(frame.height for frame in run.tables.values())
    detail = f"{len(run.tables)} gold and platinum tables, {rows} rows"
    if local and number == 2:  # noqa: PLR2004  # the second run
        before = _changed_fte(_load_local(results / "run1"))
        after = _changed_fte(run)
        change = f"fte of contract {MUTATION_CONTRACT_ID}: {before} in run 1, {after} in run 2"
        if before == after:
            return Noted("fails", change)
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


def _load_local(directory: Path) -> chain.RouteRun:
    """Read a saved local run, and say how to make it when it is missing."""
    if not (directory / RECORD_FILE).exists():
        msg = f"no local reference at {directory}; run `just spike-lakehouse-local` first"
        raise FileNotFoundError(msg)
    return load_run(directory)


def _changed_fte(run: chain.RouteRun) -> str:
    """Return the current fte in gold of the contract that ``seed mutate-fte`` changes."""
    current = run.tables[CONTRACT_TABLE].filter(pl.col("contract_id") == MUTATION_CONTRACT_ID, pl.col("is_current"))
    return ", ".join(str(fte) for fte in current["fte"])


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
    """Run the chain once and record the step ``chain-<number>`` in ``$LH_RESULTS``."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("number", type=int, choices=(1, 2))
    number = parser.parse_args(argv).number
    logging.basicConfig(format="%(message)s")
    logging.getLogger("lh_report").setLevel(logging.INFO)
    results = Path(os.environ["LH_RESULTS"])
    Recorder(results / STEPS_FILE).run(f"chain-{number}", partial(_chain_step, number, results))


if __name__ == "__main__":
    main()
