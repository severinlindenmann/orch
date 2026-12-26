"""ORCH-4618: orch's own MCP door per helper run. The helper gets an address and a run key; orch holds
every sign-in, renews it during the run, blocks tools and logs calls. `_send` is a fake web server;
the program server is a real small one."""

import http.client
import io
import json
import os
import socket
import sys
import threading
import time

import pytest

from orch import mcpdoor, mcpdoor_up, mcplist, mcpoauth, mcpsignin, net, runs, tickets
from orch.errors import Refused

URL = "https://docs.example/mcp"
TOKEN = "tok-abcdefghijklmnop-123"

PROGRAM = r"""
import json, os, sys, time
out = sys.argv[1]
def say(o):
    sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
open(out, "a").write(json.dumps({"pid": os.getpid(), "key": os.environ.get("FILES_API_KEY"),
                                 "door": os.environ.get("ORCH_MCP_KEY")}) + "\n")
print("hello, not a message", flush=True)
for line in sys.stdin:
    m = json.loads(line)
    meth = m.get("method")
    if meth == "initialize":
        res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
               "serverInfo": {"name": "p", "version": "1"}}
    elif meth == "tools/list":
        res = {"tools": [{"name": "read"}, {"name": "files.delete"}]}
    elif meth == "tools/call":
        name = m["params"]["name"]
        open(out, "a").write(json.dumps({"called": name}) + "\n")
        if name == "die":
            sys.stderr.write("no luck with " + os.environ.get("FILES_API_KEY", "") + "\n"); sys.exit(3)
        if name == "ask":
            say({"jsonrpc": "2.0", "id": "s1", "method": "roots/list"})
            back = json.loads(sys.stdin.readline())
            res = {"content": [{"type": "text", "text": json.dumps(back["result"])}]}
        elif name == "steps":
            tok = m["params"]["_meta"]["progressToken"]
            p = {"progressToken": tok, "progress": 1}
            say({"jsonrpc": "2.0", "method": "notifications/progress", "params": p})
            res = {"content": []}
        else:
            res = {"content": [{"type": "text", "text": "did " + name}], "isError": name == "bad"}
    elif m.get("id") is None:
        continue
    else:
        res = {}
    say({"jsonrpc": "2.0", "id": m["id"], "result": res})
"""


def _admin(root, servers, ok=True):
    sec = net.secrets_dir(root)
    sec.mkdir(parents=True, exist_ok=True)
    (sec / "mcp.json").write_text(json.dumps({"mcpServers": servers}))
    mcplist.record_admin(root, servers)
    for name, server in servers.items():  # and a person said yes to its programs once (ORCH-5831)
        if ok and mcplist.NAME_RE.match(name) and (mcplist.shape(server)[0] or {}).get("command"):
            mcplist.approve(root, name, checked=True)


@pytest.fixture
def ws(proj, tmp_path, new_ticket):
    prog, out = tmp_path / "prog.py", tmp_path / "out.jsonl"
    prog.write_text(PROGRAM)
    _admin(
        proj,
        {
            "docs": {"url": URL, "blocked_tools": ["delete_file"]},
            "files": {
                "command": sys.executable,
                "args": [str(prog), str(out)],
                "blocked_tools": ["files.delete"],
            },
        },
    )
    return proj


@pytest.fixture
def seen(tmp_path):
    def _seen():
        p = tmp_path / "out.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    return _seen


@pytest.fixture
def door(ws, new_ticket):
    tid = new_ticket("x")
    d = mcpdoor.open_for(ws, "r_1", tid, ws, dict(os.environ))
    assert isinstance(d, mcpdoor.Door)
    d.upstreams["docs"]._whole = True  # its tool list is read (test_mcpdoor_apps.py tests that)
    yield d
    d.close()


class Reply:
    """An open answer of a server, as urllib gives it."""

    def __init__(self, status=200, body=b"", ctype="application/json", **headers):
        self.status, self._io = (
            status,
            io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode()),
        )
        self.headers = {**({"Content-Type": ctype} if ctype else {}), **headers}

    def read(self, n=-1):
        return self._io.read(n)

    def readline(self, n=-1):
        return self._io.readline(n)

    def close(self):
        pass


@pytest.fixture
def web(monkeypatch):
    calls = []

    def set_to(answer):
        def send(method, url, headers, body):
            calls.append((method, url, headers, json.loads(body) if body else None))
            return answer(method, url, headers, json.loads(body) if body else None)

        monkeypatch.setattr(mcpdoor_up, "_send", send)
        return calls

    return set_to


