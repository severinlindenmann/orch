"""The computer's way to the relay (contracts/reach-link.md): it only calls out. Joining, the two codes, and the loop
that takes requests and brings back answers. What a request may do is computer.py's business, not this file's."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.parse
from collections.abc import Callable

from orch import msgsig, net, statefile
from orch import p256seal as mc
from orch.errors import Refused

from . import trust
from .computer import Computer

AT_ONCE = 4  # commands of several tickets; one more waits at the relay
ROUND_S = 600
ANSWER_MOST = 8 * 1024**2


class Removed(Refused):
    """The relay does not know this computer any more."""


class Relay:
    """Signed calls of this computer. Also the `Link` of computer.py for sealed files."""

    def __init__(self, url: str, device: str = "", token: str = "", sign_private: str = ""):
        self.url, self.device, self.token = url.rstrip("/"), device, token
        self._key = mc.private_from_bytes(msgsig.b64url_decode_strict(sign_private)) if sign_private else None

    @classmethod
    def of(cls, c: Computer) -> Relay:
        k = c._read("keys.json")
        if "relay" not in k:
            raise Refused("This computer belongs to no workspace yet. Run: orch-reach join <address> <code>")
        return cls(k["relay"], k["device"], k["token"], k["sign_private"])

    def raw(self, method: str, path: str, body: bytes = b"", timeout: float = 45, most: int = ANSWER_MOST):
        t = int(time.time())
        digest = hashlib.sha256(body).hexdigest()
        text = "\0".join(["orch-mac-req", self.url, method, path, digest, str(t)]).encode()
        heads = {
            "X-Orch-Computer": self.device,
            "Authorization": f"Bearer {self.token}",
            "X-Orch-Mac-Sig": f"t={t},sig={msgsig.b64url(mc.sign_raw(self._key, text))}",
        }
        try:
            return net.call(method, self.url + path, heads, body or None, timeout, most)[1]
        except Refused as e:
            if getattr(e, "status", None) == 401:
                raise Removed("This computer was removed from its workspace.") from None
            raise

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 45) -> dict:
        raw = self.raw(method, path, mc.compact(body) if body is not None else b"", timeout)
        return json.loads(raw) if raw else {}

    def fetch(self, blob_id: str, size: int) -> bytes:
        return self.raw("GET", f"/v1/reach/computer/blobs/{blob_id}", timeout=300, most=size)

    def upload(self, data: bytes) -> str:
        return json.loads(self.raw("POST", "/v1/reach/computer/blobs", data, 300))["blob_id"]


# ------------------------------------------------------------------ joining


def join(c: Computer, url: str, code: str, name: str) -> dict:
    """Gives this computer to the workspace that made the code. Allows nothing yet. Returns the workspace."""
    url = url.rstrip("/")
    at = urllib.parse.urlsplit(url)
    if at.scheme != "https" and (at.scheme, at.hostname) not in (
        ("http", "127.0.0.1"),
        ("http", "localhost"),
    ):
        raise Refused("The relay's address starts with https://.")
    if c._read("keys.json").get("device"):
        raise Refused("This computer belongs to a workspace already. Remove it first: orch-reach leave")
    pub = c.make_keys()
    k = c._read("keys.json")
    key = mc.private_from_bytes(msgsig.b64url_decode_strict(k["sign_private"]))
    text = b"\0".join(x.encode() for x in ("orch-reach-join", url, code, name))
    body = {
        "code": code,
        "name": name,
        "sign_key": msgsig.b64url(pub["key"]),
        "proof": msgsig.b64url(mc.sign_raw(key, text)),
    }
    got = net.call_json("POST", f"{url}/v1/reach/computer/join", {}, body, 30)[1]
    ws = got["workspace"]
    about = {"id": ws["id"], "name": ws["name"], "sign_key": ws["sign_key"]["public_key"], "checked": False}
    c.belong(got["computer"], about, relay=url, token=got["token"])
    keep_up(c, Relay.of(c))
    c.note(f"Joined the workspace {ws['name']}. Nothing can run before the two codes were compared.")
    return about


def keep_up(c: Computer, relay: Relay) -> None:
    """This computer's seal key of the day goes out, the workspace's comes in. Another sign key than the one that
    was checked stops everything until a person checks again."""
    k = c.renew_seal()
    if k["workspace"].get("seal_sent") != k["seal"][0]["created_ms"]:
        relay.call("PUT", "/v1/reach/computer/seal-key", {"envelope": trust.computer_statement(k)})
        c.workspace_is(k["workspace"]["sign_key"], seal_sent=k["seal"][0]["created_ms"])
    tell_switch(c, relay)
    place = relay.call("GET", "/v1/reach/computer/place")
    ws, key = k["workspace"], (place.get("sign_key") or {}).get("public_key")
    if key != ws["sign_key"]:
        c.workspace_is(ws["sign_key"], sign_key=key, checked=False, seal=None, seal_ms=0)
        c.note("The workspace has another key now. Nothing runs until the two codes were compared again.")
        ws = c._read("keys.json")["workspace"]
    if not key or not place.get("seal"):
        return
    try:
        seal, ms = trust.workspace_seal(place["seal"], msgsig.b64url_decode_strict(key), ws["id"])
    except mc.Bad:
        return  # not signed by that key: the one from before stays, and the loop goes on
    if ms > ws.get("seal_ms", 0):
        c.workspace_is(key, seal=seal, seal_ms=ms)


def tell_switch(c: Computer, relay: Relay, timeout: float = 45) -> None:
    """The workspace's people see whether it is on here. Told once per change; nothing is decided by it."""
    ws, on = c._read("keys.json")["workspace"], c.is_on()
    if ws.get("switch_told") is on:
        return
    try:
        relay.call("PUT", "/v1/reach/computer/switch", {"on": on}, timeout)
    except Refused as e:
        if getattr(e, "status", None) == 404:  # a relay from before this: nothing else depends on it
            return
        raise
    c.workspace_is(ws["sign_key"], switch_told=on)


