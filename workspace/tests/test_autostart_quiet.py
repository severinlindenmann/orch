"""ORCH-4530: the line and the starts orch makes by itself keep moving while helpers sit idle.

Seen 18 Dec: two sessions orch had started sat idle at their prompts for most of an hour, so every
start no person made waited ("2 helpers ... are working at once"), and the dispatcher, counting them
too, started nothing. A session long quiet at its prompt no longer holds one of orch's own places
(runs_live.quiet_long). And a ticket that got a place in line and then a start-after wait started when
a place was free, before the other ticket was done: the line now leaves it to its own wake."""

import json
import os
import time

import pytest

from orch import adapters, config, dispatcher, runs, runs_live, runs_start, tickets

AUTO = runs_live.AUTOMATION_BY


def _ticket(run, title="Work"):
    return json.loads(run("ticket", "new", title, "--json", "--by", "human:t")[1])["id"]


def _live(proj, run, state, age_min, by=AUTO):
    tid = _ticket(run)
    rec = runs.claim(proj, tid, by, "claude", "live", pid=os.getpid())
    rec["live"] = {"state": state, "since": runs._iso(time.time() - age_min * 60)}
    runs._write(proj, rec)
    return tid


@pytest.fixture
def calm(monkeypatch):
    monkeypatch.setattr(runs_live, "busy_words", lambda own, load=None: None)
    monkeypatch.setattr(runs_live, "_keeps_busy", lambda root, rec: False)


@pytest.mark.parametrize(
    "state,age,holds",
    [
        ("idle", 45, False),  # quiet at its prompt for 45 minutes: no work, no place
        ("idle", 5, True),  # just finished a turn: the person or orch may go on at once
        ("working", 45, True),
        ("attention", 45, True),  # a dialog on its screen waits mid-work
    ],
)
def test_a_long_quiet_session_frees_an_automatic_place(proj, run, calm, state, age, holds):
    _live(proj, run, state, age)
    _live(proj, run, state, age)
    new = _ticket(run)
    why = runs_live.auto_hold(proj, new, AUTO)
    assert (why is not None) is holds
    assert (dispatcher.working(proj) == 2) is holds
    assert len(runs_live.helpers_alive(proj)) == 2  # the helper limit a person set still counts every session


def test_a_quiet_session_with_background_helpers_still_counts(proj, run, monkeypatch):
    monkeypatch.setattr(runs_live, "busy_words", lambda own, load=None: None)
    monkeypatch.setattr(runs_live, "_keeps_busy", lambda root, rec: True)
    _live(proj, run, "idle", 45)
    _live(proj, run, "idle", 45)
    assert runs_live.auto_hold(proj, _ticket(run), AUTO) is not None


def test_a_person_set_limit_still_counts_quiet_sessions(proj, run, calm):
    config.set_key(proj, "workspace", "live_max", 2)
    _live(proj, run, "idle", 45)
    _live(proj, run, "idle", 45)
    assert runs_live._full(proj) == 2


def _wait_on(proj, tid, other):
    tickets.apply_op(
        proj,
        tid,
        lambda t: t.update(status="waiting", waiting_on={"kind": "ticket", "ref": other, "on": "done"}),
        by="human:t",
    )


def test_the_line_of_named_tickets_opens_no_other_file(proj, run, calm, monkeypatch):
    """`orch ticket list` asks for its built tickets alone: the whole line doubled its time at 10,000."""
    a, b, c = _ticket(run, "First"), _ticket(run, "Second"), _ticket(run, "Only a message")
    for tid in (a, b):
        runs_live._queue_for_slot(proj, tid, "human:t", "start please")
    runs.pending_add(proj, c, text="hello", by="human:t", kind="message", via="cli")
    read, real = [], runs.undelivered
    monkeypatch.setattr(runs, "undelivered", lambda root, tid: read.append(tid) or real(root, tid))
    runs_live._SLOT_ITEMS.clear()
    runs_live._QUEUED.clear()
    assert [t for t, _ in runs_live.waiting_line(proj, only={b, c})] == [b]
    assert read == [b]  # not the ticket nobody asked about, and not the lines of a file without a start
    assert [t for t, _ in runs_live.waiting_line(proj)] == [a, b]  # the short answer is not kept for others


def test_the_line_never_starts_a_ticket_before_the_ticket_it_waits_on(proj, run, calm, monkeypatch):
    a, b = _ticket(run, "First"), _ticket(run, "After the first")
    runs_live._queue_for_slot(proj, b, "human:t", "start please")
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]
    _wait_on(proj, b, a)
    started = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid) or {"run": "r"})
    assert runs_live.waiting_line(proj) == [] and runs_live.line_status(proj) is None
    assert runs_live.start_waiting(proj) == [] and started == []
    tickets.apply_op(proj, b, lambda t: t.update(status="ready", waiting_on=None), by="human:t")
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]  # the wait is over: its place is back


