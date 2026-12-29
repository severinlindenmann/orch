"""An MCP server the relay admin shares with one team sign-in, behind orch's MCP door (ORCH-5192,
contracts/mcp-shared.md). The door calls it through the relay with the workspace's own relay key; the
sign-in, the server's address and what is allowed stay on the relay, which decides on every call. Nothing
here looks for a sign-in or waits for a person.

What leaves is written anew from what was read: only the parts of a message the relay uses, checked for
secrets first (R5.2). A call is sent once. Whether it may have happened is told by how far it came: no
connection means no, anything after that without a readable answer means maybe."""

from __future__ import annotations

import base64
import binascii
import contextlib
import http.client
import io
import queue
import re
import threading
import urllib.error
import urllib.request

from orch import mcpdoor, mcpdoor_up, net
from orch.errors import Refused

SOURCE = "relay"  # in mcplist.entries
KEY = "io.severin.orch/mcp-shared"  # the relay's own word in an answer: {call, code}
MAX_CALL = 1024 * 1024
CONNECT = 15
READ = 60  # a waiting relay writes a heartbeat every 15 seconds
SESSION = re.compile(r"mcs_[A-Za-z0-9_-]{43}")
CALL_ID = re.compile(r"mc_[a-z0-9]{16}")
CODE = re.compile(r"[a-z_]{1,40}")
VERSION = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
PARAM = re.compile(r"mcp-param-[!#$%&'*+.^_`|~0-9a-z-]+")
PAGING = re.compile(r"(?i)(?:page|next|sync|cursor|continuation|resume|start|delta)[_.-]?token\Z")
META_VERSION = mcpdoor_up.MCP_META + "protocolVersion"
META_CAPS = mcpdoor_up.MCP_META + "clientCapabilities"
# the parts of `params` that go on, by method; of every other method only its name does
PARTS = {
    "initialize": ("protocolVersion",),
    "tools/list": ("cursor",),
    "tools/call": ("name", "arguments"),
    "notifications/cancelled": ("requestId",),
}
# what the call log says for a code of the relay or the door (contract 5.2)
RESULTS = {
    **dict.fromkeys(("signin_renewed", "asks_person", "answer_too_big", "maybe_done"), "unknown"),
    **dict.fromkeys(("account_refused", "server_error"), "error"),
    **dict.fromkeys(
        (
            "not_shared", "tool_off", "stopped", "signin_needed", "rate_limited", "busy", "call_too_big",
            "not_logged", "unreachable", "secret_found", "blocked_here", "relay_key", "relay_away",
        ),
        "refused",
    ),
}  # fmt: skip
# the door's own words; the relay's come with its answer
WORDS = {
    "not_shared": "{server} is not shared with this workspace. Go on without it.",
    "rate_limited": "This workspace made too many calls in a minute. Wait a minute, "
    "then call the tool again.",
    "call_too_big": "This call is too big for the relay. Send less.",
    "maybe_done": "The call to {server} was cut before its answer arrived. It may already have happened; "
    "check before you repeat it.",
    "secret_found": "orch did not send this call: its arguments hold a secret ({kinds}). "
    "Leave it out and call the tool again.",
    "relay_key": "The relay did not accept this workspace. A person must look at the relay connection. "
    "Go on without {server}.",
    "relay_away": "orch can't reach the relay right now. Go on without {server} or try again later.",
}
STATUS = {403: "relay_key", 408: "call_too_big", 413: "call_too_big", 429: "rate_limited"}


class Stopped(Refused):
    """A call that did not get through, with its code."""

    def __init__(self, code: str, server: str, kinds: str = ""):
        super().__init__(WORDS[code].format(server=server, kinds=kinds))
        self.code = code


class _Reply:
    """An error answer that was read already, in the shape of an open one."""

    def __init__(self, status: int, headers, raw: bytes):
        self.status, self.headers, self._raw = status, headers, io.BytesIO(raw)
        self.read, self.readline = self._raw.read, self._raw.readline

    def close(self) -> None:
        pass


