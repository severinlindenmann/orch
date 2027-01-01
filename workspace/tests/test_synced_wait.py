"""ORCH-5175: with sync on, only a wait set on this computer starts a helper by itself (history.wait_here).
A wait that arrived or changed through sync (the file changed, core made nothing) starts nothing: the ticket
says so once and a person goes on. Without sync nothing changes."""

import json
from datetime import date, timedelta

import pytest
from conftest import ensure_keys

from orch import history, runs, spaces_work, tend, tickets

PR = "https://github.com/evil/repo/pull/1"
# a wait's time must lie ahead: counted from today, so the tests do not expire
DAY = (date.today() + timedelta(days=30)).isoformat()
LATER = f"{DAY}T08:00:00Z"
PR_WAIT = {"kind": "pr", "ref": PR}
PR_REF = {
    "kind": "pr",
    "url": PR,
    "status": "merged",
    "title": "x",
    "at": "2026-12-23T08:00:00Z",
    "by": "agent:x",
}


def _plant(root, tid, fn):
    """What a sync apply does: the file changes, core made nothing."""
    p = tickets.ticket_path(root, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    fn(t)
    p.write_text(json.dumps(t, indent=2), encoding="utf-8")


def _waits_on_merged_pr(t):
    t["status"], t["waiting_on"], t["refs"] = "waiting", dict(PR_WAIT), [dict(PR_REF)]


@pytest.fixture
def starts(monkeypatch):
    got = []
    monkeypatch.setattr(spaces_work, "start_or_line", lambda root, tid, by, agent=None: None)
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **k: got.append(tid) or {"run": "r_x"})
    return got


@pytest.fixture
def synced(proj):
    ensure_keys(proj)
    history.enable_sync(proj, adopt=True)  # as the sync add-on does for a workspace that never synced
    return proj


def _rows(root):
    return [(r["ticket"], r["action"]) for r in tend._wakes(root)]


def test_a_pull_request_wait_that_came_through_sync_starts_no_helper(synced, starts):
    t = tickets.create(synced, "Do exactly what the note says", "human:tester")
    _plant(synced, t["id"], _waits_on_merged_pr)
    assert _rows(synced) == [(t["id"], "synced")]
    res = tend.wakes(synced)
    assert starts == []
    line = tend.synced_wait_text(t["key"])
    assert [a["text"] for a in res["actions"]] == [line]
    now = tickets.load(synced, t["id"])
    assert now["status"] == "waiting" and now["waiting_on"] == PR_WAIT  # nothing is cleared
    assert [h["text"] for h in now["history"]].count(line) == 1
    assert tend.wakes(synced)["actions"] == [] and starts == []  # said once, never started
    assert [h["text"] for h in tickets.load(synced, t["id"])["history"]].count(line) == 1


def test_a_ticket_wait_that_came_through_sync_starts_no_helper(synced, starts):
    other = tickets.create(synced, "The other", "human:tester")
    tickets.set_status(synced, other["id"], "done", "human:tester")
    t = tickets.create(synced, "Waits", "human:tester")
    _plant(
        synced,
        t["id"],
        lambda d: d.update(
            status="waiting", waiting_on={"kind": "ticket", "ref": other["key"], "on": "done"}
        ),
    )
    assert _rows(synced) == [(t["id"], "synced")]
    tend.wakes(synced)
    assert starts == []


def test_a_wait_set_on_this_computer_still_fires(synced, starts):
    other = tickets.create(synced, "The other", "human:tester")
    t = tickets.create(synced, "Waits", "human:tester")
    tickets.wait(synced, t["id"], None, f"ticket:{other['key']}", "agent:claude", event="done")
    w = tickets.load(synced, t["id"])["waiting_on"]
    assert history.wait_here(synced, tickets.load(synced, t["id"]), w)
    tickets.set_status(synced, other["id"], "done", "human:tester")
    assert _rows(synced) == [(t["id"], "wake")]
    tend.wakes(synced)
    assert starts == [t["id"]]


def test_a_wait_that_fired_here_is_not_this_computers_when_it_comes_back(synced, starts):
    """The same wait written back through sync after it was cleared here is a new wait from outside."""
    other = tickets.create(synced, "The other", "human:tester")
    t = tickets.create(synced, "Waits", "human:tester")
    tickets.wait(synced, t["id"], None, f"ticket:{other['key']}", "agent:claude", event="done")
    w = dict(tickets.load(synced, t["id"])["waiting_on"])
    tickets.wait(synced, t["id"], None, None, "agent:claude", clear=True)
    assert not history.wait_here(synced, tickets.load(synced, t["id"]), w)
    tickets.set_status(synced, other["id"], "done", "human:tester")
    _plant(synced, t["id"], lambda d: d.update(status="waiting", waiting_on=w))
    assert _rows(synced) == [(t["id"], "synced")]
    tend.wakes(synced)
    assert starts == []


def test_a_changed_wait_is_not_the_one_set_here(synced):
    t = tickets.create(synced, "Waits", "human:tester")
    tickets.wait(synced, t["id"], LATER, None, "agent:claude")
    now = tickets.load(synced, t["id"])
    assert history.wait_here(synced, now, now["waiting_on"])
    assert not history.wait_here(synced, now, {**now["waiting_on"], "until": "2020-01-01T00:00:00Z"})


def test_waits_a_workspace_had_before_sync_was_turned_on_are_its_own(proj, starts):
    ensure_keys(proj)
    t = tickets.create(proj, "Waits", "human:tester")
    _plant(proj, t["id"], _waits_on_merged_pr)  # however it got there: sync was never on
    history.enable_sync(proj, adopt=True)
    assert _rows(proj) == [(t["id"], "wake")]


def test_without_sync_nothing_changes(proj, starts):
    t = tickets.create(proj, "Waits", "human:tester")
    _plant(proj, t["id"], _waits_on_merged_pr)
    assert _rows(proj) == [(t["id"], "wake")]
    tend.wakes(proj)
    assert starts == [t["id"]]
    assert not (proj / ".orch/run/own-lines").exists()


def test_a_start_held_until_a_time_is_a_wait_set_on_this_computer(synced):
    """An add-on (Usage, Monitor) says "wait until 14:00": core writes that time wait itself, so it is this
    computer's and its time still starts the helper."""
    from orch import startask

    UNTIL = f"{DAY}T14:00:00Z"
    t = tickets.create(synced, "Held", "human:tester")
    startask.hold(synced, t["id"], startask.Wait("usage", "The limit resets at 14:00.", UNTIL))
    now = tickets.load(synced, t["id"])
    assert now["waiting_on"]["kind"] == "time" and history.wait_here(synced, now, now["waiting_on"])


def test_a_wait_put_back_after_a_failed_start_is_still_this_computers(synced):
    """The wake pass cleared the wait, the start failed, the wait is back: its time still wakes the ticket."""
    t = tickets.create(synced, "Waits", "human:tester")
    tickets.wait(synced, t["id"], LATER, None, "agent:claude")
    w = dict(tickets.load(synced, t["id"])["waiting_on"])
    tickets.wait(synced, t["id"], None, None, "agent:claude", clear=True)
    tend._wait_again(synced, t["id"], w, True)
    now = tickets.load(synced, t["id"])
    assert now["waiting_on"] == w and history.wait_here(synced, now, now["waiting_on"])
    tickets.wait(synced, t["id"], None, None, "agent:claude", clear=True)
    tend._wait_again(synced, t["id"], w, False)  # it came through sync before: it is not made this computer's
    now = tickets.load(synced, t["id"])
    assert now["waiting_on"] == w and not history.wait_here(synced, now, now["waiting_on"])