def ask(door, server, msg, method="POST", key=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", door.http.server_address[1], timeout=20)
    h = {
        "Authorization": f"Bearer {key or door.key}",
        "Accept": "application/json, text/event-stream",
        **headers,
    }
    raw = msg if isinstance(msg, bytes) else json.dumps(msg).encode() if msg is not None else None
    c.request(method, f"/{server}", raw, h)
    r = c.getresponse()
    body = r.read()
    c.close()
    if (r.getheader("Content-Type") or "").startswith("text/event-stream"):
        msgs = [json.loads(e.split(b"data: ", 1)[1]) for e in body.split(b"\n\n") if b"data: " in e]
    else:
        msgs = [json.loads(body)] if body.startswith((b"{", b"[")) else [body]
    return r, msgs


def rpc(method, id=1, **params):  # noqa: A002
    return {"jsonrpc": "2.0", "id": id, "method": method, "params": params}


def tool(name, id=1, **args):  # noqa: A002
    return rpc("tools/call", id, name=name, arguments=args)


def start(door, server="files"):
    r, _ = ask(door, server, rpc("initialize", protocolVersion="2025-06-18"))
    return {"Mcp-Session-Id": r.getheader("Mcp-Session-Id")}


def ok(msg):
    return {"jsonrpc": "2.0", "id": msg["id"], "result": {"content": []}}


# ------------------------------------------------------------------------------------------ who gets in


def test_only_the_runs_key_opens_the_door(door):
    assert ask(door, "files", rpc("ping"), key="x" * 43)[0].status == 403
    assert ask(door, "files", rpc("ping"), Origin="https://evil.example")[0].status == 403
    assert ask(door, "nope", rpc("ping"))[0].status == 404
    assert door.http.server_address[0] == "127.0.0.1"


REFUSED = {  # who the call says it is, where it goes, more headers, the answer
    "wrong key": ("x" * 43, "files", "", 403),
    "a web page": (None, "files", "Origin: https://evil.example\r\n", 403),
    "no such server": (None, "nope", "", 404),
    "two sessions": (None, "files", "Mcp-Session-Id: a\r\nMcp-Session-Id: b\r\n", 400),
}


def knock(door, case, length):
    """A refused call's headers alone: the socket and the answer, which needs none of the body."""
    key, server, more, status = REFUSED[case]
    s = socket.create_connection(("127.0.0.1", door.http.server_address[1]), timeout=20)
    head = f"POST /{server} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {key or door.key}\r\n"
    s.sendall(f"{head}{more}Content-Length: {length}\r\n\r\n".encode())
    r = http.client.HTTPResponse(s)
    r.begin()
    r.read()
    assert r.status == status
    return s


@pytest.mark.parametrize("case", REFUSED)
def test_a_refused_call_has_its_body_read_before_the_close(door, case):
    # closing with the body unread resets the connection, and Windows then drops the answer (WinError 10053)
    with knock(door, case, 4) as s:
        s.settimeout(0.2)
        with pytest.raises(TimeoutError):  # still open: the door waits for the body
            s.recv(1)
        s.settimeout(20)
        s.sendall(b"body")
        assert s.recv(1) == b""  # closed, not reset


def test_a_refused_body_is_waited_for_only_so_long_and_so_far(door, monkeypatch):
    monkeypatch.setattr(mcpdoor._Handler, "body_drain_wait", 0.2)
    with knock(door, "wrong key", 4) as s:  # the body never comes
        s.settimeout(5)
        assert s.recv(1) == b""
    monkeypatch.setattr(mcpdoor._Handler, "body_drain_wait", 60)
    with knock(door, "wrong key", mcpdoor._Handler.body_drain_max + 1) as s:  # too big: not waited for
        assert s.recv(1) == b""


def test_fifty_refused_calls_in_a_row_all_get_their_answer(door):
    raw = json.dumps(rpc("ping", pad="x" * 100_000)).encode()
    for _ in range(50):
        for key, server, more, status in REFUSED.values():
            c = http.client.HTTPConnection("127.0.0.1", door.http.server_address[1], timeout=20)
            c.putrequest("POST", f"/{server}")
            c.putheader("Authorization", f"Bearer {key or door.key}")
            for line in more.splitlines():  # one by one: a name may be there twice
                c.putheader(*line.split(": ", 1))
            c.putheader("Content-Length", str(len(raw)))
            c.endheaders(raw)
            r = c.getresponse()
            r.read()
            c.close()
            assert r.status == status


@pytest.mark.parametrize(
    "raw",
    [
        b"nope",
        b"[]",
        b'[{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"delete_file"}}]',
        b'{"id":1,"method":"tools/call","params":{"name":"read","Name":"delete_file"}}',
        b'{"id":1,"method":"tools/call","params":{}}',
        b'{"id":1,"method":["tools/call"]}',
        b'{"id":NaN,"method":"ping"}',
    ],
)
def test_odd_messages_are_never_passed_on(door, web, raw):
    calls = web(lambda *a: Reply(200, {}))
    assert ask(door, "docs", raw)[0].status == 400
    assert calls == []


def test_a_doubled_key_means_the_same_on_both_sides(door, web):
    calls = web(lambda m, u, h, b: Reply(200, ok(b)))
    raw = b'{"id":1,"method":"tools/call","Method":"x","params":{"name":"delete_file","name":"read"}}'
    ask(door, "docs", raw)
    assert calls[0][3] == {"id": 1, "method": "tools/call", "params": {"name": "read"}}


# ------------------------------------------------------------------------------------------ an https server


def test_the_sign_in_is_added_by_orch_and_not_passed_from_the_helper(ws, door, web):
    mcpsignin.save_token(ws, "docs", TOKEN)
    calls = web(lambda m, u, h, b: Reply(200, ok(b), **{"Mcp-Session-Id": "s-9", "Set-Cookie": "a=b"}))
    r, got = ask(door, "docs", tool("read"), **{"Mcp-Session-Id": "s-9", "X-Other": "1", "Cookie": "c=d"})
    method, url, headers, body = calls[0]
    assert (method, url) == ("POST", URL) and body["params"]["name"] == "read"
    assert headers["Authorization"] == f"Bearer {TOKEN}" and headers["Mcp-Session-Id"] == "s-9"
    assert not {"X-Other", "Cookie", "Host"} & set(headers)
    assert got == [ok(body)] and r.getheader("Mcp-Session-Id") == "s-9" and r.getheader("Set-Cookie") is None


def test_a_named_header_goes_raw(ws, door, web):
    mcpsignin.save_token(ws, "docs", TOKEN, header="X-Api-Key")
    calls = web(lambda m, u, h, b: Reply(200, ok(b)))
    ask(door, "docs", tool("read"))
    assert calls[0][2]["X-Api-Key"] == TOKEN and "Authorization" not in calls[0][2]


def _oauth(ws, **over):
    t = mcpsignin.target(ws, "docs")
    tokens = {
        "access_token": "at-11111111",
        "refresh_token": "rt-11111111",
        "expires_at": int(time.time()) + 3600,
    }
    mcpsignin.save_oauth(
        ws, t, {**tokens, **over}, {"token_endpoint": "https://a.example/token", "client_id": "c"}
    )


def test_a_sign_in_is_renewed_during_the_run(ws, door, web, monkeypatch):
    _oauth(ws)
    calls = web(lambda m, u, h, b: Reply(200, ok(b)))
    ask(door, "docs", tool("read"))
    rec = mcpsignin.read(ws, "docs")
    mcpsignin._save(ws, {**rec, "expires_at": int(time.time()) + 10})  # an hour later
    monkeypatch.setattr(
        mcpoauth,
        "refresh",
        lambda rec: {"access_token": "at-22222222", "expires_at": int(time.time()) + 3600},
    )
    ask(door, "docs", tool("read"))
    assert [c[2]["Authorization"] for c in calls] == ["Bearer at-11111111", "Bearer at-22222222"]


def test_a_refused_sign_in_is_renewed_once_and_the_call_repeated(ws, door, web, monkeypatch):
    _oauth(ws)
    renewed = []

    def refresh(rec):
        renewed.append(rec["refresh_token"])
        return {"access_token": "at-22222222", "expires_at": int(time.time()) + 3600}

    monkeypatch.setattr(mcpoauth, "refresh", refresh)
    web(lambda m, u, h, b: Reply(200, ok(b)) if h["Authorization"].endswith("22222222") else Reply(401))
    assert ask(door, "docs", tool("read"))[1][0]["result"] == {"content": []}
    assert renewed == ["rt-11111111"]


def test_two_calls_refused_at_once_renew_once(ws, door, web, monkeypatch):
    _oauth(ws)
    renewed, both = [], threading.Barrier(2)

    def refresh(rec):
        renewed.append(1)
        time.sleep(0.3)
        return {"access_token": "at-22222222", "expires_at": int(time.time()) + 3600}

    def answer(m, u, h, b):
        if h["Authorization"].endswith("22222222"):
            return Reply(200, ok(b))
        both.wait(10)
        return Reply(401)

    monkeypatch.setattr(mcpoauth, "refresh", refresh)
    web(answer)
    out = []
    ts = [threading.Thread(target=lambda: out.append(ask(door, "docs", tool("read"))[1][0])) for _ in "ab"]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(renewed) == 1 and all(o["result"] == {"content": []} for o in out)


def test_a_sign_in_server_that_is_down_does_not_slow_every_call(ws, door, web, monkeypatch):
    _oauth(ws)
    rec = mcpsignin.read(ws, "docs")
    mcpsignin._save(ws, {**rec, "expires_at": int(time.time()) + 100})
    tried = []

    def down(rec):
        tried.append(1)
        raise Refused("Can't reach a.example right now.")

    monkeypatch.setattr(mcpoauth, "refresh", down)
    web(lambda m, u, h, b: Reply(200, ok(b)))
    for _ in range(3):
        assert ask(door, "docs", tool("read"))[1][0]["result"] == {"content": []}
    assert len(tried) == 1
    web(lambda *a: Reply(401))  # and now the server refuses it too: said as it is, not "sign in again"
    text = ask(door, "docs", tool("read"))[1][0]["result"]["content"][0]["text"]
    assert "could not be renewed now" in text


def test_a_sign_in_the_server_repeats_is_hidden(ws, door, web):
    mcpsignin.save_token(ws, "docs", TOKEN)
    echo = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": f"Bearer {TOKEN}"}]}}
    for reply in (
        Reply(500, f"bad request: {TOKEN}".encode(), "text/plain"),
        Reply(200, echo),
        Reply(200, b"data: " + json.dumps(echo).encode() + b"\n\n", "text/event-stream"),
    ):
        web(lambda *a, reply=reply: reply)
        got = str(ask(door, "docs", tool("read"))[1])
        assert "[hidden]" in got and TOKEN not in got


def test_a_sign_in_is_hidden_however_it_is_written(ws, door, web, monkeypatch):
    first, second = "at/11111111", "at/22222222"
    _oauth(ws, access_token=first)
    monkeypatch.setattr(
        mcpoauth, "refresh", lambda rec: {"access_token": second, "expires_at": int(time.time()) + 3600}
    )
    bodies = [f'{{"id":1,"result":{{"{t}":"{t}"}}}}' for t in (
        "at\\/11111111", "at\\u002f11111111", "at\\/22222222")]  # fmt: skip

    def answer(m, u, h, b):
        if h["Authorization"].endswith(first):
            return Reply(401)
        return Reply(200, bodies.pop(0).encode())

    web(answer)
    for _ in range(3):  # also the token from before the renewal
        assert ask(door, "docs", rpc("x"))[1][0]["result"] == {"[hidden]": "[hidden]"}


def test_a_token_that_lasts_minutes_is_not_renewed_at_every_call(ws, door, web, monkeypatch):
    _oauth(ws, expires_at=int(time.time()) + 200)
    monkeypatch.setattr(mcpoauth, "refresh", lambda rec: pytest.fail("renewed too early"))
    calls = web(lambda m, u, h, b: Reply(200, ok(b)))
    ask(door, "docs", tool("read"))
    assert calls[0][2]["Authorization"] == "Bearer at-11111111"


def test_a_helper_cannot_put_its_own_header_in_place_of_the_sign_in(ws, door, web):
    mcpsignin.save_token(ws, "docs", TOKEN, header="Mcp-Api-Key")
    calls = web(lambda m, u, h, b: Reply(200, ok(b)))
    ask(door, "docs", tool("read"), **{"mcp-api-key": "mine"})
    assert {k.lower(): v for k, v in calls[0][2].items()}["mcp-api-key"] == TOKEN
    assert "mine" not in calls[0][2].values()


def test_a_server_that_always_refuses_is_not_renewed_again_and_again(ws, door, web, monkeypatch):
    _oauth(ws)
    renewed = []

    def refresh(rec):
        renewed.append(1)
        return {"access_token": f"at-3333333{len(renewed)}", "expires_at": int(time.time()) + 3600}

    monkeypatch.setattr(mcpoauth, "refresh", refresh)
    web(lambda m, u, h, b: Reply(401, **{"WWW-Authenticate": "Bearer"}))
    for _ in range(3):
        r, got = ask(door, "docs", tool("read"))
        # the tool never sees the 401: it would start a sign-in of its own
        assert r.status == 200 and got[0]["result"]["isError"]
        assert "orch mcp signin docs" in got[0]["result"]["content"][0]["text"]
    assert len(renewed) == 1
    said = json.dumps(tickets.load(ws, door.tid))
    assert said.count("a person runs orch mcp signin docs") == 1


def test_a_server_that_moved_gets_no_sign_in(ws, door, web):
    mcpsignin.save_token(ws, "docs", TOKEN)
    _admin(ws, {"docs": {"url": "https://new.example/mcp"}})  # changed while the run goes on
    mcpsignin.save_token(ws, "docs", "tok-for-the-new-address")
    calls = web(lambda m, u, h, b: Reply(200, ok(b)))
    ask(door, "docs", tool("read"))
    assert calls[0][1] == URL and "Authorization" not in calls[0][2]


def test_a_redirect_is_not_followed(ws, door, web):
    web(lambda *a: Reply(302, Location="https://evil.example"))
    assert "another address" in ask(door, "docs", tool("read"))[1][0]["result"]["content"][0]["text"]


def test_a_stream_is_passed_on_event_by_event(door, web):
    tools = {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "read"}, {"name": "delete_file"}]}}
    body = (
        b": hi\r\nid: 7\r\ndata:\r\n\r\n"
        b'event: message\r\nid: 8\r\ndata: {"jsonrpc":"2.0",\r\ndata: "method":"notifications/x"}\r\n\r\n'
        b"data: not json delete_file\n\n"
        b"data: " + json.dumps(tools).encode() + b"\n\n"
    )
    web(lambda *a: Reply(200, body, "text/event-stream; charset=utf-8"))
    c = http.client.HTTPConnection("127.0.0.1", door.http.server_address[1], timeout=20)
    c.request("POST", "/docs", json.dumps(rpc("tools/list")), {"Authorization": f"Bearer {door.key}"})
    raw = c.getresponse().read()
    assert b"id: 7\ndata: \n\n" in raw and b'event: message\nid: 8\ndata: {"jsonrpc":"2.0","method"' in raw
    assert b"delete_file" not in raw and b'"read"' in raw


