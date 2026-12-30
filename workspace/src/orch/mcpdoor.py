"""orch's own MCP door: one local address per helper run (ORCH-4618, proposal ORCH-4617 3.2).

The run's wrapper process (`orch run _wrap`) opens it: HTTP on 127.0.0.1, a random port, a random key that
counts for this run only. A helper tool gets `<address>/<server>` per server of the workspace's list and
nothing else; orch does the rest behind it (servers in mcpdoor_up.py):
- an https server is called by orch with the sign-in added; the sign-in is renewed during the run;
- a server the relay shares with one team sign-in is called through the relay (mcpshared.py);
- a program server is started by orch, its key goes to that program alone;
- `blocked_tools` are taken out of every tool list and refused when called, the same for every helper tool;
- each tool call is one line in `.orch/run/mcp-calls/<run>.jsonl`: never its contents, only a keyed hash of
  the arguments (the key is not kept, so a short argument cannot be guessed from the log);
- small apps (MCP Apps, ORCH-4670): servers are told orch shows them, a tool made only for an app is neither
  listed nor called for the helper, and a tool answer that has an app is kept with its ui:// page for the chat
  (mcpapps.py), after the helper has its answer. `app_call` is an app's own way to its server.

The start command is planned in another process, before the port exists: mcplist.hand_over writes `place(run)`
and `key_place(run)`, `Door.fill` puts the real ones in. One path per server, not one merged one: every tool
keeps its server and tool names, and a server's resources, prompts and progress pass through as they are.

What it is not: a lock against a helper that reads this user's files by itself (AGENTS.md R5.3).
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import queue
import re
import secrets
import socket
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from orch.errors import Refused
from orch.httpbody import ReadsWholeBody

KEY_ENV = "ORCH_MCP_KEY"
MAX_BODY = 64 * 1024 * 1024
KEEPALIVE = 15  # seconds without a message: a comment line, so neither side takes the stream for dead
KEEP_LOGS_DAYS = 30
RPC_KEYS = ("jsonrpc", "id", "method", "params", "result", "error")
PASS_UP = ("accept", "last-event-id")  # and every mcp-* header
PROTOCOL = "2025-06-18"  # what orch speaks when it is the one that calls (app_call)
OWN_WAIT = 20  # seconds for one request of orch's own to a server during a run
APP_WAIT = 60  # seconds for an app's call
KEEP_WAIT = 2.0  # seconds the end of a turn waits for app pages still being read
MAX_KEEPING = 8  # app answers being kept at once; more are left out
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")

_open: list[Door] = []


def place(run: str) -> str:
    """Stands for the door's address in a planned start; never a name that resolves (RFC 2606)."""
    return f"http://{run}.orch-mcp-door.invalid"


def key_place(run: str) -> str:
    return f"orch-mcp-door-key-{run}"


# ------------------------------------------------------------------------------------------ messages


class BadMessage(ValueError):
    pass


def _no_constant(_name):
    raise BadMessage("not JSON")


def parse(raw: bytes | str) -> object:
    """JSON as the other side will read it: written again by dump(), so a doubled key or NaN cannot mean one
    thing here and another there."""
    try:
        return json.loads(raw, parse_constant=_no_constant)
    except (ValueError, RecursionError) as e:
        raise BadMessage("not JSON") from e


def dump(msg) -> bytes:
    try:
        return json.dumps(msg, ensure_ascii=True, separators=(",", ":")).encode()
    except RecursionError as e:  # nested so deep that it could be read but not written
        raise BadMessage("not JSON") from e


def request_of(raw: bytes) -> dict:
    """The one JSON-RPC message of a helper's POST. A batch is refused (the protocol dropped it)."""
    msg = parse(raw)
    if not isinstance(msg, dict):
        raise BadMessage("one message at a time")
    msg = {k: msg[k] for k in RPC_KEYS if k in msg}
    if "method" in msg and not isinstance(msg["method"], str):
        raise BadMessage("no method")
    if isinstance(msg.get("id"), (dict, list, bool)):
        raise BadMessage("an odd id")
    if msg.get("method") == "tools/call":
        p = msg.get("params")
        if not isinstance(p, dict) or not isinstance(p.get("name"), str):
            raise BadMessage("no tool name")
        if any(k != "name" and k.lower() == "name" for k in p):  # some servers read keys in any case
            raise BadMessage("two tool names")
    return msg


def id_key(msg: dict) -> str:
    v = msg.get("id")
    return json.dumps(int(v) if isinstance(v, float) and v.is_integer() else v)  # 1.0 comes back as 1


