"""The live view of the real browser's screen (ORCH-4536 c3) and the pages it never opens (c6). The rules without a
browser first; the end-to-end part needs Linux, Xvfb, x11vnc and a full Chromium, and is skipped elsewhere."""

import asyncio
import contextlib
import json
import os
import shutil
import socket
import stat
import struct
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from test_real_browser import A, _main_pid, _procs, _pw, folder, real, site, up  # noqa: F401 - fixtures

from orch_browse import paths, realbrowser, screen, shared

HELLO = b"RFB 003.008\n\x01\x00"  # version, "no password" (the socket is the lock), do not share
FORMAT = bytes([0, 0, 0, 0]) + bytes(16)
ASK = struct.pack(">BBHHHH", 3, 0, 0, 0, 1280, 800)
KEY = struct.pack(">BBxxI", 4, 1, ord("a"))
MOUSE = struct.pack(">BBHH", 5, 1, 10, 10)


def encodings(*n: int) -> bytes:
    return struct.pack(">BxH", 2, len(n)) + struct.pack(f">{len(n)}i", *n)


def clip(text: bytes) -> bytes:
    return struct.pack(">BxxxI", 6, len(text)) + text


# ------------------------------------------------------------------ what a watcher may say


def test_a_watcher_only_asks_for_pictures():
    f = screen.WatchFilter()
    said = HELLO + FORMAT + encodings(7, 0) + KEY + ASK + MOUSE + clip(b"secret") + ASK
    # always "share": a new viewer never ends the others
    assert f.feed(said) == b"RFB 003.008\n\x01\x01" + FORMAT + encodings(7, 0) + ASK + ASK


def test_cutting_the_bytes_differently_gets_no_key_through():
    said = HELLO + KEY + encodings(0) + clip(KEY * 40) + MOUSE + ASK
    want = screen.WatchFilter().feed(said)
    for size in (1, 2, 3, 7, 19):
        f = screen.WatchFilter()
        assert b"".join(f.feed(said[i : i + size]) for i in range(0, len(said), size)) == want
    assert KEY not in want and MOUSE not in want


def test_a_half_message_is_never_passed_on():
    f = screen.WatchFilter()
    f.feed(HELLO)
    assert f.feed(ASK[:9]) == b"" and f.feed(ASK[9:]) == ASK


def test_only_known_picture_kinds_are_asked_for():
    f = screen.WatchFilter()
    f.feed(HELLO)
    # -312 fence, -313 continuous updates, -308 resize, -1063131698 the long clipboard: each opens another message
    assert f.feed(encodings(7, -312, -313, -308, -1063131698, -239, -26)) == encodings(7, -239, -26)


@pytest.mark.parametrize(
    "said",
    [
        b"RFB 003.003\n",  # another version has another first exchange
        b"GET / HTTP/1.1\r\n",
        b"RFB 003.008\n\x02",  # a kind of sign-in that was not offered
        HELLO + b"\xff",  # an extra message (x11vnc knows some that act)
        HELLO + b"\x07",
        HELLO + struct.pack(">BxH", 2, 5000),
        HELLO + struct.pack(">BxxxI", 6, 1 << 30),
        HELLO + struct.pack(">BxxxI", 6, 0xFFFFFFF0),  # the long clipboard form: a negative length
    ],
)
def test_anything_else_ends_the_view(said):
    with pytest.raises(screen.Ended):
        screen.WatchFilter().feed(said)


# ------------------------------------------------------------------ the program that shows the screen


def test_the_screen_program_listens_nowhere_and_takes_no_input():
    args = screen.command("/usr/bin/x11vnc", ":5", Path("/x/Xauthority"))
    # -unixsock and -rfbport 0 still opened a port on every IPv6 address (measured, x11vnc 0.9.17): stdin/stdout only
    assert "-inetd" in args and not {"-rfbport", "-unixsock", "-forever", "-loop"} & set(args)
    assert {"-viewonly", "-norc", "-nocmds", "-noremote", "-nosel", "-noclipboard"} <= set(args)
    assert "-noshm" in args  # its end is a kill: shared memory would stay behind, and it runs out
    assert args[args.index("-auth") + 1] == "/x/Xauthority"


