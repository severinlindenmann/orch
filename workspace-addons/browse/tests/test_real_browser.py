"""The workspace's real browser from end to end (ORCH-4534): the process that looks after it, its folder, its screen,
two tickets at the same time, logins over a close and a crash. Linux with Xvfb and a full Chromium; skipped elsewhere.
The rules without a browser: test_door.py, test_open_filter.py."""

import http.server
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from orch_browse import cli, paths, realbrowser, shared

A, B = "t_abc123", "t_def456"


# ------------------------------------------------------------------ without a browser


@pytest.fixture
def folder(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("ORCH_HOME", str(tmp_path / "home"))
    monkeypatch.setitem(__import__("sys").modules, "orch", None)  # the same with and without the core here
    (ws / ".orch" / ".local-id").write_text("0123456789abcdef0123456789abcdef\n")
    (ws / ".orch" / "tickets" / f"{B}.json").write_text(json.dumps({"id": B, "key": "DM1-13"}))
    return shared.home(ws)


def test_the_folder_is_private_and_outside_the_workspace(ws, folder, tmp_path):
    assert folder == tmp_path / "home" / "browse" / "0123456789abcdef0123456789abcdef"
    if os.name == "posix":
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    (ws / ".orch" / ".local-id").write_text("../../evil")
    with pytest.raises(shared.Refused):
        shared.home(ws)


def test_a_key_is_never_stored_and_ends_by_run(folder):
    k1, k2 = shared.new_key(folder, A, "run1"), shared.new_key(folder, A, "run2")
    text = (folder / "keys.json").read_text()
    assert k1 not in text and k2 not in text
    if os.name == "posix":
        assert stat.S_IMODE((folder / "keys.json").stat().st_mode) == 0o600
    assert shared.drop_keys(folder, A, "run1") == 1
    assert [k["run"] for k in shared.read_keys(folder).values()] == ["run2"]
    assert shared.drop_keys(folder, B) == 0 and shared.drop_keys(folder, A) == 1
    shared.new_key(folder, A)
    server = shared.Server(folder, folder, False)
    server._load_keys()
    (folder / "keys.json").write_text("{broken")
    server._load_keys()
    assert shared.read_keys(folder) == {} and len(server.keys) == 1  # a helper at work keeps its tabs
    server.filter.stop()


def test_a_helper_attaches_for_its_own_ticket_only(ws, folder, capsys, monkeypatch):
    monkeypatch.setattr(shared, "ensure", lambda _root: 4242)
    monkeypatch.setenv("ORCH_RUN", "1")
    monkeypatch.setenv("ORCH_TICKET", A)
    assert cli.main(["real", "attach", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ticket"] == A and doc["endpoint"].startswith("http://127.0.0.1:4242/")
    assert cli.main(["real", "attach", "--ticket", B]) == 2
    assert "own ticket only" in capsys.readouterr().out
    monkeypatch.delenv("ORCH_TICKET")
    assert cli.main(["real", "attach", "--ticket", A]) == 2
    assert "no ticket of its own" in capsys.readouterr().out


def test_other_systems_say_so(ws, folder, capsys, monkeypatch):
    monkeypatch.setattr(realbrowser, "supported", lambda: False)
    assert cli.main(["real", "start"]) == 2
    assert "Linux" in capsys.readouterr().out


@pytest.mark.parametrize(("missing", "downloads"), [(True, 2), (False, 1)])
def test_setup_also_downloads_the_full_browser_when_the_computer_has_none(
    capsys, monkeypatch, missing, downloads
):
    for k in ("ORCH_RUN", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)
    ran = []
    monkeypatch.setattr(
        cli.subprocess, "run", lambda argv, **_k: ran.append(argv) or types.SimpleNamespace(returncode=0)
    )
    monkeypatch.setattr(cli, "_real_missing", lambda: missing)
    assert cli.main(["setup"]) == 0
    assert len(ran) == downloads and (not missing or ran[1][-2:] == ["--no-shell", "chromium"])


def test_with_services_on_it_is_a_service_of_the_workspace(ws, folder, monkeypatch):
    calls, rows = [], []

    def services(_root, *args):
        calls.append(args)
        if args[0] == "add":
            rows.append({"id": args[3]})
        return {"services": rows}

    monkeypatch.setattr(shared, "_services", services)
    assert shared._start_service(ws) and shared._start_service(ws)
    adds = [c for c in calls if c[0] == "add"]
    assert (
        len(adds) == 1
        and adds[0][-5:] == ("-m", "orch_browse", "real", "serve", "--service")
        and "--closes-itself" in adds[0]
    )
    assert ("start", "browser", "--json") in calls
    monkeypatch.setattr(shared, "_services", lambda *_a: None)  # off or refused: a process of its own
    assert not shared._start_service(ws)


def test_the_browser_never_starts_the_way_sites_refuse(tmp_path, monkeypatch):
    monkeypatch.setattr(realbrowser, "mac", lambda: False)  # the Mac's start: test_mac_browser.py
    monkeypatch.setattr(realbrowser, "windows", lambda: False)  # Windows': test_windows_browser.py
    b = realbrowser.Browser(tmp_path)
    b.display = ":5"
    args = b.args("chromium", 4567, 9)
    assert "--remote-debugging-port=4567" in args and "--proxy-bypass-list=<-loopback>" in args
    assert not [
        a
        for a in args
        if a.startswith(("--enable-automation", "--headless", "--no-sandbox", "--remote-debugging-pipe"))
    ]
    b.display = ""  # keychain options: --use-mock-keychain --password-store=basic (realbrowser.FLAGS)
    assert "--headless=new" in b.args("chromium", 4567, 9)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("LC_ALL", "C")
    env = realbrowser.child_env(DISPLAY=":5")
    assert "ANTHROPIC_API_KEY" not in env and env["LC_ALL"] == "C" and env["DISPLAY"] == ":5"


def test_a_site_without_https_is_not_stopped_by_a_warning_nobody_can_answer(tmp_path):
    """The mode as Chromium turns it on by itself; the real thing: test_a_site_with_only_http_opens."""
    args = realbrowser.Browser(tmp_path).args("chromium", 4567, 9)
    assert [a for a in args if a.startswith("--disable-features=")] == [
        "--disable-features=HttpsFirstBalancedModeAutoEnable"
    ]


BLOCKED = "FATAL:zygote_host_impl_linux.cc No usable sandbox! If you are running on Ubuntu 23.10+"


def blocked_sandbox(folder, monkeypatch):
    """The looked-after browser on a Linux that blocks its sandbox: nothing starts, the reason is in the state."""
    (folder / "browser.log").write_text(BLOCKED)
    why = realbrowser.Browser._why(folder / "browser.log")
    st = {"running": True, "pid": 1, "browser": "closed", "why": why}
    monkeypatch.setattr(shared, "ensure", lambda _root: 4242)
    monkeypatch.setattr(shared, "status", lambda _root: st)
    return why


def test_a_blocked_sandbox_is_said_with_what_to_do(ws, folder, core, capsys, monkeypatch):
    why = blocked_sandbox(folder, monkeypatch)
    assert "sandbox is blocked" in why and "orch browse locked on" in why
    assert "Chromium package" not in why  # on Ubuntu that is a snap, which the browser refuses
    monkeypatch.setattr(shared, "locked", lambda _root: False)
    for what in ("start", "status"):
        assert cli.main(["real", what]) == 0
        out = capsys.readouterr().out
        assert why in out and "ready" not in out and ".." not in out


def test_the_admin_fix_is_named_for_the_browser_that_did_not_start(folder, core, monkeypatch):
    from orch import procs

    monkeypatch.setattr(procs, "userns_restricted", lambda: True)
    monkeypatch.setattr(procs, "_in_container", lambda: False)
    monkeypatch.setattr(procs, "_user_home", lambda: "/home/v")
    monkeypatch.setattr(procs.os.path, "realpath", lambda p: p)
    (folder / "browser.log").write_text(BLOCKED)
    program = "/home/v/.cache/ms-playwright/chromium-1/chrome-linux/chrome"
    why = realbrowser.Browser._why(folder / "browser.log", program)
    assert "sudo apparmor_parser -r" in why and "orch browse locked on" in why


@pytest.mark.parametrize(("body", "stopped"), [(f"echo '{BLOCKED}' >&2; exit 1", True), ("exit 0", False)])
def test_the_probe_starts_the_browser_only_where_it_is_restricted(tmp_path, core, monkeypatch, body, stopped):
    from orch import procs

    browser, ran = tmp_path / "chrome", tmp_path / "ran"
    browser.write_text(f"#!/bin/sh\ntouch '{ran}'\n{body}\n")
    browser.chmod(0o755)
    monkeypatch.setattr(realbrowser, "PROBE_SECONDS", 30)  # a loaded machine
    monkeypatch.setattr(procs, "userns_restricted", lambda: False)
    assert realbrowser.sandbox_blocked(str(browser)) is None and not ran.exists()
    monkeypatch.setattr(procs, "userns_restricted", lambda: True)
    assert bool(realbrowser.sandbox_blocked(str(browser))) is stopped and ran.exists()


def test_a_result_without_error_output_is_no_reason(core, monkeypatch):
    from orch import procs

    monkeypatch.setattr(procs, "userns_restricted", lambda: True)
    for r in (types.SimpleNamespace(returncode=0), types.SimpleNamespace(returncode=1, stderr=None)):
        monkeypatch.setattr(realbrowser.subprocess, "run", lambda *_a, _r=r, **_k: _r)
        assert realbrowser.sandbox_blocked("/c") is None


def test_the_health_check_says_the_browser_cannot_start(core, asks_the_machine, monkeypatch):
    from orch import procs

    monkeypatch.setattr(cli, "_downloaded", lambda: True)
    monkeypatch.setattr(realbrowser, "supported", lambda: True)
    monkeypatch.setattr(realbrowser, "find_browser", lambda: "/c")
    monkeypatch.setattr(procs, "userns_restricted", lambda: True)
    monkeypatch.setattr(realbrowser, "sandbox_blocked", lambda _p: "It is blocked.\nsudo x\n")
    row = cli._setup_row()
    assert row["ok"] is False and "sandbox" in row["fact"] and "orch browse setup" in row["next"]
    from orch import setupcheck

    assert setupcheck._words(row["fact"]) and setupcheck._words(row["next"])  # else the page drops it
    monkeypatch.setattr(cli, "_person_refusal", lambda: None)
    monkeypatch.setattr(cli, "_real_missing", lambda: False)
    monkeypatch.setattr(cli.subprocess, "run", lambda *_a, **_k: types.SimpleNamespace(returncode=0))
    code, out = cli._setup([])
    assert code == 0 and "sudo x" in out and "ready" not in out
    monkeypatch.setattr(realbrowser, "sandbox_blocked", lambda _p: None)
    assert cli._setup_row() == {"ok": True, "fact": "Its program is downloaded.", "next": None}


def test_a_page_on_a_blocked_sandbox_says_why_and_no_number(ws, folder, core, monkeypatch):
    import playwright.sync_api as pw

    from orch_browse import use

    why = blocked_sandbox(folder, monkeypatch)
    monkeypatch.setattr(shared, "home", lambda _root: folder)  # made without the core, used with it

    class Refuses:
        chromium = property(lambda self: self)

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def connect_over_cdp(self, *_a, **_k):
            raise pw.Error(
                "BrowserType.connect_over_cdp: Unexpected status 503 when connecting to http://127.0.0.1"
            )

    monkeypatch.setattr(pw, "sync_playwright", Refuses)
    assert use.command(ws, A, "open", ["https://example.com"]) == (2, why)


def test_the_browsers_error_page_does_not_count_as_opened(folder):
    from orch_browse import use

    page = types.SimpleNamespace(url="chrome-error://chromewebdata/", goto=lambda *_a, **_k: None)
    tab = types.SimpleNamespace(
        page=page,
        context=types.SimpleNamespace(pages=[page]),
        settle=lambda _b: None,
        look=lambda: "Page:  ()",
    )
    with pytest.raises(use.Stop, match="did not open"):
        use._step(tab, folder, "open", ["http://plain.example.com"])


def test_ubuntus_snap_is_not_taken(tmp_path, monkeypatch):
    monkeypatch.setattr(realbrowser, "mac", lambda: False)
    script = tmp_path / "chromium-browser"
    script.write_text('#!/bin/sh\nexec /snap/bin/chromium "$@"\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert realbrowser.system_browser() is None
    script.write_text("#!/bin/sh\nexec /usr/lib/chromium/chromium\n")
    assert realbrowser.system_browser() == str(script)


# ------------------------------------------------------------------ with the real browser


def _ready() -> bool:
    if sys.platform != "linux" or os.getuid() == 0 or not shutil.which("Xvfb"):
        return False
    # the browser's sandbox needs this right (some Ubuntus take it away): orch never starts it without a sandbox
    if subprocess.run(["unshare", "-Ur", "true"], capture_output=True, check=False).returncode != 0:
        return False
    try:
        return bool(realbrowser.find_browser())
    except realbrowser.NoBrowser:
        return False


real = pytest.mark.skipif(not _ready(), reason="needs Linux, Xvfb, a full Chromium and its sandbox")


class _Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/file":
            self.send_response(200)
            self.send_header("Content-Type", "text/csv")
            self.send_header("Content-Disposition", 'attachment; filename="list.csv"')
            self.end_headers()
            self.wfile.write(b"a,b")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        if self.path == "/signin":
            self.send_header(
                "Set-Cookie", "session=1; Path=/"
            )  # no end date: gone in a normal browser restart
            self.send_header("Set-Cookie", "kept=1; Path=/; Max-Age=86400")
        self.end_headers()
        page = "<title>t</title><button onclick=\"document.title='clicked'\">Go</button><a id=n target=_blank rel=noopener href=/new>new</a>"
        if self.path == "/form":
            page = (
                "<title>f</title><input aria-label=Name><select aria-label=Pick><option>One<option>Two</select>"
                "<input type=file><a href=/file>Get</a><a target=_blank href=/new>new</a>"
            )
        self.wfile.write(f"{page}<p id=c>{self.headers.get('Cookie', '')}</p>".encode())

    def log_message(self, *_a):
        pass


@pytest.fixture
def site():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://localhost:{s.server_address[1]}"
    s.shutdown()
    s.server_close()


@pytest.fixture
def up(ws, folder):
    """The looked-after browser; ends it, and checks that nothing of it is left."""

    def attach(ticket=A, run=""):
        try:
            return shared.attach(ws, ticket, run)["endpoint"]
        except shared.Refused as e:
            log = folder / "serve.log"
            raise AssertionError(f"{e}\n{log.read_text() if log.exists() else ''}") from None

    yield types.SimpleNamespace(attach=attach, folder=folder, ws=ws)
    shared.stop(ws)
    deadline = time.monotonic() + 10
    while (left := _procs(folder)) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert left == []


def _procs(folder) -> list[int]:
    return realbrowser._procs_with(f"--user-data-dir={folder / 'profile'}") + realbrowser._procs_with(
        str(folder / "Xauthority")
    )


def _main_pid(folder) -> int:
    (pid,) = realbrowser._procs_with(f"--user-data-dir={folder / 'profile'}", skip=" --type=")
    return pid


def _pw():
    from playwright.sync_api import sync_playwright

    return sync_playwright()


def _cookies(page, site) -> str:
    page.goto(site + "/")
    return page.inner_text("#c")


@real
def test_two_tickets_work_at_the_same_time_and_cannot_reach_each_other(up, site):
    ea, eb = up.attach(A), up.attach(B)
    with _pw() as pa:
        a = pa.chromium.connect_over_cdp(ea)
        b = pa.chromium.connect_over_cdp(eb)
        ca, cb = a.contexts[0], b.contexts[0]
        assert ca.pages == [] and cb.pages == []
        ta, tb = ca.new_page(), cb.new_page()
        ta.goto(site + "/signin")
        tb.goto(site + "/")
        for t in (ta, tb):  # both tabs work, also the one that is behind the other
            t.click("button", timeout=10_000)
            assert t.title() == "clicked" and len(t.screenshot()) > 500
        assert ta.evaluate("navigator.webdriver") is False
        assert "Headless" not in ta.evaluate("navigator.userAgent")
        assert "session=1" in _cookies(tb, site)  # one sign-in for everybody
        with ca.expect_page() as pop:
            ta.click("#n")
        pop.value.wait_for_url("**/new")
        assert len(ca.pages) == 2 and len(cb.pages) == 1

        s = cb.new_cdp_session(tb)
        seen = {t["url"] for t in s.send("Target.getTargets")["targetInfos"]}
        assert seen == {site + "/"}
        with pytest.raises(Exception, match="sign out every helper"):
            cb.clear_cookies()
        with pytest.raises(Exception, match="Only web pages"):
            tb.goto("chrome://version")
        for url in ("chrome://inspect", "file:///etc/hostname"):  # nor by a page's own script
            tb.goto(site + "/")
            tb.evaluate("u => { location.href = u }", url)
            tb.evaluate("u => { window.open(u) }", url)
            tb.wait_for_timeout(500)
            assert not [t.url for t in cb.pages if t.url.startswith(("chrome", "file"))]
        for t in cb.pages:
            if t != tb:
                t.close()
        for url in ("http://169.254.169.254/", f"http://127.0.0.1:{ea.split(':')[2].split('/')[0]}/health"):
            assert tb.goto(url).status == 403
        # the private port never shows, and a page cannot open it either
        port = next(
            w.split("=")[1]
            for w in Path(f"/proc/{_main_pid(up.folder)}/cmdline")
            .read_bytes()
            .decode()
            .replace("\0", " ")
            .split()
            if w.startswith("--remote-debugging-port=")
        )
        assert port not in (up.folder / "state.json").read_text()
        assert tb.goto(f"http://localhost:{port}/json/list").status == 403

        shared.drop_keys(up.folder, A)
        deadline = time.monotonic() + 10
        while a.is_connected() and time.monotonic() < deadline:
            tb.wait_for_timeout(200)
        assert not a.is_connected() and b.is_connected()
        assert tb.goto(site + "/").ok
    log = [json.loads(x) for x in (up.folder / "opened.jsonl").read_text().splitlines()]
    assert {(x.get("ticket"), x["host"]) for x in log} >= {
        (A, "localhost"),
        (B, "localhost"),
        (None, "169.254.169.254"),
    }


@real
def test_logins_stay_over_a_close_a_crash_and_a_killed_process(up, site):
    e = up.attach(A)
    with _pw() as p:
        c = p.chromium.connect_over_cdp(e).contexts[0]
        c.new_page().goto(site + "/signin")
        assert shared.stop(up.ws)
        assert _procs(up.folder) == [] and shared.status(up.ws)["running"] is False

        assert up.attach(A).split("/")[2] == e.split("/")[2]  # the same address, and the old key still works
        c = p.chromium.connect_over_cdp(e).contexts[0]
        assert c.pages == []  # nothing opens again by itself
        got = _cookies(c.new_page(), site)
        assert "session=1" in got and "kept=1" in got

        # the browser crashes: the next use starts it again
        old = _main_pid(up.folder)
        os.kill(old, signal.SIGKILL)
        deadline = time.monotonic() + 15
        while shared.status(up.ws)["browser"] != "closed" and time.monotonic() < deadline:
            time.sleep(0.2)
        c = p.chromium.connect_over_cdp(e).contexts[0]
        assert "session=1" in _cookies(c.new_page(), site)
        assert _main_pid(up.folder) != old

        # the process that looks after it is killed: its browser is left, the next start ends it politely
        left = _main_pid(up.folder)
        os.kill(paths.read_state(up.folder)["pid"], signal.SIGKILL)
        while shared.health(up.folder):
            time.sleep(0.1)
        assert realbrowser._alive(left) and (up.folder / "profile" / "SingletonLock").is_symlink()
        up.attach(A)
        c = p.chromium.connect_over_cdp(e).contexts[0]
        assert "session=1" in _cookies(c.new_page(), site)
        assert not realbrowser._alive(left)


@real
def test_only_one_process_looks_after_it_and_it_closes_when_nobody_uses_it(up, site, monkeypatch):
    monkeypatch.setenv("ORCH_BROWSE_SHARED_IDLE_SECONDS", "4")
    e = up.attach(A)
    assert shared.serve(up.ws) == shared.BUSY
    with _pw() as p:
        b = p.chromium.connect_over_cdp(e)
        b.contexts[0].new_page().goto(site + "/")
        st = paths.read_state(up.folder)
        assert st["browser"] == "open" and st["screen"].startswith(":")
        # the screen lets nobody in without its cookie, and is not on the network
        env = {**os.environ, "DISPLAY": st["screen"], "XAUTHORITY": "/dev/null"}
        if shutil.which("xdpyinfo"):
            assert subprocess.run(["xdpyinfo"], env=env, capture_output=True, check=False).returncode != 0
        assert stat.S_IMODE((up.folder / "profile").stat().st_mode) == 0o700
        deadline = time.monotonic() + 25
        while shared.status(up.ws).get("browser") != "closed" and time.monotonic() < deadline:
            time.sleep(0.3)
        assert _procs(up.folder) == [] and shared.health(
            up.folder
        )  # the door stays: the next use opens it again
        assert p.chromium.connect_over_cdp(e).contexts[0].new_page().goto(site + "/").ok


@real
def test_a_site_with_only_http_opens(tmp_path):
    """neverssl.com and the like: https is refused, http answers. A proxy plays the site, no internet."""

    class Proxy(_Site):
        def do_CONNECT(self):
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()
            self.close_connection = True

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    b = realbrowser.Browser(tmp_path / "b")
    try:
        b.start(s.server_address[1], tmp_path / "log")
        with _pw() as p:
            page = p.chromium.connect_over_cdp(b.ws_url).contexts[0].new_page()
            page.goto("http://plain.example.com/", wait_until="domcontentloaded", timeout=20_000)
            assert page.title() == "t" and page.url == "http://plain.example.com/"
    finally:
        b.stop()
        s.shutdown()
        s.server_close()


# --- Windows (ORCH-7006): what it reads of the running programs, with no browser started ---


@pytest.fixture
def as_windows(monkeypatch):
    monkeypatch.setattr(realbrowser, "windows", lambda: True)
    monkeypatch.setattr(realbrowser, "mac", lambda: False)


def test_its_command_lines_are_read_without_quotes(as_windows, monkeypatch, tmp_path):
    profile = tmp_path / "a b ü" / "profile"
    rows = [
        f'10\t"C:\\x\\chrome.exe" "--user-data-dir={profile}" --remote-debugging-port=9',
        f'11\t"C:\\x\\chrome.exe" --type=renderer --user-data-dir="{profile}" --lang=de',
        "12\tnotepad.exe",
    ]
    done = realbrowser.subprocess.CompletedProcess([], 0, "\r\n".join(rows).encode(), b"")
    monkeypatch.setattr(realbrowser.subprocess, "run", lambda *a, **k: done)
    word = f"--user-data-dir={profile}"
    assert realbrowser._procs_with(word) == [10, 11]
    assert realbrowser._procs_with(word, skip=" --type=") == [10]


def test_a_left_browser_is_asked_at_its_own_port_before_it_is_ended(as_windows, monkeypatch, tmp_path):
    b, did = realbrowser.Browser(tmp_path), []
    line = f"chrome.exe --user-data-dir={b.profile} --remote-debugging-port=4321".encode()
    monkeypatch.setattr(realbrowser, "_processes", lambda: [(10, line)] if "ask" not in did else [])
    monkeypatch.setattr(realbrowser, "_ask_close", lambda url, port=0: did.extend(["ask", port]))
    monkeypatch.setattr(realbrowser, "_alive", lambda _pid: False)
    monkeypatch.setattr(realbrowser, "_end", lambda pids, _wait: did.append(("end", tuple(pids))))
    monkeypatch.setattr(realbrowser.Browser, "_profile_free", lambda _self: False)
    b.clear_leftovers()
    assert did == ["ask", 4321, ("end", ()), ("end", ())]  # it went when asked: nothing is ended by number
