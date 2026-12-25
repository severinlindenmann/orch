"""ORCH-3845: on Windows a reader that has a file open makes the rename over it fail for a moment
(PermissionError). The Skills page's file save and the run files wait for the reader instead of crashing."""

import json
import os

import pytest
from orch import procs
from test_edit import _item, _names, _save

from orch_skills import changes, edit, runfiles


@pytest.fixture
def held(monkeypatch):
    """os.replace refuses while state["left"] > 0, like Windows while a reader holds the target."""
    real = os.replace
    state = {"left": 0, "calls": 0}

    def flaky(src, dst):
        state["calls"] += 1
        if state["left"] > 0:
            state["left"] -= 1
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    monkeypatch.setattr(procs, "_FILE_BUSY", True)
    monkeypatch.setattr(procs, "FILE_BUSY_SECONDS", 0.2)
    return state


def test_save_waits_for_a_reader(ws, held):
    it = _item(ws, "instructions", "AGENTS.md")
    loaded = edit.load(ws, it["edit"]["id"], _names(ws))
    held["left"] = 5
    res = _save(ws, it["edit"]["id"], loaded["revision"], {"text": "# Workspace rules\nNew rule.\n"})
    assert res["changed"] is True
    assert (ws / "AGENTS.md").read_text() == "# Workspace rules\nNew rule.\n"
    assert not [f for f in ws.iterdir() if f.name.endswith(".tmp")]


def test_run_file_waits_for_a_reader(tmp_path, held):
    held["left"] = 5
    runfiles.write_json(tmp_path / "pid.json", {"pid": 7})
    assert json.loads((tmp_path / "pid.json").read_text(encoding="utf-8")) == {"pid": 7}
    assert [f.name for f in tmp_path.iterdir()] == ["pid.json"]


def test_run_file_gives_up_and_leaves_no_temp_file(tmp_path, held):
    held["left"] = 10**9
    with pytest.raises(PermissionError):
        runfiles.write_json(tmp_path / "pid.json", {"pid": 7})
    assert list(tmp_path.iterdir()) == []


def _seen(ws):
    return json.loads((ws / changes.SEEN).read_text(encoding="utf-8"))


def test_the_seen_list_waits_for_a_reader(ws, held):
    """ORCH-5495: the seen list of shared skills is written like the other state files of this add-on."""
    changes._write(ws, {"seen": {"github": 1}, "logged": {"github": 1}, "since": None})
    held["left"] = 5
    changes._write(ws, {"seen": {"github": 2}, "logged": {"github": 2}, "since": None})
    assert _seen(ws)["seen"] == {"github": 2}
    assert [f.name for f in (ws / changes.SEEN).parent.iterdir()] == ["seen.json"]


def test_the_seen_list_gives_up_and_leaves_no_temp_file(ws, held):
    changes._write(ws, {"seen": {"github": 1}, "logged": {"github": 1}, "since": None})
    held["left"] = 10**9
    with pytest.raises(PermissionError):
        changes._write(ws, {"seen": {"github": 2}, "logged": {"github": 2}, "since": None})
    assert _seen(ws)["seen"] == {"github": 1}
    assert [f.name for f in (ws / changes.SEEN).parent.iterdir()] == ["seen.json"]
