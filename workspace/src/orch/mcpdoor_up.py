"""The servers behind orch's MCP door (mcpdoor.py): an https server, a program, or an old SSE server (one the
relay shares: mcpshared.py).

`Remote` passes a streamable HTTP server through, message by message. `Piped` gives a server that speaks over
one pipe (a program's stdin/stdout, or the older SSE transport) a streamable HTTP face: one pipe per session.
A sign-in is read from the key store for every request and only while it is bound to the server the door
opened with (its source, address and scopes), so a changed list never sends it somewhere else.
"""

from __future__ import annotations

import base64
import collections
import contextlib
import http.client
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from orch import mcpapps, mcpdoor
from orch.errors import Refused

CONNECT = 15  # seconds to reach a server
READ = 900  # seconds a server may stay silent within one answer
MAX_LINE = 64 * 1024 * 1024
MAX_SESSIONS = 8  # programs of one server at once in one run
WAIT_LOOK = 1  # seconds between two looks whether the person signed in
FORCE_EVERY = 60  # seconds between two renewals of a sign-in that has not run out but was refused
END_WAIT = 2.0
BACKLOG = 200
MAX_LISTS = 50  # parts of one server's tool list orch reads by itself
MAX_PAGES = 20  # app pages of one server kept in memory for a run
TOOLS_CHANGED = "notifications/tools/list_changed"
NO_METHOD = -32601  # JSON-RPC: the server does not know this request
MCP_META = "io.modelcontextprotocol/"  # what the newer protocol says in every request


def make(door, name: str, source: str, server: dict):
    if source == "relay":
        from orch import mcpshared

        return mcpshared.Shared(door, name, source, {**server, "url": None})
    if "url" not in server:
        return Piped(door, name, source, server, Program)
    kind = server.get("type") or ("sse" if server["url"].rstrip("/").endswith("/sse") else "http")
    return Piped(door, name, source, server, OldSse) if kind == "sse" else Remote(door, name, source, server)


class ServerError(Refused):
    """The server's own error answer to a request of orch's."""

    def __init__(self, text: str, error=None):
        super().__init__(text)
        self.code = error.get("code") if isinstance(error, dict) else None


class NoSession(Refused):
    """The helper's session is over: it gets this status, and its tool starts a new session by itself."""

    def __init__(self, text: str, status: int):
        super().__init__(text)
        self.status = status


