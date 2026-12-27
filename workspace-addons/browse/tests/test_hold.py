"""Who controls the workspace's one browser (hold.py, ORCH-4536 c5): the rules without a browser first, then a person and a
helper at the real one (Linux, Xvfb, x11vnc, a full Chromium; skipped elsewhere)."""

import asyncio
import json
import struct
import threading
import time

import pytest
from test_real_browser import A, _pw, _Site, folder, real, site, up  # noqa: F401 - fixtures
from test_screen import ENTER, HELLO, KEY, MOUSE, Viewer, clip, seen

from orch_browse import hold, paths, screen, shared, takeover
from orch_browse.door import Door

# ------------------------------------------------------------------ what the view in control may say


def test_control_passes_keys_and_mouse_never_the_clipboard_and_lets_go():
    f = screen.ControlFilter()
    assert f.feed(HELLO + KEY + MOUSE + clip(b"secret")) == b"RFB 003.008\n\x01\x01" + KEY + MOUSE
    assert f.releases() == struct.pack(">BBxxI", 4, 0, ord("a")) + struct.pack(">BBHH", 5, 0, 10, 10)
    assert f.releases() == b""


def test_a_letter_the_keyboard_does_not_have_is_named_before_it_is_pressed():
    def key(k, down=1):
        return struct.pack(">BBxxI", 4, down, k)

    f = screen.ControlFilter()
    typed = key(ord("a")) + key(0xF6) + key(0xF6, 0) + key(ENTER) + key(0x0100_20AC)
    assert f.feed(HELLO + typed).endswith(typed)  # what was typed goes on as it was
    assert f.ahead() == key(0xF6, 0) + key(0x0100_20AC, 0) and f.ahead() == b""
    f.feed(key(0xF6))
    assert f.ahead() == b""  # once a view


def test_only_the_view_in_control_starts_without_viewonly():
    assert "-viewonly" in screen.command("x", ":5", paths.Path("/x"))
    args = screen.command("x", ":5", paths.Path("/x"), control=True)
    assert "-viewonly" not in args and {"-inetd", "-nosel", "-noclipboard", "-nocmds"} <= set(args)


def test_a_request_has_exactly_its_fields():
    ok = {"mode": "control", "page": "p", "ticket": "t_1", "who": "Anna", "move": False}
    assert screen._asked(json.dumps(ok).encode()) == ok
    for odd in (
        {**ok, "x": 1},
        {**ok, "move": "yes"},
        {**ok, "page": ""},
        {**ok, "who": "a" * 201},
        {"mode": "control"},
        {"do": "give"},
        {"do": 1, "page": "p", "epoch": 0},
        [],
    ):
        assert screen._asked(json.dumps(odd).encode()) is None


# ------------------------------------------------------------------ the lock


class FakeDoor:
    def __init__(self):
        self.did, self.waited, self.fail = [], {"t_helper"}, None

    async def hold(self):
        self.did.append("shut")

    async def persons_window(self, prefer="", ticket=""):
        if self.fail:
            raise self.fail
        self.did.append("window")

    async def close_persons(self):
        self.did.append("close")

    def release(self):
        self.did.append("open")


def run(test):
    async def go():
        door, lines = FakeDoor(), []
        h = hold.Hold(door, lambda t, text: lines.append((t, text)))
        await test(h, door, lines)

    asyncio.run(go())


def stay():
    return False


def test_the_helpers_wait_until_the_person_gives_back_and_both_tickets_say_who():
    async def test(h, door, lines):
        await h.take("p1", "t_opened", "Anna", False, stay)
        assert h.may("p1") and not h.may("p2") and door.did == ["shut", "window"]
        with pytest.raises(takeover.Refused):
            await h.give("p2", h.control.epoch)
        with pytest.raises(takeover.Refused):
            await h.give("p1", h.control.epoch - 1)
        await h.give("p1", h.control.epoch)
        assert h.state == "helper" and not h.may("p1") and door.did[2:] == ["close", "open"]
        await h.written()
        assert sorted(t for t, _ in lines) == ["t_helper", "t_opened"]
        assert all(x.startswith("Anna controlled the browser ") for _, x in lines)

    run(test)


def test_a_page_that_goes_away_keeps_the_helpers_waiting():
    async def test(h, door, lines):
        await h.take("p1", "t_opened", "Anna", False, stay)
        h.lost("p1")
        assert h.state == "paused" and not h.may("p1") and "open" not in door.did
        await h.give("another page", h.control.epoch)
        assert h.state == "helper" and door.did[-1] == "open"
        await h.written()
        assert len(lines) == 2  # written once, when the control ended

    run(test)


