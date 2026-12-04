import signal
import subprocess
from unittest.mock import Mock

import pytest

from orch import procs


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
    monkeypatch.setattr(procs.socket, "create_connection", MagicMock())
    assert not procs.wait_port_free(8430)
    assert now[0] == pytest.approx(5)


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