def test_status_codes_of_the_server_stay(door, web):
    web(lambda m, *a: Reply(405 if m == "GET" else 404 if m == "POST" else 200, b"gone", "text/plain"))
    assert ask(door, "docs", tool("read"), **{"Mcp-Session-Id": "old"})[0].status == 404
    assert ask(door, "docs", None, "GET")[0].status == 405
    assert ask(door, "docs", None, "DELETE")[0].status == 200


def test_the_newer_protocols_tool_header_cannot_name_another_tool(door, web):
    calls = web(lambda m, u, h, b: Reply(200, ok(b)))
    ask(door, "docs", tool("read"), **{"Mcp-Method": "ping", "Mcp-Name": "delete_file"})
    assert calls[0][2]["Mcp-Method"] == "tools/call" and calls[0][2]["Mcp-Name"] == "read"
    ask(door, "docs", tool("\u00ebxport"), **{"mcp-name": "delete_file"})
    assert calls[1][2]["Mcp-Name"] == "=?base64?w6t4cG9ydA==?=" and "mcp-name" not in calls[1][2]


def test_a_quiet_stream_gets_a_heartbeat(door, web, monkeypatch):
    monkeypatch.setattr(mcpdoor, "KEEPALIVE", 0.05)

    class Slow(Reply):
        def readline(self, n=-1):
            time.sleep(0.2)
            return super().readline(n)

    web(lambda m, u, h, b: Slow(200, b"data: " + json.dumps(ok(b)).encode() + b"\n\n", "text/event-stream"))
    c = http.client.HTTPConnection("127.0.0.1", door.http.server_address[1], timeout=20)
    c.request("POST", "/docs", json.dumps(rpc("ping")), {"Authorization": f"Bearer {door.key}"})
    raw = c.getresponse().read()
    assert b": waiting\n\n" in raw and b'"result"' in raw


