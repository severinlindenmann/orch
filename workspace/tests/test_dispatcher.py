"""The dispatcher (ORCH-507): a target from the budget pace and the load, then Factory work and Ready tickets
started in order up to it, without an AI call; off unless the owner turned it on. Backlog is never picked
(ORCH-2502), and the target is never over orch's own limit (workspace.auto_max)."""

import json
import os
import time

import pytest
import test_run_wrap

from orch import brake, config, dispatcher, limitstop, runs, runs_live, tend, tickets
from orch.errors import Refused

NOW = 1_800_000_000.0
gen = test_run_wrap.gen  # the generic fake agent as the folder's agent (a fixture)


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


@pytest.fixture
def starts(monkeypatch):
    """runs.start recorded instead of spawning an agent."""
    calls = []

    def fake(root, tid, by, **kw):
        calls.append((tid, by))
        return {"run": "r_fresh0001", "mode": "live", "resumed": False, "notes": []}

    monkeypatch.setattr(runs, "start", fake)
    return calls


@pytest.fixture
def calm(monkeypatch):
    """A quiet computer, nobody working, no limit, no hold: only the test's own numbers count."""
    state = {"working": 0}
    monkeypatch.setattr(dispatcher, "working", lambda root: state["working"])
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "_full", lambda root: None)
    monkeypatch.setattr(runs_live, "_held", lambda root, by="": None)
    monkeypatch.setattr(runs_live, "_load", lambda: (1.0, 8))
    return state


def _on(proj, helpers=None, auto="10"):
    config.set_dispatcher(proj, True)
    if auto:  # orch's own limit (workspace.auto_max, default 2) out of the way: these tests set their numbers
        config.set_auto_max(proj, auto)
    if helpers:
        config.set_dispatcher_helpers(proj, str(helpers))


def _budget(proj, rows, at=NOW, name="usage"):
    d = proj / ".orch" / "addons" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "budget.json").write_text(json.dumps({"schema": "orch.budget/1", "at": _iso(at), "accounts": rows}))


def _week(used, hours_left, cap=100.0, short=None):
    row = {"week_used": used, "week_cap": cap, "week_resets_at": _iso(NOW + hours_left * 3600)}
    if short is not None:
        row.update(short_used=short, short_cap=100.0)
    return row


def _ticket(proj, title, status="open", **fields):
    _ticket.n = getattr(_ticket, "n", 0) + 1
    n = _ticket.n
    fields.setdefault(
        "created_at", f"2026-11-01T{n // 3600 % 24:02d}:{n // 60 % 60:02d}:{n % 60:02d}Z"
    )  # one second apart: a fixed age order
    t = tickets.create(proj, title, "human:tester")
    t = tickets.load(proj, t["id"])
    t["status"] = status
    t.update(fields)
    tickets.save(proj, t)
    return t["id"]


# ---------------------------------------------------------------- the target


def test_off_by_default_does_nothing(proj, starts, calm):
    _ticket(proj, "Ready one", "ready")
    assert dispatcher.run(proj, now=NOW) == {"on": False}
    assert starts == []
    assert dispatcher.text({"on": False}) == ""


def test_on_pace_keeps_the_set_number(proj, calm):
    _on(proj, 3)
    _budget(proj, [_week(50, 84)])  # half used, half the week left
    t = dispatcher.target(proj, NOW)
    assert (t["target"], t["pace"], t["held"]) == (3, 1.0, None)
    assert "on pace" in t["why"]


def test_behind_pace_never_goes_over_helpers_working_at_once(proj, calm):
    """ORCH-4530 (owner pick A): the one number is the most; behind pace no longer aims at twice it."""
    _on(proj, 3)
    _budget(proj, [_week(20, 84)])  # 80 left over half a week: ratio 1.6
    assert dispatcher.target(proj, NOW)["target"] == 3
    _budget(proj, [_week(10, 10)])  # nearly all left near the reset
    t = dispatcher.target(proj, NOW)
    assert t["target"] == 3 and "behind pace" in t["why"]


def test_cap_and_active_account_only_ahead_of_a_96_pace_falls(proj, calm):
    """ORCH-4211: the owner keeps 4 % back (cap 96) and a second, parked account has room. Pacing over both
    at 100 % said "behind pace" while the active account ran ahead; only the active one at 96 % counts."""
    _on(proj, 4)
    active = dict(_week(83, 48), active=True)  # 13 left to 96 with 48 h of the week to go
    parked = dict(_week(37, 48), active=False)
    _budget(proj, [active, parked])
    assert dispatcher.target(proj, NOW)["target"] < 4  # active only, cap 100: ahead already
    config.set_budget_cap_percent(proj, "96")
    assert config.budget_cap_percent(proj) == 96
    t = dispatcher.target(proj, NOW)
    want = 96 * 48 / 168
    assert t["pace"] == round(13 / want, 2) and t["pace"] < 0.9
    assert t["target"] == 2 and "ahead of pace" in t["why"] and t["used"] == 83
    # the old count (every account, 100 %) would have said behind pace
    assert dispatcher.pace([active, parked], NOW)["ratio"] > 1.1
    # at the cap the week counts as used up for the dispatcher
    _budget(proj, [dict(_week(96, 48), active=True), parked])
    t = dispatcher.target(proj, NOW)
    assert t["target"] == 0 and "used up" in t["why"]
    # no row marked active (an older add-on): every row counts, as before
    _budget(proj, [_week(83, 48), _week(37, 48)])
    assert dispatcher.target(proj, NOW)["target"] == min(4, round(4 * (13 + 59) / (2 * want)))


