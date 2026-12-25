"""ORCH-5709: a started ticket whose helper is gone with tasks open, that asks and waits for nothing, is a row
in `orch needs` and one of the needs-you number (before: it stood in To do with one history line and no list
named it). Where the watcher runs, orch continues it once by itself first. `orch stop` leaves a working helper
alone when no input waits for it."""

import json
import os
import subprocess
import time

import pytest

from orch import brake, counts, crashstop, needs, runs, runs_live, tend, tickets


@pytest.fixture
def starts(monkeypatch):
    """runs.start recorded instead of spawning an agent."""
    calls = []

    def fake(root, tid, by, **kw):
        calls.append((tid, by))
        return {"run": "r_auto00001", "mode": "live", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


def _since(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


def _dead_pid():
    p = subprocess.Popen(["sleep", "0"])
    p.wait()
    return p.pid


def _started(proj, run, new_ticket, pid=None, tasks=2):
    """A ticket with tasks that a helper started on: Working, with the helper's run on record."""
    tid = new_ticket("Write the report")
    for i in range(tasks):
        assert run("check", "add", tid, f"step {i + 1}", "--by", "human:tester")[0] == 0
    tickets.mark_working(proj, tid, "agent:generic", "Generic")
    runs._write(
        proj,
        {
            "schema": "orch.run/1",
            "ticket": tid,
            "run": "r_test1234",
            "by": "human:tester",
            "agent": "generic",
            "mode": "oneshot",
            "pid": os.getpid() if pid is None else pid,
            "started_at": _since(600),
            "renewed_at": _since(600),
        },
    )
    assert tickets.load(proj, tid)["status"] == "active"
    return tid


def _ended(proj, tid):
    """What the run wrapper does when its agent ends (runs._wrap): the claim goes, the ticket is settled."""
    runs.release(proj, tid, "r_test1234")
    assert runs.settle(proj, tid, "agent:generic", ignore_input=True) is True
    assert tickets.load(proj, tid)["status"] == "ready"


def _age(proj, tid, seconds):
    """The ticket was last written this long ago (the stop is that old)."""
    t = tickets.load(proj, tid)
    t["updated_at"] = _since(seconds)
    tickets._write(proj, t)
    p = tickets.ticket_path(proj, tid)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["updated_at"] = _since(seconds)
    p.write_text(json.dumps(data), encoding="utf-8")


def _plant(proj, tid, **fields):
    t = tickets.load(proj, tid)
    t.update(fields)
    tickets._write(proj, t)


def _gone_rows(proj):
    return [r for r in needs.needs(proj) if r["kind"] == "helper:gone"]


def _count(proj):
    return counts.now(proj)["needs_you"]


def test_a_helper_that_ended_by_itself_with_tasks_open_is_a_row_and_is_counted(proj, run, new_ticket):
    tid = _started(proj, run, new_ticket)
    assert _gone_rows(proj) == [] and _count(proj)["count"] == 0  # a helper works: nothing to say
    _ended(proj, tid)
    assert _gone_rows(proj) == []  # only just: a start may be on its way (orch ends and starts a session)
    _age(proj, tid, 120)
    (row,) = _gone_rows(proj)
    key = tickets.load(proj, tid)["key"]
    assert row["id"] == f"core:gone:{tid}" and row["ticket"] == tid and row["tone"] == "needs-you"
    assert row["text"] == f"{tickets.STOPPED_TEXT} 2 tasks open."
    assert row["cli"] == f"orch run start {key}"
    need = _count(proj)
    assert need["count"] == 1 and need["stopped"] == 1
    assert need["items"] == [{"ticket": tid, "question": None, "stopped": "helper:gone", "row": row["id"]}]
    code, out, _ = run("needs")
    assert code == 0 and "The helper stopped before the work was finished" in out


def test_one_error_exit_is_a_row(proj, run, new_ticket):
    tid = _started(proj, run, new_ticket)
    tickets.log(proj, tid, "The helper stopped with an error: exit code 1", "agent:generic")
    assert crashstop.note(proj, tid, _since(30), "agent:generic") is False  # the first crash is only counted
    _ended(proj, tid)
    _age(proj, tid, 120)
    assert [r["ticket"] for r in _gone_rows(proj)] == [tid]
    assert _count(proj)["stopped"] == 1


def test_a_killed_helper_is_a_row_while_the_ticket_still_says_working(proj, run, new_ticket):
    tid = _started(proj, run, new_ticket, pid=_dead_pid())  # kill -9: the record stays, nothing settles it
    _age(proj, tid, 120)
    assert tickets.load(proj, tid)["status"] == "active"
    assert [r["ticket"] for r in _gone_rows(proj)] == [tid]
    assert _count(proj)["stopped"] == 1
    assert runs.settle_orphan(proj, tid) is True  # `orch run status` makes it To do: the row stays
    _age(proj, tid, 120)
    assert [r["ticket"] for r in _gone_rows(proj)] == [tid]


def test_no_row_when_nothing_is_left_or_something_is_asked_waited_for_or_chosen(proj, run, new_ticket):
    def fresh():
        tid = _started(proj, run, new_ticket)
        _ended(proj, tid)
        _age(proj, tid, 120)
        return tid

    plain = new_ticket("Never started")  # a plain To do ticket no helper ever started
    assert run("check", "add", plain, "step", "--by", "human:tester")[0] == 0
    assert run("ticket", "status", plain, "ready", "--by", "human:tester")[0] == 0
    _age(proj, plain, 120)
    asked = fresh()
    _plant(proj, asked, questions=[{"id": "q1", "text": "Which one?", "options": ["a", "b"], "answer": None}])
    _age(proj, asked, 120)
    waits = fresh()
    assert run("wait", waits, "--on", "external:the release")[0] == 0
    moved = fresh()  # a person put it back themselves: it is their To do, not work that stopped
    assert run("ticket", "status", moved, "open", "--by", "human:tester")[0] == 0
    assert run("ticket", "status", moved, "ready", "--by", "human:tester")[0] == 0
    _age(proj, moved, 120)
    done = fresh()
    for c in tickets.load(proj, done)["checklist"]:
        assert run("check", "done", done, c["id"], "--note", "did it", "--by", "agent:generic")[0] == 0
    _age(proj, done, 120)
    line = fresh()  # its start waits for a free helper place
    runs.pending_add(proj, line, "human:tester", "event", "go", "slots")
    assert _gone_rows(proj) == []
    assert _count(proj)["stopped"] == 0


def test_a_persons_own_stop_is_no_row_until_they_start_it_again(proj, run, new_ticket, monkeypatch):
    monkeypatch.setattr(runs_live, "_close", lambda root, rec, interrupt=True: _ended(root, rec["ticket"]))
    monkeypatch.setattr(runs_live, "start_waiting", lambda root, **kw: [])
    tid = _started(proj, run, new_ticket)
    assert runs_live.stop(proj, tid, hold=True) is True
    _age(proj, tid, 120)
    assert _gone_rows(proj) == []
    assert tend.continues(proj, tickets.load(proj, tid), {}, time.time()) is False  # nor continued by itself
    runs_live.clear_held(proj, tid)  # what an explicit start does first
    assert [r["ticket"] for r in _gone_rows(proj)] == [tid]


def test_the_watcher_continues_it_once_by_itself_before_the_row(proj, run, new_ticket, starts):
    tid = _started(proj, run, new_ticket)
    _ended(proj, tid)
    _age(proj, tid, 45)  # the watcher looks once a minute: the row waits for it
    assert _gone_rows(proj) == []
    res = tend.wakes(proj)
    assert [(a["action"], a["done"]) for a in res["actions"]] == [("continue", True)]
    assert starts == [(tid, runs_live.AUTOMATION_BY)]
    said = [h["text"] for h in tickets.load(proj, tid)["history"]]
    assert (
        said[-1] == "Continued it once by itself: the helper had stopped with tasks open (run r_auto00001)."
    )
    # the helper it started ended again with nothing finished: not a second time, the row is for a person
    _age(proj, tid, 45)
    assert tend.wakes(proj)["actions"] == [] and len(starts) == 1
    assert [r["ticket"] for r in _gone_rows(proj)] == [tid]
    # a person's Continue, the helper finishes a task and ends again: once more by itself
    first = tickets.load(proj, tid)["checklist"][0]["id"]
    assert run("check", "done", tid, first, "--note", "did it", "--by", "agent:generic")[0] == 0
    _age(proj, tid, 45)
    assert _gone_rows(proj) == []
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["continue"]  # the full pass does the same
    assert len(starts) == 2


def test_the_watcher_makes_a_killed_helpers_ticket_to_do_then_continues_it(proj, run, new_ticket, starts):
    tid = _started(proj, run, new_ticket, pid=_dead_pid())
    _age(proj, tid, 45)
    assert [a["action"] for a in tend.wakes(proj)["actions"]] == ["settle"]
    assert tickets.load(proj, tid)["status"] == "ready" and starts == []
    _age(proj, tid, 45)
    assert [a["action"] for a in tend.wakes(proj)["actions"]] == ["continue"]
    assert starts == [(tid, runs_live.AUTOMATION_BY)]


def test_nothing_is_continued_while_paused_after_a_day_or_for_a_persons_ticket(proj, run, new_ticket, starts):
    old = _started(proj, run, new_ticket)
    _ended(proj, old)
    _age(proj, old, tend.CONTINUE_WITHIN + 60)
    held = _started(proj, run, new_ticket)
    _ended(proj, held)
    _plant(proj, held, owner="Severin")
    _age(proj, held, 45)
    assert tend.wakes(proj)["actions"] == [] and starts == []
    assert sorted(r["ticket"] for r in _gone_rows(proj)) == sorted([old, held])  # said at once
    fresh = _started(proj, run, new_ticket)
    _ended(proj, fresh)
    _age(proj, fresh, 45)
    brake.pause(proj, "human:tester")
    assert tend.wakes(proj)["actions"] == [] and tend.run(proj)["actions"] == [] and starts == []
    assert fresh in [r["ticket"] for r in _gone_rows(proj)]


def test_a_start_that_fails_is_said_and_leaves_the_row(proj, run, new_ticket, monkeypatch):
    def refuse(root, tid, by, **kw):
        raise tickets.Refused("the daily limit of automatic starts is used up")

    monkeypatch.setattr(runs, "start", refuse)
    tid = _started(proj, run, new_ticket)
    _ended(proj, tid)
    _age(proj, tid, 45)
    (act,) = tend.wakes(proj)["actions"]
    assert "could not continue it by itself: the daily limit" in act["text"]
    _age(proj, tid, 45)
    assert [r["ticket"] for r in _gone_rows(proj)] == [tid]
    assert tend.wakes(proj)["actions"] == []


@pytest.mark.skipif(os.name == "nt", reason="live sessions need tmux (not on Windows)")
def test_orch_stop_leaves_a_session_alone_whose_input_was_all_taken(proj, monkeypatch):
    """c4: an input file stays once a ticket was ever sent something; only input no helper took yet counts."""
    read, waiting = "t_readall01", "t_waiting01"
    for tid in (read, waiting):
        runs.pending_path(proj, tid).parent.mkdir(parents=True, exist_ok=True)
    item = {"id": "i1", "text": "go on", "by": "human:tester", "kind": "message", "at": _since(60)}
    runs.pending_path(proj, read).write_text(
        json.dumps({**item, "delivered_at": _since(30)}) + "\n", encoding="utf-8"
    )
    runs.pending_path(proj, waiting).write_text(json.dumps(item) + "\n", encoding="utf-8")
    stopped = []
    monkeypatch.setattr(runs_live, "tmux_bin", lambda: "tmux")
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: True)
    monkeypatch.setattr(runs_live, "stop", lambda root, tid: stopped.append(tid) or True)
    assert runs_live.stop_hidden(proj) == [waiting]
    assert stopped == [waiting]


def test_a_run_that_begins_after_a_persons_stop_ends_the_stop(proj, run, new_ticket, monkeypatch):
    """The stop mark is not for good: a later run that is gone with tasks open is said again."""
    monkeypatch.setattr(runs_live, "_close", lambda root, rec, interrupt=True: _ended(root, rec["ticket"]))
    monkeypatch.setattr(runs_live, "start_waiting", lambda root, **kw: [])
    tid = _started(proj, run, new_ticket)
    assert runs_live.stop(proj, tid, hold=True) is True
    rec = runs.claim(proj, tid, runs_live.AUTOMATION_BY, "generic", pid=_dead_pid())
    assert rec["ticket"] == tid and not runs_live.person_stopped(proj, tid)
    tickets.mark_working(proj, tid, "agent:generic", "Generic")
    _age(proj, tid, 120)
    assert [r["ticket"] for r in _gone_rows(proj)] == [tid]
