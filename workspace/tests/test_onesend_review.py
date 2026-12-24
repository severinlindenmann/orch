"""ORCH-5607: a device's answer to a review round and to a ticket proposal once the relay fans out.

Both leave as orch.msg/2 requests to `person` (onesend.to_person); the device answers with a signed v2 answer.
onesend._as_v1_answer only knew real ticket questions: a review round (question id review-N, in no ticket's
question list) and a proposal (no ticket) came back as "The workspace did not accept it" and nothing happened.
Here: the same answers move the ticket on, send it back with the person's words, or make the ticket, and the
owner's state says answered. The device's message is built as MessageV2.swift V2Build.answer signs it and as
the relay hands it on (relay/src/feed.rs settle: `by`, `via`, the envelope)."""

import json

import pytest
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from test_onesend import _phone_key, _relay_state, _serve
from test_phone_proposal import PHONE, conn, propose  # noqa: F401

from orch import msgsig, onesend, phone_view, relay, tickets

CID = "8f14e45f-ceea-4e7a-9c3b-1f6c2b3a4d5e"


def device_answer(key, req, option_id, text=None):
    o = next(x for x in req["request"]["options"] if x["id"] == option_id)
    ans = {"option": o["id"], "label": o["label"], "client_id": CID}
    if text is not None:
        ans["text"] = text
    m = {
        "schema": "orch.msg/2",
        "id": relay.new_id(),
        "from": PHONE,
        "to": req["from"],
        "chat": req["chat"],
        "created_at": "2026-12-02T10:01:00Z",
        "kind": "message",
        "subtype": "answer",
        "reply_to": req["id"],
        "summary": o["label"],
        "answer": ans,
    }
    if "ticket" in req:
        m["ticket"] = req["ticket"]
    data = json.dumps(m, ensure_ascii=False, separators=(",", ":")).encode()
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    env = {
        "sig_v": 1,
        "key_id": msgsig.key_id(pub),
        "signed": msgsig.b64url(data),
        "sig": msgsig.b64url(key.sign(msgsig.signature_input("msg", data))),
    }
    m["answer"] = {**ans, "by": f"human:{PHONE}"}
    return {**m, "via": {"by": "phone", "person": f"human:{PHONE}", "verified": True}, "envelope": env}


def deliver(run, conn, *msgs):  # noqa: F811
    conn.inbox += list(msgs)
    code, _, err = run("relay", "inbox", "--json")  # the real inbound path
    assert code == 0, err


def owner_states(conn, of):  # noqa: F811
    return [
        (m["state"]["value"], m["state"].get("where"), m["state"].get("reason"))
        for m in conn.sent
        if m.get("kind") == "state" and m.get("state", {}).get("of") == of
    ]


def review_round(proj, run, conn, new_ticket):  # noqa: F811
    """A ticket in Review whose round went out the real way: (ticket id, the request, the device key)."""
    _serve(proj, conn, run, "fanout", "chat_seq")
    key = _phone_key(proj, conn, run)
    tid = new_ticket("Make the html")
    tickets.set_status(proj, tid, "review", "human:t")
    n = len(conn.sent)
    assert phone_view.sync_reviews(proj) == [tid]
    (req,) = [m for m in conn.sent[n:] if m.get("kind") == "request"]
    assert req["to"] == "person" and req["subtype"] == "review"
    assert [o["id"] for o in req["request"]["options"]] == ["accept", "changes"]
    return tid, req, key


def test_accept_on_a_review_round_from_a_device_moves_the_ticket_on(proj, run, conn, new_ticket):  # noqa: F811
    tid, req, key = review_round(proj, run, conn, new_ticket)
    deliver(run, conn, _relay_state(req["id"], "answered", 2), device_answer(key, req, "accept"))
    t = tickets.load(proj, tid)
    assert t["status"] == "done", t["status"]  # as the v1 review answer does (test_phone_review)
    assert owner_states(conn, req["id"]) == [("answered", "phone", None)]


def test_changes_with_the_persons_words_sends_the_ticket_back_with_them(proj, run, conn, new_ticket):  # noqa: F811
    tid, req, key = review_round(proj, run, conn, new_ticket)
    words = "Make the title bigger"
    deliver(run, conn, _relay_state(req["id"], "answered", 2), device_answer(key, req, "changes", words))
    t = tickets.load(proj, tid)
    assert t["status"] != "review", t["status"]
    assert words in json.dumps(t), "the person's words are not on the ticket"
    assert owner_states(conn, req["id"]) == [("answered", "phone", None)]


