"""In-process fake publish and relay servers that follow contracts/review/*-api.examples.json."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

WS = "ws_pilatus001"


class Fake:
    """Subclass: set `prefix` (orp_/orn_), fill `routes`. Call .start(); .url is the base."""

    prefix = "orp_"
    token = "orp_" + "A" * 43

    def __init__(self):
        self.calls: list[tuple[str, str, dict, bytes]] = []
        self.routes: list = []
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                u = urlparse(self.path)
                hdrs = {k: v for k, v in self.headers.items()}
                fake.calls.append((self.command, self.path, hdrs, body))
                signed_in = (
                    hdrs.get("X-Orch-Workspace") == WS and hdrs.get("Authorization") == f"Bearer {fake.token}"
                )
                if not signed_in and u.path != "/v1/connect":  # a one-time code is its own proof
                    return self._send(
                        401, {"error": "unauthorized", "message": "Workspace ID or token is wrong."}
                    )
                for method, rx, fn in fake.routes:
                    m = re.fullmatch(rx, u.path)
                    if method == self.command and m:
                        res = fn(m, parse_qs(u.query), body)
                        return self._send(*res)
                self._send(404, {"error": "not_found", "message": "No such route."})

            def _send(self, status, obj=None, raw=None):
                data = raw if raw is not None else (b"" if obj is None else json.dumps(obj).encode())
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _do

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def route(self, method, rx, fn):
        self.routes.append((method, rx, fn))

    def start(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def add_profile(f: Fake, extra: dict) -> None:
    """GET /v1/whoami and PATCH /v1/me over one shared profile (description, tags)."""
    f.me = {"id": WS, "name": "Pilatus Workspace", "description": "d", "tags": [], "pending": None, **extra}

    def whoami(m, q, b):  # like the real relay: whoami names the same `serves` as the refresh snapshot
        snap = getattr(f, "snapshot", None)
        has = isinstance(snap, dict) and "serves" in snap
        return 200, {**f.me, "serves": snap["serves"]} if has else f.me

    f.route("GET", "/v1/whoami", whoami)

    def patch_me(m, q, body):
        req = json.loads(body)
        if req.keys() & {"show_on_shared_pages", "link_previews"}:  # look fields apply at once
            f.me = {**f.me, **req}
            return 200, f.me
        d, t = req.get("description"), req.get("tags")
        if d is not None and (not isinstance(d, str) or len(d) > 280):
            return 422, {"error": "invalid", "message": "description must be at most 280 characters."}
        if t is not None and (not isinstance(t, list) or len(t) > 8 or any(len(x) > 24 for x in t)):
            return 422, {"error": "invalid", "message": "tags: up to 8, each up to 24 characters."}
        # Like the real servers: only a proposal; the live values stay until the owner approves.
        if d is None and t is None:
            return 422, {"error": "invalid", "message": "Send a description and/or tags."}
        f.me = {**f.me, "pending": {"description": d, "tags": t, "at": "2026-11-04T13:05:00Z", "rev": "r1"}}
        return 202, {**f.me, "status": "pending"}

    f.route("PATCH", "/v1/me", patch_me)


def make_publish() -> Fake:
    f = Fake()
    f.files, f.apps, f.file_sizes, f.previews = {}, {}, {}, {}
    add_profile(
        f,
        {
            "rights": {"files": True, "apps": True, "permanent": False, "public": False, "raw": False},
            "max_file_mb": 100,
            "file_formats": ["OPF1", "OPF2"],
            "raw_max_mb": 200,
            "raw_max_hours": 168,
            "default_days": 7,
            "max_days": 90,
        },
    )

    def post_file(m, q, body):
        if q.get("permanent"):
            return 403, {"error": "forbidden", "message": "This workspace may not make permanent files."}
        fid = "f_" + hashlib.sha256(body).hexdigest()[:16]
        f.files[fid] = body
        size = int(q.get("size", [len(body)])[0])
        f.file_sizes[fid] = size if 0 <= size <= len(body) else len(body)
        return 201, {
            "id": fid,
            "url": f"{f.url}/f/{fid}",
            "size": f.file_sizes[fid],
            "expires_at": "2026-11-11T10:05:00Z",
        }

    f.route("POST", "/v1/files", post_file)

    def post_raw(m, q, body):
        if not f.me["rights"]["raw"]:
            return 403, {"error": "forbidden", "message": "This workspace may not make plain download links."}
        fid = "f_" + hashlib.sha256(body).hexdigest()[:26]
        name = q["name"][0]
        f.files[fid], f.file_sizes[fid], f.raw[fid] = body, len(body), {k: v[0] for k, v in q.items()}
        return 201, {
            "id": fid,
            "raw": True,
            "name": name,
            "url": f"{f.url}/d/{fid}/{quote(name, safe='')}",
            "size": len(body),
            "expires_at": "2099-11-11T10:05:00Z",
        }

    f.raw = {}
    f.route("POST", "/v1/files/raw", post_raw)
    f.route(
        "GET",
        "/v1/files",
        lambda m, q, b: (
            200,
            {
                "items": [
                    {
                        "id": i,
                        "size": f.file_sizes[i],
                        "created_at": "2026-11-04T10:05:00Z",
                        "expires_at": None,
                        "preview": f.previews.get(i),
                        **({"raw": True, "name": f.raw[i]["name"]} if i in f.raw else {}),
                    }
                    for i, v in f.files.items()
                ],
                "next": None,
            },
        ),
    )

    def del_file(m, q, b):
        if m.group(1) not in f.files:
            return 404, {"error": "not_found", "message": "No such file."}
        del f.files[m.group(1)]
        return 204, None

    f.route("DELETE", r"/v1/files/(f_[a-z0-9]+)", del_file)

    def put_preview(m, q, b):
        kind = json.loads(b)["kind"]
        f.previews[m.group(1)] = kind
        return 200, {"id": m.group(1), "kind": kind, "title": f"A {kind} from Pilatus Workspace"}

    def del_preview(m, q, b):
        f.previews.pop(m.group(1), None)
        return 204, None

    f.route("PUT", r"/v1/files/(f_[a-z0-9]+)/preview", put_preview)
    f.route("DELETE", r"/v1/files/(f_[a-z0-9]+)/preview", del_preview)

    def put_app(m, q, body):
        name = m.group(1)
        if f.fail_test:
            return 422, {"error": "test_failed", "message": "The app's test failed.", "output": "FAILED x"}
        f.apps[name] = {"tar": body, "query": q, "status": "running"}
        return 200, {
            "name": name,
            "url": f"{f.url}/a/{name}",
            "status": "running",
            "expires_at": None if q.get("permanent") else "2026-11-11T09:00:00Z",
            "view_token": "apv_Zx8Cv1Bn3Mq5Wl7Er9Ty2U",
        }

    f.fail_test = False
    f.route("PUT", r"/v1/apps/([a-z0-9-]+)", put_app)
    f.route(
        "GET",
        "/v1/apps",
        lambda m, q, b: (
            200,
            {
                "items": [
                    {
                        "name": n,
                        "stack": "static",
                        "store": "none",
                        "public": False,
                        "status": a["status"],
                        "url": f"{f.url}/a/{n}",
                        "expires_at": None,
                        "updated_at": "2026-11-04T09:00:00Z",
                        **{k: v for k, v in a.get("extra", {}).items() if k != "domain_host"},
                        "domain": domain_row(a["extra"]["domain_host"])
                        if a.get("extra", {}).get("domain_host")
                        else None,
                    }
                    for n, a in f.apps.items()
                ],
                "next": None,
            },
        ),
    )

    def act(m, q, b):
        f.apps[m.group(1)]["status"] = "running" if m.group(2) == "restart" else "stopped"
        return 200, {"name": m.group(1), "status": f.apps[m.group(1)]["status"]}

    def patch_app(m, q, b):  # ORCH-2465: settings without a new upload; f.no_patch = an older server (405)
        if f.no_patch:
            return 405, None
        a = f.apps.get(m.group(1))
        if a is None:
            return 404, {"error": "not_found", "message": "No such app."}
        f.patched = q
        ex = a.setdefault("extra", {"reach": "public", "auth": True})
        if "reach" in q:
            ex["reach"] = q["reach"][0]
        if "auth" in q:
            ex["auth"] = q["auth"][0] == "1"
        turned_on = q.get("auth") == ["1"]
        token = "apv_New9Token8Fresh7Link6" if q.get("new_token") or turned_on else None
        row = {
            "name": m.group(1),
            "status": a["status"],
            "url": f"{f.url}/a/{m.group(1)}",
            "expires_at": None,
        }
        return 200, {**row, **ex, "public": not ex["auth"], "view_token": token if ex["auth"] else None}

    f.no_patch = False
    f.route("PATCH", r"/v1/apps/([a-z0-9-]+)", patch_app)
    f.route("POST", r"/v1/apps/([a-z0-9-]+)/(restart|stop)", act)

    # an app's own variables (ORCH-2484): the fake keeps values to check what was sent; answers: names only
    f.env = {}

    def env_answer(name):
        vars_ = [{"name": k, "set_at": "2026-11-28T09:00:00Z"} for k in sorted(f.env.get(name, {}))]
        return {"name": name, "vars": vars_, "status": f.apps[name]["status"]}

    def env_get(m, q, b):
        if m.group(1) not in f.apps:
            return 404, {"error": "not_found", "message": "No such app."}
        return 200, env_answer(m.group(1))

    def env_patch(m, q, body):
        name = m.group(1)
        if name not in f.apps:
            return 404, {"error": "not_found", "message": "No such app."}
        req = json.loads(body)
        cur = f.env.setdefault(name, {})
        for n in req.get("unset", []):
            cur.pop(n, None)
        cur.update(req.get("set", {}))
        return 200, env_answer(name)

    f.route("GET", r"/v1/apps/([a-z0-9-]+)/env", env_get)
    f.route("PATCH", r"/v1/apps/([a-z0-9-]+)/env", env_patch)
    # an app's own domain (ORCH-3268): f.domains_off = own domains off (403); f.dns_ok = the entries are made
    f.domains_off, f.dns_ok = False, False

    def domain_row(host):
        recs = [{"type": "A", "name": host, "value": "203.0.113.10"}]
        if not f.dns_ok:
            recs.insert(
                0, {"type": "TXT", "name": "_orch-publish." + host, "value": "orch-publish=" + "a1" * 16}
            )
        return {
            "host": host,
            "url": "https://" + host,
            "status": "ready" if f.dns_ok else "waiting",
            "problem": None
            if f.dns_ok
            else f"{host} has no DNS entry yet. Add one that points to 203.0.113.10.",
            "records": recs,
            "added_at": "2026-12-06T09:00:00Z",
            "checked_at": "2026-12-06T09:00:00Z",
        }

    def app_with_domain(name):
        a = f.apps[name]
        host = a.get("extra", {}).get("domain_host")
        row = {"name": name, "status": a["status"], "url": f"{f.url}/a/{name}", "expires_at": None}
        return {**row, "domain": domain_row(host) if host else None}

    def domain_put(m, q, body):
        if f.domains_off:
            return 403, {"error": "forbidden", "message": "This publish server has own domains turned off."}
        if m.group(1) not in f.apps:
            return 404, {"error": "not_found", "message": "No such app."}
        f.apps[m.group(1)].setdefault("extra", {})["domain_host"] = json.loads(body)["domain"]
        return 200, app_with_domain(m.group(1))

    def domain_check(m, q, b):
        a = f.apps.get(m.group(1))
        if not a or not a.get("extra", {}).get("domain_host"):
            return 404, {"error": "not_found", "message": "This app has no own domain. Add one first."}
        return 200, app_with_domain(m.group(1))

    def domain_delete(m, q, b):
        a = f.apps.get(m.group(1))
        if not a or not a.get("extra", {}).pop("domain_host", None):
            return 404, {"error": "not_found", "message": "This app has no own domain. Add one first."}
        return 204, None

    f.route("PUT", r"/v1/apps/([a-z0-9-]+)/domain", domain_put)
    f.route("POST", r"/v1/apps/([a-z0-9-]+)/domain/check", domain_check)
    f.route("DELETE", r"/v1/apps/([a-z0-9-]+)/domain", domain_delete)
    f.route("DELETE", r"/v1/apps/([a-z0-9-]+)", lambda m, q, b: (f.apps.pop(m.group(1)) and 204, None))
    return f.start()


def make_relay() -> Fake:
    f = Fake()
    f.token = "orn_" + "B" * 43
    f.inbox, f.acked, f.sent, f.blobs, f.webhooks = [], [], [], {}, {}
    f.snapshot = {
        "version": 1,
        "skills": [],
        "mcp": {},
        "credentials": {},
        "workspaces": {
            "schema": "orch.workspaces/1",
            "self": WS,
            "updated_at": "2026-11-04T13:00:00Z",
            "workspaces": [],
        },
    }
    add_profile(f, {"phones": 1})
    f.sign_key = None  # the public key a PUT /v1/me/signing-key stored (relay-api.md, Signing key)

    def put_sign_key(m, q, body):
        req = json.loads(body)
        pk = req.get("public_key")
        if (
            set(req) != {"alg", "public_key"}
            or req.get("alg") != "ed25519"
            or not isinstance(pk, str)
            or len(pk) != 43
        ):
            return 422, {"error": "invalid", "message": "Bad signing key."}
        info = {
            "alg": "ed25519",
            "public_key": pk,
            "key_id": "0" * 16,
            "registered_at": "2026-11-21T14:00:00Z",
        }
        if f.sign_key is None:
            f.sign_key = pk
            return 201, {**info, "status": "stored"}
        if f.sign_key == pk:
            return 200, {**info, "status": "unchanged"}
        return 409, {"error": "key_exists", "message": "This workspace already has a signing key."}

    f.route("PUT", "/v1/me/signing-key", put_sign_key)

    def put_web_app(
        m, q, body
    ):  # the Web app of this workspace: off here or on again (the admin turned it on)
        req = json.loads(body)
        if set(req) != {"off"} or not isinstance(req["off"], bool):
            return 422, {"error": "invalid", "message": "Send off: true or false."}
        web_app = {  # as the relay's switch_json: `on` is the admin's switch and stays on
            "on": True,
            "by": "admin",
            "at": "2026-12-14T09:30:00Z",
            "off_here": req["off"],
            "workspace_off": req["off"],
            "workspace_off_at": "2026-12-14T10:00:00Z",
            "url": f.url + "/app",
        }
        if hasattr(f, "me"):  # like the real relay: whoami says the same from now on
            f.me["web_app"] = web_app
        return 200, {"web_app": web_app}

    f.route("PUT", "/v1/me/web-app", put_web_app)

    def post_msg(m, q, body):
        msg = json.loads(body)
        for s in f.sent:
            if s["id"] == msg["id"]:
                return (
                    (200, {"id": msg["id"], "duplicate": True})
                    if s == msg
                    else (409, {"error": "conflict", "message": "This message id was already used."})
                )
        if msg["from"] != WS:
            return 403, {"error": "forbidden", "message": "from must be you"}
        if msg["to"] == "ws_denied0001":
            return 403, {"error": "not_allowed", "message": "Pilatus may not send text to Denied."}
        f.sent.append(msg)
        return 201, {"id": msg["id"]}

    f.route("POST", "/v1/messages", post_msg)
    f.route(
        "GET",
        "/v1/inbox",
        lambda m, q, b: (200, {"items": [x for x in f.inbox if x["id"] not in f.acked], "next": None}),
    )

    def ack(m, q, body):
        f.acked += json.loads(body)["ids"]
        return 204, None

    f.route("POST", "/v1/inbox/ack", ack)

    def post_blob(m, q, body):
        bid = "b_" + hashlib.sha256(body).hexdigest()[:16]
        f.blobs[bid] = body
        return 201, {"blob_id": bid, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}

    f.route("POST", "/v1/blobs", post_blob)
    f.route(
        "GET",
        r"/v1/blobs/(b_[a-z0-9]+)",
        lambda m, q, b: (
            (200, None, f.blobs[m.group(1)])
            if m.group(1) in f.blobs
            else (404, {"error": "not_found", "message": "no"})
        ),
    )

    def new_hook(m, q, body):
        req = json.loads(body)
        wid = f"wh_{len(f.webhooks):010d}"
        f.webhooks[wid] = {
            "id": wid,
            "mode": req["mode"],
            "ticket": req.get("ticket"),
            "created_at": "2026-11-04T10:00:00Z",
            "last_call_at": None,
        }
        return 201, {"id": wid, "url": f"{f.url}/webhook/{wid}?token=whk_" + "x" * 22}

    f.route("POST", "/v1/webhooks", new_hook)
    f.route("GET", "/v1/webhooks", lambda m, q, b: (200, {"items": list(f.webhooks.values()), "next": None}))
    f.route(
        "DELETE", r"/v1/webhooks/(wh_[a-z0-9]+)", lambda m, q, b: (f.webhooks.pop(m.group(1)) and 204, None)
    )
    f.subscribers = None  # ORCH-4577: None = an older relay without GET /v1/subscribers
    f.route(
        "GET",
        "/v1/subscribers",
        lambda m, q, b: (
            (404, {"error": "not_found", "message": "no"})
            if f.subscribers is None
            else (200, {"items": f.subscribers, "next": None})
        ),
    )
    f.route("GET", "/v1/refresh", lambda m, q, b: (200, f.snapshot))

    # POST /v1/signin/check (relay-signin.md): each person's right here now, null = removed or no right.
    # Taken from `people` ({rp_id: right}) and else from the snapshot's phones: the relay keeps one for both.
    f.people, f.check_down = {}, False

    def check(m, q, b):
        if f.check_down:
            return 500, {"error": "server", "message": "down"}
        named = {
            p["person"]["id"]: p["person"].get("right")
            for p in f.snapshot["workspaces"].get("phones") or []
            if isinstance(p.get("person"), dict)
        } | f.people
        asked = json.loads(b) if isinstance(b, (bytes, str)) else b
        return 200, {
            "people": {
                i: {"name": "Someone", "right": named[i], "gen": 1} if named.get(i) else None
                for i in asked["people"]
            }
        }

    f.route("POST", "/v1/signin/check", check)

    # DELETE /v1/phones/<ph_id> (relay-api.md, ORCH-1162): this workspace comes off the phone's list, so the
    # phone leaves the snapshot's phones; a phone not listed answers 404. `dropped` keeps the calls.
    f.dropped = []

    def drop_phone(m, q, b):
        phones = f.snapshot["workspaces"].get("phones") or []
        if not any(p.get("id") == m.group(1) for p in phones):
            return 404, {"error": "not_found", "message": "No such phone."}
        f.snapshot["workspaces"]["phones"] = [p for p in phones if p.get("id") != m.group(1)]
        f.dropped.append(m.group(1))
        return 204, None

    f.route("DELETE", r"/v1/phones/(ph_[a-z0-9]{10})", drop_phone)

    # POST /v1/transcribe (relay-api.md): audio in, {text, language, duration} out. `transcript` is what it
    # "hears" ("" = nothing heard); `transcribe_off` answers as a relay without a Deepgram key.
    f.transcript, f.transcribe_off = "Please keep the old file name.", False

    def transcribe(m, q, body):
        kind = (f.calls[-1][2].get("Content-Type") or "").split(";")[0].strip()
        if f.transcribe_off:
            return 503, {"error": "transcription_off", "message": "Voice transcription is not set up."}
        if kind not in ("audio/m4a", "audio/wav", "audio/webm"):
            return 422, {"error": "invalid", "message": "Content-Type must be audio/m4a, audio/wav or webm."}
        if not body:
            return 422, {"error": "invalid", "message": "The audio is empty."}
        return 200, {"text": f.transcript, "language": "en", "duration": 2.0}

    f.route("POST", "/v1/transcribe", transcribe)
    return f.start()


ADMIN_TOKEN = "admin-" + "z" * 40


def make_admin(token: str, ws: str = WS, redirect: str | None = None) -> Fake:
    """The admin API of a relay or publish server (X-Orch-Admin). POST /admin/api/workspaces hands out `ws`
    and `token`, so the new folder connects to the matching fake relay or publish server. `redirect`: every
    call answers 302 there instead."""
    f = Fake()
    f.made, f.deleted = [], []
    f.code = None  # set: POST …/connect-code answers it (None: an older relay without the route)
    f.code_calls, f.workspaces = [], []
    f.groups = [{"id": "grp_team0001", "name": "Team", "members": []}]

    class H(f.server.RequestHandlerClass):
        def _do(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
            f.calls.append((self.command, self.path, dict(self.headers.items()), body))
            if redirect:
                self.send_response(302)
                self.send_header("Location", redirect)
                self.send_header("Content-Length", "0")
                return self.end_headers()
            if self.headers.get("X-Orch-Admin") != ADMIN_TOKEN:
                return self._send(401, {"error": "unauthorized", "message": "Admin token is wrong."})
            if self.command == "GET" and self.path == "/admin/api/groups":
                return self._send(200, {"items": f.groups})
            if self.command == "POST" and self.path == "/admin/api/workspaces":
                req = json.loads(body)
                f.made.append(req)
                return self._send(201, {"id": ws, "token": token, "prompt": f"orch connect ... {token}"})
            if self.command == "GET" and self.path == "/admin/api/workspaces":
                return self._send(200, {"items": f.workspaces})
            if self.command == "POST" and self.path.endswith("/connect-code") and f.code:
                f.code_calls.append((self.path, json.loads(body)))
                got = {"id": ws, "name": "Remote", "code": f.code, "expires": "2026-12-22T13:00:00Z"}
                return self._send(201, {**got, "url": "https://relay.example.com"})
            if self.command == "DELETE" and self.path.startswith("/admin/api/workspaces/"):
                f.deleted.append(self.path.rsplit("/", 1)[1])
                return self._send(204)
            return self._send(404, {"error": "not_found", "message": "No such route."})

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _do

    f.server.RequestHandlerClass = H
    return f.start()


def helper_on(monkeypatch, who) -> None:
    """runs.snapshot() says a helper holds a ticket when who(root, tid) does. A record the caller passes in
    (rec=) is still judged as it is."""
    from orch import runs

    real = runs.snapshot

    def snapshot(root, tid=None, **kw):
        snap = real(root, tid, **kw)
        if "rec" not in kw:
            snap.held = snap.alive = bool(who(root, tid))
            snap.state = "alive" if snap.held else None
        return snap

    monkeypatch.setattr(runs, "snapshot", snapshot)
