"""Phones and the person the relay gives them (ORCH-1161, ORCH-6954). Every phone path: phones without a
right, cut and unpaired ones are refused before anything is written; a phone's person is the actor; queued
work is checked again when it would start."""

import json

import pytest
from test_relay_client import connect, msg

from orch import people, relay, runs, tickets

LEA, MAX, NEW = "ph_lea00000001", "ph_max00000001", "ph_new00000001"


def _phone(pid, name, person, right, **more):
    who = {"id": "rp_" + person.lower().ljust(13, "0"), "name": person, "right": right}
    return {"id": pid, "name": name, "online": True, "last_seen": None, "person": who, **more}


@pytest.fixture
def team(proj, run, rel):
    """Relay connected with three paired phones it names: Lea (member), Max (owner) and Noa, who has no right
    on this workspace."""
    rel.snapshot["workspaces"]["phones"] = [
        _phone(LEA, "Lea phone", "Lea", "member"),
        _phone(MAX, "Max phone", "Max", "owner"),
        _phone(NEW, "Pixel", "Noa", None),
    ]
    connect(run, rel)
    return {"lea": "relay.rp_lea0000000000", "max": "relay.rp_max0000000000"}


def _text(rel, run, mid, frm, text="Please book the table"):
    rel.inbox.append(msg(mid, "text", {"text": text}, frm=frm))
    return run("relay", "inbox")[1]


def _made_by(proj, mid):
    return relay._ticket_by_message(proj, mid)


def test_an_older_relay_that_names_nobody_changes_nothing(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [{"id": NEW, "name": "Pixel", "online": True, "last_seen": None}]
    connect(run, rel)
    _text(rel, run, "m_off0000000000001", NEW)
    assert _made_by(proj, "m_off0000000000001") is not None
    assert people.who_sent(proj, NEW, "answer") is None


def test_text_from_a_phone_without_a_right_is_refused(proj, run, rel, team):
    _text(rel, run, "m_new0000000000001", NEW)
    assert _made_by(proj, "m_new0000000000001") is None
    assert "no access" in people.refused(proj)[-1]["why"]
    assert "Please book" not in json.dumps(people.refused(proj))  # no message content kept


def test_a_refused_text_is_answered_with_the_reason(proj, run, rel, team):
    """ORCH-6737: never dropped in silence: one reply to the sender's text, a New ticket or a ticket text."""
    _text(rel, run, "m_new0000000000001", NEW)
    _text(rel, run, "m_new0000000000001", NEW)  # the same message again: still one reply
    replies = [m for m in rel.sent if m.get("reply_to") == "m_new0000000000001"]
    assert len(replies) == 1, rel.sent
    body = replies[0]["body"]
    assert body["general"] is True and "update" not in body
    assert body["text"].startswith("The workspace did not accept it: ") and "no access" in body["text"]
    assert "Pixel" in body["text"]  # which device: every paired one reads the reply
    assert "Please book" not in json.dumps(replies[0])


@pytest.mark.parametrize("action", ["move", "find"])
def test_a_silent_action_of_a_refused_phone_gets_no_reply(proj, run, rel, team, action):
    rel.inbox.append(msg("m_mov0000000000001", "text", {"general": True, action: {}}, frm=NEW))
    run("relay", "inbox")
    assert not [m for m in rel.sent if m.get("reply_to") == "m_mov0000000000001"]


def test_text_from_a_phone_records_person_and_device(proj, run, rel, team):
    _text(rel, run, "m_lea0000000000001", LEA)
    tid = _made_by(proj, "m_lea0000000000001")
    assert tid is not None
    lines = [h for h in tickets.load(proj, tid)["history"] if h.get("via") == "phone"]
    assert lines and all(h["person"] == team["lea"] and h["device"] == LEA for h in lines)


def test_a_cut_phone_is_refused(proj, run, rel, team):
    people.cut(proj, LEA)
    _text(rel, run, "m_cut0000000000001", LEA)
    assert _made_by(proj, "m_cut0000000000001") is None
    assert "cut off" in people.refused(proj)[-1]["why"]


def test_phone_no_longer_paired_is_refused(proj, run, rel, team):
    rel.snapshot["workspaces"]["phones"] = [p for p in rel.snapshot["workspaces"]["phones"] if p["id"] != LEA]
    run("relay", "refresh")
    _text(rel, run, "m_unp0000000000001", LEA)
    assert _made_by(proj, "m_unp0000000000001") is None
    assert "not paired" in people.refused(proj)[-1]["why"]


def test_damaged_list_lets_no_phone_in(proj, run, rel, team):
    people.cut(proj, LEA)
    people.path(proj).write_text("{", encoding="utf-8")
    _text(rel, run, "m_brk0000000000001", MAX)
    assert _made_by(proj, "m_brk0000000000001") is None
    assert "damaged" in people.refused(proj)[-1]["why"]


def _ask_phone(run, new_ticket, rel):
    tid = new_ticket()
    run("ask", tid, "Which day?", "--option", "Tue", "--option", "Thu", "--phone")
    return tid, next(m["id"] for m in reversed(rel.sent) if m.get("type") == "question")


def _answer(rel, run, mid, frm, tid, qmid, word="Tue", by="human:pr_aaaaaaaaaa"):
    body = {"question_id": "q1", "answer": word, "answered_by": by}
    rel.inbox.append(msg(mid, "answer", body, frm=frm, ticket=tid, reply_to=qmid))
    return run("relay", "inbox")[1]


def test_answer_needs_a_right_and_records_the_person(proj, run, rel, team, new_ticket):
    tid, qmid = _ask_phone(run, new_ticket, rel)
    _answer(rel, run, "m_ans0000000000001", NEW, tid, qmid)  # Noa has no right here
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] is None  # refused before anything was written: the question stays open
    assert "no access" in people.refused(proj)[-1]["why"]
    # Max may; the answer's own answered_by (someone else) is ignored: the phone's person counts
    _answer(rel, run, "m_ans0000000000002", MAX, tid, qmid, by="human:" + team["lea"])
    q = tickets.load(proj, tid)["questions"][0]
    assert (q["answer"], q["answered_by"], q["via"]) == ("Tue", "human:" + team["max"], "phone")


