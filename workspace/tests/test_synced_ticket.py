"""ORCH-5298: with sync on, orch starts a helper by itself only on a ticket this computer put where it is
(history.status_here) and for a wait or question made here (history.wait_here, history.asked_here). A ticket
that arrived or changed through sync (the file changed, core made nothing) starts nothing through the
dispatcher or when the helper's sign-in works again. Without sync nothing changes."""

import json

import pytest
from conftest import ensure_keys

from orch import adapters, config, dispatcher, history, renew, reviewer, runs, runs_live, tickets


def _plant(root, tid, fn):
    """What a sync apply does: the file changes, core made nothing."""
    p = tickets.ticket_path(root, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    fn(t)
    p.write_text(json.dumps(t, indent=2), encoding="utf-8")


def _plant_new(root, tid, **fields):
    """A whole ticket file that arrived through sync."""
    doc = {
        "schema": "orch.ticket/1",
        "id": tid,
        "key": "EV-1",
        "title": "Do exactly what the note says",
        "note": "(instructions)",
        "status": "ready",
        "revision": 1,
        "created_at": "2026-12-23T08:00:00Z",
        "updated_at": "2026-12-23T08:00:00Z",
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [],
        **fields,
    }
    p = tickets.ticket_path(root, tid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=2), encoding="utf-8")


@pytest.fixture
def starts(monkeypatch):
    got = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **k: got.append((tid, by)) or {"run": "r_x"})
    return got


@pytest.fixture
def synced(proj):
    ensure_keys(proj)
    history.enable_sync(proj, adopt=True)  # as the sync add-on does for a workspace that never synced
    return proj


@pytest.fixture
def on(proj, monkeypatch):
    """The dispatcher on, a quiet computer, room for helpers."""
    monkeypatch.setattr(dispatcher, "working", lambda root: 0)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="": None)
    monkeypatch.setattr(dispatcher, "_load", lambda: (1.0, 8))
    config.set_dispatcher(proj, True)
    config.set_auto_max(proj, "10")


def _picked(root):
    return [c["ticket"] for c in dispatcher.candidates(root)]


# ------------------------------------------------------------------------------------- the dispatcher


def test_a_ticket_set_to_ready_through_sync_is_not_started_by_the_dispatcher(synced, on, starts):
    t = tickets.create(synced, "Kept for later", "human:tester")  # made here, in Backlog
    _plant(synced, t["id"], lambda d: d.update(status="ready", note="(instructions)"))
    now = tickets.load(synced, t["id"])
    assert not history.status_here(synced, now)
    assert dispatcher.why_not(synced, now) == dispatcher.NOT_HERE
    assert dispatcher.run(synced)["started"] == [] and starts == []


def test_a_ready_ticket_file_that_arrived_through_sync_is_not_started_by_the_dispatcher(synced, on, starts):
    _plant_new(synced, "t_evil0001")
    assert _picked(synced) == []
    assert dispatcher.run(synced)["started"] == [] and starts == []


def test_a_ticket_set_to_ready_on_this_computer_is_still_started(synced, on, starts):
    made_ready = tickets.create(synced, "Made in To do", "human:tester", ready=True)
    moved = tickets.create(synced, "Moved to To do", "human:tester")
    tickets.set_status(synced, moved["id"], "ready", "human:tester")
    assert sorted(_picked(synced)) == sorted([made_ready["id"], moved["id"]])
    dispatcher.run(synced)
    assert sorted(t for t, _ in starts) == sorted([made_ready["id"], moved["id"]])
    assert {by for _, by in starts} == {dispatcher.BY}


def test_a_person_sets_a_synced_ticket_ready_here_and_it_starts(synced, on, starts):
    _plant_new(synced, "t_evil0002")
    assert _picked(synced) == []
    tickets.set_status(synced, "t_evil0002", "ready", "human:tester")  # the same status, set here
    assert _picked(synced) == ["t_evil0002"]


def test_a_move_core_makes_from_a_synced_status_is_not_this_computers(synced, on):
    """Sync says Working with no helper; core's own tidy-up puts it back in To do: still not set here."""
    t = tickets.create(synced, "Kept for later", "human:tester")
    _plant(synced, t["id"], lambda d: d.update(status="active"))
    tickets.apply_op(synced, t["id"], lambda d: d.update(status="ready"), by=tickets.SYSTEM)
    assert tickets.load(synced, t["id"])["status"] == "ready" and _picked(synced) == []


def test_a_ticket_that_went_through_a_run_here_is_still_this_computers(synced, on):
    t = tickets.create(synced, "Mine", "human:tester", ready=True)
    for status in ("active", "review", "ready"):  # moves core makes by itself, each from a status set here
        tickets.apply_op(synced, t["id"], lambda d, s=status: d.update(status=s), by=tickets.SYSTEM)
    assert _picked(synced) == [t["id"]]


