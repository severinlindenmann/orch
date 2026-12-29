"""A text from the phone is acted on and confirmed by the process that waits for the relay
(`orch relay inbox --since`), not by the next automation pass (ORCH-5826). The pass still takes the message:
it starts the helper, and nothing happens twice."""

import json

import pytest
from fakes import WS
from test_ticket_view import PHONE

from orch import inbox_sorted, phone_view, relay, runs, ticketindex, tickets

M = "m_n3wt1cket000a001"


@pytest.fixture
def conn(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def text_msg(mid=M, ticket=None, **body):
    m = {
        "schema": "orch.msg/1",
        "id": mid,
        "from": PHONE,
        "to": WS,
        "type": "text",
        "created_at": tickets.now(),
        "body": {
            "text": "Order the spring flowers",
            "client_id": "3d2c1b0a-9e8f-4a7b-8c6d-5e4f3a2b1c0d",
            **body,
        },
    }
    return {**m, "ticket": ticket} if ticket else m


def acks(conn, mid=M):
    return [
        m for m in conn.sent if m.get("reply_to") == mid and m["body"].get("update", {}).get("kind") == "ack"
    ]


def lines(proj, tid, words="Order the spring flowers"):
    return [
        h for h in tickets.load(proj, tid)["history"] if h.get("chat_message") and words in h.get("text", "")
    ]


def the_pass(proj):
    return {i["message"]["id"]: i for i in relay.inbox(proj)}


def test_a_new_ticket_is_made_and_confirmed_by_the_listener(proj, conn):
    conn.inbox.append(text_msg())
    got = relay.since(proj, 0, 0)
    (t,) = tickets.list_all(proj)
    assert [m["ticket"] for m in acks(conn)] == [t["id"]], "confirmed in the same call"
    assert [(i["id"], i["seen"]) for i in got["items"]] == [(M, False)], (
        "the pass is still woken for the helper"
    )
    item = the_pass(proj)[M]
    assert item["note"] == f"new ticket {t['id']}" and item["applied"] == t["id"]
    assert len(tickets.list_all(proj)) == 1 and len(acks(conn)) == 1 and len(lines(proj, t["id"])) == 1
    assert M in relay.seen(proj)


def test_a_text_on_a_ticket_reaches_it_once_and_the_pass_may_start_its_helper(proj, new_ticket, conn):
    tid = new_ticket("Plan the spring fair")
    conn.inbox.append(text_msg(ticket=tid))
    relay.since(proj, 0, 0)
    assert len(acks(conn)) == 1 and len(lines(proj, tid)) == 1
    item = the_pass(proj)[M]
    assert item["note"].startswith("added to") and item["applied"] == tid, "what the automation looks for"
    assert len(acks(conn)) == 1 and len(lines(proj, tid)) == 1
    assert len([p for p in runs._pending_read(proj, tid) if p["id"] == "p_" + M[2:]]) == 1


def test_a_text_in_chat_is_confirmed_at_once_and_kept_once(proj, conn):
    conn.inbox.append(text_msg(general=True))
    relay.since(proj, 0, 0)
    gid = tickets.general_id(proj)
    assert gid and len(acks(conn)) == 1
    assert the_pass(proj)[M]["note"].startswith("added to")
    assert len(acks(conn)) == 1 and tickets.list_all(proj) == []
    assert len([p for p in runs._pending_read(proj, gid) if p["id"] == "p_" + M[2:]]) == 1


def test_what_the_person_moved_meanwhile_stays_where_they_put_it(proj, new_ticket, conn):
    conn.inbox.append(text_msg())
    relay.since(proj, 0, 0)
    other = tickets.load(proj, new_ticket("Garden"))
    row = next(r for r in inbox_sorted.items(proj) if r["id"] == M)
    inbox_sorted.place(proj, row, other, "put", by="human:t")
    the_pass(proj)
    row = next(r for r in inbox_sorted.items(proj) if r["id"] == M)
    assert row["ticket"]["id"] == other["id"]


def test_a_text_that_is_an_action_waits_for_the_pass(proj, conn, monkeypatch):
    """A Move, an Inbox action and a share are no texts to confirm: the pass does them, once."""
    took = []
    monkeypatch.setattr(relay, "_phone_text", lambda root, m, final=False: took.append(m["id"]) or ("", ""))
    conn.inbox += [
        text_msg("m_act10n0000000001", move={"id": "m_x"}),
        text_msg("m_act10n0000000002", inbox={"do": "keep"}),
        text_msg("m_act10n0000000003", drop=True),
    ]
    relay.since(proj, 0, 0)
    assert took == []


def test_a_text_the_listener_could_not_take_is_handled_by_the_pass(proj, conn, monkeypatch):
    real = relay._phone_text

    def away(*a, **k):
        raise relay.Transient("a file could not be fetched")

    monkeypatch.setattr(relay, "_phone_text", away)
    conn.inbox.append(text_msg())
    assert [i["seen"] for i in relay.since(proj, 0, 0)["items"]] == [False]
    monkeypatch.setattr(relay, "_phone_text", real)
    the_pass(proj)
    assert len(tickets.list_all(proj)) == 1 and len(acks(conn)) == 1


def test_a_text_of_another_workspace_is_never_acted_on_by_the_listener(proj, conn, monkeypatch):
    monkeypatch.setattr(relay, "_phone_text", lambda *a, **k: pytest.fail("only a phone's text"))
    conn.inbox.append({**text_msg(), "from": "ws_other00001"})
    relay.since(proj, 0, 0)
    assert tickets.list_all(proj) == [] and not acks(conn)
    assert json.dumps(conn.sent).count(M) <= 1


def test_a_text_that_came_between_two_waits_does_not_wait_for_the_work_in_between(proj, conn, monkeypatch):
    """Before each wait the listener does seconds of work in a big workspace: it looks for texts first and
    after each part of it."""
    order = []
    real = relay._phone_text
    monkeypatch.setattr(
        relay, "_phone_text", lambda root, m, f=False: order.append(m["id"]) or real(root, m, f)
    )
    monkeypatch.setattr(relay, "apply_allow_answers", lambda root: order.append("answers") or [])

    def views(root, between):
        order.append("views")
        conn.inbox.append(text_msg("m_n3wt1cket000b002"))

    monkeypatch.setattr(relay, "sync_phone_views", views)
    monkeypatch.setattr(relay, "sync_groups", lambda root: order.append("groups"))
    conn.inbox.append(text_msg())
    relay.since(proj, 0, 0)
    assert order == [M, "answers", "views", "m_n3wt1cket000b002", "groups"]


def test_without_a_phone_the_listener_asks_the_relay_no_more_than_before(proj, conn, monkeypatch):
    monkeypatch.setattr(relay, "no_phone", lambda root, check=False: True)
    pulls = []
    monkeypatch.setattr(relay, "_pull", lambda root, wait: pulls.append(wait) or ([], {}))
    relay.since(proj, 0, 7)
    assert pulls == [7]


def test_a_relay_that_is_away_is_asked_once_before_the_wait(proj, conn, monkeypatch):
    pulls = []

    def away(root, wait):
        pulls.append(wait)
        raise relay.Refused("The relay can't be reached.")

    monkeypatch.setattr(relay, "_pull", away)
    assert "can't be reached" in relay.since(proj, 0, 7)["warning"]
    assert pulls == [0, 7]


def test_the_ticket_and_the_id_of_its_text_are_written_together(proj, conn, monkeypatch):
    """A stop right after the ticket was written must not make a second one on the next try."""
    monkeypatch.setattr(relay, "_describe", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    monkeypatch.setattr(tickets, "ext_set", lambda *a, **k: pytest.fail("a second write of the same ticket"))
    with pytest.raises(KeyboardInterrupt):
        relay._phone_text(proj, text_msg())
    (t,) = tickets.list_all(proj)
    assert t["ext"]["relay"] == {"origin": "phone", "from": PHONE, "message": M}
    assert relay._ticket_by_message(proj, M) == t["id"]


def test_how_often_one_new_ticket_looks_through_all_tickets(proj, new_ticket, conn, monkeypatch):
    """Counted, not timed: with 10,000 tickets each look costs about 0.15 s. It was 10 on
    develop of 25 Dec (eeb4d5fe50), and is 8 with ORCH-5826."""
    for i in range(5):
        new_ticket(f"Ticket {i}")
    relay.inbox(proj)
    looks = []
    real = ticketindex._look
    monkeypatch.setattr(ticketindex, "_look", lambda root: looks.append(1) or real(root))
    relay._phone_text(proj, text_msg())
    assert len(acks(conn)) == 1
    assert len(looks) <= 8


def test_a_text_that_comes_while_the_phones_pages_are_made_is_taken_between_them(proj, conn, monkeypatch):
    """That step alone takes over 3 seconds with 10,000 tickets (the Review cards most of it)."""
    order = []
    real = relay._phone_text
    monkeypatch.setattr(
        relay, "_phone_text", lambda root, m, f=False: order.append("text") or real(root, m, f)
    )

    def light(root):
        order.append("light")
        conn.inbox.append(text_msg())

    monkeypatch.setattr(phone_view, "sync_light", light)
    monkeypatch.setattr(phone_view, "sync_cards", lambda root: order.append("cards"))
    monkeypatch.setattr(relay, "send_working", lambda root: order.append("working"))
    relay.since(proj, 0, 0)
    assert order[:3] == ["light", "text", "cards"]