class Upstream:
    def __init__(self, door, name: str, source: str, server: dict):
        from orch import mcpsignin

        self.door, self.name, self.source, self.server = door, name, source, server
        self.blocked = frozenset(server.get("blocked_tools") or [])
        self.target = {"source": source, "where": mcpsignin.where(server)}  # which server it is (app_call)
        self._for = {**self.target, "scopes": server.get("scopes") or []}  # what its sign-in must be for
        self._forced = 0.0
        self._lock = threading.RLock()
        self._renewing = threading.Lock()
        self._why: str | None = None
        self._until: float | None = None  # a call waits for the person until then
        self._waiting = 0  # calls that wait now
        self._gave_up = False  # nobody signed in in time: later calls of this run do not wait again
        self._used: frozenset[str] = frozenset()  # every sign-in of this run, also the renewed ones
        self.tools: dict[str, dict] = {}  # name -> its tools/list entry, as the server last gave it
        self._whole = False  # `tools` is the server's whole list
        self._changes = 0  # how often the server said its list changed
        self._listing = threading.Lock()
        self._pages: dict[str, tuple[str, dict]] = {}  # ui:// address -> (html, its _meta.ui)

    # the sign-in

    def signin_problem(self) -> str | None:
        """At the start of a run: why the kept sign-in cannot be used (None: usable, or there is none)."""
        from orch import mcpsignin

        st = mcpsignin.state(self.door.root, self.name, self.source, self.server)
        return self.again() if st in (mcpsignin.AGAIN, "other-address") else None

    def again(self) -> str:
        return f"{self.name} needs a new sign-in: a person runs orch mcp signin {self.name}"

    def _still_asked(self, rec: dict | None, why: str | None = None) -> None:
        """Refused when the entry names other scopes than at the start of this run: its broad sign-in is not
        used any more, and a new one is not for this run (ORCH-4563). A pasted token has its own rights."""
        from orch import mcpsignin

        if (rec is None and not why) or (rec or {}).get("kind") == "token":
            return
        try:
            now = mcpsignin.target(self.door.root, self.name)["scopes"]
        except Refused:  # off, removed or waiting for an OK: that counts from the next start, as before
            return
        if not mcpsignin.same_scopes(now, self._for["scopes"]):
            raise Refused(
                f"The permissions of {self.name} changed since this helper started. "
                "Go on without it; the next helper start gets it."
            )

    def signin(self) -> dict | None:
        """The usable sign-in record, renewed when it is about to end, or None (the server gets none)."""
        from orch import mcpsignin

        rec, why = mcpsignin.usable(self.door.root, self.name, self._for)
        self._still_asked(rec, why)
        if why:
            self.door.say(why)
        return self._use(rec)

    def renewed(self, refused: str) -> dict:
        """The sign-in after the server said no to the token `refused`: a newer one, else renewed now, at most
        once every FORCE_EVERY seconds. Refused with the reason when there is none."""
        from orch import mcpsignin

        root, name = self.door.root, self.name
        with self._renewing:  # two calls refused at once: the second waits and uses the first one's token
            if self._forced and time.monotonic() - self._forced < FORCE_EVERY:
                rec, why = mcpsignin.usable(root, name, self._for)
                self._still_asked(rec, why)
                if rec and rec["access_token"] != refused:
                    return self._use(rec)
                raise Refused(self._why or why or self.again())
            self._still_asked(mcpsignin.read(root, name), "refused")  # before a renewal
            rec, self._why = mcpsignin.usable(root, name, self._for, refused=refused)
            self._forced = time.monotonic()
            if rec is None:
                raise Refused(self._why or self.again())
            return self._use(rec)

    def _use(self, rec: dict | None) -> dict | None:
        if rec is not None:
            with self._lock:
                self._used |= {rec["access_token"]}
                self._gave_up = False  # signed in: when it runs out again, a call waits again
        return rec

    def hide(self, text: str) -> str:
        """What the server sent, without a sign-in in it (an error page that repeats the request)."""
        for used in self._used:
            text = text.replace(used, "[hidden]")
        return text

    def clean(self, msg):
        """hide() in every name and text of a message, once read: JSON can write one text in many ways."""
        if not self._used:
            return msg

        def walk(v):
            if isinstance(v, str):
                return self.hide(v)
            if isinstance(v, list):
                return [walk(x) for x in v]
            return {self.hide(k): walk(x) for k, x in v.items()} if isinstance(v, dict) else v

        try:
            return walk(msg)
        except RecursionError as e:
            raise mcpdoor.BadMessage("not JSON") from e

    def ran_out(self) -> bool:
        from orch import mcpsignin

        got = mcpsignin.state(self.door.root, self.name, self.source, self.server) == mcpsignin.AGAIN
        self._gave_up = self._gave_up and got
        return got

    def wait_signin(self, beat) -> dict | None:
        """The sign-in ran out and only a person can sign in again: hold this call until they did, at most
        mcpwaits.WAIT seconds, and show it on Home, the ticket, Chat and the phone. The new sign-in, or None
        when nobody did. Calls of one run wait together. beat: tells the helper's tool to wait on."""
        from orch import mcpwaits

        door, who = self.door, (self.door.root, self.door.run, self.name, self.door.tid)
        with self._lock:
            if self._gave_up:
                return None
            fresh = self._until is None or self._until <= time.time()
            if fresh:
                self._until = time.time() + mcpwaits.WAIT
            until, first = self._until, not self._waiting
            self._waiting += 1
        rec = None
        try:
            if (
                first
            ):  # also a helper whose tool hung up and asks again: the same wait goes on, no second push
                mcpwaits.begin(*who, until)
            if fresh:
                door.say(f"{self.name} needs a new sign-in. The helper waits for it.")
                threading.Thread(target=self._tell_phone, args=(until,), daemon=True).start()
            rec = self._look_until(until, beat)
        finally:  # beat() raises when the helper went away
            with self._lock:
                self._waiting -= 1
                last = not self._waiting
                if rec is not None:
                    self._until = None
                elif time.time() >= until:
                    self._gave_up = True
            if rec is not None:
                mcpwaits.clear(door.root, self.name)
            elif last and self.ran_out():
                mcpwaits.left(*who, min(until, time.time()))
                door.say(f"Nobody signed in to {self.name} in time. The helper goes on without it.")
        return self._use(rec)

    def _look_until(self, until: float, beat) -> dict | None:
        from orch import mcpsignin

        door, beaten = self.door, time.monotonic()
        while time.time() < until and not door.closed:
            time.sleep(WAIT_LOOK)
            self._still_asked(None, "waits")  # Refused: the sign-in to come is not for this run
            st = mcpsignin.state(door.root, self.name, self.source, self.server)
            if st in (None, "other-address"):  # signed out, or another address: nothing to wait for
                return None
            if st != mcpsignin.AGAIN:
                rec, _why = mcpsignin.usable(door.root, self.name, self._for)
                if rec is not None:
                    return rec
            if time.monotonic() - beaten >= mcpdoor.KEEPALIVE:
                beat()
                beaten = time.monotonic()
        return None

    def _tell_phone(self, until: float) -> None:
        from orch import mcpwaits

        with contextlib.suppress(Exception):  # no phone, no relay: the dashboard shows it anyway
            mcpwaits.tell_phone(self.door.root, self.name, self.door.tid, until)

    def call(self, method: str, url: str, headers: dict, body: bytes | None = None, beat=None):
        """One request to the server with the sign-in added; a refused sign-in is renewed once. With beat (a
        helper's tool call) a sign-in that ran out waits for the person once. The open answer (any status
        except 401 and redirects). Refused in plain words."""
        rec = self.signin()
        waited = beat is None
        if rec is None and not waited and self.ran_out():
            rec, waited = self.wait_signin(beat), True
            if rec is None:
                raise Refused(self.nobody())
        renewed = False
        while True:
            add = {}
            if rec is not None:
                prefix = rec.get("prefix") if isinstance(rec.get("prefix"), str) else "Bearer "
                add[rec.get("header") or "Authorization"] = prefix + rec["access_token"]
            mine = {k.lower() for k in add}  # the helper cannot put its own in place of the sign-in
            r = _send(
                method, url, {**{k: v for k, v in headers.items() if k.lower() not in mine}, **add}, body
            )
            if r.status != 401:
                if 300 <= r.status < 400:
                    r.close()
                    raise Refused(f"{self.name} sent orch to another address. orch does not follow it.")
                return r
            r.close()
            why = self.again()
            if rec is None:
                break
            if not renewed:
                renewed = True
                try:
                    rec = self.renewed(rec["access_token"])
                    continue
                except Refused as e:
                    why = str(e)
            if waited or not self.ran_out():
                break
            rec, waited = self.wait_signin(beat), True
            if rec is None:
                raise Refused(self.nobody())
        self.door.say(why)
        raise Refused(f"{why}. Ask for a new sign-in with orch ask when trying again does not help.")

    def nobody(self) -> str:
        return (
            f"{self.name} needs a person to sign in again, and nobody did yet. They see a Sign in again "
            "button: do not ask for it. Go on without this server, or call the tool again later."
        )

    # the tools, and the small apps that come with them (ORCH-4670)

    def for_the_helper(self, msg):
        """A server's message as the helper gets it: a tool list without the blocked tools and without those
        only an app may call. orch remembers the list as it came."""
        if isinstance(msg, list):
            return [self.for_the_helper(m) for m in msg]
        if not isinstance(msg, dict):
            return msg
        if msg.get("method") == TOOLS_CHANGED:
            self._forget_tools()
        res = msg.get("result")
        if not isinstance(res, dict) or not isinstance(res.get("tools"), list):
            return msg
        self._learn(res["tools"])
        tools = [
            t
            for t in res["tools"]
            if isinstance(t, dict) and t.get("name") not in self.blocked and mcpapps.visible_to(t, "model")
        ]
        return {**msg, "result": {**res, "tools": tools}}

    def _forget_tools(self) -> None:
        with self._lock:
            self.tools, self._whole = {}, False
            self._changes += 1

    def _learn(self, tools: list) -> None:
        named = {t["name"]: t for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str)}
        with self._lock:
            self.tools = {**self.tools, **named}

    def list_tools(self, lane) -> bool:
        """Read the server's whole tool list, once until the server says it changed. False: it has none."""
        with self._listing:
            if self._whole:
                return True
            until, params, before = time.monotonic() + mcpdoor.OWN_WAIT, {}, self._changes
            for _ in range(MAX_LISTS):
                try:
                    res = self.own(lane, "tools/list", params, until)
                except ServerError as e:
                    if e.code == NO_METHOD and not params:  # it has no list, so no tool only for an app
                        return False
                    raise  # not known: the call is not made
                self._learn(res["tools"] if isinstance(res.get("tools"), list) else [])
                if not isinstance(res.get("nextCursor"), str):
                    break
                params = {"cursor": res["nextCursor"]}
            else:
                raise Refused(f"{self.name} has too many tools.")
            with self._lock:
                self._whole = self._changes == before
            return True

    def _look_up(self, lane, beat) -> bool:
        """list_tools for a helper's tool call: a sign-in that ran out waits for the person here too."""
        try:
            return self.list_tools(lane)
        except Refused:
            if beat is None or not self.ran_out():
                raise
        if self.wait_signin(beat) is None:
            raise Refused(self.nobody())
        return self.list_tools(lane)

    def for_helpers(self, lane, tool: str, beat=None) -> bool:
        """May the helper call this tool? One orch has not seen in a list yet is looked up first; when that
        fails it raises, and the call is not made."""
        for _ in range(3):
            with self._lock:
                entry, whole = self.tools.get(tool), self._whole
            if entry is not None:
                return mcpapps.visible_to(entry, "model")
            if whole or not self._look_up(lane, beat):
                return True  # the server lists no such tool: it says so itself
        raise Refused(f"{self.name} keeps changing its tools. Try again.")

    def app_answer(self, lane, msg: dict):
        """What to do with the answer to this tool call: keep it with its app for the chat. None: no app."""
        from orch import mcplist, tickets

        params = msg["params"]
        tool = self.tools.get(params["name"])
        uri = mcpapps.page_of(tool)
        if uri is None or not mcpdoor.is_request(msg) or not mcpapps.TOOL.fullmatch(tool["name"]):
            return None
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}

        def keep(result: dict) -> None:
            app, when = "", tickets.now()  # now: the helper may reply while the page is read
            with contextlib.suppress(Exception):  # no page: the chat says so
                html, ui = self._page(lane, uri)
                with contextlib.suppress(Refused):
                    self.list_tools(lane)  # all the tools the app may call, not only those seen so far
                mine = [t for t in self.tools.values() if t["name"] not in self.blocked]
                app = mcpapps.keep(self.door.root, self.name, html, ui, mine, at=self.target)
            mcpapps.answer(
                self.door.root,
                self.door.tid,
                self.door.run,
                self.name,
                tool,
                app=app,
                args=params.get("arguments"),
                result=result,
                call=mcplist.call_id(meta),
                when=when,
            )

        return keep

    def _page(self, lane, uri: str) -> tuple[str, dict]:
        """One app page of this server, read once per run."""
        got = self._pages.get(uri)
        if got is None:
            until = time.monotonic() + mcpdoor.OWN_WAIT
            got = mcpapps.page_in(self.own(lane, "resources/read", {"uri": uri}, until), uri)
            with self._lock:
                if len(self._pages) < MAX_PAGES:
                    self._pages[uri] = got
        return got

    # requests of orch's own, in the helper's session (a "lane": what names it) or in one of its own

    def lane(self, headers: dict, msg: dict) -> tuple[dict, dict]:
        """(headers, _meta) that put a request of orch's own into the session of the helper's `msg`."""
        own = ("mcp-session-id", "mcp-protocol-version", "mcp-method", "mcp-name")
        meta = msg["params"].get("_meta")
        return (
            {k.lower(): v for k, v in headers.items() if k.lower() in own},
            {k: v for k, v in meta.items() if k.startswith(MCP_META)} if isinstance(meta, dict) else {},
        )

    def own(self, lane, method: str, params: dict, until: float) -> dict:
        """The result of one request of orch's own, answered before `until` (time.monotonic)."""
        headers, meta = lane
        msg = {"jsonrpc": "2.0", "id": f"orch-{secrets.token_hex(8)}", "method": method}
        msg["params"] = {**params, "_meta": meta} if meta else params
        got = self._own(headers, mcpdoor.with_apps(msg), until)
        if isinstance(got.get("result"), dict):
            return got["result"]
        raise ServerError(f"{self.name} answered with an error.", got.get("error"))

    def _hello(self) -> dict:
        from orch import __version__

        who = {"name": "orch", "version": __version__}
        return {"protocolVersion": mcpdoor.PROTOCOL, "capabilities": {}, "clientInfo": who}

    def late(self) -> Refused:
        return Refused(f"{self.name} did not answer in time.")

    # nothing to end by default

    def take_sessions(self) -> list:
        return []

    def close(self) -> None:
        end_all(self.take_sessions())


