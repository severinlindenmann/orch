"""mcp-shared.md (ORCH-5189): a second reading of its rules in Python, to check vectors/mcp-shared-v1.json, and the checks
that hold the document, the schema, the examples and the vectors together. Called by contracts/validate.py (kind
mcp-shared). It is no product code: the relay (ORCH-5190, 5191) and the workspace (ORCH-5192) replay the vectors.
"""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import hmac
import json
import re

KEY = "io.severin.orch/mcp-shared"
MCP = "io.modelcontextprotocol/"
NEWER = ["2026-07-28"]
OLDER = ["2025-11-25", "2025-06-18", "2025-03-26"]
NAME = re.compile(r"[a-z0-9_-]{1,64}")
TOOL = re.compile(r"[A-Za-z0-9_./-]{1,128}")
TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
DEEP = 64


def _words(vec, code, server, **more):
    return vec["errors"][code]["text"].format(server=server, **more)


# ---- section 1


def refresh(case):
    """Where each server a helper gets comes from: relay (shared), admin (`mcp`) or own."""
    got = {n: "own" for n in case["own"]}
    got.update({n: "admin" for n in case["refresh"].get("mcp", {})})
    for name, entry in (case["refresh"].get("mcp_shared") or {}).items():
        label = entry.get("label") if isinstance(entry, dict) else None
        if NAME.fullmatch(name) and isinstance(label, str) and 1 <= len(label) <= 64 and label.isprintable():
            got[name] = "relay"
    return got


# ---- section 4.3


def header_value(v):
    text = {True: "true", False: "false"}[v] if isinstance(v, bool) else str(v)
    plain = text.isascii() and text.isprintable() and text == text.strip() and not text.startswith("=?")
    return text if plain else "=?base64?" + base64.b64encode(text.encode()).decode() + "?="


def _read_header(v):
    if v.startswith("=?base64?") and v.endswith("?="):
        try:
            return base64.b64decode(v[9:-2], validate=True).decode()
        except ValueError:
            return None
    return v


def _same(v):
    """A header value for comparing: decoded, a number by its value."""
    text = _read_header(v)
    return float(text) if text and re.fullmatch(r"-?[0-9]+(\.0+)?", text) else text


def marks(schema):
    """[(path, mark)] of the x-mcp-header marks, or None when they break the MCP rules (the tool cannot be ticked)."""
    found, seen = [], 0

    def walk(node, path):
        for name, prop in (node.get("properties") or {}).items():
            if not isinstance(prop, dict):
                continue
            if "x-mcp-header" in prop:
                found.append(([*path, name], prop["x-mcp-header"], prop.get("type")))
            walk(prop, [*path, name])

    def count(node):
        nonlocal seen
        if isinstance(node, dict):
            seen += "x-mcp-header" in node
            for v in node.values():
                count(v)
        elif isinstance(node, list):
            for v in node:
                count(v)

    walk(schema, [])
    count(schema)
    names = [m for _, m, _ in found]
    ok = all(isinstance(m, str) and TOKEN.fullmatch(m) and t in ("string", "integer", "boolean") for _, m, t in found)
    if seen != len(found) or not ok or len({m.lower() for m in names}) != len(names):
        return None
    return [(p, m) for p, m, _ in found]


def param_headers(schema, args):
    out = {}
    for path, mark in marks(schema) or []:
        v = args
        for step in path:
            v = v.get(step) if isinstance(v, dict) else None
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        if isinstance(v, (str, int)):
            out[f"mcp-param-{mark.lower()}"] = header_value(v)
    return out


def _too_far(schema, args):
    """A marked whole number beyond what MCP lets into a header."""
    values = (v for k, v in param_headers(schema, args).items())
    return any(re.fullmatch(r"-?[0-9]{16,}", v) and abs(int(v)) > 2**53 - 1 for v in values)


# ---- sections 2 to 4: one message at the relay


def _depth(v):
    if isinstance(v, (dict, list)):
        return 1 + max((_depth(x) for x in (v.values() if isinstance(v, dict) else v)), default=0)
    return 0


def _beyond(n):
    """A whole number that needs more than 64 bits: a relay that rounds it could name another thing."""
    return type(n) is int and not -(2**63) <= n < 2**64


