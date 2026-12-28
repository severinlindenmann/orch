"""ORCH-6417: a line written on the ticket before the other side pressed Do it joins the task that waits
there: one card, one ticket, and no helper before a person said yes (R3.2)."""

from __future__ import annotations

import json

import pytest
from test_relay_hand_over_result import HAND_OVER, connect, msg

from orch import relay, runs, tickets

ME = "human:me"
THEIRS = {"ticket": "t_theirs1", "key": "REP-7"}
LINE = "m_line000000000001"


def _handed(run, rel, mid=HAND_OVER, title="Write the release notes", **kw):
    rel.inbox.append(msg(mid, "delegate", {"title": title, "text": "For version 2."}, **{**THEIRS, **kw}))


def _line(rel, mid=LINE, text="Please use the short form.", **kw):
    rel.inbox.append(msg(mid, "text", {"text": text}, **{**THEIRS, **kw}))


def _waits_with_a_line(proj, run, rel):
    connect(run, rel)
    _handed(run, rel)
    run("relay", "inbox")
    _line(rel)
    run("relay", "inbox")
    (t,) = [x for x in tickets.list_all(proj) if not x.get("general")]
    return t


def _states(rel, mid=LINE):
    return [
        m["body"]["request_state"]
        for m in rel.sent
        if m.get("reply_to") == mid and "request_state" in m["body"]
    ]


def _row(proj, mid=LINE):
    return next(r for r in relay.pickups(proj) if r["id"] == mid)


def test_a_line_before_do_it_stands_on_the_waiting_task_and_starts_nothing(proj, run, rel):
    t = _waits_with_a_line(proj, run, rel)
    assert [q["kind"] for q in t["questions"]] == ["relay:allow"], "one card"
    assert t["status"] == "waiting" and t["questions"][0]["answer"] is None
    assert any("Please use the short form." in h["text"] for h in t["history"])
    assert _row(proj)["ticket"] == t["id"] and _row(proj)["hold"] == t["questions"][0]["id"]
    for _ in range(2):
        run("relay", "inbox")
        assert relay.pickups(proj, waiting=True) == [], "no helper before the yes"
    assert _states(rel) == ["waiting"], "the sender reads that it waits for an OK"


@pytest.mark.parametrize("how", ["dashboard", "terminal"])
def test_do_it_gives_the_helper_the_task_and_the_line(proj, run, rel, how):
    t = _waits_with_a_line(proj, run, rel)
    if how == "dashboard":
        tickets.answer(proj, t["id"], t["questions"][0]["id"], relay.REQUEST_YES, ME, "dashboard")
        relay.apply_allow_answers(proj)
    else:
        assert run("relay", "allow", HAND_OVER, "--once")[0] == 0
    relay.apply_request_answers(proj)
    assert relay.pickups(proj, waiting=True) == [], "first the task itself is taken"
    assert json.loads(run("relay", "done", HAND_OVER, "--json")[1])["ticket"] == t["id"]
    relay.apply_request_answers(proj)
    assert [r["id"] for r in relay.pickups(proj, waiting=True)] == [LINE]
    assert any("> Please use the short form." in i["text"] for i in runs.undelivered(proj, t["id"]))
    assert _states(rel) == ["waiting", "accepted"]
    assert len([x for x in tickets.list_all(proj) if not x.get("general")]) == 1


def test_a_helpers_answer_starts_nothing(proj, run, rel):
    t = _waits_with_a_line(proj, run, rel)
    tickets.answer(proj, t["id"], t["questions"][0]["id"], relay.REQUEST_YES, "agent:claude", "cli")
    run("relay", "inbox")
    assert _row(proj).get("hold") and relay.pickups(proj, waiting=True) == []


def test_decline_ends_the_line_too_and_says_so(proj, run, rel):
    t = _waits_with_a_line(proj, run, rel)
    tickets.answer(proj, t["id"], t["questions"][0]["id"], relay.REQUEST_NO, ME, "dashboard")
    run("relay", "inbox")
    assert "hold" not in _row(proj) and _row(proj)["not_started"]
    assert tickets.load(proj, t["id"])["status"] == "dropped"
    assert _states(rel) == ["waiting", "declined"]


def test_a_line_that_names_our_waiting_ticket_is_held_too(proj, run, rel):
    connect(run, rel)
    _handed(run, rel)
    run("relay", "inbox")
    (t,) = [x for x in tickets.list_all(proj) if not x.get("general")]
    _line(rel, ticket=t["id"], key=None)
    run("relay", "inbox")
    assert _row(proj)["ticket"] == t["id"] and _row(proj)["hold"]