def test_budget_cap_setting_default_and_bounds(proj):
    assert config.budget_cap_percent(proj) == 100
    with pytest.raises(Refused):
        config.set_budget_cap_percent(proj, "49")
    with pytest.raises(Refused):
        config.set_budget_cap_percent(proj, "101")
    assert config.set_budget_cap_percent(proj, "96 %") == 96
    assert config.budget_cap_percent(proj) == 96


def test_ahead_of_pace_aims_lower_and_used_up_is_zero(proj, calm):
    _on(proj, 4)
    _budget(proj, [_week(80, 84)])  # 20 left over half a week: ratio 0.4
    t = dispatcher.target(proj, NOW)
    assert t["target"] == 2 and "ahead of pace" in t["why"]
    _budget(proj, [_week(100, 30)])
    assert dispatcher.target(proj, NOW)["target"] == 0
    _budget(proj, [_week(20, 84, short=100)])  # the 5-hour window is full
    assert dispatcher.target(proj, NOW)["target"] == 0


def test_two_accounts_and_a_lower_week_limit_count_together(proj, calm):
    _on(proj, 2)
    # main at its own 90 % week limit, the second fresh with a full week: 100 left, on pace 45 + 100 -> 0.69
    _budget(proj, [_week(90, 84, cap=90), _week(0, 168)])
    t = dispatcher.target(proj, NOW)
    assert (t["target"], t["pace"]) == (1, 0.69) and t["used"] == pytest.approx(47.4, abs=0.1)


def test_one_full_5_hour_window_is_not_all_and_a_past_reset_aims_high(proj, calm):
    _on(proj, 2)
    _budget(proj, [_week(20, 84, short=100), _week(20, 84)])  # the second reports no 5-hour number
    assert dispatcher.target(proj, NOW)["target"] == 2  # behind pace: still at most the number
    _budget(proj, [_week(50, -1)])  # the reset just passed: whatever is left is free
    assert dispatcher.target(proj, NOW)["target"] == 2


def test_one_account_at_its_week_and_the_other_at_its_5_hours_starts_nothing(proj, calm):
    _on(proj, 2)
    _budget(proj, [_week(100, 84, short=10), _week(20, 84, short=100)])  # neither can take a helper now
    got = dispatcher.target(proj, NOW)
    assert got["target"] == 0 and "weekly or 5-hour limit" in got["why"]


@pytest.mark.parametrize(
    "doc",
    [
        {"accounts": 1},
        {"accounts": [1, "x", {"week_used": 10**400}, {"week_used": True}]},
        {"accounts": [{"week_used": 10, "week_cap": "a", "week_resets_at": 5, "short_used": 10**400}]},
    ],
)
def test_a_bad_budget_file_never_breaks_the_pass(proj, calm, doc):
    _on(proj, 3)
    d = proj / ".orch" / "addons" / "usage"
    d.mkdir(parents=True, exist_ok=True)
    (d / "budget.json").write_text(json.dumps({"schema": "orch.budget/1", "at": _iso(NOW), **doc}))
    assert dispatcher.target(proj, NOW)["target"] in (3, 4)


def test_unknown_or_stale_budget_uses_the_set_number(proj, calm):
    _on(proj, 3)
    assert dispatcher.target(proj, NOW)["target"] == 3
    _budget(proj, [_week(95, 84)], at=NOW - 3600)  # an hour old: unknown
    t = dispatcher.target(proj, NOW)
    assert t["target"] == 3 and "unknown" in t["why"]


def test_the_helper_limit_caps_the_target(proj, calm, monkeypatch):
    _on(proj, 5)
    monkeypatch.setattr(runs_live, "max_live", lambda root: 4)
    _budget(proj, [_week(0, 10)])
    assert dispatcher.target(proj, NOW)["target"] == 4


def test_a_busy_computer_paused_automation_or_a_limit_stop_holds_new_starts(proj, calm, monkeypatch, starts):
    _on(proj, 3)
    ready = _ticket(proj, "Ready one", "ready")
    monkeypatch.delenv("ORCH_NO_LOAD_HOLD", raising=False)
    monkeypatch.setattr(runs_live, "_load", lambda: (11.0, 8))
    res = dispatcher.run(proj, now=NOW)
    assert "busy" in res["held"] and starts == []
    assert "no new helper" in dispatcher.text(res)
    monkeypatch.setattr(runs_live, "_load", lambda: (1.0, 8))
    monkeypatch.setattr(runs_live, "_pressure", lambda root: "the disk is almost full")
    assert dispatcher.run(proj, now=NOW)["held"] == "the disk is almost full"
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(limitstop, "held_words", lambda root: "the usage limit is reached until 18:00")
    assert "usage limit" in dispatcher.run(proj, now=NOW)["held"]
    monkeypatch.setattr(limitstop, "held_words", lambda root: None)
    brake.pause(proj, "human:x")
    assert dispatcher.run(proj, now=NOW)["held"] == "automation is paused"
    assert starts == []
    brake.resume(proj)  # R8.6: on again, the next pass starts the waiting work
    dispatcher.run(proj, now=NOW)
    assert starts == [(ready, dispatcher.BY)]


