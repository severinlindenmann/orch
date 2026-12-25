"""A helper's call waits for the person to sign in again (ORCH-4619): the door, the notices, the phone."""

import json
import os
import threading
import time

import pytest
from test_mcpdoor import (  # noqa: F401 - fixtures
    Reply,
    _oauth,
    ask,
    door,
    ok,
    seen,
    tool,
    web,
    ws,
)

from orch import mcpdoor_up, mcpsignin, mcpwaits


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(mcpdoor_up, "WAIT_LOOK", 0.02)
    monkeypatch.setattr(mcpdoor_up.mcpdoor, "KEEPALIVE", 0.05)
    told = []
    monkeypatch.setattr(mcpwaits, "tell_phone", lambda *a: told.append(a))
    return told


def _signed_out(ws, token="at-11111111"):  # noqa: F811
    """The service says no and there is no right to renew: only a person can sign in again."""
    _oauth(ws)
    rec = mcpsignin.read(ws, "docs")
    mcpsignin._save(ws, {**rec, "access_token": token, "refresh_token": None})


def _sign_in(ws):  # noqa: F811
    t = mcpsignin.target(ws, "docs")
    new = {"access_token": "at-99999999", "refresh_token": None, "expires_at": int(time.time()) + 3600}
    mcpsignin.save_oauth(ws, t, new, mcpsignin.read(ws, "docs")["oauth"])


def _only_new(m, u, h, b):
    return Reply(200, ok(b)) if h.get("Authorization", "").endswith("99999999") else Reply(401)


def _until(check):
    end = time.time() + 5
    while time.time() < end:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError("never happened")


def test_the_calls_wait_and_go_on_once_the_person_signed_in(ws, door, web, quick):  # noqa: F811
    _signed_out(ws)
    web(_only_new)
    out = []
    ts = [threading.Thread(target=lambda: out.append(ask(door, "docs", tool("read")))) for _ in "ab"]
    for t in ts:
        t.start()
    _until(lambda: mcpwaits.rows(ws))
    (row,) = mcpwaits.rows(ws)
    assert row["name"] == "docs" and row["label"] == "Docs"
    assert row["waits"][0]["ticket"] == door.tid and row["waits"][0]["waiting"] is True
    time.sleep(0.2)
    assert not out  # both still wait
    _sign_in(ws)
    for t in ts:
        t.join(5)
    assert [o[1][0]["result"] for o in out] == [{"content": []}] * 2
    assert mcpwaits.rows(ws) == [] and not list(mcpwaits.folder(ws).glob("*"))
    _until(lambda: quick)
    assert len(quick) == 1  # one push for both


def test_the_look_at_a_new_tool_waits_too(ws, door, web):  # noqa: F811
    """A tool orch has not seen in the server's list yet is looked up before the call (ORCH-4670)."""
    _signed_out(ws)
    door.upstreams["docs"]._whole = False

    def answer(m, u, h, b):
        if b and b.get("method") == "tools/list" and h.get("Authorization", "").endswith("99999999"):
            return Reply(200, {"jsonrpc": "2.0", "id": b["id"], "result": {"tools": [{"name": "read"}]}})
        return _only_new(m, u, h, b)

    web(answer)
    out = []
    t = threading.Thread(target=lambda: out.append(ask(door, "docs", tool("read"))))
    t.start()
    _until(lambda: mcpwaits.rows(ws))
    assert not out
    _sign_in(ws)
    t.join(5)
    assert out[0][1][-1]["result"] == {"content": []}


def test_after_the_time_the_helper_goes_on_and_does_not_wait_again(ws, door, web, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mcpwaits, "WAIT", 0.3)
    _signed_out(ws)
    web(_only_new)
    got = ask(door, "docs", tool("read"))[1][0]
    assert "needs a person to sign in again" in json.dumps(got) and "at-1111" not in json.dumps(got)
    assert mcpwaits.rows(ws)[0]["waits"][0]["waiting"] is False  # the notice stays, in other words
    # a second wait would take 30 s; a slow computer alone never needs that long
    monkeypatch.setattr(mcpwaits, "WAIT", 30)
    began = time.monotonic()
    ask(door, "docs", tool("read"))
    assert time.monotonic() - began < 15
    _sign_in(ws)
    assert mcpwaits.rows(ws) == []
    assert ask(door, "docs", tool("read"))[1][0]["result"] == {"content": []}


