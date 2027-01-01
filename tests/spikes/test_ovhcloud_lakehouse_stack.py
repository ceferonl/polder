# SPDX-License-Identifier: MPL-2.0
"""Tests for the stack with Dagster and the readers of the OVHcloud Lakehouse spike (#631)."""

import contextlib
import io
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import duckdb
import polars as pl
import pytest
from fastapi.testclient import TestClient
from report.data import REPORT_COLUMNS
from tests.spikes.lakehouse_modules import SPIKE, load

from etl.gold_ods import ODS_TABLES
from srdp.api import main as api_main
from srdp.io.lake import LAKE_ALIAS

lh_report = load("lh_report")
lh_start = load("lh_start")
lh_stack_checks = load("lh_stack_checks")
lh_workaround = load("lh_workaround")

REPO = Path(__file__).resolve().parents[2]
ods_step = lh_stack_checks._ods_step  # the `stack` fixture replaces it
UP = 1000.0
RUN_ID = "11111111-2222-3333-4444-555555555555"
TOKEN = "synthetic-test-token"  # noqa: S105 - a test value
EMPLOYEES = 3
UNITS = 2

DEFINITIONS_SCRIPT = """
import lh_definitions
from etl import definitions
for defs in (definitions.defs, lh_definitions.defs):
    print(",".join(sorted(sensor.name for sensor in defs.sensors)))
    print(",".join(sorted(schedule.name for schedule in defs.schedules)))
"""


def test_definitions_drop_only_lineage_sensor(tmp_path: Path) -> None:
    """The stack loads every definition of the hr code location but the lineage sensor."""
    lh_workaround.write_findings(tmp_path / "findings.json", lh_workaround.Findings())
    accounts = {
        f"LAKEHOUSE_SPIKE_{account}_{field}": "synthetic"
        for account in ("WRITER", "ADMIN")
        for field in ("CLIENT_ID", "CLIENT_SECRET", "S3_KEY_ID", "S3_SECRET")
    }
    env = {
        **os.environ,
        **accounts,
        "PYTHONPATH": os.pathsep.join([str(SPIKE), str(REPO / "projects" / "hr" / "src")]),
        "LH_RESULTS": str(tmp_path),
        "LAKE_FORMAT": "iceberg",
        "ICEBERG_CATALOG_URL": "http://catalog.invalid",
        "ICEBERG_WAREHOUSE": "lake",
        "ICEBERG_OAUTH2_TOKEN_URL": "http://catalog.invalid/token",
        "ICEBERG_OAUTH2_SCOPE": "PRINCIPAL_ROLE:ALL",
        "ICEBERG_S3_BUCKET": "lake",
        "ICEBERG_S3_ENDPOINT": "store.invalid:9000",
        "ICEBERG_S3_REGION": "synthetic",
        "ICEBERG_S3_URL_STYLE": "path",
        "HR_SOURCE_DSN": "postgresql://u:p@127.0.0.1:1/none",
        "ODS_PG_USER": "u",
        "ODS_PG_PASSWORD": "p",
        "MARQUEZ_URL": "http://marquez.invalid:5000",
    }
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", DEFINITIONS_SCRIPT], env=env, capture_output=True, text=True, check=False, timeout=120
    )
    assert result.returncode == 0, result.stderr
    platform_sensors, platform_schedules, sensors, schedules = (
        set(line.split(",")) for line in result.stdout.splitlines()
    )
    assert "openlineage_sensor" in platform_sensors
    assert sensors == platform_sensors - {"openlineage_sensor"}
    assert schedules == platform_schedules
    assert "chain_schedule" in schedules


def lake_connection(employees: int = EMPLOYEES, units: int = UNITS) -> duckdb.DuckDBPyConnection:
    """Return a lake in memory with the two tables that the readers read."""
    conn = duckdb.connect()
    conn.execute(f"ATTACH ':memory:' AS {LAKE_ALIAS}")
    for schema, table, rows in (("gold", "hr_employee", employees), ("platinum", "fte_per_ou", units)):
        conn.execute(f"CREATE SCHEMA {LAKE_ALIAS}.{schema}")
        conn.execute(f"CREATE TABLE {LAKE_ALIAS}.{schema}.{table} AS SELECT range AS id FROM range({rows})")
    return conn


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Authorization": f"Bearer {TOKEN}"}, 200),
        ({}, 401),
        ({"Authorization": "Bearer other-token"}, 401),
        ({"Authorization": f"Basic {TOKEN}"}, 401),
    ],
)
def test_static_token_opens_tables(monkeypatch, headers: dict[str, str], status: int) -> None:
    """The API of the stack opens a table for its own token only."""
    monkeypatch.setattr(api_main, "_conn", lake_connection())
    response = TestClient(lh_start.api_app(TOKEN)).get("/catalog/tables/gold/hr_employee", headers=headers)
    assert response.status_code == status, response.text


