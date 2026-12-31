"""What each wait for the relay and each phone text ask of the tickets concerns only tickets with relay data
(ORCH-5825): in a workspace of thousands of tickets the others are not opened for it."""

import json

import pytest

from orch import relay, tickets


@pytest.fixture
def opened(proj, monkeypatch):
    """The ticket files read since the index was built: 30 plain tickets and one that came from a phone."""
    for i in range(30):
        tickets.create(proj, f"Plain ticket {i}", "human:Mia")
    mine = tickets.create(proj, "From the phone", "human:Mia")["id"]
    ext = {"origin": "phone", "message": "m_first", "messages": ["m_later"]}
    tickets.ext_set(proj, mine, "relay", json.dumps(ext), "human:Mia")
    tickets.list_all(proj, ext="relay")  # the index knows every file
    seen = []
    read = tickets.read_text

    def spy(p, *a, **k):
        if p.name.startswith("t_"):
            seen.append(p.stem)
        return read(p, *a, **k)

    monkeypatch.setattr(tickets, "read_text", spy)
    return mine, seen


def test_a_phone_text_looks_for_its_ticket_only_among_those_with_relay_data(proj, opened):
    mine, seen = opened
    assert relay._ticket_by_message(proj, "m_first") == mine
    assert relay._ticket_by_message(proj, "m_later") == mine
    assert relay._ticket_by_message(proj, "m_other") is None
    assert set(seen) <= {mine}


def test_the_allow_answers_are_looked_for_only_on_tickets_with_relay_data(proj, opened):
    mine, seen = opened
    assert relay.apply_allow_answers(proj) == []
    assert set(seen) <= {mine}


def test_a_ticket_that_got_relay_data_just_now_is_found(proj, opened):
    t = tickets.create(proj, "Newer", "human:Mia")["id"]
    tickets.ext_set(proj, t, "relay", json.dumps({"message": "m_new"}), "human:Mia")
    assert relay._ticket_by_message(proj, "m_new") == t


def test_the_hidden_chat_ticket_is_still_found_by_its_message(proj, opened):
    tid = tickets.ensure_general(proj, "human:Mia")
    tickets.ext_set(proj, tid, "relay", json.dumps({"messages": ["m_chat"]}), "human:Mia")
    assert relay._ticket_by_message(proj, "m_chat") == tid
