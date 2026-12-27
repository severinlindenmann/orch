"""ORCH-5815: another workspace's request ("Work on it") and a single task that needs Allow reach the person's
phones, once. orch makes these questions itself, so `orch ask` never sent them and a person with only a phone
did not learn that another workspace waits."""

from __future__ import annotations

import json

import pytest
from conftest import ensure_keys
from test_relay_client import PEER, connect, msg

from orch import commands, config, notify, phone_view, relay, tickets
from orch.errors import Refused

PHONE = "ph_iphone0001"


@pytest.fixture
def phone(proj, run, rel):
    ensure_keys(proj)
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    connect(run, rel)
    return rel


def _request(rel, mid):
    rel.inbox.append(msg(mid, "text", {"text": "Please check our invoice"}))


def _asked(rel):
    return [m for m in rel.sent if m["type"] == "question"]


def _from_phone(rel, mid, q, answer):
    body = {"question_id": q["body"]["question_id"], "answer": answer, "answered_by": f"human:{PHONE}"}
    rel.inbox.append(msg(mid, "answer", body, frm=PHONE, ticket=q["ticket"], reply_to=q["id"]))


def test_a_new_request_reaches_the_phone_once_and_its_yes_starts_the_helper(proj, run, phone):
    _request(phone, "m_reqs000000005815")
    run("relay", "inbox")
    (q,) = _asked(phone)  # with the pull that brought the request, not the next one
    assert q["to"] == "phones" and "Please check our invoice" in q["body"]["text"]
    card = q["body"]["request_card"]  # ORCH-6261: the phone draws its tiles from this
    assert card["title"].endswith("asks this workspace to do something")
    assert card["said"] == "Please check our invoice" and set(card["notes"]) == set(q["body"]["options"])
    assert q["body"]["options"] == [
        relay.REQUEST_YES,
        relay.REQUEST_ANSWER,
        relay.REQUEST_NO,
    ]
    run("relay", "inbox")
    assert len(_asked(phone)) == 1, "once"
    assert relay.pickups(proj, waiting=True) == []

    _from_phone(phone, "m_answ000000005815", q, relay.REQUEST_YES)
    run("relay", "inbox")
    relay.apply_request_answers(proj)
    (row,) = relay.pickups(proj, waiting=True)
    assert row["ticket"] == q["ticket"], "the helper may start"
    assert len(_asked(phone)) == 1


def test_a_task_that_needs_allow_reaches_the_phone_once(proj, run, phone):
    phone.inbox.append(msg("m_deleg00000005815", "delegate", {"title": "Add rate limit", "text": "x"}))
    run("relay", "inbox")
    run("relay", "inbox")
    (q,) = _asked(phone)
    assert "Add rate limit" in q["body"]["text"] and q["body"]["options"] == ["Do it", "Decline"]
    assert q["body"]["request_card"]["notes"].keys() == {"Do it", "Decline"}  # the same tiles as a request
    _from_phone(phone, "m_answ000000005816", q, "Do it")
    run("relay", "inbox")
    run("relay", "inbox")
    run("relay", "outbox")
    assert [m["body"]["mode"] for m in phone.sent if m["type"] == "allow"] == ["once"]


@pytest.mark.parametrize("why", ["switch off", "quiet hours"])
def test_a_request_waits_while_questions_stay_off_the_phone(proj, run, phone, monkeypatch, why):
    quiet = [why == "quiet hours"]
    monkeypatch.setattr(notify, "in_quiet", lambda root, now=None: quiet[0])
    config.set_notify(proj, "questions", why != "switch off")
    _request(phone, "m_reqs000000005817")
    run("relay", "inbox")
    assert _asked(phone) == []
    quiet[0] = False
    config.set_notify(proj, "questions", True)
    run("relay", "inbox")
    run("relay", "inbox")
    assert len(_asked(phone)) == 1


def test_a_request_answered_on_the_computer_meanwhile_is_not_sent(proj, run, phone):
    config.set_notify(proj, "questions", False)
    _request(phone, "m_reqs000000005818")
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    q = tickets.load(proj, row["ticket"])["questions"][0]
    tickets.answer(proj, row["ticket"], q["id"], relay.REQUEST_YES, "human:me", "dashboard")
    config.set_notify(proj, "questions", True)
    run("relay", "inbox")
    assert _asked(phone) == []


def test_a_refused_request_is_given_up_after_a_few_tries(proj, run, phone, monkeypatch):
    tries = []

    def refuse(*a, **k):
        tries.append(1)
        raise Refused("no")

    monkeypatch.setattr(relay, "send_question", refuse)
    _request(phone, "m_reqs000000005819")
    for _ in range(4):
        run("relay", "inbox")
    assert len(tries) == phone_view.CARD_TRIES


@pytest.mark.parametrize("other", ["command", "group"])
def test_a_task_with_its_own_phone_card_is_not_asked_twice(proj, run, phone, monkeypatch, other):
    """A command in the new format shows its own card on the phone; a group's task is sent by chat_groups."""
    mid = "m_deleg00000005820"
    if other == "command":
        monkeypatch.setattr(commands, "record", lambda root, m: {"id": m["id"]})
    tid = tickets.create(proj, "Theirs", "agent:relay", ext={"relay": {"origin": "workspace"}})["id"]
    inbox = proj / ".orch" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    body = {"group": {"host": PEER, "id": "g_1"}} if other == "group" else {}
    (inbox / f"{mid}.json").write_text(json.dumps({"type": "delegate", "body": body}), encoding="utf-8")
    action = json.dumps({"message": mid, "peer": PEER, "kind": "delegate"})
    tickets.ask(proj, tid, "Allow?", ["Yes", "No"], None, "agent:relay", kind="relay:allow", action=action)
    assert phone_view.sync_requests(proj) == []
    assert _asked(phone) == []


def test_a_refused_answer_sends_the_request_to_the_phones_again(proj, run, phone):
    """#2285 for a request: a refused phone answer used up the relay's one answer to that message."""
    _request(phone, "m_reqs000000005821")
    run("relay", "inbox")
    (q,) = _asked(phone)
    relay._ask_again(proj, {"ticket": q["ticket"], "question_id": q["body"]["question_id"]}, q["id"])
    assert len(_asked(phone)) == 2


@pytest.mark.parametrize("kind", ["request", "allow"])
def test_a_subscriber_never_lets_another_workspaces_work_start(proj, run, phone, kind):
    """A relay subscriber (sub_) may answer a plain phone question; these two only a person answers."""
    if kind == "request":
        _request(phone, "m_reqs000000005822")
    else:
        phone.inbox.append(msg("m_deleg00000005822", "delegate", {"title": "Add rate limit", "text": "x"}))
    run("relay", "inbox")
    (q,) = _asked(phone)
    body = {"question_id": q["body"]["question_id"], "answer": q["body"]["options"][1]}
    ans = msg("m_answ000000005822", "answer", body, frm="sub_nightmon01")
    phone.inbox.append({**ans, "ticket": q["ticket"], "reply_to": q["id"]})
    run("relay", "inbox")
    run("relay", "inbox")
    assert tickets.load(proj, q["ticket"])["questions"][0]["answer"] is None, "still open for the person"
    assert [m for m in phone.sent if m["type"] == "allow"] == [] and relay.pickups(proj, waiting=True) == []
