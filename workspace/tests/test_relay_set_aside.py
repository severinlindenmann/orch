"""ORCH-4802 (sec-4): one message that cannot be handled never stops the ones behind it; it is set aside
and the person is told. A busy lock is only tried again."""

from __future__ import annotations

import json

from test_relay_client import PEER, connect, msg

from orch import relay, relay_view, tickets
from orch.errors import LockBusy

POISON = "m_poison0000000001"
NEXT = "m_behind0000000001"
ANSWER = "m_answer0000000091"
ANSWER_Q = "m_asked00000000091"
TOKEN = "ghp_" + "a1B2c3D4e5F6" * 3  # a token shape the secret check refuses (made up here)


def _poisoned():
    return msg(POISON, "delegate", {"title": f"Use {TOKEN} for this", "checklist": []})


def _behind():
    return msg(NEXT, "delegate", {"title": "Check the numbers", "checklist": []})


def _seen(proj) -> dict:
    p = proj / ".orch" / "inbox-seen.json"
    return json.loads(p.read_text("utf-8")) if p.is_file() else {}


def _asked_about(proj) -> list[str]:
    return [t["title"] for t in tickets.list_all(proj)]


def test_a_poisoned_task_is_set_aside_and_the_next_one_arrives(proj, run, rel):
    connect(run, rel)
    rel.inbox += [_poisoned(), _behind()]
    code, out, err = run("relay", "inbox")
    assert code == 0, err
    assert "set aside, not handled" in out and POISON in out and TOKEN not in out
    assert any("Check the numbers" in t for t in _asked_about(proj))
    assert POISON in _seen(proj)
    (row,) = [r for r in relay_view.needs(proj) if r["kind"] == "relay:set-aside"]
    assert (
        row["id"] == f"relay:set-aside:{POISON}" and "token" in row["text"] and TOKEN not in json.dumps(row)
    )
    code, out, err = run("relay", "inbox")  # and it does not come back
    assert code == 0 and "set aside" not in out, err
    assert run("relay", "done", POISON)[0] == 0
    assert not [r for r in relay_view.needs(proj) if r["kind"] == "relay:set-aside"]


def test_a_phone_answer_behind_a_poisoned_task_is_applied(proj, run, new_ticket, rel):
    connect(run, rel)
    tid = new_ticket()
    run("ask", tid, "Which type?", "--option", "DATE", "--option", "TIMESTAMP", "--phone")
    qid = rel.sent[0]["id"]
    body = {"question_id": "q1", "answer": "DATE", "answered_by": "human:a"}
    rel.inbox += [_poisoned(), msg(ANSWER, "answer", body, frm="ph_iphone0001", ticket=tid, reply_to=qid)]
    code, out, err = run("relay", "inbox")
    assert code == 0, err
    assert tickets.load(proj, tid)["questions"][0]["answer"] == "DATE"


def test_a_message_of_an_unexpected_form_is_set_aside_too(proj, run, rel, monkeypatch):
    connect(run, rel)
    real = relay._ensure_allow_question

    def odd(root, m, notify=True):
        if m["id"] == POISON:
            raise AttributeError("'str' object has no attribute 'get'")
        return real(root, m, notify)

    monkeypatch.setattr(relay, "_ensure_allow_question", odd)
    rel.inbox += [msg(POISON, "delegate", {"title": "Odd"}), _behind()]
    code, out, err = run("relay", "inbox")
    assert code == 0, err
    assert "not in a form orch can read" in out and any("Check the numbers" in t for t in _asked_about(proj))
    assert POISON in relay.set_aside(proj)


def test_a_busy_ticket_is_only_tried_again(proj, run, rel, monkeypatch):
    connect(run, rel)
    real = tickets.create
    busy = [True]

    def create(*a, **k):
        if busy.pop() if busy else False:
            raise LockBusy("The ticket is busy.")
        return real(*a, **k)

    monkeypatch.setattr(tickets, "create", create)
    rel.inbox.append(_behind())
    code, out, err = run("relay", "inbox")
    assert code == 0, err
    assert not _seen(proj) and not relay.set_aside(proj)
    assert run("relay", "inbox")[0] == 0 and any("Check the numbers" in t for t in _asked_about(proj))


