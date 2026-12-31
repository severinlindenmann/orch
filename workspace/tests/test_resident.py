"""ORCH-4725: one permanent process per workspace answers the commands that the dashboard, Automation and the
relay listener ask again and again. Real processes in a throwaway workspace: it is shared, it is only ever a
faster way to the same answer (crash, hang, update), and it ends by itself."""

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from orch import cli, needs, procs, ptyhost, readworker, resident, services

ADDONS = Path(__file__).resolve().parents[2] / "workspace-addons"


def _until(check, seconds=60.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = check()
        if got:
            return got
        time.sleep(0.05)
    raise AssertionError("it did not happen in time")


@pytest.fixture
def ws(proj, subprocess_home, monkeypatch, capsys):
    for k in ("ORCH_ROOT", "ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT", resident.OFF):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(resident, "START_AFTER", 0.0)
    assert cli.main(["init", "--json"]) == 0, capsys.readouterr()
    capsys.readouterr()
    readworker.stop_all()
    resident.hang_up()
    yield proj
    pid = resident.running_pid(proj)
    resident.hang_up()
    resident.stop(proj)
    readworker.stop_all()
    if pid:
        _until(lambda: not services.pid_alive(pid), 20)


@pytest.fixture
def up(ws):
    """The workspace with its permanent process running."""
    resident.start(ws)
    return ws, _until(lambda: resident.running_pid(ws))


def _ask(root, *argv, **kw):
    return resident.ask(root, [*argv], timeout=60, **kw)


def test_the_first_long_running_caller_starts_it_and_later_commands_are_answered_there(ws):
    assert resident.ask(ws, ["--version"]) is None  # not running: the caller answers itself, and starts it
    pid = _until(lambda: resident.running_pid(ws))
    code, out = _until(lambda: _ask(ws, "--version"))
    assert code == 0 and out.strip()
    assert _ask(ws, "no-such-command", "--json")[0] == 2  # the command's own exit code
    assert resident.running_pid(ws) == pid
    before = readworker.STARTS["worker"]
    assert readworker.run(ws, ["--version"], timeout=60) == (code, out)  # what the dashboard calls
    assert readworker.STARTS["worker"] == before  # no worker of its own


def test_a_command_that_ends_at_once_never_starts_it(ws, monkeypatch):
    monkeypatch.setattr(resident, "START_AFTER", 20.0)
    monkeypatch.setattr(resident, "start", lambda root: pytest.fail("started by a short command"))
    assert resident.ask(ws, ["--version"]) is None


@pytest.mark.parametrize("late", [0, pytest.param(3, marks=pytest.mark.slow)])
def test_two_starts_at_once_give_one_process(ws, monkeypatch, late):
    """`late`: seconds the second process needs longer to come up, as on a busy Windows machine."""
    resident.start(ws)
    if late:
        run = f"time.sleep({late}); runpy.run_module('orch.resident', run_name='__main__')"
        monkeypatch.setattr(resident, "_SELF", ["-I", "-P", "-c", f"import runpy, time; {run}"])
    resident.start(ws)
    pid = _until(lambda: resident.running_pid(ws))
    _until(lambda: _ask(ws, "--version"))
    _until(lambda: procs.bg_count(ws, "service") == 1)  # the other one found the lock taken and ended
    # Had both served, the second would have put its own pid in the record, and the one that ended for want
    # of a caller would have taken the record away: waiting never hides two of them.
    assert resident.running_pid(ws) == pid


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL")
def test_a_crash_costs_nothing_and_it_comes_back(up):
    root, pid = up
    assert _ask(root, "--version")[0] == 0
    os.kill(pid, signal.SIGKILL)
    _until(lambda: resident.running_pid(root) is None)
    assert readworker.run(root, ["--version"], timeout=60)[0] == 0  # answered all the same
    new = _until(lambda: resident.running_pid(root))
    assert new != pid
    assert _until(lambda: _ask(root, "--version"))[0] == 0  # and its left-over socket is in nobody's way


def test_it_is_started_again_less_and_less_often(ws, monkeypatch):
    starts, now = [], [1000.0]
    monkeypatch.setattr(resident, "start", lambda root: starts.append(now[0]))
    link = resident._Link(ws)
    monkeypatch.setattr(resident.time, "monotonic", lambda: now[0])
    link.first = 0.0
    for _ in range(3600):
        link.maybe_start()
        now[0] += 1.0
    gaps = [b - a for a, b in zip(starts, starts[1:], strict=False)]
    assert gaps[:5] == [30, 60, 120, 240, 480] and set(gaps[5:]) == {600}


def test_the_relay_long_poll_never_holds_up_a_read_and_ends_with_its_caller(ws, monkeypatch):
    """In this process, with a worker that never answers standing in for a quiet relay."""
    made = []

    class Quiet(readworker._Worker):
        def __init__(self, env):
            super().__init__(env)
            made.append(self)

        def ask(self, root, argv, timeout, gone=None):
            if argv[:2] == ["relay", "inbox"]:
                argv = ["--version"]
                self.lines = type("Never", (), {"get": staticmethod(_never), "put": lambda *a: None})()
            return super().ask(root, argv, timeout, gone)

    def _never(timeout):
        time.sleep(timeout)
        raise readworker.queue.Empty

    monkeypatch.setattr(readworker, "_Worker", Quiet)
    left, got = threading.Event(), []
    poll = ["relay", "inbox", "--since", "0", "--wait", "30", "--json"]
    t = threading.Thread(
        target=lambda: got.append(
            readworker.run_here(ws, poll, timeout=60, environ=dict(os.environ), wait=True, gone=left.is_set)
        )
    )
    t.start()
    _until(lambda: made)
    assert readworker.run_here(ws, ["--version"], timeout=60, environ=dict(os.environ))[0] == 0
    # a second long poll does not wait behind the first one: its caller runs it itself
    began = time.monotonic()
    assert readworker.run_here(ws, poll, timeout=60, environ=dict(os.environ), wait=True) is None
    assert time.monotonic() - began < 10
    left.set()
    t.join(10)
    assert got == [None] and made[0].proc.poll() is not None  # its worker, and the poll in it, ended


def test_a_caller_that_hangs_up_ends_its_request(ws, monkeypatch):
    """The process's own side: a closed connection reaches the worker as `gone`."""
    seen = []

    def run_here(root, argv, *, timeout, environ, wait, gone, busy):
        seen.append(wait)
        _until(gone, 20)
        seen.append("gone")

    monkeypatch.setattr(readworker, "run_here", run_here)
    from multiprocessing import Pipe

    here, there = Pipe()
    r = resident.Resident(ws)
    t = threading.Thread(target=lambda: pytest.raises((OSError, EOFError), r._one, there))
    t.start()
    request = {"root": str(r.root), "argv": ["relay", "inbox"], "env": {}, "timeout": 60, "wait": True}
    ptyhost._send(here, request)
    assert ptyhost._recv(here) == {"taken": True}
    here.close()
    t.join(20)
    assert seen == [True, "gone"] and r.busy == 0


def test_a_look_that_fails_on_a_closed_pipe_means_the_caller_left():
    """Windows: the look at a pipe whose other side is closed raises instead of saying there is something."""

    class Closed:
        def poll(self, timeout):
            raise BrokenPipeError(109, "The pipe has been ended")

    assert resident._hung_up(Closed()) is True
    from multiprocessing import Pipe

    here, there = Pipe()
    assert resident._hung_up(there) is False
    here.close()
    # a program that another thread starts right now holds a copy of the closed end until it runs
    until = time.monotonic() + 10
    while not resident._hung_up(there) and time.monotonic() < until:
        time.sleep(0.01)
    assert resident._hung_up(there) is True
    there.close()


def test_a_poll_that_was_taken_is_never_run_twice_and_a_read_is_asked_again(ws, monkeypatch):
    link = resident._link(ws)
    for state, poll, read in (
        ("lost", resident.LOST, None),
        ("hung", resident.LOST, None),
        ("not taken", None, None),
        ("not run", None, None),  # no worker was free: nothing ran, so the caller may run it itself
    ):
        monkeypatch.setattr(link, "ask", lambda *a, state=state: (state, None))
        monkeypatch.setattr(link, "maybe_start", lambda: None)
        assert resident.ask(ws, ["chat", "daily", "--post", "--json"]) == poll, state
        assert resident.ask(ws, ["agents", "--json"]) == read, state


def test_a_poll_that_found_no_free_worker_says_so(ws, monkeypatch):
    from multiprocessing import Pipe

    monkeypatch.setattr(readworker, "_take", lambda *a: None)
    r = resident.Resident(ws)
    here, there = Pipe()
    request = {"root": str(r.root), "argv": ["relay", "inbox"], "env": {}, "timeout": 5, "wait": True}
    t = threading.Thread(target=r._one, args=(there,))
    t.start()
    assert resident._Link(ws)._ask(here, request, 5, None) == ("not run", None)
    t.join(10)


def test_only_the_named_polls_may_save_something():
    assert resident.is_poll(["relay", "inbox", "--since", "3", "--wait", "30", "--json"])
    assert resident.is_poll(["relay", "webhook", "released", "--json"])
    for argv in (
        ["relay", "webhook", "released", "--started", "m_1", "--json"],
        ["relay", "pickups", "--started", "m_1", "--json"],
        ["relay", "done", "m_1", "--json"],
        ["run", "start", "t_abcdef", "--json"],
        ["ask", "t_abcdef", "x", "--json"],
    ):
        assert not resident.is_poll(argv), argv


def test_a_hanging_one_is_given_up_quickly_and_ended_the_third_time(ws, monkeypatch):
    stopped = []
    monkeypatch.setattr(resident, "stop", stopped.append)
    monkeypatch.setattr(resident, "TAKEN_WAIT", 0.05)
    monkeypatch.setattr(ptyhost, "_read_key", lambda name: b"k" * 32)
    release = threading.Event()
    monkeypatch.setattr(resident, "Client", lambda *a, **k: release.wait(20) and None)
    link = resident._link(ws)
    try:
        for n in range(1, 4):
            link.rest_until = 0.0
            assert resident.ask(ws, ["agents", "--json"]) is None
            assert stopped == ([ws] if n == 3 else [])
            asked = time.monotonic()
            assert resident.ask(ws, ["agents", "--json"]) is None  # resting: not asked at all
            assert time.monotonic() - asked < 0.05
    finally:
        release.set()


def test_an_update_ends_it_after_the_work_at_hand(ws, monkeypatch):
    r = resident.Resident(ws)
    r.callers = 1
    assert r._should_end() is False
    monkeypatch.setattr(resident, "_files_mark", lambda: "other files")
    r.files_at -= resident.FILES_EVERY
    r.busy = 1
    assert r._should_end() is False and r.mark == "old"  # takes nothing new, finishes what it has
    r.busy = 0
    assert r._should_end() is True


def test_it_ends_without_callers_and_with_its_workspace(ws, monkeypatch, tmp_path):
    r = resident.Resident(ws)
    assert r._should_end() is False
    r.alone_since -= resident.END_AFTER
    assert r._should_end() is True
    r.callers = 1
    assert r._should_end() is False
    r.root = tmp_path / "gone"
    assert r._should_end() is True


def test_the_real_one_ends_by_itself_when_its_last_caller_is_gone(up):
    root, pid = up
    assert _ask(root, "--version")[0] == 0
    time.sleep(resident.END_AFTER + resident.LOOK_EVERY + 1)
    assert resident.running_pid(root) == pid  # one caller keeps it, also when it asks nothing
    resident.hang_up()
    _until(lambda: resident.running_pid(root) is None, 30)


def test_an_ended_one_is_not_running_while_its_record_and_a_handle_are_left(ws):
    """What `orch stop` leaves on Windows: the process is ended before it can delete its record, and its start
    time can be read for as long as someone holds a handle to it (here: `p`)."""
    p = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    d = resident._made_dir(ws)
    record = {"pid": p.pid, "started": procs.pid_started(p.pid)}
    (d / "resident.json").write_text(json.dumps(record), encoding="utf-8")
    assert resident.running_pid(ws) == p.pid
    p.kill()
    p.wait(20)
    assert resident.running_pid(ws) is None
    assert resident.stop(ws) is False
    p.stdin.close()


def test_orch_stop_ends_it(up, capsys):
    root, pid = up
    assert _ask(root, "--version")[0] == 0
    services.stop(root)
    _until(lambda: resident.running_pid(root) is None, 20)


def test_another_workspace_or_a_broken_request_is_not_taken(ws):
    from multiprocessing import Pipe

    r = resident.Resident(ws)
    good = {"root": str(r.root), "argv": ["--version"], "env": {}, "timeout": 5}
    for bad in ({"root": "/elsewhere"}, {"argv": []}, {"argv": "x"}, {"env": {"A": 1}}, {"env": None}):
        here, there = Pipe()
        ptyhost._send(here, {**good, **bad})
        assert r._one(there) is False, bad


@pytest.mark.skipif(sys.platform == "win32", reason="a link needs a right on Windows")
@pytest.mark.parametrize("where", ["run", "run/resident", "run/resident/resident.log"])
def test_a_link_in_its_place_is_never_followed(ws, tmp_path, monkeypatch, where):
    import shutil

    other = tmp_path / "other"
    (other / "resident").mkdir(parents=True)
    kept = other / "resident.log"
    kept.write_text("mine")
    (other / "resident" / "resident.log").write_text("mine")
    monkeypatch.setattr(procs, "service_start", lambda *a, **k: pytest.fail("started"))
    p = ws / ".orch" / where
    if p.is_dir():
        shutil.rmtree(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.symlink_to(kept if where.endswith(".log") else other)
    with pytest.raises(OSError, match="link"):
        resident.start(ws)
    assert kept.read_text() == (other / "resident" / "resident.log").read_text() == "mine"
    p.unlink()


def test_callers_share_workers_and_keep_who_they_are(ws):
    base = {"PATH": "/bin", "HOME": "/h", "ORCH_ADDON": "automation"}
    a = resident._env({**base, "ORCH_AUTOMATION_NONCE": "1", "SHLVL": "2", "PWD": "/x"})
    b = resident._env({**base, "ORCH_AUTOMATION_NONCE": "2", "SHLVL": "3", "PWD": "/y"})
    assert a == b and a["ORCH_ADDON"] == "automation"


def test_a_refresh_inside_a_worker_starts_no_orch_process(ws, monkeypatch):
    done = threading.Event()
    asked = []
    monkeypatch.setattr(readworker, "IN_WORKER", True)
    monkeypatch.delenv("ORCH_NO_NEEDS_REFRESH", raising=False)
    monkeypatch.setattr(needs, "refresh", lambda root, name: asked.append(name) or done.set())
    monkeypatch.setattr(procs, "background_start", lambda *a, **k: pytest.fail("a process"))
    assert needs._spawn_refresh(ws, "hello") is True
    assert done.wait(10) and asked == ["hello"]
    assert needs._spawn_refresh(ws, "hello") is False  # its mark is there: one at a time


@pytest.mark.skipif(sys.platform == "win32", reason="same_orch reads a POSIX console script")
def test_a_quiet_automation_round_starts_no_process(up, monkeypatch, tmp_path):
    """The commands of one Automation minute, with the real core as ORCH_BIN: before, one process each."""
    sys.path.insert(0, str(ADDONS / "automation" / "src"))
    orchcli = pytest.importorskip("orch_automation.orchcli")
    root, _ = up
    orch = tmp_path / "orch"
    orch.write_text(f"#!{sys.executable}\nfrom orch_entry import main\n")
    monkeypatch.setenv("ORCH_BIN", str(orch))
    assert _ask(root, "--version")[0] == 0
    started = []
    real = subprocess.Popen._execute_child

    def counting(self, args, *rest, **kw):
        started.append(args)
        return real(self, args, *rest, **kw)

    monkeypatch.setattr(subprocess.Popen, "_execute_child", counting)
    before = orchcli.READS["resident"]
    orchcli.call(
        root, "relay", "inbox", by=False
    )  # no relay here: the command refuses, and that is the answer
    orchcli.call(root, "relay", "pickups", "--waiting", by=False)
    orchcli.call(root, "relay", "webhook", "released", by=False)
    for args in (("chat", "sort", "--max", "3"), ("chat", "daily", "--post"), ("doctor", "soon")):
        assert orchcli.call(root, *args, by=False) is not None, args
    orchcli.relay_since(root, 0, 0)
    assert started == [], started
    assert orchcli.READS["resident"] == before + 7
    assert json.loads(_ask(root, "chat", "id", "--json")[1])["paused"] is False
