"""ORCH-4698: the seven parts of the owner's script (manager-tick.py) are tasks of the Manager, each with its
own level. For each part: what the script did is done on Alone, by the part orch has already and only once;
Tells me and Asks first leave it; while the Manager is off everything goes by its own switch as before."""

import json
import re
import time
import tomllib
from pathlib import Path

import pytest

from orch import (
    addons,
    config,
    dispatcher,
    managercost,
    managerparts,
    managerrights,
    managerservice,
    managerview,
    runs,
    runs_live,
    runwatch,
    services,
    tend,
    tickets,
    watchdog,
)
from orch.errors import Refused

ME = "human:t"
ADDONS = Path(__file__).resolve().parents[2] / "workspace-addons"


@pytest.fixture(autouse=True)
def on(proj, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    managerservice.switch(proj, True, ME)
    return proj


@pytest.fixture
def helper(proj, monkeypatch):
    """A live helper on a ticket."""
    t = tickets.create(proj, "Price list", ME)
    rec = {"ticket": t["id"], "run": "r_1", "mode": "live", "agent": "claude", "agent_pid": 7}
    monkeypatch.setattr(runs_live, "records", lambda root: [rec])
    monkeypatch.setattr(runs, "read", lambda root, tid: rec if tid == t["id"] else None)
    monkeypatch.setattr(runs, "state", lambda r: "alive")
    return t


@pytest.fixture
def git(monkeypatch):
    """The helper's own tool has a git step that runs for 25 minutes. Returns the programs ended."""
    ended = []
    rows = [{"pid": 41, "wrapper": 40, "seconds": 25 * 60}]
    monkeypatch.setattr(runwatch, "_ps_rows", lambda: [])
    monkeypatch.setattr(runwatch, "_table", lambda: [])
    monkeypatch.setattr(runwatch, "tool_git", lambda pid, table: [r for r in rows if r["pid"] not in ended])
    monkeypatch.setattr(runs, "kill_tree", lambda pid: ended.append(pid) or True)
    return ended


@pytest.fixture
def question(monkeypatch):
    """The helper's tool waits at the question about accounts. Returns the tickets answered for."""
    answered = []
    monkeypatch.setattr(
        runs_live, "account_question", lambda root, rec: None if answered else {"on": True, "held": False}
    )
    monkeypatch.setattr(
        runs_live, "answer_account", lambda root, tid, run, **k: answered.append(tid) or "Answered it."
    )
    return answered


def _look(proj, task):
    return managerservice.look(proj, task, "clock")


def _open(proj, tid):
    return [q for q in tickets.load(proj, tid)["questions"] if q["answer"] is None]


def _yes(proj, tid):
    (q,) = _open(proj, tid)
    tickets.answer(proj, tid, q["id"], q["options"][0], ME, "dashboard", person=True)


def _done(proj):
    return [d["text"] for r in managerservice.record(proj) for d in r.get("did") or [] if d["how"] != "told"]


# ---- all seven are there, each with its own level ----------------------------------------------------------


def _manifests():
    out = {}
    for name in ("pull-requests", "usage"):
        f = ADDONS / name / "src" / f"orch_{name.replace('-', '_')}" / "orch-addon.toml"
        out[name] = tomllib.loads(f.read_text(encoding="utf-8"))
    return out


SEVEN = {
    "pull-requests-health": "tell",  # 1 health()
    "account": "alone",  # 2 account_prompt_scan()
    "git": "alone",  # 3 hung_git()
    "low": "ask",  # 4 promote_backlog()
    "usage-pace": "alone",  # 5 balance(): on already, until a person turns it off
    "pull-requests-daily": "off",  # 6 daily_card()
    "watchdog": "tell",  # 7 detect_problems() and escalate()
}


def test_all_seven_parts_are_tasks_with_their_own_level(proj, monkeypatch):
    monkeypatch.setattr(addons, "active_manifests", lambda root: _manifests())
    rows = {t["id"]: t for t in managerview.view(proj)["tasks"]}
    assert {k: rows[k]["may"] for k in SEVEN} == SEVEN
    assert all(rows[k]["does"] and rows[k]["when"].startswith("Every") for k in SEVEN)
    assert rows["pull-requests-health"]["levels"] == ["off", "tell"]
    assert rows["pull-requests-daily"]["levels"] == ["off", "tell", "alone"]
    managerrights.set_level(proj, "git", "off", ME)
    rows = {t["id"]: t["may"] for t in managerview.view(proj)["tasks"]}
    assert rows["git"] == "off" and rows["account"] == "alone"  # one by one


def test_a_job_of_an_addon_is_a_task_only_while_the_addon_is_on(proj, monkeypatch):
    monkeypatch.setattr(addons, "active_manifests", lambda root: {})
    assert "usage-pace" not in managerservice.tasks(proj)
    with pytest.raises(Refused, match="no task"):
        managerrights.set_level(proj, "usage-pace", "tell", ME)


# ---- 2 and 3: helpers --------------------------------------------------------------------------------------


@pytest.mark.parametrize("task", ["account", "git"])
def test_a_stuck_helper_goes_on_by_itself(proj, helper, git, question, task):
    entry = _look(proj, task)
    assert (question if task == "account" else git) == ([helper["id"]] if task == "account" else [41])
    assert entry["did"][0]["how"] == "alone" and entry["did"][0]["key"] == helper["key"]
    assert _look(proj, task)["found"] == []  # nothing left, nothing twice


@pytest.mark.parametrize("task", ["account", "git"])
def test_a_ticket_from_outside_or_about_production_still_goes_on(proj, helper, git, question, task):
    """Its words do not count: nobody is given them."""
    tickets.mark_outside(proj, helper["id"])
    tickets.edit(proj, helper["id"], "Delete the production data", ME)
    assert _look(proj, task)["did"][0]["how"] == "alone"


@pytest.mark.parametrize("task", ["account", "git"])
def test_on_ask_it_waits_for_the_yes(proj, helper, git, question, task):
    managerrights.set_level(proj, task, "ask", ME)
    assert _look(proj, task)["did"][0]["how"] == "asked" and git == [] and question == []
    _look(proj, task)
    assert len(_open(proj, helper["id"])) == 1
    _yes(proj, helper["id"])
    assert git == ([41] if task == "git" else []) and question == ([] if task == "git" else [helper["id"]])


def test_a_yes_never_covers_another_git_step(proj, helper, git, monkeypatch):
    managerrights.set_level(proj, "git", "ask", ME)
    _look(proj, "git")
    other = [{"pid": 99, "wrapper": 40, "seconds": 25 * 60}]
    monkeypatch.setattr(runwatch, "tool_git", lambda pid, table: other)
    _yes(proj, helper["id"])
    assert git == []


def test_on_tell_it_is_said_once(proj, helper, git):
    managerrights.set_level(proj, "git", "tell", ME)
    assert _look(proj, "git")["did"][0]["how"] == "told" and _look(proj, "git")["did"] == []
    assert git == []


def test_the_question_ends_when_the_git_step_ended(proj, helper, git):
    managerrights.set_level(proj, "git", "ask", ME)
    _look(proj, "git")
    git.append(41)  # by itself
    managerrights.settle(proj)
    assert _open(proj, helper["id"]) == []


def _actions(proj):
    return {r["action"] for r in tend.plan(proj)}


def test_the_watcher_leaves_them_unless_they_are_on_alone(proj, helper, git, question):
    assert {"stop_tool_git", "account"} <= _actions(proj)
    managerrights.set_level(proj, "git", "ask", ME)
    managerrights.set_level(proj, "account", "off", ME)
    assert not {"stop_tool_git", "account"} & _actions(proj)
    assert runs_live.check_account(proj, helper["id"], "r_1", {}) is False and question == []
    managerservice.switch(proj, False, ME)
    assert {"stop_tool_git", "account"} <= _actions(proj)  # off: as it was before there was a Manager


# ---- 4: To do runs low -------------------------------------------------------------------------------------


@pytest.fixture
def backlog(proj):
    config.set_key(proj, "workflow", "dispatcher", True)
    config.set_ready_low(proj, "3")
    rows = [tickets.create(proj, title, ME) for title in ("One", "Two", "Later: three", "Draft four")]
    held = tickets.create(proj, "Mine", ME, fields={"owner": "t"})
    return [t["id"] for t in rows], held["id"]


def _statuses(proj, ids):
    return [tickets.load(proj, i)["status"] for i in ids]


def test_low_moves_what_the_script_moved_and_leaves_what_it_left(proj, backlog):
    ids, held = backlog
    assert managerrights.level(proj, "low") == "alone"  # the owner's own setting: it keeps its right
    dispatcher.refill(proj)
    assert _statuses(proj, ids) == ["ready", "ready", "open", "open"] and _statuses(proj, [held]) == ["open"]
    assert _done(proj) == ["Moved to To do"] * 2
    assert _look(proj, "low")["found"] == []


def test_low_on_ask_asks_for_the_same_tickets_without_ai(proj, backlog, monkeypatch):
    from orch import managerruns

    monkeypatch.setattr(managerruns, "judge", lambda *a: pytest.fail("no AI here"))
    ids, _ = backlog
    managercost.set_limit(proj, 5, ME)
    managerrights.set_level(proj, "low", "ask", ME)
    assert dispatcher.refill(proj) == [] and _statuses(proj, ids[:2]) == ["open", "open"]
    assert [d["how"] for d in _look(proj, "low")["did"]] == ["asked", "asked"]
    _yes(proj, ids[0])
    assert _statuses(proj, ids[:2]) == ["ready", "open"]


# ---- 7: the watchdog ---------------------------------------------------------------------------------------


@pytest.fixture
def broken(monkeypatch):
    """A background part is not running. Returns (parts, helpers started)."""
    parts, starts = [{"addon": "beta", "running": False}], []
    monkeypatch.setattr(addons, "active_manifests", lambda root: {})
    monkeypatch.setattr(services, "workspace_rows", lambda root: parts)
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **k: starts.append(tid) or {})
    monkeypatch.setattr(watchdog, "MIN_GAP", 0)
    return parts, starts


