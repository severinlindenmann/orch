"""ORCH-5120: seven bugs in tickets, waits and questions, found by reading (second round, after ORCH-5011).
Each test failed before its fix."""

import json

from orch import cli_review, tend, ticketindex, tickets

ME = "human:tester"
HELPER = "agent:x"
LATER = "2099-01-05T08:00:00Z"


def _steps(run, tid, *texts):
    for text in texts:
        assert run("check", "add", tid, text, "--by", HELPER)[0] == 0


def _ids(proj, tid):
    return [c["id"] for c in tickets.load(proj, tid)["checklist"]]


def _lines(proj, tid):
    return [h["text"] for h in tickets.load(proj, tid)["history"]]


# 1: a step named by its plain number ----------------------------------------------------------------------


def test_a_step_moves_after_a_step_named_by_its_number(proj, run, new_ticket):
    tid = new_ticket()
    _steps(run, tid, "one", "two", "three")
    code, out, err = run("check", "move", tid, "1", "--after", "3", "--by", HELPER)
    assert code == 0, out + err
    assert _ids(proj, tid) == ["c2", "c3", "c1"]
    assert _lines(proj, tid)[-1] == "Moved c1 after c3"
    code, _, err = run("check", "move", tid, "1", "--after", "c1", "--by", HELPER)
    assert code == 2 and "cannot follow itself" in err
    assert _ids(proj, tid) == ["c2", "c3", "c1"]


def test_a_step_removed_by_its_number_never_gives_its_id_to_a_new_step(proj, run, new_ticket):
    tid = new_ticket()
    _steps(run, tid, "one", "two")
    assert run("check", "remove", tid, "2", "--by", HELPER)[0] == 0
    _steps(run, tid, "another")
    assert _ids(proj, tid) == ["c1", "c3"]  # c2's history lines stay the removed step's (ORCH-3725)


def test_a_step_named_by_its_number_is_renamed_when_its_text_is_still_the_same(proj, run, new_ticket):
    tid = new_ticket()
    _steps(run, tid, "one")
    code, out, err = run("check", "edit", tid, "1", "one, better", "--was", "one", "--by", HELPER)
    assert code == 0, out + err
    assert tickets.load(proj, tid)["checklist"][0]["text"] == "one, better"
    assert _lines(proj, tid)[-1].startswith("Renamed c1 ")
    code, _, err = run("check", "edit", tid, "1", "again", "--was", "one", "--by", HELPER)
    assert code == 2 and "was changed" in err  # the check itself still works


def test_the_history_names_the_step_not_the_number_typed(proj, run, new_ticket):
    tid = new_ticket()
    _steps(run, tid, "one")
    assert run("check", "record", tid, "1", "--cmd", "true", "--exit", "0", "--by", HELPER)[0] == 0
    assert run("check", "note", tid, "1", "half done", "--by", HELPER)[0] == 0
    assert run("check", "wont-do", tid, "1", "--by", ME)[0] == 0
    assert run("check", "reopen", tid, "1", "--by", ME)[0] == 0
    assert _lines(proj, tid)[-4:] == [
        "Recorded a check run for c1 (exit 0)",
        "Note on c1",
        "Marked c1 as won't do",
        "Reopened c1",
    ]


# 2: a yes for a step that is gone -------------------------------------------------------------------------


def test_a_yes_to_wont_do_is_kept_when_the_step_was_removed_meanwhile(proj, run, new_ticket):
    tid = new_ticket()
    _steps(run, tid, "one", "two")
    ask = ("Mark step c2 as won't do?", "--option", "yes", "--option", "No, run it in CI", "--check", "c2")
    assert run("ask", tid, *ask, "--by", HELPER)[0] == 0
    assert run("check", "remove", tid, "c2", "--by", HELPER)[0] == 0
    code, out, err = run("answer", tid, "q1", "yes", "--by", ME)
    assert code == 0, out + err
    t = tickets.load(proj, tid)
    assert t["questions"][0]["answer"] == "yes" and t["waiting_on"] is None
    assert _ids(proj, tid) == ["c1"]


# 3: a patched wait on a ticket that is not Waiting --------------------------------------------------------


def test_a_patched_wait_is_never_dropped_in_silence(proj, run, new_ticket):
    tid = new_ticket()
    wait = {"kind": "time", "until": LATER}
    code, _, err = run("ticket", "patch", tid, "--if-revision", "1", json.dumps({"waiting_on": wait}))
    assert code == 2 and "waiting" in err
    t = tickets.load(proj, tid)
    assert (t["status"], t["revision"]) == ("open", 1)
    both = json.dumps({"status": "waiting", "waiting_on": wait})
    assert run("ticket", "patch", tid, "--if-revision", "1", both)[0] == 0
    # a ticket that waits already takes a new wait without the status
    other = json.dumps({"waiting_on": {"kind": "external", "ref": "the shop"}})
    assert run("ticket", "patch", tid, "--if-revision", "2", other)[0] == 0
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"]) == ("waiting", {"kind": "external", "ref": "the shop"})
    assert run("ticket", "patch", tid, "--if-revision", "3", '{"waiting_on": null}')[0] == 0


