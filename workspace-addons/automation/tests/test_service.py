import json
import os
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import add_ticket

from orch_automation import service
from orch_automation.cli import describe, main


def test_start_status_stop(ws):
    pid = service.start(ws)
    assert service.running_pid(ws) == pid
    assert service.start(ws) == pid  # no second one
    assert main(["--dir", str(ws), "status"]) == 0
    assert service.stop(ws) == "stopped"
    for _ in range(30):
        if service.running_pid(ws) is None:
            break
        time.sleep(0.1)
    assert main(["--dir", str(ws), "status"]) == 1
    assert service.stop(ws) == "not running"


def test_list(ws):
    add_ticket(
        ws, "t_wake009", status="waiting", waiting_on={"kind": "time", "until": "2026-11-05T08:00:00Z"}
    )
    add_ticket(ws, "t_rep00001", ext={"automation": {"recurring": True, "cron": "0 7 * * 1"}})
    rows = describe(ws)
    assert {r["ticket"] for r in rows} == {"t_wake009", "t_rep00001"}


def test_repeat_sets_ext_and_off(ws, capsys):
    add_ticket(ws, "t_rep00002")
    assert (
        main(
            [
                "--dir",
                str(ws),
                "repeat",
                "t_rep00002",
                "every monday 08:00",
                "--tz",
                "Europe/Zurich",
                "--agent",
                "codex",
                "--json",
            ]
        )
        == 0
    )
    t = json.loads((ws / ".orch/tickets/t_rep00002.json").read_text())
    a = t["ext"]["automation"]
    nxt = datetime.fromisoformat(a.pop("next_run"))  # the next planned run: read by core's health checks
    assert a == {
        "recurring": True,
        "cron": "0 8 * * 1",
        "tz": "Europe/Zurich",
        "agent": "codex",
    }
    local = nxt.astimezone(ZoneInfo("Europe/Zurich"))
    assert (local.weekday(), local.hour, local.minute) == (0, 8, 0) and nxt > datetime.now(UTC)
    assert main(["--dir", str(ws), "repeat", "t_rep00002", "--off"]) == 0
    t = json.loads((ws / ".orch/tickets/t_rep00002.json").read_text())
    assert t["ext"]["automation"]["recurring"] is False and t["ext"]["automation"]["cron"] == "0 8 * * 1"
    assert "next_run" not in t["ext"]["automation"]  # a repeat turned off is never late


def test_repeat_refuses_plainly(ws, capsys):
    add_ticket(ws, "t_rep00003")
    assert main(["--dir", str(ws), "repeat", "t_rep00003", "nonsense", "--json"]) == 2
    assert "every monday 08:00" in json.loads(capsys.readouterr().out)["error"]
    assert main(["--dir", str(ws), "repeat", "t_nothere1", "daily 07:00"]) == 2
    assert capsys.readouterr().err.startswith("Refused: ")


def test_planted_module_in_the_workspace_is_not_run(ws):
    (ws / "orch_automation.py").write_text("open('PLANTED', 'w').write('x')\n")
    (ws / "json.py").write_text("open('PLANTED', 'w').write('x')\n")
    pid = service.start(ws)  # returns only once the child recorded itself (so it imported and ran)
    try:
        assert service.running_pid(ws) == pid
    finally:
        service.stop(ws)
    assert not (ws / "PLANTED").exists()


@pytest.fixture
def kills(monkeypatch):
    """Record every real signal; signal 0 (is it alive?) still goes to the OS."""
    sent, real = [], os.kill

    def fake(pid, sig):
        if sig == 0:
            return real(pid, 0)
        sent.append((pid, sig))

    monkeypatch.setattr(os, "kill", fake)
    return sent


