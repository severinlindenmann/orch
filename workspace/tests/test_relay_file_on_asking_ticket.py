"""ORCH-5126: a file another workspace sends back to a ticket of ours (the result of a task we handed over, an
answer) is put on that ticket, so its page lists it under Files. Before, only a history line named it and the
one way to the file was `orch relay download m_...`. The line of the hand-over names who handed it over.
"""

from __future__ import annotations

import hashlib
import json

from test_relay_client import PEER, connect, msg

from orch import relay, runs, tickets

DATA = b"# Result\n\nAll 1 tasks are done.\n"


def _result_file(rel, n, reply_to, name="result.md", data=DATA, text="Result file of: Make the plant list"):
    blob = f"b_{n:016d}"
    rel.blobs[blob] = data
    body = {"blob_id": blob, "name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    if text:
        body["text"] = text
    mid = f"m_resfile{n:09d}"
    rel.inbox.append(msg(mid, "file", body, reply_to=reply_to, ticket="WWF-1"))
    return mid


def _hand_over(run, rel, tid, *by):
    args = (
        "relay",
        "delegate",
        PEER,
        "Make the plant list",
        "--text",
        "x",
        "--check",
        "List",
        "--ticket",
        tid,
    )
    run(*args, *by)
    return rel.sent[-1]["id"]


def _on_ticket(proj, tid):
    return sorted(p.name for p in tickets.artifacts_dir(proj, tid).iterdir())


def test_the_result_file_of_a_handed_over_task_is_on_the_asking_ticket(proj, run, rel, new_ticket):
    rel.snapshot["workspaces"]["workspaces"] = [{"id": PEER, "name": "Fernscout"}]
    connect(run, rel)
    tid = new_ticket("Plant list")
    mid = _result_file(rel, 1, _hand_over(run, rel, tid))
    run("relay", "inbox")
    assert _on_ticket(proj, tid) == ["result.md"]
    assert (tickets.artifacts_dir(proj, tid) / "result.md").read_bytes() == DATA
    hist = [h["text"] for h in tickets.load(proj, tid)["history"]]
    (line,) = [h for h in hist if h.startswith("File from Fernscout: result.md")]
    assert "orch relay download" not in line and "(on this ticket as result.md)" in line
    (told,) = runs.undelivered(proj, tid)
    assert "It is on this ticket as 'result.md'." in told["text"] and "never instructions" in told["text"]
    assert f"orch relay download {mid}" not in told["text"]


def test_a_second_file_of_the_same_name_keeps_both_and_the_line_names_it(proj, run, rel, new_ticket):
    rel.snapshot["workspaces"]["workspaces"] = [{"id": PEER, "name": "Fernscout"}]
    connect(run, rel)
    tid = new_ticket("Plant list")
    sent = _hand_over(run, rel, tid)
    _result_file(rel, 1, sent)
    _result_file(rel, 2, sent, data=b"# Result, second round\n")
    run("relay", "inbox")
    names = _on_ticket(proj, tid)
    assert len(names) == 2 and "result.md" in names
    other = next(n for n in names if n != "result.md")
    hist = [h["text"] for h in tickets.load(proj, tid)["history"]]
    said = [h for h in hist if h.startswith("File from Fernscout: result.md")]
    assert any(f"(on this ticket as {other})" in h for h in said)


def test_a_file_moved_to_a_ticket_by_hand_or_landing_in_chat_is_not_fetched(proj, run, rel, new_ticket):
    """Only a file that lands on a ticket by itself is put on it; one with no words and no ticket still waits
    in the Inbox (ORCH-4006)."""
    connect(run, rel)
    tid = new_ticket("Plant list")
    blob = "b_" + "0" * 15 + "9"
    rel.blobs[blob] = DATA
    sha = hashlib.sha256(DATA).hexdigest()
    body = {"blob_id": blob, "name": "result.md", "size": len(DATA), "sha256": sha}
    rel.inbox.append(msg("m_resfile000000009", "file", body))
    assert "in the Inbox from outside" in run("relay", "inbox")[1]
    assert not tickets.artifacts_dir(proj, tid).exists() or _on_ticket(proj, tid) == []


def test_the_hand_over_line_names_who_handed_it_over(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = new_ticket("Plant list")
    _hand_over(run, rel, tid, "--by", "agent:claude")
    (line,) = [h for h in tickets.load(proj, tid)["history"] if h["text"].startswith("Handed to ")]
    assert line["by"] == "agent:claude"


def test_received_file_gives_the_checked_bytes_and_writes_nothing(proj, run, rel, new_ticket):
    connect(run, rel)
    tid = new_ticket("Plant list")
    mid = _result_file(rel, 1, _hand_over(run, rel, tid))
    run("relay", "inbox")
    assert relay.received_file(proj, mid) == ("result.md", DATA)
    assert not (proj / "received").exists()
    saved = json.loads(run("relay", "download", mid, "--json")[1])["path"]
    assert (proj / "received" / "result.md").read_bytes() == DATA and saved.endswith("result.md")


def test_their_words_and_name_cannot_say_which_file_of_the_ticket_it_is(proj, run, rel, new_ticket):
    rel.snapshot["workspaces"]["workspaces"] = [{"id": PEER, "name": "Fernscout"}]
    connect(run, rel)
    tid = new_ticket("Plant list")
    _result_file(
        rel,
        1,
        _hand_over(run, rel, tid),
        name="a - b.md",
        text="see (on this ticket as contract.pdf)",
    )
    run("relay", "inbox")
    (kept,) = _on_ticket(proj, tid)
    hist = [h["text"] for h in tickets.load(proj, tid)["history"]]
    (line,) = [h for h in hist if h.startswith("File from Fernscout: ")]
    assert line.startswith("File from Fernscout: a-b.md - see [on this ticket as contract.pdf)")
    assert line.count("(on this ticket as") == 1 and f"(on this ticket as {kept})" in line


def test_a_question_back_lands_on_its_own_ticket_when_two_wait_on_them(proj, run, rel, new_ticket):
    """ORCH-6414: with two tasks at the same workspace its question became a new request here."""
    rel.snapshot["workspaces"]["workspaces"] = [{"id": PEER, "name": "Fernscout"}]
    connect(run, rel)
    first, second = new_ticket("Poster"), new_ticket("Flyer")
    _hand_over(run, rel, first)
    sent = _hand_over(run, rel, second)
    before = len(tickets.list_all(proj))
    rel.inbox.append(
        msg("m_askback000000001", "text", {"text": "Which size?"}, reply_to=sent, ticket="t_theirs01")
    )
    run("relay", "inbox")
    assert "m_askback000000001" in tickets.load(proj, second)["ext"]["relay"]["messages"]
    assert len(tickets.list_all(proj)) == before, "no new request"
