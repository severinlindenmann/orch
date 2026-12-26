"""ORCH-4721: helper sessions end (at Review, after a day idle), a crash loop stops after two, each ticket has
its own session, and a helper is sent on when it stops with open tasks. Never the Manager or Chat."""

import io
import json
import os
import time

import pytest

from orch import adapters, askcheck, brake, crashstop, runs, runs_live, session_history, tickets, workcheck
from orch.errors import Refused

SID = "f88ec2ca-0930-42dd-9d5e-00fbbd59067d"
AUTO = runs_live.AUTOMATION_BY
ME = "human:tester"


@pytest.fixture
def transcript(tmp_path, monkeypatch):
    """The saved conversation: small, last written `hours` ago."""
    f = tmp_path / "conv.jsonl"
    monkeypatch.setattr(adapters, "transcript_path", lambda name, sid, root, environ=None, folder=None: f)
    monkeypatch.setattr(adapters, "transcript_exists", lambda *a, **k: True)

    def make(hours=0.0):
        f.write_bytes(b"x" * 1000)
        t = time.time() - hours * 3600
        os.utime(f, (t, t))

    make()
    return make


def _session(proj, tid, hours=0.0):
    tickets.record_session(proj, tid, "claude", SID, runs.host())
    if hours:
        _row(proj, tid, last_used=runs._iso(time.time() - hours * 3600))


def _row(proj, tid, **change):
    def op(t):
        t["sessions"][0].update(change)

    tickets.apply_op(proj, tid, op, by=tickets.SYSTEM)


def _status(proj, tid, status):
    tickets.apply_op(proj, tid, lambda t: t.update(status=status), by=tickets.SYSTEM)


def _manager(proj):
    tid = tickets.create(proj, "Manager", ME)["id"]
    tickets.apply_op(proj, tid, lambda t: t.update(manager=True), by=tickets.SYSTEM)
    assert tickets.is_manager(proj, tid)
    return tid


def _check(proj, tid, text):
    def op(t):
        t["checklist"].append(
            {"id": f"c{len(t['checklist']) + 1}", "text": text, "done": False, "evidence": []}
        )

    tickets.apply_op(proj, tid, op, by=tickets.SYSTEM)


def _claim(proj, tid, by=ME):
    return runs.claim(proj, tid, by, "claude", "live", pid=os.getpid())


# ---- Review and a day idle: the next start is fresh -------------------------------------------------------


@pytest.mark.parametrize("status", ["review", "done", "dropped"])
def test_a_run_that_ends_on_a_finished_ticket_ends_its_conversation(proj, new_ticket, transcript, status):
    tid = new_ticket()
    rec = _claim(proj, tid)
    _session(proj, tid)
    _status(proj, tid, status)
    runs.release(proj, tid, rec["run"])
    _status(proj, tid, "active")  # sent back for more work
    p = runs.plan(proj, tid, agent="claude")
    assert p["resumed"] is False and p["session"] != SID
    assert "the ticket was finished" in p["fresh_why"]


def test_a_run_that_ends_on_a_working_ticket_keeps_its_conversation(proj, new_ticket, transcript):
    tid = new_ticket()
    rec = _claim(proj, tid)
    _session(proj, tid)
    runs.release(proj, tid, rec["run"])
    p = runs.plan(proj, tid, agent="claude")
    assert p["resumed"] is True and p["session"] == SID and p["fresh_why"] is None


def test_a_start_on_a_ticket_in_review_is_fresh_also_when_the_run_died(proj, new_ticket, transcript):
    tid = new_ticket()
    _session(proj, tid)
    _status(proj, tid, "review")
    _claim(proj, tid)
    assert runs.plan(proj, tid, agent="claude")["resumed"] is False


def test_a_new_conversation_after_review_is_continued_again(proj, new_ticket, transcript):
    tid = new_ticket()
    _session(proj, tid)
    tickets.end_sessions(proj, tid)
    tickets.record_session(proj, tid, "claude", "new-session-1", runs.host())
    p = runs.plan(proj, tid, agent="claude")
    assert p["resumed"] is True and p["session"] == "new-session-1"


