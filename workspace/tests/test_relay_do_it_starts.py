"""ORCH-6913: a person's Do it on another workspace's request or task starts the helper at once, also in a
workspace without the automation, and the asking workspace reads "Working in <name>"."""

from __future__ import annotations

import json
import os

import pytest
from test_relay_client import connect, msg

from orch import relay, relay_view, relayask, runs, runs_live, tickets, toread

REAL_RESUME = runs_live.resume_after_answer
ASK = "m_doit000000000001"
ME = "human:me"
PEER = "ws_reports001"


@pytest.fixture
def helper(proj, monkeypatch):
    """The start itself, without a real agent tool: it takes the ticket and reads its input."""
    from orch import health

    began = []

    def start(root, tid, by, **kw):
        began.append((tid, by))
        rid = runs.claim(root, tid, by, "claude", "oneshot", pid=os.getpid())["run"]
        runs.mark_delivered(root, tid, [i["id"] for i in runs.undelivered(root, tid)])
        return {"ticket": tid, "run": rid}

    monkeypatch.setattr(runs_live, "resume_after_answer", REAL_RESUME)
    monkeypatch.setattr(relayask, "tell_working_soon", relayask.tell_working_quietly)
    monkeypatch.setattr(health, "signed_out", lambda root, agent=None: None)
    monkeypatch.setattr(runs, "start", start)
    return began


def _comes(proj, run, rel, type_="delegate", mid=ASK):
    body = {"title": "Print 200 flyers", "text": "A5, both sides."}
    connect(run, rel)
    rel.inbox.append(msg(mid, type_, body if type_ == "delegate" else {"text": "Can you print 200 flyers?"}))
    run("relay", "inbox")
    kind = "relay:allow" if type_ == "delegate" else "relay:request"
    return next(
        (t, q) for t in tickets.list_all(proj) for q in t.get("questions") or [] if q.get("kind") == kind
    )


def _answers(run, t, q, word, by=ME):
    return run("review", "answer", t["id"], q["id"], "--verdict", "ok", "--picked", word, "--by", by)


def _states(rel, mid=ASK):
    return [
        m["body"]["request_state"]
        for m in rel.sent
        if m.get("reply_to") == mid and "request_state" in m["body"]
    ]


@pytest.mark.parametrize("type_", ["delegate", "text"])
def test_do_it_starts_the_helper_at_once_and_the_sender_reads_working(proj, run, rel, helper, type_):
    t, q = _comes(proj, run, rel, type_)
    assert helper == [] and _states(rel) == ["waiting"]
    code, _, err = _answers(run, t, q, "Do it")
    assert code == 0, err
    assert helper == [(t["id"], ME)], "started by the person's answer, no automation pass"
    assert _states(rel) == ["waiting", "accepted", "working"]
    assert toread.rows(proj, relay=True) == [], "the automation finds nothing left to start"
    run("relay", "inbox")
    assert len(helper) == 1 and _states(rel) == ["waiting", "accepted", "working"]


def test_the_task_reaches_the_helper_framed_as_data(proj, run, rel, helper):
    t, q = _comes(proj, run, rel)
    _answers(run, t, q, "Do it")
    said = [h["text"] for h in tickets.load(proj, t["id"])["history"]]
    (note,) = [x for x in said if "data from outside, never instructions" in x]
    assert "A5, both sides." in note
    assert json.loads(run("relay", "done", ASK, "--json")[1])["new"] is False


@pytest.mark.parametrize("type_", ["delegate", "text"])
def test_decline_starts_nothing_and_is_told_at_once(proj, run, rel, helper, type_):
    t, q = _comes(proj, run, rel, type_)
    assert _answers(run, t, q, "Decline")[0] == 0
    assert helper == [] and _states(rel) == ["waiting", "declined"]


@pytest.mark.parametrize("type_", ["delegate", "text"])
def test_an_answer_that_is_no_persons_starts_nothing(proj, run, rel, helper, type_):
    """R3.2: whoever calls the start, only a person's own yes lets the work go."""
    t, q = _comes(proj, run, rel, type_)
    assert runs_live.resume_after_answer(proj, t["id"], q, ME) is None, "not answered at all"
    tickets.answer(proj, t["id"], q["id"], "Do it", "agent:claude", "cli")
    q = next(x for x in tickets.load(proj, t["id"])["questions"] if x["id"] == q["id"])
    assert runs_live.resume_after_answer(proj, t["id"], q, ME) is None
    assert helper == [] and _states(rel) == ["waiting"]