# 4: a patched wait on the ticket itself -------------------------------------------------------------------


def test_a_patch_never_makes_a_ticket_wait_on_itself(proj, run, new_ticket):
    tid = new_ticket()
    key = tickets.load(proj, tid)["key"]
    for ref in (tid, key, key.lower()):
        patch = json.dumps({"status": "waiting", "waiting_on": {"kind": "ticket", "ref": ref}})
        code, _, err = run("ticket", "patch", tid, "--if-revision", "1", patch, "--by", ME)
        assert code == 2 and "cannot wait on itself" in err, ref
    assert tickets.load(proj, tid)["status"] == "open"
    other = new_ticket("Other")
    patch = json.dumps({"status": "waiting", "waiting_on": {"kind": "ticket", "ref": other}})
    assert run("ticket", "patch", tid, "--if-revision", "1", patch, "--by", ME)[0] == 0


# 5: an answer Away mode gives on a card has its time ------------------------------------------------------


def test_an_away_answer_on_a_card_has_a_time_and_lists_as_newest(proj, run, new_ticket):
    assert run("config", "set", "workflow.away", "on", "--by", ME)[0] == 0
    tid = new_ticket("Sort the list")
    tidy = ("ticket", "tidy", tid, "Sort the list", "--description", "d", "--done-when", "sorted")
    assert run(*tidy, "--by", ME)[0] == 0
    tickets.set_human_review(proj, tid, False, ME)
    what = "Which way should the list sort?"
    card = ("--choose", what, "--then", "I build it.", "--option", "A=By date", "--option", "B=By size")
    code, out, err = run("ask", tid, what, *card, "--recommend", "A", "--json", "--by", "agent:helper")
    assert code == 0, out + err
    code, out, err = run("review", "tend", "--json")
    assert code == 0, out + err
    q = tickets.load(proj, tid)["questions"][0]
    assert q["answered_by"] == tickets.REVIEWER and isinstance(q["decision"], dict)
    assert q["at"] == q["answered_at"]  # as a person's pick on the card records it
    row = next(r for r in ticketindex.rows(proj) if r["id"] == tid)
    assert row["answered_at"] == q["answered_at"]
    assert [e["at"] for e in cli_review._answered(proj, 1)] == [q["answered_at"]]  # noqa: SLF001


# 6: the last plain wait goes, the question stays ----------------------------------------------------------


def test_clearing_the_last_wait_keeps_the_wait_on_an_open_question(proj, run, new_ticket):
    tid = new_ticket()
    assert run("wait", tid, "--until", LATER, "--by", HELPER)[0] == 0
    assert run("wait", tid, "--on", "external:the shop", "--also", "--by", HELPER)[0] == 0
    assert run("ask", tid, "Which?", "--option", "a", "--option", "b", "--by", HELPER)[0] == 0
    assert run("wait", tid, "--clear", "--until", LATER, "--by", HELPER)[0] == 0
    code, out, err = run("wait", tid, "--clear", "--on", "external:the shop", "--by", HELPER)
    assert code == 0, out + err
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"]) == ("waiting", {"kind": "question", "ref": "q1"})
    assert "waits" not in t
    assert _lines(proj, tid)[-1] == "Wait on external the shop removed; it still waits on question q1"
    assert run("answer", tid, "q1", "a", "--by", ME)[0] == 0
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"]) == ("ready", None)


def test_clearing_the_last_wait_of_a_ticket_without_a_question_still_frees_it(proj, run, new_ticket):
    tid = new_ticket()
    assert run("wait", tid, "--until", LATER, "--by", HELPER)[0] == 0
    assert run("wait", tid, "--on", "external:the shop", "--also", "--by", HELPER)[0] == 0
    assert run("wait", tid, "--clear", "--until", LATER, "--by", HELPER)[0] == 0
    assert run("wait", tid, "--clear", "--on", "external:the shop", "--by", HELPER)[0] == 0
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"]) == ("ready", None) and "waits" not in t


# 7: a dropped ticket among several waits ------------------------------------------------------------------


def test_a_dropped_ticket_among_several_waits_is_asked_about(proj, run, new_ticket):
    first, second = new_ticket("First"), new_ticket("Second")
    assert run("wait", second, "--on", f"ticket:{first}", "--event", "done", "--by", HELPER)[0] == 0
    assert run("wait", second, "--on", "external:the shop", "--also", "--by", HELPER)[0] == 0
    assert run("ticket", "status", first, "dropped", "--by", ME)[0] == 0
    res = tend.wakes(proj)
    assert [(a["ticket"], a["action"]) for a in res["actions"]] == [(second, "ask")]
    t = tickets.load(proj, second)
    assert [q["options"] for q in t["questions"]] == [["Start anyway", "Drop it too"]]
    assert (t["status"], t["waiting_on"]) == ("waiting", {"kind": "question", "ref": "q1"})
    assert tend.wakes(proj)["actions"] == []  # asked once
