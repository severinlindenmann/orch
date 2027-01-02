"""ORCH-2539: helpers write a summary first (contracts/message-standard.md 4.1) and orch builds the morning
digest itself (4.2): a length and shape check, no AI call; the digest leads with the count that needs the
person."""

import argparse
import json
from pathlib import Path

import pytest

from orch import chat, cli_clients, msgsummary, relay, reviewer, tickets
from orch.errors import Refused

VECTORS = Path(__file__).resolve().parents[2] / "contracts" / "vectors" / "message-standard-v1.json"
LONG = "Here is what I found. " * 20  # 440 characters: longer than a summary


@pytest.fixture
def helper(monkeypatch):
    """Act as a helper (an agent), not as the person at a terminal."""
    monkeypatch.setattr(tickets, "attended", lambda: False)


def test_the_rule_replays_the_contract_cases():
    cases = json.loads(VECTORS.read_text(encoding="utf-8"))["summary"]
    assert cases
    for c in cases:
        assert msgsummary.code(c["text"]) == c["result"], c["name"]


def test_a_broken_summary_says_how_to_fix_it_and_is_never_cut():
    with pytest.raises(Refused, match=r"Summary is 236 characters; at most 200\. Move the rest to details\."):
        msgsummary.check("a" * 236)
    with pytest.raises(Refused, match="table or code"):
        msgsummary.check("| a | b |")
    with pytest.raises(Refused, match="more than two lines"):
        msgsummary.check("a\nb\nc")
    assert msgsummary.check("  Done.\nNothing for you.  ") == "Done.\nNothing for you."


def test_a_helper_needs_a_summary_only_for_a_long_text(helper):
    assert msgsummary.require("Done, nothing for you.", None) is None  # a short text is its own summary
    with pytest.raises(Refused, match="needs --summary"):
        msgsummary.require(LONG, None)
    assert msgsummary.require(LONG, "2 things need you.") == "2 things need you."


def test_a_person_is_never_asked_for_a_summary():
    assert tickets.current_actor().startswith("human:")
    assert msgsummary.require(LONG, None) is None


def test_a_helpers_long_chat_answer_without_summary_is_refused(proj, run, monkeypatch):
    gid = tickets.ensure_general(proj, "x")
    monkeypatch.setenv("CLAUDECODE", "1")  # a helper session, as test_chat does
    monkeypatch.setenv("ORCH_TICKET", gid)
    monkeypatch.setenv("ORCH_RUN", "r_helper0001")
    code, _, err = run("chat", "reply", LONG, "--ticket", gid)
    assert code == 2 and "needs --summary" in err
    code, _, _ = run("chat", "reply", "Four.", "--ticket", gid)
    assert code == 0
    code, _, _ = run("chat", "reply", LONG, "--ticket", gid, "--summary", "The numbers are in; two are off.")
    assert code == 0
    code, _, err = run("chat", "reply", LONG, "--ticket", gid, "--summary", "x" * 201)
    assert code == 2 and "Summary is 201 characters" in err


def test_a_helpers_long_answer_in_a_ticket_chat_needs_a_summary(proj, run, new_ticket, helper):
    tid = new_ticket("Price check")
    with pytest.raises(Refused, match="needs --summary"):
        chat.reply_ticket(proj, tid, LONG)
    chat.reply_ticket(proj, tid, LONG, "Prices are in; one is off.")
    line = tickets.load(proj, tid)["history"][-1]
    assert line.get("summary") == "Prices are in; one is off."


def _send_args(text, summary=None, speak=False):
    return argparse.Namespace(workspace="phones", text=text, file=None, update=None, reply_to=None,
                              speak=speak, summary=summary, ref=[])  # fmt: skip


def test_a_helpers_relay_text_carries_its_summary_first(proj, monkeypatch, helper):
    sent = []
    monkeypatch.setattr(relay, "send_text", lambda root, to, text, *a, **kw: sent.append((text, kw)) or {})
    with pytest.raises(Refused, match="needs --summary"):
        cli_clients._build_send(proj, _send_args(LONG), "send", None)
    assert not sent
    cli_clients._build_send(proj, _send_args(LONG, "3 things need you; the rest is done."), "send", None)
    text, _ = sent[-1]
    assert text.startswith("3 things need you; the rest is done.\n\nHere is what I found.")  # v1 text
    assert msgsummary.require("", None) is None  # a file without a caption has no text to sum up
    cli_clients._build_send(proj, _send_args("On it."), "send", None)
    assert sent[-1][0] == "On it."
    with pytest.raises(Refused, match="Summary is 201 characters"):
        cli_clients._build_send(proj, _send_args(LONG, "y" * 201), "send", None)


def test_the_spoken_summary_is_the_summary(proj, monkeypatch, helper):
    sent = []
    monkeypatch.setattr(relay, "send_text", lambda root, to, text, *a, **kw: sent.append(kw) or {})
    cli_clients._build_send(proj, _send_args(LONG, "Two things need you.", speak=True), "send", None)
    assert sent[-1]["speak"]["summary"] == "Two things need you."


