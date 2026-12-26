"""ORCH-5138: eight bugs in the relay client found by reading the code (second round after ORCH-5037). Each
test fails without its fix."""

from __future__ import annotations

import json
import socket
import threading

import pytest
from test_chat_groups import _added, host, inbox, member  # noqa: F401 - fixtures
from test_phone_proposal import conn as phone_conn  # noqa: F401 - fixture (conn below builds on it)
from test_relay_client import connect, msg
from test_relay_commands import _allow_ticket, _pull, command, conn, decision  # noqa: F401 - fixture
from test_relay_receipts import OTHER, _age_sent, _listed, _no_answer_questions, _send

from orch import net, relay, runs, tickets
from orch.errors import Refused

# -- 1. relay.move_peer: a move back after a wrong move --------------------------------------------


def _three_moves(proj, run, rel, new_ticket, mid, read_on_right=False):
    connect(run, rel)
    right, wrong = new_ticket("Right ticket"), new_ticket("Wrong ticket")
    rel.inbox.append(msg(mid, "text", {"text": "Here: Mo 8h"}))
    run("relay", "inbox")
    out = ""
    for n, tid in enumerate((right, wrong, right)):  # the right ticket, a slip, the correction
        code, out, err = run("relay", "move", mid, "--ticket", tid, "--by", "human:tester")
        assert code == 0, err
        if n == 0 and read_on_right:  # its helper read the message before the slip
            runs.mark_delivered(proj, right, ["p_" + mid[2:]])
    return right, wrong, out


def test_a_move_back_after_a_wrong_move_gives_the_message_to_that_ticket(proj, run, rel, new_ticket):
    """The early "is on <ticket> already" looked only at the ticket's list of messages. After right -> wrong
    -> right the unread input was gone from the right ticket (the second move took it back) and stayed on
    the wrong one, while the command said the right ticket's helper gets it."""
    mid = "m_moveback0000001a"
    right, wrong, out = _three_moves(proj, run, rel, new_ticket, mid)
    assert "already" not in out
    assert [i["id"] for i in runs.undelivered(proj, right)] == ["p_" + mid[2:]]
    assert runs.undelivered(proj, wrong) == []
    row = next(r for r in relay.pickups(proj) if r["id"] == mid)
    assert row["ticket"] == right and not row.get("run")  # a fresh pickup: its helper is started


def test_a_move_back_tells_a_helper_that_had_read_it(proj, run, rel, new_ticket):
    """Read on the right ticket before the slip (the same input id is queued once): the whole message comes
    again as a new input (ORCH-5541), so the helper that was told to leave it knows it is its own again."""
    mid = "m_moveback0000002a"
    right, wrong, _ = _three_moves(proj, run, rel, new_ticket, mid, read_on_right=True)
    told = runs.undelivered(proj, right)[-1]  # after the line that told it to leave the message
    assert mid in told["text"] and "Here: Mo 8h" in told["text"]
    assert told["id"] != "p_" + mid[2:]  # a new input: the first one was read already
    assert runs.undelivered(proj, wrong) == []


def test_a_move_to_the_ticket_it_is_on_still_says_already(proj, run, rel, new_ticket):
    connect(run, rel)
    right = new_ticket("Right ticket")
    mid = "m_moveback0000003a"
    rel.inbox.append(msg(mid, "text", {"text": "Here: Mo 8h"}))
    run("relay", "inbox")
    assert run("relay", "move", mid, "--ticket", right, "--by", "human:tester")[0] == 0
    code, out, err = run("relay", "move", mid, "--ticket", right, "--by", "human:tester")
    assert code == 0 and "already" in out, (out, err)
    assert len(runs.undelivered(proj, right)) == 1


# -- 2. relay.apply_request_answers: "No, just answer them" that could not reach Chat --------------


def _declined_request(proj, run, rel, mid):
    connect(run, rel)
    rel.inbox.append(msg(mid, "text", {"text": "Please check our invoice"}))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    q = tickets.load(proj, row["ticket"])["questions"][0]
    return row, q