# ------------------------------------------------------------------------------------------ the web


class _Connection(http.client.HTTPSConnection):
    def connect(self):
        self.timeout = CONNECT
        super().connect()
        self.sock.settimeout(READ)


class _Https(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Connection, req, context=self._context)


def _send(method: str, url: str, headers: dict, body: bytes | None):
    """One https request, no redirects followed. The open response of any status."""
    from orch import mcpoauth, net

    req = urllib.request.Request(mcpoauth._https(url), data=body, method=method)
    for k, v in headers.items():
        req.add_unredirected_header(k, v)
    req.add_unredirected_header("User-agent", "orch")
    opener = urllib.request.build_opener(mcpoauth._NoRedirect, _Https(context=net._tls()))
    try:
        return opener.open(req)
    except urllib.error.HTTPError as e:
        return e
    except (OSError, http.client.HTTPException, ValueError):
        host = urllib.parse.urlsplit(url).hostname
        raise Refused(f"orch can't reach {host} right now. Try again later.") from None


def events(r):
    """(the event's fields other than data, its data or None) of an event stream; comments are dropped."""
    fields: list[str] = []
    data: list[str] = []
    while True:
        raw = r.readline(MAX_LINE)
        if len(raw) >= MAX_LINE:
            raise OSError("a line that is too long")
        text = raw.decode("utf-8", "replace")
        for line in re.split(r"\r\n|\r|\n", text)[:-1] if raw.endswith((b"\n", b"\r")) else [text]:
            if line and raw:
                key, _, value = line.partition(":")
                value = value.removeprefix(" ")
                if key == "data":
                    data.append(value)
                elif key in ("event", "id", "retry"):
                    fields.append(f"{key}: {value}")
            elif fields or data:
                yield fields, ("\n".join(data) if data else None)
                fields, data = [], []
        if not raw:
            return