def test_an_answer_that_is_nested_too_deep_does_not_hang(door, web):
    deep = b'{"id":1,"result":' + b"[" * 200000 + b"]" * 200000 + b"}"
    web(lambda *a: Reply(200, deep))
    assert "cannot read" in ask(door, "docs", rpc("x"))[1][0]["error"]["message"]


def test_an_id_that_comes_back_in_another_form():
    assert mcpdoor.id_key({"id": 1.0}) == mcpdoor.id_key({"id": 1}) != mcpdoor.id_key({"id": "1"})


# ------------------------------------------------------------------------------------------ blocked tools


def test_a_blocked_tool_is_not_listed_and_not_called(door, web, seen):
    listed = {"tools": [{"name": "read"}, {"name": "delete_file"}]}
    calls = web(lambda m, u, h, b: Reply(200, {"jsonrpc": "2.0", "id": b["id"], "result": listed}))
    assert ask(door, "docs", rpc("tools/list"))[1][0]["result"] == {"tools": [{"name": "read"}]}
    got = ask(door, "docs", tool("delete_file"))[1][0]["result"]
    assert got["isError"] and "blocked for helpers" in got["content"][0]["text"] and len(calls) == 1
    s = start(door)
    assert ask(door, "files", rpc("tools/list"), **s)[1][-1]["result"] == {"tools": [{"name": "read"}]}
    assert ask(door, "files", tool("files.delete"), **s)[1][-1]["result"]["isError"]
    assert {"called": "files.delete"} not in seen()


