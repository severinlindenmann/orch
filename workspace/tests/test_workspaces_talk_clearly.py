"""Workspaces that talk to each other, 25 Dec 2026: a finished ticket is not woken by a finished report
(ORCH-5846), a handed-over ticket never tells one workspace what another one said (ORCH-5594), a file from
another workspace names it (ORCH-5760, ORCH-5860), giving a sent message its ticket loses no other line
(ORCH-5793), and a sender whose clock is ahead hears that its message was not taken (ORCH-5859)."""

from __future__ import annotations

import json
import threading
import time

import pytest
from test_relay_answer_back import (
    ME,
    OTHER,
    _file,
    _finish,
    _history,
    _listed,
    _request,
    _results,
    _text,
)
from test_relay_client import PEER, connect, msg
from test_relay_hand_over_result import _taken

from orch import inbox_drop, inbox_place, relay, relay_view, runs, thanks, tickets
from orch.errors import Refused

# ------------------------------------------------------------------ ORCH-5846


def _done_request(proj, run, rel, status="done") -> str:
    """Their request (about their ticket t_theirs01) is finished here and the result went back."""
    _listed(rel)
    connect(run, rel)
    tid = _request(proj, run, rel)
    _finish(proj, run, tid)
    run("relay", "inbox")
    tickets.set_status(proj, tid, status, ME) if status != "review" else None
    for p in runs.undelivered(proj, tid):
        runs.pending_discard(proj, tid, p["id"])
    return tid


def _finished(rel, mid, text="Finished: Clean up\nOld copies deleted, 133 GiB free.") -> None:
    _text(rel, mid, text)
    rel.inbox[-1]["body"]["update"] = {"kind": "result", "title": "Clean up"}


def _quiet(proj, tid, mid, status) -> None:
    t = tickets.load(proj, tid)
    assert t["status"] == status and not [x for x in _history(proj, tid) if x.startswith("Opened again")]
    assert runs.undelivered(proj, tid) == [], "nothing waits for a helper"
    assert mid not in [p["id"] for p in relay.pickups(proj, waiting=True)], "no helper is started for it"
    assert mid in t["ext"]["relay"]["messages"], "it is noted on the ticket"


@pytest.mark.parametrize("status", ["review", "done"])
def test_a_finished_report_leaves_a_finished_ticket_finished(proj, run, rel, status):
    tid = _done_request(proj, run, rel, status)
    before = len(_results(rel))
    _file(rel, "m_asks000000000002", b"# Rules\n", text="Result file of: Clean up")
    _finished(rel, "m_asks000000000003")
    out = run("relay", "inbox")[1]
    _quiet(proj, tid, "m_asks000000000002", status)
    _quiet(proj, tid, "m_asks000000000003", status)
    assert relay.CLOSING_WHY in out
    assert [x for x in _history(proj, tid) if "133 GiB free" in x], "their words are on the ticket"
    assert len(_results(rel)) == before, "and nothing goes back that they would answer again"


@pytest.mark.parametrize("status", ["review", "done"])
@pytest.mark.parametrize("answered", [True, False])
def test_a_finished_report_by_reply_link_wakes_only_while_we_wait(
    proj, run, rel, new_ticket, status, answered
):
    """ORCH-7017: we asked them, their report names our message. After their answer it is only noted;
    as the first thing they send it is the result we wait for."""
    _listed(rel)
    connect(run, rel)
    tid = new_ticket("Host load")
    assert run("relay", "send", PEER, "What filled the host?", "--ticket", tid)[0] == 0
    sent = rel.sent[-1]["id"]
    rel.sent[-1]["created_at"] = "2027-01-01T00:00:00Z"
    time.sleep(1.1)  # "after ours" is read to the second
    if answered:
        _text(rel, "m_asks000000000002", "The Windows VM did.", reply_to=sent)
        run("relay", "inbox")
    tickets.set_status(proj, tid, status, ME)
    for p in runs.undelivered(proj, tid):
        runs.pending_discard(proj, tid, p["id"])
    if answered:
        _file(rel, "m_asks000000000003", b"# Rows\n", text="Result file of: Clean up")
        rel.inbox[-1]["reply_to"] = sent
    _finished(rel, "m_asks000000000004")
    rel.inbox[-1]["reply_to"] = sent
    run("relay", "inbox")
    if answered:
        _quiet(proj, tid, "m_asks000000000003", status)
        _quiet(proj, tid, "m_asks000000000004", status)
    else:
        assert "m_asks000000000004" in [p["id"] for p in relay.pickups(proj, waiting=True)]
        assert len(runs.undelivered(proj, tid)) == 1