class Stack:
    """Answers the HTTP calls of the check as webserver, API, console and dashboard would."""

    def __init__(self) -> None:
        """Start with a loaded code location, no run, and readers that agree with the lake."""
        self.runs: list[dict] = []
        self.location_error: str | None = None
        self.ods_check = True
        self.api_rows = {"hr_employee": EMPLOYEES, "fte_per_ou": UNITS}
        self.console_answer = b"d\x00\x01"
        self.console_sql: list[str] = []

    def http(self, url: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> bytes:
        """Answer one request."""
        if url == lh_stack_checks.GRAPHQL_URL:
            request = json.loads(body or b"")
            return json.dumps({"data": self.graphql(request["query"])}).encode()
        if url.startswith(lh_stack_checks.API_URL):
            assert (headers or {})["Authorization"] == f"Bearer {TOKEN}"
            return json.dumps({"row_count": self.api_rows[url.rsplit("/", 1)[1]]}).encode()
        if url == f"{lh_stack_checks.CONSOLE_URL}/ddb/run":
            self.console_sql.append((body or b"").decode())
            return self.console_answer
        assert url == f"{lh_stack_checks.DASHBOARD_URL}/_stcore/health"
        return b"ok"

    def graphql(self, query: str) -> dict:
        """Answer one query of Dagster."""
        if "workspaceOrError" in query:
            error = self.location_error
            found = {"__typename": "PythonError", "message": error} if error else {"__typename": "RepositoryLocation"}
            entry = {"name": "hr", "loadStatus": "LOADED", "locationOrLoadError": found}
            return {"workspaceOrError": {"locationEntries": [entry]}}
        if "daemonHealth" in query:
            return {"instance": {"daemonHealth": {"allDaemonStatuses": []}}}
        if "logsForRun" in query:
            event = {"evaluation": {"checkName": "ods_matches_gold", "success": self.ods_check}}
            return {"logsForRun": {"events": [{}, event], "cursor": "c", "hasMore": False}}
        return {"runsOrError": {"results": self.runs}}


def dagster_run(status: str = "SUCCESS", *, scheduled: bool = True, created: float = UP + 60) -> dict:
    """Return a run of the chain job as GraphQL gives it."""
    tags = [{"key": "dagster/schedule_name", "value": "chain_schedule"}] if scheduled else []
    return {"runId": RUN_ID, "status": status, "creationTime": created, "tags": tags}


@pytest.fixture
def stack(monkeypatch, tmp_path: Path) -> Stack:
    """Return a stack that was brought up at ``UP``, with the lake in memory."""
    lh_workaround.write_findings(tmp_path / "findings.json", lh_workaround.Findings())
    (tmp_path / lh_stack_checks.MARK_FILE).write_text(json.dumps({"started": UP}))
    monkeypatch.setenv("LH_RESULTS", str(tmp_path))
    monkeypatch.setenv("LAKEHOUSE_SPIKE_API_TOKEN", TOKEN)
    fake = Stack()

    class Catalog:
        def connect(self) -> duckdb.DuckDBPyConnection:
            return lake_connection()

    monkeypatch.setattr(lh_stack_checks, "_http", fake.http)
    monkeypatch.setattr(lh_stack_checks, "apply", lambda *_args: None)
    monkeypatch.setattr(lh_stack_checks, "LakeSettings", lambda: None)
    monkeypatch.setattr(lh_stack_checks, "get_lake_catalog", lambda _settings: Catalog())
    monkeypatch.setattr(lh_stack_checks, "_ods_step", lambda _findings: "3 ODS tables")
    return fake


def outcomes(results: Path) -> dict[str, tuple[str, str]]:
    """Return the last outcome and detail per step."""
    return {r.step: (r.outcome, r.detail) for r in lh_report.read_results(results / "steps.jsonl")}


def exit_code(*argv: str) -> object:
    """Run the check and return its exit code."""
    try:
        lh_stack_checks.main(list(argv))
    except SystemExit as err:
        return err.code
    return 0


def record_run(results: Path) -> None:
    """Record a passed chain run, which the steps of the readers need."""
    lh_report.Recorder(results / "steps.jsonl").run("stack-run", lambda: "run")


def give_report(monkeypatch, rows: int = UNITS) -> None:
    """Put the CSV report of the dashboard on standard input."""
    lines = [",".join(REPORT_COLUMNS), *(",".join("1" for _ in REPORT_COLUMNS) for _ in range(rows))]
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(f"{line}\n" for line in lines)))