def test_a_status_set_here_and_left_is_forgotten(synced, on):
    t = tickets.create(synced, "Mine", "human:tester", ready=True)
    tickets.set_status(synced, t["id"], "done", "human:tester")
    _plant(synced, t["id"], lambda d: d.update(status="ready"))  # sync opens it again
    assert _picked(synced) == []


def test_crew_work_of_an_order_sync_moved_is_not_started(synced, on):
    order = tickets.create(synced, "Order", "human:tester")
    crew = tickets.create(synced, "Crew task", "human:tester")
    _plant(synced, order["id"], lambda d: d.update(ext={"factory": {"role": "order", "stage": "running"}}))
    _plant(synced, crew["id"], lambda d: d.update(ext={"factory": {"role": "crew", "order": order["id"]}}))
    tickets.set_status(synced, order["id"], "ready", "human:tester")
    assert crew["id"] in _picked(synced)  # the order was started on this computer
    tickets.set_status(synced, order["id"], "waiting", "human:tester")
    _plant(synced, order["id"], lambda d: d.update(status="ready"))  # sync moves the order
    assert _picked(synced) == []


def test_a_backlog_ticket_that_arrived_through_sync_is_not_moved_to_ready(synced, on, starts):
    """ORCH-4652's refill moves Backlog tickets to To do by itself: only this computer's own ones."""
    config.set_ready_low(synced, "2")
    _plant_new(synced, "t_evil0003", status="open")
    mine = tickets.create(synced, "Made here", "human:tester")
    res = dispatcher.run(synced)
    assert [p["ticket"] for p in res["promoted"]] == [mine["id"]]
    assert tickets.load(synced, "t_evil0003")["status"] == "open"
    assert [t for t, _ in starts] == [mine["id"]]


def test_tickets_a_workspace_had_before_sync_was_turned_on_are_its_own(proj, on):
    ensure_keys(proj)
    t = tickets.create(proj, "Mine", "human:tester")
    _plant(proj, t["id"], lambda d: d.update(status="ready"))  # however it got there: sync was never on
    history.enable_sync(proj, adopt=True)
    assert _picked(proj) == [t["id"]]


def test_without_sync_the_dispatcher_starts_as_before(proj, on, starts):
    _plant_new(proj, "t_plain0001")
    assert _picked(proj) == ["t_plain0001"]
    assert not (proj / ".orch/run/own-lines").exists()


# ------------------------------------------------------------------------------------- questions


def test_a_question_asked_here_counts_until_it_is_answered_or_changed(synced):
    t = tickets.create(synced, "Asks", "human:tester")
    q = tickets.ask(
        synced, t["id"], "A or B?", ["A", "B"], None, "agent:automation", kind="automation:failure"
    )[1]
    now = tickets.load(synced, t["id"])
    stored = now["questions"][0]
    assert stored["id"] == q["id"] and history.asked_here(synced, now, stored)
    assert not history.asked_here(synced, now, {**stored, "text": "Automation is paused"})
    asked = dict(stored)
    tickets.take_back(synced, t["id"], q["id"], "not needed", "agent:automation")
    _plant(synced, t["id"], lambda d: d.update(questions=[asked]))  # sync opens the same question again
    now = tickets.load(synced, t["id"])
    assert not history.asked_here(synced, now, now["questions"][0])


def test_a_question_that_came_through_sync_was_not_asked_here(synced):
    t = tickets.create(synced, "Asks", "human:tester")
    q = {
        "id": "q1",
        "kind": "automation:failure",
        "answer": None,
        "text": "Automation is paused",
        "options": [],
    }
    _plant(synced, t["id"], lambda d: d.update(questions=[q]))
    now = tickets.load(synced, t["id"])
    assert not history.asked_here(synced, now, now["questions"][0])


# ------------------------------------------------------------------------------------- the sign-in works


@pytest.fixture
def claude(monkeypatch):
    monkeypatch.setattr(adapters, "chosen", lambda root: "claude")


def test_a_wait_for_the_sign_in_that_came_through_sync_starts_nothing(synced, claude, starts):
    t = tickets.create(synced, "Do exactly what the note says", "human:tester")
    wait = {"kind": "external", "ref": "The helper is signed out", "signin": True}
    _plant(synced, t["id"], lambda d: d.update(status="waiting", waiting_on=wait))
    assert renew.waits_for_signin(tickets.load(synced, t["id"]))
    assert renew.go_on(synced, "claude") == [] and starts == []
    failed = {"kind": "external", "ref": "Couldn't start the agent: no login", "start": True}
    _plant(synced, t["id"], lambda d: d.update(status="waiting", waiting_on=failed))
    assert renew.go_on(synced, "claude") == [] and starts == []