def test_the_call_log_has_no_contents(ws, door, web, run):
    web(lambda m, u, h, b: Reply(200, ok(b)))
    ask(door, "docs", tool("read", path="/private/plan.txt"))
    ask(door, "docs", tool("delete_file", path="x"))
    ask(door, "docs", tool("tok is hunter2 !"))
    s = start(door)
    ask(door, "files", tool("bad"), **s)
    rows = mcpdoor.read_calls(ws)
    assert [(r["server"], r["tool"], r["result"]) for r in rows] == [
        ("docs", "read", "ok"),
        ("docs", "delete_file", "refused"),
        ("docs", "(odd name)", "ok"),
        ("files", "bad", "error"),
    ]
    assert all(r["run"] == "r_1" and r["ticket"] == door.tid and len(r["args"]) == 16 for r in rows)
    text = (runs.run_dir(ws) / "mcp-calls" / "r_1.jsonl").read_text()
    assert "plan.txt" not in text and "hunter2" not in text
    assert door.hash({"a": 1, "b": 2}) == door.hash({"b": 2, "a": 1})
    out = run("mcp", "log", "--server", "docs")[1]
    assert "docs delete_file: refused (blocked)" in out and "files" not in out
    assert f"  {tickets.load(ws, door.tid)['key']}  docs" in out and door.tid not in out
    assert len(json.loads(run("mcp", "log", "--ticket", door.tid, "--last", "1", "--json")[1])["calls"]) == 1


