"""ORCH-3558: 'No helper started on it, so it is back in To do' about 5 times a day, and the dispatcher
writing the same 'could not start a helper here' line on every pass (14 times on one ticket).

Causes found in the ticket histories since 2 Dec: a cleared wait put the ticket back in Working with no start
(fixed by ORCH-4047); a freed hand claim left the ticket Working while an answer waited, so the orphan sweep
moved it minutes later saying no helper had ever started; a session of its own (no run, no claim) set its
ticket Working and the orphan sweep took it back to To do while it worked, where the dispatcher then tried to
start it on every pass."""

import time

import pytest

from orch import config, dispatcher, holders, runs, runs_live, tend, tickets
from orch.errors import Refused

H = 3600
NOW = 1_800_000_000.0


def _texts(proj, tid):
    return [h["text"] for h in tickets.load(proj, tid)["history"]]


def _session(proj, tid, monkeypatch, at=None):
    """A session outside orch's runs wrote on tid and still runs (holders.touch would note it so)."""
    at = time.time() if at is None else at
    holders._write(
        proj, {tid: {"by": "agent:claude", "tool": "claude", "at": at, "pid": 4242, "started": "x"}}
    )
    monkeypatch.setattr(holders, "_alive", lambda note: True)


# ---------------------------------------------------------------- a freed claim


def test_a_freed_claim_with_waiting_input_is_to_do_at_once_and_never_says_no_helper_started(
    proj, new_ticket, monkeypatch
):
    """On 14 Dec five tickets freed from old claims had a phone answer of 10 Dec waiting: they stayed Working
    and the orphan sweep said four minutes later that no helper had started. The input stays queued."""
    monkeypatch.setattr(tend, "plan", lambda root, now=None: [])
    tid = new_ticket()
    runs.claim(proj, tid, "agent:copilot", "generic", hand=True, claimant=None)
    runs.pending_add(proj, tid, "human:t", "answer", "Answer to your question q1")
    at = time.time() + 25 * H
    tend.run(proj, now=at)
    assert tickets.load(proj, tid)["status"] == "ready"
    assert runs.undelivered(proj, tid)
    assert runs.settle_orphan(proj, tid, at=at + 600) is False
    assert tickets.NOT_STARTED_TEXT not in _texts(proj, tid)


# ---------------------------------------------------------------- the orphan sweep


def test_the_orphan_sweep_leaves_a_ticket_alone_while_its_own_session_works_on_it(
    proj, new_ticket, monkeypatch
):
    tid = new_ticket()
    tickets.set_status(proj, tid, "active", "agent:claude")
    _session(proj, tid, monkeypatch)
    assert runs.settle_orphan(proj, tid, at=time.time() + 600) is False
    assert tickets.load(proj, tid)["status"] == "active"
    assert tickets.NOT_STARTED_TEXT not in _texts(proj, tid)


def test_the_orphan_sweep_still_moves_it_once_that_session_is_gone(proj, new_ticket, monkeypatch):
    tid = new_ticket()
    tickets.set_status(proj, tid, "active", "agent:claude")
    _session(proj, tid, monkeypatch)
    monkeypatch.setattr(holders, "_alive", lambda note: False)
    assert runs.settle_orphan(proj, tid, at=time.time() + 600) is True
    assert tickets.load(proj, tid)["status"] == "ready"


# ---------------------------------------------------------------- the dispatcher


@pytest.fixture
def calm(monkeypatch):
    monkeypatch.setattr(dispatcher, "working", lambda root: 0)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="": None)
    monkeypatch.setattr(dispatcher, "_load", lambda: (1.0, 8))


def _on(proj):
    config.set_dispatcher(proj, True)
    config.set_auto_max(proj, "10")
    config.set_dispatcher_helpers(proj, "1")


def _ready(proj, title):
    t = tickets.create(proj, title, "human:tester")
    tickets.set_status(proj, t["id"], "ready", "human:tester")
    return t["id"]


def test_the_dispatcher_skips_a_ticket_its_own_session_works_on(proj, calm, monkeypatch):
    _on(proj)
    tid = _ready(proj, "Worked by hand")
    _session(proj, tid, monkeypatch)
    assert dispatcher.why_not(proj, tickets.load(proj, tid)) == "a session of its own works on it"
    assert tid not in [c["ticket"] for c in dispatcher.candidates(proj)]


def test_the_dispatcher_writes_the_same_refusal_once_whatever_minutes_it_names(proj, calm, monkeypatch):
    _on(proj)
    tid = _ready(proj, "Refused every pass")
    why = {"text": "No helper started: agent:claude works on this ticket (last write 15:48, 16 min ago)"}

    def start(root, t, by, **kw):
        raise Refused(why["text"])

    monkeypatch.setattr(runs, "start", start)
    for minutes in (16, 21, 26, 31):
        why["text"] = (
            f"No helper started: agent:claude works on this ticket (last write 15:48, {minutes} min ago)"
        )
        dispatcher.run(proj, now=NOW)
    said = [x for x in _texts(proj, tid) if x.startswith(dispatcher.NOT_STARTED)]
    assert len(said) == 1

    why["text"] = "This ticket already ran 20 times on its own today"  # a new reason is said again
    dispatcher.run(proj, now=NOW)
    said = [x for x in _texts(proj, tid) if x.startswith(dispatcher.NOT_STARTED)]
    assert len(said) == 2 and said[-1].endswith("20 times on its own today")


def test_only_clock_times_and_ages_are_ignored_when_comparing_reasons():
    assert dispatcher._same("last write 9:05, 2 h 5 min ago", "last write 11:40, 1 h ago")
    assert dispatcher._same("last write 15:48, just now", "last write 15:49, 3 min ago")
    assert not dispatcher._same("ORCH-3558 holds it", "ORCH-3560 holds it")
    assert not dispatcher._same("3 of 5 helpers", "5 of 5 helpers")


def test_after_a_start_the_dispatcher_says_a_new_refusal_again(proj, calm, monkeypatch):
    _on(proj)
    tid = _ready(proj, "Started once")
    tickets.log(proj, tid, f"{dispatcher.NOT_STARTED} a login is missing", dispatcher.BY)
    tickets.log(proj, tid, "Started by the dispatcher: 1 of 1 helpers working (on pace).", dispatcher.BY)
    monkeypatch.setattr(runs, "start", lambda *a, **k: (_ for _ in ()).throw(Refused("a login is missing")))
    dispatcher.run(proj, now=NOW)
    said = [x for x in _texts(proj, tid) if x.startswith(dispatcher.NOT_STARTED)]
    assert len(said) == 2
