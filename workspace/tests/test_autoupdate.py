"""Automatic update (Settings > About & updates): off until a person turns it on, installs only at a quiet
moment, keeps a note for Home with the new version and what changed (or why it failed)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from orch import autoupdate, updateinfo
from orch.errors import Refused

OLD, NEW = "a" * 40, "b" * 40
NOW = 1_800_000_000.0


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    (root / ".orch" / "run" / "tickets").mkdir(parents=True)
    installed = {"sha": OLD, "release": 16}
    monkeypatch.setattr(updateinfo, "installed", lambda: dict(installed))
    monkeypatch.setattr(
        updateinfo,
        "info",
        lambda use_cache=True: {
            "installed": {"sha": installed["sha"], "release": 16, "label": "orch 16"},
            "newest": {"sha": NEW, "release": 17, "label": "orch 17"},
            "update_available": installed["sha"] != NEW,
            "changes": ["Helpers tidy up a new ticket", "Sync shows where your copy lives"],
        },
    )
    monkeypatch.setattr(autoupdate, "_update_under_way", lambda: False)
    return SimpleNamespace(root=root, installed=installed)  # the test plays the update by changing installed


class Starter:
    def __init__(self, pid=None):
        self.calls, self.pid = 0, pid

    def __call__(self):
        self.calls += 1
        return self.pid or 999_999


def helper_running(root, pid):
    rec = {"run": "r_1", "ticket": "t_abc123", "pid": pid}
    (root / ".orch" / "run" / "tickets" / "t_abc123.json").write_text(json.dumps(rec))


def test_off_by_default_never_starts(ws):
    start = Starter()
    assert autoupdate.enabled() is False
    assert autoupdate.tick(ws.root, start, now=NOW) == "off"
    assert start.calls == 0


def test_only_a_person_turns_it_on_an_agent_may_turn_it_off():
    with pytest.raises(Refused):
        autoupdate.set_enabled(True, by="agent:claude")
    assert autoupdate.enabled() is False
    autoupdate.set_enabled(True, by="human:owner")
    assert autoupdate.enabled() is True
    autoupdate.set_enabled(False, by="agent:claude")
    assert autoupdate.enabled() is False


def test_newer_release_at_a_quiet_moment_starts_the_update(ws):
    autoupdate.set_enabled(True)
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "started"
    assert start.calls == 1
    assert autoupdate.status()["updating"] is True
    assert autoupdate.tick(ws.root, start, now=NOW + 60) != "started"  # never a second one meanwhile
    assert start.calls == 1


def test_helper_running_waits_and_retries_later(ws):
    autoupdate.set_enabled(True)
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        helper_running(ws.root, sleeper.pid)
        start = Starter()
        assert autoupdate.tick(ws.root, start, now=NOW) == "waiting: 1 helper is working"
        assert start.calls == 0
        assert autoupdate.tick(ws.root, start, now=NOW + 60) == "later"  # looks again after a few minutes
    finally:
        sleeper.kill()
        sleeper.wait()
    # the helper finished: the next look after the pause starts it
    assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.RETRY_BUSY + 1) == "started"
    assert start.calls == 1


def test_a_finished_helper_does_not_block(ws):
    autoupdate.set_enabled(True)
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    helper_running(ws.root, dead.pid)
    assert autoupdate.tick(ws.root, Starter(), now=NOW) == "started"


def test_a_click_under_way_or_just_now_waits(ws):
    autoupdate.set_enabled(True)
    start = Starter()
    assert autoupdate.tick(ws.root, start, clicking=True, now=NOW).startswith("waiting: a person")
    autoupdate.set_enabled(True)  # look again at once
    import time

    assert autoupdate.tick(ws.root, start, last_click=time.time() - 10, now=NOW).startswith(
        "waiting: a person"
    )
    assert start.calls == 0


def test_an_update_already_running_waits(ws, monkeypatch):
    autoupdate.set_enabled(True)
    monkeypatch.setattr(autoupdate, "_update_under_way", lambda: True)
    assert autoupdate.tick(ws.root, Starter(), now=NOW) == "waiting: an update is already running"


def test_up_to_date_looks_again_in_an_hour(ws):
    autoupdate.set_enabled(True)
    ws.installed["sha"] = NEW
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "current"
    assert autoupdate.tick(ws.root, start, now=NOW + 600) == "later"
    assert start.calls == 0


def test_after_the_update_home_gets_the_new_version_and_what_changed(ws):
    autoupdate.set_enabled(True)
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    assert autoupdate.tick(ws.root, Starter(pid=done.pid), now=NOW) == "started"
    ws.installed.update(sha=NEW, release=17)  # what `orch update` wrote
    assert autoupdate.tick(ws.root, Starter(), now=NOW + 120) == "updated"
    n = autoupdate.note()
    assert n["state"] == "updated" and n["from"] == "orch 16" and n["to"] == "orch 17"
    assert n["changes"] == ["Helpers tidy up a new ticket", "Sync shows where your copy lives"]
    autoupdate.dismiss_note()
    assert autoupdate.note() is None


def test_a_failed_update_says_so_stays_and_tries_again_later(ws):
    autoupdate.set_enabled(True)
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    assert autoupdate.tick(ws.root, Starter(pid=done.pid), now=NOW) == "started"
    # nothing changed: the install failed and orch is still the old version
    assert autoupdate.tick(ws.root, Starter(), now=NOW + 120) == "failed"
    n = autoupdate.note()
    assert n["state"] == "failed" and n["from"] == "orch 16" and n["to"] == "orch 17" and n["reason"]
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW + 3600) == "later"  # not again within the hour
    assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.RETRY_FAILED + 200) == "started"


@pytest.mark.parametrize("installed_after", [True, False])
def test_an_update_whose_commit_github_did_not_tell_is_not_a_failure(ws, installed_after):
    """ORCH-3308: the install ran, but the commit lookup missed (installed.json: no sha, only `pending`). That
    is an update, not "failed"; a pending record from before this attempt is not this update."""
    from orch import addons

    autoupdate.set_enabled(True)
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    assert autoupdate.tick(ws.root, Starter(pid=done.pid), now=NOW) == "started"
    ws.installed.update(sha=None, release=None)
    pending_at = int(NOW) + 5 if installed_after else int(NOW) - 3600
    addons._save_installed(None, pending={"ref": "main", "at": pending_at})
    if installed_after:
        assert autoupdate.tick(ws.root, Starter(), now=NOW + 120) == "updated"
        n = autoupdate.note()
        assert n["state"] == "updated" and n["to"] == "orch 17" and "reason" not in n
    else:
        assert autoupdate.tick(ws.root, Starter(), now=NOW + 120) == "failed"


def test_a_later_update_by_hand_drops_the_old_note(ws):
    """Report r-1118-0907: Home said "updated itself to develop 5d59166f" while 2e0491eb ran."""
    autoupdate.set_enabled(True)
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    autoupdate.tick(ws.root, Starter(pid=done.pid), now=NOW)
    ws.installed.update(sha=NEW, release=17)
    assert autoupdate.tick(ws.root, Starter(), now=NOW + 120) == "updated"
    assert autoupdate.note()["to"] == "orch 17"
    ws.installed.update(sha="c" * 40, release=18)  # `orch update` by hand, later
    assert autoupdate.note() is None


def test_a_failed_note_goes_once_another_version_is_installed(ws):
    autoupdate.set_enabled(True)
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    autoupdate.tick(ws.root, Starter(pid=done.pid), now=NOW)
    assert autoupdate.tick(ws.root, Starter(), now=NOW + 120) == "failed"
    assert autoupdate.note()["state"] == "failed"
    ws.installed.update(sha=NEW, release=17)  # "It is still 16" is no longer true
    assert autoupdate.note() is None


def test_an_old_note_without_its_commit_is_read_from_its_label(ws):
    autoupdate._write(
        "auto-update-note.json",
        {"state": "updated", "at": int(NOW), "from": "orch develop aaaaaaaa", "to": "orch develop 5d59166f"},
    )
    ws.installed.update(sha="5d59166f" + "0" * 32, release=None)
    assert autoupdate.note()["to"] == "orch develop 5d59166f"
    ws.installed.update(sha="2e0491eb" + "0" * 32)
    assert autoupdate.note() is None


def test_still_running_update_is_left_alone(ws):
    autoupdate.set_enabled(True)
    assert autoupdate.tick(ws.root, Starter(pid=os.getpid()), now=NOW) == "started"
    assert autoupdate.tick(ws.root, Starter(), now=NOW + 60) == "updating"
    assert autoupdate.note() is None


def test_start_error_is_a_plain_note(ws):
    autoupdate.set_enabled(True)

    def broken():
        raise OSError("no")

    assert autoupdate.tick(ws.root, broken, now=NOW) == "failed"
    assert autoupdate.note()["reason"] == "the update could not be started"
    assert autoupdate.status()["updating"] is False


def test_status_says_when_a_development_build_follows_its_branch(monkeypatch):
    monkeypatch.setattr(autoupdate, "_ref", lambda: "develop")
    assert autoupdate.status()["branch"] is True and autoupdate.status()["ref"] == "develop"
    monkeypatch.setattr(autoupdate, "_ref", lambda: "main")
    assert autoupdate.status()["branch"] is False


def test_config_key(tmp_path, monkeypatch):
    from orch import cli

    monkeypatch.chdir(tmp_path)
    for k in ("CLAUDECODE", "CODEX_SANDBOX", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)
    cli.main(["config", "set", "update.auto", "on"])
    assert autoupdate.enabled() is True
    cli.main(["config", "set", "update.auto", "off"])
    assert autoupdate.enabled() is False


# ------------------------------------------------------------- a development build follows its branch


@pytest.fixture
def branch(monkeypatch):
    monkeypatch.setattr(autoupdate, "_ref", lambda: "develop")


def test_a_branch_build_looks_every_15_minutes(ws, branch):
    autoupdate.set_enabled(True)
    ws.installed["sha"] = NEW
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "current"
    assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.BRANCH_CHECK_EVERY - 10) == "later"
    ws.installed["sha"] = OLD  # a new merge on the branch
    assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.BRANCH_CHECK_EVERY + 10) == "started"


def test_a_release_build_still_looks_once_an_hour(ws):
    autoupdate.set_enabled(True)
    ws.installed["sha"] = NEW
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "current"
    assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.BRANCH_CHECK_EVERY + 10) == "later"


def test_a_branch_build_skips_a_failed_commit_and_takes_the_next_one(ws, branch, monkeypatch):
    autoupdate.set_enabled(True)
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    assert autoupdate.tick(ws.root, Starter(pid=done.pid), now=NOW) == "started"
    assert autoupdate.tick(ws.root, Starter(), now=NOW + 120) == "failed"
    start = Starter()
    # the same commit is not tried again, however often it looks
    t = NOW + 120 + autoupdate.BRANCH_CHECK_EVERY + 10
    assert autoupdate.tick(ws.root, start, now=t) == "later"
    assert start.calls == 0
    # a newer commit on the branch: tried at the next look, long before the six hours a release waits
    newer = "c" * 40
    monkeypatch.setattr(
        updateinfo,
        "info",
        lambda use_cache=True: {
            "installed": {"sha": OLD, "release": 16, "label": "orch 16"},
            "newest": {"sha": newer, "release": 17, "label": "develop ccccccc"},
            "update_available": True,
            "changes": [],
        },
    )
    assert autoupdate.tick(ws.root, start, now=t + autoupdate.BRANCH_CHECK_EVERY + 10) == "started"
    assert start.calls == 1


def test_a_branch_build_waits_for_helpers_at_most_an_hour(ws, branch):
    autoupdate.set_enabled(True)
    helper_running(ws.root, os.getpid())  # a helper that never ends (the demo's stand-in helpers)
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "waiting: 1 helper is working"
    t = NOW + autoupdate.RETRY_BUSY + 1
    assert autoupdate.tick(ws.root, start, now=t) == "waiting: 1 helper is working"
    assert start.calls == 0
    # an hour of waiting: a development build updates anyway
    assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.BRANCH_MAX_WAIT + 1) == "started"
    assert start.calls == 1


def test_a_release_build_keeps_waiting_for_helpers(ws):
    autoupdate.set_enabled(True)
    helper_running(ws.root, os.getpid())
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "waiting: 1 helper is working"
    later = NOW + 6 * 3600
    assert autoupdate.tick(ws.root, start, now=later) == "waiting: 1 helper is working"
    assert start.calls == 0


def test_a_person_clicking_still_holds_a_branch_build_back(ws, branch):
    autoupdate.set_enabled(True)
    helper_running(ws.root, os.getpid())
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW).startswith("waiting")
    late = NOW + autoupdate.BRANCH_MAX_WAIT + 1
    assert autoupdate.tick(ws.root, start, clicking=True, now=late).startswith("waiting: a person")
    assert start.calls == 0


# ---- ORCH-2660: a workspace whose helpers are always at work still gets its update


def live_helper(root, state, pid=None):
    rec = {
        "run": "r_1",
        "ticket": "t_abc123",
        "pid": pid or os.getpid(),
        "mode": "live",
        "live": {"state": state},
    }
    (root / ".orch" / "run" / "tickets" / "t_abc123.json").write_text(json.dumps(rec))


@pytest.mark.skipif(os.name == "nt", reason="on Windows an open session holds orch's files: it still counts")
@pytest.mark.parametrize("state", ["idle", "attention"])
def test_a_session_idle_between_two_pieces_of_work_is_a_quiet_moment(ws, state):
    autoupdate.set_enabled(True)
    live_helper(ws.root, state)  # open, but waiting at its prompt or for a person
    assert autoupdate.tick(ws.root, Starter(), now=NOW) == "started"


@pytest.mark.parametrize("state", ["starting", "working"])
def test_a_live_session_at_work_is_never_updated_under(ws, state):
    autoupdate.set_enabled(True)
    live_helper(ws.root, state)
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "waiting: 1 helper is working"
    assert start.calls == 0


def test_a_release_build_holds_new_starts_after_an_hour_then_updates_when_they_finished(ws):
    autoupdate.set_enabled(True)
    live_helper(ws.root, "working")
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW) == "waiting: 1 helper is working"
    assert autoupdate.start_hold(now=NOW + 1) is None  # the first hour: helpers start as always
    t = NOW + autoupdate.HOLD_AFTER + 1
    assert autoupdate.tick(ws.root, start, now=t) == "waiting: 1 helper is working"
    assert "updates itself" in autoupdate.start_hold(now=t + 1)
    assert autoupdate.tick(ws.root, start, now=t + 5) == "later"
    assert autoupdate.tick(ws.root, start, now=t + autoupdate.HOLD_LOOK + 1).startswith(
        "waiting"
    )  # every minute
    assert start.calls == 0  # the helper at work is never stopped
    (ws.root / ".orch" / "run" / "tickets" / "t_abc123.json").unlink()  # it finished
    t += 2 * autoupdate.HOLD_LOOK + 2
    assert autoupdate.tick(ws.root, start, now=t) == "started"
    assert start.calls == 1
    assert autoupdate.start_hold(now=t + 1) is None


def test_the_hold_ends_after_half_an_hour_and_by_itself_when_nobody_renews_it(ws):
    autoupdate.set_enabled(True)
    live_helper(ws.root, "working")
    start = Starter()
    autoupdate.tick(ws.root, start, now=NOW)
    t = NOW + autoupdate.HOLD_AFTER + 1
    autoupdate.tick(ws.root, start, now=t)
    assert autoupdate.start_hold(now=t + 1)
    assert autoupdate.start_hold(now=t + 3600) is None  # the dashboard went away: no start waits for ever
    t = NOW + autoupdate.HOLD_AFTER + autoupdate.HOLD_MAX + 1
    assert autoupdate.tick(ws.root, start, now=t) == "waiting: 1 helper is working"
    assert autoupdate.start_hold(now=t + 1) is None  # not quiet in time: the starts go on
    assert autoupdate.tick(ws.root, start, now=t + autoupdate.RETRY_BUSY + 1).startswith("waiting")
    assert autoupdate.start_hold(now=t + autoupdate.RETRY_BUSY + 2) is None  # and the hour begins again
    assert start.calls == 0


def test_the_hold_is_off_with_the_setting(ws):
    autoupdate.set_enabled(True)
    live_helper(ws.root, "working")
    autoupdate.tick(ws.root, Starter(), now=NOW)
    t = NOW + autoupdate.HOLD_AFTER + 1
    autoupdate.tick(ws.root, Starter(), now=t)
    autoupdate.set_enabled(False)
    assert autoupdate.start_hold(now=t + 1) is None


def test_a_start_orch_makes_by_itself_waits_for_the_update_a_persons_does_not(ws, monkeypatch):
    from orch import runs_live, tickets

    monkeypatch.setattr(tickets, "agent_tool", lambda: None)  # the test itself may run inside an agent tool
    monkeypatch.setattr(autoupdate, "start_hold", lambda now=None: "orch updates itself as soon as ...")
    assert runs_live.auto_hold(ws.root, "t_abc123", "agent:automation").startswith("orch updates itself")
    assert runs_live.auto_hold(ws.root, "t_abc123", "human:owner") is None


def test_a_look_without_an_answer_keeps_the_wait_it_counted(ws, branch, monkeypatch):
    autoupdate.set_enabled(True)
    helper_running(ws.root, os.getpid())
    start = Starter()
    assert autoupdate.tick(ws.root, start, now=NOW).startswith("waiting")
    answer = updateinfo.info
    monkeypatch.setattr(
        updateinfo, "info", lambda use_cache=True: {"newest": None, "update_available": False}
    )
    assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.RETRY_BUSY + 1) == "unknown"  # offline
    monkeypatch.setattr(updateinfo, "info", answer)
    assert autoupdate.tick(ws.root, start, now=NOW + autoupdate.BRANCH_MAX_WAIT + 1) == "started"


def test_home_says_when_orch_is_many_changes_behind(ws, monkeypatch):
    autoupdate.set_enabled(True)
    live_helper(ws.root, "working")
    info = updateinfo.info()
    monkeypatch.setattr(updateinfo, "info", lambda use_cache=True: {**info, "behind": 37})
    assert autoupdate.tick(ws.root, Starter(), now=NOW) == "waiting: 1 helper is working"
    n = autoupdate.note(now=NOW + 60)
    assert n == {
        "state": "behind",
        "at": int(NOW),
        "to": "orch 17",
        "behind": 37,
        "why": "1 helper is working",
    }
    ws.installed["sha"] = NEW  # a person ran orch update by hand: nothing waits any more
    assert autoupdate.note(now=NOW + 120) is None


def test_home_says_nothing_for_a_few_changes_until_the_update_has_waited_long(ws):
    autoupdate.set_enabled(True)
    live_helper(ws.root, "working")
    assert autoupdate.tick(ws.root, Starter(), now=NOW).startswith("waiting")
    assert autoupdate.note(now=NOW + 3600) is None
    t = NOW + 3600
    while t < NOW + autoupdate.BEHIND_AFTER + 600:  # the looks go on; the wait is counted from the first
        autoupdate.tick(ws.root, Starter(), now=t)
        t += autoupdate.RETRY_BUSY + 1
    n = autoupdate.note(now=t)
    assert n["state"] == "behind" and n["at"] == int(NOW) and n["behind"] == 2
    autoupdate.set_enabled(False)
    assert autoupdate.note(now=t) is None


def test_the_behind_line_goes_when_the_update_runs(ws, monkeypatch):
    autoupdate.set_enabled(True)
    live_helper(ws.root, "working")
    info = updateinfo.info()
    monkeypatch.setattr(updateinfo, "info", lambda use_cache=True: {**info, "behind": 37})
    autoupdate.tick(ws.root, Starter(), now=NOW)
    assert autoupdate.note(now=NOW + 1)["state"] == "behind"
    (ws.root / ".orch" / "run" / "tickets" / "t_abc123.json").unlink()
    assert autoupdate.tick(ws.root, Starter(), now=NOW + autoupdate.RETRY_BUSY + 1) == "started"
    assert autoupdate.note(now=NOW + autoupdate.RETRY_BUSY + 2) is None


def _state_file():
    from orch import addons

    return addons.home() / "auto-update-state.json"


def test_an_unreadable_state_never_starts_a_second_update(ws, monkeypatch):
    """ORCH-3981: the state was read as {} on a sharing violation, so a live attempt was forgotten and a
    second `orch update` started; the next write then dropped failed_sha too. Now the tick waits and the file
    stays as it was."""
    from pathlib import Path

    autoupdate.set_enabled(True)
    first = Starter(pid=os.getpid())
    assert autoupdate.tick(ws.root, first, now=NOW) == "started"
    p = _state_file()
    before = p.read_bytes()
    real = Path.read_text

    def locked(self, *a, **kw):
        if self == p:
            raise PermissionError(13, "The process cannot access the file", str(self))
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", locked)
    again = Starter()
    out = autoupdate.tick(ws.root, again, now=NOW + 60)
    assert out.startswith("waiting:") and again.calls == 0
    autoupdate.set_enabled(True)  # turning it on again does not save over it either
    assert p.read_bytes() == before
    monkeypatch.setattr(Path, "read_text", real)
    assert autoupdate.tick(ws.root, again, now=NOW + 120) == "updating" and again.calls == 0


def test_a_state_that_cannot_be_replaced_is_handled(ws, monkeypatch):
    """ORCH-3981: a Windows lock on the state file made os.replace raise PermissionError out of the tick
    (the dashboard's loop). Now the tick says it waits, starts nothing, and the next look goes on."""
    from orch import procs

    autoupdate.set_enabled(True)
    real = procs.replace

    def locked(src, dst):
        if str(dst).endswith("auto-update-state.json"):
            raise PermissionError(13, "The process cannot access the file", str(dst))
        return real(src, dst)

    monkeypatch.setattr(procs, "replace", locked)
    start = Starter(pid=os.getpid())
    assert autoupdate.tick(ws.root, start, now=NOW).startswith("waiting:")
    assert start.calls == 0  # the attempt could not be noted: nothing was started
    monkeypatch.setattr(procs, "replace", real)
    assert autoupdate.tick(ws.root, start, now=NOW + 60) == "started" and start.calls == 1
