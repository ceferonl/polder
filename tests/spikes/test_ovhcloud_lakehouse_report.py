# SPDX-License-Identifier: MPL-2.0
import json

import pytest
from tests.spikes.lakehouse_modules import load

lh_report = load("lh_report")


def _lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def _fail():
    msg = "403 Forbidden: no CREATE_NAMESPACE"
    raise PermissionError(msg)


def test_step_failure_is_recorded(tmp_path):
    path = tmp_path / "results" / "steps.jsonl"
    assert lh_report.Recorder(path).run("schema-create", _fail) is False
    [line] = _lines(path)
    assert line["outcome"] == "fails"
    assert "403 Forbidden: no CREATE_NAMESPACE" in line["detail"]


def test_dependent_step_is_skipped(tmp_path):
    path = tmp_path / "steps.jsonl"
    recorder = lh_report.Recorder(path)
    calls = []
    recorder.run("sign-in", _fail)
    assert recorder.run("table-create", lambda: calls.append("dependent") or "", needs=["sign-in"]) is False
    assert recorder.run("other", lambda: calls.append("independent") or "3 rows") is True
    assert calls == ["independent"]
    assert [(line["step"], line["outcome"]) for line in _lines(path)] == [
        ("sign-in", "fails"),
        ("table-create", "skipped"),
        ("other", "works"),
    ]


@pytest.mark.parametrize(
    ("outcome", "runs"),
    [("works", True), ("works-with-workaround", True), ("fails", False), ("skipped", False), (None, False)],
)
def test_needs_reads_earlier_process(tmp_path, outcome, runs):
    """A step of an earlier process counts, and a step that never ran blocks."""
    path = tmp_path / "steps.jsonl"
    if outcome is not None:
        lh_report.Recorder(path).add(lh_report.StepResult(step="sign-in", outcome=outcome, seconds=1.0))
    assert lh_report.Recorder(path).run("tables", lambda: "", needs=["sign-in"]) is runs


def test_results_survive_a_crash(tmp_path):
    path = tmp_path / "steps.jsonl"
    recorder = lh_report.Recorder(path)
    recorder.run("sign-in", lambda: "signed in")

    def crash():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        recorder.run("schema-create", crash)
    assert [line["detail"] for line in _lines(path)] == ["signed in"]


def test_mask_hides_secrets(monkeypatch):
    monkeypatch.setenv("LAKEHOUSE_SPIKE_WRITER_S3_SECRET", "plain-s3-value")
    monkeypatch.setenv("EMPTY_SECRET", "")
    jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl"
    text = f"Bearer abc.def-123 {jwt} url?X-Amz-Signature=0a1b2c&x=1 key:plain-s3-value;"
    assert lh_report.mask(text) == "Bearer *** *** url?X-Amz-Signature=***&x=1 key:***;"


def test_mask_hides_address_and_hex_ids():
    """An IPv4 address and a 32-digit hex id disappear, a version number stays."""
    project = "0123456789abcdef" * 2
    text = f"from 192.0.2.10:443 to /project/{project}/ with dlt 1.9.1"
    assert lh_report.mask(text) == "from ***:443 to /project/***/ with dlt 1.9.1"


def test_recorder_writes_masked_text(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("ICEBERG_CLIENT_SECRET", 'hidden"value')
    path = tmp_path / "steps.jsonl"
    recorder = lh_report.Recorder(path)

    def fail():
        msg = 'refused hidden"value'
        raise RuntimeError(msg)

    recorder.run("sign-in", fail)
    recorder.add(lh_report.StepResult(step='s hidden"value', outcome="works", seconds=0, detail='hidden"value'))
    assert "hidden" not in path.read_text()
    assert "hidden" not in caplog.text


def test_render_escapes_pipes():
    result = lh_report.StepResult(step="a|b", outcome="fails", seconds=1.25, detail="x | y\r\nz")
    lines = lh_report.render([result]).splitlines()
    assert lines == [
        "| Step | Outcome | Seconds | Detail |",
        "|---|---|---|---|",
        "| a\\|b | fails | 1.2 | x \\| y z |",
    ]


def test_report_shows_last_result_per_step(tmp_path, monkeypatch, capsys):
    """A repeated step keeps its first place and shows its last outcome, also after a half-written line."""
    monkeypatch.setenv("LH_RESULTS", str(tmp_path))
    recorder = lh_report.Recorder(tmp_path / "steps.jsonl")
    recorder.run("sign-in", _fail)
    recorder.run("other", lambda: "")
    recorder.run("sign-in", lambda: "signed in")
    with (tmp_path / "steps.jsonl").open("a") as file:
        file.write('{"step": "other", "outc')
    lh_report.main()
    rows = capsys.readouterr().out.splitlines()[2:]
    assert [row.split("|")[1:3] for row in rows] == [[" sign-in ", " works "], [" other ", " works "]]


def test_step_after_half_line_is_kept(tmp_path):
    """A record after a crash starts on its own line, and earlier results still count."""
    path = tmp_path / "steps.jsonl"
    lh_report.Recorder(path).run("sign-in", lambda: "")
    with path.open("a") as file:
        file.write('{"step": "ot')
    recorder = lh_report.Recorder(path)
    assert recorder.run("tables", lambda: "", needs=["sign-in"]) is True
    assert [result.step for result in lh_report.read_results(path)] == ["sign-in", "tables"]


def test_noted_outcome_and_cause_are_recorded(tmp_path):
    path = tmp_path / "steps.jsonl"
    recorder = lh_report.Recorder(path)
    assert recorder.run("a", lambda: lh_report.Noted("works-with-workaround", "first error: x")) is True
    assert recorder.run("b", lambda: lh_report.Noted("not-applicable", "local")) is False

    def chained():
        msg = "not registered"
        raise RuntimeError(msg) from PermissionError("403 on _lake")

    recorder.run("c", chained)
    first, second, third = _lines(path)
    assert (first["outcome"], second["outcome"]) == ("works-with-workaround", "not-applicable")
    assert "403 on _lake" in third["detail"]
