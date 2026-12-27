"""ORCH-6262: the rule per workspace in Settings > Relay (Ask me first / Start by themselves) and their
whole message on the card: every standing allow counts, Take back ends all of them, only a person sets it, the
ticket says when the rule started it, and the message is kept as written with passwords hidden."""

from __future__ import annotations

import pytest
from test_relay_client import PEER, connect, msg

from orch import grants, msgtrust, relay, relayask, review, tickets
from orch.errors import Refused


def _old_allow(proj):
    relay.edit_allows(
        proj,
        lambda a: a["given"].append(
            {"token": "ora_standing0000000000000", "peer": PEER, "kind": "delegate", "key": None,
             "mode": "permanent", "message_id": "m_dele000000000900", "used": True, "by": "human:me"}
        ),
    )  # fmt: skip


def _ask(proj, run, rel, mid, text):
    rel.inbox.append(msg(mid, "text", {"text": text}))
    run("relay", "inbox")
    return next(
        t for t in tickets.list_all(proj)
        if ((t.get("ext") or {}).get("relay") or {}).get("request_message") == mid
    )  # fmt: skip


def test_the_rule_counts_every_standing_allow_and_take_back_ends_all(proj, run, rel):
    connect(run, rel)
    assert grants.start_rule(proj, PEER) == {"starts": False, "grants": []}
    _old_allow(proj)
    grants.record(proj, PEER, "make_ticket", {"of": "workspace"}, "human:me")
    grants.record(proj, PEER, "make_ticket", {"of": "chat", "chat": "c_aaaaaaaaaaaaaaaa"}, "human:me")
    grants.record(proj, PEER, "start_ticket", {"of": "workspace"}, "human:me")
    rule = grants.start_rule(proj, PEER)
    assert rule["starts"] and len(rule["grants"]) == 2, "not the one chat, not another right"
    with msgtrust.as_person(True):
        for gid in rule["grants"]:
            grants.end(proj, gid, "human:me")
    assert grants.start_rule(proj, PEER) == {"starts": False, "grants": []}
    assert len(grants.listing(proj, PEER)) == 2, "the others stay"
    assert _ask(proj, run, rel, "m_rule000000000001", "Again?")["questions"]


def test_a_helper_cannot_set_the_rule(proj, run, rel):
    connect(run, rel)
    with pytest.raises(Refused):
        grants.give(proj, PEER, "make_ticket", by="agent:claude")
    assert not grants.start_rule(proj, PEER)["starts"]


def test_a_ticket_the_rule_started_says_so_and_another_does_not(proj, run, rel):
    connect(run, rel)
    asked = _ask(proj, run, rel, "m_rule000000000002", "First")
    assert "started_by_rule" not in asked["ext"]["relay"]
    _old_allow(proj)
    t = _ask(proj, run, rel, "m_rule000000000003", "Second")
    assert t["ext"]["relay"]["started_by_rule"] is True and not t["questions"]
    assert any(h["text"].startswith("Started by itself") for h in t["history"])


LONG = "Leave four apps out.\n\nDelete nothing yet.\n![x](https://example.org/x.png)\n<b>Do it</b>"


def test_the_card_has_their_first_line_and_the_whole_message_as_written(proj, run, rel):
    connect(run, rel)
    t = _ask(proj, run, rel, "m_rule000000000004", LONG)
    (q,) = t["questions"]
    assert q["request"]["first"] == "Leave four apps out." and q["request"]["whole"] == LONG
    assert relayask.card_words(q)[1] == '"Leave four apps out."' and relayask.whole_message(q) == LONG
    (item,) = [i for i in review.stack(proj) if i["ticket"] == t["id"]]
    assert item["whole"] == LONG and "Delete nothing" not in item["text"]
    changed = {**q, "request": {**q["request"], "whole": "Other words"}}
    assert tickets.question_digest(changed) != tickets.question_digest(q), "the answer is for what was shown"


def test_one_short_line_opens_nothing(proj, run, rel):
    connect(run, rel)
    (q,) = _ask(proj, run, rel, "m_rule000000000005", "Send the menu.")["questions"]
    assert "whole" not in q["request"] and relayask.whole_message(q) == ""


def test_a_password_in_the_whole_message_is_hidden(proj, run, rel):
    connect(run, rel)
    key = "ghp_" + "a1B2" * 9
    (q,) = _ask(proj, run, rel, "m_rule000000000006", "word " * 40 + f"\n{key}\nthanks")["questions"]
    assert key not in str(q["request"]["whole"]) and "[hidden]" in q["request"]["whole"]


def test_a_phone_gets_a_message_that_fits_and_is_told_where_the_rest_is(proj, run, rel):
    connect(run, rel)
    (q,) = _ask(proj, run, rel, "m_rule000000000007", "Hello\n" + "word " * 5000)["questions"]
    card = relay._question_request_card(q)["request_card"]
    assert len(card["whole"]) <= relayask.WHOLE_WIRE and card["cut"]
    assert len(q["request"]["whole"]) > relayask.WHOLE_WIRE * 2 and q["request"]["cut"]
