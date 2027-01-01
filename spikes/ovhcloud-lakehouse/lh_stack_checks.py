# SPDX-License-Identifier: MPL-2.0
"""Check the stack of the spike: the scheduled chain run, its ODS and the three readers.

It runs in the runner image, which has no ``httpx``, and records each step ``stack-*`` in ``$LH_RESULTS``.
``mark`` starts a new stack, ``find`` prints the ID of its first scheduled run, ``finish`` judges that run,
and ``readers`` holds the API, the console and the CSV report on standard input against the lake.
``forget`` takes the outcomes of an earlier check away, and ``unmark`` the marks of both targets.
"""

import argparse
import csv
import json
import logging
import os
import sys
import time
import urllib.request
from collections.abc import Callable
from functools import partial
from pathlib import Path

from lh_report import STEPS_FILE, Noted, Recorder, StepResult
from lh_workaround import FINDINGS_FILE, Findings, apply, judge_passed, read_findings
from pydantic import BaseModel

# The runner has projects/hr/src on its path, and ty leaves projects/ out.
from report.data import REPORT_COLUMNS  # ty: ignore[unresolved-import]

from etl.gold_ods import ODS_TABLES  # ty: ignore[unresolved-import]
from srdp.io.lake import LakeSettings, get_lake_catalog, table_ref
from srdp.layers import GOLD_SCHEMA, current_rows
from srdp.ods.assets import ODS_CHECK_NAME, ods_check
from srdp.ods.tables import OdsSettings, connect, read_table
from srdp.orchestration.chain import ACTIVE_RUN_STATUSES, CHAIN_JOB_NAME, CHAIN_SCHEDULE_NAME

LOG = logging.getLogger("lh_stack_checks")

STEPS = ("stack-run", "stack-ods", "stack-api", "stack-console", "stack-dashboard")
MARK_FILE = "stack-up.json"
TARGETS = ("local", "ovh")  # each has its results in a directory of that name, next to the other one
WAITING = 75  # exit code: run the check again
BROKEN = 4  # exit code: the code location does not load, and every step is recorded
LOCATION = "hr"

GRAPHQL_URL = "http://webserver:3000/graphql"
API_URL = "http://api:8000"
CONSOLE_URL = "http://console:8080"
DASHBOARD_URL = "http://dashboard:8000"
# The two tables that the API and the console read, the dashboard reads the second one.
EMPLOYEES = (GOLD_SCHEMA, "hr_employee")
FTE_PER_OU = ("platinum", "fte_per_ou")

SCHEDULE_TAG = "dagster/schedule_name"
ENDED = ("SUCCESS", "FAILURE", "CANCELED")
CONSOLE_SUCCESS = b"d\x00\x01"  # field 100 of the answer is the success flag
REQUEST_SECONDS = 60
POLL_SECONDS = 10
SHOWN_BYTES = 300

RUNS_QUERY = """
query Runs($filter: RunsFilter!) {
  runsOrError(filter: $filter, limit: 20) {
    ... on Runs { results { runId status creationTime tags { key value } } }
    ... on PythonError { message }
  }
}
"""
WORKSPACE_QUERY = """
query Workspace {
  workspaceOrError {
    ... on Workspace {
      locationEntries { name loadStatus locationOrLoadError { __typename ... on PythonError { message } } }
    }
  }
}
"""
DAEMON_QUERY = """
query Daemons { instance { daemonHealth { allDaemonStatuses { daemonType required healthy } } } }
"""
EVENTS_QUERY = """
query Events($runId: ID!, $cursor: String) {
  logsForRun(runId: $runId, afterCursor: $cursor) {
    ... on EventConnection {
      events { ... on AssetCheckEvaluationEvent { evaluation { checkName success } } }
      cursor
      hasMore
    }
  }
}
"""


class StackError(RuntimeError):
    """A part of the stack gave a wrong answer or none."""


class _Tag(BaseModel):
    key: str
    value: str


class Run(BaseModel):
    """A run of the chain job, as GraphQL gives it."""

    runId: str  # noqa: N815  # the name of GraphQL
    status: str
    creationTime: float  # noqa: N815
    tags: list[_Tag]

    @property
    def scheduled(self) -> bool:
        """Whether the schedule of the chain made this run."""
        return any(tag.key == SCHEDULE_TAG and tag.value == CHAIN_SCHEDULE_NAME for tag in self.tags)


class _Mark(BaseModel):
    started: float


class _Loaded(BaseModel):
    message: str | None = None


class _Location(BaseModel):
    name: str
    loadStatus: str  # noqa: N815
    locationOrLoadError: _Loaded | None = None  # noqa: N815


class _Daemon(BaseModel):
    daemonType: str  # noqa: N815
    required: bool
    healthy: bool | None