# ---------------------------------------------------------------- the line


def test_factory_work_first_then_ready_by_due_and_age_and_never_backlog(proj, calm):
    """ORCH-2502: a ticket in Backlog is kept for later on purpose: the dispatcher never starts it (only the
    work of a Factory run a person started, which waits there until its turn)."""
    _on(proj)
    old_backlog = _ticket(proj, "Old backlog")
    ready_late = _ticket(proj, "Ready, due late", "ready", due="2026-12-30")
    ready_soon = _ticket(proj, "Ready, due soon", "ready", due="2026-11-20")
    ready_none = _ticket(proj, "Ready, no date", "ready")
    parent = _ticket(proj, "Active order", "active", ext={"factory": {"role": "order", "stage": "running"}})
    crew = _ticket(proj, "Crew task", "open", ext={"factory": {"role": "crew", "order": parent}})
    order = _ticket(proj, "Running order", "ready", ext={"factory": {"role": "order", "stage": "running"}})
    draft = _ticket(proj, "Draft order", "open", ext={"factory": {"role": "order", "stage": "draft"}})
    order_ids = [c["ticket"] for c in dispatcher.candidates(proj)]
    assert order_ids == [crew, order, ready_soon, ready_late, ready_none]
    assert old_backlog not in order_ids and draft not in order_ids  # Backlog: not started by itself
    ranks = [c["rank"] for c in dispatcher.candidates(proj)]
    assert ranks == ["run", "run", "ready", "ready", "ready"]


def test_ticket_priority_comes_first_and_ties_keep_the_old_order(proj, calm):
    """ORCH-813: a ticket a person set to high starts before Factory work and Ready; low goes last."""
    _on(proj)
    low_ready = _ticket(proj, "Low, ready", "ready", priority="low")
    _ticket(proj, "Backlog")
    ready = _ticket(proj, "Ready", "ready")
    parent = _ticket(proj, "Active order", "active", ext={"factory": {"role": "order", "stage": "running"}})
    crew = _ticket(proj, "Crew task", "open", ext={"factory": {"role": "crew", "order": parent}})
    _ticket(proj, "High, backlog", priority="high")  # ORCH-2502: even at high, Backlog waits for a person
    high_ready = _ticket(proj, "High, ready", "ready", priority="high")
    order_ids = [c["ticket"] for c in dispatcher.candidates(proj)]
    assert order_ids == [high_ready, crew, ready, low_ready]


def test_tickets_that_must_not_start_are_skipped(proj, calm, monkeypatch):
    _on(proj)
    keep = _ticket(proj, "Plain ready", "ready")
    _ticket(proj, "Plain backlog")
    _ticket(proj, "Working", "active")
    _ticket(proj, "In review", "review")
    _ticket(proj, "Waits", "ready", waiting_on={"kind": "time", "until": "2030-01-01T00:00:00Z"})
    _ticket(proj, "Asks", "ready", questions=[{"id": "q1", "text": "A or B?", "answer": None}])
    _ticket(proj, "Repeats", "ready", ext={"automation": {"recurring": True, "cron": "0 9 * * *"}})
    _ticket(proj, "Persons task", "ready", owner="Severin")
    running = _ticket(proj, "Has a run", "ready")
    stopped = _ticket(proj, "A person stopped it", "ready")
    real_read = runs.read
    monkeypatch.setattr(
        runs, "read", lambda root, tid: {"run": "r"} if tid == running else real_read(root, tid)
    )
    held = runs_live._held_path(proj, stopped)
    held.parent.mkdir(parents=True, exist_ok=True)
    held.write_text("[]")
    assert [c["ticket"] for c in dispatcher.candidates(proj)] == [keep]


def test_a_kept_open_ticket_starts_only_with_a_task_left(proj, calm):
    """#5826: a standing ticket (kept open, all its tasks done or none) sat in To do and got a helper that
    had nothing to do. With a task left there is work, and without the mark nothing changes."""
    _on(proj)
    done = [{"id": "c1", "text": "Apply the card", "done": True}, {"id": "c2", "text": "No", "wont_do": True}]
    kept = _ticket(proj, "Usage rules", "ready", kept_open=True, checklist=done)
    bare = _ticket(proj, "Kept, no tasks", "ready", kept_open=True)
    left = [*done, {"id": "c3", "text": "One more", "done": False}]
    work = _ticket(proj, "Kept, a task left", "ready", kept_open=True, checklist=left)
    plain = _ticket(proj, "Not kept", "ready", checklist=done)
    assert [c["ticket"] for c in dispatcher.candidates(proj)] == [work, plain]
    for tid in (kept, bare):
        assert dispatcher.why_not(proj, tickets.load(proj, tid)) == dispatcher.KEPT_OPEN
    tickets.set_kept_open(proj, kept, False, "human:tester")
    assert kept in [c["ticket"] for c in dispatcher.candidates(proj)]


