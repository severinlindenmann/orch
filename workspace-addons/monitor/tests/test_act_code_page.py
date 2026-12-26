"""The core writes UTF-8. Windows reads a child's output in the computer's code page (cp1252) unless the call
names an encoding: a refusal with "Á" (a byte cp1252 does not have) stopped the read, and Monitor took the
core's answer for a failed start. The stand-in decodes the way Windows does when no encoding is named."""

import subprocess

from orch_monitor import act


def test_the_answer_of_the_core_is_read_as_written(tmp_path, monkeypatch):
    said = "Refused: Zürich Ánna has no such ticket.\n"

    def windows_run(argv, **kw):
        text = said.encode("utf-8").decode(kw.get("encoding") or "cp1252", kw.get("errors") or "strict")
        return subprocess.CompletedProcess(argv, 2, text, "")

    monkeypatch.setattr(act.subprocess, "run", windows_run)
    assert act.orch_call(tmp_path, ["log", "ORCH-1", "--", "x"]) == (2, said)