def test_the_lines_that_give_a_send_command_name_the_summary(proj, monkeypatch):
    """ORCH-6243: the phone message line and the pass-a-message-on line, so a long text is not refused."""
    monkeypatch.setattr(chat, "_contacts_list", lambda root: [{"can": {"chat": True}}])
    phone = {"id": "m_abcdefghijklmnop", "from": "ph_abcdefghij", "type": "text", "body": {"text": "Hi"}}
    inbox = cli_clients._inbox_line({"message": phone, "note": ""}, proj)
    for line in (inbox, chat._pass_on_lines(proj)[0]):
        assert "orch relay send" in line and msgsummary.reply_hint().strip() in line
    assert "\n" not in inbox and inbox.endswith("[m_abcdefghijklmnop]")


def _row(key, why, **kw):
    return {"ticket": "t_" + key, "key": key, "title": "T " + key, "why": why, "sent_back": False, **kw}


def test_the_digest_leads_with_what_needs_the_person_and_groups_the_rest():
    rows = [
        *[_row(f"ORCH-{n}", f"Pull request #{n} merged and nothing else is open.") for n in range(28)],
        *[
            _row(f"ORCH-1{n}", "The security review of pull request #9 found nothing for you: no findings.")
            for n in range(7)
        ],  # fmt: skip
        _row("ORCH-200", "The Reviewer's second look found nothing for you: every ticket has a verdict."),
        _row("ORCH-201", 'answered "Yes"', answer=True, question="q1"),
        _row("ORCH-202", "Pull request #1 merged and nothing else is open.", sent_back=True),
    ]
    picks = [{"key": "ORCH-300", "title": "Phone look", "card": "Three looks"}]
    ask = "Order the second server?"
    waiting = [{"key": "ORCH-301", "title": "Server order", "questions": 1, "text": ask}]
    summary, details = reviewer.digest(rows, "since yesterday", picks, waiting)
    assert summary == "2 need you; 37 things done for you since yesterday."
    assert msgsummary.code(summary) == "ok"
    top = details.split("Done for you")[0]
    assert "ORCH-300 Phone look: waiting for your pick: Three looks" in top
    assert "ORCH-301 Server order: a question waits for you: Order the second server?" in top
    assert "ORCH-1 " not in top  # what was done stays below what needs the person
    assert "- merged: 28\n- security review found nothing: 7\n" in details
    assert "- questions answered for you: 1" in details and "- second look found nothing: 1" in details
    assert "ORCH-202 T ORCH-202: Pull request #1 merged and nothing else is open. (you sent it back)" in (
        details
    )


def test_the_digest_says_nothing_needs_you_and_stays_short_with_many_tickets():
    rows = [_row(f"ORCH-{n}", "Pull request merged and nothing else is open.") for n in range(500)]
    summary, details = reviewer.digest(rows, "since yesterday")
    assert summary == "Nothing needs you; 500 things done for you since yesterday."
    assert "Needs you" not in details and "- merged: 500" in details
    one = [{"key": "K-1", "title": "t", "card": "c"}]
    assert reviewer.digest([], "today", one)[0] == "1 needs you today."


def test_the_morning_list_for_the_phone_is_the_digest(proj, run, new_ticket):
    tid = new_ticket("Server order")
    assert run("ask", tid, "Order the second server?", "--option", "Yes", "--option", "No",
               "--recommend", "Yes", "--by", "agent:x")[0] == 0  # fmt: skip
    code, out, _ = run("review", "accepted", "--phone", "--json")
    data = json.loads(out)
    assert code == 0 and data["summary"] == "1 needs you today."
    assert data["sent"] is False and data.get("not_sent")  # a waiting question is worth a message (no relay)
    assert [r["ticket"] for r in data["waiting_questions"]] == [tid]
    assert "Order the second server?" in data["details"]


def test_the_digest_counts_what_the_needs_you_number_counts_for_parked_tickets(proj, run, new_ticket):
    """ORCH-5633: a ticket in Backlog and a ticket put off with Later are parked (parked.py): their open
    questions are in neither the Needs you number nor the digest, and come back with the ticket. A plain wait
    until a time hides nothing (ORCH-7022)."""

    def numbers():
        code, out, _ = run("counts", "--json")
        assert code == 0
        return json.loads(out)["needs_you"]["count"], reviewer.waiting_questions(proj)

    backlog, later = new_ticket("Some day"), new_ticket("Next year")
    for tid in (backlog, later):
        assert run("ask", tid, "Which one?", "--option", "A", "--option", "B", "--by", "agent:x")[0] == 0
    assert run("ticket", "status", backlog, "open", "--by", "human:tester")[0] == 0  # back to Backlog
    assert run("ticket", "wait", later, "--until", "2999-01-01T09:00", "--by", "human:tester")[0] == 0
    count, waiting = numbers()
    assert count == 1 and [r["ticket"] for r in waiting] == [later]
    p = proj / ".orch" / "tickets" / f"{later}.json"
    t = json.loads(p.read_text(encoding="utf-8"))
    t["waiting_on"]["ref"] = "Not now"  # as Later on the card writes it
    p.write_text(json.dumps(t), encoding="utf-8")
    count, waiting = numbers()
    assert count == 0 and waiting == []
    code, out, _ = run("review", "accepted", "--phone", "--json")
    assert code == 0 and json.loads(out)["summary"] == "Nothing needs you today."
    # back from Backlog and from the wait: both ask again, in the number and in the digest
    assert run("ticket", "status", backlog, "ready", "--by", "human:tester")[0] == 0
    assert run("ticket", "wait", later, "--clear", "--by", "human:tester")[0] == 0
    count, waiting = numbers()
    assert count == 2 and sorted(r["ticket"] for r in waiting) == sorted([backlog, later])