def test_only_a_tool_call_waits(ws, door, web):  # noqa: F811
    _signed_out(ws)
    web(_only_new)
    listing = {"jsonrpc": "2.0", "id": 5, "method": "tools/list"}
    assert "sign-in ran out" in json.dumps(ask(door, "docs", listing)[1])
    assert mcpwaits.rows(ws) == []


def test_a_run_that_ends_ends_the_wait(ws, door, web):  # noqa: F811
    _signed_out(ws)
    web(_only_new)

    def call():
        try:
            ask(door, "docs", tool("read"))
        except Exception:  # noqa: BLE001 - its connection is closed
            pass

    t = threading.Thread(target=call)
    t.start()
    _until(lambda: mcpwaits.rows(ws))
    door.close()
    t.join(5)
    assert not t.is_alive()
    (row,) = mcpwaits.rows(ws)
    assert row["waits"][0]["waiting"] is False
    assert row["waits"][0]["until"] <= time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())  # not in the future


def test_a_finished_or_missing_ticket_has_no_row(ws, door):  # noqa: F811
    from orch import tickets

    _signed_out(ws)
    mcpsignin._save(ws, {**mcpsignin.read(ws, "docs"), "state": mcpsignin.AGAIN})
    mcpwaits.begin(ws, "r_x", "docs", "t_gone00", time.time() + 100)
    assert mcpwaits.rows(ws) == []
    mcpwaits.begin(ws, "r_y", "docs", door.tid, time.time() + 100)
    assert len(mcpwaits.rows(ws)) == 1
    p = (
        tickets.path_of(ws, door.tid)
        if hasattr(tickets, "path_of")
        else ws / ".orch/tickets" / f"{door.tid}.json"
    )
    p.write_text(json.dumps({**json.loads(p.read_text()), "status": "done"}))
    assert mcpwaits.rows(ws) == []


def test_a_made_up_record_shows_nothing(ws, door):  # noqa: F811
    _oauth(ws)
    mcpwaits.begin(ws, "r_x", "docs", door.tid, time.time() + 100)
    mcpwaits.begin(ws, "r_x", "nowhere", door.tid, time.time() + 100)
    (mcpwaits.folder(ws) / "bad.json").write_text("[1")
    assert mcpwaits.rows(ws) == []  # docs is signed in, nowhere is no server


def test_the_push_names_the_service_the_time_and_the_ticket(ws, door, monkeypatch):  # noqa: F811
    from orch import addons, notify, phone_view, relay, tickets

    monkeypatch.undo()
    sent = []
    monkeypatch.setattr(addons, "active", lambda root: ["relay"])
    monkeypatch.setattr(phone_view, "_paired", lambda root: ["ph_1"])
    monkeypatch.setattr(notify, "may_send", lambda *a, **k: notify.SEND)
    monkeypatch.setattr(
        relay, "_message", lambda root, to, kind, body, ticket=None: sent.append((to, body, ticket))
    )
    until = time.time() + 300
    assert mcpwaits.tell_phone(ws, "docs", door.tid, until)
    key = tickets.load(ws, door.tid)["key"]
    at = time.strftime("%H:%M", time.localtime(until))
    text = f"Docs: sign in again. A helper waits until {at}: {key}"
    assert sent == [("phones", {"text": text}, door.tid)]
    monkeypatch.setattr(notify, "may_send", lambda *a, **k: notify.SKIP)
    assert not mcpwaits.tell_phone(ws, "docs", door.tid, until)


def test_a_service_that_says_no_early_needs_the_person(ws, door, web):  # noqa: F811
    _signed_out(ws)
    t = mcpsignin.target(ws, "docs")
    assert mcpsignin.usable(ws, "docs", t)[0]["access_token"] == "at-11111111"
    assert mcpsignin.usable(ws, "docs", t, refused="at-11111111")[0] is None
    assert mcpsignin.read(ws, "docs")["state"] == mcpsignin.AGAIN


def test_it_is_one_thing_of_the_blocked_count(ws, door):  # noqa: F811
    from orch import counts

    _signed_out(ws)
    mcpsignin._save(ws, {**mcpsignin.read(ws, "docs"), "state": mcpsignin.AGAIN})
    before = counts.now(ws)["blocked"]["count"]
    mcpwaits.begin(ws, "r_x", "docs", door.tid, time.time() + 100)
    got = counts.now(ws)["blocked"]
    assert got["count"] == before + 1
    assert {"kind": "signin", "name": "docs", "text": "Docs needs you to sign in again."} in got["items"]