@pytest.mark.parametrize(
    "runs",
    [[], [dagster_run(scheduled=False)], [dagster_run(created=UP - 1)]],
    ids=["no run", "manual run", "run of an earlier up"],
)
def test_check_waits_for_scheduled_run(stack: Stack, tmp_path: Path, capsys, runs: list[dict]) -> None:
    """Only a run of the schedule since the last up counts, and until then the check exits 75."""
    stack.runs = runs
    assert exit_code("find", "--seconds", "0") == 75
    assert capsys.readouterr().out == ""
    assert {outcome for outcome, _ in outcomes(tmp_path).values()} == {"fails"}


def test_check_finds_the_scheduled_run(stack: Stack, capsys) -> None:
    """The ID of the run is all that the recipe reads."""
    stack.runs = [dagster_run("STARTED")]
    assert exit_code("find", "--seconds", "0") == 0
    assert capsys.readouterr().out == f"{RUN_ID}\n"


def test_waiting_check_says_what_for(stack: Stack, caplog) -> None:
    """A wait names the run that it needs and the state of the code location."""
    with caplog.at_level("INFO"):
        assert exit_code("find", "--seconds", "0") == 75
    assert "waiting for a scheduled run of chain_job" in caplog.text
    assert "code location hr is LOADED" in caplog.text


def test_broken_code_location_fails(stack: Stack, tmp_path: Path) -> None:
    """A code location that does not load ends the check with every step recorded."""
    stack.location_error = "no findings at /var/lib/parity"
    assert exit_code("find", "--seconds", "0") == lh_stack_checks.BROKEN
    recorded = outcomes(tmp_path)
    assert recorded["stack-run"][0] == "fails"
    assert "no findings" in recorded["stack-run"][1]
    assert [recorded[step][0] for step in lh_stack_checks.STEPS[1:]] == ["skipped"] * 4


def test_new_check_forgets_old_outcomes(stack: Stack, tmp_path: Path) -> None:
    """An outcome of an earlier check does not survive a check that dies."""
    record_run(tmp_path)
    stack.runs = [dagster_run("STARTED")]
    exit_code("find", "--seconds", "0")
    assert outcomes(tmp_path)["stack-run"] == ("fails", "did not finish")


def test_mark_forgets_old_outcomes(stack: Stack, tmp_path: Path) -> None:
    """A new up takes the outcomes of the earlier stack away and moves the start time."""
    record_run(tmp_path)
    assert exit_code("mark") == 0
    assert outcomes(tmp_path)["stack-run"][0] == "fails"
    assert json.loads((tmp_path / lh_stack_checks.MARK_FILE).read_text())["started"] > UP


def test_forget_takes_outcomes_away(stack: Stack, tmp_path: Path) -> None:
    """Outcomes of an earlier check go, also when there is no mark."""
    record_run(tmp_path)
    (tmp_path / lh_stack_checks.MARK_FILE).unlink()
    assert exit_code("forget") == 0
    assert outcomes(tmp_path) == dict.fromkeys(lh_stack_checks.STEPS, ("fails", "did not finish"))


def test_unmark_removes_both_marks(stack: Stack, tmp_path: Path, monkeypatch) -> None:
    """The marks of both targets go, whatever target the runner has."""
    marks = [tmp_path / target / lh_stack_checks.MARK_FILE for target in ("local", "ovh")]
    for mark in marks:
        mark.parent.mkdir()
        mark.write_text("{}")
    monkeypatch.setenv("LH_RESULTS", str(tmp_path / "local"))
    assert exit_code("unmark") == 0
    assert not [mark for mark in marks if mark.exists()]
    assert exit_code("unmark") == 0


