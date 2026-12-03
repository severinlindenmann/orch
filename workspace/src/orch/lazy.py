"""Load an orch module on first use, not at import (ORCH-2929: every `orch` command paid ~480 ms on a small
Windows laptop to import modules only other commands use). Stdlib only (importlib.util.LazyLoader).

`tickets = lazy("orch.tickets")` gives a module object at once; its code runs on the first attribute read.
A module that is already loaded is returned as is. Only for plain orch modules whose import has no side
effect a command relies on before it reads an attribute."""

from __future__ import annotations

import importlib.util
import sys
from types import ModuleType


def lazy(name: str) -> ModuleType:
    """The module `name` (e.g. "orch.tickets"), loaded when an attribute is first read."""
    mod = sys.modules.get(name)
    if mod is not None:
        return mod
    parent_name, _, child = name.rpartition(".")
    parent = sys.modules[parent_name] if parent_name else None
    spec = importlib.util.find_spec(name)
    if spec is None or spec.loader is None:  # a broken install: the normal import gives the real error
        return importlib.import_module(name)
    spec.loader = importlib.util.LazyLoader(spec.loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    if parent is not None:
        setattr(parent, child, mod)  # `from orch import tickets` elsewhere finds the same object
    return mod
