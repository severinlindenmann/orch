"""ORCH-4302: an epic whose own steps are finished only waits for its sub-tickets: its helper is On hold
(never Blocked), it gives no idle row on Review and the helper watcher never reminds or restarts it."""

import subprocess
import sys
import time

import pytest

from orch import runs, runwatch, stuck, tend, tickets


def _since(seconds_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seconds_ago))


@pytest.fixture
def child():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    yield p.pid
    p.kill()
    p.wait()


def _idle_live(proj, tid, pid, idle_seconds=3 * 3600):
    rec = {
        "schema": "orch.run/1",
        "ticket": tid,
        "run": "r_epic1234",
        "by": "human:tester",
        "agent": "generic",
        "mode": "live",
        "pid": pid,
        "started_at": _since(idle_seconds + 60),
        "renewed_at": _since(idle_seconds + 60),
        "live": {"state": "idle", "since": _since(idle_seconds)},
    }
    runs._write(proj, rec)
    return rec


@pytest.fixture
def epic(proj, new_ticket, run):
    """An epic with one finished step of its own and two sub-tickets, one of them still open."""
    eid = new_ticket("Epic: tidy the servers")
    assert run("check", "add", eid, "Make the sub-tickets", "--by", "human:tester")[0] == 0
    assert run("check", "done", eid, "c1", "--note", "made", "--by", "human:tester")[0] == 0
    kids = [new_ticket("First server"), new_ticket("Second server")]
    for k in kids:
        tickets.set_parent(proj, k, eid, "human:tester")
    assert run("ticket", "status", kids[0], "done", "--by", "human:tester")[0] == 0
    assert run("ticket", "status", eid, "active", "--by", "human:tester")[0] == 0
    return eid, kids


def test_children_wait_names_the_count(proj, epic):
    eid, _ = epic
    w = tickets.children_wait(proj, tickets.load(proj, eid))
    assert w == {"kind": "tickets", "what": "its sub-tickets (1 of 2 done)", "ref": eid}


def test_no_children_wait_with_own_open_steps_or_all_children_closed(proj, epic, run):
    eid, kids = epic
    assert run("check", "add", eid, "One more step", "--by", "human:tester")[0] == 0
    assert tickets.children_wait(proj, tickets.load(proj, eid)) is None  # its own work is not finished
    assert run("check", "done", eid, "c2", "--note", "ok", "--by", "human:tester")[0] == 0
    assert run("ticket", "status", kids[1], "dropped", "--by", "human:tester")[0] == 0
    assert tickets.children_wait(proj, tickets.load(proj, eid)) is None  # nothing left open below it


def test_a_plain_ticket_without_children_has_no_children_wait(proj, new_ticket):
    tid = new_ticket()
    assert tickets.children_wait(proj, tickets.load(proj, tid)) is None


def test_idle_epic_helper_is_on_hold_not_blocked(proj, epic, child):
    eid, _ = epic
    rec = _idle_live(proj, eid, child)
    waits = runwatch.waiting_on(proj, rec, tickets.load(proj, eid), [])
    assert [w["kind"] for w in waits] == ["tickets"]
    assert runwatch.signal(rec, waits) == "waiting"
    st = runwatch.helper_state("waiting", waits, 3 * 3600)
    assert st["word"] == "On hold" and st["detail"] == "Waiting for its sub-tickets (1 of 2 done)"


def test_idle_epic_gives_no_blocked_row_on_review(proj, epic, child, new_ticket):
    eid, _ = epic
    other = new_ticket("A plain ticket")
    assert tickets.set_status(proj, other, "active", "human:tester")
    _idle_live(proj, eid, child)
    rec = _idle_live(proj, other, child)
    rec["run"] = "r_plain1234"
    runs._write(proj, rec)
    rows = stuck._idle_rows(proj, tickets.list_all(proj), time.time())
    assert [r["ticket"] for r in rows] == [other]  # the plain idle helper still shows; the epic does not


def test_helper_watcher_never_reminds_an_epic_that_waits(proj, epic, child, monkeypatch):
    eid, _ = epic
    _idle_live(proj, eid, child)
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    rows = [r for r in tend.plan(proj) if r["ticket"] == eid]
    assert all(r["action"] not in ("nudge", "restart") for r in rows)
    assert all(r.get("why") == "waiting" for r in rows if r["action"] == "end")