linux = pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="Linux")


def ask(address: Path, line: bytes) -> tuple[dict, socket.socket]:
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(15)
    s.connect(str(address))
    # another user is refused before the line is read; the answer is there all the same
    with contextlib.suppress(BrokenPipeError):
        s.sendall(line)
    got = b""
    while not got.endswith(b"\n") and (b := s.recv(1)):
        got += b
    return json.loads(got or "{}"), s


@pytest.fixture
def views(tmp_path):
    """Views in a thread of its own, with a stand-in for x11vnc that writes down what reaches it."""
    heard = tmp_path / "heard"
    fake = tmp_path / "x11vnc"
    fake.write_text(f'#!/bin/sh\nprintf hello\nexec cat >> "{heard}"\n')
    fake.chmod(0o755)
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    v = screen.Views(run, lambda: (":5", run / "Xauthority"), program=lambda: str(fake))
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()

    def call(co):
        return asyncio.run_coroutine_threadsafe(co, loop).result(15)

    call(v.listen())
    v.call, v.heard = call, heard
    yield v
    call(v.stop())
    loop.call_soon_threadsafe(loop.stop)
    t.join(5)
    loop.close()


@linux
def test_only_this_user_gets_to_the_view_and_it_says_no_plainly(views, monkeypatch):
    assert stat.S_IMODE(views.address.stat().st_mode) == 0o600
    got, s = ask(views.address, b'{"mode": "control"}\n')
    assert got["ok"] is False and s.recv(1) == b""
    for odd in (b"nonsense\n", b"[]\n", b'{"mode": "watch", "view_only": false}\n', b"x" * 5000):
        got, s = ask(views.address, odd)
        assert not got.get("ok")
        s.close()
    monkeypatch.setattr(screen, "_uid", lambda _s: os.getuid() + 1)
    got, s = ask(views.address, b'{"mode": "watch"}\n')
    assert got == {"ok": False, "why": "Not for this user."}


@linux
def test_a_view_passes_pictures_down_and_no_key_up_and_ends_with_the_browser(views):
    got, s = ask(views.address, b'{"mode": "watch"}\n')
    assert got["ok"] is True and s.recv(5) == b"hello"
    s.sendall(HELLO + KEY + MOUSE + ASK)
    deadline = time.monotonic() + 10
    while (
        not (views.heard.exists() and views.heard.read_bytes().endswith(ASK)) and time.monotonic() < deadline
    ):
        time.sleep(0.05)
    assert views.heard.read_bytes() == b"RFB 003.008\n\x01\x01" + ASK
    views.call(views.end_all())
    assert s.recv(1) == b"" and views.open == 0


@linux
def test_a_view_that_ends_never_takes_the_next_caller_with_it(views):
    for _ in range(30):
        got, s = ask(views.address, b'{"mode": "watch"}\n')
        assert got["ok"] is True
        s.close()
        got, s = ask(views.address, b"[]\n")  # was reset now and then
        assert got["ok"] is False
        s.close()


@linux
def test_a_view_cancelled_while_its_program_ends_still_collects_it(views, monkeypatch):
    """The viewer left and the browser stops at the same moment: the wait was dropped, and the ended program stayed."""
    started, start = [], asyncio.create_subprocess_exec

    async def noted(*argv, **more):
        started.append(await start(*argv, **more))
        return started[-1]

    monkeypatch.setattr(screen.asyncio, "create_subprocess_exec", noted)
    got, s = ask(views.address, b'{"mode": "watch"}\n')
    assert got["ok"] is True and s.recv(5) == b"hello"

    async def cancel_again_and_again():
        (task,) = views.tasks
        while not task.done():
            task.cancel()
            await asyncio.sleep(0)
        return started[0].returncode

    assert views.call(cancel_again_and_again()) is not None
    s.close()


@linux
def test_a_fifth_viewer_waits_and_a_place_comes_free(views):
    held = [ask(views.address, b'{"mode": "watch"}\n')[1] for _ in range(screen.MAX_VIEWS)]
    got, _s = ask(views.address, b'{"mode": "watch"}\n')
    assert got["ok"] is False and "watching" in got["why"]
    held[0].close()
    deadline = time.monotonic() + 10
    while not ask(views.address, b'{"mode": "watch"}\n')[0]["ok"]:
        assert time.monotonic() < deadline
        time.sleep(0.05)