def _header(value: str) -> str:
    """A name as the newer protocol writes it in a header: plain, else in its base64 form."""
    if value.isascii() and value.isprintable() and value == value.strip() and not value.startswith("=?"):
        return value
    return "=?base64?" + base64.b64encode(value.encode("utf-8", "replace")).decode() + "?="


def _sock(r) -> socket.socket:
    fp = r.fp
    while not hasattr(fp, "raw"):  # an HTTPError wraps the response
        fp = fp.fp
    return fp.raw._sock


def _hang_up(r) -> None:
    """Wake a thread that reads the open answer r; closing alone would wait for its read."""
    with contextlib.suppress(Exception):
        _sock(r).shutdown(socket.SHUT_RDWR)


class Remote(Upstream):
    """A streamable HTTP server: its sessions, streams and status codes are its own."""

    def _up_headers(self, h, msg: dict | None = None) -> dict:
        out = h.pass_headers()
        out.setdefault("Accept", "application/json, text/event-stream")
        if msg is not None:
            out["Content-Type"] = "application/json"
            # the newer protocol repeats the method and the tool in headers: only ever what the message says
            sent = {k.lower() for k in out}
            out = {k: v for k, v in out.items() if k.lower() not in ("mcp-method", "mcp-name")}
            if "mcp-method" in sent and "method" in msg:
                out["Mcp-Method"] = _header(msg["method"])
            params = msg.get("params")
            about = (params.get("name") or params.get("uri")) if isinstance(params, dict) else None
            if "mcp-name" in sent and isinstance(about, str):
                out["Mcp-Name"] = _header(about)
        return out

    def _down_headers(self, r) -> dict:
        return {
            k: self.hide(v) for k, v in r.headers.items() if k.lower().startswith("mcp-") and v.isprintable()
        }

    def post(self, h, msg: dict, call) -> None:
        beat = h.beat if call is not None and mcpdoor.is_request(msg) else None
        with contextlib.closing(
            self.call("POST", self.server["url"], self._up_headers(h, msg), mcpdoor.dump(msg), beat)
        ) as r:
            self._answer(h, r, msg, call)

    def get(self, h) -> None:
        with contextlib.closing(self.call("GET", self.server["url"], self._up_headers(h))) as r:
            self._answer(h, r, None, None)

    def delete(self, h) -> None:
        with contextlib.closing(self.call("DELETE", self.server["url"], self._up_headers(h))) as r:
            h.plain(r.status)

    # orch's own requests

    def _own(self, headers: dict, msg: dict, until: float) -> dict:
        got, _ = self._ask(headers, msg, until)
        return got

    def _ask(self, headers: dict, msg: dict, until: float) -> tuple[dict, dict]:
        """(the answer, its headers) of one request; ({}, headers) for a message that gets no answer."""
        both = "application/json, text/event-stream"
        send = {**headers, "Accept": both, "Content-Type": "application/json"}
        if "mcp-method" in send:  # the newer protocol, as in _up_headers
            send["mcp-method"] = _header(msg["method"])
            about = msg["params"].get("name") or msg["params"].get("uri")
            send.pop("mcp-name", None)
            if isinstance(about, str):
                send["mcp-name"] = _header(about)
        out: queue.Queue = queue.Queue()
        opened: list = []
        gave_up = threading.Event()

        def work() -> None:
            try:
                r = self.call("POST", self.server["url"], send, mcpdoor.dump(msg))
                opened.append(r)
                with contextlib.closing(r):
                    if not gave_up.is_set():
                        out.put((self._read_own(r, msg), dict(r.headers.items())))
            except Exception as e:  # noqa: BLE001 - handed to the one who asked
                out.put(e)

        threading.Thread(target=work, daemon=True).start()
        try:
            got = out.get(timeout=max(0.0, until - time.monotonic()))
        except queue.Empty:
            gave_up.set()
            for r in opened:
                _hang_up(r)
            raise self.late() from None
        if isinstance(got, Refused):
            raise got
        if isinstance(got, Exception):
            raise Refused(f"{self.name} sent an answer orch cannot read.") from got
        return got

    def _read_own(self, r, msg: dict) -> dict:
        if not mcpdoor.is_request(msg):
            return {}
        if r.status in (400, 404):
            raise NoSession(f"{self.name} answered {r.status}.", r.status)
        if r.status != 200:
            raise Refused(f"{self.name} answered {r.status}.")
        kind = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if kind == "text/event-stream":
            texts = (data for _fields, data in events(r) if data and data.strip())
        else:
            texts = iter([r.read(mcpdoor.MAX_BODY)])
        for text in texts:
            got = self.clean(mcpdoor.parse(text))
            if mcpdoor.is_answer(got) and got["id"] == msg["id"]:
                return got
            if isinstance(got, dict) and got.get("method") == TOOLS_CHANGED:
                self._forget_tools()
        raise Refused(f"{self.name} sent no answer.")

    def begin(self, until: float):
        """A session of orch's own."""
        msg = {"jsonrpc": "2.0", "id": "orch-hello", "method": "initialize", "params": self._hello()}
        got, said = self._ask({}, mcpdoor.with_apps(msg), until)
        if not isinstance(got.get("result"), dict):
            raise ServerError(f"{self.name} answered with an error.")
        low = {k.lower(): v for k, v in said.items()}
        headers = {"mcp-protocol-version": str(got["result"].get("protocolVersion") or mcpdoor.PROTOCOL)}
        if low.get("mcp-session-id"):
            headers["mcp-session-id"] = low["mcp-session-id"]
        self._ask(headers, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, until)
        return headers, {}

    def leave(self, lane) -> None:
        if "mcp-session-id" in lane[0]:
            threading.Thread(target=self._leave, args=(lane[0],), daemon=True).start()

    def _leave(self, headers: dict) -> None:
        with contextlib.suppress(Exception):  # the server ends it by itself some time
            self.call("DELETE", self.server["url"], headers).close()

    def _answer(self, h, r, msg: dict | None, call) -> None:
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        extra = self._down_headers(r)
        if r.status == 200 and ctype == "text/event-stream":
            return self._relay(h, r, extra, msg, call)
        try:
            raw = r.read(mcpdoor.MAX_BODY + 1)
        except (OSError, http.client.HTTPException):
            raise Refused(f"{self.name} broke off its answer. Try again.") from None
        if len(raw) > mcpdoor.MAX_BODY:
            raise Refused(f"{self.name} sent an answer that is too big.")
        if ctype == "application/json" and raw:
            try:
                got = self.for_the_helper(self.clean(mcpdoor.parse(raw)))
            except mcpdoor.BadMessage:
                raise Refused(f"{self.name} sent an answer orch cannot read.") from None
            if call is not None and isinstance(got, dict):
                call.answered(got)
            return h.message(got, extra, r.status)
        if r.status == 200 and msg is not None and mcpdoor.is_request(msg):
            raise Refused(f"{self.name} sent an answer orch cannot read.")
        if call is not None and r.status >= 400:
            call.end("error")
        said = self.hide(raw.decode("utf-8", "replace"))[:2000].encode() if r.status >= 400 else b""
        h.plain(r.status, said, extra=extra)

    def _relay(self, h, r, extra: dict, msg: dict | None, call) -> None:
        h.stream(extra)
        want = mcpdoor.id_key(msg) if msg is not None else None
        q: queue.Queue = queue.Queue(maxsize=BACKLOG)

        left = threading.Event()  # the helper went away: nobody takes from the queue any more

        def put(ev) -> None:
            while not left.is_set():
                with contextlib.suppress(queue.Full):
                    return q.put(ev, timeout=0.5)

        def read() -> None:
            whole = False
            with contextlib.suppress(Exception):  # a server that went away: the stream breaks off
                for ev in events(r):
                    put(ev)
                    if left.is_set():
                        return
                whole = True
            put(whole)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            while True:
                try:
                    ev = q.get(timeout=mcpdoor.KEEPALIVE)
                except queue.Empty:
                    h.note()  # also how a helper that left is noticed
                    continue
                if isinstance(ev, bool):
                    if ev:
                        h.end_stream()
                    else:  # broken off, not ended: the tool asks again by itself
                        h.close_connection = True
                    return
                fields, data = ev
                out = None if data is None else b""
                if data is not None and data.strip():
                    try:
                        got = self.for_the_helper(self.clean(mcpdoor.parse(data)))
                        out = mcpdoor.dump(got)
                    except mcpdoor.BadMessage:
                        continue  # not a message: never passed on unread
                    if call is not None and mcpdoor.is_answer(got) and mcpdoor.id_key(got) == want:
                        call.answered(got)
                h.event(out, [self.hide(f) for f in fields])
        except OSError:  # the helper went away
            h.close_connection = True
        finally:
            left.set()
            _hang_up(r)
            reader.join(2)


