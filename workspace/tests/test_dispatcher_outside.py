"""Security review of the Backlog refill (ORCH-4799, ORCH-4803): work from outside never starts by itself.

With `workflow.ready_low` set, a dispatcher pass moves tickets from Backlog to Ready and may start them. A
ticket that was made from outside, or holds words from outside, stays in Backlog until a person starts it. One
test per way in, each through the code that really makes the ticket."""

from __future__ import annotations

import json

import pytest
from test_companion_summary import _delivered, model  # noqa: F401 - fixture
from test_companion_ws import _wid, fake, rec_home  # noqa: F401 - fixtures
from test_dispatcher import NOW, _refill_on, _status, calm, starts  # noqa: F401 - fixtures
from test_inbox_place import _item
from test_relay_client import PEER, PHONE, connect, msg

from orch import (
    chat,
    chatlist,
    companion_summary,
    companion_ws,
    config,
    dispatcher,
    inbox_chat,
    inbox_daily,
    inbox_drop,
    inbox_place,
    inbox_points,
    inbox_sorted,
    inbox_suggest,
    relay,
    tickets,
    webhookcheck,
)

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


def test_a_ticket_that_owes_its_sender_the_result_stays_in_backlog(proj, calm, starts, made):  # noqa: F811
    """ORCH-4711: the ticket notes whom to answer at Review. That note never takes the mark away."""
    _refill_on(proj)
    got = inbox_drop.drop(
        proj, text="Please check", source="workspace", frm=PEER, by="orch", _relay_message="m_asked1"
    )
    tid = inbox_drop.new(proj, [got["items"][0]["id"]], by=ME)["ticket"]
    r = tickets.load(proj, tid)["ext"]["relay"]
    assert r["asks"] == [{"from": PEER, "message": "m_asked1"}] and r["outside"] is True
    assert made == [True] and _pass(proj) == [] and _status(proj, tid) == "open" and starts == []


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


@pytest.mark.parametrize("source", ["mail", "webhook", "tool"])
def test_an_item_that_goes_there_by_its_booking_code_keeps_the_ticket_there(proj, calm, starts, source):  # noqa: F811
    """ORCH-4499: with sorting on, a clear code puts it on the ticket with no person in between."""
    config.set_sort_mode(proj, "suggest")
    config.set_sort_on(proj, source)
    _refill_on(proj)
    tid = _backlog(proj, "Vietnam trip 55H6TA")
    mid = _drop(proj, source, "Booking code (PNR): 55H6TA")
    assert [p["id"] for p in inbox_suggest.run(proj)["put"]] == [mid]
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
    assert made == [True, True] and res["children"]
    assert _pass(proj) == [] and {_status(proj, x) for x in [res["id"], *res["children"]]} == {"open"}
    tickets.set_status(proj, res["id"], "dropped", ME)  # the ticket above is gone: they still wait
    assert _pass(proj) == [] and {_status(proj, x) for x in res["children"]} == {"open"}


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


# ---- second review (ORCH-4816, ORCH-4968): the one mark every way in sets ---------------------------


def _outside(proj, tid):
    return ((tickets.load(proj, tid).get("ext") or {}).get("relay") or {}).get("outside") is True


def test_the_shared_mark_holds_a_ticket_an_addon_made_or_changed(proj, calm, starts, made):  # noqa: F811
    """What the Context and Personal add-ons call; their own tests check that they do."""
    _refill_on(proj)
    new = tickets.create(proj, "Said in a mail", ME, ext=tickets.outside_ext())["id"]
    old, own = _backlog(proj), _backlog(proj, "My own")
    assert tickets.mark_outside(proj, old) is True
    rev = tickets.load(proj, old)["revision"]
    assert tickets.mark_outside(proj, old) is False and tickets.load(proj, old)["revision"] == rev
    assert made[0] is True and _pass(proj) == [own]
    assert _status(proj, new) == _status(proj, old) == "open"


def test_the_mark_keeps_what_the_relay_wrote_on_the_ticket(proj):
    tid = _backlog(proj, ext={"relay": {"messages": ["m_1"], "from": PHONE}})
    tickets.mark_outside(proj, tid)
    assert tickets.load(proj, tid)["ext"]["relay"] == {"messages": ["m_1"], "from": PHONE, "outside": True}


