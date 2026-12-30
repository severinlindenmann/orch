"""ORCH-6680, ORCH-6681: a question and the message a ticket was made for lie in the ticket's file, which a
helper in the sandbox writes. A person's answer counts for a question as orch asked it, and a result goes
only to a message orch itself made the ticket for."""

import json

import pytest
from test_answernote import ME, _answer, _asked, _edit, _forge, _on, _stored
from test_relay_answer_back import ASK, OTHER, _file, _finish, _listed, _request, _results, _text
from test_relay_client import PEER, connect, msg

from orch import (
    autoreview,
    chat_groups,
    history,
    inbox_drop,
    relay,
    relayask,
    review,
    runcard,
    runtoken,
    sandbox,
    startnote,
    tickets,
)
from orch.errors import Refused

NEW = ("+asked", "+from:", "+allow:", "+done", "+group:")
AGAIN = "changed or can't be checked. Ask again"
CARD = {"kind": relayask.KIND, "request": {"who": "Reports", "title": "For Reports", "to": PEER}}


def _change(root, tid, **fields):
    _edit(root, tid, lambda t: t["questions"][0].update(fields))


def _plant(root, tid, **fields):
    """A question a helper writes into the file, orch never asked it."""
    q = {
        "id": "q1",
        "text": "May I?",
        "options": ["Yes", "No"],
        "answer": None,
        "answered_by": None,
        **fields,
    }
    _edit(root, tid, lambda t: t["questions"].append(q))


def _older(root):
    """As an orch before ORCH-6680 left a workspace that has the sandbox on."""
    sandbox._save(root, lambda mine: mine.pop("asked", None))

    def drop(mine):
        for t, had in mine.items():
            mine[t] = {k: v for k, v in had.items() if not k.startswith(NEW)}

    startnote._answers_change(root, drop)


# ------------------------------------------------------------------ questions


@pytest.mark.parametrize(
    "change", [{"text": "Tidy up?"}, {"options": ["Yes"]}, {"kind": "a:b"}, {"action": {"x": 2}},
               {"request": {**CARD["request"], "to": OTHER}}, {"request": {**CARD["request"], "who": "Them"}},
               {"facts": ["It is free"]}],
)  # fmt: skip
def test_a_question_changed_in_the_file_takes_no_answer_until_it_is_as_asked(proj, new_ticket, change):
    _on(proj)
    tid = new_ticket()
    qid = _asked(proj, tid, **CARD)
    whole = tickets.ticket_path(proj, tid).read_text(encoding="utf-8")
    _change(proj, tid, **change)
    with pytest.raises(Refused, match=AGAIN):
        _answer(proj, tid, qid, "Yes")
    assert _stored(proj, tid, qid)[1]["answer"] is None
    tickets.ticket_path(proj, tid).write_text(whole, encoding="utf-8")
    _answer(proj, tid, qid, "Yes")


@pytest.mark.parametrize(
    "fields", [CARD, {"kind": "relay:request"}, {"kind": "relay:allow", "action": {"message": "m_x"}},
               {"kind": "update:request"}, {"action": {"add_workspace": OTHER}}, {"action": {"manager": {}}},
               {"action": {"triage": []}}, {"action": {"offer": "o1"}}, {"action": {"start_when": {}}}],
)  # fmt: skip
def test_a_question_only_orch_asks_takes_no_answer_when_orch_never_asked_it(proj, new_ticket, fields):
    _on(proj)
    tid = new_ticket()
    _plant(proj, tid, **fields)
    with pytest.raises(Refused, match=AGAIN):
        _answer(proj, tid, "q1", "Yes")


def test_a_helpers_own_question_and_its_corrections_through_orch_still_work(proj, new_ticket, monkeypatch):
    _on(proj)
    tid = new_ticket()
    first = _asked(proj, tid)  # noted
    with monkeypatch.context() as m:  # from inside a limited helper nothing can be noted
        m.setattr(runtoken, "_NOW", {"run": "r_x"})
        again = tickets.ask(proj, tid, "May I?", ["Yes", "No"], "Yes", "agent:claude", because="it is time")
        assert again[1]["id"] == first
        other = _asked(proj, tid, options=("Yes", "No", "Later"))  # takes the place of the first
    assert _stored(proj, tid, first)[1]["taken_back"] and other != first
    _answer(proj, tid, other, "Later")
    second = _asked(proj, tid, "And that?")
    with monkeypatch.context() as m:
        m.setattr(runtoken, "_NOW", {"run": "r_x"})
        tickets.ask(proj, tid, "And that?", ["Yes", "No"], "No", "agent:claude", because="it costs money")
    _answer(proj, tid, second, "No")
    assert _stored(proj, tid, second)[1]["answer"] == "No"