# ------------------------------------------------------------------------------------------ pipes


class Session:
    """One pipe to a server. Subclasses start it, send one message and end it; they give every message of the
    server to `took` and call `ended` once."""

    def __init__(self, up: Piped):
        self.up, self.id = up, secrets.token_urlsafe(24)
        self.used = time.monotonic()
        self.alive = True
        self.why = ""
        self._lock = threading.RLock()
        self.waiting: dict[str, tuple[queue.Queue, object]] = {}  # id_key -> (stream, progress token)
        self.own: dict[str, queue.Queue] = {}  # requests of orch's own: only their answer goes there
        self.listener: queue.Queue | None = None  # the helper's open GET stream
        self.backlog: collections.deque = collections.deque(maxlen=BACKLOG)

    def busy(self) -> bool:
        return bool(self.waiting) or bool(self.own) or self.listener is not None

    def _drain(self, q: queue.Queue) -> None:
        while self.backlog:
            q.put(self.backlog.popleft())

    def wait_for(self, msg: dict) -> queue.Queue:
        """Register a request before it is sent; its answer and what belongs to it come on this queue."""
        params = msg.get("params")
        meta = params.get("_meta") if isinstance(params, dict) else None
        token = meta.get("progressToken") if isinstance(meta, dict) else None
        q: queue.Queue = queue.Queue()
        with self._lock:
            if not self.alive:
                raise Refused(self.gone())
            if mcpdoor.id_key(msg) in self.waiting:
                raise Refused("Two requests with one id.")
            self.waiting[mcpdoor.id_key(msg)] = (q, token)
            if self.listener is None:
                self._drain(q)
        return q

    def forget(self, msg: dict, q: queue.Queue) -> None:
        with self._lock:
            key = mcpdoor.id_key(msg)
            if key in self.waiting and self.waiting[key][0] is q:  # not a newer request with the same number
                del self.waiting[key]
            self.used = time.monotonic()

    def listen(self) -> queue.Queue:
        """The helper's open stream. A new one takes over from one that dropped and was not noticed yet."""
        with self._lock:
            old, self.listener = self.listener, queue.Queue()
            if old is not None:
                with contextlib.suppress(queue.Empty):
                    while True:
                        self.listener.put(old.get_nowait())
                old.put(None)
            self._drain(self.listener)
            if not self.alive:
                self.listener.put(None)
            return self.listener

    def unlisten(self, q: queue.Queue) -> None:
        with self._lock:
            if self.listener is q:
                self.listener = None

    def took(self, msg) -> None:
        for m in msg if isinstance(msg, list) else [msg]:
            if not isinstance(m, dict):
                continue
            try:
                m = self.up.clean(m)
            except mcpdoor.BadMessage:
                continue
            if mcpdoor.is_answer(m):
                with self._lock:
                    mine = self.own.pop(mcpdoor.id_key(m), None)
                if mine is not None:
                    mine.put(m)
                    continue
            m = self.up.for_the_helper(m)
            with self._lock:
                if mcpdoor.is_answer(m):
                    # answered: what comes after it is for the open stream, not for a request that is closing
                    hit = self.waiting.pop(mcpdoor.id_key(m), None)
                    if hit:
                        hit[0].put(m)
                    continue
                params = m.get("params")
                token = params.get("progressToken") if isinstance(params, dict) else None
                q = next((w for w, t in self.waiting.values() if token is not None and t == token), None)
                q = q or self.listener or next((w for w, _t in reversed(self.waiting.values())), None)
                if q is not None:
                    q.put(m)
                else:
                    self.backlog.append(m)

    def ended(self, why: str = "") -> None:
        with self._lock:
            if not self.alive:
                return
            self.alive, self.why = False, why
            for q in [q for q, _t in self.waiting.values()] + list(self.own.values()):
                q.put(None)
            if self.listener is not None:
                self.listener.put(None)

    def ask(self, msg: dict, until: float) -> dict:
        """The answer to one request of orch's own."""
        key, q = mcpdoor.id_key(msg), queue.Queue()
        with self._lock:
            if not self.alive:
                raise Refused(self.gone())
            self.own[key] = q
        try:
            self.send(msg)
            got = q.get(timeout=max(0.0, until - time.monotonic()))
        except queue.Empty:
            raise self.up.late() from None
        finally:
            with self._lock:
                self.own.pop(key, None)
        if got is None:
            raise Refused(self.gone())
        return got

    def gone(self) -> str:
        return f"{self.up.name} ended{': ' + self.why if self.why else ''}. Try again."

    def start(self) -> None: ...
    def send(self, msg: dict) -> None: ...
    def hang_up(self) -> None: ...
    def finish(self, deadline: float) -> None: ...