def is_request(msg: dict) -> bool:
    return "method" in msg and msg.get("id") is not None


def is_answer(msg) -> bool:
    return isinstance(msg, dict) and "method" not in msg and msg.get("id") is not None


def failed(msg: dict, text: str) -> dict:
    """The answer to a request orch did not pass on. A tool call gets a tool error: the model reads it."""
    if msg.get("method") == "tools/call":
        res = {"content": [{"type": "text", "text": text}], "isError": True}
        return {"jsonrpc": "2.0", "id": msg.get("id"), "result": res}
    return {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32000, "message": text}}


def shows_apps(capabilities) -> dict:
    """A client's capabilities, with "orch shows small apps" in them."""
    from orch import mcpapps

    caps = capabilities if isinstance(capabilities, dict) else {}
    more = caps.get("extensions") if isinstance(caps.get("extensions"), dict) else {}
    return {**caps, "extensions": {**more, mcpapps.EXTENSION: {"mimeTypes": [mcpapps.MIME]}}}


def with_apps(msg: dict) -> dict:
    """The helper's message, telling the server that orch shows apps: once at `initialize`, or in every
    request (the newer protocol)."""
    p = msg.get("params")
    if msg.get("method") == "initialize":
        p = p if isinstance(p, dict) else {}
        return {**msg, "params": {**p, "capabilities": shows_apps(p.get("capabilities"))}}
    meta = p.get("_meta") if isinstance(p, dict) else None
    key = "io.modelcontextprotocol/clientCapabilities"
    if isinstance(meta, dict) and isinstance(meta.get(key), dict):
        return {**msg, "params": {**p, "_meta": {**meta, key: shows_apps(meta[key])}}}
    return msg


# ------------------------------------------------------------------------------------------ the call log


def calls_dir(root: Path) -> Path:
    from orch import runs

    return runs.run_dir(root) / "mcp-calls"


class Call:
    """One tool call on its way: written once, when its outcome is known."""

    def __init__(self, door: Door, server: str, msg: dict):
        from orch import mcplist

        p = msg["params"]
        self.door, self.began, self.done = door, time.monotonic(), False
        name = p["name"] if mcplist.TOOL_RE.match(p["name"]) else "(odd name)"  # never free text in the log
        self.row = {"server": server, "tool": name, "args": door.hash(p.get("arguments"))}
        self.then = None  # what to do with the server's answer once it is on its way to the helper
        self.relay = door.upstreams[server].source == "relay"
        if self.relay:
            self.row.update(call=None, code=None)

    def known(self, call_id) -> None:
        """The relay's id of this call, which joins its log with this one."""
        from orch import mcpshared

        if isinstance(call_id, str) and mcpshared.CALL_ID.fullmatch(call_id):
            self.row["call"] = call_id

    def end(self, result: str, code: str | None = None) -> None:
        """ok, error (the server said so), refused (orch or the relay did not pass it on), no-answer, unknown
        (through the relay: it may have happened). code: why, for a server the relay shares."""
        if self.done:
            return
        self.done = True
        if self.relay:
            self.row["code"] = code
        self.door.write_call(
            {**self.row, "result": result, "ms": int((time.monotonic() - self.began) * 1000)}
        )

    def answered(self, msg: dict) -> None:
        res = msg.get("result")
        bad = "error" in msg or (isinstance(res, dict) and res.get("isError") is True)
        self.end("error" if bad else "ok")
        then, self.then = self.then, None
        if then is not None and isinstance(res, dict):
            self.door.later(lambda: then(res))


def read_calls(
    root: Path, *, ticket: str | None = None, server: str | None = None, last: int = 50
) -> list[dict]:
    """The newest `last` tool calls of this workspace's helpers, oldest first."""
    rows = []
    with contextlib.suppress(OSError):
        for p in calls_dir(root).glob("*.jsonl"):
            with contextlib.suppress(OSError):
                for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                    with contextlib.suppress(ValueError):
                        r = json.loads(line)
                        if (
                            isinstance(r, dict)
                            and (ticket is None or r.get("ticket") == ticket)
                            and (server is None or r.get("server") == server)
                        ):
                            rows.append(r)
    rows.sort(key=lambda r: str(r.get("at")))
    return rows[-last:] if last > 0 else []


# ------------------------------------------------------------------------------------------ the door


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows it would let another program take the port over
    door: Door

    def server_bind(
        self,
    ):  # not HTTPServer's: it asks the name service for 127.0.0.1, seconds on some networks
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

    def handle_error(self, request, client_address):  # a helper that went away: never on the run's terminal
        pass


