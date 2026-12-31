"""ORCH-6697, ORCH-6680: with the helper sandbox on, orch goes by what it noted outside a helper's reach. What sync
itself brings or renumbers is noted too: a Done given on another computer, a question that gets a new number."""

import json

import pytest
from orch import sandbox, startnote, tickets
from orch.errors import Refused
from test_step import at, success
from test_two_machines import both, edit, load, machines

__all__ = ["machines"]
TID, HOST, MSG = "t_abc123", "ws_host00001", "m_group00000000001"
LINK = {
    "relay": {"from": HOST, "message": MSG, "group_task": {"host": HOST, "group": "g_x", "delegate": MSG}}
}
CARD = {"kind": "relay:answer", "request": {"who": "Reports", "title": "For Reports", "to": HOST}}


@pytest.fixture
def pair(machines, monkeypatch):
    """The sandbox is on on the first computer, which works on a group task."""
    monkeypatch.setattr(tickets, "agent_tool", lambda *a: None)
    a, b, _ = both(machines)
    sandbox.set_value(a, "sandbox.mode", "on", True)
    tickets.apply_op(a, TID, lambda t: t.update(ext=LINK, status="review", summary="412"), by=tickets.SYSTEM)
    startnote.made_for(a, TID, HOST, MSG, group=True)
    success(a)
    success(b)
    return a, b


def test_a_done_given_on_another_computer_counts_here(pair):
    a, b = pair
    assert not startnote.accepted_here(a, load(a))
    tickets.set_status(b, TID, "done", "human:severin")
    success(b)
    success(a)
    assert load(a)["status"] == "done" and startnote.accepted_here(a, load(a))
    edit(a, summary="other words")
    assert not startnote.accepted_here(a, load(a))


def test_a_done_given_elsewhere_does_not_cover_a_result_file_that_is_only_here(pair):
    """Result files are not synced: the person on the other computer did not see this one."""
    a, b = pair
    ref = f".orch/tickets/{TID}/evidence/letter.txt"
    (a / ref).parent.mkdir(parents=True, exist_ok=True)
    (a / ref).write_text("412", encoding="utf-8")
    ev = {"type": "file", "ref": ref, "role": "result", "at": tickets.now(), "by": "agent:orch"}
    step = {"id": "c1", "text": "Look", "done": True, "evidence": [ev]}
    tickets.apply_op(a, TID, lambda t: t.update(checklist=[step]), by=tickets.SYSTEM)
    success(a)
    success(b)
    tickets.set_status(b, TID, "done", "human:severin")
    success(b)
    success(a)
    assert load(a)["status"] == "done" and not startnote.accepted_here(a, load(a))
    tickets.set_status(a, TID, "review", "human:severin")
    tickets.set_status(a, TID, "done", "human:severin")
    assert startnote.accepted_here(a, load(a))


def test_a_result_file_named_by_another_computer_after_the_accept_here_is_not_covered(pair):
    a, b = pair
    tickets.set_status(a, TID, "done", "human:severin")
    success(a)
    success(b)
    ref = f".orch/tickets/{TID}/evidence/letter.txt"
    (a / ref).parent.mkdir(parents=True, exist_ok=True)
    (a / ref).write_text("412", encoding="utf-8")  # only here, never accepted
    ev = {"type": "file", "ref": ref, "role": "result", "at": tickets.now(), "by": "agent:orch"}
    step = {"id": "c1", "text": "Look", "done": True, "evidence": [ev]}
    tickets.apply_op(b, TID, lambda t: t.update(checklist=[step]), by="human:severin")
    success(b)
    success(a)
    assert load(a)["status"] == "done" and load(a)["checklist"]
    assert not startnote.accepted_here(a, load(a))


def test_a_done_given_elsewhere_counts_only_for_the_result_it_was_given_for(pair):
    a, b = pair
    tickets.set_status(b, TID, "done", "human:severin")
    success(b)
    edit(a, summary="a helper's new words", updated_at=at(50))
    success(a)
    assert load(a)["status"] == "done" and load(a)["summary"] == "a helper's new words"
    assert not startnote.accepted_here(a, load(a))


def test_a_done_a_helper_wrote_here_does_not_count_after_a_round_through_sync(pair):
    a, b = pair
    edit(a, status="done")
    success(a)
    success(b)
    edit(b, title="Another title", updated_at=at(20))
    success(b)
    success(a)
    assert load(a)["title"] == "Another title" and load(a)["status"] == "done"
    assert not startnote.accepted_here(a, load(a))


def test_a_done_given_here_stays_and_goes_when_the_other_computer_opens_it(pair):
    a, b = pair
    tickets.set_status(a, TID, "done", "human:severin")
    success(a)
    success(b)
    edit(b, summary="412 and 413", updated_at=at(20))
    success(b)
    success(a)
    assert load(a)["summary"] == "412 and 413" and startnote.accepted_here(a, load(a))
    tickets.set_status(b, TID, "active", "human:severin")
    success(b)
    success(a)
    edit(a, status="done")
    assert not startnote.accepted_here(a, load(a))


def _ask(root, text, **kw):
    return tickets.ask(root, TID, text, ["Yes", "No"], None, "agent:orch", **kw)[1]["id"]


def _yes(root, qid):
    return tickets.answer(root, TID, qid, "Yes", "human:severin", "dashboard")


@pytest.mark.parametrize("card", [{}, CARD])
@pytest.mark.parametrize("ours_first", [True, False])
def test_both_computers_ask_and_each_question_can_be_answered(pair, monkeypatch, card, ours_first):
    a, b = pair
    first, second = (a, b) if ours_first else (b, a)
    for minute, root in ((30, first), (31, second)):
        with monkeypatch.context() as m:
            m.setattr(tickets, "now", lambda minute=minute: at(minute))
            _ask(root, "Ours?" if root is a else "Theirs?", **(card if root is a else {}))
    success(b)
    success(a)
    asked = {q["text"]: q["id"] for q in load(a)["questions"]}
    assert set(asked) == {"Ours?", "Theirs?"} and len(set(asked.values())) == 2
    whole = (a / f".orch/tickets/{TID}.json").read_text(encoding="utf-8")
    qs = load(a)["questions"]
    next(q for q in qs if q["text"] == "Ours?")["options"] = ["Yes"]
    edit(a, questions=qs)
    with pytest.raises(Refused, match="Ask again"):
        _yes(a, asked["Ours?"])
    (a / f".orch/tickets/{TID}.json").write_text(whole, encoding="utf-8")
    for qid in asked.values():
        _yes(a, qid)
    assert all(startnote.answer_here(a, TID, q) for q in load(a)["questions"])


def test_a_changed_question_that_gets_a_new_number_is_still_refused(pair, monkeypatch):
    a, b = pair
    _ask(a, "Ours?", **CARD)
    qs = load(a)["questions"]
    qs[0]["options"] = ["Yes", "Later"]
    edit(a, questions=qs, updated_at=at(40))
    _ask(b, "Theirs?")
    edit(b, updated_at=at(35))
    success(b)
    success(a)
    ours = next(
        q
        for q in json.loads((a / f".orch/tickets/{TID}.json").read_text())["questions"]
        if "Later" in q["options"]
    )
    with pytest.raises(Refused, match="Ask again"):
        _yes(a, ours["id"])
