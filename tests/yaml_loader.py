"""YAML loading for the tests, with the C parser when PyYAML has libyaml."""

from collections.abc import Iterator
from typing import IO, TYPE_CHECKING, Any

import yaml

# A type checker accepts a single class as base of the loaders in the tests.
if TYPE_CHECKING:
    from yaml import SafeLoader
else:
    try:
        from yaml import CSafeLoader as SafeLoader
    except ImportError:
        from yaml import SafeLoader


def load_yaml(stream: str | bytes | IO[str]) -> Any:
    """Load one YAML document.

    Args:
        stream: The YAML text or an open file.

    Returns:
        The parsed document.
    """
    return yaml.load(stream, Loader=SafeLoader)


def load_yaml_all(stream: str | bytes | IO[str]) -> Iterator[Any]:
    """Load every document of a YAML stream.

    Args:
        stream: The YAML text or an open file.

    Returns:
        An iterator over the parsed documents.
    """
    return yaml.load_all(stream, Loader=SafeLoader)
