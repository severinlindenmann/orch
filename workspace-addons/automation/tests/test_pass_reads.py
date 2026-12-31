"""ORCH-5741: what a scheduler pass reads. Every step read every ticket, finished ones with their whole history too,
and one ticket was found by reading them all: at 10,000 tickets the loop alone kept a processor core busy."""

import json
from datetime import timedelta

from conftest import T, add_ticket, calls, runs_started

from orch_automation import needs, orchcli, readpass, runner, startwaits
from orch_automation.cron import fmt
from orch_automation.loop import WATCH_FULL, Scheduler
from orch_automation.runner import update_state


def lists(root):
    return [c["args"][2:] for c in calls(root) if c["args"][:2] == ["ticket", "list"]]


def test_a_pass_reads_the_open_tickets_and_its_own_once_and_never_every_ticket(ws):
    for n in range(6):
        add_ticket(ws, f"t_done000{n}", status="done")
        add_ticket(ws, f"t_open000{n}", status="ready")
    Scheduler(ws).tick(T(9))
    # nothing changed by the steps before the inbox: one read for all of them; the inbox and the asks after it may
    # have made a ticket, so the steps after them look once more
    assert lists(ws).count([]) <= 2, lists(ws)
    assert ["--all"] not in lists(ws)
    assert [] in lists(ws) and ["--all", "--ext", "automation"] in lists(ws)


def test_a_pass_sees_what_it_changed_itself(ws):
    s = Scheduler(ws)
    t = add_ticket(ws, "t_mine0001", status="ready")
    s._pass = True
    assert s.rows()[0]["revision"] == 1
    assert s.rows() is s.rows()  # kept
    assert orchcli.set_ext(ws, t, acted=["q1"])
    assert s.rows()[0]["ext"]["automation"]["acted"] == ["q1"]


def test_outside_a_pass_nothing_is_kept(ws):
    s = Scheduler(ws)
    add_ticket(ws, "t_mine0001", status="ready")
    s.tick(T(9))
    assert s._rows == []
    add_ticket(ws, "t_mine0002", status="ready")
    assert {t["id"] for t in s.rows()} == {"t_mine0001", "t_mine0002"}


def test_a_finished_repeat_still_runs_again(ws):
    add_ticket(ws, "t_rep00001", status="done", ext={"automation": {"recurring": True, "cron": "0 9 * * *"}})
    assert Scheduler(ws).tick(T(9, 1)) == ["t_rep00001"]


def test_one_ticket_is_read_alone(ws):
    add_ticket(ws, "t_one00001", status="done")
    add_ticket(ws, "t_chat0001", general=True)
    assert orchcli.ticket(ws, "t_one00001")["status"] == "done"
    assert orchcli.ticket(ws, "t_none0001") is None
    assert orchcli.ticket(ws, "t_chat0001") is None  # hidden: in no list, as before
    assert orchcli.ticket(ws, "--all") is None
    assert lists(ws) == []


def test_a_wait_on_a_finished_ticket_is_over_though_the_pass_did_not_read_it(ws):
    add_ticket(ws, "t_dep00001", key="WS-7", status="done")
    w = {"kind": "ticket", "ref": "ws-7", "on": "done", "at": fmt(T(8))}
    add_ticket(ws, "t_wait0001", status="waiting", waiting_on=w)
    rows = orchcli.loop_tickets(ws)
    assert [t["id"] for t in rows] == ["t_wait0001"]
    assert startwaits.due(rows, T(9), lambda: orchcli.ticket_states(ws)) == ["t_wait0001"]
    Scheduler(ws).tick(T(9))
    assert ["run", "tend", "--wakes"] in [c["args"] for c in calls(ws)]


def test_how_every_ticket_stands_is_asked_only_for_a_wait_on_one_that_is_not_open():
    def never():
        raise AssertionError("asked for every ticket")

    dep = {"id": "t_dep00001", "key": "WS-7", "status": "active"}
    w = {"kind": "ticket", "ref": "WS-7", "on": "done"}
    waiting = {"id": "t_wait0001", "status": "waiting", "waiting_on": w}
    assert startwaits.due([dep, waiting], T(9), never) == []


def test_needs_reads_only_the_tickets_a_row_can_be_about(ws):
    add_ticket(ws, "t_loop0001", status="active")
    add_ticket(ws, "t_quiet001", status="active")
    now = T(12)
    starts = [fmt(now - timedelta(minutes=n)) for n in range(12)]
    update_state(ws, "t_loop0001", starts=starts)
    update_state(ws, "t_quiet001", starts=starts[:2])
    failed = {"ticket": "t_quiet001", "at": fmt(now - timedelta(hours=1)), "took": 1, "exit": 1}
    (ws / ".orch" / "addons" / "automation" / "runs.jsonl").write_text(json.dumps(failed) + "\n")
    assert sorted(r["kind"] for r in needs.rows(ws, now)) == ["automation:failed-run", "automation:loop"]
    assert lists(ws) == []


def _watched(ws):
    s = Scheduler(ws)
    add_ticket(ws, "t_run00001", status="ready")
    assert s.start_run("t_run00001", "a test", T(9)) == "started"
    (ws / "calls.jsonl").unlink()
    return s


def test_between_two_passes_only_the_run_going_on_is_looked_at(ws):
    s = _watched(ws)
    assert s.watch and not s._whole_pass_due(WATCH_FULL - 1)
    assert s.watch_pass(T(9, 1)) is False
    assert [c["args"][:2] for c in calls(ws)] == [["run", "status"]]
    assert s._whole_pass_due(WATCH_FULL)
    s.wake.set()  # something arrived: at once
    assert s._whole_pass_due(1)