def test_the_budget_start_follows_the_one_number(proj, calm, starts):
    """ORCH-4530: Helpers working at once (workspace.auto_max, default 3) is the budget start's number too. A
    workspace that had the budget start's own number keeps it until the person saves the one number."""
    config.set_dispatcher(proj, True)
    _budget(proj, [_week(10, 84)])  # far behind pace
    assert dispatcher.target(proj, NOW)["target"] == 3 == config.auto_max(proj)
    config.set_key(proj, "workspace", "auto_max", 2)  # as before: orch's own limit at 2 ...
    config.set_key(proj, "workflow", "dispatcher_helpers", 5)  # ... and "about 5 at once" by budget
    assert config.auto_max(proj) == 5 and dispatcher.target(proj, NOW)["target"] == 5
    config.set_dispatcher(proj, False)
    assert config.auto_max(proj) == 2  # the budget start off: the number orch started by itself
    config.set_dispatcher(proj, True)
    for i in range(4):
        _ticket(proj, f"Ready {i}", "ready")
    res = dispatcher.run(proj, now=NOW)
    assert res["most"] == 5 and len(starts) == 2  # MAX_STARTS a pass
    config.set_auto_max(proj, "4")  # saving the one number takes the old one away
    assert "dispatcher_helpers" not in (config.read(proj).get("workflow") or {})
    assert config.auto_max(proj) == 4 == dispatcher.target(proj, NOW)["target"]
    config.set_auto_max(proj, "20")  # ORCH-4737: the top a person can choose reaches the budget start
    assert dispatcher.target(proj, NOW)["target"] == 20


def test_starts_up_to_the_target_and_logs_why(proj, calm, starts):
    _on(proj, 3)
    _budget(proj, [_week(50, 84)])
    a = _ticket(proj, "First", "ready")
    b = _ticket(proj, "Second", "ready")
    _ticket(proj, "Third", "ready")
    calm["working"] = 1  # target 3, one working: two places, at most MAX_STARTS per pass
    res = dispatcher.run(proj, now=NOW)
    assert [s[0] for s in starts] == [a, b] and all(s[1] == dispatcher.BY for s in starts)
    assert [c["ticket"] for c in res["started"]] == [a, b]
    last = tickets.load(proj, b)["history"][-1]
    assert "Started by the dispatcher: 3 of 3 helpers working" in last["text"] and last["by"] == dispatcher.BY
    assert "started" in dispatcher.text(res)


def test_full_or_dry_run_starts_nothing(proj, calm, starts):
    _on(proj, 2)
    _ticket(proj, "First", "ready")
    calm["working"] = 2
    res = dispatcher.run(proj, now=NOW)
    assert res["started"] == [] and starts == []
    assert dispatcher.text(res) == "Dispatcher: 2 of 2 helpers working (budget unknown: 2 helpers)."
    calm["working"] = 0
    res = dispatcher.run(proj, dry_run=True, now=NOW)
    assert starts == [] and len(res["would"]) == 1 and "would start" in dispatcher.text(res, True)


def test_a_start_that_would_wait_in_line_stops_the_pass(proj, calm, monkeypatch):
    _on(proj, 3)
    _ticket(proj, "First", "ready")
    _ticket(proj, "Second", "ready")
    tried = []

    def busy(root, tid, by, **kw):
        tried.append(tid)
        raise runs.Busy("waits in line", {"pending": True})

    monkeypatch.setattr(runs, "start", busy)
    assert dispatcher.run(proj, now=NOW)["started"] == [] and len(tried) == 1


def test_a_ticket_an_add_on_holds_lets_the_next_pick_start(proj, calm, monkeypatch):
    """ORCH-4807: Usage may hold one kind of work only; the held ticket waits in line, the next one starts."""
    _on(proj, 1)
    held = _ticket(proj, "Held", "ready")
    nxt = _ticket(proj, "Next", "ready")

    def start(root, tid, by, **kw):
        if tid == held:
            raise runs.Busy("waits in line", {"pending": True, "held": "No room", "hold": "usage"})
        return {"run": "r_fresh0001"}

    monkeypatch.setattr(runs, "start", start)
    assert [c["ticket"] for c in dispatcher.run(proj, now=NOW)["started"]] == [nxt]


def test_the_watcher_pass_runs_the_dispatcher_after_the_line(proj, calm, starts, monkeypatch):
    monkeypatch.setattr(tend, "plan", lambda root, now=None: [])
    monkeypatch.setattr(runs_live, "start_waiting", lambda root: [])
    tid = _ticket(proj, "Ready one", "ready")
    res = tend.run(proj, now=NOW)
    assert res["dispatcher"] == {"on": False} and starts == []
    _on(proj, 1)
    res = tend.run(proj, now=NOW)
    assert [s[0] for s in starts] == [tid]
    assert "Dispatcher: 0 of 1 helpers working" in tend.text(res)


