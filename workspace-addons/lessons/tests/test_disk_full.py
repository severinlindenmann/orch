"""A full disk while an add-on's own command writes: the core's one plain sentence, never a traceback."""

import json
import os
import subprocess
import sys
from pathlib import Path

ADDON = Path(__file__).resolve().parents[1] / "src"
CORE = Path(__file__).resolve().parents[3] / "workspace" / "src"
# the program as `orch lessons ...` starts it (python -m orch_lessons), on a disk that takes no new file
FULL = """
import errno, os, runpy, sys
real = os.open
def full(path, flags, *a, **k):
    if flags & os.O_CREAT and "lessons" in os.fsdecode(path):
        raise OSError(errno.ENOSPC, "No space left on device", os.fsdecode(path))
    return real(path, flags, *a, **k)
os.open = full
from orch import hider, phone_results
phone_results.value_hider = lambda root: hider.Hider({})  # no key store in a test workspace (as in conftest)
sys.argv = ["orch lessons", *sys.argv[1:]]
runpy.run_module("orch_lessons", run_name="__main__", alter_sys=True)
"""


def _add(ws, *more):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ADDON), str(CORE)]), "ORCH_ROOT": str(ws)}
    cmd = [sys.executable, "-c", FULL, "add", "Ask before a rename", "--by", "agent:t", *more]
    return subprocess.run(
        cmd, cwd=ws, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False
    )


def test_a_full_disk_is_one_sentence(ws):
    r = _add(ws)
    assert (r.returncode, r.stdout) == (2, ""), r.stderr
    assert r.stderr.startswith("Refused: The disk is full, so orch could not save this. Free some disk space")
    assert "Traceback" not in r.stderr


def test_a_full_disk_answers_json_too(ws):
    r = _add(ws, "--json")
    assert r.returncode == 2, r.stderr
    assert json.loads(r.stdout)["error"].startswith("The disk is full")