def test_a_busy_ticket_never_loses_a_phone_answer(proj, run, new_ticket, rel, monkeypatch):
    connect(run, rel)
    tid = new_ticket()
    run("ask", tid, "Which type?", "--option", "DATE", "--option", "TIMESTAMP", "--phone")
    qid = rel.sent[0]["id"]
    real = tickets.answer
    busy = [True]

    def answer(*a, **k):
        if busy.pop() if busy else False:
            raise LockBusy("The ticket is busy.")
        return real(*a, **k)

    monkeypatch.setattr(tickets, "answer", answer)
    body = {"question_id": "q1", "answer": "DATE", "answered_by": "human:a"}
    rel.inbox.append(msg(ANSWER, "answer", body, frm="ph_iphone0001", ticket=tid, reply_to=qid))
    assert run("relay", "inbox")[0] == 0
    assert tickets.load(proj, tid)["questions"][0]["answer"] is None and ANSWER not in _seen(proj)
    assert run("relay", "inbox")[0] == 0
    assert tickets.load(proj, tid)["questions"][0]["answer"] == "DATE"


def test_a_temporary_error_on_a_group_message_is_tried_again_not_set_aside(proj, run, rel, monkeypatch):
    connect(run, rel)
    calls = []

    def flaky(root, m):
        if m["id"] != POISON:
            return None
        calls.append(m["id"])
        if len(calls) == 1:
            raise relay.Transient("no answer")
        return {"handled": True, "auto": True, "note": "group file taken", "applied": None}

    monkeypatch.setattr(relay, "_group_step", flaky)
    rel.inbox += [msg(POISON, "file", {"name": "a.pdf"}), _behind()]
    code, out, err = run("relay", "inbox")
    assert code == 0 and POISON not in _seen(proj) and not relay.set_aside(proj), err
    assert len(_allow_questions(proj)) == 1  # the one behind it went on
    code, out, err = run("relay", "inbox")
    assert code == 0 and "group file taken" in out and calls == [POISON, POISON], err


def test_a_phone_run_whose_answer_could_not_be_written_never_runs_twice(proj, run, new_ticket, monkeypatch):
    from orch import runcard

    tid = new_ticket()
    code, out, err = run("ask", tid, "Turn it on?", "--run", "orch config set workflow.reviewer_look on",
                         "--json", "--by", "agent:x")  # fmt: skip
    assert code == 0, out + err
    q = json.loads(out)
    digest = tickets.question_digest(
        next(x for x in tickets.load(proj, tid)["questions"] if x["id"] == q["id"])
    )
    relay._asked_edit(proj, lambda a: a.__setitem__(ANSWER_Q, {"ticket": tid, "question_id": q["id"],
                                                               "question_digest": digest}))  # fmt: skip
    ran, real_exec, real_answer = [], runcard._exec, tickets.answer
    monkeypatch.setattr(runcard, "_exec", lambda *a: ran.append(1) or real_exec(*a))
    monkeypatch.setattr(relay, "_paired_phone", lambda *a: {"name": "iPhone"})
    monkeypatch.setattr(relay, "_send_review_result", lambda *a: None)

    def busy_once(*a, **k):
        monkeypatch.setattr(tickets, "answer", real_answer)
        raise LockBusy("busy")

    monkeypatch.setattr(tickets, "answer", busy_once)
    m = msg(ANSWER, "answer", {"verdict": {"verdict": "ok", "digest": digest}}, frm="ph_iphone0001",
            ticket=tid, reply_to=ANSWER_Q)  # fmt: skip
    asked = relay._asked_edit(proj, lambda a: a[ANSWER_Q])
    try:
        relay._apply_verdict(proj, m, asked)
    except LockBusy:
        pass
    else:
        raise AssertionError("the busy lock was not passed on")
    assert relay._asked_edit(proj, lambda a: a[ANSWER_Q])["vran"]["attempt"]["digest"] == digest
    note, applied = relay._apply_verdict(proj, m, asked)
    assert len(ran) == 1 and applied == tid, note
    assert next(x for x in tickets.load(proj, tid)["questions"] if x["id"] == q["id"])["answer"] == "I ran it"


def _allow_questions(proj) -> list[dict]:
    return [q for t in tickets.list_all(proj) for q in t["questions"] if q.get("kind") == "relay:allow"]


def test_a_task_with_a_secret_in_its_words_still_gets_its_allow_question(proj, run, rel):
    """ORCH-4802 (sec-5): the ticket was made, the question refused, and every pull said it waits for you."""
    connect(run, rel)
    rel.inbox.append(msg(NEXT, "delegate", {"title": "Check the numbers", "text": f"use {TOKEN}"}))
    code, out, err = run("relay", "inbox")
    assert code == 0, err
    (q,) = _allow_questions(proj)
    assert "not shown" in q["text"] and TOKEN not in q["text"] and "waiting for your answer" in out