def end_all(sessions: list[Session]) -> None:
    """End pipes: all are told first, then share one short wait."""
    for s in sessions:
        with contextlib.suppress(Exception):
            s.ended()
            s.hang_up()
    deadline = time.monotonic() + END_WAIT
    for s in sessions:
        with contextlib.suppress(Exception):
            s.finish(deadline)


class Piped(Upstream):
    def __init__(self, door, name, source, server, kind):
        super().__init__(door, name, source, server)
        self.kind = kind
        self.sessions: dict[str, Session] = {}

    def take_sessions(self) -> list[Session]:
        with self._lock:
            out = list(self.sessions.values())
            self.sessions.clear()
        return out

    def _new(self) -> Session:
        old: list[Session] = []
        with self._lock:
            if self.door.closed:
                raise Refused("This helper run has ended.")
            for s in [s for s in self.sessions.values() if not s.alive]:
                old.append(self.sessions.pop(s.id))
            if len(self.sessions) >= MAX_SESSIONS:
                idle = sorted((s for s in self.sessions.values() if not s.busy()), key=lambda s: s.used)
                if not idle:
                    raise Refused(f"{self.name} is already open {MAX_SESSIONS} times in this run.")
                old.append(self.sessions.pop(idle[0].id))
            s = self.kind(self)
            self.sessions[s.id] = s
        end_all(old)
        try:
            s.start()
        except BaseException:
            with self._lock:
                self.sessions.pop(s.id, None)
            end_all([s])
            raise
        with self._lock:
            kept = self.sessions.get(s.id) is s and not self.door.closed
        if not kept:  # the turn or the run ended while it started: nobody else would end it
            end_all([s])
            raise Refused("This helper run has ended.")
        return s

    def _session(self, h) -> Session | None:
        sid = h.headers.get("Mcp-Session-Id")
        with self._lock:
            s = self.sessions.get(sid or "")
        if s is None or not s.alive:  # 404: the tool starts a new session by itself
            h.plain(404 if sid else 400, b"No such session.")
            return None
        return s

    def post(self, h, msg: dict, call) -> None:
        s = self._new() if msg.get("method") == "initialize" else self._session(h)
        if s is None:
            return
        s.used = time.monotonic()
        if not mcpdoor.is_request(msg):
            s.send(msg)
            return h.plain(202)
        q = s.wait_for(msg)
        try:
            s.send(msg)
            h.stream({"Mcp-Session-Id": s.id})
            got = mcpdoor.pump(h, q, mcpdoor.id_key(msg))
            if got is None:
                got = mcpdoor.failed(msg, s.gone())
                h.event(mcpdoor.dump(got))
            if call is not None:
                call.answered(got)
            h.end_stream()
        except (OSError, mcpdoor.BadMessage):  # the helper hung up; the server works on, as the protocol says
            h.close_connection = True
        finally:
            s.forget(msg, q)

    def get(self, h) -> None:
        s = self._session(h)
        if s is None:
            return
        q = s.listen()
        try:
            h.stream({"Mcp-Session-Id": s.id})
            mcpdoor.pump(h, q, None)
            h.end_stream()
        except (OSError, mcpdoor.BadMessage):
            h.close_connection = True
        finally:
            s.unlisten(q)

    def delete(self, h) -> None:
        s = self._session(h)
        if s is not None:
            with self._lock:
                self.sessions.pop(s.id, None)
            end_all([s])
            h.plain(200)

    # orch's own requests

    def _own(self, headers: dict, msg: dict, until: float) -> dict:
        with self._lock:
            s = self.sessions.get(headers.get("mcp-session-id") or "")
        if s is None or not s.alive:
            raise NoSession("No such session.", 404 if "mcp-session-id" in headers else 400)
        return s.ask(msg, until)

    def begin(self, until: float):
        s = self._new()
        lane = ({"mcp-session-id": s.id}, {})
        self.own(lane, "initialize", self._hello(), until)
        s.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return lane

    def leave(self, lane) -> None:
        pass  # its program ends with take_sessions


