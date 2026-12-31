"""After an update replaced the installed files, a running server restarts itself on the next page request:
same pid, same port, new code (the new page's files are served, no 404 blank page)."""

import contextlib
import http.client
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

import orch_dashboard
from orch_dashboard import selfupdate, service

PKG = "orch_dashboard"
NEW = "/newfile.js"
SRC = Path(orch_dashboard.__file__).parent


def get(port, path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def wait_serving(port, path, want, deadline=120.0):
    """Wait for the server's own ready signal, not a fixed sleep: the port accepts a connection AND a GET of `path`
    answers 200 with `want` in the body. Connect errors (the exec briefly closes the listener, a busy machine is
    slow to bind) and the old process's answers are retried until a generous deadline. Returns the last
    (code, body, error) so a failure says what was seen."""
    end = time.monotonic() + deadline
    code, body, err, pause = 0, b"", None, 0.02
    while True:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=5).close()
            code, body = get(port, path)
            err = None
            if code == 200 and want in body:
                return code, body, None
        except (OSError, http.client.HTTPException) as exc:  # refused, reset, timeout, closed mid-answer
            code, body, err = 0, b"", exc
        if time.monotonic() >= end:
            return code, body, err
        time.sleep(pause)  # back off between attempts; the deadline, not this, bounds the wait
        pause = min(pause * 2, 0.5)


@pytest.fixture
def build(tmp_path, monkeypatch):
    """A copy of the package that the servers run from (v1), plus a helper that turns it into v2."""
    lib = tmp_path / "lib"
    shutil.copytree(SRC, lib / PKG, ignore=shutil.ignore_patterns("__pycache__"))
    ui = Path(__file__).resolve().parents[3] / "workspace" / "src"  # orch_ui, as the add-on tests find it
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(lib), str(ui), os.environ.get("PYTHONPATH", "")]))

    def v2():
        (lib / PKG / "web" / "newfile.js").write_text("window.NEW = 1;\n")
        server = lib / PKG / "server.py"
        s = server.read_text()
        s = s.replace('"helpers.js"', '"helpers.js", "newfile.js"', 1)
        server.write_text(s + "\n# v2\n")

    return v2


def stop(root):
    with contextlib.suppress(Exception):
        service.stop(root)


def test_old_server_restarts_itself_and_serves_the_new_files(tmp_path, build, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "launchd-home"))  # the starter's HOME is not the caller's
    roots = []
    for n in ("Pilatus", "Rigi"):
        r = tmp_path / n
        (r / ".orch").mkdir(parents=True)
        roots.append(r)
    started = {}
    try:
        for r in roots:
            info = service.start(r)
            started[r] = info
            assert get(info["port"], NEW)[0] == 404  # old build
        build()
        for r in roots:
            info = started[r]
            code, body = get(info["port"], "/")
            assert code == 200 and b"restarting" in body  # the update is noticed on the page request
            code, body, err = wait_serving(info["port"], NEW, b"window.NEW")
            log = r / ".orch" / "run" / "dashboard" / "server.log"
            tail = log.read_text()[-2000:] if log.exists() else ""
            assert code == 200 and b"window.NEW" in body, (code, err, tail)
            now = service.running(r)  # still verified as ours: same pid, same port, same nonce
            assert now == {"pid": info["pid"], "port": info["port"]}
    finally:
        for r in roots:
            stop(r)


