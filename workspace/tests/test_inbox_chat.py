"""ORCH-3060: Sorted for you in Chat (draft A): the line under each item, Move with Undo, the unsure card.

The line says where the item went and why (best guess only for a model's guess) and which helper read it;
Move puts it elsewhere once and tells the old helper (not read = taken back, read = told to ignore it);
Undo is a move back; an item still in Chat with an unanswered guess has exactly one card with the 2-3 best
tickets.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from test_inbox_place import _item, _ticket
from test_relay_client import PEER

from orch import chat, inbox_chat, inbox_sorted, runs, tickets
from orch.errors import Refused

YOU = "human:tester"


def _row(proj, mid):
    return next(e for e in inbox_sorted.items(proj) if e["id"] == mid)


def _view(proj, mid):
    return inbox_chat.view(proj, _row(proj, mid), gid=tickets.general_id(proj))


def _guess(proj, mid, tid, score=60, by="model", why="the file mentions the Linde"):
    t = {"id": tid, "key": tickets.load(proj, tid).get("key")} if tid else None
    inbox_sorted.guess(proj, _row(proj, mid), t, score, why, by=by)


# ---- the line ----------------------------------------------------------------------------------------------


def test_an_item_only_in_chat_with_no_guess_has_no_line(proj):
    _item(proj, "m_chat0000000000001", "hello there")
    assert _view(proj, "m_chat0000000000001") is None


def test_a_named_item_says_where_and_why_without_best_guess(proj):
    tid = _ticket(proj, "Team lunch at the Linde")
    _item(proj, "m_chat0000000000002", "book the Linde", reason="named", ticket=tid)
    v = _view(proj, "m_chat0000000000002")
    assert v["where"]["kind"] == "ticket" and v["where"]["id"] == tid
    assert v["where"]["title"] == "Team lunch at the Linde"
    assert v["why"] == "you named it" and v["best_guess"] is False and v["read_by"] == []
    assert all(o["id"] != tid for o in v["options"])  # Move suggests other tickets, never where it is


def test_a_model_guess_put_there_is_a_best_guess_with_its_why(proj):
    tid = _ticket(proj, "Team lunch at the Linde")
    _item(proj, "m_chat0000000000003", "menu attached")
    _guess(proj, "m_chat0000000000003", tid, score=90)
    from orch import inbox_place

    inbox_place.put(proj, "m_chat0000000000003", tid, how="guess", by="orch")
    v = _view(proj, "m_chat0000000000003")
    assert v["where"]["id"] == tid and v["best_guess"] is True
    assert v["why"] == "the file mentions the Linde"


def test_a_program_guess_is_not_marked_best_guess(proj):
    tid = _ticket(proj, "Budget")
    _item(proj, "m_chat0000000000004", "about the budget")
    _guess(proj, "m_chat0000000000004", tid, score=100, by="orch", why="names it")
    from orch import inbox_place

    inbox_place.put(proj, "m_chat0000000000004", tid, how="guess", by="orch")
    assert _view(proj, "m_chat0000000000004")["best_guess"] is False


def test_the_line_names_the_helper_that_read_it(proj):
    tid = _ticket(proj, "Team lunch at the Linde")
    _item(proj, "m_chat0000000000005", "book it", reason="named", ticket=tid)
    runs.pending_add(proj, tid, YOU, "message", "book it", "phone", "p_chat0000000000005")
    assert _view(proj, "m_chat0000000000005")["read_by"] == []
    runs.mark_delivered(proj, tid, ["p_chat0000000000005"])
    rb = _view(proj, "m_chat0000000000005")["read_by"]
    assert [r["id"] for r in rb] == [tid]


def test_chat_status_carries_the_line_and_the_needs_you_count(proj):
    gid = tickets.ensure_general(proj, YOU)
    a, b = _ticket(proj, "Budget for next year"), _ticket(proj, "Monthly sales report")
    for mid, words in (("m_chat0000000000006", "budget next year"), ("m_chat0000000000007", "lunch")):
        chat.record(proj, mid, "you", "phone", words)
        _item(proj, mid, words, ticket=gid)
    _guess(proj, "m_chat0000000000006", a, score=55)
    st = chat.status(proj)
    by_id = {m["id"]: m for m in st["messages"]}
    card = by_id["m_chat0000000000006"]["sorted"]["unsure"]
    assert card["options"][0]["id"] == a and b in {o["id"] for o in card["options"]}
    assert "sorted" not in by_id["m_chat0000000000007"]
    assert st["needs_you"] == 1
    assert chat.read_day(proj, st["day"])["messages"][0]["sorted"]["unsure"]


# ---- the unsure card -------------------------------------------------------------------------------------


def test_the_card_has_at_most_three_tickets_guess_first(proj):
    ids = [_ticket(proj, f"Budget plan {n}") for n in range(5)]
    _item(proj, "m_card0000000000001", "budget plan")
    _guess(proj, "m_card0000000000001", ids[3], score=40)
    v = _view(proj, "m_card0000000000001")
    opts = v["unsure"]["options"]
    assert len(opts) == 3 and opts[0]["id"] == ids[3]
    assert v["why"] == "orch is not sure"


def test_no_card_for_a_sender_that_may_reach_no_ticket(proj):
    _ticket(proj, "Budget")
    _item(proj, "m_card0000000000002", "budget", frm=PEER)  # another workspace linked to nothing
    _guess(proj, "m_card0000000000002", None, score=100, by="orch", why="no open ticket")
    assert _view(proj, "m_card0000000000002") is None


def test_the_card_goes_away_once_a_person_answered(proj):
    a = _ticket(proj, "Budget")
    _item(proj, "m_card0000000000003", "budget")
    _guess(proj, "m_card0000000000003", a)
    inbox_chat.move(proj, "m_card0000000000003", "chat", by=YOU)  # Keep in Chat
    v = _view(proj, "m_card0000000000003")
    assert "unsure" not in v and v["where"]["kind"] == "chat" and v["why"] == "kept in Chat by you"
    assert _row(proj, "m_card0000000000003")["guess"]["right"] is False  # the guess counts wrong


# ---- move and undo ---------------------------------------------------------------------------------------


def test_move_from_chat_puts_it_on_the_ticket_once_and_undo_brings_it_back(proj):
    gid = tickets.ensure_general(proj, YOU)
    a = _ticket(proj, "Budget")
    _item(proj, "m_move0000000000001", "the budget file", ticket=gid)
    r = inbox_chat.move(proj, "m_move0000000000001", a, by=YOU)
    assert r["changed"] and r["to"]["id"] == a and r["from"] == {"kind": "chat"}
    v = _view(proj, "m_move0000000000001")
    assert v["where"]["id"] == a and v["why"] == "moved by you" and v["back"] == {"kind": "chat"}
    again = inbox_chat.move(proj, "m_move0000000000001", a, by=YOU)
    assert again["changed"] is False
    inbox_chat.move(proj, "m_move0000000000001", "chat", by=YOU)  # Undo
    assert _view(proj, "m_move0000000000001")["where"] == {"kind": "chat"}


def test_move_takes_back_what_the_old_helper_did_not_read(proj):
    a, b = _ticket(proj, "Lunch"), _ticket(proj, "Budget")
    _item(proj, "m_move0000000000002", "budget", reason="named", ticket=a)
    runs.pending_add(proj, a, YOU, "message", "budget", "phone", "p_move0000000000002")
    r = inbox_chat.move(proj, "m_move0000000000002", b, by=YOU)
    assert r["old_helper"] == "taken back"
    assert runs.undelivered(proj, a) == []


def test_move_tells_the_old_helper_that_read_it_to_ignore_it(proj):
    a, b = _ticket(proj, "Lunch"), _ticket(proj, "Budget")
    _item(proj, "m_move0000000000003", "budget", reason="named", ticket=a)
    t = tickets.load(proj, a)
    t.setdefault("ext", {})["relay"] = {"messages": ["m_move0000000000003"]}  # as the router keeps it
    tickets.save(proj, t)
    runs.pending_add(proj, a, YOU, "message", "budget", "phone", "p_move0000000000003")
    runs.mark_delivered(proj, a, ["p_move0000000000003"])
    r = inbox_chat.move(proj, "m_move0000000000003", b, by=YOU)
    assert r["old_helper"] == "told"
    told = runs.undelivered(proj, a)
    assert len(told) == 1 and "Ignore it here" in told[0]["text"] and "Budget" in told[0]["text"]
    assert any("moved to" in h.get("text", "") for h in tickets.load(proj, a)["history"])
    # moved back: its helper gets it again, the list says where it is
    inbox_chat.move(proj, "m_move0000000000003", a, by=YOU)
    assert _view(proj, "m_move0000000000003")["where"]["id"] == a
    assert any("back here" in i["text"] for i in runs.undelivered(proj, a))


def test_move_to_a_new_ticket_uses_the_summary(proj):
    _item(proj, "m_move0000000000004", "Fernscout wants a demo in January")
    r = inbox_chat.move(proj, "m_move0000000000004", "new", by=YOU)
    assert r["changed"] and tickets.load(proj, r["to"]["id"])["title"] == "Fernscout wants a demo in January"


def _new_ticket(proj, mid, words="Please book the Linde for Friday"):
    _item(proj, mid, words)
    return inbox_chat.move(proj, mid, "new", by=YOU)["to"]["id"]


def test_undo_of_new_ticket_drops_the_ticket_it_made_and_undo_again_brings_it_back(proj):
    """ORCH-5528: each New ticket + Undo left one more open ticket on the board."""
    mid = "m_move0000000000021"
    tid = _new_ticket(proj, mid)
    for _ in range(2):  # Undo, and Undo of that Undo, as often as the person clicks
        r = inbox_chat.move(proj, mid, "chat", by=YOU)
        t = tickets.load(proj, tid)
        assert r["changed"] and r["to"]["kind"] == "chat" and t["status"] == "dropped"
        assert "was made only for it" in inbox_chat.text(r)
        assert [x["id"] for x in tickets.list_all(proj) if x["status"] not in tickets.CLOSED] == []
        r = inbox_chat.move(proj, mid, tid, by=YOU)
        assert r["to"]["id"] == tid and tickets.load(proj, tid)["status"] == "open"
        assert _row(proj, mid)["ticket"]["id"] == tid


def _step(proj, tid):
    tickets.check_add(proj, tid, "Call the Linde", YOU)


def _status(proj, tid):
    tickets.set_status(proj, tid, "active", YOU)


def _comment(proj, tid):
    tickets.log(proj, tid, "For six people, please.", YOU)


def _sub(proj, tid):
    tickets.create(proj, "Ask for the menu", YOU, parent=tid)


def _note(proj, tid):
    rev = tickets.revision(tickets.load(proj, tid))
    tickets.patch(proj, tid, rev, '{"note": "For six people"}', YOU)


def _second_item(proj, tid):
    _item(proj, "m_move0000000000023", "and a cake")
    inbox_chat.move(proj, "m_move0000000000023", tid, by=YOU)


@pytest.mark.parametrize("work", [_step, _status, _comment, _sub, _note, _second_item])
def test_undo_of_new_ticket_keeps_a_ticket_somebody_worked_on(proj, work):
    mid = "m_move0000000000022"
    tid = _new_ticket(proj, mid)
    work(proj, tid)
    before = tickets.load(proj, tid)["status"]
    r = inbox_chat.move(proj, mid, "chat", by=YOU)
    assert r["changed"] and r["to"]["kind"] == "chat"  # the item still moves back
    assert tickets.load(proj, tid)["status"] == before != "dropped"


def test_undo_of_new_ticket_keeps_a_ticket_a_helper_is_on(proj, monkeypatch):
    tid = _new_ticket(proj, "m_move0000000000024")
    real = runs.snapshot

    def snapshot(root, t=None, **kw):
        return SimpleNamespace(held=True) if t == tid else real(root, t, **kw)

    monkeypatch.setattr(runs, "snapshot", snapshot)
    inbox_chat.move(proj, "m_move0000000000024", "chat", by=YOU)
    assert tickets.load(proj, tid)["status"] == "open"


def test_a_ticket_the_person_made_is_never_dropped_by_a_move(proj):
    a = _ticket(proj, "Lunch", status="open")
    _item(proj, "m_move0000000000025", "lunch")
    inbox_chat.move(proj, "m_move0000000000025", a, by=YOU)
    inbox_chat.move(proj, "m_move0000000000025", "chat", by=YOU)
    assert tickets.load(proj, a)["status"] == "open"


def test_only_a_person_moves(proj):
    a = _ticket(proj, "Lunch")
    _item(proj, "m_move0000000000005", "lunch")
    with pytest.raises(Refused):
        inbox_chat.move(proj, "m_move0000000000005", a, by="agent:standin")


def test_the_command_moves_and_says_how_to_undo(proj, run):
    a = _ticket(proj, "Lunch")
    _item(proj, "m_move0000000000006", "lunch")
    key = tickets.load(proj, a)["key"]
    code, out, _ = run("chat", "move", "m_move0000000000006", key, "--by", YOU)
    assert (
        code == 0
        and f"Moved m_move0000000000006 to {key}" in out
        and "Undo: orch chat move m_move0000000000006 chat" in out
    )


def test_undo_after_taken_back_gives_the_helper_the_whole_item_again(proj):
    a, b = _ticket(proj, "Lunch"), _ticket(proj, "Budget")
    _item(proj, "m_move0000000000007", "the budget sheet\nwith three tabs", reason="named", ticket=a)
    t = tickets.load(proj, a)
    t.setdefault("ext", {})["relay"] = {"messages": ["m_move0000000000007"]}
    tickets.save(proj, t)
    runs.pending_add(proj, a, YOU, "message", "budget", "phone", "p_move0000000000007")
    assert inbox_chat.move(proj, "m_move0000000000007", b, by=YOU)["old_helper"] == "taken back"
    inbox_chat.move(proj, "m_move0000000000007", a, by=YOU)  # Undo
    back = runs.undelivered(proj, a)
    assert len(back) == 1 and "> the budget sheet" in back[0]["text"] and "From the inbox" in back[0]["text"]


def test_move_text_says_why_no_helper_started():
    res = {
        "id": "m1",
        "from": {"kind": "chat"},
        "to": {"kind": "ticket", "id": "t_x", "key": "ACME-1", "title": "Linde offer"},
        "changed": True,
        "old_helper": "",
        "started": "",
        "why_not": "the ticket is in Backlog",
    }
    out = inbox_chat.text(res)
    assert "Moved m1 to ACME-1 (Linde offer)." in out
    assert "No helper started: the ticket is in Backlog." in out
    assert out.endswith("Undo: orch chat move m1 chat")


# ---- a text from another workspace (ORCH-3471, owner 16 Dec) ----------------------------------------------


def test_a_workspace_thread_carries_the_line_for_their_text_and_never_for_ours(proj, monkeypatch):
    from orch import net, relay, relay_view

    directory = {"workspaces": [{"id": PEER, "name": "marketing", "can_send": {"text": True}}], "phones": []}
    monkeypatch.setattr(relay, "_read_dir", lambda root: directory)
    monkeypatch.setattr(relay_view, "thread", lambda r, ws: [])
    tid = _ticket(proj, "Quartalsbericht Q4")
    theirs, ours = "m_wsin000000000001", "m_wsout00000000001"
    _item(proj, theirs, "Kurze Frage zum Quartalsbericht Q4", frm=PEER, reason="named", ticket=tid)
    _item(proj, ours, "Ja, bitte", frm=PEER, reason="named", ticket=tid)  # a row for our id: never shown
    stored = [
        {"id": theirs, "at": "2026-12-08T12:34:00Z", "by": PEER, "text": "Kurze Frage", "state": "delivered"},
        {"id": ours, "at": "2026-12-08T12:40:00Z", "by": "you", "text": "Ja, bitte", "state": "delivered"},
    ]
    thread = {"schema": "orch.chat-dm/1", "ws": PEER, "messages": stored}
    net.write_json(chat._dm_path(proj, PEER), thread, True)
    msgs = {m["id"]: m for m in chat.dm_conversation(proj, PEER)["messages"]}
    line = msgs[theirs]["sorted"]
    assert line["where"]["kind"] == "ticket" and line["where"]["id"] == tid and line["why"] == "you named it"
    assert "sorted" not in msgs[ours]
    # Move works on it as on a phone text, and the thread follows
    inbox_chat.move(proj, theirs, "chat", by=YOU)
    assert chat.dm_conversation(proj, PEER)["messages"][0]["sorted"]["where"]["kind"] == "chat"
    assert chat.dm_read(proj, PEER)["messages"] == stored  # a pure read: the stored thread is as it was


def test_a_long_workspace_thread_works_out_the_linked_tickets_once(proj, monkeypatch):
    """ORCH-4455: Chat gave up on a workspace thread of 96 sorted texts: each text read every ticket again to
    find the tickets that workspace is linked to. One read per sender and pass now."""
    from orch import inbox_suggest

    tid = _ticket(proj, "Quartalsbericht Q4")
    calls = []
    real = inbox_suggest._linked_ids
    monkeypatch.setattr(inbox_suggest, "_linked_ids", lambda root, frm: calls.append(frm) or real(root, frm))
    mids = [f"m_wslong0000000{n:03d}" for n in range(6)]
    for mid in mids:
        _item(proj, mid, "Kurze Frage zum Quartalsbericht Q4", frm=PEER, reason="named", ticket=tid)
    out = inbox_chat.attach(proj, [{"id": mid, "by": PEER, "text": "Kurze Frage"} for mid in mids])
    assert all(m["sorted"]["where"]["id"] == tid for m in out)
    assert calls == [PEER]