def test_unfinished_run_keeps_waiting(stack: Stack) -> None:
    """A run that still runs gives 75."""
    stack.runs = [dagster_run("STARTED")]
    assert exit_code("finish", RUN_ID, "--seconds", "0") == 75


def test_passed_run(stack: Stack, tmp_path: Path) -> None:
    """A run with a passed ODS check works, and the ODS is compared."""
    stack.runs = [dagster_run()]
    assert exit_code("finish", RUN_ID, "--seconds", "0") == 0
    assert outcomes(tmp_path)["stack-run"][0] == "works"
    assert outcomes(tmp_path)["stack-ods"] == ("works", "3 ODS tables")


@pytest.mark.parametrize(("status", "check"), [("FAILURE", True), ("CANCELED", True), ("SUCCESS", False)])
def test_failed_run_fails_the_check(stack: Stack, tmp_path: Path, status: str, *, check: bool) -> None:
    """A run that failed, or whose ODS check failed, fails with the run ID."""
    stack.runs = [dagster_run(status)]
    stack.ods_check = check
    assert exit_code("finish", RUN_ID, "--seconds", "0") == 0
    outcome, detail = outcomes(tmp_path)["stack-run"]
    assert outcome == "fails"
    assert RUN_ID in detail
    assert outcomes(tmp_path)["stack-ods"][0] == "skipped"


def test_equal_counts_work(stack: Stack, tmp_path: Path, monkeypatch) -> None:
    """Three readers that give the counts of the lake work."""
    record_run(tmp_path)
    give_report(monkeypatch)
    assert exit_code("readers") == 0
    recorded = outcomes(tmp_path)
    assert [recorded[f"stack-{reader}"][0] for reader in ("api", "console", "dashboard")] == ["works"] * 3
    assert [f"= {EMPLOYEES}" in sql or f"= {UNITS}" in sql for sql in stack.console_sql] == [True, True]


@pytest.mark.parametrize("reader", ["api", "console", "dashboard"])
def test_different_counts_fail(stack: Stack, tmp_path: Path, monkeypatch, reader: str) -> None:
    """A reader with another count or an error fails and is named, and the other readers still work."""
    record_run(tmp_path)
    give_report(monkeypatch, rows=UNITS + 1 if reader == "dashboard" else UNITS)
    if reader == "api":
        stack.api_rows["fte_per_ou"] = UNITS + 1
    if reader == "console":
        stack.console_answer = b"d\x00\x00Invalid Input Error: count"
    assert exit_code("readers") == 0
    recorded = outcomes(tmp_path)
    assert recorded[f"stack-{reader}"][0] == "fails"
    assert recorded[f"stack-{reader}"][1].count(reader)
    others = {"api", "console", "dashboard"} - {reader}
    assert {recorded[f"stack-{other}"][0] for other in others} == {"works"}


def test_empty_lake_never_works(stack: Stack, tmp_path: Path, monkeypatch) -> None:
    """Readers that agree on nothing prove nothing."""

    class Empty:
        def connect(self) -> duckdb.DuckDBPyConnection:
            return lake_connection(0, 0)

    monkeypatch.setattr(lh_stack_checks, "get_lake_catalog", lambda _settings: Empty())
    stack.api_rows = {"hr_employee": 0, "fte_per_ou": 0}
    record_run(tmp_path)
    give_report(monkeypatch, rows=0)
    assert exit_code("readers") == 0
    recorded = outcomes(tmp_path)
    assert {recorded[f"stack-{reader}"][0] for reader in ("api", "console", "dashboard")} == {"fails"}


