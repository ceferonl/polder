# SPDX-License-Identifier: MPL-2.0
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.spikes.lakehouse_modules import SPIKE, load

from srdp.io import iceberg, lake, lake_dlt
from srdp.io.storage import IcebergS3Settings

lh_workaround = load("lh_workaround")

REPO = Path(__file__).resolve().parents[2]
ACCOUNT_FIELDS = ("CLIENT_ID", "CLIENT_SECRET", "S3_KEY_ID", "S3_SECRET")
PATCHED = (
    (lake, "TECHNICAL_SCHEMA"),
    (iceberg, "TECHNICAL_SCHEMA"),
    (iceberg, "_login_sql"),
    (iceberg, "_drop_schema"),
    (iceberg.IcebergCatalog, "ensure_schema"),
    (lake_dlt, "iceberg_catalog_config"),
    (lake_dlt.IcebergRestClient, "get_open_table_catalog"),
)


@pytest.fixture(autouse=True)
def restore(monkeypatch):
    """Undo every patch and environment variable of ``apply``."""
    for owner, name in PATCHED:
        monkeypatch.setattr(owner, name, getattr(owner, name))
    for account in ("WRITER", "READER", "ADMIN"):
        for field in ACCOUNT_FIELDS:
            monkeypatch.setenv(f"LAKEHOUSE_SPIKE_{account}_{field}", f"{account.lower()}-{field.lower()}")
    for name in (*(f"ICEBERG_{field}" for field in ACCOUNT_FIELDS), "ICEBERG_S3_PREFIX"):
        monkeypatch.setenv(name, "before")
    monkeypatch.setenv("LAKEHOUSE_SPIKE_REALM", "my'realm")
    monkeypatch.delitem(sys.modules, "srdp.api.main", raising=False)


def _settings():
    return iceberg.IcebergSettings(
        catalog_url="https://catalog.example.com",
        warehouse="srdp_spike",
        client_id="id",
        client_secret="secret",  # noqa: S106
        oauth2_token_url="https://catalog.example.com/token",  # noqa: S106
        oauth2_scope="PRINCIPAL_ROLE:ALL",
    )


def _target():
    return lake.DltIcebergTarget(
        catalog=iceberg._rest_catalog(_settings()),
        bucket_url="s3://bucket/x",
        s3=lake.DltS3Access(
            key_id="k",
            secret="s",  # noqa: S106
            endpoint_url="https://s3.example.com",
            region="r",
            url_style="path",
        ),
    )


class Connection:
    """Records the SQL, and answers a table listing with one table."""

    def __init__(self):
        """Start without statements."""
        self.statements = []

    def execute(self, statement, *_parameters):
        """Record the statement."""
        self.statements.append(statement)
        return self

    def fetchall(self):
        """Answer with one table."""
        return [("orders",)]


class RestCatalog:
    """Records the namespaces that a client creates."""

    def __init__(self):
        """Start without namespaces."""
        self.namespaces = []

    def create_namespace_if_not_exists(self, namespace):
        """Record the namespace."""
        self.namespaces.append(namespace)


def test_findings_round_trip(tmp_path):
    findings = lh_workaround.Findings(s3_prefix="x/y", schemas_through="api", realm_header=True, dlt_fits=False)
    path = tmp_path / "results" / "findings.json"
    lh_workaround.write_findings(path, findings)
    assert lh_workaround.read_findings(path) == findings


def test_missing_findings_name_the_recipe(tmp_path):
    with pytest.raises(FileNotFoundError, match="just spike-lakehouse-run"):
        lh_workaround.read_findings(tmp_path / "findings.json")


def test_all_schemas_lists_every_layer():
    findings = lh_workaround.Findings(technical_schema="srdp_lake")
    assert lh_workaround.all_schemas(findings) == (
        "bronze",
        "silver",
        "gold",
        "platinum",
        "quarantine",
        "srdp_lake",
        "spike_probe",
        "spike_probe_two",
    )


def test_apply_renames_technical_schema():
    lh_workaround.apply(lh_workaround.Findings(technical_schema="srdp_lake"), "writer")
    assert iceberg._register_ref("x") == 'ducklake.srdp_lake."x"'
    assert lake.TECHNICAL_SCHEMA == "srdp_lake"


@pytest.mark.parametrize(
    ("writer_account", "account", "used"),
    [("writer", "writer", "writer"), ("admin", "writer", "admin"), ("admin", "reader", "reader")],
)
def test_apply_picks_the_account(writer_account, account, used):
    lh_workaround.apply(lh_workaround.Findings(writer_account=writer_account, s3_prefix="x/y"), account)
    assert [os.environ[f"ICEBERG_{field}"] for field in ACCOUNT_FIELDS] == [
        f"{used}-{field.lower()}" for field in ACCOUNT_FIELDS
    ]
    assert os.environ["ICEBERG_S3_PREFIX"] == "x/y"


def test_unknown_prefix_is_empty(monkeypatch):
    lh_workaround.apply(lh_workaround.Findings(), "writer")
    settings = IcebergS3Settings(bucket="b", endpoint="s3.example.com", url_style="path", region="r")
    assert settings.prefix == ""


