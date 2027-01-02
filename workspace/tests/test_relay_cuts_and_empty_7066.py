"""ORCH-7066 (Management's re-check of release 105).

An empty phone message reopened a Done ticket and started a helper. Long words from the relay were cut in
`orch relay inbox` and in a question's answer with no mark, so a helper asked for them again.
"""

from __future__ import annotations

import json
import re

import pytest
from test_phone_chat_answer import PHONE, _ask, _question, _say, _sent_question, _ticket
from test_phone_proposal import conn  # noqa: F401  (the fixture)
from test_relay_client import PEER, connect, msg

from orch import relay, runs, tickets
from orch.errors import LockBusy

END = "point 5: keep the old shop open until March"
LONG = "point 1: the records. " + "More words about it. " * 130 + "\n" + END


def _done(run, proj):
    tid = _ticket(run)
    tickets.apply_op(proj, tid, lambda t: t.__setitem__("status", "done"), by="human:x")
    return tid


def _full(proj, shown: str, tid: str) -> str:
    """The words of the file a shortened text names."""
    (name,) = set(re.findall(r"shortened, the whole message is in ([\w./-]+?\.(?:txt|json))", shown))
    path = proj / name if name.startswith(".orch/") else tickets.artifacts_dir(proj, tid) / name
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "body",
    [
        {"text": ""},
        {"text": "  \n "},
        {"text": "<!-- nothing -->"},
        {"voice": {"transcript": "", "lang": "de"}},
        {"attachments": []},
    ],
)
def test_an_empty_phone_message_leaves_a_done_ticket_done(proj, run, conn, body):  # noqa: F811
    tid = _done(run, proj)
    _say(run, conn, tid, body)
    t = tickets.load(proj, tid)
    assert t["status"] == "done"
    assert any(h["text"] == "From iPhone: (empty)" for h in t["history"])
    assert runs.undelivered(proj, tid) == [], "nothing for a helper to start on"
    # a second read of the same message (the listener and the automation) says the same
    note, _ = relay._phone_text(proj, relay.load_message(proj, "m_say0000000000001"))
    assert not note.startswith("added to") and note != "General conversation"


def test_an_empty_text_in_chat_starts_nothing(proj, run, conn):  # noqa: F811
    conn.inbox.append(msg("m_empty00000000001", "text", {"text": "", "general": True}, frm=PHONE))
    code, out, err = run("relay", "inbox")
    assert code == 0, out + err
    gid = tickets.general_id(proj)
    assert runs.undelivered(proj, gid) == []
    assert "nothing started" in out


def test_an_empty_new_topic_makes_no_ticket(proj, run, conn):  # noqa: F811
    conn.inbox.append(msg("m_empty00000000002", "text", {"text": ""}, frm=PHONE))
    code, out, err = run("relay", "inbox")
    assert code == 0, out + err
    assert [t for t in tickets.list_all(proj) if not t.get("general")] == []
    assert runs.undelivered(proj, tickets.general_id(proj)) == []


@pytest.mark.parametrize(
    "body",
    [
        {"text": "go on"},
        {"voice": {"blob_id": "b_x", "transcript": "", "lang": "de"}},
        {"location": {"lat": 47.0, "lon": 8.0}},
    ],
)
def test_a_message_with_something_in_it_still_reopens(proj, run, conn, body):  # noqa: F811
    tid = _done(run, proj)
    _say(run, conn, tid, body)
    assert tickets.load(proj, tid)["status"] == "open"
    assert runs.undelivered(proj, tid)


def test_the_inbox_says_where_a_long_text_is(proj, run, rel):
    connect(run, rel)
    rel.inbox.append(msg("m_cut0000000000001", "text", {"text": "x" * 2500 + END}, frm="sub_nightmon01"))
    code, out, err = run("relay", "inbox")
    assert code == 0, out + err
    assert END not in out
    assert "x… (shortened, the whole message is in .orch/inbox/m_cut0000000000001.json)" in out
    assert END in relay.load_message(proj, "m_cut0000000000001")["body"]["text"]


def test_the_inbox_writes_the_file_it_names_when_it_is_gone(proj, run, rel):
    from orch import cli_clients

    connect(run, rel)
    m = msg("m_cut0000000000002", "text", {"text": "y" * 2500 + END}, frm=PEER)
    line = cli_clients._inbox_line({"message": m, "note": "", "auto": False, "applied": False}, proj)
    assert "shortened, the whole message is in .orch/inbox/m_cut0000000000002.json" in line
    assert END in relay.load_message(proj, m["id"])["body"]["text"]