class _Evaluation(BaseModel):
    checkName: str  # noqa: N815
    success: bool


class _Event(BaseModel):
    evaluation: _Evaluation | None = None


class _Events(BaseModel):
    events: list[_Event]
    cursor: str
    hasMore: bool  # noqa: N815


class _Table(BaseModel):
    row_count: int


def _http(url: str, body: bytes | None = None, headers: dict[str, str] | None = None) -> bytes:
    """Return the answer to a GET, or to a POST with ``body``.

    Raises:
        urllib.error.URLError: If there is no answer, or an answer with an error status.
    """
    request = urllib.request.Request(url, data=body, headers=headers or {})  # noqa: S310  # fixed http URLs
    with urllib.request.urlopen(request, timeout=REQUEST_SECONDS) as response:  # noqa: S310
        return response.read()


def _graphql(query: str, variables: dict[str, object] | None = None) -> dict:
    """Return the data of a query to Dagster.

    Raises:
        StackError: If Dagster answers with errors.
    """
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    answer = json.loads(_http(GRAPHQL_URL, body, {"Content-Type": "application/json"}))
    if errors := answer.get("errors"):
        msg = f"Dagster answered with errors: {errors}"
        raise StackError(msg)
    return answer["data"]


def _chain_runs(**criteria: object) -> list[Run]:
    """Return the runs of the chain job that match, the newest first.

    Raises:
        StackError: If Dagster gives an error in place of the runs.
    """
    found = _graphql(RUNS_QUERY, {"filter": {"pipelineName": CHAIN_JOB_NAME, **criteria}})["runsOrError"]
    if "results" not in found:
        msg = f"Dagster gave no runs: {found.get('message', 'no message')}"
        raise StackError(msg)
    return [Run.model_validate(run) for run in found["results"]]


def _scheduled_run(runs: list[Run], since: float) -> Run | None:
    """Return the newest run that the schedule made after ``since``."""
    return next((run for run in runs if run.scheduled and run.creationTime >= since), None)


def _location() -> _Location | None:
    entries = _graphql(WORKSPACE_QUERY)["workspaceOrError"]["locationEntries"]
    return next((_Location.model_validate(entry) for entry in entries if entry["name"] == LOCATION), None)


def _waiting_for(since: float, runs: list[Run], location: _Location | None) -> str:
    """Say what the check waits for, and what of Dagster could keep it from coming."""
    statuses = _graphql(DAEMON_QUERY)["instance"]["daemonHealth"]["allDaemonStatuses"]
    daemons = [_Daemon.model_validate(status) for status in statuses]
    unhealthy = [daemon.daemonType for daemon in daemons if daemon.required and not daemon.healthy]
    text = (
        f"waiting for a scheduled run of {CHAIN_JOB_NAME}, {int((time.time() - since) / 60)} minutes after up; "
        f"the schedule starts one every ten minutes; "
        f"code location {LOCATION} is {location.loadStatus if location else 'not in the workspace'}; "
        f"unhealthy daemons: {', '.join(unhealthy) or 'none'}"
    )
    active = [run for run in runs if run.status in {status.value for status in ACTIVE_RUN_STATUSES}]
    if active:
        text += f"; run {active[0].runId} is {active[0].status}, and the schedule skips while it runs"
    return text


def _wait[T](probe: Callable[[], tuple[T | None, str]], seconds: float) -> T:
    """Ask ``probe`` until it gives a value, and say what it waits for when that changes.

    Raises:
        SystemExit: With code ``WAITING`` after ``seconds``.
    """
    deadline = time.monotonic() + seconds
    said = ""
    while True:
        try:
            value, waiting = probe()
        except OSError as err:
            value, waiting = None, f"waiting for the webserver of Dagster, which does not answer: {err}"
        if value is not None:
            return value
        if waiting != said:
            said = waiting
            LOG.info("%s", waiting)
        left = deadline - time.monotonic()
        if left <= 0:
            raise SystemExit(WAITING)
        time.sleep(min(POLL_SECONDS, left))


def _forget(recorder: Recorder) -> None:
    """Record every step as unfinished, so no earlier outcome survives a check that dies."""
    records = logging.getLogger("lh_report")
    level = records.level
    records.setLevel(logging.WARNING)  # a fresh record is not a step that failed
    for step in STEPS:
        recorder.add(StepResult(step=step, outcome="fails", seconds=0, detail="did not finish"))
    records.setLevel(level)


def _since(results: Path) -> float:
    path = results / MARK_FILE
    if not path.exists():
        msg = f"no {path}; run `just spike-lakehouse-stack <target> up` first"
        raise SystemExit(msg)
    return _Mark.model_validate_json(path.read_text(encoding="utf-8")).started


