"""ORCH-5007: six faults in how helpers start, run, wait and stop, found by reading. One test each; a fake
terminal, no real session or agent."""

import os
import signal
import subprocess
import time

import pytest

from orch import config, runs, runs_live, tend, tickets

pytestmark = pytest.mark.skipif(os.name == "nt", reason="in-process wrapper and POSIX child processes")
RULE = "\u2500" * 60


@pytest.fixture
def keep_signals():
    old = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, old)


@pytest.fixture
def child():
    procs = []

    def make():
        p = subprocess.Popen(["sleep", "120"])
        procs.append(p)
        return p.pid

    yield make
    for p in procs:
        p.kill()
        p.wait()


class Tmux:
    """A pane with an input box between two rules; keys are recorded, nothing runs."""

    def __init__(self):
        self.box = ""
        self.keys = []

    def __call__(self, root, *args, timeout=20):
        out = ""
        if args[0] == "capture-pane":
            out = f"{RULE}\n> {self.box}\n{RULE}\n"
            if ";" in args:
                out += "@@orch 0 1 2 0 1 200\n"
        elif args[0] == "send-keys":
            self.keys.append(args[3:])
        return subprocess.CompletedProcess(args, 0, out, "")


def _live(proj, new_ticket, monkeypatch, state):
    fake = Tmux()
    monkeypatch.setattr(runs_live, "tmux", fake)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, t: True)
    monkeypatch.setattr(runs_live, "PASTE_DELAY", 0)
    tid = new_ticket()
    runs.claim(proj, tid, "human:tester", "claude", "live", pid=os.getpid())
    rec = runs.read(proj, tid)
    rec["up"] = True
    rec["live"] = {"state": state, "since": tickets.now()}
    runs._write(proj, rec)
    return tid, rec["run"], fake


def _since(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


def _agent(proj, command):
    config.add_agent(proj, "fake", command, approve=True)
    config.set_key(proj, "workspace", "agent", "fake")


# 1 ---------------------------------------------------------------- the watcher's one fresh start in 6 hours


def test_a_reminder_after_a_fresh_start_keeps_the_time_of_that_start(proj, new_ticket, child, monkeypatch):
    """The watcher started a helper fresh an hour ago; the new run sits idle and is reminded. The reminder
    must keep the time of the fresh start: without it the next pass starts the helper fresh again, and again
    every ten minutes, although one fresh start per ticket in six hours is the rule."""
    started = []
    monkeypatch.setattr(
        runs, "start", lambda root, tid, by, **kw: started.append(tid) or {"run": "r_fresh0001"}
    )
    monkeypatch.setattr(runs_live, "send", lambda *a, **k: {"delivered": True})
    tid = new_ticket()
    tickets.apply_op(proj, tid, lambda t: t.update(status="active"), by="agent:x")
    runs._write(
        proj,
        {
            "schema": "orch.run/1", "ticket": tid, "run": "r_second001", "by": "human:tester",
            "agent": "generic", "mode": "live", "pid": child(), "started_at": _since(3600),
            "renewed_at": _since(3600), "live": {"state": "idle", "since": _since(61 * 60)},
        },
    )  # fmt: skip
    tend._write_state(proj, {tid: {"restarted_at": _since(3600)}})
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["nudge"]
    assert "restarted_at" in tend._read_state(proj)[tid]
    later = tend.run(proj, now=time.time() + 11 * 60)
    assert [a["action"] for a in later["actions"]] == ["leave"]
    assert started == []


# 2 ---------------------------------------------------------------- a waiting message is not "seen" by chance


def test_a_message_whose_words_only_occur_inside_a_shown_line_stays_waiting(
    proj, run, new_ticket, monkeypatch
):
    tid = new_ticket()
    rec = runs.claim(proj, tid, "human:t", "claude", mode="live", pid=os.getpid())
    item = runs.pending_add(proj, tid, "human:t", "message", "no")
    assert run("log", tid, "Added the notes from Monday", "--by", "human:t")[0] == 0
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    shown = runs.footer(proj, None)
    assert shown and "notes from Monday" in shown
    # "no" was never shown to the helper as a message: `orch run input` must still hand it over
    assert [i["id"] for i in runs.undelivered(proj, tid)] == [item["id"]]


def test_a_change_request_the_helper_saw_in_the_footer_is_not_handed_over_again(
    proj, new_ticket, monkeypatch
):
    """ORCH-1775 still holds for a change request: History shows it as "Asked for changes: <note>", the queue
    holds the note alone. The helper at work saw that line, so `orch run input` must not repeat the note."""
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)  # a person asks, whoever runs the tests
    tid = new_ticket()
    rec = runs.claim(proj, tid, "human:t", "claude", mode="live", pid=os.getpid())
    tickets.apply_op(proj, tid, lambda t: t.update(status="review"), by="agent:x")
    tickets.ask_for_changes(proj, tid, "Make the header blue", "human:t")
    assert [i["text"] for i in runs.undelivered(proj, tid)] == ["Make the header blue"]
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    shown = runs.footer(proj, None)
    assert shown and "Asked for changes: Make the header blue" in shown
    assert runs.undelivered(proj, tid) == []