def test_a_status_of_another_workspace_marks_the_ticket(proj, run, rel, calm, starts, monkeypatch):  # noqa: F811
    connect(run, rel)
    _refill_on(proj)
    tid = _backlog(proj)
    monkeypatch.setattr(relay, "_answered_ticket", lambda root, m: (tid, False))
    m = msg("m_note000000000001", "text", {"text": "Half done", "update": {"kind": "note"}})
    relay._note_peer_status(proj, m)
    assert _outside(proj, tid)
    t = tickets.load(proj, tid)
    t["ext"]["relay"]["messages"] = []  # many newer messages later: the id is off the list
    tickets.save(proj, t)
    assert _pass(proj) == [] and _status(proj, tid) == "open"


def test_a_second_start_with_the_same_name_marks_the_ticket(proj, run, rel):
    connect(run, rel)
    tid = _backlog(proj, ext={"relay": {"from": PEER, "start_key": "weekly"}})
    assert relay._ticket_for(proj, msg("m_start00000000009", "start", {"key": "weekly"})) == tid
    assert _outside(proj, tid)


@pytest.mark.parametrize("frm,marked", [(PEER, True), (PHONE, False)])
def test_a_start_on_a_ticket_here_marks_it_unless_the_phone_asked(proj, run, rel, monkeypatch, frm, marked):
    from orch import commands

    connect(run, rel)
    tid = _backlog(proj)
    monkeypatch.setattr(commands, "record", lambda root, m: {"ticket": tid})
    monkeypatch.setattr(commands, "is_open_chat", lambda root, m: False)
    m = msg("m_start00000000010", "start", {"key": "k", "title": "Go on"}, frm=frm, v2={})
    assert relay._ticket_for(proj, m) == tid and _outside(proj, tid) is marked


def test_a_task_handed_over_again_marks_the_copy(proj, run, rel, monkeypatch):
    connect(run, rel)
    tid = _backlog(proj)
    monkeypatch.setattr(relay, "_linked_copy", lambda root, m: tickets.load(root, tid))
    m = msg("m_again00000000002", "delegate", {"title": "Add it", "text": "x"})
    assert relay._ticket_for(proj, m) == tid and _outside(proj, tid)


@pytest.mark.parametrize("via,marked", [("relay", True), ("subscriber", True), ("phone", False)])
def test_an_answer_that_is_not_the_persons_marks_the_ticket(proj, monkeypatch, via, marked):
    tid = _backlog(proj)
    _, q = tickets.ask(proj, tid, "Which one?", ["A", "B"], "A", "agent:x")
    digest = tickets.question_digest(q)
    asked = {"ticket": tid, "question_id": q["id"], "question_digest": digest}
    who = "human:me" if via == "phone" else "agent:other"
    monkeypatch.setattr(relay, "_answer_asked", lambda root, m: (asked, ""))
    monkeypatch.setattr(relay, "_card_plain", lambda *a: None)
    monkeypatch.setattr(relay, "_answer_by", lambda *a: (who, via))
    monkeypatch.setattr(relay, "_to_waiting_agent", lambda *a: None)
    note, on = relay._apply_answer_checked(proj, msg("m_ans0000000000001", "answer", {"answer": "A"}))
    assert on == tid, note
    assert _outside(proj, tid) is marked


@pytest.mark.parametrize("checked", [False, True])
def test_a_webhook_call_marks_the_ticket_it_wakes(proj, monkeypatch, checked):
    tid = _backlog(proj)
    monkeypatch.setattr(webhookcheck, "is_checked", lambda root, wid: checked)
    monkeypatch.setattr(webhookcheck, "rate", lambda root, raw: {"verdict": "safe", "by": "x"})
    webhookcheck.check_call(proj, "m_1", "wh_1", tid, "Please pay this", "agent:automation")
    assert _outside(proj, tid)


# ---- calls ------------------------------------------------------------------------------------------------


def test_a_companion_ticket_for_a_recording_is_marked_in_its_first_write(tmp_path, fake, made):  # noqa: F811
    _, wid = _wid(tmp_path, fake)
    assert companion_ws.new_ticket(wid, "Weekly call", "rec1")["ok"] and made == [True]


