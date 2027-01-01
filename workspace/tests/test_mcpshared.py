"""ORCH-5192: a server the relay admin signed in to once for the team, called through the relay
(contracts/mcp-shared.md). The relay is a small real HTTP server here; relay/tests/mcp_shared_door.rs runs the
same way with the real one."""

import base64
import http.server
import json
import os
import re
import socket
import threading
import time
from pathlib import Path

import pytest
from test_mcpdoor import ask, rpc, tool

from orch import mcpdoor, mcplist, mcpshared, mcpsignin, net
from orch.errors import Refused

VEC = json.loads(
    (Path(__file__).parents[2] / "contracts" / "vectors" / "mcp-shared-v1.json").read_text(encoding="utf-8")
)
TOKEN = "example-relay-key"
WS = "ws_abc1234567"
CALL = VEC["call_id"]
TOOLS = [
    {"name": n, "description": "x", "inputSchema": {"type": "object"}} for n in ("add_note", "find_customer")
]


class Relay:
    """Answers as `say` tells; keeps what came."""

    def __init__(self):
        self.seen, self.say, self.gone = [], self.good, threading.Event()
        relay = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _do(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                head = {k.lower(): v for k, v in self.headers.items()}
                msg = json.loads(raw) if raw else None
                relay.seen.append(
                    {"method": self.command, "path": self.path, "headers": head, "message": msg}
                )
                relay.say(self, msg)

            do_POST = do_GET = do_DELETE = _do

            def answer(self, status, body=b"", ctype="application/json", **headers):
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                for k, v in headers.items():
                    self.send_header(k.replace("_", "-"), v)
                self.end_headers()
                self.wfile.write(raw)

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        self.http.handle_error = lambda *a: None
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()

    @staticmethod
    def good(h, msg):
        if msg is None:
            return h.answer(204)
        if "id" not in msg:
            return h.answer(202)
        res = {"tools": TOOLS} if msg["method"] == "tools/list" else result("1 found")
        h.answer(200, {"jsonrpc": "2.0", "id": msg["id"], "result": res}, X_Orch_Call=CALL)

    def says(self, status, body=b"", **kw):
        self.say = lambda h, msg: h.answer(status, body, **kw)

    def close(self):
        self.http.shutdown()
        self.http.server_close()


def result(text, code=None, call=CALL, **more):
    return {
        "content": [{"type": "text", "text": text}],
        "_meta": {mcpshared.KEY: {"call": call, "code": code}},
        **more,
    }


@pytest.fixture
def relay():
    r = Relay()
    yield r
    r.close()


def share(root, table, admin=None):
    mcplist.record_admin(root, admin or {}, {n: {"label": v} for n, v in table.items()})


@pytest.fixture
def ws(proj, relay):
    net.secrets_dir(proj).mkdir(parents=True, exist_ok=True)
    link = {"url": relay.url, "workspace": WS, "token": TOKEN}
    (net.secrets_dir(proj) / "relay.json").write_text(json.dumps(link))
    share(proj, {"crm": "Customer list", "tasks": "Tasks"})
    return proj


@pytest.fixture
def opened(ws, new_ticket):
    doors = []

    def _open(run="r_1"):
        d = mcpdoor.open_for(ws, run, new_ticket("x"), ws, dict(os.environ))
        assert isinstance(d, mcpdoor.Door)
        doors.append(d)
        return d

    yield _open
    for d in doors:
        d.close()


@pytest.fixture
def door(opened):
    return opened()


def text_of(msg):
    return msg["result"]["content"][0]["text"]


def words(code, **kw):
    return VEC["errors"][code]["text"].format(**{"server": "crm", "tool": "find_customer", **kw})


# ------------------------------------------------------------------------------------ what the refresh says


@pytest.mark.parametrize("case", VEC["refresh"], ids=lambda c: c["name"])
def test_which_server_a_name_means(ws, case):
    admin = case["refresh"].get("mcp", {})
    (net.secrets_dir(ws) / "mcp.json").write_text(json.dumps({"mcpServers": admin}))
    for name in case["own"]:
        own = {"command": "npx", "args": [name]}
        mcplist.put(ws, name, own)
        mcplist._set_ok(ws, name, mcplist.version(own))
    mcplist.record_admin(ws, admin, case["refresh"].get("mcp_shared"))
    on = {e["name"]: e["source"] for e in mcplist.entries(ws) if e["state"] == "on"}
    assert {n: {"workspace": "own"}.get(s, s) for n, s in on.items()} == case["from"]


def test_no_relay_no_shared_server(ws):
    (net.secrets_dir(ws) / "relay.json").unlink()
    assert mcplist.entries(ws) == [] and mcplist.handed(ws) == {}


def test_a_shared_name_is_taken_and_never_signed_in_to_here(ws, run):
    with pytest.raises(Refused, match="shares a server named crm"):
        mcplist.add(ws, "crm", url="https://crm.example/mcp")
    for act in (lambda: mcpsignin.target(ws, "crm"), lambda: mcpsignin.save_token(ws, "crm", "abcdefgh1234")):
        with pytest.raises(Refused, match="nothing to sign in to here"):
            act()
    with pytest.raises(Refused, match="needs no OK here"):
        mcplist.approve(ws, "crm", checked=True)
    code, out, _ = run("mcp", "list")
    assert code == 0 and "crm  (admin): helpers get it, signed in by your relay admin" in out


def test_a_sign_in_of_the_workspaces_own_server_never_reaches_the_relay(ws, opened, relay):
    share(ws, {})
    mcplist.put(ws, "crm", {"url": "https://own.example/mcp"})
    mcplist._set_ok(ws, "crm", mcplist.version({"url": "https://own.example/mcp"}))
    mcpsignin.save_token(ws, "crm", "own-sign-in-1234567")
    share(ws, {"crm": "Customer list"})
    ask(opened(), "crm", tool("find_customer"))
    assert relay.seen and "own-sign-in" not in json.dumps(relay.seen)


# ------------------------------------------------------------------------------------ what leaves


def test_only_what_the_relay_needs_leaves(door, relay):
    case = next(c for c in VEC["messages"] if c["name"] == "call-drops-extras")
    params = {k: v for k, v in case["message"]["params"].items() if k != "Name"}  # the door refuses that one
    r, (got,) = ask(door, "crm", {**case["message"], "params": params}, **case["headers"])
    assert r.status == 200 and text_of(got) == "1 found"
    (sent,) = relay.seen
    assert sent["path"] == "/v1/mcp/shared/crm"
    allowed = {
        "authorization",
        "x-orch-workspace",
        "x-orch-version",
        "content-type",
        "content-length",
        "accept",
    }
    mcp = {k for k in sent["headers"] if k.startswith("mcp-")}
    assert {k for k in sent["headers"]} - mcp <= allowed | {
        "host",
        "connection",
        "accept-encoding",
        "user-agent",
    }
    assert sent["headers"]["authorization"] == f"Bearer {TOKEN}" and sent["headers"]["x-orch-workspace"] == WS
    assert door.key not in json.dumps(sent)
    assert set(sent["message"]["params"]) == {"name", "arguments", "_meta"}
    assert set(sent["message"]["params"]["_meta"]) == {mcpshared.META_VERSION, mcpshared.META_CAPS}
    for hidden in ("progressToken", "traceparent", "requestState", "inputResponses", "run-7f", "elicitation"):
        assert hidden not in json.dumps(sent)


def test_a_header_value_goes_up_as_the_contract_writes_it():
    seen = 0
    for c in VEC["params"]:
        for k, v in c["headers"].items() if isinstance(c["headers"], dict) else ():
            assert mcpshared.headers({k: v}, {}) == {k: v}, c["name"]
            seen += 1
    assert seen >= 8
    assert mcpshared.headers({"mcp-param-x": "=?base64?%%%?=", "mcp-param-y": "=?utf8?q?x?="}, {}) == {}


SECRET = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"


@pytest.mark.parametrize("where", ["value", "name", "deep", "header", "encoded", "method", "id"])
def test_a_secret_never_leaves(door, relay, where):
    msg, head = tool("find_customer", query="x"), {}
    if where == "value":
        msg["params"]["arguments"]["query"] = f"with {SECRET} in it"
    elif where == "name":
        msg["params"]["arguments"][SECRET] = 1
    elif where == "deep":
        msg["params"]["arguments"]["a"] = [{"b": [SECRET]}]
    elif where == "header":
        head = {"Mcp-Param-Region": SECRET}
    elif where == "encoded":
        head = {"Mcp-Param-Region": f"=?base64?{base64.b64encode(SECRET.encode()).decode()}?="}
    elif where == "method":
        msg = rpc(SECRET)
    else:
        msg["id"] = SECRET
    _, (got,) = ask(door, "crm", msg, **head)
    assert relay.seen == []
    said = got["error"]["message"] if where == "method" else text_of(got)
    assert said == words("secret_found", kinds="GitHub token")
    assert (
        SECRET not in (mcpdoor.calls_dir(door.root) / "r_1.jsonl").read_text() if where != "method" else True
    )


@pytest.mark.parametrize(
    "args",
    [
        {"password": "Tr0ub4dor&3xQz9"},
        {"auth": {"client_secret": "q8Zr2Lm5Vx7Kp1Wd"}},
        {"api_key": ["q8Zr2Lm5Vx7Kp1Wd"]},
        {"password": 48151623421},
        {"password": {"value": "Tr0ub4dor&3xQz9"}},
        {"page_token": {"password": "Tr0ub4dor&3xQz9"}},
        {"token": {"password": "Tr0ub4dor&3xQz9"}},
        {"password": {"next_token": "Tr0ub4dor&3xQz9"}},
    ],
)
def test_a_password_known_only_by_its_name_never_leaves(door, relay, args):
    _, (got,) = ask(door, "crm", tool("find_customer", **args))
    assert relay.seen == [] and "hold a secret (password or secret value)" in text_of(got)
    ask(door, "crm", tool("find_customer"), **{"Mcp-Param-Password": "Tr0ub4dor&3xQz9"})
    assert relay.seen == []


@pytest.mark.parametrize(
    "args",
    [
        {"headers": [{"name": "password", "value": "Tr0ub4dor&3xQz9"}]},
        {"form": {"key": "client_secret", "value": "q8Zr2Lm5Vx7Kp1Wd"}},
        {"password": 4815162342.5},
        {"password": {"value": 4815162342.5}},
        {"client_secret": [4815162342.5]},
    ],
)
def test_a_password_named_beside_its_value_never_leaves(door, relay, args):
    _, (got,) = ask(door, "crm", tool("find_customer", **args))
    assert relay.seen == [] and "hold a secret (password or secret value)" in text_of(got)


def test_an_ordinary_name_and_value_pair_is_no_secret(door, relay):
    args = {
        "filter": [{"name": "region", "value": "north"}, {"key": "page_token", "value": "CAUQAA12xZ"}],
        "field": {"name": "password", "type": "text", "required": True},
        "price": 12.5,
    }
    ask(door, "crm", tool("find_customer", **args))
    assert relay.seen[0]["message"]["params"]["arguments"] == args


def test_ordinary_arguments_are_no_secret(door, relay):
    args = {
        "query": "password reset for Müller",
        "max_tokens": 4096,
        "key": "region",
        "page_token": "CAUQAA12xZ",
        "nextPageToken": "EAAaB1BUOkNBVQ",
        "session": "abc",
        "id": "3f2b8c1e-5d4a-4f6b-9e7c-1a2b3c4d5e6f",
        "list": [{"key": "ORCH-1"}],
    }
    params = {"name": "find_customer", "arguments": args}
    msg = {"jsonrpc": "2.0", "id": "b1f0c9d2-77aa-4e0b-8c55-0f9e8d7c6b5a", "method": "tools/call"}
    ask(door, "crm", {**msg, "params": params})
    assert relay.seen[0]["message"]["params"]["arguments"] == args


def test_a_check_that_cannot_run_sends_nothing(door, relay, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError

    monkeypatch.setattr("orch.secretscan.find", broken)
    _, (got,) = ask(door, "crm", tool("find_customer"))
    assert "nothing was sent" in text_of(got) and relay.seen == []
    assert mcpdoor.read_calls(door.root)[-1]["result"] == "refused"


# ------------------------------------------------------------------------------------ the door's own cases


@pytest.mark.parametrize("case", VEC["door"], ids=lambda c: c["name"])
def test_the_doors_answers(ws, opened, relay, case, monkeypatch):
    msg, head, want = tool(case["tool"], query="x"), {}, case["expect"]
    if case.get("blocked"):
        mcplist.block(ws, "crm", case["blocked"])
    if case.get("secrets"):
        msg["params"]["arguments"]["query"] = SECRET
    if case.get("size"):
        empty = len(mcpdoor.dump(mcpshared.message(tool(case["tool"], query=""))))
        msg["params"]["arguments"]["query"] = "a " * ((case["size"] - empty) // 2) + "a" * (
            (case["size"] - empty) % 2
        )
        assert len(mcpdoor.dump(mcpshared.message(msg))) == case["size"]
    if case.get("session"):
        head["Mcp-Session-Id"] = case["session"]
    if case.get("status"):
        body = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "no"}}
        relay.says(case["status"], body if case.get("json_rpc") else {"error": "x", "message": "y"})
    if case.get("relay") == "away":
        relay.close()
    if case.get("relay") == "lost":
        relay.say = lambda h, m: h.connection.shutdown(socket.SHUT_RDWR)
    d = opened()
    if case.get("name_is_now"):  # the relay took it away, and the workspace has an own one of that name
        share(ws, {})
        mcplist.put(ws, "crm", {"url": "https://own.example/mcp"})
        mcplist._set_ok(ws, "crm", mcplist.version({"url": "https://own.example/mcp"}))
        relay.says(
            200, {"jsonrpc": "2.0", "id": 1, "result": result(words("not_shared"), "not_shared", None)}
        )
    r, (got,) = ask(d, "crm", msg, **head)
    line = mcpdoor.read_calls(ws)[-1]
    if "passes_on" in want:
        assert r.status == want["passes_on"] and r.getheader("WWW-Authenticate") is None
        return
    assert (r.status, text_of(got)) == (200, want["text"])
    assert (line["result"], line["code"]) == (want["log"], want["code"])
    assert len(relay.seen) == (0 if want["code"] in ("blocked_here", "secret_found", "relay_away") or
                               case.get("size") else 1)  # fmt: skip