@pytest.mark.parametrize("hours,resumed", [(23, True), (25, False)])
def test_a_day_idle_ends_the_conversation(proj, new_ticket, transcript, hours, resumed):
    tid = new_ticket()
    _session(proj, tid, hours)
    transcript(hours)
    p = runs.plan(proj, tid, agent="claude")
    assert p["resumed"] is resumed
    assert resumed or "idle for over a day" in p["fresh_why"]


def test_a_conversation_written_to_today_is_not_a_day_idle(proj, new_ticket, transcript):
    """A live session records its time at the start only: the conversation file says when it was used."""
    tid = new_ticket()
    _session(proj, tid, 72)
    transcript(1)
    assert runs.plan(proj, tid, agent="claude")["resumed"] is True


def test_the_manager_chat_never_goes_on_with_a_long_conversation(proj, transcript):
    tid = _manager(proj)
    _session(proj, tid, 72)
    transcript(72)
    tickets.end_sessions(proj, tid)
    assert "ended" not in tickets.load(proj, tid)["sessions"][0]
    assert runs.plan(proj, tid, agent="claude")["resumed"] is False  # ORCH-4696: the memory page


def test_a_conversation_a_person_picked_goes_on_after_review(proj, new_ticket, transcript, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    monkeypatch.delenv("ORCH_RUN", raising=False)
    tid = new_ticket()
    _session(proj, tid, 72)
    transcript(72)
    tickets.end_sessions(proj, tid)
    _status(proj, tid, "review")
    row = {"id": SID, "agent": "claude", "readable": True, "current": True}
    monkeypatch.setattr(session_history, "sessions", lambda t, root=None: [row])
    session_history.reopen(proj, tid, SID, ME)
    _claim(proj, tid)
    assert runs.plan(proj, tid, agent="claude")["session"] == SID


def test_an_idle_day_ends_a_session_whatever_still_runs(proj, new_ticket, monkeypatch):
    closed = []
    monkeypatch.setattr(runs_live, "_close", lambda root, rec, interrupt: closed.append(rec["ticket"]))
    monkeypatch.setattr(runs_live, "start_waiting", lambda root: [])
    monkeypatch.setattr(runs_live, "_running_commands", lambda rec: ["render.sh"])
    tid = new_ticket()
    for hours, want in ((23, []), (25, [tid])):
        rec = _claim(proj, tid) if runs.read(proj, tid) is None else runs.read(proj, tid)
        rec["live"] = {"state": "idle", "since": runs._iso(time.time() - hours * 3600)}
        runs._write(proj, rec)
        runs_live.cleanup(proj)
        assert closed == want
    assert "Stopped with it: render.sh" in tickets.load(proj, tid)["history"][-1]["text"]


# ---- two crashes in a row ---------------------------------------------------------------------------------


def _crash(proj, tid, ran=30):
    return crashstop.note(proj, tid, runs._iso(time.time() - ran), "agent:claude")


def test_two_crashes_in_a_row_stop_automatic_starts_and_say_so_once(proj, new_ticket):
    tid = new_ticket()
    _status(proj, tid, "active")
    assert _crash(proj, tid) is False
    brake.check_start(proj, tid, AUTO)  # after one crash it may try again
    assert _crash(proj, tid) is True
    with pytest.raises(Refused, match="crashed twice in a row"):
        brake.check_start(proj, tid, AUTO)
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"]["start"] is True
    _crash(proj, tid)
    said = [h for h in tickets.load(proj, tid)["history"] if "crashed twice" in h["text"]]
    assert len(said) == 1


def test_a_persons_start_goes_on_and_counts_again(proj, new_ticket, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    tid = new_ticket()
    _crash(proj, tid)
    _crash(proj, tid)
    brake.check_start(proj, tid, ME)
    brake.check_start(proj, tid, AUTO)


def test_a_persons_message_after_the_crash_goes_on(proj, new_ticket):
    tid = new_ticket()
    old = runs.pending_add(proj, tid, ME, "message", "do it")
    items = runs._pending_read(proj, tid)
    for i in items:
        i["at"] = runs._iso(time.time() - 600)
    runs._pending_write(proj, tid, items)
    _crash(proj, tid)
    _crash(proj, tid)
    assert old and crashstop.held(proj, tid)  # the message it crashed on starts nothing
    runs.pending_add(proj, tid, ME, "message", "try it another way")
    assert not crashstop.held(proj, tid)


def test_a_good_run_or_a_long_one_starts_the_count_again(proj, new_ticket):
    tid = new_ticket()
    _crash(proj, tid)
    crashstop.clear(proj, tid)
    assert _crash(proj, tid) is False
    assert _crash(proj, tid, ran=crashstop.LONG_RUN + 5) is False  # it worked first: no loop
    assert _crash(proj, tid) is True


def test_the_stop_ends_after_a_day(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    _crash(proj, tid)
    _crash(proj, tid)
    later = time.time() + crashstop.HOLD + 5
    monkeypatch.setattr(crashstop.time, "time", lambda: later)
    assert not crashstop.held(proj, tid)


# ---- one session per ticket -------------------------------------------------------------------------------


def _inside(monkeypatch, tid, run):
    monkeypatch.setenv("ORCH_TICKET", tid)
    monkeypatch.setenv("ORCH_RUN", run)


def test_a_helper_does_not_take_a_second_ticket(proj, run, new_ticket, monkeypatch):
    a, b = new_ticket(), new_ticket()
    rec = _claim(proj, a)
    _inside(monkeypatch, a, rec["run"])
    code, out, err = run("run", "claim", b)
    assert code == 2 and "orch run start" in out + err
    assert runs.read(proj, b) is None
    runs.one_ticket(proj, a)  # its own ticket


def test_a_person_or_the_manager_may_take_several(proj, new_ticket, monkeypatch):
    b = new_ticket()
    monkeypatch.delenv("ORCH_RUN", raising=False)
    runs.one_ticket(proj, b)
    m = _manager(proj)
    rec = _claim(proj, m)
    _inside(monkeypatch, m, rec["run"])
    runs.one_ticket(proj, b)


def test_a_lead_orch_started_sends_a_helper_instead(proj, run, monkeypatch):
    from orch import spacelead, spaces

    sp = spaces.create(proj, "Trip", ME)
    t = tickets.create(proj, "Book it", ME, space=sp["id"])
    lead = spacelead.ensure(proj, sp["id"], ME)
    rec = _claim(proj, lead)
    _inside(monkeypatch, lead, rec["run"])
    code, out, err = run("space", "hold", sp["id"], t["key"])
    assert code == 2 and "orch space send" in out + err


def test_an_epic_sets_its_tickets_going_one_after_the_other(proj):
    epic = tickets.create(proj, "Fixes", ME, epic=True)
    a, b, c = (tickets.create(proj, x, ME, epic["id"]) for x in ("One", "Two", "Three"))
    text = runs.fresh_prompt(epic, [], proj)
    cmds = [
        f"orch wait {b['id']} --on ticket:{a['id']}",
        f"orch wait {c['id']} --on ticket:{b['id']}",
        f"orch run start {a['id']}",
        f"orch ticket status {epic['id']} done --summary",
    ]
    at = [text.index(x) for x in cmds]
    assert at == sorted(at)
    _status(proj, a["id"], "active")  # one that a helper works on already is left alone
    text = runs.fresh_prompt(epic, [], proj)
    assert "orch run start" not in text.split("Tickets still open")[0].split("This ticket is an epic")[1]


def test_an_epic_waits_for_its_tickets_without_tasks_of_its_own(proj, run, monkeypatch):
    epic = tickets.create(proj, "Fixes", ME, epic=True)
    a = tickets.create(proj, "One", ME, epic["id"])
    _status(proj, epic["id"], "active")
    code, out, err = run(
        "ticket", "status", epic["id"], "done", "--summary", "Set going.", "--by", "agent:claude"
    )
    assert code == 0, err
    t = tickets.load(proj, epic["id"])
    assert t["status"] == "waiting" and t["waiting_on"]["kind"] == "tickets"
    tickets.set_status(proj, a["id"], "done", ME)
    assert tickets.load(proj, epic["id"])["status"] == "review"


# ---- a turn that ends with open tasks ---------------------------------------------------------------------


def _working(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    rec = _claim(proj, tid)
    _check(proj, tid, "Write the page")
    _inside(monkeypatch, tid, rec["run"])
    monkeypatch.setenv("ORCH_ROOT", str(proj))
    return tid


def _stop(proj, monkeypatch, capsys, **extra):
    payload = {
        "hook_event_name": "Stop",
        "cwd": str(proj),
        "last_assistant_message": "Part one is written.",
        **extra,
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert workcheck.hook_main(["work-check", "--hook", "claude"]) == 0
    out = capsys.readouterr().out.strip()
    return json.loads(out) if out else None


def test_a_turn_that_ends_with_open_tasks_is_sent_on_once(proj, new_ticket, monkeypatch, capsys):
    tid = _working(proj, new_ticket, monkeypatch)
    out = _stop(proj, monkeypatch, capsys)
    assert out["decision"] == "block" and "Write the page" in out["reason"]
    assert runs.read(proj, tid)["live"]["state"] == "working"
    assert _stop(proj, monkeypatch, capsys) is None  # nothing changed since: the watcher's turn
    _check(proj, tid, "Test it")
    assert _stop(proj, monkeypatch, capsys, stop_hook_active=True) is None
    assert _stop(proj, monkeypatch, capsys) is not None


def test_a_one_step_turn_that_moved_its_ticket_up_ends_there(proj, new_ticket, monkeypatch, capsys):
    """ORCH-5710: sent back, it would work on in the same process on the old model; the wrapper's next turn
    is on the new one."""
    tid = _working(proj, new_ticket, monkeypatch)
    rec = runs.read(proj, tid)
    rec.update(mode="oneshot", model_switch={"to": "opus", "at": tickets.now()})
    rec.pop("live", None)
    runs._write(proj, rec)
    assert _stop(proj, monkeypatch, capsys) is None
    rec.pop("model_switch")
    runs._write(proj, rec)
    assert _stop(proj, monkeypatch, capsys)["decision"] == "block"  # the net of ORCH-4721 stays


@pytest.mark.parametrize("why", ["asked", "waits", "done", "command", "paused", "review"])
def test_a_turn_that_may_end_is_left(proj, new_ticket, monkeypatch, capsys, why):
    from orch import runwatch

    tid = _working(proj, new_ticket, monkeypatch)
    if why == "asked":
        tickets.ask(proj, tid, "Blue or red?", ["Blue", "Red"], "Blue", "agent:claude")
    elif why == "waits":
        tickets.apply_op(
            proj,
            tid,
            lambda t: t.update(status="waiting", waiting_on={"kind": "external", "ref": "a release"}),
            by=tickets.SYSTEM,
        )
    elif why == "done":
        tickets.apply_op(proj, tid, lambda t: t["checklist"][0].update(done=True), by=tickets.SYSTEM)
    elif why == "command":
        monkeypatch.setattr(runwatch, "tool_commands", lambda pid, table=None: [{"label": "tests"}])
    elif why == "paused":
        brake.pause(proj, ME)
    else:
        _status(proj, tid, "review")
    assert _stop(proj, monkeypatch, capsys) is None


def test_the_line_names_the_tasks_and_the_ways_out(proj, new_ticket, monkeypatch):
    tid = _working(proj, new_ticket, monkeypatch)
    line = askcheck.open_tasks_line(proj, tid)
    assert (
        "Write the page" in line and "orch ask" in line and "orch wait" in line and "orch check done" in line
    )