@pytest.fixture
def room(proj, monkeypatch):
    """The Manager may use AI today, and orch can read what a helper costs."""
    monkeypatch.setattr(managercost, "countable", lambda root, agent=None: True)
    config.set_by_person(proj, "manager", "limit_usd", 100)


def _watchdog_tickets(proj):
    return [t for t in tickets.list_all(proj) if t["title"].startswith("Watchdog")]


def test_the_watchdog_on_alone_opens_one_ticket_with_a_helper(proj, broken, room):
    managerrights.set_level(proj, "watchdog", "alone", ME)
    assert config.watchdog_on(proj) is True  # one switch, wherever it is set
    _look(proj, "watchdog")
    assert _watchdog_tickets(proj) == []  # once is a restart
    _look(proj, "watchdog")
    _look(proj, "watchdog")
    (t,) = _watchdog_tickets(proj)
    assert t["priority"] == "high" and broken[1] == [t["id"]] and _done(proj) == ["Opened a ticket"]


def test_the_watchdogs_helper_stays_under_the_limit_of_the_day(proj, broken, room):
    """The Manager is on: a start nobody said yes to needs room under its limit, and counts there."""
    starts = broken[1]
    config.set_by_person(proj, "manager", "limit_usd", 0)
    managerrights.set_level(proj, "watchdog", "alone", ME)
    for _ in range(4):
        _look(proj, "watchdog")
    (t,) = _watchdog_tickets(proj)
    said = [h for h in tickets.load(proj, t["id"])["history"] if "limit" in h["text"]]
    assert starts == [] and len(said) == 1  # the ticket is there, and says once why nobody is on it
    config.set_by_person(proj, "manager", "limit_usd", 100)
    _look(proj, "watchdog")
    assert starts == [t["id"]]
    row = managercost._read(proj)["helpers"][t["id"]]
    assert row["task"] == "watchdog" and row["alone"] is True  # at the limit it is stopped like the others