# ---------------------------------------------------------------- A: the epic stays open until its kids end


def test_agent_done_on_epic_with_open_kids_waits_not_review(proj, epic, run):
    eid, _ = epic
    code, out, err = run(
        "ticket", "status", eid, "done", "--summary", "made the sub-tickets", "--by", "agent:helper"
    )
    assert code == 0 and "Waiting, not Review" in out, err
    t = tickets.load(proj, eid)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "tickets", "ref": eid}
    assert "its sub-tickets (1 of 2 done)" in t["history"][-1]["text"]
    code, out, _ = run("ticket", "show", eid)
    assert "Waiting for: its sub-tickets" in out


def test_last_kid_finished_moves_the_epic_to_review(proj, epic, run):
    eid, kids = epic
    assert (
        run("ticket", "status", eid, "done", "--summary", "made the sub-tickets", "--by", "agent:helper")[0]
        == 0
    )
    assert run("ticket", "status", kids[1], "review", "--by", "agent:helper")[0] == 0
    assert tickets.load(proj, eid)["status"] == "waiting"  # Review is not finished yet
    assert run("ticket", "status", kids[1], "done", "--by", "human:tester")[0] == 0
    t = tickets.load(proj, eid)
    assert t["status"] == "review" and t["waiting_on"] is None
    assert t["history"][-1]["text"] == tickets.KIDS_DONE


def test_a_dropped_last_kid_also_moves_it_on(proj, epic, run):
    eid, kids = epic
    assert (
        run("ticket", "status", eid, "done", "--summary", "made the sub-tickets", "--by", "agent:helper")[0]
        == 0
    )
    assert run("ticket", "status", kids[1], "dropped", "--by", "human:tester")[0] == 0
    assert tickets.load(proj, eid)["status"] == "review"


def test_agent_done_with_all_kids_closed_goes_to_review(proj, epic, run):
    eid, kids = epic
    assert run("ticket", "status", kids[1], "done", "--by", "human:tester")[0] == 0
    assert tickets.load(proj, eid)["status"] == "active"  # it did not wait: nothing moves it
    assert (
        run("ticket", "status", eid, "done", "--summary", "made the sub-tickets", "--by", "agent:helper")[0]
        == 0
    )
    assert tickets.load(proj, eid)["status"] == "review"


def test_a_person_may_still_close_the_epic(proj, epic, run):
    eid, _ = epic
    code, _, err = run("ticket", "status", eid, "done", "--by", "human:tester")
    assert code == 0 and "still open" in err  # ORCH-235: warned, closed anyway
    assert tickets.load(proj, eid)["status"] == "done"


def test_waiting_epic_helper_is_on_hold(proj, epic, run, child):
    eid, _ = epic
    assert (
        run("ticket", "status", eid, "done", "--summary", "made the sub-tickets", "--by", "agent:helper")[0]
        == 0
    )
    rec = _idle_live(proj, eid, child)
    waits = runwatch.waiting_on(proj, rec, tickets.load(proj, eid), [])
    assert [w["kind"] for w in waits] == ["tickets"] and runwatch.signal(rec, waits) == "waiting"


def test_asking_again_while_it_waits_adds_no_second_line(proj, epic, run):
    eid, _ = epic
    assert (
        run("ticket", "status", eid, "done", "--summary", "made the sub-tickets", "--by", "agent:helper")[0]
        == 0
    )
    n = len(tickets.load(proj, eid)["history"])
    assert (
        run("ticket", "status", eid, "done", "--summary", "made the sub-tickets", "--by", "agent:helper")[0]
        == 0
    )
    t = tickets.load(proj, eid)
    assert t["status"] == "waiting" and len([h for h in t["history"][n:] if "sub-tickets" in h["text"]]) == 0


def test_helper_watcher_moves_a_missed_epic_to_review(proj, epic, run):
    """The last sub-ticket was finished while the epic's helper set it Waiting (two locks, no order)."""
    eid, kids = epic
    assert (
        run("ticket", "status", eid, "done", "--summary", "made the sub-tickets", "--by", "agent:helper")[0]
        == 0
    )
    tickets.apply_op(proj, kids[1], lambda t: t.update(status="done"), by=tickets.SYSTEM)
    tickets.apply_op(  # the race: the epic is Waiting again after the sub-ticket's hook looked
        proj, eid, lambda t: t.update(status="waiting", waiting_on={"kind": "tickets", "ref": eid}),
        by=tickets.SYSTEM,
    )  # fmt: skip
    assert [r["action"] for r in tend._wakes(proj) if r["ticket"] == eid] == ["kids"]
    tend.run(proj)
    assert tickets.load(proj, eid)["status"] == "review"


