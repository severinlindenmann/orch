"""The core writes UTF-8. Windows reads a child's output in the computer's code page (cp1252) unless the call
names an encoding: "Zürich" came back garbled and "Á" (a byte cp1252 does not have) stopped the read. The
stand-in decodes the way Windows does when no encoding is named."""

import json
import subprocess

from orch_insights import actions, checkup_core

SAID = json.dumps({"title": "Zürich Ánna"}, ensure_ascii=False)


def windows_run(argv, **kw):
    text = SAID.encode("utf-8").decode(kw.get("encoding") or "cp1252", kw.get("errors") or "strict")
    return subprocess.CompletedProcess(argv, 0, text, "")


def test_the_checkup_reads_the_core_as_written(tmp_path, monkeypatch):
    monkeypatch.setattr(checkup_core.subprocess, "run", windows_run)
    assert checkup_core.orchcall(tmp_path, "ticket", "show", "ORCH-1") == {"title": "Zürich Ánna"}


def test_a_click_reads_the_core_as_written(tmp_path, monkeypatch):
    monkeypatch.setattr(actions, "_run", windows_run)
    assert actions.orch(tmp_path, "orch", ["ticket", "show", "ORCH-1", "--json"]) == (0, SAID, "")