def test_the_watchdogs_helper_after_a_yes_counts_as_the_persons(proj, broken):
    managerrights.set_level(proj, "watchdog", "ask", ME)
    _look(proj, "watchdog"), _look(proj, "watchdog")
    (_, q), *_ = managerrights.questions(proj)
    tickets.answer(proj, tickets.manager_id(proj), q["id"], "Open the ticket", ME, "dashboard", person=True)
    (t,) = _watchdog_tickets(proj)
    assert managercost._read(proj)["helpers"][t["id"]]["alone"] is False


def test_the_watchdog_on_ask_opens_it_after_the_yes(proj, broken):
    managerrights.set_level(proj, "watchdog", "ask", ME)
    _look(proj, "watchdog")
    assert _look(proj, "watchdog")["did"][0]["how"] == "asked" and _watchdog_tickets(proj) == []
    assert _look(proj, "watchdog")["did"] == []  # asked once
    _yes(proj, tickets.manager_id(proj))
    (t,) = _watchdog_tickets(proj)
    assert broken[1] == [t["id"]]


def test_a_look_starts_no_helper_nobody_said_yes_to(proj, broken, monkeypatch):
    """Alone could not start the helper; then the owner set it to Tells me."""
    parts, starts = broken
    managerrights.set_level(proj, "watchdog", "alone", ME)
    with monkeypatch.context() as m:
        m.setattr(runs, "start", lambda *a, **k: (_ for _ in ()).throw(Refused("no place")))
        _look(proj, "watchdog"), _look(proj, "watchdog")
    managerrights.set_level(proj, "watchdog", "tell", ME)
    _look(proj, "watchdog")
    assert len(_watchdog_tickets(proj)) == 1 and starts == []