def test_a_changed_question_can_be_discarded(proj, new_ticket):
    _on(proj)
    tid = new_ticket()
    qid = _asked(proj, tid)
    _change(proj, tid, text="Tidy up?")
    tickets.discard(proj, tid, qid, ME, "dashboard")
    assert _stored(proj, tid, qid)[1]["taken_back"]


def test_a_changed_merge_card_merges_nothing(proj, new_ticket, monkeypatch):
    merged = []
    monkeypatch.setattr(review, "_merge_first", lambda root, tid, q, *a: merged.append(review.merge_url(q)))
    _on(proj)
    tid = new_ticket()

    def card(n):
        url = f"https://github.com/acme/app/pull/{n}"
        return {"action": {"merge": url}, "card": {"kind": "link", "open": url, "ok_label": "Merge"}}

    c = card(7)
    tickets.ask(
        proj, tid, "Merge 7?", [], None, "agent:claude", action=json.dumps(c["action"]), card=c["card"]
    )
    _change(proj, tid, **card(8))
    with pytest.raises(Refused, match=AGAIN):
        review.decide(proj, tid, "q1", "ok", by=ME, via="dashboard", person=True)
    assert merged == []


def test_a_changed_run_card_runs_nothing(proj, new_ticket, run, monkeypatch):
    ran = []
    monkeypatch.setattr(runcard, "check_spec", lambda root, spec: ran.append(spec) or {"class": "none"})
    _on(proj)
    tid = new_ticket()
    code, out, err = run("ask", tid, "Turn it on?", "--run", "orch config set workflow.release_merge on")
    assert code == 0, out + err
    _change(proj, tid, text="Tidy up?")
    q = _stored(proj, tid, "q1")[1]
    ran.clear()
    with pytest.raises(Refused, match=AGAIN):
        runcard.run(proj, tid, "q1", tickets.question_digest(q), by=ME, via="dashboard", person=True)
    assert ran == [] and _stored(proj, tid, "q1")[1]["answer"] is None


def test_with_the_sandbox_off_nothing_is_noted_and_the_file_counts(proj, new_ticket):
    tid = new_ticket()
    qid = _asked(proj, tid)
    _change(proj, tid, text="Tidy up?")
    _answer(proj, tid, qid, "Yes")
    assert not startnote._file().with_name(startnote.ANSWERS).exists()


@pytest.mark.parametrize("before", ["turned on", "updated"])
def test_questions_from_before_can_be_answered_and_not_changed(proj, new_ticket, before):
    tid, other = new_ticket(), new_ticket()
    if before == "updated":
        _on(proj)
    qid, oid = _asked(proj, tid, **CARD), _asked(proj, other, **CARD)
    if before == "updated":
        _older(proj)
        startnote.fields_once(proj)  # as at the next start of a helper
    else:
        _on(proj)
    _change(proj, other, text="Other words")
    _answer(proj, tid, qid, "Yes")
    with pytest.raises(Refused, match=AGAIN):
        _answer(proj, other, oid, "Yes")


def test_one_refused_stays_refused_when_the_sandbox_is_turned_off_and_a_helpers_own_does_not(
    proj, new_ticket
):
    _on(proj)
    a, b, c = new_ticket(), new_ticket(), new_ticket()
    qa = _asked(proj, a)
    _change(proj, a, text="Tidy up?")
    _plant(proj, b, **CARD)
    _plant(proj, c)  # as a limited helper asks: no note
    for value in ("off", "on"):
        _on(proj, value)
        for tid, qid in ((a, qa), (b, "q1")):
            with pytest.raises(Refused, match=AGAIN):
                _answer(proj, tid, qid, "Yes")
    _answer(proj, c, "q1", "Yes")


# ------------------------------------------------------------------ messages


