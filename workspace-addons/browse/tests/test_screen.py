"""The live view against the workspace's real browser on its own screen (ORCH-4536 c3, one way with the Mac since
ORCH-7005) and the pages it never opens (c6). The socket rules are in test_screencast.py. The real browser needs Linux,
Xvfb and a full Chromium, and is skipped elsewhere."""

import contextlib
import json
import os
import socket
import stat
import struct
import threading
import time
from pathlib import Path

import pytest
from test_real_browser import A, _main_pid, _procs, _pw, folder, real, site, up  # noqa: F401 - fixtures

from orch_browse import realbrowser, screen, screencast, shared


def until(what, seconds=15.0):
    deadline = time.monotonic() + seconds
    while not (got := what()):
        assert time.monotonic() < deadline
        time.sleep(0.1)
    return got


def _jpeg_size(data: bytes) -> tuple[int, int]:
    at = 2
    while at < len(data):
        marker, length = data[at + 1], struct.unpack(">H", data[at + 2 : at + 4])[0]
        if marker in (0xC0, 0xC2):
            h, w = struct.unpack(">HH", data[at + 5 : at + 9])
            return w, h
        at += 2 + length
    raise AssertionError("no size in the picture")


class Viewer:
    """The dashboard's end of a view: hears pictures and what goes with them, says what the person does."""

    def __init__(self, s: socket.socket):
        self.s = s
        s.settimeout(None)
        self.pictures, self.tabs, self.front, self.shown, self.size, self.over = 0, [], "", "", None, False
        threading.Thread(target=self._hear, daemon=True).start()

    def _hear(self) -> None:
        f = self.s.makefile("rb")
        with contextlib.suppress(OSError, ValueError, struct.error):
            while head := f.read(4):
                n = struct.unpack(">I", head)[0]
                data = f.read(n & ~screencast.TEXT)
                if n & screencast.TEXT:
                    said = json.loads(data)
                    self.shown = said.get("shown", self.shown)
                    if "tabs" in said:
                        self.tabs, self.front = said["tabs"], said["front"]
                elif data:
                    assert data.startswith(b"\xff\xd8")  # a JPEG
                    self.size, self.pictures = _jpeg_size(data), self.pictures + 1
        self.over = True

    def ready(self) -> "Viewer":
        """The person's page is drawn: it takes input now."""
        until(lambda: self.front and self.shown == self.front and self.size)
        time.sleep(0.8)  # a page that came up by itself takes nothing for a moment in the dashboard
        return self

    def put(self, *events) -> None:
        w, h = self.size
        line = {"at": self.front, "w": w, "h": h, "events": list(events)}
        self.s.sendall(json.dumps(line).encode() + b"\n")

    def type(self, text: str) -> None:
        self.put({"t": "text", "text": text})

    def key(self, name: str, mod: int = 0) -> None:
        self.put(*({"t": "key", "type": t, "key": name, "mod": mod} for t in ("down", "up")))

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.s.shutdown(socket.SHUT_RDWR)
        self.s.close()


@contextlib.contextmanager
def behind_the_door(up, p):  # noqa: F811
    """The browser itself, past orch's door: how a test looks at the person's page."""
    words = Path(f"/proc/{_main_pid(up.folder)}/cmdline").read_text().replace("\0", " ").split()
    port = next(w.split("=")[1] for w in words if w.startswith("--remote-debugging-port="))
    raw = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
    try:
        yield raw
    finally:
        raw.close()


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


@real
def test_watching_shows_each_helper_tab_and_types_nothing(up, site):  # noqa: F811
    e = up.attach(A)
    with _pw() as p:
        with pytest.raises(shared.Refused, match="No browser is open"):
            screen.connect(up.ws)
        context = p.chromium.connect_over_cdp(e).contexts[0]
        behind = context.new_page()
        behind.goto(site + "/")
        behind.set_content("<body style='background:#f00;margin:0'><input autofocus id=i>")
        ahead = context.new_page()  # the first tab is now one in the background of the browser's screen
        ahead.goto(site + "/")
        assert shared.status(up.ws)["view"] is True
        v = Viewer(screen.connect(up.ws, ticket=A))
        until(lambda: v.pictures)
        behind.goto(site + "/")  # used last: the view follows to it and it draws, although it is behind
        seen = v.pictures
        behind.evaluate("document.body.style.background = 'lime'")
        until(lambda: v.pictures > seen)
        assert v.size and not v.tabs and not v.over
        v.s.sendall(b"x")  # a watcher that says anything is ended
        until(lambda: v.over)
        assert behind.evaluate("document.body.innerText.includes('x')") is False
        v.close()
        v = Viewer(screen.connect(up.ws))
        until(lambda: v.pictures)
        assert shared.stop(up.ws)
        until(lambda: v.over)
    assert _procs(up.folder) == []


@real
def test_the_persons_page_opens_no_files_and_no_settings(up, site):  # noqa: F811
    e = up.attach(A)
    with _pw() as p:
        page = p.chromium.connect_over_cdp(e).contexts[0].new_page()
        page.goto(site + "/")
        you = Viewer(screen.connect(up.ws, {"page": "p1", "ticket": A, "who": "Anna", "move": False})).ready()
        with behind_the_door(up, p) as raw:
            theirs = [t for t in raw.contexts[0].pages if t.url == site + "/"][-1]
            for url in ("file:///etc/hostname", "chrome://version"):
                with pytest.raises(Exception, match="ERR_BLOCKED_BY_ADMINISTRATOR"):
                    theirs.goto(url)
                theirs.wait_for_timeout(1000)  # the refusal's own page is still loading
                theirs.goto(site + "/")
                theirs.wait_for_timeout(1000)
        you.close()
