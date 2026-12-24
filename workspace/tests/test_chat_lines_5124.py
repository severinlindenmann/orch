"""ORCH-5124: a chat between two workspaces stays a chat.

For everyone:
1. The answer to a text sent for no ticket (from Chat, or `orch relay send` with none) lands where it was
   asked, in Chat: no new request ticket, no card. A person asked: they read it in the conversation, no
   helper. A helper asked: the Chat helper gets it.
2. After Work on it / Allow this task the ticket no longer says that sending is not allowed.

Behind `workflow.chat_lines` (off until the owner decides):
3. A line a person typed for no ticket stays a chat line: no ticket, no card, no helper, Move under it.
4. While exactly one open ticket here waits on that workspace, the typed line is its answer and lands there.
A helper's text, a file and anything sent for a ticket stay requests.
"""

from __future__ import annotations

import pytest
from test_relay_client import PEER, connect, msg

from orch import config, inbox_chat, inbox_sorted, relay, review, runs, tickets

ME = "human:me"


def _sent(srv, text):
    return next(m for m in srv.sent if m["type"] == "text" and m["body"].get("text") == text)


def _requests(proj) -> list[dict]:
    return [t for t in tickets.list_all(proj, ext="relay") if t["ext"]["relay"].get("request_message")]


def _cards(proj) -> list[dict]:
    return [
        q for t in tickets.list_all(proj) for q in t.get("questions") or [] if q["kind"] == "relay:request"
    ]


def _typed(rel, mid, text="Is the car ready on Friday?", **kw):
    rel.inbox.append(msg(mid, "text", {"text": text, "via": "dashboard"}, **kw))


def _on(run):
    assert run("config", "set", "workflow.chat_lines", "on", "--by", ME)[0] == 0


# ------------------------------------------------------------------ 1: the answer to a text with no ticket


def test_the_answer_to_what_a_person_wrote_stays_in_the_conversation(proj, run, rel):
    connect(run, rel)
    assert run("relay", "send", PEER, "When is the car ready?", "--by", ME)[0] == 0
    asked = _sent(rel, "When is the car ready?")
    assert "ticket" not in asked and asked["body"]["via"] == "dashboard"

    rel.inbox.append(
        msg("m_answ512400000001", "text", {"text": "On Friday", "via": "helper"}, reply_to=asked["id"])
    )
    out = run("relay", "inbox")[1]
    assert "stays in Chat: it answers what your person wrote in Chat" in out
    assert _requests(proj) == [] and _cards(proj) == [], "no new request ticket, no Work on it card"
    assert relay.pickups(proj) == [], "no helper is started for it"
    gid = tickets.general_id(proj)
    assert not gid or runs.undelivered(proj, gid) == []
    (item,) = [e for e in inbox_sorted.items(proj) if e["id"] == "m_answ512400000001"]
    assert item["reason"] == "chat" and item["ticket"] is None
    line = inbox_chat.view(proj, item)
    assert line["where"] == {"kind": "chat"} and line["why"] == "no ticket", "the conversation offers Move"
    assert not [m for m in rel.sent if m["body"].get("text") == relay.IN_INBOX], "no receipt says Inbox"


def test_the_answer_to_what_a_helper_asked_for_no_ticket_goes_to_the_chat_helper(proj, run, rel, monkeypatch):
    connect(run, rel)
    monkeypatch.setenv("CLAUDECODE", "1")
    assert run("relay", "send", PEER, "Which rims fit?", "--no-ticket")[0] == 0
    monkeypatch.delenv("CLAUDECODE")
    asked = _sent(rel, "Which rims fit?")
    rel.inbox.append(msg("m_answ512400000002", "text", {"text": "The 17 inch ones"}, reply_to=asked["id"]))
    out = run("relay", "inbox")[1]
    assert "picked up in Chat (answer to a message sent with no ticket)" in out
    assert _requests(proj) == [] and _cards(proj) == []
    (row,) = relay.pickups(proj, waiting=True)
    gid = tickets.general_id(proj)
    assert row["ticket"] == gid and row["general"] is True
    (told,) = runs.undelivered(proj, gid)
    assert "> The 17 inch ones" in told["text"]
    assert "It answers a message this workspace sent them for no ticket." in told["text"]
    assert "orch relay move m_answ512400000002 --ticket <ticket>" in told["text"]
    assert any(
        h["text"].endswith("(landed in Chat: answer to a message sent with no ticket)")
        for h in tickets.load(proj, gid)["history"]
    )


