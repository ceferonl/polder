"""Check chart values against the JSON schemas of the charts without network."""

import functools
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urldefrag

SCHEMA_FILE = "values.schema.json"
SCHEMA_COPIES_DIR = Path(__file__).parent / "schemas"
# The README next to each copy names its commit, its sha256 and its license.
SCHEMA_COPIES = {
    "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/master/v1.19.0/_definitions.json": (
        SCHEMA_COPIES_DIR / "kubernetes-json-schema" / "source" / "v1.19.0" / "_definitions.json"
    ),
}
# Nothing listens on the discard port, so every request through this proxy fails at once.
CLOSED_PROXY = "http://localhost:9"
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")


def offline_env() -> dict[str, str]:
    """Return the environment with every HTTP request of a child process sent to a closed port."""
    env = {name: value for name, value in os.environ.items() if name.upper() not in PROXY_VARS}
    return {**env, "HTTP_PROXY": CLOSED_PROXY, "HTTPS_PROXY": CLOSED_PROXY}


def _content_digest(arg: str) -> str:
    """Return the sha256 of the file or chart folder that an argument names, or "" when it names neither."""
    value = arg.rpartition("=")[2]
    if not value:
        return ""
    path = Path(value)
    try:
        if path.is_file():
            files = [path]
        elif (path / "Chart.yaml").is_file():
            # The chart reaches its dashboards through a symlink to a folder.
            files = sorted(file for file in path.rglob("*", recurse_symlinks=True) if file.is_file())
        else:
            return ""
    except OSError:
        # A value can be longer than a file name can be.
        return ""
    digest = hashlib.sha256()
    for file in files:
        content = file.read_bytes()
        digest.update(f"{file.relative_to(path)}\0{len(content)}\0".encode())
        digest.update(content)
    return digest.hexdigest()


@functools.cache
def _render(args: tuple[str, ...], stdin: str | None, digests: tuple[str, ...]) -> str:
    """Run `helm template` one time for each combination of arguments, input and file content."""
    try:
        # No shell: every argument comes from a test module or the repository.
        result = subprocess.run(  # noqa: S603
            ["helm", "template", *args],  # noqa: S607
            input=stdin,
            capture_output=True,
            text=True,
            check=True,
            env=offline_env(),
        )
    except subprocess.CalledProcessError as err:
        err.add_note(err.stderr)
        raise
    return result.stdout


def helm_template(*args: str, stdin: str | None = None) -> str:
    """Run `helm template` without network and return the manifests.

    Equal arguments, input and file content share one render in a process.
    Pass a values file as an argument of its own, or after one `=`.
    Only then is its content part of the cache key.

    Raises:
        subprocess.CalledProcessError: If the render fails, with Helm's error as a note, so pytest prints it.
    """
    return _render(args, stdin, tuple(map(_content_digest, args)))


def unpack_chart(archive: Path, target: Path) -> None:
    """Unpack a chart archive into the target directory."""
    with tarfile.open(archive) as tar:
        tar.extractall(target, filter="data")


def _refs(node: object) -> Iterator[str]:
    """Yield every $ref in a JSON schema."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            yield ref
        for value in node.values():
            yield from _refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs(value)


def external_schemas(chart: Path) -> set[str]:
    """Return the URL of every schema on another host that an unpacked chart or its subcharts refer to."""
    refs = {ref for path in chart.rglob(SCHEMA_FILE) for ref in _refs(json.loads(path.read_text()))}
    return {urldefrag(ref).url for ref in refs if ref.startswith(("http://", "https://"))}


def offline_chart(chart: Path, target: Path) -> Path:
    """Copy a chart with its subcharts unpacked and its external schema references pointed at the copies in the repo.

    A reference without a copy stays as it is, so test_external_schemas_have_a_copy can report it.

    Returns:
        The directory of the copied chart.
    """
    shutil.copytree(chart, target, ignore=shutil.ignore_patterns("charts"))
    for archive in sorted((chart / "charts").glob("*.tgz")):
        unpack_chart(archive, target / "charts")
    for path in target.rglob(SCHEMA_FILE):
        text = path.read_text()
        for url, copy in SCHEMA_COPIES.items():
            text = text.replace(f'"{url}#', f'"{copy.as_uri()}#')
        path.write_text(text)
    return target
