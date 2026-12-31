"""ORCH-5278: a long message from another workspace was cut on its ticket without a word and its end was lost.

Now the ticket's line and the question say that they are shortened and name the file on the ticket that holds
the whole message; the helper is told the same path. A short message stays exactly as it was.
"""

from __future__ import annotations

import re

import pytest
from test_relay_client import PEER, connect, msg
from test_relay_requests import _may_give_tasks

from orch import commands, keystore, phone_results, relay, runs, tickets
from orch.errors import Refused

END = "MX 10 mail.fernscout.example\nTXT v=spf1 include:mail.fernscout.example -all"
LONG = "Please set these DNS records for the new shop.\n" + "They belong to the shop. " * 20 + "\n" + END
NAMED = re.compile(r"message-[0-9a-f]{8}\.txt")


def _pull(run, rel, m):
    connect(run, rel)
    rel.inbox.append(m)
    return run("relay", "inbox")[1]


def _whole(proj, tid, shown: str) -> str:
    """The words of the file a shortened text names."""
    (name,) = set(NAMED.findall(shown))
    return (tickets.artifacts_dir(proj, tid) / name).read_text(encoding="utf-8")


def _line(proj, tid, start="Message from "):
    (line,) = [h["text"] for h in tickets.load(proj, tid)["history"] if h["text"].startswith(start)]
    return line


def test_a_long_request_says_it_is_shortened_and_keeps_every_word(proj, run, rel):
    _pull(run, rel, msg("m_long000000000001", "text", {"text": LONG}))
    (row,) = relay.pickups(proj)
    tid = row["ticket"]
    line = _line(proj, tid)
    assert "… (shortened, the whole message is in message-" in line and "MX 10" not in line
    assert _whole(proj, tid, line) == LONG, "every word and line break"
    (q,) = tickets.load(proj, tid)["questions"]
    assert '…"' in q["text"] and "shortened" in q["text"]
    assert _whole(proj, tid, q["text"]) == LONG


def test_a_long_answer_on_its_ticket_is_kept_once(proj, run, rel, new_ticket):
    tid = new_ticket("DNS")
    connect(run, rel)
    assert run("relay", "send", PEER, "Which records?", "--ticket", tid)[0] == 0
    m = msg("m_long000000000002", "text", {"text": LONG}, ticket=tid)
    rel.inbox.append(m)
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    assert row["ticket"] == tid
    assert _whole(proj, tid, _line(proj, tid)).endswith(END)
    relay._route_peer_text(proj, relay.load_message(proj, m["id"]))  # a re-run after a crash
    assert len(list(tickets.artifacts_dir(proj, tid).glob("message-*.txt"))) == 1


def test_the_helper_is_told_where_the_whole_message_is(proj, run, rel):
    connect(run, rel)
    _may_give_tasks(proj)
    text = "word " * 2000 + END  # over the 1500 characters of a prompt and the 6000 of the queue
    rel.inbox.append(msg("m_long000000000003", "text", {"text": text}))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    (told,) = runs.undelivered(proj, row["ticket"])
    prompt = runs._items_text([told], proj, row["ticket"])
    (path,) = set(re.findall(r"\.orch/tickets/\S+/artifacts/message-[0-9a-f]{8}\.txt", prompt))
    assert (proj / path).read_text(encoding="utf-8") == text.strip()
    assert "(orch cut " in prompt and "Answer it: orch relay send" in prompt


def test_a_short_message_stays_as_it_was(proj, run, rel):
    _pull(run, rel, msg("m_long000000000004", "text", {"text": "x" * 300}))
    (row,) = relay.pickups(proj)
    t = tickets.load(proj, row["ticket"])
    assert "x" * 300 in _line(proj, t["id"]) and "shortened" not in _line(proj, t["id"])
    assert f'"{"x" * 300}"\n\n{relay.REQUEST_YES}: a helper' in t["questions"][0]["text"]
    assert not list(tickets.artifacts_dir(proj, t["id"]).glob("message-*"))
    (told,) = runs.undelivered(proj, t["id"])
    assert "whole message" not in told["text"]


def test_a_task_to_allow_says_it_too(proj, run, rel, new_ticket):
    connect(run, rel)
    rel.inbox.append(msg("m_long000000000005", "delegate", {"title": "Set the DNS", "text": LONG}))
    run("relay", "inbox")
    tid = relay._allow_ticket(proj, "m_long000000000005")
    (q,) = tickets.load(proj, tid)["questions"]
    assert q["kind"] == "relay:allow" and _whole(proj, tid, q["text"]) == LONG
    body = {"title": "DNS", "text": LONG * 2}
    v2 = {"from": PEER, "type": "delegate", "id": "m_long000000000006", "body": body}
    other = new_ticket("Shop")
    text = commands.question_text(proj, v2, other)
    assert "shortened" in text and _whole(proj, other, text) == LONG * 2


def test_a_long_status_note_says_it_too(proj, run, rel, new_ticket):
    tid = new_ticket("DNS")
    connect(run, rel)
    assert run("relay", "send", PEER, "Which records?", "--ticket", tid)[0] == 0
    body = {"text": LONG, "update": {"kind": "working"}}
    rel.inbox.append(msg("m_long000000000010", "text", body, ticket=tid))
    run("relay", "inbox")
    assert relay.pickups(proj) == []
    assert _whole(proj, tid, _line(proj, tid, "Status from ")) == LONG


def test_a_short_task_to_allow_keeps_its_line_breaks(proj, run, rel, new_ticket):
    connect(run, rel)
    m = {"from": PEER, "type": "delegate", "id": "m_long000000000009", "body": {"title": "DNS", "text": END}}
    text = commands.question_text(proj, m, new_ticket("Shop"))
    assert f'Task: "{END}"' in text and "shortened" not in text


def test_a_saved_key_is_hidden_in_the_file_as_in_the_line(proj, run, rel):
    saved = "Zq7-planted-value-81kd"
    keystore.add(proj, "planted", "token", saved)
    _pull(run, rel, msg("m_long000000000007", "text", {"text": f"{LONG}\nuse {saved} here"}))
    (row,) = relay.pickups(proj)
    kept = _whole(proj, row["ticket"], _line(proj, row["ticket"]))
    assert saved not in kept and "use [hidden: planted] here" in kept and END in kept


@pytest.mark.parametrize("why", ["refused", "no hider"])
def test_a_message_that_cannot_be_put_on_the_ticket_still_says_it_is_shortened(
    proj, run, rel, monkeypatch, why
):
    if why == "refused":

        def no(*a, **k):
            raise Refused("no room")

        monkeypatch.setattr(tickets, "attach", no)
    else:
        monkeypatch.setattr(phone_results, "value_hider", lambda root: None)
    _pull(run, rel, msg("m_long000000000008", "text", {"text": LONG}))
    (row,) = relay.pickups(proj)
    line = _line(proj, row["ticket"])
    assert "(shortened, the whole message is in .orch/inbox/m_long000000000008.json)" in line
    assert (proj / ".orch" / "inbox" / "m_long000000000008.json").is_file()
