"""A refusal names the ticket as the person knows it (WS-1), never by its inside id (ORCH-5693)."""

import pytest

from orch import chat_groups, review, runcard, runonce, tickets
from orch.errors import Refused


@pytest.fixture
def named(proj, run):
    run("init")
    t = tickets.create(proj, "Launch", by="human:pat")
    assert t["key"] and t["id"].startswith("t_")
    return proj, t["id"], t["key"]


def _said(code_out_err) -> str:
    code, out, err = code_out_err
    assert code != 0
    return out + err


def test_commands_name_the_ticket_by_its_short_name(named, run):
    _root, tid, key = named
    for ref in (key, tid):
        for cmd in (
            ("answer", ref, "q9", "Blue", "--by", "human:pat"),
            ("answer", ref, "q9", "--discard", "--by", "human:pat"),
            ("check", "done", ref, "c9", "--note", "x"),
        ):
            said = _said(run(*cmd))
            assert key in said and "t_" not in said, (cmd, said)
            assert "has no question q9" in said or "has no check c9" in said, (cmd, said)


@pytest.mark.parametrize(
    "ask",
    [
        lambda r, t: tickets.take_back_itself(r, t, "q9", "human:pat"),
        lambda r, t: tickets.undo_reviewer_answer(r, t, "q9", "human:pat"),
        lambda r, t: tickets.take_back(r, t, "q9", "not needed", "agent:x"),
        lambda r, t: tickets.answered_in_conversation(r, t, "q9", "Blue", "agent:x"),
        lambda r, t: review._find(tickets.load(r, t), "q9"),
        lambda r, t: runcard._checked(
            r, t, "q9", None, by="human:pat", person=True, via="cli", confirmed=True, terminal=True
        ),
        lambda r, t: runonce.once(r, t, "q9", None, by="human:pat", person=True, via="cli", confirmed=True),
        lambda r, t: chat_groups.ask(r, t, "w_x", "q9"),
    ],
)
def test_the_core_names_it_the_same(named, ask):
    root, tid, key = named
    with pytest.raises(Refused) as e:
        ask(root, tid)
    assert key in str(e.value) and "t_" not in str(e.value), e.value


def test_a_ticket_without_a_short_name_keeps_its_id():
    assert tickets.called({"id": "t_abc123", "key": None}) == "t_abc123"
    assert tickets.called({"id": "t_abc123", "key": "WS-1"}) == "WS-1"