def test_a_new_open_kid_keeps_it_waiting(proj, epic, run, new_ticket):
    eid, kids = epic
    assert (
        run("ticket", "status", eid, "done", "--summary", "made the sub-tickets", "--by", "agent:helper")[0]
        == 0
    )
    tickets.set_parent(proj, new_ticket("Third server"), eid, "human:tester")
    assert run("ticket", "status", kids[1], "done", "--by", "human:tester")[0] == 0
    assert tickets.load(proj, eid)["status"] == "waiting"


# ------------------------------------------------- ORCH-4615: a draft epic, the card over open sub-tickets

ME = "human:tester"


def _draft_card(proj, tid):
    """The ticket carries an answered draft card (ownerpick.carries_draft)."""
    q = {"id": "q1", "text": "Pick a draft", "answer": "A", "options": [], "card": {"kind": "draft"}}
    tickets.apply_op(proj, tid, lambda t: t.update(questions=[q]), by=tickets.SYSTEM)


@pytest.mark.parametrize("word", ["done", "review"])
def test_draft_epic_finish_waits_for_its_kids(proj, epic, run, word):
    eid, kids = epic
    _draft_card(proj, eid)
    code, out, err = run("ticket", "status", eid, word, "--summary", "picked", "--by", "agent:helper")
    assert code == 0 and "Waiting, not Review" in out, err
    t = tickets.load(proj, eid)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "tickets", "ref": eid}
    assert t["questions"][0]["answer"] == "A"  # the pick stays recorded
    assert run("ticket", "status", kids[1], "done", "--by", ME)[0] == 0
    assert tickets.load(proj, eid)["status"] == "review"  # the person's to accept, never Done by itself


def test_stopped_helper_of_an_epic_waits_and_is_not_started_again(proj, epic):
    from orch import dispatcher

    eid, _ = epic
    assert tickets.agent_stopped(proj, eid, "agent:helper") is True
    t = tickets.load(proj, eid)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "tickets", "ref": eid}
    assert eid not in [r["ticket"] for r in dispatcher.candidates(proj)]


def test_stopped_helper_with_own_open_steps_is_ready_again(proj, epic, run):
    eid, _ = epic
    assert run("check", "add", eid, "One more step", "--by", ME)[0] == 0
    assert tickets.agent_stopped(proj, eid, "agent:helper") is True
    assert tickets.load(proj, eid)["status"] == "ready"


@pytest.fixture
def in_review(proj, epic):
    """The epic got to Review while a sub-ticket is open (moved by a person, or a sub-ticket made later)."""
    eid, kids = epic
    tickets.set_status(proj, eid, "review", ME)
    return eid, kids


def test_card_says_how_many_kids_are_open_and_has_no_plain_close(proj, in_review):
    from orch import review

    eid, kids = in_review
    card = review.check_card(tickets.load(proj, eid), proj)
    assert card["left"]["title"] == "1 of 2 sub-tickets still open" == card["need"]
    assert "Second server" in card["left"]["text"] and card["left"]["tone"] == "warn"
    assert card["ok_label"] == "Close, leave 1 open" and card["suggest"] == "no"
    assert card["then"] == "The ticket is done. Its open sub-ticket stays open."
    assert "done and tested" not in card.get("why", "")
    wire = review.wire_card(card, {})  # the phone's card
    assert wire["ok_label"] == card["ok_label"] and "1 of 2 sub-tickets still open" in wire["then"]
    tickets.set_status(proj, kids[1], "done", ME)
    card = review.check_card(tickets.load(proj, eid), proj)
    assert card["ok_label"] == "Close it" and "left" not in card  # nothing is left: no strip (ORCH-4802)


def test_card_names_an_open_step_beside_the_open_kids(proj, in_review, run):
    from orch import review

    eid, _ = in_review
    assert run("check", "add", eid, "One more step", "--by", ME)[0] == 0
    left = review.check_card(tickets.load(proj, eid), proj)["left"]
    assert left["title"] == "1 of 2 sub-tickets still open" and "1 task is left" in left["text"]
    assert left["fill"] == "One more step"


