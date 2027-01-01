"""ORCH-6913: a workspace that is asked in a group is told (Needs you, on a ticket of its own) and its
person answers on the page; in the workspace that asks, the question does not wait for its own person."""

import json

import pytest
from test_chat_groups import BANK, FIN, from_host, group_run, host, inbox, member, mid, sent  # noqa: F401

from orch import chat_groups as cg
from orch import counts, groupquestions, needs, relay, review, runs, runs_live, tickets

REAL_RESUME = runs_live.resume_after_answer
ASKED = "What would you change before this ships?"
ME = "human:me"


@pytest.fixture
def no_start(monkeypatch):
    began = []
    monkeypatch.setattr(runs_live, "resume_after_answer", REAL_RESUME)
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: began.append(tid))
    return began


def _question(text=ASKED, tag="gq", qid="q1"):
    body = {"question_id": qid, "text": text, "options": [], "question_kind": "info"}
    return from_host("question", body, id=mid(tag))


def _asked(proj):
    return [
        (t, q)
        for t in tickets.list_all(proj)
        for q in t["questions"]
        if q.get("kind") == groupquestions.KIND and q["answer"] is None
    ]


def _answer(run, t, q, text):
    return run("answer", t["id"], q["id"], text, "--by", ME, "--via", "dashboard")


def test_the_asked_workspace_sees_the_question_and_its_answer_goes_back(proj, run, rel, member, no_start):  # noqa: F811
    m = _question()
    inbox(run, rel, m)
    [(t, q)] = _asked(proj)
    assert (
        t["title"] == "Pay car tax 2027"
        and q["request"]["who"] == "Finance"
        and q["request"]["said"] == ASKED
    )
    assert "Your answer goes to Finance" in q["text"]
    rows = [r for r in needs.core_rows(proj) if r["ticket"] == t["id"]]
    assert len(rows) == 1 and counts.needs_you([t])["count"] == 1 and review.stack(proj, only=t["id"])
    [j] = cg.view(proj)["joined"]
    assert j["asks"] == {
        "ticket": t["id"],
        "question": q["id"],
        "digest": tickets.question_digest(q),
        "text": ASKED,
    }
    run("relay", "inbox")
    assert len(_asked(proj)) == 1, "asked once, however often the inbox is read"

    code, _, err = _answer(run, t, q, "A bigger date field")
    assert code == 0, err
    [a] = sent(rel, type="answer")
    assert a["to"] == FIN and a["reply_to"] == m["id"] and a["body"]["answer"] == "A bigger date field"
    t = tickets.load(proj, t["id"])
    assert t["status"] == "done" and any("Your answer went to Finance" in h["text"] for h in t["history"])
    [j] = cg.view(proj)["joined"]
    own = [(x["shown"], x["text"]) for x in j["log"] if x.get("you")]
    assert j["asks"] is None and own == [("You", "A bigger date field")], "our answer stands there once"
    run("relay", "inbox")
    assert len(sent(rel, type="answer")) == 1 and no_start == [], "sent once, and no helper starts"


def test_only_a_person_answers_it(proj, run, rel, member, no_start):  # noqa: F811
    inbox(run, rel, _question())
    [(t, q)] = _asked(proj)
    code, _, err = run("answer", t["id"], q["id"], "Ship it", "--by", "agent:claude")
    assert code != 0 and "Only a person answers it" in err or "Only they answer it" in err

    def forged(tk):
        tk["questions"][0].update(answer="Ship it", answered_by="agent:claude", via="cli")

    tickets.apply_op(proj, t["id"], forged, by=tickets.SYSTEM)
    relay.apply_request_answers(proj)
    assert not sent(rel, type="answer")


def test_a_helper_does_not_answer_past_the_person_with_the_group_command(proj, run, rel, member, no_start):  # noqa: F811
    inbox(run, rel, _question())
    code, _, err = run("relay", "group", "answer", mid("gq"), "Ship it", "--by", "agent:claude")
    assert code != 0 and "Only they answer it" in err
    [(t, q)] = _asked(proj)
    assert t["ext"]["relay"]["outside"] is True, "words from outside: orch never starts it by itself"
    code, _, err = run("ask", t["id"], "--take-back", q["id"], "Not needed", "--by", "agent:claude")
    assert code != 0 and len(_asked(proj)) == 1, "a helper does not take it back either"
    assert _answer(run, t, q, "Mine")[0] == 0
    assert run("relay", "group", "answer", mid("gq"), "Ship it", "--by", "agent:claude")[0] != 0
    assert [a["body"]["answer"] for a in sent(rel, type="answer")] == ["Mine"]


