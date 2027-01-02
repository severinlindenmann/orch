"""ORCH-6954: the relay says whose phone it is, so nothing is tied here and an answer is never asked back for
ever. A relay owner's phone does everything, a member's everything but allow another workspace; a refused
answer goes to the phones again only when another phone may give it."""

import json

import pytest
from test_relay_client import connect, msg

from orch import people, tickets

MINE, OTHER = "ph_mine0000001", "ph_other000001"
ANNA = {"id": "rp_anna000000001", "name": "Anna", "right": "owner"}
BEN = {"id": "rp_ben0000000001", "name": "Ben", "right": "member"}


def _phone(pid, person=None):
    p = {"id": pid, "name": "iPhone", "online": True, "last_seen": None}
    return p if person is None else {**p, "person": person}


@pytest.fixture
def pair(proj, run, rel):
    """Two phones the relay names."""
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE, ANNA), _phone(OTHER, BEN)]
    connect(run, rel)


def _old_file(proj, ties):
    """A people list from before ORCH-6954: Anna owns it, Lea was added; `ties`: {phone: "anna" | "lea"}."""
    ids = {"anna": "pr_annaaaaaaa", "lea": "pr_leaaaaaaaa"}
    at = "2026-12-01T00:00:00Z"
    old = {"rights": ["write"], "added_at": at, "removed_at": None}
    doc = {
        "schema": people.SCHEMA,
        "revision": 7,
        "people": [
            {"id": ids["anna"], "name": "Anna", "owner": True, **old},
            {"id": ids["lea"], "name": "Lea", "owner": False, **old},
        ],
        "devices": [
            {"id": ph, "kind": "phone", "person": ids[who], "tied_at": at, "cut_at": None}
            for ph, who in ties.items()
        ],
        "log": [],
    }
    people.path(proj).parent.mkdir(parents=True, exist_ok=True)
    people.path(proj).write_text(json.dumps(doc), encoding="utf-8")
    return ids


def _ask(run, new_ticket, rel):
    tid = new_ticket()
    run("ask", tid, "Which day?", "--option", "Tue", "--option", "Thu", "--phone")
    return tid, next(m["id"] for m in reversed(rel.sent) if m.get("type") == "question")


def _answer(rel, run, mid, frm, tid, qmid):
    body = {"question_id": "q1", "answer": "Tue", "answered_by": "human:someone"}
    rel.inbox.append(msg(mid, "answer", body, frm=frm, ticket=tid, reply_to=qmid))
    run("relay", "inbox")


def _questions(rel):
    return sum(1 for m in rel.sent if m.get("type") == "question")


def test_a_phone_the_relay_names_answers(proj, run, rel, pair, new_ticket):
    tid, qmid = _ask(run, new_ticket, rel)
    _answer(rel, run, "m_ans0000000000001", MINE, tid, qmid)
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] == "Tue" and q["answered_by"] == "human:relay." + ANNA["id"]
    assert people.names(proj)["relay." + ANNA["id"]] == "Anna"
    assert _questions(rel) == 1


def test_member_may_answer_but_not_allow(proj, run, rel, pair):
    assert people.who_sent(proj, OTHER, "merge") == ("relay." + BEN["id"], OTHER)
    with pytest.raises(people.PhoneRefused, match="only an owner"):
        people.who_sent(proj, OTHER, "allow")
    assert people.owner_phone(people.load(proj), MINE, proj)
    assert not people.owner_phone(people.load(proj), OTHER, proj)


def test_no_right_and_cut_here_are_refused(proj, run, rel, pair):
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE, ANNA), _phone(OTHER, {**BEN, "right": None})]
    run("relay", "refresh")
    with pytest.raises(people.PhoneRefused, match="no access"):
        people.who_sent(proj, OTHER, "answer")
    people.cut(proj, MINE)
    with pytest.raises(people.PhoneRefused):
        people.who_sent(proj, MINE, "answer")


def test_an_old_list_no_longer_decides_over_the_relay(proj, run, rel, pair, new_ticket):
    """The report: the list was on, the phone not tied to anyone, and every answer came back."""
    _old_file(proj, {OTHER: "lea"})
    tid, qmid = _ask(run, new_ticket, rel)
    _answer(rel, run, "m_ans0000000000003", MINE, tid, qmid)
    assert tickets.load(proj, tid)["questions"][0]["answered_by"] == "human:relay." + ANNA["id"]
    assert people.who_sent(proj, OTHER, "answer") == ("relay." + BEN["id"], OTHER)


