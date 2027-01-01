# SPDX-License-Identifier: MPL-2.0
"""Tests for the separate probes on the Iceberg catalog of the OVHcloud Lakehouse spike (#631)."""

import io
import json

import pytest
from pyarrow import fs
from tests.spikes.lakehouse_modules import load

lh_probes = load("lh_probes")
lh_report = load("lh_report")
Findings = lh_probes.Findings

CATALOG = "https://catalog.example.com/api/catalog"
SQL = "https://sql.example.com"
FORBIDDEN = (
    f"TransactionContext Error: Failed to commit: Request to '{CATALOG}/v1' returned a non-200 status code "
    "(Forbidden_403). message: not authorized for op COMMIT_TRANSACTION type: ForbiddenException"
)
BAD_NAME = f"Request to '{CATALOG}/v1/w/namespaces' returned a non-200 status code (BadRequest_400), with reason: x"
NO_REALM = f'Could not get token from {CATALOG}/v1/oauth/tokens: HTTP NotFound_404 - {{"type":"MissingOrInvalidRealm"}}'
S3_REFUSAL = "HTTP Error: HTTP PUT error uploading to 's3://b/t/data/1.parquet' (HTTP 403 Forbidden) AccessDenied"
TIMEOUT = f"IO Error: Could not connect to server error for HTTP GET to '{CATALOG}/v1/config'"


class Catalog:
    """A catalog that refuses, with a message, the findings that a predicate picks."""

    def __init__(self, refuses, message):
        """Store which findings fail and with what text."""
        self.refuses, self.message, self.tried = refuses, message, []

    def attempt(self, findings):
        """Do nothing, or raise the message."""
        self.tried.append(findings)
        if self.refuses(findings):
            raise RuntimeError(self.message)


def test_prefix_is_shared_by_schemas() -> None:
    locations = {"spike_probe": "s3://b/x/y/spike_probe/t", "spike_probe_two": "s3://b/x/y/spike_probe_two/t-1f"}
    assert lh_probes.derive_prefix(locations, "b") == "x/y"


def test_prefix_at_bucket_root() -> None:
    assert lh_probes.derive_prefix({"spike_probe": "s3://b/spike_probe/t"}, "b") == ""


@pytest.mark.parametrize("location", ["s3://b/x/0b1c/t", "s3://other/x/spike_probe/t"])
def test_no_prefix_without_schema_directory(location: str) -> None:
    assert lh_probes.derive_prefix({"spike_probe": location}, "b") is None


def test_different_prefixes_do_not_fit() -> None:
    locations = {"spike_probe": "s3://b/x/spike_probe/t", "spike_probe_two": "s3://b/y/spike_probe_two/t"}
    assert lh_probes.derive_prefix(locations, "b") is None


def test_sign_in_retries_with_realm() -> None:
    catalog = Catalog(lambda findings: not findings.realm_header, NO_REALM)
    findings, noted = lh_probes.sign_in(Findings(), catalog.attempt, realm="POLARIS")
    assert findings.realm_header
    assert noted.outcome == "works-with-workaround"
    assert "MissingOrInvalidRealm" in noted.detail


def test_sign_in_needs_a_realm_to_retry() -> None:
    catalog = Catalog(lambda _findings: True, NO_REALM)
    with pytest.raises(RuntimeError, match="MissingOrInvalidRealm"):
        lh_probes.sign_in(Findings(), catalog.attempt, realm="")
    assert len(catalog.tried) == 1


@pytest.mark.parametrize("message", [TIMEOUT, "Could not get token from x: Could not resolve hostname"])
def test_sign_in_takes_no_workaround_on_network(message: str) -> None:
    catalog = Catalog(lambda findings: not findings.realm_header, message)
    with pytest.raises(RuntimeError):
        lh_probes.sign_in(Findings(), catalog.attempt, realm="POLARIS", clock=Time().clock)
    assert not [findings for findings in catalog.tried if findings.realm_header]


def test_schema_retries_with_admin(tmp_path) -> None:
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings())
    catalog = Catalog(lambda findings: findings.writer_account == "writer", FORBIDDEN)
    noted = lh_probes.schema_step(path, catalog.attempt)
    assert noted.outcome == "works-with-workaround"
    assert "ForbiddenException" in noted.detail
    found = lh_probes.read_findings(path)
    assert (found.writer_account, found.schemas_through) == ("admin", "catalog")


