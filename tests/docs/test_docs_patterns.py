# SPDX-License-Identifier: MPL-2.0
"""Tests for the sensitive value check of scripts/check_docs_patterns.py."""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections import defaultdict
from pathlib import Path
from types import ModuleType
from typing import NamedTuple

import pytest
from tests.yaml_loader import load_yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SCANNED_PATHS = ("docs", "AGENTS.md", "CLAUDE.md", "README.md", "DEMO-CHANGES.md")
ADDRESS = "10.99.98.97"

# All values are made up.
REJECTED = {
    "docs-ipv4-address": [ADDRESS, "8.8.4.4", f"_{ADDRESS}_", f"host_{ADDRESS}", f"{ADDRESS}_host"],
    "docs-home-path": ["/home/somebody/file", "/Users/somebody", "/var/home/somebody"],
    "docs-email-address": ["somebody@company.test", "x@example.com.company.test"],
    "docs-cloud-account-id": [
        "0123456789abcdef" * 2,
        "01234567-89ab-cdef-0123-456789abcdef",
        "_01234567-89ab-cdef-0123-456789abcdef_",
        "x_01234567-89ab-cdef-0123-456789abcdef",
        "pn-0000000_x",
        "pn-0000000",
        "CS00000000",
    ],
}
ALLOWED = {
    "docs-ipv4-address": [
        "127.0.0.1",
        "127.0.0.2",
        "0.0.0.0",  # noqa: S104
        "192.0.2.10",
        "198.51.100.9",
        "203.0.113.7",
        "_192.0.2.10_",
        "host_192.0.2.10",
    ],
    "docs-home-path": ["/home/nonroot", "/home/$USER"],
    "docs-email-address": ["somebody@example.com", "git@github.com"],
    "docs-cloud-account-id": [
        "<project-id>",
        "123e4567-e89b-12d3-a456-426614174000",
        "_123e4567-e89b-12d3-a456-426614174000_",
    ],
}


@pytest.fixture(scope="module")
def check() -> ModuleType:
    """Load scripts/check_docs_patterns.py as a module."""
    spec = importlib.util.spec_from_file_location("check_docs_patterns", REPO_ROOT / "scripts/check_docs_patterns.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gitleaks() -> None:
    """Require the gitleaks binary. It is mandatory in CI."""
    if shutil.which("gitleaks") is None:
        if os.environ.get("CI"):
            pytest.fail("gitleaks is not on PATH, CI must install it")
        pytest.skip("gitleaks is not on PATH")


def clean_root(path: Path) -> Path:
    """Fill a directory with a repository root in which every scanned path is clean."""
    (path / "docs").mkdir()
    for name in ("docs/page.md", *SCANNED_PATHS[1:]):
        (path / name).write_text("Clean text.\n")
    return path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Build a repository root in which every scanned path is clean."""
    return clean_root(tmp_path)


def write(root: Path, name: str, text: str) -> None:
    """Write one line of text to a file below the root."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{text}\n")


class SharedScan(NamedTuple):
    """Result of one scan of a root that holds every example value."""

    returncode: int
    output: str
    hits: defaultdict[str, set[tuple[str, int]]]


def value_page(kind: str, value: str) -> str:
    """Return the page of an example value, with a name that does not hold the value."""
    values = REJECTED if kind == "rejected" else ALLOWED
    index = [value for group in values.values() for value in group].index(value)
    return f"docs/{kind}-{index}.md"


