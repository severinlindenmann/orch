"""The core writes UTF-8. Windows reads a child's output in the computer's code page (cp1252) unless the call
names an encoding: the reason the core gave for not making a Merge card came back garbled, and "Á" (a byte
cp1252 does not have) stopped the read. The stand-in decodes the way Windows does when no encoding is named."""

import subprocess

import pytest

from orch_pull_requests import runner
from orch_pull_requests.store import Refused


def test_the_reason_of_the_core_is_read_as_written(tmp_path, monkeypatch):
    said = "Refused: Zürich Ánna is closed.\n"

    def windows_run(argv, **kw):
        text = said.encode("utf-8").decode(kw.get("encoding") or "cp1252", kw.get("errors") or "strict")
        return subprocess.CompletedProcess(argv, 2, "", text)

    monkeypatch.setattr(subprocess, "run", windows_run)
    with pytest.raises(Refused, match="orch ask said: Zürich Ánna is closed;"):
        runner._ask_installed(tmp_path, ["ask", "ORCH-1", "--merge"])
