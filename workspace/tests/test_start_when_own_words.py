"""ORCH-5397: "X was dropped. Start Y anyway, or drop it too?" answered in the person's own words.

Before the fix any answer freed the ticket: it went to To do with no wait (a second wait set with --also was
gone too), nothing on it said so, and the dispatcher started it by itself, against words like "No, leave it".
Now own words do nothing: the ticket keeps waiting, the same question is asked again, one line says so."""

import pytest

from orch import dispatcher, runs, tend, tickets

ME = "human:tester"
HELPER = "agent:x"
OWN = "No, leave it until I have talked to Anna"
SHOP = {"kind": "external", "ref": "the shop"}


@pytest.fixture
def starts(monkeypatch):
    """runs.start recorded instead of spawning an agent."""
    calls = []

    def fake(root, tid, by, **kw):
        calls.append((tid, by, kw))
        return {"run": "r_fresh0001", "mode": "live", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


def _asked(proj, run, new_ticket, also=False):
    """Second waits for First to be Done; First is dropped; the watcher asks on Second (q1)."""
    first, second = new_ticket("First"), new_ticket("Second")
    assert run("wait", second, "--on", f"ticket:{first}", "--event", "done", "--by", HELPER)[0] == 0
    if also:
        assert run("wait", second, "--on", "external:the shop", "--also", "--by", HELPER)[0] == 0
    assert run("ticket", "status", first, "dropped", "--by", ME)[0] == 0
    assert [(a["ticket"], a["action"]) for a in tend.wakes(proj)["actions"]] == [(second, "ask")]
    return second


def _other_waits(t):
    return [{k: w[k] for k in ("kind", "ref")} for w in t.get("waits") or [] if w.get("kind") != "ticket"]


@pytest.mark.parametrize("also", [False, True])
def test_own_words_start_nothing_and_the_ticket_keeps_waiting(proj, run, new_ticket, starts, also):
    second = _asked(proj, run, new_ticket, also)
    code, out, err = run("answer", second, "q1", OWN, "--by", ME)
    assert code == 0, out + err
    t = tickets.load(proj, second)
    assert (t["status"], t["waiting_on"]) == ("waiting", {"kind": "question", "ref": "q2"})
    assert _other_waits(t) == ([SHOP] if also else [])  # the wait set with --also is still there
    q1, q2 = t["questions"]
    assert q1["answer"] == OWN  # their words are kept
    assert (q2["text"], q2["options"], q2["kind"], q2["answer"]) == (
        q1["text"],
        ["Start anyway", "Drop it too"],
        "wait:start-when",
        None,
    )
    key = t.get("key") or second
    line = (
        f"Nothing was started: {key} still waits. "
        'Only "Start anyway" or "Drop it too" do something; asked again as q2.'
    )
    assert [h["text"] for h in t["history"]][-2:] == [f"Answered q1: {OWN}", line]
    assert line in out  # the person at a terminal reads it too
    # orch starts nothing by itself: not a pick of the dispatcher, no start by the watcher, asked once
    assert second not in [c["ticket"] for c in dispatcher.candidates(proj)]
    assert tend.wakes(proj)["actions"] == [] and tend.run(proj) is not None
    assert starts == [] and len(tickets.load(proj, second)["questions"]) == 2


def test_after_own_words_start_anyway_still_starts_it(proj, run, new_ticket, starts):
    second = _asked(proj, run, new_ticket, also=True)
    assert run("answer", second, "q1", OWN, "--by", ME)[0] == 0
    tickets.answer(proj, second, "q2", "start anyway", ME, "dashboard")  # an answer, in any case
    t = tickets.load(proj, second)
    assert [s[0] for s in starts] == [second]
    assert (t["status"], t["waiting_on"]) == ("ready", None)
    # ORCH-5473: only the wait the question was about ends; the one set with --also counts again after the run
    assert _other_waits(t) == [SHOP] and len(t["waits"]) == 1 and t[tickets.AFTER_RUN] is True
    assert len(t["questions"]) == 2


def test_after_own_words_drop_it_too_still_drops_it(proj, run, new_ticket, starts):
    second = _asked(proj, run, new_ticket)
    assert run("answer", second, "q1", OWN, "--by", ME)[0] == 0
    tickets.answer(proj, second, "q2", "Drop it too", ME, "dashboard")
    assert tickets.load(proj, second)["status"] == "dropped" and starts == []


def test_own_words_on_the_question_about_a_ticket_not_found_keep_it_waiting(proj, run, new_ticket, starts):
    tid = new_ticket("lead")
    assert run("wait", tid, "--on", "ticket:t_gone99", "--by", HELPER)[0] == 0
    old = {**tickets.load(proj, tid)["waiting_on"], "at": "2020-01-01T00:00:00Z"}
    tickets.apply_op(proj, tid, lambda t: t.update(waiting_on=old), by=HELPER)
    tend.wakes(proj)
    assert run("answer", tid, "q1", "I will look for it", "--by", ME)[0] == 0
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"]) == ("waiting", {"kind": "question", "ref": "q2"})
    assert t["history"][-1]["text"].endswith(
        'Only "Start anyway" or "Remove the wait" do something; asked again as q2.'
    )
    tickets.answer(proj, tid, "q2", "Remove the wait", ME, "dashboard")
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"]) == ("ready", None) and starts == []


def test_the_line_of_an_earlier_answer_is_not_printed_again(proj, run, new_ticket, starts):
    second = _asked(proj, run, new_ticket)
    assert run("answer", second, "q1", OWN, "--by", ME)[0] == 0
    assert run("ticket", "status", second, "ready", "--by", ME)[0] == 0  # moved out of waiting by hand
    code, out, err = run("answer", second, "q2", "still not now", "--by", ME)
    assert code == 0, out + err
    assert "Nothing was started" not in out


def test_own_words_on_any_other_question_free_the_ticket_as_before(proj, run, new_ticket):
    tid = new_ticket()
    assert run("ask", tid, "Which?", "--option", "a", "--option", "b", "--by", HELPER)[0] == 0
    assert run("answer", tid, "q1", "neither, do c", "--by", ME)[0] == 0
    t = tickets.load(proj, tid)
    assert (t["status"], t["waiting_on"], len(t["questions"])) == ("ready", None, 1)
