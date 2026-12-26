"""A ticket can wait on several things at once (ORCH-4656): `orch wait --also` keeps a time, a ticket, a pull
request and an outside wait together; any one wakes the ticket and the others stay."""

import json
import subprocess
import sys

import pytest

from orch import runs, runs_live, runwatch, tend, tickets

PR_URL = "https://github.com/o/r/pull/9"
LATER = "2099-01-05T08:00:00Z"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    monkeypatch.setattr(runs_live, "deliver", lambda root, tid, stop=None: 0)
    monkeypatch.setattr(runs_live, "session_exists", lambda root, tid: False)


@pytest.fixture
def starts(monkeypatch):
    calls = []

    def fake(root, tid, by, **kw):
        calls.append(tid)
        return {"run": "r_fresh0001", "mode": "live", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


@pytest.fixture
def prs_on(queue_on):
    del queue_on["merge_queue"]


def _kinds(t):
    return sorted(w["kind"] for w in tickets.waits_of(t))


def _all_four(proj, run, new_ticket):
    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("ref", "add", tid, PR_URL)[0] == 0
    tickets.ref_set(proj, tid, PR_URL, "checks running", "agent:pull-requests")
    assert run("wait", tid, "--on", "external:wh_abcdefghij")[0] == 0
    assert run("wait", tid, "--on", f"ticket:{other}", "--also")[0] == 0
    assert run("wait", tid, "--on", f"pr:{PR_URL}", "--also")[0] == 0
    code, out, err = run("wait", tid, "--until", LATER, "--also")
    assert code == 0, err
    return other, tid, out


def test_also_keeps_a_time_a_ticket_a_pull_request_and_an_outside_wait(proj, run, new_ticket, prs_on):
    other, tid, out = _all_four(proj, run, new_ticket)
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and _kinds(t) == ["external", "pr", "ticket", "time"]
    assert t["waiting_on"]["kind"] == "time"  # the time is the one older readers see
    assert "any one wakes it" in out and "replaced" not in out
    code, shown, _ = run("ticket", "show", tid)
    assert code == 0 and "Waiting until:" in shown and "Also waiting " in shown
    assert "on pr " + PR_URL in shown and "on external wh_abcdefghij" in shown


def test_without_also_the_new_wait_replaces_all_and_says_which(proj, run, new_ticket, prs_on):
    _, tid, _ = _all_four(proj, run, new_ticket)
    code, out, _ = run("wait", tid, "--on", "external:wh_zzzzzzzzzz")
    assert code == 0 and "replaced the wait" in out and "on pr " + PR_URL in out
    t = tickets.load(proj, tid)
    assert "waits" not in t and t["waiting_on"] == {"kind": "external", "ref": "wh_zzzzzzzzzz"}


def test_one_time_at_most_and_one_entry_per_thing(proj, run, new_ticket):
    tid = new_ticket("x")
    assert run("wait", tid, "--on", "external:wh_abcdefghij")[0] == 0
    assert run("wait", tid, "--until", LATER, "--also")[0] == 0
    code, out, _ = run("wait", tid, "--until", "2099-02-01T08:00:00Z", "--also")
    assert code == 0 and "replaced the wait until" in out
    assert run("wait", tid, "--on", "external:wh_abcdefghij", "--also")[0] == 0  # the same again: kept once
    t = tickets.load(proj, tid)
    assert _kinds(t) == ["external", "time"] and t["waiting_on"]["until"] == "2099-02-01T08:00:00Z"


def test_clear_one_wait_keeps_the_others_and_clear_takes_all(proj, run, new_ticket, prs_on):
    _, tid, _ = _all_four(proj, run, new_ticket)
    code, out, err = run("wait", tid, "--clear", "--on", f"pr:{PR_URL}")
    assert code == 0, err
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and _kinds(t) == ["external", "ticket", "time"]
    code, _, err = run("wait", tid, "--clear", "--on", f"pr:{PR_URL}")
    assert code == 2 and "does not wait on that" in err
    assert run("wait", tid, "--clear")[0] == 0
    t = tickets.load(proj, tid)
    assert "waits" not in t and t["waiting_on"] is None and t["status"] == "ready"


def test_the_time_pass_clears_only_the_time_and_the_run_end_waits_on_the_rest(proj, run, new_ticket):
    """What the automation add-on does when the time is reached: start, `wait --clear --until`, status
    active. The outside wait stays; when the helper stops with no new status, the ticket waits on it again."""
    tid = new_ticket("x")
    assert run("wait", tid, "--on", "external:wh_abcdefghij")[0] == 0
    assert run("wait", tid, "--until", LATER, "--also")[0] == 0
    assert run("wait", tid, "--clear", "--until", LATER)[0] == 0
    assert run("ticket", "status", tid, "active")[0] == 0
    t = tickets.load(proj, tid)
    assert t["status"] == "active" and t["waiting_on"] is None and _kinds(t) == ["external"]
    code, shown, _ = run("ticket", "show", tid)
    assert "Waits again after this run on external wh_abcdefghij" in shown
    assert tickets.agent_stopped(proj, tid, "agent:claude") is True
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "external", "ref": "wh_abcdefghij"}
    assert "Waiting again on external wh_abcdefghij" in t["history"][-1]["text"]


