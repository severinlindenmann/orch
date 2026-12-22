"""ORCH-4860: a helper killed together with its wrapper (a restart, kill -9) leaves a run record that nobody
removes: on 22 Dec `orch run list` showed runs that had ended up to 31 days earlier. `orch run tend` takes it
away a day after it was last seen."""

import os
import time

import pytest

from orch import holders, runs, runwatch, tend, tickets

H = 3600
GONE = 424242


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """The killed helper's pid never runs, no process table, and the pass does nothing else."""
    real = runs._running
    monkeypatch.setattr(runs, "_running", lambda pid, st: False if pid == GONE else real(pid, st))
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    monkeypatch.setattr(tend, "plan", lambda root, now=None: [])


def _iso(hours_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hours_ago * H))


def _run(proj, tid, hours_ago, pid=GONE, **fields):
    """A claimed run with its files, its record hours_ago old."""
    rec = runs.claim(proj, tid, "agent:t", "generic", mode="live", pid=pid)
    rec.update(started_at=_iso(hours_ago), renewed_at=_iso(hours_ago), **fields)
    runs._write(proj, rec)
    files = [runs.run_dir(proj) / f"{kind}-{rec['run']}.json" for kind in ("hooks", "env", "mcp")]
    for f in files:
        f.write_text("{}", encoding="utf-8")
    return rec, files


def _listed(proj):
    return {r["ticket"]: r["signal"] for r in runwatch.list_runs(proj)}


def test_a_run_dead_for_two_days_is_gone_after_one_pass(proj, new_ticket):
    tid = new_ticket()
    _, files = _run(proj, tid, 48)
    assert _listed(proj) == {tid: "ended"} and tickets.load(proj, tid)["status"] == "active"
    res = tend.run(proj)
    assert [(a["ticket"], a["action"]) for a in res["actions"]] == [(tid, "clear")]
    assert "ended more than a day ago" in tend.text(res)
    assert _listed(proj) == {} and runs.read(proj, tid) is None
    assert not any(f.exists() for f in files)
    t = tickets.load(proj, tid)
    assert t["status"] == "ready"
    assert [h["text"] for h in t["history"]].count(tickets.STOPPED_TEXT) == 1
    assert tend.run(proj)["actions"] == []


def test_a_run_dead_for_an_hour_is_still_listed_as_ended(proj, new_ticket):
    tid = new_ticket()
    _, files = _run(proj, tid, 1)
    assert tend.run(proj)["actions"] == []
    assert _listed(proj) == {tid: "ended"} and all(f.exists() for f in files)


def test_the_time_it_was_last_seen_counts_not_the_start(proj, new_ticket):
    tid = new_ticket()
    _run(proj, tid, 48, live={"state": "working", "since": _iso(2)})
    assert tend.run(proj)["actions"] == []
    assert _listed(proj) == {tid: "ended"}


def test_an_alive_run_and_another_computers_record_are_untouched(proj, new_ticket):
    alive, other = new_ticket("Alive"), new_ticket("Other computer")
    _, files = _run(proj, alive, 48, pid=os.getpid())
    _run(proj, other, 48, host="another-mac")
    assert tend.run(proj)["actions"] == []
    assert runs.read(proj, alive) and runs.read(proj, other) and all(f.exists() for f in files)
    assert tickets.load(proj, alive)["status"] == "active"


def test_input_and_a_place_in_line_stay_queued(proj, new_ticket):
    tid = new_ticket()
    _run(proj, tid, 48)
    runs.pending_add(proj, tid, "human:tester", "text", "and the footer too")
    runs.pending_add(proj, tid, "agent:t", "event", "Start the work.", via="slots")
    before = runs.undelivered(proj, tid)
    assert runs.clear_dead(proj, tid, tend.BY)
    assert len(before) == 2 and runs.undelivered(proj, tid) == before
    assert tickets.load(proj, tid)["status"] == "ready"


def test_a_ticket_someone_else_works_on_now_stays_working(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _run(proj, tid, 48)
    monkeypatch.setattr(holders, "working", lambda root, t, now=None: True)
    assert runs.clear_dead(proj, tid, tend.BY)
    assert runs.read(proj, tid) is None and tickets.load(proj, tid)["status"] == "active"


def test_the_tickets_own_record_of_the_run_ends_when_it_was_last_seen(proj, new_ticket):
    tid = new_ticket()
    rec, _ = _run(proj, tid, 48)
    start, last = _iso(49), rec["renewed_at"]
    entry = {"id": rec["run"], "agent": "generic", "started": start, "ended": None}
    tickets.apply_op(proj, tid, lambda t: t.update(runs=[entry]), by="agent:t")
    assert runs.clear_dead(proj, tid, tend.BY)
    r = tickets.load(proj, tid)["runs"][0]
    assert r["ended"] == last and r["minutes"] <= 60
