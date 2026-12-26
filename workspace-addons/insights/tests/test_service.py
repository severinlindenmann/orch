"""The background Insights page: start, status and stop, and that nothing read from .orch/run is trusted alone."""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from orch_insights import cli, service

CORE_SRC = Path(__file__).resolve().parents[3] / "workspace" / "src"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def spaced(tmp_path, monkeypatch):
    """A workspace in a folder with spaces and umlauts; the started child finds the core like this test does."""
    root = tmp_path / "Mein Ördner mit Leerzeichen" / "Kundenprojekt Zürich"
    (root / ".orch").mkdir(parents=True)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(CORE_SRC), os.environ.get("PYTHONPATH", "")]))
    monkeypatch.delenv("ORCH_PREFERRED_PORT", raising=False)
    return root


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


def _rundir(root):
    return root / ".orch" / "run" / "insights"


def _gone(pid):
    """stop() only sends the signal: wait until the server has ended, else the leftover-program guard finds it."""
    for _ in range(100):
        if hasattr(os, "WNOHANG"):  # a child of this test process lingers as a zombie that still "is alive"
            try:
                os.waitpid(pid, os.WNOHANG)
            except OSError:
                pass
        if not service.alive(pid):
            return True
        time.sleep(0.1)
    return False


def test_start_status_stop_in_a_folder_with_spaces_and_umlauts(spaced, capsys):
    cur = service.start(spaced, port=_free_port())
    try:
        assert service.start(spaced) == cur  # the running one is verified, no second one
        assert service.running(spaced) == cur
        with urllib.request.urlopen(service.url(cur["port"]) + "/", timeout=5) as r:
            assert r.status == 200
        assert cli.main(["--dir", str(spaced), "status"]) == 0
        assert capsys.readouterr().out.strip() == f"Insights: {service.url(cur['port'])}"
        assert not list(_rundir(spaced).glob("ready-*"))
    finally:
        assert service.stop(spaced) == "stopped"
    assert _gone(cur["pid"])
    assert not (_rundir(spaced) / "server.json").exists()
    assert cli.main(["--dir", str(spaced), "status"]) == 1
    assert capsys.readouterr().out.strip() == "Insights is not running."
    assert cli.main(["--dir", str(spaced), "stop"]) == 0
    assert capsys.readouterr().out.strip() == "Insights: not running."


def test_start_refuses_a_port_that_answers_with_another_nonce(spaced, monkeypatch):
    monkeypatch.setattr(service, "ident", lambda port, c: {"mac": "0" * 64, "pid": 4242})
    monkeypatch.setattr(service, "ANSWER_WAIT", 0.5)
    # no fixed port: another test worker can take a just-freed port before the child binds it, and a child with a
    # fixed port then exits ("did not start"); the auto-port start falls back to any free port (ORCH-3510)
    monkeypatch.setattr(service, "DEFAULT_PORT", _free_port())
    with pytest.raises(RuntimeError, match="Something else answers"):
        service.start(spaced)
    monkeypatch.undo()
    assert service.running(spaced) is None
    assert not list(_rundir(spaced).glob("ready-*")) and not (_rundir(spaced) / "server.json").exists()


@pytest.mark.skipif(not shutil.which("false"), reason="needs a program that exits at once")
def test_a_child_that_exits_at_once_points_to_the_log(spaced, monkeypatch):
    monkeypatch.setattr(sys, "executable", shutil.which("false"))
    with pytest.raises(RuntimeError, match=r"did not start\. See \.orch/run/insights/server\.log"):
        service.start(spaced, port=_free_port())
    assert (_rundir(spaced) / "server.log").is_file()
    assert not list(_rundir(spaced).glob("ready-*")) and not (_rundir(spaced) / "server.json").exists()


def test_a_busy_chosen_port_is_refused_with_a_next_step(spaced, monkeypatch):
    import orch.procs

    monkeypatch.setattr(orch.procs, "wait_port_free", lambda port, timeout=5.0: False)
    with pytest.raises(RuntimeError, match="Something else answers on port 8999; try again in a moment"):
        service.start(spaced, port=8999)
    assert not (_rundir(spaced) / "server.log").exists()  # nothing was started