def test_a_bare_changes_sends_nothing_back_and_is_not_called_answered(proj, run, conn, new_ticket):  # noqa: F811
    # the v1 rule (relay-api.md Review question): the option word alone says nothing to change
    tid, req, key = review_round(proj, run, conn, new_ticket)
    deliver(run, conn, _relay_state(req["id"], "answered", 2), device_answer(key, req, "changes"))
    assert tickets.load(proj, tid)["status"] == "review"
    assert [s[0] for s in owner_states(conn, req["id"])] == ["expired"]


def test_an_option_that_is_not_of_the_round_is_refused(proj, run, conn, new_ticket):  # noqa: F811
    tid, req, key = review_round(proj, run, conn, new_ticket)
    a = device_answer(key, req, "accept")
    assert onesend._as_v1_answer(proj, {**a, "answer": {"option": "make"}}) is None
    assert tickets.load(proj, tid)["status"] == "review"


def _proposal(proj, run, conn):  # noqa: F811
    _serve(proj, conn, run, "fanout")
    key = _phone_key(proj, conn, run)
    n = len(conn.sent)
    propose(proj, "Book the hall")  # the real send path
    req = next(m for m in conn.sent[n:] if m.get("kind") == "request")
    assert "ticket" not in req and [o["id"] for o in req["request"]["options"]] == ["make", "not_now"]
    return req, key


def test_make_on_a_ticket_proposal_from_a_device_makes_the_ticket(proj, run, conn):  # noqa: F811
    req, key = _proposal(proj, run, conn)
    before = {t["id"] for t in tickets.list_all(proj)}
    deliver(run, conn, device_answer(key, req, "make"))
    made = [t for t in tickets.list_all(proj) if t["id"] not in before]
    assert [t["title"] for t in made] == ["Book the hall"]
    assert owner_states(conn, req["id"]) == [("answered", "phone", None)]


def test_not_now_on_a_ticket_proposal_is_an_answer_and_makes_nothing(proj, run, conn):  # noqa: F811
    req, key = _proposal(proj, run, conn)
    before = len(tickets.list_all(proj))
    deliver(run, conn, device_answer(key, req, "not_now"))
    assert len(tickets.list_all(proj)) == before
    assert owner_states(conn, req["id"]) == [("answered", "phone", None)]


@pytest.mark.parametrize("option", ["accept", "changes"])
def test_a_review_answer_before_the_relay_fans_out_is_not_used(proj, run, conn, new_ticket, option):  # noqa: F811
    tid, req, key = review_round(proj, run, conn, new_ticket)
    conn.snapshot.pop("serves")
    assert run("relay", "refresh")[0] == 0
    note, got = onesend.device_answer(proj, device_answer(key, req, option, "Make it bigger"))
    assert got is None and "before the relay fans out" in note
    assert tickets.load(proj, tid)["status"] == "review"


def test_an_agent_session_never_applies_a_person_only_answer(proj, run, conn, new_ticket, monkeypatch):  # noqa: F811
    # as on the old path (test_phone_review): the person's decision waits for the workspace's own process
    tid, req, key = review_round(proj, run, conn, new_ticket)
    propose(proj, "Book the hall")
    preq = [m for m in conn.sent if m.get("kind") == "request" and "ticket" not in m][-1]
    before = len(tickets.list_all(proj))
    monkeypatch.setenv("CLAUDECODE", "1")
    deliver(run, conn, device_answer(key, req, "accept"), device_answer(key, preq, "make"))
    assert tickets.load(proj, tid)["status"] == "review" and len(tickets.list_all(proj)) == before
    assert not owner_states(conn, req["id"]) and not owner_states(conn, preq["id"])
    monkeypatch.delenv("CLAUDECODE")
    assert run("relay", "inbox", "--json")[0] == 0  # the workspace's own pull: both are used now
    assert tickets.load(proj, tid)["status"] == "done" and len(tickets.list_all(proj)) == before + 1
    assert owner_states(conn, req["id"]) == [("answered", "phone", None)]
    assert owner_states(conn, preq["id"]) == [("answered", "phone", None)]