def test_config_keys(proj, run):
    assert run("config", "get", "workflow.dispatcher")[1].strip() in ("False", "false")
    code, _, err = run("config", "set", "workflow.dispatcher", "on", "--by", "agent:helper")
    assert code == 2 and "Only the owner" in err
    code, out, _ = run("config", "set", "workflow.dispatcher", "on", "--by", "human:owner")
    assert code == 0 and "dispatcher keeps up to 3 helpers" in out
    assert config.dispatcher_on(proj)
    code, _, err = run("config", "set", "workflow.dispatcher_helpers", "21")
    assert code == 2
    assert run("config", "set", "workflow.dispatcher_helpers", "\u0664", "--by", "agent:helper")[0] == 2
    code, _, err = run("config", "set", "workflow.dispatcher_helpers", "4", "--by", "agent:helper")
    assert code == 2 and "Only the owner raises" in err
    assert run("config", "set", "workflow.dispatcher_helpers", "4", "--by", "human:owner")[0] == 0
    assert run("config", "set", "workflow.dispatcher_helpers", "2", "--by", "agent:helper")[0] == 0
    assert config.dispatcher_helpers(proj) == 2
    # ORCH-4211: a helper lowers the budget cap, only the owner raises it
    assert run("config", "set", "workflow.budget_cap_percent", "96", "--by", "agent:helper")[0] == 0
    code, _, err = run("config", "set", "workflow.budget_cap_percent", "100", "--by", "agent:helper")
    assert code == 2 and "Only the owner raises" in err
    assert run("config", "set", "workflow.budget_cap_percent", "120", "--by", "human:owner")[0] == 2
    assert run("config", "get", "workflow.budget_cap_percent")[1].strip() == "96"


# ---------------------------------------------------------------- Backlog to Ready (ORCH-4652)


def _status(proj, tid):
    return tickets.load(proj, tid)["status"]


def _refill_on(proj, low="3", most="8"):
    _on(proj, 1)
    config.set_ready_low(proj, low)
    config.set_ready_fill(proj, most)


def test_refill_is_off_by_default(proj, calm, starts):
    _on(proj, 1)
    tid = _ticket(proj, "Kept for later")
    assert config.ready_low(proj) == 0 and config.ready_fill(proj) == 8
    res = dispatcher.run(proj, now=NOW)
    assert res["promoted"] == [] and _status(proj, tid) == "open" and starts == []


def test_refill_needs_the_dispatcher(proj, calm, starts):
    _refill_on(proj)
    config.set_dispatcher(proj, False)
    tid = _ticket(proj, "Work")
    assert dispatcher.run(proj, now=NOW) == {"on": False} and _status(proj, tid) == "open"


def test_refill_moves_backlog_to_ready_when_ready_is_low(proj, calm, starts):
    _refill_on(proj)
    ready = [_ticket(proj, f"Ready {n}", "ready") for n in range(2)]
    back = _ticket(proj, "Next work")
    res = dispatcher.run(proj, now=NOW)
    assert [c["ticket"] for c in res["promoted"]] == [back] and _status(proj, back) == "ready"
    assert "moved to To do: " + tickets.load(proj, back)["key"] in dispatcher.text(res)
    lines = [h for h in tickets.load(proj, back)["history"] if h.get("by") == dispatcher.BY]
    assert any("fewer than 3" in h["text"] for h in lines)
    assert [s[0] for s in starts] == ready[:1]  # the start follows the usual order


def test_refill_leaves_backlog_alone_while_ready_has_enough(proj, calm, starts):
    _refill_on(proj)
    for n in range(3):
        _ticket(proj, f"Ready {n}", "ready")
    back = _ticket(proj, "Next work")
    assert dispatcher.run(proj, now=NOW)["promoted"] == [] and _status(proj, back) == "open"


def test_refill_counts_only_tickets_that_can_start(proj, calm, starts):
    _refill_on(proj, low="1")
    _ticket(proj, "A person has it", "ready", owner="Severin")
    back = _ticket(proj, "Next work")
    assert [c["ticket"] for c in dispatcher.run(proj, now=NOW)["promoted"]] == [back]


def test_refill_takes_at_most_the_set_number_high_priority_first(proj, calm, starts):
    _refill_on(proj, most="2")
    low = _ticket(proj, "Low", priority="low")
    old = _ticket(proj, "Old")
    new = _ticket(proj, "New")
    high = _ticket(proj, "High", priority="high")
    res = dispatcher.run(proj, now=NOW)
    assert [c["ticket"] for c in res["promoted"]] == [high, old]
    assert _status(proj, low) == _status(proj, new) == "open"


@pytest.mark.parametrize(
    "title",
    ["later: fleet", "Draft of a page", "PLAN: share it", " Experiment: x", "Feature wish: y", "[draft] z"],
)
def test_refill_skips_titles_kept_for_later(proj, calm, starts, title):
    _refill_on(proj)
    tid = _ticket(proj, "x")
    t = tickets.load(proj, tid)
    t["title"] = title
    tickets.save(proj, t)
    assert dispatcher.run(proj, now=NOW)["promoted"] == [] and _status(proj, tid) == "open"


def test_refill_title_words_match_whole_words_at_the_start(proj, calm, starts):
    _refill_on(proj)
    a = _ticket(proj, "Planning page shows the week")
    b = _ticket(proj, "Remove the draft folder")
    assert [c["ticket"] for c in dispatcher.run(proj, now=NOW)["promoted"]] == [a, b]


