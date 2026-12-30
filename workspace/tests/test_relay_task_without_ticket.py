"""ORCH-6779: what comes back for a task handed over for no ticket lands where it was given, in Chat.

ORCH-5124 said so for texts ("an answer never makes a ticket", docs/relay.md), but the check knew only texts.
The result of a task became a new request with Do it / Answer only / Decline. While exactly one open ticket
here had written to that workspace, it landed on that ticket, which has nothing to do with it.
"""

from __future__ import annotations

import pytest
from test_relay_file_on_asking_ticket import _result_file
from test_relay_hand_over_result import PEER, connect, msg

from orch import inbox_sorted, relay, runs, tickets

ME, HELPER = "human:me", "agent:claude"
RESULT = {"text": "Finished: Print 200 flyers\nAll printed.", "update": {"kind": "result"}}


def _order(run, rel, *more, by=HELPER, kind="delegate") -> str:
    """Hand a task (or a start) to Reports; the id of its message."""
    words = ["Print 200 flyers", "--check", "Print"] if kind == "delegate" else ["print", "200 flyers"]
    assert run("relay", kind, PEER, *words, *more, "--by", by)[0] == 0
    return [m for m in rel.sent if m["type"] == kind][-1]["id"]


def _back(run, rel, mid, order, body, type_="text", **kw) -> str:
    """Something about the task comes in, as their orch sends it: a reply link and their own ticket."""
    rel.inbox.append(msg(mid, type_, body, reply_to=order, ticket="t_theirs1", key="REP-7", **kw))
    return run("relay", "inbox")[1]


def _made(proj) -> list[dict]:
    return [t for t in tickets.list_all(proj, ext="relay") if t["ext"]["relay"].get("request_message")]


def _asks_reports(run, new_ticket) -> str:
    """The one open ticket here that wrote to Reports, about something else."""
    tid = new_ticket("Opening hours")
    assert run("relay", "send", PEER, "When do you open?", "--ticket", tid, "--by", ME)[0] == 0
    return tid


def _untouched(proj, tid) -> bool:
    return not any("Reports: " in h["text"] for h in tickets.load(proj, tid)["history"])


@pytest.mark.parametrize("other", [False, True], ids=["nothing-else-open", "another-ticket-wrote-to-them"])
@pytest.mark.parametrize("kind", ["delegate", "start"])
def test_the_result_of_a_helpers_task_goes_to_the_chat_helper(proj, run, rel, new_ticket, kind, other):
    connect(run, rel)
    tid = _asks_reports(run, new_ticket) if other else None
    out = _back(run, rel, "m_result0000000001", _order(run, rel, kind=kind), RESULT)
    assert "picked up in Chat (answer to a message sent with no ticket)" in out
    assert _made(proj) == [], "an answer never makes a ticket"
    (row,) = relay.pickups(proj, waiting=True)
    gid = tickets.general_id(proj)
    assert row["ticket"] == gid and row["general"] is True
    (told,) = runs.undelivered(proj, gid)
    assert "> All printed." in told["text"]
    assert tid is None or _untouched(proj, tid)


@pytest.mark.parametrize("other", [False, True], ids=["nothing-else-open", "another-ticket-wrote-to-them"])
def test_the_result_of_a_persons_task_stays_in_the_conversation(proj, run, rel, new_ticket, other):
    connect(run, rel)
    tid = _asks_reports(run, new_ticket) if other else None
    order = _order(run, rel, by=ME)
    out = _back(run, rel, "m_result0000000002", order, RESULT)
    assert "stays in Chat: answer to a message sent with no ticket" in out
    assert _made(proj) == [] and relay.pickups(proj) == [], "no ticket, no card, no helper"
    (item,) = [e for e in inbox_sorted.items(proj) if e["id"] == "m_result0000000002"]
    assert item["reason"] == "chat" and item["ticket"] is None
    assert relay.receipts(proj)["got"][order]["state"] == "result", "the conversation says Finished"
    assert tid is None or _untouched(proj, tid)


@pytest.mark.parametrize("by", [HELPER, ME])
def test_its_result_file_goes_the_same_way(proj, run, rel, new_ticket, by):
    connect(run, rel)
    tid = _asks_reports(run, new_ticket)
    order = _order(run, rel, by=by)
    _result_file(rel, 3, order, "flyer.pdf")
    out = run("relay", "inbox")[1]
    assert "answer to a message sent with no ticket" in out
    assert _made(proj) == [] and _untouched(proj, tid)
    assert [p["general"] for p in relay.pickups(proj)] == ([True] if by == HELPER else [])


def test_a_question_back_and_a_quiet_receipt_go_to_no_other_ticket(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = _asks_reports(run, new_ticket)
    order = _order(run, rel)
    _back(run, rel, "m_result0000000004", order, {"text": "Which paper?", "update": {"kind": "question"}})
    _back(run, rel, "m_result0000000005", order, {"text": "On it", "update": {"kind": "working"}})
    assert _made(proj) == [] and _untouched(proj, tid)
    assert not any("On it" in h["text"] for h in tickets.load(proj, tid)["history"])


def test_the_same_task_sent_twice_brings_two_results_to_chat(proj, run, rel):
    connect(run, rel)
    orders = [_order(run, rel), _order(run, rel)]
    for i, o in enumerate(orders):
        _back(run, rel, f"m_result000000001{i}", o, RESULT)
    assert _made(proj) == [] and [p["general"] for p in relay.pickups(proj)] == [True, True]


def test_two_tasks_at_once_each_result_goes_to_its_own_place(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = new_ticket("Flyers")
    with_it, without = _order(run, rel, "--ticket", tid), _order(run, rel)
    _back(run, rel, "m_result0000000020", without, RESULT)
    _back(run, rel, "m_result0000000021", with_it, RESULT)
    where = {p["id"]: p["ticket"] for p in relay.pickups(proj)}
    assert where == {"m_result0000000020": tickets.general_id(proj), "m_result0000000021": tid}
    assert _made(proj) == []


def test_a_result_moved_to_a_ticket_takes_the_next_one_along(proj, run, rel, new_ticket):
    connect(run, rel)
    order = _order(run, rel)
    _back(run, rel, "m_result0000000030", order, RESULT)
    tid = new_ticket("Flyers")
    assert run("relay", "move", "m_result0000000030", "--ticket", tid)[0] == 0
    _back(run, rel, "m_result0000000031", order, {**RESULT, "text": "Finished: again"})
    assert next(p for p in relay.pickups(proj) if p["id"] == "m_result0000000031")["ticket"] == tid


def test_the_result_for_a_closed_ticket_lands_on_no_other_one(proj, run, rel, new_ticket):
    """The reply link says which ticket asked. It is closed: a new request (ORCH-2575), never a guess."""
    connect(run, rel)
    other, tid = _asks_reports(run, new_ticket), new_ticket("Flyers")
    order = _order(run, rel, "--ticket", tid)
    assert run("ticket", "status", tid, "dropped", "--by", ME)[0] == 0
    _back(run, rel, "m_result0000000040", order, RESULT)
    assert _untouched(proj, other)
    assert [t["id"] for t in _made(proj)] == [p["ticket"] for p in relay.pickups(proj)]