def test_a_no_whose_chat_delivery_fails_is_tried_again(proj, run, rel, monkeypatch):
    """_to_chat_after_no swallowed every error; the caller still took the hold away, dropped the ticket and
    noted "passed on to Chat". Chat never got the request and nothing tried again."""
    row, q = _declined_request(proj, run, rel, "m_declined0000001a")
    tickets.answer(proj, row["ticket"], q["id"], relay.REQUEST_NO, "human:me", "dashboard")
    real = runs.pending_add

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(runs, "pending_add", full)
    notes = relay.apply_request_answers(proj)
    assert not any("passed on to Chat" in n for n in notes), notes
    assert tickets.load(proj, row["ticket"])["status"] != "dropped"
    assert relay.pickups(proj)[0].get("hold") == q["id"]  # still held: the next look tries again
    monkeypatch.setattr(runs, "pending_add", real)
    notes = relay.apply_request_answers(proj)
    gid = tickets.general_id(proj)
    (item,) = runs.undelivered(proj, gid)
    assert "Please check our invoice" in item["text"]
    assert any("passed on to Chat" in n for n in notes), notes
    assert tickets.load(proj, row["ticket"])["status"] == "dropped"
    assert not relay.pickups(proj)[0].get("hold")


def test_a_request_that_waits_for_the_person_is_not_pruned(proj, run, rel):
    """prune_inbox removed the file of a message handled 30 days ago, also while its request still waited
    for the person's answer; their late No then had no words to pass on."""
    mid = "m_declined0000002a"
    row, q = _declined_request(proj, run, rel, mid)
    p = relay._seen_path(proj)
    seen = json.loads(p.read_text("utf-8"))
    assert any(k.endswith(mid) for k in seen)
    p.write_text(json.dumps({k: "2020-01-01T00:00:00Z" for k in seen}), "utf-8")  # handled long ago
    relay.prune_inbox(proj)
    assert (proj / ".orch" / "inbox" / f"{mid}.json").is_file()
    assert any(k.endswith(mid) for k in relay.seen(proj))
    tickets.answer(proj, row["ticket"], q["id"], relay.REQUEST_NO, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    (item,) = runs.undelivered(proj, tickets.general_id(proj))
    assert "Please check our invoice" in item["text"]


def test_a_no_for_a_message_whose_file_is_gone_still_reaches_chat(proj, run, rel):
    mid = "m_declined0000003a"
    row, q = _declined_request(proj, run, rel, mid)
    (proj / ".orch" / "inbox" / f"{mid}.json").unlink()
    tickets.answer(proj, row["ticket"], q["id"], relay.REQUEST_NO, "human:me", "dashboard")
    relay.apply_request_answers(proj)
    (item,) = runs.undelivered(proj, tickets.general_id(proj))
    assert mid in item["text"] and "no longer kept" in item["text"]
    assert f"orch relay send {row['from']}" in item["text"]


# -- 3. relay.ask_no_answer: two workspaces on one ticket ------------------------------------------


def test_a_second_workspaces_missing_answer_is_not_the_first_ones_question(proj, run, rel, new_ticket):
    """One ticket wrote to two workspaces, neither answered. The one question (about Reports) was noted for
    Contoso too: when Contoso answered, the helper was told to take back the question about Reports, who
    had still not answered, and Contoso's own silence was never asked about."""
    _listed(rel)
    connect(run, rel)
    tid = new_ticket("Ask them both")
    first = _send(run, tid)  # to Reports
    code, out, err = run("relay", "send", OTHER, "And you?", "--ticket", tid, "--json")
    assert code == 0, err
    second = json.loads(out)["id"]
    _age_sent(proj, first, 5)
    _age_sent(proj, second, 5)
    relay.ask_no_answer(proj)
    (q,) = _no_answer_questions(proj, tid)
    assert "Reports" in q["text"]
    assert f"{tid}/{OTHER}" not in relay.receipts(proj)["asked"]
    # the question about Reports is closed: now Contoso's missing answer gets its own
    tickets.answer(proj, tid, q["id"], relay.NO_ANSWER_OPTIONS[0], "human:me", "dashboard")
    relay.ask_no_answer(proj)
    texts = [x["text"] for x in _no_answer_questions(proj, tid)]
    assert len(texts) == 2 and "Contoso" in texts[1], texts


def test_an_answer_from_the_second_workspace_does_not_take_back_the_firsts_question(
    proj, run, rel, new_ticket
):
    _listed(rel)
    connect(run, rel)
    tid = new_ticket("Ask them both")
    first = _send(run, tid)
    code, out, err = run("relay", "send", OTHER, "And you?", "--ticket", tid, "--json")
    assert code == 0, err
    second = json.loads(out)["id"]
    _age_sent(proj, first, 5)
    _age_sent(proj, second, 5)
    relay.ask_no_answer(proj)
    rel.inbox.append(msg("m_noanswer0000001a", "text", {"text": "42"}, frm=OTHER, reply_to=second))
    run("relay", "inbox")
    (told,) = runs.undelivered(proj, tid)
    assert "--take-back" not in told["text"], told["text"]


# -- 4. chat_groups: a group text or question the relay refused ------------------------------------


def _relay_says_no(monkeypatch):
    def no(root, raw):
        e = Refused("The admin does not let this workspace send texts to that one.")
        e.status = 403
        raise e

    monkeypatch.setattr(relay, "_post_message", no)


def test_a_group_reply_the_relay_refused_is_not_reported_as_written(
    proj,
    run,
    rel,
    member,  # noqa: F811
    monkeypatch,
):
    """say_member dropped the refusal: nothing waited in the outbox, and the command said "Written into the
    group." with exit 0."""
    inbox(run, rel, _added(1))
    _relay_says_no(monkeypatch)
    code, out, err = run("relay", "group", "reply", "Finance", "grp_t_fin14a", "the letter is attached")
    assert relay.outbox_list(proj) == []  # nothing is kept for a later try
    assert code != 0 and "Written into the group" not in out, (code, out)
    assert "was not written into the group" in err
    assert "The admin does not let this workspace send texts to that one." in err


def test_a_group_reply_that_waits_for_the_relay_is_still_taken(
    proj,
    run,
    rel,
    member,  # noqa: F811
    monkeypatch,
):
    inbox(run, rel, _added(1))

    def away(root, raw):
        e = Refused("Can't reach the relay right now.")
        e.status = None
        raise e

    monkeypatch.setattr(relay, "_post_message", away)
    code, out, err = run("relay", "group", "reply", "Finance", "grp_t_fin14a", "the letter is attached")
    assert code == 0, err
    assert len(relay.outbox_list(proj)) == 1  # it waits and goes out later


def test_a_group_question_the_relay_refused_does_not_claim_it_is_kept(
    proj,
    run,
    rel,
    host,  # noqa: F811
    monkeypatch,
):
    """The refusal said "It is kept and goes out with the next relay command", but a clear no keeps
    nothing: a helper waited for an answer that could never come."""
    tickets.ask(proj, host, "Which account paid the 2025 car tax?", [], None, "agent:t")
    assert run("relay", "group", "add", host, "Home")[0] in (0, 2)
    assert run("relay", "group", "ask", host, "Home", "q1")[0] == 0  # the member is in the group now
    tickets.ask(proj, host, "Which bank was it?", [], None, "agent:t")
    _relay_says_no(monkeypatch)
    code, out, err = run("relay", "group", "ask", host, "Home", "q2")
    assert code != 0
    assert relay.outbox_list(proj) == []
    assert "goes out with the next relay command" not in err, err
    assert "The admin does not let this workspace send texts to that one." in err


# -- 5. net.call: an answer cut off in the middle --------------------------------------------------


def test_an_answer_cut_off_in_the_middle_is_a_refusal_not_a_raw_error():
    """The server (or a proxy) closes the line after the headers, before the whole body: http.client raises
    IncompleteRead, which is no OSError, so it passed every except and reached the person as a traceback."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(8)

    def serve():
        while True:
            try:
                c, _ = s.accept()
            except OSError:
                return
            c.recv(65536)
            c.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\nConnection: close\r\n\r\n{"items":')
            c.close()

    threading.Thread(target=serve, daemon=True).start()
    try:
        with pytest.raises(Refused) as e:
            net.call_json("GET", f"http://127.0.0.1:{s.getsockname()[1]}/v1/inbox", timeout=5)
    finally:
        s.close()
    assert e.value.status is None  # no answer: a waiting message stays in the outbox
    assert "Can't reach 127.0.0.1" in str(e.value)


# -- 6. relay.safe_name: a long name keeps its ending ----------------------------------------------


def test_a_long_file_name_keeps_its_ending():
    """The cut at 200 bytes took the ending first: "Protokoll üüü….pdf" was saved with no .pdf."""
    name = "Protokoll " + "ü" * 100 + ".pdf"
    safe = relay.safe_name(name)
    assert safe.endswith(".pdf") and safe.startswith("Protokoll ü")
    assert len(safe.encode("utf-8")) <= 200
    assert relay.safe_name("a" * 300 + ".tar.gz").endswith(".gz")


def test_other_file_names_are_as_before():
    assert relay.safe_name("Bericht März.pdf") == "Bericht März.pdf"
    assert relay.safe_name("x" * 200) == "x" * 200
    long_plain = relay.safe_name("y" * 300)  # no ending to keep
    assert long_plain == "y" * 200
    # a dot far from the end is no ending: the name is cut as a whole
    odd = relay.safe_name("v1." + "z" * 300)
    assert len(odd.encode("utf-8")) <= 200 and odd.startswith("v1.zzz")


# -- 7. relay._ticket_for: a run cut off while it adds the checklist -------------------------------


def test_a_task_cut_short_while_its_list_is_added_gets_the_whole_list(proj, run, rel, monkeypatch):
    """The re-run added the checklist only to a ticket with none: a process that died after the first item
    left a task that looked complete with 1 of 3 steps."""
    connect(run, rel)
    mid = "m_checklist000001a"
    body = {"title": "Do three things", "checklist": ["one", "two", "two"], "key": "T-1"}
    rel.inbox.append(msg(mid, "delegate", body))
    run("relay", "inbox")
    m = relay.load_message(proj, mid)
    real = tickets.check_add
    calls = []

    def dies(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(*a, **k)

    monkeypatch.setattr(tickets, "check_add", dies)
    with pytest.raises(KeyboardInterrupt), relay.locked(proj):
        relay._ticket_for(proj, m)
    monkeypatch.setattr(tickets, "check_add", real)
    with relay.locked(proj):
        tid = relay._ticket_for(proj, m)
    texts = [i["text"].split(": ", 1)[1] for i in tickets.load(proj, tid)["checklist"]]
    assert texts == ["one", "two", "two"]
    with relay.locked(proj):  # once it is finished, a later run adds nothing
        assert relay._ticket_for(proj, m) == tid
    assert len(tickets.load(proj, tid)["checklist"]) == 3


# -- 8. commands.decide: a phone's Allow while the ticket is busy ----------------------------------


def test_a_phone_decision_is_not_lost_when_the_ticket_is_busy(proj, run, conn):  # noqa: F811
    """tickets.answer raised LockBusy (a helper held the ticket), decide returned it as a note and the inbox
    marked the decision handled: the question stayed open and the phone's Allow never counted."""
    cmd = command("m_cmdstart0000b01a")
    _pull(proj, conn, cmd)
    tid = _allow_ticket(proj, cmd)["id"]
    dec = decision("m_decide00000000b1", cmd, "allow_once")
    with tickets._locked(proj, tid):  # a helper writes the ticket just now
        _pull(proj, conn, dec)
    assert dec["id"] not in relay.seen(proj)
    relay.inbox(proj)  # the next pull, the ticket is free again
    assert tickets.load(proj, tid)["questions"][0]["answer"] is not None
    assert dec["id"] in relay.seen(proj)