def test_no_ticket_stays_without_its_question(proj, run, rel, member, no_start, monkeypatch):  # noqa: F811
    def full(*a, **kw):
        raise tickets.Refused("No room for a question.")

    monkeypatch.setattr(tickets, "ask", full)
    inbox(run, rel, _question())
    assert [t["status"] for t in tickets.list_all(proj)] == ["done"]
    code, _, err = run("relay", "group", "answer", mid("gq"), "Ship it", "--by", "agent:claude")
    assert code != 0 and "Only they answer it" in err


def test_an_answer_that_could_not_go_is_asked_again(proj, run, rel, member, no_start, monkeypatch):  # noqa: F811
    inbox(run, rel, _question())
    [(t, q)] = _asked(proj)
    real = cg.answer

    def no(*a, **kw):
        raise relay.Refused("The relay said no.")

    monkeypatch.setattr(cg, "answer", no)
    assert _answer(run, t, q, "One")[0] == 0
    [(t2, q2)] = _asked(proj)
    assert t2["id"] == t["id"] and q2["id"] != q["id"]
    assert any("was not sent to Finance" in h["text"] for h in t2["history"])
    assert (
        "The relay said no" in q2["text"]
        and "The relay said no" in cg.view(proj)["joined"][0]["asks"]["note"]
    )
    monkeypatch.setattr(cg, "answer", real)
    assert _answer(run, t2, q2, "Two")[0] == 0
    assert [a["body"]["answer"] for a in sent(rel, type="answer")] == ["Two"]


def test_two_questions_of_one_group_share_a_ticket(proj, run, rel, member, no_start):  # noqa: F811
    inbox(run, rel, _question(), _question("And the colours?", "gq2", "q2"))
    (t, q), (t2, q2) = _asked(proj)
    assert t["id"] == t2["id"]
    _answer(run, t, q, "One")
    assert tickets.load(proj, t["id"])["status"] != "done" and len(_asked(proj)) == 1
    _answer(run, t, q2, "Two")
    assert tickets.load(proj, t["id"])["status"] == "done"
    assert {a["reply_to"] for a in sent(rel, type="answer")} == {mid("gq"), mid("gq2")}


def test_it_stops_waiting_when_the_group_is_over_or_the_command_answered(proj, run, rel, member, no_start):  # noqa: F811
    inbox(run, rel, _question())
    [(t, _)] = _asked(proj)
    assert run("relay", "group", "answer", mid("gq"), "By command", "--by", ME)[0] == 0
    assert _asked(proj) == [] and tickets.load(proj, t["id"])["status"] == "done"

    inbox(run, rel, _question("And the colours?", "gq2", "q2"))
    [(t2, _)] = _asked(proj)
    assert t2["id"] != t["id"], "a finished ticket is not opened again"
    closed = {"text": "Closed", "group_event": {"kind": "closed"}}
    inbox(run, rel, from_host("text", closed, seq=1, id=mid("closed")))
    run("relay", "inbox")
    assert _asked(proj) == [] and tickets.load(proj, t2["id"])["status"] == "done"


def test_the_one_who_asks_is_not_asked_himself(proj, run, rel, host, no_start):  # noqa: F811
    code, out, err = run("ask", host, ASKED, "--for-workspace", BANK, "--json", "--by", ME)
    assert code == 0, err
    assert json.loads(out)["asked_of"] == {"ws": BANK, "name": "Bank"}
    t = tickets.load(proj, host)
    assert needs.core_rows(proj) == [] and counts.needs_you([t])["count"] == 0 and review.stack(proj) == []
    assert not sent(rel, to="phones", type="question")
    assert run("relay", "group", "ask", host, BANK, "q1")[0] == 0
    # a question of the workspace's own still waits for its person
    assert run("ask", host, "Pay it now?", "--option", "Yes", "--option", "No", "--by", ME)[0] == 0
    assert [r["answer"]["question"] for r in needs.core_rows(proj)] == ["q2"]


def test_a_helper_cannot_hide_its_question_that_way(proj, run, rel, host):  # noqa: F811
    code, _, err = run("ask", host, ASKED, "--for-workspace", BANK, "--by", "agent:claude")
    assert code != 0 and "Only a person" in err and tickets.load(proj, host)["questions"] == []
