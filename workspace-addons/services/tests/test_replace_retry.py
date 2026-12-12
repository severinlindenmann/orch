"""ORCH-3845: on Windows a reader that has a file open makes the rename over it fail for a moment
(PermissionError). The Windows driver's keeper settings write waits for the reader instead of crashing."""

import json
import os
import subprocess

import pytest
from orch import procs

from orch_services.drivers import Spec, windows


@pytest.fixture
def held(monkeypatch):
    """os.replace refuses while state["left"] > 0, like Windows while a reader holds the target."""
    real = os.replace
    state = {"left": 0, "calls": 0}

    def flaky(src, dst):
        state["calls"] += 1
        if state["left"] > 0:
            state["left"] -= 1
            raise PermissionError(
                13, "The process cannot access the file because it is being used by another process"
            )
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    monkeypatch.setattr(procs, "_FILE_BUSY", True)
    monkeypatch.setattr(procs, "FILE_BUSY_SECONDS", 0.2)
    return state


def _driver_and_spec(tmp_path):
    d = windows.Windows()
    d._user = "S-1-5-21-1"
    d._run = lambda *a: subprocess.CompletedProcess(list(a), 0, "", "")
    spec = Spec("web", "Web", "w" * 32, ["/bin/true"], tmp_path, tmp_path / "logs" / "web.log", False)
    return d, spec


def test_keeper_settings_write_waits_for_a_reader(tmp_path, held):
    d, spec = _driver_and_spec(tmp_path)
    held["left"] = 5
    d._write(spec)
    p = windows.settings_path(spec)
    assert json.loads(p.read_text(encoding="utf-8"))["argv"] == ["/bin/true"]
    assert held["calls"] == 6
    assert sorted(f.name for f in p.parent.iterdir()) == ["web.json"]


def test_keeper_settings_write_gives_up_and_leaves_no_temp_file(tmp_path, held):
    d, spec = _driver_and_spec(tmp_path)
    held["left"] = 10**9
    with pytest.raises(PermissionError):
        d._write(spec)
    assert list(windows.settings_path(spec).parent.iterdir()) == []
