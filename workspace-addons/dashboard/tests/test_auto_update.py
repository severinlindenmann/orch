"""Automatic update in the dashboard: the switch op, the "Got it" on the Home note, the person's clicks that keep
an update from starting, and the background look that hands them to orch."""

from __future__ import annotations

import os

import pytest
from orch import addons  # noqa: F401 - imported first, so the isolation fixture fakes its real home

from orch_dashboard import actions, update


def test_switch_op_is_a_plain_config_set_and_needs_on_or_off():
    assert actions.build_argv("update.auto", {"on": True})[:4] == ["config", "set", "update.auto", "on"]
    assert actions.build_argv("update.auto", {"on": False})[:4] == ["config", "set", "update.auto", "off"]
    with pytest.raises(actions.BadRequest):
        actions.build_argv("update.auto", {"on": "yes"})


def test_got_it_clears_the_note_only_with_a_page_session(ws):
    from orch import autoupdate

    autoupdate._write(
        "auto-update-note.json", {"state": "updated", "at": __import__("time").time(), "to": "orch 17"}
    )
    assert autoupdate.note() is not None
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(ws, actions.SELF, "update.note.dismiss", {}, session=False)
    assert actions.run_op(ws, actions.SELF, "update.note.dismiss", {}, session=True)[0] == 200
    assert autoupdate.note() is None


def test_note_reaches_the_live_page_state(ws, act_orch):
    import time

    from orch import autoupdate

    from orch_dashboard.data import load_state

    autoupdate._write(
        "auto-update-note.json",
        {"state": "updated", "at": time.time(), "from": "orch 16", "to": "orch 17", "changes": ["A"]},
    )
    s = load_state(ws, orch_bin=str(act_orch), with_settings=True)
    assert s["auto_update_note"]["to"] == "orch 17" and s["auto_update_note"]["changes"] == ["A"]
    assert (
        load_state(ws, orch_bin=str(act_orch), with_addons=False)["auto_update_note"] is None
    )  # no snapshot


def test_a_click_under_way_is_passed_to_the_look(ws, monkeypatch):
    from orch import autoupdate

    seen = []
    monkeypatch.setattr(
        autoupdate, "tick", lambda root, start, last_click=None, clicking=False: seen.append(clicking) or "x"
    )
    with update.click():
        update.tick_once(ws, actions.SELF, dict)
    update.tick_once(ws, actions.SELF, dict)
    assert seen == [True, False]
    assert update._clicks["last"] > 0


def test_the_look_starts_the_detached_update_with_the_persons_environment(ws, monkeypatch):
    from orch import autoupdate

    started = []

    def fake_start(argv, orch_bin, cwd, env):
        started.append((argv, cwd, env))
        return 4242

    monkeypatch.setattr(autoupdate, "tick", lambda root, start, **k: f"pid {start()}")
    assert update.tick_once(ws, actions.SELF, lambda: {"HOME": "/h"}, start=fake_start) == "pid 4242"
    assert started == [(["update"], ws, {"HOME": "/h"})]


def test_a_broken_look_never_stops_the_dashboard(ws, monkeypatch):
    from orch import autoupdate

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(autoupdate, "tick", boom)
    assert update.tick_once(ws, actions.SELF, dict) == "error"


def test_update_info_carries_the_switch(monkeypatch):
    from orch import updateinfo

    monkeypatch.setattr(updateinfo, "info", lambda use_cache=True: {"installed": {}, "newest": None})
    assert update.update_info()["auto"]["on"] is False


def test_a_note_written_while_the_page_is_open_shows_without_a_workspace_change(ws):
    """The note lives in the orch home: the cached state must not hide it until a ticket changes."""
    import time

    from orch import autoupdate

    from orch_dashboard.state_cache import StateCache

    cache = StateCache(ws, None)
    cache._store({"rev": "r1", "auto_update_note": None}, None)
    assert cache._served()[0]["auto_update_note"] is None
    autoupdate._write("auto-update-note.json", {"state": "updated", "at": time.time(), "to": "orch 17"})
    served = cache._served()[0]
    assert served["auto_update_note"]["to"] == "orch 17" and served["rev"] != "r1"  # the page renders again
    cache._store({"rev": "r2"}, None)  # a snapshot: no note key, none added
    assert "auto_update_note" not in cache._served()[0]