def test_a_reviewer_send_back_the_helper_saw_in_the_footer_is_not_handed_over_again(
    proj, new_ticket, monkeypatch
):
    """The same for the Reviewer's send-back: History shows "Sent back by the Reviewer: <note>"."""
    tid = new_ticket()
    rec = runs.claim(proj, tid, "human:t", "claude", mode="live", pid=os.getpid())
    tickets.apply_op(proj, tid, lambda t: t.update(status="review"), by="agent:x")
    tickets.ask_for_changes(proj, tid, "The test is missing", tickets.REVIEWER)
    assert [i["text"] for i in runs.undelivered(proj, tid)] == ["The test is missing"]
    monkeypatch.setenv("ORCH_RUN", rec["run"])
    monkeypatch.setenv("ORCH_TICKET", tid)
    shown = runs.footer(proj, None)
    assert shown and "Sent back by the Reviewer: The test is missing" in shown
    assert runs.undelivered(proj, tid) == []


# 3 ---------------------------------------------------------------- an agent that cannot start is tried once


def test_an_agent_that_cannot_be_started_is_tried_once_per_run(proj, new_ticket, keep_signals):
    _agent(proj, "/nonexistent/agent {prompt}")
    tid = new_ticket()
    rec = runs.claim(proj, tid, "human:t", "fake", pid=os.getpid())
    item = runs.pending_add(proj, tid, "human:t", "message", "Also add October")
    runs.wrap(proj, rec["run"], tid, "fake", ["/nonexistent/agent", "x"])
    errors = [
        h["text"]
        for h in tickets.load(proj, tid)["history"]
        if h.get("text", "").startswith("The helper stopped with an error")
    ]
    assert len(errors) == 1, f"{len(errors)} failed starts in one run"
    assert [i["id"] for i in runs.undelivered(proj, tid)] == [item["id"]]  # it waits for the next start
    assert runs.read(proj, tid) is None


# 4 ---------------------------------------------------------------- a start in line keeps its model


def test_a_start_that_waits_in_line_keeps_its_model(proj, new_ticket, monkeypatch):
    _agent(proj, "/bin/echo {prompt}")
    tid = new_ticket()
    monkeypatch.setattr(runs_live, "_held", lambda *a, **k: None)
    monkeypatch.setattr(runs_live, "_full", lambda root: 1)
    with pytest.raises(runs.Busy):  # as the security review's start does at the helper limit
        runs.start(proj, tid, "human:tester", mode="oneshot", model="opus")
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    seen = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: seen.append(kw) or {})
    assert runs_live.start_waiting(proj) == [tid]
    assert seen == [{"mode": "oneshot", "model": "opus"}]
    assert runs_live.again("live", model="opus") == {"mode": "live", "model": "opus"}  # the live start's line


# 5 ---------------------------------------------------------------- the reason orch waits to type goes


def test_the_reason_orch_waits_to_type_goes_once_the_helper_works(proj, new_ticket, monkeypatch):
    tid, run_id, fake = _live(proj, new_ticket, monkeypatch, "idle")
    fake.box = "a half typed prompt"  # the person is typing in the window
    runs_live.send(proj, tid, "human:tester", "please also do X")
    assert runs.read(proj, tid)["hold"]["why"] == "text"
    fake.box = ""  # the person pressed Enter: their prompt went in
    runs_live.event(proj, "working", run_id, tid, None)
    rec = runs.read(proj, tid)
    assert "hold" not in rec
    assert "clear the text" not in runs_live.line(rec, proj)


# 6 ---------------------------------------------------------------- a run card's answer reaches the helper


def test_the_answer_of_a_run_card_reaches_a_helper_at_work(proj, new_ticket, monkeypatch):
    """The run card's callers (orch review run, the card's terminal window) pass the question without its
    text and swallow a KeyError: the helper at work never heard that its card was answered."""
    tid, _, _ = _live(proj, new_ticket, monkeypatch, "working")
    runs_live.pass_answer(proj, tid, {"id": "q1", "answer": "Ran it: ok", "decision": None}, "human:tester")
    waiting = [i["text"] for i in runs.undelivered(proj, tid) if i.get("kind") == "answer"]
    assert waiting == ["Answer to your question q1: Ran it: ok"]
