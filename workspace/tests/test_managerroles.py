"""ORCH-4699: the roles that ran before the Manager (the helper watcher, the Reviewer) are its tasks with one
switch each. They keep their runner, times and rights: in every state of an update each role runs exactly
once, and one that was switched off stays off. The minutes here are the real ones: the service's question
(ownpasses.ask), each pass it starts, the Manager's own pass and the workspace's repeats."""

import json
import shutil

import pytest

from orch import (
    addons,
    brake,
    config,
    dispatcher,
    managerrights,
    managerroles,
    managerservice,
    managerview,
    ownpasses,
    procs,
    releasekeeper,
    reviewer,
    tend,
    tickets,
)
from orch.errors import Refused

ME = "human:t"
COMMAND = {"watcher": ("run", "tend"), "reviewer": ("review", "tend")}
FIRST = {name: config.ROLE_SWITCHES[name][0] for name in managerroles.TASK}
every_role = pytest.mark.parametrize("name", list(managerroles.TASK))


@pytest.fixture(autouse=True)
def quiet(proj, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    monkeypatch.setattr(addons, "_running_here", lambda root: {"automation"})
    monkeypatch.setattr(ownpasses, "_startable", lambda root, now: [])
    config._switch_state()  # this computer had its changeover (ORCH-5821)


@pytest.fixture
def passes(monkeypatch):
    """Every whole pass of a role, by whoever made it: [(root, name)]."""
    made = []
    real = ownpasses.note_ran
    monkeypatch.setattr(
        ownpasses, "note_ran", lambda root, name: made.append((root, name)) or real(root, name)
    )

    return made


class Clock:
    """The service of a workspace: once a minute it asks, and its script repeats run on their own plan."""

    def __init__(self, root, run, monkeypatch):
        self.root, self.run, self.at, self.patch = root, run, ownpasses.time.time(), monkeypatch
        monkeypatch.setattr(ownpasses.time, "time", lambda: self.at)
        self.began = []  # passes run in a process of their own, after the question
        begin = lambda root, argv, **kw: self.began.append((root, argv[argv.index("--run") + 1])) or True  # noqa: E731
        monkeypatch.setattr(procs, "background_start", begin)

    def minutes(self, n, *repeats):
        for _ in range(n):
            ownpasses.ask(self.root, "automation", tuple(repeats))
            while self.began:
                ownpasses.run(*self.began.pop())
            for name in repeats:
                every = ownpasses.WATCHER_EVERY if name == "watcher" else ownpasses.REVIEWER_EVERY
                if int(self.at) // 60 % (every // 60) == 0:
                    self.patch.chdir(self.root)
                    assert self.run(*COMMAND[name])[0] == 0
            self.at += 60


@pytest.fixture
def clock(proj, run, monkeypatch):
    return Clock(proj, run, monkeypatch)


def _count(passes, name, root=None):
    return sum(n == name and root in (None, r) for r, n in passes)


def _times(name, minutes=30):
    return minutes * 60 // (ownpasses.WATCHER_EVERY if name == "watcher" else ownpasses.REVIEWER_EVERY)


def _turn_on(root, name, key=None):
    config._set_switch(root, key or FIRST[name], True, ME)


def _off(root, name):
    managerrights.set_level(root, managerroles.TASK[name], "off", ME)


def _alone(root, name):
    managerrights.set_level(root, managerroles.TASK[name], "alone", ME)


def _level(root, name):
    return managerrights.level(root, managerroles.TASK[name])


def _before_update(root, name):
    """The files as the version before left them: no word about repeats or the last run, nothing in the orch
    home about roles."""
    path = ownpasses._path(root)
    state = json.loads(path.read_text(encoding="utf-8"))
    state.pop("ran", None)
    state["asked"].pop("repeats", None)
    path.write_text(json.dumps(state), encoding="utf-8")
    assert config.role_off(root, name) is None


# ---- each role runs exactly once ----


@every_role
@pytest.mark.parametrize("manager", [True, False])
def test_an_updated_workspace_runs_the_role_once_before_and_after(proj, clock, passes, name, manager):
    managerservice.switch(proj, manager, ME)
    _turn_on(proj, name)
    clock.minutes(30)
    assert _count(passes, name) == _times(name)
    _before_update(proj, name)
    passes.clear()
    clock.minutes(30)  # the new version, on what the old one left: no pass more, none less
    assert _count(passes, name) == _times(name) and _level(proj, name) == "alone"


@every_role
def test_while_the_update_goes_on_a_pass_of_the_old_version_keeps_the_new_one_out(proj, clock, passes, name):
    """Both versions meet at the same lock and the same state file, by the names the old one uses."""
    from orch import runs

    _turn_on(proj, name)
    with procs.file_lock(runs.run_dir(proj) / f"own-{name}.lock", 0.0) as got:  # the old one is at it
        assert got
        clock.minutes(10)
        assert _count(passes, name) == 0
    clock.minutes(1)
    assert _count(passes, name) == 1
    row = json.loads((runs.run_dir(proj) / "own-passes.json").read_text(encoding="utf-8"))[name]
    assert row["at"] == clock.at - 60  # an old service reads when it started, and leaves it


@every_role
@pytest.mark.parametrize("manager", [True, False])
def test_a_repeat_made_by_hand_keeps_the_role_and_nobody_runs_it_beside(proj, clock, passes, name, manager):
    managerservice.switch(proj, manager, ME)
    _turn_on(proj, name)
    clock.minutes(30, name)
    assert _count(passes, name) == _times(name) and _level(proj, name) == "alone"
    passes.clear()
    clock.minutes(30)  # the repeat is gone: orch's own pass takes over
    assert _count(passes, name) == _times(name)


@every_role
def test_the_managers_own_pass_never_runs_a_role(proj, clock, passes, name):
    managerservice.switch(proj, True, ME)
    _turn_on(proj, name)
    assert managerservice.run(proj)["looks"]
    assert _count(passes, name) == 0
    assert managerroles.TASK[name] not in [t for t, _ in managerservice.due(proj)]
    with pytest.raises(Refused, match="works by itself"):
        managerservice.look(proj, managerroles.TASK[name], "you")


@every_role
def test_on_two_computers_only_the_one_where_a_person_turned_it_on_runs_it(
    proj, clock, passes, name, monkeypatch, tmp_path
):
    """The same workspace, kept the same by sync: the second computer has its files, not the person's word."""
    _turn_on(proj, name)
    other = tmp_path.parent / f"{tmp_path.name}_second" / "ws"
    shutil.copytree(proj, other, ignore=shutil.ignore_patterns("run"))
    first, second = addons.home(), tmp_path.parent / f"{tmp_path.name}_second" / "orchhome"
    for _ in range(30):
        monkeypatch.setattr(addons, "home", lambda root=None: first)
        clock.root = proj
        clock.minutes(1)
        monkeypatch.setattr(addons, "home", lambda root=None: second)
        config._switch_state()
        ownpasses.ask(other, "automation")
        assert clock.began == [] and _level(other, name) == "off"
    assert _count(passes, name, proj) == _count(passes, name) == _times(name)


@every_role
def test_a_copied_workspace_runs_nothing_until_a_person_turns_it_on_there(
    proj, clock, passes, name, tmp_path
):
    _turn_on(proj, name)
    clock.minutes(1, name)  # the copy also takes along that a repeat ran it here
    copy = tmp_path.parent / f"{tmp_path.name}_copy"
    shutil.copytree(proj, copy)
    passes.clear()
    clock.root = copy
    clock.minutes(30)
    assert passes == [] and _level(copy, name) == "off"
    assert "files" in managerroles.words(copy, name)
    _alone(copy, name)
    clock.minutes(30)
    assert _count(passes, name, copy) == _times(name)


def test_a_repeat_named_in_copied_files_is_not_running_there(proj, clock, monkeypatch, tmp_path):
    clock.minutes(1, "watcher")
    copy = tmp_path.parent / f"{tmp_path.name}_copy"
    shutil.copytree(proj, copy)
    monkeypatch.setattr(addons, "_running_here", lambda root: {"automation"} if root == proj else set())
    assert _level(proj, "watcher") == "alone" and _level(copy, "watcher") == "off"
    with pytest.raises(Refused, match="orch start"):
        _alone(copy, "watcher")
    assert not config.dispatcher_on(copy)


# ---- off stays off, on gives back what was there ----


@every_role
@pytest.mark.parametrize("manager", [True, False])
@pytest.mark.parametrize("repeat", [True, False])
def test_switched_off_it_stays_off_whoever_ran_it(proj, clock, passes, name, manager, repeat):
    managerservice.switch(proj, True, ME)
    _turn_on(proj, name)
    clock.minutes(1, *([name] if repeat else []))
    _off(proj, name)
    if not manager:
        managerservice.switch(proj, False, ME)
    passes.clear()
    clock.minutes(30, *([name] if repeat else []))
    assert passes == [] and _level(proj, name) == "off"
    # a helper, or another computer through sync, writes the switch into the file: still nothing
    config._set_switch(proj, FIRST[name], True, "agent:claude")
    clock.minutes(30, *([name] if repeat else []))
    assert passes == [] and _level(proj, name) == "off"


@every_role
def test_off_holds_when_the_file_said_off_for_a_moment_and_sync_brings_it_back(proj, clock, passes, name):
    _turn_on(proj, name)
    config.set_key(proj, "workflow", FIRST[name], False)  # another computer turned it off for all
    assert _level(proj, name) == "off"
    _off(proj, name)  # and the person here says off as well
    config.set_key(proj, "workflow", FIRST[name], True)
    clock.minutes(30)
    clock.minutes(30, name)
    assert passes == [] and _level(proj, name) == "off" and config.switches_here(proj) == []


@every_role
def test_on_never_takes_along_a_switch_that_came_with_the_files(proj, clock, passes, name):
    clock.minutes(1, name)
    _off(proj, name)
    other = config.ROLE_SWITCHES[name][-1]  # for the watcher: the one switch, with a repeat that would use it
    config.set_key(proj, "workflow", other, True)
    with pytest.raises(Refused, match="came turned on"):
        _alone(proj, name)
    assert _level(proj, name) == "off" and config.switches_here(proj) == []
    passes.clear()
    clock.minutes(30, name)
    assert passes == []


def test_a_repeat_alone_goes_on_after_off_and_on_with_no_right_more(proj, clock, passes):
    """`orch run tend` as a repeat, with "Start tickets by themselves" off: On must not turn that on."""
    clock.minutes(1, "watcher")
    assert _level(proj, "watcher") == "alone" and not config.dispatcher_on(proj)
    _off(proj, "watcher")
    passes.clear()
    clock.minutes(30, "watcher")
    assert passes == [] and _level(proj, "watcher") == "off"
    _alone(proj, "watcher")
    clock.minutes(30, "watcher")
    assert _count(passes, "watcher") == _times("watcher")
    assert not config.dispatcher_on(proj) and config.switches_here(proj) == []


@every_role
def test_the_switch_in_settings_and_the_task_are_one_truth(proj, clock, passes, run, name):
    key = f"workflow.{FIRST[name]}"
    assert _level(proj, name) == "off"
    assert run("config", "set", key, "on", "--by", ME)[0] == 0
    assert _level(proj, name) == "alone"
    _off(proj, name)
    assert run("config", "get", key)[1].strip() == "False"
    assert run("config", "set", key, "on", "--by", ME)[0] == 0  # the last word of a person counts
    assert _level(proj, name) == "alone" and config.role_off(proj, name) is None
    clock.minutes(1)
    assert _count(passes, name) == 1


@every_role
def test_only_the_owner_switches_a_role(proj, name):
    _turn_on(proj, name)
    for level in ("off", "alone"):
        with pytest.raises(Refused, match="owner"):
            managerrights.set_level(proj, managerroles.TASK[name], level, "agent:claude")
    assert _level(proj, name) == "alone"


@every_role
def test_set_all_leaves_a_role_as_it_is(proj, name):
    managerservice.switch(proj, True, ME)
    _turn_on(proj, name)
    for value in ("tell", "ask", "alone"):
        assert managerroles.TASK[name] not in managerrights.set_level(proj, "all", value, ME)
        assert _level(proj, name) == "alone"
    with pytest.raises(Refused, match="can only be set to: Off, Alone"):
        managerrights.set_level(proj, managerroles.TASK[name], "ask", ME)


@every_role
def test_paused_nothing_runs_and_the_switch_is_kept(proj, clock, passes, name):
    _turn_on(proj, name)
    brake.pause(proj, ME)
    clock.minutes(30)
    assert passes == [] and _level(proj, name) == "alone"


def _review(root):
    """Which of the Reviewer's switches are on here."""
    here = config.switches_here(root)
    return [k for k in managerroles._switched_on(root, "reviewer") if k in here]


def test_the_reviewer_comes_back_with_exactly_the_switches_it_had(proj, clock, passes):
    for key in ("reviewer", "reviewer_answers"):
        _turn_on(proj, "reviewer", key)
    config.set_reviewer_kinds(proj, "small_bug")
    _off(proj, "reviewer")
    assert _review(proj) == [] and not any(
        f(proj)
        for f in (config.reviewer_on, config.auto_reviewer_on, config.away_on, config.reviewer_answers_on)
    )
    _off(proj, "reviewer")  # a second Off forgets nothing
    _alone(proj, "reviewer")
    assert _review(proj) == ["reviewer", "reviewer_answers"]
    assert config.reviewer_kinds(proj) == ["small_bug"] and config.reviewer_mode(proj) == "accept"
    clock.minutes(1)
    assert _count(passes, "reviewer") == 1


def test_the_first_on_gives_the_smallest_reviewer(proj):
    _alone(proj, "reviewer")
    assert _review(proj) == ["reviewer"]


def test_away_for_the_night_never_comes_back_by_itself(proj):
    for key in ("auto_reviewer", "away"):
        _turn_on(proj, "reviewer", key)
    _off(proj, "reviewer")
    _alone(proj, "reviewer")
    assert _review(proj) == ["auto_reviewer"]


def test_on_names_what_came_with_the_files_and_turns_nothing_on(proj):
    config.set_key(proj, "workflow", "away", True)
    with pytest.raises(Refused, match="Away for the night.*orch config set workflow.away on"):
        _alone(proj, "reviewer")
    assert _review(proj) == [] and _level(proj, "reviewer") == "off"


def test_a_change_on_the_manager_page_stands_with_the_other_rule_changes(proj, run):
    _turn_on(proj, "reviewer")
    _off(proj, "reviewer")
    rows = json.loads(run("config", "changes", "--json")[1])
    assert "The Reviewer: off" in json.dumps(rows)


# ---- what the page and the commands say ----


def _row(root, name):
    return next(t for t in managerview.view(root)["tasks"] if t["id"] == managerroles.TASK[name])


@every_role
def test_the_page_shows_the_role_its_switch_and_when_it_ran(proj, clock, name):
    row = _row(proj, name)
    assert (row["role"], row["may"], row["levels"], row["ran"]) == (True, "off", ["off", "alone"], None)
    _turn_on(proj, name)
    clock.minutes(1)
    row = _row(proj, name)
    assert row["may"] == "alone" and row["ran"] == managerservice._iso(clock.at - 60)
    assert ownpasses.SWITCHES[FIRST[name]][1] in row["note"] and "repeat" not in row["when"]
    clock.minutes(1, name)
    assert row["when"] + ", by a repeat of this workspace" == _row(proj, name)["when"]


def test_the_page_says_when_nothing_runs_it(proj, monkeypatch):
    _turn_on(proj, "watcher")
    monkeypatch.setattr(addons, "_running_here", lambda root: set())
    assert _row(proj, "watcher")["note"].startswith("Nothing happens by itself yet")


def test_the_watchers_pass_says_that_it_is_switched_off(proj, run, clock, monkeypatch):
    _turn_on(proj, "watcher")
    _off(proj, "watcher")
    monkeypatch.setattr(dispatcher, "run", lambda *a, **k: pytest.fail("the pass ran"))
    code, out, _ = run("run", "tend")
    assert code == 0 and "orch manager may helpers alone" in out
    assert tend.run(proj, dry_run=True)["off"] is True


# ---- the release keeper stays where it is ----


@pytest.fixture
def keeper(proj):
    t = tickets.create(proj, "Role: releases", ME)
    (proj / "clone").mkdir()
    for k, v in (("keeper", t["key"]), ("repo", "a/b"), ("clone", str(proj / "clone"))):
        config.set_key(proj, "github", f"release_{k}", v)
    return t


def test_the_release_keeper_is_shown_and_nothing_on_the_page_moves_it(proj, keeper, clock, monkeypatch):
    ran = []
    monkeypatch.setattr(releasekeeper, "run", lambda *a, **k: ran.append(a))
    managerservice.switch(proj, True, ME)
    row = next(t for t in managerview.view(proj)["tasks"] if t["id"] == "release-keeper")
    assert row["levels"] == [] and row["ran"] is None and keeper["key"] in row["when"]
    releasekeeper.set_hold(proj, "walk first")
    releasekeeper._write_state(releasekeeper.Cfg(proj), {"phase": "idle"})
    row = next(t for t in managerview.view(proj)["tasks"] if t["id"] == "release-keeper")
    assert row["ran"] and row["note"] == "New releases are on hold: walk first"
    assert "release-keeper" not in managerservice.tasks(proj)
    with pytest.raises(Refused, match="no task"):
        managerrights.set_level(proj, "release-keeper", "off", ME)
    managerrights.set_level(proj, "all", "off", ME)
    clock.minutes(30)
    managerservice.run(proj)
    assert ran == []  # only its own repeat runs it


def test_without_a_release_keeper_there_is_no_row(proj):
    assert "release-keeper" not in [t["id"] for t in managerview.view(proj)["tasks"]]


@every_role
def test_switched_off_no_other_part_of_orch_acts_for_the_role(proj, name):
    """Some act outside the pass (a ticket that closes itself, a new ticket's review mark, the card limits):
    all read the switches, so a switch in the file means nothing while the role is off here."""
    reads = {
        "dispatcher": config.dispatcher_on,
        "reviewer": config.reviewer_on,
        "auto_reviewer": config.auto_reviewer_on,
        "away": config.away_on,
        "reviewer_answers": config.reviewer_answers_on,
    }
    _turn_on(proj, name)
    _off(proj, name)
    for key in config.ROLE_SWITCHES[name]:
        config.set_key(proj, "workflow", key, True)  # sync, or a helper
        assert reads[key](proj) is False
        config._set_switch(proj, key, True, ME)
        assert reads[key](proj) is True
        _off(proj, name)


def test_a_finished_ticket_does_not_close_itself_while_the_reviewer_is_off(proj, monkeypatch):
    monkeypatch.setattr(reviewer, "closes_itself", lambda *a, **k: "all is shown")
    monkeypatch.setattr(tickets, "accept_for_owner", lambda *a, **k: "accepted")
    t = tickets.create(proj, "Price list", ME)
    _turn_on(proj, "reviewer")
    assert reviewer.close_now(proj, t["id"]) == "accepted"
    _off(proj, "reviewer")
    config.set_key(proj, "workflow", "reviewer", True)
    assert reviewer.close_now(proj, t["id"]) is None


def test_the_reviewers_pass_of_a_repeat_is_held_too(proj, monkeypatch):
    _turn_on(proj, "reviewer")
    _off(proj, "reviewer")
    config.set_key(proj, "workflow", "auto_reviewer", True)  # sync, or a helper
    monkeypatch.setattr(reviewer, "decide", lambda *a, **k: pytest.fail("the pass ran"))
    assert reviewer.run(proj)["off"] is True