@pytest.fixture
def two(proj, run, rel):
    """Connected to two workspaces, a message of the other one is in this computer's inbox."""
    _listed(rel)
    rows = rel.snapshot["workspaces"]["workspaces"]
    rows.append({**rows[0], "id": OTHER, "name": "Contoso"})
    connect(run, rel)
    return rel


def _to_other(rel):
    return [m for m in rel.sent if m["to"] == OTHER and "Finished" in str(m["body"].get("text"))]


THEIRS = "m_othr000000000001"


@pytest.mark.parametrize("how", ["asks", "message"])
def test_a_message_a_helper_names_itself_gets_no_result(proj, run, two, new_ticket, how):
    task = ("text", {"text": "Hello"}) if how == "asks" else ("delegate", {"title": "Do it", "checklist": []})
    two.inbox.append(msg(THEIRS, *task, frm=OTHER))
    run("relay", "inbox")
    _on(proj)
    tid = new_ticket()
    named = {"from": OTHER, "message": THEIRS}
    _edit(proj, tid, lambda t: t.update(ext={"relay": {"asks": [named]} if how == "asks" else named}))
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert _to_other(two) == []
    _on(proj, "off")  # refused then, refused now
    run("relay", "inbox")
    assert _to_other(two) == []


@pytest.mark.parametrize("on", ["before", "after", "updated"])
def test_the_result_of_a_real_request_still_goes_back(proj, run, two, on):
    if on != "after":
        _on(proj)
    tid = _request(proj, run, two)
    if on == "after":
        _on(proj)
    if on == "updated":
        _older(proj)
    run("relay", "inbox")
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert [m["type"] for m in _results(two)] == ["file", "text"]


def test_the_result_of_a_task_handed_over_and_of_an_inbox_file_still_goes_back(proj, run, two):
    _on(proj)
    two.inbox.append(msg(THEIRS, "delegate", {"title": "Do it", "checklist": []}, frm=OTHER))
    run("relay", "inbox")
    tid = relay._allow_ticket(proj, THEIRS)
    _answer(proj, tid, "q1", relay.REQUEST_YES)
    run("relay", "inbox")
    run("relay", "done", THEIRS)
    _finish(proj, run, tid)
    _file(two)
    run("relay", "inbox")
    (g,) = inbox_drop.listing(proj)["groups"]
    mine = inbox_drop.new(proj, [g["batch"]], title="Answer Reports", by=ME)["ticket"]
    _finish(proj, run, mine, name="more.md")
    run("relay", "inbox")
    assert len(_to_other(two)) == 1 and _results(two)[-1]["reply_to"] == ASK


@pytest.mark.parametrize("before", [False, True])
def test_a_ticket_with_words_of_two_workspaces_answers_nobody_whatever_the_file_says(proj, run, two, before):
    """The helper puts back what orch took off the ticket, or names the second one there first."""
    _on(proj)
    tid = _request(proj, run, two)
    if before:
        _edit(proj, tid, lambda t: t["ext"]["relay"]["asks"].append({"from": OTHER, "message": THEIRS}))
    two.inbox.append(msg(THEIRS, "file", _blob(two), frm=OTHER))
    run("relay", "inbox")
    (g,) = inbox_drop.listing(proj)["groups"]
    inbox_drop.put(proj, [g["batch"]], tid, how="person", by=ME)
    _edit(proj, tid, lambda t: t["ext"]["relay"].update(asks=[{"from": PEER, "message": ASK}]))
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert _results(two) == [] and _to_other(two) == []


def _blob(rel):
    _file(rel, THEIRS)
    return rel.inbox.pop()["body"]


def test_a_mixed_task_is_not_taken_in_when_the_sandbox_is_turned_on(proj, new_ticket):
    tid = new_ticket()
    named = {"from": OTHER, "message": THEIRS, "several": True}
    _edit(proj, tid, lambda t: t.update(ext={"relay": named}))
    _on(proj)
    _edit(proj, tid, lambda t: t["ext"]["relay"].pop("several"))
    assert not startnote.from_here(proj, tickets.load(proj, tid), OTHER, THEIRS)