@pytest.fixture(scope="module")
def findings(gitleaks: None, tmp_path_factory: pytest.TempPathFactory) -> SharedScan:
    """Scan one root with a page per example value, in a process of its own."""
    root = clean_root(tmp_path_factory.mktemp("shared"))
    for value in (value for values in REJECTED.values() for value in values):
        write(root, value_page("rejected", value), f"See {value} here.")
    for value in (value for values in ALLOWED.values() for value in values):
        # A hit of another rule on the second line proves that gitleaks read the page.
        control = ADDRESS if value in ALLOWED["docs-home-path"] else "/home/somebody/file"
        write(root, value_page("allowed", value), f"See {value} here.\n{control}")
    code = (
        "import sys; from pathlib import Path; from check_docs_patterns import scan; sys.exit(scan(Path(sys.argv[1])))"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code, str(root)],
        cwd=REPO_ROOT / "scripts",
        capture_output=True,
        text=True,
        check=False,
    )
    hits: defaultdict[str, set[tuple[str, int]]] = defaultdict(set)
    pattern = r"^RuleID:\s+(\S+)$.*?^File:\s+(\S+)$\s+^Line:\s+(\d+)$"
    for rule, page, line in re.findall(pattern, result.stdout, re.MULTILINE | re.DOTALL):
        hits[page].add((rule, int(line)))
    return SharedScan(result.returncode, result.stdout + result.stderr, hits)


