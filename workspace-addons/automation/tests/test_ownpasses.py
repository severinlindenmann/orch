"""ORCH-5761: Automation asks core once a minute for orch's own passes, and names the ones a script repeat runs."""

import json

import pytest
from conftest import T, add_ticket, calls

from orch_automation import ownpasses, scripts
from orch_automation.loop import Scheduler


@pytest.fixture(autouse=True)
def allowed_list_here(tmp_path, monkeypatch):
    monkeypatch.setattr(scripts, "_allowed_path", lambda: tmp_path / "allowed.json")
    monkeypatch.setattr(scripts, "an_agent", lambda by=None: None)


def asked(ws):
    return [c["args"][2:] for c in calls(ws) if c["args"][:2] == ["run", "own-passes"]]


def role(ws, **auto):
    """The owner's kind of workspace: one repeat that runs both passes as scripts."""
    scripts.add(ws, "helper-tend", ["/usr/local/bin/orch", "run", "tend"])
    scripts.add(ws, "reviewer", ["/bin/sh", "-c", "orch review tend"])
    group = {"helper-tend": "*/5 * * * *", "reviewer": "*/15 * * * *"}
    ext = {"recurring": True, "cron": "*/5 * * * *", "tz": "UTC", "group": group, **auto}
    add_ticket(ws, "t_role0001", status="ready", ext={"automation": ext})


def test_a_fresh_workspace_asks_once_a_minute_and_names_no_repeat(ws):
    s = Scheduler(ws)
    s.tick(T(8))
    s.tick(T(8, 0))  # the loop looks more often while it watches a start
    assert asked(ws) == [["--from", "automation"]]
    s.tick(T(8, 1))
    assert len(asked(ws)) == 2


def test_paused_it_still_shows_that_it_runs(ws):
    p = ws / ".orch" / "run" / "paused.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{}")
    Scheduler(ws).tick(T(8))
    assert asked(ws) == [["--from", "automation"]]  # core refuses to start anything while paused


def test_the_hand_made_repeats_keep_their_passes(ws):
    role(ws)
    Scheduler(ws).tick(T(8))
    assert asked(ws) == [["--from", "automation", "--repeat", "reviewer", "--repeat", "watcher"]]


@pytest.mark.parametrize("how", ["paused", "daily", "not allowed", "removed"])
def test_a_repeat_that_does_not_run_the_pass_holds_nothing_back(ws, tmp_path, how):
    role(ws, **({"paused": True} if how == "paused" else {"cron": "0 9 * * *"} if how == "daily" else {}))
    if how == "not allowed":
        (tmp_path / "allowed.json").write_text(json.dumps([]))
    if how == "removed":
        scripts.remove(ws, "helper-tend")
        scripts.remove(ws, "reviewer")
    rows = [json.loads((ws / ".orch/tickets/t_role0001.json").read_text())]
    assert ownpasses.by_repeats(ws, rows) == []


@pytest.mark.parametrize(
    "argv, name",
    [
        (["orch", "run", "tend"], "watcher"),
        (["C:\\Tools\\orch.exe", "review", "tend", "--json"], "reviewer"),
        (["sh", "-c", "cd /x && orch run tend"], "watcher"),
        (["orch", "run", "tend", "--wakes"], None),
        (["orch", "run", "tend", "--dry-run"], None),
        (["orch", "review", "tend-releases"], None),
        (["orch", "review", "accepted"], None),
        (["echo", "run", "tend"], None),
        (None, None),
    ],
)
def test_which_command_is_which_pass(argv, name):
    assert ownpasses.pass_of(argv) == name
