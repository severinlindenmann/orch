"""Shared helpers for the e2e scenarios: process env, http, servers, workspaces, admin access."""
from __future__ import annotations

import io
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path


REGISTRY: dict[str, dict] = {}
V2_NEEDS_SERVERS = {"V2-P6", "V2-M1", "A22", "A23"}  # v2 scenarios that start the local relay/publish servers


def scenario(sid: str, slow: bool = False, local_only: bool = False):
    def deco(fn):
        if sid in REGISTRY:  # the second would replace the first, which then never runs (#6956)
            raise ValueError(f"two scenarios are called {sid}: give one of them a free id")
        REGISTRY[sid] = {"fn": fn, "slow": slow, "local_only": local_only}
        return fn

    return deco


class Fail(Exception):
    pass


class Skip(Exception):
    pass


def check(cond, msg: str) -> None:
    if not cond:
        raise Fail(msg)


# ---- http ------------------------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


class Resp:
    def __init__(self, status: int, headers: dict, body: bytes):
        self.status, self.headers, self.body = status, headers, body

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self):
        try:
            return json.loads(self.body)
        except ValueError:
            return None

    def __repr__(self):
        return f"<{self.status} {self.text[:120]}>"


def http(method: str, url: str, headers: dict | None = None, body=None, timeout: float = 60) -> Resp:
    h = dict(headers or {})
    data = None
    if isinstance(body, (dict, list)):
        data = json.dumps(body).encode()
        h.setdefault("Content-Type", "application/json")
    elif body is not None:
        data = body
    for attempt in range(4):  # the public edge has two proxy IPs and one is sometimes down: retry connect errors
        req = urllib.request.Request(url, data=data, method=method, headers=h)
        try:
            with _opener.open(req, timeout=timeout) as r:
                return Resp(r.status, {k.lower(): v for k, v in r.headers.items()}, r.read())
        except urllib.error.HTTPError as e:
            return Resp(e.code, {k.lower(): v for k, v in e.headers.items()}, e.read())
        except urllib.error.URLError as e:
            if attempt == 3 or not isinstance(e.reason, ConnectionRefusedError):
                raise
            time.sleep(1)


def page_signin(start_json: dict, addon: str) -> tuple[str, dict]:
    """Sign in to an orch page server the way a browser does: take the one-time sign-in link that
    `orch start --print-launch-url --json` printed for `addon`, hand its token to POST /session (what the page does
    with the `#launch=` fragment) and keep the session cookie and the page secret. Returns (base url, headers every
    later action sends: Origin, Sec-Fetch-Site, Cookie and X-Orch-Page). Without them an action is refused with
    'Sign in to do this' (the sign-in is the only check, from any computer)."""
    url = next((x["url"] for x in start_json.get("launch") or [] if x.get("addon") == addon), None)
    check(url and "#launch=" in url, f"orch start printed no sign-in link for {addon}: {start_json.get('launch')}")
    base, token = url.split("#launch=", 1)
    base = base.rstrip("/")
    r = http("POST", base + "/session", {"Origin": base, "Sec-Fetch-Site": "same-origin"}, {"token": token}, timeout=15)
    check(r.status == 200, f"sign-in at {addon} refused: {r.status} {r.body[:200]!r}")
    cookie = (r.headers.get("set-cookie") or "").split(";", 1)[0]
    secret = (r.json() or {}).get("secret")
    check(cookie and secret, f"sign-in at {addon} gave no session (cookie {bool(cookie)}, secret {bool(secret)})")
    return base, {"Origin": base, "Sec-Fetch-Site": "same-origin", "Cookie": cookie, "X-Orch-Page": secret}