def test_a_broken_record_never_stops_a_sign_out(ws, door):  # noqa: F811
    _oauth(ws)
    d = mcpwaits.folder(ws)
    d.mkdir(parents=True, exist_ok=True)
    base = {"schema": mcpwaits.SCHEMA, "server": "docs", "run": "r", "ticket": door.tid, "left": False}
    for n, until in enumerate((10**400, float("nan"), float("inf"), True, -1, time.time() + 1e9)):
        (d / f"{n}.json").write_text(json.dumps({**base, "until": until}))
    (d / "deep.json").write_text("[" * 200_000)
    (d / "folder.json").mkdir()
    if hasattr(os, "mkfifo"):
        os.mkfifo(d / "pipe.json")
        (d / "link.json").symlink_to(d / "0.json")
    assert mcpwaits.rows(ws) == []
    if os.path.isdir("/dev/fd"):  # nothing stays open, however often the page looks
        before = len(os.listdir("/dev/fd"))
        for _ in range(50):
            mcpwaits.rows(ws)
        assert len(os.listdir("/dev/fd")) < before + 50
    assert mcpsignin.forget(ws, "docs") is True
    assert mcpsignin.read(ws, "docs") is None


def _again(ws):  # noqa: F811
    mcpsignin._save(ws, {**mcpsignin.read(ws, "docs"), "state": mcpsignin.AGAIN})


def test_when_it_runs_out_a_second_time_a_call_waits_again(ws, door, web, monkeypatch, quick):  # noqa: F811
    monkeypatch.setattr(mcpwaits, "WAIT", 0.3)
    _signed_out(ws)
    web(_only_new)
    ask(door, "docs", tool("read"))  # nobody came
    _sign_in(ws)
    assert ask(door, "docs", tool("read"))[1][0]["result"] == {"content": []}
    _again(ws)
    began = time.monotonic()
    ask(door, "docs", tool("read"))
    assert time.monotonic() - began >= 0.3
    _until(lambda: len(quick) == 2)


def test_a_helper_that_hangs_up_and_asks_again_goes_on_with_the_same_wait(ws, door, web, quick):  # noqa: F811
    _signed_out(ws)
    _again(ws)
    up = door.upstreams["docs"]

    def gone():
        raise OSError

    with pytest.raises(OSError):
        up.wait_signin(gone)
    assert mcpwaits.rows(ws)[0]["waits"][0]["waiting"] is False  # nobody waits now, and the page says so
    got = []
    t = threading.Thread(target=lambda: got.append(up.wait_signin(lambda: None)))
    t.start()
    _until(lambda: mcpwaits.rows(ws)[0]["waits"][0]["waiting"])
    _sign_in(ws)
    t.join(5)
    assert got[0]["access_token"] == "at-99999999" and len(quick) == 1


def test_a_sign_out_ends_the_wait(ws, door, web):  # noqa: F811
    _signed_out(ws)
    web(_only_new)
    out = []
    t = threading.Thread(target=lambda: out.append(ask(door, "docs", tool("read"))))
    t.start()
    _until(lambda: mcpwaits.rows(ws))
    mcpsignin.forget(ws, "docs")
    t.join(5)
    assert out and mcpwaits.rows(ws) == [] and not list(mcpwaits.folder(ws).glob("*"))


def test_after_a_stream_the_same_connection_answers_the_next_request(ws, door, web):  # noqa: F811
    import http.client

    _signed_out(ws)
    web(lambda m, u, h, b: Reply(401) if m == "POST" else Reply(405))
    c = http.client.HTTPConnection("127.0.0.1", door.http.server_address[1], timeout=10)
    h = {"Authorization": f"Bearer {door.key}", "Accept": "application/json, text/event-stream"}
    c.request("POST", "/docs", json.dumps(tool("read")).encode(), h)
    r = c.getresponse()
    assert r.getheader("Content-Type").startswith("text/event-stream")
    mcpsignin.forget(ws, "docs")  # ends the wait once the stream is open, however slow the computer is
    assert b"data: " in r.read()
    for method in ("DELETE", "GET"):
        c.request(method, "/docs", headers=h)
        r = c.getresponse()
        r.read()
        assert r.status >= 400
    c.close()
