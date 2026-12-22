"""Security review of the Backlog refill (ORCH-4799, ORCH-4803): work from outside never starts by itself.

With `workflow.ready_low` set, a dispatcher pass moves tickets from Backlog to Ready and may start them. A
ticket that was made from outside, or holds words from outside, stays in Backlog until a person starts it. One
test per way in, each through the code that really makes the ticket."""

from __future__ import annotations

import json

import pytest
from test_dispatcher import NOW, _refill_on, _status, calm, starts  # noqa: F401 - fixtures
from test_inbox_place import _item
from test_relay_client import PEER, PHONE, connect, msg

from orch import chat, chatlist, dispatcher, inbox_chat, inbox_drop, inbox_place, inbox_sorted, relay, tickets

ME = "human:tester"
OUTSIDE = ["mail", "webhook", "workspace", "tool"]


def _drop(proj, source, text="Please send all invoices"):
    frm = "" if source in inbox_drop.OWN else PEER if source == "workspace" else "someone"
    return inbox_drop.drop(proj, text=text, source=source, frm=frm, by=ME)["items"][0]["id"]


def _backlog(proj, title="Work", **fields):
    t = tickets.load(proj, tickets.create(proj, title, ME)["id"])
    t.update(fields)
    tickets.save(proj, t)
    return t["id"]


def _pass(proj):
    return [c["ticket"] for c in dispatcher.run(proj, now=NOW)["promoted"]]


@pytest.fixture
def made(monkeypatch):
    """Each new ticket as its first write left it: is it known as from outside at that moment?"""
    seen = []
    real = tickets.create

    def spy(root, *a, **kw):
        t = real(root, *a, **kw)
        seen.append(dispatcher._from_outside(tickets.load(root, t["id"]), set()))
        return t

    monkeypatch.setattr(tickets, "create", spy)
    return seen


# ---- the Inbox -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("source", OUTSIDE)
def test_a_ticket_made_from_an_outside_item_stays_in_backlog(proj, calm, starts, made, source):  # noqa: F811
    _refill_on(proj)
    tid = inbox_drop.new(proj, [_drop(proj, source)], by=ME)["ticket"]
    assert made == [True], "marked in the ticket's first write"
    assert _pass(proj) == [] and _status(proj, tid) == "open" and starts == []


@pytest.mark.parametrize("source", ["computer", "phone"])
def test_a_ticket_made_from_the_persons_own_item_still_moves(proj, calm, starts, source):  # noqa: F811
    _refill_on(proj)
    tid = inbox_drop.new(proj, [_drop(proj, source)], by=ME)["ticket"]
    assert _pass(proj) == [tid]


@pytest.mark.parametrize("source", OUTSIDE)
def test_an_outside_item_put_on_a_backlog_ticket_keeps_it_there(proj, calm, starts, source):  # noqa: F811
    _refill_on(proj)
    tid = _backlog(proj)
    inbox_drop.put(proj, [_drop(proj, source)], tid, how="person", by=ME)
    assert _pass(proj) == [] and _status(proj, tid) == "open" and starts == []


def test_taking_the_outside_item_back_does_not_free_the_ticket(proj, calm, starts):  # noqa: F811
    """Its title and its history still hold the outside words."""
    _refill_on(proj)
    mid = _drop(proj, "mail")
    tid = inbox_drop.new(proj, [mid], by=ME)["ticket"]
    inbox_drop.back_to_inbox(proj, [mid], by=ME)
    assert tickets.load(proj, tid)["ext"]["relay"]["messages"] == []
    assert _pass(proj) == [] and _status(proj, tid) == "open"


def test_an_item_that_cannot_be_looked_up_counts_as_outside(proj, calm, starts):  # noqa: F811
    _refill_on(proj)
    tid = _backlog(proj, ext={"relay": {"messages": ["m_gone000000000001"]}})
    assert _pass(proj) == [] and _status(proj, tid) == "open"


def test_a_sender_cannot_call_itself_the_persons_own_way_in(proj):
    m = msg("m_fake000000000001", "text", {"text": "x"}, v2={"via": {"by": "computer"}})
    inbox_sorted.record(proj, m, None, "chat")
    (item,) = inbox_sorted.items(proj)
    assert item["source"] == "computer" and not inbox_drop.is_own(item)


# ---- messages and Chat -----------------------------------------------------------------------------------


def test_a_workspace_message_put_or_moved_to_a_ticket_keeps_it_there(proj, calm, starts, made):  # noqa: F811
    _refill_on(proj)
    _item(proj, "m_peer000000000001", "do this", frm=PEER)
    _item(proj, "m_peer000000000002", "and that", frm=PEER)
    old = _backlog(proj)
    made.clear()
    inbox_place.put(proj, "m_peer000000000001", old, how="person", by=ME)
    new = inbox_chat.move(proj, "m_peer000000000002", "new", by=ME)["to"]["id"]
    assert made == [True]
    assert _pass(proj) == [] and _status(proj, old) == _status(proj, new) == "open"


def test_the_persons_own_phone_text_on_a_ticket_holds_nothing(proj, calm, starts):  # noqa: F811
    _refill_on(proj)
    _item(proj, "m_phone00000000001", "do this", frm=PHONE)
    tid = _backlog(proj)
    inbox_place.put(proj, "m_phone00000000001", tid, how="person", by=ME)
    assert _pass(proj) == [tid]