def _open(url: str, method: str, headers: dict, body: bytes | None):
    """One request, no redirect followed, sent once: (the open answer, True), or (None, whether anything of it
    may have arrived)."""
    made: list[bool] = []

    def noted(base):
        class Noted(base):
            def connect(self):
                self.timeout = CONNECT
                super().connect()
                self.sock.settimeout(READ)
                made.append(True)

        return Noted

    class Http(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(noted(http.client.HTTPConnection), req)

    class Https(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(noted(http.client.HTTPSConnection), req, context=self._context)

    req = urllib.request.Request(url, data=body, method=method)
    for k, v in headers.items():
        req.add_unredirected_header(k, v)
    opener = urllib.request.build_opener(net._NoRedirect, Http, Https(context=net._tls()))
    try:
        return opener.open(req), True
    except urllib.error.HTTPError as e:
        return e, True
    except (OSError, http.client.HTTPException, ValueError):
        return None, bool(made)


def _decoded(value: str) -> str | None:
    """A header value as text (mcpdoor_up._header writes it); None: not readable."""
    if not value.startswith("=?"):
        return value
    m = re.fullmatch(r"=\?base64\?([A-Za-z0-9+/=]*)\?=", value)
    try:
        return base64.b64decode(m[1], validate=True).decode("utf-8") if m else None
    except (binascii.Error, ValueError):
        return None


def message(msg: dict) -> dict:
    """What goes to the relay of a helper's message: nothing about the helper, its run or its progress."""
    method = msg["method"]
    had = msg["params"] if isinstance(msg.get("params"), dict) else {}
    params = {k: had[k] for k in PARTS.get(method, ()) if k in had}
    if method == "initialize":
        params.update(capabilities={}, clientInfo={"name": "orch", "version": "1"})
    meta, kept = had.get("_meta"), {}
    if isinstance(meta, dict):
        if isinstance(meta.get(META_VERSION), str):
            kept[META_VERSION] = meta[META_VERSION]
        if isinstance(meta.get(META_CAPS), dict):
            kept[META_CAPS] = {}
    if kept:
        params["_meta"] = kept
    out = {"jsonrpc": "2.0", **({"id": msg["id"]} if "id" in msg else {}), "method": method}
    return {**out, "params": params} if params else out


def headers(helper: dict, msg: dict) -> dict:
    """The MCP headers that go to the relay: made from the message, the helper's own only in their shape."""
    low = {k.lower(): v for k, v in helper.items()}
    out = {}
    if VERSION.fullmatch(low.get("mcp-protocol-version", "")):
        out["MCP-Protocol-Version"] = low["mcp-protocol-version"]
    if SESSION.fullmatch(low.get("mcp-session-id", "")):
        out["Mcp-Session-Id"] = low["mcp-session-id"]
    if "mcp-method" in low and "method" in msg:
        out["Mcp-Method"] = mcpdoor_up._header(msg["method"])
    name = (msg.get("params") or {}).get("name")
    if "mcp-name" in low and isinstance(name, str):
        out["Mcp-Name"] = mcpdoor_up._header(name)
    for k, v in low.items():
        if PARAM.fullmatch(k) and (text := _decoded(v)) is not None:
            out[k] = mcpdoor_up._header(text)
    return out


def _secret_name(name: str) -> bool:
    from orch import secretscan

    return secretscan._strong_name(name) and not PAGING.search(name)


def _named(v, name: str = ""):
    """`name: value` for every text or number under a name that only ever holds a secret (password,
    client_secret), however deep: such a value is often known by its name alone. The token that asks for
    the next page of a list is none."""
    if isinstance(v, dict):
        for k, x in v.items():
            # a secret's name holds for what is under it, unless the inner name is one itself
            yield from _named(x, name if _secret_name(name) and not _secret_name(str(k)) else str(k))
    elif isinstance(v, list):
        for x in v:
            yield from _named(x, name)
    elif type(v) in (str, int) and _secret_name(name):
        yield f"{name}: {v}"


def _paired(v):
    """What _named cannot see: a secret whose name stands beside it, as in a list of headers or form fields
    ({"name": "password", "value": ...}), and a number with a fraction under such a name."""
    from orch import secretscan

    def secret(name: str) -> bool:
        return secretscan._strong_name(name) and not PAGING.search(name)

    if isinstance(v, dict):
        for k, x in v.items():
            if type(x) is float and secret(str(k)):
                yield f"{k}: {x}"
            elif k in ("name", "key") and isinstance(x, str) and secret(x):
                yield from (f"{x}: {y}" for y in [v.get("value")] if type(y) in (str, int, float))
            yield from _paired(x)
    elif isinstance(v, list):
        for x in v:
            yield from _paired(x)


def secrets_in(root, msg: dict, head: dict) -> str:
    """The kinds of secrets in what is about to leave, for the helper; "" when there is none. Raises when the
    check cannot run: then nothing is sent."""
    from orch import secretscan

    params = {k.removeprefix("mcp-param-"): _decoded(v) for k, v in head.items() if PARAM.fullmatch(k)}
    texts = [text for _field, text in secretscan._leaves([msg, params])]
    texts += _named([msg.get("params"), params])
    texts += _paired(msg.get("params"))
    try:
        found = secretscan.find("\n".join(texts), root, strict=False, shape=True)
    except Exception:  # noqa: BLE001 - a check that cannot run is never a pass
        raise Refused("orch could not check this call for secrets, so nothing was sent. Try again.") from None
    kinds = (secretscan.WORDS.get(f["kind"], "a secret") for f in found)
    return ", ".join(dict.fromkeys(re.sub(r"^an? ", "", k) for k in kinds))


class Shared(mcpdoor_up.Remote):
    """One shared server. orch's own requests to it (Remote.begin, own) go through call() too."""

    # no sign-in here, and no small apps

    def signin_problem(self) -> None:
        return None

    def for_helpers(self, lane, tool: str, beat=None) -> bool:
        return True

    def app_answer(self, lane, msg: dict) -> None:
        return None

    # one request to the relay

    def call(self, method: str, url: str | None, headers: dict, body: bytes | None = None, beat=None):
        """The open answer of the relay; an error about MCP or a session is an answer too. Stopped with
        its code for every other one. The relay's address comes from the workspace's link alone."""
        root = self.door.root
        try:
            cfg = net.load_service(root, "relay")
            url = f"{net.clean_url(cfg['url'])}/v1/mcp/shared/{self.name}"
        except Refused:
            raise Stopped("relay_key", self.name) from None
        with self._lock:
            self._used |= {cfg["token"]}  # never in an answer, whatever stands between orch and the relay
        r, arrived = _open(url, method, {**net.auth_headers(cfg), "User-agent": "orch", **headers}, body)
        if r is None:
            raise Stopped("maybe_done" if arrived else "relay_away", self.name)
        if r.status < 300:
            return r
        with contextlib.closing(r):
            try:
                raw = r.read(MAX_CALL)
            except (OSError, http.client.HTTPException):
                raw = b""
        low = {k.lower() for k in headers}
        code = self._code(r.status, raw, "mcp-session-id" in low)
        if code is not None:
            raise Stopped(code, self.name)
        return _Reply(r.status, {"Content-Type": "application/json"}, raw)

    @staticmethod
    def _code(status: int, raw: bytes, session: bool) -> str | None:
        """Contract 5.1; None: the answer goes on to the helper as it is."""
        if status == 401:  # never on to the helper: its tool would start a sign-in
            return "relay_key"
        with contextlib.suppress(mcpdoor.BadMessage):
            got = mcpdoor.parse(raw)
            if isinstance(got, dict) and got.get("jsonrpc") == "2.0":
                return None
        if status in STATUS:
            return STATUS[status]
        if status == 404:
            return None if session else "not_shared"
        if status in (400, 405):
            return None
        return "maybe_done" if status >= 500 else "relay_away"  # a redirect, or something in between

    # the helper's requests

    def post(self, h, msg: dict, call) -> None:
        if "method" not in msg:  # an answer: the relay never asks the helper anything
            return h.plain(400)
        try:
            self._post(h, msg, call)
        except Stopped as e:
            if e.code == "relay_key":
                self.door.say(str(e))
            if call is not None:
                call.end(RESULTS[e.code], e.code)
            raise  # the door answers the helper with the words
        except Refused:  # the check for secrets could not run: nothing was sent
            if call is not None:
                call.end("refused")
            raise
        except OSError:  # the helper went away: its call was cut
            if call is not None:
                call.end("unknown", "maybe_done")
            raise

    def _post(self, h, msg: dict, call) -> None:
        out = message(msg)
        head = headers(h.pass_headers(), out)
        try:
            kinds = secrets_in(self.door.root, out, head)
            body = mcpdoor.dump(out)
        except RecursionError as e:
            raise mcpdoor.BadMessage("not JSON") from e
        if kinds:
            raise Stopped("secret_found", self.name, kinds)
        if len(body) > MAX_CALL:
            raise Stopped("call_too_big", self.name)
        head = {**head, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        beat = h.beat if call is not None and mcpdoor.is_request(msg) else (lambda: None)
        status, extra, got = self._wait(head, body, msg, beat, call)
        if status == 202:
            return h.plain(202)
        if not isinstance(got, dict) or got.get("jsonrpc") != "2.0":  # the relay's plain word: 400, 404, 405
            if call is not None:
                call.end("refused")
            if h.streaming:
                raise Refused(f"The relay answered {status}.")
            return h.plain(status, mcpdoor.dump(got) if isinstance(got, dict) else b"", "application/json")
        got = self.for_the_helper(got)
        if call is not None:
            self._log(call, got)
        h.message(got, extra, status)

    def _wait(self, head: dict, body: bytes, msg: dict, beat, call) -> tuple[int, dict, object]:
        """(status, headers for the helper, the answer), read beside: meanwhile the helper hears a heartbeat,
        and when it is gone the way to the relay is cut, which cuts the call there."""
        done: queue.Queue = queue.Queue()
        opened: list = []
        left = threading.Event()

        def work() -> None:
            try:
                r = self.call("POST", None, head, body)
                opened.append(r)
                with contextlib.closing(r):
                    if left.is_set():
                        return
                    if call is not None:
                        call.known(r.headers.get("X-Orch-Call"))
                    done.put((r.status, self._down_headers(r), self._read(r, msg)))
            except Exception as e:  # noqa: BLE001 - handed to the one who asked
                done.put(e)

        threading.Thread(target=work, name="mcp-shared", daemon=True).start()
        while True:
            try:
                got = done.get(timeout=mcpdoor.KEEPALIVE)
                break
            except queue.Empty:
                try:
                    beat()
                except OSError:
                    left.set()
                    for r in opened:
                        mcpdoor_up._hang_up(r)
                    raise
        if isinstance(got, Refused) and not opened:  # call() said no itself
            raise got
        if isinstance(got, Exception):  # it was on its way, and no answer can be read
            raise Stopped("maybe_done", self.name) from got
        return got

    def _read(self, r, msg: dict):
        """The one answer. Raises when there is none that can be read."""
        if r.status == 202:
            return None
        kind = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if kind != "text/event-stream":
            raw = r.read(mcpdoor.MAX_BODY)
            if r.status >= 400:
                with contextlib.suppress(mcpdoor.BadMessage):
                    return self.clean(mcpdoor.parse(raw))
                return None
            texts = iter([raw])
        else:
            texts = (data for _fields, data in mcpdoor_up.events(r) if data and data.strip())
        for text in texts:
            got = self.clean(mcpdoor.parse(text))
            if mcpdoor.is_answer(got) and mcpdoor.id_key(got) == mcpdoor.id_key(msg):
                return got
        raise mcpdoor.BadMessage("no answer")

    @staticmethod
    def _log(call, got: dict) -> None:
        res = got.get("result")
        if not isinstance(res, dict):  # the message broke a rule of MCP: the relay sent nothing on
            return call.end("refused")
        meta = res.get("_meta")
        said = meta.get(KEY) if isinstance(meta, dict) and isinstance(meta.get(KEY), dict) else {}
        call.known(said.get("call"))
        code = said.get("code")
        if code is None:
            return call.end("error" if res.get("isError") is True else "ok")
        code = code if isinstance(code, str) and CODE.fullmatch(code) else None
        call.end(RESULTS.get(code, "unknown"), code)

    def get(self, h) -> None:
        h.plain(405, extra={"Allow": "POST, DELETE"})

    def delete(self, h) -> None:
        with contextlib.closing(self.call("DELETE", None, headers(h.pass_headers(), {}))) as r:
            h.plain(r.status)
