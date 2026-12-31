"""Locked mode (ORCH-4538): a person's switch that gives each ticket the walled browser again and keeps the shared one
off. What the walled browser itself lets through: test_wall_local.py, test_wall_linux.py (they run in locked mode)."""

# ruff: noqa: F811 - the fixtures of test_real_browser.py, imported by name
import contextlib
import io
import json
import os
import sys
import threading
import time

import pytest
from test_real_browser import A, _pw, _Site, folder, real, site, up  # noqa: F401 - fixtures

from orch_browse import cli, paths, realbrowser, shared, use


@pytest.fixture
def linux(monkeypatch):
    """The computer has the shared browser; nothing really starts."""
    monkeypatch.setattr(realbrowser, "supported", lambda: True)
    monkeypatch.setattr(shared, "_services", lambda *_a: None)
    monkeypatch.setattr(shared, "_spawn", lambda *_a: pytest.fail("the shared browser was started"))


def run(capsys, *argv):
    code = cli.main([*argv])
    return code, capsys.readouterr().out


def test_no_file_is_off_and_an_unreadable_one_is_on(ws, folder):
    f = folder / "locked.json"
    assert not shared.locked(ws)
    for text, on in (
        ('{"locked": true}', True),
        ('{"locked": false}', False),
        ('{"locked": 0}', True),
        ("{}", True),
        ("[]", True),
        ("", True),
    ):
        f.write_text(text)
        assert shared.locked(ws) is on, text


def test_the_switch_is_not_in_the_workspace(ws, folder):
    shared.set_locked(ws, True)
    assert not [p for p in ws.rglob("*") if "locked" in p.name]


def test_every_way_into_the_shared_browser_is_closed(ws, folder, linux, capsys, monkeypatch):
    shared.new_key(folder, A, "r1")
    shared.set_locked(ws, True)
    assert shared.read_keys(folder) == {} and not use.on(ws)
    monkeypatch.setattr(use, "command", lambda *_a: pytest.fail("the shared browser was used"))
    for argv in (["real", "start"], ["real", "attach", "--ticket", A]):
        code, out = run(capsys, *argv)
        assert code == 2 and "Locked mode is on" in out
    monkeypatch.setattr(shared, "Server", lambda *_a: pytest.fail("the shared browser was started"))
    assert shared.serve(ws) == 0  # no failure, or the service tool starts it again and again
    code, out = run(capsys, "open", "https://example.com", "--ticket", A)
    assert code == 2 and "site list is empty" in out  # the walled browser answers
    code, out = run(capsys, "fill", "1", "x", "--ticket", A)
    assert code == 2 and "Locked mode is on" in out
    assert "list is empty" in json.loads(run(capsys, "rules", "now")[1])["line"]
    shared.set_locked(ws, False)
    assert use.on(ws) and "any web page" in json.loads(run(capsys, "rules", "now")[1])["line"]


def test_the_kept_logins_can_all_be_forgotten_and_nothing_starts(ws, folder, linux, capsys):
    import sqlite3

    from orch_browse import signins

    default = folder / "profile" / "Default"
    default.mkdir(parents=True)
    with contextlib.closing(sqlite3.connect(default / "Cookies")) as db:
        db.execute("CREATE TABLE cookies (host_key TEXT, is_httponly INTEGER)")
        db.execute("INSERT INTO cookies VALUES ('.example.com', 1)")
        db.commit()
    signins.write_visited(folder, ["https://example.com"])
    shared.set_locked(ws, True)
    assert json.loads(run(capsys, "signins", "--json")[1]) == {"sites": ["example.com"]}
    code, out = run(capsys, "signins", "forget", "example.com")  # needs the browser itself, and that is off
    assert code == 2 and "Forget all of them" in out and default.exists()
    if sys.platform != "win32":
        held = paths.broker_lock(folder)  # the browser is still ending
        code, out = run(capsys, "signins", "forget", "--all")
        os.close(held)
        assert code == 2 and "still closing" in out and default.exists()
    code, out = run(capsys, "signins", "forget", "--all")
    assert code == 0 and not default.exists() and shared.locked(ws)