@pytest.mark.parametrize(
    "fields",
    [
        {"owner": "Severin"},
        {"waiting_on": {"kind": "person"}},
        {"questions": [{"id": "q1", "text": "Which?", "options": ["A"], "answer": None}]},
        {"ext": {"factory": {"role": "order", "stage": "proposed"}}},
        {"ext": {"factory": {"role": "crew", "order": "t_gone00"}}},
        {"ext": {"relay": {"origin": "workspace", "from": "ws_other"}}},
        {"ext": {"relay": {"from": "ws_other", "allow_message": "m_1"}}},
    ],
)
def test_refill_skips_held_tickets(proj, calm, starts, fields):
    _refill_on(proj)
    tid = _ticket(proj, "Work", **fields)
    assert dispatcher.run(proj, now=NOW)["promoted"] == [] and _status(proj, tid) == "open"


def _plan_question(answer=None, **kw):
    return {"id": "q1", "text": "Plan ready", "options": ["Start work"], "answer": answer, **kw}


@pytest.mark.parametrize(
    "parent,held",
    [
        ({"questions": [_plan_question()]}, True),
        ({"questions": [_plan_question(text="Go?", card={"kind": "plan"})]}, True),
        ({"plan_first": True}, True),  # the plan is still being made
        ({"plan_first": True, "questions": [_plan_question("Change sub-tickets")]}, True),
        ({"plan_first": True, "questions": [_plan_question("Start work")]}, False),
        ({"questions": [_plan_question(taken_back=True)]}, False),
        ({"questions": [{"id": "q1", "text": "Which colour?", "options": ["A"], "answer": None}]}, False),
    ],
)
def test_refill_skips_children_of_a_parent_waiting_for_a_plan_ok(proj, calm, starts, parent, held):
    _refill_on(proj)
    top = _ticket(proj, "Parent", "waiting", **parent)
    child = _ticket(proj, "Child", "waiting", parent=top)
    grandchild = _ticket(proj, "Grandchild", parent=child)
    got = [c["ticket"] for c in dispatcher.run(proj, now=NOW)["promoted"]]
    assert got == ([] if held else [grandchild])


def test_refill_moves_a_ticket_once_a_person_moving_it_back_wins(proj, calm, starts):
    _refill_on(proj)
    tid = _ticket(proj, "Not now")
    assert len(dispatcher.run(proj, now=NOW)["promoted"]) == 1
    tickets.set_status(proj, tid, "open", "human:tester", person=True)
    assert dispatcher.run(proj, now=NOW)["promoted"] == [] and _status(proj, tid) == "open"


def test_refill_waits_while_automation_is_paused(proj, calm, starts, monkeypatch):
    _refill_on(proj)
    tid = _ticket(proj, "Work")
    monkeypatch.setattr(brake, "paused", lambda root: {"by": "human:tester"})
    assert dispatcher.run(proj, now=NOW)["promoted"] == [] and _status(proj, tid) == "open"


def test_refill_holds_a_ticket_whose_parent_cannot_be_read(proj, calm, starts):
    _refill_on(proj)
    tid = _ticket(proj, "Child", parent="t_gone00")
    assert dispatcher.run(proj, now=NOW)["promoted"] == [] and _status(proj, tid) == "open"


def test_refill_leaves_a_ticket_that_changed_since_it_was_checked(proj, calm, starts, monkeypatch):
    """A person takes the ticket between the check and the write: nothing is written on it."""
    _refill_on(proj)
    tid = _ticket(proj, "Work")
    real = tickets.apply_op

    def person_first(root, t, op, **kw):
        monkeypatch.setattr(tickets, "apply_op", real)
        real(root, t, lambda tk: tk.update(owner="Severin"), by="human:tester")
        return real(root, t, op, **kw)

    monkeypatch.setattr(tickets, "apply_op", person_first)
    assert dispatcher.run(proj, now=NOW)["promoted"] == [] and _status(proj, tid) == "open"
    t = tickets.load(proj, tid)
    assert t["owner"] == "Severin" and not any(h.get("by") == dispatcher.BY for h in t["history"])


def test_refill_a_moved_ticket_starts_in_the_same_pass(proj, calm, starts):
    _refill_on(proj)
    tid = _ticket(proj, "Work")
    res = dispatcher.run(proj, now=NOW)
    assert [c["ticket"] for c in res["promoted"]] == [tid] and [s[0] for s in starts] == [tid]


def test_a_broken_refill_never_stops_the_starts(proj, calm, starts, monkeypatch):
    _refill_on(proj)
    tid = _ticket(proj, "Ready one", "ready")

    def broken(root, dry_run=False):
        raise ValueError("no")

    monkeypatch.setattr(dispatcher, "refill", broken)
    assert dispatcher.run(proj, now=NOW)["promoted"] == [] and [s[0] for s in starts] == [tid]


def test_refill_dry_run_only_says_it(proj, calm, starts):
    _refill_on(proj)
    tid = _ticket(proj, "Work")
    res = dispatcher.run(proj, dry_run=True, now=NOW)
    assert [c["ticket"] for c in res["promoted"]] == [tid] and _status(proj, tid) == "open"
    assert "would move to To do: " in dispatcher.text(res, True)