def test_card_close_with_open_kids_is_said_and_leaves_them_open(proj, in_review):
    from orch import review

    eid, kids = in_review
    digest = review.check_digest(tickets.load(proj, eid), proj)
    review.decide(proj, eid, "review", "ok", by=ME, via="dashboard", digest=digest)
    t = tickets.load(proj, eid)
    assert t["status"] == "done"
    assert any("Closed with 1 of 2 sub-tickets still open" in h["text"] for h in t["history"])
    assert tickets.load(proj, kids[1])["status"] not in tickets.CLOSED


def test_a_card_shown_before_a_kid_was_opened_does_not_close(proj, in_review, new_ticket):
    from orch import review
    from orch.errors import Refused

    eid, _ = in_review
    digest = review.check_digest(tickets.load(proj, eid), proj)
    tickets.set_parent(proj, new_ticket("Third server"), eid, ME)
    with pytest.raises(Refused, match="changed after it was shown"):
        review.decide(proj, eid, "review", "ok", by=ME, via="dashboard", digest=digest)
    with pytest.raises(Refused, match="still open"):  # no card seen
        review.decide(proj, eid, "review", "ok", by=ME, via="dashboard")
    with pytest.raises(Refused, match="2 of 3 sub-tickets still open"):  # an old phone's plain accept
        tickets.accept_review(proj, eid, ME, person=True)
    assert tickets.load(proj, eid)["status"] == "review"


def test_a_kid_opened_while_the_card_is_answered_does_not_close(proj, in_review, new_ticket, monkeypatch):
    from orch import review
    from orch.errors import Refused

    eid, _ = in_review
    digest = review.check_digest(tickets.load(proj, eid), proj)
    real = review.check_digest

    def then_a_kid(ticket, root=None):
        got = real(ticket, root)
        tickets.set_parent(proj, new_ticket("Third server"), eid, ME)
        return got

    monkeypatch.setattr(review, "check_digest", then_a_kid)
    with pytest.raises(Refused, match="2 of 3 sub-tickets still open"):
        review.decide(proj, eid, "review", "ok", by=ME, via="dashboard", digest=digest)
    assert tickets.load(proj, eid)["status"] == "review"


def test_the_reviewer_never_closes_over_open_kids(proj, in_review, run):
    from orch import reviewer
    from orch.errors import Refused

    eid, _ = in_review
    assert run("config", "set", "workflow.reviewer", "on", "--by", ME)[0] == 0
    with pytest.raises(Refused, match="only a person closes it"):
        tickets.accept_for_owner(proj, eid, "small")
    rows = reviewer.run(proj, facts_of=lambda u: None)["actions"]
    assert eid not in [r["ticket"] for r in rows]


def test_the_open_kids_come_from_the_index_not_from_every_ticket_file(proj, in_review, monkeypatch):
    """ORCH-4889: each card over open sub-tickets read every ticket file again; at 10,000 tickets one build of
    the dashboard's state took 44 s instead of 8, and the merge queue's speed check stopped the queue."""
    eid, kids = in_review

    def every_file(*a, **kw):
        raise AssertionError("the open sub-tickets were read from every ticket file")

    monkeypatch.setattr(tickets, "list_all", every_file)
    assert [k["id"] for k in tickets.open_children(proj, eid)] == [kids[1]]
    assert tickets.open_children(proj, eid)[0]["title"] == "Second server"
    assert tickets.open_children(proj, kids[1]) == []


def test_the_index_gives_one_tickets_kids_by_creation_time(proj, in_review, new_ticket):
    from orch import ticketindex

    eid, kids = in_review
    late = new_ticket("Third server")
    tickets.set_parent(proj, late, eid, "human:tester")
    same = [
        r for r in ticketindex.rows(proj) if r.get("parent") == eid
    ]  # the order and rows of the whole list
    assert ticketindex.children(proj, eid) == same and {r["id"] for r in same} == {*kids, late}
    assert tickets._kids_count(proj, eid) == {"total": 3, "closed": 1, "open": 2}
    assert ticketindex.children(proj, late) == [] and tickets._kids_count(proj, late)["total"] == 0