def zombies(parent: int) -> list[int]:
    """The defunct children of `parent`."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,stat="], capture_output=True, text=True, check=True)
    rows = [line.split() for line in out.stdout.splitlines()]
    return [int(r[0]) for r in rows if len(r) == 3 and int(r[1]) == parent and r[2].startswith("Z")]


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no zombies and does not restart in place")
def test_orch_6799_a_restart_leaves_no_zombies_of_what_the_old_server_started(tmp_path, build, monkeypatch):
    """One program already ended and one still running at the exec: the new image never knew either."""
    monkeypatch.setenv("HOME", str(tmp_path / "launchd-home"))
    started = tmp_path / "started"
    mine = Path(os.environ["PYTHONPATH"].split(os.pathsep)[0]) / PKG / "selfupdate.py"
    spawn = (
        f"kids = [subprocess.Popen(['true']), subprocess.Popen(['sleep', '2'])]\n"
        f"            Path({str(started)!r}).write_text(' '.join(str(k.pid) for k in kids))\n"
        "            time.sleep(0.3)\n            "
    )
    before = "cwd = os.getcwd()"
    text = mine.read_text()
    assert before in text
    mine.write_text(text.replace(before, spawn + before, 1))
    root = tmp_path / "Pilatus"
    (root / ".orch").mkdir(parents=True)
    try:
        info = service.start(root)
        build()
        get(info["port"], "/")  # the page request that restarts
        _, body, err = wait_serving(info["port"], NEW, b"window.NEW")
        assert b"window.NEW" in body, f"never served the new files: {err!r}"
        kids = [int(p) for p in started.read_text().split()]
        end = time.monotonic() + 30
        while set(zombies(info["pid"])) & set(kids) or _alive(kids[1]):
            assert time.monotonic() < end, f"zombies stay: {zombies(info['pid'])}"
            time.sleep(0.2)
    finally:
        stop(root)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_wait_serving_retries_until_the_new_answer_and_gives_up_at_the_deadline():
    import http.server
    import threading

    with socket.socket() as s:  # a port nobody listens on: refused until the deadline, no exception
        s.bind(("127.0.0.1", 0))
        dead = s.getsockname()[1]
    code, body, err = wait_serving(dead, "/", b"x", deadline=0.3)
    assert (code, body) == (0, b"") and isinstance(err, OSError)

    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # the old build first (404, then a dropped connection), then the new one
            hits.append(1)
            if len(hits) == 2:
                self.connection.close()
                return
            body = b"window.NEW" if len(hits) > 3 else b""
            self.send_response(200 if body else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        got = wait_serving(srv.server_address[1], "/n", b"window.NEW", deadline=60)
        assert got == (200, b"window.NEW", None)
        assert len(hits) == 4
    finally:
        srv.shutdown()
        srv.server_close()


def test_an_update_of_any_file_counts_and_a_half_written_install_does_not(monkeypatch):
    """ORCH-4727: an update that changed neither server.py nor index.html left the old dashboard running."""
    from orch import addons

    code = {"id": "a"}
    asked = []
    monkeypatch.setattr(addons, "code_id", lambda names: asked.append(tuple(names)) or code["id"])
    monkeypatch.setattr(selfupdate, "_code", {})
    monkeypatch.setattr(selfupdate, "_START", selfupdate.stamp())
    code["id"] = None  # the file list is being written
    selfupdate._cache.update(at=-1e9, stamp=None)
    assert selfupdate.changed(now=100.0) is False
    code["id"] = "b"
    assert selfupdate.changed(now=103.0) is True
    assert asked[0] == ("orch-workspace", "orch-dashboard")
    selfupdate._cache.update(at=-1e9, stamp=None)


def test_adding_an_addon_writes_the_same_install_again_and_is_no_update(tmp_path, monkeypatch):
    """ORCH-6457: `orch addon add` takes the files away and writes them again. A page that asked in those
    milliseconds was told "orch was updated" and reloaded, and the window with the add's steps was gone."""
    from orch import addons

    files = {tmp_path / "server.py": b"server", tmp_path / "web" / "index.html": b"page"}
    code, version = {"id": "a"}, {"is": "1.0"}
    (tmp_path / "web").mkdir()
    for f, body in files.items():
        f.write_bytes(body)
    monkeypatch.setattr(selfupdate, "_HERE", tmp_path)
    monkeypatch.setattr(selfupdate, "_version", lambda: version["is"])
    monkeypatch.setattr(addons, "code_id", lambda names: code["id"])
    monkeypatch.setattr(selfupdate, "_code", {})
    monkeypatch.setattr(selfupdate, "_START", selfupdate.stamp())
    selfupdate._cache.update(at=-1e9, stamp=None)

    def write_again(_seconds=0):
        for f, body in files.items():
            f.write_bytes(body)
        code["id"], version["is"] = "a", "1.0"

    for f in files:
        f.unlink()
    code["id"] = version["is"] = None
    monkeypatch.setattr(selfupdate.time, "sleep", lambda s: None)
    assert selfupdate.changed(now=100.0) is False, "everything is gone for a moment"
    write_again()
    code["id"] = "half of the file list"
    monkeypatch.setattr(selfupdate.time, "sleep", write_again)
    assert selfupdate.changed(now=103.0) is False, "the file list is half written"
    monkeypatch.setattr(selfupdate.time, "sleep", lambda s: None)
    files[tmp_path / "server.py"] = b"new server"
    write_again()
    assert selfupdate.changed(now=106.0) is True, "a real update still counts, on the first look"
    selfupdate._cache.update(at=-1e9, stamp=None)