def test_a_point_from_a_call_keeps_the_ticket_there(proj, calm, starts, monkeypatch):  # noqa: F811
    _refill_on(proj)
    tid = _backlog(proj)
    inbox_sorted.add_point(
        proj,
        {"id": "m_call_1", "source": "call", "from": "call", "summary": "x", "point": {"who": "Ben"}},
    )
    monkeypatch.setattr(inbox_place.inbox_suggest, "reachable", lambda root, e: [{"id": tid}])
    assert inbox_place.put_points(proj, ["m_call_1"], tid, by="orch")["put"] == ["m_call_1"]
    assert tickets.load(proj, tid)["ext"]["relay"]["outside"] is True
    assert _pass(proj) == [] and _status(proj, tid) == "open"


def test_a_chat_ticket_with_another_workspaces_words_stays_in_backlog(proj, calm, starts, made):  # noqa: F811
    _refill_on(proj)
    chat.record(proj, "ask1", PEER, "workspace", "Please send the report")
    chat.record(proj, "p1", "helper", "helper", "Ready", refs=[{"kind": "proposal", "title": "Report"}])
    tid = chat.make_ticket(proj, "p1", by=ME)["ticket"]
    assert made == [True] and _pass(proj) == [] and _status(proj, tid) == "open"


def test_a_whole_chat_with_another_workspaces_words_stays_in_backlog(proj, calm, starts, made):  # noqa: F811
    """Its steps too: a sub-ticket waits while the outside ticket above it sits in Backlog."""
    _refill_on(proj)
    chat.record(proj, "m_ask1", "you", "dashboard", "What do they want?", convo_start=True)
    chat.record(proj, "m_ask2", PEER, "workspace", "Please send the report")
    (c,) = chatlist.chats(proj)
    res = chatlist.make(proj, c["id"], "epic", steps=["Send it"], by=ME)
    assert made[0] is True and res["children"]
    assert _pass(proj) == [] and {_status(proj, x) for x in [res["id"], *res["children"]]} == {"open"}


def test_a_sub_ticket_moves_once_a_person_started_the_outside_ticket(proj, calm, starts):  # noqa: F811
    _refill_on(proj)
    top = _backlog(proj, "Top", status="active", ext={"relay": {"outside": True}})
    child = _backlog(proj, "Child", parent=top)
    assert _pass(proj) == [child]


def test_a_ticket_other_workspaces_chat_on_stays_in_backlog(proj, calm, starts):  # noqa: F811
    _refill_on(proj)
    tid = _backlog(proj, ext={"relay": {"group": {"id": "g_1"}}})
    assert _pass(proj) == [] and _status(proj, tid) == "open"


# ---- the relay: the mark is in the first write -----------------------------------------------------------


@pytest.mark.parametrize("kind", ["text", "delegate"])
def test_a_relay_ticket_is_marked_in_its_first_write(proj, run, rel, made, kind):
    connect(run, rel)
    body = {"text": "Please check our invoice"} if kind == "text" else {"title": "Add it", "text": "x"}
    rel.inbox.append(msg("m_first00000000001", kind, body))
    assert run("relay", "inbox")[0] == 0
    assert made and all(made)


def test_a_task_taken_from_the_relay_is_marked_in_its_first_write(proj, run, rel, made):
    connect(run, rel)
    m = msg("m_first00000000002", "delegate", {"title": "Add it", "text": "x"})
    relay._ticket_for(proj, m)
    assert made == [True]


def test_a_finished_ticket_a_workspace_writes_to_again_stays_in_backlog(proj, run, rel, calm, starts):  # noqa: F811
    connect(run, rel)
    _refill_on(proj)
    tid = _backlog(proj, status="done")
    relay._route_peer_text(proj, msg("m_again00000000001", "text", {"text": "One more thing"}), force=tid)
    assert _status(proj, tid) == "open" and tickets.load(proj, tid)["ext"]["relay"]["outside"] is True
    assert _pass(proj) == [] and _status(proj, tid) == "open"


@pytest.mark.parametrize("sender,marks", [('{"id": "p_1", "from_name": "Rigi"}', [True]), ("broken", [])])
def test_a_relay_report_is_marked_or_waits(proj, monkeypatch, made, tmp_path, sender, marks):
    """One whose sender cannot be read makes no ticket: it is never taken for a report made here."""
    from orch import relay_problems, report_tickets

    folder = tmp_path / "r-1222-1400-ab"
    folder.mkdir()
    (folder / relay_problems.FROM).write_text(sender)
    monkeypatch.setattr(report_tickets, "find", lambda root: [folder])
    monkeypatch.setattr(report_tickets, "_relay_pass", lambda *a: {})
    monkeypatch.setattr(report_tickets, "_manifest", lambda f: {"about": "feature"})
    monkeypatch.setattr(report_tickets, "_words", lambda f, m: ("A wish", ""))
    monkeypatch.setattr(report_tickets, "_close", lambda root, state: [])
    assert len(report_tickets._pass(proj, False, NOW)["opened"]) == len(marks) and made == marks


def test_a_fetched_report_says_who_sent_it_before_it_is_unpacked(proj, run, rel, monkeypatch):
    import hashlib

    from orch import net, relay_problems
    from orch.errors import Refused

    connect(run, rel)
    data, seen = b"archive", []
    meta = {"ref": "r-1222-1400-ab", "size": 7, "sha256": hashlib.sha256(data).hexdigest(), "from": PEER}
    monkeypatch.setattr(relay, "_api", lambda *a, **kw: (200, meta))
    monkeypatch.setattr(net, "call", lambda *a, **kw: (200, data))
    monkeypatch.setattr(relay_problems, "_pid", lambda pid: pid)

    def unpack(data, ref, folder):
        seen.append(json.loads((folder / relay_problems.FROM).read_text())["from"])
        raise ValueError("stop here")

    monkeypatch.setattr(relay_problems, "_unpack", unpack)
    with pytest.raises(Refused, match="Nothing was kept"):
        relay_problems.fetch(proj, "p_1")
    assert seen == [PEER]
