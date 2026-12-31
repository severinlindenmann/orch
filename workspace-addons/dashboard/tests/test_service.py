import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from orch_dashboard import service
from orch_dashboard.cli import main


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def kills(monkeypatch):
    """Record every real signal; signal 0 (is it alive?) still goes to the OS. No test sends a real signal to a
    pid it did not start."""
    sent, real = [], os.kill

    def fake(pid, sig):
        if sig == 0:
            return real(pid, 0)
        sent.append((pid, sig))

    monkeypatch.setattr(os, "kill", fake)
    return sent


def _rundir(ws):
    return ws / ".orch" / "run" / "dashboard"


def test_start_status_stop(ws, capsys):
    cur = service.start(ws, port=_free_port())
    try:
        assert service.start(ws) == cur  # no second one
        with urllib.request.urlopen(service.url(cur["port"]) + "/", timeout=5) as r:
            assert r.status == 200
        assert main(["--dir", str(ws), "status", "--json"]) == 0
        st = json.loads(capsys.readouterr().out)
        assert st == {"running": True, "pid": cur["pid"], "url": service.url(cur["port"])}
        assert (_rundir(ws) / "server.json").is_file() and not (ws / ".orch/addons/dashboard").exists()
    finally:
        assert service.stop(ws) == "stopped"
    for _ in range(50):
        if not service.alive(cur["pid"]):
            break
        time.sleep(0.1)
    assert main(["--dir", str(ws), "status", "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == {"running": False}
    assert main(["--dir", str(ws), "stop", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"stopped": False}


def test_start_json_gives_the_url(ws, capsys):
    try:
        assert main(["--dir", str(ws), "start", "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        cur = service.running(ws)
        assert out["running"] is True and out["url"] == service.url(cur["port"]) and out["pid"] == cur["pid"]
    finally:
        service.stop(ws)


def test_planted_module_in_the_workspace_is_not_run(ws):
    (ws / "orch_dashboard.py").write_text("open('PLANTED', 'w').write('x')\n")
    (ws / "json.py").write_text("open('PLANTED', 'w').write('x')\n")
    cur = service.start(ws, port=_free_port())
    try:
        with urllib.request.urlopen(service.url(cur["port"]) + "/", timeout=5) as r:
            assert r.status == 200
    finally:
        service.stop(ws)
    assert not (ws / "PLANTED").exists()


def test_start_refuses_when_the_port_answers_with_another_nonce(ws, monkeypatch):
    monkeypatch.setattr(service, "ident", lambda port, c, wait=2: {"mac": "0" * 64, "pid": 4242})
    with pytest.raises(RuntimeError, match="Something else answers"):
        service.start(ws, port=_free_port())
    monkeypatch.undo()
    assert service.running(ws) is None and not list(_rundir(ws).glob("ready-*"))


def test_start_waits_for_a_slow_first_answer(ws, monkeypatch):
    """A slow computer (the Windows VM, ORCH-1723): the first tries after the ready file get no answer; the start
    asks again instead of saying something else answers on the port."""
    real, misses = service.ident, []

    def slow(port, c, wait=2):
        if len(misses) < 3:
            misses.append(port)
            return None
        return real(port, c, wait)

    monkeypatch.setattr(service, "ident", slow)
    cur = service.start(ws, port=_free_port())
    try:
        assert len(misses) == 3 and service.running(ws) == cur
    finally:
        service.stop(ws)


def test_start_waits_for_a_server_that_is_silent_for_long(ws, monkeypatch):
    """The first start on Windows after `orch addon add` or `orch update` (ORCH-6462): everything is read for the
    first time and the new server answers its first request only after more than 12 seconds. That is our own slow
    server, not something else on the port."""
    real, began = service.ident, []

    def cold(port, c, wait=2):
        began.append(time.monotonic())
        if began[-1] - began[0] < 14:
            return None
        return real(port, c, wait)

    monkeypatch.setattr(service, "ident", cold)
    cur = service.start(ws, port=_free_port())
    try:
        assert service.running(ws) == cur
    finally:
        # never monkeypatch.undo() before a stop: it also undoes the private ORCH_HOME (the stop writes ports.json)
        monkeypatch.setattr(service, "ident", real)
        service.stop(ws)


def test_start_keeps_one_try_open_for_a_server_that_answers_late(ws, monkeypatch):
    """ORCH-6486: a server that builds its first state answered /ready after up to 4.9 s; every try was dropped
    after 2 s, so the start never heard it until the build ended."""
    nonce = "a" * 32

    class Late(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(3)  # longer than one short try
            body = json.dumps({"pid": 4242, "mac": service.mac(nonce, self.path.partition("?c=")[2])})
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Late)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(service.runfiles, "proc_start", lambda pid: "original")
    monkeypatch.setattr(service, "alive", lambda pid: True)
    monkeypatch.setattr(service.runfiles, "command", lambda pid: "ignored")
    monkeypatch.setattr(service.runfiles, "runs_args", lambda *args: True)
    rec = {"pid": 4242, "port": srv.server_address[1], "nonce": nonce, "started": "original"}
    try:
        assert service._is_ours_patient(ws, rec, 8) is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_orch_gives_a_start_longer_than_the_start_itself_waits():
    """ORCH-6486: orch ended the start after 60 s, so the dashboard's own words never showed."""
    from orch import services

    assert services.START_LIMIT > service.READY_WAIT + service.FIRST_ANSWER_WAIT


def test_start_gives_up_when_the_port_never_answers(ws, monkeypatch):
    monkeypatch.setattr(service, "ident", lambda port, c, wait=2: None)
    monkeypatch.setattr(service, "FIRST_ANSWER_WAIT", 0.6)
    t0 = time.time()
    with pytest.raises(RuntimeError, match="did not answer") as e:  # silence is not "something else"
        service.start(ws, port=_free_port())
    assert "Something else" not in str(e.value) and time.time() - t0 < 10
    monkeypatch.undo()
    assert service.running(ws) is None and not list(_rundir(ws).glob("ready-*"))


def test_a_second_server_never_shares_a_taken_port(ws):
    """ORCH-6486: on Windows the second bind of 8420 succeeded, and the new workspace's dashboard then read as
    "something else answers" (red on Windows without it)."""
    from orch_dashboard.server import make_server

    first = make_server(ws, 0)
    try:
        with pytest.raises(OSError):
            make_server(ws, first.server_address[1]).server_close()
    finally:
        first.server_close()


def test_the_start_check_is_answered_without_a_look_at_the_sign_in(ws, monkeypatch):
    """ORCH-6486: /ready read the key folders first, on every try of a starting server."""
    from orch_dashboard import server

    def looked(self):
        raise AssertionError("the sign-in was looked up")

    monkeypatch.setenv("ORCH_DASHBOARD_NONCE", "a" * 32)
    srv = server.make_server(ws, 0)
    monkeypatch.setattr(server.Handler, "_signed_in", looked)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert service.ident(srv.server_address[1], "ab" * 16)["mac"] == service.mac("a" * 32, "ab" * 16)
    finally:
        srv.shutdown()
        srv.server_close()


def test_busy_port_falls_back_to_a_free_one(ws, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        busy = s.getsockname()[1]
        monkeypatch.setattr(service, "DEFAULT_PORT", busy)
        cur = service.start(ws)
        try:
            assert cur["port"] != busy
            assert service.ident(cur["port"], "ab" * 16)["pid"] == cur["pid"]
        finally:
            service.stop(ws)


@pytest.mark.parametrize("pid", [-1, 0, 1, "parent", "self"])
def test_committed_pid_file_is_never_signalled(ws, kills, capsys, pid):
    """A repo can force-add .orch/run/dashboard/server.json (or an old .orch/addons/dashboard/server.json)."""
    pid = {"parent": os.getppid(), "self": os.getpid()}.get(pid, pid)
    rec = {"pid": pid, "port": _free_port(), "nonce": "0" * 32, "started": "x"}
    _rundir(ws).mkdir(parents=True)
    (_rundir(ws) / "server.json").write_text(json.dumps(rec))
    (ws / ".orch/addons/dashboard").mkdir(parents=True)
    (ws / ".orch/addons/dashboard/server.json").write_text(json.dumps(rec))
    assert service.running(ws) is None
    assert main(["--dir", str(ws), "stop", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["stopped"] is False
    assert kills == []
    assert main(["--dir", str(ws), "status", "--json"]) == 1  # status is not fooled either


def _echo_server(answer):
    """A local listener that answers /ready like a dashboard would, with whatever it wants."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(answer(self.path)).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.mark.parametrize("who", ["parent", "self"])
def test_a_listener_that_echoes_another_pid_gets_nothing_signalled(ws, kills, who):
    """It even knows the nonce (it can read .orch/run/) and answers the challenge correctly: the pid is not a
    dashboard of this folder (start time / command line), so nothing is signalled."""
    pid = {"parent": os.getppid(), "self": os.getpid()}[who]
    nonce = "a" * 32
    srv = _echo_server(lambda path: {"pid": pid, "mac": service.mac(nonce, path.partition("?c=")[2])})
    try:
        rec = {
            "pid": pid,
            "port": srv.server_address[1],
            "nonce": nonce,
            "started": service.runfiles.proc_start(pid) or "x",
        }
        _rundir(ws).mkdir(parents=True)
        (_rundir(ws) / "server.json").write_text(json.dumps(rec))
        assert service.stop(ws) == "not verified" and kills == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_ready_never_serves_the_nonce(ws):
    cur = service.start(ws, port=_free_port())
    try:
        nonce = json.loads((_rundir(ws) / "server.json").read_text())["nonce"]
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(service.url(cur["port"]) + "/ready", timeout=5)
        got = service.ident(cur["port"], "cd" * 16)
        assert nonce not in json.dumps(got) and got["mac"] == service.mac(nonce, "cd" * 16)
    finally:
        service.stop(ws)


def test_symlinks_are_never_followed(ws, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    _rundir(ws).mkdir(parents=True)
    (_rundir(ws) / "server.json").symlink_to(victim)
    assert service.running(ws) is None and victim.read_text() == "keep me"
    (_rundir(ws) / "server.log").symlink_to(victim)
    with pytest.raises(RuntimeError, match="symbolic link"):
        service.start(ws, port=_free_port())
    assert victim.read_text() == "keep me"


def test_run_folder_symlink_is_refused(ws, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (ws / ".orch/run").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(RuntimeError, match="symbolic link"):
        service.start(ws, port=_free_port())
    assert list(elsewhere.iterdir()) == []


def test_command_line_must_name_exactly_this_folder(ws, kills, monkeypatch):
    me, root = os.getpid(), str(ws.resolve())
    rec = {"pid": me, "port": 1, "nonce": "b" * 32, "started": service.runfiles.proc_start(me)}
    _rundir(ws).mkdir(parents=True)
    (_rundir(ws) / "server.json").write_text(json.dumps(rec))
    monkeypatch.setattr(
        service.runfiles, "command", lambda pid: f"python -P -m orch_dashboard --dir {root}2 serve"
    )
    monkeypatch.setattr(
        service, "ident", lambda port, c, wait=2: {"pid": me, "mac": service.mac("b" * 32, c)}
    )
    assert service.stop(ws) == "not verified" and kills == []


@pytest.mark.parametrize("matches", [False, True])
def test_windows_stop_checks_record_before_taskkill(ws, monkeypatch, matches):
    from unittest.mock import Mock

    from orch import procs

    rec = {"pid": 4242, "port": 8430, "nonce": "a" * 32, "started": "original"}
    service.runfiles.write_json(service._dir(ws) / "server.json", rec)
    monkeypatch.setattr(service.runfiles, "proc_start", lambda pid: "original" if matches else "reused")
    monkeypatch.setattr(service, "alive", lambda pid: True)
    monkeypatch.setattr(service.runfiles, "command", lambda pid: "ignored")
    monkeypatch.setattr(service.runfiles, "runs_args", lambda *args: True)
    monkeypatch.setattr(
        service, "ident", lambda port, c, wait=2: {"pid": 4242, "mac": service.mac(rec["nonce"], c)}
    )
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


def test_start_waits_for_old_listener_before_spawn(ws, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from orch import procs

    now = [0.0]
    # procs gets its own fake time and socket: patching the shared modules let other threads move this clock
    fake_time = SimpleNamespace(**vars(time))
    fake_time.monotonic = lambda: now[0]
    fake_time.sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)
    monkeypatch.setattr(procs, "time", fake_time)
    probe = MagicMock(side_effect=[MagicMock(), MagicMock(), ConnectionRefusedError()])
    fake_socket = SimpleNamespace(**vars(socket))
    fake_socket.create_connection = probe
    monkeypatch.setattr(procs, "socket", fake_socket)

    def spawn(*args, **kwargs):
        assert probe.call_count == 3
        assert now[0] == pytest.approx(0.2)
        raise RuntimeError("reached spawn after port freed")

    monkeypatch.setattr(service.subprocess, "Popen", spawn)
    monkeypatch.setattr(service, "workspace_dashboards", lambda root: [])  # no ps through the fake Popen
    with pytest.raises(RuntimeError, match="reached spawn after port freed"):
        service.start(ws, port=8430)


def _free_low_port() -> int:
    """A free port below the system's own range (a port the system picked is not kept, see SYSTEM_PORTS)."""
    import random

    for p in random.sample(range(20000, 30000), 200):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
            except OSError:
                continue
            return p
    raise AssertionError("no free port in 20000-29999")


def test_start_prefers_the_last_port_then_falls_back(ws, monkeypatch):
    pref = _free_low_port()
    monkeypatch.setenv("ORCH_PREFERRED_PORT", str(pref))
    cur = service.start(ws)
    try:
        assert cur["port"] == pref  # sticky: the port it had last time
    finally:
        assert service.stop(ws) == "stopped"
    for _ in range(50):
        if not service.alive(cur["pid"]):
            break
        time.sleep(0.1)
    with socket.socket() as busy:  # taken by something else: any free port, no failure
        busy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        busy.bind(("127.0.0.1", pref))
        busy.listen()
        cur2 = service.start(ws)
        try:
            assert cur2["port"] != pref
        finally:
            assert service.stop(ws) == "stopped"


@pytest.mark.parametrize("by", ["start", "restart"])
def test_orch_6744_the_dashboard_comes_back_on_its_last_port(ws, monkeypatch, capsys, by):
    """A browser's sign-in belongs to the port, so `orch dashboard start` and `restart` (no ORCH_PREFERRED_PORT:
    only `orch start` sets it) must come back on the port of the last run, or the person is signed out."""
    monkeypatch.delenv("ORCH_PREFERRED_PORT", raising=False)
    port = _free_low_port()
    service.start(ws, port=port)  # e.g. a fallback port: 8420 was taken then
    try:
        if by == "start":
            assert service.stop(ws) == "stopped"
        assert main(["--dir", str(ws), by, "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["url"] == service.url(port)
    finally:
        service.stop(ws)


def test_orch_6744_a_last_port_now_used_by_other_computers_is_not_taken(ws, monkeypatch):
    from orch import services

    from orch_dashboard import remote

    services.remember_port(ws, "dashboard", 24185)
    assert service._last_port(ws) == 24185
    monkeypatch.setattr(remote, "saved_ports", lambda root: (None, 24185))
    assert service._last_port(ws) is None


def _no_agent(monkeypatch):
    from orch import adapters

    for k, v in list(os.environ.items()):
        if adapters.detect_env({k: v}):
            monkeypatch.delenv(k, raising=False)


def test_a_persons_start_restarts_a_dashboard_a_helper_started_on_its_port(ws, monkeypatch):
    """A dashboard started from a helper session is watch-only for its whole life (no sign-in). A helper's next
    start leaves it; the person's start replaces it (its old port when free), so their link works (report r-1119-1255)."""
    _no_agent(monkeypatch)
    monkeypatch.setenv("ORCH_AGENT", "claude")
    cur = service.start(ws, port=_free_port())
    try:
        assert json.loads((_rundir(ws) / "server.json").read_text())["watch_only"] is True
        assert service.start(ws) == cur  # a helper's start: unchanged (it would stay watch-only)
        monkeypatch.delenv("ORCH_AGENT")
        new = service.start(ws)
        assert new["pid"] != cur["pid"]  # its old port when free, else another (parallel tests share ports)
        assert json.loads((_rundir(ws) / "server.json").read_text())["watch_only"] is False
        assert service.start(ws) == new  # a person's dashboard is never restarted by a start
    finally:
        assert service.stop(ws) in ("stopped", "not running")


def _gone(pid):
    for _ in range(50):
        if not service.alive(pid):
            return
        time.sleep(0.1)


def test_start_port_is_kept_across_restarts_and_moves_a_running_one(ws, capsys):
    """ORCH-2744: `orch dashboard start --port <n>` saves [dashboard] port; every later start uses it, a
    running dashboard on another port is started again on it, and `--port auto` forgets it."""
    first = service.start(ws, port=_free_port())
    kept = _free_port()
    try:
        assert main(["--dir", str(ws), "start", "--port", str(kept), "--json"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["kept_port"] == kept and out["url"] == service.url(kept) and out["pid"] != first["pid"]
        assert "port = " + str(kept) in (ws / ".orch" / "config.toml").read_text()
        assert service.kept_port(ws) == kept
        assert service.stop(ws) == "stopped"
        _gone(out["pid"])
        again = service.start(ws)  # a plain start (orch start) uses the kept port
        assert again["port"] == kept
        assert main(["--dir", str(ws), "status"]) == 0
        assert "kept for this workspace" in capsys.readouterr().out
    finally:
        service.stop(ws)
    assert main(["--dir", str(ws), "start", "--port", "auto", "--json"]) == 0
    try:
        assert "kept_port" not in json.loads(capsys.readouterr().out) and service.kept_port(ws) is None
    finally:
        service.stop(ws)


def _stuck_copy(ws, port: int) -> subprocess.Popen:
    """What a server that was ended at a bad moment can leave on Linux: a copy with the same command line and the
    same listening socket that has every signal blocked (ORCH-6496). Only SIGKILL ends it."""
    code = (
        "import signal, socket, time\n"
        "signal.pthread_sigmask(signal.SIG_BLOCK, signal.valid_signals())\n"
        f"s = socket.socket(); s.bind(('127.0.0.1', {port})); s.listen()\n"
        "print('ready', flush=True); time.sleep(120)\n"
    )
    args = ["-m", "orch_dashboard", "--dir", str(ws.resolve()), "serve"]
    p = subprocess.Popen([sys.executable, "-c", code, *args], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline() == "ready\n"
    return p


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("by", ["stop", "start"])
def test_a_stuck_copy_that_ignores_the_stop_signal_gives_its_port_back(ws, monkeypatch, by):
    """'Port 56869 is held by an old dashboard of this workspace', and a restart did not help either."""
    from orch import procs

    monkeypatch.setattr(service, "EXIT_WAIT", 0.5)
    free = procs.wait_port_free
    monkeypatch.setattr(procs, "wait_port_free", lambda port, timeout=5.0: free(port, 0.5))
    port = _free_port()
    p = _stuck_copy(ws, port)
    try:
        if by == "stop":
            assert service.stop(ws) == "stopped"
        else:
            assert service.start(ws, port=port)["port"] == port
        assert p.wait(timeout=5) == -9
    finally:
        p.kill()
        p.wait()
        p.stdout.close()
        service.stop(ws)


def test_a_process_that_took_the_number_of_a_stopped_one_is_never_killed(ws, monkeypatch, kills):
    monkeypatch.setattr(service, "EXIT_WAIT", 0.0)
    monkeypatch.setattr(service, "workspace_dashboards", lambda root: [4242])
    monkeypatch.setattr(service, "_gone", lambda *a: False)  # still there when the wait is over ...
    monkeypatch.setattr(service.runfiles, "proc_start", lambda pid: "then")
    ours = iter([True, False])  # ... but by then it is another program
    monkeypatch.setattr(service, "_dashboard_of", lambda root, pid: next(ours))
    service.end_others(ws)
    assert [sig for pid, sig in kills if pid == 4242] in ([15], [])  # [] on Windows: no POSIX signal there


@pytest.mark.skipif(os.name == "nt", reason="POSIX")
def test_the_server_starts_programs_in_one_way_only(ws):
    """On Linux Python has two ways (posix_spawn and vfork). Used side by side in a server that is ended just
    then, they left a stuck copy that kept the port (ORCH-6496)."""
    code = (
        "import subprocess, sys\n"
        "from orch_dashboard import cli\n"
        "ways = []\n"
        "sys.addaudithook(lambda ev, a: ways.append(ev) if ev == 'os.posix_spawn' else None)\n"
        "def make_server(*a, **k):\n"
        "    subprocess.run([sys.executable, '-c', ''], check=True)\n"
        "    print('ways', ways)\n"
        "    raise SystemExit(0)\n"
        "cli.make_server = make_server\n"
        "cli.main(sys.argv[1:])\n"
    )
    cmd = [sys.executable, "-c", code, "--dir", str(ws), "serve", "--port", str(_free_port())]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    assert r.stdout.strip() == "ways []", r.stdout + r.stderr


def test_a_kept_port_that_is_taken_is_an_error_not_another_port(ws, monkeypatch, capsys):
    from orch import procs

    monkeypatch.setattr(procs, "wait_port_free", lambda port, timeout=5.0: False)
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        assert main(["--dir", str(ws), "start", "--port", str(taken)]) == 2
        err = capsys.readouterr().err
        assert f"Port {taken} is taken by another program" in err and "--port <number>" in err
    # kept: the next start tries it again
    assert service.running(ws) is None and service.kept_port(ws) == taken


@pytest.mark.parametrize("bad", ["80", "70000", "x"])
def test_a_bad_port_is_refused_and_not_saved(ws, capsys, bad):
    assert main(["--dir", str(ws), "start", "--port", bad]) == 2
    assert "is not a port between 1024 and 65535" in capsys.readouterr().err
    assert service.kept_port(ws) is None


def test_the_kept_port_cannot_be_the_one_other_computers_use(ws, capsys, monkeypatch):
    from orch import config

    from orch_dashboard import remote

    # an old all-addresses setting on a computer with no private network address (CI): still its port
    monkeypatch.setattr(remote, "_interface_addresses", list)
    config.set_key(ws, "dashboard", "listen", "0.0.0.0")
    config.set_key(ws, "dashboard", "listen_port", 8791)
    assert main(["--dir", str(ws), "start", "--port", "8791"]) == 2
    assert "other computers use" in capsys.readouterr().err and service.kept_port(ws) is None


def test_a_port_the_system_picked_is_not_kept(monkeypatch):
    """A last port from before the folder's own fallback ports (e.g. 64381, picked by the system) would stay
    for good; the next start goes back to 8420 and the folder's own ports instead (ORCH-2744)."""
    monkeypatch.setenv("ORCH_PREFERRED_PORT", "64381")
    assert service._preferred_port() is None
    monkeypatch.setenv("ORCH_PREFERRED_PORT", "24185")
    assert service._preferred_port() == 24185


def test_a_broken_settings_file_is_a_plain_refusal(ws, capsys):
    (ws / ".orch" / "config.toml").write_text("[dashboard]\nport = \n")
    assert main(["--dir", str(ws), "start"]) == 2
    assert "not valid TOML" in capsys.readouterr().err and service.running(ws) is None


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


def test_orch_3703_ident_never_goes_through_an_http_proxy(monkeypatch):
    """A company proxy in HTTP_PROXY (no NO_PROXY for 127.0.0.1) never sees the dashboard's own check."""
    srv = _echo_server(lambda path: {"pid": 4242, "mac": "m"})
    try:
        for k in ("HTTP_PROXY", "http_proxy"):
            monkeypatch.setenv(k, "http://127.0.0.1:9")  # nothing answers there
        for k in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(k, raising=False)
        assert service.ident(srv.server_address[1], "ab" * 16) == {"pid": 4242, "mac": "m"}
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.skipif(
    os.name == "nt", reason="stops by signal on POSIX; never a made-up pid on a Windows runner"
)
def test_orch_3703_a_slow_answer_keeps_the_record_and_never_signals(ws, kills, monkeypatch):
    rec = {"pid": 4242, "port": 8430, "nonce": "a" * 32, "started": "original"}
    service.runfiles.write_json(service._dir(ws) / "server.json", rec)
    monkeypatch.setattr(service.runfiles, "proc_start", lambda pid: "original")
    monkeypatch.setattr(service, "alive", lambda pid: True)
    monkeypatch.setattr(service.runfiles, "command", lambda pid: "ignored")
    monkeypatch.setattr(service.runfiles, "runs_args", lambda *args: True)
    monkeypatch.setattr(service, "ident", lambda port, c, wait=2: None)  # busy: no answer within 2 s
    monkeypatch.setattr(service, "ANSWER_WAIT", 0.3)
    monkeypatch.setattr(
        service, "listeners", lambda port: []
    )  # stop's stale-port sweep sees nobody (ORCH-3781)
    monkeypatch.setattr(
        service, "workspace_dashboards", lambda root: []
    )  # ... nor the pile-up sweep (ORCH-3967)
    assert service.running(ws) is None  # not proven: no sign-in link goes there
    assert (service._dir(ws) / "server.json").exists()  # but the record stays
    # still ours: start and status see it, so no second dashboard is started
    assert service.running(ws, slow_ok=True) == {"pid": 4242, "port": 8430, "slow": True}
    assert service.start(ws) == {"pid": 4242, "port": 8430}
    assert service.running(ws, patient=True) is None
    assert service.stop(ws) == "not verified" and kills == []  # never signalled without the proof
    assert (service._dir(ws) / "server.json").exists()  # a later stop can still find it
    # once it answers with the proof, it stops
    monkeypatch.setattr(
        service, "ident", lambda port, c, wait=2: {"pid": 4242, "mac": service.mac(rec["nonce"], c)}
    )
    assert service.stop(ws) == "stopped" and kills == [(4242, 15)]


def test_orch_3703_a_wrong_answer_still_drops_the_record(ws, kills, monkeypatch):
    rec = {"pid": 4242, "port": 8430, "nonce": "a" * 32, "started": "original"}
    service.runfiles.write_json(service._dir(ws) / "server.json", rec)
    monkeypatch.setattr(service.runfiles, "proc_start", lambda pid: "original")
    monkeypatch.setattr(service, "alive", lambda pid: True)
    monkeypatch.setattr(service.runfiles, "command", lambda pid: "ignored")
    monkeypatch.setattr(service.runfiles, "runs_args", lambda *args: True)
    monkeypatch.setattr(service, "ident", lambda port, c, wait=2: {"pid": 4242, "mac": "0" * 64})
    assert service.running(ws) is None
    assert not (service._dir(ws) / "server.json").exists()


# ORCH-3781: an old dashboard of this workspace that holds its port without a valid record is ended by stop and
# restart; anything else on the port is never signalled.


def _wait_dead(pid: int, secs: float = 10.0) -> bool:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if not service.alive(pid):
            return True
        time.sleep(0.1)
    return False


needs_lsof = pytest.mark.skipif(
    os.name == "nt" or service.listeners(1) is None, reason="POSIX with lsof only"
)


@needs_lsof
def test_stop_ends_an_old_dashboard_whose_record_was_lost(ws):
    cur = service.start(ws, port=_free_port())
    (_rundir(ws) / "server.json").unlink()  # an older version's record, or one rewritten: orch lost track
    try:
        assert service.running(ws) is None
        assert service.stale_holder(ws, cur["port"]) == [cur["pid"]]
        assert service.end_stale(ws, cur["port"]) == [cur["pid"]]
        assert _wait_dead(cur["pid"])
    finally:
        if service.alive(cur["pid"]) and service._dashboard_of(ws, cur["pid"]):
            os.kill(cur["pid"], 15)


@needs_lsof
def test_stop_ends_old_dashboard_on_the_kept_port_and_restart_starts_again(ws, monkeypatch, capsys):
    port = _free_port()
    old = service.start(ws, port=port)
    (_rundir(ws) / "server.json").unlink()
    monkeypatch.setattr(service, "kept_port", lambda root: port)
    new = None
    try:
        assert main(["--dir", str(ws), "restart", "--json"]) == 0
        new = json.loads(capsys.readouterr().out)
        assert new["running"] and new["url"] == service.url(port) and new["pid"] != old["pid"]
        assert _wait_dead(old["pid"])
    finally:
        for pid in (old["pid"], (new or {}).get("pid")):
            if pid and service.alive(pid) and service._dashboard_of(ws, pid):
                os.kill(pid, 15)


@needs_lsof
def test_a_foreign_program_on_the_port_is_never_signalled(ws, tmp_path, kills):
    import subprocess
    import sys

    port = _free_port()
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import socket,time;s=socket.socket();s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);"
                f"s.bind(('127.0.0.1',{port}));s.listen();time.sleep(60)"
            ),
        ]
    )
    try:
        for _ in range(50):
            if service.listeners(port):
                break
            time.sleep(0.1)
        assert service.listeners(port) == [child.pid]
        assert service.stale_holder(ws, port) is None
        assert service.end_stale(ws, port) == []
        assert kills == [] and child.poll() is None
    finally:
        child.kill()
        child.wait()


def test_unknown_listeners_end_nothing(ws, monkeypatch, kills):
    monkeypatch.setattr(service, "listeners", lambda port: None)
    assert service.stale_holder(ws, 8420) is None
    assert service.end_stale(ws, 8420) == [] and kills == []


def test_one_foreign_pid_among_ours_ends_nothing(ws, monkeypatch, kills):
    monkeypatch.setattr(service, "listeners", lambda port: [4242, 4343])
    monkeypatch.setattr(service, "_dashboard_of", lambda root, pid: pid == 4242)
    assert service.stale_holder(ws, 8420) is None
    assert service.end_stale(ws, 8420) == [] and kills == []


def test_a_reused_pid_is_not_signalled(ws, monkeypatch, kills):
    born = iter(["first", "reused"])
    monkeypatch.setattr(service, "listeners", lambda port: [4242])
    monkeypatch.setattr(service, "_dashboard_of", lambda root, pid: True)
    monkeypatch.setattr(service.runfiles, "proc_start", lambda pid: next(born))
    monkeypatch.setattr(service, "_stale_ports", lambda root, hint: [8420])
    assert service.end_stale(ws) == [] and kills == []


def test_start_names_an_old_dashboard_on_its_kept_port(ws, monkeypatch):
    import orch.procs

    monkeypatch.setattr(service, "running", lambda root, **k: None)
    monkeypatch.setattr(orch.procs, "wait_port_free", lambda port, timeout=5.0: False)
    monkeypatch.setattr(service, "stale_holder", lambda root, port: [4242])
    with pytest.raises(RuntimeError, match="old dashboard of this workspace.*orch dashboard restart"):
        service.start(ws, port=8800)


def test_restart_by_a_helper_is_refused_while_helpers_work(ws, monkeypatch, capsys):
    from orch import service_guard
    from orch.errors import Refused

    def refuse(root, by=None):
        raise Refused("A helper shell cannot change services here while helpers or remote sign-in are active")

    monkeypatch.setattr(service_guard, "require_change", refuse)
    stopped = []
    monkeypatch.setattr(service, "stop", lambda root: stopped.append(root))
    assert main(["--dir", str(ws), "restart"]) == 2
    assert "Refused" in capsys.readouterr().err and stopped == []


# ORCH-3967: after updates old dashboards of a workspace kept running beside the new one (45 on one machine), the
# oldest holding 8420 and the remote port. Any start or stop now ends every one of them, whatever port it holds.


@pytest.mark.skipif(os.name == "nt", reason="POSIX (ps)")
def test_orch_3967_stop_ends_an_old_dashboard_whose_record_was_lost(ws):
    cur = service.start(ws, port=_free_port())
    (_rundir(ws) / "server.json").unlink()  # an older version's record, or one rewritten: orch lost track
    try:
        assert service.running(ws) is None
        assert cur["pid"] in service.workspace_dashboards(ws)
        assert service.stop(ws) == "stopped"  # no record, a port that is not kept nor default: ended anyway
        assert _wait_dead(cur["pid"])
    finally:
        if service.alive(cur["pid"]) and service._dashboard_of(ws, cur["pid"]):
            os.kill(cur["pid"], 15)


@pytest.mark.skipif(os.name == "nt", reason="POSIX (ps)")
def test_orch_3967_a_start_ends_the_old_one_and_takes_its_port(ws, monkeypatch):
    port = _free_port()
    old = service.start(ws, port=port)
    (_rundir(ws) / "server.json").unlink()
    monkeypatch.setattr(service, "DEFAULT_PORT", port)  # the old one holds the port a start tries first
    new = None
    try:
        new = service.start(ws)
        assert new["pid"] != old["pid"] and new["port"] == port  # not a fallback port beside the old one
        assert _wait_dead(old["pid"])
        assert service.workspace_dashboards(ws) == [new["pid"]]
    finally:
        for pid in (old["pid"], (new or {}).get("pid")):
            if pid and service.alive(pid) and service._dashboard_of(ws, pid):
                os.kill(pid, 15)


def _ps(monkeypatch, lines):
    class R:
        returncode = 0
        stdout = "\n".join(lines) + "\n"

    monkeypatch.setattr(service, "_run", lambda *a, **k: R())


@pytest.mark.skipif(os.name == "nt", reason="POSIX (ps)")
def test_orch_3967_only_this_users_dashboards_of_this_folder_are_found(ws, monkeypatch):
    me = os.getuid()
    d = str(ws.resolve())
    _ps(
        monkeypatch,
        [
            f"  101 {me} /py -P -m orch_dashboard --dir {d} serve --port 8420",
            f"  102 {me} /py -P -m orch_dashboard --dir {d} serve --ready-file /x --port 8420 --auto-port",
            f"  103 {me + 1} /py -P -m orch_dashboard --dir {d} serve --port 8420",  # another user
            f"  104 {me} /py -P -m orch_dashboard --dir {d}2 serve --port 8421",  # another folder
            f"  105 {me} /py -P -m orch_files --dir {d} serve --port 8422",  # another add-on
            "garbage",
        ],
    )
    assert service.workspace_dashboards(ws) == [101, 102]


def test_orch_3967_end_others_keeps_the_recorded_one_and_never_signals_a_reused_pid(ws, monkeypatch, kills):
    monkeypatch.setattr(service, "workspace_dashboards", lambda root: [4242, 4343, 4444, os.getpid()])
    born = {4242: iter(["a", "a"]), 4343: iter(["b", "reused"])}
    monkeypatch.setattr(service.runfiles, "proc_start", lambda pid: next(born[pid], None))
    monkeypatch.setattr(service, "_dashboard_of", lambda root, pid: True)
    monkeypatch.setattr(service, "_gone", lambda *a: True)
    assert service.end_others(ws, keep=4444) == [4242]
    assert [p for p, _ in kills] == [4242]


def test_orch_3967_end_others_finds_nothing_on_windows(ws, monkeypatch, kills):
    monkeypatch.setattr(service.os, "name", "nt")
    assert service.workspace_dashboards(ws) is None
    assert service.end_others(ws) == [] and kills == []


def _record(ws, pid, started):
    _rundir(ws).mkdir(parents=True, exist_ok=True)
    rec = {"pid": pid, "port": 8420, "nonce": "0" * 32, "started": started}
    (_rundir(ws) / "server.json").write_text(json.dumps(rec))


def test_orch_3967_superseded_only_by_another_live_dashboard_of_this_folder(ws, monkeypatch):
    monkeypatch.setattr(service.runfiles, "proc_start", lambda pid: "t0")
    monkeypatch.setattr(service, "alive", lambda pid: True)
    monkeypatch.setattr(service, "_dashboard_of", lambda root, pid: pid == 4242)
    assert service.superseded(ws, me=777) is False  # no record: never guess
    _record(ws, 777, "t0")
    assert service.superseded(ws, me=777) is False  # the record is this one
    _record(ws, 4242, "t0")
    assert service.superseded(ws, me=777) is True
    _record(ws, 4242, "earlier")  # the recorded process is gone, its pid reused
    assert service.superseded(ws, me=777) is False
    _record(ws, 4343, "t0")  # not a dashboard of this folder
    assert service.superseded(ws, me=777) is False


def test_orch_3967_a_superseded_background_dashboard_shuts_down(ws, monkeypatch):
    import threading

    down = threading.Event()
    srv = type("S", (), {"shutdown": lambda self: down.set()})()
    monkeypatch.delenv("ORCH_DASHBOARD_NONCE", raising=False)
    assert service.watch_superseded(ws, srv, every=0.01, grace=0) is None  # run by a person: left alone
    monkeypatch.setenv("ORCH_DASHBOARD_NONCE", "ab" * 16)
    looks = iter([False, False, True])
    monkeypatch.setattr(service, "superseded", lambda root: next(looks, True))
    exits = []
    monkeypatch.setattr(service.os, "_exit", lambda code: exits.append(code))
    monkeypatch.setattr(service, "EXIT_AFTER", 0.01)
    t = service.watch_superseded(ws, srv, every=0.01, grace=0)
    assert down.wait(5) and (t.join(5) or not t.is_alive())
    for _ in range(100):
        if exits:
            break
        time.sleep(0.01)
    assert exits == [0]  # ends for sure, even when a thread that is not a daemon is left


def test_orch_5507_a_background_dashboard_ends_when_its_folder_was_moved(ws, monkeypatch):
    import threading

    down = threading.Event()
    srv = type("S", (), {"shutdown": lambda self: down.set()})()
    monkeypatch.setenv("ORCH_DASHBOARD_NONCE", "ab" * 16)
    monkeypatch.setattr(service.os, "_exit", lambda code: None)
    monkeypatch.setattr(service, "EXIT_AFTER", 0.01)
    t = service.watch_superseded(ws, srv, every=0.01, grace=0)
    assert not down.wait(0.3)  # the folder is there: it goes on
    ws.rename(ws.with_name("moved"))
    assert down.wait(5) and (t.join(5) or not t.is_alive())
    assert not ws.exists()  # nothing comes back at the old place


def test_orch_5507_one_missed_look_never_ends_the_dashboard(ws, monkeypatch):
    import threading

    down = threading.Event()
    srv = type("S", (), {"shutdown": lambda self: down.set()})()
    monkeypatch.setenv("ORCH_DASHBOARD_NONCE", "ab" * 16)
    looks = iter([True, False] * 5)
    monkeypatch.setattr(service, "folder_gone", lambda root: next(looks, False))
    service.watch_superseded(ws, srv, every=0.01, grace=0)
    assert not down.wait(0.4)


@pytest.mark.skipif(os.name == "nt", reason="POSIX (ps)")
def test_orch_3967_a_dashboard_a_start_still_waits_for_is_never_ended(ws, monkeypatch):
    me = os.getuid()
    d = str(ws.resolve())
    run = _rundir(ws)
    run.mkdir(parents=True)
    (run / "ready-abc.json").write_text("")  # a start at this moment waits for it
    _ps(
        monkeypatch,
        [
            f"  101 {me} /py -P -m orch_dashboard --dir {d} serve --ready-file {run / 'ready-abc.json'} --port 1",
            f"  102 {me} /py -P -m orch_dashboard --dir {d} serve --ready-file {run / 'ready-old.json'} --port 2",
        ],
    )
    assert service.workspace_dashboards(ws) == [102]  # its start is over (ready file gone): an old one


@pytest.mark.skipif(os.name == "nt", reason="POSIX (ps)")
def test_a_second_start_leaves_a_dashboard_that_is_still_booting_alone(ws, monkeypatch):
    """Two starts at once: the first one's server has not written its ready file yet, and the second one ended it
    ("The dashboard did not start"). The start now makes the file before the process."""
    seen, asked, real, starting = [], [], subprocess.Popen, service._starting
    monkeypatch.setattr(service, "_starting", lambda cmd, root: asked.append(cmd) or starting(cmd, root))

    def spawn(*args, **kwargs):
        proc = real(*args, **kwargs)
        if "orch_dashboard" not in args[0]:  # the ps of a look goes through Popen too
            return proc
        end = time.monotonic() + 10
        while not asked and time.monotonic() < end:  # until ps shows the new process
            seen[:] = [service.workspace_dashboards(ws)]  # what another start would end right now
        return proc

    monkeypatch.setattr(service.subprocess, "Popen", spawn)
    cur = service.start(ws, port=_free_port())
    try:
        assert asked and seen == [[]]
        assert service.workspace_dashboards(ws) == [cur["pid"]]  # its start is over: an ordinary one again
        assert not list(_rundir(ws).glob("ready-*"))
    finally:
        assert service.stop(ws) == "stopped"


def test_a_booting_dashboard_is_known_in_a_folder_with_spaces(tmp_path):
    ws = tmp_path / "Meine Übersicht 2026"
    run = _rundir(ws)
    run.mkdir(parents=True)
    ready = service._dir(ws) / "ready-0123456789ab.json"
    ready.write_text("")
    cmd = f"/py -P -m orch_dashboard --dir {ws} serve --ready-file {ready} --port 8420 --auto-port"
    assert service._starting(cmd, ws)
    old = time.time() - service.START_WAIT - 5
    os.utime(ready, (old, old))
    assert not service._starting(cmd, ws)  # left behind by a start that was killed: no protection for ever
    ready.unlink()
    assert not service._starting(cmd, ws)


def test_a_start_that_cannot_spawn_leaves_no_ready_file(ws, monkeypatch):
    monkeypatch.setattr(service, "workspace_dashboards", lambda root: [])

    def refuse(*args, **kwargs):
        raise OSError("no more processes")

    monkeypatch.setattr(service.subprocess, "Popen", refuse)
    with pytest.raises(OSError, match="no more processes"):
        service.start(ws, port=_free_port())
    assert not list(_rundir(ws).glob("ready-*"))


def test_stop_of_a_crashed_dashboard_says_it_was_not_running(ws, kills, capsys):
    """ORCH-5249: the recorded process is gone (crash, restart of the computer); stop said that a file names
    a process that is not this dashboard."""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    rec = {"pid": p.pid, "port": _free_port(), "nonce": "a" * 32, "started": "gone"}
    service.runfiles.write_json(service._dir(ws) / "server.json", rec)
    assert main(["--dir", str(ws), "stop"]) == 0
    assert "was not running" in capsys.readouterr().out
    assert kills == [] and not (service._dir(ws) / "server.json").exists()
