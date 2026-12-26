"""Never more work than can be finished (ORCH-5931, ORCH-5932): caps on findings and Review cards, and no new
build by itself while the merge queue is long. Every number can be changed, and `none` turns a limit off."""

import time

import pytest

from orch import config, dispatcher, mergequeue, runs, runs_live, startwhen, tend, tickets, worklimits
from orch.errors import Refused

URL = "https://github.com/acme/app/pull/{}"


@pytest.fixture
def helper(proj, monkeypatch):
    """Commands run as a helper started by orch on a ticket."""

    def on(tid):
        monkeypatch.setenv("ORCH_RUN", "r_abc12345")
        monkeypatch.setenv("ORCH_TICKET", tid)

    return on


@pytest.fixture
def queue(monkeypatch):
    """The merge queue of the add-on, with this many pull requests waiting in it."""
    state = {"n": 0, "reads": 0}

    def snapshot(self):
        state["reads"] += 1
        if state["n"] is None:
            raise Refused("The merge queue could not be read.")
        return {
            "bases": ["main"],
            "entries": [{"url": URL.format(i), "state": "waiting"} for i in range(state["n"])],
        }

    monkeypatch.setattr(mergequeue.Queue, "snapshot", property(snapshot))
    monkeypatch.setattr(mergequeue.Queue, "provider", {"name": "x"})
    return state


@pytest.fixture
def starts(monkeypatch):
    calls = []
    monkeypatch.setattr(
        runs, "start", lambda root, tid, by, **kw: calls.append(tid) or {"run": "r_1", "notes": []}
    )
    monkeypatch.setattr(dispatcher, "working", lambda root: 0)
    monkeypatch.setattr(dispatcher, "_load", lambda: (1.0, 8))
    for name in ("_pressure", "_full"):
        monkeypatch.setattr(runs_live, name, lambda root: None)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="": None)
    return calls


def _new(proj, title="Work", ready=True, **fields):
    t = tickets.create(proj, title, "human:tester", ready=ready)
    if fields:
        t.update(fields)
        tickets.save(proj, t)
    return t["id"]


def _found(proj, job, n, status="open"):
    for i in range(n):
        t = tickets.create(proj, f"Finding {i}", "agent:x", found_on=job)
        if status != "open":
            t["status"] = status
            tickets.save(proj, t)


# ---------------------------------------------------------------- findings (ORCH-5931)


def test_a_job_makes_at_most_eight_findings(proj, run, helper):
    job = _new(proj)
    helper(job)
    for i in range(8):
        assert run("ticket", "new", f"Found {i}", "--by", "agent:x")[0] == 0
    code, _, err = run("ticket", "new", "One more", "--by", "agent:x")
    assert code == 2 and "8" in err and "--parent" in err and "orch log" in err
    made = [t for t in tickets.list_all(proj) if t.get("found_on") == job]
    assert len(made) == 8
    # its own sub-tickets are the job's plan, not findings
    assert run("ticket", "new", "Part", "--parent", job, "--by", "agent:x")[0] == 0


def test_another_jobs_findings_and_yesterdays_do_not_count(proj, run, helper):
    job, other = _new(proj), _new(proj)
    _found(proj, other, 8)
    _found(proj, job, 8)
    helper(job)
    assert run("ticket", "new", "Now", "--by", "agent:x")[0] == 2
    worklimits.refuse_finding(proj, job, now=time.time() + 25 * 3600)  # a repeating job starts anew each day


def test_no_new_finding_while_more_than_fifty_are_unstarted(proj, run, helper):
    config.set_work_limit(proj, "findings_unstarted", "3")
    _found(proj, _new(proj), 3)
    helper(_new(proj))
    assert run("ticket", "new", "Fourth", "--by", "agent:x")[0] == 0
    code, _, err = run("ticket", "new", "Fifth", "--by", "agent:x")
    assert code == 2 and "4 findings" in err
    t = next(t for t in tickets.list_all(proj) if t["title"] == "Fourth")
    t["status"] = "done"
    tickets.save(proj, t)
    assert run("ticket", "new", "Fifth", "--by", "agent:x")[0] == 0


def test_a_person_the_chat_and_a_session_without_a_job_are_never_capped(proj, run, helper, monkeypatch):
    config.set_work_limit(proj, "findings_per_job", "1")
    for i in range(3):  # an agent tool in the person's own terminal: no job of orch's
        assert run("ticket", "new", f"Asked {i}", "--by", "agent:x")[0] == 0
    chat = _new(proj, general=True)
    helper(chat)
    for i in range(3):
        assert run("ticket", "new", f"From chat {i}", "--by", "agent:x")[0] == 0
    assert not [t for t in tickets.list_all(proj) if t.get("found_on")]


# ---------------------------------------------------------------- Review cards (ORCH-5931)


def _ask(run, tid, text, *more):
    return run("ask", tid, text, "--option", "Yes", "--option", "No", "--recommend", "Yes", *more)