def test_stamp_is_cached_and_changes_with_the_files(tmp_path, monkeypatch):
    monkeypatch.setattr(selfupdate, "stamp", lambda: ("v1",))
    monkeypatch.setattr(selfupdate, "_START", ("v1",))
    selfupdate._cache.update(at=-1e9, stamp=None)
    assert selfupdate.changed(now=100.0) is False
    monkeypatch.setattr(selfupdate, "stamp", lambda: ("v2",))
    assert selfupdate.changed(now=100.5) is False  # cached for 2 s
    assert selfupdate.changed(now=103.0) is True


def test_new_argv_is_rebuilt_isolated_and_keeps_the_port():
    argv = [
        "python",
        "-m",
        PKG,
        "--dir",
        "/w",
        "serve",
        "--ready-file",
        "/r.json",
        "--port",
        "8420",
        "--auto-port",
    ]
    want = [sys.executable, "-P", "-m", PKG, "--dir", "/w", "serve", "--port", "8431"]
    assert selfupdate.new_argv(argv, 8431) == want  # -P added even when the old process had none
    assert selfupdate.new_argv([*argv[:-3], "--port=1"], 9) == [*want[:-1], "9"]
    assert selfupdate.new_argv(["python", "server.py"], 1) is None  # not started as -m <package>
    assert selfupdate.new_argv(["python", "-m", "other", "serve"], 1) is None


def _reset(monkeypatch, stamps):
    it = iter(stamps)
    monkeypatch.setattr(selfupdate, "stamp", lambda: next(it, stamps[-1]))
    monkeypatch.setattr(selfupdate, "_START", ("v1",))
    monkeypatch.setattr(selfupdate, "_state", {"restarting": False, "failed": None, "thread": None})
    selfupdate._cache.update(at=-1e9, stamp=None)
    monkeypatch.setattr(sys, "orig_argv", ["python", "-m", PKG, "--dir", "/w", "serve"], raising=False)


def test_exec_is_isolated_and_leaves_the_workspace_folder(monkeypatch):
    monkeypatch.setenv("ORCH_ROOT", "/old")
    _reset(monkeypatch, [("v2",)])
    seen = {}
    monkeypatch.setattr(selfupdate, "_runs_new_code", lambda: True)
    monkeypatch.setattr(selfupdate.os, "chdir", lambda d: seen.setdefault("chdir", Path(d)))
    monkeypatch.setattr(selfupdate.os, "execv", lambda exe, argv: seen.update(exe=exe, argv=argv))
    assert selfupdate.restart(8431, root=Path("/tmp") / "ws", delay=0)
    selfupdate._state["thread"].join(5)
    assert seen["argv"][:4] == [sys.executable, "-P", "-m", PKG]  # no working-folder imports
    assert os.environ["ORCH_ROOT"] == str((Path("/tmp") / "ws").resolve())  # exactly as service.start sets it
    assert seen["chdir"] == SRC.parent  # before the exec, never the workspace folder


def test_import_check_uses_the_same_isolation(monkeypatch):
    calls = []

    class R:
        returncode = 0

    monkeypatch.setattr(selfupdate, "_run", lambda cmd, **kw: calls.append((cmd, kw)) or R())
    assert selfupdate._runs_new_code()
    cmd, kw = calls[0]
    assert (
        cmd[:2] == [sys.executable, "-P"] and kw["cwd"] == SRC.parent and "env" not in kw
    )  # same env as the exec


