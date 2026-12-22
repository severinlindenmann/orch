"""End to end over two relays (ORCH-3386): two orch-relay programs, one workspace on each, the real `orch` commands.

    cd relay && cargo build
    cd ../workspace && uv run python ../relay/tests/partners-e2e/walk.py [path/to/orch-relay]

Everything (homes, workspaces, relay data) lives in one temp folder and only loopback ports are used. It shows that a
text passes only while both admins have the link on, that it lands on the right ticket, and that a text that did not
arrive is said on its ticket. Exit 0 = every check passed. HOLD=1 leaves the relays running until Enter, to look at
their admin pages.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
BIN = Path(sys.argv[1] if len(sys.argv) > 1 else REPO / "relay/target/debug/orch-relay").resolve()
ok = 0


def check(what: str, good: bool, more: object = "") -> None:
    global ok
    print(("PASS  " if good else "FAIL  ") + what, "" if good else more, flush=True)
    if not good:
        raise SystemExit(1)
    ok += 1


def port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Relay:
    def __init__(self, tmp: Path, name: str):
        self.dir = tmp / f"relay-{name}"
        self.dir.mkdir()
        (self.dir / "master.key").write_bytes(secrets.token_bytes(32))
        self.admin = secrets.token_hex(24)
        self.pub, self.adm = f"http://127.0.0.1:{port()}", f"http://127.0.0.1:{port()}"
        self.name, self.log = name, open(self.dir / "log", "wb")
        self.start()

    def start(self) -> None:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.dir),
            "ORCH_RELAY_DATA_DIR": str(self.dir / "data"),
            "ORCH_RELAY_MASTER_KEY_FILE": str(self.dir / "master.key"),
            "ORCH_RELAY_LISTEN": self.pub[7:],
            "ORCH_RELAY_ADMIN_LISTEN": self.adm[7:],
            "ORCH_RELAY_ADMIN_TOKEN": self.admin,
            "ORCH_RELAY_PUBLIC_ORIGIN": self.pub,
            "ORCH_RELAY_TEST_PARTNER_LOOPBACK": "1",
        }
        self.proc = subprocess.Popen([str(BIN)], env=env, stdout=self.log, stderr=self.log)
        for _ in range(100):
            try:
                urllib.request.urlopen(self.pub + "/health", timeout=2).read()
                return
            except OSError:
                time.sleep(0.1)
        raise SystemExit(f"relay {self.name} did not start: {(self.dir / 'log').read_text()}")

    def stop(self) -> None:
        self.proc.terminate()
        self.proc.wait(10)

    def api(self, path: str, body: dict | None = None, method: str | None = None) -> dict:
        r = urllib.request.Request(
            f"{self.adm}/admin/api{path}",
            json.dumps(body or {}).encode() if method != "GET" else None,
            {"X-Orch-Admin": self.admin, "Content-Type": "application/json"},
            method=method or "POST",
        )
        try:
            with urllib.request.urlopen(r, timeout=15) as a:
                return json.loads(a.read() or b"null") or {}
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{self.name} {path}: {e.code} {e.read().decode()}") from None


class Workspace:
    def __init__(self, tmp: Path, relay: Relay, name: str):
        self.home, self.dir = tmp / f"home-{name}", tmp / f"ws-{name}"
        self.home.mkdir()
        self.dir.mkdir()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "ORCH_HOME": str(self.home / "orch"),
            "ORCH_HOME_STRICT": "1",
            "PYTHONPATH": str(REPO / "workspace/src"),
        }
        made = relay.api("/workspaces", {"name": name, "description": "", "tags": []})
        self.id, self.relay = made["id"], relay
        self.orch("init", "--yes")
        self.orch("addon", "add", "relay", "--yes")
        self.orch("relay", "connect", relay.pub, "--workspace", self.id, "--token", made["token"])

    def run(self, *args: str) -> tuple[int, str]:
        r = subprocess.run(
            [sys.executable, "-m", "orch", *args],
            cwd=self.dir,
            env=self.env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )
        return r.returncode, r.stdout + r.stderr

    def orch(self, *args: str) -> str:
        code, out = self.run(*args)
        if code:
            args = [x if not x.startswith("orn_") else "(token)" for x in args]
            raise SystemExit(f"orch {' '.join(args)}: exit {code}\n{out}")
        return out

    def ticket(self, title: str) -> str:
        return re.search(r"t_[a-z0-9]{6}", self.orch("ticket", "new", title, "--json")).group(0)

    def history(self, tid: str) -> str:
        return json.dumps(json.loads(self.orch("ticket", "show", tid, "--json")), ensure_ascii=False)

    def requests(self) -> list[dict]:
        rows = json.loads(self.orch("ticket", "list", "--json"))
        rows = rows if isinstance(rows, list) else rows.get("tickets") or rows.get("items")
        return [t for t in rows if str(t.get("title", "")).startswith("From ")]


def until(what: str, fn) -> None:
    for _ in range(40):
        if fn():
            return check(what, True)
        time.sleep(0.25)
    check(what, False)


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="orch-partners-"))
    print("folder:", tmp)
    a = Relay(tmp, "Severin")
    b = Relay(tmp, "Acme")
    try:
        walk(tmp, a, b)
        print(f"\nALL PASS: {ok} checks")
        if os.environ.get("HOLD"):
            print(json.dumps({r.name: {"admin": r.adm, "token": r.admin} for r in (a, b)}), flush=True)
            sys.stdin.readline()
    finally:
        for r in (a, b):
            if r.proc.poll() is None:
                r.stop()


def walk(tmp: Path, a: Relay, b: Relay) -> None:
    sales, buying = Workspace(tmp, a, "Sales"), Workspace(tmp, b, "Procurement")
    inv = a.api("/partners/invites", {"label": "Acme"})
    ib = b.api("/partners/accept", {"invite": inv["text"]})["id"]
    ia = a.api("/partners", method="GET")["items"][0]["id"]
    a.api(f"/partners/{ia}/confirm")
    check("both admins confirmed the codes", b.api(f"/partners/{ib}/confirm")["shown"] == "connected")

    offer = sales.ticket("Offer for Acme")
    # 1. no link
    code, out = sales.run("relay", "send", buying.id, "No link yet", "--ticket", offer)
    check("no link: the text is refused", code != 0, out)
    # 2. one side only
    link = a.api(f"/partners/{ia}/links", {"workspace": sales.id, "send": True, "receive": True})
    check("A shared Sales, B's admin has not answered", link["state"] == "waiting_them", link)
    code, out = sales.run("relay", "send", buying.id, "One-sided", "--ticket", offer)
    check("one-sided link: the text is refused", code != 0, out)
    # 3. B answers with "we send only": A still may not send
    path = f"/partners/{ib}/links/{link['id']}"
    b.api(path, {"workspace": buying.id, "send": True, "receive": False})
    sales.orch("relay", "refresh")
    name = f"{b.pub[7:]} · Procurement"  # a relay without a name shows its address
    code, out = sales.run("relay", "send", name, "Wrong direction", "--ticket", offer)
    check("B lets nothing in: the text is refused, with why", code != 0 and "does not let texts in" in out, out)
    buying.orch("relay", "inbox")
    check("nothing of the three reached B's workspace", buying.requests() == [])
    # 4. both sides on
    b.api(path, {"send": True, "receive": True})
    sales.orch("relay", "refresh")
    out = sales.orch("relay", "send", name, "Is 41 200 CHF fine?", "--ticket", offer, "--json")
    mid = json.loads(out)["id"]

    def arrived():
        buying.orch("relay", "inbox")
        return buying.requests()

    until("both on: the text becomes a request in B's workspace", arrived)
    req = buying.requests()[0]
    check("it names the sender's company", req["title"].startswith(f"From {a.pub[7:]} · Sales: Is 41 200"), req["title"])
    seen = buying.history(req["id"])
    check("our ticket's title did not travel", "Offer for Acme" not in seen)
    buying.orch("relay", "send", f"{a.pub[7:]} · Sales", "Yes, send it.", "--ticket", req["id"], "--reply-to", mid)

    def back():
        sales.orch("relay", "inbox")
        return f"Message from {name}: Yes, send it." in sales.history(offer)

    until("the answer lands on the right ticket in A's workspace", back)
    other = sales.ticket("Something else")
    check("and on no other", "Yes, send it." not in sales.history(other) and not sales.requests())
    # 5. B's relay is away, A's admin switches off: the waiting text ends and its ticket says so
    b.stop()
    sales.orch("relay", "send", name, "Still there?", "--ticket", offer)
    a.api(f"/partners/{ia}/links/{link['id']}", {"send": False, "receive": False})

    def told():
        sales.orch("relay", "inbox")
        return "Not delivered" in sales.history(offer)

    until("switched off while it waited: its ticket says Not delivered", told)
    b.start()
    code, out = buying.run("relay", "send", sales.id, "Hello?", "--ticket", req["id"])
    # B does not know yet: it takes the text, A's relay refuses it, and B's ticket hears it
    if code == 0:

        def refused():
            buying.orch("relay", "inbox")
            return "Not delivered" in buying.history(req["id"])

        until("A is off, B does not know yet: refused by A's relay, B's ticket says so", refused)
    else:
        check("A is off: B's relay refuses the text", "off" in out or "let" in out, out)
    if os.environ.get("HOLD"):  # something to look at on the pages
        a.api(f"/partners/{ia}/links/{link['id']}", {"send": True, "receive": True})
        for n in ("Support", "Engineering"):
            w = b.api("/workspaces", {"name": n, "description": "", "tags": []})
            print("workspace for the page:", w["id"])


if __name__ == "__main__":
    main()