@pytest.mark.parametrize(
    "value, port",
    [("8500", 8500), ("1024", 1024), ("80", None), ("65536", None), ("", None), ("abc", None), ("²", None),
     ("８５００", None), ("-1", None)],
)  # fmt: skip
def test_preferred_port_takes_only_a_plain_valid_number(monkeypatch, value, port):
    monkeypatch.setenv("ORCH_PREFERRED_PORT", value)
    assert service._preferred_port() == port


GOOD = {"pid": 4242, "port": 8431, "nonce": "a" * 32, "started": "x"}


@pytest.mark.parametrize(
    "record",
    [
        "not json",
        "[]",
        json.dumps({**GOOD, "pid": 1}),
        json.dumps({**GOOD, "pid": True}),
        json.dumps({**GOOD, "port": 0}),
        json.dumps({**GOOD, "port": "8431"}),
        json.dumps({**GOOD, "port": 70000}),
        json.dumps({**GOOD, "nonce": "A" * 32}),
        json.dumps({**GOOD, "nonce": "a" * 31}),
        json.dumps({**GOOD, "started": None}),
    ],
)
def test_a_broken_run_record_counts_as_not_running(ws, kills, capsys, record):
    _rundir(ws).mkdir(parents=True)
    (_rundir(ws) / "server.json").write_text(record)
    assert cli.main(["--dir", str(ws), "stop", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"stopped": False, "note": "not running"}
    assert service.running(ws) is None
    assert not (_rundir(ws) / "server.json").exists()  # dropped, rewritten on the next start
    assert kills == []


@pytest.mark.parametrize("who", ["self", "parent"])
def test_a_committed_record_naming_a_live_process_is_never_signalled(ws, kills, capsys, who):
    pid = {"self": os.getpid(), "parent": os.getppid()}[who]
    rec = {**GOOD, "pid": pid, "port": _free_port(), "started": service.runfiles.proc_start(pid) or "x"}
    _rundir(ws).mkdir(parents=True)
    (_rundir(ws) / "server.json").write_text(json.dumps(rec))
    assert cli.main(["--dir", str(ws), "stop", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"stopped": False, "note": "not verified"}
    assert kills == [] and not (_rundir(ws) / "server.json").exists()


@pytest.mark.skipif(os.name == "nt", reason="the command line check is POSIX only")
def test_identity_needs_this_folder_on_the_command_line(ws, monkeypatch):
    """A server for another workspace whose path starts the same (".../workspace2") is not ours."""
    pid = os.getpid()
    monkeypatch.setattr(service.runfiles, "proc_start", lambda p: "t")
    monkeypatch.setattr(service, "ident", lambda port, c: {"pid": pid, "mac": service.mac("a" * 32, c)})
    other = f"python -P -m orch_insights --dir {ws.resolve()}2 serve --port 1"
    monkeypatch.setattr(service.runfiles, "command", lambda p: other)
    assert not service._is_ours(ws, pid, 8431, "a" * 32, "t")
    monkeypatch.setattr(
        service.runfiles, "command", lambda p: other.replace(f"{ws.resolve()}2", str(ws.resolve()))
    )
    assert service._is_ours(ws, pid, 8431, "a" * 32, "t")
    assert not service._is_ours(ws, pid, 8431, "b" * 32, "t")  # a wrong nonce
    assert not service._is_ours(ws, pid, 8431, "a" * 32, "other start")  # a reused pid


def test_ident_is_none_when_nothing_answers():
    assert service.ident(_free_port(), "ab" * 16) is None


@pytest.mark.skipif(os.name == "nt", reason="holds the server with SIGSTOP")
def test_a_server_that_hangs_keeps_its_record_and_can_still_be_stopped(tmp_path, monkeypatch):
    """ORCH-4802 (core-9): the record was dropped, the next start made a second server and orch stop ended
    only that one."""
    import contextlib
    import signal

    root = tmp_path / "ws"
    (root / ".orch").mkdir(parents=True)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(Path(__file__).resolve().parents[3] / "workspace" / "src"),
                                                      os.environ.get("PYTHONPATH", "")]))  # fmt: skip
    cur = service.start(root)
    try:
        monkeypatch.setattr(service, "ANSWER_WAIT", 0.5)
        os.kill(cur["pid"], signal.SIGSTOP)
        try:
            assert service.running(root) is None
            with pytest.raises(RuntimeError, match="busy"):
                service.start(root)
            assert service.stop(root) == "stopped"  # hung for good: still ours by pid, start and command
            assert service._record(root) is None
        finally:
            with contextlib.suppress(OSError):
                os.kill(cur["pid"], signal.SIGCONT)
    finally:
        service.stop(root)
    assert _gone(cur["pid"])