def test_a_text_that_says_no_reply_needed_leaves_it_finished(proj, run, rel):
    tid = _done_request(proj, run, rel)
    _text(rel, "m_asks000000000002", "Agreed, the old copies are still gone. No reply needed.")
    run("relay", "inbox")
    _quiet(proj, tid, "m_asks000000000002", "done")


@pytest.mark.parametrize(
    "words, result",
    [
        ("The second number is wrong.", False),
        ("Please check row 3 again. No reply needed.", False),
        ("Finished: Clean up\nDone. Can you delete yours too?", True),
    ],
)
def test_a_message_that_wants_something_opens_it_again(proj, run, rel, words, result):
    tid = _done_request(proj, run, rel)
    if result:
        _finished(rel, "m_asks000000000002", words)
    else:
        _text(rel, "m_asks000000000002", words)
    run("relay", "inbox")
    assert tickets.load(proj, tid)["status"] == "open"
    assert "m_asks000000000002" in [p["id"] for p in relay.pickups(proj, waiting=True)]


def test_the_result_of_a_task_we_handed_over_still_reaches_the_helper(proj, run, rel, new_ticket):
    _listed(rel)
    connect(run, rel)
    tid = new_ticket("Plant list")
    run("relay", "delegate", PEER, "List the plants", "--text", "x", "--check", "List", "--ticket", tid)
    sent = rel.sent[-1]["id"]
    tickets.set_status(proj, tid, "done", ME)
    _finished(rel, "m_asks000000000002")
    rel.inbox[-1]["reply_to"] = sent
    run("relay", "inbox")
    assert tickets.load(proj, tid)["status"] == "open" and len(runs.undelivered(proj, tid)) == 1


def test_no_reply_needed_is_a_sentence_of_its_own():
    assert thanks.no_reply("All gone. No reply needed.") and thanks.no_reply("Keine Antwort nötig")
    assert not thanks.no_reply("I am not sure that no reply needed is right") and not thanks.no_reply("")


# ------------------------------------------------------------------ ORCH-5594


@pytest.mark.parametrize("way", ["relay move", "chat put", "Inbox put"])
def test_a_handed_over_ticket_with_words_of_another_workspace_sends_nothing_back(proj, run, rel, way):
    _listed(rel)
    connect(run, rel)
    tid = _taken(proj, run, rel)
    mid = "m_asks000000000002"
    if way == "relay move":
        _text(rel, mid, "Our numbers, for you only", ticket="t_other0001")
    else:
        _file(rel, mid, b"# Theirs\n")
    rel.inbox[-1]["from"] = OTHER
    run("relay", "inbox")
    if way == "relay move":
        relay.move_peer(proj, mid, tid, ME)
    else:
        (g,) = inbox_drop.listing(proj)["groups"]
        if way == "chat put":
            inbox_place.put(proj, g["items"][0]["id"], tid, how="person", by=ME)
        else:
            inbox_drop.put(proj, [g["batch"]], tid, how="person", by=ME)
    assert _history(proj, tid).count(inbox_drop.SEVERAL) == 1
    before = len(rel.sent)
    _finish(proj, run, tid, summary="Contoso says 42.")
    for _ in range(2):
        run("relay", "inbox")
    gone = [m for m in rel.sent[before:] if m["to"] == PEER]
    assert not [m for m in gone if m["type"] == "file" or "Finished" in str(m["body"].get("text"))]
    assert "Contoso says 42" not in json.dumps(gone)


