"""ORCH-3615: a helper started inside a tmux server that an older orch left in macOS's background band
(priority 4) lifts itself out of it before it does anything else. Add-ons and services jobs of before
ORCH-3569: test_update_text and the services add-on's tests."""

from __future__ import annotations

import ctypes
import os
import sys
from types import SimpleNamespace

import pytest

from orch import normalprio
from orch.errors import Refused


def test_a_wrapper_in_an_old_tmux_server_execs_itself_out_of_the_band(monkeypatch):
    monkeypatch.delenv(normalprio.ENV, raising=False)
    seen = []
    normalprio.lift_self(
        ["/py", "-m", "orch", "run", "_wrap", "r_x"],
        exec_as_app=lambda argv, env: seen.append((argv, env)),
        is_low=lambda pid: pid == os.getpid(),
    )
    assert len(seen) == 1
    argv, env = seen[0]
    assert argv == ["/py", "-m", "orch", "run", "_wrap", "r_x"]
    assert env[normalprio.ENV] == "1" and env.get("PATH") == os.environ.get("PATH")


def test_a_lifted_process_never_lifts_again_and_the_mark_goes_no_further(monkeypatch):
    monkeypatch.setenv(normalprio.ENV, "1")
    seen = []
    assert (
        normalprio.lift_self(["/py"], exec_as_app=lambda a, e: seen.append(a), is_low=lambda p: True) is False
    )
    assert seen == [] and normalprio.ENV not in os.environ  # its children (the agent) do not carry it


def test_a_process_at_normal_priority_is_left_alone(monkeypatch):
    monkeypatch.delenv(normalprio.ENV, raising=False)
    seen = []
    assert (
        normalprio.lift_self(["/py"], exec_as_app=lambda a, e: seen.append(a), is_low=lambda p: False)
        is False
    )
    assert seen == []


def test_a_failed_exec_goes_on_at_the_priority_it_has(monkeypatch):
    monkeypatch.delenv(normalprio.ENV, raising=False)

    def boom(argv, env):
        raise AttributeError("posix_spawnattr_setprocesstype_np")

    assert normalprio.lift_self(["/py"], exec_as_app=boom, is_low=lambda p: True) is False


def test_low_reads_the_band_from_ps_and_never_guesses(monkeypatch):
    monkeypatch.setattr(normalprio, "priority", lambda pid: {1: 4, 2: 31, 3: None}[pid])
    assert normalprio.low(1) is True
    assert normalprio.low(2) is False
    assert normalprio.low(3) is False  # cannot tell: treated as normal, nothing is restarted for it


