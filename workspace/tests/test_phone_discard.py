"""Workspace side of "Discard on the phone" (ORCH-3336, contracts/vectors/phone-discard-v1.json): a phone
answer with discard true settles the question exactly like `orch answer <ticket> q1 --discard`."""

import json
from pathlib import Path

import pytest
from test_phone_proposal import PHONE, conn  # noqa: F401  (the fixture)
from test_relay_client import msg

from orch import relay, tickets

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
VECTORS = json.loads((CONTRACTS / "vectors/phone-discard-v1.json").read_text(encoding="utf-8"))


def _ticket_with_phone_question(run, conn):  # noqa: F811
    code, out, _ = run("ticket", "new", "Invoice export", "--json", "--by", "agent:x")
    assert code == 0
    tid = json.loads(out)["id"]
    code, out, err = run(
        "ask",
        tid,
        "Which format?",
        "--option",
        "CSV",
        "--option",
        "XLSX",
        "--phone",
        "--json",
        "--by",
        "agent:x",
    )
    assert code == 0, out + err
    qmid = next(m["id"] for m in conn.sent if m["type"] == "question")
    return tid, qmid


def _deliver(run, conn, tid, qmid, body, frm=PHONE, mid="m_ans0000000000001"):  # noqa: F811
    conn.inbox.append(msg(mid, "answer", body, frm=frm, ticket=tid, reply_to=qmid))
    assert run("relay", "inbox")[0] == 0


def _taken(conn):  # noqa: F811
    return [m for m in conn.sent if "taken_back" in m["body"]]


@pytest.mark.parametrize("case", VECTORS["workspace"], ids=lambda c: c["name"])
def test_vector_cases(proj, run, conn, case):  # noqa: F811
    tid, qmid = _ticket_with_phone_question(run, conn)
    frm = case["from"] if case["from"] != VECTORS["phone_id"] else PHONE
    _deliver(run, conn, tid, qmid, case["body"], frm=frm)
    t = tickets.load(proj, tid)
    q = t["questions"][0]
    assert q["answer"] == case["answer"]
    if case["discarded"]:
        assert q["taken_back"]["reason"] == tickets.DISCARDED
        assert q["answered_by"].startswith("human:")
        assert q["via"] == "phone"
        assert t.get("waiting_on") in (None, "")
    else:
        assert q.get("taken_back") is None


def test_the_answered_send_gets_no_taken_back_text_but_other_sends_do(proj, run, conn):  # noqa: F811
    tid, qmid = _ticket_with_phone_question(run, conn)
    path = relay._asked_path(proj)
    asked = json.loads(path.read_text(encoding="utf-8"))
    asked["m_second_send"] = dict(asked[qmid])  # the question went to the phones a second time
    path.write_text(json.dumps(asked), encoding="utf-8")
    _deliver(run, conn, tid, qmid, VECTORS["workspace"][0]["body"])
    assert [m["reply_to"] for m in _taken(conn)] == ["m_second_send"]
    before = len(conn.sent)
    relay.sync_closed(proj)  # the sweep leaves the answered send alone: the relay holds that answer
    assert len(conn.sent) == before


def test_a_repeat_of_the_same_discard_changes_nothing(proj, run, conn):  # noqa: F811
    tid, qmid = _ticket_with_phone_question(run, conn)
    _deliver(run, conn, tid, qmid, VECTORS["workspace"][0]["body"])
    first = tickets.load(proj, tid)
    _deliver(run, conn, tid, qmid, VECTORS["workspace"][0]["body"], mid="m_ans0000000000002")
    again = tickets.load(proj, tid)
    assert again["questions"] == first["questions"]
    assert len(again["history"]) == len(first["history"])


def test_a_question_changed_after_it_was_sent_is_not_discarded(proj, run, conn):  # noqa: F811
    tid, qmid = _ticket_with_phone_question(run, conn)
    path = relay._asked_path(proj)
    asked = json.loads(path.read_text(encoding="utf-8"))
    asked[qmid]["question_digest"] = "0" * 64
    path.write_text(json.dumps(asked), encoding="utf-8")
    questions_before = sum(m["type"] == "question" for m in conn.sent)
    _deliver(run, conn, tid, qmid, VECTORS["workspace"][0]["body"])
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] is None and q.get("taken_back") is None
    assert sum(m["type"] == "question" for m in conn.sent) == questions_before + 1  # sent to the phones again


def test_a_question_edited_between_the_check_and_the_discard_is_not_discarded(proj, run, conn, monkeypatch):  # noqa: F811
    """The digest is checked again under the ticket lock (the same as a plain answer)."""
    tid, qmid = _ticket_with_phone_question(run, conn)
    real_discard = tickets.discard

    def edit_then_discard(root, t, qid, *a, **kw):
        def op(ticket):
            ticket["questions"][0]["text"] = "Edited after the phone showed it?"
            return ticket["questions"][0]

        tickets.apply_op(root, t, op, by="agent:test")
        return real_discard(root, t, qid, *a, **kw)

    monkeypatch.setattr(tickets, "discard", edit_then_discard)
    questions_before = sum(m["type"] == "question" for m in conn.sent)
    _deliver(run, conn, tid, qmid, VECTORS["workspace"][0]["body"])
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] is None and q.get("taken_back") is None
    assert sum(m["type"] == "question" for m in conn.sent) == questions_before + 1  # the new version goes out


def test_the_sweep_still_closes_another_send_whose_first_close_failed(proj, run, conn):  # noqa: F811
    tid, qmid = _ticket_with_phone_question(run, conn)
    path = relay._asked_path(proj)
    asked = json.loads(path.read_text(encoding="utf-8"))
    asked["m_second_send"] = dict(asked[qmid])
    path.write_text(json.dumps(asked), encoding="utf-8")
    _deliver(run, conn, tid, qmid, VECTORS["workspace"][0]["body"])
    asked = json.loads(path.read_text(encoding="utf-8"))
    assert asked[qmid].get("phone_discarded") is True
    asked["m_second_send"].pop("taken_back_msg", None)  # as if that close had failed and was freed
    path.write_text(json.dumps(asked), encoding="utf-8")
    before = [m["reply_to"] for m in _taken(conn)]
    relay.sync_closed(proj)
    assert [m["reply_to"] for m in _taken(conn)][len(before) :] == ["m_second_send"]


def test_a_discard_on_an_answered_question_keeps_the_answer(proj, run, conn):  # noqa: F811
    tid, qmid = _ticket_with_phone_question(run, conn)
    code, out, err = run("answer", tid, "q1", "CSV", "--by", "human:me")
    assert code == 0, out + err
    _deliver(run, conn, tid, qmid, VECTORS["workspace"][0]["body"])
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] == "CSV" and q.get("taken_back") is None


def test_the_cli_discard_takes_the_same_path(proj, run, conn):  # noqa: F811
    tid, qmid = _ticket_with_phone_question(run, conn)
    code, out, err = run("answer", tid, "q1", "--discard", "--by", "human:me")
    assert code == 0, out + err
    q = tickets.load(proj, tid)["questions"][0]
    assert q["taken_back"]["reason"] == tickets.DISCARDED
    assert [m["reply_to"] for m in _taken(conn)] == [qmid]  # sent from the CLI: every send is closed


def test_a_phone_not_paired_with_this_workspace_cannot_discard(proj, run, conn):  # noqa: F811
    tid, qmid = _ticket_with_phone_question(run, conn)
    body = VECTORS["workspace"][0]["body"]
    _deliver(run, conn, tid, qmid, body, frm="ph_stranger001")
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] is None and q.get("taken_back") is None