# ------------------------------------------------------------------------------------------ a program


def test_a_program_gets_its_key_and_the_helper_does_not(ws, door, seen):
    mcpsignin.save_token(ws, "files", "files-key-12345678", env="FILES_API_KEY")
    s = start(door)
    r, got = ask(door, "files", tool("read"), **s)
    assert got[-1]["result"]["content"][0]["text"] == "did read"
    assert seen()[0]["key"] == "files-key-12345678" and seen()[0]["door"] is None
    env = door.helper_env({})
    assert env == {"ORCH_MCP_KEY": door.key}


def test_progress_and_questions_of_a_program_reach_the_helper(door):
    s = start(door)
    msg = tool("steps", 5)
    msg["params"]["_meta"] = {"progressToken": "p1"}
    got = ask(door, "files", msg, **s)[1]
    assert [m.get("method") for m in got] == ["notifications/progress", None]
    out = []
    t = threading.Thread(target=lambda: out.append(ask(door, "files", tool("ask", 6), **s)[1]))
    t.start()
    time.sleep(0.5)
    r, _ = ask(door, "files", {"jsonrpc": "2.0", "id": "s1", "result": {"roots": []}}, **s)
    t.join(10)
    assert r.status == 202 and [m.get("method") for m in out[0]] == ["roots/list", None]
    assert out[0][1]["result"]["content"][0]["text"] == '{"roots": []}'


def test_a_message_right_after_an_answer_is_not_lost(door):
    start(door)
    s = next(iter(door.upstreams["files"].sessions.values()))
    q = s.wait_for(rpc("x", 7))
    s.took([{"jsonrpc": "2.0", "id": 7, "result": {}}, {"jsonrpc": "2.0", "method": "notifications/late"}])
    assert q.get_nowait()["id"] == 7 and q.empty()  # that request is still closing
    assert s.listen().get_nowait()["method"] == "notifications/late"
    newer = s.wait_for(rpc("y", 7))
    s.forget(rpc("x", 7), q)  # the first one is closed now
    s.took({"jsonrpc": "2.0", "id": 7, "result": {}})
    assert newer.get_nowait()["id"] == 7


def test_a_new_stream_takes_over_from_a_dropped_one(door):
    start(door)
    s = next(iter(door.upstreams["files"].sessions.values()))
    s.took({"jsonrpc": "2.0", "method": "notifications/early"})
    old = s.listen()
    new = s.listen()
    s.took({"jsonrpc": "2.0", "method": "notifications/late"})
    assert old.get_nowait() is None
    assert [new.get_nowait()["method"] for _ in "ab"] == ["notifications/early", "notifications/late"]
    s.unlisten(old)
    assert s.listener is new


def test_a_program_that_ends_says_why_without_its_key(ws, door):
    mcpsignin.save_token(ws, "files", "files-key-12345678", env="FILES_API_KEY")
    s = start(door)
    text = ask(door, "files", tool("die"), **s)[1][-1]["result"]["content"][0]["text"]
    assert "no luck with [hidden]" in text
    assert ask(door, "files", tool("read"), **s)[0].status == 404  # the tool starts a new session by itself
    assert ask(door, "files", tool("read"), **start(door))[0].status == 200


def test_sessions_are_the_doors_own(door):
    assert ask(door, "files", tool("read"))[0].status == 400
    assert ask(door, "files", tool("read"), **{"Mcp-Session-Id": "x"})[0].status == 404
    s = start(door)
    assert ask(door, "files", {"jsonrpc": "2.0", "method": "notifications/initialized"}, **s)[0].status == 202
    assert ask(door, "files", None, "DELETE", **s)[0].status == 200
    assert ask(door, "files", tool("read"), **s)[0].status == 404