@pytest.fixture
def stub_gitleaks(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put a gitleaks that finds nothing first on PATH, so only the path check can fail a scan."""
    directory = tmp_path_factory.mktemp("stub")
    stub = directory / "gitleaks"
    stub.write_text("#!/bin/sh\nexit 0\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.usefixtures("gitleaks")
def test_clean_root_passes(check, root):
    """A root without a hit gives 0."""
    assert check.scan(root) == 0


@pytest.mark.xdist_group("gitleaks")
@pytest.mark.parametrize(("rule", "value"), [(rule, value) for rule, values in REJECTED.items() for value in values])
def test_rejects_pattern(findings, rule, value):
    """A sensitive value fails the scan, which names rule and file and hides the value."""
    # Locals keep the scan output out of the assert messages.
    returncode = findings.returncode
    rules = {hit_rule for hit_rule, _ in findings.hits[value_page("rejected", value)]}
    leaked = value in findings.output

    assert returncode == 1
    assert rule in rules
    assert not leaked


@pytest.mark.xdist_group("gitleaks")
@pytest.mark.parametrize("value", [value for values in ALLOWED.values() for value in values])
def test_allows_value(findings, value):
    """An example value or a reserved value passes."""
    control = "docs-ipv4-address" if value in ALLOWED["docs-home-path"] else "docs-home-path"

    assert findings.hits[value_page("allowed", value)] == {(control, 2)}, findings.output


def test_every_rule_has_examples(check):
    """Each rule of the config has a rejected and an allowed example."""
    rules = {rule["id"] for rule in tomllib.loads(check.CONFIG.read_text())["rules"]}

    assert rules == set(REJECTED) == set(ALLOWED)


@pytest.mark.usefixtures("gitleaks")
def test_allow_comment_hides_nothing(check, root):
    """A gitleaks:allow comment does not suppress a hit."""
    write(root, "docs/page.md", f"{ADDRESS} <!-- gitleaks:allow -->")

    assert check.scan(root) == 1


@pytest.mark.usefixtures("gitleaks")
def test_root_ignore_file_hides_nothing(check, root, monkeypatch):
    """A fingerprint in .gitleaksignore in the root does not suppress a hit."""
    write(root, "docs/page.md", ADDRESS)
    write(root, ".gitleaksignore", "docs/page.md:docs-ipv4-address:1")
    monkeypatch.chdir(root)

    assert check.scan(root) == 1


@pytest.mark.usefixtures("stub_gitleaks")
def test_ignore_file_in_docs_fails(check, root, caplog):
    """A .gitleaksignore in docs fails the scan, also without a hit."""
    write(root, "docs/.gitleaksignore", "")

    assert check.scan(root) == 1
    assert "docs/.gitleaksignore" in caplog.text


@pytest.mark.usefixtures("stub_gitleaks")
def test_no_ignore_file_fails(check, root, caplog):
    """A file at the path that must stay free of an ignore file fails the scan, also without a hit."""
    write(root, ".no-gitleaksignore", "")

    assert check.scan(root) == 1
    assert "remove .no-gitleaksignore" in caplog.text


def remove(root: Path, path: str) -> None:
    """Remove a scanned path below the root."""
    if path == "docs":
        shutil.rmtree(root / path)
    else:
        (root / path).unlink()


@pytest.mark.usefixtures("stub_gitleaks")
@pytest.mark.parametrize("path", SCANNED_PATHS)
def test_missing_path_fails(check, root, caplog, path):
    """A scanned path that does not exist fails the scan."""
    remove(root, path)

    assert check.scan(root) == 1
    assert f"{path} is not a" in caplog.text


@pytest.mark.usefixtures("stub_gitleaks")
@pytest.mark.parametrize("path", SCANNED_PATHS)
def test_wrong_type_fails(check, root, caplog, path):
    """A file in the place of docs, or a directory in the place of a file, fails the scan."""
    remove(root, path)
    if path == "docs":
        write(root, path, "Clean text.")
    else:
        (root / path).mkdir()

    assert check.scan(root) == 1
    assert f"{path} is not a" in caplog.text


@pytest.mark.usefixtures("stub_gitleaks")
@pytest.mark.parametrize("path", SCANNED_PATHS)
def test_symlinked_path_fails(check, root, caplog, path):
    """A symlink in the place of a scanned path fails the scan, also when its target has the right type."""
    (root / path).rename(root / "target")
    (root / path).symlink_to(root / "target")

    assert check.scan(root) == 1
    assert f"{path} is a symlink" in caplog.text


@pytest.mark.usefixtures("stub_gitleaks")
@pytest.mark.parametrize("target", ["elsewhere.md", "elsewhere", "missing"])
def test_symlink_below_docs_fails(check, root, caplog, target):
    """A symlink below docs to a file, a directory or nothing fails the scan."""
    write(root, "elsewhere.md", "Clean text.")
    (root / "elsewhere").mkdir()
    (root / "docs/sub").mkdir()
    (root / "docs/sub/link").symlink_to(root / target)

    assert check.scan(root) == 1
    assert "docs/sub/link is a symlink" in caplog.text


@pytest.mark.usefixtures("stub_gitleaks")
@pytest.mark.parametrize("directory", ["specs", "research"])
def test_symlink_in_old_reports_passes(check, root, directory):
    """A symlink in an old report directory passes, because the scan skips that directory."""
    write(root, f"docs/{directory}/x.md", "Clean text.")
    (root / f"docs/{directory}/link").symlink_to(root / "README.md")

    assert check.scan(root) == 0


@pytest.mark.usefixtures("gitleaks")
@pytest.mark.parametrize("path", SCANNED_PATHS)
def test_hit_in_each_path_is_found(check, root, path):
    """A hit in only one of the scanned paths fails the scan."""
    write(root, "docs/page.md" if path == "docs" else path, ADDRESS)

    assert check.scan(root) == 1


@pytest.mark.usefixtures("gitleaks")
def test_all_paths_are_reported(check, root, capfd):
    """A hit in one path does not stop the scan of the next one."""
    write(root, "docs/page.md", ADDRESS)
    write(root, "DEMO-CHANGES.md", ADDRESS)

    assert check.scan(root) == 1

    output = "".join(capfd.readouterr())
    assert "docs/page.md" in output
    assert "DEMO-CHANGES.md" in output


@pytest.mark.usefixtures("gitleaks")
@pytest.mark.parametrize("directory", ["specs", "research"])
def test_old_reports_are_skipped(check, root, directory):
    """Only the old report directories directly below docs are skipped."""
    write(root, f"docs/{directory}/x.md", ADDRESS)

    assert check.scan(root) == 0

    write(root, "docs/other/specs/x.md", ADDRESS)

    assert check.scan(root) == 1


def test_missing_gitleaks_fails(check, root, tmp_path, caplog, monkeypatch):
    """A host without gitleaks fails the scan."""
    (tmp_path / "empty").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    assert check.scan(root) == 1
    assert "gitleaks is not on PATH" in caplog.text


def test_exceptions_are_per_value(check):
    """Every exception names whole values with a reason, except the temporary one for the old reports."""
    config = tomllib.loads(check.CONFIG.read_text())

    assert "extend" not in config
    (temporary,) = config["allowlists"]
    assert temporary["paths"] == ["^docs/(specs|research)/"]
    assert "#598" in temporary["description"]
    for rule in config["rules"]:
        assert "path" not in rule
        for allowlist in rule.get("allowlists", []):
            assert set(allowlist) == {"description", "regexes"}
            assert allowlist["description"]
            assert all(regex.startswith("^") and regex.endswith("$") for regex in allowlist["regexes"])


@pytest.mark.usefixtures("gitleaks")
def test_docs_hold_no_sensitive_pattern(check):
    """The docs of this repository pass the check."""
    assert check.scan(REPO_ROOT) == 0


def pre_commit_config() -> dict:
    """Return the parsed pre-commit configuration."""
    return load_yaml((REPO_ROOT / ".pre-commit-config.yaml").read_text())


def docs_hook() -> dict:
    """Return the local pre-commit hook docs-patterns."""
    config = pre_commit_config()
    (hook,) = [
        hook
        for repo in config["repos"]
        if repo["repo"] == "local"
        for hook in repo["hooks"]
        if hook["id"] == "docs-patterns"
    ]
    return hook


def ci_workflow() -> dict:
    """Return the parsed CI workflow."""
    return load_yaml((REPO_ROOT / ".github/workflows/ci.yml").read_text())


def test_hook_covers_scanned_paths(check):
    """The hook runs the script for a change to a scanned path, the config or the script."""
    hook = docs_hook()
    names = [
        "docs/a/b.png",
        *(path for path in check.SCANNED_PATHS if path != "docs"),
        ".gitleaks-docs.toml",
        "scripts/check_docs_patterns.py",
    ]

    assert hook["entry"] == "uv run python scripts/check_docs_patterns.py"
    assert hook["pass_filenames"] is False
    assert [name for name in names if not re.search(hook["files"], name)] == []
    assert not re.search(hook["files"], "src/srdp/x.py")
    # Each of these keys can narrow the files or the git stages of the hook.
    assert hook.keys().isdisjoint({"exclude", "exclude_types", "stages", "types", "types_or"})
    assert pre_commit_config().keys().isdisjoint({"default_stages", "exclude", "files"})


def test_ci_runs_hook():
    """CI runs the hook on every pull request and every push to main."""
    hook_id = docs_hook()["id"]
    workflow = ci_workflow()
    job = workflow["jobs"]["pre-commit"]
    (step,) = [step for step in job["steps"] if "pre-commit run" in step.get("run", "")]
    skipped = ",".join(part.get("env", {}).get("SKIP", "") for part in (workflow, job, step)).split(",")

    # PyYAML reads the key `on` as True. A `paths` filter would appear in these values.
    assert workflow[True] == {"pull_request": None, "push": {"branches": ["main"]}}
    assert "if" not in job
    assert "if" not in step
    assert "continue-on-error" not in job
    assert "continue-on-error" not in step
    # The whole command, because a suffix such as `|| true` hides a failure.
    assert step["run"] == "uv run pre-commit run --all-files --show-diff-on-failure"
    assert hook_id not in skipped


def test_one_gitleaks_version():
    """The docs hook, the upstream hook and CI use one gitleaks version."""
    version = ci_workflow()["env"]["GITLEAKS_VERSION"]
    frozen = re.findall(
        r"repo: https://github\.com/gitleaks/gitleaks\n\s+rev: \S+\s+# frozen: (\S+)",
        (REPO_ROOT / ".pre-commit-config.yaml").read_text(),
    )

    assert docs_hook()["additional_dependencies"] == [f"github.com/zricethezav/gitleaks/v8@v{version}"]
    assert frozen == [f"v{version}"]