class Door:
    def __init__(self, root: Path, run: str, tid: str, cwd: Path, env: dict, only: str | None = None):
        from orch import mcpdoor_up, mcplist

        self.root, self.run, self.tid, self.cwd, self.env = Path(root), run, tid, Path(cwd), dict(env)
        self.key = secrets.token_urlsafe(32)
        self._salt = secrets.token_bytes(32)
        self._lock = threading.RLock()  # re-entrant: close() may run in a signal handler
        self._said: set[str] = set()
        self.closed = False
        self.upstreams = {
            e["name"]: mcpdoor_up.make(self, e["name"], e["source"], e["server"])
            for e in mcplist.entries(self.root)
            if e["state"] == "on" and only in (None, e["name"])
        }
        self._keeping: set[threading.Thread] = set()
        self.http: _Server | None = None

    def open(self) -> None:
        self.http = _Server(("127.0.0.1", 0), _Handler)
        self.http.door = self
        self.address = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, args=(0.1,), name="mcp-door", daemon=True).start()
        self._drop_old_logs()
        for up in self.upstreams.values():
            why = up.signin_problem()
            if why:
                self.say(why)

    # what the helper gets

    def fill(self, argv: list[str]) -> list[str]:
        """The planned start with the real address in it, and the run's server file with address and key."""
        from orch import mcplist, runs

        f = mcplist.run_file(self.root, self.run)
        with contextlib.suppress(FileNotFoundError):
            text = f.read_text(encoding="utf-8")
            new = text.replace(place(self.run), self.address).replace(key_place(self.run), self.key)
            if new != text:
                runs._atomic(f, new, 0o600)
        return [a.replace(place(self.run), self.address) for a in argv]

    def helper_env(self, env: dict) -> dict[str, str]:
        """What the helper's environment gets: the run's key, and 127.0.0.1 kept off a web proxy."""
        out = {KEY_ENV: self.key}
        low = {k.lower(): v for k, v in env.items()}
        if any(low.get(k.lower()) for k in PROXY_VARS):
            have = low.get("no_proxy") or ""
            if have.strip() != "*":
                value = ",".join(x for x in (have, "127.0.0.1") if x)
                out.update(NO_PROXY=value, no_proxy=value)
        return out

    # for the servers behind it

    def say(self, text: str) -> None:
        """One line on the ticket's history, once per run."""
        with self._lock:
            if text in self._said:
                return
            self._said.add(text)
        with contextlib.suppress(Exception):
            from orch import tickets

            tickets.log(self.root, self.tid, f"MCP: {text}", "orch")

    def hash(self, args) -> str:
        blob = json.dumps(args, sort_keys=True, separators=(",", ":")).encode()
        return hmac.new(self._salt, blob, hashlib.sha256).hexdigest()[:16]

    def write_call(self, row: dict) -> None:
        from orch import runs, tickets

        line = {"at": tickets.now(), "run": self.run, "ticket": self.tid, **row}
        with contextlib.suppress(OSError), self._lock:
            with runs.open_log(calls_dir(self.root) / f"{self.run}.jsonl") as f:
                f.write(dump(line) + b"\n")

    def _drop_old_logs(self) -> None:
        old = time.time() - KEEP_LOGS_DAYS * 86400
        with contextlib.suppress(OSError):
            for p in calls_dir(self.root).glob("*.jsonl"):
                with contextlib.suppress(OSError):
                    if p.stat().st_mtime < old:
                        p.unlink()

    def later(self, job) -> None:
        """Do `job` beside the helper's own calls; what goes wrong in it never reaches the helper."""

        def work() -> None:
            try:
                with contextlib.suppress(Exception):
                    job()
            finally:
                with self._lock:
                    self._keeping.discard(t)

        t = threading.Thread(target=work, name="mcp-app", daemon=True)
        with self._lock:
            if self.closed or len(self._keeping) >= MAX_KEEPING:
                return
            with contextlib.suppress(RuntimeError):  # no thread to be had: this answer is not kept
                t.start()
                self._keeping.add(t)

    def _kept(self) -> None:
        """Give app pages still being read a moment before their servers end."""
        until = time.monotonic() + KEEP_WAIT
        with self._lock:
            threads = list(self._keeping)
        for t in threads:
            t.join(max(0.0, until - time.monotonic()))

    # its end

    def turn_over(self) -> None:
        """The helper's process ended (a one-step run may start another): its programs end with it."""
        self._kept()
        for up in self.upstreams.values():
            with contextlib.suppress(Exception):
                up.close()

    def close(self) -> None:
        if self.closed:
            return
        self._kept()
        self.closed = True
        with contextlib.suppress(ValueError):
            _open.remove(self)
        if self.http is not None:
            with contextlib.suppress(OSError):
                self.http.shutdown()
                self.http.server_close()
        from orch import mcpdoor_up

        mcpdoor_up.end_all([s for up in self.upstreams.values() for s in up.take_sessions()])


