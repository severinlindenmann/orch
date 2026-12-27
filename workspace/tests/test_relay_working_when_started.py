"""ORCH-6311: after Do it on another workspace's request the automation is woken at once, and the asking side
hears Working only once a helper here has read the request; until then it hears that it was accepted."""

from __future__ import annotations

import pytest
from test_relay_client import connect, msg
from test_relay_start_rule import _old_allow

from orch import relay, runs, runs_live, tickets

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


def _helper_reads(proj, tid):
    runs.mark_delivered(proj, tid, [i["id"] for i in runs.undelivered(proj, tid)])


@pytest.mark.parametrize("word", ["Do it", "Answer only"])
def test_working_is_said_when_a_helper_read_the_request_not_at_the_yes(proj, run, rel, word):
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], word, ME, "dashboard")
    relay.apply_request_answers(proj)
    relay.apply_request_answers(proj)  # the next pass, still no helper
    assert _states(rel) == ["waiting", "accepted"]
    _helper_reads(proj, t["id"])
    assert _states(rel) == ["waiting", "accepted", "working"]
    relay.pickup_started(proj, MID, "r_abc12345")
    relay.apply_request_answers(proj)
    assert _states(rel) == ["waiting", "accepted", "working"], "once"


def test_a_start_that_only_stands_in_line_is_not_working(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    tickets.answer(proj, t["id"], q["id"], "Do it", ME, "dashboard")
    relay.apply_request_answers(proj)
    relay.pickup_started(proj, MID, "already running")  # what the loop notes for a start in line
    assert _states(rel) == ["waiting", "accepted"]
    _helper_reads(proj, t["id"])
    assert _states(rel)[-1] == "working"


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
    runs_live.pass_answer(proj, t["id"], {**q, "kind": "relay:allow", "answer": "x"}, ME, wait=False)
    assert not wake.exists()
    code, _, err = run("review", "answer", t["id"], q["id"], "--verdict", "ok", "--picked", "Do it", "--by", ME)
    assert code == 0, err
    assert wake.exists()