def dashboard_signin(e, ws, base: str) -> dict:
    """Sign in to a dashboard that was started without `orch start` (`orch dashboard serve`), the way `orch login`
    does for a person: a one-time launch token in the key folder (written by this install's own Python, as the
    harness plays the person), spent by POST /session as the page does with `#launch=`. The standing /go/ bookmark is
    retired (ORCH-3034). Returns the signed-in headers; every data read needs them, on this computer's own address
    too (ORCH-481)."""
    code = ("import sys; from pathlib import Path; from orch import pagelaunch; "
            "print(pagelaunch.write_launch_token(Path(sys.argv[1]), 'dashboard') or '')")
    rc, out, err = e.sh([tool_python(e.bin), "-c", code, str(ws)])
    token = out.strip()
    check(rc == 0 and token, f"no one-time sign-in for the dashboard: {(err or out)[-200:]}")
    return page_signin({"launch": [{"addon": "dashboard", "url": base.rstrip("/") + "/#launch=" + token}]}, "dashboard")[1]


def free_port(used: set[int]) -> int:
    for _ in range(500):
        p = random.randint(18000, 18999)
        if p in used:
            continue
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
            except OSError:
                continue
        used.add(p)
        return p
    raise RuntimeError("no free port in 18000-18999")


def wait_for(fn, secs: float = 30, step: float = 0.1):
    """Wait for a condition with a time limit: fn's first truthy value, or None after secs. Use this instead of a
    fixed sleep (a fixed sleep is slow on a fast machine and too short on a loaded runner)."""
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return None


def wait_http(url: str, secs: float = 30) -> bool:
    end = time.time() + secs
    while time.time() < end:
        try:
            if http("GET", url, timeout=3).status == 200:
                return True
        except OSError:
            pass
        time.sleep(0.3)
    return False


