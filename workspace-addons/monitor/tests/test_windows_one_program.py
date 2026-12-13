"""ORCH-3991: on Windows a stop ends one program at a time, never its whole tree unchecked."""

import os

from orch_monitor import act
from orch_monitor.sample import Proc

T0 = 2_000_000_000.0
UID = os.getuid() if hasattr(os, "getuid") else None


def P(pid, ppid, name, age=1000.0, rss=1024.0):
    return Proc(pid, ppid, UID, rss, 5.0, age, name, name)


def test_windows_refused_polite_stop_is_forced_after_the_wait(monkeypatch):
    """ORCH-3991: taskkill without /F fails for windowless programs; the stop still counts as asked, so the force
    follows. The force ends one program, never its tree (children are stopped one by one, each checked)."""
    sent = []
    monkeypatch.setattr(act, "WINDOWS", True)
    monkeypatch.setattr(act, "_send", lambda pid, force: sent.append((pid, force)) or force)
    monkeypatch.setattr(act, "_still_same", lambda pid, start: True)
    table = [P(500, 1, "node"), P(501, 500, "node")]
    done = act.stop_programs([{"pid": 500, "start": T0 - 1000, "name": "node", "memory_gb": 1.0}], table, set(), T0)
    assert sorted(d["pid"] for d in done if d["ok"]) == [500, 501]
    st = {"pending_stops": {f"{d['pid']}:{d['start']}": {**d, "force_at": T0 + act.GRACE_S} for d in done}}
    forced = act.force_pending(st, T0 + act.GRACE_S + 1)
    assert sorted(f["pid"] for f in forced if f["forced"]) == [500, 501]
    assert act._taskkill_args("taskkill.exe", 500, True) == ["taskkill.exe", "/PID", "500", "/F"]
    assert act._taskkill_args("taskkill.exe", 500, False) == ["taskkill.exe", "/PID", "500"]
    monkeypatch.setattr(act, "WINDOWS", False)  # elsewhere a refused signal stays a failure
    again = act.stop_programs([{"pid": 500, "start": T0 - 1000, "name": "node"}], table, set(), T0)
    assert again and not any(d["ok"] for d in again)
