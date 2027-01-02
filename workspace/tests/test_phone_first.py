"""ORCH-6910: a message from the person's iPhone starts its helper at once, and is first in line when a
start has to wait (before, it waited behind the helper limit and every ticket already in line)."""

import json
import os
import time

import pytest

from orch import config, history, people, phone_first, runs, runs_live, tickets

AUTO = runs_live.AUTOMATION_BY
PHONE = "ph_abcdefghij"


def _ticket(run, title="Work"):
    return json.loads(run("ticket", "new", title, "--json", "--by", "human:t")[1])["id"]


def _busy(proj, run, n):
    for _ in range(n):
        runs.claim(proj, _ticket(run), AUTO, "claude", "live", pid=os.getpid())


def _worked(proj, tid):
    """A helper ran on the ticket and ended, as its wrapper records it."""
    rec = runs.claim(proj, tid, AUTO, "claude", "live", pid=os.getpid())
    tickets.run_started(proj, tid, rec["run"], "claude")
    runs.release(proj, tid, rec["run"])


def _new_phone_ticket(proj, run, title="From the phone"):
    tid = _ticket(run, title)
    tickets.ext_set(proj, tid, "relay", json.dumps({"origin": "phone", "from": PHONE}), "human:t")
    return tid


def _phone_text(proj, run):
    tid = _ticket(run, "Older work")
    runs.pending_add(proj, tid, "Sam", "message", "please go on", "phone", phone=PHONE)
    return tid


@pytest.fixture
def calm(monkeypatch):
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "busy_words", lambda *a, **k: None)
    monkeypatch.setattr(runs_live, "_keeps_busy", lambda root, rec: False)


@pytest.mark.parametrize("make", [_new_phone_ticket, _phone_text])
def test_a_phone_message_is_waiting(proj, run, make):
    assert phone_first.waiting(proj, make(proj, run))


def test_other_work_is_not_a_phone_message(proj, run):
    tid = _ticket(run)
    assert not phone_first.waiting(proj, tid)
    runs.pending_add(proj, tid, "human:t", "message", "from the computer", "dashboard")
    assert not phone_first.waiting(proj, tid)


def test_a_phone_ticket_is_first_only_until_its_first_helper(proj, run):
    tid = _new_phone_ticket(proj, run)
    runs.claim(proj, tid, AUTO, "claude", "live", pid=os.getpid())
    assert not phone_first.waiting(proj, tid)


def test_phone_starts_are_first_in_line(proj, run, calm):
    early = _ticket(run, "Waiting since long")
    tickets.apply_op(proj, early, lambda t: t.update(priority="high"), by="human:t")
    runs_live._queue_for_slot(proj, early, AUTO, "go", "high")
    phone = _new_phone_ticket(proj, run)
    runs_live._queue_for_slot(proj, phone, AUTO, "go")
    assert [t for t, _ in runs_live.waiting_line(proj)] == [phone, early]


def test_the_line_starts_a_phone_ticket_over_the_helper_limit(proj, run, calm, monkeypatch):
    config.set_key(proj, "workspace", "live_max", 2)
    _busy(proj, run, 2)
    other = _ticket(run, "Other")
    runs_live._queue_for_slot(proj, other, AUTO, "go")
    phone = _new_phone_ticket(proj, run)
    runs_live._queue_for_slot(proj, phone, AUTO, "go")
    started = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid) or {"run": "r"})
    assert runs_live.line_status(proj)["why"] is None
    runs_live.start_waiting(proj)
    assert started == [phone]  # the other one still waits for a place


def test_a_phone_start_stops_at_a_few_over_the_limit(proj, run, calm, monkeypatch):
    config.set_key(proj, "workspace", "live_max", 2)
    _busy(proj, run, 2 + runs_live.HARD_EXTRA)
    phone = _new_phone_ticket(proj, run)
    runs_live._queue_for_slot(proj, phone, AUTO, "go")
    started = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid) or {"run": "r"})
    assert not phone_first.room(proj)
    runs_live.start_waiting(proj)
    assert started == []


