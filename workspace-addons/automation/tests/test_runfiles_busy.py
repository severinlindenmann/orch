"""On Windows a reader that has a run file open makes the rename over it fail for a moment (PermissionError);
the dashboard reads these records all the time. The write waits for the reader the way the core does
(orch.procs.replace) instead of failing the start or stop that wrote the record."""

import json
import os

import pytest
from orch import procs

from orch_automation import runfiles


@pytest.fixture
def held(monkeypatch):
    """os.replace refuses while state["left"] > 0, like Windows while a reader holds the target."""
    real = os.replace
    state = {"left": 0}

    def flaky(src, dst):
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


@pytest.fixture
def run(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    return d


def test_run_file_waits_for_a_reader(run, held):
    held["left"] = 5
    runfiles.write_json(run / "pid.json", {"pid": 7})
    assert json.loads((run / "pid.json").read_text(encoding="utf-8")) == {"pid": 7}
    assert [f.name for f in run.iterdir()] == ["pid.json"]


def test_run_file_gives_up_and_leaves_no_temp_file(run, held):
    held["left"] = 10**9
    with pytest.raises(PermissionError):
        runfiles.write_json(run / "pid.json", {"pid": 7})
    assert list(run.iterdir()) == []