def test_broken_new_build_is_checked_once_and_the_normal_page_is_served(monkeypatch):
    _reset(monkeypatch, [("v2",)])
    checks = []
    monkeypatch.setattr(selfupdate, "_runs_new_code", lambda: checks.append(1) or False)
    monkeypatch.setattr(selfupdate.os, "execv", lambda *a: pytest.fail("exec of a broken build"))

    class H:
        def __init__(self):
            self.sent = []

        server = type("S", (), {"server_address": ("127.0.0.1", 8431)})()

        def _send(self, code, body, ctype, extra=None, csp=None):
            self.sent.append(body)

    h = H()
    assert selfupdate.answer(h) is True and b"restarting" in h.sent[0]  # the first request starts the check
    selfupdate._state["thread"].join(5)
    for _ in range(5):  # then the normal page, no new spawn, until the files change again
        selfupdate._cache["at"] = -1e9
        assert selfupdate.answer(h) is False
    assert checks == [1]
    # the files change again: one more check
    monkeypatch.setattr(selfupdate, "stamp", lambda: ("v3",))
    selfupdate._cache["at"] = -1e9
    assert selfupdate.answer(h) is True
    selfupdate._state["thread"].join(5)
    assert checks == [1, 1]


def test_a_second_page_request_during_the_restart_gets_the_restarting_page_too(monkeypatch):
    """The first request started the restart; a second one (another tab, a reload) before the new process
    took over got the page of the old process with the new files. A data request already got "updated"."""
    import threading

    _reset(monkeypatch, [("v2",)])
    held = threading.Event()
    checks = []
    monkeypatch.setattr(selfupdate, "_runs_new_code", lambda: checks.append(1) or held.wait(5) and False)

    class H:
        def __init__(self):
            self.sent = []

        server = type("S", (), {"server_address": ("127.0.0.1", 8431)})()

        def _send(self, code, body, ctype, extra=None, csp=None):
            self.sent.append(body)

    h = H()
    assert selfupdate.answer(h) is True
    try:
        assert selfupdate.answer(h) is True  # still restarting: the same page, which reloads by itself
        assert [b"restarting" in body for body in h.sent] == [True, True]
    finally:
        held.set()
        selfupdate._state["thread"].join(5)
    assert checks == [1]  # one restart, however many requests
    selfupdate._cache["at"] = -1e9
    assert selfupdate.answer(h) is False  # the new build does not run: the normal page, as before


