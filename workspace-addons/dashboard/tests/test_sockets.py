"""A socket for other computers that did not open is said by start, restart, remote status and doctor (ORCH-4446)."""

import errno
import json
import os
import socket
import subprocess
import sys
import time

import pytest

pytest.importorskip("orch")
from orch import services

from orch_dashboard import cli, remote, service, sockets


@pytest.fixture
def held():
    """A port of this computer another process listens on: (port, pid)."""
    code = (
        "import socket,sys;s=socket.socket();s.bind(('127.0.0.1',0));s.listen();"
        "print(s.getsockname()[1],flush=True);sys.stdin.read()"
    )
    p = subprocess.Popen(
        [sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        yield int(p.stdout.readline()), p.pid
    finally:
        p.stdin.close()
        p.wait(10)


@pytest.fixture
def root(tmp_path):
    (tmp_path / ".orch" / "tickets").mkdir(parents=True)
    return tmp_path


def _busy(port):
    return OSError(errno.EADDRINUSE, "Address already in use")


def test_a_held_port_names_the_address_the_port_and_the_program(held):
    port, pid = held
    if not sockets._listeners(port, time.monotonic() + 4):
        pytest.skip("no lsof, ss or netstat here")
    p = sockets.failed("127.0.0.1", port, _busy(port))
    assert p["holder"]["pid"] == pid and p["holder"]["program"]
    assert f"127.0.0.1:{port}" in p["fact"] and f"(pid {pid})" in p["fact"]
    assert "orch stop, then orch start" in p["next"]


def test_an_unknown_holder_and_a_missing_address_say_so(monkeypatch):
    monkeypatch.setattr(sockets, "_listeners", lambda port, end: [])
    assert "cannot see by which" in sockets.failed("100.64.0.9", 8791, _busy(8791))["fact"]
    monkeypatch.setattr(sockets, "_listeners", lambda port, end: [("192.168.1.5", 7, "other")])
    assert sockets.failed("100.64.0.9", 8791, _busy(8791))["holder"] is None  # another address is no holder
    gone = sockets.failed("100.64.0.9", 8791, OSError(errno.EADDRNOTAVAIL, "x"))
    assert "does not have that address" in gone["fact"] and "private network" in gone["next"]


def test_all_looks_share_one_time_limit(monkeypatch):
    monkeypatch.setattr(sockets, "WAIT", 0)
    monkeypatch.setattr(sockets, "_run", lambda *a, **k: pytest.fail("no time left"))
    (p,) = sockets.failed_all([("127.0.0.1", 8791, _busy(8791))])
    assert p["holder"] is None


def test_a_planted_program_is_never_run(tmp_path, monkeypatch):
    for name in ("lsof", "ss", "netstat", "netstat.exe", "tasklist.exe"):
        (tmp_path / name).write_text("#!/bin/sh\n")
        (tmp_path / name).chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    for name in ("lsof", "ss", "netstat", "tasklist"):
        exe = sockets.system_program(name)
        assert exe is None or (os.path.isabs(exe) and not exe.startswith(str(tmp_path)))


def test_the_three_lists_are_read():
    assert sockets.from_lsof("p12\ncssh\nf3\nn100.64.0.9:8791\nn*:8791\n") == [
        ("100.64.0.9", 12, "ssh"),
        ("*", 12, "ssh"),
    ]
    ss = 'LISTEN 0 128 100.64.0.9:8791 0.0.0.0:* users:(("caddy",pid=44,fd=6))\nLISTEN 0 1 *:8791 *:*\n'
    assert sockets.from_ss(ss) == [("100.64.0.9", 44, "caddy")]
    net = "  TCP  100.64.0.9:8791  0.0.0.0:0  ABH\u00d6REN  55\n  TCP  1.2.3.4:8791  9.9.9.9:1  X  56\n"
    assert sockets.from_netstat(net, 8791) == [("100.64.0.9", 55, "")]


def test_only_the_running_process_counts_and_orch_reads_the_same_file(root):
    p = {"fact": "The dashboard could not listen on 100.64.0.9:8791.", "next": "Restart."}
    sockets.save(root, [p])
    assert sockets.read(root, os.getpid()) == [p] == services.problems(root, "dashboard", os.getpid())
    assert sockets.read(root, 1) == [] == services.problems(root, "dashboard", 1)
    sockets.save(root, [])
    assert sockets.read(root, os.getpid()) == []


@pytest.mark.parametrize("cmd", ["start", "restart"])
def test_start_and_restart_say_it(root, monkeypatch, capsys, cmd):
    sockets.save(root, [sockets.failed("192.0.2.1", 8791, OSError(errno.EADDRNOTAVAIL, "x"))])
    monkeypatch.setattr(service, "start", lambda r: {"pid": os.getpid(), "port": 8420})
    monkeypatch.setattr(service, "stop", lambda r: "stopped")
    monkeypatch.setattr("orch.service_guard.require_change", lambda r: None)
    assert cli.main(["--dir", str(root), cmd]) == 0
    assert "Warning: The dashboard could not listen on 192.0.2.1:8791" in capsys.readouterr().out
    assert cli.main(["--dir", str(root), cmd, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["problems"][0]["port"] == 8791


def test_remote_status_never_says_it_works_when_the_address_is_not_open(root, monkeypatch, capsys):
    s = {"listen": "100.64.0.9", "port": 8791, "name": "box", "url": None, "older_setting": True}
    s["also"] = ["127.0.0.1"]
    monkeypatch.setattr(remote, "settings", lambda r: s)
    monkeypatch.setattr(service, "running", lambda r, **k: {"pid": os.getpid(), "port": 8420})
    monkeypatch.setattr(sockets, "holder", lambda a, p, end: {"pid": 77, "program": "forwarder"})
    status = ["--dir", str(root), "remote", "status"]
    sockets.save(root, [sockets.failed("100.64.0.9", 8791, _busy(8791))])
    assert cli.main(status) == 0
    said = capsys.readouterr().out
    assert "but cannot now" in said and "100.64.0.9:8791" in said and "forwarder (pid 77)" in said
    assert "Other computers can open" not in said
    sockets.save(root, [sockets.failed("127.0.0.1", 8791, _busy(8791))])  # only the second one
    assert cli.main(status) == 0
    said = capsys.readouterr().out
    assert "Other computers can open" in said and "127.0.0.1:8791" in said
    assert cli.main([*status, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["problems"][0]["holder"]["pid"] == 77
    sockets.save(root, [])
    assert cli.main(status) == 0
    assert "could not listen" not in capsys.readouterr().out


def test_the_server_records_every_socket_that_failed(root, held):
    from orch_dashboard.server import make_server

    port, _ = held
    srv = make_server(root, 0, remote=[("127.0.0.1", port), ("127.0.0.1", 0)])
    try:
        assert [(a, p) for a, p, _ in srv.remote_failed] == [("127.0.0.1", port)]
        assert len(srv.remote_servers) == 1
    finally:
        srv.server_close()


def test_a_real_serve_saves_it_before_the_start_reads_it(root, held):
    """The whole way: a process with the setting, its port held by another program."""
    port, pid = held
    (root / ".orch" / "config.toml").write_text(
        f'[dashboard]\nlisten = "127.0.0.1"\nlisten_port = {port}\nlisten_url = "https://dash.example"\n'
    )
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        own = s.getsockname()[1]
    ready = root / ".orch" / "run" / "dashboard" / "ready-test.json"
    argv = ["-P", "-m", "orch_dashboard", "--dir", str(root), "serve", "--port", str(own)]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(x for x in sys.path if x)}  # orch, as in this test
    log = root / "serve.log"
    with log.open("wb") as out:
        p = subprocess.Popen(
            [sys.executable, *argv, "--ready-file", str(ready)], cwd=root, env=env, stdout=out, stderr=out
        )
    try:
        end = time.monotonic() + 30
        while not ready.is_file() and p.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
        assert ready.is_file(), log.read_text()
        (got,) = sockets.read(root, p.pid)  # already there when the start sees the ready file
        assert got["address"] == "127.0.0.1" and got["port"] == port
        if sockets._listeners(port, time.monotonic() + 4):
            assert got["holder"]["pid"] == pid
    finally:
        p.terminate()
        p.wait(20)


def test_remote_status_says_restart_when_the_setting_came_after_the_start(root, monkeypatch, capsys):
    s = {"listen": "100.64.0.9", "port": 8791, "name": "box", "url": None, "older_setting": True, "also": []}
    monkeypatch.setattr(remote, "settings", lambda r: s)
    monkeypatch.setattr(service, "running", lambda r, **k: {"pid": os.getpid(), "port": 8420})
    status = ["--dir", str(root), "remote", "status"]
    sockets.save(root, [], [])  # the dashboard started while it was off
    assert cli.main(status) == 0
    said = capsys.readouterr().out
    assert "after a restart: orch stop, then orch start." in said and "8791" in said
    sockets.save(root, [], ("100.64.0.9", 8791))  # started again: it listens there now
    assert cli.main(status) == 0
    said = capsys.readouterr().out
    assert "Other computers can open the dashboard" in said and "restart" not in said


def test_the_dashboard_itself_is_never_another_program(held, root):
    """ORCH-7068: a hand-run `orch dashboard serve` on the port is the dashboard, not another program."""
    port, pid = held
    if not sockets._listeners(port, time.monotonic() + 4):
        pytest.skip("no lsof, ss or netstat here")
    p = sockets.failed("127.0.0.1", port, _busy(port), own=lambda found: found == pid)
    assert "the dashboard itself" in p["fact"] and "already uses it" not in p["fact"]
    assert "Ctrl+C" in p["next"]


@pytest.mark.skipif(os.name == "nt", reason="the command line is not read there")
def test_a_hand_run_serve_of_this_workspace_is_known_as_its_own(root, tmp_path_factory):
    pkg = tmp_path_factory.mktemp("fake")
    (pkg / "orch_dashboard").mkdir()
    (pkg / "orch_dashboard" / "__main__.py").write_text("print('up', flush=True)\ninput()\n")
    p = subprocess.Popen(
        [sys.executable, "-m", "orch_dashboard", "serve", "--port", "1"],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(pkg)},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert p.stdout.readline().strip() == "up"
        assert service.is_own(root, p.pid)
        assert not service.is_own(tmp_path_factory.mktemp("other"), p.pid)
    finally:
        p.stdin.close()
        p.wait(10)