@pytest.mark.parametrize("pid", [-1, 0, 1, "parent", "self"])
def test_committed_pid_file_is_never_signalled(ws, kills, capsys, pid):
    """A repo can force-add .orch/run/automation/automation.json (or the old .orch/addons/automation/scheduler.pid)."""
    pid = {"parent": os.getppid(), "self": os.getpid()}.get(pid, pid)
    started = service.proc_start(pid) or "x" if isinstance(pid, int) and pid > 1 else "x"
    d = ws / ".orch/run/automation"
    d.mkdir(parents=True)
    (d / "automation.json").write_text(json.dumps({"pid": pid, "nonce": "0" * 32, "started": started}))
    (ws / ".orch/addons/automation").mkdir(parents=True, exist_ok=True)
    (ws / ".orch/addons/automation/scheduler.pid").write_text(str(pid))
    assert service.running_pid(ws) is None
    assert main(["--dir", str(ws), "stop", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["stopped"] is False
    assert kills == []


def test_symlinks_are_refused(ws, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    d = ws / ".orch/run/automation"
    d.mkdir(parents=True)
    (d / "automation.log").symlink_to(victim)
    assert main(["--dir", str(ws), "start"]) == 2
    assert victim.read_text() == "keep me"
    (d / "automation.log").unlink()
    (d / "automation.json").symlink_to(victim)
    assert service.running_pid(ws) is None and victim.read_text() == "keep me"


def test_data_folder_symlink_is_refused(ws, tmp_path):
    from orch_automation.runner import sdir

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    import shutil

    shutil.rmtree(ws / ".orch/addons/automation", ignore_errors=True)
    (ws / ".orch/addons").mkdir(parents=True, exist_ok=True)
    (ws / ".orch/addons/automation").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(RuntimeError, match="symbolic link"):
        sdir(ws)
    assert list(elsewhere.iterdir()) == []


def test_command_line_must_name_exactly_this_folder(ws, kills, monkeypatch):
    """--dir /x/ws must not match a scheduler of /x/ws2 (or any longer path)."""
    from orch_automation import runfiles

    root = str(ws.resolve())
    assert runfiles.runs_args(
        f"python -P -m orch_automation --dir {root} run", ["-m", "orch_automation", "--dir", root, "run"]
    )
    assert not runfiles.runs_args(f"python -P -m orch_automation --dir {root}2 run", ["--dir", root, "run"])
    assert not runfiles.runs_args(f"python -m orch_automation --dir {root} running", ["--dir", root, "run"])
    me = os.getpid()
    d = ws / ".orch/run/automation"
    d.mkdir(parents=True)
    (d / "automation.json").write_text(
        json.dumps({"pid": me, "nonce": "1" * 32, "started": service.proc_start(me)})
    )
    monkeypatch.setattr(runfiles, "command", lambda pid: f"python -P -m orch_automation --dir {root}2 run")
    assert service.running_pid(ws, clean=False) is None
    assert service.stop(ws) == "not verified" and kills == []
    (d / "automation.json").write_text(
        json.dumps({"pid": me, "nonce": "1" * 32, "started": service.proc_start(me)})
    )
    monkeypatch.setattr(runfiles, "command", lambda pid: f"python -P -m orch_automation --dir {root} run")
    assert service.running_pid(ws, clean=False) == me  # the exact folder does match (no signal sent here)


def test_status_says_automation_and_exits_1_when_stopped(ws, capsys):
    assert main(["--dir", str(ws), "status"]) == 1
    assert "Automation is not running." in capsys.readouterr().out


@pytest.mark.parametrize("matches", [False, True])
def test_windows_stop_checks_record_before_taskkill(ws, monkeypatch, matches):
    from unittest.mock import Mock

    from orch import procs

    rec = {"pid": 4242, "port": 8430, "nonce": "a" * 32, "started": "original"}
    service.runfiles.write_json(service._dir(ws) / "automation.json", rec)
    monkeypatch.setattr(service.runfiles, "proc_start", lambda pid: "original" if matches else "reused")
    monkeypatch.setattr(service, "alive", lambda pid: True)
    monkeypatch.setattr(service.runfiles, "command", lambda pid: "ignored")
    monkeypatch.setattr(service.runfiles, "runs_args", lambda *args: True)

    run = Mock()
    ended = []
    monkeypatch.setattr(procs.sys, "platform", "win32")
    monkeypatch.setattr(procs, "_run", run)
    monkeypatch.setattr(procs, "_win_processes", lambda: [(4242, 1, "python.exe")])
    # TerminateProcess refused (as taskkill's fallback test); never a real pid on a Windows runner
    monkeypatch.setattr(procs, "_win_terminate", lambda pid: ended.append(pid) and False)
    assert service.stop(ws) == ("stopped" if matches else "not verified")
    if matches:
        assert ended == [4242]  # TerminateProcess first: it needs no WMI (ORCH-3361)
        # no /T (#2294): that would also end helpers the service started detached
        assert run.call_args.args[0] == ["taskkill", "/PID", "4242", "/F"]
    else:
        run.assert_not_called()
        assert ended == []


@pytest.mark.skipif(os.name == "nt", reason="a shell script stands in for a Python that cannot start")
def test_a_scheduler_that_cannot_start_says_where_to_look(ws, tmp_path, monkeypatch):
    import stat
    import sys

    broken = tmp_path / "kaputt python"
    broken.write_text("#!/bin/sh\necho 'no module named orch_automation'\nexit 1\n")
    broken.chmod(broken.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(sys, "executable", str(broken))
    with pytest.raises(RuntimeError, match=r"did not start\. See \.orch/run/automation/automation\.log"):
        service.start(ws)
    assert "no module named" in (ws / ".orch/run/automation/automation.log").read_text()
    assert service.running_pid(ws) is None


def test_the_record_is_written_only_with_a_nonce_and_removed_only_by_its_owner(ws, monkeypatch):
    rec = ws / ".orch/run/automation/automation.json"
    monkeypatch.delenv(service.NONCE_ENV, raising=False)
    assert service.announce(ws) is None and not rec.exists()
    monkeypatch.setenv(service.NONCE_ENV, "not-hex")
    assert service.announce(ws) is None and not rec.exists()
    nonce = "ab" * 16
    monkeypatch.setenv(service.NONCE_ENV, nonce)
    assert service.announce(ws) == nonce
    assert json.loads(rec.read_text())["pid"] == os.getpid()
    service.forget(ws, None)
    service.forget(ws, "cd" * 16)
    assert rec.exists()  # not ours: kept
    service.forget(ws, nonce)
    assert not rec.exists()


def test_a_second_loop_for_the_workspace_refuses_to_start(ws, capsys, monkeypatch):
    """ORCH-2556: two automation processes ran for one workspace. The loop holds the workspace's lock while it
    lives; a second `run` stops before it records itself, and a single pass (--once) needs no lock."""
    monkeypatch.setattr(service, "SECOND_WAIT", 0)
    with service.only_one(ws) as first:
        assert first is True
        with service.only_one(ws) as second:
            assert second is False
        assert main(["--dir", str(ws), "run"]) == 2
        assert "already runs in this workspace" in capsys.readouterr().err
        assert not (ws / ".orch/run/automation/automation.json").exists()
        assert main(["--dir", str(ws), "run", "--once"]) == 0
    with service.only_one(ws) as again:  # the lock ends with its holder
        assert again is True


def test_the_background_start_runs_one_loop_only(ws):
    """A start while a loop that is not in automation.json already runs (started by hand, or by a start that
    raced this one) does not add a second loop."""
    pid = service.start(ws)
    try:
        (ws / ".orch/run/automation/automation.json").unlink()  # the record is lost; the loop still runs
        with pytest.raises(RuntimeError, match="did not start"):
            service.start(ws)
        log = (ws / ".orch/run/automation/automation.log").read_text(encoding="utf-8")
        assert "already runs in this workspace" in log
        assert service.alive(pid)
    finally:
        from orch.procs import stop_tree

        stop_tree(pid, verified=lambda: True)


def test_cli_stop_that_windows_refused_is_an_error_not_a_note(ws, monkeypatch, capsys):
    """ORCH-3361: orch stop keeps the record only when the add-on says the stop failed (an error)."""

    def refused(root):
        raise RuntimeError("The service could not be stopped. Try again in a moment.")

    monkeypatch.setattr(service, "stop", refused)
    assert main(["--dir", str(ws), "stop", "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "stopped": False,
        "error": "The service could not be stopped. Try again in a moment.",
    }


def test_stop_of_a_crashed_automation_says_it_was_not_running(ws, monkeypatch, capsys):
    """ORCH-5249: the recorded process is gone (crash, restart of the computer); stop said that a file names
    a process that is not this automation."""
    import subprocess
    import sys

    from orch import procs

    ended = []
    monkeypatch.setattr(procs, "stop_tree", lambda *a, **k: ended.append(a) or False)
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    rec = {"pid": p.pid, "port": 8430, "nonce": "a" * 32, "started": "gone"}
    service.runfiles.write_json(service._dir(ws) / "automation.json", rec)
    assert main(["--dir", str(ws), "stop"]) == 0
    assert "was not running" in capsys.readouterr().out
    assert ended == [] and not (service._dir(ws) / "automation.json").exists()
