"""Services after an orch update (ORCH-4727): what ran runs again, orch's own programs get the new code."""

import json
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import WID, jrun

from orch_services import afterupdate, store


@pytest.fixture
def code(monkeypatch):
    now = {"id": "old"}
    monkeypatch.setattr(store, "code_id", lambda: now["id"])
    monkeypatch.setattr(afterupdate, "UP_WAIT", 0.0)
    return now


def _add(cli, sid, *cmd):
    out = jrun(cli, "add", sid, "--id", sid, "--start", "--", *(cmd or ("python3", "-V")))
    assert out[0] == 0, out


def _state(ws, sid):
    return json.loads((ws / ".orch/addons/services/state" / f"{sid}.json").read_text(encoding="utf-8"))


def _down(fake, sid):
    fake.entries[sid]["running"] = False
    fake.not_loaded.add(sid)
    fake.calls.clear()


def test_a_service_the_update_left_stopped_is_started_again(cli, ws, fake, code):
    _add(cli, "web")
    _down(fake, "web")
    assert afterupdate.run(ws, first=True) == []  # no update: a check that starts changes nothing
    assert fake.calls == []
    code["id"] = "new"
    assert afterupdate.run(ws, first=True) == ["web: started again after the update."]
    assert fake.calls == [("start", "web")] and _state(ws, "web")["code"] == "new"
    fake.calls.clear()
    assert afterupdate.run(ws, first=True) == [] and afterupdate.run(ws) == [] and fake.calls == []


def test_a_service_the_person_stopped_stays_stopped(cli, ws, fake, code):
    _add(cli, "web")
    assert jrun(cli, "stop", "web")[0] == 0
    fake.calls.clear()
    code["id"] = "new"
    assert afterupdate.run(ws, first=True) == [] and fake.calls == []


def test_a_copied_workspace_starts_nothing_by_itself(cli, ws, fake, code):
    """Its state file says running, but this computer has no entry for it (another computer, a cloned folder)."""
    _add(cli, "web")
    _down(fake, "web")
    fake.entry_path(fake.entries["web"]["spec"]).unlink()
    code["id"] = "new"
    assert afterupdate.run(ws, first=True) == [] and afterupdate.run(ws) == [] and fake.calls == []


def test_windows_asks_task_scheduler_whether_it_is_set_up_here(monkeypatch):
    from types import SimpleNamespace

    from orch_services.drivers import windows

    drv = windows.Windows.__new__(windows.Windows)
    monkeypatch.setattr(windows, "task_name", lambda spec: "orch-x")
    for rc, want in ((0, True), (1, False)):
        monkeypatch.setattr(drv, "_run", lambda *a, r=rc: SimpleNamespace(returncode=r))
        assert drv.installed(None) is want


def test_a_job_that_finished_by_itself_is_not_run_again(cli, ws, fake, code):
    _add(cli, "once")
    fake.entries["once"]["running"] = False
    fake.exit_codes["once"] = 0
    fake.calls.clear()
    code["id"] = "new"
    assert afterupdate.run(ws, first=True) == [] and fake.calls == []


def test_only_orchs_own_program_is_restarted_when_it_runs(cli, ws, fake, code):
    _add(cli, "own", sys.executable, "-V")
    _add(cli, "other", "python3", "-V")
    store_rec = store.get(ws, "other")
    store_rec["command"][0] = "/usr/bin/env"
    store.save(ws, store_rec)
    fake.calls.clear()
    code["id"] = "new"
    assert afterupdate.run(ws, first=True) == ["own: restarted after the update."]
    assert fake.calls == [("restart", "own")]
    assert _state(ws, "other")["code"] == "new"


def test_a_start_that_fails_is_tried_again_each_round_and_then_stops(cli, ws, fake, code):
    _add(cli, "web")
    _down(fake, "web")
    fake.start_dies = True
    code["id"] = "new"
    first = afterupdate.run(ws, first=True)
    assert "could not start it after the update" in first[0] and "tries again in a minute" in first[0]
    for _ in range(afterupdate.TRIES - 2):
        assert "tries again in a minute" in afterupdate.run(ws)[0]
    assert "orch services start web" in afterupdate.run(ws)[0]
    fake.calls.clear()
    assert afterupdate.run(ws) == [] and fake.calls == []
    # and when a later try works, it is over
    afterupdate.owe(ws, "web")
    fake.start_dies = False
    assert afterupdate.run(ws) == ["web: started again after the update."]
    assert not _state(ws, "web").get("again")


def test_a_restart_that_fails_while_the_old_one_runs_is_tried_again(cli, ws, fake, code, monkeypatch):
    _add(cli, "own", sys.executable, "-V")
    real = fake.restart

    def refused(spec):
        raise store.Refused("launchctl did not answer")

    monkeypatch.setattr(fake, "restart", refused)
    code["id"] = "new"
    assert "could not restart it after the update" in afterupdate.run(ws, first=True)[0]
    monkeypatch.setattr(fake, "restart", real)
    fake.calls.clear()
    assert afterupdate.run(ws) == ["own: restarted after the update."]
    assert fake.calls == [("restart", "own")] and "renew" not in _state(ws, "own")
    assert afterupdate.run(ws) == []