def _mark(results: Path, recorder: Recorder) -> None:
    """Store the start of a new stack and forget the outcomes of the earlier one."""
    read_findings(results / FINDINGS_FILE)  # every service of the stack needs them
    _forget(recorder)
    (results / MARK_FILE).write_text(_Mark(started=time.time()).model_dump_json(), encoding="utf-8")


def _unmark(results: Path) -> None:
    """Remove the mark of each target, because the stack that it belongs to is gone."""
    for target in TARGETS:
        (results.parent / target / MARK_FILE).unlink(missing_ok=True)


def _raise_stack_error(message: str) -> str:
    raise StackError(message)


def _find(results: Path, recorder: Recorder, seconds: float) -> None:
    """Print the ID of the newest scheduled run since the last ``up``.

    Raises:
        SystemExit: With ``WAITING`` while there is no run, or ``BROKEN`` if the code location does not load.
    """
    _forget(recorder)
    since = _since(results)

    def probe() -> tuple[Run | _Location | None, str]:
        location = _location()
        if location and location.loadStatus == "LOADED" and location.locationOrLoadError:
            if location.locationOrLoadError.message:
                return location, ""
        runs = _chain_runs()
        run = _scheduled_run(runs, since)
        return run, "" if run else _waiting_for(since, runs, location)

    found = _wait(probe, seconds)
    if isinstance(found, _Location):
        message = found.locationOrLoadError.message if found.locationOrLoadError else None
        error = f"code location {LOCATION} does not load: {message}"
        recorder.run(STEPS[0], partial(_raise_stack_error, error))
        for step in STEPS[1:]:
            recorder.run(step, str, needs=(STEPS[0],))
        raise SystemExit(BROKEN)
    sys.stdout.write(f"{found.runId}\n")


def _ods_check_results(run_id: str) -> list[bool]:
    """Return whether each evaluation of the ODS check in the run passed."""
    verdicts, cursor, more = [], None, True
    while more:
        data = _graphql(EVENTS_QUERY, {"runId": run_id, "cursor": cursor})
        page = _Events.model_validate(data["logsForRun"])
        verdicts += [
            event.evaluation.success
            for event in page.events
            if event.evaluation and event.evaluation.checkName == ODS_CHECK_NAME
        ]
        cursor, more = page.cursor, page.hasMore
    return verdicts


def _judge_run(findings: Findings, run: Run) -> Noted:
    if run.status != "SUCCESS":
        msg = f"scheduled run {run.runId} ended with {run.status}"
        raise StackError(msg)
    verdicts = _ods_check_results(run.runId)
    if not verdicts or not all(verdicts):
        msg = f"scheduled run {run.runId}: check {ODS_CHECK_NAME} {'failed' if verdicts else 'did not run'}"
        raise StackError(msg)
    return judge_passed(findings, f"scheduled run {run.runId} succeeded, {ODS_CHECK_NAME} passed")


def _ods_step(findings: Findings) -> Noted:
    """Compare the three ODS tables with the current rows of gold."""
    apply(findings, "reader")
    catalog = get_lake_catalog(LakeSettings())
    with catalog.connect() as conn:
        gold = {
            entity: conn.sql(f"SELECT * FROM {table_ref([GOLD_SCHEMA, f'hr_{entity}'])}").pl()  # noqa: S608
            for entity in ODS_TABLES
        }
    ods = {}
    connection = connect(OdsSettings())
    try:
        with connection.cursor() as cur:
            for entity, table in ODS_TABLES.items():
                expected = current_rows(gold[entity]).select(table.columns)
                if not expected.height:
                    msg = f"gold.hr_{entity} has no current row, so there is nothing to compare"
                    raise StackError(msg)
                ods[entity] = read_table(cur, table, expected.schema)
    finally:
        connection.close()
    result = ods_check(gold, ods, ODS_TABLES)
    counts = ", ".join(f"{ods[entity].height} {table.name}" for entity, table in ODS_TABLES.items())
    if not result.passed:
        msg = f"the ODS differs from gold in {result.metadata['mismatched'].value}; the ODS has {counts}"
        raise StackError(msg)
    return judge_passed(findings, f"{counts} equal the current gold rows")


def _finish(results: Path, recorder: Recorder, run_id: str, seconds: float) -> None:
    """Wait for the run to end, and judge it and its ODS."""
    findings = read_findings(results / FINDINGS_FILE)

    def probe() -> tuple[Run | None, str]:
        runs = _chain_runs(runIds=[run_id])
        ended = next((run for run in runs if run.status in ENDED), None)
        return ended, f"waiting for run {run_id}, which is {runs[0].status if runs else 'not known'}"

    run = _wait(probe, seconds)
    recorder.run("stack-run", partial(_judge_run, findings, run))
    recorder.run("stack-ods", partial(_ods_step, findings), needs=("stack-run",))