# ------------------------------------------------------------------ the two codes


def check(c: Computer, relay: Relay, ask: Callable[[str], str], say: Callable[[str], None]) -> None:
    """The person compares both codes with the person in the workspace, by phone and not over the relay."""
    keep_up(c, relay)
    k = c._read("keys.json")
    ws, device = k["workspace"], k["device"]
    ws_key, mine = msgsig.b64url_decode_strict(ws["sign_key"] or ""), trust.public(k)["key"]
    rnd, nm = mc.new_id("kr_"), os.urandom(32)

    def send(name: str, value: bytes) -> None:
        env = trust.answer(k, trust.step(device, ws["id"], rnd, name, value, c.clock()))
        relay.call("POST", "/v1/reach/computer/results", {"envelope": env})

    send("commit", mc.check_commit(rnd, mine, ws_key, nm))
    say(f"Waiting for {ws['name']}. There a person runs: orch network-reach check")
    until, nw = time.monotonic() + ROUND_S, None
    while nw is None:
        if time.monotonic() > until:
            raise Refused("The workspace did not answer within 10 minutes. Start again: orch-reach check")
        for it in relay.call("GET", "/v1/reach/computer/requests?wait=25")["items"]:
            nw = trust.nonce_of(it.get("envelope"), ws_key, rnd, ws["id"], device)
            if nw is not None:
                relay.call("POST", "/v1/reach/computer/ack", {"id": it["id"]})
                break
        else:
            time.sleep(1)  # something else waits there and is not this command's
    send("reveal", nm)
    a, b = trust.codes(rnd, ws_key, mine, nm, nw)
    typed = "".join(
        ask("Code A, which the workspace shows. Let the person there read it to you by phone: ").split()
    )
    if typed != a:
        c.note("The two codes were compared and did not match.")
        raise Refused("The code does not match. Nothing was changed. Start again: orch-reach check")
    if not c.workspace_is(ws["sign_key"], checked=True):
        raise Refused(
            "The workspace's key changed during the check. Nothing was changed. Start again: orch-reach check"
        )
    c.note(f"The two codes were compared with {ws['name']} and matched.")
    say(f"Code B: {b[:3]} {b[3:]}\nRead it to the person in the workspace. It counts for 10 minutes.")


# ------------------------------------------------------------------ the loop


def _busy(e: Exception) -> str:
    return " ".join(str(e).split())[:200]


class Service:
    def __init__(self, c: Computer, relay: Relay, say: Callable[[str], None] = print):
        self.c, self.relay, self.say = c, relay, say
        c.link = relay
        self.stop = threading.Event()
        self._work: dict[str, threading.Thread] = {}
        self._sending = threading.Lock()

    def send_answers(self) -> None:
        with self._sending:
            for rid, env in self.c.answers().items():
                try:
                    self.relay.call("POST", "/v1/reach/computer/results", {"envelope": env})
                except Removed:
                    raise
                except Refused as e:
                    # 409: the relay has an answer, or its day is over. Anything else: later, the same bytes
                    if getattr(e, "status", None) != 409:
                        continue
                self.c.sent(rid)

    def _one(self, env: object) -> None:
        self.c.take(env)
        try:
            self.send_answers()
        except (Refused, OSError):
            pass  # the loop sends it again

    def _start(self, item: dict) -> bool:
        """Takes one request. False: it stays at the relay (a step of the key check, or too much runs now)."""
        rid, env = str(item.get("id")), item.get("envelope")
        self._work = {r: t for r, t in self._work.items() if t.is_alive()}
        runs = trust.action_of(env)
        if runs is None or rid in self._work or (runs == "reach.run" and len(self._work) >= AT_ONCE):
            return False
        self.relay.call("POST", "/v1/reach/computer/ack", {"id": rid})
        t = threading.Thread(target=self._one, args=(env,), daemon=True)
        self._work[rid] = t
        t.start()
        return True

    def once(self, wait: int = 25) -> None:
        """One round: what is new in, what is done out, what is over away."""
        self.c.tidy()
        keep_up(self.c, self.relay)
        self.send_answers()
        items = self.relay.call("GET", f"/v1/reach/computer/requests?wait={wait}")["items"]
        taken = [self._take(it) for it in items]
        if items and not any(taken):
            self.stop.wait(2)

    def _take(self, item: dict) -> bool:
        try:
            return self._start(item)
        except Removed:
            raise
        except Refused:  # it ran out in between
            return False

    def run(self) -> None:
        pause = 1.0
        with statefile.locked(self.c.folder / ".service.lock", wait=1, error=Refused):
            self.c.begin()
            while not self.stop.is_set() and self.c.belongs():  # `leave` in another program ends this one
                try:
                    self.once()
                    pause = 1.0
                except Removed as e:
                    if self.c.belongs():
                        self.c.turn_off()
                        self.c.note(str(e))
                    raise
                except KeyError:  # its keys went while it used them
                    if self.c.belongs():
                        raise
                except (Refused, OSError, ValueError) as e:
                    self.say(f"The relay does not answer now ({_busy(e)}). Next try in {pause:.0f} s.")
                    end = time.monotonic() + pause
                    while time.monotonic() < end and not self.stop.wait(1):
                        self.c.tidy()  # what is over ends also without the relay
                    pause = min(60.0, pause * 2)
            for t in self._work.values():
                t.join(5)
