# SPDX-License-Identifier: MPL-2.0
"""Tests for the two runs of the HR chain in the OVHcloud Lakehouse spike (#631)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import NoReturn, Self

import polars as pl
import pytest
from polars.testing import assert_frame_equal
from tests.parity import chain
from tests.spikes.lakehouse_modules import load

lh_chain = load("lh_chain")
lh_report = load("lh_report")
lh_workaround = load("lh_workaround")

DAY = date(2026, 3, 2)


class LakeReachedError(Exception):
    """The run got to the lake, past the point where it empties it."""


class UnreachableLake:
    """A catalog that stops a run at its first connection."""

    def connect(self, **_options: bool) -> NoReturn:
        """Stop the run."""
        raise LakeReachedError


def make_run(fte: str = "0.6000", day: date = DAY) -> chain.RouteRun:
    """Return a complete run with one gold table, which holds the contract that the seed changes."""
    contracts = pl.DataFrame(
        {
            "contract_id": ["100042-1", "100043-1"],
            "fte": [Decimal(fte), Decimal("0.8000")],
            "start_date": [date(2020, 1, 1), date(2021, 5, 1)],
            "modified_at": [datetime(2026, 1, 1, 12, tzinfo=UTC)] * 2,
            "is_current": [True, True],
        },
        schema_overrides={"fte": pl.Decimal(5, 4), "modified_at": pl.Datetime("us", "Europe/Amsterdam")},
    )
    return chain.RouteRun(
        planned=frozenset({"gold.hr_contract"}),
        written=frozenset({"gold.hr_contract"}),
        tables={"gold.hr_contract": contracts},
        bronze_rows={"bronze.contract": 2},
        dates=frozenset({day}),
    )


@pytest.fixture
def drops(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Record the lakes that the parity chain empties."""
    dropped: list[object] = []
    monkeypatch.setattr(chain, "drop_schemas", dropped.append)
    return dropped


def test_first_run_empties_the_lake(tmp_path: Path, drops: list[object]) -> None:
    """Run 1 starts on an empty lake."""
    lake = UnreachableLake()
    with pytest.raises(LakeReachedError):
        lh_chain.run_number(1, lake, [], tmp_path)
    assert drops == [lake]


def test_second_run_keeps_the_lake(tmp_path: Path, drops: list[object]) -> None:
    """Run 2 builds on the tables of run 1."""
    with pytest.raises(LakeReachedError):
        lh_chain.run_number(2, UnreachableLake(), [], tmp_path)
    assert drops == []


def test_drop_is_restored_after_error(tmp_path: Path) -> None:
    """A failed run does not leave the parity chain patched."""
    original = chain.drop_schemas
    with pytest.raises(LakeReachedError):
        lh_chain.run_keeping_lake(UnreachableLake(), [], tmp_path)
    assert chain.drop_schemas is original


def test_run_round_trip(tmp_path: Path) -> None:
    """A saved run comes back with the same values and types."""
    run = make_run()
    lh_chain.save_run(tmp_path / "run1", run)
    loaded = lh_chain.load_run(tmp_path / "run1")
    assert loaded._replace(tables={}) == run._replace(tables={})
    assert loaded.tables.keys() == run.tables.keys()
    assert_frame_equal(loaded.tables["gold.hr_contract"], run.tables["gold.hr_contract"])


def test_equal_runs_have_no_problems() -> None:
    """Two complete runs with the same rows agree."""
    assert lh_chain.compare(make_run(), make_run()) == []


def test_changed_value_is_named() -> None:
    """A difference names the table, the column and both sides."""
    [problem] = lh_chain.compare(make_run(), make_run("1.0000"))
    assert problem.startswith("gold.hr_contract: column fte")
    assert "0.6 on the local reference, 1.0 on this run" in problem


def test_other_utc_date_is_reported() -> None:
    """A reference of another day does not prove a difference."""
    problems = lh_chain.compare(make_run(), make_run(day=date(2026, 3, 3)))
    assert any("the UTC date changed" in problem for problem in problems)


def test_local_run_without_workaround_works(tmp_path: Path) -> None:
    """A complete local run is the reference itself."""
    noted = lh_chain.judge(1, make_run(), tmp_path / "local", lh_workaround.Findings())
    assert noted.outcome == "works"


def test_workarounds_are_named(tmp_path: Path) -> None:
    """A good run on a lake that differs from the platform names each difference."""
    findings = lh_workaround.Findings(schemas_through="api", writer_account="admin")
    noted = lh_chain.judge(1, make_run(), tmp_path / "local", findings)
    assert noted.outcome == "works-with-workaround"
    assert "schemas_through" in noted.detail
    assert "writer_account" in noted.detail
    assert "realm_header" not in noted.detail


def test_incomplete_local_run_fails(tmp_path: Path) -> None:
    """A reference with an empty source proves nothing."""
    run = make_run()._replace(bronze_rows={"bronze.contract": 0})
    noted = lh_chain.judge(1, run, tmp_path / "local", lh_workaround.Findings())
    assert noted.outcome == "fails"
    assert "bronze.contract: no rows" in noted.detail