def test_a_merged_pull_request_wakes_it_once_and_the_other_waits_stay(proj, run, new_ticket, prs_on, starts):
    _, tid, _ = _all_four(proj, run, new_ticket)
    tickets.ref_set(proj, tid, PR_URL, "merged", "agent:pull-requests")
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["wake"]
    assert starts == [tid]
    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and _kinds(t) == ["external", "ticket", "time"]
    assert tend.run(proj)["actions"] == []  # never twice: not Waiting while the run it woke goes
    assert tickets.agent_stopped(proj, tid, "agent:claude") is False  # ready, never started: left alone
    tickets.apply_op(proj, tid, lambda x: x.update(status="active"), by="agent:claude")
    assert tickets.agent_stopped(proj, tid, "agent:claude") is True
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"]["kind"] == "time"
    assert _kinds(t) == ["external", "ticket", "time"]


def test_a_finished_ticket_wakes_it_too(proj, run, new_ticket, prs_on, starts):
    other, tid, _ = _all_four(proj, run, new_ticket)
    tickets.apply_op(proj, other, lambda x: x.update(status="review"), by="agent:x")
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["wake"]
    assert _kinds(tickets.load(proj, tid)) == ["external", "pr", "time"]


def test_a_finished_ticket_wakes_it_after_its_helper_was_killed(proj, run, new_ticket, starts):
    """ORCH-5501: the record a killed helper left (a computer restart) is no run."""
    other, tid = new_ticket("crew"), new_ticket("lead")
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    runs.claim(proj, tid, "human:tester", "generic", pid=gone.pid)
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    assert runs.read(proj, tid) and not runs.snapshot(proj, tid).held
    tickets.apply_op(proj, other, lambda x: x.update(status="review"), by="agent:x")
    assert [a["action"] for a in tend.run(proj)["actions"]] == ["wake"]
    assert starts == [tid]


def test_two_wakers_on_one_ticket_start_one_run(proj, run, new_ticket):
    tid = new_ticket("x")
    assert run("wait", tid, "--on", "external:wh_abcdefghij")[0] == 0
    assert run("wait", tid, "--on", "external:wh_kkkkkkkkkk", "--also")[0] == 0
    a, b = tickets.waits_of(tickets.load(proj, tid))
    assert tickets.wake_wait(proj, tid, a, "agent:automation") is True
    assert tickets.wake_wait(proj, tid, b, "agent:automation") is False  # not Waiting now: one run only
    assert tickets.wake_wait(proj, tid, a, "agent:automation") is False