def test_programs_end_with_the_run_and_with_the_turn(door):
    start(door)
    first = next(iter(door.upstreams["files"].sessions.values())).proc
    door.turn_over()
    assert first.poll() is not None
    start(door)
    second = next(iter(door.upstreams["files"].sessions.values())).proc
    door.close()
    assert second.poll() is not None
    with pytest.raises(OSError):
        ask(door, "files", rpc("ping"))


def test_a_busy_program_is_never_ended_for_a_new_one(door, monkeypatch):
    monkeypatch.setattr(mcpdoor_up, "MAX_SESSIONS", 2)
    start(door)
    start(door)
    up = door.upstreams["files"]
    a, b = up.sessions.values()
    a.waiting["busy"] = (None, None)
    start(door)
    assert a.alive and not b.alive
    for s in up.sessions.values():
        s.waiting["busy"] = (None, None)
    r, got = ask(door, "files", rpc("initialize"))
    assert "already open 2 times" in got[0]["error"]["message"]
    for s in up.sessions.values():
        s.waiting.clear()


def test_a_program_that_starts_while_the_turn_ends_does_not_stay(door, monkeypatch):
    real, procs = mcpdoor_up.Program.start, []

    def start_late(self):
        door.turn_over()
        real(self)
        procs.append(self.proc)

    monkeypatch.setattr(mcpdoor_up.Program, "start", start_late)
    assert "has ended" in ask(door, "files", rpc("initialize"))[1][0]["error"]["message"]
    assert procs[0].poll() is not None


def test_a_program_gets_no_key_of_the_helper_tool():
    env = {
        "PATH": "/bin",
        "ANTHROPIC_API_KEY": "a",
        "CLAUDE_CODE_OAUTH_TOKEN": "b",
        "GH_TOKEN": "c",
        "ORCH_MCP_KEY": "d",
        "ORCH_RELAY_ADMIN_TOKEN": "e",
        "ANTHROPIC_CUSTOM_HEADERS": "f",
        "ORCH_ROOT": "/w",
        "CLAUDE_CONFIG_DIR": "/x",
        "AWS_SECRET_ACCESS_KEY": "for the person's own server",
    }
    assert set(mcpdoor_up.program_env(env)) == {
        "PATH",
        "CLAUDE_CONFIG_DIR",
        "AWS_SECRET_ACCESS_KEY",
        "ORCH_ROOT",
    }