@pytest.mark.parametrize(("fte", "outcome"), [("1.0000", "works"), ("0.6000", "fails")])
def test_second_local_run_needs_a_new_fte(tmp_path: Path, fte: str, outcome: str) -> None:
    """Run 2 means something only when the changed contract reached gold."""
    results = tmp_path / "local"
    lh_chain.save_run(results / "run1", make_run())
    noted = lh_chain.judge(2, make_run(fte), results, lh_workaround.Findings())
    assert noted.outcome == outcome
    assert "100042-1" in noted.detail


@pytest.mark.parametrize(("fte", "outcome"), [("0.6000", "works"), ("1.0000", "fails")])
def test_ovh_run_is_held_against_local(tmp_path: Path, fte: str, outcome: str) -> None:
    """On ovh the saved local run of the same number is the reference."""
    lh_chain.save_run(tmp_path / "local" / "run1", make_run())
    noted = lh_chain.judge(1, make_run(fte), tmp_path / "ovh", lh_workaround.Findings())
    assert noted.outcome == outcome


def test_ovh_run_without_reference(tmp_path: Path) -> None:
    """Without a local run the step cannot compare, and says which recipes make one."""
    with pytest.raises(
        FileNotFoundError, match=r"just spike-lakehouse-local.*only after.*just spike-lakehouse-destroy"
    ):
        lh_chain.judge(1, make_run(), tmp_path / "ovh", lh_workaround.Findings())


def run_main(results: Path, number: str, monkeypatch: pytest.MonkeyPatch) -> lh_report.StepResult:
    """Run the module as the recipe does, and return the record that it added."""
    monkeypatch.setenv("LH_RESULTS", str(results))
    lh_chain.main([number])
    return lh_report.read_results(results / lh_report.STEPS_FILE)[-1]