def test_only_an_owner_allows_another_workspace(proj, team, monkeypatch):
    asked = {"ticket": "t_x", "question_id": "q1"}
    allow_q = {"questions": [{"id": "q1", "kind": "relay:allow"}]}
    monkeypatch.setattr(tickets, "load", lambda root, tid: allow_q)
    assert relay._phone_action(proj, asked) == "allow"
    monkeypatch.setattr(tickets, "load", lambda root, tid: {"questions": [{"id": "q1", "kind": "card"}]})
    monkeypatch.setattr(relay.review, "merge_url", lambda q: "https://github.com/acme/app/pull/1")
    assert relay._phone_action(proj, asked) == "merge"
    assert people.who_sent(proj, LEA, "merge") == (team["lea"], LEA)
    with pytest.raises(people.PhoneRefused, match="only an owner"):
        people.who_sent(proj, LEA, "allow")
    assert people.who_sent(proj, MAX, "allow") == (team["max"], MAX)


def _right(rel, run, phone, right):
    """The relay admin changes what this phone's person may do here."""
    next(p for p in rel.snapshot["workspaces"]["phones"] if p["id"] == phone)["person"]["right"] = right
    run("relay", "refresh")


def test_queued_phone_text_starts_a_helper_only_with_a_right(proj, run, rel, team, new_ticket):
    tid = new_ticket()
    runs.pending_add(proj, tid, "agent:relay from " + NEW, "message", "hello", "phone", phone=NEW)
    assert runs.human_waiting(proj, tid) == []  # no right: kept, but nothing starts it
    _right(rel, run, NEW, "member")
    assert [i["phone"] for i in runs.human_waiting(proj, tid)] == [NEW]  # checked when it would start
    people.cut(proj, NEW)
    assert runs.human_waiting(proj, tid) == []  # a cut phone's queued work never starts