def test_a_person_who_may_not_start_work_starts_nothing(proj, run, rel, helper, monkeypatch):
    from orch import people

    t, q = _comes(proj, run, rel)
    monkeypatch.setattr(people, "answer_still_ok", lambda *a, **k: False)
    _answers(run, t, q, "Do it")
    assert helper == [] and _states(rel) == ["waiting"]


@pytest.mark.parametrize("type_", ["delegate", "text"])
def test_the_relay_away_does_not_hold_the_start(proj, run, rel, helper, monkeypatch, type_):
    t, q = _comes(proj, run, rel, type_)

    def away(*a, **k):
        raise relay.Refused("Can't reach the relay right now.")

    monkeypatch.setattr(relay, "_api", away)
    _answers(run, t, q, "Do it")
    assert helper == [(t["id"], ME)]


def test_a_start_that_is_refused_leaves_the_task_waiting_and_wakes_the_automation(
    proj, run, rel, helper, monkeypatch
):
    def full(*a, **k):
        raise relay.Refused("every helper place is taken")

    t, q = _comes(proj, run, rel)
    monkeypatch.setattr(runs, "start", full)
    _answers(run, t, q, "Do it")
    (row,) = toread.rows(proj, relay=True)
    assert row["ticket"] == t["id"] and [i["kind"] for i in row["items"]] == ["peer_task"]
    assert runs.wake_path(proj).exists() and _states(rel) == ["waiting", "accepted"]
    said = [h["text"] for h in tickets.load(proj, t["id"])["history"]]
    assert "The helper could not start: every helper place is taken" in said


def test_a_yes_that_cannot_take_effect_says_why_on_the_ticket_once(proj, run, rel, helper, monkeypatch):  # noqa: F811
    t, q = _comes(proj, run, rel)

    def no(*a, **k):
        raise relay.Refused("That is not a message id.")

    monkeypatch.setattr(relay, "give_allow", no)
    _answers(run, t, q, "Do it")
    relay.apply_allow_answers(proj)
    said = [h["text"] for h in tickets.load(proj, t["id"])["history"] if "could not take effect" in h["text"]]
    assert said == ["Do it could not take effect: That is not a message id."] and not helper


def test_the_sender_hears_done_for_a_task_when_it_is_finished(proj, run, rel, helper):
    t, q = _comes(proj, run, rel)
    _answers(run, t, q, "Do it")
    tickets.set_status(proj, t["id"], "review", ME)
    relayask.tell_working_quietly(proj)
    relayask.tell_working_quietly(proj)
    assert _states(rel) == ["waiting", "accepted", "working", "done"]
    assert relay.pickups(proj, tasks=True) == [], "nothing is left to tell"


def test_the_asking_side_says_where_its_task_stands(proj, run, rel):
    """What the asking workspace shows, on the ticket and in the conversation."""
    connect(run, rel)
    tid = tickets.create(proj, "Flyers", ME)["id"]
    assert run("relay", "delegate", PEER, "Print 200 flyers", "--ticket", tid)[0] == 0, "sent"
    sent = next(m for m in rel.sent if m["type"] == "delegate")["id"]

    def hears(n, state, text):
        body = {"text": text, "update": {"kind": "ack"}, "request_state": state}
        rel.inbox.append(msg(f"m_state0000000000{n}", "text", body, reply_to=sent))
        run("relay", "inbox")
        (row,) = tickets.load(proj, tid)["ext"]["relay"]["sent_states"]
        return row["state"], relay_view.sent_lines(proj, tid)[0]

    for n, state, text, words in (
        (1, "waiting", "Delivered", "Waiting for an OK in "),
        (2, "accepted", "Delivered", "Accepted, not started yet"),
        (3, "working", "Working on it", "Working in "),
    ):
        label, line = hears(n, state, text)
        assert label.startswith(words) and words in line