def test_refill_settings(proj, run):
    for key, wide in (("workflow.ready_low", "3"), ("workflow.ready_fill", "9")):
        code, _, err = run("config", "set", key, wide, "--by", "agent:helper")
        assert code == 2 and "Only a person raises" in err
        assert run("config", "set", key, wide, "--by", "human:owner")[0] == 0
        assert run("config", "get", key)[1].strip() == wide
        assert run("config", "set", key, "1", "--by", "agent:helper")[0] == 0
        for bad in ("51", "-1", "x", "\u0664"):
            assert run("config", "set", key, bad, "--by", "human:owner")[0] == 2
    assert run("config", "set", "workflow.ready_fill", "0", "--by", "human:owner")[0] == 2
    code, out, _ = run("config", "set", "workflow.ready_low", "0", "--by", "agent:helper")
    assert code == 0 and "off" in out and config.ready_low(proj) == 0


# ---------------------------------------------------------------- e2e with the scripted fake agent (R3.4)


def _close(proj, tid, timeout=10):
    """A person closes the ticket: out of the dispatcher's lanes. The run's claim ends before the wrapper's
    last write to the ticket, so a save can meet that write: read it again and retry, as a person would."""
    end = time.monotonic() + timeout
    while True:
        t = tickets.load(proj, tid)
        t["status"] = "done"
        try:
            tickets.save(proj, t)
            return
        except Refused:
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


@pytest.mark.skipif(os.name == "nt", reason="detached wrapper tests use shell stubs")
def test_e2e_the_fake_agent_gets_the_tickets_in_priority_order(proj, run, gen, monkeypatch):
    """ORCH-813: one helper at a time, real starts of the fake agent: high first, then normal, low last."""
    monkeypatch.setattr(runs_live, "available", lambda adapter: False)  # one step at a time, no tmux
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    log = gen("")
    _on(proj, helpers=1)
    low = _ticket(proj, "Low", "ready", priority="low")
    normal = _ticket(proj, "Normal", "ready")
    high = _ticket(proj, "High", "ready", priority="high")
    for want in (high, normal, low):
        res = dispatcher.run(proj, now=NOW, load=lambda: (0.5, 8))
        assert [c["ticket"] for c in res["started"]] == [want]
        assert dispatcher.run(proj, now=NOW, load=lambda: (0.5, 8))["started"] == []  # the one place is taken
        test_run_wrap._wait(proj, want)
        _close(proj, want)
    started = [ln.split()[1] for ln in test_run_wrap._lines(log, "env")]
    assert started == [high, normal, low]


# ---------------------------------------------------------------- every account full (ORCH-2878)


def _full_row(week, week_h, short=None, short_h=None):
    row = _week(week, week_h, short=short)
    if short_h is not None:
        row["short_resets_at"] = _iso(NOW + short_h * 3600)
    return row


def test_every_account_full_holds_every_automatic_start_until_the_first_reset(proj, monkeypatch):
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "_too_soon", lambda root: False)
    monkeypatch.setattr(time, "time", lambda: NOW)
    # one account at its week (resets in 30 h), the other at its 5 hours (resets in 2 h): nothing may start
    _budget(proj, [_full_row(100, 30), _full_row(40, 80, short=100, short_h=2)])
    words = dispatcher.budget_hold(proj, NOW)
    assert words and words.startswith("every account is at its weekly or 5-hour limit until ")
    assert dispatcher.free_at(dispatcher.budget_accounts(proj, NOW), NOW) == NOW + 2 * 3600  # the first reset
    assert runs_live._held(proj, "agent:automation") == words  # every start orch makes by itself waits
    assert runs_live._held(proj, "human:lume") is None  # a person's own start is never held (R8.6)
    _budget(proj, [_full_row(100, 30), _full_row(40, 80, short=50)])
    assert runs_live._held(proj, "agent:automation") is None  # room again: the line goes on by itself


def test_one_account_with_room_or_unknown_budget_holds_nothing(proj):
    assert dispatcher.budget_hold(proj, NOW) is None  # no budget file: unknown never holds
    _budget(proj, [_full_row(100, 30), _full_row(40, 80, short=50)])  # the switch has somewhere to go
    assert dispatcher.budget_hold(proj, NOW) is None
    _budget(proj, [_full_row(100, 30)], at=NOW - 3600)  # stale numbers never hold
    assert dispatcher.budget_hold(proj, NOW) is None


def test_starts_resume_by_themselves_at_the_reset_even_when_the_numbers_lag(proj):
    _budget(proj, [_full_row(100, 30), _full_row(40, 80, short=100, short_h=2)])
    assert dispatcher.budget_hold(proj, NOW)
    later = NOW + 2 * 3600 + 60  # the 5-hour window reset; the reading (written now) still says 100 %
    _budget(proj, [_full_row(100, 30), _full_row(40, 80, short=100, short_h=2)], at=later - 60)
    assert dispatcher.budget_hold(proj, later) is None
    assert dispatcher.pace(dispatcher.budget_accounts(proj, later), later)["none_free"] is False
    # the same for a week whose reset passed
    _budget(proj, [_full_row(100, -0.1)])
    assert dispatcher.budget_hold(proj, NOW) is None