def tar_gz(files: dict[str, str | bytes], extra=None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, content in files.items():
            raw = content.encode() if isinstance(content, str) else content
            ti = tarfile.TarInfo(name)
            ti.size = len(raw)
            ti.mode = 0o644
            t.addfile(ti, io.BytesIO(raw))
    return buf.getvalue()


# ---- admin access (local: direct, live: through ssh on the VPS) -------------------------------------


class Admin:
    """Calls an admin API. direct: http to the admin port. ssh: curl on the VPS, token read there (never printed)."""

    def __init__(self, base: str, token: str | None = None, ssh: dict | None = None):
        self.base, self.token, self.ssh = base.rstrip("/"), token, ssh  # ssh = {cmd, tokenfile}

    def call(self, method: str, path: str, body=None, raw: bytes | None = None) -> Resp:
        if self.ssh is None:
            return http(method, self.base + path, {"X-Orch-Admin": self.token or ""}, raw if raw is not None else body)
        payload = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        ct = "" if raw is not None or body is None else "-H 'Content-Type: application/json'"
        remote = (
            f"sudo sh -c 'T=$(cat {self.ssh['tokenfile']}); curl -s -o /dev/stdout -w \"\\n%{{http_code}}\" "
            f"-X {method} -H \"X-Orch-Admin: $T\" {ct} --data-binary @- {self.base}{path}'"
        )
        p = subprocess.run([*self.ssh["cmd"], remote], input=payload, capture_output=True, timeout=120)
        out = p.stdout
        if p.returncode != 0 or b"\n" not in out:
            raise Fail(f"ssh admin call failed: {p.stderr.decode()[-200:]}")
        data, _, code = out.rpartition(b"\n")
        return Resp(int(code), {}, data)


# ---- local servers ---------------------------------------------------------------------------------


class Server:
    def __init__(self, name: str, pub: str, admin: str, admin_api: Admin, proc=None, data: Path | None = None):
        self.name, self.url, self.admin_url, self.admin, self.proc, self.data = name, pub, admin, admin_api, proc, data


def start_local(e, tmp: Path, bins: dict, used: set[int]) -> tuple[Server, Server]:
    env = {"PATH": e.path, "HOME": str(tmp / "home"), "LANG": "C.UTF-8"}
    tok_p, tok_r = "p" * 8 + os.urandom(16).hex(), "r" * 8 + os.urandom(16).hex()
    # publish
    pp, pa = free_port(used), free_port(used)
    lo = free_port(used)
    pd = tmp / "publish-data"
    pd.mkdir()
    pub_env = {**env, "ORCH_PUBLISH_DATA_DIR": str(pd), "ORCH_PUBLISH_LISTEN": f"127.0.0.1:{pp}",
               "ORCH_PUBLISH_ADMIN_LISTEN": f"127.0.0.1:{pa}", "ORCH_PUBLISH_ADMIN_TOKEN": tok_p,
               "ORCH_PUBLISH_PUBLIC_ORIGIN": f"http://127.0.0.1:{pp}", "ORCH_PUBLISH_MAX_FILE_MB": "2",
               "ORCH_PUBLISH_APP_PORTS": f"{lo}-{lo}"}
    # app ports: need a small free range; find 10 consecutive free ports
    base = None
    for _ in range(200):
        b = random.randint(18000, 18980)
        if all(p not in used for p in range(b, b + 10)):
            ok = True
            for p in range(b, b + 10):
                with socket.socket() as s:
                    try:
                        s.bind(("127.0.0.1", p))
                    except OSError:
                        ok = False
                        break
            if ok:
                base = b
                break
    used.update(range(base, base + 10))
    pub_env["ORCH_PUBLISH_APP_PORTS"] = f"{base}-{base + 9}"
    log = open(tmp / "publish.log", "w")
    pproc = subprocess.Popen([bins["publish"]], env=pub_env, stdout=log, stderr=log, cwd=tmp)
    e.pids.append(pproc.pid)
    # relay
    rp, ra = free_port(used), free_port(used)
    rd = tmp / "relay-data"
    rd.mkdir()
    (tmp / "relay-master.key").write_bytes(os.urandom(32))
    rel_env = {**env, "ORCH_RELAY_DATA_DIR": str(rd), "ORCH_RELAY_MASTER_KEY_FILE": str(tmp / "relay-master.key"),
               "ORCH_RELAY_LISTEN": f"127.0.0.1:{rp}", "ORCH_RELAY_ADMIN_LISTEN": f"127.0.0.1:{ra}",
               "ORCH_RELAY_ADMIN_TOKEN": tok_r, "ORCH_RELAY_PUBLIC_ORIGIN": f"http://127.0.0.1:{rp}",
               "ORCH_RELAY_TEST_PUSH_LOOPBACK": "1"}  # subscriber push to a scenario's own receiver (R16)
    rlog = open(tmp / "relay.log", "w")
    rproc = subprocess.Popen([bins["relay"]], env=rel_env, stdout=rlog, stderr=rlog, cwd=tmp)
    e.pids.append(rproc.pid)
    pub = Server("publish", f"http://127.0.0.1:{pp}", f"http://127.0.0.1:{pa}", Admin(f"http://127.0.0.1:{pa}", tok_p), pproc, pd)
    rel = Server("relay", f"http://127.0.0.1:{rp}", f"http://127.0.0.1:{ra}", Admin(f"http://127.0.0.1:{ra}", tok_r), rproc, rd)
    pub.env = pub_env  # kept so P12 can start a second one with the normal file limit
    rel.env = rel_env  # kept so a harness can stop and restart the relay (V3-SIM)
    for s in (pub, rel):
        if not wait_http(s.url + "/health"):
            raise Fail(f"{s.name} did not start; see {tmp}/{s.name}.log")
    return pub, rel


EXTRA_ROOTS: list[Path] = []  # folders outside the run's temp root that a scenario made (the Factory workspaces); LEAK checks them too


def orch_processes_under(roots) -> list[tuple[int, str]]:
    """(pid, command) of every add-on process (`-m orch_...`) that belongs to one of the folders: its command line
    names the folder (--dir), or its working folder is inside it (a folder already deleted still shows by the command)."""
    roots = [str(Path(r)) for r in roots]
    out = subprocess.run(["ps", "-axo", "pid,command"], capture_output=True, text=True).stdout
    found = []
    for ln in out.splitlines():
        pid_s, _, cmd = ln.strip().partition(" ")
        if " -m orch_" not in cmd or not pid_s.isdigit():
            continue
        if any(r in cmd for r in roots):
            found.append((int(pid_s), cmd))
            continue
        lsof = subprocess.run([shutil.which("lsof") or "/usr/sbin/lsof", "-a", "-d", "cwd", "-p", pid_s, "-Fn"],
                              capture_output=True, text=True).stdout
        cwd = next((x[1:] for x in lsof.splitlines() if x.startswith("n")), "")
        if cwd and any(cwd == r or cwd.startswith(r + os.sep) for r in roots):
            found.append((int(pid_s), cmd))
    return found


def end_processes(pids) -> None:
    import signal
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        time.sleep(0.5)


def kill_group(p: subprocess.Popen) -> None:
    """End a process started with start_new_session=True and everything it started (orch runs add-ons as children)."""
    import signal
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
        except OSError:
            return
        try:
            p.wait(5)
            break
        except subprocess.TimeoutExpired:
            pass
    try:
        os.killpg(p.pid, signal.SIGKILL)  # anything left in the group after the parent went
    except OSError:
        pass


# ---- text helpers ----------------------------------------------------------------------------------


def strip_ansi(s: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", s)


def tool_python(bin_dir: Path) -> str:
    shim = (bin_dir / "orch").resolve()
    first = shim.read_text(errors="replace").splitlines()[0]
    check(first.startswith("#!"), f"orch shim has no shebang: {first[:80]!r}")
    return first[2:].strip().split()[0]


PERSON_PW = "correct horse battery staple"
_PEOPLE: dict[str, dict] = {}  # person id -> what they sign in with (only people these scenarios made)


def totp(secret: bytes, step: int) -> str:
    """RFC 6238 (SHA-1, 6 digits, 30 s): the code an authenticator app shows for `step`."""
    import hmac

    h = hmac.new(secret, step.to_bytes(8, "big"), "sha1").digest()
    o = h[-1] & 15
    return f"{(int.from_bytes(h[o:o + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


def form_post(url: str, origin: str, fields: dict, cookie: str | None = None, headers: dict | None = None) -> Resp:
    """A browser form post. `.cookies` keeps every Set-Cookie header (urllib folds them)."""
    import http.client as httpc
    import urllib.parse as up

    u = up.urlsplit(url)
    conn = (httpc.HTTPSConnection if u.scheme == "https" else httpc.HTTPConnection)(u.hostname, u.port, timeout=30)
    h = {"Origin": origin, "Content-Type": "application/x-www-form-urlencoded", **(headers or {})}
    if cookie:
        h["Cookie"] = cookie
    conn.request("POST", u.path, body=up.urlencode(fields), headers=h)
    r = conn.getresponse()
    out = Resp(r.status, {k.lower(): v for k, v in r.getheaders()}, r.read())
    out.cookies = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
    conn.close()
    return out


def add_person(e, name: str, rights: dict) -> str:
    """A person the admin adds and who sets up a password and an authenticator with their setup link, as a browser
    does it (ORCH-4140). Returns the person's id; `_PEOPLE` keeps what they sign in with."""
    import base64

    r = e.rel.admin.call("POST", "/admin/api/people", {"name": name, "workspaces": rights})
    check(r.status == 201, f"the admin adds {name}: {r}")
    pid = r.json()["id"]
    e.cleanup.append(lambda: e.rel.admin.call("DELETE", f"/admin/api/people/{pid}"))
    token = r.json()["setup_url"].split("#", 1)[1]
    h = {"Origin": e.rel.url}
    st = http("POST", e.rel.url + "/signin/setup/start", h, {"token": token})
    check(st.status == 200, f"{name}'s setup start: {st}")
    key = st.json()["key"].replace(" ", "").upper()
    secret = base64.b32decode(key + "=" * (-len(key) % 8))
    step = int(time.time() // 30) - 1
    fin = http("POST", e.rel.url + "/signin/setup/finish", h,
               {"token": token, "password": PERSON_PW, "code": totp(secret, step)})
    check(fin.status == 200, f"{name}'s setup finish: {fin}")
    _PEOPLE[pid] = {"name": name, "password": PERSON_PW, "secret": secret.hex(), "used": step,
                    "recovery": list(fin.json().get("recovery_codes") or [])}
    return pid


def next_code(cred: dict) -> str:
    """A code the relay takes now: the authenticator's of a step not used yet, else a recovery code."""
    step = int(time.time() // 30)
    if step > cred["used"]:
        cred["used"] = step
        return totp(bytes.fromhex(cred["secret"]), step)
    return cred["recovery"].pop(0)


class Phone:
    """A signed-in phone: `id`, `token`, the `person` it belongs to and what the sign-in answered (`json`)."""

    def __init__(self, person: str, j: dict):
        self.person, self.json = person, j
        self.id, self.token = j["phone_id"], j["token"]


def sign_in_phone(e, name: str, ws_ids, *, right: str = "owner", person: str | None = None,
                  public_key: str | None = None) -> Phone:
    """A phone signs in with its person's relay account, the way the app does it (ORCH-6954): start with a PKCE
    challenge, the relay's own pages (password, then the code), back to the app with a one-time code, the token.
    Makes a person with `right` ("owner" or "member") on `ws_ids`, or takes `person`, one made before."""
    import base64
    import hashlib
    import secrets as _s
    import urllib.parse as up

    # A person's name is unique on the relay; scenarios use the same label for several phones (ORCH-4558).
    if person is None:
        person = add_person(e, f"{name} person {_s.token_hex(3)}", {w: right for w in ws_ids})
    cred = _PEOPLE[person]
    # The relay takes 10 sign-in starts an hour from one address. Behind a proxy on this computer it reads the
    # address from X-Forwarded-For, so each phone here comes from its own.
    h = {"X-Forwarded-For": f"198.51.100.{random.randint(1, 254)}"}
    verifier, state = _s.token_urlsafe(32), _s.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    r = http("POST", e.rel.url + "/v1/phone/signin", h,
             {"code_challenge": challenge, "code_challenge_method": "S256", "state": state, "name": name})
    check(r.status == 201, f"{name}: sign-in start: {r}")
    page = e.rel.url + up.urlsplit(r.json()["url"]).path
    p = form_post(page + "/password", e.rel.url, {"name": cred["name"], "password": cred["password"]}, headers=h)
    check(p.status == 303, f"{name}: the password page: {p}")
    cookie = next(c.split(";")[0] for c in p.cookies if c.startswith("orch_signin_f"))
    c = form_post(page + "/code", e.rel.url, {"code": next_code(cred)}, cookie, h)
    check(c.status == 303, f"{name}: the code page: {c}")
    to = c.headers.get("location", "")
    check(to.startswith("orch://signin/back?"), f"{name}: the sign-in goes back to the app: {to[:40]}")
    q = dict(up.parse_qsl(up.urlsplit(to).query))
    check(q.get("state") == state, f"{name}: the state comes back")
    body = {"code": q["code"], "code_verifier": verifier}
    if public_key:
        body["public_key"] = public_key
    t = http("POST", e.rel.url + "/v1/phone/signin/token", h, body)
    check(t.status == 201, f"{name}: the token: {t}")
    again = http("POST", e.rel.url + "/v1/phone/signin/token", h, body)
    check(again.status in (400, 401, 403, 404, 410), f"a sign-in code works twice: {again.status}")
    out = Phone(person, t.json())
    e.cleanup.append(lambda: e.rel.admin.call("DELETE", f"/admin/api/phones/{out.id}"))
    return out


def signin_info(e, person: str) -> dict:
    """What the app's own test needs to sign in on the relay's page (ctl/info.json): address, name, password and
    the authenticator's key. Only for people these scenarios made on a throwaway relay."""
    c = _PEOPLE[person]
    return {"address": e.rel.url, "name": c["name"], "password": c["password"], "secret": c["secret"],
            "recovery": c["recovery"], "person": person}