def test_the_watchdog_question_ends_when_the_problem_is_gone(proj, broken):
    managerrights.set_level(proj, "watchdog", "ask", ME)
    _look(proj, "watchdog"), _look(proj, "watchdog")
    broken[0].clear()
    _look(proj, "watchdog")
    managerrights.settle(proj)
    assert _open(proj, tickets.manager_id(proj)) == []


def test_the_watchdog_only_tells_until_the_owner_says_more(proj, broken):
    _look(proj, "watchdog")
    assert len(_look(proj, "watchdog")["found"]) == 1 and _watchdog_tickets(proj) == []
    managerrights.set_level(proj, "watchdog", "off", ME)
    assert watchdog.run_pass(proj) == {"skipped": "off"}


# ---- 1, 5 and 6: the jobs of add-ons -----------------------------------------------------------------------


class Addon:
    """The add-ons' commands, recorded; `found` is what a look prints."""

    def __init__(self, proj):
        self.proj, self.ran, self.found, self.done = proj, [], [], (0, "TEAMCO is used first now")

    def __call__(self, root, name, args):
        self.ran.append([name, *args])
        if args[-3:-2] in (["on"], ["off"]):
            row = next(r for n, r in managerparts._addon_rows(root) if r.get("on", [None])[0] == args[0])
            path, on = addons.home(root) / name / "settings.json", args[-3] == "on"
            if row["setting"]["where"] == "computer":
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({row["setting"]["key"]: on}), encoding="utf-8")
            else:
                config.set_key(root, *row["setting"]["key"].split("."), on)
            return 0, ""
        if "look" in args or "manager-look" in args:
            return 0, json.dumps({"found": self.found})
        return self.done


@pytest.fixture
def addon(proj, monkeypatch):
    monkeypatch.setattr(addons, "active_manifests", lambda root: _manifests())
    a = Addon(proj)
    monkeypatch.setattr(managerparts, "_run", a)
    return a


