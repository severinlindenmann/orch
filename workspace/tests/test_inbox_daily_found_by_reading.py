"""Found by reading (the daily card of what was sorted): "N on tickets" counted items that are on no ticket."""

from __future__ import annotations

import json

from test_relay_client import PHONE, msg

from orch import chat, inbox_daily, inbox_sorted, tickets


def _item(proj, mid, text, reason="chat", ticket=None, refused=False):
    m = msg(mid, "text", {"text": text}, frm=PHONE)
    (proj / ".orch" / "inbox").mkdir(parents=True, exist_ok=True)
    (proj / ".orch" / "inbox" / f"{mid}.json").write_text(json.dumps(m), encoding="utf-8")
    inbox_sorted.record(proj, m, ticket, reason)


def _row(proj, mid):
    return next(e for e in inbox_sorted.items(proj) if e["id"] == mid)


def test_only_items_that_are_on_a_ticket_count_as_on_tickets(proj, new_ticket):
    """A deleted item (the bin), one a person kept in Chat and one that was not let in are on no ticket: the
    card said "4 items, 4 on tickets" for one item on a ticket."""
    on = new_ticket("Logo")
    _item(proj, "m_found0000000001", "logo request", reason="named", ticket=on)
    _item(proj, "m_found0000000002", "old offer")
    _item(proj, "m_found0000000003", "lunch?")
    _item(proj, "m_found0000000004", "let me in", reason="refused")
    inbox_sorted.place(proj, _row(proj, "m_found0000000002"), None, "deleted", by="human:anna")
    inbox_sorted.place(proj, _row(proj, "m_found0000000003"), None, "chat", by="human:anna")
    card = inbox_daily.card(proj, chat.day_key(proj, tickets.now()))
    assert card["came"] == 4
    n = card["counts"]
    assert n["rules"] + n["guess"] + n["hand"] == 1, n
    head = inbox_daily.text(card).splitlines()[0]
    assert ": 4 items, 1 on tickets" in head, head
    assert "1 waits in Chat" in head, head  # the one a person kept in Chat
    assert "1 in the bin" in head and "1 not let in" in head, head
