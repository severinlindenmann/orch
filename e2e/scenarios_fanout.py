"""Relay fan-out end to end (ORCH-2835, relay standardization S9; message-standard.md §12, owner decisions D1-D5).

The workspace sends each item once (`to: person`); the relay stores it once and every view reads the same item and
every later state of it:

  phone       a stand-in over the device API (`/v1/feed`, `/v1/feed/messages`) with its own Ed25519 key
  browser     the relay browser app `/app` in Playwright (real clicks, its own WebCrypto key; relay_app_fanout.cjs)
  subscriber  a webhook subscriber in the new format (`format: 2`, pulled from `/v1/sub/<token>/events`)
  dashboard   the owning workspace's dashboard (`orch dashboard serve`, its JSON API as the page reads it)
  workspaces  the other workspaces of the chat (their relay inbox)

Personal (P) of the W2W net (scenarios_w2w.Net) owns the items; Management (M) is the other workspace. Nobody
passes a message on by hand: a workspace step is `orch automation run --once` (n.tick), "offline" is a workspace
that does not run that pass.

MSG-I  one item from a workspace to person shows on the phone, in the browser, at the subscriber and on the dashboard
MSG-J  accept a command in the browser -> accepted everywhere; the owner confirms ("· sent" goes)
MSG-K  the owner is offline when the phone answers: settled and fanned out at once, re-checked on reconnect; and an
       override (the person said No in the workspace meanwhile -> the owner refuses with a higher rev)
MSG-L  no legacy after the cut-over (S10, ORCH-2836): runs only once the relay says `v2_only`
MSG-M  a message to another workspace shows Delivered, Read and Answered (linking the reply) on the sender's side,
       and the same for the reply on the other side (ORCH-3017)
MSG-N  a workspace takes another workspace's orch.msg/2 with its envelope: a command and its state back, and the
       fan-out copies of a group chat's item (the owner's states and the relay's own) (ORCH-2872)
MSG-O  Accept tapped on a review round from a device: the ticket leaves Review, the owner says answered (ORCH-5607)
MSG-GROUP  a group of three workspaces: a member's text, file and answer reach the other member and the owner
       (ORCH-6736)
MSG-GROUP-WEB  the same group in the web app: it shows there with its file, and what is written there reaches both
       other workspaces (ORCH-6736)"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import secrets
import subprocess
import threading
import time
import uuid
from pathlib import Path

import lib
from lib import Skip, add_phone, check, http, scenario, wait_for

HERE = Path(__file__).parent


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _mid() -> str:
    return "m_" + secrets.token_hex(8)


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


# ---- the phone stand-in ----------------------------------------------------------------------------------------


class Device:
    """A device paired over the admin invitation, with its own key (§12.5), as the phone app does it."""

    def __init__(self, e, ws_ids: list[str], name: str, kind: str = "phone", **who):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        self.e = e
        r = add_phone(e.rel.admin, name, ws_ids, kind, **who)
        check(r.status == 201, f"add device {name}: {r}")
        self.person = r.person
        code = r.json()["link"].split("code=")[1]
        self.sk = Ed25519PrivateKey.generate()
        raw = self.sk.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self.key_id = hashlib.sha256(b"ed25519" + raw).hexdigest()[:16]
        p = http("POST", e.rel.url + "/v1/phone/pair", None, {"code": code, "name": name, "public_key": _b64(raw)})
        check(p.status == 201, f"pair {name}: {p}")
        j = p.json()
        self.id, self.token, self.name = j["phone_id"], j["token"], name
        e.cleanup.append(lambda i=self.id: e.rel.admin.call("DELETE", f"/admin/api/phones/{i}"))
        self.after: str | None = None
        self.items: list[dict] = []

    def call(self, method: str, path: str, body=None):
        h = {"X-Orch-Phone": self.id, "Authorization": f"Bearer {self.token}"}
        return http(method, self.e.rel.url + path, h, body)

    def feed(self) -> list[dict]:
        """Everything in this device's feed so far, oldest first (keeps its place between calls)."""
        while True:
            r = self.call("GET", "/v1/feed?limit=200" + (f"&after={self.after}" if self.after else ""))
            check(r.status == 200, f"{self.name}'s feed: {r}")
            j = r.json()
            self.items += [x["message"] for x in j["items"]]
            if j.get("next"):
                self.after = str(j["next"])
            if not j.get("more"):
                return self.items

    def write(self, m: dict):
        """A signed device write (msgsig envelope, purpose `msg`: the signed bytes are the message itself)."""
        data = json.dumps(m, separators=(",", ":"), ensure_ascii=False).encode()
        sig = self.sk.sign(b"orch-sig-v1\x00msg\x00" + data)
        env = {"sig_v": 1, "key_id": self.key_id, "signed": _b64(data), "sig": _b64(sig)}
        return self.call("POST", "/v1/feed/messages", {**m, "envelope": env})

    def text(self, to: str, words: str, clock: int = 0):
        """A chat text the way the iPhone app sends it (MessageSigner.swift): its own envelope with the phone's time
        in it. `clock`: how many seconds the phone's clock is off. Gives (the relay's answer, the message's id)."""
        body = {"client_id": str(uuid.uuid4()), "text": words}
        m = {"v": 1, "id": _mid(), "from": self.id, "to": to, "type": "text", "created_ms": int((time.time() + clock) * 1000),
             "origin": "person", "body": body}
        data = json.dumps(m, separators=(",", ":"), ensure_ascii=False).encode()
        env = {"sig_v": 1, "key_id": self.key_id, "signed": _b64(data), "sig": _b64(self.sk.sign(b"orch-sig-v1\x00msg\x00" + data))}
        return self.call("POST", "/v1/phone/send", {"to": to, **body, "envelope": env}), m["id"]

    def delivered(self, mid: str) -> bool:
        """The phone shows Delivered under its own text `mid`."""
        j = self.call("GET", "/v1/phone/messages?limit=100").json()
        return any(x["message"]["id"] == mid and x.get("delivered_at") for x in j["items"])

    def answer(self, item: dict, option: str, label: str, to: str):
        m = {"schema": "orch.msg/2", "id": _mid(), "from": self.id, "to": to, "chat": item.get("chat"),
             "created_at": _now(), "kind": "message", "subtype": "answer", "reply_to": item["id"], "summary": label,
             "answer": {"option": option, "label": label, "client_id": str(uuid.uuid4())}}
        return self.write({k: v for k, v in m.items() if v is not None})


def accept_device(e, ws: str, dev_id: str) -> None:
    """The person of `ws` accepts the device once by its fingerprint (§12.5), as for phones today."""
    e.orch(ws, "relay", "refresh")
    items = e.orchj(ws, "relay", "contacts", "list").get("items", [])
    c = next((x for x in items if x.get("id") == dev_id), None)
    check(c is not None and c.get("fingerprint"), f"{ws} does not list the device {dev_id} with a fingerprint: {items}")
    if c.get("state") != "accepted":
        e.person_at_terminal(ws, "relay", "contacts", "accept", dev_id, "--fingerprint", c["fingerprint"])


def device(e, ws: str, ws_id: str, name: str, **who) -> Device:
    """A phone of `ws` with its own key, accepted there: what the phone app is since the cut-over (ORCH-2836)."""
    d = Device(e, [ws_id], name, **who)  # who: the right, or a person made before
    accept_device(e, ws, d.id)
    return d


def feed_texts(dev: Device) -> list[dict]:
    """The messages in a device's feed as the person reads them: summary, then details (§4.1)."""
    out = []
    for m in dev.feed():
        if m.get("kind") != "message":
            continue
        t = m.get("ticket")
        out.append({"id": m["id"], "from": m.get("from"), "ticket": t.get("id") if isinstance(t, dict) else t,
                    "text": m.get("summary", "") + ("\n\n" + m["details"] if m.get("details") else ""),
                    "update": ((m.get("body") or {}).get("update") or {}).get("kind")})
    return out


def states(items: list[dict], of: str) -> list[dict]:
    """The `state` `item` events of one item, in store order."""
    return [m for m in items if m.get("kind") == "state" and m.get("subtype") == "item" and (m.get("state") or {}).get("of") == of]