def test_control_moves_only_when_asked_and_the_old_view_ends_first():
    async def test(h, door, _lines):
        await h.take("p1", "t_opened", "Anna", False, stay)
        ended = []

        async def view():
            try:
                await asyncio.sleep(60)
            finally:
                ended.append(h.may("p2"))
                h.lost("p1")

        h.view = asyncio.create_task(view())
        await asyncio.sleep(0)
        with pytest.raises(screen.NoView, match="another page"):
            await h.take("p2", "t_opened", "Anna", False, stay)
        await h.take("p2", "t_opened", "Anna", True, stay)
        assert ended == [False] and h.may("p2") and not h.may("p1") and door.did == ["shut", "window"]

    run(test)


def test_a_take_that_fails_or_whose_page_left_lets_the_helpers_go_on():
    async def test(h, door, lines):
        door.fail = TimeoutError()
        with pytest.raises(screen.NoView):
            await h.take("p1", "t_opened", "Anna", False, stay)
        assert h.state == "helper" and door.did[-1] == "open"
        door.fail = None
        with pytest.raises(screen.NoView):
            await h.take("p1", "t_opened", "Anna", False, lambda: True)
        assert h.state == "helper" and door.did[-1] == "open"
        await h.written()
        assert not lines

    run(test)


def test_the_lease_ends_and_a_closed_browser_holds_nobody():
    async def test(h, door, _lines):
        await h.take("p1", "t_opened", "Anna", False, stay)
        e = h.control.epoch
        assert (await h.answer({"do": "renew", "page": "p1", "epoch": e}, None))["mine"] is True
        assert (await h.answer({"do": "renew", "page": "p2", "epoch": e}, None))["ok"] is False
        h.control.lease_until = time.time() - 1
        await h.tick()
        assert h.state == "paused"
        h.browser_ended()
        assert h.state == "helper" and door.did[-1] == "open"

    run(test)


def test_no_control_while_a_helpers_tab_is_still_on_its_way(monkeypatch):
    async def go():
        monkeypatch.setattr("orch_browse.door.OPENING_SECONDS", 0.1)
        door = Door(lambda _k: None, None)
        door.opening = 1
        with pytest.raises(TimeoutError):
            await door.hold()
        assert not door.theirs

    asyncio.run(go())


def test_a_helpers_page_opens_nothing_over_the_person():
    """Its planted popup closes at once and is nobody's; the person's own popup (a sign-in window) stays theirs."""

    async def go():
        door, calls = Door(lambda _k: None, None), []

        class Link:
            async def call(self, method, params=None, sid=None):
                calls.append((method, (params or {}).get("targetId")))
                return {"sessionId": "s", "result": {"value": "visible"}}

        door.link = Link()

        async def made(tid, opener=""):
            info = {"targetId": tid, "type": "page", "url": "https://x.example/", "openerId": opener}
            await door._event({"method": "Target.targetCreated", "params": {"targetInfo": info}})
            await asyncio.gather(*door.tasks)

        await made("helper")
        door.claim("helper", "t_1")
        door.free.clear()
        await made("late")  # a helper's last command still finishing: its tab has no opener
        assert not door.persons
        door.claim("late", "t_1")
        door.theirs = True
        await made("mine")
        await made("signin", "mine")
        assert door.persons == {"mine", "signin"} and not calls
        await made("planted", "helper")
        await made("planted2", "planted")
        closed = [t for m, t in calls if m == "Target.closeTarget"]
        assert closed == ["planted", "planted2"] and ("Target.activateTarget", "mine") in calls
        assert door.persons == {"mine", "signin"} and door.tabs_of("t_1") == ["helper", "late"]
        await made("later")  # Chromium answered only now
        door.claim("later", "t_1")
        await asyncio.gather(*door.tasks)
        assert door.persons == {"mine", "signin"} and ("Target.closeTarget", "later") in calls
        calls.clear()
        await door.close_persons()  # Give back: the last page closes and no blank one takes its place
        for t in ("mine", "signin"):
            await door._event({"method": "Target.targetDestroyed", "params": {"targetId": t}})
        await asyncio.gather(*door.tasks)
        assert not [m for m, _ in calls if m == "Target.createTarget"]

    asyncio.run(go())


# ------------------------------------------------------------------ with the real browser


