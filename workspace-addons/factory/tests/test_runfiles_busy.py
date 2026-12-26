"""On Windows a reader that has a run file open makes the rename over it fail for a moment (PermissionError);
the dashboard reads these records all the time. The write goes through the core's replace, which waits for the
reader (orch.procs.replace), instead of failing the start or stop that wrote the record. This add-on's own test
environment has no core, so a stand-in takes its place here."""

import json
import os
import sys
import types

from orch_factory import runfiles


def test_run_file_is_replaced_the_way_the_core_does(tmp_path, monkeypatch):
    seen = []

    def replace(src, dst):
        seen.append(os.path.basename(str(dst)))
        os.replace(src, dst)

    core, procs = types.ModuleType("orch"), types.ModuleType("orch.procs")
    procs.replace, core.procs = replace, procs
    monkeypatch.setitem(sys.modules, "orch", core)
    monkeypatch.setitem(sys.modules, "orch.procs", procs)
    d = tmp_path / "run"
    d.mkdir()
    runfiles.write_json(d / "pid.json", {"pid": 7})
    assert seen == ["pid.json"]
    assert json.loads((d / "pid.json").read_text(encoding="utf-8")) == {"pid": 7}
    assert [f.name for f in d.iterdir()] == ["pid.json"]