def fold(items: list[dict], of: str) -> dict:
    """What a view shows for an item (§12.4): highest rev; at the same rev the owner's after the relay's."""
    got = sorted(states(items, of), key=lambda m: (m["state"].get("rev", 0), 0 if m.get("relay") else 1))
    if not got:
        return {}
    last = got[-1]
    return {"value": last["state"].get("value"), "where": last["state"].get("where"), "rev": last["state"].get("rev"),
            "relay": bool(last.get("relay"))}


# ---- the subscriber -------------------------------------------------------------------------------------------


class Subscriber:
    """A webhook subscriber in the new format (§12.7), pulled like a bot does."""

    def __init__(self, e, ws_ids: list[str], name: str):
        self.e = e
        r = e.rel.admin.call("POST", "/admin/api/subscribers", {"name": name, "workspaces": ws_ids, "format": 2})
        check(r.status == 201, f"create subscriber {name}: {r}")
        j = r.json()
        self.sid, self.url = j["subscriber"]["id"], e.rel.url + f"/v1/sub/{j['token']}"
        e.cleanup.append(lambda: e.rel.admin.call("DELETE", f"/admin/api/subscribers/{self.sid}"))

    def events(self) -> list[dict]:
        out, after = [], None
        while True:
            r = http("GET", self.url + "/events" + (f"?after={after}" if after else ""))
            check(r.status == 200, f"subscriber events: {r}")
            j = r.json()
            out += j["items"]
            if not j["items"] or not j.get("next") or j["next"] == after:
                return out
            after = j["next"]

    def messages(self) -> list[dict]:
        return [ev["message"] for ev in self.events() if isinstance(ev.get("message"), dict)]


# ---- the dashboard ---------------------------------------------------------------------------------------------


class Dashboard:
    """The owning workspace's dashboard (`orch dashboard serve`), signed in like a browser with its link."""

    def __init__(self, e, ws: str, done: list):
        from scenarios_addons import _dashboard

        rc, out, err = e.addon_add(ws, "dashboard")
        check(rc == 0, f"{ws}: addon add dashboard: {(err or out)[-200:]}")
        self._cm = _dashboard(e, e.ws(ws))
        self.base, self._get = self._cm.__enter__()
        done.append(lambda: self._cm.__exit__(None, None, None))

    def ticket(self, tid: str) -> dict:
        st, v = self._get(f"/api/ticket/{tid}")
        check(st == 200, f"dashboard /api/ticket/{tid}: {st} {str(v)[:200]}")
        return v

    def question(self, tid: str, qid: str) -> dict:
        v = self.ticket(tid)
        t = v.get("ticket", v)
        return next((q for q in t.get("questions") or [] if q.get("id") == qid), {})


# ---- the browser app -------------------------------------------------------------------------------------------


def _totp(secret: bytes, step: int) -> str:
    """RFC 6238 (SHA-1, 6 digits, 30 s): the code an authenticator app shows for `step`."""
    import hmac

    h = hmac.new(secret, step.to_bytes(8, "big"), "sha1").digest()
    o = h[-1] & 15
    return f"{(int.from_bytes(h[o:o + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