def _any_beyond(v):
    if isinstance(v, (dict, list)):
        return any(map(_any_beyond, v.values() if isinstance(v, dict) else v))
    return _beyond(v)


def _beyond_as_text(v):
    if isinstance(v, dict):
        return {k: _beyond_as_text(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_beyond_as_text(x) for x in v]
    return str(v) if _beyond(v) else v


def _http(status, error, **headers):
    return {"status": status, "error": error, **({"headers": headers} if headers else {})}


def _rpc(status, rid, code, **data):
    return {"status": status, "message": {"jsonrpc": "2.0", "id": rid, "error": {"code": code, **data}}}


def _refused(vec, server, msg, code, newer, logged=True):
    rid, call = msg.get("id"), vec["call_id"] if logged else None
    text = _words(vec, code, server)
    if msg["method"] != "tools/call":
        data = {"message": text, "data": {"call": None, "code": code}}
        return {"status": 200, "message": {"jsonrpc": "2.0", "id": rid, "error": {"code": 4000, **data}}}
    result = {"content": [{"type": "text", "text": text}], "isError": True, "_meta": {KEY: {"call": call, "code": code}}}
    if newer:
        result["resultType"] = "complete"
    return {"status": 200, "message": {"jsonrpc": "2.0", "id": rid, "result": result}}


def receive(vec, case):
    """What the relay answers, or {"up": the call it sends to the real server}."""
    limits, given = vec["limits"], case.get("given", {})
    h = {**vec["headers"], **{k.lower(): v for k, v in case.get("headers", {}).items()}}
    m = re.fullmatch(r"/v1/mcp/shared/([a-z0-9_-]{1,64})", case["path"])
    if m is None:
        return _http(404, "not_found")
    server = m.group(1)
    if case.get("http", "POST") not in ("POST", "DELETE"):
        return _http(405, "not_allowed", allow="POST, DELETE")
    if any(h[k] != vec["headers"][k] for k in ("authorization", "x-orch-workspace")):
        return _http(401, "unauthorized")
    if "origin" in h:
        return _http(403, "forbidden")
    if given.get("messages_this_minute", 0) >= limits["messages_a_minute"]:
        return _http(429, "rate_limited")
    if case.get("size", 0) > limits["call_bytes"]:
        return _http(413, "too_large")
    try:
        msg = json.loads(case["raw"]) if "raw" in case else case["message"]
        if not isinstance(msg, dict) or not isinstance(msg.get("method"), str) or _depth(msg) > DEEP:
            raise ValueError
        rid, params = msg.get("id"), msg.get("params", {})
        if isinstance(rid, bool) or not isinstance(rid, (str, int, type(None))) or not isinstance(params, dict):
            raise ValueError
        if ("id" in msg and rid is None) or (msg["method"] == "tools/call" and rid is None):
            raise ValueError
        if msg["method"] == "tools/call" and not (
            isinstance(params.get("name"), str) and isinstance(params.get("arguments", {}), dict)
        ):
            raise ValueError
    except ValueError:
        return _http(400, "invalid")
    if _any_beyond(msg):
        return _rpc(400, rid, -32602)
    method, is_call = msg["method"], msg["method"] == "tools/call"
    done = {"status": 202}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    version = meta.get(MCP + "protocolVersion")
    sent = h.get("mcp-protocol-version")
    newer = version is not None or (sent is not None and sent not in OLDER and method != "initialize")
    here = vec["servers"].get(server) if server not in given.get("not_ticked", []) else None

    if is_call and given.get("calls_this_minute", 0) >= limits["calls_a_minute"]:
        return _refused(vec, server, msg, "rate_limited", newer, logged=False)
    if here is None:
        return _refused(vec, server, msg, "not_shared", newer) if rid is not None else done

    tools = {t["name"]: t for t in here["tools"]}
    if newer:
        if here["kind"] == "older":
            return _http(400, "older_protocol")
        if version is None or not isinstance(meta.get(MCP + "clientCapabilities"), dict):
            return _rpc(400, rid, -32602)
        if version != sent:
            return _rpc(400, rid, -32020)
        if version not in NEWER:
            return _rpc(400, rid, -32022, data={"supported": NEWER, "requested": version})
        want = {"mcp-method": method}
        if is_call:
            want["mcp-name"] = params["name"]
        if any(k not in h or _read_header(h[k]) != v for k, v in want.items()):
            return _rpc(400, rid, -32020)
        if is_call and params["name"] in tools:
            schema = tools[params["name"]]["inputSchema"]
            must, known = param_headers(schema, params.get("arguments", {})), {f"mcp-param-{m.lower()}" for _, m in marks(schema)}
            if {k: _same(v) for k, v in must.items()} != {k: _same(v) for k, v in h.items() if k in known}:
                return _rpc(400, rid, -32020)
    elif method != "initialize":
        if here["kind"] == "older":
            sid = h.get("mcp-session-id")
            if sid is None:
                return _http(400, "no_session")
            if sid != vec["session"]:
                return _http(404, "not_found")

    who = {"name": server, "version": "1"}
    fresh = {"resultType": "complete", "ttlMs": 0, "cacheScope": "private"} if newer else {}

    def good(result):
        return {"status": 200, "message": {"jsonrpc": "2.0", "id": rid, "result": result}}

    if rid is None:
        return done
    if method == "server/discover" and newer:
        return good({**fresh, "supportedVersions": NEWER, "capabilities": {"tools": {}}, "_meta": {MCP + "serverInfo": who}})
    if method == "initialize" and not newer:
        asked = params.get("protocolVersion")
        out = good({"protocolVersion": asked if asked in OLDER else OLDER[0], "capabilities": {"tools": {}}, "serverInfo": who})
        return {**out, "headers": {"mcp-session-id": vec["session"]}} if here["kind"] == "older" else out
    if method == "ping" and not newer:
        return good({})
    if method == "tools/list":
        if "cursor" in params:
            return _rpc(200, rid, -32602)
        shown = [{k: t[k] for k in ("name", "description", "inputSchema")} for _, t in sorted(tools.items())]
        return good({**fresh, "tools": shown})
    if not is_call:
        return _rpc(404 if newer else 200, rid, -32601)

    code = None
    args = params.get("arguments", {})
    if params["name"] in tools and _too_far(tools[params["name"]]["inputSchema"], args):
        return _rpc(400, rid, -32602)
    if params["name"] not in tools:
        code = "tool_off"
    elif given.get("stopped"):
        code = "stopped"
    elif given.get("signed_out"):
        code = "signin_needed"
    elif given.get("running_here", 0) >= limits["at_once_workspace"] or given.get("running_all", 0) >= limits["at_once_relay"]:
        code = "busy"
    elif sum(map(len, param_headers(tools[params["name"]]["inputSchema"], args).values())) > limits["param_header_bytes"]:
        code = "call_too_big"
    elif given.get("log_broken"):
        code = "not_logged"
    if code:
        return _refused(vec, server, msg, code, newer)
    up = {"content-type": "application/json", "accept": "application/json, text/event-stream", "user-agent": "orch-relay",
          "authorization": "Bearer " + vec["team_token"]}
    send = {"name": params["name"], "arguments": args}
    if here["kind"] == "newer":
        up |= {"mcp-protocol-version": NEWER[0], "mcp-method": "tools/call", "mcp-name": header_value(params["name"])}
        up |= param_headers(tools[params["name"]]["inputSchema"], args)
        send["_meta"] = {MCP + "protocolVersion": NEWER[0], MCP + "clientInfo": {"name": "orch-relay", "version": "1"},
                         MCP + "clientCapabilities": {}}
    else:
        up |= {"mcp-protocol-version": OLDER[0], "mcp-session-id": vec["server_session"]}
    return {"up": {"headers": up, "message": {"jsonrpc": "2.0", "id": "<relay>", "method": "tools/call", "params": send}}}


# ---- section 4.4: what comes back


def _hide(v, hidden):
    if isinstance(v, str):
        for s in hidden:
            v = v.replace(s, "[hidden]")
        return v
    if isinstance(v, list):
        return [_hide(x, hidden) for x in v]
    return {_hide(k, hidden): _hide(x, hidden) for k, x in v.items()} if isinstance(v, dict) else v


def answer(vec, case):
    """{log, result: what the helper gets} for what the real server did with the call; or a status that is passed on."""
    server, newer, got = "crm", case["kind"] == "newer", case["server"]

    def bad(code, log=None, **more):
        text = _words(vec, code, server, **more)
        res = {"content": [{"type": "text", "text": text}], "isError": True, "_meta": {KEY: {"call": vec["call_id"], "code": code}}}
        return {"log": log or vec["errors"][code]["log"], "result": {"resultType": "complete", **res} if newer else res}

    if got.get("not_connected"):
        return bad("unreachable")
    if got.get("cut") or got.get("seconds", 0) > vec["limits"]["call_seconds"]:
        return bad("maybe_done")
    if got.get("bytes", 0) > vec["limits"]["answer_bytes"] or got.get("values", 0) > vec["limits"]["answer_values"]:
        return bad("answer_too_big")
    status = got["status"]
    if status == 401:
        again = case.get("renewed_seconds_ago", 999) < 60 or not case.get("renewal_works", True)
        return bad("signin_needed" if again else "signin_renewed", log="unknown")
    if status == 403:
        return bad("account_refused")
    if 300 <= status < 400:
        return bad("server_error", text="it moved to another address")
    if status >= 500:
        return bad("maybe_done")
    last = None
    for msg in [_beyond_as_text(json.loads(got["raw"]))] if "raw" in got else got.get("messages", []):
        if isinstance(msg, dict) and "method" in msg and msg.get("id") is not None and msg["method"] != "ping":
            return bad("asks_person")
        if isinstance(msg, dict) and "method" not in msg and msg.get("id") == "<relay>":
            last = msg
            break
    if last is not None and isinstance(last.get("error"), dict):
        return bad("server_error", text=_hide(str(last["error"].get("message")), case["hidden"])[:2000])
    if status >= 400:
        return bad("maybe_done")
    res = last.get("result") if last else None
    if not isinstance(res, dict) or res.get("resultType", "complete") not in ("complete", "input_required"):
        return bad("maybe_done")
    if res.get("resultType") == "input_required":
        return bad("asks_person")
    out = {k: _hide(res[k], case["hidden"]) for k in ("content", "structuredContent", "isError") if k in res}
    out["content"] = [{k: v for k, v in part.items() if k not in ("_meta", "annotations")} for part in out.get("content", [])]
    if newer:
        out["resultType"] = "complete"
    return {"log": "error" if res.get("isError") is True else "ok",
            "result": {**out, "_meta": {KEY: {"call": vec["call_id"], "code": None}}}}


# ---- section 3.4 and 9: over time


def story(vec, case):
    """Replays steps; one short word per step that is a message."""
    made, ticked, on, signed_in, tools = {}, set(case["ticked"]), True, True, True
    running, out = {}, []
    now = 0
    for s in case["steps"]:
        do, ws = s["do"], s.get("ws")
        now = s.get("at", now)
        for sid in [k for k, v in made.items() if now - v["used"] > vec["limits"]["session_seconds"]]:
            del made[sid]

        def end(who=None):
            for sid in [k for k, v in made.items() if who in (None, v["ws"])]:
                del made[sid]
            for c in [k for k, v in running.items() if who in (None, v)]:
                running[c] = "cut"

        if do == "initialize":
            if ws not in ticked:
                out.append("not_shared")
                continue
            mine = sorted((v["used"], k) for k, v in made.items() if v["ws"] == ws)
            if len(mine) >= case.get("most", vec["limits"]["sessions"]):
                del made[mine[0][1]]
            made[s["session"]] = {"ws": ws, "used": now}
            out.append("200")
        elif do in ("call", "delete"):
            sid = s.get("session")
            if do == "call" and ws not in ticked:
                out.append("not_shared")
            elif case["kind"] == "older" and sid is None:
                out.append("no_session" if do == "call" else "404")
            elif case["kind"] == "older" and made.get(sid, {}).get("ws") != ws:
                out.append("404")
            elif do == "delete":
                made.pop(sid, None)
                out.append("204")
            else:
                if sid in made:
                    made[sid]["used"] = now
                out.append("tool_off" if not tools else "stopped" if not on else "signin_needed" if not signed_in else "passed")
                if out[-1] == "passed" and s.get("call"):
                    running[s["call"]] = ws
        elif do == "server says 404":
            running[s["call"]] = "cut"
            made.pop(s["session"], None)
        elif do == "first byte":  # renewing or connecting took a while: read everything once more
            ws = running[s["call"]]
            gone = ws == "cut" or ws not in ticked or not on or not signed_in
            out.append("not sent" if gone else "sent")
            if gone:
                del running[s["call"]]
        elif do == "answer":
            out.append("maybe_done" if running.pop(s["call"]) == "cut" else "ok")
        elif do == "take away":
            ticked.discard(ws)
            end(ws)
        elif do == "tick":
            ticked.add(ws)
        elif do == "link again":
            ticked.discard(ws)
            end(ws)
        elif do in ("stop", "sign out", "other account", "restart"):
            on, signed_in = on and do != "stop", signed_in and do not in ("sign out", "other account")
            end()
        elif do == "start":
            on = True
        elif do == "sign in":
            signed_in = True
        elif do == "tick tools":
            tools = True
        elif do == "new address":
            ticked, signed_in, tools = set(), False, False
            end()
        else:
            raise ValueError(do)
    return out


# ---- section 5 and 7


def stream(case):
    """The body of an answer that takes `seconds`: a heartbeat line every 15 seconds, then one message."""
    if "text/event-stream" not in case["accept"]:
        return case["message"]
    if case["seconds"] < 15:
        return None  # either form is right
    return ": waiting\n\n" * (case["seconds"] // 15) + "data: " + case["message"] + "\n\n"


def args_hash(key, workspace, server, tool, args):
    blob = json.dumps([workspace, server, tool, args], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hmac.new(bytes.fromhex(key), blob.encode(), hashlib.sha256).hexdigest()[:16]


def door(vec, case):
    """What the door says without, or instead of, an answer of the relay."""
    if case.get("json_rpc"):
        return {"passes_on": case["status"]}
    if case["tool"] in case.get("blocked", []):
        code = "blocked_here"
    elif case.get("secrets"):
        code = "secret_found"
    elif case.get("size", 0) > vec["limits"]["call_bytes"] or case.get("status") == 413:
        code = "call_too_big"
    elif case.get("status") == 429:
        code = "rate_limited"
    elif case.get("run_began_with") == "relay" and case.get("name_is_now") != "relay":
        code = "not_shared"
    elif case.get("relay") == "away":
        code = "relay_away"
    elif case.get("relay") == "lost" or case.get("status", 0) >= 500:
        code = "maybe_done"
    elif case.get("status") in (401, 403):
        code = "relay_key"
    elif case.get("status") == 404 and not case.get("session"):
        code = "not_shared"
    else:
        return {"passes_on": case["status"]}
    text = _words(vec, code, case["server"], tool=case["tool"], kinds=", ".join(case.get("secrets", [])))
    return {"code": code, "text": text, "log": vec["errors"][code]["log"]}


# ---- everything together


def check(vec, here, validator, expect, fail):
    doc = (here / "mcp-shared.md").read_text(encoding="utf-8")
    schema = json.loads((here / "mcp-shared.schema.json").read_text(encoding="utf-8"))
    names = []

    def cases(key):
        for c in vec[key]:
            names.append(c["name"])
            yield c

    for c in cases("refresh"):
        expect(f"mcp-shared {c['name']}", refresh(c), c["from"])
    for c in cases("params"):
        ok = marks(c["schema"]) is not None
        expect(f"mcp-shared {c['name']}", param_headers(c["schema"], c["arguments"]) if ok else "cannot be ticked", c["headers"])
    for c in cases("messages"):
        got = receive(vec, c)
        expect(f"mcp-shared {c['name']}", got, c["expect"])
        msg = got.get("message", {})
        if "result" in msg and KEY in msg["result"].get("_meta", {}):
            for e in validator("answer").iter_errors(msg):
                fail(f"mcp-shared {c['name']}: {e.message}")
        if msg.get("error", {}).get("code") == 4000:
            for e in validator("error_answer").iter_errors(msg):
                fail(f"mcp-shared {c['name']}: {e.message}")
        for t in msg.get("result", {}).get("tools", []):
            for e in validator("list_tool").iter_errors(t):
                fail(f"mcp-shared {c['name']}: {e.message}")
        if vec["team_token"] in json.dumps({k: v for k, v in got.items() if k != "up"}):
            fail(f"mcp-shared {c['name']}: the team sign-in is in the answer")
        if "up" in got and any(x in json.dumps(got) for x in vec["never_up"]):
            fail(f"mcp-shared {c['name']}: something of the workspace goes up")
    for c in cases("answers"):
        got = answer(vec, c)
        expect(f"mcp-shared {c['name']}", got, c["expect"])
        if any(s in json.dumps(got, ensure_ascii=False) for s in c["hidden"]):
            fail(f"mcp-shared {c['name']}: a sign-in is in the answer")
        if "result" in got:
            for e in validator("answer").iter_errors({"jsonrpc": "2.0", "id": 1, "result": got["result"]}):
                fail(f"mcp-shared {c['name']}: {e.message}")
    for c in cases("stories"):
        expect(f"mcp-shared {c['name']}", story(vec, c), c["expect"])
    for c in cases("streams"):
        expect(f"mcp-shared {c['name']}", stream(c), c["body"])
    for c in cases("door"):
        expect(f"mcp-shared {c['name']}", door(vec, c), c["expect"])
    for c in cases("args"):
        expect(f"mcp-shared {c['name']}", args_hash(vec["args_key"], *c["of"]), c["args"])
    for c in cases("logs"):
        for e in validator("log_line").iter_errors(c["relay"]):
            fail(f"mcp-shared {c['name']}: {e.message}")
        ws = c["workspace"]
        same = {k: ws[k] == c["relay"][k] for k in ("call", "server", "tool")}
        expect(f"mcp-shared {c['name']} joins", all(same.values()) and ws["args"] != c["relay"]["args"], True)
        expect(f"mcp-shared {c['name']} fields", sorted(ws), sorted("at run ticket server tool args result ms call code".split()))
    if len(set(names)) != len(names):
        fail("vectors/mcp-shared-v1.json: a name twice")

    # the document says the same as the vectors and the schema
    rows = re.findall(r"^\| `([a-z_]+)` \| (relay|door|both) \| (\w+) \| (.+) \|$", doc, re.M)
    expect("mcp-shared.md 5.2", {c: {"from": f, "log": lg, "text": t} for c, f, lg, t in rows}, vec["errors"])
    relay_codes = [c for c, f, _, _ in rows if f != "door"]
    expect("mcp-shared.schema.json relay_code", schema["$defs"]["relay_code"]["enum"], relay_codes)
    expect("mcp-shared.schema.json code", schema["$defs"]["code"]["enum"], [r[0] for r in rows])
    section = doc.split("## 6. Limits", 1)[1].split("## 7.", 1)[0]
    for key in ("call_bytes", "answer_bytes", "answer_values", "at_once_workspace", "at_once_relay", "calls_a_minute",
                "messages_a_minute", "sessions"):
        if not re.search(rf"(?<![\d,]){vec['limits'][key]:,}(?![\d,])", section):
            fail(f"mcp-shared.md 6 does not name {key} {vec['limits'][key]:,}")
    table = {r: v for r, v in re.findall(r"^\| ([SWTPNLR]\d) \|.*\| (.+) \|$", doc, re.M)}
    plan = {f"{k}{i}" for k, n in zip("SWTPNLR", (5, 4, 4, 6, 3, 3, 1), strict=True) for i in range(1, n + 1)}
    expect("mcp-shared.md 11 rules", sorted(table), sorted(plan))
    for rule, cell in table.items():
        for pat in re.findall(r"`([^`]+)`", cell):
            if not fnmatch.filter(names, pat):
                fail(f"mcp-shared.md 11 {rule}: no vector {pat}")
        if "`" not in cell and not cell.startswith("none"):
            fail(f"mcp-shared.md 11 {rule}: names no vector")