def test_phone_ticket_run_waits_for_a_right(proj, run, rel, team):
    _text(rel, run, "m_tik0000000000001", LEA)
    tid = _made_by(proj, "m_tik0000000000001")
    assert people.ticket_may_start(proj, tid) == (True, None)
    _right(rel, run, LEA, None)
    ok, why = people.ticket_may_start(proj, tid)
    assert not ok and "no access" in why
    code, out, _ = run("people", "may-start", tid, "--json")
    assert code == 0 and json.loads(out)["ok"] is False


def test_cut_and_let_in_from_cli_and_helpers_refused(proj, run, team, monkeypatch):
    assert run("people", "cut", MAX)[0] == 0
    with pytest.raises(people.PhoneRefused, match="cut off"):
        people.who_sent(proj, MAX, "text")
    code, out, err = run("people", "cut", MAX)
    assert code == 2 and "already" in out + err
    assert run("people", "let-in", MAX)[0] == 0
    assert people.who_sent(proj, MAX, "text") == (team["max"], MAX)
    code, out, err = run("people", "let-in", MAX)
    assert code == 2 and "not cut off" in out + err
    monkeypatch.setenv("ORCH_AGENT", "claude")
    for change in (people.cut, people.let_in):
        with pytest.raises(people.Refused, match="Only the owner"):
            change(proj, MAX)


