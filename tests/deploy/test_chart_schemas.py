"""Check the helpers that render a chart without network."""

import shutil
import subprocess
import traceback
from pathlib import Path

import pytest
from tests.deploy import chart_schemas
from tests.deploy.chart_schemas import helm_template
from tests.yaml_loader import load_yaml

needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="needs helm")


def write_chart(folder: Path, template: str) -> Path:
    """Write a chart with one template and return its folder."""
    (folder / "templates").mkdir(parents=True)
    (folder / "Chart.yaml").write_text("{apiVersion: v2, name: tiny, version: 0.0.0}")
    (folder / "values.yaml").write_text("v: default")
    (folder / "templates" / "one.yaml").write_text(template)
    return folder


@pytest.fixture
def chart(tmp_path: Path) -> Path:
    """Return a chart that renders its value v."""
    return write_chart(tmp_path / "chart", "v: {{ .Values.v }}")


@pytest.fixture
def broken_chart(tmp_path: Path) -> Path:
    """Return a chart whose render fails."""
    return write_chart(tmp_path / "broken", '{{ fail "the value is wrong" }}')


@pytest.fixture
def values(tmp_path: Path) -> Path:
    """Return the path of a values file outside the chart."""
    return tmp_path / "extra.yaml"


@pytest.fixture
def helm_starts(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Return the command of every process that the render helper starts."""
    starts: list[list[str]] = []
    run = subprocess.run

    def counting_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        starts.append(args)
        # The wrapped call gets the arguments of the helper unchanged.
        return run(args, **kwargs)  # ty: ignore[no-matching-overload]

    monkeypatch.setattr(chart_schemas.subprocess, "run", counting_run)
    return starts


@needs_helm
def test_failed_render_shows_helms_error(tmp_path: Path) -> None:
    """The traceback of a failed render holds Helm's own message, so the log of CI shows the cause."""
    (tmp_path / "templates").mkdir()
    (tmp_path / "Chart.yaml").write_text("{apiVersion: v2, name: broken, version: 0.0.0}")
    (tmp_path / "templates" / "broken.yaml").write_text('{{ fail "the value is wrong" }}')
    with pytest.raises(subprocess.CalledProcessError) as error:
        helm_template(str(tmp_path))
    assert "the value is wrong" in "".join(traceback.format_exception(error.value))


@needs_helm
def test_equal_render_starts_helm_once(chart: Path, helm_starts: list[list[str]]) -> None:
    """Two renders with the same arguments and files share one start of Helm."""
    assert helm_template(str(chart)) == helm_template(str(chart))
    assert len(helm_starts) == 1


@needs_helm
def test_changed_values_render_again(chart: Path, values: Path, helm_starts: list[list[str]]) -> None:
    """New content in the same values file gives a new render."""
    values.write_text("v: one")
    first = load_yaml(helm_template(str(chart), "-f", str(values)))
    values.write_text("v: two")
    second = load_yaml(helm_template(str(chart), "-f", str(values)))
    assert (first, second) == ({"v": "one"}, {"v": "two"})


@needs_helm
def test_changed_chart_renders_again(chart: Path) -> None:
    """New content in the chart folder gives a new render."""
    before = load_yaml(helm_template(str(chart)))
    (chart / "values.yaml").write_text("v: changed")
    assert before != load_yaml(helm_template(str(chart))) == {"v": "changed"}


@needs_helm
def test_render_result_is_not_shared(chart: Path) -> None:
    """A test that changes its parsed manifest does not change the next render."""
    load_yaml(helm_template(str(chart)))["v"] = "mutated"
    assert load_yaml(helm_template(str(chart))) == {"v": "default"}


@needs_helm
def test_failed_render_fails_again(broken_chart: Path, helm_starts: list[list[str]]) -> None:
    """A failed render is not stored, so every caller gets Helm's error."""
    for _ in range(2):
        with pytest.raises(subprocess.CalledProcessError, match="returned non-zero") as error:
            helm_template(str(broken_chart))
        assert "the value is wrong" in error.value.stderr
    assert len(helm_starts) == 2


@needs_helm
def test_long_argument_renders(chart: Path) -> None:
    """An argument longer than a file name can be is a value and not a path."""
    assert load_yaml(helm_template(str(chart), "--set", "v=" + "x" * 5000)) == {"v": "x" * 5000}


def test_digest_skips_non_chart_paths(chart: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty value and a folder without Chart.yaml have no digest, so no render walks the disk."""
    monkeypatch.chdir(chart)
    assert [chart_schemas._content_digest(arg) for arg in ("x=", "", f"p={tmp_path}")] == ["", "", ""]