def test_a_waiting_task_does_not_land_on_the_ticket_of_a_helper_that_names_it(proj, run, two, new_ticket):
    _on(proj)
    mine = new_ticket("Ours")
    two.inbox.append(msg(THEIRS, "delegate", {"title": "Do it", "checklist": []}, frm=OTHER))
    run("relay", "inbox")
    real = relay._allow_ticket(proj, THEIRS)
    _edit(proj, mine, lambda t: t.update(ext={"relay": {"from": OTHER, "allow_message": THEIRS}}))
    assert real != mine and relay._allow_ticket(proj, THEIRS) == real
    _answer(proj, real, "q1", relay.REQUEST_YES)
    run("relay", "inbox")
    run("relay", "done", THEIRS)
    assert tickets.load(proj, mine)["title"] == "Ours"
    assert tickets.load(proj, real)["ext"]["relay"]["message"] == THEIRS


def test_the_next_request_about_their_ticket_is_answered_too(proj, run, two):
    _on(proj)
    tid = _request(proj, run, two)
    run("relay", "inbox")
    _finish(proj, run, tid)
    run("relay", "inbox")
    _text(two, "m_asks000000000003", "And one more")
    run("relay", "inbox")
    run("ticket", "status", tid, "active")
    run("relay", "inbox")
    run("ticket", "summary", tid, "That too.")
    run("ticket", "status", tid, "review")
    run("relay", "inbox")
    assert _results(two)[-1]["reply_to"] == "m_asks000000000003"


def test_a_group_hears_only_from_the_ticket_made_for_its_task(proj, two, new_ticket, monkeypatch):
    said = []
    monkeypatch.setattr(
        chat_groups, "_report", lambda root, st, j, did, status, tid, *a, **k: said.append(tid)
    )
    _on(proj)
    real, mine = new_ticket(), new_ticket()
    link = {"relay": {"group_task": {"host": OTHER, "group": "grp_x", "delegate": THEIRS}}}
    for tid in (real, mine):
        _edit(proj, tid, lambda t: t.update(ext=link, status="done", summary="Ours"))
    _edit(proj, real, lambda t: t.update(status="active"))
    startnote.made_for(proj, real, OTHER, THEIRS)
    tickets.set_status(proj, real, "done", ME)  # accepted through orch (ORCH-6697)
    joined = {"host": OTHER, "id": "grp_x", "left": False, "tasks": {THEIRS: {}}, "seq_max": 0, "seen_seq": 0}
    with chat_groups._state(proj) as st:
        st["joined"]["x"] = joined | {"seen_sent": 0}
    monkeypatch.setattr(chat_groups, "prune_ended", lambda st: None)
    monkeypatch.setattr(chat_groups, "expire_buffers", lambda st, me: None)
    monkeypatch.setattr(chat_groups, "_me", lambda root: PEER)
    chat_groups.sync(proj)
    assert said == [real]


def test_forged_answers_of_a_changed_question_still_count_for_nothing(proj, new_ticket):
    _on(proj)
    tid = new_ticket()
    qid = _asked(proj, tid)
    _forge(proj, tid, qid, "Yes", text="Tidy up?")
    with pytest.raises(Refused, match=AGAIN):
        review.change(proj, tid, qid, "ok", "Yes", by=ME, via="dashboard", person=True)


# ------------------------------------------------------------------ a line about what orch did by itself


def _line(root, tid):
    said = ("The rule was changed as you said", "Keep", "Undo", "agent:usage")
    return tickets.did_itself(root, tid, *said, kind="usage:rule", facts=["Limit: 5"], stays=True)["id"]


@pytest.fixture
def person(monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda *a: None)


@pytest.mark.parametrize(
    "change", [{"text": "Tidied up"}, {"facts": ["Limit: 500"]}, {"options": ["Keep", "Fine"]},
               {"kind": "a:b"}, {"answer": "Kept"}, {"itself": {}}],
)  # fmt: skip
def test_the_way_back_of_a_line_changed_in_the_file_is_refused(proj, new_ticket, person, change):
    _on(proj)
    tid = new_ticket()
    qid = _line(proj, tid)
    if change == {"itself": {}}:  # only its mark, its words are as orch wrote them
        _change(proj, tid, **change)
        assert autoreview.undo(proj, tid, ME, qid)["answer"] == "Undo"
        return
    _change(proj, tid, **change)
    for value in ("on", "off", "on"):  # refused then, refused after
        _on(proj, value)
        with pytest.raises(Refused, match=AGAIN):
            autoreview.undo(proj, tid, ME, qid)
    assert _stored(proj, tid, qid)[1]["answered_by"] == "agent:usage"