def test_schema_falls_back_to_api(tmp_path) -> None:
    """When the catalog refuses both accounts, the step fails and the API creates the schemas later."""
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings())
    catalog = Catalog(lambda _findings: True, FORBIDDEN)
    with pytest.raises(RuntimeError, match="ForbiddenException"):
        lh_probes.schema_step(path, catalog.attempt)
    found = lh_probes.read_findings(path)
    assert (found.writer_account, found.schemas_through) == ("writer", "api")


ADDRESS_REFUSAL = f"Request to '{CATALOG}/v1/config' returned a non-200 status code (Forbidden_403), with reason: Source address not allowed"
BAD_LOGIN = (
    f'Could not get token from {CATALOG}/v1/oauth/tokens: HTTP Unauthorized_401 - {{"error":"unauthorized_client"}}'
)
TOKEN_ERROR = f'Could not get token from {CATALOG}/v1/oauth/tokens: HTTP BadRequest_400 - {{"error":"invalid_client"}}'
UNAUTHORIZED = f"Request to '{CATALOG}/v1/w/namespaces' returned a non-200 status code (Unauthorized_401)"
NO_ACCESS_DUCKDB = f"IO Error: Could not resolve hostname error for HTTP POST to '{CATALOG}/v1/w/namespaces'"
NOT_A_REFUSAL = [ADDRESS_REFUSAL, BAD_LOGIN, TOKEN_ERROR, UNAUTHORIZED, TIMEOUT, NO_ACCESS_DUCKDB]


