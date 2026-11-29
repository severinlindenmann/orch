"""ORCH-2502: after `orch resume` the loop asks core for every start that became due, and core lets only a few
helpers work at once (workspace.auto_max; none on a busy computer). The rest waits in core's line: the loop
takes "waits in line" as taken (no failure question, the wake is not asked again every pass), and it never
starts a helper on a Backlog ticket nobody asked it to start."""

import json

from conftest import T, add_ticket, runs_started

from orch_automation.loop import Scheduler


def tk(ws, tid):
    return json.loads((ws / f".orch/tickets/{tid}.json").read_text())


def test_resume_with_20_due_tickets_asks_once_each_and_core_holds_the_rest_in_line(ws):
    tids = [f"t_due{i:05d}" for i in range(20)]
    for tid in tids:
        add_ticket(ws, tid, status="waiting", waiting_on={"kind": "time", "until": "2026-11-04T07:00:00Z"})
    for tid in tids[2:]:  # core: 2 helpers at once, the other 18 starts wait in line (Busy, pending)
        (ws / f"busy-{tid}").write_text("")
    paused = ws / ".orch" / "run" / "paused.json"
    paused.parent.mkdir(parents=True, exist_ok=True)
    paused.write_text("{}")
    s = Scheduler(ws)
    assert s.tick(T(8)) == [] and runs_started(ws) == []  # paused: nothing due is used up
    paused.unlink()  # orch resume
    assert sorted(s.tick(T(8, 1))) == tids[:2]  # at most the cap start
    assert sorted(runs_started(ws)) == tids  # one ask each
    for tid in tids:
        t = tk(ws, tid)
        assert t["waiting_on"] is None  # core took it (a helper, or a place in the line)
        assert not [q for q in t.get("questions") or [] if q.get("kind") == "automation:failure"]
    assert s.tick(T(8, 2)) == [] and len(runs_started(ws)) == 20  # the line is core's: not asked again


def test_a_backlog_ticket_nobody_asked_for_is_never_started(ws):
    add_ticket(ws, "t_later0001", status="open", title="later: tidy the old pages")
    add_ticket(ws, "t_later0002", status="open", priority="high")
    s = Scheduler(ws)
    for minute in range(3):
        assert s.tick(T(8, minute)) == []
    assert runs_started(ws) == []