def test_a_text_that_fits_is_not_marked(proj, run, rel):
    connect(run, rel)
    rel.inbox.append(msg("m_cut0000000000003", "text", {"text": "z" * 2000}, frm="sub_nightmon01"))
    code, out, err = run("relay", "inbox")
    assert "z" * 2000 in out and "shortened" not in out


def test_a_long_answer_names_the_file_with_the_whole_of_it(proj, run, rel, new_ticket):
    tid = new_ticket("Which?")
    connect(run, rel)
    assert run("ask", tid, "Which?", "--option", "A", "--option", "B", "--phone")[0] == 0
    (q,) = [m for m in rel.sent if m["type"] == "question"]
    body = {"question_id": "q1", "answer": LONG, "answered_by": "human:severin"}
    rel.inbox.append(
        msg("m_cut0000000000004", "answer", body, frm="ph_iphone0001", ticket=tid, reply_to=q["id"])
    )
    code, out, err = run("relay", "inbox")
    assert code == 0, out + err
    said = tickets.load(proj, tid)["questions"][0]["answer"]
    assert END not in said and len(said) <= 2000
    assert _full(proj, said, tid) == LONG


def test_long_words_typed_as_an_answer_name_the_whole_of_them(proj, run, conn):  # noqa: F811
    tid = _ticket(run)
    _ask(run, tid)
    assert _sent_question(conn)
    _say(run, conn, tid, LONG)
    said = _question(proj, tid)["answer"]
    assert len(said) <= 2000
    assert _full(proj, said, tid) == LONG


def test_a_key_in_a_long_answer_is_still_kept_and_leaves_the_saved_message(proj, run, rel, new_ticket):
    key = "sk-ant-" + "oat01-hXcAF5KQxgYUNzxtdje0KeKAF" + "BMYuQ7gJ79yy99aPv3GpIK"  # built at run time
    tid = new_ticket("Key")
    connect(run, rel)
    assert run("ask", tid, "Which?", "--option", "A", "--option", "B", "--phone")[0] == 0
    (q,) = [m for m in rel.sent if m["type"] == "question"]
    body = {"question_id": "q1", "answer": f"Use {key} for it. " + LONG, "answered_by": "human:severin"}
    mid = "m_cut0000000000005"
    rel.inbox.append(msg(mid, "answer", body, frm="ph_iphone0001", ticket=tid, reply_to=q["id"]))
    code, out, err = run("relay", "inbox")
    assert code == 0, out + err
    said = tickets.load(proj, tid)["questions"][0]["answer"]
    assert said.startswith("Use [key api-key] for it.") and "shortened" in said
    saved = (proj / ".orch" / "inbox" / f"{mid}.json").read_text(encoding="utf-8")
    assert key not in saved + out
    assert key not in "".join(p.read_text() for p in tickets.artifacts_dir(proj, tid).glob("message-*"))


def test_taking_the_key_out_of_the_saved_message_writes_and_locks_nothing(
    proj, run, rel, new_ticket, monkeypatch
):
    key = "sk-ant-" + "oat01-hXcAF5KQxgYUNzxtdje0KeKAF" + "BMYuQ7gJ79yy99aPv3GpIK"  # built at run time
    tid = new_ticket("Key")
    connect(run, rel)
    assert run("ask", tid, "Which?", "--option", "A", "--option", "B", "--phone")[0] == 0
    (q,) = [m for m in rel.sent if m["type"] == "question"]
    body = {"question_id": "q1", "answer": f"Use {key} for it. " + LONG, "answered_by": "human:severin"}
    m = msg("m_cut0000000000006", "answer", body, frm="ph_iphone0001", ticket=tid, reply_to=q["id"])
    rel.inbox.append(m)
    assert run("relay", "inbox")[0] == 0
    saved = proj / ".orch" / "inbox" / f"{m['id']}.json"
    saved.write_text(json.dumps(m), encoding="utf-8")  # as it came, before the key was taken out

    def busy(*a, **k):
        raise LockBusy("busy")

    monkeypatch.setattr(tickets, "attach", busy)
    relay._drop_pasted_key(proj, json.loads(saved.read_text(encoding="utf-8")))
    assert key not in saved.read_text(encoding="utf-8")
