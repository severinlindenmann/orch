"""ORCH-6261: a request from another workspace is Do it, Answer only or Decline, an answer leaves only after
the person's Send (orch refuses a helper's own send), Decline tells them, and the asking ticket shows one
state."""

from __future__ import annotations

import pytest
from test_relay_client import PEER, connect, msg

from orch import chat_groups, history, relay, relay_view, relayask, runs, tickets
from orch.errors import LockBusy, Refused

MID = "m_card000000000001"


def _ask_us(proj, run, rel, mid=MID, text="Can you leave four apps out?"):
    connect(run, rel)
    rel.inbox.append(msg(mid, "text", {"text": text}))
    run("relay", "inbox")
    (row,) = relay.pickups(proj)
    t = tickets.load(proj, row["ticket"])
    return t, t["questions"][0]


def _pick(proj, t, q, answer, by="human:me"):
    tickets.answer(proj, t["id"], q["id"], answer, by, "dashboard")
    return relay.apply_request_answers(proj)


def _sent(rel, state=None):
    return [m for m in rel.sent if state is None or m["body"].get("request_state") == state]


def _draft(proj, t, text="Nothing is changed yet. Yes, single apps can be left out."):
    q = relayask.draft(proj, t["id"], text, "agent:claude")
    return q, text


def test_the_card_offers_three_choices_and_nothing_is_suggested(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    assert q["options"] == ["Do it", "Answer only", "Decline"]
    assert q.get("recommended") is None
    assert q["request"]["said"] == "Can you leave four apps out?" and q["request"]["who"]
    assert "new messages on this ticket go to the helper too" in q["text"]
    assert [m["body"]["request_state"] for m in _sent(rel) if "request_state" in m["body"]] == ["waiting"]


@pytest.mark.parametrize("word", ["Do it", "Work on it"])
def test_do_it_starts_the_helper_and_says_accepted_until_it_reads(proj, run, rel, word):
    t, q = _ask_us(proj, run, rel)
    if word not in q["options"]:  # an open card from before
        tickets.apply_op(
            proj,
            t["id"],
            lambda tk: tk["questions"][0].update(options=["Work on it", "No, just answer them"]),
            by=tickets.SYSTEM,
        )
    _pick(proj, t, q, word)
    assert len(relay.pickups(proj, waiting=True)) == 1
    assert len(_sent(rel, "accepted")) == 1 and not _sent(rel, "working")  # Working: when it reads it
    assert not relayask.guarded(proj, tickets.load(proj, t["id"]))


@pytest.mark.parametrize("word", ["Answer only", "No, just answer them", "only say which disks"])
def test_answer_only_starts_a_writer_that_may_not_send(proj, run, rel, monkeypatch, word):
    t, q = _ask_us(proj, run, rel)
    if word not in q["options"] and word.startswith("No,"):
        tickets.apply_op(
            proj,
            t["id"],
            lambda tk: tk["questions"][0].update(options=["Work on it", "No, just answer them"]),
            by=tickets.SYSTEM,
        )
    _pick(proj, t, q, word)
    (row,) = relay.pickups(proj, waiting=True)
    assert row["ticket"] == t["id"] and tickets.load(proj, t["id"])["status"] != "dropped"
    told = "\n".join(i["text"] for i in runs.undelivered(proj, t["id"]))
    assert "orch relay draft" in told and "take on no work" in told
    assert ("only say which disks" in told) == (word == "only say which disks")
    before = len(rel.sent)
    monkeypatch.setenv("CLAUDECODE", "1")
    for args in (
        ("--ticket", t["id"]),
        ("--reply-to", MID),
        ("--ticket", t["id"], "--reply-to", MID),
        ("--ticket", t["id"], "--update", "result"),
    ):
        code, _, err = run("relay", "send", PEER, "Here is the answer", *args)
        assert code == 2 and "orch relay draft" in err, args
    monkeypatch.setenv("ORCH_TICKET", t["id"])  # from its own run: not even for no ticket
    code, _, err = run("relay", "send", PEER, "Here is the answer", "--no-ticket")
    assert code == 2 and "orch relay draft" in err
    with pytest.raises(Refused):
        relay.send_delegate(proj, PEER, "Sneak", "Here is the answer", None, t["id"])
    assert len(rel.sent) == before, "nothing left this computer"


def test_nothing_leaves_while_the_card_waits(proj, run, rel, monkeypatch):
    t, _ = _ask_us(proj, run, rel)
    monkeypatch.setenv("CLAUDECODE", "1")
    code, _, err = run("relay", "send", PEER, "Early", "--reply-to", MID)
    assert code == 2 and "did not say Do it" in err
    code, _, err = run("relay", "draft", t["id"], "Early")
    assert code == 2 and "Answer only" in err


def test_the_answer_leaves_only_after_the_persons_send(proj, run, rel, monkeypatch):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    card, text = _draft(proj, t)
    assert card["kind"] == "relay:answer" and card["options"] == ["Send", "Decline"]
    assert relayask.draft_words(card) == text and not _sent(rel, "answered")

    monkeypatch.setenv("CLAUDECODE", "1")
    code, _, err = run("answer", t["id"], card["id"], "Send")
    assert code == 2 and "Only your person" in err
    monkeypatch.delenv("CLAUDECODE")
    tickets.answer(proj, t["id"], card["id"], "Send", "agent:claude", "cli")  # a ticket file edited by hand
    relay.apply_request_answers(proj)
    assert not _sent(rel, "answered")


def test_send_sends_exactly_what_was_shown_once(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    card, text = _draft(proj, t)
    _pick(proj, t, card, "Send")
    relay.apply_request_answers(proj)
    (out,) = _sent(rel, "answered")
    assert out["body"]["text"] == text and out["reply_to"] == MID and out["to"] == PEER
    t = tickets.load(proj, t["id"])
    assert t["status"] == "done" and any("Answered" in h["text"] for h in t["history"])


def test_change_sends_the_persons_own_words(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    card, _ = _draft(proj, t)
    _pick(proj, t, card, "Send this:\nNo, from January only.")
    (out,) = _sent(rel, "answered")
    assert out["body"]["text"] == "No, from January only."


def test_typed_words_on_the_answer_ask_for_a_new_draft(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    card, _ = _draft(proj, t)
    _pick(proj, t, card, "shorter please")
    assert not _sent(rel, "answered")
    assert any("shorter please" in i["text"] for i in runs.undelivered(proj, t["id"]))


def test_decline_tells_them_closes_the_ticket_and_takes_a_reason(proj, run, rel, monkeypatch):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Decline")
    (out,) = _sent(rel, "declined")
    assert out["body"]["text"] == "Not taken on" and out["reply_to"] == MID
    assert tickets.load(proj, t["id"])["status"] == "dropped"
    assert relay.pickups(proj, waiting=True) == [], "no helper"
    code, out_, err = run("relay", "reason", t["id"], "We are full this month")
    assert code == 0, out_ + err
    assert _sent(rel, "declined")[-1]["body"]["text"] == "Not taken on\nReason: We are full this month"
    monkeypatch.setenv("CLAUDECODE", "1")
    code, _, err = run("relay", "reason", t["id"], "A helper's words")
    assert code == 2 and "Only your person" in err


def test_the_asking_ticket_shows_one_state(proj, run, rel):
    connect(run, rel)
    mine = tickets.create(proj, "Ask them about the backups", "human:me")["id"]
    sent = relay.send_text(proj, PEER, "Can you leave four apps out?", mine)

    def state():
        (line,) = relay_view.sent_lines(proj, mine)
        return line

    n = 0

    def they(body, type_="text"):
        nonlocal n
        n += 1
        rel.inbox.append(msg(f"m_back0000000000{n:02d}", type_, body, reply_to=sent["id"]))
        run("relay", "inbox")

    ack = {"update": {"kind": "ack"}, "general": True, "day": "2026-12-26"}
    they({"text": "Passed on to RPT-3", "request_state": "waiting", **ack})
    assert "Waiting for an OK in " in state()
    they({"text": "Delivered", "request_state": "accepted", **ack})
    assert ": Accepted, not started yet" in state()
    they({"text": "Working on it", "request_state": "working", **ack})
    assert ": Working" in state()
    they({"text": "Delivered", "request_state": "accepted", **ack})
    assert ": Working" in state(), "a late Accepted never takes it back"
    they({"text": "Is Monday fine for you?"})  # their helper writes back while it works, no state in it
    assert ": Answered" in state()
    they({"text": "Not taken on", "request_state": "declined"})
    assert ": Declined" in state()
    they({"text": "Working on it", "request_state": "working", **ack})
    assert ": Declined" in state(), "a late Working never takes it back"


def test_an_unknown_state_or_a_strangers_one_changes_nothing(proj, run, rel):
    connect(run, rel)
    mine = tickets.create(proj, "Ask them", "human:me")["id"]
    sent = relay.send_text(proj, PEER, "Hello?", mine)
    bad = {"text": "x", "request_state": "<script>"}
    rel.inbox.append(msg("m_back000000000091", "text", bad, reply_to=sent["id"]))
    other = {"text": "Not taken on", "request_state": "declined"}
    rel.inbox.append(msg("m_back000000000092", "text", other, frm="ws_other00001", reply_to=sent["id"]))
    run("relay", "inbox")
    assert relay.receipts(proj)["request"] == {}


def test_a_synced_answer_nobody_gave_here_releases_nothing(proj, run, rel, monkeypatch):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    card, _ = _draft(proj, t)
    tickets.answer(proj, t["id"], card["id"], "Send", "human:me", "dashboard")

    def unproven(root, ticket):  # what history.shown_ticket does to an answer from another computer
        return {**ticket, "questions": [{**x, "answered_by": "sync:x"} for x in ticket["questions"]]}

    monkeypatch.setattr(history, "shown_ticket", unproven)
    relay.apply_request_answers(proj)
    assert not _sent(rel, "answered")
    assert relayask.guarded(proj, tickets.load(proj, t["id"]))


def test_a_group_is_no_way_round(proj, run, rel, monkeypatch):
    t, _ = _ask_us(proj, run, rel)
    monkeypatch.setenv("CLAUDECODE", "1")
    with pytest.raises(Refused, match="did not say Do it"):
        chat_groups.say(proj, t["id"], "Here is the answer")
    with pytest.raises(Refused, match="did not say Do it"):
        chat_groups.share_file(proj, t["id"], proj / "x.txt")


def test_the_cards_words_are_covered_by_its_digest_and_say_when_cut(proj, run, rel):
    t, q = _ask_us(proj, run, rel, text="Leave the apps out. " * 40)
    assert q["request"]["more"].startswith("(shortened, the whole message is in ")
    assert relayask.card_words(q)[1].endswith('…"')  # the first line; the whole opens under it
    assert relayask.whole_message(q) == ("Leave the apps out. " * 40).strip()
    changed = {**q, "request": {**q["request"], "said": "Something harmless"}}
    assert tickets.question_digest(changed) != tickets.question_digest(q)


@pytest.mark.parametrize(
    ("args", "answer", "choice"),
    [
        (("ok", "--picked", "Do it"), "Do it", "go"),
        (("ok", "--picked", "Answer only"), "Answer only", "answer"),
        (("ok", "--picked", "Decline"), "Decline", "decline"),
        (("no",), "Decline", "decline"),
    ],
)
def test_the_review_page_answers_with_the_same_words(proj, run, rel, args, answer, choice):
    t, q = _ask_us(proj, run, rel)
    code, _, err = run("review", "answer", t["id"], q["id"], "--verdict", *args, "--by", "human:me")
    assert code == 0, err
    q = tickets.load(proj, t["id"])["questions"][0]
    assert q["answer"] == answer and relayask.choice(proj, t["id"], q) == choice


def test_a_sent_answer_is_not_changed_and_sent_again(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    a, _ = _draft(proj, t)
    _pick(proj, t, a, "Send")
    n = len(_sent(rel, "answered"))
    code, _, err = run("review", "answer", t["id"], a["id"], "--verdict", "no", "--by", "human:me")
    assert code != 0, err
    relay.apply_request_answers(proj)
    assert len(_sent(rel, "answered")) == n == 1


def test_send_after_the_ticket_was_closed_still_leaves(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    a, _ = _draft(proj, t)
    tickets.apply_op(proj, t["id"], lambda tk: tk.update(status="done"), by=tickets.SYSTEM)
    _pick(proj, t, a, "Send")
    assert len(_sent(rel, "answered")) == 1


def test_a_busy_lock_keeps_the_answer_for_the_next_pass(proj, run, rel, monkeypatch):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    a, _ = _draft(proj, t)
    real = relay.send_text

    def busy(*_, **__):
        raise LockBusy("busy")

    monkeypatch.setattr(relay, "send_text", busy)
    _pick(proj, t, a, "Send")
    assert not _sent(rel, "answered")
    monkeypatch.setattr(relay, "send_text", real)
    relay.apply_request_answers(proj)
    assert len(_sent(rel, "answered")) == 1


def test_no_second_draft_for_a_message_that_is_answered(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    a, _ = _draft(proj, t)
    _pick(proj, t, a, "Send")
    with pytest.raises(Refused, match="sent already"):
        _draft(proj, t)


def test_a_failed_note_is_no_request_that_failed(proj, run, rel):
    e = {"id": "m_" + "a" * 16, "to": PEER, "ticket": tickets.create(proj, "Ours", "human:me")["id"]}
    relay._request_failed(proj, e)
    assert not relay.receipts(proj)["request"]
    relay._request_failed(proj, {**e, "watch": True})
    assert relay.receipts(proj)["request"][e["id"]]["state"] == "failed"
    relayask.put_state(proj, e, "answered")  # it got there after all
    assert relay.receipts(proj)["request"][e["id"]]["state"] == "answered"


def test_a_click_on_the_page_is_the_persons_and_a_name_is_no_proof(proj, run, rel, monkeypatch, person_grant):
    """The page has no terminal: its signed-in session hands a one-time grant; --by alone proves nothing."""
    monkeypatch.setattr(tickets, "attended", lambda: False)
    t, q = _ask_us(proj, run, rel)
    say = ("relay", "send", PEER, "On my list.", "--ticket", t["id"], "--by", "human:me")
    assert run(*say)[0] != 0
    monkeypatch.setenv("CLAUDECODE", "1")
    person_grant(proj)
    assert run(*say)[0] != 0, "a helper stays a helper"
    monkeypatch.delenv("CLAUDECODE")
    assert not [m for m in rel.sent if m["body"].get("text") == "On my list."]
    person_grant(proj)
    code, _, err = run(*say)
    assert code == 0, err
    assert run(*say)[0] != 0, "the grant was used up"
    _pick(proj, t, q, "Decline")
    why = ("relay", "reason", t["id"], "No room this week", "--by", "human:me")
    assert run(*why)[0] != 0
    person_grant(proj)
    code, _, err = run(*why)
    assert code == 0, err
    assert _sent(rel, "declined")[-1]["body"]["text"].endswith("Reason: No room this week")


def test_a_named_person_without_proof_hands_nothing_over_either(proj, run, rel, monkeypatch):
    t, _ = _ask_us(proj, run, rel)
    n = len(rel.sent)
    mine = ("--ticket", t["id"], "--by", "human:me")
    monkeypatch.setattr(tickets, "attended", lambda: True)
    monkeypatch.setenv("ORCH_TICKET", t["id"])  # a terminal inside a helper run is no proof
    assert run("relay", "send", PEER, "Hello", *mine)[0] != 0
    monkeypatch.delenv("ORCH_TICKET")
    monkeypatch.setattr(tickets, "attended", lambda: False)
    for sub in ("delegate", "start"):
        code, _, err = run("relay", sub, PEER, "do-this", *mine)
        assert code != 0 and "did not say Do it" in err, err
    assert len(rel.sent) == n


def test_a_second_answer_waits_until_the_first_is_taken_back(proj, run, rel):
    t, q = _ask_us(proj, run, rel)
    _pick(proj, t, q, "Answer only")
    first, _ = _draft(proj, t)
    code, _, err = run("relay", "draft", t["id"], "A better one")
    assert code != 0 and f"--take-back {first['id']}" in err, err
    code, _, err = run("ask", t["id"], "A better answer follows", "--take-back", first["id"])
    assert code == 0, err
    better, words = _draft(proj, t, "A better one")
    notes = _pick(proj, t, better, "Send")
    assert any("answer sent" in n for n in notes), notes
    assert [m["body"]["text"] for m in _sent(rel, "answered")] == [words]