@linux
def test_without_a_screen_the_reason_comes_back(views):
    def closed():
        raise screen.NoView("No browser is open.")

    views.where = closed
    assert ask(views.address, b'{"mode": "watch"}\n')[0] == {"ok": False, "why": "No browser is open."}


# ------------------------------------------------------------------ files and settings pages


def test_the_browsers_own_settings_block_files_and_settings_pages(tmp_path):
    b = realbrowser.Browser(tmp_path)
    prefs, state = b.profile / "Default" / "Preferences", b.profile / "Local State"
    b.block_pages()
    p = json.loads(prefs.read_text())
    assert {"file://*", "chrome://*", "devtools://*", "view-source:*"} <= set(p["policy"]["url_blocklist"])
    assert json.loads(state.read_text())["select_file_dialogs"]["allowed"] is False
    # what the browser keeps there stays; what somebody changed is set again; a broken file does not open the pages
    prefs.write_text(json.dumps({"profile": {"name": "x"}, "policy": {"url_blocklist": [], "other": 1}}))
    state.write_text("{broken")
    b.block_pages()
    p = json.loads(prefs.read_text())
    assert (
        p["profile"] == {"name": "x"}
        and p["policy"]["other"] == 1
        and "file://*" in p["policy"]["url_blocklist"]
    )
    assert json.loads(state.read_text()) == {"select_file_dialogs": {"allowed": False}}
    if os.name == "posix":
        assert stat.S_IMODE(prefs.stat().st_mode) == 0o600


# ------------------------------------------------------------------ with the real browser

seen = pytest.mark.skipif(not shutil.which("x11vnc"), reason="needs x11vnc")


class Viewer:
    """A very small VNC viewer: asks for whole pictures, presses keys."""

    def __init__(self, s: socket.socket):
        self.s = s
        s.settimeout(20)
        self.f = s.makefile("rb")
        assert self.f.read(12).startswith(b"RFB 003.")
        s.sendall(b"RFB 003.008\n")
        assert 1 in self.f.read(self.f.read(1)[0])
        s.sendall(b"\x01")
        assert self.f.read(4) == bytes(4)
        s.sendall(b"\x01")
        self.w, self.h = struct.unpack(">HH", self.f.read(4))
        self.f.read(16)
        self.f.read(struct.unpack(">I", self.f.read(4))[0])
        s.sendall(struct.pack(">BxxxBBBBHHHBBBxxx", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0) + encodings(0))

    def key(self, *keys: int) -> None:
        for down, order in ((1, keys), (0, keys[::-1])):
            for k in order:
                self.s.sendall(struct.pack(">BBxxI", 4, down, k))
                time.sleep(0.02)

    def type(self, text: str) -> None:
        for c in text:
            self.key(ord(c))

    def close(self) -> None:
        self.f.close()
        self.s.close()

    def picture(self) -> bytes:
        self.s.sendall(struct.pack(">BBHHHH", 3, 0, 0, 0, self.w, self.h))
        out, left = bytearray(self.w * self.h * 4), self.w * self.h
        while left > 0:
            kind = self.f.read(1)[0]
            if kind == 2:  # a bell
                continue
            assert kind == 0
            self.f.read(1)
            for _ in range(struct.unpack(">H", self.f.read(2))[0]):
                x, y, w, h, enc = struct.unpack(">HHHHi", self.f.read(12))
                assert enc == 0
                for r in range(h):
                    at = ((y + r) * self.w + x) * 4
                    out[at : at + w * 4] = self.f.read(w * 4)
                left -= w * h
        return bytes(out)


def differs(a: bytes, b: bytes) -> float:
    n = len(a) // 4
    return sum(a[i : i + 3] != b[i : i + 3] for i in range(0, len(a), 4 * 97)) / (n / 97)