def test_only_the_same_ticket_of_the_same_workspace_joins(proj, run, rel):
    connect(run, rel)
    _handed(run, rel)
    run("relay", "inbox")
    _line(rel, ticket="t_other1", key="REP-8", text="Another matter: check the invoice")
    run("relay", "inbox")
    made = [x for x in tickets.list_all(proj) if not x.get("general")]
    assert sorted(q["kind"] for x in made for q in x["questions"]) == ["relay:allow", "relay:request"]


def test_a_line_joins_the_task_at_work_not_a_second_hand_over_that_waits(proj, run, rel):
    """The second one joins the open copy when it is allowed, and its own ticket closes."""
    connect(run, rel)
    _handed(run, rel)
    run("relay", "inbox")
    run("relay", "allow", HAND_OVER, "--once")
    first = json.loads(run("relay", "done", HAND_OVER, "--json")[1])["ticket"]
    _handed(run, rel, mid="m_deleg00000000002", title="The notes again")
    run("relay", "inbox")
    _line(rel)
    run("relay", "inbox")
    assert _row(proj)["ticket"] == first and "hold" not in _row(proj)


def test_a_line_joins_the_new_hand_over_when_the_first_one_is_finished(proj, run, rel):
    connect(run, rel)
    _handed(run, rel)
    run("relay", "inbox")
    run("relay", "allow", HAND_OVER, "--once")
    first = json.loads(run("relay", "done", HAND_OVER, "--json")[1])["ticket"]
    assert run("ticket", "status", first, "done", "--by", ME)[0] == 0
    _handed(run, rel, mid="m_deleg00000000002", title="The notes again")
    run("relay", "inbox")
    _line(rel)
    run("relay", "inbox")
    assert _row(proj)["ticket"] != first and _row(proj)["hold"]
    assert tickets.load(proj, first)["status"] == "done"


def test_a_line_a_person_moved_away_is_not_started_by_do_it(proj, run, rel):
    t = _waits_with_a_line(proj, run, rel)
    other = tickets.create(proj, "Elsewhere", ME)
    assert run("chat", "move", LINE, other["key"])[0] == 0
    run("relay", "allow", HAND_OVER, "--once")
    run("relay", "done", HAND_OVER)
    relay.apply_request_answers(proj)
    assert [r for r in relay.pickups(proj, waiting=True) if r["ticket"] == t["id"]] == []
    assert tickets.load(proj, t["id"])["status"] != "dropped", "the task itself goes on"


@pytest.mark.parametrize("while_it_ran", [True, False])
def test_the_sender_reads_done_for_the_line_when_the_task_is_finished(
    proj, run, rel, monkeypatch, while_it_ran
):
    """The task's helper has the line in its first prompt, so a short run can end before orch looked once."""
    from orch import relayask, toread

    t = _waits_with_a_line(proj, run, rel)
    run("relay", "allow", HAND_OVER, "--once")
    run("relay", "done", HAND_OVER)
    relay.apply_request_answers(proj)
    toread.pickup_started(proj, LINE, "r_task0001")
    if while_it_ran:
        with monkeypatch.context() as m:
            m.setattr(relayask, "_has_read", lambda *a: True)
            for _ in range(2):
                relayask.tell_working(proj)
        assert _states(rel) == ["waiting", "accepted", "working"]
    assert run("ticket", "status", t["id"], "review")[0] == 0
    for _ in range(2):
        relayask.tell_working(proj)
    assert _states(rel)[-1] == "done" and _states(rel).count("done") == 1
    assert "accepted" not in _row(proj)


@pytest.mark.parametrize("applied", [True, False])
def test_a_line_too_often_after_do_it_still_asks_to_go_on(proj, run, rel, monkeypatch, applied):
    connect(run, rel)
    _handed(run, rel)
    run("relay", "inbox")
    (t,) = [x for x in tickets.list_all(proj) if not x.get("general")]
    tickets.answer(proj, t["id"], t["questions"][0]["id"], relay.REQUEST_YES, ME, "dashboard")
    if applied:
        relay.apply_allow_answers(proj)
    else:  # the line is routed while the answer is saved and not applied yet
        monkeypatch.setattr(relay, "apply_allow_answers", lambda root: [])
    rel.inbox.append(msg(LINE, "text", {"text": "And which one?", "via": "helper", "hops": 3}, **THEIRS))
    run("relay", "inbox")
    kinds = [q["kind"] for q in tickets.load(proj, t["id"])["questions"]]
    assert kinds == ["relay:allow", "relay:loop"], "the stop is asked, not skipped by the earlier yes"
    assert LINE not in [r["id"] for r in relay.pickups(proj, waiting=True)]