def control(root, page="p1", ticket=A, move=False) -> Viewer:
    return Viewer(screen.connect(root, {"page": page, "ticket": ticket, "who": "Anna", "move": move}))


def go_to(you: Viewer, address: str) -> None:
    """Into the address bar. Right after Ctrl+L it loses the first letter now and then: that is a space here, which it
    does not need."""
    you.key(0xFFE3, ord("l"))
    time.sleep(0.3)
    you.type(" " + address)
    you.key(ENTER)


def _listen(p) -> None:
    """Playwright hears of a closed connection only while it is asked something."""
    p.request.new_context().dispose()


def until(what, seconds=8.0):
    deadline = time.monotonic() + seconds
    while not (got := what()):
        assert time.monotonic() < deadline
        time.sleep(0.1)
    return got


@real
@seen
def test_a_person_types_while_the_helper_waits_and_gives_back(up, site, monkeypatch, tmp_path):  # noqa: F811
    said, orch = tmp_path / "said", tmp_path / "orch"
    orch.write_text(f'#!/bin/sh\nprintf "%s|" "$@" >> "{said}"\necho >> "{said}"\n')
    orch.chmod(0o755)
    monkeypatch.setenv("ORCH_BIN", str(orch))
    asked = []
    do_get = _Site.do_GET
    monkeypatch.setattr(_Site, "do_GET", lambda self: (asked.append(self.path), do_get(self))[1])
    e = up.attach(A)
    with _pw() as p:
        browser = p.chromium.connect_over_cdp(e)
        page = browser.contexts[0].new_page()
        page.goto(site + "/")
        page.bring_to_front()
        page.evaluate(
            "window.planted = 1; addEventListener('keydown', e => { document.title += e.key }, true)"
        )
        title = page.title()
        until(lambda: paths.read_state(up.folder).get("tickets") == [A])
        page.evaluate("onclick = () => setTimeout(() => open('/planted', 'w', 'width=600,height=500'), 3500)")
        page.mouse.click(5, 300)  # a page may open a window up to 5 s after a click; typing takes 2 s

        you = control(up.ws)
        st = screen.ask(up.ws, "state", "p1")
        assert st["state"] == "person" and st["mine"] is True
        until(lambda: not browser.is_connected() or _listen(p))  # nothing of a page reaches a helper now
        # a helper that comes back waits at the door until the person gives back
        came = []

        def come_back():
            with _pw() as q:
                again = q.chromium.connect_over_cdp(e, timeout=60_000)
                came.append([x.title() for x in again.contexts[0].pages if x.url.startswith(site)])

        waits = threading.Thread(target=come_back)
        waits.start()
        # the person's keys arrive, in a window of their own: the page the helper prepared hears none of them
        go_to(you, site + "/typed-by-anna")
        until(lambda: "/planted" in asked)  # the page did try, over the person's window
        time.sleep(1)
        assert not came
        go_to(you, site + "/still-anna")  # the person's window is in front again and has the keys
        until(lambda: "/still-anna" in asked)
        with pytest.raises(shared.Refused):  # a page that is not in control gives nothing back
            screen.ask(up.ws, "give", "p2", st["epoch"])
        assert screen.ask(up.ws, "give", "p1", st["epoch"])["state"] == "helper"
        waits.join(40)
        assert came == [[title]]  # its own page as it was; the person's pages are gone
        assert "/typed-by-anna" in asked
    line = until(lambda: said.exists() and said.read_text())
    assert line.startswith(f"log|{A}|Anna controlled the browser ") and "typed" not in line


@real
@seen
def test_a_lost_page_keeps_helpers_out_and_another_page_takes_over(up, site):  # noqa: F811
    e = up.attach(A)
    with _pw() as p:
        page = p.chromium.connect_over_cdp(e).contexts[0].new_page()
        page.goto(site + "/")
        you = control(up.ws)
        with pytest.raises(shared.Refused, match="another page"):
            control(up.ws, "p2")
        two = control(up.ws, "p2", move=True)
        with pytest.raises((AssertionError, IndexError, OSError, struct.error)):
            for _ in range(20):
                you.picture()
        two.close()
        st = until(lambda: (s := screen.ask(up.ws, "state"))["state"] == "paused" and s)
        with pytest.raises(shared.Refused):
            screen.ask(up.ws, "renew", "p2", st["epoch"])
        assert screen.ask(up.ws, "stop", "p3", st["epoch"])["state"] == "helper"
        until(lambda: shared.status(up.ws)["browser"] == "closed")
        until(lambda: paths.read_state(up.folder)["control"] == "helper")