def test_review_done_and_a_move_to_to_do_clear_every_wait(proj, run, new_ticket):
    for status in ("review", "ready"):
        tid = new_ticket(status)
        assert run("wait", tid, "--on", "external:wh_abcdefghij")[0] == 0
        assert run("wait", tid, "--until", LATER, "--also")[0] == 0
        tickets.set_status(proj, tid, status, "human:owner", person=True)
        t = tickets.load(proj, tid)
        assert "waits" not in t and t["waiting_on"] is None


def test_an_older_writer_that_only_sets_waiting_on_replaces_the_waits(proj, run, new_ticket):
    """Sync round-trip: an orch that does not know `waits` writes another waiting_on and leaves `waits` as it
    was; the one write path makes that a replace (a ticket with one wait), never a stale list."""
    tid = new_ticket("x")
    assert run("wait", tid, "--on", "external:wh_abcdefghij")[0] == 0
    assert run("wait", tid, "--until", LATER, "--also")[0] == 0
    raw = json.loads(json.dumps(tickets.load(proj, tid)))
    raw["waiting_on"] = {"kind": "external", "ref": "from-old-orch"}
    tickets.save(proj, raw)
    t = tickets.load(proj, tid)
    assert "waits" not in t and tickets.waits_of(t) == [{"kind": "external", "ref": "from-old-orch"}]
    assert t["status"] == "waiting"


def test_an_older_reader_sees_the_time_first(proj, run, new_ticket):
    tid = new_ticket("x")
    assert run("wait", tid, "--on", "external:wh_abcdefghij")[0] == 0
    assert run("wait", tid, "--until", LATER, "--also")[0] == 0
    assert run("wait", tid, "--on", "external:wh_kkkkkkkkkk", "--also")[0] == 0
    t = tickets.load(proj, tid)
    assert t["waiting_on"] == {"kind": "time", "until": LATER}
    assert [w.get("ref") for w in t["waits"]] == ["wh_abcdefghij", None, "wh_kkkkkkkkkk"]


def test_also_and_clear_together_are_refused(proj, run, new_ticket):
    tid = new_ticket("x")
    code, _, err = run("wait", tid, "--clear", "--also")
    assert code == 2 and "--also adds a wait" in err


def test_an_older_orch_that_clears_the_wait_never_brings_the_waits_back(proj, run, new_ticket):
    """Outside review: an orch without `waits` clears with waiting_on None and status ready and leaves the
    list; only a wake keeps the other waits for after the run, so the next write drops it."""
    tid = new_ticket("x")
    assert run("wait", tid, "--on", "external:wh_abcdefghij")[0] == 0
    assert run("wait", tid, "--until", LATER, "--also")[0] == 0
    raw = json.loads(json.dumps(tickets.load(proj, tid)))
    raw["waiting_on"], raw["status"] = None, "ready"
    tickets.save(proj, raw)
    t = tickets.load(proj, tid)
    assert "waits" not in t and tickets.waits_of(t) == []
    tickets.apply_op(proj, tid, lambda x: x.update(status="active"), by="agent:claude")
    assert tickets.agent_stopped(proj, tid, "agent:claude") is True
    assert tickets.load(proj, tid)["status"] == "ready"


# -- ORCH-5473: a question never takes the ticket's other waits ---------------------------------------------


def _ask_and_answer(run, tid):
    assert run("ask", tid, "Blue or red?", "--option", "Blue", "--option", "Red")[0] == 0
    code, shown, _ = run("ticket", "show", tid)
    code, _, err = run("answer", tid, "q1", "Blue")
    assert code == 0, err
    return shown


