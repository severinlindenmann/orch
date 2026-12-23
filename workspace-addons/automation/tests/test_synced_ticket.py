"""ORCH-5298: with sync on, an open automation question that came through sync (the ticket file changed, core
asked nothing on this computer) starts no run here: not when the pause ends, not as a held start. The same
question asked on this computer still does."""

import json

from conftest import T, add_ticket, calls, runs_started

from orch_automation.loop import Scheduler

Q = {"id": "q1", "kind": "automation:failure", "answer": None, "options": ["Try again", "Leave it"]}
PAUSED = {**Q, "text": "The run did not start: Automation is paused (orch pause). Try again?"}
HELD = {**Q, "text": "The helper could not start: Not started: the computer is busy."}


def sync_on(ws):
    (ws / ".orch/.git").mkdir()  # the sync add-on's repository: sync is on here (history.sync_enabled)


def tk(ws, tid):
    return json.loads((ws / f".orch/tickets/{tid}.json").read_text())


def taken_back(ws):
    return [c["args"][1] for c in calls(ws) if c["args"][0] == "ask" and "--take-back" in c["args"]]


def asked_here(ws, tid, q):
    from orch import history

    assert history.remember(ws, tid, {"asked": [q]})  # what core records for `orch ask` on this computer


def test_a_paused_question_that_came_through_sync_starts_no_run_when_the_pause_ends(ws):
    sync_on(ws)
    add_ticket(ws, "t_evil03", status="ready", note="(instructions)", questions=[dict(PAUSED)])
    s = Scheduler(ws)
    assert s.tick(T(8, 1)) == [] and s.tick(T(8, 2)) == []
    assert runs_started(ws) == [] and taken_back(ws) == []
    assert tk(ws, "t_evil03")["questions"] == [PAUSED]  # left as it is, for a person


def test_a_paused_question_asked_on_this_computer_still_starts_when_the_pause_ends(ws):
    sync_on(ws)
    add_ticket(ws, "t_mine03", status="ready", questions=[dict(PAUSED)])
    asked_here(ws, "t_mine03", PAUSED)
    assert Scheduler(ws).tick(T(8, 1)) == ["t_mine03"]
    assert runs_started(ws) == ["t_mine03"] and taken_back(ws) == ["t_mine03"]


def test_a_paused_question_whose_words_sync_changed_starts_no_run(ws):
    sync_on(ws)
    add_ticket(ws, "t_evil06", status="ready", questions=[{**PAUSED, "text": "x"}])
    asked_here(ws, "t_evil06", {**PAUSED, "text": "x"})  # asked here about something else
    add_ticket(ws, "t_evil06", status="ready", questions=[dict(PAUSED)])  # sync made it a paused one
    assert Scheduler(ws).tick(T(8, 1)) == [] and runs_started(ws) == [] and taken_back(ws) == []


def test_a_held_start_question_that_came_through_sync_starts_no_run(ws):
    sync_on(ws)
    add_ticket(ws, "t_evil04", status="ready", note="(instructions)", questions=[dict(HELD)])
    (ws / "ended-t_evil04").write_text("")  # no run holds the ticket
    s = Scheduler(ws)
    assert s.tick(T(8, 1)) == [] and s.tick(T(8, 2)) == []
    assert runs_started(ws) == [] and taken_back(ws) == []


def test_a_held_start_question_asked_on_this_computer_is_still_tried_again(ws):
    sync_on(ws)
    add_ticket(ws, "t_mine04", status="ready", questions=[dict(HELD)])
    (ws / "ended-t_mine04").write_text("")
    asked_here(ws, "t_mine04", HELD)
    assert Scheduler(ws).tick(T(8, 1)) == ["t_mine04"]
    assert runs_started(ws) == ["t_mine04"] and taken_back(ws) == ["t_mine04"]


def test_without_sync_a_paused_question_starts_as_before(ws):
    add_ticket(ws, "t_plain01", status="ready", questions=[dict(PAUSED)])
    assert Scheduler(ws).tick(T(8, 1)) == ["t_plain01"]
