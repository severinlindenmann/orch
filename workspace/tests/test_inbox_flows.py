"""ORCH-6226: the ways an Inbox item travels, walked from one end to the other.

What a person hears must be what happened, whichever way an item takes: a dropped file keeps its bytes on
every way to a ticket, a share for a closed ticket is not called lost, and Undo takes the item from the
helper too.
"""

from __future__ import annotations

import pytest

from orch import config, inbox_chat, inbox_drop, inbox_place, inbox_sorted, runs, tickets
from orch.errors import Refused

ME = "human:tester"
PHONE = "ph_abcdefgh"
PLAN = b"two rooms\n"


@pytest.fixture
def starts(monkeypatch):
    calls = []

    def fake(root, tid, by, **kw):
        calls.append((tid, by))
        return {"run": "r_fresh0001", "mode": "live", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


def _ticket(proj, title, status="ready"):
    t = tickets.load(proj, tickets.create(proj, title, ME)["id"])
    t["status"] = status
    tickets.save(proj, t)
    return t["id"]


def _share(ticket, text="the plan"):
    return {
        "id": "m_01ABCDEFGHJKMNPQRSTVWXYZ00",
        "from": PHONE,
        "ticket": ticket,
        "body": {"drop": True, "text": text, "attachments": [{"name": "plan.txt", "blob_id": "b1"}]},
    }


def _on_ticket(proj, tid):
    return sorted(p.name for p in tickets.artifacts_dir(proj, tid).iterdir())


@pytest.mark.parametrize("way", ["chat put", "chat move"])
def test_a_dropped_file_goes_along_on_every_way_to_a_ticket(proj, starts, way):
    tid = _ticket(proj, "Kitchen")
    mid = inbox_drop.drop(proj, [("plan.txt", PLAN)], by=ME)["items"][0]["id"]
    if way == "chat put":
        inbox_place.put(proj, mid, tid, how="person", by=ME)
    else:
        inbox_chat.move(proj, mid, tid, by=ME)
    assert "plan.txt" in _on_ticket(proj, tid)
    note = next(h["text"] for h in tickets.load(proj, tid)["history"] if h.get("chat_message"))
    assert "not saved here" not in note


def test_a_helper_places_no_secret_through_the_chat_command_either(proj, starts):
    tid = _ticket(proj, "Kitchen")
    r = inbox_drop.drop(proj, [("keys.txt", b"password = hunter2hunter2hunter2\n")], by=ME)
    mid = r["items"][0]["id"]
    row = next(e for e in inbox_sorted.items(proj) if e["id"] == mid)
    assert row.get("secret") is True
    with pytest.raises(Refused, match="a person puts it"):
        inbox_place.put(proj, mid, tid, how="agent", by="agent:claude")


def test_a_share_for_a_closed_ticket_waits_and_says_why(proj, starts):
    tid = _ticket(proj, "Kitchen", "done")
    r = inbox_drop.from_phone(proj, _share(tid), "Severin", lambda a: PLAN, by="human:phone")
    assert len(r["items"]) == 2 and "put" not in r
    assert "closed" in r["put_refused"]
    assert inbox_drop.listing(proj)["counts"]["waiting"] == 2
    assert tickets.load(proj, tid)["status"] == "done"


def test_undo_takes_the_item_from_the_helpers_queue_too(proj, starts):
    config.set_dispatcher(proj, True, ME)
    tid = _ticket(proj, "Kitchen")
    r = inbox_drop.drop(proj, [], text="paint it green", by=ME)
    put = inbox_drop.put(proj, [r["batch"]], tid, how="person", by=ME)
    assert put["started"]
    assert any("paint it green" in i["text"] for i in runs._pending_read(proj, tid))
    inbox_drop.back_to_inbox(proj, [r["batch"]], by=ME)
    assert not any("paint it green" in i["text"] for i in runs._pending_read(proj, tid))


def test_undo_of_one_item_keeps_the_rest_for_the_helper(proj, starts):
    config.set_dispatcher(proj, True, ME)
    tid = _ticket(proj, "Kitchen")
    r = inbox_drop.drop(proj, [("plan.txt", PLAN)], text="paint it green", by=ME)
    assert inbox_drop.put(proj, [r["batch"]], tid, how="person", by=ME)["started"]
    pic = next(x["id"] for x in r["items"] if x.get("name"))
    inbox_drop.back_to_inbox(proj, [pic], by=ME)
    assert any("paint it green" in i["text"] for i in runs._pending_read(proj, tid))
    words = next(x["id"] for x in r["items"] if not x.get("name"))
    inbox_drop.back_to_inbox(proj, [words], by=ME)  # the last one of the group: nothing is left for the helper
    assert not any("paint it green" in i["text"] for i in runs._pending_read(proj, tid))
