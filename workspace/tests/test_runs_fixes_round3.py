"""Third round of reading how helpers start, run, wait and stop: four faults, one test each. No real
session, agent or add-on: the add-on's answer, the usage limit and the agent's turns are scripted."""

import os
import signal

import pytest

from orch import adapters, config, limitstop, runs, runs_live, startask, tickets

pytestmark = pytest.mark.skipif(os.name == "nt", reason="in-process wrapper and POSIX child processes")


@pytest.fixture
def keep_signals():
    old = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, old)


def _agent(proj, command="/bin/echo {prompt}"):
    config.add_agent(proj, "fake", command, approve=True)
    config.set_key(proj, "workspace", "agent", "fake")


def _add_on_says_wait(monkeypatch):
    def ask(*a, **k):
        raise startask.Wait("usage", "every account is full", None)

    monkeypatch.setattr(startask, "ask", ask)


def _line(proj, tid):
    """How the start that waits in line starts once it may (runs_live.again)."""
    items = [i for i in runs.undelivered(proj, tid) if i.get("via") == "slots"]
    assert len(items) == 1, items
    return items[0].get("start")


# 1 ---------------------------------------------------------------- held by an add-on: the model stays


def test_a_start_an_add_on_holds_keeps_its_model_in_line(proj, new_ticket, monkeypatch):
    """The security review's start names Opus. An add-on says wait (every account is full), so the start
    waits in line. Once it may go it must still start on Opus, not on the ticket's usual model."""
    _agent(proj)
    _add_on_says_wait(monkeypatch)
    tid = new_ticket()
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, runs_live.AUTOMATION_BY, mode="oneshot", model="opus")
    assert _line(proj, tid) == {"mode": "oneshot", "model": "opus"}


# 2 ---------------------------------------------------------------- held by a usage limit: the model stays


def test_a_start_a_usage_limit_holds_keeps_its_model_in_line(proj, new_ticket, monkeypatch):
    _agent(proj)
    monkeypatch.setattr(limitstop, "held_words", lambda root, src=None: "the usage limit is reached")
    tid = new_ticket()
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, runs_live.AUTOMATION_BY, mode="oneshot", model="opus")
    assert _line(proj, tid) == {"mode": "oneshot", "model": "opus"}


# 3 ---------------------------------------------------------------- input a live session did not take


def test_input_a_live_session_did_not_take_waits_in_line_for_a_one_step_run(proj, new_ticket, monkeypatch):
    """A live session gave up on its input: the input is kept with live_retry and the next start works one
    step at a time ("never a live loop"). When an add-on holds that start, the place in line must say one
    step too; "live" there opens the same kind of session again once the add-on lets it go."""
    _agent(proj)
    monkeypatch.setattr(runs_live, "available", lambda adapter: True)  # this computer could run live
    tid = new_ticket()
    item = runs.pending_add(proj, tid, "human:tester", "message", "Also add October")
    with runs.locked(proj, tid):
        items = runs._pending_read(proj, tid)
        for i in items:
            if i["id"] == item["id"]:
                i["live_retry"] = True
        runs._pending_write(proj, tid, items)
    _add_on_says_wait(monkeypatch)
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, runs_live.AUTOMATION_BY)  # as restart_after_give_up starts it
    assert _line(proj, tid) == {"mode": "oneshot"}


def test_a_start_an_add_on_holds_still_waits_for_a_live_session(proj, new_ticket, monkeypatch):
    """The guard for the test above: with no such input the held start stays a live one."""
    _agent(proj)
    monkeypatch.setattr(runs_live, "available", lambda adapter: True)
    _add_on_says_wait(monkeypatch)
    tid = new_ticket()
    with pytest.raises(runs.Busy):
        runs.start(proj, tid, runs_live.AUTOMATION_BY)
    assert _line(proj, tid) == {"mode": "live"}


# 4 ---------------------------------------------------------------- the saved conversation is gone


def test_a_fresh_start_after_a_lost_conversation_that_fails_at_once_says_why(
    proj, new_ticket, monkeypatch, keep_signals
):
    """The tool says the saved conversation does not exist, so orch starts fresh in the same run. That fresh
    start is a first start like any other: when it fails before it gets going, the ticket must wait with the
    reason (as a plain fresh start does), not go back to Ready with only a history line."""
    _agent(proj)
    tid = new_ticket()
    rec = runs.claim(proj, tid, "human:tester", "fake", pid=os.getpid())
    turns = iter([(1, "No conversation found with session ID 1234\n"), (1, "Not logged in\n")])
    monkeypatch.setattr(runs, "_run_turn", lambda *a, **k: next(turns))
    monkeypatch.setattr(adapters, "session_missing", lambda name, out, root=None: "No conversation" in out)
    planned = []

    def plan(root, t, **kw):
        planned.append(kw)
        return {"argv": ["/bin/echo", "x"], "stdin": None, "session": None, "resumed": False}

    monkeypatch.setattr(runs, "plan", plan)
    runs.wrap(proj, rec["run"], tid, "fake", ["/bin/echo", "x"], resumed=True)
    assert [p.get("fresh") for p in planned] == [True]  # one fresh start, in the same run
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting", t["status"]
    assert t["waiting_on"]["ref"] == "The helper stopped before it got going: Not logged in"
