"""ORCH-4920: the helper line stands still when tickets wait, a place is free and nobody started for 15
minutes."""

import json
import time

import pytest

from orch import addons, brake, config, counts, holders, runs, runs_live, standstill, startask, watchdog

HOUR = 3600


@pytest.fixture(autouse=True)
def calm(monkeypatch):
    """This computer's own load and disk say nothing here."""
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "line_hold", lambda root, tid: None)


def _queue(proj, tid, by="agent:tend", ago=0):
    runs_live._queue_for_slot(proj, tid, by, "Start when a slot is free.")
    if ago:
        items = runs._pending_read(proj, tid)
        for i in items:
            i["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - ago))
        with runs.locked(proj, tid):
            runs._pending_write(proj, tid, items)
        runs_live._SLOT_ITEMS.clear()


def _started(monkeypatch, *ago):
    now = time.time()
    recs = [
        {
            "ticket": f"t_run{i:04}",
            "run": f"r_{i}",
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - a)),
        }
        for i, a in enumerate(ago)
    ]
    monkeypatch.setattr(runs_live, "records", lambda root: recs)


def _stands(proj):
    return (runs_live.line_status(proj) or {}).get("stands")


def test_words():
    assert [standstill.words(s) for s in (30, 40 * 60, 100 * 60, 2 * HOUR, 19.4 * HOUR, 73 * HOUR)] == [
        "under 1 min", "40 min", "1 h 40 min", "2 h", "19 h", "3 days",
    ]  # fmt: skip
    assert [standstill.short(s) for s in (12 * 60, 3 * HOUR + 600)] == ["12 min", "3 h"]


def test_the_line_stands_with_how_long_how_many_and_the_reason(proj, new_ticket, monkeypatch):
    config.set_key(proj, "workspace", "auto_max", 6)
    a, b = new_ticket("a"), new_ticket("b")
    _queue(proj, a, ago=2 * HOUR)
    _queue(proj, b)
    _started(monkeypatch, 100 * 60 + 5, 5 * HOUR)
    monkeypatch.setattr(runs_live, "line_hold", lambda root, tid: "other helpers are just starting")
    monkeypatch.setattr(runs_live, "auto_alive", lambda root: [{}] * 4)
    up = _stands(proj)
    assert up["title"] == "No helper has started for 1 h 40 min."
    assert up["text"] == (
        "2 tickets wait in line · 2 of 6 places are free · orch says: other helpers are just starting"
    )
    assert (up["next"], up["waiting"]) == (a, 2)


@pytest.mark.parametrize(
    "wait,start,stands", [(14, 300, False), (16, 300, True), (300, 14, False), (300, 16, True)]
)
def test_fifteen_minutes_from_the_last_start_or_the_first_in_line(
    proj, new_ticket, monkeypatch, wait, start, stands
):
    _queue(proj, new_ticket("a"), ago=wait * 60)
    _started(monkeypatch, start * 60)
    assert bool(_stands(proj)) is stands
    if stands:
        assert "for 16 min" in _stands(proj)["title"]


def test_a_full_house_a_pause_or_a_session_outside_orch_is_no_standstill(proj, new_ticket, monkeypatch):
    tid = new_ticket("a")
    _queue(proj, tid, ago=HOUR)
    _started(monkeypatch, HOUR)
    assert _stands(proj)
    with monkeypatch.context() as m:  # orch's own limit is reached: the line waits as it should
        m.setattr(runs_live, "auto_alive", lambda root: [{}] * config.auto_max(proj))
        assert _stands(proj) is None
    with monkeypatch.context() as m:
        m.setattr(runs_live, "_full", lambda root: 3)
        assert runs_live.line_status(proj)["limit"] == 3 and _stands(proj) is None
    with monkeypatch.context() as m:
        m.setattr(brake, "paused", lambda root: {"by": "human:pat"})
        assert _stands(proj) is None
    with monkeypatch.context() as m:
        m.setattr(holders, "holder", lambda root, t, now=None: {"by": "x"})
        assert _stands(proj) is None


def test_a_persons_own_start_is_not_held_by_orchs_own_limit(proj, new_ticket, monkeypatch):
    _queue(proj, new_ticket("a"), by="human:pat", ago=HOUR)
    _started(monkeypatch, HOUR)
    monkeypatch.setattr(runs_live, "auto_alive", lambda root: [{}] * 9)
    assert "places" not in _stands(proj)["text"]  # no limit set: nothing to count


def test_the_blocked_number_counts_it(proj, new_ticket, monkeypatch):
    before = counts.now(proj)["blocked"]["count"]
    _queue(proj, new_ticket("a"), ago=HOUR)
    _started(monkeypatch, HOUR)
    got = counts.now(proj)["blocked"]
    assert got["count"] == before + 1
    assert [i["text"] for i in got["items"] if i["kind"] == "line"] == ["No helper has started for 1 h."]


