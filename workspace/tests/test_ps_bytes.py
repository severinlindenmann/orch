"""A process list with bytes that are not UTF-8 (any program's arguments may hold them) is still read."""

import os
import subprocess
import sys

import pytest

from orch import doctorpass, holders, runs, runs_live, runwatch

pytestmark = pytest.mark.skipif(os.name == "nt", reason="ps is not used on Windows")


@pytest.fixture
def ps_prints(monkeypatch):
    """Every `ps` call prints the given bytes instead, so the real decoding runs."""

    def set_output(data: bytes):
        class Fake(subprocess.Popen):
            def __init__(self, args, *a, **kw):
                if os.path.basename(args[0]) == "ps":
                    args = [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({data!r})"]
                super().__init__(args, *a, **kw)

        monkeypatch.setattr(subprocess, "Popen", Fake)
        monkeypatch.setattr(runs, "_Popen", Fake)

    return set_output


def test_run_watch_rows(ps_prints):
    ps_prints(b"7 1 00:05 tool \xff\n8 7 00:01 sleep 30\n")
    assert runwatch._ps_rows() == [(7, 1, 5, "tool \ufffd"), (8, 7, 1, "sleep 30")]


def test_program_names(ps_prints):
    ps_prints(b"7 1 to\xffl\n")
    assert runs._ps_names() == {7: (1, "to\ufffdl")}


def test_holder_table(ps_prints):
    ps_prints(b"7 1 to\xffl\n")
    assert holders._table() == {7: (1, "to\ufffdl")}


def test_doctor_processes(ps_prints, tmp_path):
    ps_prints(b"7 1 tool \xff\n")
    assert doctorpass.Probes.procs(_NoSim()) == ["tool \ufffd"]


def test_live_processes(ps_prints):
    ps_prints(b"1.5 tool \xff\n")
    assert runs_live._processes() == [(1.5, "tool \ufffd")]


class _NoSim:
    def _has(self, key):
        return False