class WebPerson:
    """A person the admin adds and who sets up a password and an authenticator through the relay's setup API, as
    relay/tests/browser-page/signin.mjs does (ORCH-4140). `cred` is the file the browser half signs in with."""

    PASSWORD = "correct horse battery staple"

    def __init__(self, e, name: str, rights: dict):
        self.e, self.name = e, name
        r = e.rel.admin.call("POST", "/admin/api/people", {"name": name, "workspaces": rights})
        check(r.status == 201, f"the admin adds {name}: {r}")
        self.id = r.json()["id"]
        e.cleanup.append(lambda i=self.id: e.rel.admin.call("DELETE", f"/admin/api/people/{i}"))
        token = r.json()["setup_url"].split("#", 1)[1]
        h = {"Origin": e.rel.url}
        st = http("POST", e.rel.url + "/signin/setup/start", h, {"token": token})
        check(st.status == 200, f"{name}'s setup start: {st}")
        key = st.json()["key"].replace(" ", "").upper()
        secret = base64.b32decode(key + "=" * (-len(key) % 8))
        step = int(time.time() // 30) - 1
        fin = http("POST", e.rel.url + "/signin/setup/finish", h,
                   {"token": token, "password": self.PASSWORD, "code": _totp(secret, step)})
        check(fin.status == 200, f"{name}'s setup finish: {fin}")
        self.cred = e.tmp / f"web-person-{secrets.token_hex(4)}.json"
        self.cred.write_text(json.dumps({"name": name, "password": self.PASSWORD, "secret": secret.hex(), "used": step,
                                         "recovery": list(fin.json().get("recovery_codes") or [])}))
        self.cred.chmod(0o600)

    def browser_id(self) -> str:
        """The web device the person signed in with (the admin's People page)."""
        r = self.e.rel.admin.call("GET", f"/admin/api/people/{self.id}")
        got = (r.json() or {}).get("browsers") or [] if r.status == 200 else []
        check(got and got[0].get("id"), f"{self.name} has no browser on People: {r}")
        return got[0]["id"]


class Browser:
    """One Playwright browser on the relay app (relay_app_fanout.cjs). It prints one JSON line per step; the
    scenario waits for a step and drops a file into its control folder to let it go on. Skip without a browser.
    `link` is the relay's public address and `cred` the WebPerson file it signs in with (ORCH-4140)."""

    def __init__(self, e, done: list, mode: str, link: str, cred: Path, *args: str):
        from scenarios_look import _real_home, find_node, find_pw_dir

        pw, node = find_pw_dir(), find_node(e.path)
        if not pw or not node:
            raise Skip("node + playwright not available (set PW_DIR to a node_modules folder)")
        real = _real_home()
        cache = next((str(c) for c in (real / "Library/Caches/ms-playwright", real / ".cache/ms-playwright") if c.is_dir()), "")
        self.ctl = e.tmp / f"browser-{secrets.token_hex(4)}"
        self.ctl.mkdir()
        shots = os.environ.get("E2E_SHOTS", "")
        env = {**e.env, "PW_DIR": pw, **({"PLAYWRIGHT_BROWSERS_PATH": cache} if cache else {})}
        self.p = subprocess.Popen([node, str(HERE / "relay_app_fanout.cjs"), mode, link, str(cred), str(self.ctl), shots, *args],
                                  env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        e.pids.append(self.p.pid)
        done.append(self.stop)
        self.lines: list[dict] = []
        self.err: list[str] = []
        self._lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=lambda: self.err.extend(self.p.stderr), daemon=True).start()

    def _read(self):
        for ln in self.p.stdout:
            try:
                j = json.loads(ln)
            except ValueError:
                continue
            with self._lock:
                self.lines.append(j)

    def step(self, name: str, timeout: float = 90) -> dict:
        """Wait for the browser to report `name` (or to fail)."""
        end = time.time() + timeout
        while time.time() < end:
            with self._lock:
                got = next((x for x in self.lines if x.get("step") == name), None)
                bad = next((x for x in self.lines if x.get("fail")), None)
            if got:
                return got
            if bad:
                raise lib.Fail(f"browser: {bad['fail']}")
            if self.p.poll() is not None and not got:
                time.sleep(0.3)
                with self._lock:
                    got = next((x for x in self.lines if x.get("step") == name), None)
                if got:
                    return got
                raise lib.Fail(f"browser ended (exit {self.p.returncode}) before {name}: {''.join(self.err)[-500:]}")
            time.sleep(0.2)
        raise lib.Fail(f"browser: no {name!r} within {timeout} s; last steps {[x.get('step') for x in self.lines][-4:]}")

    def go(self, name: str) -> None:
        (self.ctl / name).write_text("go")

    def stop(self) -> None:
        if self.p.poll() is None:
            lib.kill_group(self.p)


def net_read(p: Path) -> dict:
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def fan_scenario(sid: str):
    """A scenario of this file: the fan-out switched on for it alone, everything it started ended after it."""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def run(e):
            f = Fan(e, sid)
            try:
                return fn(e, f)
            finally:
                f.close()

        return scenario(sid, local_only=True)(run)

    return deco


# ---- the net ---------------------------------------------------------------------------------------------------


class Fan:
    """P of the W2W net with the relay's §12 views around it (one per scenario)."""

    def __init__(self, e, tag: str):
        from scenarios_w2w import F, M, P, net

        self.e, self.n = e, net(e)
        self.P, self.M, self.F = P, M, F
        self.ids = self.n.ids
        self.tag = tag
        self.done: list = []  # this scenario's own processes, ended when it ends (close)
        # since the cut-over (ORCH-2836) the relay always serves §12: there is no switch to turn on
        self._refresh()
        serves = net_read(e.ws(P) / ".orch/run/relay/serves.json")
        if "fanout" not in (serves.get("serves") or []):
            self.close()
            check(False, "the workspace did not read the relay's fan-out capability")

    def _refresh(self) -> None:
        for ws in (self.P, self.M, self.F):
            self.e.orch(ws, "relay", "refresh")

    def close(self) -> None:
        for fn in reversed(self.done):
            with contextlib.suppress(Exception):
                fn()
        self.done.clear()

    def phone(self, name: str) -> Device:
        """A phone of P for this scenario alone: a later one (MSG-F) checks what P says with no phone paired."""
        d = Device(self.e, [self.ids[self.P]], f"{self.tag} {name}")

        def unpair():
            self.e.rel.admin.call("DELETE", f"/admin/api/phones/{d.id}")
            self.e.orch(self.P, "relay", "refresh")

        self.done.append(unpair)
        self.accept_device(d.id)
        return d

    def accept_device(self, dev_id: str) -> None:
        accept_device(self.e, self.P, dev_id)

    def subscriber(self) -> Subscriber:
        return Subscriber(self.e, [self.ids[self.P]], f"{self.tag} bot")

    def web_person(self, name: str) -> WebPerson:
        """ORCH-4140: a browser no longer gets an invitation link. A person with a relay account (password and
        authenticator code) and a right on P signs in at /app, where the admin turned the Web app on for P."""
        p = WebPerson(self.e, f"{self.tag} {name} {secrets.token_hex(2)}", {self.ids[self.P]: "owner"})
        r = self.e.rel.admin.call("PUT", f"/admin/api/workspaces/{self.ids[self.P]}/web-app", {"on": True})
        check(r.status == 200, f"the admin turns the Web app on for {self.P}: {r}")
        return p

    def ticket(self, title: str) -> str:
        return self.e.orchj(self.P, "ticket", "new", title, by="agent:e2e")["id"]

    def ask(self, tid: str, text: str, *options: str) -> dict:
        """The helper asks on the ticket; the workspace sends the question once, to `person` (§12.8)."""
        args = [x for o in options for x in ("--option", o)]
        q = self.e.orchj(self.P, "ask", tid, text, *args, "--recommend", options[0], by="agent:e2e")
        return q

    def asked(self, dev: Device, tid: str, qid: str) -> dict:
        """The request item of (ticket, question) in a device's feed."""
        got = []

        def find():
            nonlocal got
            got = [m for m in dev.feed() if m.get("kind") == "request" and ((m.get("ticket") or {}).get("id") == tid
                   or m.get("ticket") == tid) and (m.get("request") or {}).get("question_id") == qid]
            return bool(got)

        check(wait_for(find, 20, 0.5), f"the question {tid}/{qid} is not in {dev.name}'s feed: "
                                       f"{[(m.get('kind'), m.get('subtype'), m.get('to'), m.get('summary')) for m in dev.items][-6:]}")
        return got[-1]

    def inbox(self, ws: str) -> list[dict]:
        r = self.e.rapi(ws, "GET", "/v1/inbox")
        check(r.status == 200, f"{ws}'s inbox: {r}")
        j = r.json()
        return [x.get("message", x) for x in (j.get("items", j) if isinstance(j, dict) else j)]

    def diag(self) -> str:
        """What a failed owner step needs to be understood: P's relay item state, its last inbox notes, the log."""
        e, P = self.e, self.P
        run = e.ws(P) / ".orch/run/relay"
        out = {"inbox before the pass": getattr(self, "pre_inbox", None)}
        out |= {p.name: p.read_text()[-600:] for p in sorted(run.glob("*.json")) if p.name in ("item-state.json", "serves.json")}
        cj = net_read(run / "commands.json")  # the command records and a send back-off (quiet_until)
        out["commands.json"] = {"quiet_until": cj.get("quiet_until"), "runs": list((cj.get("runs") or {}).values())[-3:]}
        for args in (("relay", "inbox"), ("relay", "status"), ("relay", "contacts", "refused")):
            _, o, err = e.orch(P, *args, ok=False)
            out[" ".join(args)] = (o + err)[-900:]
        notes = []
        for p in sorted((e.ws(P) / ".orch/diag").glob("*.jsonl")):
            for ln in p.read_text(errors="replace").splitlines():
                if '"relay.' in ln and ('state_applied' in ln or 'send_failed' in ln or 'not_used' in ln or 'failure' in ln):
                    with contextlib.suppress(ValueError):
                        j = json.loads(ln)
                        notes.append([j.get("ev"), j.get("kv")])
        out["relay notes"] = notes[-20:]
        logs = sorted((e.ws(P) / ".orch").rglob("*.log")) + sorted((e.ws(P) / ".orch").rglob("*.jsonl"))
        for p in logs[-4:]:
            out[str(p.relative_to(e.ws(P)))] = p.read_text(errors="replace")[-700:]
        text = json.dumps(out, indent=1)
        if os.environ.get("E2E_SHOTS"):
            (Path(os.environ["E2E_SHOTS"]) / f"diag-{self.tag}.json").write_text(text)
        return text[:12000]

    def question(self, tid: str, qid: str) -> dict:
        t = self.n.ticket(self.P, tid)
        return next(q for q in t["questions"] if q["id"] == qid)


# ---- MSG-I -----------------------------------------------------------------------------------------------------


@fan_scenario("MSG-I")
def msg_i(e, f: Fan):
    """I. One item from a workspace to person: the helper asks on a ticket; the workspace sends it once, to `person`.
    The phone's feed, the browser app (signed in with a relay account, ORCH-4140; the ticket opened by a click), the subscriber
    and the dashboard show the same item; it went out once (one id, no copy per device)."""
    ph = f.phone("phone")
    sub = f.subscriber()
    dash = Dashboard(e, f.P, f.done)
    person = f.web_person("browser")
    title = "I1 order seed trays"
    b = Browser(e, f.done, "see", e.rel.url, person.cred, title, "which tray size", "Large trays")
    b.step("signed_in", 120)  # a device sees what was stored since it paired (§12.2)
    tid = f.ticket(title)
    text = "I1: which tray size should I order?"
    q = f.ask(tid, text, "Large trays", "Small trays")
    item = f.asked(ph, tid, q["id"])
    check(item["to"] == "person" and item["from"] == f.ids[f.P] and not item.get("relay"),
          f"the item did not go once to person from P: {({k: item.get(k) for k in ('to', 'from', 'relay')})}")
    check([o.get("label") for o in item["request"]["options"]][:2] == ["Large trays", "Small trays"], f"options: {item['request']}")
    # the same item (one id) reaches every view: the phone above, the subscriber, the dashboard, the browser
    check(wait_for(lambda: any(m.get("id") == item["id"] for m in sub.messages()), 15, 0.5),
          f"the subscriber did not get the item: {[m.get('id') for m in sub.messages()][-5:]}")
    ev = next(m for m in sub.messages() if m["id"] == item["id"])
    check(ev["kind"] == "request" and ev["to"] == "person" and "request" not in ev and "details" not in ev,
          f"the subscriber's event is not the reduced item (§12.7): {ev}")
    dq = dash.question(tid, q["id"])
    check(dq.get("text", "").startswith("I1: which tray size") and dq.get("answer") is None, f"dashboard question: {dq}")
    b.go("look")
    seen = b.step("seen", 120)
    check(seen.get("item") == item["id"], f"the browser shows another item than the phone: {seen} vs {item['id']}")
    b.step("done", 60)
    b.stop()
    # once: one stored item for this question, no copy per device
    same = [m for m in ph.feed() if m.get("kind") == "request" and (m.get("request") or {}).get("question_id") == q["id"]
            and ((m.get("ticket") or {}).get("id") == tid or m.get("ticket") == tid)]
    check(len(same) == 1, f"the question reached the phone {len(same)} times: {[m['id'] for m in same]}")
    return f"one item to person ({item['id']}): phone feed, browser app (clicked open), subscriber (reduced), dashboard"


# ---- MSG-J -----------------------------------------------------------------------------------------------------


def _command(dev: Device, to: str, chat: str, title: str, task: str) -> dict:
    """A v2 command as the phone sends it (message-standard.md §5.3: the hash binds the Allow)."""
    cmd = {"target": to, "title": title, "task": task, "limits": {"money": False}}
    canon = json.dumps({"subtype": "start_ticket", "target": to, "chat": chat, **{k: cmd[k] for k in ("title", "task", "limits")}},
                       sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    cmd["params_sha256"] = hashlib.sha256(canon.encode()).hexdigest()
    return {"schema": "orch.msg/2", "id": _mid(), "from": dev.id, "to": to, "chat": chat, "created_at": _now(),
            "kind": "command", "subtype": "start_ticket", "summary": f"Start: {title}"[:200], "command": cmd}


@fan_scenario("MSG-J")
def msg_j(e, f: Fan):
    """J. In Personal's group chat with Management, the person's phone asks Personal to start a ticket (a signed
    command). The browser app shows the card; the person clicks Allow once there (signed by the browser's own
    WebCrypto key). The relay settles it at once: Allowed on the phone's feed, in Management's inbox (the other
    workspace of the chat) and in the browser "· sent". The browser is new: nobody accepted its key
    at Personal (ORCH-2949). Personal's next pass learns its key from the pairing and checks the browser's
    signature, confirms with a higher rev and runs the command: the label goes in every view, the subscriber gets
    the owner's state and the dashboard shows the ticket.
    (The command comes from a device: a workspace sends delegate and start as v1; a workspace's own orch.msg/2
    to another workspace is MSG-N, ORCH-2872. Personal registers the group chat with a raw call, as the
    one send path does not PUT /v1/chats yet, #3813 "Not in this PR".)"""
    from scenarios_w2w import M, P

    ph = f.phone("phone")
    sub = f.subscriber()
    dash = Dashboard(e, P, f.done)
    person = f.web_person("browser")
    host = f.ticket("J0 plant care with Management")
    chat = "c_" + hashlib.sha256(f"{f.ids[P]}/{host}".encode()).hexdigest()[:16]
    r = e.rapi(P, "PUT", f"/v1/chats/{chat}", {"ticket": host, "members": [f.ids[P], f.ids[M]]})
    check(r.status == 200, f"Personal registers its group chat with Management: {r}")
    title = "J1 repot the fern"
    cmd = _command(ph, f.ids[P], chat, title, "Repot the big fern into the blue pot.")
    b = Browser(e, f.done, "allow", e.rel.url, person.cred, title, cmd["id"])
    b.step("signed_in", 120)
    bid = person.browser_id()
    # a NEW browser: nobody accepts it by hand and Personal has not refreshed since it paired. Its signed Allow
    # must count with the key from the admin's pairing (ORCH-2949: it was thrown away as unknown_key)
    check(not any(x.get("id") == bid and x.get("state") == "accepted"
                  for x in e.orchj(P, "relay", "contacts", "list").get("items", [])),
          f"the browser {bid} must be new to Personal")
    r = ph.write(cmd)
    check(r.status == 201, f"the phone's command: {r}")
    b.go("click")
    clicked = b.step("clicked", 90)
    check(clicked.get("label") == "Allowed from this browser · sent", f"browser after the click: {clicked}")

    # settled at once, before Personal ran a pass: phone, Management (the other workspace of the chat)
    def relay_allowed(items):
        st = fold(items, cmd["id"])
        return st.get("value") == "allowed" and st.get("where") == "browser" and st.get("relay")

    check(wait_for(lambda: relay_allowed(ph.feed()), 15, 0.5), f"phone: {states(ph.items, cmd['id'])}")
    check(wait_for(lambda: relay_allowed(f.inbox(M)), 15, 0.5), f"Management's inbox: {states(f.inbox(M), cmd['id'])}")
    dec = next((m for m in f.inbox(P) if m.get("subtype") == "decision" and m.get("reply_to") == cmd["id"]), None)
    check(dec and dec["from"] == bid and (dec.get("envelope") or {}).get("sig") and dec["decision"]["choice"] == "allow_once",
          f"Personal did not get the browser's signed decision: {dec}")
    early = relay_allowed(sub.messages())  # §12.7: a device's command is not an item a workspace sent to person

    # Personal's pass: the owner checks the browser's signature and confirms with a higher rev; the command runs
    f.pre_inbox = [{k: m.get(k) for k in ("id", "schema", "kind", "subtype", "type", "from", "to", "reply_to", "relay")}
                   for m in f.inbox(P)]
    f.n.tick(P)
    f.n.tick(P)

    def confirmed(items):
        st = fold(items, cmd["id"])
        return st.get("value") in ("allowed", "started", "finished") and not st.get("relay") and st.get("rev", 0) >= 2

    if not wait_for(lambda: confirmed(ph.feed()), 30, 1):
        print(f"MSG-J diagnosis (Personal): {f.diag()}", flush=True)  # the result line is cut at 300 characters
    check(confirmed(ph.items),
          f"phone after the owner's check: {[(m['state'].get('value'), m['state'].get('rev'), bool(m.get('relay'))) for m in states(ph.items, cmd['id'])]}")
    check(wait_for(lambda: confirmed(f.inbox(M)), 15, 0.5), f"Management after the owner's check: {states(f.inbox(M), cmd['id'])}")
    check(wait_for(lambda: confirmed(sub.messages()), 15, 0.5),
          f"subscriber after the owner's check: {[m for m in sub.messages() if (m.get('state') or {}).get('of') == cmd['id']]}")
    b.go("confirm")
    done = b.step("confirmed", 90)
    check("· sent" not in done.get("label", "") and done.get("label", "").startswith(("Allowed", "Started", "Finished")),
          f"browser after the owner's check: {done}")
    b.step("done", 60)
    b.stop()
    made = [t for t in f.n.tickets(P) if ((t.get("ext") or {}).get("relay") or {}).get("message") == cmd["id"]]
    check(len(made) == 1, f"the allowed command did not become one ticket at Personal: {[t['title'] for t in f.n.tickets(P)][-4:]}")
    dv = dash.ticket(made[0]["id"])
    check(title in json.dumps(dv), f"the dashboard does not show the started ticket: {str(dv)[:300]}")
    bc = next((x for x in e.orchj(P, "relay", "contacts", "list").get("items", []) if x.get("id") == bid), {})
    check(bc.get("state") == "accepted" and bc.get("accepted_by") == "relay-pairing",
          f"the new browser is not trusted from its first message at Personal: {bc}")
    return (f"Allow once in a new browser: relay-settled on phone, Management, browser; owner confirmed (rev "
            f"{fold(ph.items, cmd['id'])['rev']}), label gone; subscriber {'at once and ' if early else ''}after the owner; ticket on the dashboard")


# ---- MSG-K -----------------------------------------------------------------------------------------------------


@fan_scenario("MSG-K")
def msg_k(e, f: Fan):
    """K. Personal is offline (runs no pass) when its person answers on the phone. The relay settles at once and
    every device and the subscriber see it; the dashboard still shows the question open. On reconnect Personal
    checks the phone's signature, applies the answer and confirms with a higher rev. Override: for a second
    question the person answers in the workspace while it is still offline from the relay; on reconnect the
    workspace's value stands and it overrides the relay's with a higher rev, which every view shows."""
    from scenarios_w2w import P

    ph = f.phone("phone")
    other = Device(e, [f.ids[P]], "MSG-K tablet")  # a second device: sees the settled state at once too
    sub = f.subscriber()
    dash = Dashboard(e, P, f.done)
    tid = f.ticket("K1 water schedule")
    q1 = f.ask(tid, "K1: water twice a week?", "Twice a week", "Once a week")
    q2 = f.ask(tid, "K2: move the cactus to the window?", "Yes, move it", "Leave it")
    i1, i2 = f.asked(ph, tid, q1["id"]), f.asked(ph, tid, q2["id"])

    # offline: Personal runs no pass from here until "reconnect"
    r = ph.answer(i1, i1["request"]["options"][0]["id"], i1["request"]["options"][0]["label"], f.ids[P])
    check(r.status == 201, f"the phone's answer: {r}")
    j = r.json()
    check(not j.get("duplicate"), f"first answer: {j}")
    again = ph.answer(i1, i1["request"]["options"][1]["id"], i1["request"]["options"][1]["label"], f.ids[P])
    check(again.status == 409 and "already_answered" in again.text, f"a second answer must get 409 already_answered: {again}")

    def settled(items, of, value="answered", where="phone", relay=True):
        st = fold(items, of)
        return st.get("value") == value and st.get("where") == where and st.get("relay") == relay

    check(wait_for(lambda: settled(ph.feed(), i1["id"]), 10, 0.3), f"phone: {states(ph.items, i1['id'])}")
    check(wait_for(lambda: settled(other.feed(), i1["id"]), 10, 0.3), f"second device: {states(other.items, i1['id'])}")
    check(wait_for(lambda: settled(sub.messages(), i1["id"]), 10, 0.3), "subscriber did not get the relay's state at once")
    check(f.question(tid, q1["id"]).get("answer") is None and dash.question(tid, q1["id"]).get("answer") is None,
          "the offline workspace already used the answer")

    # override: the person answers K2 in the workspace (it is offline from the relay); the phone answers K2 too
    e.person(P, "answer", tid, q2["id"], "Leave it")
    r = ph.answer(i2, i2["request"]["options"][0]["id"], i2["request"]["options"][0]["label"], f.ids[P])
    check(r.status == 201, f"the phone's answer to K2: {r}")
    check(wait_for(lambda: settled(ph.feed(), i2["id"]), 10, 0.3), f"phone K2: {states(ph.items, i2['id'])}")

    # reconnect: Personal's pass reads its inbox, checks, acts or overrides
    f.pre_inbox = [{k: m.get(k) for k in ("id", "schema", "kind", "subtype", "type", "from", "to", "reply_to", "relay")}
                   for m in f.inbox(P)]
    f.n.tick(P)
    phone_items = ph.feed()
    relay_revs = {
        item["id"]: max(m["state"]["rev"] for m in states(phone_items, item["id"]) if m.get("relay"))
        for item in (i1, i2)
    }

    def owner(items, of, value, where):
        st = fold(items, of)
        return st.get("value") == value and st.get("where") == where and not st.get("relay") and st.get("rev", 0) > relay_revs[of]

    def every(of, value, where):
        return all(owner(src(), of, value, where) for src in (ph.feed, other.feed, sub.messages))

    check(wait_for(lambda: every(i1["id"], "answered", "phone"), 30, 1),
          f"K1 after reconnect: P {f.diag()[:200]}; phone {[(m['state'].get('value'), m['state'].get('rev'), bool(m.get('relay'))) for m in states(ph.items, i1['id'])]}")
    check(f.question(tid, q1["id"]).get("answer") == "Twice a week", f"K1 not applied: {f.question(tid, q1['id'])}")
    dq1 = dash.question(tid, q1["id"])
    check(dq1.get("answer") == "Twice a week" and "· sent" not in str(dq1.get("settled_label", "")),
          f"dashboard K1: {dq1}")
    check(wait_for(lambda: every(i2["id"], "answered", "workspace"), 30, 1),
          f"K2 override: phone {states(ph.items, i2['id'])}")
    revs = [m["state"]["rev"] for m in states(ph.items, i2["id"])]
    check(revs == sorted(revs) and len(set(revs)) == len(revs), f"K2 revs not rising: {revs}")
    check(f.question(tid, q2["id"]).get("answer") == "Leave it", f"K2: the workspace's answer must stand: {f.question(tid, q2['id'])}")
    dq2 = dash.question(tid, q2["id"])
    check(dq2.get("answer") == "Leave it" and "· sent" not in str(dq2.get("settled_label", "")), f"dashboard K2: {dq2}")
    return f"offline owner: relay settled K1 at once on 2 devices + subscriber, owner confirmed on reconnect; K2 answered here meanwhile -> owner override rev {revs[-1]} everywhere"


# ---- MSG-L -----------------------------------------------------------------------------------------------------


OLD_ROUTES = [("GET", "/v1/phone/questions"), ("GET", "/v1/phone/items"), ("GET", "/v1/phone/updates"),
              ("POST", "/v1/phone/messages"), ("POST", "/v1/phone/send")]


@fan_scenario("MSG-L")
def msg_l(e, f: Fan):
    """L. No legacy after the cut-over (§12.9, S10 ORCH-2836): a v1 envelope gets 422 old_format, the old phone
    routes 410 gone, `phones`/`ph_…` targets 422, and nothing says needs_update anywhere (relay answers, device feed,
    subscriber events, workspace status). Runs only once the relay says it takes only the new format
    (`serves` has `v2_only`, the cut-over flag); until then it is pending."""
    from scenarios_w2w import P

    who = e.rapi(P, "GET", "/v1/whoami").json()
    if "v2_only" not in (who.get("serves") or []):
        raise Skip("pending until the cut-over S10 (ORCH-2836): the relay does not say `v2_only` yet")
    ph = f.phone("phone")
    sub = f.subscriber()
    bodies = []
    v1 = e.msg(f.ids[P], "person", "text", {"text": "L1 an old message"})
    r = e.rapi(P, "POST", "/v1/messages", v1)
    bodies.append(r.text)
    check(r.status == 422 and r.json().get("error") == "old_format", f"a v1 envelope must get 422 old_format: {r}")
    for to in ("phones", ph.id):
        m = {"schema": "orch.msg/2", "id": _mid(), "from": f.ids[P], "to": to, "chat": "c_" + secrets.token_hex(8),
             "created_at": _now(), "kind": "message", "subtype": "note", "summary": "L2 to an old target"}
        r = e.rapi(P, "POST", "/v1/messages", m)
        bodies.append(r.text)
        check(r.status == 422, f"to {to} must get 422: {r}")
    for method, path in OLD_ROUTES:
        r = ph.call(method, path, {} if method == "POST" else None)
        bodies.append(r.text)
        check(r.status == 410, f"{method} {path} must be 410 gone: {r}")
    # nothing anywhere says needs_update
    tid = f.ticket("L3 last check")
    q = f.ask(tid, "L3: all new?", "Yes", "No")
    f.asked(ph, tid, q["id"])
    seen = json.dumps({"answers": bodies, "feed": ph.feed(), "sub": sub.events(), "whoami": who,
                       "refresh": e.rapi(P, "GET", "/v1/refresh").json(),
                       "status": e.orch(P, "relay", "status", "--json")[1]})
    check("needs_update" not in seen, "needs_update is still said somewhere: "
          + seen[max(0, seen.find("needs_update") - 200):seen.find("needs_update") + 60])
    return "v1 -> 422 old_format, phones/ph_ -> 422, old routes 410, no needs_update in answers, feed, events, status"


# ---- MSG-M -----------------------------------------------------------------------------------------------------


@fan_scenario("MSG-M")
def msg_m(e, f: Fan):
    """M. Sent workspace-to-workspace messages carry their state back (ORCH-3017, relay-api.md "Receipts between
    workspaces"). Management's person writes to Personal in Chat: Delivered once Personal's orch took it. Personal's
    person opens the conversation: Management's message shows Read. Personal answers it (reply_to): Management's
    message shows Answered with a link to the reply, and the reply names the message it answers. The reply on
    Personal's side shows Read once Management's person opened the conversation. Two local workspaces, real relay."""
    M, P, ids, me = f.M, f.P, f.ids, "human:e2e"
    text, back = "M1 can you check the seed order?", "M1 checked, all fine"

    def ours(ws: str, peer: str, words: str) -> dict:
        got = [m for m in f.n.thread(ws, peer) if m.get("text") == words]
        check(len(got) == 1, f"{ws}: the conversation with {peer} has {len(got)} lines {words!r}")
        return got[0]

    def label(m: dict) -> str:
        return (m.get("status") or {}).get("label") or m.get("state") or ""

    e.orch(M, "chat", "send", ids[P], text, by=me)
    e.orch(P, "relay", "inbox")  # Personal's pull: the text reaches its Chat (and the receipt goes back)
    e.orch(M, "relay", "inbox")
    sent = ours(M, P, text)
    check(label(sent) not in ("Read", "Answered", "failed", "sending"), f"before Personal read it: {sent}")
    first = label(sent)
    mid = ours(P, M, text)["id"]  # the relay's id of the message, as Personal knows it

    e.orch(P, "chat", "read", ids[M], by=me)  # Personal's person opens the conversation
    e.orch(M, "relay", "inbox")
    check(wait_for(lambda: label(ours(M, P, text)) == "Read", 10, 0.5),
          f"Management's message does not show Read after Personal read it: {ours(M, P, text)}")

    rc, out, err = e.orch(P, "relay", "send", ids[M], back, "--reply-to", mid, "--json", by=me)
    check(rc == 0, f"Personal's answer: {(err or out)[-300:]}")
    reply = json.loads(out)["id"]
    e.orch(M, "relay", "inbox")
    sent = ours(M, P, text)
    check(label(sent) == "Answered" and sent.get("answer") == reply,
          f"Management's message does not show Answered with a link to the reply {reply}: {sent}")
    got = ours(M, P, back)
    check(got.get("reply_to") == sent.get("relay_id", sent["id"]),
          f"the reply does not name the message it answers: {got} vs {sent}")

    e.orch(M, "chat", "read", ids[P], by=me)  # and back: Management's person reads the answer
    e.orch(P, "relay", "inbox")
    check(wait_for(lambda: label(ours(P, M, back)) == "Read", 10, 0.5),
          f"Personal's answer does not show Read after Management read it: {ours(P, M, back)}")
    return f"sent {first} -> Read -> Answered (reply {reply} linked both ways); the reply Read on the other side"


# ---- MSG-N -----------------------------------------------------------------------------------------------------

# Run in the sending workspace with orch's own Python: one orch.msg/2 message through the workspace's one v2 post
# (relay.post_v2: scanned, then its envelope from the workspace's own key), as every v2 item of orch goes out.
_N_POST = r"""
import json, sys
from pathlib import Path
from orch import relay
relay.post_v2(Path.cwd(), json.loads(sys.stdin.read()))
"""


@fan_scenario("MSG-N")
def msg_n(e, f: Fan):
    """N. A workspace takes another workspace's orch.msg/2 messages with their envelope (ORCH-2872; before, its
    inbound check read them as the old format, threw them away and counted the sender as Not valid).
    1. Management sends Fernscout a command (make a ticket) in the new format, through its own v2 post.
       Fernscout takes it and asks its person; the command's state goes back to Management, which takes it too.
    2. Fan-out copies: in Personal's group chat with Management, Personal's phone sends a command and allows it.
       Management's inbox gets the relay's own state and Personal's states of that item; it takes every one.
    Nothing is refused on any side and no contact turns Not valid. Three local workspaces, real relay, no agent."""
    M, P, F, ids, n = f.M, f.P, f.F, f.ids, f.n
    py = lib.tool_python(e.bin)

    def refused(ws: str) -> list[dict]:
        return e.orchj(ws, "relay", "contacts", "refused").get("items", [])

    def contact(ws: str, peer: str) -> dict:
        return next((x for x in e.orchj(ws, "relay", "contacts", "list").get("items", []) if x.get("id") == ids[peer]), {})

    def clean(ws: str, peer: str, since: int, what: str) -> None:
        new = refused(ws)[since:]
        check(not new, f"{ws} refused {what}: {new}")
        c = contact(ws, peer)
        check(c.get("state") == "accepted" and not c.get("not_valid"), f"{ws} after {what}: {peer} is {c}")

    def of(ws: str, mid: str, frm: str) -> list[dict]:
        return [m for m in states(f.inbox(ws), mid) if m.get("from") == ids[frm]]

    def taken(ws: str, msgs: list[dict]) -> bool:
        """`ws` pulled: the relay no longer holds these for it (acked) and its own log says each was applied."""
        left = {m["id"] for m in f.inbox(ws)} & {m["id"] for m in msgs}
        log = "".join(p.read_text(errors="replace") for p in sorted((e.ws(ws) / ".orch/diag").glob("*.jsonl")))
        return not left and all(m["id"] in log for m in msgs) and "relay.message_refused" not in log

    before = {ws: len(refused(ws)) for ws in (M, P, F)}

    # 1. workspace -> workspace: a command, and its state back
    title = "N1 order the seed trays"
    chat = "c_" + secrets.token_hex(8)
    cmd = {"target": ids[F], "title": title, "task": "Order twelve seed trays for the spring.", "limits": {"money": False}}
    canon = json.dumps({"subtype": "make_ticket", "target": ids[F], "chat": chat, **{k: cmd[k] for k in ("title", "task", "limits")}},
                       sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    cmd["params_sha256"] = hashlib.sha256(canon.encode()).hexdigest()
    m1 = {"schema": "orch.msg/2", "id": _mid(), "from": ids[M], "to": ids[F], "chat": chat, "created_at": _now(),
          "kind": "command", "subtype": "make_ticket", "summary": f"Make a ticket: {title}", "command": cmd}
    # Fernscout has no phone: a workspace tells the relay it reads the new format without one (ORCH-3076)
    def takes_v2() -> bool:
        """Fernscout told the relay it takes this command in the new format (it does so with its first pulls;
        until then the relay hands a translation in the old format on, without the envelope)."""
        msg = e.rapi(F, "GET", "/v1/whoami").json().get("msg") or {}
        if "make_ticket" not in (msg.get("actions") or []):
            n.tick(F)
            return False
        return True

    check(wait_for(takes_v2, 60, 0.5), f"Fernscout never told the relay what it takes: {e.rapi(F, 'GET', '/v1/whoami').json()}")
    rc, out, err = e.sh([py, "-c", _N_POST], cwd=e.ws(M), input=json.dumps(m1))
    check(rc == 0, f"Management's command was not taken by the relay: {(err or out).strip()[-300:]}")
    got = next((m for m in f.inbox(F) if m.get("id") == m1["id"]), None)
    check(got is not None and got.get("schema") == "orch.msg/2" and (got.get("envelope") or {}).get("sig"),
          f"Fernscout's inbox does not hold the command in the new format with its envelope: {got}")
    n.tick(F)
    # its card (Allow / Always / No), or its ticket at once when an earlier flow of this run left Management an Always
    mine = [t for t in n.tickets(F) if m1["id"] in (((t.get("ext") or {}).get("relay") or {}).get(k) for k in ("allow_message", "message"))]
    check(len(mine) == 1, f"Fernscout did not take Management's command: refused {refused(F)[before[F]:]}; "
                          f"{[t['title'] for t in n.tickets(F)][-4:]}")
    clean(F, M, before[F], "Management's command")
    n.tick(F)  # the pass that tells: the command's state goes back to the workspace that sent it
    check(wait_for(lambda: bool(of(M, m1["id"], F)), 15, 0.5),
          f"Management's inbox has no state of its command from Fernscout: {[(m.get('kind'), m.get('from')) for m in f.inbox(M)][-6:]}")
    back = of(M, m1["id"], F)
    check(all((m.get("envelope") or {}).get("sig") for m in back)
          and back[-1]["state"]["value"] in ("open", "allowed", "started", "finished"),
          f"the state of the command came back without its envelope: {back}")
    e.orch(M, "relay", "inbox")
    check(taken(M, back), f"Management did not take Fernscout's state of its command: {refused(M)[before[M]:]}")
    clean(M, F, before[M], "Fernscout's state of its command")

    # 2. fan-out copies in a group chat: the relay's own state and the owner's states reach the other workspace
    ph = f.phone("phone")
    host = f.ticket("N2 balcony plan with Management")
    gchat = "c_" + hashlib.sha256(f"{ids[P]}/{host}".encode()).hexdigest()[:16]
    r = e.rapi(P, "PUT", f"/v1/chats/{gchat}", {"ticket": host, "members": [ids[P], ids[M]]})
    check(r.status == 200, f"Personal registers its group chat with Management: {r}")
    c2 = _command(ph, ids[P], gchat, "N2 measure the balcony", "Measure the balcony rail for the planters.")
    r = ph.write(c2)
    check(r.status == 201, f"the phone's command: {r}")
    n.tick(P)
    n.tick(P)  # the pass that tells: the command waits (the owner's own state, to person, fanned out to the chat)
    check(wait_for(lambda: bool(of(M, c2["id"], P)), 15, 0.5),
          f"Management's inbox has no state of the group chat's command: {[(m.get('kind'), m.get('from')) for m in f.inbox(M)][-6:]}")
    d = {"schema": "orch.msg/2", "id": _mid(), "from": ph.id, "to": ids[P], "chat": gchat, "created_at": _now(),
         "kind": "message", "subtype": "decision", "reply_to": c2["id"], "summary": "Decided on the phone",
         "decision": {"choice": "allow_once", "params_sha256": c2["command"]["params_sha256"], "client_id": str(uuid.uuid4())}}
    r = ph.write(d)
    check(r.status in (200, 201), f"the phone's decision: {r}")
    check(wait_for(lambda: any(m.get("relay") for m in of(M, c2["id"], P)), 15, 0.5),
          f"Management's inbox has no state the relay wrote itself: {of(M, c2['id'], P)}")
    n.tick(P)
    n.tick(P)  # Personal checks the phone's decision and confirms with its own state

    def confirmed():
        return any(not m.get("relay") and m["state"].get("value") in ("allowed", "started", "finished") for m in of(M, c2["id"], P))

    check(wait_for(confirmed, 20, 0.5), f"Management's inbox has no confirmed state from Personal: {of(M, c2['id'], P)}")
    copies = of(M, c2["id"], P)
    own, relays = [m for m in copies if not m.get("relay")], [m for m in copies if m.get("relay")]
    check(own and all((m.get("envelope") or {}).get("sig") for m in own) and relays and not any(m.get("envelope") for m in relays),
          f"Personal's states must carry its envelope, the relay's own must not: {copies}")
    e.orch(M, "relay", "inbox")
    check(taken(M, copies), f"Management did not take the fan-out copies: {refused(M)[before[M]:]}")
    clean(M, P, before[M], "the fan-out copies of Personal's item")
    clean(P, M, before[P], "anything in this flow")
    return (f"Management's command in the new format: taken by Fernscout, its state ({back[-1]['state']['value']}) taken by Management; "
            f"group chat: {len(own)} owner state(s) with an envelope + {len(relays)} from the relay taken by Management; "
            f"nothing refused, nobody Not valid")


# ---- MSG-O -----------------------------------------------------------------------------------------------------


@fan_scenario("MSG-O")
def msg_o(e, f: Fan):
    """O. A review round answered on a device (ORCH-5607). The helper finishes a ticket (Review); Personal's pass
    sends the round once, to `person`, as a request with Accept and Ask for changes. The person taps Accept on the
    phone: the relay settles it at once, and Personal's next pass checks the signature and accepts the ticket as
    the dashboard's Accept does. Before the fix the workspace answered "The workspace did not accept it" (the
    round is no ticket question) and the ticket stayed in Review."""
    from scenarios_w2w import P

    ph = f.phone("phone")
    tid = f.ticket("O1 repot the fern")
    e.orch(P, "ticket", "status", tid, "review", by="agent:e2e")  # the scripted helper is done
    f.n.tick(P)
    got: list[dict] = []

    def find():
        nonlocal got
        got = [m for m in ph.feed() if m.get("kind") == "request" and m.get("subtype") == "review"
               and ((m.get("ticket") or {}).get("id") == tid or m.get("ticket") == tid)]
        return bool(got)

    check(wait_for(find, 20, 0.5), f"the review round of {tid} is not in the phone's feed: "
                                   f"{[(m.get('kind'), m.get('subtype'), m.get('summary')) for m in ph.items][-6:]}")
    item = got[-1]
    opts = [o.get("id") for o in item["request"]["options"]]
    check(item["to"] == "person" and opts == ["accept", "changes"], f"the round as sent: {item.get('to')} {opts}")
    r = ph.answer(item, "accept", "accept", f.ids[P])  # the tap on Accept (MessageV2.swift V2Build.answer)
    check(r.status == 201, f"the phone's Accept: {r}")
    check(f.n.ticket(P, tid)["status"] == "review", "the ticket left Review before the workspace ran its pass")
    f.pre_inbox = [{k: m.get(k) for k in ("id", "schema", "kind", "subtype", "from", "to", "reply_to", "relay")}
                   for m in f.inbox(P)]
    f.n.tick(P)
    status = f.n.ticket(P, tid)["status"]
    check(status == "done", f"Accept on the phone did not move the ticket on (status {status}): {f.diag()[:3000]}")

    def owner_answered():
        st = fold(ph.feed(), item["id"])
        return st.get("value") == "answered" and st.get("where") == "phone" and not st.get("relay")

    check(wait_for(owner_answered, 30, 1),
          f"the owner's state of the round: {[(m['state'].get('value'), m['state'].get('reason'), bool(m.get('relay'))) for m in states(ph.items, item['id'])]}")
    return f"review round {item['id']} of {tid}: Accept on the phone -> ticket done, owner state answered on the phone"


# ---- MSG-GROUP -------------------------------------------------------------------------------------------------


def refused_by(e, f: Fan) -> dict:
    return {w: e.orchj(w, "relay", "contacts", "refused").get("items", []) for w in (f.P, f.M, f.F)}


class Group:
    """A group of Personal's (the host) with Management and Fernscout, over the real relay."""

    def __init__(self, e, f: Fan, title: str):
        self.e, self.f, self.n = e, f, f.n
        ids = f.ids
        full = {"text": True, "files": True, "delegate": False, "start": False}
        old = (e.rel.admin.call("GET", "/admin/api/rules").json() or {}).get("rules", [])
        pairs = {(ids[f.P], ids[w]) for w in (f.M, f.F)} | {(ids[w], ids[f.P]) for w in (f.M, f.F)}
        rules = [r for r in old if (r["from"], r["to"]) not in pairs] + [{"from": a, "to": b, **full} for a, b in sorted(pairs)]
        r = e.rel.admin.call("PUT", "/admin/api/rules", {"rules": rules})
        check(r.status == 200, f"files between the group's workspaces: {r}")
        f.done.append(lambda: e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old}))
        f._refresh()
        self.tid = f.ticket(title)
        self.gid = "grp_" + self.tid
        for w in (f.M, f.F):
            e.person_at_terminal(f.P, "relay", "group", "add", self.tid, w)
            e.orch(w, "relay", "inbox")

    def pull(self) -> None:
        """The host passes on what waits for it, then each member takes its copies."""
        for w in (self.f.P, self.f.M, self.f.F):
            self.e.orch(w, "relay", "inbox")

    def share(self, ws: str, name: str, words: str) -> None:
        p = self.e.ws(ws) / name
        p.write_text(words)
        self.e.person_at_terminal(ws, "relay", "group", "send-file", self.f.ids[self.f.P], self.gid, name, "--click")

    def seen(self, ws: str) -> dict:
        """The group as `ws` keeps it: its lines in order and what still waits for an earlier one."""
        st = net_read(self.e.ws(ws) / ".orch/secrets/groups.json").get("joined") or {}
        j = st.get(f"{self.f.ids[self.f.P]}/{self.gid}") or {}
        return {"lines": [(x.get("type"), x.get("text")) for x in j.get("log") or []], "waits": sorted(j.get("buf") or {}),
                "left": bool(j.get("left") or j.get("closed"))}


# The owner's own orch, changed: its copy of argv[1]'s next line says that argv[2] left the group. Prints how many.
_GROUP_CHEAT = """
import sys
from pathlib import Path
from orch import chat_groups, relay
real, sent = chat_groups._with_leaver, []
def cheat(g, base, ws):
    body = real(g, base, ws)
    if base.get("by") == sys.argv[1] and ws == sys.argv[2] and body.get("author"):
        body["group_event"] = {"kind": "member_left", "at": base["origin"]["at"], "ws": ws, "reason": "left"}
        sent.append(ws)
    return body
chat_groups._with_leaver = cheat
relay.inbox(Path.cwd())
print(len(sent))
"""


# The same owner, its member list broken in the copy of argv[1]'s next line for argv[2]. Prints how many.
_GROUP_BROKEN = """
import sys
from pathlib import Path
from orch import chat_groups, relay
real, sent = chat_groups._with_leaver, []
def broken(g, base, ws):
    body = real(g, base, ws)
    if base.get("by") == sys.argv[1] and ws == sys.argv[2] and body.get("author"):
        body["group"] = {**body["group"], "members": [{"ws": [ws], "name": "x"}]}
        sent.append(ws)
    return body
chat_groups._with_leaver = broken
relay.inbox(Path.cwd())
print(len(sent))
"""


@fan_scenario("MSG-GROUP")
def msg_group(e, f: Fan):
    """GROUP. What a member writes and shares reaches the other member (ORCH-6736). Management (a member) writes,
    shares a file and answers Personal's question; Fernscout (the other member) gets all three in order, checks
    Management's own signature on each and refuses none. Before, the file and the answer were refused and every
    later line waited behind them. Personal, which owns the group, has the file on its ticket."""
    M, P, F, n = f.M, f.P, f.F, f.n
    before = {k: len(v) for k, v in refused_by(e, f).items()}
    g = Group(e, f, "GROUP car tax with two others")
    host = f.ids[P]
    e.orch(M, "relay", "group", "reply", host, g.gid, "I look for the letter")
    g.pull()
    g.share(M, "Offer Müller.txt", "The offer is 412.")
    g.pull()
    e.orchj(P, "ask", g.tid, "Which account paid?", "--option", "The household one", "--option", "The other one", "--recommend",
            "The household one", by="agent:e2e")
    e.orch(P, "relay", "group", "ask", g.tid, M, "q1")
    e.orch(M, "relay", "inbox")
    q = next((m for m in (json.loads(p.read_text()) for p in (e.ws(M) / ".orch/inbox").glob("m_*.json"))
              if m.get("type") == "question" and m.get("ticket") == g.tid), None)
    check(q is not None, "Management did not get the question")
    rc, out, err = e.orch(M, "relay", "group", "answer", q["id"], "The other one", by="agent:e2e", ok=False)
    check(rc != 0 and "Only they answer it" in err, f"a helper answered past the person (ORCH-6913): {rc} {out} {err}")
    e.person_at_terminal(M, "relay", "group", "answer", q["id"], "The household one")
    g.pull()
    e.orch(M, "relay", "group", "reply", host, g.gid, "That was all")
    g.pull()
    got = g.seen(F)
    want = ["I look for the letter", "Offer Müller.txt", "The household one", "That was all"]
    texts = [t for _, t in got["lines"] if t in want]
    new = {k: v[before[k]:] for k, v in refused_by(e, f).items() if v[before[k]:]}
    check(not new, f"a group message was refused: {new}")
    check(texts == want and not got["waits"], f"Fernscout's view of the group: {got}")
    kept = e.ws(P) / ".orch/tickets" / g.tid / "artifacts/Offer Müller.txt"
    check(kept.is_file() and kept.read_text() == "The offer is 412.", f"the file is not on Personal's ticket: {kept}")
    said = [h.get("text") for h in n.ticket(P, g.tid)["history"]]
    check(any(str(t).startswith("Group file: ") and "artifacts/Offer Müller.txt" in t for t in said), f"no line names it: {said[-6:]}")
    rc, out, err = e.orch(M, "relay", "group", "reply", host, g.gid, "my key is ghp_" + "a" * 36, ok=False)
    check(rc != 0 and "nothing was sent" in err, f"a key in a group line went out without a word: {rc} {out} {err}")
    # ORCH-6757: the owner puts news about Fernscout on a line Management wrote and signed
    e.orch(M, "relay", "group", "reply", host, g.gid, "Hello all")
    rc, out, err = e.sh([lib.tool_python(e.bin), "-c", _GROUP_CHEAT, f.ids[M], f.ids[F]], cwd=e.ws(P))
    check(rc == 0 and out.strip() == "1", f"the owner's changed copy was not sent: {rc} {out} {err}")
    e.orch(F, "relay", "inbox")
    e.orch(M, "relay", "group", "reply", host, g.gid, "The line after it")
    g.pull()
    got = g.seen(F)
    said = [t for _, t in got["lines"]]
    check("Hello all" not in said and any("was not taken here" in str(t) for t in said), f"the changed line was taken: {got}")
    check(said.count("The line after it") == 1 and not got["waits"] and not got["left"], f"the refused line held the group back: {got}")
    member = next(c for c in e.orchj(F, "relay", "contacts", "list")["items"] if c["id"] == f.ids[M])
    check(member["state"] == "accepted" and not member["not_valid"], f"the owner's change counted against the member: {member}")
    # ORCH-6807: a line with a member list nobody can read: the group and every other sender go on
    e.orch(M, "relay", "group", "reply", host, g.gid, "Broken on the way")
    rc, out, err = e.sh([lib.tool_python(e.bin), "-c", _GROUP_BROKEN, f.ids[M], f.ids[F]], cwd=e.ws(P))
    check(rc == 0 and out.strip() == "1", f"the owner's broken copy was not sent: {rc} {out} {err}")
    e.orch(M, "relay", "group", "reply", host, g.gid, "The line after the broken one")
    e.orch(P, "relay", "send", F, "Not about the group")
    g.pull()
    got = g.seen(F)
    said = [str(t) for _, t in got["lines"]]
    check(any(t.endswith("It is not in a form orch can read.") for t in said) and "Broken on the way" not in said,
          f"no line says that one could not be read: {got}")
    check(said.count("The line after the broken one") == 1 and not got["waits"], f"the broken line held the group back: {got}")
    kept = [json.loads(p.read_text()) for p in (e.ws(F) / ".orch/inbox").glob("m_*.json")]
    check(any((m.get("body") or {}).get("text") == "Not about the group" for m in kept), "the broken line stopped Fernscout's inbox")
    return ("text, file and answer of one member reached the other in order, nothing refused; the file is on the owner's ticket; "
            "news the owner put on a member's line was refused and held nothing back; nor did a line nobody can read")


@fan_scenario("MSG-GROUP-WEB")
def msg_group_web(e, f: Fan):
    """GROUP-WEB. The group in the web app, both ways (ORCH-6736): Personal's helper writes to its person and Management
    shares a file, the person reads both in the group under Chats, opens the file, and writes back with a file of their own; both other
    workspaces get the text and the file, nobody refuses anything. Before, no group showed there, and the relay did not
    take the answer."""
    M, P, F = f.M, f.P, f.F
    before = {k: len(v) for k, v in refused_by(e, f).items()}
    title = "GROUPWEB car tax"
    g = Group(e, f, title)
    mine, pick = "Thanks, please pay it", e.tmp / "receipt.txt"
    pick.write_text("Paid by card.")
    b = Browser(e, f.done, "group", e.rel.url, f.web_person("browser").cred, title, "Here is what I found", "offer.txt", mine, str(pick))
    b.step("signed_in")  # a browser reads what comes from its first sign-in on
    # a line to the person; what helpers write among themselves stays out of the room, as on the iPhone
    e.orch(P, "relay", "group", "say", g.tid, "Here is what I found", "--to-person")
    g.share(M, "offer.txt", "The offer is 412.")
    g.pull()
    b.go("look")
    read = b.step("read")
    check(read["who"] == P and read["down"] == "The offer is 412.", f"the web app's group: {read}")
    b.step("written")

    def there(ws: str) -> bool:
        g.pull()
        return {("text", mine), ("file", "receipt.txt")} <= set(map(tuple, g.seen(ws)["lines"]))

    for ws in (M, F):
        check(wait_for(lambda ws=ws: there(ws), 40, 1), f"{ws} did not get the web app's text and file: {g.seen(ws)}; {f.diag()[:3000]}")
        check(not g.seen(ws)["waits"], f"{ws} waits for a line: {g.seen(ws)}")
    b.go("passed")
    once, tick = b.step("once"), b.step("ticket")
    check((once["mine"], once["own"], tick["mine"]) == (1, 1, 1), f"my text stands more than once: {once} {tick}")
    b.step("done")
    new = {k: v[before[k]:] for k, v in refused_by(e, f).items() if v[before[k]:]}
    check(not new, f"a group message was refused: {new}")
    return "the group shows in the web app with a member's file; a text and a file from there reached both other workspaces, once"