class NoDoor:
    """No server on the list, or the door could not open: the start goes on without."""

    def fill(self, argv: list[str]) -> list[str]:
        return argv

    def helper_env(self, env: dict) -> dict[str, str]:
        return {}

    def turn_over(self) -> None:
        pass

    def close(self) -> None:
        pass


def open_for(root: Path, run: str, tid: str, cwd: Path, env: dict) -> Door | NoDoor:
    """The door of one run. Never raises: a helper start is never blocked by its servers."""
    door = None
    try:
        door = Door(root, run, tid, cwd, env)
        if not door.upstreams:
            return NoDoor()
        _open.append(door)
        door.open()
        return door
    except Exception as e:  # noqa: BLE001
        with contextlib.suppress(Exception):
            from orch import tickets

            tickets.log(
                root,
                tid,
                f"The workspace's MCP servers are not reachable in this run: {str(e)[:160]}",
                "orch",
            )
        if door is not None:
            with contextlib.suppress(Exception):
                door.close()
        return NoDoor()


def app_call(root: Path, server: str, method: str, params: dict, at: dict | None) -> dict:
    """One call of an app to its server (mcpapps.call checked and logged it): a connection of its own, since
    the helper's run may be long over. `at`: the source and address the app came from; only that server is
    called. The MCP result; raises when there is none."""
    from orch import mcpdoor_up, runs

    door = Door(root, "app", "", Path(root), runs._agent_environ(Path(root)), only=server)
    up = door.upstreams.get(server)
    if up is None or up.target != at:
        raise Refused(f"{server} is not connected here.")
    if method == "tools/call" and params.get("name") in up.blocked:
        raise Refused(f"This tool of {server} is blocked in this workspace.")
    until = time.monotonic() + APP_WAIT
    lane = None
    try:
        lane = up.begin(until)
        return up.own(lane, method, params, until)
    finally:
        door.closed = True
        if lane is not None:
            with contextlib.suppress(Exception):
                up.leave(lane)
        mcpdoor_up.end_all(up.take_sessions())


def tool_names(root: Path, server: str) -> list[str]:
    """The tools a server of the list offers now, by a connection of orch's own (orch mcp block)."""
    from orch import mcpdoor_up, runs

    door = Door(root, "look", "", Path(root), runs._agent_environ(Path(root)), only=server)
    up = door.upstreams.get(server)
    if up is None:
        raise Refused(f"{server} is not connected here.")
    lane = None
    try:
        lane = up.begin(time.monotonic() + APP_WAIT)
        up.list_tools(lane)
        return sorted(up.tools)
    finally:
        door.closed = True
        if lane is not None:
            with contextlib.suppress(Exception):
                up.leave(lane)
        mcpdoor_up.end_all(up.take_sessions())


def close_all() -> None:
    for d in list(_open):
        with contextlib.suppress(Exception):
            d.close()


# ------------------------------------------------------------------------------------------ the HTTP side