# ---- a program on this computer

CMD_MARKS = re.compile(r'[%!"&|<>^\r\n]')  # cmd.exe reads these in a .cmd launcher's arguments


def _find(command: str, cwd: Path, env: dict) -> str | None:
    if os.path.dirname(command):
        return shutil.which(os.path.join(cwd, command))
    # folder by folder: on Windows a bare name is also looked for in the current folder, where a helper writes
    path = next((v for k, v in env.items() if k.upper() == "PATH"), "")
    dirs = [d for d in path.split(os.pathsep) if os.path.isabs(d)]
    return next((x for d in dirs if (x := shutil.which(os.path.join(d, command)))), None)


def program_env(env: dict) -> dict:
    """The run's environment for a program that is not the helper: without the door's key and without the keys
    of orch, of the helper tools and of GitHub."""
    from orch import mcpsignin

    own = tuple(p for p in mcpsignin.ENV_TOOL_PREFIX if p not in ("AWS_", "GOOGLE_APPLICATION", "MCP_"))
    names, ends = (*own, "GITHUB_", "ORCH_"), (*mcpsignin.ENV_SUFFIX, "_HEADERS")
    return {k: v for k, v in env.items() if not (k.upper().startswith(names) and k.upper().endswith(ends))}


def program_argv(command: str, args: list[str], cwd: Path, env: dict) -> list[str]:
    """The program by its full path, as the run's folder and PATH give it."""
    exe = _find(command, cwd, env)
    if not exe:
        raise Refused(f"The program {command} was not found on this computer.")
    if exe.lower().endswith((".cmd", ".bat")) and any(CMD_MARKS.search(a) for a in args):
        raise Refused(f"{command} is a Windows launcher that cannot safely take these arguments.")
    return [exe, *args]


