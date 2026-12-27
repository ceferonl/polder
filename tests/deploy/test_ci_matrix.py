"""Check that the matrix of the CI job `test` runs every test exactly once, in parallel."""

from pathlib import Path

from tests.yaml_loader import load_yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
TESTS_DIR = REPO_ROOT / "tests"
IGNORE_OPTIONS = ("--ignore=", "--ignore-glob=")


def _jobs() -> dict:
    return load_yaml(CI_WORKFLOW.read_text())["jobs"]


def _test_job() -> dict:
    return _jobs()["pytest"]


def _parts() -> dict[str, str]:
    return {entry["part"]: entry["args"] for entry in _test_job()["strategy"]["matrix"]["include"]}


def _selects(args: str, test_file: Path) -> bool:
    """Return whether the pytest arguments of a part select the test file."""
    options = args.split()
    paths = [
        path for option in options if not option.startswith(IGNORE_OPTIONS) for path in sorted(REPO_ROOT.glob(option))
    ]
    # pytest applies its ignore options only to files that it finds in a directory.
    if test_file in paths:
        return True
    ignores = [
        path
        for option in options
        if option.startswith(IGNORE_OPTIONS)
        for path in sorted(REPO_ROOT.glob(option.partition("=")[2]))
    ]
    selected = any(test_file.is_relative_to(path) for path in paths)
    return selected and not any(test_file.is_relative_to(ignore) for ignore in ignores)


def test_tools_install_in_the_part_that_needs_them() -> None:
    """The steps for promtool and gitleaks run in the part with the tests that call the tool."""
    needs = {
        "Install promtool": TESTS_DIR / "deploy" / "test_gitops_monitoring.py",
        "Install gitleaks": TESTS_DIR / "docs" / "test_docs_patterns.py",
    }
    conditions = {step["name"]: step["if"] for step in _test_job()["steps"] if step.get("name") in needs}
    parts = _parts()
    assert conditions == {
        name: f"matrix.part == '{part}'"
        for name, test_file in needs.items()
        for part, args in parts.items()
        if _selects(args, test_file)
    }


def test_every_test_file_runs_in_one_part() -> None:
    """Each test file under tests/ is selected by exactly one matrix part."""
    test_files = sorted(TESTS_DIR.rglob("test_*.py"))
    parts = _parts()
    counts = {
        test_file.relative_to(REPO_ROOT).as_posix(): sum(_selects(args, test_file) for args in parts.values())
        for test_file in test_files
    }
    assert test_files
    assert {name: count for name, count in counts.items() if count != 1} == {}


def test_matrix_parts_run_with_xdist() -> None:
    """The pytest step of each part runs the part's arguments with -n auto --dist loadgroup."""
    pytest_steps = [step for step in _test_job()["steps"] if "pytest" in step.get("run", "")]
    assert len(pytest_steps) == 1
    step = pytest_steps[0]
    assert "uv run pytest -n auto --dist loadgroup" in step["run"]
    assert step["run"].endswith("$PYTEST_ARGS")
    assert step["env"]["PYTEST_ARGS"] == "${{ matrix.args }}"


def test_check_test_waits_for_every_part() -> None:
    """The required check test runs after the matrix and passes only when every part passed."""
    gate = _jobs()["test"]
    assert gate["needs"] == "pytest"
    assert gate["if"] == "always()"
    assert gate["steps"] == [
        {"run": 'test "$PYTEST_RESULT" = success', "env": {"PYTEST_RESULT": "${{ needs.pytest.result }}"}}
    ]