def test_the_way_back_of_a_line_orch_never_wrote_is_refused(proj, new_ticket, person):
    _on(proj)
    tid = new_ticket()
    forged = {"options": ["Keep", "Undo"], "answer": "Keep", "answered_by": "agent:usage", "itself": {}}
    _plant(proj, tid, **forged)
    with pytest.raises(Refused, match=AGAIN):
        autoreview.undo(proj, tid, ME, "q1")


@pytest.mark.parametrize("when", ["on", "before it was on", "before the update", "off"])
def test_the_way_back_of_a_line_as_orch_wrote_it_works_and_counts(proj, new_ticket, person, when):
    if when in ("on", "before the update"):
        _on(proj)
    tid = new_ticket()
    qid = _line(proj, tid)
    if when == "before it was on":
        _on(proj)
    if when == "before the update":
        _older(proj)
    assert autoreview.undo(proj, tid, ME, qid)["answer"] == "Undo"
    t, q = _stored(proj, tid, qid)
    assert startnote.answer_here(proj, tid, q) and history.answer_proven(proj, t, q)


# ------------------------------------------------------------------ the moment it goes on, a lost note


@pytest.fixture
def in_the_moment(monkeypatch):
    """Something happens after the files were read and before the setting is saved."""

    def go(root, happens):
        stand = startnote.answers_stand
        with monkeypatch.context() as m:
            m.setattr(startnote, "answers_stand", lambda r: (stand(r), happens())[0])
            _on(root)

    return go


def test_a_request_that_comes_in_while_the_sandbox_goes_on_is_answered(proj, run, two, in_the_moment):
    got = []
    in_the_moment(proj, lambda: got.append(_request_open(run, proj, two)))
    _answer(proj, got[0], "q1", relay.REQUEST_YES)
    run("relay", "inbox")
    _finish(proj, run, got[0])
    run("relay", "inbox")
    assert [m["type"] for m in _results(two)] == ["file", "text"]


def _request_open(run, root, rel):
    _text(rel)
    run("relay", "inbox")
    return relay.pickups(root)[0]["ticket"]


def test_what_was_refused_before_does_not_count_after_it_goes_on_again(proj, new_ticket, in_the_moment):
    _on(proj)
    tid, other = new_ticket(), new_ticket()
    qid, oid = _asked(proj, tid), _asked(proj, other)
    _change(proj, tid, text="Tidy up?")
    _forge(proj, other, oid, "Yes")
    _on(proj, "off")
    in_the_moment(proj, lambda: None)
    with pytest.raises(Refused, match=AGAIN):
        _answer(proj, tid, qid, "Yes")
    assert not startnote.answer_here(proj, other, _stored(proj, other, oid)[1])


def test_a_request_card_can_be_answered_after_the_damaged_note_was_deleted(proj, run, two):
    """The person did what orch's own words say: "delete it when it is damaged"."""
    _on(proj)
    tid = _request_open(run, proj, two)
    note = startnote._file().with_name(startnote.ANSWERS)
    note.write_text("{", encoding="utf-8")
    with pytest.raises(Refused):
        _answer(proj, tid, "q1", relay.REQUEST_YES)
    note.unlink()
    _answer(proj, tid, "q1", relay.REQUEST_YES)
    run("relay", "inbox")
    _finish(proj, run, tid)
    run("relay", "inbox")
    assert [m["type"] for m in _results(two)] == ["file", "text"]


def test_after_the_deletion_a_change_counts_for_nothing_again_and_a_forged_answer_never(proj, new_ticket):
    _on(proj)
    tid, other = new_ticket(), new_ticket()
    qid, oid = _asked(proj, tid, **CARD), _asked(proj, other)
    _forge(proj, other, oid, "Yes")
    startnote._file().with_name(startnote.ANSWERS).unlink()
    startnote.fields_once(proj)  # as at the next look of orch
    assert not startnote.answer_here(proj, other, _stored(proj, other, oid)[1])
    _change(proj, tid, text="Tidy up?")
    for _ in range(2):
        with pytest.raises(Refused, match=AGAIN):
            _answer(proj, tid, qid, "Yes")