@pytest.mark.parametrize("start", [True, False])
def test_a_wait_with_no_wake_of_its_own_keeps_its_place(proj, run, start):
    """A start that could not happen (a sign-in), or a wait on something outside: nothing else starts it."""
    b = _ticket(run)
    runs_live._queue_for_slot(proj, b, "human:t", "start please")
    tickets.apply_op(
        proj,
        b,
        lambda t: t.update(
            status="waiting", waiting_on={"kind": "external", "ref": "sign-in", "start": start}
        ),
        by="human:t",
    )
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]


def test_a_persons_start_of_a_waiting_ticket_keeps_its_place_in_line(proj, run, calm, monkeypatch):
    """The start said "waits in line and starts when one is finished", and the line left the ticket out."""
    config.set_key(proj, "workspace", "live_max", 2)
    busy = _live(proj, run, "working", 1, by="human:t")
    _live(proj, run, "working", 1, by="human:t")
    a, b = _ticket(run, "First"), _ticket(run, "After the first")
    assert run("wait", b, "--on", f"ticket:{a}", "--by", "human:t")[0] == 0
    runs_live._queue_for_slot(proj, b, "human:t", "start please")
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]
    started = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid) or {"run": "r"})
    assert runs_live.start_waiting(proj) == []  # no place is free yet
    runs.release(proj, busy, runs.read(proj, busy)["run"])
    assert runs_live.start_waiting(proj) == [b] and started == [b]


def test_a_persons_start_counts_when_the_ticket_already_stood_in_line(proj, run, calm):
    """The line keeps one entry a ticket: a person's Start on top of an older one counts from now."""
    a, b = _ticket(run, "First"), _ticket(run, "After the first")
    runs_live._queue_for_slot(proj, b, AUTO, "start please")
    assert run("wait", b, "--on", f"ticket:{a}", "--by", "human:t")[0] == 0
    runs_live._queue_for_slot(proj, b, AUTO, "start please")  # no person: it still waits, nothing is said
    assert runs_live.waiting_line(proj) == []
    assert runs_live.START_KEPT not in [h["text"] for h in tickets.load(proj, b)["history"]]
    runs_live._queue_for_slot(proj, b, "human:t", "start please")
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]
    assert runs_live.START_KEPT in [h["text"] for h in tickets.load(proj, b)["history"]]


@pytest.mark.parametrize("by,later", [(AUTO, False), ("human:t", True)])
def test_a_start_no_person_made_or_from_before_the_wait_still_waits(proj, run, calm, by, later):
    a, b = _ticket(run, "First"), _ticket(run, "After the first")
    runs_live._queue_for_slot(proj, b, by, "start please")
    assert run("wait", b, "--on", f"ticket:{a}", "--by", "human:t")[0] == 0
    if later:  # the wait was set after the person's start: the newer word counts
        at = runs._iso(time.time() + 60)
        tickets.apply_op(proj, b, lambda t: t["waiting_on"].update(at=at), by="human:t")
    assert runs_live.waiting_line(proj) == []


def test_a_helpers_run_start_of_a_ticket_that_waits_until_later_is_kept(proj, run, calm, monkeypatch):
    """ORCH-7011: `orch run start` by a helper said "starts by itself when that passes", and the line left
    the ticket out, as it waited until the next morning."""
    monkeypatch.setattr(adapters, "missing_program", lambda *a, **kw: None)  # no claude on a test machine
    monkeypatch.setattr(runs_start, "_wait_for_tool", lambda *a, **kw: None)
    config.set_key(proj, "workspace", "agent", "claude")
    monkeypatch.setattr(runs_live, "_too_soon", lambda root: True)  # other helpers are just starting
    b = _ticket(run, "Waits until tomorrow")
    assert run("wait", b, "--until", "2099-01-02 09:00", "--by", "human:t")[0] == 0
    code, out, err = run("run", "start", b, "--json", "--by", "agent:claude")
    assert code == 2 and json.loads(out).get("pending") is True and "starts by itself" in err, (out, err)
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]
    assert run("run", "start", b, "--by", "agent:claude")[0] == 2  # asked again: one place, said once
    assert [h["text"] for h in tickets.load(proj, b)["history"]].count(runs_live.START_KEPT) == 1
    started = []
    monkeypatch.setattr(runs_live, "_too_soon", lambda root: False)
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid) or {"run": "r"})
    assert runs_live.start_waiting(proj) == [b] and started == [b]


def test_a_persons_start_over_a_wait_until_a_time_is_kept(proj, run, calm):
    """ORCH-7011: a time wait says nothing about when it was set, so a person's start was left out too."""
    b = _ticket(run)
    assert run("wait", b, "--until", "2099-01-02 09:00", "--by", "human:t")[0] == 0
    runs_live._queue_for_slot(proj, b, "human:t", "start please")
    assert [t for t, _ in runs_live.waiting_line(proj)] == [b]
    assert run("wait", b, "--until", "2099-02-02 09:00", "--by", "human:t")[0] == 0  # a newer wait counts
    assert runs_live.waiting_line(proj) == []
