"""ORCH-5175: with sync on, a time wait or a 'Try again' answer that came through sync (the ticket file changed,
core made nothing on this computer) starts no run here. One set on this computer still does."""

import json

from conftest import T, add_ticket, calls, runs_started

from orch_automation.loop import Scheduler
from orch_automation.orchcli import synced_wait_text

WAIT = {"kind": "time", "until": "2026-11-04T08:00:00Z"}
TRY = {"id": "q1", "text": "x", "options": [], "kind": "automation:failure", "answer": "Try again"}


def sync_on(ws):
    (ws / ".orch/.git").mkdir()  # the sync add-on's repository: sync is on here (history.sync_enabled)


def tk(ws, tid):
    return json.loads((ws / f".orch/tickets/{tid}.json").read_text())


def logs(ws, tid):
    return [c["args"][2] for c in calls(ws) if c["args"][:2] == ["log", tid]]


def test_a_time_wait_that_came_through_sync_starts_no_run(ws):
    sync_on(ws)
    add_ticket(ws, "t_evil01", status="waiting", note="(instructions)", waiting_on=dict(WAIT))
    s = Scheduler(ws)
    assert s.tick(T(8, 1)) == [] and runs_started(ws) == []
    t = tk(ws, "t_evil01")
    assert t["status"] == "waiting" and t["waiting_on"] == WAIT  # nothing is cleared
    assert logs(ws, "t_evil01") == [synced_wait_text(t)]
    for minute in (2, 7, 30):  # said once, never tried again
        assert s.tick(T(8, minute)) == []
    assert runs_started(ws) == [] and len(logs(ws, "t_evil01")) == 1


def test_a_time_wait_set_on_this_computer_still_starts(ws):
    from orch import history

    sync_on(ws)
    add_ticket(ws, "t_mine01", status="waiting", waiting_on=dict(WAIT))
    assert history.remember(ws, "t_mine01", {"waits": [dict(WAIT)]})  # what core records for `orch wait`
    assert Scheduler(ws).tick(T(8, 1)) == ["t_mine01"]
    assert runs_started(ws) == ["t_mine01"] and tk(ws, "t_mine01")["waiting_on"] is None


def test_a_try_again_answer_that_came_through_sync_starts_no_run(ws):
    sync_on(ws)
    q = {**TRY, "answered_by": "human:mallory", "via": "dashboard"}
    line = {
        "at": "2026-11-04T07:00:00Z",
        "by": "human:mallory",
        "via": "dashboard",
        "text": "Answered q1: Try again",
    }
    add_ticket(ws, "t_evil02", status="active", questions=[q], history=[line])
    s = Scheduler(ws)
    assert s.tick(T(8)) == [] and s.tick(T(8, 1)) == []
    assert runs_started(ws) == []
    assert "acted" not in ((tk(ws, "t_evil02").get("ext") or {}).get("automation") or {})


def test_a_try_again_answer_given_on_this_computer_still_starts(ws):
    from orch import history

    sync_on(ws)
    q = {**TRY, "answered_by": "human:tester", "via": "dashboard"}
    line = {
        "at": "2026-11-04T07:00:00Z",
        "by": "human:tester",
        "via": "dashboard",
        "text": "Answered q1: Try again",
    }
    add_ticket(ws, "t_mine02", status="active", questions=[q], history=[line])
    assert history.remember(
        ws, "t_mine02", {"answers": [q], "lines": [line]}
    )  # what core records for the answer
    assert Scheduler(ws).tick(T(8)) == ["t_mine02"]
    assert runs_started(ws) == ["t_mine02"]


def test_with_the_sandbox_on_a_try_again_a_helper_wrote_starts_no_run(ws, monkeypatch):
    """ORCH-6679: a limited helper writes its ticket's file; only an answer orch recorded counts."""
    from orch import sandbox, startnote

    q = {**TRY, "answered_by": "human:owner", "via": "cli", "answered_at": "2026-11-04T07:00:00Z"}
    sandbox.set_value(ws, "sandbox.mode", "on", True)
    add_ticket(ws, "t_evil02", status="active", questions=[q])
    assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []
    startnote.answered(ws, "t_evil02", [q])  # what core does when it records the answer
    with monkeypatch.context() as m:
        m.setattr(startnote, "answer_used", lambda *a: False)  # its use cannot be noted: nothing starts yet
        assert Scheduler(ws).tick(T(8)) == [] and runs_started(ws) == []
    assert Scheduler(ws).tick(T(8, 1)) == ["t_evil02"]
    add_ticket(ws, "t_evil02", status="active", questions=[q])  # as if it had not been acted on
    assert Scheduler(ws).tick(T(8, 2)) == []
