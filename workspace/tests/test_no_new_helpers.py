"""orch starts no helper by itself while a check before a merge runs on this computer (ORCH-6597)."""

import subprocess
import sys
import time

import pytest

from orch import runs_live

WORDS = "the computer is busy (a check before a merge runs on it)"


@pytest.fixture(autouse=True)
def calm(monkeypatch):
    monkeypatch.setattr(runs_live, "_load", lambda: (0.1, 8))
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)


def test_it_holds_orchs_own_starts_and_no_persons():
    assert runs_live.busy_words(own=True) is None
    with runs_live.no_new_helpers():
        assert runs_live.busy_words(own=True) == WORDS
        assert runs_live.busy_words(own=False) is None
    assert runs_live.busy_words(own=True) is None


def test_it_ends_with_the_process_that_held_it():
    code = (
        "import pathlib, sys, time\n"
        "from orch import runs_live\n"
        "runs_live._check_lock = lambda: pathlib.Path(sys.argv[1])\n"  # this test's home, never the real one
        "with runs_live.no_new_helpers():\n"
        "    print('held', flush=True)\n"
        "    time.sleep(60)\n"
    )
    p = subprocess.Popen(
        [sys.executable, "-c", code, str(runs_live._check_lock())], stdout=subprocess.PIPE, text=True
    )
    try:
        assert p.stdout.readline().strip() == "held"
        assert runs_live.busy_words(own=True) == WORDS
    finally:
        p.kill()
        p.wait()
        p.stdout.close()
    # On Windows a venv's python.exe starts the real one: that one, the lock's holder, ends a moment after the kill.
    end = time.monotonic() + 10
    while runs_live.busy_words(own=True) is not None and time.monotonic() < end:
        time.sleep(0.05)
    assert runs_live.busy_words(own=True) is None


def test_a_lock_that_cannot_be_made_stops_nobody(monkeypatch, tmp_path):
    (tmp_path / "file").write_text("x")
    monkeypatch.setattr(runs_live, "_check_lock", lambda: tmp_path / "file" / "lock")
    with runs_live.no_new_helpers():
        assert runs_live.busy_words(own=True) is None