def test_missing_report_fails(stack: Stack, tmp_path: Path, monkeypatch) -> None:
    """A report that the dashboard could not make is not a count."""
    record_run(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n"))
    assert exit_code("readers") == 0
    assert outcomes(tmp_path)["stack-dashboard"][0] == "fails"


def test_report_reason_is_recorded(stack: Stack, tmp_path: Path, monkeypatch) -> None:
    """What the recipe gives in place of a report says why there is none."""
    record_run(tmp_path)
    monkeypatch.setattr(sys, "stdin", io.StringIO("the dashboard raised: 401 Unauthorized\n"))
    assert exit_code("readers") == 0
    outcome, detail = outcomes(tmp_path)["stack-dashboard"]
    assert outcome == "fails"
    assert "gave no CSV: the dashboard raised: 401 Unauthorized" in detail


def test_runs_error_is_named(stack: Stack, monkeypatch) -> None:
    """Dagster answers a broken query with an error in place of the runs."""
    graphql = stack.graphql
    monkeypatch.setattr(
        stack,
        "graphql",
        lambda query: {"runsOrError": {"message": "storage is down"}} if "runsOrError" in query else graphql(query),
    )
    with pytest.raises(lh_stack_checks.StackError, match="storage is down"):
        lh_stack_checks.main(["find", "--seconds", "0"])
    assert "PythonError { message }" in lh_stack_checks.RUNS_QUERY


class Gold:
    """A lake and an ODS with one row per table, which a test can make differ."""

    def __init__(self, *, current: bool = True, ods_value: str = "a") -> None:
        """Store whether gold has a current row, and what the ODS holds."""
        self.current, self.ods_value = current, ods_value

    def frame(self, entity: str, value: str) -> pl.DataFrame:
        """Return one row of ``entity``."""
        return pl.DataFrame({column: [value] for column in ODS_TABLES[entity].columns})

    def connect(self):
        """Open the lake, or the ODS: both are only a context with a cursor."""
        return contextlib.nullcontext(self)

    def sql(self, query: str):
        """Return the gold table of ``query``."""
        entity = query.rsplit("hr_", 1)[1].strip('"')
        frame = self.frame(entity, "a").with_columns(is_current=pl.lit(self.current))
        return types.SimpleNamespace(pl=lambda: frame)

    def cursor(self):
        """Return a cursor of the ODS."""
        return contextlib.nullcontext(self)

    def close(self) -> None:
        """Close the ODS."""

    def read_table(self, _cur: object, table, _schema) -> pl.DataFrame:
        """Return the rows of an ODS table."""
        return self.frame(table.name.removeprefix("hr_"), self.ods_value)


def run_ods_step(monkeypatch, gold: Gold):
    """Run the real comparison of gold and ODS on ``gold``."""
    monkeypatch.setenv("ODS_PG_USER", "u")
    monkeypatch.setenv("ODS_PG_PASSWORD", "p")
    monkeypatch.setattr(lh_stack_checks, "apply", lambda *_args: None)
    monkeypatch.setattr(lh_stack_checks, "LakeSettings", lambda: None)
    monkeypatch.setattr(lh_stack_checks, "get_lake_catalog", lambda _settings: gold)
    monkeypatch.setattr(lh_stack_checks, "connect", lambda _settings: gold)
    monkeypatch.setattr(lh_stack_checks, "read_table", gold.read_table)
    return ods_step(lh_workaround.Findings())


def test_equal_ods_works(monkeypatch) -> None:
    assert run_ods_step(monkeypatch, Gold()).outcome == "works"


def test_ods_mismatch_fails(monkeypatch) -> None:
    with pytest.raises(lh_stack_checks.StackError, match=r"differs from gold in .*organisation"):
        run_ods_step(monkeypatch, Gold(ods_value="b"))


def test_empty_gold_fails_the_ods(monkeypatch) -> None:
    with pytest.raises(lh_stack_checks.StackError, match="no current row"):
        run_ods_step(monkeypatch, Gold(current=False))


def test_readers_norm_uses_the_reader(stack: Stack, monkeypatch) -> None:
    accounts = []
    monkeypatch.setattr(lh_stack_checks, "apply", lambda _findings, account: accounts.append(account))
    lh_stack_checks._norm(lh_workaround.Findings())
    assert accounts == ["reader"]


def test_workaround_is_named(stack: Stack, tmp_path: Path, monkeypatch) -> None:
    """A step that needed a workaround says so, as the chain does."""
    findings = lh_workaround.Findings(writer_account="admin", s3_prefix="x")
    lh_workaround.write_findings(tmp_path / "findings.json", findings)
    record_run(tmp_path)
    give_report(monkeypatch)
    exit_code("readers")
    outcome, detail = outcomes(tmp_path)["stack-api"]
    assert outcome == "works-with-workaround"
    assert "workarounds: writer_account" in detail
    assert "s3_prefix" in detail