class Program(Session):
    proc: subprocess.Popen | None = None
    _key: str | None = None

    def __init__(self, up):
        super().__init__(up)
        self._lock_in = threading.Lock()

    def start(self) -> None:
        from orch import procs

        up, door = self.up, self.up.door
        env = program_env(door.env)
        rec = up.signin()
        if rec is not None and rec.get("env"):
            env[rec["env"]] = self._key = rec["access_token"]
        argv = program_argv(up.server["command"], up.server["args"], door.cwd, env)
        opts = {**procs.background_popen_kwargs(), "stdin": subprocess.PIPE}  # its own group: ended as one
        try:
            self.proc = subprocess.Popen(
                argv, cwd=door.cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **opts
            )
        except OSError as e:
            raise Refused(f"{up.name} could not be started: {e.strerror or 'an error'}.") from None
        self._tail: collections.deque = collections.deque(maxlen=5)
        self._err = threading.Thread(target=self._read_err, daemon=True)
        self._err.start()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            while raw := self.proc.stdout.readline(MAX_LINE):
                with contextlib.suppress(mcpdoor.BadMessage):  # a line that is no message: a stray print
                    self.took(mcpdoor.parse(raw))
        self._err.join(1)
        self.ended(self._last_words())

    def _read_err(self) -> None:
        with contextlib.suppress(OSError, ValueError):
            while raw := self.proc.stderr.readline(8192):
                if raw.strip():
                    self._tail.append(raw.decode("utf-8", "replace").strip())

    def _last_words(self) -> str:
        text = next(reversed(self._tail), "")
        if self._key:
            text = text.replace(self._key, "[hidden]")
        return "".join(c for c in text if c.isprintable())[:300]

    def send(self, msg: dict) -> None:
        try:
            with self._lock_in:
                self.proc.stdin.write(mcpdoor.dump(msg) + b"\n")
                self.proc.stdin.flush()
        except (OSError, ValueError):
            self._err.join(1)
            self.ended(self._last_words())
            raise Refused(self.gone()) from None

    def hang_up(self) -> None:
        if self.proc is not None:
            # the raw file: a write under way holds the buffered one's lock
            with contextlib.suppress(OSError, ValueError):
                self.proc.stdin.raw.close()

    def finish(self, deadline: float) -> None:
        from orch import runs

        if self.proc is None:
            return
        try:
            self.proc.wait(max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            runs.kill_tree(self.proc.pid)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.proc.wait(END_WAIT)
        if os.name != "nt":
            runs.end_leftovers(self.proc.pid)  # it led its own group: a browser it left behind ends too


# ---- an old SSE server


class OldSse(Session):
    """The transport before streamable HTTP: one open event stream that names the address to send to."""

    def start(self) -> None:
        self._to: str | None = None
        self._ready = threading.Event()
        self._r = self.up.call("GET", self.up.server["url"], {"Accept": "text/event-stream"})
        if self._r.status != 200:
            status = self._r.status
            self._r.close()
            raise Refused(f"{self.up.name} answered {status}.")
        with contextlib.suppress(Exception):
            _sock(self._r).settimeout(None)  # open for the whole session, however quiet; hang_up ends it
        threading.Thread(target=self._read, daemon=True).start()
        self._ready.wait(CONNECT)
        if self._to is None:
            raise Refused(f"{self.up.name} did not say where to send messages.")

    def _read(self) -> None:
        from orch import mcpoauth

        url = self.up.server["url"]
        with contextlib.suppress(OSError, ValueError, AttributeError, http.client.HTTPException):
            for fields, data in events(self._r):
                if "event: endpoint" in fields:
                    to = urllib.parse.urljoin(url, (data or "").strip())
                    # the sign-in goes there: only to the very server a person gave the OK for
                    if self._to is None and mcpoauth.canonical(mcpoauth._origin(to)) == mcpoauth.canonical(
                        mcpoauth._origin(url)
                    ):
                        self._to = to
                    self._ready.set()
                elif data:
                    with contextlib.suppress(mcpdoor.BadMessage):
                        self.took(mcpdoor.parse(data))
        self._ready.set()
        self.ended()

    def send(self, msg: dict) -> None:
        r = self.up.call("POST", self._to, {"Content-Type": "application/json"}, mcpdoor.dump(msg))
        with contextlib.closing(r):
            if r.status >= 400:
                raise Refused(f"{self.up.name} answered {r.status}.")

    def hang_up(self) -> None:
        _hang_up(getattr(self, "_r", None))