def test_check_card_reaches_the_page_and_not_now_needs_a_session(ws, act_orch):
    import json
    import time

    from orch import selfcheck

    from orch_dashboard.data import load_state

    selfcheck.card_path().parent.mkdir(parents=True, exist_ok=True)
    selfcheck.card_path().write_text(
        json.dumps(
            {"at": int(time.time()), "release": 33, "back_to": 32, "failed": [{"name": "a", "why": "b"}]}
        )
    )
    s = load_state(ws, orch_bin=str(act_orch), with_settings=True)
    assert s["update_check"]["back_to"] == 32 and s["update_check"]["failed"] == [{"name": "a", "why": "b"}]
    with pytest.raises(actions.NeedsPerson):
        actions.run_op(ws, actions.SELF, "update.check.dismiss", {}, session=False)
    assert actions.run_op(ws, actions.SELF, "update.check.dismiss", {}, session=True)[0] == 200
    assert selfcheck.card() is None


@pytest.mark.parametrize(
    ("to", "ok"),
    [
        (None, True),
        ("release", True),
        ("32", True),
        ("33.1", True),
        ("0", False),
        ("3x", False),
        ("33.", False),
    ],
)
def test_update_start_takes_a_release_number(to, ok):
    assert update.target_ok(to) is ok
    if not ok:
        assert (
            update.start_update(__import__("pathlib").Path("."), "orch", {}, start=lambda *a, **k: 1, to=to)[
                0
            ]
            == 400
        )


def test_go_back_starts_orch_update_to_that_number(ws, monkeypatch):
    started = []
    monkeypatch.setattr(update, "_record_update", lambda root, pid: None)
    code, _ = update.start_update(ws, "orch", {}, start=lambda argv, **k: started.append(argv) or 1, to="32")
    assert code == 202 and started == [["update", "--to", "32"]]


def test_restart_dashboard_runs_orch_dashboard_restart_once(ws):
    """ORCH-3781: Restart dashboard in Settings starts `orch dashboard restart` detached; a second click while it
    restarts is refused, a click after RESTART_HOLD starts it again."""
    started = []
    start = lambda argv, **k: started.append(argv) or os.getpid()  # a run that still goes
    code, text = update.start_restart(ws, "orch", {}, start=start, now=1000.0)
    assert code == 202 and started == [["dashboard", "restart"]] and "opens again" in text
    code, text = update.start_restart(ws, "orch", {}, start=start, now=1010.0)
    assert code == 409 and text == "The dashboard is already restarting." and len(started) == 1
    code, _ = update.start_restart(ws, "orch", {}, start=start, now=1000.0 + update.RESTART_HOLD + 1)
    assert code == 202 and len(started) == 2


def test_restart_dashboard_that_could_not_start_can_be_tried_again(ws):
    def broken(argv, **k):
        raise OSError("no")

    code, _ = update.start_restart(ws, "orch", {}, start=broken, now=1000.0)
    assert code == 503
    code, _ = update.start_restart(ws, "orch", {}, start=lambda argv, **k: 1, now=1001.0)
    assert code == 202


def test_restart_dashboard_whose_run_ended_can_be_tried_again_at_once(ws):
    """The restart failed (its runner ended) and the page says Try again: the click goes through at once."""
    import subprocess
    import sys

    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    code, _ = update.start_restart(ws, "orch", {}, start=lambda argv, **k: done.pid, now=1000.0)
    assert code == 202
    code, _ = update.start_restart(ws, "orch", {}, start=lambda argv, **k: 1, now=1005.0)
    assert code == 202


def test_closing_the_server_ends_its_background_looks(ws):
    """ORCH-6267: the loops went on after server_close and, in a test run, wrote an update attempt into
    whichever later test's orch home was set."""
    import threading

    from orch import pagesession

    from orch_dashboard.server import make_server

    def looks():
        return {t for t in threading.enumerate() if t.name in ("autoupdate", "relay-pull")}

    before = looks()
    srv = make_server(ws, 0, orch_bin=pagesession.SELF)
    started = looks() - before
    assert {t.name for t in started} == {"autoupdate", "relay-pull"}
    srv.server_close()
    for t in started:
        t.join(5)
    assert not [t.name for t in started if t.is_alive()]