def test_health_says_what_is_down(proj, addon):
    addon.found = [{"key": "Relay", "line": "Relay: no answer"}]
    e = _look(proj, "pull-requests-health")
    assert e["found"] == ["Relay: no answer"] and e["did"] == []
    assert _look(proj, "pull-requests-health")["new"] == []  # new only once
    with pytest.raises(Refused, match="can only be set to: Off, Tells me"):
        managerrights.set_level(proj, "pull-requests-health", "alone", ME)


def test_the_account_order_has_one_switch(proj, addon):
    assert _look(proj, "usage-pace")["found"] == [] and addon.ran == []  # Alone: Usage does it itself
    managerrights.set_level(proj, "usage-pace", "ask", ME)
    assert addon.ran == [["usage", "pace", "off", "--by", ME]]  # so Usage leaves the order now
    addon.found = [{"key": "acc_2", "line": "Use TEAMCO first: it loses 3% per hour"}]
    assert _look(proj, "usage-pace")["did"][0]["how"] == "asked"
    _yes(proj, tickets.manager_id(proj))
    assert addon.ran[-1] == ["usage", "manager", "first", "acc_2"]
    assert _done(proj)[-1] == "TEAMCO is used first now"
    managerrights.set_level(proj, "usage-pace", "alone", ME)
    assert addon.ran[-1] == ["usage", "pace", "on", "--by", ME]


def test_the_order_question_ends_when_it_is_no_longer_so(proj, addon):
    managerrights.set_level(proj, "usage-pace", "ask", ME)
    addon.found = [{"key": "acc_2", "line": "Use TEAMCO first"}]
    _look(proj, "usage-pace")
    managerrights.settle(proj)
    assert len(_open(proj, tickets.manager_id(proj))) == 1
    addon.found = []
    _look(proj, "usage-pace")
    managerrights.settle(proj)
    assert _open(proj, tickets.manager_id(proj)) == []


def test_the_daily_summary_has_one_switch(proj, addon):
    managerrights.set_level(proj, "pull-requests-daily", "alone", ME)
    assert config.file_switch(proj, "pull_requests", "daily_summary", False) is True
    config.set_key(proj, "pull_requests", "daily_summary", False)  # turned off in its old place
    assert managerrights.level(proj, "pull-requests-daily") == "off"


def test_an_addon_that_gives_no_answer_is_a_failed_look(proj, addon, monkeypatch):
    monkeypatch.setattr(managerparts, "_run", lambda *a: (1, "Traceback"))
    e = _look(proj, "pull-requests-health")
    assert e["ok"] is False and "gave no answer" in e["error"]


# ---- the rights --------------------------------------------------------------------------------------------


def test_an_ai_run_cannot_hand_in_these_jobs(proj):
    from orch import managerruns

    text = managerruns.prompt(proj, managerservice.TASKS["low"], [], [], "")
    assert re.search(r"^- ready:", text, re.M)
    assert not re.search(r"^- (git|account|watchdog|part):", text, re.M)
    assert managerrights.own_job({"action": "git"}) and not managerrights.own_job({"action": "ready"})


def test_a_helper_cannot_turn_a_job_on(proj):
    with pytest.raises(Refused):
        managerrights.set_level(proj, "watchdog", "alone", "agent:claude")
    assert config.watchdog_on(proj) is False


def test_set_all_reaches_every_job_as_far_as_it_goes(proj, addon):
    managerrights.set_level(proj, "all", "ask", ME)
    now = {k: managerrights.level(proj, k) for k in SEVEN}
    assert now.pop("pull-requests-health") == "tell" and now.pop("pull-requests-daily") == "off"
    assert set(now.values()) == {"ask"}