@pytest.mark.parametrize(
    "kind, words, stops",
    [
        ("note", "42, for you only", True),
        ("working", "42, for you only", True),
        ("working", "Working on it", False),
        ("working", "Passed on to TST-4", False),
        ("working", "Passed on to TST-4 and 42", True),
        ("ack", "42, for you only", None),  # cut down to a receipt: its words never get on the ticket
    ],
)
def test_a_status_note_with_words_counts_and_a_receipt_does_not(proj, run, rel, kind, words, stops):
    _listed(rel)
    rel.snapshot["workspaces"]["workspaces"].append(
        {**rel.snapshot["workspaces"]["workspaces"][0], "id": OTHER, "name": "Contoso"}
    )
    connect(run, rel)
    tid = _taken(proj, run, rel)
    assert run("relay", "send", OTHER, "How many?", "--ticket", tid)[0] == 0
    _text(rel, "m_asks000000000002", words, ticket="t_other0001", reply_to=rel.sent[-1]["id"])
    rel.inbox[-1]["from"] = OTHER
    rel.inbox[-1]["body"]["update"] = {"kind": kind}
    run("relay", "inbox")
    assert any(words in h for h in _history(proj, tid)) is (stops is not None)
    assert (inbox_drop.SEVERAL in _history(proj, tid)) is bool(stops)


