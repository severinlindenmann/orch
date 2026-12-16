# ruff: noqa: E501
"""ORCH-3546: extra takes of a new topic (contracts/relay-api.md "Extra takes of a new topic"). The phone sends one
more take with body.join and reply_to = its own new-topic text before the workspace acked that topic: it goes on
the ticket that text started, waits while that text has no ticket yet, and on the last try becomes a ticket of
its own (nothing is lost)."""

import json

import pytest
from fakes import WS

from orch import relay, tickets

PHONE = "ph_iphone0001"
OTHER = "ph_iphone0002"
FIRST = "m_f1rst00000000a01"
TAKE = "m_take000000000a02"


def msg(mid, body, frm=PHONE, **kw):
    return {
        "schema": "orch.msg/1",
        "id": mid,
        "from": frm,
        "to": WS,
        "type": "text",
        "created_at": "2026-12-16T10:00:00Z",
        "body": body,
        **kw,
    }


@pytest.fixture
def conn(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "Marco's iPhone", "online": True, "last_seen": None},
        {"id": OTHER, "name": "Other iPhone", "online": True, "last_seen": None},
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def listed(run):
    return json.loads(run("ticket", "list", "--json")[1])


def acks(rel):
    return [m for m in rel.sent if m["body"].get("update", {}).get("kind") == "ack"]


def history(run, tid):
    return [h["text"] for h in json.loads(run("ticket", "show", tid, "--json")[1])["history"]]


def test_a_take_goes_on_the_ticket_its_new_topic_started(proj, run, conn):
    conn.inbox.append(msg(FIRST, {"text": "Fix the garden fence"}))
    conn.inbox.append(msg(TAKE, {"text": "and the hinge too", "join": True}, reply_to=FIRST))
    run("relay", "inbox")
    (t,) = listed(run)
    assert any("and the hinge too" in h for h in history(run, t["id"]))
    take_ack = [a for a in acks(conn) if a["reply_to"] == TAKE]
    assert len(take_ack) == 1 and take_ack[0]["ticket"] == t["id"]
    # the same take again: still one ticket, no second ack
    conn.acked.clear()
    run("relay", "inbox")
    assert len(listed(run)) == 1 and len([a for a in acks(conn) if a["reply_to"] == TAKE]) == 1


def test_a_take_read_before_its_new_topic_has_a_ticket_waits_then_joins(proj, run, conn):
    # the take arrives first (its new topic is still on the way): kept, not a ticket, not acked
    conn.inbox.append(msg(TAKE, {"text": "second take", "join": True}, reply_to=FIRST))
    run("relay", "inbox")
    assert listed(run) == [] and not acks(conn)
    assert TAKE not in relay.seen(proj)
    conn.inbox.insert(0, msg(FIRST, {"text": "Order more paper"}))
    conn.acked.clear()
    run("relay", "inbox")
    (t,) = listed(run)
    assert any("second take" in h for h in history(run, t["id"]))


def test_a_take_whose_new_topic_never_comes_becomes_its_own_ticket_on_the_last_try(
    proj, run, conn, monkeypatch
):
    conn.inbox.append(msg(TAKE, {"text": "lonely take", "join": True}, reply_to=FIRST))
    for _ in range(6):
        conn.acked.clear()
        run("relay", "inbox")
    assert listed(run) == []
    monkeypatch.setattr(relay, "PHONE_RETRY_SECONDS", 0)
    conn.acked.clear()
    run("relay", "inbox")
    (t,) = listed(run)
    assert any("lonely take" in h for h in history(run, t["id"]))
    assert [a["reply_to"] for a in acks(conn)] == [TAKE]


def test_a_take_never_joins_a_topic_another_phone_started(proj, run, conn, monkeypatch):
    monkeypatch.setattr(relay, "PHONE_RETRY_SECONDS", 0)
    monkeypatch.setattr(relay, "PHONE_TRIES", 0)
    conn.inbox.append(msg(FIRST, {"text": "Fix the garden fence"}, frm=OTHER))
    conn.inbox.append(msg(TAKE, {"text": "not yours", "join": True}, reply_to=FIRST))
    run("relay", "inbox")  # the take waits: no ticket of this phone's own was started by FIRST
    assert len(listed(run)) == 1
    conn.acked.clear()
    run("relay", "inbox")  # its last try: a ticket of its own
    assert len(listed(run)) == 2


def test_a_ticket_made_from_a_new_topic_is_found_by_its_first_text(proj, run, conn):
    conn.inbox.append(msg(FIRST, {"text": "Offerte"}))
    run("relay", "inbox")
    (t,) = listed(run)
    assert relay._joined_topic(proj, msg(TAKE, {"join": True}, reply_to=FIRST)) == t["id"]
    assert relay._joined_topic(proj, msg(TAKE, {"join": True}, frm=OTHER, reply_to=FIRST)) is None
    assert tickets.load(proj, t["id"])["ext"]["relay"]["message"] == FIRST