class _Handler(ReadsWholeBody, BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "orch", ""
    server: _Server
    streaming = False  # this answer is an event stream that has begun
    asked: dict | None = None

    def log_message(self, *a):  # noqa: ANN002 - never on the run's terminal
        pass

    # answers

    def plain(
        self, status: int, body: bytes = b"", ctype: str = "text/plain", extra: dict | None = None
    ) -> None:
        if self.streaming:  # the call waited for a sign-in: its answer goes into the open stream
            if ctype == "application/json":
                self.event(body)
                return self.end_stream()
            if self.asked is not None:
                self.event(dump(failed(self.asked, f"The server answered {status}.")))
            return self.end_stream()
        self.send_response(status)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        if body:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def message(self, msg, extra: dict | None = None, status: int = 200) -> None:
        self.plain(status, dump(msg), "application/json", extra)

    def stream(self, extra: dict | None = None) -> None:
        """Start an event stream; then event()/note(), and end_stream()."""
        if self.streaming:
            return
        self.streaming = True
        self.send_response(200)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

    def _chunk(self, data: bytes) -> None:
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
        self.wfile.flush()

    def event(self, data: bytes | None, fields: list[str] = ()) -> None:
        lines = [f.encode() for f in fields] + ([] if data is None else [b"data: " + data])
        if lines:
            self._chunk(b"\n".join(lines) + b"\n\n")

    def note(self) -> None:
        self._chunk(b": waiting\n\n")

    def beat(self) -> None:
        """The helper's call waits for a person: a tool that takes a stream hears that orch is still there."""
        if "text/event-stream" in (self.headers.get("Accept") or "").lower():
            self.stream()
            self.note()

    def end_stream(self) -> None:
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    # requests

    def _upstream(self):
        """The server this request is for, once the run's key is checked; else answered here, None."""
        door = self.server.door
        got = self.headers.get("Authorization") or ""
        if self.headers.get("Origin") is not None or not hmac.compare_digest(
            got.encode("latin-1", "replace"), f"Bearer {door.key}".encode()
        ):
            self.close_connection = True  # its body is only dropped, after the answer (ReadsWholeBody)
            self.plain(403)
            return None
        up = door.upstreams.get(self.path.lstrip("/"))
        if up is None:
            self.close_connection = True
            self.plain(404, b"This helper run has no MCP server of that name.")
        return up

    def pass_headers(self) -> dict[str, str]:
        return {
            k: v
            for k, v in self.headers.items()
            if (k.lower() in PASS_UP or k.lower().startswith("mcp-")) and v.isprintable()
        }

    def parse_request(self) -> bool:  # one connection carries several requests: each starts anew
        self.streaming, self.asked = False, None
        return super().parse_request()

    def do_POST(self) -> None:
        from orch import mcpdoor_up

        up = self._upstream()
        if up is None:
            return
        if len(self.headers.get_all("Mcp-Session-Id") or []) > 1:  # one here, another there
            self.close_connection = True
            return self.plain(400)
        size = self.headers.get("Content-Length") or ""
        if not re.fullmatch(r"[0-9]{1,12}", size) or int(size) > MAX_BODY:
            self.close_connection = True
            return self.plain(413 if size else 411)
        try:
            msg = request_of(self.rfile.read(int(size)))
        except BadMessage as e:
            err = {"code": -32600, "message": f"orch did not pass this on: {e}"}
            return self.message({"jsonrpc": "2.0", "id": None, "error": err}, status=400)
        call, self.asked = None, msg if is_request(msg) else None
        if msg.get("method") == "tools/call":
            call = Call(self.server.door, up.name, msg)
            tool = msg["params"]["name"]
            if tool in up.blocked:
                call.end("refused", "blocked_here")
                text = f"The tool {tool} of {up.name} is blocked for helpers in this workspace."
                return self.message(failed(msg, text)) if is_request(msg) else self.plain(202)
        try:
            if call is not None:
                lane = up.lane(self.pass_headers(), msg)
                if not up.for_helpers(lane, tool, self.beat if self.asked else None):
                    call.end("refused")
                    text = f"The tool {tool} of {up.name} is only for its own app, not for helpers."
                    return self.message(failed(msg, text)) if is_request(msg) else self.plain(202)
                call.then = up.app_answer(lane, msg)
            up.post(self, with_apps(msg), call)
        except mcpdoor_up.NoSession as e:
            if call is not None:
                call.end("error")
            self.plain(e.status, str(e).encode())
        except (Refused, BadMessage) as e:  # in plain words, never with a sign-in in it
            if call is not None:
                call.end("error")
            if is_request(msg):
                self.message(failed(msg, str(e)))
            else:
                self.plain(202)
        except OSError:  # the helper went away while its call waited
            self.close_connection = True
        finally:
            if call is not None:
                call.end("no-answer")

    def do_GET(self) -> None:
        up = self._upstream()
        if up is not None:
            try:
                up.get(self)
            except Refused as e:
                self.plain(502, str(e).encode())

    def do_DELETE(self) -> None:
        up = self._upstream()
        if up is not None:
            try:
                up.delete(self)
            except Refused as e:
                self.plain(502, str(e).encode())


def pump(handler: _Handler, q: queue.Queue, last: str | None) -> dict | None:
    """Messages from q to the helper until the answer `last` (an id_key), or None from q (the server ended).
    A stream without `last` runs until its end. Returns the answer; raises OSError when the helper left."""
    while True:
        try:
            msg = q.get(timeout=KEEPALIVE)
        except queue.Empty:
            handler.note()
            continue
        if msg is None:
            return None
        handler.event(dump(msg))
        if last is not None and is_answer(msg) and id_key(msg) == last:
            return msg