def test_a_second_message_of_the_workspace_that_handed_it_over_keeps_the_result(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    tid = _taken(proj, run, rel)
    _text(rel, "m_asks000000000002", "One more thing", ticket="t_theirs02")
    run("relay", "inbox")
    relay.move_peer(proj, "m_asks000000000002", tid, ME)
    assert inbox_drop.SEVERAL not in _history(proj, tid)
    _finish(proj, run, tid, role="result")
    run("relay", "inbox")
    assert [m["type"] for m in _results(rel)] == ["file", "text"]


# ------------------------------------------------------------------ ORCH-5760


def test_a_first_hand_over_is_no_second_one_because_they_wrote_about_the_ticket_before(proj, run, rel):
    """A plain message about their ticket made a new-request ticket here: that is no copy of the task."""
    _listed(rel)
    connect(run, rel)
    _text(rel, "m_asks000000000001", "Please look at this list")
    run("relay", "inbox")
    (asked,) = [t for t in tickets.list_all(proj) if t["ext"].get("relay", {}).get("request_message")]
    before = asked["checklist"], asked["title"]
    theirs = asked["ext"]["relay"]["peer_ticket"]

    def hand_over(mid):
        body = {"title": "Sort the list", "text": "x", "checklist": ["Sort it"]}
        rel.inbox.append(msg(mid, "delegate", body, ticket=theirs))
        run("relay", "inbox")
        run("relay", "allow", mid, "--once")
        return tickets.load(proj, json.loads(run("relay", "done", mid, "--json")[1])["ticket"])

    task = hand_over("m_deleg00000000021")
    assert task["id"] != asked["id"] and task["ext"]["relay"]["message"] == "m_deleg00000000021"
    assert task["title"].endswith("Sort the list") and task["checklist"][0]["text"].endswith("Sort it")
    asked = tickets.load(proj, asked["id"])
    assert (asked["checklist"], asked["title"]) == before and asked["status"] == "waiting"
    assert hand_over("m_deleg00000000022")["id"] == task["id"], (
        "the second one joins the task, not the request"
    )


# ------------------------------------------------------------------ ORCH-5760, ORCH-5860


@pytest.mark.parametrize("way", ["request", "Inbox put"])
def test_the_line_of_an_attached_file_names_the_workspace_that_sent_it(proj, run, rel, way):
    _listed(rel)
    connect(run, rel)
    _file(rel, text="Please answer these" if way == "request" else "")
    run("relay", "inbox")
    if way == "request":
        tid = relay.pickups(proj)[0]["ticket"]
    else:
        tid = tickets.create(proj, "Our own plan", ME)["id"]
        (g,) = inbox_drop.listing(proj)["groups"]
        inbox_drop.put(proj, [g["batch"]], tid, how="person", by=ME)
    (line,) = [h for h in tickets.load(proj, tid)["history"] if h["text"] == "Attached questions.md"]
    assert line["by"] == f"agent:relay from {PEER}"


# ------------------------------------------------------------------ ORCH-5793


def test_a_send_while_a_message_gets_its_ticket_keeps_its_line(proj, run, rel, monkeypatch):
    _listed(rel)
    connect(run, rel)

    def sent(mid):
        relay_view.record_sent(
            proj, msg(mid, "text", {"text": "hello"}, frm="ws_me00000000") | {"to": PEER, "ticket": None}
        )

    sent("m_first0000000001")
    write, other = relay_view.net.write_atomic, []

    def slow(path, data, *a):
        if not other:  # the first write is link_sent's: another send comes in right now
            other.append(threading.Thread(target=sent, args=("m_second000000002",)))
            other[0].start()
            other[0].join(0.7)
        return write(path, data, *a)

    monkeypatch.setattr(relay_view.net, "write_atomic", slow)
    assert relay_view.link_sent(proj, "m_first0000000001", "t_aaaaaa")["ticket"] == "t_aaaaaa"
    other[0].join(10)
    rows = {e["id"]: e.get("ticket") for e in relay_view._sent(proj)}
    assert rows == {"m_first0000000001": "t_aaaaaa", "m_second000000002": None}


# ------------------------------------------------------------------ ORCH-5859


def test_a_message_from_a_clock_an_hour_ahead_is_not_called_sent(proj, run, rel):
    _listed(rel)
    connect(run, rel)
    now = int(time.time() * 1000)
    assert run("relay", "send", PEER, "Hello there")[0] == 0
    msg = rel.sent[-1]
    assert msg["to"] == PEER and "envelope" in msg

    def check(relay_ms, **change):
        relay._refuse_wrong_clock(json.dumps({**msg, **change}).encode(), relay_ms)

    with pytest.raises(Refused, match="60 minutes ahead.*Set the clock") as e:
        check(now - 3_600_000)
    assert e.value.status == 422 and not relay._unreachable(e.value)
    check(now - 240_000)  # 4 minutes ahead: the other side takes it
    check(now + 3_600_000)
    check(now - 3_600_000, to="phones")
    check(None)  # a relay that says no time
    check(now - 3_600_000, envelope=None)  # the other side does not look at its time


def test_the_sender_sees_not_sent_and_why(proj, run, rel, monkeypatch):
    """The whole way: orch relay send says it, the conversation shows Not sent, nothing waits or repeats."""
    _listed(rel)
    connect(run, rel)
    ahead = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
    build = relay._build_message
    monkeypatch.setattr(relay, "_build_message", lambda *a, **k: {**build(*a, **k), "created_at": ahead})
    code, out, err = run("relay", "send", PEER, "Hello there")
    assert "envelope" in rel.sent[-1]
    assert code != 0 and "minutes ahead" in out + err and "Set the clock" in out + err
    assert relay.outbox_list(proj) == [] and [e["id"] for e in relay_view._not_sent(proj)]


# ------------------------------------------------------------------ a bare acknowledgement


@pytest.mark.parametrize("words", ["Received, all good.", "Got it.", "OK, noted. Have a nice day!"])
def test_a_bare_acknowledgement_leaves_a_finished_ticket_finished(proj, run, rel, words):
    tid = _done_request(proj, run, rel)
    _text(rel, "m_asks000000000002", words)
    run("relay", "inbox")
    _quiet(proj, tid, "m_asks000000000002", "done")


@pytest.mark.parametrize(
    "words",
    [
        "OK",
        "All clear.",
        "Great, bye",
        "Received, but row 3 is wrong.",
        "Received, all good?",
        "Got it, please delete yours too.",
    ],
)
def test_more_than_an_acknowledgement_still_reaches_the_helper(proj, run, rel, words):
    tid = _done_request(proj, run, rel)
    _text(rel, "m_asks000000000002", words)
    run("relay", "inbox")
    assert tickets.load(proj, tid)["status"] == "open" and len(runs.undelivered(proj, tid)) == 1


def test_the_helper_is_told_that_an_acknowledgement_needs_no_reply(proj, run, rel):
    tid = _done_request(proj, run, rel)
    _text(rel, "m_asks000000000002", "The second number is wrong.")
    run("relay", "inbox")
    told = runs.undelivered(proj, tid)[0]["text"]
    assert "only confirms or thanks needs no reply" in told
    assert f"--ticket {tid} --update ack" in told