def test_the_dispatcher_and_the_line_wait_while_every_account_is_full(proj, starts, monkeypatch):
    monkeypatch.setattr(dispatcher, "working", lambda root: 0)
    monkeypatch.setattr(runs_live, "_pressure", lambda root: None)
    monkeypatch.setattr(runs_live, "_too_soon", lambda root: False)
    monkeypatch.setattr(runs_live, "_load", lambda: (1.0, 8))
    monkeypatch.setattr(time, "time", lambda: NOW)
    _on(proj, 3)
    ready = _ticket(proj, "Ready one", "ready")
    _budget(proj, [_full_row(100, 30, short=100, short_h=1)])
    res = dispatcher.run(proj, now=NOW)
    assert res["target"] == 0 and starts == []
    assert runs_live.start_waiting(proj) == []
    _budget(proj, [_full_row(10, 160, short=0, short_h=5)])  # the new week: room again
    dispatcher.run(proj, now=NOW)
    assert starts == [(ready, dispatcher.BY)]


@pytest.mark.parametrize("status", ["open", "waiting", "review", "done", "dropped"])
@pytest.mark.parametrize("crew_status", ["open", "ready"])
def test_crew_of_an_order_kept_for_later_or_closed_is_not_picked(proj, calm, status, crew_status):
    order = _ticket(proj, "Later order", status, ext={"factory": {"role": "order", "stage": "running"}})
    crew = _ticket(proj, "Crew", crew_status, ext={"factory": {"role": "crew", "order": order}})
    assert crew not in [c["ticket"] for c in dispatcher.candidates(proj)]
    assert dispatcher.why_not(proj, tickets.load(proj, crew)) == "its run is not active"


def test_missing_order_does_not_start_its_crew(proj, calm):
    crew = _ticket(proj, "Crew", "ready", ext={"factory": {"role": "crew", "order": "t_aaaaaa"}})
    assert dispatcher.why_not(proj, tickets.load(proj, crew)) == "its run is not active"


def test_a_dead_run_record_never_blocks_the_line_or_the_dispatcher(proj, calm):
    """ORCH-3720: a one-step helper killed with its wrapper (kill -9, power loss) leaves its run record. It
    is dead, so the dispatcher may pick the ticket and its queued start keeps its place in the line."""
    import subprocess
    import sys

    tid = _ticket(proj, "Killed helper", status="ready")
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    runs.claim(proj, tid, "human:tester", "generic", pid=gone.pid)
    t = tickets.load(proj, tid)
    t["status"] = "ready"
    tickets.save(proj, t)
    assert runs.read(proj, tid) is not None and not runs.snapshot(proj, tid).held
    assert dispatcher.why_not(proj, tickets.load(proj, tid)) is None
    runs.pending_add(proj, tid, "human:tester", "event", "Start", "slots", None)
    assert [x for x, _ in runs_live.waiting_line(proj)] == [tid]


def test_a_ticket_refused_every_pass_does_not_starve_the_next(proj, calm, monkeypatch):
    """ORCH-3725: the picks were cut to the free places before trying; a ticket refused on every pass (its
    daily cap, a login) kept its place and the Ready tickets behind it never started."""
    _on(proj, 1)
    capped = _ticket(proj, "Capped", "ready")
    nxt = _ticket(proj, "Next", "ready")
    tried = []

    def start(root, tid, by, **kw):
        tried.append(tid)
        if tid == capped:
            raise Refused("This ticket already ran 20 times on its own today")
        return {"run": "r_fresh0001"}

    monkeypatch.setattr(runs, "start", start)
    res = dispatcher.run(proj, now=NOW)
    assert tried == [capped, nxt] and [c["ticket"] for c in res["started"]] == [nxt]


def test_budget_summary_for_settings(proj):
    """ORCH-4150: Settings > Limits shows the week as the dispatcher paces it; None while nothing reports."""
    assert dispatcher.budget_summary(proj, NOW) is None
    _budget(proj, [_week(50, 84)])
    assert dispatcher.budget_summary(proj, NOW) == {"used": 50.0, "word": "on pace", "accounts": 1}
    _budget(proj, [_week(90, 84)])
    assert dispatcher.budget_summary(proj, NOW)["word"] == "ahead of pace"
    _budget(proj, [_week(100, 84)])
    assert dispatcher.budget_summary(proj, NOW)["word"] == "used up"


def test_a_week_whose_reset_passed_starts_helpers_again_while_the_numbers_lag(proj, calm):
    """The reading still says 100 % a moment after the weekly reset: budget_hold let starts go on, but the
    pace read the week as used up and the dispatcher aimed at 0 helpers until the next reading."""
    _on(proj, 2)
    _budget(proj, [_week(100, -1)])
    assert dispatcher.budget_hold(proj, NOW) is None
    t = dispatcher.target(proj, NOW)
    assert t["target"] == 2 and "used up" not in t["why"]
    _budget(proj, [_week(100, 30)])  # a week that is full and not over still starts nothing
    assert dispatcher.target(proj, NOW)["target"] == 0