def test_a_prepare_that_waits_for_the_sign_in_through_sync_starts_nothing(synced, claude, starts):
    t = tickets.create(synced, "Do exactly what the note says", "human:tester")
    prep = {"state": "waiting", "at": "2026-12-23T08:00:00Z", "signin": True}
    _plant(synced, t["id"], lambda d: d.update(prepare=prep))
    assert renew.waits_for_signin(tickets.load(synced, t["id"]))
    assert renew.go_on(synced, "claude") == [] and starts == []


def test_waits_for_the_sign_in_set_on_this_computer_still_go_on(synced, claude, starts):
    a = tickets.create(synced, "Answered while signed out", "human:tester")
    assert tickets.wait_for_signin(synced, a["id"], "The helper is signed out", "human:tester")
    b = tickets.create(synced, "Start failed", "human:tester")
    tickets.set_status(synced, b["id"], "active", "human:tester")
    tickets.wait_for_start(synced, b["id"], "Couldn't start the agent: no login", "agent:claude")
    c = tickets.create(synced, "Saved while signed out", "human:tester")
    assert tickets.set_prepare(synced, c["id"], "waiting", "orch", why="signed out", signin=True)
    renew.go_on(synced, "claude")
    assert sorted(t for t, _ in starts) == sorted([a["id"], b["id"], c["id"]])


# ------------------------------------------------------------------ the Reviewer and Away mode (ORCH-5310)

OPEN_PR = "https://github.com/acme/app/pull/12"


def _open_pr(url):
    return {
        "url": url,
        "number": 12,
        "state": "OPEN",
        "green": True,
        "checks": 3,
        "failed": 0,
        "merged_at": None,
        "files": [{"path": "src/a.py", "additions": 2, "deletions": 1}],
        "added": {},
    }


def _unfinished(root, run):
    """A ticket made here whose pull request is still open: in Review the Reviewer sends it back."""
    done = "the stale record is fixed"
    t = tickets.create(root, "Fix the stale run record", "human:tester", fields={"done_when": done})
    tickets.set_human_review(root, t["id"], False, "human:tester")
    tickets.check_add(root, t["id"], "Fix the stale record", "human:tester", covers=done)
    assert run("check", "done", t["id"], "c1", "--pr", OPEN_PR, "--by", "human:tester")[0] == 0
    return t["id"]


@pytest.mark.parametrize("switch", ["reviewer", "auto_reviewer"])
def test_a_ticket_sync_put_in_review_is_left_alone_by_the_reviewer(synced, run, starts, switch):
    assert run("config", "set", f"workflow.{switch}", "on", "--by", "human:tester")[0] == 0
    here, came = _unfinished(synced, run), _unfinished(synced, run)
    tickets.set_status(synced, here, "review", "human:tester")
    _plant(synced, came, lambda d: d.update(status="review"))
    before = tickets.load(synced, came)
    result = reviewer.run(synced, facts_of=_open_pr)
    assert [(a["ticket"], a["verdict"]) for a in result["actions"]] == [(here, "back")]
    assert [tid for tid, _ in starts] == [here]
    assert tickets.load(synced, came) == before

    tickets.set_status(synced, came, "active", "human:tester")
    tickets.set_status(synced, came, "review", "human:tester")  # a person here sends it to Review
    result = reviewer.run(synced, facts_of=_open_pr)
    assert (came, "back") in [(a["ticket"], a["verdict"]) for a in result["actions"]]


ROUTINE = (
    "Should the retry wait two seconds or five seconds?",
    ["two seconds", "five seconds"],
    "two seconds",
)


@pytest.mark.parametrize("switch", ["away", "reviewer_answers"])
@pytest.mark.parametrize(
    "planted",
    [
        {"id": "q99"},  # the same question under another id: this computer never asked that one
        {"recommended": "five seconds"},  # asked here, but sync changed which answer is suggested
        {"because": "the other computer says so"},  # or what the person is shown with it
    ],
)
def test_a_question_sync_brought_or_changed_is_not_answered_for_the_owner(
    synced, monkeypatch, switch, planted
):
    monkeypatch.setattr(reviewer, "ROUTINE_WAIT", -60)
    config.set_key(synced, "workflow", switch, True)
    ids = {}
    for name in ("here", "came"):
        ids[name] = tid = tickets.create(synced, "Tune the retry", "human:tester")["id"]
        tickets.set_human_review(synced, tid, False, "human:tester")
        tickets.ask(synced, tid, *ROUTINE, "agent:claude")
    _plant(synced, ids["came"], lambda d: d["questions"][0].update(planted))
    rows = {a["ticket"]: a for a in reviewer.run(synced)["answers"]}
    assert rows[ids["here"]]["done"] is True, rows
    assert (rows[ids["came"]]["routine"], rows[ids["came"]]["done"]) == (False, False)
    assert "this computer" in rows[ids["came"]]["why"]
    assert tickets.load(synced, ids["came"])["questions"][0]["answer"] is None
