"""ORCH-2538: what the phone shows as a bubble in a ticket chat (a result, failure or stopped update) is
also a chat line of the ticket, so the dashboard's ticket chat and chat list show the same messages as the
phone. One line per message id; the phone skips a chat line whose id it already has. Questions answered in the
workspace close on the phone with the place words of message-standard.md §6.2."""

import contextlib

import pytest
from fakes import WS

from orch import history, phone_view, relay, ticketchats, tickets
from orch.errors import Refused

PHONE = "ph_iphone0001"


@pytest.fixture
def conn(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def _chat(proj, tid):
    return [e for e in history.lines(proj, tickets.load(proj, tid)) if ticketchats.is_chat_line(e)]


def test_a_result_to_the_phones_is_a_chat_line_with_the_message_id(proj, run, new_ticket, conn):
    tid = new_ticket("Make the html")
    run("relay", "send", "phones", "Finished\nThe page is ready.", "--ticket", tid, "--update", "result")
    m = conn.sent[-1]
    lines = _chat(proj, tid)
    assert [(e["id"], e["text"]) for e in lines] == [(m["id"], "Finished\nThe page is ready.")]
    assert "summary" not in lines[0]  # orch never writes a short line; the views fold to the first line
    row = next(r for r in ticketchats.chats(proj) if r["id"] == tid)
    assert row["last"]["text"] == "Finished The page is ready." and row["lines"] == 1


def test_the_same_message_id_again_writes_no_second_line(proj, new_ticket, conn):
    tid = new_ticket("Once")
    mid = relay.new_id()
    relay.send_text(proj, "phones", "Done: Once", tid, "result", mid=mid)
    with contextlib.suppress(Refused):  # the relay has it already (duplicate or 409): no matter which
        relay.send_text(proj, "phones", "Done: Once", tid, "result", mid=mid)
    assert len(_chat(proj, tid)) == 1


@pytest.mark.parametrize("kind", ["ack", "working", "note"])
def test_quiet_updates_stay_out_of_the_chat(proj, run, new_ticket, conn, kind):
    tid = new_ticket("Quiet")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", kind)
    assert _chat(proj, tid) == []


def test_a_result_to_another_workspace_is_not_a_chat_line_here(proj, new_ticket, conn):
    tid = new_ticket("Hand-over")
    relay.send_text(proj, WS, "Done: Hand-over", tid, "result", view=False)
    assert _chat(proj, tid) == []


def test_the_chat_line_does_not_send_a_second_quiet_snapshot(proj, run, new_ticket, conn):
    tid = new_ticket("Make the html")
    run("relay", "send", "phones", "On it", "--ticket", tid, "--update", "ack")
    st = phone_view.load_state(proj)["tickets"][tid]
    tickets.set_status(proj, tid, "review", "human:t")
    assert phone_view.sync(proj, now=st["at"] + 100) == [tid]
    n = len(conn.sent)
    assert phone_view.sync(proj, now=st["at"] + 1000) == [] and len(conn.sent) == n
    assert len(_chat(proj, tid)) == 1


def test_answered_in_the_workspace_is_the_close_reason():
    assert relay.REASON_ANSWERED == "Answered in the workspace"


def test_the_chat_list_shows_the_writers_short_line(proj, new_ticket):
    tid = new_ticket("Dealer prices")
    long = "## What I checked\n\n" + "\n".join(f"- row {i}" for i in range(20))
    tickets.apply_op(
        proj,
        tid,
        lambda t: tickets.add_history(t, "agent:claude", long, chat=True, summary="All rows fine."),
        by="agent:claude",
    )
    row = next(r for r in ticketchats.chats(proj) if r["id"] == tid)
    assert row["last"]["summary"] == "All rows fine." and row["last"]["text"].startswith("## What I checked")


@pytest.mark.parametrize("kind", ["relay:request", "relay:allow"])
def test_the_owner_card_of_another_workspace_makes_a_ticket_chat(proj, new_ticket, kind):
    """Owner 30 Nov: the router's card (and the allow card) shows in the dashboard chat like on the phone."""
    tid = new_ticket("Please check our invoice")

    def ask(t):
        t["questions"].append(
            {
                "id": "q1",
                "kind": kind,
                "text": "Kitchen asks: check our invoice?",
                "options": ["Work on it", "No"],
                "answer": None,
                "asked_at": "2026-11-30T08:00:00Z",
            }  # fmt: skip
        )

    tickets.apply_op(proj, tid, ask, by="agent:relay")
    # the router's ticket is out of Backlog: a ticket still in Backlog is parked and asks nothing (develop)
    tickets.set_status(proj, tid, "active", "agent:relay")
    row = next(r for r in ticketchats.chats(proj) if r["id"] == tid)
    assert row["open_questions"] == 1 and row["last"]["kind"] == "question"


def test_one_update_sent_to_two_phones_one_by_one_is_one_chat_line(proj, new_ticket, conn):
    tid = new_ticket("Two phones")
    relay.send_text(proj, PHONE, "Done: Two phones", tid, "result", view=False)
    relay.send_text(proj, "phones", "Done: Two phones", tid, "result", view=False)
    assert len(_chat(proj, tid)) == 1


def test_a_taken_back_owner_card_no_longer_waits(proj, new_ticket):
    tid = new_ticket("Cancelled request")

    def ask(t):
        t["questions"].append(
            {
                "id": "q1",
                "kind": "relay:allow",
                "text": "Kitchen wants to start a ticket here",
                "options": ["Yes", "No"],
                "answer": None,
                "asked_at": "2026-11-30T08:00:00Z",
                "taken_back": {"reason": "Ticket done"},
            }  # fmt: skip
        )

    tickets.apply_op(proj, tid, ask, by="agent:relay")
    assert all(r["id"] != tid or r["open_questions"] == 0 for r in ticketchats.chats(proj))
