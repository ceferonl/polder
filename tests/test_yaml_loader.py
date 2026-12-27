"""Tests for the shared YAML loader."""

import runpy
from pathlib import Path

import pytest
import yaml

MODULE = Path(__file__).with_name("yaml_loader.py")


@pytest.mark.skipif(not yaml.__with_libyaml__, reason="needs libyaml")
def test_uses_the_c_parser() -> None:
    """With libyaml, the shared loader is the C loader."""
    assert runpy.run_path(str(MODULE))["SafeLoader"] is yaml.CSafeLoader


def test_falls_back_without_libyaml(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without libyaml, the shared loader is the Python loader and still reads YAML."""
    monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    module = runpy.run_path(str(MODULE))
    assert module["SafeLoader"] is yaml.SafeLoader
    assert module["load_yaml"]("a: [1, x]") == {"a": [1, "x"]}
    assert list(module["load_yaml_all"]("a: 1\n---\nb: 2")) == [{"a": 1}, {"b": 2}]