def test_letting_in_again_does_not_revive_queued_work_of_a_cut_phone(proj, team, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(tickets, "now", lambda: "2098-01-01T00:00:00Z")
    runs.pending_add(proj, tid, "agent:relay from " + LEA, "message", "hello", "phone", phone=LEA)
    people.cut(proj, LEA)
    assert runs.human_waiting(proj, tid) == []
    monkeypatch.setattr(people, "now", lambda: "2098-01-01T00:00:01Z")
    people.let_in(proj, LEA)  # the phone was found
    assert runs.human_waiting(proj, tid) == []  # what it queued before never starts
    monkeypatch.setattr(tickets, "now", lambda: "2099-01-01T00:00:00Z")  # a later message
    runs.pending_add(proj, tid, "agent:relay from " + LEA, "message", "again", "phone", phone=LEA)
    assert [i["text"] for i in runs.human_waiting(proj, tid)] == ["again"]


# ---- outside review (Codex) of the enforcement: each gap it found, closed


def test_every_start_checks_the_phone_at_the_moment_of_starting(proj, run, rel, team):
    """runs.start is the one place every start goes through: also a start that waited for a slot (by orch
    itself) for a ticket a phone text made."""
    _text(rel, run, "m_slt0000000000001", LEA)
    phone_tid = _made_by(proj, "m_slt0000000000001")
    _right(rel, run, LEA, None)
    assert people.start_allowed(proj, phone_tid, "agent:automation")[0] is False
    assert people.start_allowed(proj, phone_tid, "human:lume") == (True, None)  # the person at this computer
    with pytest.raises(people.Refused, match="no access"):
        runs.start(proj, phone_tid, "agent:automation")


def test_queued_work_of_a_phone_no_longer_paired_never_starts(proj, run, rel, team, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(tickets, "now", lambda: "2099-01-01T00:00:00Z")
    runs.pending_add(proj, tid, "agent:relay from " + LEA, "message", "hello", "phone", phone=LEA)
    assert len(runs.human_waiting(proj, tid)) == 1
    rel.snapshot["workspaces"]["phones"] = [p for p in rel.snapshot["workspaces"]["phones"] if p["id"] != LEA]
    run("relay", "refresh")
    assert runs.human_waiting(proj, tid) == []


def test_letting_a_phone_in_again_never_revives_tickets_it_made_before(proj, run, rel, team):
    _text(rel, run, "m_old0000000000001", LEA)
    tid = _made_by(proj, "m_old0000000000001")
    people.cut(proj, LEA)
    people.let_in(proj, LEA)
    ok, why = people.ticket_may_start(proj, tid)
    assert not ok and "before it was let in again" in why


def test_an_allow_answered_by_a_phone_is_void_once_that_phone_is_cut(proj, team):
    by = "human:" + team["max"]
    people.remember_answer(proj, "t_aaaaaa", "q1", MAX)
    assert people.answer_still_ok(proj, "t_aaaaaa", "q1", by, "decide", "start", via="phone")
    people.cut(proj, MAX)
    assert not people.answer_still_ok(proj, "t_aaaaaa", "q1", by, "decide", "start", via="phone")


def test_a_refused_answer_sends_the_question_to_the_phones_again(proj, run, rel, team, new_ticket):
    """The real relay keeps only the first answer to a question message: after a refused one, the open
    question goes out again so a phone that may can still answer."""
    tid, qmid = _ask_phone(run, new_ticket, rel)
    before = sum(1 for m in rel.sent if m.get("type") == "question")
    _answer(rel, run, "m_ans0000000000009", NEW, tid, qmid)
    assert sum(1 for m in rel.sent if m.get("type") == "question") == before + 1
    new_qmid = next(m["id"] for m in reversed(rel.sent) if m.get("type") == "question")
    _answer(rel, run, "m_ans0000000000010", MAX, tid, new_qmid)
    assert tickets.load(proj, tid)["questions"][0]["answered_by"] == "human:" + team["max"]


def _questions(rel):
    return [m for m in rel.sent if m.get("type") == "question"]


def test_a_refused_card_swipe_sends_the_card_to_the_phones_again(proj, run, rel, team, new_ticket):
    """#2285: a phone without a right that swipes a card first must not use up the card on the phones."""
    from test_phone_cards import add_card, img_card, png

    from orch import phone_view

    tid = new_ticket()
    q = add_card(proj, tid, img_card("invoice.png"), {"invoice.png": png()})
    assert phone_view.sync_cards(proj) == [f"{tid}:{q['id']}"]
    first = _questions(rel)[-1]
    assert first["body"].get("card")
    ok = {"verdict": "ok", "digest": first["body"]["digest"]}
    body = {"question_id": q["id"], "answer": "Looks good", "verdict": ok, "answered_by": "human:x"}
    rel.inbox.append(msg("m_card000000000001", "answer", body, frm=NEW, ticket=tid, reply_to=first["id"]))
    run("relay", "inbox")
    again = _questions(rel)[-1]
    assert again["id"] != first["id"] and again["body"]["question_id"] == q["id"]
    assert again["body"].get("card") == first["body"]["card"]  # the card itself, not a bare question
    assert phone_view.sync_cards(proj) == []  # sent once more, not once per pull
    rel.inbox.append(msg("m_card000000000002", "answer", body, frm=MAX, ticket=tid, reply_to=again["id"]))
    run("relay", "inbox")
    assert tickets.load(proj, tid)["questions"][0]["answer"] is not None


def test_a_refused_review_answer_opens_the_next_round_on_the_phones(proj, run, rel, team, new_ticket):
    from orch import phone_view

    tid = new_ticket()
    tickets.set_status(proj, tid, "review", "human:t")
    assert phone_view.sync_reviews(proj) == [tid]
    first = _questions(rel)[-1]
    body = {"question_id": "review-1", "answer": "accept", "answered_by": "human:x"}
    rel.inbox.append(msg("m_rev0000000000001", "answer", body, frm=NEW, ticket=tid, reply_to=first["id"]))
    run("relay", "inbox")
    again = _questions(rel)[-1]
    assert again["id"] != first["id"] and again["body"]["question_id"] == "review-2"
    assert tickets.load(proj, tid)["status"] == "review"
    body["question_id"] = "review-2"
    rel.inbox.append(msg("m_rev0000000000002", "answer", body, frm=MAX, ticket=tid, reply_to=again["id"]))
    run("relay", "inbox")
    assert tickets.load(proj, tid)["status"] == "done"


# ---- second outside look (Codex) at the fixes


def test_a_slot_start_after_a_phone_answer_keeps_that_phone(proj, team, new_ticket, monkeypatch):
    from orch import runs_live

    tid = new_ticket()
    monkeypatch.setattr(tickets, "now", lambda: "2099-01-01T00:00:00Z")
    with people.acting((team["max"], MAX)):
        runs_live._queue_for_slot(proj, tid, "human:" + team["max"], "start please")
    slot = next(i for i in runs.undelivered(proj, tid) if i.get("via") == "slots")
    assert slot["phone"] == MAX
    assert people.phone_may_start(proj, MAX, slot["at"])
    people.cut(proj, MAX)
    assert not people.phone_may_start(proj, MAX, slot["at"])  # start_waiting skips it


def test_answer_records_are_never_dropped_and_an_unknown_phone_answer_is_refused(proj, team):
    by = "human:" + team["max"]
    people.remember_answer(proj, "t_first", "q1", MAX)
    people.cut(proj, MAX)
    for i in range(210):
        people.remember_answer(proj, f"t_{i}", "q1", LEA)
    assert not people.answer_still_ok(proj, "t_first", "q1", by, "decide", "start", via="phone")
    assert not people.answer_still_ok(proj, "t_none", "q1", by, "decide", "start", via="phone")
    assert people.answer_still_ok(proj, "t_none", "q1", by, "decide", "start", via="dashboard")


def test_a_phone_answer_queued_for_a_helper_keeps_its_phone(proj, team, new_ticket, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(tickets, "now", lambda: "2099-01-01T00:00:00Z")
    with people.acting((team["max"], MAX)):
        runs.pending_add(proj, tid, "human:" + team["max"], "answer", "Tue", "phone")
    assert [i["phone"] for i in runs.human_waiting(proj, tid)] == [MAX]
    people.cut(proj, MAX)
    assert runs.human_waiting(proj, tid) == []  # the cut phone's answer starts nothing


# ------------------------------------------------------------------ browsers (ORCH-1197)
# A browser signs in on the relay's own page with an invitation the admin made on the relay admin page.
# The relay gives it a device id like a phone's and says `kind: browser`; on the workspace it is cut,
# checked and shown exactly like a phone, only named a browser.

BRO = "ph_bro00000001"


@pytest.fixture
def browser(proj, run, rel, team):
    """Max also has a browser."""
    rel.snapshot["workspaces"]["phones"].append(_phone(BRO, "Max laptop", "Max", "owner", kind="browser"))
    run("relay", "refresh")
    return BRO


def test_a_browser_is_named_a_browser(proj, run, team, browser):
    view = {p["id"]: p for p in people.view(proj)["phones"]}
    assert view[BRO]["kind"] == "browser" and view[BRO]["relay"]["name"] == "Max"
    assert view[MAX]["kind"] == "phone" and view[LEA]["kind"] == "phone"  # no kind (older relay): phone
    assert view[NEW]["no_right"] is True and "relay" not in view[NEW]
    out = run("people", "list")[1]
    assert f"browser Max laptop  [{BRO}]  Max" in out and f"phone Lea phone  [{LEA}]  Lea" in out
    assert f"phone Pixel  [{NEW}]  may do nothing here" in out


def test_a_browser_text_and_answer_show_its_person(proj, run, rel, team, browser, new_ticket):
    _text(rel, run, "m_bro0000000000001", BRO)
    tid = _made_by(proj, "m_bro0000000000001")
    assert tid is not None
    lines = [h for h in tickets.load(proj, tid)["history"] if h.get("via") == "phone"]
    assert lines and all(h["person"] == team["max"] and h["device"] == BRO for h in lines)
    assert people.names(proj)[team["max"]] == "Max"  # the history view shows the line's person by this name
    qtid, qmid = _ask_phone(run, new_ticket, rel)
    _answer(rel, run, "m_bro0000000000002", BRO, qtid, qmid, by="human:" + team["lea"])
    q = tickets.load(proj, qtid)["questions"][0]
    assert (q["answer"], q["answered_by"]) == ("Tue", "human:" + team["max"])


def test_a_browser_is_cut_alone(proj, run, rel, team, browser):
    people.cut(proj, BRO)
    assert people.load(proj)["log"][-1]["what"] == f"Cut browser {BRO}"
    _text(rel, run, "m_bro0000000000003", BRO)
    assert _made_by(proj, "m_bro0000000000003") is None
    assert "cut off" in people.refused(proj)[-1]["why"]
    _text(rel, run, "m_bro0000000000004", MAX)  # Max's phone still works
    assert _made_by(proj, "m_bro0000000000004") is not None


# ---- ORCH-1164: the terminal names the people too (the dashboard already did)


def test_ticket_show_names_the_phone_writer_and_the_answering_person(proj, run, rel, team, new_ticket):
    _text(rel, run, "m_shw0000000000001", LEA)
    tid = _made_by(proj, "m_shw0000000000001")
    run("ask", tid, "Book it?", "--option", "yes", "--option", "no", "--phone")
    qmid = next(m["id"] for m in reversed(rel.sent) if m.get("type") == "question")
    _answer(rel, run, "m_shw0000000000002", MAX, tid, qmid, word="yes")
    out = run("ticket", "show", tid)[1]
    assert "Answered q1: Book it? - yes (Max, on Max phone)" in out
    assert "human:pr_" not in out
    lea_line = next(h for h in tickets.load(proj, tid)["history"] if h.get("person") == team["lea"])
    assert people.line_who(people.names(proj), lea_line["by"], lea_line["person"]) == "Lea"


def test_line_who_keeps_old_actors_and_works_with_the_list_off():
    names = {"pr_aaaaaaaaaa": "Lea"}
    assert people.line_who(names, "human:lume") == "human:lume"
    assert people.line_who(names, "agent:claude") == "agent:claude"
    assert people.line_who(names, "agent:relay from ph_x", "pr_aaaaaaaaaa") == "Lea"
    assert people.line_who(names, "human:pr_bbbbbbbbbb") == "Someone removed"
    assert people.line_who({}, "human:pr_bbbbbbbbbb") == "human:pr_bbbbbbbbbb"  # list off: as written


def test_the_ticket_a_phone_text_made_names_its_person_from_the_first_line(proj, run, rel, team):
    _text(rel, run, "m_fst0000000000001", LEA)
    tid = _made_by(proj, "m_fst0000000000001")
    relay_lines = [h for h in tickets.load(proj, tid)["history"] if h["by"] == "agent:relay from " + LEA]
    assert relay_lines and all(h.get("person") == team["lea"] and h.get("device") == LEA for h in relay_lines)
    # the line names Lea for showing only: whether the ticket may start is still the phone's own check
    people.cut(proj, LEA)
    assert people.ticket_may_start(proj, tid)[0] is False


def test_a_cut_phone_removed_on_the_relay_keeps_its_name_in_settings(proj, run, rel, team):
    people.cut(proj, LEA)
    rel.snapshot["workspaces"]["phones"] = [p for p in rel.snapshot["workspaces"]["phones"] if p["id"] != LEA]
    run("relay", "refresh")
    rows = {r["id"]: r for r in people.phones_view(proj, people.load(proj))}
    assert rows[LEA]["name"] == "Lea phone" and rows[LEA]["paired"] is False and rows[LEA]["cut"] is True
    assert rows[MAX]["name"] == "Max phone"
