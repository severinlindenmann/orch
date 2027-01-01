"""ORCH-6868: a helper run that a restart of the computer cut goes on by itself, also on a repeat and on a
ticket whose tasks were not written yet; never twice for one run, never one a person stopped."""

import json
import os
import time

import pytest
from test_gone_helper import _age, _dead_pid, _plant, _since, _started

from orch import boot, dispatcher, restartcut, runs, runs_live, runs_start, startnote, tend, tickets


@pytest.fixture
def started(monkeypatch):
    calls = []

    def fake(root, tid, by, **kw):
        calls.append((tid, kw))
        return {"run": "r_auto00001", "mode": "oneshot", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


@pytest.fixture
def restarted(monkeypatch):
    """The computer started 5 minutes ago (the planted runs began 10 minutes ago)."""
    monkeypatch.setattr(boot, "boot_time", lambda: int(time.time()) - 300)


def _cut(proj, run, new_ticket, tasks=2, **rec):
    tid = _started(proj, run, new_ticket, pid=_dead_pid(), tasks=tasks)
    runs._write(proj, {**runs.read(proj, tid), "host": runs.host(), **rec})
    _age(proj, tid, 120)
    return tid


def _passes(proj, tid):
    """The pass that makes it To do, then the one that continues it."""
    tend.wakes(proj)
    assert tickets.load(proj, tid)["status"] == "ready"
    _age(proj, tid, 120)
    return tend.wakes(proj)["actions"]


def _waiting(proj, tid):
    return [i["text"] for i in runs.undelivered(proj, tid)]


def test_a_cut_run_goes_on_and_is_told_to_look_first(proj, run, new_ticket, started, restarted):
    tid = _cut(proj, run, new_ticket)
    (row,) = _passes(proj, tid)
    assert row["action"] == "continue" and row["text"].startswith(
        "Started again after the computer restarted"
    )
    assert started == [(tid, {"mode": "oneshot"})]
    _age(proj, tid, 120)
    state = tend.read_state(proj)
    assert tend.restart_cut(proj, tickets.load(proj, tid), state, time.time()) is None  # once per run


def test_whoever_starts_it_the_helper_is_told_once(proj, run, new_ticket, restarted, monkeypatch):
    """A repeat that is due, the dispatcher or a person may start it before the watcher does."""
    tid = _cut(proj, run, new_ticket)
    seen = []

    def stop_here(*a, **k):
        seen.append(_waiting(proj, tid))
        raise RuntimeError("far enough")

    monkeypatch.setattr("orch.health.soon", stop_here)
    for _ in range(2):  # the first start did not work: the line still waits, no second one
        with pytest.raises(RuntimeError):
            runs.start(proj, tid, "human:tester")
    (text,) = seen[1]
    assert seen[0] == [text] and "The computer restarted" in text and "a second time" in text


def test_a_session_that_only_stood_open_and_a_repeat_switched_off_stay(proj, run, new_ticket, restarted):
    done = _cut(proj, run, new_ticket, tasks=0, mode="live", live={"state": "idle"})
    now = time.time()
    assert restartcut.find(proj, done)["idle"] is True
    assert tend.restart_cut(proj, tickets.load(proj, done), {}, now) is None
    open_ = _cut(proj, run, new_ticket, mode="live", live={"state": "idle"})
    assert tend.restart_cut(proj, tickets.load(proj, open_), {}, now)
    off = _cut(proj, run, new_ticket)
    _plant(proj, off, ext={"automation": {"recurring": True, "cron": "0 6 * * 1", "paused": True}})
    assert tend.restart_cut(proj, tickets.load(proj, off), {}, now) is None


def test_a_run_killed_without_a_restart_follows_the_old_rule(proj, run, new_ticket, started):
    tid = _cut(proj, run, new_ticket)
    (row,) = _passes(proj, tid)
    assert row["text"].startswith("Continued it once by itself")
    assert restartcut.tell(proj, tid) is False and _waiting(proj, tid) == []


def test_a_ticket_without_tasks_and_a_repeat_go_on_too(proj, run, new_ticket, started, restarted):
    early = _cut(proj, run, new_ticket, tasks=0)
    _passes(proj, early)
    repeat = _cut(proj, run, new_ticket)
    _plant(proj, repeat, ext={"automation": {"recurring": True, "cron": "0 6 * * 1"}}, owner="Dana")
    _age(proj, repeat, 120)
    _passes(proj, repeat)
    assert [tid for tid, _ in started] == [early, repeat]
    # without a restart neither would
    assert dispatcher.why_not(proj, tickets.load(proj, repeat), set()) is not None


def test_an_earlier_continue_does_not_use_it_up(proj, run, new_ticket, started, restarted):
    tid = _cut(proj, run, new_ticket)
    tend._write_state(proj, {f"gone:{tid}": {"done": 0, "at": _since(900)}})
    _passes(proj, tid)
    assert [t for t, _ in started] == [tid]


def test_a_second_cut_soon_after_is_left_unless_a_task_was_finished(proj, run, new_ticket, restarted):
    tid = _cut(proj, run, new_ticket)
    t, now = tickets.load(proj, tid), time.time()
    before = {f"cut:{tid}": {"run": "r_before", "done": 0, "at": _since(3600)}}
    assert tend.restart_cut(proj, t, before, now) is None
    week = {f"cut:{tid}": {"run": "r_before", "done": 0, "at": _since(7 * 86400)}}
    assert tend.restart_cut(proj, t, week, now)["run"] == "r_test1234"
    # and not by the older rule either: this work may be what brings the computer down
    assert tend.continues(proj, t, before, now) is False and tend.continues(proj, t, week, now) is True
    t["checklist"][0]["done"] = True
    assert tend.restart_cut(proj, t, before, now)["run"] == "r_test1234"


def test_not_after_a_persons_stop_a_question_or_a_day(proj, run, new_ticket, started, restarted):
    stopped = _cut(proj, run, new_ticket, stop_requested=_since(400))
    runs_live._write_held(proj, stopped, [], stopped=True)
    asked = _cut(proj, run, new_ticket)
    _plant(proj, asked, questions=[{"id": "q1", "text": "Which?", "options": ["a", "b"], "answer": None}])
    _age(proj, asked, 120)
    old = _cut(proj, run, new_ticket, started_at=_since(90000), renewed_at=_since(90000))
    assert restartcut.find(proj, old) is None
    after = _cut(proj, run, new_ticket, started_at=_since(60), renewed_at=_since(60))
    assert restartcut.find(proj, after) is None  # it began after the restart
    tend.wakes(proj)
    for tid in (stopped, asked):
        _age(proj, tid, 120)
    tend.wakes(proj)
    assert not {stopped, asked} & {t for t, _ in started}


def test_an_orderly_shutdown_leaves_a_note(proj, run, new_ticket, started, monkeypatch):
    """The computer ends every program with a signal: the wrapper gives the claim back, no record is left."""
    tid = _started(proj, run, new_ticket, tasks=0)
    monkeypatch.setattr(runs, "_terminating", False)  # before: term_release sets it for good
    runs_start.term_release(proj, tid, "r_test1234", {})
    assert runs.read(proj, tid) is None
    note = restartcut._path(proj, tid)
    assert json.loads(note.read_text())["run"] == "r_test1234"
    assert restartcut.find(proj, tid) is None  # the computer has not started again since
    monkeypatch.setattr(boot, "boot_time", lambda: int(time.time()) + 60)
    later = time.time() + 120
    assert restartcut.find(proj, tid, later)["run"] == "r_test1234"
    tend.wakes(proj, now=later)
    tend.wakes(proj, now=later + 120)
    assert [t for t, _ in started] == [tid]
    runs.claim(proj, tid, "human:tester", "generic", "oneshot", pid=os.getpid())
    assert not note.exists()  # a new run began


def test_in_the_sandbox_only_a_run_orch_noted_counts(proj, run, new_ticket, restarted, monkeypatch):
    """A helper can write the record and the note of any ticket: neither starts one by itself."""
    monkeypatch.setattr(startnote, "counts", lambda root: True)
    forged = _cut(proj, run, new_ticket)
    assert restartcut.find(proj, forged) is None
    real = _cut(proj, run, new_ticket)
    noted = {"run": "r_test1234", "at": time.time() - 600, "mode": "live"}
    startnote._change(proj, real, run=noted)
    assert restartcut.find(proj, real)["mode"] == "live"  # not the mode in the file
    startnote._change(proj, real, run={**noted, "at": time.time() - 60})
    assert restartcut.find(proj, real) is None  # it began after the restart, whatever the file says


def test_in_the_sandbox_a_run_that_ended_is_never_cut(proj, run, new_ticket, restarted, monkeypatch):
    monkeypatch.setattr(startnote, "counts", lambda root: True)
    tid = _cut(proj, run, new_ticket)
    rec = runs.read(proj, tid)
    startnote._change(proj, tid, run={"run": rec["run"], "at": time.time() - 600, "mode": "oneshot"})
    assert restartcut.find(proj, tid)
    runs.release(proj, tid, rec["run"])
    runs._write(proj, rec)  # a helper puts the old record back
    assert restartcut.find(proj, tid) is None
    startnote._change(proj, tid, run={"run": rec["run"], "at": time.time() - 600, "mode": "oneshot"})
    runs._delete(proj, tid)  # it took its record away first: the end is noted all the same
    runs.release(proj, tid, rec["run"])
    runs._write(proj, rec)
    assert restartcut.find(proj, tid) is None


@pytest.mark.parametrize("record", ["gone", "another run"])
def test_in_the_sandbox_a_stop_holds_whatever_the_record_says(
    proj, run, new_ticket, restarted, monkeypatch, record
):
    monkeypatch.setattr(startnote, "counts", lambda root: True)
    monkeypatch.setattr(runs_live, "_close", lambda *a, **k: None)
    monkeypatch.setattr(runs_live, "start_waiting", lambda *a, **k: [])
    tid = _cut(proj, run, new_ticket)
    rec = runs.read(proj, tid)
    startnote._change(proj, tid, run={"run": rec["run"], "at": time.time() - 600, "mode": "oneshot"})
    if record == "gone":
        runs._delete(proj, tid)
    else:
        runs._write(proj, {**rec, "run": "r_forged001"})
    runs_live.stop(proj, tid, hold=True)
    runs._write(proj, rec)
    assert restartcut.find(proj, tid) is None
    # the phone's Stop names the run: that one only, never another
    startnote._change(proj, tid, run={"run": rec["run"], "at": time.time() - 600, "mode": "oneshot"})
    for named, cut in (("r_other0001", True), (rec["run"], False)):
        if record == "gone":
            runs._delete(proj, tid)
        else:
            runs._write(proj, {**rec, "run": "r_forged001"})
        assert runs_live.stop(proj, tid, hold=True, run=named) is False
        runs._write(proj, rec)
        assert (restartcut.find(proj, tid) is not None) is cut
    # the record and the Stop both name a forged run: the Stop goes on, and the real run is over
    startnote._change(proj, tid, run={"run": rec["run"], "at": time.time() - 600, "mode": "oneshot"})
    runs._write(proj, {**rec, "run": "r_forged001"})
    assert runs_live.stop(proj, tid, hold=True, run="r_forged001") is True
    runs._write(proj, rec)
    assert restartcut.find(proj, tid) is None


def test_a_stop_and_a_normal_end_leave_no_note(proj, run, new_ticket):
    tid = _started(proj, run, new_ticket)
    runs._write(proj, {**runs.read(proj, tid), "stop_requested": _since(1)})
    runs.release(proj, tid, "r_test1234", signalled=True)
    assert not restartcut._path(proj, tid).exists()
    other = _started(proj, run, new_ticket)
    runs.release(proj, other, "r_test1234")
    assert not restartcut._path(proj, other).exists()


def test_the_real_boot_values_can_be_read():
    import importlib
    import sys

    real = importlib.reload(boot)
    if sys.platform == "win32":
        assert real.boot_id() is None and real.boot_time() is None
    elif sys.platform == "darwin" or os.path.exists("/proc/stat"):
        assert real.boot_id() == real.boot_id() and 0 < real.boot_time() <= time.time() + 5