def test_missing_account_key_changes_nothing(monkeypatch):
    monkeypatch.delenv("LAKEHOUSE_SPIKE_WRITER_S3_SECRET")
    with pytest.raises(KeyError, match="LAKEHOUSE_SPIKE_WRITER_S3_SECRET"):
        lh_workaround.apply(lh_workaround.Findings(technical_schema="srdp_lake"), "writer")
    assert os.environ["ICEBERG_CLIENT_ID"] == "before"
    assert iceberg.TECHNICAL_SCHEMA == "_lake"


def test_apply_refuses_after_api_import(monkeypatch):
    monkeypatch.setitem(sys.modules, "srdp.api.main", None)
    with pytest.raises(RuntimeError, match=r"srdp\.api\.main"):
        lh_workaround.apply(lh_workaround.Findings(), "reader")


def test_api_schemas_send_no_ddl(monkeypatch):
    monkeypatch.setattr(iceberg, "warehouse_filesystem", lambda *_: None)
    monkeypatch.setattr(iceberg, "_delete_directories", lambda *_: None)
    lh_workaround.apply(lh_workaround.Findings(schemas_through="api"), "writer")
    s3 = IcebergS3Settings(bucket="b", endpoint="s3.example.com", url_style="path", region="r")
    catalog, conn = iceberg.IcebergCatalog(_settings(), s3), Connection()
    catalog.ensure_schema(conn, "bronze")
    catalog.drop_schemas(conn, ["bronze"])
    assert not [sql for sql in conn.statements if "CREATE SCHEMA" in sql or "DROP SCHEMA" in sql]
    assert 'DROP TABLE IF EXISTS ducklake.bronze."orders"' in conn.statements

    client = object.__new__(lake_dlt.IcebergRestClient)
    client._rest_catalog = rest = RestCatalog()
    assert client.get_open_table_catalog("iceberg") is rest
    assert rest.namespaces == []


def test_realm_header_reaches_both_clients():
    findings = lh_workaround.Findings(realm_header=True)
    lh_workaround.apply(findings, "writer")
    lh_workaround.apply(findings, "writer")
    login = iceberg.attach_statements(_settings(), "s3.example.com")[-2].get_secret_value()
    assert login.endswith("OAUTH2_SCOPE 'PRINCIPAL_ROLE:ALL', EXTRA_HTTP_HEADERS MAP {'Polaris-Realm': 'my''realm'})")
    assert login.count("EXTRA_HTTP_HEADERS") == 1
    assert lake_dlt.iceberg_catalog_config(_target())["header.Polaris-Realm"] == "my'realm"


READER_WITHOUT_DLT = """
import sys

sys.modules["dlt"] = sys.modules["seed"] = None
sys.path.append(sys.argv[1])

import lh_workaround
from srdp.io import iceberg

findings = lh_workaround.Findings(schemas_through="api", realm_header=True, technical_schema="srdp_lake")
lh_workaround.apply(findings, "reader")
settings = iceberg.IcebergSettings(catalog_url="https://catalog.example.com", warehouse="w", authorization=False)
print(iceberg._login_sql(settings))
"""


def test_reader_needs_no_dlt(tmp_path):
    """A new process, because this one has ``dlt`` loaded."""
    env = {f"LAKEHOUSE_SPIKE_READER_{field}": "x" for field in ACCOUNT_FIELDS}
    run = subprocess.run(  # noqa: S603  # our own script
        [sys.executable, "-c", READER_WITHOUT_DLT, str(SPIKE)],
        env={**env, "LAKEHOUSE_SPIKE_REALM": "realm", "HOME": str(tmp_path)},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert "'Polaris-Realm': 'realm'" in run.stdout


def test_defaults_change_nothing():
    def statements():
        return [s.get_secret_value() for s in iceberg.attach_statements(_settings(), "s3.example.com")]

    before, config = statements(), lake_dlt.iceberg_catalog_config(_target())
    originals = [getattr(owner, name) for owner, name in PATCHED]
    lh_workaround.apply(lh_workaround.Findings(), "writer")
    assert (statements(), lake_dlt.iceberg_catalog_config(_target())) == (before, config)
    assert [getattr(owner, name) for owner, name in PATCHED] == originals


def test_later_findings_undo_workarounds():
    originals = [getattr(owner, name) for owner, name in PATCHED]
    lh_workaround.apply(lh_workaround.Findings(schemas_through="api", realm_header=True), "writer")
    lh_workaround.apply(lh_workaround.Findings(), "writer")
    assert [getattr(owner, name) for owner, name in PATCHED] == originals


@pytest.mark.parametrize(
    ("command", "output"),
    [
        (["show", "technical_schema"], "srdp_lake\n"),
        (["show", "realm_header"], "true\n"),
        (["show", "s3_prefix"], "\n"),
        (["schemas"], "bronze silver gold platinum quarantine srdp_lake spike_probe spike_probe_two\n"),
    ],
)
def test_cli_prints_for_recipes(tmp_path, command, output):
    findings = lh_workaround.Findings(technical_schema="srdp_lake", realm_header=True)
    lh_workaround.write_findings(tmp_path / "findings.json", findings)
    run = subprocess.run(  # noqa: S603  # our own script
        [sys.executable, str(SPIKE / "lh_workaround.py"), *command],
        env={"HOME": str(tmp_path), "LH_RESULTS": str(tmp_path), "PYTHONPATH": str(REPO / "projects" / "hr" / "src")},
        capture_output=True,
        text=True,
        check=True,
    )
    assert run.stdout == output
