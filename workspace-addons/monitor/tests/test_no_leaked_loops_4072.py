"""ORCH-4072: no Monitor loop outlives the test that started it, and the spike recorder records a spike.

13 Dec: 53 loops of temp workspaces (`python -m orch_monitor --dir /private/tmp/pytest-.../...`, up to 12 h old)
drove the load to 500 on 12 cores, and `orch monitor spikes` said "No load spike yet": the live loop of 10 Dec
still ran the code from before the recorder (installed 12 Dec)."""

import itertools
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from orch_monitor import cli, loop, server, service, spikes

from .test_engine import T0, make_env, smp, tick

SRC = Path(__file__).resolve().parents[1] / "src"
CORE = Path(__file__).resolve().parents[3] / "workspace" / "src"


@pytest.fixture
def env(ws, monkeypatch):
    return make_env(ws, monkeypatch)


# ---------------------------------------------------------------- the spike recorder, with a fake load


def test_a_tick_at_a_fake_load_of_500_records_one_spike_and_spikes_shows_it(env, capsys):
    root = env["root"]
    s = smp(T0)
    s.load = (500.0, 300.0, 200.0)  # 125 a core on the 4 cores of smp(): far over the line
    loop.tick(root, env["mem"], now=T0, smp=s)
    rows = spikes.read(root)
    assert len(rows) == 1 and rows[0]["load"][0] == 500.0 and rows[0]["per_core"] == 125.0
    s2 = smp(T0 + 10)
    s2.load = (480.0, 300.0, 200.0)
    loop.tick(root, env["mem"], now=T0 + 10, smp=s2)
    assert len(spikes.read(root)) == 1  # at most one a minute
    assert cli.main(["spikes"]) == 0
    out = capsys.readouterr().out
    assert "load 500" in out and "No load spike yet" not in out


def test_a_calm_load_records_nothing(env):
    tick(env, T0)  # smp(): load 1.0 on 4 cores
    assert spikes.read(env["root"]) == []


def test_the_loop_starts_its_new_code_when_the_add_on_was_updated(env, monkeypatch):
    stamps = iter(["old", "old", "new", "new"])  # restarted only once the new code stays the same
    monkeypatch.setattr(loop, "code_stamp", lambda: next(stamps))
    monkeypatch.setattr(loop, "code_imports", lambda: True)
    clock = [1000.0]
    monkeypatch.setattr(loop.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(loop.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + max(s, 1.0)))
    looks = []
    monkeypatch.setattr(loop, "tick", lambda root, mem: looks.append(clock[0]))
    with pytest.raises(loop.Updated):
        loop.run_forever(env["root"])
    assert looks  # it looked while the code was the same, and stopped once it changed


def test_the_new_code_keeps_the_page_where_orch_looks_for_it(env, monkeypatch):
    """ORCH-6527: orch keeps the page's address from the start; a loop that started itself again took another port,
    and the Monitor page said "starting" until the next `orch start`."""
    monkeypatch.setenv(loop.TEST_LOOP_ENV, "1")
    monkeypatch.setenv("ORCH_PREFERRED_PORT", "")  # put back after the test: the loop sets it
    monkeypatch.setattr(signal, "signal", lambda *a: None)
    ports = []
    real = server.serve_in_background
    monkeypatch.setattr(server, "serve_in_background", lambda root, port=None: ports.append(real(root, 0)) or ports[-1])

    def updated(root):
        raise loop.Updated

    monkeypatch.setattr(loop, "run_forever", updated)
    seen = []
    monkeypatch.setattr(cli.os, "execv", lambda *a: seen.append(service.preferred_port()))
    assert cli.main(["run"]) == 0
    port = ports[0].server_address[1]
    assert seen == [port]
    again = server.make_server(env["root"], port)  # free again: the new code can take it
    again.server_close()


def test_a_broken_update_is_not_started_and_the_old_loop_goes_on(env, monkeypatch):
    stamps = itertools.chain(["old"], itertools.repeat("new"))
    monkeypatch.setattr(loop, "code_stamp", lambda: next(stamps))
    monkeypatch.setattr(loop, "code_imports", lambda: False)
    clock = [1000.0]
    monkeypatch.setattr(loop.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(loop.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + max(s, 1.0)))
    looks = []
    monkeypatch.setattr(loop, "tick", lambda root, mem: looks.append(1))
    loop.run_forever(env["root"], stop=lambda: len(looks) >= 40)  # no Updated raised
    assert len(looks) == 40


def test_the_installed_code_imports():
    assert loop.code_imports()


