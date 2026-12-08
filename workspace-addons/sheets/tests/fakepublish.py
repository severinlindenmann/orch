"""A small stand-in for a publish server in one test process (ORCH-3173): enough of `orch publish app|env set|
settings|delete` and of the app proxy to run the real shared-sheet bundle behind a private link.

Like publish (contracts/publish-api.md, apps.rs): `/a/<name>/?token=<view token>` answers 302 to the secret address
`/a/<name>/~<cap>/`; under it every request goes to the app with the path after the cap; a wrong cap or token answers
the HTML "This app is private" page (401); Authorization reaches the app only as a Bearer value without orp_/apv_;
a new view token makes a new cap. The real server is used in the end-to-end test of ticket F."""

from __future__ import annotations

import http.client
import importlib.util
import json
import secrets
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class FakePublish:
    def __init__(self, tmp: Path, monkeypatch):
        self.tmp, self.mp = tmp, monkeypatch
        self.apps: dict[str, dict] = {}
        self.calls: list[list[str]] = []
        self.stdin: list[str] = []
        self.refs: list[list[str]] = []
        self.refuse_delete = False
        self.proxy = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.proxy.daemon_threads = True
        threading.Thread(target=self.proxy.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.proxy.server_address[1]}"

    def close(self):
        for a in self.apps.values():
            a["server"].shutdown()
            a["server"].server_close()
        self.proxy.shutdown()
        self.proxy.server_close()

    # ---- orch publish ... (through orchcli._run) ----

    def run(self, argv, **kw):
        args = [a for a in argv if a != "--json"]
        if "--by" in args:
            i = args.index("--by")
            del args[i : i + 2]
        i = next(n for n, a in enumerate(args) if a in ("publish", "ref"))
        args = args[i:]
        self.calls.append(args)
        if kw.get("input"):
            self.stdin.append(kw["input"])
        try:
            out = self._do(args, kw.get("input") or "")
        except LookupError as e:
            return subprocess.CompletedProcess(argv, 2, json.dumps({"error": str(e)}), "")
        return subprocess.CompletedProcess(argv, 0, json.dumps(out), "")

    def _do(self, args, stdin):
        if args[0] == "ref":
            self.refs.append(args)
            return {"ok": True}
        sub = args[1]
        if sub == "app":
            return self._deploy(Path(args[2]))
        if sub == "env":
            app = self.apps.get(args[3])
            if app is None:
                raise LookupError("No app with that name here.")
            if args[2] == "unset":
                app["env"].pop(args[4], None)
                self.mp.delenv(args[4], raising=False)
                return {"name": args[3], "vars": [{"name": n} for n in app["env"]]}
            app["env"][args[4]] = stdin
            self.mp.setenv(args[4], stdin)  # the app (in this process) reads its variables per request
            return {"name": args[3], "vars": [{"name": n} for n in app["env"]], "status": "running"}
        if sub == "settings":
            app = self.apps.get(args[2])
            if app is None:
                raise LookupError("No app with that name here.")
            if "--new-token" in args or "--private" in args:
                app["token"], app["cap"] = "apv_" + secrets.token_urlsafe(24), secrets.token_hex(16)
            return {"name": args[2], "link": self._link(args[2]), "expires_at": "2027-03-05T00:00:00Z"}
        if sub == "list":
            return {"files": [], "apps": [{"name": n} for n in self.apps]}
        if sub == "delete":
            if self.refuse_delete:
                raise LookupError("Publish can't be reached right now.")
            app = self.apps.pop(args[2], None)
            if app is None:
                raise LookupError("No app with that name here.")
            app["server"].shutdown()
            app["server"].server_close()
            return {"ok": True}
        raise LookupError(f"fake publish: {args}")

    def _link(self, name):
        return f"{self.base}/a/{name}/?token={self.apps[name]['token']}"

    def _deploy(self, folder: Path):
        toml = (folder / "app.toml").read_text()
        name = toml.split('name = "', 1)[1].split('"', 1)[0]
        code = self.tmp / "apps" / name / "code"
        shutil.copytree(folder, code)
        data = self.tmp / "apps" / name / "data"
        data.mkdir()
        self.mp.setenv("DATA_DIR", str(data))
        sys.path.insert(0, str(code))
        spec = importlib.util.spec_from_file_location(f"sheetapp_{name.replace('-', '_')}", code / "main.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.path.remove(str(code))
        mod.setup()
        server = ThreadingHTTPServer(("127.0.0.1", 0), mod.Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.apps[name] = {
            "mod": mod,
            "server": server,
            "port": server.server_address[1],
            "token": "apv_" + secrets.token_urlsafe(24),
            "cap": secrets.token_hex(16),
            "env": {},
            "code": code,
            "data": data,
        }
        return {
            "name": name,
            "url": f"{self.base}/a/{name}",
            "link": self._link(name),
            "status": "running",
            "auth": True,
            "expires_at": "2026-12-15T00:00:00Z",
        }

    # ---- the proxy ----

    def _handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _private(self):
                body = b"<!doctype html><p>This app is private</p>"
                self.send_response(401)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _any(self):
                path, _, query = self.path.partition("?")
                parts = path.split("/", 3)  # '', 'a', name, rest
                if len(parts) < 3 or parts[1] != "a" or parts[2] not in fake.apps:
                    return self._private()
                app = fake.apps[parts[2]]
                rest = parts[3] if len(parts) > 3 else ""
                if not rest.startswith("~"):
                    tok = dict(p.split("=", 1) for p in query.split("&") if "=" in p).get("token")
                    if tok != app["token"] or self.command != "GET":
                        return self._private()
                    self.send_response(302)
                    self.send_header("Location", f"/a/{parts[2]}/~{app['cap']}/{rest}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return None
                cap, _, inner = rest[1:].partition("/")
                if cap != app["cap"]:
                    return self._private()
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                headers = {}
                for k in ("Content-Type", "Authorization", "Accept"):
                    v = self.headers.get(k)
                    if v is None:
                        continue
                    if k == "Authorization" and (
                        not v.lower().startswith("bearer ") or "orp_" in v.lower() or "apv_" in v.lower()
                    ):
                        continue
                    headers[k] = v
                c = http.client.HTTPConnection("127.0.0.1", app["port"], timeout=30)
                c.request(self.command, "/" + inner + (f"?{query}" if query else ""), body, headers)
                r = c.getresponse()
                data = r.read()
                self.send_response(r.status)
                for k, v in r.getheaders():
                    if k.lower() not in (
                        "content-length",
                        "connection",
                        "transfer-encoding",
                        "date",
                        "server",
                    ):
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                c.close()
                return None

            do_GET = do_POST = _any

        return H


def env_clear(monkeypatch):
    for k in ("SHEET_EDIT_KEY", "SHEET_VIEW_KEY", "SHEET_HELPER_KEY", "DATA_DIR"):
        monkeypatch.delenv(k, raising=False)
