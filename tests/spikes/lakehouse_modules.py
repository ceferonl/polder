# SPDX-License-Identifier: MPL-2.0
"""Import the modules of the OVHcloud Lakehouse spike (#631)."""

import importlib
import sys
from pathlib import Path
from types import ModuleType

SPIKE = Path(__file__).resolve().parents[2] / "spikes" / "ovhcloud-lakehouse"


def load(name: str) -> ModuleType:
    """Import a spike module by name, as a script in the spike directory does."""
    if str(SPIKE) not in sys.path:
        sys.path.append(str(SPIKE))
    return importlib.import_module(name)