def test_a_reload_that_failed_is_made_good_in_the_next_round(cli, ws, fake, code):
    from orch_services import cli as svc_cli

    _add(cli, "web")

    def broken(spec):
        _down(fake, "web")
        raise store.Refused("Could not start it")

    fake.refresh = broken
    assert "could not bring its entry up to date" in svc_cli.refresh_pass(ws)[0]
    assert afterupdate.run(ws, first=True) == ["web: started again after the update."]


def test_services_from_an_older_orch_are_only_noted_and_adopted_ones_left_alone(cli, ws, fake, code):
    _add(cli, "web")
    d = _state(ws, "web")
    d.pop("code")
    store.write_json(store.state_path(ws, "web"), d)
    fake.calls.clear()
    code["id"] = "new"
    assert afterupdate.run(ws, first=True) == [] and _state(ws, "web")["code"] == "new"
    rec = store.get(ws, "web")
    rec["adopted"] = {"kind": "fake", "entry": "com.me.web"}
    store.save(ws, rec)
    _down(fake, "web")
    code["id"] = "newer"
    assert afterupdate.run(ws, first=True) == [] and fake.calls == []


def test_one_failing_service_does_not_stop_the_others(cli, ws, fake, code, monkeypatch):
    _add(cli, "a")
    _add(cli, "b")
    _down(fake, "a")
    _down(fake, "b")
    real = fake.status
    monkeypatch.setattr(fake, "status", lambda s: 1 / 0 if s.sid == "a" else real(s))
    code["id"] = "new"
    lines = afterupdate.run(ws, first=True)
    assert "could not look at it" in lines[0] and lines[1] == "b: started again after the update."


def test_the_regular_check_does_it_in_its_first_round(cli, ws, fake, code, monkeypatch):
    from orch_services import service

    _add(cli, "web")
    _down(fake, "web")
    code["id"] = "new"
    monkeypatch.setattr(service, "watch", lambda root, check, log=None: check() or 0)
    assert cli("watch")[0] == 0
    assert ("start", "web") in fake.calls and fake.entries["web"]["running"]


def _launchd(tmp_path, monkeypatch, *, ending=2, refusals=0):
    """launchctl as it really answers (tried on macOS 27): after bootout the job stays listed while it ends, and a
    bootstrap in that moment fails with 5."""
    from orch_services.drivers import Spec, launchd

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(launchd.time, "sleep", lambda s: None)
    spec = Spec("web", "Web", WID, ["/bin/sleep", "9"], tmp_path, tmp_path / "web.log", True)
    drv = launchd.Launchd()
    p = drv.entry_path(spec)
    p.parent.mkdir(parents=True)
    old = plistlib.loads(launchd.render(spec))
    old["ProcessType"] = "Background"
    p.write_bytes(plistlib.dumps(old))
    st = {"loaded": True, "ending": None, "refusals": refusals, "calls": []}

    def run(*args):
        st["calls"].append(args[0])
        done = lambda rc, out="", err="": subprocess.CompletedProcess(args, rc, out, err)
        if args[0] == "print":
            if st["ending"] is not None:
                st["ending"] -= 1
                if st["ending"] < 0:
                    st.update(loaded=False, ending=None)
            return done(0, "\tstate = running\n\tpid = 1\n") if st["loaded"] else done(113)
        if args[0] == "bootout":
            st["ending"] = ending
        if args[0] == "bootstrap":
            if st["loaded"] or st["refusals"]:
                st["refusals"] -= 1
                return done(5, "", "Bootstrap failed: 5: Input/output error")
            st["loaded"] = True
        return done(0)

    monkeypatch.setattr(drv, "_run", run)
    return drv, spec, st


def test_launchd_reload_waits_until_the_old_job_is_gone(tmp_path, monkeypatch):
    drv, spec, st = _launchd(tmp_path, monkeypatch)
    assert drv.refresh(spec) is True
    assert st["loaded"] and st["ending"] is None and st["calls"].count("bootstrap") == 1


def test_launchd_start_is_tried_again_and_says_so_when_it_never_works(tmp_path, monkeypatch):
    drv, spec, st = _launchd(tmp_path, monkeypatch, refusals=2)
    drv.stop(spec)
    drv.start(spec)
    assert st["loaded"] and st["calls"].count("bootstrap") == 3
    drv, spec, st = _launchd(tmp_path / "b", monkeypatch, refusals=99)
    drv.stop(spec)
    with pytest.raises(store.Refused, match="start it"):
        drv.start(spec)


