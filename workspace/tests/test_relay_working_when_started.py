"""ORCH-6311: after Do it on another workspace's request the automation is woken at once, and the asking side
hears Working only once a helper here has read the request; until then it hears that it was accepted."""

from __future__ import annotations

import os
import threading

import pytest
from test_relay_client import connect, msg
from test_relay_start_rule import _old_allow

from orch import relay, relayask, runs, runs_live, tickets, toread

MID = "m_start00000000001"
ME = "human:me"


def _ask_us(proj, run, rel, mid=MID):
    connect(run, rel)
    rel.inbox.append(msg(mid, "text", {"text": "Can you leave four apps out?"}))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    t = tickets.load(proj, row["ticket"])
    return t, t["questions"][0]


def _states(rel):
    return [m["body"]["request_state"] for m in rel.sent if "request_state" in m["body"]]


def _starts(proj, tid, mode="oneshot"):
    return runs.claim(proj, tid, "agent:automation", "claude", mode, pid=os.getpid())["run"]


def _reads(proj, tid):
    runs.mark_delivered(proj, tid, [i["id"] for i in runs.undelivered(proj, tid)])
    # It is told beside the helper, which never waits for the relay. Wait for those threads: one marks the
    # message as given before it has sent it, and another may drop "accepted" in between (seen on Windows).
    for th in threading.enumerate():
        if th.name == "orch-tell-working":
            th.join(30)


def _helper_reads(proj, tid):
    _starts(proj, tid)
    _reads(proj, tid)


@pytest.mark.parametrize("word", ["Do it", "Answer only"])
def test_working_is_said_when_a_helper_read_the_request_not_at_the_yes(proj, run, rel, word):
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], word, ME, "dashboard")
    relay.apply_request_answers(proj)
    relay.apply_request_answers(proj)  # the next pass, still no helper
    assert _states(rel) == ["waiting", "accepted"]
    _helper_reads(proj, t["id"])
    assert _states(rel) == ["waiting", "accepted", "working"]
    toread.pickup_started(proj, MID, "r_abc12345")
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted", "working"], "once"


def test_working_is_said_when_the_one_pass_notes_the_run(proj, run, rel, monkeypatch):
    """ORCH-6255: the pass says it with `to-read --mark`, also when the helper could not tell it itself."""
    t, q = _ask_us(proj, run, rel)
    assert toread.rows(proj, relay=True) == [], "it waits for the person's Do it"
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    (row,) = toread.rows(proj, relay=True)
    ids = [i["id"] for i in row["items"]]
    monkeypatch.setattr(relayask, "tell_working_soon", lambda root: None)
    toread.mark(proj, t["id"], ids, "began")
    rid = _starts(proj, t["id"])
    _reads(proj, t["id"])
    assert _states(rel) == ["waiting", "accepted"]
    toread.mark(proj, t["id"], ids, "taken", run=rid)
    assert _states(rel) == ["waiting", "accepted", "working"]


def test_a_start_that_only_stands_in_line_is_not_working(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    toread.pickup_started(proj, MID, "already running")  # what the loop notes for a start in line
    assert _states(rel) == ["waiting", "accepted"]
    _helper_reads(proj, t["id"])
    assert _states(rel)[-1] == "working"


def test_a_live_start_that_never_gets_its_window_is_not_working(proj, run, rel):
    """It marks the request as read first: that stands in the prompt, which the helper reads by itself."""
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    rid = _starts(proj, t["id"], "live")
    with runs.locked(proj, t["id"]):
        theirs = [i["id"] for i in runs.undelivered(proj, t["id"])]
        runs._pending_add_locked(proj, t["id"], ME, "text", "The prompt", "start", None)
        runs.mark_delivered_locked(proj, t["id"], theirs)
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted"], "the window is not there yet"
    runs.release(proj, t["id"], rid)  # it could not be opened
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted"]
    _starts(proj, t["id"], "live")
    _reads(proj, t["id"])
    assert _states(rel) == ["waiting", "accepted", "working"]


def test_a_thank_you_on_a_finished_ticket_is_neither_accepted_nor_working(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    row = {**relay.pickups(proj)[0], "hold": None, "not_started": relay.CLOSING_WHY}
    assert relayask.request_state(proj, t["id"], row) is None


def test_a_request_the_rule_starts_is_accepted_first_too(proj, run, rel):
    connect(run, rel)
    _old_allow(proj)
    rel.inbox.append(msg(MID, "text", {"text": "Can you leave four apps out?"}))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    assert _states(rel) == ["accepted"]
    _helper_reads(proj, row["ticket"])
    assert _states(rel) == ["accepted", "working"]


def test_a_ticket_closed_before_any_helper_never_says_working(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    tickets.apply_op(proj, t["id"], lambda tk: tk.update(status="dropped"), by=tickets.SYSTEM)
    relay.apply_request_answers(proj)
    assert "working" not in _states(rel)
    assert not any(r.get("accepted") for r in relay.pickups(proj))


def test_do_it_wakes_the_automation_and_a_helpers_answer_or_another_card_does_not(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    wake = runs.wake_path(proj)
    runs_live.pass_answer(proj, t["id"], {**q, "answer": "Do it"}, "agent:claude", wait=False)
    runs_live.pass_answer(proj, t["id"], {**q, "kind": "plain", "answer": "x"}, ME, wait=False)
    assert not wake.exists()
    said = ("--verdict", "ok", "--picked", "Do it", "--by", ME)
    code, _, err = run("review", "answer", t["id"], q["id"], *said)
    assert code == 0, err
    assert wake.exists()


def test_do_it_on_a_handed_over_task_wakes_the_automation_too(proj, run, rel):
    """ORCH-6414: the task waited for the automation's next round, up to a minute after the person's Do it."""
    connect(run, rel)
    rel.inbox.append(msg(MID, "delegate", {"title": "Print the flyer", "text": "10 copies."}))
    run("relay", "inbox")
    (t,) = [x for x in tickets.list_all(proj) if any(q.get("kind") == "relay:allow" for q in x["questions"])]
    q = next(q for q in t["questions"] if q.get("kind") == "relay:allow")
    wake = runs.wake_path(proj)
    assert not wake.exists()
    said = ("--verdict", "ok", "--picked", q["options"][0], "--by", ME)
    code, _, err = run("review", "answer", t["id"], q["id"], *said)
    assert code == 0, err
    assert wake.exists()


def test_go_on_wakes_the_automation_too(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    runs_live.pass_answer(proj, t["id"], {**q, "kind": "relay:loop", "answer": "Go on"}, ME, wait=False)
    assert runs.wake_path(proj).exists()
