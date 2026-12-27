"""This Mac end to end (ORCH-4452, wave 1 of "Companion uses my Mac"; design note ORCH-4449).

The real relay and a real workspace (Pilatus, Personal with This Mac on). The Mac is the test Mac of
workspace-addons/personal/tests/mac_testmac.py: everything orch Companion does on the wire (P-256 keys, the native
sign-in with the person's password and authenticator code, signed calls, the live stream, sealed answers), in Python.

MAC1  a person signs in a Mac, ticks Pilatus and checks the keys with the two codes; a helper on a ticket asks the
      Mac for a screenshot and a file (one bigger than 64 KB, so it goes as a sealed file); both land on the ticket,
      marked from This Mac, and orch refuses to send them through the relay again. A made-up run asks nothing: only
      the run orch recorded for the ticket may (ORCH-5174).
"""

from __future__ import annotations

import base64
import hashlib
import http.client as httpc
import json
import secrets
import sys
import time
import urllib.parse
from pathlib import Path

from lib import check, http, scenario

REPO = Path(__file__).resolve().parent.parent
for p in (REPO / "workspace" / "src", REPO / "workspace-addons" / "personal" / "src", REPO / "workspace-addons" / "personal" / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

WS = "Pilatus"


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class RelayMac:
    """The test Mac on the real relay: sign-in, signed calls, the stream."""

    def __init__(self, e, person):
        from mac_testmac import TestMac

        self.e, self.person = e, person
        self.mac = TestMac()
        self.token = ""
        self.origin = e.rel.url.rstrip("/")

    def _sig(self, method: str, path: str, body: bytes) -> str:
        from orch_personal import maccrypto as mc

        t = str(int(time.time()))
        text = b"\x00".join([b"orch-mac-req", self.origin.encode(), method.encode(), path.encode(),
                             hashlib.sha256(body).hexdigest().encode(), t.encode()])
        return f"t={t},sig={_b64(mc.sign_raw(self.mac.sign, text))}"

    def call(self, method: str, path: str, body=None, raw: bytes | None = None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        h = {"X-Orch-Computer": self.mac.id, "Authorization": f"Bearer {self.token}",
             "X-Orch-Mac-Sig": self._sig(method, path, data)}
        if body is not None:
            h["Content-Type"] = "application/json"
        if raw is not None:
            h["Content-Type"] = "application/octet-stream"
        return http(method, self.origin + path, h, data if (body is not None or raw is not None) else None)

    def sign_in(self) -> None:
        from orch_personal import maccrypto as mc
        from scenarios_fanout import _totp

        verifier = secrets.token_urlsafe(32)
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        state = secrets.token_urlsafe(16)
        proof = mc.sign_raw(self.mac.sign, b"\x00".join([b"orch-mac-signin", self.origin.encode(), challenge.encode(),
                                                          state.encode()]))
        r = http("POST", self.origin + "/v1/computer/signin", None,
                 {"code_challenge": challenge, "code_challenge_method": "S256", "state": state,
                  "name": "Test MacBook", "sign_key": _b64(self.mac.pub), "proof": _b64(proof)})
        check(r.status == 201, f"the Mac's sign-in start: {r}")
        path = r.json()["url"][len(self.origin):]
        cred = json.loads(Path(self.person.cred).read_text())
        p = _form(self.origin + path + "/password", self.origin, {"name": cred["name"], "password": cred["password"]}, None)
        check(p.status == 303, f"the password page: {p}")
        cookie = next(c.split(";")[0] for c in p.headers.get("set-cookie-all", [p.headers.get("set-cookie", "")])
                      if c.startswith("orch_signin_f"))
        step = int(time.time() // 30)
        while step <= cred["used"]:
            time.sleep(1)
            step = int(time.time() // 30)
        code = _totp(bytes.fromhex(cred["secret"]), step)
        cred["used"] = step
        Path(self.person.cred).write_text(json.dumps(cred))
        c = _form(self.origin + path + "/code", self.origin, {"code": code}, cookie)
        check(c.status == 303, f"the code page: {c}")
        to = c.headers.get("location", "")
        check(to.startswith("orch-companion://signin/back?"), f"the sign-in goes back to the app: {to}")
        q = dict(urllib.parse.parse_qsl(to.split("?", 1)[1]))
        check(q.get("state") == state, "the state comes back")
        t = http("POST", self.origin + "/v1/computer/token", None, {"code": q["code"], "code_verifier": verifier})
        check(t.status == 200, f"the token: {t}")
        self.mac.id, self.token = t.json()["device"], t.json()["token"]
        r = self.call("PUT", "/v1/computer/seal-key", {"envelope": self.mac.seal_statement()})
        check(r.status in (200, 201), f"the Mac's seal key: {r}")

    def places(self) -> list[dict]:
        r = self.call("GET", "/v1/computer/places")
        check(r.status == 200, f"places: {r}")
        return r.json()["items"]

    def events(self, want: int = 1, timeout: float = 30) -> list[dict]:
        """`mac` events from the live stream until `want` came or `timeout` passed."""
        u = urllib.parse.urlsplit(self.origin)
        conn = httpc.HTTPConnection(u.hostname, u.port, timeout=timeout)
        path = "/v1/computer/live"
        conn.request("GET", path, headers={"X-Orch-Computer": self.mac.id, "Authorization": f"Bearer {self.token}",
                                           "X-Orch-Mac-Sig": self._sig("GET", path, b""), "Accept": "text/event-stream"})
        resp = conn.getresponse()
        check(resp.status == 200, f"the stream: {resp.status} {resp.read(200)!r}")
        got, ev, data = [], None, []
        end = time.monotonic() + timeout
        try:
            while time.monotonic() < end and len(got) < want:
                line = resp.fp.readline().decode().rstrip("\n")
                if line.startswith("event:"):
                    ev = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif line == "":
                    if ev == "mac" and data:
                        got.append(json.loads("".join(data)))
                    ev, data = None, []
        finally:
            conn.close()
        return got

    def take(self, ev: dict) -> tuple[dict, dict, bytes]:
        """Fetch the request's file (if any), open it, ack it."""
        blob = None
        if ev.get("blob_id"):
            r = self.call("GET", f"/v1/computer/blobs/{ev['blob_id']}")
            check(r.status == 200, f"the request's file: {r}")
            blob = r.body
        out = self.mac.open_request(ev["envelope"], blob, ws_pub=self.ws_pub)
        r = self.call("POST", "/v1/computer/ack", {"id": ev["id"]})
        check(r.status == 200, f"ack: {r}")
        return out

    def answer(self, outer: dict, obj: dict, file: bytes) -> str:
        status, res, f, reason = self.mac.run(outer, obj, file)
        m, blob = self.mac.result(outer, status, res, f, reason)
        if blob:
            r = self.call("POST", "/v1/computer/blobs", raw=blob)
            check(r.status == 201, f"the answer's sealed file: {r}")
            m["sealed"]["blob_id"] = r.json()["blob_id"]
        r = self.call("POST", "/v1/computer/results", {"envelope": self.mac.sign_result(m)})
        check(r.status == 201, f"the answer: {r}")
        return m["id"]


def _form(url: str, origin: str, fields: dict, cookie: str | None):
    """A browser form post that keeps every Set-Cookie header (urllib folds them)."""
    u = urllib.parse.urlsplit(url)
    conn = httpc.HTTPConnection(u.hostname, u.port, timeout=30)
    h = {"Origin": origin, "Content-Type": "application/x-www-form-urlencoded"}
    if cookie:
        h["Cookie"] = cookie
    conn.request("POST", u.path, body=urllib.parse.urlencode(fields), headers=h)
    r = conn.getresponse()
    body = r.read()

    class R:
        def __repr__(self):
            return f"<{self.status} {self.body[:120]!r}>"

    out = R()
    out.status, out.body = r.status, body
    out.headers = {k.lower(): v for k, v in r.getheaders()}
    out.headers["set-cookie-all"] = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
    conn.close()
    return out


@scenario("MAC1", local_only=True)
def mac1(e):
    from orch import msgsig
    from scenarios_fanout import WebPerson

    ws = e.ws(WS)
    ws_id, _tok = e.connect_relay(WS)
    rc, out, err = e.addon_add(ws, "personal")
    check(rc == 0, f"addon add personal: {(err or out)[-300:]}")
    person = WebPerson(e, f"Anna {secrets.token_hex(2)}", {ws_id: "owner"})
    r = e.rel.admin.call("PUT", f"/admin/api/workspaces/{ws_id}/mac", {"on": True})
    check(r.status == 200, f"the admin allows a person's Mac for {WS}: {r}")
    e.person(ws, "personal", "add", "mac")

    # the Mac signs in with the person's password and authenticator code and ticks Pilatus
    m = RelayMac(e, person)
    m.sign_in()
    place = next((p for p in m.places() if p["id"] == ws_id), None)
    check(place and place["sign_key"] and place["seal"], f"Pilatus is offered to the Mac with its keys: {place}")
    m.ws_pub = msgsig.b64url_decode_strict(place["sign_key"]["public_key"])

    # the key check: commit (Mac), nonce (workspace), reveal (Mac), code A on the Mac, code B in the workspace
    env = m.mac.commit(ws_id, m.ws_pub)
    rid = json.loads(msgsig.b64url_decode_strict(env["signed"]))["round"]
    r = m.call("POST", "/v1/computer/results", {"envelope": env})
    check(r.status == 201, f"the commit: {r}")
    e.person(ws, "personal", "mac", "status")  # the workspace answers the commit with its nonce
    ev = m.events(1)
    check(ev and ev[0]["action"] == "mac.check", f"the workspace's nonce comes on the stream: {ev}")
    _o, obj, _f = m.take(ev[0])
    nw = msgsig.b64url_decode_strict(obj["args"]["nw"])
    r = m.call("POST", "/v1/computer/results", {"envelope": m.mac.reveal(rid)})
    check(r.status == 201, f"the reveal: {r}")
    st = json.loads(e.person(ws, "personal", "mac", "status", "--json")[1])
    code_a, code_b = m.mac.codes(rid, nw)
    check((st.get("code") or {}).get("code_a") == code_a, f"the workspace shows the Mac's code A: {st}")
    m.mac.accept_ws(rid)
    e.person(ws, "personal", "mac", "check", code_b)
    m.mac.take_ws_seal(ws_id, place["seal"])
    r = m.call("PUT", "/v1/computer/workspaces", {"items": [ws_id]})
    check(r.status == 200, f"the Mac ticks Pilatus: {r}")

    # a run id of the caller's own making, on a ticket nobody works on: refused, the Mac is not asked (the first
    # request on its stream below is the real one)
    tid = e.orchj(ws, "ticket", "new", "Look at the offer on my Mac", by="agent:e2e")["id"]
    rc, out, err = e.sh(["orch", "personal", "mac", "screenshot", "--wait", "0", "--json"], cwd=ws,
                        env={"ORCH_TICKET": tid, "ORCH_RUN": "r_e2emac01", "ORCH_AGENT": "claude"})
    check(rc != 0 and "not the ticket this helper works on" in out + err, f"a made-up run asks the Mac: {(err or out)[-300:]}")

    # a helper on a ticket (this process claims it, as a session does) asks for a screenshot and a file
    run = e.orchj(ws, "run", "claim", tid, "--agent", "claude", by="agent:e2e")["run"]
    try:
        _ask_twice(e, ws, m, tid, run)
    finally:  # the next scenario finds nobody on a ticket of this workspace
        e.orch(ws, "run", "release", tid, "--run", run, ok=False)


def _ask_twice(e, ws, m, tid: str, run: str) -> None:
    helper = {"ORCH_TICKET": tid, "ORCH_RUN": run, "ORCH_AGENT": "claude"}
    big = b"%PDF-1.7\n" + secrets.token_bytes(90 * 1024)
    m.mac.folders["f_clients"]["files"]["offer.pdf"] = big
    got = {}
    for name, args in (("shot", ["screenshot"]), ("file", ["files", "get", "f_clients", "offer.pdf"])):
        rc, out, err = e.sh(["orch", "personal", "mac", *args, "--wait", "0", "--json"], cwd=ws, env=helper)
        check(rc == 0, f"the helper asks the Mac ({name}): {(err or out)[-300:]}")
        req = json.loads(out)
        ev = m.events(1)
        check(ev and ev[0]["id"] == req["id"], f"the request comes on the Mac's stream: {ev}")
        outer, obj, f = m.take(ev[0])
        check(obj["ticket"]["id"] == tid and obj["run"] == run, f"ticket and run from the helper's run: {obj}")
        m.answer(outer, obj, f)
        rc, out, err = e.sh(["orch", "personal", "mac", "results", req["id"], "--json"], cwd=ws, env=helper)
        res = json.loads(out)
        check(res.get("state") == "done" and (res.get("result") or {}).get("file"), f"the answer on the ticket: {res}")
        got[name] = ws / ".orch" / "tickets" / tid / "artifacts" / res["result"]["file"]
    from mac_testmac import PNG

    check(got["shot"].read_bytes() == PNG, "the screenshot on the ticket is the Mac's picture")
    check(got["file"].read_bytes() == big, "the file on the ticket is the Mac's file")
    # what came from the Mac stays on the workspace: a relay upload of it is refused
    probe = ("import sys; from pathlib import Path; from orch import relay\n"
             "try:\n relay.scan_blob(Path(sys.argv[2]).read_bytes(), root=Path(sys.argv[1])); print('sent')\n"
             "except Exception as x: print('kept' if 'your Mac' in str(x) else 'other: ' + str(x))")
    from lib import tool_python

    for f in got.values():
        rc, out, err = e.sh([tool_python(e.bin), "-c", probe, str(ws), str(f)])
        check(out.strip() == "kept", f"{f.name} would go through the relay: {(out + err)[-200:]}")
