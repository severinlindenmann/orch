"""ORCH-5761: 'Start tickets by themselves' and the Reviewer work by themselves while they are on: the
background service asks once a minute, core starts the pass that is due; never while paused, never two at
once."""

import pytest

from orch import (
    addons,
    brake,
    config,
    dispatcher,
    managerservice,
    ownpasses,
    procs,
    resident,
    reviewer,
    tend,
    tickets,
)

NOW = 1_800_000_000.0


@pytest.fixture
def began(proj, monkeypatch):
    """The background starts, recorded instead of made (and the tickets a pass would start)."""
    out = {"argv": [], "free": True, "would": []}

    def start(root, argv, **kw):
        if out["free"]:
            out["argv"].append(argv[argv.index("orch") + 1 :])
        return out["free"]

    monkeypatch.setattr(procs, "background_start", start)
    monkeypatch.setattr(ownpasses, "_startable", lambda root, now: list(out["would"]))
    return out


def _ask(proj, at=0, *repeats):
    return ownpasses.ask(proj, "automation", repeats, now=NOW + at)["started"]


def test_with_every_switch_off_nothing_runs(proj, began):
    began["would"] = ["t_one00001"]
    assert _ask(proj) == [] and began["argv"] == []


def test_the_watcher_runs_at_once_then_every_five_minutes_and_sooner_for_a_new_ticket(proj, began):
    config.set_dispatcher(proj, True)
    assert _ask(proj) == ["watcher"]
    assert began["argv"] == [["run", "own-passes", "--run", "watcher", "--json"]]
    assert _ask(proj, 60) == []
    began["would"] = ["t_new00001"]  # a To do ticket is there: it starts within the next minute
    assert _ask(proj, 120) == ["watcher"]
    assert _ask(proj, 180) == []  # tried and refused: not once a minute
    assert _ask(proj, 419) == [] and _ask(proj, 420) == ["watcher"]


def test_one_pass_starts_one_helper_so_the_next_ticket_comes_a_minute_later(proj, began, monkeypatch):
    """Starts are paced: a pass started for two tickets tries one; the other is due at the next minute."""
    config.set_dispatcher(proj, True)
    began["would"] = ["t_one00001", "t_two00001"]
    assert _ask(proj) == ["watcher"]
    monkeypatch.setattr(ownpasses.time, "time", lambda: NOW + 5)
    ownpasses._note_tried(proj, ["t_one00001"])  # the pass is over
    assert _ask(proj, 60) == ["watcher"]
    monkeypatch.setattr(ownpasses.time, "time", lambda: NOW + 65)
    ownpasses._note_tried(proj, ["t_two00001"])
    assert _ask(proj, 120) == []  # both tried
    assert _ask(proj, 304) == [] and _ask(proj, 306) == ["watcher"]  # the first may be tried again


def test_a_ticket_tried_lately_goes_behind_the_others(proj, began, monkeypatch):
    config.set_dispatcher(proj, True)
    ids = []
    for title in ("One", "Two"):
        ids.append(tickets.create(proj, title, "human:t")["id"])
        tickets.set_status(proj, ids[-1], "ready", "human:t")
    load = {"load": lambda: (0.0, 8)}
    first, second = [c["ticket"] for c in dispatcher.run(proj, dry_run=True, now=NOW, **load)["would"]]
    began["would"] = [first]
    _ask(proj)
    monkeypatch.setattr(ownpasses.time, "time", lambda: NOW + 1)
    ownpasses._note_tried(proj, [first])
    would = [c["ticket"] for c in dispatcher.run(proj, dry_run=True, now=NOW + 60, **load)["would"]]
    assert would == [second, first]


def test_turned_off_it_stops_and_turned_on_again_it_runs_at_once(proj, began):
    config.set_dispatcher(proj, True)
    assert _ask(proj) == ["watcher"]
    config.set_dispatcher(proj, False)
    assert _ask(proj, 600) == []
    config.set_dispatcher(proj, True)
    assert _ask(proj, 660) == ["watcher"]


@pytest.mark.parametrize("on", ["set_reviewer", "set_auto_reviewer", "set_reviewer_answers"])
def test_the_reviewer_runs_every_fifteen_minutes_while_one_of_its_switches_is_on(proj, began, on):
    getattr(config, on)(proj, True)
    assert _ask(proj) == ["reviewer"]
    assert _ask(proj, 899) == [] and _ask(proj, 900) == ["reviewer"]


def test_nothing_starts_while_paused_and_it_goes_on_after(proj, began):
    config.set_dispatcher(proj, True)
    config.set_reviewer(proj, True)
    brake.pause(proj, "human:owner")
    assert ownpasses.ask(proj, "automation", now=NOW) == {"paused": True, "started": []}
    brake.resume(proj, "human:owner")
    assert _ask(proj, 60) == ["watcher", "reviewer"]