def test_two_starts_at_once_make_one_server(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    root = tmp_path / "ws"
    (root / ".orch").mkdir(parents=True)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(Path(__file__).resolve().parents[3] / "workspace" / "src"),
                                                      os.environ.get("PYTHONPATH", "")]))  # fmt: skip
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: service.start(root), range(2))
    try:
        assert a == b
    finally:
        assert service.stop(root) == "stopped"
    assert _gone(a["pid"])


def test_ident_never_goes_through_an_http_proxy(monkeypatch):
    """A company proxy in HTTP_PROXY (no NO_PROXY for 127.0.0.1) never sees the page's own check."""
    import threading
    import urllib.request
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"pid": 4242, "mac": "m"}')

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(urllib.request, "_opener", None)  # urlopen keeps the proxy of its first call
        for k in ("HTTP_PROXY", "http_proxy"):
            monkeypatch.setenv(k, "http://127.0.0.1:9")  # nothing answers there
        for k in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(k, raising=False)
        assert service.ident(srv.server_address[1], "ab" * 16) == {"pid": 4242, "mac": "m"}
    finally:
        srv.shutdown()
        srv.server_close()


def test_stop_works_on_a_full_disk(tmp_path, monkeypatch):
    """ORCH-5551: its lock file could not be written, so `orch stop` left this page running."""
    import errno

    from orch_insights import service

    def full(root):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(service, "_one_at_a_time", full)
    monkeypatch.setattr(service, "_stop", lambda root: "stopped")
    assert service.stop(tmp_path) == "stopped"


def test_stop_of_a_crashed_page_says_it_was_not_running(spaced, kills, capsys):
    """ORCH-5249: the recorded process is gone (crash, restart of the computer); stop said 'not verified'."""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    rec = {"pid": p.pid, "port": _free_port(), "nonce": "a" * 32, "started": "gone"}
    service.runfiles.write_json(service._dir(spaced) / "server.json", rec)
    assert cli.main(["--dir", str(spaced), "stop"]) == 0
    assert capsys.readouterr().out.strip() == "Insights: not running."
    assert kills == [] and not (_rundir(spaced) / "server.json").exists()


def test_status_of_a_busy_server_says_busy_not_stopped(tmp_path, capsys, monkeypatch):
    """Our own process is alive but does not answer (ORCH-5413): status must agree with start."""
    (tmp_path / ".orch").mkdir(exist_ok=True)
    rec = {"pid": os.getpid(), "port": 8999, "nonce": "ab" * 16, "started": "x"}
    monkeypatch.setattr(service, "_record", lambda root: rec)
    monkeypatch.setattr(service, "_check", lambda *a: service.SLOW)
    monkeypatch.setattr(service, "ANSWER_WAIT", 0.0)
    assert cli.main(["--dir", str(tmp_path), "status"]) == 0
    out = capsys.readouterr().out
    assert "Insights is busy and does not answer" in out and "not running" not in out
    assert cli.main(["--dir", str(tmp_path), "status", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["running"] is True and data["busy"] is True and data["url"] == service.url(8999)
    assert service.running(tmp_path) is None  # still never handed out as proven