def test_at_most_thirty_cards_wait_on_review(proj, run, queue):
    config.set_work_limit(proj, "review_cards", "2")
    a, b, c = _new(proj), _new(proj), _new(proj)
    assert _ask(run, a, "Use blue for the title?", "--by", "agent:x")[0] == 0
    _new(proj, status="review")  # a finished ticket waits there too
    code, _, err = _ask(run, b, "Use green for the title?", "--by", "agent:x")
    assert code == 2 and "2 cards" in err and "orch wait" in err
    assert not tickets.load(proj, b)["questions"]
    assert run("wait", b, "--until", err.split("--until ")[1].split()[0])[0] == 0  # the way out works
    assert _ask(run, a, "Use blue for the title?", "--by", "agent:x")[0] == 0  # the same one: no new card
    assert _ask(run, c, "Use red for the title?", "--by", "human:tester")[0] == 0  # a person's own


# ---------------------------------------------------------------- long merge queue (ORCH-5932)


def _dispatch(proj, **kw):
    config.set_dispatcher(proj, True)
    config.set_auto_max(proj, "10")
    return dispatcher.run(proj, now=time.time(), **kw)


def test_with_a_long_queue_no_build_starts_by_itself(proj, starts, queue):
    build = _new(proj, "Add a search box")
    queue["n"] = 31
    res = _dispatch(proj)
    assert starts == [] and res["builds_held"] == {"waiting": 31, "limit": 30, "tickets": 1}
    assert "31 pull requests wait to merge" in dispatcher.text(res)
    queue["n"] = 30
    _dispatch(proj)
    assert starts == [build]


def test_reviews_cause_finding_and_begun_work_go_on(proj, starts, queue, monkeypatch):
    monkeypatch.setattr(dispatcher, "MAX_STARTS", 10)
    queue["n"] = 99
    go = [
        _new(proj, "Security review: pull request #12"),
        _new(proj, "Review of the import"),
        _new(proj, "Investigate orch report r-1"),
        _new(proj, "Find the cause of the slow start"),
        _new(proj, "Three looks for Home", kind={"name": "draft", "by": "agent:x"}),
        _new(proj, "Half done", started=True),
        _new(proj, "Its pull request is red", refs=[{"id": "r1", "kind": "github-pr", "url": URL.format(1)}]),
    ]
    _new(proj, "Review page: a new filter")
    _new(proj, "Investigate button", kind={"name": "feature", "by": "agent:x"})
    _dispatch(proj)
    assert sorted(starts) == sorted(go)


def test_an_unreadable_queue_no_queue_and_none_hold_nothing(proj, starts, queue):
    _new(proj, "One")
    queue["n"] = None
    _dispatch(proj)
    queue["n"] = 99
    config.set_work_limit(proj, "queue_builds", "none")
    _dispatch(proj)
    assert len(starts) == 2


def test_the_queue_is_read_only_when_a_build_could_start(proj, starts, queue):
    _new(proj, "Review of the import")
    _dispatch(proj)
    assert queue["reads"] == 0


def test_a_build_waiting_on_another_ticket_starts_when_the_queue_is_short(proj, starts, queue):
    other = _new(proj, "First")
    tid = tickets.create(proj, "Second", "human:t", waiting_on=startwhen.value(other, startwhen.DEFAULT))[
        "id"
    ]
    t = tickets.load(proj, other)
    t["status"] = "done"
    tickets.save(proj, t)
    queue["n"] = 31
    tend.run(proj)
    assert starts == [] and tickets.load(proj, tid)["status"] == "waiting"
    queue["n"] = 3
    tend.run(proj)
    assert starts == [tid]


def test_a_start_the_person_clicks_still_runs(proj, queue, monkeypatch):
    """runs.start, where every click ends, never asks for the queue."""
    queue["n"] = 99
    assert runs_live._held(proj, "human:tester") is None
    assert queue["reads"] == 0
    item_ok, why = worklimits.may_build(proj, tickets.load(proj, _new(proj, "Build it")))
    assert not item_ok and "99 pull requests wait to merge" in why


# ---------------------------------------------------------------- the settings


@pytest.mark.parametrize(
    "key,default",
    [("findings_per_job", 8), ("findings_unstarted", 50), ("review_cards", 30), ("queue_builds", 30)],
)
def test_the_limits_can_be_changed_and_only_a_person_widens(proj, run, key, default):
    name = f"workflow.{key}"
    assert run("config", "get", name)[1].strip() == str(default)
    assert run("config", "set", name, str(default - 1), "--by", "agent:x")[0] == 0
    for wide in (str(default + 1), "none"):
        code, _, err = run("config", "set", name, wide, "--by", "agent:x")
        assert code == 2 and "Only a person raises" in err
        assert run("config", "set", name, wide, "--by", "human:owner")[0] == 0
        assert run("config", "get", name)[1].strip() == wide
        run("config", "set", name, "1", "--by", "human:owner")
    for bad in ("-1", "x", "1001", "0"):
        assert run("config", "set", name, bad, "--by", "human:owner")[0] == 2


def test_in_force_only_with_every_limit_on(proj):
    assert worklimits.in_force(proj)
    config.set_work_limit(proj, "queue_builds", "none")
    assert not worklimits.in_force(proj)