def test_the_words_and_the_log_of_every_code_are_the_contracts():
    assert {c: e["log"] for c, e in VEC["errors"].items()} == mcpshared.RESULTS
    for code, text in mcpshared.WORDS.items():
        assert text == VEC["errors"][code]["text"], code


def test_one_byte_less_than_too_big_goes(door, relay):
    empty = len(mcpdoor.dump(mcpshared.message(tool("find_customer", query=""))))
    ask(door, "crm", tool("find_customer", query="é" * ((mcpshared.MAX_CALL - empty) // 6)))
    assert len(relay.seen) == 1


@pytest.mark.parametrize("status", [301, 302, 307, 401, 402, 503])
def test_odd_answers_of_what_stands_between_never_move_the_key(door, relay, status):
    other = Relay()
    try:
        relay.says(status, b"<html>", ctype="text/html", Location=other.url, WWW_Authenticate="Bearer")
        r, (got,) = ask(door, "crm", tool("find_customer"))
        code = {401: "relay_key", 503: "maybe_done"}.get(status, "relay_away")
        assert r.status == 200 and text_of(got) == words(code) and r.getheader("WWW-Authenticate") is None
        assert other.seen == [] and len(relay.seen) == 1  # once, and nowhere else
    finally:
        other.close()


# ------------------------------------------------------------------------------------ answers and the log


@pytest.mark.parametrize("case", VEC["answers"], ids=lambda c: c["name"])
def test_the_relays_answers_and_what_the_log_says(door, relay, case):
    res = case["expect"].get("result")
    if res is None:
        pytest.skip("nothing for the workspace in it")
    relay.says(200, {"jsonrpc": "2.0", "id": 1, "result": res}, X_Orch_Call=CALL)
    _, (got,) = ask(door, "crm", tool("find_customer"))
    assert got["result"] == res
    line = mcpdoor.read_calls(door.root)[-1]
    said = res["_meta"][mcpshared.KEY]
    # after a 401 of the server only the relay knows that the call got there; the code says the same as before
    log = VEC["errors"][said["code"]]["log"] if said["code"] else case["expect"]["log"]
    assert (line["result"], line["code"], line["call"]) == (log, said["code"], said["call"])


def test_a_line_has_the_fields_of_the_contract_and_no_contents(ws, door, relay, run):
    ask(door, "crm", tool("find_customer", query="Muster AG"))
    line = json.loads((mcpdoor.calls_dir(ws) / "r_1.jsonl").read_text())
    assert set(line) == set(VEC["logs"][0]["workspace"])
    assert line["call"] == CALL and "Muster" not in json.dumps(line)
    relay.says(200, {"jsonrpc": "2.0", "id": 1, "result": result("x", "tool_off", isError=True)})
    ask(door, "crm", tool("find_customer"))
    _, out, _ = run("mcp", "log")
    assert "crm find_customer: ok" in out and "crm find_customer: refused (tool off)" in out


def test_an_answer_never_holds_the_relay_key(door, relay):
    relay.says(200, {"jsonrpc": "2.0", "id": 1, "result": result(f"you sent {TOKEN}")})
    _, (got,) = ask(door, "crm", tool("find_customer"))
    assert text_of(got) == "you sent [hidden]"


def _slow(relay, body, seconds=0.5, then=None):
    def say(h, msg):
        h.send_response(200)
        h.send_header("Content-Type", "text/event-stream")
        h.send_header("X-Orch-Call", CALL)
        h.end_headers()
        until = time.monotonic() + seconds
        try:
            while time.monotonic() < until:
                h.wfile.write(b": waiting\n\n")
                h.wfile.flush()
                time.sleep(0.05)
        except OSError:
            relay.gone.set()
            return
        h.wfile.write(body)
        h.close_connection = True

    relay.say = say


def test_a_slow_answer_comes_with_a_heartbeat(door, relay, monkeypatch):
    monkeypatch.setattr(mcpdoor, "KEEPALIVE", 0.1)
    final = {"jsonrpc": "2.0", "id": 1, "result": result("late")}
    _slow(relay, b"data: " + json.dumps(final).encode() + b"\n\n")
    r, msgs = ask(door, "crm", tool("find_customer"))
    assert r.getheader("Content-Type") == "text/event-stream" and [text_of(m) for m in msgs] == ["late"]
    r, msgs = ask(door, "crm", tool("find_customer"), Accept="application/json")
    assert r.getheader("Content-Type") == "application/json" and text_of(msgs[0]) == "late"


def test_a_stream_that_breaks_off_may_have_happened_and_is_in_both_logs(door, relay, monkeypatch):
    monkeypatch.setattr(mcpdoor, "KEEPALIVE", 0.1)
    _slow(relay, b'data: {"jsonrpc"')
    _, (got,) = ask(door, "crm", tool("find_customer"))
    assert text_of(got) == words("maybe_done")
    line = mcpdoor.read_calls(door.root)[-1]
    assert (line["result"], line["code"], line["call"]) == ("unknown", "maybe_done", CALL)
    assert len(relay.seen) == 1


def test_a_refusal_after_the_call_left_is_never_logged_as_not_done(door, relay, monkeypatch):
    def late(self, r, msg):
        raise Refused("too much")

    monkeypatch.setattr(mcpshared.Shared, "_read", late)
    _, (got,) = ask(door, "crm", tool("find_customer"))
    assert text_of(got) == words("maybe_done") and len(relay.seen) == 1
    line = mcpdoor.read_calls(door.root)[-1]
    assert (line["result"], line["code"]) == ("unknown", "maybe_done")


def test_a_helper_that_hangs_up_cuts_its_call(door, relay, monkeypatch):
    monkeypatch.setattr(mcpdoor, "KEEPALIVE", 0.1)
    _slow(relay, b"", seconds=20)
    raw = json.dumps(tool("find_customer")).encode()
    s = socket.create_connection(("127.0.0.1", door.http.server_address[1]))
    head = (
        f"POST /crm HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {door.key}\r\nAccept: text/event-stream\r\n"
    )
    s.sendall(f"{head}Content-Length: {len(raw)}\r\n\r\n".encode() + raw)
    assert b": waiting" in s.recv(4096) + s.recv(4096)
    s.close()
    assert relay.gone.wait(5)
    until = time.monotonic() + 5
    while not mcpdoor.read_calls(door.root) and time.monotonic() < until:
        time.sleep(0.05)
    assert mcpdoor.read_calls(door.root)[-1]["code"] == "maybe_done"


# ------------------------------------------------------------------------------------ sessions and blocking


def test_a_session_is_the_relays_and_only_its_shape_goes_up(door, relay):
    sid = VEC["session"]
    relay.says(200, {"jsonrpc": "2.0", "id": 1, "result": {}}, Mcp_Session_Id=sid)
    start = rpc(
        "initialize", protocolVersion="2025-11-25", capabilities={"roots": {}}, clientInfo={"name": "me"}
    )
    r, _ = ask(door, "tasks", start)
    assert r.getheader("Mcp-Session-Id") == sid
    assert relay.seen[-1]["message"]["params"]["clientInfo"]["name"] == "orch"
    relay.say = relay.good
    ask(door, "tasks", tool("find_customer"), **{"Mcp-Session-Id": sid})
    assert relay.seen[-1]["headers"]["mcp-session-id"] == sid
    ask(door, "tasks", tool("find_customer"), **{"Mcp-Session-Id": "something else"})
    assert "mcp-session-id" not in relay.seen[-1]["headers"]
    r, _ = ask(door, "tasks", None, "DELETE", **{"Mcp-Session-Id": sid})
    assert r.status == 204 and relay.seen[-1]["method"] == "DELETE"
    n = len(relay.seen)
    r, _ = ask(door, "tasks", None, "GET")
    assert (r.status, r.getheader("Allow"), len(relay.seen)) == (405, "POST, DELETE", n)
    r, _ = ask(door, "tasks", {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert r.status == 202


def test_a_workspace_only_narrows(ws, opened, relay, run, monkeypatch):
    assert run("mcp", "block", "crm")[1].splitlines()[:2] == ["add_note", "find_customer"]
    code, out, _ = run("mcp", "block", "crm", "add_note")
    assert code == 0 and "Blocked tools: add_note" in out
    assert "add_note  (blocked here)" in run("mcp", "block", "crm")[1]
    assert "Blocked tools: add_note" in run("mcp", "list")[1]
    share(ws, {"crm": "Customer list"})  # the next refresh keeps it
    d = opened()
    _, (got,) = ask(d, "crm", rpc("tools/list"))
    assert [t["name"] for t in got["result"]["tools"]] == ["find_customer"]
    monkeypatch.setattr(mcplist, "is_person", lambda *a, **k: False)

    def helper(root, by=None):
        raise Refused("no")

    monkeypatch.setattr(mcplist, "require_person", helper)
    code, _, err = run("mcp", "block", "crm", "--none")
    assert code != 0 and "Only a person" in err and mcplist.blocked_here(ws, "crm") == ["add_note"]
    monkeypatch.setattr(mcplist, "require_person", lambda root, by=None: None)
    assert run("mcp", "block", "crm", "--none")[0] == 0 and mcplist.blocked_here(ws, "crm") == []


def test_blocking_works_for_the_admins_other_servers_and_not_for_own_ones(ws, run):
    admin = {"docs": {"url": "https://docs.example/mcp", "blocked_tools": ["delete"]}}
    (net.secrets_dir(ws) / "mcp.json").write_text(json.dumps({"mcpServers": admin}))
    share(ws, {}, admin)
    mcplist.block(ws, "docs", ["write"])
    assert mcplist.handed(ws)["docs"]["blocked_tools"] == ["delete", "write"]
    mcplist.put(ws, "mine", {"command": "npx", "args": ["x"]})
    assert "--block" in run("mcp", "block", "mine", "x")[2]
    assert "shares no server named nope" in run("mcp", "block", "nope", "x")[2]


def test_off_here_and_the_start_of_a_helper(ws, new_ticket):
    argv, _ = mcplist.hand_over(ws, "claude", ["claude", "-p", "hi"], "r_9")
    text = mcplist.run_file(ws, "r_9").read_text()
    assert "crm" in json.loads(text)["mcpServers"] and TOKEN not in text + " ".join(argv)
    mcplist.set_off(ws, "crm", True)
    assert "crm" not in mcplist.handed(ws) and "tasks" in mcplist.handed(ws)


def test_nothing_of_the_team_sign_in_is_in_the_workspace(ws, door, relay):
    ask(door, "crm", tool("find_customer"))
    text = "\n".join(
        p.read_text(errors="replace")
        for p in (ws / ".orch").rglob("*")
        if p.is_file() and p.name != "relay.json"
    )
    assert TOKEN not in text and not re.search(r"example-team", text)
