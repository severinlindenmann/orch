"""ORCH-6422: a process that is ended while it holds a key store lock leaves the lock file. The next one takes
it over at once; before, it was broken only after 30 s while every caller gave up after 10 s."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from orch import home
from orch.errors import Refused

HOLD = """
import sys, time
from pathlib import Path
from orch import home
with home._file_lock(Path(sys.argv[1]), "keys.lock"):
    print("held", flush=True)
    time.sleep(60)
"""


def _holder(d):
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(d)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    return p


def test_the_lock_of_an_ended_process_is_taken_over_at_once(tmp_path):
    p = _holder(tmp_path)
    p.kill()
    p.wait()
    assert (tmp_path / "keys.lock").exists(), "the ended process left its lock"
    began = time.monotonic()
    with home._file_lock(tmp_path, "keys.lock"):
        pass
    assert time.monotonic() - began < 5
    assert os.listdir(tmp_path) == []


def test_the_lock_of_a_running_process_is_left_alone(tmp_path, monkeypatch):
    p = _holder(tmp_path)
    try:
        now = [time.monotonic()]
        monkeypatch.setattr(home.time, "monotonic", lambda: now.__setitem__(0, now[0] + 1) or now[0])
        with pytest.raises(Refused, match="key store is busy"), home._file_lock(tmp_path, "keys.lock"):
            pass
        assert (tmp_path / "keys.lock").exists()
    finally:
        p.kill()
        p.wait()