def test_an_older_relay_with_an_old_list(proj, run, rel, new_ticket):
    """The relay names nobody: the owner's phone stays the owner's. One tied to someone who was added here, or
    to nobody while others were on the list, stays out, and the people added here may do nothing."""
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE), _phone(OTHER), _phone("ph_untied00001")]
    connect(run, rel)
    ids = _old_file(proj, {MINE: "anna", OTHER: "lea"})
    with pytest.raises(people.PhoneRefused, match="does not say yet whose"):
        people.who_sent(proj, "ph_untied00001", "text")
    assert people.phones_of_writer(proj, MINE) == [MINE]  # the others never get what is for the owner
    tid, qmid = _ask(run, new_ticket, rel)
    _answer(rel, run, "m_ans0000000000004", OTHER, tid, qmid)
    assert tickets.load(proj, tid)["questions"][0]["answer"] is None
    assert "does not say yet whose phone" in people.refused(proj)[-1]["why"]
    assert _questions(rel) == 2  # the owner's phone may still answer: asked again once
    qmid = next(m["id"] for m in reversed(rel.sent) if m.get("type") == "question")
    _answer(rel, run, "m_ans0000000000005", MINE, tid, qmid)
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] == "Tue" and q["answered_by"] == "human:" + ids["anna"]
    lea, anna = "human:" + ids["lea"], "human:" + ids["anna"]
    assert not people.person_may(proj, lea, "write") and not people.start_allowed(proj, tid, lea)[0]
    assert people.person_may(proj, anna, "start") and people.start_allowed(proj, tid, anna)[0]
    assert not people.owner_phone(people.load(proj), OTHER, proj)
    assert people.owner_phone(people.load(proj), MINE, proj)
    view = people.view(proj)
    assert [p["name"] for p in view["people"]] == ["Anna"]
    assert [p.get("no_right") for p in view["phones"]] == [None, True, True]
    assert people.names(proj)[ids["lea"]] == "Lea (removed)"  # old history still reads


def test_a_refused_answer_is_not_asked_back_when_no_phone_may(proj, run, rel, new_ticket):
    """One phone without a right: it is told why and nothing is sent to it again."""
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE, {**ANNA, "right": None})]
    connect(run, rel)
    tid, qmid = _ask(run, new_ticket, rel)
    _answer(rel, run, "m_ans0000000000006", MINE, tid, qmid)
    assert tickets.load(proj, tid)["questions"][0]["answer"] is None
    assert _questions(rel) == 1
    told = [m for m in rel.sent if m.get("reply_to") == "m_ans0000000000006"]
    assert len(told) == 1 and "no access" in told[0]["body"]["text"]


def test_settings_shows_the_relay_person(proj, run, rel, pair):
    phones = {p["id"]: p for p in people.view(proj)["phones"]}
    assert phones[MINE]["relay"] == {"name": "Anna", "right": "owner"}
    assert "Anna (from the relay)" in run("people")[1]


def test_queued_work_is_checked_against_the_relay(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE, {**ANNA, "right": None})]
    connect(run, rel)
    assert not people.phone_may_start(proj, MINE, "2027-01-01T00:00:00Z")


def test_an_answer_taking_effect_later_is_checked_against_the_relay(proj, run, rel, new_ticket):
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE, ANNA)]
    connect(run, rel)
    tid, qmid = _ask(run, new_ticket, rel)
    _answer(rel, run, "m_ans0000000000004", MINE, tid, qmid)
    by = "human:relay." + ANNA["id"]
    assert people.answer_still_ok(proj, tid, "q1", by, "decide", via="phone")
    assert people.answer_still_ok(proj, tid, "q1", by, "decide", "start", via="phone")
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE, {**ANNA, "right": "member"})]
    run("relay", "refresh")
    assert people.answer_still_ok(proj, tid, "q1", by, "decide", via="phone")
    assert not people.answer_still_ok(proj, tid, "q1", by, "decide", "start", via="phone")  # no owner now


def test_letting_a_phone_in_again_never_revives_an_answer(proj, run, rel, new_ticket, monkeypatch):
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE, ANNA)]
    connect(run, rel)
    tid, by = new_ticket(), "human:relay." + ANNA["id"]
    clock = iter(f"2027-01-01T10:00:0{i}Z" for i in range(9))
    monkeypatch.setattr(people, "now", lambda: next(clock))
    people.remember_answer(proj, tid, "q1", MINE)
    assert people.answer_still_ok(proj, tid, "q1", by, "decide", "start", via="phone")
    people.cut(proj, MINE)
    assert not people.answer_still_ok(proj, tid, "q1", by, "decide", "start", via="phone")
    people.let_in(proj, MINE)
    assert not people.answer_still_ok(proj, tid, "q1", by, "decide", "start", via="phone")
    people.remember_answer(proj, tid, "q1", MINE)  # a new answer counts
    assert people.answer_still_ok(proj, tid, "q1", by, "decide", "start", via="phone")