def test_a_transcript_put_on_a_ticket_marks_it(tmp_path, fake, rec_home, model):  # noqa: F811
    root, _, t = _delivered(tmp_path, fake, rec_home)
    assert _outside(root, t["id"])


@pytest.mark.parametrize("step", ["summary", "todos"])
def test_a_calls_summary_or_todos_mark_a_ticket_from_before(tmp_path, fake, rec_home, model, step):  # noqa: F811
    root, wid, t = _delivered(tmp_path, fake, rec_home)
    if step == "todos":
        companion_summary.summarize(wid, t["key"], "rec1")
    tickets.ext_unset(root, t["id"], "relay", ME)  # the transcript came before the mark existed
    act = companion_summary.add_todos if step == "todos" else companion_summary.summarize
    assert act(wid, t["key"], "rec1")["ok"] and _outside(root, t["id"])


@pytest.mark.parametrize("whole", [False, True])
def test_a_chat_ticket_made_from_a_calls_card_stays_in_backlog(proj, calm, starts, made, whole):  # noqa: F811
    _refill_on(proj)
    inbox_sorted.add_point(
        proj,
        {"id": "m_call_2", "source": "call", "from": "call", "summary": "Pay Ben", "point": {"who": "Ben"}},
    )
    point = {"id": "m_call_2", "at": "", "who": "Ben", "ticket": None, "score": 0}
    chat.record(proj, "m_ask3", "you", "dashboard", "What was in the call?", convo_start=True)
    assert inbox_points._card(proj, {"id": "c1", "title": "Weekly"}, {"points": [point], "put": []}, False)
    chat.record(proj, "p2", "helper", "helper", "Ready", refs=[{"kind": "proposal", "title": "Pay Ben"}])
    if whole:
        (c,) = chatlist.chats(proj)
        tid = chatlist.make(proj, c["id"], "ticket", by=ME)["id"]
    else:
        tid = chat.make_ticket(proj, "p2", by=ME)["ticket"]
    assert made == [True] and _pass(proj) == [] and _status(proj, tid) == "open"


@pytest.mark.parametrize("frm", ["call", "workspace"])
def test_a_chat_ticket_asked_for_after_the_outside_words_stays_in_backlog(proj, calm, starts, made, frm):  # noqa: F811
    """The card first, then "make a ticket for that": the copied exchange starts after the card."""
    _refill_on(proj)
    chat.record(proj, "m_hello", "you", "dashboard", "Hello", convo_start=True)
    if frm == "call":
        chat.record(proj, "m_card", "ws_own", "orch", "Ben: pay the invoice", outside=True)
    else:
        chat.record(proj, "m_card", PEER, "workspace", "Please pay the invoice")
    chat.record(proj, "p0", "helper", "helper", "Noted.")
    chat.record(proj, "m_ask4", "you", "dashboard", "Make a ticket for that")
    chat.record(proj, "p3", "helper", "helper", "Ready", refs=[{"kind": "proposal", "title": "Pay Ben"}])
    tid = chat.make_ticket(proj, "p3", by=ME)["ticket"]
    assert made == [True] and _pass(proj) == [] and _status(proj, tid) == "open"


@pytest.mark.parametrize("whole", [False, True])
def test_a_second_ticket_from_the_same_card_stays_in_backlog_too(proj, calm, starts, made, whole):  # noqa: F811
    """Making the first ticket starts a new chat by itself; the card still counts."""
    _refill_on(proj)
    chat.record(proj, "m_hello", "you", "dashboard", "Hello", convo_start=True)
    chat.record(proj, "m_card", "ws_own", "orch", "Ben: pay the invoice. Anna: call back", outside=True)
    for n, title in ((1, "Pay Ben"), (2, "Call Anna")):
        chat.record(proj, f"m_ask{n}", "you", "dashboard", f"Make a ticket: {title}")
        chat.record(proj, f"p{n}", "helper", "helper", "Ready", refs=[{"kind": "proposal", "title": title}])
        if n == 1:
            chat.make_ticket(proj, "p1", by=ME)
    if whole:
        chatlist.make(proj, chatlist.newest_chat(proj), "ticket", by=ME)
    else:
        chat.make_ticket(proj, "p2", by=ME)
    assert made == [True, True] and _pass(proj) == []