def test_missing_findings_are_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A step that cannot start ends normally, with the reason in its record."""
    record = run_main(tmp_path / "local", "1", monkeypatch)
    assert (record.step, record.outcome) == ("chain-1", "fails")
    assert "just spike-lakehouse-run" in record.detail


@pytest.mark.parametrize(("number", "kept"), [("1", False), ("2", True)])
def test_failed_run_leaves_no_old_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, number: str, *, kept: bool
) -> None:
    """Run 1 gets a new dlt folder, and a failed run keeps no result of an earlier one."""
    results = tmp_path / "local"
    lh_workaround.write_findings(results / lh_workaround.FINDINGS_FILE, lh_workaround.Findings())
    state = results / "dlt" / "state"
    state.parent.mkdir()
    state.touch()
    lh_chain.save_run(results / f"run{number}", make_run())

    def fail(*_args: object) -> NoReturn:
        raise LakeReachedError

    monkeypatch.setattr(lh_chain, "apply", lambda *_args: None)
    monkeypatch.setattr(lh_chain, "get_lake_catalog", lambda _settings: UnreachableLake())
    monkeypatch.setattr(lh_chain, "LakeSettings", lambda: None)
    monkeypatch.setattr(lh_chain, "pad_a_assets", lambda *_args: [])
    monkeypatch.setattr(lh_chain, "SourceSettings", lambda: None)
    monkeypatch.setattr(lh_chain, "run_number", fail)
    record = run_main(results, number, monkeypatch)
    assert record.outcome == "fails"
    assert state.exists() is kept
    assert not (results / f"run{number}").exists()


@pytest.mark.parametrize(
    ("findings", "named"),
    [({"s3_prefix": "warehouse"}, "s3_prefix 'warehouse'"), ({"dlt_fits": False}, "dlt_fits is false")],
)
def test_finding_that_works_around_nothing(tmp_path: Path, findings: dict[str, object], named: str) -> None:
    """A platform setting or a dlt that does not fit is named, and does not change the outcome."""
    noted = lh_chain.judge(1, make_run(), tmp_path / "local", lh_workaround.Findings(**findings))
    assert noted.outcome == "works"
    assert named in noted.detail
    assert "workarounds" not in noted.detail


def with_contract_rows(run: chain.RouteRun, *current: tuple[str, bool]) -> chain.RouteRun:
    """Return ``run`` with these versions of the changed contract, as pairs of fte and whether it is current."""
    contracts = run.tables["gold.hr_contract"]
    changed, other = contracts.head(1), contracts.tail(1)
    versions = [
        changed.with_columns(fte=pl.lit(Decimal(fte), pl.Decimal(5, 4)), is_current=pl.lit(is_current))
        for fte, is_current in current
    ]
    return run._replace(tables={"gold.hr_contract": pl.concat([*versions, other])})


BROKEN_SECOND_RUNS = {
    "no current row": [("1.0000", False)],
    "two current rows": [("0.6000", True), ("1.0000", True)],
    "another fte": [("0.9000", True)],
}


@pytest.mark.parametrize("versions", BROKEN_SECOND_RUNS.values(), ids=BROKEN_SECOND_RUNS)
def test_second_run_needs_one_new_row(tmp_path: Path, versions: list[tuple[str, bool]]) -> None:
    """Run 2 needs exactly one current row of the changed contract, with the new fte."""
    results = tmp_path / "local"
    lh_chain.save_run(results / "run1", make_run())
    run = with_contract_rows(make_run(), *versions)
    noted = lh_chain.judge(2, run, results, lh_workaround.Findings())
    assert noted.outcome == "fails"


def test_first_run_needs_the_old_fte(tmp_path: Path) -> None:
    """A source that was already changed before run 1 makes run 2 prove nothing."""
    results = tmp_path / "local"
    lh_chain.save_run(results / "run1", make_run("0.9000"))
    noted = lh_chain.judge(2, make_run("1.0000"), results, lh_workaround.Findings())
    assert noted.outcome == "fails"


@pytest.mark.parametrize(("fte", "outcome"), [("1.0000", "works"), ("0.6000", "fails")])
def test_ovh_second_run_checks_the_reference(tmp_path: Path, fte: str, outcome: str) -> None:
    """A run that equals a broken local run 2 does not pass."""
    lh_chain.save_run(tmp_path / "local" / "run1", make_run())
    lh_chain.save_run(tmp_path / "local" / "run2", make_run(fte))
    lh_chain.save_run(tmp_path / "ovh" / "run1", make_run())
    noted = lh_chain.judge(2, make_run(fte), tmp_path / "ovh", lh_workaround.Findings())
    assert noted.outcome == outcome


class Source:
    """A source connection that holds one fte for every contract."""

    def __init__(self, fte: str) -> None:
        """Store the fte."""
        self.row = (Decimal(fte),)

    def __enter__(self) -> Self:
        """Start a transaction or a cursor."""
        return self

    def __exit__(self, *_error: object) -> None:
        """End it."""

    def cursor(self) -> "Source":
        """Return itself as the cursor."""
        return self

    def execute(self, *_statement: object) -> None:
        """Accept a statement."""

    def fetchone(self) -> tuple[Decimal]:
        """Return the row."""
        return self.row


@pytest.mark.parametrize(("fte", "changes"), [("0.6000", 1), ("1.0000", 0)])
def test_source_is_changed_only_once(monkeypatch: pytest.MonkeyPatch, fte: str, changes: int) -> None:
    """A repeat of local run 2 leaves a source with the new fte alone."""
    mutated: list[object] = []
    monkeypatch.setattr(lh_chain, "mutate_fte", mutated.append)
    lh_chain.mutate_once(Source(fte))
    assert len(mutated) == changes


DUMP_NAMES = ["source-1.sql", "source-2.sql"]


def save_reference(results: Path, day: date = DAY, outcome: str = "works") -> None:
    """Save both runs and their outcomes, as a local rehearsal does."""
    for number in (1, 2):
        lh_chain.save_run(results / f"run{number}", make_run(day=day))
        result = lh_report.StepResult(step=f"chain-{number}", outcome=outcome, seconds=1)
        lh_report.Recorder(results / "steps.jsonl").add(result)


@pytest.mark.parametrize("outcome", ["works", "works-with-workaround"])
def test_reference_of_today_is_accepted(tmp_path: Path, outcome: str) -> None:
    """Two passed runs of today with both dumps are a reference."""
    save_reference(tmp_path, outcome=outcome)
    assert lh_chain.reference_problems(tmp_path, DAY, DUMP_NAMES) == []


def test_missing_reference_names_every_part(tmp_path: Path) -> None:
    """Without a local run, each run, outcome and dump is a problem."""
    problems = " ".join(lh_chain.reference_problems(tmp_path, DAY, []))
    for part in ("run1", "run2", "chain-1", "chain-2", "source-1.sql", "source-2.sql"):
        assert part in problems


def test_reference_of_another_day_is_refused(tmp_path: Path) -> None:
    """Gold depends on the date, so a run of yesterday is no reference."""
    save_reference(tmp_path, day=date(2026, 3, 1))
    problems = lh_chain.reference_problems(tmp_path, DAY, DUMP_NAMES)
    assert len(problems) == 2
    assert all("2026-03-01" in problem for problem in problems)


@pytest.mark.parametrize("outcome", ["fails", "skipped"])
def test_reference_needs_passed_steps(tmp_path: Path, outcome: str) -> None:
    """A later failed record counts, not the earlier pass."""
    save_reference(tmp_path)
    lh_report.Recorder(tmp_path / "steps.jsonl").add(lh_report.StepResult(step="chain-2", outcome=outcome, seconds=1))
    [problem] = lh_chain.reference_problems(tmp_path, DAY, DUMP_NAMES)
    assert "chain-2" in problem


def test_reference_action_exits_with_problems(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The action judges the results of the runner against the date of today in UTC."""
    monkeypatch.setenv("LH_RESULTS", str(tmp_path))
    save_reference(tmp_path, day=datetime.now(UTC).date())
    lh_chain.main(["reference", *DUMP_NAMES])
    with pytest.raises(SystemExit) as stop:
        lh_chain.main(["reference", "source-1.sql"])
    # A code of its own, which the recipe tells apart from a check that could not run.
    assert stop.value.code == 3
    assert "source-2.sql" in caplog.text