def test_a_run_that_ended_or_new_input_brings_the_whole_pass_at_once(ws):
    s = _watched(ws)
    pending = ws / ".orch" / "run" / "pending"
    pending.mkdir(parents=True)
    (pending / "t_run00001.jsonl").write_text("{}\n")
    assert s.watch_pass(T(9, 1)) is True
    assert s.watch_pass(T(9, 1)) is False
    (ws / "ended-t_run00001").touch()
    s.watch["t_run00001"]["t0"] -= 3600
    assert s.watch_pass(T(9, 1)) is True
    assert runs_started(ws) == []


def test_core_is_asked_about_waiting_input_only_when_a_file_of_the_ticket_changed(ws, monkeypatch):
    """At 10,000 tickets every pass asked core about 437 Ready tickets nobody wrote to (ORCH-5741)."""
    add_ticket(ws, "t_quiet001", status="ready")
    (ws / "ended-t_quiet001").touch()

    def asked():
        return [c for c in calls(ws) if c["args"] == ["run", "to-read"]]

    s = Scheduler(ws)
    for _ in range(3):
        assert readpass.run(s, T(9), []) == []
    assert len(asked()) == 1
    pending = ws / ".orch" / "run" / "pending"
    pending.mkdir(parents=True)
    (pending / "t_quiet001.jsonl").write_text('{"id": "i1"}\n')
    (ws / "pending-t_quiet001").write_text('["p_i0000001"]')
    assert readpass.run(s, T(9), []) == ["t_quiet001"]
    assert len(asked()) == 2


def test_input_that_may_not_start_yet_is_asked_about_again(ws, monkeypatch):
    """Input waits, but not a person's who may start work now: core decides that anew each time."""
    add_ticket(ws, "t_later001", status="ready")
    (ws / "ended-t_later001").touch()
    pending = ws / ".orch" / "run" / "pending"
    pending.mkdir(parents=True)
    (pending / "t_later001.jsonl").write_text('{"id": "p_i0000001"}\n')
    s = Scheduler(ws)
    assert readpass.run(s, T(9), []) == []
    (ws / "pending-t_later001").write_text('["p_i0000001"]')  # their right came back: no file changed
    assert readpass.run(s, T(9), []) == ["t_later001"]


def test_a_pass_that_changes_nothing_writes_no_state(ws, monkeypatch):
    add_ticket(ws, "t_quiet001", status="ready")
    add_ticket(ws, "t_rep00001", status="open", ext={"automation": {"recurring": True, "cron": "0 23 * * *"}})
    s = Scheduler(ws)
    s.tick(T(9))
    writes = []
    monkeypatch.setattr(runner, "save_state", lambda root, state: writes.append(1))
    s.tick(T(9, 1))
    assert writes == []
    update_state(ws, "t_quiet001", queued_started=["i1"])
    assert writes == [1]


def test_a_ticket_that_only_waits_in_line_is_not_asked_about_on_every_pass(ws):
    """ORCH-5790: its one waiting input is the queued start itself, no message of a person: 26 of the 30 processor
    seconds the loop took in five quiet minutes were these questions."""
    add_ticket(ws, "t_line0001", status="ready")
    (ws / "ended-t_line0001").touch()
    pending = ws / ".orch" / "run" / "pending"
    pending.mkdir(parents=True)
    line = '{"id": "p_s0000001", "via": "slots"}\n'
    (pending / "t_line0001.jsonl").write_text(line)
    s = Scheduler(ws)
    for _ in range(3):
        assert readpass.run(s, T(9), []) == []
    assert len([c for c in calls(ws) if c["args"] == ["run", "to-read"]]) == 1
    (pending / "t_line0001.jsonl").write_text(line + '{"id": "p_i0000001"}\n')  # a person wrote: asked again
    (ws / "pending-t_line0001").write_text('["p_i0000001"]')
    assert readpass.run(s, T(9), []) == ["t_line0001"]


def test_a_line_that_cannot_move_starts_no_process_every_minute(ws, monkeypatch):
    """ORCH-5790: with every place taken each pass started `orch run tend --wakes`, 4 s of work at 10,000
    tickets, to learn that. Core is asked in this process first; it still looks itself every few minutes."""
    add_ticket(ws, "t_line0001", status="ready")
    folder = ws / ".orch" / "run" / "pending"
    folder.mkdir(parents=True, exist_ok=True)
    item = {"id": "i_1", "by": "agent:automation", "via": "slots", "text": "start"}
    (folder / "t_line0001.jsonl").write_text(json.dumps(item) + "\n")
    stands = {"now": True}
    monkeypatch.setattr(orchcli, "line_stands", lambda root: stands["now"])

    def asked():
        return len([c for c in calls(ws) if c["args"][:3] == ["run", "tend", "--wakes"]])

    s = Scheduler(ws)
    s.start_waits(T(8))
    assert asked() == 1  # the first look is core's own
    s.start_waits(T(8, 1))
    s.start_waits(T(8, 3))
    assert asked() == 1
    stands["now"] = False  # a place got free
    s.start_waits(T(8, 3))
    assert asked() == 2
    stands["now"] = True
    s.start_waits(T(8, 7))
    assert asked() == 3  # four minutes later all the same
