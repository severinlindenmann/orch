import signal
import subprocess
import sys
from unittest.mock import Mock

import pytest

from orch import procs


@pytest.fixture(autouse=True)
def _no_real_terminate(monkeypatch):
    """The tests below fake Windows: TerminateProcess is refused unless a test says otherwise, so a pid of a
    test (4242, 10) is never really ended on a Windows CI runner."""
    monkeypatch.setattr(procs, "_win_terminate", lambda pid: False)


@pytest.mark.parametrize("platform", ["win32", "linux"])
@pytest.mark.parametrize("verified", [False, True])
def test_stop_tree_checks_identity_before_signalling(monkeypatch, platform, verified):
    events = []
    monkeypatch.setattr(procs.sys, "platform", platform)
    run = Mock(side_effect=lambda *a, **kw: events.append("taskkill"))
    kill = Mock(side_effect=lambda *a: events.append("kill"))
    monkeypatch.setattr(procs, "_run", run)
    monkeypatch.setattr(procs.os, "kill", kill)
    monkeypatch.setattr(procs, "_win_processes", lambda: [(4242, 1, "python.exe")])

    def check():
        events.append("identity")
        return verified

    assert procs.stop_tree(4242, verified=check) is verified
    if not verified:
        assert events == ["identity"]
        run.assert_not_called()
        kill.assert_not_called()
    elif platform == "win32":
        assert events == ["identity", "taskkill"]
        run.assert_called_once_with(
            ["taskkill", "/PID", "4242", "/F"],
            capture_output=True,
            timeout=5,
            check=True,
            creationflags=0x08000000,
        )
        kill.assert_not_called()
    else:
        assert events == ["identity", "kill"]
        kill.assert_called_once_with(4242, signal.SIGTERM)
        run.assert_not_called()


@pytest.mark.parametrize(
    "error", [subprocess.TimeoutExpired("taskkill", 5), subprocess.CalledProcessError(1, "taskkill")]
)
def test_stop_tree_surfaces_taskkill_failure(monkeypatch, error):
    monkeypatch.setattr(procs.sys, "platform", "win32")
    monkeypatch.setattr(procs, "_run", Mock(side_effect=error))
    with pytest.raises(RuntimeError, match="could not be stopped"):
        procs.stop_tree(4242, verified=lambda: True)


def test_windows_stop_ends_the_launcher_and_its_python_child_but_not_the_helpers(monkeypatch):
    killed = []
    monkeypatch.setattr(procs.sys, "platform", "win32")
    monkeypatch.setattr(procs, "_run", lambda argv, **kw: killed.append(argv[2]))
    monkeypatch.setattr(
        procs,
        "_win_processes",
        lambda: [
            (10, 1, "python.exe"),  # the recorded service: the venv launcher
            (11, 10, "python.exe"),  # its real python
            (12, 11, "python.exe"),  # a helper the service started: grandchild, stays
            (13, 10, "git.exe"),
        ],
    )
    assert procs.stop_tree(10, verified=lambda: True)
    assert killed == ["11", "10"]


def test_windows_stop_leaves_children_when_the_launcher_child_is_not_certain(monkeypatch):
    killed = []
    monkeypatch.setattr(procs.sys, "platform", "win32")
    monkeypatch.setattr(procs, "_run", lambda argv, **kw: killed.append(argv[2]))
    monkeypatch.setattr(
        procs,
        "_win_processes",
        lambda: [(10, 1, "python.exe"), (11, 10, "python.exe"), (12, 10, "python.exe")],
    )
    assert procs.stop_tree(10, verified=lambda: True)
    assert killed == ["10"]


def test_windows_stop_without_a_process_list_stops_only_the_recorded_pid(monkeypatch):
    killed = []
    monkeypatch.setattr(procs.sys, "platform", "win32")
    monkeypatch.setattr(procs, "_run", lambda argv, **kw: killed.append(argv[2]))
    monkeypatch.setattr(procs, "_win_processes", Mock(side_effect=OSError("no snapshot")))
    assert procs.stop_tree(10, verified=lambda: True)
    assert killed == ["10"]