def test_the_record_and_the_page_say_what_a_part_did(proj, helper, run):
    now = time.time()
    _look(proj, "git")
    managerparts.did(proj, "git", "Stopped a hung git step", helper["id"])
    d = managerview.view(proj, now)
    assert d["did"][0]["text"] == "Stopped a hung git step" and d["done"] == 1
    assert next(t for t in d["tasks"] if t["id"] == "git")["last"]["count"] == 0  # still the look
    assert "Stopped a hung git step" in run("manager", "record")[1]
    managerservice.switch(proj, False, ME)
    n = len(managerservice.record(proj))
    managerparts.did(proj, "git", "Stopped another")
    assert len(managerservice.record(proj)) == n


@pytest.mark.parametrize(
    "bad",
    [
        {"levels": ["off", "tell", "ask"]},  # nothing to do after the yes
        {"levels": ["off", "tell", "alone"]},  # no switch of its own
        {"levels": ["tell"]},
        {"may": "alone"},
        {"every": 1},
        {"id": "Bad id"},
        {"setting": {"where": "workspace", "key": "a.b", "default": True}},  # no on and off
    ],
)
def test_a_manifest_entry_is_checked(bad):
    good = {"id": "x", "title": "X", "does": "Looks.", "every": 60, "levels": ["off", "tell"], "look": ["x"]}
    addons._check_manager_task({"manager_task": [good]})
    with pytest.raises(Refused, match="manager_task"):
        addons._check_manager_task({"manager_task": [{**good, **bad}]})


# ---- found in the last read of the rights ------------------------------------------------------------------


def test_a_helper_cannot_loosen_a_job_by_turning_the_manager_off(proj):
    managerrights.set_level(proj, "git", "off", ME)
    with pytest.raises(Refused, match="Only a person"):
        managerservice.switch(proj, False, "agent:claude")
    assert managerservice.is_on(proj)
    managerrights.set_level(proj, "git", "alone", ME)  # nothing gets more rights by it: anyone may
    assert managerservice.switch(proj, False, "agent:claude")["changed"] is True


def test_what_waited_while_it_asked_starts_nothing_above_the_limit_on_alone(proj, broken, monkeypatch):
    managerrights.set_level(proj, "watchdog", "ask", ME)
    monkeypatch.setattr(managercost, "countable", lambda root, agent=None: True)
    _look(proj, "watchdog"), _look(proj, "watchdog")
    managerrights.set_level(proj, "watchdog", "alone", ME)
    monkeypatch.setattr(watchdog, "MIN_GAP", 10_000)  # the next pass comes too soon to look itself
    _look(proj, "watchdog"), _look(proj, "watchdog")
    assert len(_watchdog_tickets(proj)) == 1 and broken[1] == []


def test_a_yes_to_the_watchdog_covers_only_the_problems_it_was_asked_about(proj, broken):
    managerrights.set_level(proj, "watchdog", "ask", ME)
    _look(proj, "watchdog"), _look(proj, "watchdog")
    (_, q), *_ = managerrights.questions(proj)
    broken[0].append({"addon": "gamma", "running": False})
    watchdog.run_pass(proj), watchdog.run_pass(proj)
    tickets.answer(proj, tickets.manager_id(proj), q["id"], "Open the ticket", ME, "dashboard", person=True)
    (t,) = _watchdog_tickets(proj)
    assert "gamma" not in t["note"] and list(watchdog.load_state(proj)["pending"]) == ["background:gamma"]


def test_a_yes_whose_problem_went_away_starts_nothing_later(proj, broken, monkeypatch):
    def refuse(*a, **k):
        raise Refused("No agent here.")

    monkeypatch.setattr(runs, "start", refuse)
    managerrights.set_level(proj, "watchdog", "ask", ME)
    _look(proj, "watchdog"), _look(proj, "watchdog")
    (_, q), *_ = managerrights.questions(proj)
    tickets.answer(proj, tickets.manager_id(proj), q["id"], "Open the ticket", ME, "dashboard", person=True)
    late = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **k: late.append(tid) or {})
    broken[0].clear()
    watchdog.run_pass(proj), watchdog.run_pass(proj)
    assert late == []