def test_a_question_that_was_not_asked_is_asked_at_the_next_pull(proj, run, rel, monkeypatch):
    connect(run, rel)
    real = tickets.ask
    busy = [True]

    def ask(*a, **k):
        if busy.pop() if busy else False:
            raise LockBusy("The ticket is busy.")
        return real(*a, **k)

    monkeypatch.setattr(tickets, "ask", ask)
    rel.inbox.append(_behind())
    assert run("relay", "inbox")[0] == 0 and not _allow_questions(proj)
    assert run("relay", "inbox")[0] == 0
    assert len(_allow_questions(proj)) == 1 and len(tickets.list_all(proj)) == 1


def test_a_message_the_relay_dropped_unread_reads_not_delivered(proj, run, new_ticket, rel):
    """ORCH-4802 (sec-3): the relay's note when its purge drops a message never confirmed."""
    connect(run, rel)
    tid = new_ticket()
    code, out, err = run("relay", "send", PEER, "Can you check?", "--ticket", tid, "--json")
    assert code == 0, err
    body = {"control": "not_delivered", "to": PEER, "type": "text"}
    note = msg("m_notpicked0000001", "control", body, frm="admin", reply_to=json.loads(out)["id"], ticket=tid)
    rel.inbox.append(note)
    code, out, err = run("relay", "inbox")
    assert code == 0 and "Not confirmed" in out, err
    assert any("Not confirmed" in h["text"] for h in tickets.load(proj, tid)["history"])
    (item,) = [i for i in relay_view.thread(proj, PEER) if i["by"] != PEER]
    assert item["status"]["label"] == "Not confirmed"
    assert run("relay", "inbox")[1].startswith("No new messages.")