def test_orch_status_says_both_lines(proj, run, new_ticket, monkeypatch):
    check = {"label": "Merge queue", "fails": "x", "args": ["queue", "standstill"], "status": True}
    other = {"label": "Slow", "fails": "x", "args": ["queue", "base-check"]}
    monkeypatch.setattr(
        addons, "active_manifests", lambda root: {"beta": {"background": False, "watch": [other, check]}}
    )
    new_ticket("first")  # the folder is a workspace now
    asked, answer = [], [0, "6 waiting, last merge 12 min ago\n"]

    def orch(argv, root, timeout=None):
        asked.append(argv)
        return tuple(answer)

    monkeypatch.setattr("orch.selfcheck.run_orch", orch)
    monkeypatch.setattr(counts, "working_now", lambda root: 4)
    out = run("status")[1]
    assert "Helpers: 4 working\n" in out and "Merge queue: 6 waiting, last merge 12 min ago" in out
    assert asked == [["beta", "queue", "standstill"]]  # only the check that says status = true
    _queue(proj, new_ticket("a"), ago=HOUR)
    _started(monkeypatch, HOUR)
    answer[:] = [1, "The merge queue has merged nothing for 3 h."]
    out = run("status")[1]
    assert "Helpers: No helper has started for 1 h. 1 ticket waits in line" in out
    assert "Merge queue: The merge queue has merged nothing for 3 h." in out
    answer[:] = [124, ""]  # no answer in time: no line, never an error
    assert "Merge queue" not in run("status")[1]
    asked.clear()
    json.loads(run("status", "--json")[1])
    assert asked == []  # the switcher reads it often: no child is started


def test_the_watchdog_reads_the_same_line(proj, new_ticket, monkeypatch):
    monkeypatch.setattr(standstill, "passes_by_itself", lambda root: False)
    _queue(proj, new_ticket("a"), ago=HOUR)
    _started(monkeypatch, HOUR)
    seen, unknown = watchdog.look_now(proj, [], lambda argv, root: (0, "fine"))
    mine = [p for p in seen if p["key"] == "line:helpers"]
    assert mine and mine[0]["title"].startswith("No helper has started for 1 h. 1 ticket waits in line")
    monkeypatch.setattr(standstill, "passes_by_itself", lambda root: True)  # a usage limit, a busy computer
    seen, unknown = watchdog.look_now(proj, [], lambda argv, root: (0, "fine"))
    assert "line:" in unknown and not [p for p in seen if p["key"].startswith("line:")]


def test_a_line_an_add_on_holds_passes_by_itself(proj, new_ticket, monkeypatch):
    """Monitor says "Processor overloaded" (ORCH-4807): one more helper would make it worse."""
    monkeypatch.setattr("orch.limitstop.held_words", lambda root, src=None: None)
    monkeypatch.setattr("orch.dispatcher.budget_hold", lambda root: None)
    monkeypatch.setattr(runs_live, "_load_words", lambda: None)
    monkeypatch.setattr("orch.procs.helpers_busy", lambda root: None)
    held, free = new_ticket("a"), new_ticket("b")
    _queue(proj, held, ago=HOUR)
    assert not standstill.passes_by_itself(proj)
    startask.hold(proj, held, startask.Wait("hello", "Processor overloaded", None))
    assert runs_live.waiting_line(proj) and standstill.passes_by_itself(proj)
    _queue(proj, free, ago=HOUR)  # one in line that nobody holds: that one should have started
    assert not standstill.passes_by_itself(proj)


def test_a_line_whose_accounts_are_used_up_passes_by_itself(proj, new_ticket, monkeypatch):
    """ORCH-4784: each ticket waits for the limit of its own account; one on another account should start."""
    monkeypatch.setattr("orch.limitstop.held_words", lambda root, src=None: "the usage limit is reached")
    monkeypatch.setattr("orch.limitstop.picks_account", lambda root: False)
    monkeypatch.setattr("orch.dispatcher.budget_hold", lambda root: None)
    monkeypatch.setattr(runs_live, "_load_words", lambda: None)
    monkeypatch.setattr("orch.procs.helpers_busy", lambda root: None)
    used_up, other = new_ticket("a"), new_ticket("b")
    limits = {used_up: "the usage limit is reached"}
    monkeypatch.setattr(runs_live, "_line_limit", lambda root, tid: limits.get(tid))
    _queue(proj, used_up, ago=HOUR)
    assert standstill.passes_by_itself(proj)
    _queue(proj, other, ago=HOUR)
    assert not standstill.passes_by_itself(proj)
    # an add-on that picks the account goes past a used-up one by itself
    monkeypatch.setattr("orch.limitstop.picks_account", lambda root: True)
    assert standstill.passes_by_itself(proj)