def test_a_start_that_waited_while_it_was_turned_on_starts_nothing(ws, folder, linux, monkeypatch):
    asked = iter([False, True])
    monkeypatch.setattr(shared, "locked", lambda _root: next(asked))
    with pytest.raises(shared.Refused, match="Locked mode"):
        shared.ensure(ws)


def test_no_key_is_given_and_nothing_served_when_it_is_turned_on_meanwhile(ws, folder, linux, monkeypatch):
    def ensure(_root):  # the switch falls right after the caller got the port
        shared.set_locked(ws, True)
        return 4242

    monkeypatch.setattr(shared, "ensure", ensure)
    with pytest.raises(shared.Refused, match="Locked mode"):
        shared.attach(ws, A)
    assert shared.read_keys(folder) == {}
    asked = iter([False, True])
    monkeypatch.setattr(shared, "locked", lambda _root: next(asked))
    monkeypatch.setattr(shared, "Server", lambda *_a: pytest.fail("the shared browser was started"))
    assert shared.serve(ws) == 0
    os.close(paths.broker_lock(folder))  # and its lock is free again


def test_a_shared_browser_that_still_runs_ends_by_itself(ws, folder):
    import asyncio

    async def go():
        server = shared.Server(ws, folder, False)
        try:
            (folder / "locked.json").write_text('{"locked": true}')
            with pytest.raises(shared.Refused, match="Locked mode"):
                await server.ensure_browser()
            await server.tick(1)
            return server.stopping.is_set()
        finally:
            server.filter.stop()

    assert asyncio.run(go())


@pytest.mark.skipif(sys.platform == "win32", reason="the shared browser is not on Windows")
def test_on_is_said_only_when_the_shared_browser_has_ended(ws, person, monkeypatch):
    folder = shared.home(ws)
    shared.set_locked(ws, False)
    held = paths.broker_lock(folder)
    t = threading.Timer(1, lambda: os.close(held))
    t.start()
    t0 = time.monotonic()
    shared.set_locked(ws, True)
    assert time.monotonic() - t0 > 0.7
    shared.set_locked(ws, False)
    shared.new_key(folder, A)
    held = paths.broker_lock(folder)
    monkeypatch.setattr(shared, "ENDED_SECONDS", 0.5)
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    assert cli.main(["locked", "on", "--by", "human:Anna"]) == 2
    os.close(held)
    assert "has not ended yet" in out.getvalue() and shared.locked(ws)
    assert shared.read_keys(folder) == {}  # no key comes back when it is turned off again
    assert person() == [("Locked mode turned on", "human:Anna")]


def test_the_browser_tools_answer_without_a_tool(ws, folder, linux, monkeypatch, capsys):
    shared.set_locked(ws, True)
    monkeypatch.setattr(shared.os, "execve", lambda *_a: pytest.fail("the browser tools were started"))
    asks = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": {"name": "browser_navigate"}},
    ]
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(json.dumps(a) + "\n" for a in asks) + "not json\n"))
    assert shared.mcp(ws, A) == 0
    first, tools, call = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert (
        first["result"]["protocolVersion"] == "2025-03-26"
        and "orch browse" in first["result"]["instructions"]
    )
    assert tools["result"] == {"tools": []} and "Locked mode is on" in call["error"]["message"]


def test_the_persons_own_browser_is_never_the_shared_one(ws, folder, linux, monkeypatch):
    monkeypatch.setattr(use, "command", lambda *_a: pytest.fail("the shared browser was used"))
    assert use.on(ws)
    code, out = cli._browser(ws, paths.OWN_RUN, "open", ["https://example.com"])
    assert code == 2 and "site list is empty" in out


# ------------------------------------------------------------------ who may switch it


@pytest.fixture
def person(ws, core, linux):
    from orch import rulelog

    return lambda: [(r["what"], r["by"]) for r in rulelog.read(ws, area="web")]