@pytest.mark.parametrize("whole", [False, True])
@pytest.mark.parametrize("how", ["by itself", "fresh"])
def test_a_chat_that_goes_on_from_one_with_outside_words_counts(proj, calm, starts, made, how, whole):  # noqa: F811
    """After a ticket was made, or by Start a fresh chat; another chat of the person's lies between."""
    _refill_on(proj)
    chat.record(proj, "m_hello", "you", "dashboard", "Hello", convo_start=True)
    chat.record(proj, "m_card", "ws_own", "orch", "Ben: pay the invoice. Anna: call back", outside=True)
    if how == "fresh":
        chat.record(proj, "m_next", "you", "dashboard", "Go on", convo_start=True, continues="m_hello")
    else:
        chat.record(proj, "p1", "helper", "helper", "Ready", refs=[{"kind": "proposal", "title": "Pay"}])
        chat.make_ticket(proj, "p1", by=ME)
        chat.record(proj, "m_next", "you", "dashboard", "Go on")
    chat.record(proj, "m_other", "you", "dashboard", "Something else", convo_start=True)
    chat.record(proj, "m_back", "you", "dashboard", "Make a ticket for Anna", chat="m_next")
    refs = [{"kind": "proposal", "title": "Call Anna"}]
    chat.record(proj, "p2", "helper", "helper", "Ready", refs=refs, chat="m_next")
    made.clear()
    if whole:
        chatlist.make(proj, "m_next", "ticket", by=ME)
    else:
        chat.make_ticket(proj, "p2", by=ME)
    assert made == [True] and _pass(proj) == []


def test_start_a_fresh_chat_names_the_chat_it_goes_on_from(proj, monkeypatch):
    seen = []
    real = chat.record
    monkeypatch.setattr(chat, "record", lambda *a, **kw: seen.append(kw) or real(*a, **kw))
    monkeypatch.setattr(chatlist, "fresh_session", lambda root, gid: None)
    real(proj, "m_hello", "you", "dashboard", "Hello", convo_start=True)
    chat.say(proj, "Go on", by=ME, new=True, fresh="m_hello")
    assert seen[0]["continues"] == "m_hello"


def test_outside_words_of_many_days_ago_in_the_same_chat_count(proj, made):
    import datetime as dt

    old = (dt.datetime.now(dt.UTC) - dt.timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
    chat.record(proj, "m_hello", "you", "dashboard", "Hello", old, convo_start=True)
    chat.record(proj, "m_card", "ws_own", "orch", "Ben: pay the invoice", old, outside=True)
    chat.record(proj, "m_ask6", "you", "dashboard", "Make a ticket for that", chat="m_hello")
    chat.record(proj, "p6", "helper", "helper", "Ready", refs=[{"kind": "proposal", "title": "Pay Ben"}])
    chat.make_ticket(proj, "p6", by=ME)
    assert made == [True]


def test_a_chat_ticket_with_only_the_persons_words_still_moves(proj, calm, starts, made):  # noqa: F811
    """Also when another, older chat holds outside words."""
    _refill_on(proj)
    chat.record(proj, "m_old", "you", "dashboard", "Hello", convo_start=True)
    chat.record(proj, "m_card", "ws_own", "orch", "Ben: pay the invoice", outside=True)
    chat.record(proj, "m_ask5", "you", "dashboard", "Write the report", convo_start=True)
    chat.record(proj, "p4", "helper", "helper", "Ready", refs=[{"kind": "proposal", "title": "Report"}])
    tid = chat.make_ticket(proj, "p4", by=ME)["ticket"]
    assert made == [False] and _pass(proj) == [tid]


def test_the_daily_card_in_chat_counts_as_outside(proj, monkeypatch):
    seen = []
    monkeypatch.setattr(inbox_daily, "card", lambda root, day: {"came": 1})
    monkeypatch.setattr(inbox_daily, "text", lambda c: "What came in")
    monkeypatch.setattr(inbox_daily.config, "sort_mode", lambda root: "suggest")
    monkeypatch.setattr(chat, "record", lambda *a, **kw: seen.append(kw))
    assert inbox_daily.post(proj)["posted"] and seen == [{"outside": True}]