def person(folder) -> tuple[Viewer, subprocess.Popen]:  # noqa: F811
    """A viewer that may type (the control part comes later): the test's own, straight on the screen."""
    st = paths.read_state(folder)
    mine, its = socket.socketpair()
    argv = [a for a in screen.command("x11vnc", st["screen"], folder / "Xauthority") if a != "-viewonly"]
    p = subprocess.Popen(argv, stdin=its, stdout=its, stderr=subprocess.DEVNULL)
    its.close()
    return Viewer(mine), p


CTRL, ENTER = 0xFFE3, 0xFF0D


def page_now(raw) -> str:
    """The text of the pages the browser itself put up instead of the one asked for."""
    return " ".join(t.inner_text("body") for t in raw.contexts[0].pages if t.url.startswith("chrome-error:"))


@real
@seen
def test_watching_the_real_screen(up, site):  # noqa: F811
    e = up.attach(A)
    with _pw() as p:
        with pytest.raises(shared.Refused, match="No browser is open"):
            screen.connect(up.ws)
        page = p.chromium.connect_over_cdp(e).contexts[0].new_page()
        page.goto(site + "/")
        page.set_content("<body style='background:#f00;margin:0'><input autofocus id=i>")
        page.bring_to_front()
        page.focus("#i")
        v = Viewer(screen.connect(up.ws))
        assert (v.w, v.h) == (1280, 800)
        page.wait_for_timeout(500)
        got = v.picture()
        assert got[(600 * 1280 + 600) * 4 :][:3] == b"\x00\x00\xff"  # red, as blue-green-red
        v.type("watch")
        v.picture()
        page.wait_for_timeout(300)
        assert page.input_value("#i") == ""
        other, proc = person(up.folder)
        other.type("person")  # the same keys do arrive from a viewer that may type: the test can fail
        page.wait_for_function("document.querySelector('#i').value === 'person'", timeout=10_000)
        other.close()
        proc.wait(10)
        # nothing of it listens on the network
        pids = {f"pid={x}," for x in realbrowser._procs_with(str(up.folder / "Xauthority"))}
        tcp = subprocess.run(["ss", "-ltnp"], capture_output=True, text=True, check=True).stdout
        assert len(pids) == 2 and not [x for x in tcp.splitlines() if any(q in x for q in pids)]
        # nor does it hold shared memory, which its end (a kill) would leave behind (the 5th word: who made it)
        made = {ln.split()[4] for ln in Path("/proc/sysvipc/shm").read_text().splitlines()[1:]}
        assert not [x for x in made if f"pid={x}," in pids]
        assert shared.stop(up.ws)
        with pytest.raises((AssertionError, IndexError, OSError, struct.error)):
            for _ in range(20):
                v.picture()
    assert _procs(up.folder) == []


@real
@seen
def test_a_person_at_the_keyboard_opens_no_files_and_no_settings(up, site):  # noqa: F811
    e = up.attach(A)
    with _pw() as p:
        c = p.chromium.connect_over_cdp(e).contexts[0]
        page = c.new_page()
        page.goto(site + "/")
        page.bring_to_front()
        assert shared.status(up.ws)["view"] is True
        port = next(
            w.split("=")[1]
            for w in Path(f"/proc/{_main_pid(up.folder)}/cmdline").read_text().replace("\0", " ").split()
            if w.startswith("--remote-debugging-port=")
        )
        with p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}") as raw:  # the test looks behind the door
            you, proc = person(up.folder)
            for url in ("file:///etc/hostname", "chrome://settings", "chrome://version"):
                you.key(CTRL, ord("l"))
                you.type(url)
                you.key(ENTER)
                page.wait_for_timeout(1000)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as r:
                    assert any(t["url"].startswith(url) for t in json.load(r)), (
                        url
                    )  # it was typed and refused
                assert "This page is blocked" in page_now(raw), url
            you.key(CTRL, ord("l"))
            you.type(site + "/")
            you.key(ENTER)
            page.wait_for_timeout(1000)
            before = you.picture()
            for letter in "os":  # open a file, save the page: a window with this computer's folders
                you.key(CTRL, ord(letter))
                page.wait_for_timeout(1500)
                assert differs(before, you.picture()) < 0.1, letter
            you.close()
            proc.wait(10)
