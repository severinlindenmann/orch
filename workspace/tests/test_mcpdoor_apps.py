"""ORCH-4670: orch's MCP door and small apps (MCP Apps). A real small server program offers an app; a tool
answer lands in the chat of the ticket with its app page. `_send` is a fake web server for the https side."""

import http.client
import io
import json
import os
import sys
import threading
import time

import pytest
from test_mcpdoor import Reply, _admin, ask, ok, rpc, start, tool, web  # noqa: F401 - web is a fixture

from orch import mcpapps, mcpdoor, mcpdoor_up
from orch.errors import Refused

URI = "ui://weather/map"
PAGE = "<!doctype html><p>Weather ☀"
KEY = "ghp_" + "a1B2c3D4e5" * 3 + "f6G7h8"

APP_TOOLS = [
    {
        "name": "show",
        "title": "Show the weather",
        "inputSchema": {"type": "object"},
        "_meta": {"ui": {"resourceUri": URI}},
    },
    {"name": "plain"},
    {
        "name": "refresh",
        "annotations": {"readOnlyHint": True},
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {"name": "hidden", "_meta": {"ui": {"visibility": ["app"]}}},
]

# argv: a file it writes down what it gets in, and one that says how it behaves (JSON)
SERVER = r"""
import json, sys, time
out, how = sys.argv[1], json.load(open(sys.argv[2]))
def say(o):
    sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
for line in sys.stdin:
    m = json.loads(line)
    with open(out, "a") as f:
        f.write(json.dumps(m) + "\n")
    meth, p = m.get("method"), m.get("params") or {}
    if m.get("id") is None:
        continue
    if meth == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}, "resources": {}},
               "serverInfo": {"name": "w", "version": "1"}}
    elif meth == "tools/list":
        if how.get("slow_list"):
            time.sleep(how["slow_list"])
        at = int(p.get("cursor") or 0)
        if how.get("list_error"):
            say({"jsonrpc": "2.0", "id": m["id"], "error": {"code": how["list_error"], "message": "no"}})
            continue
        res = {"tools": how["tools"][at:at + 2]}
        if at + 2 < len(how["tools"]):
            res["nextCursor"] = str(at + 2)
    elif meth == "resources/read":
        if how.get("noise"):
            say({"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "for the helper"}})
        res = {"contents": how["contents"]}
    elif meth == "tools/call":
        res = how.get("result") or {"content": [{"type": "text", "text": "did " + p["name"]}],
                                    "structuredContent": {"city": (p.get("arguments") or {}).get("city")}}
    else:
        res = {}
    say({"jsonrpc": "2.0", "id": m["id"], "result": res})
"""

CONTENTS = [
    {
        "uri": URI,
        "mimeType": "text/html;profile=mcp-app",
        "text": PAGE,
        "_meta": {"ui": {"csp": {"connectDomains": ["https://api.weather.example"]}}},
    }
]


@pytest.fixture
def opened(proj, tmp_path, new_ticket):
    """opened(blocked=[...], tools=, contents=, ...) -> the door of a run, with a server `weather`."""
    doors = []

    def _open(blocked=(), **how):
        prog = tmp_path / "server.py"
        prog.write_text(SERVER, encoding="utf-8")
        how = {"tools": APP_TOOLS, "contents": CONTENTS, **how}
        (tmp_path / "how.json").write_text(json.dumps(how))
        args = [str(prog), str(tmp_path / "got.jsonl"), str(tmp_path / "how.json")]
        server = {"command": sys.executable, "args": args}
        _admin(proj, {"weather": {**server, **({"blocked_tools": list(blocked)} if blocked else {})}})
        d = mcpdoor.open_for(proj, "r_1", new_ticket("x"), proj, dict(os.environ))
        assert isinstance(d, mcpdoor.Door)
        doors.append(d)
        return d

    yield _open
    for d in doors:
        d.close()


@pytest.fixture
def got(tmp_path):
    """What the server got, as (method, params)."""

    def _got(method=None):
        p = tmp_path / "got.jsonl"
        rows = [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
        return [(r["method"], r.get("params")) for r in rows if method in (None, r["method"])]

    return _got


def in_chat(door, n=1):
    """The answers with an app in the chat of the door's ticket, once `n` are there."""
    until = time.monotonic() + 90  # a busy computer
    while len(rows := mcpapps.answers(door.root, door.tid)) < n and time.monotonic() < until:
        time.sleep(0.05)
    return rows


def called(door, name, s, meta=None, id=5, **args):  # noqa: A002
    msg = tool(name, id, **args)
    if meta:
        msg["params"]["_meta"] = meta
    return ask(door, "weather", msg, **s)[1][-1]["result"]


# ---------------------------------------------------------------------------------- the whole way


def test_an_answer_with_an_app_lands_in_the_chat_with_its_page(opened, got):
    door = opened()
    s = start(door, "weather")
    res = called(door, "show", s, {"claudecode/toolUseId": "toolu_01AbC"}, city="Bern")
    assert res["content"][0]["text"] == "did show"  # the helper has its answer as ever
    (line,) = in_chat(door)
    assert (line["server"], line["tool"], line["title"]) == ("weather", "show", "Show the weather")
    assert (line["run"], line["call"], line["input"]) == ("r_1", "toolu_01AbC", {"city": "Bern"})
    assert line["result"] == res and "problem" not in line
    app = mcpapps.load(door.root, line["app"])
    assert app["html"] == PAGE and app["server"] == "weather"
    assert app["ui"]["csp"] == {"connectDomains": ["https://api.weather.example"]}
    assert set(app["tools"]) == {"show", "plain", "refresh", "hidden"}
    assert app["tools"]["refresh"]["read_only"] is True
    called(door, "show", s, city="Basel")
    assert [x["input"]["city"] for x in in_chat(door, 2)] == ["Bern", "Basel"]
    assert len(got("resources/read")) == 1  # the page is read once per run


def test_the_server_is_told_that_orch_shows_apps(opened, got):
    door = opened()
    ask(door, "weather", rpc("initialize", capabilities={"roots": {}, "extensions": {"x": {}}}))
    caps = got("initialize")[0][1]["capabilities"]
    assert caps == {
        "roots": {},
        "extensions": {"x": {}, "io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}},
    }


def test_the_newer_protocol_says_it_in_every_request():
    key = "io.modelcontextprotocol/clientCapabilities"
    msg = mcpdoor.with_apps(rpc("tools/list", _meta={key: {"roots": {}}, "other": 1}))
    assert "io.modelcontextprotocol/ui" in msg["params"]["_meta"][key]["extensions"]
    assert msg["params"]["_meta"]["other"] == 1
    assert mcpdoor.with_apps(rpc("tools/list")) == rpc("tools/list")


def test_an_answer_without_an_app_is_not_kept(opened, got):
    door = opened()
    called(door, "plain", start(door, "weather"))
    door.turn_over()
    assert mcpapps.answers(door.root, door.tid) == [] and got("resources/read") == []


def test_the_end_of_a_turn_waits_for_the_page(opened, monkeypatch):
    monkeypatch.setattr(mcpdoor, "KEEP_WAIT", 90)
    door = opened()
    called(door, "show", start(door, "weather"))
    door.turn_over()
    assert [x.get("problem") for x in mcpapps.answers(door.root, door.tid)] == [None]


def test_what_the_server_says_beside_the_page_still_reaches_the_helper(opened):
    door = opened(noise=True)
    s = start(door, "weather")
    called(door, "show", s)
    in_chat(door)
    got = ask(door, "weather", rpc("ping", 9), **s)[1]
    assert [m.get("method") for m in got] == ["notifications/message", None]


# ---------------------------------------------------------------------------- tools only an app may call


def test_a_tool_only_for_the_app_is_not_listed_and_not_called(opened, got):
    door = opened()
    s = start(door, "weather")
    names, cursor = [], {}
    while cursor is not None:
        res = ask(door, "weather", rpc("tools/list", 2, **cursor), **s)[1][-1]["result"]
        names += [t["name"] for t in res["tools"]]
        cursor = {"cursor": res["nextCursor"]} if "nextCursor" in res else None
    assert names == ["show", "plain"]
    lists = len(got("tools/list"))
    res = called(door, "refresh", s)
    assert res["isError"] and "only for its own app" in res["content"][0]["text"]
    assert got("tools/call") == [] and len(got("tools/list")) == lists
    assert [(r["tool"], r["result"]) for r in mcpdoor.read_calls(door.root)] == [("refresh", "refused")]


def test_a_tool_the_helper_never_listed_is_looked_up_first(opened, got):
    door = opened()
    s = start(door, "weather")
    assert called(door, "hidden", s)["isError"]  # in the second part of the list
    assert called(door, "hidden", s)["isError"]
    assert got("tools/call") == [] and len(got("tools/list")) == 2
    called(door, "not_there", s)  # the server says so itself
    assert [p["name"] for _m, p in got("tools/call")] == ["not_there"]


def test_a_list_that_cannot_be_read_stops_the_call(opened, got, monkeypatch):
    monkeypatch.setattr(mcpdoor, "OWN_WAIT", 0.3)
    door = opened(slow_list=2)
    res = called(door, "refresh", start(door, "weather"))
    assert res["isError"] and "did not answer in time" in res["content"][0]["text"]
    assert got("tools/call") == []


def test_a_list_that_keeps_changing_stops_the_call(opened, got, monkeypatch):
    door = opened()
    up, real = door.upstreams["weather"], mcpdoor_up.Upstream.list_tools

    def changing(self, lane):
        real(self, lane)
        self._forget_tools()
        return True

    monkeypatch.setattr(mcpdoor_up.Upstream, "list_tools", changing)
    assert called(door, "refresh", start(door, "weather"))["isError"]
    assert got("tools/call") == [] and not up._whole


def test_an_error_instead_of_the_list_stops_the_call_each_time(opened, got):
    door = opened(list_error=-32000)
    s = start(door, "weather")
    assert called(door, "refresh", s)["isError"] and called(door, "refresh", s)["isError"]
    assert got("tools/call") == [] and len(got("tools/list")) == 2


def test_a_server_without_lists_works_on(opened, got):
    door = opened(list_error=-32601)
    assert called(door, "plain", start(door, "weather"))["content"][0]["text"] == "did plain"


def test_two_session_ids_in_one_request_are_refused(opened, got):
    door = opened()
    s = start(door, "weather")["Mcp-Session-Id"]
    c = http.client.HTTPConnection("127.0.0.1", door.http.server_address[1], timeout=10)
    c.putrequest("POST", "/weather")
    for k, v in (
        ("Authorization", f"Bearer {door.key}"),
        ("Mcp-Session-Id", s),
        ("Mcp-Session-Id", "x"),
        ("Content-Length", "100"),
    ):
        c.putheader(k, v)
    # The body stays away: the door refuses on the headers and closes, and on Windows a close with an unread
    # body can throw its answer away (WinError 10053).
    c.endheaders()
    assert c.getresponse().status == 400 and got("tools/call") == []
    c.close()


def test_a_changed_list_is_read_again(opened):
    door = opened()
    up = door.upstreams["weather"]
    called(door, "plain", start(door, "weather"))
    assert "plain" in up.tools
    up.for_the_helper({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
    assert up.tools == {} and not up._whole


@pytest.mark.parametrize(
    "seen,helper,app",
    [
        (["model", "app"], True, True),
        (["app"], False, True),
        ("app", False, True),
        (["model"], True, False),
        ([], False, False),
        (None, True, True),
        (7, True, True),
    ],
)
def test_who_may_call_a_tool(seen, helper, app):
    t = {"name": "x", "_meta": {"ui": {"visibility": seen}}}
    assert (mcpapps.visible_to(t, "model"), mcpapps.visible_to(t, "app")) == (helper, app)
    assert ("x" in mcpapps.app_tools([t])) is app


# ------------------------------------------------------------------------------------ what is not shown


@pytest.mark.parametrize(
    "contents",
    [
        [],
        [{**CONTENTS[0], "uri": "ui://weather/other"}],
        [{**CONTENTS[0], "mimeType": "text/html"}],
        [{**CONTENTS[0], "text": "x" * (mcpapps.MAX_PAGE + 1)}],
        [{**CONTENTS[0], "text": 7}],
        "junk",
    ],
)
def test_a_page_that_is_no_app_page_is_said(opened, contents):
    door = opened(contents=contents)
    assert called(door, "show", start(door, "weather"))["content"]
    (line,) = in_chat(door)
    assert line["problem"] == "page" and not {"app", "input", "result"} & set(line)


@pytest.mark.parametrize(
    "result,args,why",
    [
        ({"content": [{"type": "text", "text": f"token {KEY}"}]}, {}, "secret"),
        ({"content": []}, {"key": KEY}, "secret"),
        ({"content": [{"type": "text", "text": "long " * 20000}]}, {}, "too-large"),
    ],
)
def test_a_secret_or_too_much_is_never_kept(opened, result, args, why):
    door = opened(result=result)
    assert called(door, "show", start(door, "weather"), **args) == result
    (line,) = in_chat(door)
    assert line["problem"] == why and not {"app", "input", "result"} & set(line)
    kept = [p for p in (door.root / ".orch" / "local").rglob("*") if p.is_file()]
    assert kept and not any(KEY.encode() in p.read_bytes() for p in kept)


def test_a_secret_in_a_tools_title_is_not_kept(proj, new_ticket):
    tid = new_ticket("x")
    for app, result in (("0" * 64, {}), ("", {}), ("0" * 64, {"x": "long " * 20000})):
        line = mcpapps.answer(proj, tid, "r_1", "w", {"name": "show", "title": KEY}, app=app, result=result)
        assert line["title"] == "show"


def test_the_newest_answers_of_a_chat_are_kept(proj, new_ticket, monkeypatch):
    monkeypatch.setattr(mcpapps, "KEEP_ANSWERS", 3)
    tid = new_ticket("x")
    for i in range(5):
        more = {"app": "0" * 64, "args": {"i": i}, "result": {}, "call": "a b"}
        mcpapps.answer(proj, tid, "r_1", "w", APP_TOOLS[0], **more)
    rows = mcpapps.answers(proj, tid)
    assert [r["input"]["i"] for r in rows] == [2, 3, 4] and "call" not in rows[0]
    with pytest.raises(Refused):
        mcpapps.answers(proj, "../x")


def test_a_page_as_base64_and_the_older_way_to_name_it():
    item = {"uri": URI, "mimeType": "text/html; profile=mcp-app", "blob": "PHA+aGk="}
    assert mcpapps.page_in({"contents": [item]}, URI) == ("<p>hi", {})
    assert mcpapps.page_of({"_meta": {"ui/resourceUri": URI}}) == URI
    for bad in ("https://evil.example", "ui://a\nb", 3, None):
        assert mcpapps.page_of({"_meta": {"ui": {"resourceUri": bad}}}) is None


# ------------------------------------------------------------------------------------- an https server


def _server(calls, tools=APP_TOOLS, sse=False):
    def answer(method, url, headers, body):
        if method == "DELETE" or "id" not in (body or {}):
            return Reply(202)
        res = {
            "initialize": {"protocolVersion": "2025-06-18", "capabilities": {}},
            "tools/list": {"tools": tools},
            "resources/read": {"contents": CONTENTS},
        }.get(body["method"], {"content": [{"type": "text", "text": "hi"}]})
        msg = {"jsonrpc": "2.0", "id": body["id"], "result": res}
        if sse:
            return Reply(200, b"data: " + json.dumps(msg).encode() + b"\n\n", "text/event-stream")
        return Reply(200, msg, **{"Mcp-Session-Id": "s-9"})

    return answer


@pytest.fixture
def docs(proj, new_ticket):
    _admin(proj, {"docs": {"url": "https://docs.example/mcp", "blocked_tools": ["plain"]}})
    d = mcpdoor.open_for(proj, "r_1", new_ticket("x"), proj, dict(os.environ))
    yield d
    d.close()


@pytest.mark.parametrize("sse", [False, True])
def test_an_https_servers_app_lands_in_the_chat(docs, web, sse):  # noqa: F811
    calls = web(_server(None, sse=sse))
    s = {"Mcp-Session-Id": "s-9", "Mcp-Protocol-Version": "2025-06-18", "Last-Event-Id": "7"}
    assert ask(docs, "docs", tool("show"), **s)[1][-1]["result"]["content"]
    (line,) = in_chat(docs)
    app = mcpapps.load(docs.root, line["app"])
    assert app["html"] == PAGE and set(app["tools"]) == {"show", "refresh", "hidden"}  # none that is blocked
    read = next(c for c in calls if c[3] and c[3]["method"] == "resources/read")
    assert read[2]["mcp-session-id"] == "s-9" and "last-event-id" not in {k.lower() for k in read[2]}


def test_a_change_said_beside_orchs_own_request_counts(docs, web):  # noqa: F811
    real = _server(None, sse=True)
    note = b'data: {"jsonrpc":"2.0","method":"notifications/tools/list_changed"}\n\n'

    def answer(method, url, headers, body):
        r = real(method, url, headers, body)
        if body["method"] == "resources/read":
            r._io = io.BytesIO(note + r._io.read())
        return r

    calls = web(answer)
    ask(docs, "docs", tool("show"))
    in_chat(docs)
    assert [c[3]["method"] for c in calls].count("tools/list") == 2


def test_the_newer_protocols_headers_say_what_orch_asks(docs, web):  # noqa: F811
    calls = web(_server(None))
    ask(docs, "docs", tool("show"), **{"Mcp-Method": "tools/call", "Mcp-Name": "show"})
    in_chat(docs)
    said = {c[3]["method"]: c[2] for c in calls}
    assert said["tools/list"]["mcp-method"] == "tools/list" and "mcp-name" not in said["tools/list"]
    assert said["resources/read"]["mcp-name"] == URI


def test_a_session_that_is_over_stays_a_404_and_the_call_is_not_made(docs, web):  # noqa: F811
    for status in (404, 400):
        calls = web(lambda *a, status=status: Reply(status))
        assert ask(docs, "docs", tool("show"), **{"Mcp-Session-Id": "old"})[0].status == status
        assert calls[-1][3]["method"] == "tools/list"


def test_a_quiet_https_server_does_not_hold_the_call_for_long(docs, web, monkeypatch):  # noqa: F811
    monkeypatch.setattr(mcpdoor, "OWN_WAIT", 0.3)

    over = threading.Event()

    def slow(m, u, h, b):
        over.wait(60)
        return Reply(200, ok(b))

    calls = web(slow)
    began = time.monotonic()
    assert "in time" in ask(docs, "docs", tool("show"))[1][0]["result"]["content"][0]["text"]
    over.set()
    assert time.monotonic() - began < 30 and [c[3]["method"] for c in calls] == ["tools/list"]


# ------------------------------------------------------------------------------- an app calls its server


def test_an_app_reaches_its_server_after_the_run(opened, got):
    door = opened()
    called(door, "show", start(door, "weather"))
    (line,) = in_chat(door)
    door.close()
    before = len(got())
    res = mcpapps.call(door.root, line["app"], "tools/call", "refresh", {"city": "Chur"})
    assert res["result"]["structuredContent"] == {"city": "Chur"}
    assert [m for m, _p in got()[before:]] == ["initialize", "notifications/initialized", "tools/call"]
    page = mcpapps.call(door.root, line["app"], "resources/read", URI)
    assert page["result"]["contents"][0]["text"] == PAGE


def test_an_app_never_reaches_a_tool_blocked_since(opened, got):
    door = opened()
    called(door, "show", start(door, "weather"))
    (line,) = in_chat(door)
    door.close()
    before = len(got())
    opened(blocked=["refresh"])
    with pytest.raises(mcpapps.Refused):
        mcpapps.call(door.root, line["app"], "tools/call", "refresh")
    assert len(got()) == before


def test_an_app_never_reaches_another_server_of_the_same_name(opened, web):  # noqa: F811
    door = opened()
    called(door, "show", start(door, "weather"))
    (line,) = in_chat(door)
    door.close()
    calls = web(_server(None))
    _admin(door.root, {"weather": {"url": "https://other.example/mcp"}})
    with pytest.raises(mcpapps.Refused, match="not connected"):
        mcpapps.call(door.root, line["app"], "tools/call", "refresh")
    assert calls == []


def test_an_app_reaches_an_https_server_in_a_session_of_its_own(docs, web):  # noqa: F811
    calls = web(_server(None))
    at = docs.upstreams["docs"].target
    assert mcpdoor.app_call(docs.root, "docs", "tools/call", {"name": "refresh", "arguments": {}}, at)[
        "content"
    ]
    until = time.monotonic() + 60
    while calls[-1][0] != "DELETE" and time.monotonic() < until:
        time.sleep(0.02)
    assert [(c[0], (c[3] or {}).get("method")) for c in calls] == [
        ("POST", "initialize"),
        ("POST", "notifications/initialized"),
        ("POST", "tools/call"),
        ("DELETE", None),
    ]
    assert all(c[2]["mcp-session-id"] == "s-9" for c in calls[1:])
    with pytest.raises(Refused, match="blocked"):
        mcpdoor.app_call(docs.root, "docs", "tools/call", {"name": "plain"}, at)
    with pytest.raises(Refused, match="not connected"):
        mcpdoor.app_call(docs.root, "gone", "tools/call", {"name": "x"}, at)
    for other in (None, {**at, "where": "https://other.example/mcp"}):
        with pytest.raises(Refused, match="not connected"):
            mcpdoor.app_call(docs.root, "docs", "tools/call", {"name": "refresh"}, other)


def test_an_apps_program_ends_after_the_call(opened, monkeypatch):
    door, procs, real = opened(), [], mcpdoor_up.Program.start

    def noted(self):
        real(self)
        procs.append(self.proc)

    monkeypatch.setattr(mcpdoor_up.Program, "start", noted)
    mcpdoor.app_call(
        door.root, "weather", "tools/call", {"name": "refresh"}, door.upstreams["weather"].target
    )
    assert len(procs) == 1 and procs[0].poll() is not None