def _norm(findings: Findings) -> dict[str, int]:
    """Return the row count of each table that the readers read, with the account of the readers.

    Raises:
        StackError: If a table is empty, because then readers that agree prove nothing.
    """
    apply(findings, "reader")
    catalog = get_lake_catalog(LakeSettings())
    counts = {}
    with catalog.connect() as conn:
        for schema, table in (EMPLOYEES, FTE_PER_OU):
            row = conn.execute(f"SELECT count(*) FROM {table_ref([schema, table])}").fetchone()  # noqa: S608
            counts[f"{schema}.{table}"] = row[0] if row else 0
    if empty := [name for name, count in counts.items() if not count]:
        msg = f"no rows in {', '.join(empty)} of the lake"
        raise StackError(msg)
    return counts


def _expect(reader: str, table: str, got: int, wanted: int) -> None:
    if got != wanted:
        msg = f"{reader}: {table} has {got} rows instead of {wanted}"
        raise StackError(msg)


def _api_step(findings: Findings) -> Noted:
    headers = {"Authorization": f"Bearer {os.environ['LAKEHOUSE_SPIKE_API_TOKEN']}"}
    norm = _norm(findings)
    for name, wanted in norm.items():
        answer = _http(f"{API_URL}/catalog/tables/{name.replace('.', '/')}", headers=headers)
        _expect("api", name, _Table.model_validate_json(answer).row_count, wanted)
    return judge_passed(findings, f"api: {_counts(norm)}")


def _console_step(findings: Findings) -> Noted:
    norm = _norm(findings)
    for name, wanted in norm.items():
        ref = table_ref(name.split("."))
        sql = f"SELECT CASE WHEN count(*) = {int(wanted)} THEN 1 ELSE error('count') END FROM {ref}"  # noqa: S608
        answer = _http(f"{CONSOLE_URL}/ddb/run", sql.encode())
        if answer[: len(CONSOLE_SUCCESS)] != CONSOLE_SUCCESS:
            msg = f"console: {name} does not have {wanted} rows: {answer[:SHOWN_BYTES].decode(errors='replace')}"
            raise StackError(msg)
    return judge_passed(findings, f"console: {_counts(norm)}")


def _dashboard_step(findings: Findings, report: str) -> Noted:
    name = ".".join(FTE_PER_OU)
    wanted = _norm(findings)[name]
    rows = list(csv.reader(report.strip().splitlines()))
    if not rows or tuple(rows[0]) != REPORT_COLUMNS:
        # Without a report, the recipe gives the last line of its log.
        reason = report.strip().splitlines()[-1:]
        msg = ": ".join(["dashboard: the report gave no CSV", *reason])
        raise StackError(msg)
    _expect("dashboard", name, len(rows) - 1, wanted)
    _http(f"{DASHBOARD_URL}/_stcore/health")
    return judge_passed(findings, f"dashboard: {wanted} rows of {name} in the report, and the page is healthy")


def _counts(norm: dict[str, int]) -> str:
    return ", ".join(f"{count} rows of {name}" for name, count in norm.items())


def _readers(results: Path, recorder: Recorder) -> None:
    findings = read_findings(results / FINDINGS_FILE)
    report = sys.stdin.read()
    steps = {
        "stack-api": partial(_api_step, findings),
        "stack-console": partial(_console_step, findings),
        "stack-dashboard": partial(_dashboard_step, findings, report),
    }
    for step, action in steps.items():
        recorder.run(step, action, needs=("stack-run",))


def main(argv: list[str] | None = None) -> None:
    """Run one part of the check.

    Raises:
        SystemExit: With ``WAITING`` or ``BROKEN``, or with a message when ``up`` did not run.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("mark", help="start a new stack")
    commands.add_parser("forget", help="take the outcomes of an earlier check away")
    commands.add_parser("unmark", help="remove the marks of both targets")
    for name, argument in (("find", None), ("finish", "run_id"), ("readers", None)):
        command = commands.add_parser(name)
        if argument:
            command.add_argument(argument)
        if name != "readers":
            command.add_argument("--seconds", type=float, required=True, help="how long to wait")
    args = parser.parse_args(argv)
    logging.basicConfig(format="%(message)s")
    for logger in ("lh_report", "lh_stack_checks"):
        logging.getLogger(logger).setLevel(logging.INFO)
    results = Path(os.environ["LH_RESULTS"])
    recorder = Recorder(results / STEPS_FILE)
    if args.command == "mark":
        _mark(results, recorder)
    elif args.command == "forget":
        _forget(recorder)
    elif args.command == "unmark":
        _unmark(results)
    elif args.command == "find":
        _find(results, recorder, args.seconds)
    elif args.command == "finish":
        _finish(results, recorder, args.run_id, args.seconds)
    else:
        _readers(results, recorder)


if __name__ == "__main__":
    main()
