"""ORCH-6430 (the owner's pick): a pure hello from another workspace stays in Chat. It used to land on the one
ticket that waits for that workspace's answer. Every other flow keeps its place."""

from __future__ import annotations

import pytest
from test_relay_client import PEER, connect, msg

from orch import relay, runs, thanks, tickets

QUESTION = "Do you want winter tyres?"


@pytest.fixture
def waiting(run, rel, new_ticket):
    """One ticket here asked PEER something and has no answer yet."""
    connect(run, rel)
    tid = new_ticket("Offer for the Golf")
    assert run("relay", "send", PEER, QUESTION, "--ticket", tid, "--by", "agent:x")[0] == 0
    return tid


@pytest.mark.parametrize(
    "said",
    [
        "Hello",
        "hi!",
        "Hey there 👋",
        "Hallo zusammen",
        "Grüezi",
        "Good morning.",
        "Guten Tag",
        "Hello?",
        "Salut, bonjour",
        "Hello :)",
        "Hi 👋🏽",
        "Hallo~",
        "Hello…",
        "Hoi zäme",
        "Hey hey",
        "Grüss Gott",
        "Hello and good morning",
    ],
)
def test_a_pure_hello(said):
    assert thanks.only_hello(said)


@pytest.mark.parametrize(
    "said",
    [
        "",
        "👋",
        "Yes",
        "Hi, yes please",
        "Hello, the price is 40",
        "Good",
        "Hi Anna, is it ready?",
        "Hello https://example.com",
        "hello " * 60,
    ],
)
def test_anything_else_is_not_a_hello(said):
    assert not thanks.only_hello(said)


@pytest.mark.parametrize(
    "body, kw",
    [
        ({"text": "Hello", "via": "dashboard"}, {}),  # typed in Chat
        ({"text": "Hello", "via": "helper"}, {"ticket": "t_theirs01"}),  # a helper's, guessed as the answer
    ],
)
def test_a_hello_does_not_land_on_the_waiting_ticket(proj, run, rel, waiting, body, kw):
    rel.inbox.append(msg("m_helo643000000001", "text", body, **kw))
    assert "stays in Chat: only a hello" in run("relay", "inbox")[1]
    assert relay.pickups(proj) == [] and runs.undelivered(proj, waiting) == []
    assert [t["id"] for t in tickets.list_all(proj) if not t.get("general")] == [waiting], "no new ticket"


def test_the_answer_typed_after_a_hello_still_lands_on_the_ticket(proj, run, rel, waiting):
    rel.inbox.append(msg("m_helo643000000002", "text", {"text": "Hello", "via": "dashboard"}))
    rel.inbox.append(msg("m_helo643000000003", "text", {"text": "Hi, yes please", "via": "dashboard"}))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    assert row["id"] == "m_helo643000000003" and row["ticket"] == waiting and row["rule"] == "waiting"


def test_a_hello_that_answers_our_message_lands_on_its_ticket(proj, run, rel, waiting):
    asked = next(m for m in rel.sent if m["body"].get("text") == QUESTION)
    rel.inbox.append(msg("m_helo643000000004", "text", {"text": "Hello"}, reply_to=asked["id"]))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    assert row["ticket"] == waiting and row["rule"] == "reply"
