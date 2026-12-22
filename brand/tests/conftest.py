"""These tests run without the orch package (`uv run --no-project --with pytest python -m pytest brand/tests`), so
its pytest plugin is not loaded there: load it from the repository, and the run takes its place in the host's test
budget like every other pytest run (ORCH-4864)."""

from __future__ import annotations

import sys
from pathlib import Path


def _plugin(config):
    if config.pluginmanager.has_plugin("orch_hostslots"):  # orch-workspace is installed: it acts by itself
        return None
    src = str(Path(__file__).resolve().parents[2] / "workspace" / "src")
    if src not in sys.path:
        sys.path.append(src)
    try:
        from orch import pytest_hostslots
    except ImportError:  # another `orch` is installed: the tests run anyway
        return None
    return pytest_hostslots


def pytest_configure(config):
    if plugin := _plugin(config):
        plugin.pytest_configure(config)


def pytest_unconfigure(config):
    if plugin := _plugin(config):
        plugin.pytest_unconfigure(config)