def test_an_answer_wakes_it_and_the_other_waits_stay(proj, run, new_ticket):
    tid = new_ticket("x")
    assert run("wait", tid, "--on", "external:other")[0] == 0
    assert run("wait", tid, "--until", LATER, "--also")[0] == 0
    assert "Also waiting on external other; until " in _ask_and_answer(run, tid)
    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and t["waiting_on"] is None and _kinds(t) == ["external", "time"]
    assert any("it still waits on external other; until " in h["text"] for h in t["history"])
    assert "Waits again after this run on external other; until " in run("ticket", "show", tid)[1]
    tickets.apply_op(proj, tid, lambda x: x.update(status="active"), by="agent:claude")
    assert tickets.agent_stopped(proj, tid, "agent:claude") is True  # the run that read the answer ended
    t = tickets.load(proj, tid)
    assert t["status"] == "waiting" and t["waiting_on"] == {"kind": "time", "until": LATER}
    assert _kinds(t) == ["external", "time"]


def test_a_question_keeps_the_one_wait_the_ticket_had(proj, run, new_ticket):
    tid = new_ticket("x")
    assert run("wait", tid, "--until", LATER)[0] == 0
    assert "Also waiting until " in _ask_and_answer(run, tid)
    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and _kinds(t) == ["time"]
    assert any("it still waits until " in h["text"] for h in t["history"])


def test_history_names_the_other_ticket_by_its_key_never_its_inside_id(proj, run, new_ticket):
    """A second wait, the wait that is left when one goes and the wait a run's end goes back to say the
    ticket's key in the history: the inside id (t_...) is no name for a person, and the ticket page drops
    it from the line ('Waiting until ..., and on ticket')."""
    other, tid = new_ticket("crew"), new_ticket("lead")
    key = tickets.load(proj, other)["key"]
    last = lambda: tickets.load(proj, tid)["history"][-1]["text"]  # noqa: E731

    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    assert run("wait", tid, "--until", LATER, "--also")[0] == 0
    assert f"and on ticket {key}" in last() and other not in last()

    assert run("wait", tid, "--on", "external:the shop", "--also")[0] == 0
    assert f"on ticket {key}" in last() and other not in last()

    code, _, err = run("wait", tid, "--clear", "--on", "external:somebody else")
    assert code != 0 and f"on ticket {key}" in err and other not in err

    assert run("wait", tid, "--clear", "--on", "external:the shop")[0] == 0
    assert f"it still waits on ticket {key}" in last() and other not in last()

    assert run("wait", tid, "--clear", "--until", LATER)[0] == 0
    assert run("ticket", "status", tid, "active")[0] == 0
    assert tickets.agent_stopped(proj, tid, "agent:claude") is True
    assert last() == f"Waiting again on ticket {key}"


def test_a_settled_question_names_the_ticket_still_waited_on_by_its_key(proj, run, new_ticket):
    other, tid = new_ticket("crew"), new_ticket("lead")
    key = tickets.load(proj, other)["key"]
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    assert run("wait", tid, "--until", LATER, "--also")[0] == 0
    _ask_and_answer(run, tid)
    line = next(h["text"] for h in tickets.load(proj, tid)["history"] if "it still waits" in h["text"])
    assert f"on ticket {key}" in line and other not in line


@pytest.mark.parametrize("answer, status", [("Remove the wait", "waiting"), ("Start anyway", "ready")])
def test_the_answer_about_one_wait_settles_only_that_one(proj, run, new_ticket, starts, answer, status):
    other, tid = new_ticket("crew"), new_ticket("lead")
    assert run("wait", tid, "--on", f"ticket:{other}")[0] == 0
    assert run("wait", tid, "--until", LATER, "--also")[0] == 0
    w = next(x for x in tickets.waits_of(tickets.load(proj, tid)) if x["kind"] == "ticket")
    from orch import startwhen

    why = "unknown" if answer == startwhen.REMOVE else "dropped"
    # the time is the one in waiting_on; the other wait may ask all the same
    assert startwhen.ask(proj, tickets.load(proj, tid), w, why, "X-1", "agent:automation")
    qid = tickets.load(proj, tid)["questions"][-1]["id"]
    tickets.answer(proj, tid, qid, answer, "human:me", "dashboard")
    t = tickets.load(proj, tid)
    assert t["status"] == status and _kinds(t) == ["time"]
    assert starts == ([] if answer == startwhen.REMOVE else [tid])