def test_a_pass_a_repeat_runs_is_left_to_it_and_taken_over_when_the_repeat_goes(proj, began):
    config.set_dispatcher(proj, True)
    config.set_reviewer(proj, True)
    assert _ask(proj, 0, "watcher", "reviewer") == []
    assert _ask(proj, 60, "reviewer") == ["watcher"]
    assert _ask(proj, 120) == ["reviewer"]


def test_a_busy_computer_is_asked_again_a_minute_later(proj, began):
    config.set_dispatcher(proj, True)
    began["free"] = False
    assert _ask(proj) == []
    began["free"] = True
    assert _ask(proj, 60) == ["watcher"]


def test_a_link_in_place_of_the_log_is_never_followed(proj, tmp_path):
    config.set_reviewer(proj, True)
    other = tmp_path / "other.txt"
    other.write_text("keep")
    log = resident._made_dir(proj) / "own-passes.log"
    log.symlink_to(other)
    assert _ask(proj) == [] and other.read_text() == "keep"


def test_never_two_at_once(proj, began, monkeypatch):
    config.set_dispatcher(proj, True)
    monkeypatch.setattr(tend, "run", lambda *a, **k: pytest.fail("a second pass ran"))
    with ownpasses.one(proj, "watcher") as got:
        assert got and _ask(proj) == []
        assert ownpasses.run(proj, "watcher") == {"pass": "watcher", "ran": False}


def test_the_own_watcher_pass_stands_back_from_a_pass_that_is_at_work(proj, monkeypatch):
    lock = tend._lock
    monkeypatch.setattr(tend, "_lock", lambda root, wait: lock(root, 0.05))
    monkeypatch.setattr(tend, "_run", lambda *a: pytest.fail("a second pass ran"))
    with lock(proj, 1):
        assert tend.run(proj, alone=True)["busy"] is True


def test_the_pass_looks_at_the_switch_and_the_pause_again(proj, monkeypatch):
    ran = []
    monkeypatch.setattr(tend, "run", lambda root, **k: ran.append("watcher") or {"actions": []})
    monkeypatch.setattr(reviewer, "run", lambda root: ran.append("reviewer") or {"actions": []})
    monkeypatch.setattr(managerservice, "run", lambda root: ran.append("manager") or {"looks": []})
    monkeypatch.setenv(procs.BG_DEPTH, "1")
    for name in ownpasses.PASSES:
        assert ownpasses.run(proj, name)["ran"] is False
    config.set_dispatcher(proj, True)
    config.set_auto_reviewer(proj, True)
    config.set_manager(proj, True)
    for name in ownpasses.PASSES:
        assert ownpasses.run(proj, name)["ran"] is True
    assert ran == ["watcher", "reviewer", "manager"]
    assert procs.bg_depth() == 0  # a helper it starts is no background work
    brake.pause(proj, "human:owner")
    assert ownpasses.run(proj, "watcher")["ran"] is False


def test_a_ticket_the_dispatcher_may_start_counts_and_a_backlog_one_never(proj, monkeypatch):
    seen = []

    def run(root, dry_run=False, now=None):
        seen.append(dry_run)
        return {"on": True, "would": [{"ticket": "t_one00001"}]}

    monkeypatch.setattr(dispatcher, "run", run)
    assert ownpasses._startable(proj, NOW) == ["t_one00001"] and seen == [True]  # only looked


def test_the_switches_say_when_nothing_runs_them(proj, run, began, monkeypatch):
    on = ("config", "set", "workflow.dispatcher", "on", "--by", "human:owner")
    out = run(*on)[1]
    assert "Nothing happens by itself yet" in out and "orch addon add automation" in out
    assert "Nothing happens by itself yet" in run("config", "set", "workflow.reviewer", "on")[1]
    assert "yet" not in run("config", "set", "workflow.reviewer", "off")[1]
    ownpasses.ask(proj, "automation")
    monkeypatch.setattr(addons, "active", lambda root: {"automation"})
    assert "not running here. Start it: orch start" in run(*on)[1]  # it asked, then it was stopped
    monkeypatch.setattr(addons, "_running_here", lambda root: {"automation"})
    assert "every minute" in run(*on)[1] and ownpasses.runs_here(proj)
    assert not ownpasses.runs_here(proj, now=ownpasses.time.time() + 3600)


def test_the_question_goes_through_the_permanent_process_and_the_pass_does_not():
    assert resident.is_poll(["run", "own-passes", "--from", "automation", "--json"])
    assert not resident.is_poll(["run", "own-passes", "--run", "watcher"])
