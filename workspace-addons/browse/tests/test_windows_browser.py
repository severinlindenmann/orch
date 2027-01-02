"""Windows (ORCH-7006): the browser is a window that stays minimised, it is asked to close before it is ended, and the
live view's way in is a named pipe that answers only who has its key. The pipe itself runs on Windows only."""

import contextlib
import json
import subprocess
import sys
import threading

import pytest

from orch_browse import realbrowser as rb


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(rb, "windows", lambda: True)
    monkeypatch.setattr(rb, "mac", lambda: False)


def test_it_starts_with_no_window_and_is_never_headless(windows, tmp_path):
    args = rb.Browser(tmp_path).args("chrome.exe", 1234, 5678)
    assert args[-1] == "--no-startup-window" and "--headless=new" not in args
    assert rb.supported() and rb.system_browser() is None


def test_its_command_lines_are_read_without_quotes(windows, monkeypatch, tmp_path):
    profile = tmp_path / "a b ü" / "profile"
    rows = [
        f'10\t"C:\\x\\chrome.exe" "--user-data-dir={profile}" --remote-debugging-port=9',
        f'11\t"C:\\x\\chrome.exe" --type=renderer --user-data-dir="{profile}" --lang=de',
        "12\tnotepad.exe",
    ]
    done = rb.subprocess.CompletedProcess([], 0, "\r\n".join(rows).encode(), b"")
    monkeypatch.setattr(rb.subprocess, "run", lambda *a, **k: done)
    word = f"--user-data-dir={profile}"
    assert rb._procs_with(word) == [10, 11]
    assert rb._procs_with(word, skip=" --type=") == [10]


def test_a_left_browser_is_asked_at_its_own_port_before_it_is_ended(windows, monkeypatch, tmp_path):
    b, did = rb.Browser(tmp_path), []
    line = f"chrome.exe --user-data-dir={b.profile} --remote-debugging-port=4321".encode()
    monkeypatch.setattr(rb, "_processes", lambda: [(10, line)] if "ask" not in did else [])
    monkeypatch.setattr(rb, "_ask_close", lambda url, port=0: did.extend(["ask", port]))
    monkeypatch.setattr(rb, "_alive", lambda _pid: False)
    monkeypatch.setattr(rb, "_end", lambda pids, _wait: did.append(("end", tuple(pids))))
    monkeypatch.setattr(rb.Browser, "_profile_free", lambda _self: False)
    b.clear_leftovers()
    assert did == ["ask", 4321, ("end", ()), ("end", ())]  # it went when asked: nothing is ended by number


def test_a_profile_no_browser_holds_is_not_looked_for(windows, monkeypatch, tmp_path):
    monkeypatch.setattr(rb, "_processes", lambda: pytest.fail("the processes were listed"))
    b = rb.Browser(tmp_path)
    b.profile.mkdir()
    (b.profile / "lockfile").write_text("left by a browser that is gone")
    b.clear_leftovers()
    assert not (b.profile / "lockfile").exists()


def test_the_browser_gets_windows_own_folders_and_no_key(windows, monkeypatch):
    monkeypatch.setenv("SYSTEMROOT", "C:\\Windows")
    monkeypatch.setenv("SECRET_TOKEN", "x")
    env = rb.child_env()
    assert env["SYSTEMROOT"] == "C:\\Windows" and "SECRET_TOKEN" not in env


only_windows = pytest.mark.skipif(sys.platform != "win32", reason="named pipes")


@only_windows
def test_the_pipe_passes_bytes_both_ways_and_ends(tmp_path):
    from orch_browse import winpipe

    got = []
    came = threading.Event()
    server = winpipe.Listening(tmp_path, lambda s: (got.append(s), came.set()))
    try:
        mine = winpipe.connect(tmp_path)
        assert came.wait(10)
        theirs = got[0]
        for s in (mine, theirs):
            s.settimeout(10)
        mine.sendall(b"ask\n")
        assert theirs.recv(100) == b"ask\n"
        big = bytes(range(256)) * 8192  # two megabytes: many pieces, in order
        threading.Thread(target=theirs.sendall, args=(big,), daemon=True).start()
        back = bytearray()
        while len(back) < len(big):
            back += mine.recv(65536)
        assert back == big
        theirs.sendall(b"bye\n")  # said, then closed at once: it still arrives
        theirs.close()
        assert mine.recv(100) == b"bye\n"
        assert mine.recv(100) == b""
        mine.close()
    finally:
        server.close()
    assert not (tmp_path / winpipe.INFO).exists()
    with pytest.raises(OSError):
        winpipe.connect(tmp_path)


@only_windows
def test_the_pipe_is_this_accounts_alone(tmp_path):
    from orch_browse import winpipe

    server = winpipe.Listening(tmp_path, lambda s: s.close())
    try:
        command = f"([System.IO.Directory]::GetAccessControl('{server.address}')).Sddl"
        sid = winpipe._own_account()
        assert sid.startswith("S-1-5-")
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if r.returncode == 0 and r.stdout.strip():  # not every Windows lets a pipe be read this way
            assert "WD" not in r.stdout and "AN" not in r.stdout
    finally:
        server.close()


@only_windows
def test_without_the_key_nothing_is_heard(tmp_path):
    from multiprocessing import AuthenticationError
    from multiprocessing.connection import Client

    from orch_browse import winpipe

    got = []
    server = winpipe.Listening(tmp_path, got.append)
    try:
        with pytest.raises((AuthenticationError, OSError, EOFError)):
            Client(server.address, family="AF_PIPE", authkey=b"wrong")
        silent = Client(server.address, family="AF_PIPE")  # says nothing: nobody else waits behind it
        info = (tmp_path / winpipe.INFO).read_text(encoding="utf-8")
        winpipe.connect(tmp_path).close()
        silent.close()
        (tmp_path / winpipe.INFO).write_text(
            json.dumps({**json.loads(info), "key": "00" * 32}), encoding="utf-8"
        )
        with pytest.raises(OSError):
            winpipe.connect(tmp_path)
        assert len(got) == 1
        with contextlib.suppress(OSError):
            got[0].close()
    finally:
        server.close()