def test_port_wait_is_bounded(monkeypatch):
    from unittest.mock import MagicMock

    now = [0.0]
    monkeypatch.setattr(procs.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(procs.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(procs, "_port_free", MagicMock(return_value=False))
    assert not procs.wait_port_free(8430)
    assert now[0] == pytest.approx(5)


def test_a_free_port_is_known_at_once_and_a_taken_one_is_not():
    """ORCH-6486: Windows refuses a connection to a free port only after 2 s, so the 0.1 s probe never saw a
    free port: every start waited 5 s and a kept port always counted as taken (red on Windows without it)."""
    import socket
    import time

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert not procs.wait_port_free(port, 0.2)
    t0 = time.monotonic()
    assert procs.wait_port_free(port)
    assert time.monotonic() - t0 < 2


def test_a_probe_with_a_deadline_ends_itself(tmp_path):
    """ORCH-2927: a probe whose caller died is not left running for hours."""
    import subprocess
    import sys
    import time

    code = (
        "from orch import procs; procs.arm_deadline(); print('armed', flush=True)\n"
        "import time\ntime.sleep(60)"
    )
    t0 = time.time()
    p = subprocess.run(
        [sys.executable, "-I", "-c", code],
        env={"ORCH_DEADLINE_S": "1", "PATH": ""},
        timeout=30,
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert "armed" in p.stdout, p.stderr
    assert p.returncode == 1
    assert time.time() - t0 < 20


def test_no_deadline_set_arms_nothing(monkeypatch):
    monkeypatch.delenv("ORCH_DEADLINE_S", raising=False)
    assert procs.arm_deadline() is False
    monkeypatch.setenv("ORCH_DEADLINE_S", "x")
    assert procs.arm_deadline() is False


def test_die_with_me_is_a_no_op_off_windows():
    import os

    if os.name != "nt":
        assert procs.die_with_me(None) is False


def test_run_within_returns_like_subprocess_run(tmp_path):
    import sys

    p = procs.run_within(
        [sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"],
        timeout=30,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert (p.returncode, p.stdout.strip(), p.stderr.strip()) == (3, "out", "err")


def test_run_within_hands_input_to_the_program(tmp_path):
    """As `subprocess.run(input=...)`. The automation add-on runs the core through run_within on Windows and
    hands a ticket's texts over this way (`orch ticket new --texts-stdin`): Popen takes no `input`, so that
    was a TypeError there and a ticket could not be copied."""
    import sys

    p = procs.run_within(
        [sys.executable, "-X", "utf8", "-c", "import sys; sys.stdout.write(sys.stdin.read().upper())"],
        timeout=30,
        capture_output=True,
        text=True,
        encoding="utf-8",
        input="grüezi",
        cwd=tmp_path,
    )
    assert (p.returncode, p.stdout) == (0, "GRÜEZI")


def test_run_within_ends_on_timeout_even_when_a_child_keeps_the_output_open(tmp_path, monkeypatch):
    """ORCH-3072: on Windows the venv launcher's real Python keeps the output open after the launcher is
    killed; plain subprocess.run then waits for it without a limit. The call must end soon after its limit."""
    import os
    import sys
    import time

    pidfile = tmp_path / "pid"
    child = "import time; time.sleep(60)"
    parent = (
        "import subprocess, sys, time, pathlib\n"
        f"c = subprocess.Popen([sys.executable, '-c', {child!r}])\n"  # inherits stdout and stderr
        f"pathlib.Path({str(pidfile)!r}).write_text(str(c.pid))\n"
        "time.sleep(60)\n"
    )
    monkeypatch.setattr(procs, "RUN_WITHIN_GRACE", 1.0)
    t0 = time.monotonic()
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            procs.run_within([sys.executable, "-c", parent], timeout=3, text=True)
        assert time.monotonic() - t0 < 15
    finally:
        if pidfile.exists():
            pid = int(pidfile.read_text())
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, check=False)
            else:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass


def test_run_within_ends_the_launchers_real_python_first_on_timeout(monkeypatch):
    """The venv launcher's own child (the real Python running orch) is ended too, before the launcher."""
    import sys

    order = []
    monkeypatch.setattr(procs, "_launcher_children", lambda pid: [4242])
    monkeypatch.setattr(procs, "_win_taskkill", lambda pid: order.append(("taskkill", pid)))
    real_kill = subprocess.Popen.kill
    monkeypatch.setattr(
        subprocess.Popen, "kill", lambda self: order.append(("kill", "launcher")) or real_kill(self)
    )
    with pytest.raises(subprocess.TimeoutExpired):
        procs.run_within([sys.executable, "-c", "import time; time.sleep(60)"], timeout=1)
    assert order[:2] == [("taskkill", 4242), ("kill", "launcher")]


def test_launcher_children_are_none_off_windows_and_when_the_process_list_fails(monkeypatch):
    monkeypatch.setattr(procs.sys, "platform", "linux")
    assert procs._launcher_children(1234) == []
    monkeypatch.setattr(procs.sys, "platform", "win32")
    monkeypatch.setattr(procs, "_win_processes", Mock(side_effect=OSError("no list")))
    assert procs._launcher_children(1234) == []
    monkeypatch.setattr(
        procs,
        "_win_processes",
        lambda: [(1234, 1, "python.exe"), (99, 1234, "python.exe"), (7, 1234, "git.exe")],
    )
    assert procs._launcher_children(1234) == [99]


def test_windows_stop_uses_terminateprocess_and_never_needs_taskkill(monkeypatch):
    """ORCH-3361: over SSH a standard user gets "Access denied" from taskkill (it needs WMI);
    TerminateProcess on the verified pid works there, so taskkill is not run at all."""
    ended = []
    monkeypatch.setattr(procs.sys, "platform", "win32")
    monkeypatch.setattr(procs, "_win_terminate", lambda pid: ended.append(pid) or True)
    run = Mock(side_effect=subprocess.CalledProcessError(1, "taskkill", stderr=b"ERROR: Access denied"))
    monkeypatch.setattr(procs, "_run", run)
    monkeypatch.setattr(procs, "_win_processes", lambda: [(10, 1, "python.exe"), (11, 10, "python.exe")])
    assert procs.stop_tree(10, verified=lambda: True)
    assert ended == [11, 10]
    run.assert_not_called()


@pytest.mark.parametrize("refused", [False, AttributeError("no WinDLL")])
def test_windows_stop_falls_back_to_taskkill_when_terminate_is_refused(monkeypatch, refused):
    killed = []
    monkeypatch.setattr(procs.sys, "platform", "win32")

    def terminate(pid):
        if isinstance(refused, Exception):
            raise refused
        return refused

    monkeypatch.setattr(procs, "_win_terminate", terminate)
    monkeypatch.setattr(procs, "_run", lambda argv, **kw: killed.append(argv[2]))
    monkeypatch.setattr(procs, "_win_processes", lambda: [(10, 1, "python.exe")])
    assert procs.stop_tree(10, verified=lambda: True)
    assert killed == ["10"]


def test_windows_stop_fails_when_terminate_and_taskkill_are_both_refused(monkeypatch):
    monkeypatch.setattr(procs.sys, "platform", "win32")
    monkeypatch.setattr(
        procs, "_run", Mock(side_effect=subprocess.CalledProcessError(1, "taskkill", stderr=b"Access denied"))
    )
    monkeypatch.setattr(procs, "_win_processes", lambda: [(10, 1, "python.exe")])
    with pytest.raises(RuntimeError, match="could not be stopped"):
        procs.stop_tree(10, verified=lambda: True)


@pytest.mark.skipif(sys.platform != "win32", reason="TerminateProcess is Windows only")
def test_win_terminate_ends_a_real_process_and_a_gone_pid_counts_as_ended(monkeypatch):
    monkeypatch.undo()  # the real TerminateProcess
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert procs._win_terminate(p.pid) is True
        assert p.wait(timeout=10) == 1
        assert procs._win_terminate(p.pid) is True  # gone now
    finally:
        if p.poll() is None:
            p.kill()


def test_a_lock_never_brings_back_a_workspace_folder_that_was_moved_away(tmp_path):
    # ORCH-5507: the dashboard of the old place claims a background slot after the folder was moved
    old, new = tmp_path / "Shop", tmp_path / "Shop moved"
    (old / ".orch" / "run").mkdir(parents=True)
    with procs.file_lock(old / ".orch" / "run" / "bg" / "lock", wait=0) as got:
        assert got  # a workspace that is there: the lock's folder is made as before
    old.rename(new)
    with procs.file_lock(old / ".orch" / "run" / "bg" / "lock", wait=0) as got:
        assert not got
    assert procs.bg_claim(old) is None
    assert not old.exists()


def test_a_lock_outside_a_workspace_still_makes_its_folder(tmp_path):
    with procs.file_lock(tmp_path / "home" / "state" / "x.lock", wait=0) as got:
        assert got
    with procs.file_lock(tmp_path / "ws" / ".orch" / "run" / "x.lock", wait=0) as got:
        assert not got  # no workspace folder: nothing is made
    (tmp_path / "ws").mkdir()
    with procs.file_lock(tmp_path / "ws" / ".orch" / "run" / "x.lock", wait=0) as got:
        assert got  # the folder is there and `.orch` is new (orch init): made as before


_SIDE_STOP = """
import signal, sys, threading, time
from orch import procs
procs.end_on_stop_signal(lambda: print("last words", flush=True))
def side():
    time.sleep(0.5)  # the main thread is asleep by now
    signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
    time.sleep(60)
threading.Thread(target=side, daemon=True).start()
try:
    time.sleep(60)
finally:
    time.sleep(0.6)  # its own clean-up is not cut off by a second signal
    print("cleaned up", flush=True)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_a_server_ends_whichever_thread_the_stop_signal_lands_on():
    """Linux hands it to a side thread now and then while that thread starts a program: the main thread
    slept on, and the server kept its port although stop had said "stopped" (ORCH-6498)."""
    cmd = [sys.executable, "-c", _SIDE_STOP]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
    assert (r.returncode, r.stdout) == (0, "last words\ncleaned up\n"), r.stderr