def test_priority_is_the_base_one_not_what_a_busy_moment_left(monkeypatch):
    """ORCH-6975: on a busy Mac the current priority (`ps -o pri`) of an app sinks from 31, also down into the
    band's numbers; the base priority stays."""
    threads = {7: (0, 4), 8: (2, 31)}  # id: (current, base)

    def proc_pidinfo(pid, flavor, arg, buf, size):
        if flavor == normalprio._LIST_THREADS:
            buf[0:2] = list(threads)
            return 16
        info = buf._obj
        info.pth_curpri, info.pth_priority = threads[arg]
        return size

    monkeypatch.setattr(normalprio, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(normalprio, "_libproc", lambda: SimpleNamespace(proc_pidinfo=proc_pidinfo))
    assert ctypes.sizeof(normalprio._ThreadInfo) == 112  # struct proc_threadinfo
    assert normalprio.priority(os.getpid()) == 31 and normalprio.low(os.getpid()) is False
    threads[8] = (2, 4)
    assert normalprio.priority(os.getpid()) == 4 and normalprio.low(os.getpid()) is True


@pytest.mark.skipif(sys.platform == "darwin", reason="the other systems have no band")
def test_elsewhere_there_is_no_band():
    assert normalprio.priority(os.getpid()) is None and normalprio.low(os.getpid()) is False
    assert normalprio.lift_self() is False


def test_the_wrapper_lifts_itself_before_it_reads_its_secret_environment(monkeypatch, tmp_path):
    """The lift is an exec of the same command: it must come before the env file is read and removed, or the
    lifted wrapper would find no file."""
    from orch import cli_run

    order = []
    monkeypatch.setattr(normalprio, "lift_self", lambda *a, **k: order.append("lift") or False)
    with pytest.raises(Refused):  # an unknown run is refused after the lift
        cli_run._wrap_cmd(tmp_path, ["r_aaaaaaaaaaaa", "--ticket", "t_abcdef", "--agent", "claude", "--"])
    assert order == ["lift"]


# ---- ORCH-6863: a workspace whose helpers give way to other programs


@pytest.fixture
def low_ws(tmp_path, monkeypatch):
    from orch import config

    (tmp_path / ".orch").mkdir()
    (tmp_path / ".orch" / "config.toml").write_text("[workspace]\n", encoding="utf-8")
    monkeypatch.delenv(normalprio.ENV_BACK, raising=False)
    assert config.helpers_priority(tmp_path) == "normal"
    config.set_helpers_priority(tmp_path, "low")
    assert config.helpers_priority(tmp_path) == "low"
    return tmp_path


def test_a_helper_of_a_low_workspace_runs_again_through_the_clamp_once(low_ws, monkeypatch):
    seen = []
    normalprio.step_back(low_ws, execve=lambda *a: seen.append(a), platform="darwin")
    ((path, cmd, env),) = seen
    assert path == cmd[0] == normalprio.TASKPOLICY and cmd[1:4] == ["-c", "utility", sys.executable]
    assert cmd[4:] == sys.orig_argv[1:] and env[normalprio.ENV_BACK] == "1"
    monkeypatch.setenv(normalprio.ENV_BACK, "1")  # the second start: go on, and do not pass the mark on
    normalprio.step_back(low_ws, execve=lambda *a: seen.append(a), platform="darwin")
    assert len(seen) == 1 and normalprio.ENV_BACK not in os.environ


def test_a_normal_workspace_and_a_failed_clamp_change_nothing(low_ws):
    from orch import config

    def boom(*a):
        raise OSError("no taskpolicy")

    normalprio.step_back(low_ws, execve=boom, platform="darwin")  # goes on at normal priority
    config.set_helpers_priority(low_ws, "normal")
    normalprio.step_back(low_ws, execve=lambda *a: pytest.fail("clamped"), platform="darwin")


def test_linux_uses_nice(low_ws, monkeypatch):
    seen = []
    monkeypatch.setattr(normalprio.hostslots, "lower_priority", seen.append)
    normalprio.step_back(low_ws, execve=lambda *a: None, platform="linux")
    assert seen == ([10] if hasattr(os, "nice") else [])


def test_only_a_person_changes_it(low_ws):
    from orch import settingrules

    for v in ("normal", "low"):
        with pytest.raises(Refused, match="Only a person"):
            settingrules.guard(low_ws, "workspace.helpers_priority", v, "agent:claude")
    settingrules.guard(low_ws, "workspace.helpers_priority", "normal", "human:me")


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS")
def test_the_real_clamp_and_its_children(low_ws):
    """The whole way in a process of its own: clamped (20), and a program it starts too. Read is the base
    priority, which is exact however busy the Mac is (ORCH-6975); without the clamp it is 31."""
    import subprocess

    code = (
        "import os,subprocess;from pathlib import Path;from orch import normalprio as n;"
        "n.step_back(Path(os.environ['WS']));"
        "c=subprocess.Popen(['/bin/sleep','30']);"
        "print(n.priority(os.getpid()), n.priority(c.pid), 'ORCH_PRIORITY_LOWERED' in os.environ);"
        "c.kill();c.wait()"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTEST_CURRENT_TEST"}
    r = subprocess.run(
        [sys.executable, "-c", code], env={**env, "WS": str(low_ws)}, capture_output=True, text=True
    )
    assert r.stdout.split() == ["20", "20", "False"], r.stderr