def test_a_member_phone_reads_only_its_own_persons_things(proj, run, rel, pair):
    from orch import phone_inbox

    rel.snapshot["workspaces"]["phones"] = [
        _phone(MINE, ANNA),
        _phone(OTHER, BEN),
        _phone("ph_ben00000002", BEN),
    ]
    run("relay", "refresh")
    assert phone_inbox.scope(proj, MINE) is None
    assert phone_inbox.scope(proj, OTHER) == {OTHER, "ph_ben00000002"}
    assert people.phones_of_writer(proj, OTHER) == [OTHER, "ph_ben00000002"]


def test_a_phone_the_relay_dropped_starts_nothing(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [_phone(OTHER, BEN)]
    connect(run, rel)
    assert not people.phone_may_start(proj, MINE, "2027-01-01T00:00:00Z")


def test_a_late_second_answer_keeps_the_record_of_the_first(proj, run, rel, pair, new_ticket):
    tid, qmid = _ask(run, new_ticket, rel)
    _answer(rel, run, "m_ans0000000000005", MINE, tid, qmid)
    _answer(rel, run, "m_ans0000000000006", OTHER, tid, qmid)
    by = "human:relay." + ANNA["id"]
    assert people.answer_still_ok(proj, tid, "q1", by, "decide", "start", via="phone")


def test_a_dropped_phone_is_nobody(proj, run, rel, new_ticket):
    from orch import phone_inbox

    rel.snapshot["workspaces"]["phones"] = [_phone(OTHER, BEN)]
    connect(run, rel)
    with pytest.raises(people.PhoneRefused, match="not paired"):
        people.who_sent(proj, MINE, "answer")
    assert phone_inbox.scope(proj, MINE) == {MINE}
    tid = new_ticket()
    tickets_dir = proj / ".orch" / "tickets"
    f = next(tickets_dir.glob(tid + "*.json"))
    doc = json.loads(f.read_text(encoding="utf-8"))
    doc.setdefault("ext", {})["relay"] = {"origin": "phone", "from": MINE}
    f.write_text(json.dumps(doc), encoding="utf-8")
    assert not people.start_allowed(proj, tid, "agent:automation")[0]
    assert people.start_allowed(proj, tid, "human:sam")[0]


def test_a_refused_phone_makes_a_question_come_back_once_at_most(proj, run, rel, new_ticket):
    """Another phone may answer, so the question goes out again, to the refused phone too: once."""
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE, {**BEN, "right": None}), _phone(OTHER, ANNA)]
    connect(run, rel)
    tid, qmid = _ask(run, new_ticket, rel)
    for i in (7, 8, 9):
        _answer(rel, run, f"m_ans000000000000{i}", MINE, tid, qmid)
        qmid = next(m["id"] for m in reversed(rel.sent) if m.get("type") == "question")
        assert _questions(rel) == 2
    _answer(rel, run, "m_ans0000000000010", OTHER, tid, qmid)
    assert tickets.load(proj, tid)["questions"][0]["answer"] == "Tue"


@pytest.mark.parametrize("listed", [[], [_phone(MINE)], [_phone(OTHER)]])
def test_a_phone_of_today_works_as_before_then_counts_as_its_person(proj, run, rel, new_ticket, listed):
    """A relay that names nobody yet (or no list read): the phone answers under its own name as always. Once
    the relay names the person, the same phone answers as that person, with nothing to do here."""
    rel.snapshot["workspaces"]["phones"] = listed
    connect(run, rel)
    assert people.who_sent(proj, MINE, "answer") is None and people.phone_may_start(proj, MINE)
    tid, qmid = _ask(run, new_ticket, rel)
    _answer(rel, run, "m_ans0000000000021", MINE, tid, qmid)
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] == "Tue" and not q["answered_by"].startswith("human:relay.")
    rel.snapshot["workspaces"]["phones"] = [_phone(MINE, ANNA)]
    run("relay", "refresh")
    tid, qmid = _ask(run, new_ticket, rel)
    _answer(rel, run, "m_ans0000000000022", MINE, tid, qmid)
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answer"] == "Tue" and q["answered_by"] == "human:relay." + ANNA["id"]
