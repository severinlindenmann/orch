"""ORCH-6675: `orch start` on Windows never came back. Every wait of it has an end: the call of an add-on's
start (plain subprocess.run does not end it there, see procs.run_within), and the command as a whole, which
gives up with a plain message and notes where it waited."""

import json
import os
import subprocess
import sys
import textwrap

import pytest

from orch import procs, services, startguard


def test_on_windows_an_addon_start_goes_through_the_bounded_run(tmp_path, monkeypatch):
    seen = {}

    def run_within(argv, **kw):
        seen.update(kw)
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(procs, "run_within", run_within)
    monkeypatch.setattr(services, "WINDOWS", True)
    got = services._call(tmp_path, "dashboard", {"run": "x_addon"}, "start")
    assert got == {"error": "'dashboard start' did not answer within 120 seconds."}
    assert seen["timeout"] == services.START_LIMIT and seen["encoding"] == "utf-8"


def _stuck(tmp_path, as_json: bool) -> subprocess.CompletedProcess:
    code = textwrap.dedent(
        f"""
        import time
        from pathlib import Path
        from orch import startguard
        startguard.LIMIT = 1.0
        with startguard.armed(Path({str(tmp_path)!r}), as_json={as_json}):
            startguard.step("starting dashboard")
            time.sleep(60)
        """
    )
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=40, env={**os.environ}
    )


def test_a_start_that_hangs_gives_up_and_says_where(tmp_path):
    (tmp_path / ".orch").mkdir()
    r = _stuck(tmp_path, False)
    assert r.returncode == 2
    assert "orch start gave up: starting dashboard did not finish" in r.stderr
    assert "orch status" in r.stderr
    note = tmp_path / ".orch" / "run" / "start-stuck.log"
    assert "time.sleep" not in r.stderr and "<string>" in note.read_text(encoding="utf-8")


def test_the_give_up_of_a_json_start_is_json(tmp_path):
    r = _stuck(tmp_path, True)
    assert r.returncode == 2
    assert "starting dashboard" in json.loads(r.stdout)["error"]


def test_each_step_gets_its_own_time_and_the_end_stops_the_watch(tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(startguard, "LIMIT", 0.6)
    fired = []
    monkeypatch.setattr(startguard, "_give_up", lambda *a: fired.append(a))
    with startguard.armed(tmp_path, as_json=False):
        for name in ("a", "b", "c"):
            time.sleep(0.3)
            startguard.step(name)
    time.sleep(0.8)
    assert fired == []
    startguard.step("after the end")  # not armed: nothing to watch
    time.sleep(0.8)
    assert fired == []


def test_an_addon_already_started_is_listed_when_a_later_one_hangs(tmp_path, monkeypatch):
    (tmp_path / ".orch").mkdir()
    monkeypatch.setattr(services, "_services", lambda root: {"a": {}, "b": {}})
    monkeypatch.setattr(services, "_retire", lambda root: [])
    monkeypatch.setattr(services, "_files_digest", lambda m: None)

    def call(root, name, m, sub, launch=None, restart=False):
        if name == "a":
            return {"running": True, "pid": os.getpid()}
        raise KeyboardInterrupt  # stands for the process ending here

    monkeypatch.setattr(services, "_call", call)
    with pytest.raises(KeyboardInterrupt):
        services.start(tmp_path)
    assert [e["addon"] for e in services.running()] == ["a"]