def _send_long_ago(proj, run, tid, days=90) -> str:
    """One message to PEER about `tid`, its sent line moved `days` back, then 401 later sends."""
    import datetime as dt

    code, out, err = run("relay", "send", PEER, "Can you check?", "--ticket", tid, "--json")
    assert code == 0, err
    mid = json.loads(out)["id"]
    path = relay_view._sent_path(proj)
    then = (dt.datetime.now(dt.UTC) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [json.dumps({**json.loads(ln), "at": then}) for ln in path.read_text("utf-8").splitlines()]
    path.write_text("\n".join(lines) + "\n", "utf-8")
    now = tickets.now()
    for i in range(relay_view.SENT_MAX + 1):
        later = {"id": f"m_later{i:011d}", "to": "phones", "type": "text", "created_at": now}
        relay_view.record_sent(proj, {**later, "body": {"text": "A note"}})
    return mid


def test_the_not_confirmed_note_still_finds_a_message_after_many_later_sends(proj, run, new_ticket, rel):
    """ORCH-5409: the relay's note comes after 90 days; the sent log forgot the message after 30 days and
    400 later lines, so the note read as "a message this workspace did not send" and the ticket got no line."""
    connect(run, rel)
    tid = new_ticket()
    mid = _send_long_ago(proj, run, tid)
    assert mid not in {e["id"] for e in relay_view._sent(proj)}  # no longer a line in a conversation
    body = {"control": "not_delivered", "to": PEER, "type": "text", "ids": [mid]}
    rel.inbox.append(msg("m_notpicked0000002", "control", body, frm="admin", reply_to=mid, ticket=tid))
    code, out, err = run("relay", "inbox")
    assert code == 0 and "Not confirmed as received in 90 days" in out and "did not send" not in out, err
    name = relay._shown_name(proj, PEER, "the other workspace")
    assert f"Message to {name}: Not confirmed" in out
    assert any("Not confirmed" in h["text"] for h in tickets.load(proj, tid)["history"])


def test_a_not_confirmed_note_about_an_id_never_sent_changes_no_ticket(proj, run, new_ticket, rel):
    """ORCH-5409: the ticket and the receiver a note names are never taken on its word alone."""
    connect(run, rel)
    tid = new_ticket()
    _send_long_ago(proj, run, tid)
    before = tickets.load(proj, tid)["history"]
    body = {"control": "not_delivered", "to": PEER, "type": "text", "ids": ["m_neversent0000001"]}
    note = msg("m_notpicked0000003", "control", body, frm="admin", reply_to="m_neversent0000001", ticket=tid)
    rel.inbox.append(note)
    code, out, err = run("relay", "inbox")
    assert code == 0 and "did not send" in out and "Not confirmed" not in out, err
    assert tickets.load(proj, tid)["history"] == before


def test_an_unexpected_error_is_tried_again_and_set_aside_only_after_several_pulls(
    proj, run, rel, monkeypatch
):
    connect(run, rel)
    real = relay._ensure_allow_question

    def flaky(root, m, **k):
        if m["id"] == POISON:
            raise RuntimeError("our own bug")
        return real(root, m, **k)

    monkeypatch.setattr(relay, "_ensure_allow_question", flaky)
    monkeypatch.setattr(relay, "SET_ASIDE_AFTER", 0)
    rel.inbox += [msg(POISON, "delegate", {"title": "T", "checklist": []}), _behind()]
    assert run("relay", "inbox")[0] == 0  # the one behind it goes on
    assert len(_allow_questions(proj)) == 1 and POISON not in _seen(proj) and not relay.set_aside(proj)
    for _ in range(relay.SET_ASIDE_TRIES - 2):
        assert run("relay", "inbox")[0] == 0
    assert POISON not in _seen(proj)
    code, out, err = run("relay", "inbox")
    assert code == 0 and "set aside" in out and POISON in _seen(proj), err
    (told,) = [m for m in rel.sent if m.get("reply_to") == POISON]
    assert told["body"]["update"] == {"kind": "failure"} and told["body"]["text"] == relay.NOT_TAKEN


def test_one_noisy_sender_never_pushes_out_anothers_note(proj, run, rel):
    connect(run, rel)
    relay._note_set_aside(proj, _poisoned(), "a reason")
    for i in range(80):
        noisy = {"id": f"m_noisy{i:011d}", "from": "webhook:wh_abcdefghij", "type": "webhook"}
        relay._note_set_aside(proj, noisy, "a reason")
    assert POISON in relay.set_aside(proj)
    assert len(relay.set_aside(proj)) == 1 + relay.SET_ASIDE_PER_SENDER


def test_one_failing_message_alone_gives_a_plain_line_not_an_error(proj, run, rel, monkeypatch):
    connect(run, rel)

    def broken(root, m, **k):
        raise RuntimeError("Secret words of the message")

    monkeypatch.setattr(relay, "_ensure_allow_question", broken)
    rel.inbox.append(msg(POISON, "delegate", {"title": "Hidden title", "checklist": []}))
    for _ in range(2):
        code, out, err = run("relay", "inbox")
        assert code == 0, err
        assert "1 message(s) could not be handled yet" in out and "Next: orch relay inbox" in out
        assert "Secret words" not in out + err and "Hidden title" not in out
    assert POISON not in _seen(proj)


def test_a_damaged_file_here_never_sets_a_message_aside_at_once(proj, run, rel, monkeypatch):
    connect(run, rel)

    def damaged(root, m, **k):
        json.loads("{half")

    monkeypatch.setattr(relay, "_ensure_allow_question", damaged)
    rel.inbox.append(_poisoned())
    assert run("relay", "inbox")[0] == 0
    assert POISON not in _seen(proj) and not relay.set_aside(proj)


def test_done_and_the_home_button_clear_a_set_aside_line(proj, run, rel):
    connect(run, rel)
    for how in (("done",), ("act", "done")):
        relay._note_set_aside(proj, _poisoned(), "a reason")  # no file of the message is left
        (row,) = [r for r in relay_view.needs(proj) if r["kind"] == "relay:set-aside"]
        assert row["actions"] == [{"label": "OK", "verb": "done", "target": POISON}]
        assert row["cli"] == f"orch relay done {POISON}"
        code, _, err = run("relay", *how, POISON)
        assert code == 0, err
        assert not relay.set_aside(proj)


def test_a_discarded_allow_question_is_not_asked_again(proj, run, rel):
    connect(run, rel)
    m = msg(NEXT, "delegate", {"title": "Check the numbers", "checklist": []})
    rel.inbox.append(m)
    assert run("relay", "inbox")[0] == 0
    (tid,) = [t["id"] for t in tickets.list_all(proj)]
    p = proj / ".orch" / "tickets" / f"{tid}.json"
    t = json.loads(p.read_text("utf-8"))
    t["questions"] = []  # the person took the question away
    p.write_text(json.dumps(t), "utf-8")
    assert relay._ensure_allow_question(proj, m) == tid
    assert not tickets.load(proj, tid)["questions"]


def test_a_late_not_delivered_note_never_covers_a_receipt(proj, run, new_ticket, rel):
    connect(run, rel)
    tid = new_ticket()
    code, out, err = run("relay", "send", PEER, "Can you check?", "--ticket", tid, "--json")
    assert code == 0, err
    sent = json.loads(out)["id"]
    relay._receipts_edit(
        proj, lambda d: d["got"].__setitem__(sent, {"state": "result", "at": tickets.now(), "from": PEER})
    )
    body = {"control": "not_delivered", "to": PEER, "type": "text", "ids": [sent]}
    rel.inbox.append(msg("m_notpicked0000002", "control", body, frm="admin", reply_to=sent))
    code, out, err = run("relay", "inbox")
    assert code == 0, err
    assert relay.receipts(proj)["got"][sent]["state"] == "result"
    assert not any("Not confirmed" in h["text"] for h in tickets.load(proj, tid)["history"])
