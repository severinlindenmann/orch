"""ORCH-4227 (Spaces 6): a Space's Chat tab. What the page reads about the space's lead helper (its state, its
report cards with the question read from each ticket now, its hidden ticket in the shape the Live chat reads) and
what its Start and Stop send to orch."""

from __future__ import annotations

import pytest
from orch import spacelead, spaces, tickets

from orch_dashboard import actions, data

BY = "human:Severin"


@pytest.fixture
def space(tmp_path):
    root = tmp_path / "Pilatus"
    (root / ".orch").mkdir(parents=True)
    sp = spaces.create(root, "Fernscout Mini", BY, goal="Live before the ski season ends")
    return root, sp["id"]


def test_start_and_stop_send_the_lead_command():
    assert actions.build_argv("space.lead", {"space": "s_abc123", "cmd": "start"})[:4] == [
        "space",
        "lead",
        "start",
        "s_abc123",
    ]
    assert actions.build_argv("space.lead", {"space": "s_abc123", "cmd": "stop"})[:4] == [
        "space",
        "lead",
        "stop",
        "s_abc123",
    ]


@pytest.mark.parametrize(
    "args",
    [
        {"space": "s_abc123", "cmd": "show"},
        {"space": "s_abc123", "cmd": "--model=opus"},
        {"space": "../x", "cmd": "start"},
        {"space": "s_abc123", "cmd": "start", "model": "opus"},
    ],
)
def test_anything_else_is_refused(args):
    with pytest.raises(actions.BadRequest):
        actions.build_argv("space.lead", args)


def test_a_space_without_a_lead_says_so(space):
    root, sid = space
    lead = data.load_space(root, sid)["lead"]
    assert lead["state"]["id"] is None and lead["state"]["running"] is False
    assert lead["cards"] == [] and lead["ticket"] is None


def test_a_question_of_a_space_ticket_is_a_card_in_the_leads_chat(space):
    root, sid = space
    t = tickets.create(root, "Pick the payment provider", BY, space=sid)
    tickets.ask(
        root,
        t["id"],
        "Which payment provider first?",
        ["Twint first", "Stripe first"],
        "Twint first",
        "agent:claude",
    )
    lead = data.load_space(root, sid)["lead"]
    assert lead["state"]["id"] == spacelead.lead_id(root, sid)
    [card] = lead["cards"]
    assert card["ticket"]["id"] == t["id"] and card["question"]["options"] == ["Twint first", "Stripe first"]
    assert card["question"]["answered"] is False
    # the hidden ticket in the Live chat's shape: only its chat and report lines, no steps or questions of its own
    lt = lead["ticket"]
    assert lt["id"] == lead["state"]["id"] and lt["lead"] is True and lt["space"] == sid
    assert lt["checklist"] == [] and lt["questions"] == []
    [line] = lt["history"]
    assert line["report"]["id"] == card["id"] and line["report"]["ticket"] == t["id"]
    # via: how the line came in, so the chat can say "on the phone" (ORCH-4701)
    assert set(line) <= {"at", "by", "text", "chat_message", "summary", "report", "via", "made_here"}
    assert lt["run"] == {"sent_input": []}
    # answered on its own ticket: the card says so on the next read
    tickets.answer(root, t["id"], "q1", "Twint first", BY, "dashboard")
    after = data.load_space(root, sid)["lead"]["cards"][0]["question"]
    assert after["answered"] is True and after["answer"] == "Twint first"


def test_the_leads_chat_keeps_the_persons_messages(space, monkeypatch):
    root, sid = space
    tid = spacelead.ensure(root, sid, BY)
    monkeypatch.setattr(
        data_runs(),
        "human_sent",
        lambda r, t: (
            [{"id": "i1", "text": "The shelf is on the left wall.", "at": "2026-12-16T21:00:00Z", "by": BY}]
            if t == tid
            else []
        ),
    )
    sent = data.load_space(root, sid)["lead"]["ticket"]["run"]["sent_input"]
    assert sent == [
        {"id": "i1", "text": "The shelf is on the left wall.", "at": "2026-12-16T21:00:00Z", "by": BY}
    ]


def data_runs():
    from orch import runs

    return runs
