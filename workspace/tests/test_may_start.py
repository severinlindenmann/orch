"""ORCH-4929: whether a helper may start now is decided in one place (runs_live.may_start). Every door gives
the same answer for the same state: a one-step and a live start, the line, the dispatcher, and the words Home
and `orch run status` show."""

import pytest

from orch import cli_run, config, dispatcher, runs, runs_live, tickets

AUTO, PERSON = runs_live.AUTOMATION_BY, "human:tester"
BUSY = "the computer is busy (load 20.0 on 8 cores)"
VERY = "the computer is very busy"

# state: (what is patched, held for orch's own start, held for a person's start)
STATES = {
    "calm": ({}, None, None),
    "limit": ({"_full": 3}, "3 helpers are working at once, the most you allowed", "3 helpers are working"),
    "busy": ({"_load": (20.0, 8)}, BUSY, None),
    "very busy": ({"_load": (90.0, 8), "_processes": [(800.0, "cargo")]}, VERY, VERY),
    "usage limit": ({"limitstop": "the usage limit is reached"}, "the usage limit is reached", None),
    "just started": ({"_too_soon": True}, runs_live.JUST_STARTING, None),
    "orch's own number": ({"auto_max": 0}, "the most orch starts by itself", None),
}


@pytest.fixture
def state(proj, monkeypatch):
    from orch import limitstop

    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)

    def go(name):
        have, own, person = STATES[name]
        monkeypatch.setattr(runs_live, "_full", lambda root: have.get("_full"))
        monkeypatch.setattr(runs_live, "_load", lambda: have.get("_load", (1.0, 8)))
        monkeypatch.setattr(runs_live, "_processes", lambda: have.get("_processes"))
        monkeypatch.setattr(runs_live, "_too_soon", lambda root: have.get("_too_soon", False))
        monkeypatch.setattr(limitstop, "held_words", lambda root, src=None: have.get("limitstop"))
        monkeypatch.setattr(config, "auto_max", lambda root: have.get("auto_max", 3))
        return own, person

    return go


@pytest.fixture
def claimed(monkeypatch):
    """A start that gets as far as its claim went through every hold; nothing is spawned."""

    class Went(Exception):
        pass

    def claim(*a, **kw):
        raise Went

    monkeypatch.setattr(runs, "claim_routed", claim)
    return Went


def _door(fn, went):
    """The reason this door holds the start with, or None when it goes."""
    try:
        fn()
    except went:
        return None
    except runs.Busy as e:
        assert e.extra["pending"] is True
        return e.extra.get("held") or str(e)
    raise AssertionError("neither started nor waiting")


@pytest.mark.parametrize("name", STATES)
@pytest.mark.parametrize("by", [AUTO, PERSON])
def test_every_door_gives_the_same_answer(proj, new_ticket, state, claimed, child_trust, name, by):
    want = state(name)[by == PERSON]
    tid = new_ticket("Work")
    config.add_agent(proj, "stub", "true {prompt}", approve=True)
    config.set_key(proj, "workspace", "agent", "stub")
    hold = runs_live.may_start(proj, tid, by)
    got = {
        "may_start": hold and hold.why,
        "one step": _door(lambda: runs.start(proj, tid, by, mode="oneshot"), claimed),
    }
    if name == "usage limit":  # ORCH-4784: the limit of the one account it would run on; the start knows it
        assert got.pop("may_start") is None
    if want is not None:  # it waits in line now: the words for it say the same
        got["run status"] = cli_run._line_place(proj, tid, [tid])["why"]
        line = runs_live.line_status(proj)
        got["home"] = line["why"]
        assert line["limit"] == STATES[name][0].get("_full")
        if name == "just started":  # it passes within seconds: Home does not name it
            assert got.pop("home") is None
    for door, why in got.items():
        assert (why is None) if want is None else (why and want in why), (door, why)


@pytest.mark.parametrize("name", STATES)
def test_the_line_and_the_dispatcher_start_only_when_it_says_so(proj, new_ticket, state, monkeypatch, name):
    own, _ = state(name)
    tid = new_ticket("In line")
    runs_live._queue_for_slot(proj, tid, AUTO, "go")
    other = new_ticket("Ready")
    tickets.set_status(proj, other, "ready", PERSON)
    calls = []
    monkeypatch.setattr(runs, "start", lambda root, t, by, **kw: calls.append(t) or {})
    assert runs_live.start_waiting(proj) == ([tid] if own is None else [])
    calls.clear()
    monkeypatch.setattr(config, "dispatcher_on", lambda root: True)
    monkeypatch.setattr(dispatcher, "working", lambda root: 0)
    dispatcher.run(proj)
    assert calls == ([other] if own is None else [])


def test_a_persons_start_in_the_line_is_paced_too_but_not_held_by_orchs_own_number(proj, new_ticket, state):
    tid = new_ticket("In line")
    state("just started")
    assert runs_live.may_start(proj, tid, PERSON) is None
    assert runs_live.may_start(proj, tid, PERSON, line=True).why == runs_live.JUST_STARTING
    state("orch's own number")
    assert runs_live.may_start(proj, tid, PERSON, line=True) is None
    assert runs_live.may_start(proj, tid, AUTO, line=True).whole_line is False  # a person's behind it may go


def test_a_start_that_takes_no_new_place_is_held_by_the_computer_only(proj, new_ticket, state):
    tid = new_ticket("Red develop")
    state("limit")
    assert runs_live.may_start(proj, tid, AUTO, free=True) is None
    state("very busy")
    assert runs_live.may_start(proj, tid, AUTO, free=True).why == VERY