class Time:
    """A clock that moves only when the code under test sleeps."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now, self.slept = 0.0, []

    def sleep(self, seconds: float) -> None:
        """Move the clock."""
        self.slept.append(seconds)
        self.now += seconds

    @property
    def clock(self):
        """The clock as the probes take it."""
        return lh_probes.Clock(lambda: self.now, self.sleep)


class Until:
    """An attempt that raises a message until a moment on the clock."""

    def __init__(self, time: Time, seconds: float, message: str) -> None:
        """Fail with ``message`` before ``seconds``."""
        self.time, self.seconds, self.message, self.tried = time, seconds, message, []

    def attempt(self, findings):
        """Raise, or do nothing."""
        self.tried.append(findings)
        if self.time.now < self.seconds:
            raise RuntimeError(self.message)


@pytest.mark.parametrize("message", NOT_A_REFUSAL)
def test_no_schema_refusal_without_a_verdict(message: str) -> None:
    """The address filter, a refused login and the network say nothing about a schema."""
    assert not lh_probes.is_schema_refusal(message)


@pytest.mark.parametrize("message", [ADDRESS_REFUSAL, TIMEOUT, NO_ACCESS_DUCKDB])
def test_no_realm_attempt_for_address_or_network(message: str) -> None:
    time = Time()
    catalog = Catalog(lambda findings: not findings.realm_header, message)
    with pytest.raises(RuntimeError):
        lh_probes.sign_in(Findings(), catalog.attempt, realm="POLARIS", clock=time.clock)
    assert not [findings for findings in catalog.tried if findings.realm_header]


@pytest.mark.parametrize("message", [ADDRESS_REFUSAL, TIMEOUT])
def test_sign_in_waits_for_filter_and_network(message: str) -> None:
    time = Time()
    catalog = Until(time, 60, message)
    findings, noted = lh_probes.sign_in(Findings(), catalog.attempt, realm="POLARIS", clock=time.clock)
    assert (findings, noted.outcome) == (Findings(), "works")
    assert time.now >= 60


BARE_403 = f"Request to '{CATALOG}/v1/config' returned a non-200 status code (Forbidden_403)"
BARE_TOKEN_403 = f"Could not get token from {CATALOG}/v1/oauth/tokens: HTTP Forbidden_403 - "


@pytest.mark.parametrize("message", [BARE_403, BARE_TOKEN_403])
def test_sign_in_waits_on_a_403_without_text(message: str) -> None:
    """DuckDB may drop the text of the address filter."""
    time = Time()
    catalog = Until(time, 60, message)
    findings, noted = lh_probes.sign_in(Findings(), catalog.attempt, realm="POLARIS", clock=time.clock)
    assert (findings, noted.outcome) == (Findings(), "works")
    assert time.now >= 60
    assert not [tried for tried in catalog.tried if tried.realm_header]


def test_lasting_403_tries_the_realm_after_the_wait() -> None:
    time = Time()
    catalog = Catalog(lambda findings: not findings.realm_header, BARE_403)
    findings, noted = lh_probes.sign_in(Findings(), catalog.attempt, realm="POLARIS", clock=time.clock)
    assert (findings.realm_header, noted.outcome) == (True, "works-with-workaround")
    assert 170 <= time.now <= 180


@pytest.mark.parametrize("message", [BAD_LOGIN, FORBIDDEN])
def test_sign_in_does_not_wait_on_a_known_refusal(message: str) -> None:
    time = Time()
    catalog = Until(time, 1000, message)
    with pytest.raises(RuntimeError):
        lh_probes.sign_in(Findings(), catalog.attempt, realm="", clock=time.clock)
    assert time.slept == []


def test_sign_in_stops_waiting_after_180_seconds() -> None:
    time = Time()
    catalog = Until(time, 1000, ADDRESS_REFUSAL)
    with pytest.raises(RuntimeError, match="Source address not allowed"):
        lh_probes.sign_in(Findings(), catalog.attempt, realm="POLARIS", clock=time.clock)
    assert 170 <= time.now <= 180


def test_refused_login_does_not_wait() -> None:
    time = Time()
    catalog = Until(time, 1000, BAD_LOGIN)
    with pytest.raises(RuntimeError, match="Unauthorized_401"):
        lh_probes.sign_in(Findings(), catalog.attempt, realm="", clock=time.clock)
    assert (time.slept, len(catalog.tried)) == ([], 1)


def test_realm_header_that_was_not_needed() -> None:
    """A login that fails once and then works without the header is no workaround."""
    answers = iter([BAD_LOGIN])

    def attempt(_findings):
        if message := next(answers, None):
            raise RuntimeError(message)

    findings, noted = lh_probes.sign_in(Findings(), attempt, realm="POLARIS", clock=Time().clock)
    assert (findings, noted.outcome) == (Findings(), "works")
    assert "Unauthorized_401" in noted.detail


def test_schema_waits_for_the_role(tmp_path) -> None:
    """A role that is not active yet is no limit of the product."""
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings())
    time = Time()
    catalog = Until(time, 30, FORBIDDEN)
    noted = lh_probes.schema_step(path, catalog.attempt, time.clock)
    assert noted.outcome == "works"
    assert lh_probes.read_findings(path) == Findings()
    assert {findings.writer_account for findings in catalog.tried} == {"writer"}


def test_refusal_counts_after_60_seconds(tmp_path) -> None:
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings())
    time = Time()
    catalog = Catalog(lambda findings: findings.writer_account == "writer", FORBIDDEN)
    noted = lh_probes.schema_step(path, catalog.attempt, time.clock)
    assert noted.outcome == "works-with-workaround"
    assert 50 <= time.now <= 60


def test_technical_schema_waits_for_the_role(tmp_path) -> None:
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings())
    time = Time()
    catalog = Until(time, 30, FORBIDDEN)
    noted = lh_probes.technical_schema_step(path, catalog.attempt, time.clock)
    assert noted.outcome == "works"
    assert lh_probes.read_findings(path).technical_schema == "_lake"


def test_success_does_not_wait(tmp_path) -> None:
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings())
    time = Time()
    lh_probes.schema_step(path, lambda _findings: None, time.clock)
    lh_probes.technical_schema_step(path, lambda _findings: None, time.clock)
    assert time.slept == []


def test_every_failed_option_is_named(tmp_path) -> None:
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings())

    def attempt(findings):
        msg = f"{FORBIDDEN} for {findings.writer_account}"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError) as caught:
        lh_probes.schema_step(path, attempt)
    assert "ForbiddenException for writer" in str(caught.value)
    assert "ForbiddenException for admin" in str(caught.value)
    assert lh_probes.read_findings(path).schemas_through == "api"


def test_sign_in_needs_the_lake_in_the_listing(tmp_path, monkeypatch) -> None:
    lake = Lake()
    lake.databases = []
    steps = _run_catalog_part(tmp_path, monkeypatch, lake)
    assert steps["sign-in"]["outcome"] == "fails"
    assert "lake" in steps["sign-in"]["detail"]
    assert steps["schema-create"]["outcome"] == "skipped"


def test_reset_needs_both_duckdb_tables(tmp_path, monkeypatch) -> None:
    """A reset of one table says nothing about the other one."""
    lake = Lake()
    path = tmp_path / "steps.jsonl"
    lh_probes.write_findings(tmp_path / "findings.json", Findings())
    lh_probes.Recorder(path).add(lh_report.StepResult(step="sign-in", outcome="works", seconds=0))
    monkeypatch.setattr(lh_probes, "_connect", lambda *_args: lake)
    monkeypatch.setattr(lh_probes, "_create_tables", lambda _path: "made")
    monkeypatch.setattr(lh_probes, "_probe_tables", lambda _conn: [("spike_probe", "duck_probe")])
    monkeypatch.setattr(lh_probes, "_locations", lambda _path, _tables: {})
    lh_probes.tables_part(lh_probes.Recorder(path), tmp_path / "findings.json")
    reset = {result.step: result for result in lh_report.read_results(path)}["reset"]
    assert reset.outcome == "fails"
    assert "spike_probe_two.duck_probe" in reset.detail


@pytest.mark.parametrize(("rows", "outcome"), [(3, "works"), (0, "fails")])
def test_sql_endpoint_needs_rows(tmp_path, monkeypatch, rows: int, outcome: str) -> None:
    path = tmp_path / "steps.jsonl"
    lh_probes.write_findings(tmp_path / "findings.json", Findings())
    lh_probes.Recorder(path).add(lh_report.StepResult(step="sign-in", outcome="works", seconds=0))
    for name, value in (("TARGET", "ovh"), ("SQL_URL", SQL), ("SQL_CATALOG", "lh.srdp_spike")):
        monkeypatch.setenv(f"LAKEHOUSE_SPIKE_{name}", value)
    monkeypatch.setenv("LAKEHOUSE_SPIKE_READER_CLIENT_ID", "id")
    monkeypatch.setenv("LAKEHOUSE_SPIKE_READER_CLIENT_SECRET", "pw")
    monkeypatch.setattr(lh_probes, "sql_rows", lambda *_args: [[rows]])
    monkeypatch.setattr(lh_probes, "_connect", lambda *_args: Lake())
    monkeypatch.setattr(lh_probes, "_count", lambda *_args: rows)
    lh_probes.sql_part(lh_probes.Recorder(path), tmp_path / "findings.json")
    assert lh_report.read_results(path)[-1].outcome == outcome


@pytest.mark.parametrize(
    ("part", "dies_in", "steps"),
    [
        ("catalog", "sign_in", ["sign-in", "schema-create", "schema-drop", "technical-schema"]),
        (
            "tables",
            "_create_tables",
            [
                "table-create",
                "table-location",
                "table-replace",
                "version-read",
                "dlt-load",
                "dlt-resume",
                "reader-reads",
                "reader-write-catalog",
                "reader-write-bucket",
                "reset",
                "reset-files",
            ],
        ),
        ("sql", "_sql_endpoint", ["sql-endpoint"]),
    ],
)
def test_part_that_dies_keeps_no_old_pass(tmp_path, monkeypatch, part: str, dies_in: str, steps: list[str]) -> None:
    """After a part that stops halfway, no step of it has the outcome of an earlier run, and other steps do."""
    path = tmp_path / "steps.jsonl"
    earlier = lh_report.Recorder(path)
    for step in {"sign-in", "chain-1", *steps}:
        earlier.add(lh_report.StepResult(step=step, outcome="works", seconds=1))

    def die(*_args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setenv("LH_RESULTS", str(tmp_path))
    monkeypatch.setattr(lh_probes, dies_in, die)
    with pytest.raises(KeyboardInterrupt):
        lh_probes.main([part])
    latest = {result.step: (result.outcome, result.detail) for result in lh_report.read_results(path)}
    assert {step: latest[step] for step in steps} == dict.fromkeys(steps, ("fails", "did not finish"))
    assert latest["chain-1"] == ("works", "")


@pytest.mark.parametrize("account", ["writer", "admin"])
def test_schema_keeps_findings_on_timeout(tmp_path, account: str) -> None:
    """A time-out of the first or of the second attempt derives no workaround."""
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings())

    def attempt(findings):
        raise RuntimeError(TIMEOUT if findings.writer_account == account else FORBIDDEN)

    with pytest.raises(RuntimeError, match="Could not connect"):
        lh_probes.schema_step(path, attempt)
    assert lh_probes.read_findings(path) == Findings()


def test_technical_schema_falls_back(tmp_path) -> None:
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings())
    catalog = Catalog(lambda findings: findings.technical_schema == "_lake", BAD_NAME)
    noted = lh_probes.technical_schema_step(path, catalog.attempt, Time().clock)
    assert noted.outcome == "works-with-workaround"
    assert lh_probes.read_findings(path).technical_schema == "srdp_lake"


def test_technical_schema_through_api(tmp_path) -> None:
    """With schemas through the API there is no attempt, and ``srdp_lake`` counts at once."""
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings(schemas_through="api"))
    catalog = Catalog(lambda _findings: True, FORBIDDEN)
    noted = lh_probes.technical_schema_step(path, catalog.attempt)
    assert noted.outcome == "not-applicable"
    assert catalog.tried == []
    assert lh_probes.read_findings(path).technical_schema == "srdp_lake"


def _filesystem_with(tmp_path, *files: str):
    for name in files:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x")
    return fs.LocalFileSystem()


def test_files_are_counted_recursively(tmp_path) -> None:
    filesystem = _filesystem_with(tmp_path, "t/data/1", "t/metadata/2")
    assert lh_probes.count_files(filesystem, [f"{tmp_path}/t", f"{tmp_path}/missing"]) == 2


def test_reset_with_leftover_files_fails() -> None:
    with pytest.raises(lh_probes.ProbeError, match="1 file"):
        lh_probes.judge_reset(before=2, after=1, kept=0)


def test_reset_without_earlier_files_fails() -> None:
    with pytest.raises(lh_probes.ProbeError, match="proves nothing"):
        lh_probes.judge_reset(before=0, after=0, kept=0)


def test_reset_reports_duckdb_files() -> None:
    assert "3 files of DuckDB tables stay" in lh_probes.judge_reset(before=2, after=0, kept=3)


def _raises(message: str):
    def write():
        raise RuntimeError(message)

    return write


def test_catalog_refusal_passes_the_step() -> None:
    detail = lh_probes.reader_write_catalog(lambda: 3, _raises(FORBIDDEN), CATALOG)
    assert "3 rows" in detail
    assert "ForbiddenException" in detail


def test_allowed_reader_write_fails_the_step() -> None:
    with pytest.raises(lh_probes.ProbeError, match="succeeded"):
        lh_probes.reader_write_catalog(lambda: 3, lambda: None, CATALOG)
    with pytest.raises(lh_probes.ProbeError, match="succeeded"):
        lh_probes.reader_write_bucket(lambda: None, lambda: None)


def test_refusal_with_more_rows_fails() -> None:
    rows = iter([3, 4])
    with pytest.raises(lh_probes.ProbeError, match="4 rows"):
        lh_probes.reader_write_catalog(lambda: next(rows), _raises(FORBIDDEN), CATALOG)


@pytest.mark.parametrize(
    "message",
    [
        S3_REFUSAL,
        FORBIDDEN.replace("catalog.example.com", "other.example.com"),
        FORBIDDEN.replace("Forbidden_403", "Unauthorized_401"),
    ],
)
def test_s3_refusal_is_no_catalog_refusal(message: str) -> None:
    with pytest.raises(lh_probes.ProbeError, match="not a refusal of the catalog"):
        lh_probes.reader_write_catalog(lambda: 3, _raises(message), CATALOG)


def test_network_error_is_no_refusal() -> None:
    with pytest.raises(lh_probes.ProbeError, match="not a refusal of the catalog"):
        lh_probes.reader_write_catalog(lambda: 3, _raises(TIMEOUT), CATALOG)
    with pytest.raises(lh_probes.ProbeError, match="not a refusal of the bucket"):
        lh_probes.reader_write_bucket(_raises("curlCode: 28, Timeout was reached"), lambda: None)


def test_bucket_refusal_passes_the_step() -> None:
    assert "ACCESS_DENIED" in lh_probes.reader_write_bucket(
        _raises("AWS Error ACCESS_DENIED during PutObject"), lambda: None
    )


def test_reader_insert_uses_writer_s3_key(monkeypatch) -> None:
    """The catalog of the write probe logs in as the reader and writes with the S3 key of the writer."""
    values = {
        "ICEBERG_CATALOG_URL": CATALOG,
        "ICEBERG_WAREHOUSE": "w",
        "ICEBERG_OAUTH2_TOKEN_URL": f"{CATALOG}/token",
        "ICEBERG_OAUTH2_SCOPE": "PRINCIPAL_ROLE:ALL",
        "ICEBERG_CLIENT_ID": "writer-id",
        "ICEBERG_CLIENT_SECRET": "writer-login",
        "ICEBERG_S3_BUCKET": "b",
        "ICEBERG_S3_ENDPOINT": "s3.example.com",
        "ICEBERG_S3_REGION": "r",
        "ICEBERG_S3_URL_STYLE": "path",
        "ICEBERG_S3_KEY_ID": "writer-key",
        "ICEBERG_S3_SECRET": "writer-secret",
        "LAKEHOUSE_SPIKE_READER_CLIENT_ID": "reader-id",
        "LAKEHOUSE_SPIKE_READER_CLIENT_SECRET": "reader-login",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    target = lh_probes.reader_with_writer_key().dlt_credentials()
    assert target.catalog.login.client_id == "reader-id"
    assert target.catalog.login.client_secret.get_secret_value() == "reader-login"
    assert target.s3.key_id == "writer-key"
    assert target.s3.secret.get_secret_value() == "writer-secret"


class Response:
    """One answer of the SQL endpoint."""

    def __init__(self, body: dict) -> None:
        """Keep the body as bytes."""
        self.content = json.dumps(body).encode()

    def raise_for_status(self) -> None:
        """Accept the answer."""


class Session:
    """Answers each request with the next body and records the address and the password."""

    def __init__(self, *bodies: dict) -> None:
        """Store the bodies."""
        self.bodies, self.requests = list(bodies), []

    def _answer(self, url: str, **kwargs) -> Response:
        self.requests.append((url, kwargs["auth"]))
        return Response(self.bodies.pop(0))

    post = get = _answer


def test_sql_follows_next_uri() -> None:
    session = Session({"nextUri": f"{SQL}:443/v1/statement/1"}, {"data": [[5]]})
    assert lh_probes.sql_rows(session, f"{SQL}/", "SELECT 1", ("id", "pw")) == [[5]]
    assert [url for url, _ in session.requests] == [f"{SQL}/v1/statement", f"{SQL}:443/v1/statement/1"]


@pytest.mark.parametrize("next_uri", ["https://evil.example.com/v1/statement/1", "http://sql.example.com/v1/s/1"])
def test_sql_follows_only_its_own_host(next_uri: str) -> None:
    """A nextUri on another host, or without TLS, gets no password."""
    session = Session({"nextUri": next_uri}, {"data": [[5]]})
    with pytest.raises(lh_probes.ProbeError, match="another host"):
        lh_probes.sql_rows(session, SQL, "SELECT 1", ("id", "pw"))
    assert len(session.requests) == 1


def test_sql_error_fails() -> None:
    session = Session({"error": {"message": "Table does not exist"}})
    with pytest.raises(lh_probes.ProbeError, match="Table does not exist"):
        lh_probes.sql_rows(session, SQL, "SELECT 1", ("id", "pw"))


class Lake:
    """A lake connection that keeps schemas, and refuses the removal of the schemas that a predicate picks."""

    def __init__(self, *schemas: str, keeps=lambda _name: False) -> None:
        """Start with ``schemas``."""
        self.schemas, self.keeps, self.statements, self.rows = set(schemas), keeps, [], []
        self.databases = [("lake",)]

    def __enter__(self):
        """Open."""
        return self

    def __exit__(self, *_error: object) -> None:
        """Close."""

    def execute(self, statement: str, *_parameters: object):
        """List the schemas, or create or drop one."""
        self.statements.append(statement)
        name = statement.rsplit(".", 1)[-1]
        self.rows = [(schema,) for schema in self.schemas] if "duckdb_schemas()" in statement else []
        if "duckdb_databases()" in statement:
            self.rows = self.databases
        if statement.startswith("CREATE SCHEMA"):
            self.schemas.add(name)
        if statement.startswith("DROP SCHEMA"):
            if self.keeps(name):
                msg = FORBIDDEN.replace("COMMIT_TRANSACTION", "DROP_NAMESPACE")
                raise RuntimeError(msg)
            self.schemas.discard(name)
        return self

    def fetchall(self) -> list:
        """Return the rows of the last listing."""
        return self.rows


def _run_catalog_part(tmp_path, monkeypatch, lake: Lake) -> dict:
    """Run the catalog probes on ``lake`` and return the result of each step."""
    monkeypatch.setattr(lh_probes, "_connect", lambda *_args: lake)
    monkeypatch.delenv("LAKEHOUSE_SPIKE_REALM", raising=False)
    path = tmp_path / "steps.jsonl"
    lh_probes.catalog_part(lh_probes.Recorder(path), tmp_path / "findings.json")
    return {row["step"]: row for row in map(json.loads, path.read_text().splitlines())}


def test_refused_drop_is_no_refused_create(tmp_path, monkeypatch) -> None:
    """A leftover that the account may not drop says nothing about what it may create."""
    lake = Lake("spike_probe", keeps=lambda name: name == "spike_probe")
    steps = _run_catalog_part(tmp_path, monkeypatch, lake)
    assert steps["schema-create"]["outcome"] == "works"
    assert steps["schema-drop"]["outcome"] == "works"
    assert lh_probes.read_findings(tmp_path / "findings.json") == Findings()
    assert lake.schemas == {"spike_probe", "_lake"}


@pytest.mark.parametrize("refused", [False, True])
def test_existing_technical_schema_stays(tmp_path, monkeypatch, *, refused: bool) -> None:
    """An existing ``_lake`` holds the version registers: it shows that the name is accepted."""
    lake = Lake("_lake", keeps=lambda name: refused and name == "_lake")
    steps = _run_catalog_part(tmp_path, monkeypatch, lake)
    assert steps["technical-schema"]["outcome"] == "works"
    assert "existed" in steps["technical-schema"]["detail"]
    assert lh_probes.read_findings(tmp_path / "findings.json").technical_schema == "_lake"
    assert not [statement for statement in lake.statements if statement.startswith("DROP") and "_lake" in statement]


class Bucket:
    """A bucket that records the written and deleted keys of each account."""

    def __init__(self, *, denies: bool) -> None:
        """Store whether the reader may not write."""
        self.denies, self.account, self.written, self.deleted = denies, "writer", [], []

    def open_output_stream(self, key: str):
        """Refuse the reader, or accept the object."""
        if self.denies and self.account == "reader":
            msg = "AWS Error ACCESS_DENIED during CreateMultipartUpload operation"
            self.written.append((self.account, key))
            raise OSError(msg)
        self.written.append((self.account, key))
        return io.BytesIO()

    def delete_file(self, key: str) -> None:
        """Record the deletion."""
        self.deleted.append((self.account, key))


def _put_as_reader(tmp_path, monkeypatch, bucket: Bucket):
    """Run the bucket write of the reader against ``bucket``, with findings that have no prefix."""
    path = tmp_path / "findings.json"
    lh_probes.write_findings(path, Findings(dlt_fits=False))
    for name in ("BUCKET", "ENDPOINT", "REGION", "KEY_ID", "SECRET", "URL_STYLE"):
        monkeypatch.setenv(f"ICEBERG_S3_{name}", "path" if name == "URL_STYLE" else "b")
    monkeypatch.setenv("ICEBERG_CATALOG_URL", CATALOG)
    monkeypatch.setenv("ICEBERG_WAREHOUSE", "w")
    monkeypatch.setenv("ICEBERG_AUTHORIZATION", "false")
    monkeypatch.setenv("LAKEHOUSE_SPIKE_TARGET", "ovh")
    monkeypatch.setattr(lh_probes, "apply", lambda _findings, account: setattr(bucket, "account", account))
    location = "s3://b/warehouse/0b1c/duck_probe-1f"
    monkeypatch.setattr(lh_probes, "_locations", lambda _path, tables: dict.fromkeys(tables, location))
    monkeypatch.setattr(lh_probes.iceberg, "warehouse_filesystem", lambda *_args: bucket)
    return lh_probes._reader_put(path)


KEY = "b/warehouse/0b1c/duck_probe-1f/write_check"


def test_bucket_write_goes_below_the_probe_table(tmp_path, monkeypatch) -> None:
    """A refusal outside the warehouse would say nothing about the real tables."""
    bucket = Bucket(denies=True)
    detail = _put_as_reader(tmp_path, monkeypatch, bucket)
    assert bucket.written == [("reader", KEY)]
    assert bucket.deleted == []
    assert "location of duck_probe" in detail
    assert KEY in detail


def test_accepted_bucket_write_is_removed(tmp_path, monkeypatch) -> None:
    bucket = Bucket(denies=False)
    with pytest.raises(lh_probes.ProbeError, match="succeeded"):
        _put_as_reader(tmp_path, monkeypatch, bucket)
    assert bucket.deleted == [("writer", KEY)]