def test_concurrent_requests_start_one_restart(monkeypatch):
    import threading

    _reset(monkeypatch, [("v2",)])
    gate = threading.Event()
    checks = []
    monkeypatch.setattr(selfupdate, "_runs_new_code", lambda: checks.append(1) or gate.wait(5) and False)
    results = []
    ts = [threading.Thread(target=lambda: results.append(selfupdate.restart(1, delay=0))) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    gate.set()
    selfupdate._state["thread"].join(5)
    assert results.count(True) == 1 and checks == [1]


def test_bind_again_waits_for_a_busy_port_and_gives_up_at_the_deadline(tmp_path, monkeypatch):
    """The restarted server keeps its port: when the number is held for a moment (a client socket of the busy
    machine), it retries the bind instead of dying with 'Address already in use'."""
    import threading

    from orch_dashboard import cli

    (tmp_path / ".orch").mkdir()
    holder = socket.socket()
    holder.bind(("127.0.0.1", 0))  # no listen and no SO_REUSEADDR: like a client socket using the port
    port = holder.getsockname()[1]
    threading.Timer(0.4, holder.close).start()
    srv = cli._bind_again(tmp_path, port, wait=10)
    try:
        assert srv.server_address[1] == port
    finally:
        srv.server_close()

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        with pytest.raises(OSError) as e:
            cli._bind_again(tmp_path, busy.getsockname()[1], wait=0.3)
        assert e.value.errno == 98 or e.value.errno == 48  # Linux / macOS "Address already in use"


def test_a_taken_port_gives_a_plain_message_not_a_traceback(tmp_path, monkeypatch, capsys):
    """ORCH-632: `orch dashboard` on a port another program holds printed 'Address already in use' as a
    Python traceback after the self-update retry gave up."""
    import errno as _errno

    from orch_dashboard import cli

    (tmp_path / ".orch").mkdir()
    monkeypatch.setattr(cli.service, "running", lambda root, **k: None)
    monkeypatch.setattr(cli, "_listen", lambda root: (None, None))

    def busy(*a, **k):
        raise OSError(_errno.EADDRINUSE, "Address already in use")

    monkeypatch.setattr(cli, "make_server", busy)
    monkeypatch.setattr(cli, "_bind_again", busy)
    assert cli.main(["--dir", str(tmp_path), "serve", "--port", "8420"]) == 1
    err = capsys.readouterr().err
    assert "Port 8420 is taken by another program" in err and "Traceback" not in err


def test_orch_dashboard_while_the_background_one_runs_prints_its_link(tmp_path, monkeypatch, capsys):
    from orch_dashboard import cli

    (tmp_path / ".orch").mkdir()
    monkeypatch.setattr(cli.service, "_record", lambda root: {"pid": os.getpid() + 1})
    monkeypatch.setattr(cli.service, "running", lambda root, **k: {"pid": os.getpid() + 1, "port": 8420})
    monkeypatch.setattr(cli, "make_server", lambda *a, **k: pytest.fail("must not bind"))
    assert cli.main(["--dir", str(tmp_path)]) == 0
    assert "The dashboard already runs for" in capsys.readouterr().out
    # an explicit --port is a second server on purpose (tests, e2e): it binds, the background one stays
    import errno as _errno

    bound = []

    def bind(root, port, **k):
        bound.append(port)
        raise OSError(_errno.EACCES, "stop here")

    monkeypatch.setattr(cli, "_listen", lambda root: (None, None))
    monkeypatch.setattr(cli, "make_server", bind)
    with pytest.raises(OSError):
        cli.main(["--dir", str(tmp_path), "serve", "--port", "8555"])
    assert bound == [8555]
    # a self-update restart is the same pid: it binds its port again, and its record is not even checked
    monkeypatch.setattr(cli.service, "_record", lambda root: {"pid": os.getpid()})
    monkeypatch.setattr(
        cli.service, "running", lambda root, **k: pytest.fail("must not verify (it drops the file)")
    )
    assert cli._running_elsewhere(tmp_path) is None


def test_the_same_files_written_again_are_no_update(tmp_path):
    """ORCH-2744: turning on another add-on reinstalls the shared tool env; the dashboard's files come back with
    the same content but new inodes and times. That is no update: the running dashboard must not restart."""
    import os

    f = tmp_path / "server.py"
    f.write_text("print(1)\n")
    before = selfupdate._sig(f)
    f.unlink()
    f.write_text("print(1)\n")
    os.utime(f, (1, 1))
    assert selfupdate._sig(f) == before
    f.write_text("print(2)\n")
    assert selfupdate._sig(f) != before


# ORCH-3967: a data request of the new page to an old server: 503 with the "updated" mark and a restart, never
# the old server's state (Settings > Add-ons stayed empty).


class _DataH:
    server = type("S", (), {"server_address": ("127.0.0.1", 8431)})()

    def __init__(self):
        self.sent = []

    def _send(self, code, body, ctype, extra=None):
        self.sent.append((code, body, extra or {}))


def test_orch_3967_a_data_request_after_an_update_restarts_and_says_updated(monkeypatch):
    _reset(monkeypatch, [("v2",)])
    monkeypatch.setattr(selfupdate, "_runs_new_code", lambda: False)
    h = _DataH()
    assert selfupdate.answer_data(h) is True
    code, body, extra = h.sent[0]
    assert code == 503 and extra[selfupdate.UPDATED_HEADER] == "1" and b'"updated": true' in body
    assert selfupdate.answer_data(h) is True  # still restarting: the next data request gets the same answer
    selfupdate._state["thread"].join(5)
    selfupdate._cache["at"] = -1e9
    assert selfupdate.answer_data(h) is False  # the new build does not run: answered normally, as before


def test_orch_3967_no_update_no_answer(monkeypatch):
    _reset(monkeypatch, [("v1",)])
    h = _DataH()
    assert selfupdate.answer_data(h) is False and h.sent == []


def test_orch_3967_no_restart_possible_here_answers_normally(monkeypatch):
    _reset(monkeypatch, [("v2",)])
    monkeypatch.setattr(sys, "orig_argv", ["python", "server.py"], raising=False)  # not -m <package>
    h = _DataH()
    assert selfupdate.answer_data(h) is False and h.sent == []


def test_e2e_r12_27_a_page_poll_gets_the_updated_answer_without_a_503(monkeypatch):
    # Home's live sessions read hit the restart during `orch update` and the browser logged the 503 as an error
    _reset(monkeypatch, [("v2",)])
    monkeypatch.setattr(selfupdate, "_runs_new_code", lambda: False)
    h = _DataH()
    h.headers = {selfupdate.POLL_HEADER: "1"}
    assert selfupdate.answer_data(h) is True
    code, body, extra = h.sent[0]
    assert code == 200 and extra[selfupdate.UPDATED_HEADER] == "1" and b'"updated": true' in body
    h.headers = {}
    assert selfupdate.answer_data(h) is True and h.sent[1][0] == 503  # any other data request: as before
    selfupdate._state["thread"].join(5)


def test_orch_6527_the_restarting_page_comes_back_by_itself(monkeypatch, tmp_path):
    """The page reloaded itself with a refresh. On an address with a #place (every dashboard page) Chrome only jumps
    inside the page for that, and a reload while the server is away ends on an error page: it stayed on "restarting"
    until the person reloaded by hand. Its script asks until the dashboard itself answers, then loads it."""
    import base64
    import hashlib
    import json
    import re
    import subprocess

    monkeypatch.setattr(selfupdate, "changed", lambda: True)
    monkeypatch.setattr(selfupdate, "restart", lambda *a: True)

    class H:
        server = type("S", (), {"server_address": ("127.0.0.1", 1)})()

        def _send(self, code, body, ctype, extra=None, csp=None):
            self.sent = (code, body, csp)

    h = H()
    assert selfupdate.answer(h) is True
    code, body, csp = h.sent
    script = re.search(rb"<script>(.*?)</script>", body, re.DOTALL).group(1)
    assert code == 200 and b"restarting" in body
    assert "sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode() in csp
    assert "connect-src 'self'" in csp and "unsafe" not in csp and "frame-ancestors 'self'" in csp
    node = shutil.which("node")
    if not node:
        pytest.skip("no node here")
    # still the old server, then nobody there, an error, and at last the dashboard
    run = tmp_path / "run.js"
    run.write_text(
        f"const old = {json.dumps(body.decode())}; let asked = 0;"
        "const answers = [() => ({ok: true, text: async () => old}), () => { throw new TypeError('away'); },"
        " () => ({ok: false, text: async () => 'busy'}), () => ({ok: true, text: async () => '<title>orch</title>'})];"
        "globalThis.fetch = async (url, o) => { if (url !== '/' || o.cache !== 'no-store') throw new Error(url); return answers[asked++](); };"
        "globalThis.location = {reload: () => console.log('reloaded after ' + asked)};"
        "globalThis.setTimeout = f => { queueMicrotask(f); };" + script.decode()
    )
    out = subprocess.run([node, str(run)], check=False, capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "reloaded after 4", out.stderr


def test_orch_6586_the_restarting_page_looks_like_orch_in_one_piece():
    """It was one black line on white. Now it is the kit's own page, and it asks for no file (the server is away)."""
    import base64
    import hashlib
    import re

    page, csp = selfupdate.PAGE.decode(), selfupdate.PAGE_CSP
    assert (
        "orch is restarting</h1>" in page
        and "This page comes back by itself." in page
        and 'class="brand-mark"' in page
    )
    assert "<link" not in page and " src=" not in page and "url(" not in page and "@import" not in page
    look = re.search(r"<style>(.*?)</style>", page, re.DOTALL).group(1)
    assert (
        "style-src 'sha256-" + base64.b64encode(hashlib.sha256(look.encode()).digest()).decode() + "'" in csp
    )
    for starts in selfupdate._LOOK.values():  # a renamed rule in the kit would silently drop out of the page
        for start in starts or ("  --bg:",):
            assert "\n" + start in "\n" + look, start


def test_orch_6586_an_older_kit_still_gets_a_page_that_comes_back(monkeypatch, tmp_path):
    import orch_ui

    monkeypatch.setattr(orch_ui, "__file__", str(tmp_path / "__init__.py"))
    page, csp = selfupdate._restarting()
    assert b"comes back by itself" in page and selfupdate.MARK.encode() in page and b"<script>" in page
    assert "style-src" not in csp and "script-src 'sha256-" in csp