def test_a_person_turns_it_on_and_off_and_the_rules_log_has_it(ws, person, capsys):
    shared.set_locked(ws, False)
    assert "off" in run(capsys, "locked")[1]
    code, out = run(capsys, "locked", "on", "--by", "human:Anna")
    assert code == 0 and "Locked mode is on" in out and shared.locked(ws)
    assert json.loads(run(capsys, "locked", "--json")[1]) == {"locked": True, "changes": True}
    run(capsys, "locked", "on", "--by", "human:Anna")  # nothing new, no second line
    code, out = run(capsys, "locked", "off", "--by", "human:Anna")
    assert code == 0 and not shared.locked(ws)
    assert person() == [("Locked mode turned off", "human:Anna"), ("Locked mode turned on", "human:Anna")]


@pytest.mark.parametrize("to", ["on", "off"])
@pytest.mark.parametrize("env", [{"ORCH_RUN": "r1"}, {"CLAUDECODE": "1"}, {}])
def test_no_helper_and_no_unnamed_script_switches_it(ws, person, capsys, monkeypatch, env, to):
    shared.set_locked(ws, to == "off")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    by = ["--by", "human:Anna"] if env else []  # a helper that gives a person's name stays a helper
    code, out = run(capsys, "locked", to, *by)
    assert code == 2 and "Only a person" in out
    assert shared.locked(ws) is (to == "off") and person() == []


def test_where_there_is_no_shared_browser_it_says_so(ws, person, capsys, monkeypatch):
    monkeypatch.setattr(realbrowser, "supported", lambda: False)
    code, out = run(capsys, "locked")
    assert code == 0 and "changes nothing on this computer" in out


# ------------------------------------------------------------------ with the real shared browser


@real
def test_turning_it_on_ends_a_running_browser_and_off_brings_the_sign_in_back(ws, up, site):
    with _pw() as p:
        browser = p.chromium.connect_over_cdp(up.attach(A))
        page = browser.contexts[0].new_page()
        page.goto(site + "/signin")
        port = shared.health(up.folder)
        assert port
        shared.set_locked(ws, True)
        deadline = time.monotonic() + 10
        while browser.is_connected() and time.monotonic() < deadline:
            with contextlib.suppress(Exception):  # the page goes while this waits: that is the point
                page.wait_for_timeout(100)
        assert not browser.is_connected()
    from test_real_browser import _procs

    assert shared.health(up.folder) is None and _procs(up.folder) == []
    with pytest.raises(shared.Refused, match="Locked mode"):
        shared.attach(ws, A)
    shared.set_locked(ws, False)
    with _pw() as p:
        page = p.chromium.connect_over_cdp(up.attach(A)).contexts[0].new_page()
        page.goto(site + "/")
        assert "session=1" in page.inner_text("#c")


def test_a_helper_uses_its_own_tickets_browser_only_in_locked_mode_too(ws, monkeypatch):
    from orch_browse import channel

    shared.set_locked(ws, True)
    monkeypatch.setattr(cli, "_in_helper", lambda: True)
    monkeypatch.setattr(cli, "_ticket", lambda _root, ref: ref)
    monkeypatch.setenv("ORCH_TICKET", A)
    with monkeypatch.context() as m:
        m.setattr(channel, "call", lambda *_a, **_k: pytest.fail("the other ticket's browser was asked"))
        for cmd in ("status", "read", "close", "open"):
            assert cli._browser(ws, "t_other1", cmd, []) == (
                2,
                "A helper uses the browser for its own ticket only.",
            )
    assert cli._browser(ws, A, "status", [])[0] == 0


def test_with_all_sites_on_it_never_speaks_of_a_list(ws, folder, linux, capsys, monkeypatch):
    shared.set_locked(ws, True)
    assert "only reads the sites on its list" in run(capsys, "locked")[1]
    monkeypatch.setattr(paths, "all_sites", lambda root, tid=None: "workspace")
    said = run(capsys, "locked")[1]
    assert "opens any site, to read only" in said and "list" not in said
