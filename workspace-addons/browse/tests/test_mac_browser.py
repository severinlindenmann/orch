"""The real browser's Mac rules (ORCH-6395) without a browser, on any system: how it starts, which processes are its
own, and that no helper raises its window over the person's work."""

import asyncio
import os
import socket
import sys
import types

import pytest

from orch_browse import door as g
from orch_browse import realbrowser, screen, shared


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(realbrowser, "mac", lambda: True)
    monkeypatch.setattr(realbrowser, "windows", lambda: False)
    monkeypatch.setattr(realbrowser.os, "getuid", lambda: 501, raising=False)  # Windows has none


def test_it_starts_with_no_window_and_is_never_headless(mac, tmp_path, monkeypatch):
    b = realbrowser.Browser(tmp_path)
    args = b.args("chrome", 4567, 9)
    assert args[-1] == "--no-startup-window" and "about:blank" not in args
    assert "--restore-last-session" in args and "--use-mock-keychain" in args
    assert not [a for a in args if "headless" in a]
    monkeypatch.setattr(realbrowser.shutil, "which", lambda _n: "/opt/X11/bin/Xvfb")
    b._start_screen()  # an X server on a Mac changes nothing
    b.proc = object()
    assert b.display == "" and b.screen is None and not b.headless
    assert realbrowser.system_browser() is None  # never the person's own browser


def test_its_processes_are_read_from_ps(mac, monkeypatch):
    profile = "--profile=/Users/a b/profile"  # any word; a path with a space in it
    rows = [
        f"  10 /Apps/Chrome {profile} --no-startup-window",
        f"  11 /Apps/Helper --type=gpu {profile}",
        "  12 vim",
    ]
    monkeypatch.setattr(realbrowser, "_ps", lambda *_a: rows)
    assert realbrowser._procs_with(profile, skip=" --type=") == [10]
    assert realbrowser._procs_with(profile) == [10, 11]
    assert "vim" in realbrowser.command_words(12) and realbrowser.command_words(99) is None
    assert realbrowser.command_words(None) is None


class _Link:
    def __init__(self, door):
        self.door, self.sent = door, []

    async def call(self, method, params=None, sid=None):
        self.sent.append((method, params))
        if method == "Target.createTarget":
            tid = f"t{len(self.sent)}"
            self.door.infos[tid] = {"targetId": tid, "type": "page"}
            return {"targetId": tid}
        return {"sessionId": "s1"}


def _door(own_window: bool):
    door = g.Door(lambda _k: "t_abc123", None, own_window=own_window)
    door.link = _Link(door)
    return door


def test_a_helpers_tab_stays_behind_also_after_the_person_closed_the_window():
    async def go():
        door = _door(True)
        await door.new_tab("t_abc123", {"url": "about:blank", "newWindow": True, "windowState": "normal"})
        await door.new_tab("t_abc123", {"url": "about:blank"})
        return [p for _m, p in door.link.sent]

    first, second = asyncio.run(go())
    assert first == {"url": "about:blank", **g.BEHIND}  # no window left: a minimised one
    assert second == {"url": "about:blank", "background": True}


@pytest.mark.parametrize("own_window", [True, False])
def test_no_helper_raises_the_window(own_window):
    async def go():
        door = _door(own_window)
        client = g.Client(door, types.SimpleNamespace(), "t_abc123")
        client.link = door.link
        door.owner["t1"] = "t_abc123"
        client.sessions["s1"] = None
        passed = []

        async def _pass(_back, method, _params, _sid):
            passed.append(method)

        client._pass = _pass
        await client._command({}, "Page.bringToFront", {}, "s1")
        await client._command({}, "Target.activateTarget", {"targetId": "t1"}, None)
        return passed + [m for m, _p in door.link.sent]

    sent = asyncio.run(go())
    assert sent == ([] if own_window else ["Page.bringToFront", "Target.activateTarget"])


def test_secrets_are_not_uploaded_under_another_spelling(tmp_path):
    root, folder = tmp_path / "ws", tmp_path / "home" / "browse" / "w"
    secrets = root / ".orch" / "secrets"
    for d in (secrets, folder):
        d.mkdir(parents=True)
    (secrets / "key").write_text("x")
    other = root / ".ORCH" / "Secrets" / "key"
    if not other.exists():
        pytest.skip("this disk tells upper and lower case apart")
    with pytest.raises(shared.Refused):
        shared.may_upload(root, folder, str(other))


@pytest.mark.skipif(sys.platform == "win32", reason="Unix sockets")
def test_the_socket_says_who_calls():
    a, b = socket.socketpair(socket.AF_UNIX)
    with a, b:
        assert screen._uid(a) == os.getuid()  # the signed-in sites and Forget go through it


def test_forgetting_a_site_never_raises_the_window():
    async def go():
        door = _door(True)

        async def none():
            return []

        door.cookies = none
        await door.forget("example.com", [])
        return next(p for m, p in door.link.sent if m == "Target.createTarget")

    assert asyncio.run(go()) == {"url": "about:blank", **g.BEHIND}