def test_windows_says_how_a_program_ended(tmp_path, monkeypatch):
    from orch_services.drivers import windows

    drv = windows.Windows.__new__(windows.Windows)
    for run, want in (
        ({"exit": 0}, 0),
        ({"exit": 3}, 3),
        ({"pid": 7}, None),
        (None, None),
        ({"exit": None}, None),
    ):
        monkeypatch.setattr(drv, "_run_info", lambda spec, r=run: r)
        assert drv.last_exit(None) == want


def test_orchs_own_program_is_known_by_its_name_or_its_python():
    assert afterupdate.runs_orch({"command": ["orch", "x"]})
    assert afterupdate.runs_orch({"command": [str(Path(sys.prefix) / "bin" / "python"), "-m", "x"]})
    assert not afterupdate.runs_orch({"command": ["/usr/bin/env", "orch"]})
    assert not afterupdate.runs_orch({"command": ["python3"]})


# ---------------------------------------------------------------- after a restart of the computer (ORCH-6868)


@pytest.fixture
def boot(code, monkeypatch):
    now = {"id": "boot-1"}
    monkeypatch.setattr(store, "boot_id", lambda: now["id"])
    monkeypatch.setattr(store, "boot_time", lambda: 1)
    return now


def test_after_a_restart_a_running_service_starts_again_once(cli, ws, fake, boot):
    _add(cli, "web")  # started by hand: "starts by itself" is off
    assert afterupdate.run(ws, first=True) == []
    _down(fake, "web")
    boot["id"] = "boot-2"
    assert afterupdate.run(ws, first=True) == ["web: started again after the computer restarted."]
    assert fake.calls == [("start", "web")] and _state(ws, "web")["boot"] == "boot-2"
    _down(fake, "web")  # it goes down later in the same start of the computer: not this rule's business
    assert afterupdate.run(ws, first=True) == [] and afterupdate.run(ws) == [] and fake.calls == []


def test_after_a_restart_a_service_the_computer_started_itself_is_left_alone(cli, ws, fake, boot):
    _add(cli, "web")
    fake.calls.clear()
    boot["id"] = "boot-2"
    assert afterupdate.run(ws, first=True) == [] and fake.calls == []
    assert _state(ws, "web")["boot"] == "boot-2"


def test_after_a_restart_stopped_and_down_services_stay_down(cli, ws, fake, boot):
    for sid in ("stopped", "down"):
        _add(cli, sid)
    assert jrun(cli, "stop", "stopped")[0] == 0
    fake.entries["down"]["running"] = False
    fake.not_loaded.add("down")
    assert jrun(cli, "check")[0] == 0  # seen as not loaded before the restart
    fake.calls.clear()
    boot["id"] = "boot-2"
    assert afterupdate.run(ws, first=True) == [] and afterupdate.run(ws) == [] and fake.calls == []


def test_a_check_during_the_shutdown_does_not_count_as_down(cli, ws, fake, boot, monkeypatch):
    from orch_services import watch

    now = {"t": 1_800_000_000.0}
    monkeypatch.setattr(watch, "clock", lambda: now["t"])
    _add(cli, "web")
    assert jrun(cli, "check")[0] == 0
    now["t"] += 60
    _down(fake, "web")
    assert jrun(cli, "check")[0] == 0  # the computer shuts down: already gone
    boot["id"] = "boot-2"
    assert afterupdate.run(ws, first=True) == ["web: started again after the computer restarted."]


def test_a_start_that_fails_after_a_restart_is_tried_again(cli, ws, fake, boot):
    _add(cli, "web")
    _down(fake, "web")
    fake.start_dies = True
    boot["id"] = "boot-2"
    (line,) = afterupdate.run(ws, first=True)
    assert "could not start it after the computer restarted" in line and "tries again in a minute" in line
    fake.start_dies = False
    assert afterupdate.run(ws) == ["web: started again after the computer restarted."]
    assert "restarted" not in _state(ws, "web") and afterupdate.run(ws) == []


def test_the_service_tool_is_not_ready_in_the_first_round(cli, ws, fake, boot, monkeypatch):
    """Right after the restart it may not answer, and a check may come first: the next round still starts it."""
    from orch_services import watch

    now = {"t": 1_800_000_000.0}
    monkeypatch.setattr(watch, "clock", lambda: now["t"])
    _add(cli, "web")
    assert jrun(cli, "check")[0] == 0
    _down(fake, "web")
    boot["id"] = "boot-2"
    now["t"] += 7200  # the computer was off for two hours
    real = fake.status
    monkeypatch.setattr(fake, "status", lambda spec: (_ for _ in ()).throw(OSError("not ready")))
    (line,) = afterupdate.run(ws, first=True)
    assert "could not look at it" in line
    monkeypatch.setattr(fake, "status", real)
    assert jrun(cli, "check")[0] == 0
    assert afterupdate.run(ws) == ["web: started again after the computer restarted."]