def test_an_answer_to_a_message_sent_for_a_ticket_still_lands_on_it(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = new_ticket("Rims for the Golf")
    assert run("relay", "send", PEER, "Which rims fit?", "--ticket", tid, "--by", ME)[0] == 0
    asked = _sent(rel, "Which rims fit?")
    rel.inbox.append(msg("m_answ512400000003", "text", {"text": "The 17 inch ones"}, reply_to=asked["id"]))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    assert row["ticket"] == tid and row["rule"] == "reply"


def test_a_reply_link_to_nothing_we_sent_is_a_new_request_as_before(proj, run, rel):
    connect(run, rel)
    rel.inbox.append(
        msg("m_answ512400000004", "text", {"text": "About last week"}, reply_to="m_never00000000001")
    )
    assert "waiting for your OK" in run("relay", "inbox")[1]
    assert len(_requests(proj)) == 1 and len(_cards(proj)) == 1


# ------------------------------------------------------------------ 3: a typed line, behind the switch


def test_the_switch_is_off_until_turned_on(proj, run, rel):
    assert config.chat_lines_on(proj) is False
    assert run("config", "get", "workflow.chat_lines")[1].strip().endswith("False")
    assert run("config", "set", "workflow.chat_lines", "maybe", "--by", ME)[0] != 0
    _on(run)
    assert config.chat_lines_on(proj) is True
    assert run("config", "set", "workflow.chat_lines", "off", "--by", ME)[0] == 0
    assert config.chat_lines_on(proj) is False


def test_off_a_typed_line_is_a_new_request_as_before(proj, run, rel):
    connect(run, rel)
    _typed(rel, "m_line512400000001")
    assert "waiting for your OK" in run("relay", "inbox")[1]
    assert len(_requests(proj)) == 1 and len(_cards(proj)) == 1


def test_on_a_typed_line_stays_a_chat_line(proj, run, rel):
    connect(run, rel)
    _on(run)
    _typed(rel, "m_line512400000002")
    _typed(rel, "m_line512400000003", "Thanks, see you then")
    out = run("relay", "inbox")[1]
    assert out.count("stays in Chat: a line a person typed") == 2
    assert _requests(proj) == [] and _cards(proj) == [], "no ticket and no card for a typed line"
    assert relay.pickups(proj) == [], "no helper"
    assert [t for t in tickets.list_all(proj) if not t.get("general")] == []
    items = {e["id"]: e for e in inbox_sorted.items(proj)}
    assert inbox_chat.view(proj, items["m_line512400000002"])["where"] == {"kind": "chat"}
    assert run("relay", "inbox")[1].count("stays in Chat") == 0, "handled once"


@pytest.mark.parametrize(
    "body, kw",
    [
        ({"text": "Please check our invoice", "via": "helper"}, {}),  # a helper wrote it
        ({"text": "Please check our invoice"}, {}),  # an older sender says nothing
        ({"text": "Please check our invoice", "via": "dashboard"}, {"ticket": "t_theirs01"}),  # for a ticket
    ],
)
def test_on_a_helpers_text_and_one_sent_for_a_ticket_stay_requests(proj, run, rel, body, kw):
    connect(run, rel)
    _on(run)
    rel.inbox.append(msg("m_line512400000004", "text", body, **kw))
    assert "waiting for your OK" in run("relay", "inbox")[1]
    assert len(_requests(proj)) == 1 and len(_cards(proj)) == 1


def test_move_makes_a_ticket_of_a_chat_line_when_the_person_wants_one(proj, run, rel):
    connect(run, rel)
    _on(run)
    _typed(rel, "m_line512400000005", "Can you look at the brakes too?")
    run("relay", "inbox")
    res = inbox_chat.move(proj, "m_line512400000005", "new", by=ME)
    assert res["changed"] and res["to"]["kind"] == "ticket"
    t = tickets.load(proj, res["to"]["id"])
    assert "brakes" in t["title"] and "m_line512400000005" in t["ext"]["relay"]["messages"]
    assert t.get("questions") in (None, []), "the person made it: no Work on it card"


# ------------------------------------------------------------------ 4: the ticket that waits takes it


def test_on_a_typed_line_reaches_the_one_ticket_that_waits_on_them(proj, run, rel, new_ticket):
    connect(run, rel)
    _on(run)
    tid = new_ticket("Offer for the Golf")
    assert run("relay", "send", PEER, "Do you want winter tyres?", "--ticket", tid, "--by", "agent:x")[0] == 0
    _typed(rel, "m_line512400000006", "Yes, winter tyres please")
    out = run("relay", "inbox")[1]
    key = tickets.load(proj, tid).get("key") or tid
    assert f"added to {key} (the one ticket waiting on them)" in out
    (row,) = relay.pickups(proj, waiting=True)
    assert row["ticket"] == tid and row["rule"] == "waiting"
    assert "> Yes, winter tyres please" in runs.undelivered(proj, tid)[-1]["text"]
    assert _requests(proj) == [] and _cards(proj) == []


def test_on_two_waiting_tickets_are_a_guess_so_it_stays_a_chat_line(proj, run, rel, new_ticket):
    connect(run, rel)
    _on(run)
    for title in ("Offer for the Golf", "Offer for the Polo"):
        tid = new_ticket(title)
        assert (
            run("relay", "send", PEER, f"A question on {title}?", "--ticket", tid, "--by", "agent:x")[0] == 0
        )
    _typed(rel, "m_line512400000007", "Yes please")
    assert "stays in Chat: a line a person typed" in run("relay", "inbox")[1]
    assert relay.pickups(proj) == [] and _requests(proj) == []


def test_off_a_typed_line_does_not_reach_the_waiting_ticket(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = new_ticket("Offer for the Golf")
    assert run("relay", "send", PEER, "Do you want winter tyres?", "--ticket", tid, "--by", "agent:x")[0] == 0
    _typed(rel, "m_line512400000008", "Yes, winter tyres please")
    assert "waiting for your OK" in run("relay", "inbox")[1]
    assert len(_requests(proj)) == 1


# ------------------------------------------------------------------ 2: the sentence after Work on it


def _request_card(proj, run, rel, mid):
    rel.inbox.append(msg(mid, "text", {"text": "Please check our invoice"}))
    run("relay", "inbox")
    (row,) = [r for r in relay.pickups(proj) if r["id"] == mid]
    return row["ticket"], tickets.load(proj, row["ticket"])["questions"][0]["id"]


def test_after_work_on_it_the_ticket_does_not_forbid_answering_them(proj, run, rel):
    connect(run, rel)
    tid, qid = _request_card(proj, run, rel, "m_word512400000001")
    review.decide(proj, tid, qid, "ok", relay.REQUEST_YES, by=ME, via="dashboard")
    block = review.applies_now_block(tickets.load(proj, tid), proj)
    key = tickets.load(proj, tid)["key"]
    assert f"Not allowed by this answer: publishing, anything outside {key}." in block
    assert "Answering the workspace that asked, and sending it the result, is allowed." in block
    assert "publishing, sending" not in block


def test_after_no_the_old_sentence_stays(proj, run, rel):
    connect(run, rel)
    tid, qid = _request_card(proj, run, rel, "m_word512400000002")
    review.decide(proj, tid, qid, "ok", relay.REQUEST_NO, by=ME, via="dashboard")
    block = review.applies_now_block(tickets.load(proj, tid), proj)
    assert "Not allowed by this answer: publishing, sending, anything outside" in block


def test_on_a_ticket_that_only_answered_them_does_not_take_the_typed_line(proj, run, rel, new_ticket):
    """The ticket made for their earlier request answered them and stays open: it waits for nothing."""
    connect(run, rel)
    _on(run)
    old, tid = new_ticket("From them: an earlier request"), new_ticket("Offer for the Golf")
    assert (
        run("relay", "send", PEER, "The scan is fixed since Monday.", "--ticket", old, "--by", "agent:x")[0]
        == 0
    )
    assert run("relay", "send", PEER, "Do you want winter tyres?", "--ticket", tid, "--by", "agent:x")[0] == 0
    _typed(rel, "m_line512400000009", "Yes, winter tyres please")
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    assert row["ticket"] == tid and row["rule"] == "waiting"


def test_on_an_answered_question_waits_no_more(proj, run, rel, new_ticket):
    connect(run, rel)
    _on(run)
    tid = new_ticket("Offer for the Golf")
    assert run("relay", "send", PEER, "Do you want winter tyres?", "--ticket", tid, "--by", "agent:x")[0] == 0
    _typed(rel, "m_line512400000010", "Yes, winter tyres please")
    run("relay", "inbox")
    _typed(rel, "m_line512400000011", "By the way, nice weather today", created_at="2026-11-04T10:05:00Z")
    assert "stays in Chat: a line a person typed" in run("relay", "inbox")[1]
    assert [r["id"] for r in relay.pickups(proj)] == ["m_line512400000010"]


def test_what_the_person_types_in_dashboard_chat_says_a_person_wrote_it(proj, run, rel, monkeypatch):
    """The dashboard runs `orch chat send --by human:...` with no terminal. Before, the text then said a
    helper wrote it, so the other side could never keep it a chat line."""
    from orch import chat, relay_view

    connect(run, rel)
    directory = {"workspaces": [{"id": PEER, "name": "Reports", "can_send": {"text": True}}]}
    monkeypatch.setattr(relay, "_read_dir", lambda root: directory)
    monkeypatch.setattr(tickets, "attended", lambda: False)
    sent = chat.dm_send(proj, PEER, "Is the car ready on Friday?", by=ME)
    assert sent["state"] == "delivered"
    assert _sent(rel, "Is the car ready on Friday?")["body"]["via"] == "dashboard"
    (line,) = [e for e in relay_view._sent(proj) if e["id"] == sent["relay_id"]]
    assert line["by"] == "person"


def test_a_thank_you_for_no_ticket_is_not_said_to_be_in_the_inbox(proj, run, rel):
    """It was noted nowhere and its sender was told "In the Inbox": a chat line is not in the Inbox."""
    connect(run, rel)
    _typed(rel, "m_thnk512400000001", "Thanks!")
    assert "a thank-you, for no ticket here" in run("relay", "inbox")[1]
    assert _requests(proj) == [] and relay.pickups(proj) == []
    assert not [m for m in rel.sent if m["body"].get("text") == relay.IN_INBOX]


def test_the_answer_to_a_chat_question_does_not_land_on_an_unrelated_waiting_ticket(
    proj, run, rel, new_ticket
):
    """One open ticket wrote to them lately: before, an answer with a reply link to anything was guessed onto
    it ("the one ticket waiting on them"). The link names what the person wrote in Chat: it stays there."""
    connect(run, rel)
    tid = new_ticket("Offer for the Golf")
    assert run("relay", "send", PEER, "Here is the offer.", "--ticket", tid, "--by", "agent:x")[0] == 0
    assert run("relay", "send", PEER, "When is the car ready?", "--by", ME)[0] == 0
    asked = _sent(rel, "When is the car ready?")
    rel.inbox.append(msg("m_answ512400000005", "text", {"text": "On Friday"}, reply_to=asked["id"]))
    assert "stays in Chat: it answers what your person wrote in Chat" in run("relay", "inbox")[1]
    assert relay.pickups(proj) == [] and runs.undelivered(proj, tid) == []