def test_code_stamp_changes_with_a_file_of_the_add_on(tmp_path, monkeypatch):
    pkg = tmp_path / "orch_monitor"
    pkg.mkdir()
    (pkg / "spikes.py").write_text("x = 1\n")
    monkeypatch.setattr(loop, "__file__", str(pkg / "loop.py"))
    a = loop.code_stamp()
    (pkg / "spikes.py").write_text("x = 22\n")
    assert loop.code_stamp() != a


# ---------------------------------------------------------------- a loop of a test folder


def test_a_test_folder_is_known_by_its_pytest_folders_or_a_running_test(monkeypatch, tmp_path):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert loop.test_folder(Path("/private/tmp/pytest-of-lume/pytest-412/popen-gw1/test_x0/ws"))
    assert not loop.test_folder(Path("/Users/me/work/pytest-tools/ws"))  # a person's own folder
    assert not loop.test_folder(Path("/Users/me/workspace-orch"))
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/test_x.py::test_y (call)")
    assert loop.test_folder(Path("/Users/me/workspace-orch"))  # started from inside a test


def test_a_real_workspace_has_no_leash(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert loop.leash(Path("/Users/me/workspace-orch")) is None


def test_a_test_loop_ends_when_its_parent_is_gone(env, monkeypatch):
    root = env["root"]
    ppid = [4242]
    monkeypatch.setattr(loop.os, "getppid", lambda: ppid[0])
    clock = [1000.0]  # a fake clock: the waits between looks pass at once
    monkeypatch.setattr(loop.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(loop.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + max(s, 0.01)))
    looks = []

    def look(r, mem):
        looks.append(1)
        if len(looks) == 3:
            ppid[0] = 1  # the test process ended: launchd took the loop

    monkeypatch.setattr(loop, "tick", look)
    loop.run_forever(root)  # returns by itself, no stop given
    assert len(looks) == 3


def test_a_test_loop_ends_when_its_folder_is_deleted(env, monkeypatch, tmp_path):
    gone = tmp_path / "gone-ws"
    gone.mkdir()
    stop = loop.leash(gone)
    assert stop is not None and stop() is False
    gone.rmdir()
    assert stop() is True


def test_run_refuses_a_test_folder_unless_the_test_asked_for_a_loop(env, monkeypatch, capsys):
    monkeypatch.delenv(loop.TEST_LOOP_ENV, raising=False)
    monkeypatch.setattr(loop, "run_forever", lambda root: pytest.fail("no loop for a test folder"))
    assert cli.main(["--dir", str(env["root"]), "run"]) == 2
    assert "test folder" in capsys.readouterr().err


def test_a_start_from_a_test_is_refused_by_the_guard_fixture(env):
    with pytest.raises(Exception, match="no real Monitor loop in tests"):
        service.start(env["root"])


def _real_env(tmp_path) -> dict:
    keep = {
        k: v
        for k, v in os.environ.items()
        if k in ("PATH", "HOME", "ORCH_HOME", "ORCH_HOME_STRICT", "TMPDIR", "PYTEST_CURRENT_TEST")
    }
    return {**keep, "PYTHONPATH": os.pathsep.join([str(SRC), str(CORE)]), "ORCH_MONITOR_TEST_LOOP": "1"}


@pytest.mark.real_loop
@pytest.mark.skipif(os.name == "nt", reason="POSIX parent handover")
def test_a_real_loop_whose_starter_ended_stops_by_itself(env, tmp_path):
    """The real program: a starter process starts the loop in its own session and ends at once (as a test worker
    that dies). The loop sees its parent change and ends within seconds."""
    root = env["root"]
    pidfile = tmp_path / "loop.pid"
    starter = (
        "import subprocess, sys\n"
        f"p = subprocess.Popen([sys.executable, '-P', '-m', 'orch_monitor', '--dir', {str(root)!r}, 'run'],"
        " start_new_session=True, stdin=subprocess.DEVNULL,"
        f" stdout=open({str(tmp_path / 'loop.log')!r}, 'a'), stderr=subprocess.STDOUT)\n"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
        "import time; time.sleep(2)\n"  # the loop runs a moment with its parent alive
    )
    subprocess.run([sys.executable, "-c", starter], env=_real_env(tmp_path), check=True, timeout=30)
    pid = int(pidfile.read_text())
    try:
        end = time.time() + 20
        while time.time() < end and service.alive(pid):
            time.sleep(0.2)
            try:
                os.waitpid(pid, os.WNOHANG)  # not our child; harmless
            except ChildProcessError:
                pass
        assert not service.alive(pid), (tmp_path / "loop.log").read_text()
        assert "the test that started this loop is gone" in (tmp_path / "loop.log").read_text()
    finally:
        if service.alive(pid):
            os.killpg(pid, 9)
