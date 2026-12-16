"""ORCH-4302: an epic whose own steps are finished only waits for its sub-tickets: its helper is On hold
(never Blocked), it gives no idle row on Review and the helper watcher never reminds or restarts it."""

import subprocess
import sys
import time

import pytest

from orch import runs, runwatch, stuck, tend, tickets


def _since(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


@pytest.fixture
def child():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    yield p.pid
    p.kill()
    p.wait()


def _idle_live(proj, tid, pid, idle_seconds=3 * 3600):
    rec = {
        "schema": "orch.run/1",
        "ticket": tid,
        "run": "r_epic1234",
        "by": "human:tester",
        "agent": "generic",
        "mode": "live",
        "pid": pid,
        "started_at": _since(idle_seconds + 60),
        "renewed_at": _since(idle_seconds + 60),
        "live": {"state": "idle", "since": _since(idle_seconds)},
    }
    runs._write(proj, rec)
    return rec


@pytest.fixture
def epic(proj, new_ticket, run):
    """An epic with one finished step of its own and two sub-tickets, one of them still open."""
    eid = new_ticket("Epic: tidy the servers")
    assert run("check", "add", eid, "Make the sub-tickets", "--by", "human:tester")[0] == 0
    assert run("check", "done", eid, "c1", "--note", "made", "--by", "human:tester")[0] == 0
    kids = [new_ticket("First server"), new_ticket("Second server")]
    for k in kids:
        tickets.set_parent(proj, k, eid, "human:tester")
    assert run("ticket", "status", kids[0], "done", "--by", "human:tester")[0] == 0
    assert run("ticket", "status", eid, "active", "--by", "human:tester")[0] == 0
    return eid, kids


def test_children_wait_names_the_count(proj, epic):
    eid, _ = epic
    w = tickets.children_wait(proj, tickets.load(proj, eid))
    assert w == {"kind": "tickets", "what": "its sub-tickets (1 of 2 done)", "ref": eid}


def test_no_children_wait_with_own_open_steps_or_all_children_closed(proj, epic, run):
    eid, kids = epic
    assert run("check", "add", eid, "One more step", "--by", "human:tester")[0] == 0
    assert tickets.children_wait(proj, tickets.load(proj, eid)) is None  # its own work is not finished
    assert run("check", "done", eid, "c2", "--note", "ok", "--by", "human:tester")[0] == 0
    assert run("ticket", "status", kids[1], "dropped", "--by", "human:tester")[0] == 0
    assert tickets.children_wait(proj, tickets.load(proj, eid)) is None  # nothing left open below it


def test_a_plain_ticket_without_children_has_no_children_wait(proj, new_ticket):
    tid = new_ticket()
    assert tickets.children_wait(proj, tickets.load(proj, tid)) is None


def test_idle_epic_helper_is_on_hold_not_blocked(proj, epic, child):
    eid, _ = epic
    rec = _idle_live(proj, eid, child)
    waits = runwatch.waiting_on(proj, rec, tickets.load(proj, eid), [])
    assert [w["kind"] for w in waits] == ["tickets"]
    assert runwatch.signal(rec, waits) == "waiting"
    st = runwatch.helper_state("waiting", waits, 3 * 3600)
    assert st["word"] == "On hold" and st["detail"] == "Waiting for its sub-tickets (1 of 2 done)"


def test_idle_epic_gives_no_blocked_row_on_review(proj, epic, child, new_ticket):
    eid, _ = epic
    other = new_ticket("A plain ticket")
    assert tickets.set_status(proj, other, "active", "human:tester")
    _idle_live(proj, eid, child)
    rec = _idle_live(proj, other, child)
    rec["run"] = "r_plain1234"
    runs._write(proj, rec)
    rows = stuck._idle_rows(proj, tickets.list_all(proj), time.time())
    assert [r["ticket"] for r in rows] == [other]  # the plain idle helper still shows; the epic does not


def test_helper_watcher_never_reminds_an_epic_that_waits(proj, epic, child, monkeypatch):
    eid, _ = epic
    _idle_live(proj, eid, child)
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    rows = [r for r in tend.plan(proj) if r["ticket"] == eid]
    assert all(r["action"] not in ("nudge", "restart") for r in rows)
    assert all(r.get("why") == "waiting" for r in rows if r["action"] == "end")