def test_a_busy_computer_still_holds_a_phone_start(proj, run, calm, monkeypatch):
    monkeypatch.setattr(runs_live, "_pressure", lambda root: "the computer is very busy")
    phone = _new_phone_ticket(proj, run)
    runs_live._queue_for_slot(proj, phone, AUTO, "go")
    started = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(tid) or {"run": "r"})
    runs_live.start_waiting(proj)
    assert started == []
    assert runs_live.line_status(proj)["why"] == "the computer is very busy"


@pytest.mark.parametrize("from_phone", [True, False])
def test_start_goes_over_the_limit_for_a_phone_message(proj, run, calm, monkeypatch, from_phone):
    config.set_key(proj, "workspace", "live_max", 2)
    _busy(proj, run, 2)
    tid = _new_phone_ticket(proj, run) if from_phone else _ticket(run)
    seen = {}

    def start_live(root, tid, by, name, **kw):
        seen.update(kw)
        return {"run": "r", "resumed": False, "mode": "live", "agent": name, "pending": True, "notes": []}

    config.set_key(proj, "workspace", "agent", "claude")
    monkeypatch.setattr(runs_live, "available", lambda a: True)
    monkeypatch.setattr(runs_live, "start_live", start_live)
    asked = []

    def ask_addons(root, tid, by, mode, name, given, notes, over_limit, *a):
        asked.append(over_limit)
        return name, None, None

    monkeypatch.setattr(runs, "_ask_addons", ask_addons)
    runs.start(proj, tid, AUTO, mode="live")
    assert seen["phone"] is from_phone
    assert asked == [False]  # an add-on's wait (Usage, Monitor) holds a phone start like any other


def test_an_ended_first_helper_stays_ended(proj, run):
    tid = _new_phone_ticket(proj, run)
    _worked(proj, tid)
    assert runs.read(proj, tid) is None and not phone_first.waiting(proj, tid)


def _answered(proj, run, via):
    tid = _ticket(run, "Older work")
    run("ask", tid, "Which one?", "--option", "A", "--option", "B", "--by", "agent:helper")
    tickets.answer(proj, tid, "q1", "A", "human:sam", via)
    return tid


def test_an_answer_from_the_phone_counts_and_one_from_the_computer_does_not(proj, run):
    assert phone_first.waiting(proj, _answered(proj, run, "phone"))
    assert not phone_first.waiting(proj, _answered(proj, run, "cli"))


def test_an_answer_a_helper_already_had_does_not_count(proj, run):
    tid = _answered(proj, run, "phone")
    _worked(proj, tid)
    assert not phone_first.waiting(proj, tid)


@pytest.mark.parametrize("make", [_new_phone_ticket, _phone_text, lambda p, r: _answered(p, r, "phone")])
def test_an_old_phone_message_is_no_longer_urgent(proj, run, monkeypatch, make):
    tid = make(proj, run)
    later = time.time() + phone_first.NEW_SECONDS + 60
    monkeypatch.setattr(phone_first.time, "time", lambda: later)
    assert not phone_first.waiting(proj, tid)


def test_a_place_in_line_that_is_no_longer_urgent_goes_back(proj, run, calm):
    early = _ticket(run, "Waiting since long")
    runs_live._queue_for_slot(proj, early, AUTO, "go", "high")
    phone = _new_phone_ticket(proj, run)
    runs_live._queue_for_slot(proj, phone, AUTO, "go")
    _worked(proj, phone)
    assert [t for t, _ in runs_live.waiting_line(proj)] == [early, phone]


def test_a_one_step_phone_start_waits_on_a_busy_computer(proj, run, calm, monkeypatch):
    config.set_key(proj, "workspace", "agent", "claude")
    monkeypatch.setattr(runs_live, "_pressure", lambda root: "the computer is very busy")
    tid = _new_phone_ticket(proj, run)
    with pytest.raises(runs.Busy, match="very busy"):
        runs.start(proj, tid, AUTO, mode="oneshot")
    assert [t for t, _ in runs_live.waiting_line(proj)] == [tid]