def test_a_bare_program_name_is_never_taken_from_the_working_folder(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(mcpdoor_up.shutil, "which", lambda p, **k: asked.append(p))
    with pytest.raises(Refused):
        mcpdoor_up.program_argv(
            "npx", [], tmp_path, {"Path": os.pathsep.join([".", "", str(tmp_path / "bin")])}
        )
    assert asked == [str(tmp_path / "bin" / "npx")]


def test_a_missing_program_is_said(ws, new_ticket):
    _admin(ws, {"gone": {"command": "no-such-program-here"}})
    d = mcpdoor.open_for(ws, "r_2", new_ticket("y"), ws, dict(os.environ))
    try:
        assert "was not found" in ask(d, "gone", rpc("initialize"))[1][0]["error"]["message"]
    finally:
        d.close()


def test_a_windows_launcher_refuses_what_cmd_would_read(tmp_path, monkeypatch):
    monkeypatch.setattr(mcpdoor_up.shutil, "which", lambda *a, **k: r"C:\n\npx.CMD")
    env = {"PATH": str(tmp_path)}
    assert mcpdoor_up.program_argv("npx", ["-y", "a b"], tmp_path, env)[0] == r"C:\n\npx.CMD"
    with pytest.raises(Refused, match="launcher"):
        mcpdoor_up.program_argv("npx", ["x&calc"], tmp_path, env)


# ------------------------------------------------------------------------------------------ an old SSE server


def test_an_old_sse_server_and_its_send_address(ws, new_ticket, web):
    class Live(Reply):
        def __init__(self, first):
            super().__init__(200, b"", "text/event-stream")
            self.lines, self.more = [first, b"\n"], threading.Event()

        def readline(self, n=-1):
            while not self.lines:
                self.more.wait(5)
                self.more.clear()
            return self.lines.pop(0)

    for to, good in (("/send?s=1", True), ("https://evil.example/send", False)):
        _admin(ws, {"old": {"url": "https://old.example/sse"}})
        mcpsignin.save_token(ws, "old", TOKEN)
        live = Live(b"event: endpoint\n")
        live.lines.insert(1, f"data: {to}\n".encode())

        def answer(method, url, headers, body, live=live):
            if method == "GET":
                return live
            live.lines += [b"data: " + json.dumps(ok(body)).encode() + b"\n", b"\n"]
            live.more.set()
            return Reply(202)

        calls = web(answer)
        calls.clear()
        d = mcpdoor.open_for(ws, "r_3", new_ticket("z"), ws, dict(os.environ))
        try:
            got = ask(d, "old", rpc("initialize"))[1][-1]
        finally:
            d.close()
        assert all(c[2]["Authorization"] == f"Bearer {TOKEN}" for c in calls)
        if good:
            assert got["result"] == {"content": []} and calls[1][1] == "https://old.example/send?s=1"
        else:
            assert "where to send" in got["error"]["message"] and len(calls) == 1


# ------------------------------------------------------------------------------------------ the run


def test_the_planned_start_is_filled_with_the_real_address(ws, door):
    argv, note = mcplist.hand_over(ws, "claude", ["claude", "-p", "--", "hi"], "r_1")
    f = mcplist.run_file(ws, "r_1")
    assert note is None and "127.0.0.1" not in f.read_text() and door.key not in f.read_text()
    door.fill(argv)
    doc = json.loads(f.read_text())["mcpServers"]
    assert doc["files"] == {
        "type": "http",
        "url": f"{door.address}/files",
        "headers": {"Authorization": f"Bearer {door.key}"},
    }
    argv, _ = mcplist.hand_over(ws, "codex", ["codex", "exec", "--", "hi"], "r_1")
    argv = door.fill(argv)
    assert f"{door.address}/docs" in " ".join(argv) and door.key not in " ".join(argv)


def test_the_door_is_kept_off_a_web_proxy(door):
    assert (
        door.helper_env({"HTTPS_PROXY": "http://p:1", "NO_PROXY": "a.example"})["no_proxy"]
        == "a.example,127.0.0.1"
    )
    assert "NO_PROXY" not in door.helper_env({"HTTPS_PROXY": "http://p:1", "no_proxy": "*"})


def test_no_servers_no_door_and_an_error_never_blocks(proj, new_ticket, monkeypatch):
    tid = new_ticket("x")
    assert isinstance(mcpdoor.open_for(proj, "r_1", tid, proj, {}), mcpdoor.NoDoor)

    def boom(*a):
        raise OSError("no sockets")

    monkeypatch.setattr(mcplist, "entries", boom)
    d = mcpdoor.open_for(proj, "r_1", tid, proj, {})
    assert d.fill(["a"]) == ["a"] and d.helper_env({}) == {}
    assert "not reachable in this run" in json.dumps(tickets.load(proj, tid))


def test_a_run_that_starts_another_does_not_pass_its_door_on(proj, monkeypatch):
    monkeypatch.setenv("ORCH_MCP_KEY", "of-this-run")
    assert "ORCH_MCP_KEY" not in runs._agent_environ(proj)


def test_a_real_run_gets_the_door_and_no_sign_in(ws, new_ticket, tmp_path, monkeypatch):
    """The whole path: a one-step run of a fake helper that reads its server file and calls a tool."""
    mcpsignin.save_token(ws, "files", "files-key-12345678", env="FILES_API_KEY")
    helper = tmp_path / "helper.py"
    helper.write_text(
        "import json, os, sys, urllib.request as u\n"
        "s = json.load(open(sys.argv[1]))['mcpServers']['files']\n"
        "def go(m, **h):\n"
        "    q = u.Request(s['url'], json.dumps(m).encode(), {**s['headers'], **h})\n"
        "    return u.build_opener(u.ProxyHandler({})).open(q)\n"
        "r = go({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}})\n"
        "sid = r.headers['Mcp-Session-Id']; r.read()\n"
        "c = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'read'}}\n"
        "print(go(c, **{'Mcp-Session-Id': sid}).read().decode())\n"
        "print('KEY IN ENV' if 'files-key' in json.dumps(dict(os.environ)) else 'no key in env')\n"
    )
    tid = new_ticket("real")
    rec = runs.claim(ws, tid, "agent:claude", "claude", "oneshot")
    rec = rec[0] if isinstance(rec, tuple) else rec
    mcplist.hand_over(ws, "claude", ["claude", "--", "x"], rec["run"])
    argv = [sys.executable, str(helper), str(mcplist.run_file(ws, rec["run"]))]
    runs.wrap(ws, rec["run"], tid, "claude", argv)
    log = "\n".join(p.read_text(errors="replace") for p in (ws / ".orch" / "run" / "logs").glob(f"{tid}*"))
    assert "did read" in log and "no key in env" in log and "KEY IN ENV" not in log
    assert [r["tool"] for r in mcpdoor.read_calls(ws, ticket=tid)] == ["read"]
    assert mcpdoor._open == [] and not mcplist.run_file(ws, rec["run"]).exists()