def test_the_ceiling_is_looked_at_again_when_the_place_is_taken(proj, run, calm, monkeypatch):
    monkeypatch.setattr(phone_first, "room", lambda root: False)
    tid = _new_phone_ticket(proj, run)
    queued = []
    with (
        pytest.raises(runs.Busy, match="extra helpers"),
        runs_live.auto_place(proj, tid, AUTO, queued.append, phone=True),
    ):
        pass
    assert queued


def test_a_managed_start_is_still_checked_when_it_takes_an_extra_place(proj, run, calm, monkeypatch):
    tid = _new_phone_ticket(proj, run)
    seen = []
    monkeypatch.setattr(runs_live, "refuse_managed", lambda root, t, by: seen.append(by))
    with runs_live.auto_place(proj, tid, runs_live.MANAGER_BY, lambda why: None, phone=True):
        pass
    assert seen == [runs_live.MANAGER_BY]


@pytest.mark.parametrize("module,check", [(history, "answer_proven"), (people, "answer_still_ok")])
def test_an_answer_orch_cannot_stand_behind_does_not_count(proj, run, monkeypatch, module, check):
    tid = _answered(proj, run, "phone")
    monkeypatch.setattr(module, check, lambda *a, **k: False)
    assert not phone_first.waiting(proj, tid)


# ------------------------------------------------------------------ ORCH-7021: the page through the relay


PAGE = "human:relay.rp_abcdefghijklmnop"


@pytest.fixture
def let_in(monkeypatch):
    may = {"start": True}
    monkeypatch.setattr(people, "person_may", lambda root, by, *rights: may["start"])
    return may


def _page_answer(proj, run):
    tid = _ticket(run, "A question")
    run("ask", tid, "Which one?", "--option", "A", "--option", "B", "--by", "agent:helper")
    tickets.answer(proj, tid, "q1", "A", PAGE, "dashboard")
    return tid


def _page_ticket(proj, run):
    os.environ["ORCH_VIA"] = "dashboard"  # as the page's server calls orch
    try:
        return tickets.create(proj, "From the page", by=PAGE)["id"]
    finally:
        del os.environ["ORCH_VIA"]


def _page_text(proj, run):
    tid = _ticket(run, "Older work")
    runs.pending_add(proj, tid, PAGE, "message", "please go on", "dashboard")
    return tid


@pytest.mark.parametrize("make", [_page_answer, _page_ticket, _page_text])
def test_the_page_through_the_relay_is_first_like_the_app(proj, run, calm, let_in, monkeypatch, make):
    config.set_key(proj, "workspace", "live_max", 2)
    _busy(proj, run, 2)
    runs_live._queue_for_slot(proj, _ticket(run, "Automatic work"), AUTO, "go")
    tid = make(proj, run)
    assert phone_first.waiting(proj, tid)
    runs_live._queue_for_slot(proj, tid, AUTO, "go")
    started = []
    monkeypatch.setattr(runs, "start", lambda root, t, by, **kw: started.append(t) or {"run": "r"})
    runs_live.start_waiting(proj)
    assert started == [tid]


def test_who_may_not_start_here_is_not_first(proj, run, let_in):
    let_in["start"] = False
    for make in (_page_answer, _page_ticket):
        assert not phone_first.waiting(proj, make(proj, run))


def test_a_ticket_made_on_the_page_is_urgent_for_a_few_minutes(proj, run, let_in, monkeypatch):
    tid = _page_ticket(proj, run)
    assert phone_first.waiting(proj, tid)
    now = time.time()
    monkeypatch.setattr(phone_first.time, "time", lambda: now + phone_first.NEW_ON_PAGE + 5)
    assert not phone_first.waiting(proj, tid)
