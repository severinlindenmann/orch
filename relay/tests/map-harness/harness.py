#!/usr/bin/env python3
"""Local harness for the relay admin Overview and its connections table (visual checks only, not part of `cargo test`).

Starts one real relay per scenario (seeded through the admin and public APIs, plus a few direct
`last_seen` / phone pairing updates in its SQLite file) and serves them behind one small proxy:

    python3 relay/tests/map-harness/harness.py --port 8790 --bin <orch-relay> [--web relay/web]

Open http://127.0.0.1:<port>/ for the index. A scenario link sets a cookie, so `/admin` and
`/admin/api/*` go to that scenario's relay. With `--web`, portal.html, style.css and kit.js are read
from disk on every request, so web edits show without a rebuild.

Everything lives in one temp folder (`--dir`, made with mktemp by the caller); delete it by its exact path.
"""

import argparse
import base64
import hashlib
import http.client
import http.server
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ADMIN_TOKEN = "harness-admin-" + "x" * 24  # throwaway, local only

PHONE = "Severin's iPhone"


def ws_names(n):
    base = [
        "Pilatus Workspace", "Reports", "Website", "Finance", "Design Studio", "Customer Support",
        "Research Lab", "Marketing", "Operations", "Mobile App", "Data Pipeline", "Legal",
        "Hiring", "Sales Desk", "Infrastructure", "Docs", "Partners", "Billing", "QA Team",
        "Analytics", "Security Review", "Events", "Content Team", "Product Planning", "Archive",
    ]
    return (base + [f"Project {i}" for i in range(len(base) + 1, n + 1)])[:n]


def ed25519_public():
    """A throwaway Ed25519 public key in base64url (the relay checks it is a real point), or None without openssl."""
    try:
        pem = subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519"], capture_output=True, check=True).stdout
        der = subprocess.run(["openssl", "pkey", "-pubout", "-outform", "DER"], input=pem, capture_output=True,
                             check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return base64.urlsafe_b64encode(der[-32:]).rstrip(b"=").decode()


def r(a, b, mf=True, tasks=False, start=False):
    return (a, b, mf, tasks, start)


# Scenario: workspaces, rules (index pairs), phones (name, [workspace idx], paired), offline idx -> hours ago,
# never-connected idx, unread per idx, pending-review idx.
SCENARIOS = {
    "empty": dict(title="Empty: no workspaces yet", n=0, rules=[], phones=[]),
    "s1": dict(title="S1: 1 workspace + 1 phone", n=1, rules=[], phones=[(PHONE, [0], True)]),
    "s2": dict(
        title="S2: 3 workspaces + 1 phone (like the owner's)", n=3,
        rules=[r(0, 1, tasks=True), r(1, 0), r(2, 0)],
        phones=[(PHONE, [0, 1, 2], True)], offline={1: 9}, unread={0: 2},
        groups=[("Work", [0, 1], True), ("Private", [2], False)],
    ),
    "s3": dict(
        title="S3: 6 workspaces + 2 phones, mixed rules both ways", n=6,
        rules=[r(0, 1, tasks=True), r(1, 0), r(0, 2, tasks=True, start=True), r(2, 0, tasks=True, start=True),
               r(3, 0), r(4, 1, mf=False, tasks=True), r(5, 4), r(4, 5, tasks=True), r(2, 3)],
        phones=[(PHONE, [0, 1, 2, 3], True), ("Office iPad", [4, 5], False)],
        offline={1: 9, 5: 50}, never=[3], unread={0: 3, 4: 12}, pending=[2],
        groups=[("Work", [0, 1, 2], True), ("Marketing team", [3, 4], False)],
    ),
    "s4": dict(
        title="S4: 12 workspaces + 1 phone", n=12,
        rules=[r(0, i, tasks=i % 2 == 0) for i in range(1, 8)] + [r(i, 0) for i in (1, 3, 5)]
        + [r(8, 9), r(9, 8, tasks=True), r(10, 11), r(2, 8)],
        phones=[(PHONE, list(range(0, 12, 2)), True)], offline={3: 9, 7: 30}, unread={0: 1, 9: 4},
        groups=[("Work", [0, 1, 2, 3, 4], True), ("Private", [5, 6, 7], False), ("Marketing team", [8, 9], True)],
    ),
    "s5": dict(
        title="S5: 25 workspaces + 3 phones", n=25,
        rules=[r(0, i, tasks=i % 3 == 0) for i in range(1, 12)] + [r(i, 0) for i in range(1, 6)]
        + [r(12, i) for i in range(13, 20)] + [r(20, 21, tasks=True, start=True), r(21, 20), r(22, 23), r(23, 24),
                                               r(5, 12), r(18, 3, tasks=True)],
        phones=[(PHONE, list(range(25)), True), ("Office iPad", [0, 12, 20], True), ("Spare phone", [5], False)],
        offline={2: 9, 7: 26, 14: 3, 19: 72}, never=[24], unread={0: 5, 12: 1, 20: 9}, pending=[6],
        groups=[("Work", list(range(0, 10)), True), ("Marketing team", list(range(10, 18)), False),
                ("Private", [18, 19, 20, 21], True)],
    ),
    # b307 (28 Nov): the owner's scale question. 40 workspaces, ~10,000 messages over six days (most of them
    # progress pings), shared problem reports with a reader setting from before the one-receiver rule (O-33),
    # phones not paired / paired and offline / online (PCX-02), one one-member group (P-013).
    "s6": dict(
        title="S6: 40 workspaces, 10,000 messages, problems with two readers from before", n=40,
        rules=[r(i, (i + 1) % 40, tasks=i % 4 == 0) for i in range(40)] + [r((i + 1) % 40, i) for i in range(0, 40, 3)]
        + [r(0, i, tasks=True) for i in range(2, 12)] + [r(i, 0) for i in range(12, 20)] + [r(20, 25, start=True)],
        phones=[(PHONE, list(range(10)), True), ("Office iPad", [0, 12, 20], "offline"), ("Spare phone", [5], False)],
        offline={2: 9, 7: 26, 14: 3, 19: 72, 21: 30, 33: 5}, never=[39], unread={1: 3, 2: 4, 21: 2}, pending=[6],
        groups=[("Work", list(range(0, 12)), True), ("Marketing team", list(range(12, 24)), False),
                ("Private", list(range(24, 36)), True), ("Archive", [36], False)],
        messages=10000, days=6, problems=(3, 9, 24), legacy_readers=[0, 1], phone_messages=4,
        signed=list(range(0, 34)), blocked=[7],
    ),
    # ORCH-3440 (8 Dec): the owner's scale challenge. 100 workspaces in 8 groups, 10,000 people (written straight
    # into SQLite, each with rights on 1-3 workspaces), 300 phones and browsers (half paired, most linked to a
    # person), ~450 rules, 40 workspaces with messages waiting, 25 subscribers, problem reports.
    "s7": dict(
        title="S7 scale: 100 workspaces, 10,000 people, 300 phones, many waiting messages", n=100, names="scale",
        rules=[r(i, (i + 1) % 100, tasks=i % 4 == 0) for i in range(100)] + [r((i + 1) % 100, i) for i in range(0, 100, 2)]
        + [r(0, i, tasks=True) for i in range(2, 60)] + [r(i, 0) for i in range(60, 100)]
        + [r(i, (i + 7) % 100, mf=i % 5 != 0, tasks=i % 3 == 0, start=i % 11 == 0) for i in range(100)]
        + [r(i, (i + 31) % 100) for i in range(0, 100, 3)] + [r(i, (i + 50) % 100, tasks=True) for i in range(0, 100, 5)],
        phones="scale", offline={i: (i * 7) % 90 + 1 for i in range(0, 100, 4)}, never=[97, 98, 99],
        unread={i: (i * 13) % 40 + 1 for i in range(1, 100, 5)} | {i: (i * 13) % 40 + 1 for i in range(3, 100, 6)},
        pending=[6, 33, 71],
        groups=[(g, list(range(k * 12, min(100, k * 12 + 12))), k % 2 == 0) for k, g in enumerate(
            ["Sales", "Marketing", "Finance", "Engineering", "Support", "Operations", "Legal and HR", "Research"])],
        messages=3000, days=4, problems=(12, 20, 40), phone_messages=12, people=10000, subscribers=25,
    ),
}
# The same network with 300 people: the People page at 10,000 does not finish drawing, this one shows its rows.
SCENARIOS["s7p"] = {**SCENARIOS["s7"], "title": "S7 with 300 people (the People page rows)", "people": 300}

FIRST = ["Anna", "Ben", "Clara", "David", "Elena", "Felix", "Greta", "Hannah", "Ivan", "Julia", "Karl", "Lena",
         "Marco", "Nina", "Oscar", "Paula", "Quentin", "Rosa", "Simon", "Tina", "Urs", "Vera", "Walter", "Yara", "Zoe",
         "Luca", "Mia", "Noah", "Sofia", "Leon", "Emma", "Jonas", "Lea", "Finn", "Laura", "Elias", "Sara", "Nico",
         "Lara", "Tim", "Jana", "Matteo", "Alina", "Samuel", "Nora", "Fabio", "Livia", "Andrin", "Selina", "Reto"]
LAST = ["Meier", "Müller", "Schmid", "Keller", "Weber", "Huber", "Schneider", "Steiner", "Fischer", "Gerber",
        "Brunner", "Baumann", "Frei", "Zimmermann", "Moser", "Widmer", "Wyss", "Graf", "Roth", "Suter", "Bachmann",
        "Kaufmann", "Bühler", "Lüthi", "Marti", "Hofmann", "Lehmann", "Studer", "Kunz", "Bosshard", "Odermatt",
        "Arnold", "Wenger", "Hess", "Kälin", "Bieri", "Egli", "Ammann", "Imhof", "Vogel", "Ziegler", "Rüegg",
        "Sutter", "Thalmann", "Ott", "Hauser", "Frey", "Koch", "Fuchs", "Berger"]


def scale_ws_names(n):
    """Realistic names for the scale scenario: team + job, e.g. "Sales · Offers DACH"."""
    teams = ["Sales", "Marketing", "Finance", "Engineering", "Support", "Operations", "Legal and HR", "Research"]
    jobs = ["Offers DACH", "Key accounts", "Newsletter", "Website", "Monthly close", "Payroll", "Mobile app",
            "Backend", "Tickets EU", "Onboarding", "Contracts", "Lab notes", "Events", "Invoices", "Data team",
            "Partners", "Pricing", "Social media", "Recruiting", "Reports"]
    return [f"{teams[min(i // 12, 7)]} · {jobs[i % len(jobs)]} {i // len(jobs) + 1}" for i in range(n)]


def person_names(n):
    out, seen = [], set()
    for i in range(n):
        name = f"{FIRST[i % len(FIRST)]} {LAST[(i // len(FIRST)) % len(LAST)]}"
        if i >= len(FIRST) * len(LAST):
            name += f" {i // (len(FIRST) * len(LAST)) + 1}"
        if name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def free_port():
    while True:
        p = 18000 + secrets.randbelow(1000)
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p


def call(base, method, path, body=None, token=None, ws=None):
    req = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None)
    if token:
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("X-Orch-Workspace", ws)
    else:
        req.add_header("X-Orch-Admin", ADMIN_TOKEN)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req) as res:
        raw = res.read()
        return json.loads(raw) if raw else None


class Relay:
    def __init__(self, key, spec, binary, root):
        self.key, self.spec = key, spec
        self.dir = root / key
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "master.key").write_bytes(secrets.token_bytes(32))
        self.pub, self.adm = free_port(), free_port()
        env = {
            "PATH": "/usr/bin:/bin",
            "ORCH_RELAY_ADMIN_TOKEN": ADMIN_TOKEN,
            "ORCH_RELAY_LISTEN": f"127.0.0.1:{self.pub}",
            "ORCH_RELAY_ADMIN_LISTEN": f"127.0.0.1:{self.adm}",
            "ORCH_RELAY_DATA_DIR": str(self.dir / "data"),
            "ORCH_RELAY_MASTER_KEY_FILE": str(self.dir / "master.key"),
            "ORCH_RELAY_PUBLIC_ORIGIN": f"http://127.0.0.1:{self.pub}",
            "RUST_LOG": "warn",
        }
        (self.dir / "data").mkdir(exist_ok=True)
        log = open(self.dir / "relay.log", "w")
        self.proc = subprocess.Popen([binary], env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL)
        (root / "pids").open("a").write(f"{self.proc.pid}\n")
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.adm}/health").read()
                break
            except OSError:
                time.sleep(0.1)
        self.online = []
        self.seed()

    @property
    def admin(self):
        return f"http://127.0.0.1:{self.adm}"

    def db(self):
        return sqlite3.connect(self.dir / "data" / next(p.name for p in (self.dir / "data").glob("*.db")))

    def seed(self):
        s = self.spec
        ws = [call(self.admin, "POST", "/admin/api/workspaces", {"name": n, "description": "", "tags": []})
              for n in (scale_ws_names(s["n"]) if s.get("names") == "scale" else ws_names(s["n"]))]
        rules = [{"from": ws[a]["id"], "to": ws[b]["id"], "text": mf, "files": mf, "delegate": t, "start": st}
                 for a, b, mf, t, st in s["rules"]]
        if rules:
            call(self.admin, "PUT", "/admin/api/rules", {"rules": rules})
        # A few shared tools first, so group members get them (Shared tools page, "Gets: ..." in Add workspace).
        if s.get("groups"):
            for n in ("BANK_EXPORT_LOGIN", "OPENAI_API_KEY"):
                call(self.admin, "PUT", f"/admin/api/shared/credentials/{n}", {"value": "harness-only"})
            call(self.admin, "PUT", "/admin/api/shared/mcp/project-files", {"config": {"command": "project-files"}})
        # Groups: (name, [workspace idx], members may message each other); the rest stay in no group.
        for gname, idx, talk in s.get("groups", []):
            g = call(self.admin, "POST", "/admin/api/groups", {"name": gname, "talk": talk})
            for i in idx:
                call(self.admin, "PATCH", f"/admin/api/workspaces/{ws[i]['id']}", {"group": g["id"]})
        # Unread messages: send along an allowed rule when one exists, else leave the count out.
        for idx, count in s.get("unread", {}).items():
            src = next((a for a, b, mf, *_ in s["rules"] if b == idx and mf), None)
            if src is None:
                continue
            for i in range(count):
                m = {"schema": "orch.msg/1", "id": "m_" + secrets.token_hex(8), "from": ws[src]["id"], "to": ws[idx]["id"],
                     "type": "text", "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "body": {"text": f"Update {i + 1}: the weekly numbers are ready."}}
                call(f"http://127.0.0.1:{self.pub}", "POST", "/v1/messages", m, token=ws[src]["token"], ws=ws[src]["id"])
        self.seed_messages(ws)
        self.seed_problems(ws)
        if s["phones"] == "scale":  # 300 phones and browsers: 1-4 workspaces each; half paired, a third seen days ago
            kinds = ["iPhone", "iPad", "Browser", "iPhone", "Work phone"]
            s["phones"] = [(f"{FIRST[k % len(FIRST)]}'s {kinds[k % len(kinds)]}",
                            sorted({(k * 3 + j * 17) % 100 for j in range(k % 4 + 1)}),
                            True if k % 2 == 0 else ("offline" if k % 3 == 0 else False)) for k in range(300)]
        # ORCH-6954: a person signs in on their phone; the person holds the rights. The sign-in itself has its own
        # tests, so the harness writes the phone's row (signed out until the loop below says otherwise).
        def add_phone(n, idx):
            person = call(self.admin, "POST", "/admin/api/people",
                          {"name": f"Person {n} {secrets.token_hex(3)}",
                           "workspaces": {ws[i]["id"]: "member" for i in idx}})["id"]
            pid = "ph_" + secrets.token_hex(8)
            c = self.db()
            c.execute("INSERT INTO phones(id,name,workspaces,token_hash,created_at,last_seen,kind,person_id) "
                      "VALUES(?,?,'[]',NULL,?,NULL,'phone',?)", (pid, n, int(time.time()), person))
            c.commit()
            c.close()
            return pid
        phones = [(add_phone(n, idx), paired) for n, idx, paired in s["phones"]]
        for k in range(s.get("subscribers", 0)):
            call(self.admin, "POST", "/admin/api/subscribers",
                 {"name": f"{['Dashboard wall', 'Slack bridge', 'BI export', 'Status board', 'Alert bot'][k % 5]} {k + 1}",
                  "workspaces": [ws[(k * 4 + j) % len(ws)]["id"] for j in range(k % 3 + 1)]})
        # c304 P-002: a few texts to the phones (a phone never confirms pickup, so they read "Sent to phone").
        for i in range(s.get("phone_messages", 0)):
            src = s["phones"][0][1][i % len(s["phones"][0][1])]
            m = {"schema": "orch.msg/1", "id": "m_" + secrets.token_hex(8), "from": ws[src]["id"], "to": "phones",
                 "type": "text", "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "body": {"text": f"Question for you: may I send offer {i + 1} to the customer?"}}
            call(f"http://127.0.0.1:{self.pub}", "POST", "/v1/messages", m, token=ws[src]["token"], ws=ws[src]["id"])
        now = int(time.time())
        offline, never, pending = s.get("offline", {}), s.get("never", []), s.get("pending", [])
        c = self.db()
        for i, w in enumerate(ws):
            # ORCH-3747: a workspace sends its orch version (X-Orch-Version) on every call, so each one that ever
            # connected has one; one in eight is a release behind. A workspace not connected yet has none.
            c.execute("UPDATE workspaces SET orch_version=? WHERE id=?", (None if i in never else ("34" if i % 8 == 3 else "35"), w["id"]))
            if i in never:
                c.execute("UPDATE workspaces SET last_seen=NULL WHERE id=?", (w["id"],))
            elif i in offline:
                c.execute("UPDATE workspaces SET last_seen=? WHERE id=?", (now - offline[i] * 3600, w["id"]))
            else:
                self.online.append(("workspaces", w["id"]))
            if i in pending:
                c.execute("UPDATE workspaces SET pending_description=?, pending_tags=?, pending_at=?, pending_rev=? WHERE id=?",
                          ("Builds the weekly report.", '["reports"]', now, "r1", w["id"]))
        for pid, paired in phones:
            if paired == "offline":  # set up, not online: seen two days ago
                c.execute("UPDATE phones SET token_hash='harness', last_seen=? WHERE id=?", (now - 48 * 3600, pid))
            elif paired:
                c.execute("UPDATE phones SET token_hash='harness' WHERE id=?", (pid,))
                self.online.append(("phones", pid))
        # c304 P-020: signatures for most workspaces (a random throwaway public key), one blocked, the rest unsigned.
        for i in s.get("signed", []):
            key = ed25519_public()
            if not key:
                break
            c.execute("UPDATE workspaces SET sign_key=?, sign_key_at=? WHERE id=?", (key, now - 86400 * (i % 9 + 1), ws[i]["id"]))
            if i in s.get("blocked", []):
                kid = hashlib.sha256(key.encode()).hexdigest()[:16]
                c.execute("INSERT OR IGNORE INTO sign_key_ended(ws, public_key, key_id, state, at) VALUES(?,?,?,?,?)",
                          (ws[i]["id"], key, kid, "blocked", now - 3600))
        if s.get("people"):  # people straight into SQLite (the API takes one per call): rights on 1-3 workspaces
            names = person_names(s["people"])
            rows, rights = [], []
            for k, name in enumerate(names):
                pid = f"rp_{k:016x}"
                email = name.lower().replace(" ", ".").replace("ü", "ue").replace("ä", "ae").replace("ö", "oe") + "@example.com"
                rows.append((pid, name, email, now - 86400 * (k % 200), "x" if k % 3 else None, b"x" if k % 3 else None))
                for j in range(k % 3 + 1):
                    rights.append((pid, ws[(k * 7 + j * 29) % len(ws)]["id"], "member" if j else "owner"))
            c.executemany("INSERT INTO people(id,name,email,created_at,pw_hash,totp) VALUES(?,?,?,?,?,?)", rows)
            c.executemany("INSERT OR IGNORE INTO person_rights(person,workspace,access) VALUES(?,?,?)", rights)
            for n, (pid, _) in enumerate(phones):
                if n % 5:
                    c.execute("UPDATE phones SET person_id=? WHERE id=?", (rows[n * 31 % len(rows)][0], pid))
        if s.get("legacy_readers"):  # a reader list from before the one-receiver rule (O-33): written straight in
            for i in s["legacy_readers"]:
                c.execute("INSERT OR IGNORE INTO problem_readers(ws) VALUES(?)", (ws[i]["id"],))
        c.commit()
        c.close()
        self.touch()

    def seed_messages(self, ws):
        """Messages along the allowed pairs, spread over `days` days (stored and created time moved in SQLite)."""
        total = self.spec.get("messages", 0)
        if not total:
            return
        pairs = [(a, b) for a, b, mf, *_ in self.spec["rules"] if mf]
        texts = ["The invoice for March is attached.", "Can you check the draft before Friday?",
                 "Here are the numbers for the weekly report.", "Lunch at 12?",
                 "The customer asked for a second offer; I attached the notes from the call."]
        pings = [("note", "Tasks: {} of 6 done"), ("working", "Status: review"), ("ack", "Got it"), ("note", "Status: working")]
        pub = f"http://127.0.0.1:{self.pub}"
        sent = []
        for i in range(total):
            a, b = pairs[i % len(pairs)]
            body = {"text": texts[i % len(texts)]}
            if i % 10 < 8:  # most traffic is progress pings, as on the owner's relay (P-015)
                kind, text = pings[i % len(pings)]
                body = {"text": text.format(i % 7), "update": {"kind": kind, "title": f"Weekly report {i % 13 + 1}"}}
            m = {"schema": "orch.msg/1", "id": "m_" + secrets.token_hex(8), "from": ws[a]["id"], "to": ws[b]["id"],
                 "type": "text", "created_at": "2026-11-28T10:00:00Z", "ticket": f"t_demo{i % 13:02d}", "body": body}
            call(pub, "POST", "/v1/messages", m, token=ws[a]["token"], ws=ws[a]["id"])
            sent.append(m["id"])
        span, now = self.spec.get("days", 1) * 86400, int(time.time())
        c = self.db()
        for n, mid in enumerate(sent):  # oldest first, newest now; created_at follows the stored time
            t = now - span + span * (n + 1) // len(sent)
            iso = datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            c.execute("UPDATE messages SET stored_at=?, created_at=?, acked_at=? WHERE id=?",
                      (t, iso, t + 5 if n < len(sent) - 30 else None, mid))
        c.commit()
        c.close()

    def seed_problems(self, ws):
        """Shared problem reports: (new, taken, done) counts."""
        counts = self.spec.get("problems")
        if not counts:
            return
        pub, n = f"http://127.0.0.1:{self.pub}", 0
        for status, count in zip(("new", "taken", "done"), counts):
            for _ in range(count):
                n += 1
                src = ws[n % len(ws)]
                req = urllib.request.Request(pub + "/v1/blobs", method="POST", data=b"harness report archive")
                req.add_header("Authorization", "Bearer " + src["token"])
                req.add_header("X-Orch-Workspace", src["id"])
                with urllib.request.urlopen(req) as res:
                    blob = json.loads(res.read())
                p = call(pub, "POST", "/v1/problems", {
                    "ref": f"r-1128-{1000 + n}-dash", "created_at": "2026-11-28T10:00:00Z", "scope": {"ticket": None, "addon": None},
                    "note": f"Report {n}: the ticket list stayed empty after the update", "expected": "My tickets",
                    "summary": "# Summary\nThe list stayed empty.", "blob_id": blob["blob_id"], "size": len(b"harness report archive"),
                    "sha256": blob["sha256"], "files": 3}, token=src["token"], ws=src["id"])
                if status != "new":
                    call(self.admin, "PATCH", f"/admin/api/problems/{p['id']}", {"status": status})

    def touch(self):
        # Keep "online" nodes online: the relay counts a node online for two minutes after its last call.
        c = self.db()
        for table, id_ in self.online:
            c.execute(f"UPDATE {table} SET last_seen=? WHERE id=?", (int(time.time()), id_))
        c.commit()
        c.close()


def index_html(relays):
    rows = "".join(f'<li><a href="/s/{k}">{r.spec["title"]}</a> · <a href="/s/{k}?narrow=1">390 px</a></li>'
                   for k, r in relays.items())
    return f"""<!doctype html><meta charset=utf-8><title>Relay map harness</title>
<link rel=stylesheet href="/admin/style.css"><body><main class="page"><h1>Relay Overview: scenarios</h1>
<p class="muted">Each link opens the real relay admin for that scenario (seeded data, local only).
Make the window narrow to check the phone width.</p><ul class="stack">{rows}</ul></main></body>"""


def go_html(key):
    return f"""<!doctype html><meta charset=utf-8><title>Opening {key}</title>
<script src="/harness/go.js" data-token="{ADMIN_TOKEN}"></script>"""


GO_JS = """const s=document.currentScript;try{sessionStorage.setItem('orch_admin',s.dataset.token)}catch{}location.replace('/admin#overview')"""


def serve(port, relays, web):
    web_files = {"/admin": ("portal.html", "text/html; charset=utf-8"),
                 "/admin/style.css": ("style.css", "text/css; charset=utf-8"),
                 "/admin/kit.js": ("kit.js", "text/javascript; charset=utf-8")}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="text/html; charset=utf-8", extra=()):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def scenario(self):
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "scenario" and v in relays:
                    return relays[v]
            return relays.get("s2") or next(iter(relays.values()))

        def handle_any(self):
            path = self.path.split("?")[0]
            if path == "/":
                return self.send(200, index_html(relays).encode())
            if path.startswith("/s/") and path[3:] in relays:
                return self.send(200, go_html(path[3:]).encode(), extra=[("Set-Cookie", f"scenario={path[3:]}; Path=/")])
            if path == "/harness/go.js":
                return self.send(200, GO_JS.encode(), "text/javascript; charset=utf-8")
            if web and path in web_files and self.command == "GET":
                name, ctype = web_files[path]
                data = (web / name).read_bytes()
                if name == "style.css":  # the relay serves the master tokens first (admin.rs); so does the harness
                    data = (web.parent.parent / "workspace/src/orch_ui/static/tokens.css").read_bytes() + b"\n" + data
                return self.send(200, data, ctype)
            rel = self.scenario()
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            conn = http.client.HTTPConnection("127.0.0.1", rel.adm, timeout=30)
            headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "cookie")}
            conn.request(self.command, self.path, body=body, headers=headers)
            res = conn.getresponse()
            data = res.read()
            self.send(res.status, data, res.getheader("Content-Type") or "application/octet-stream")

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_any

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    srv.serve_forever()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--bin", required=True)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--web")
    ap.add_argument("--only", help="comma-separated scenario keys, e.g. s6,s3 (default: all)")
    a = ap.parse_args()
    root = Path(a.dir)
    keys = a.only.split(",") if a.only else list(SCENARIOS)
    relays = {k: Relay(k, SCENARIOS[k], a.bin, root) for k in keys}

    def keep_online():
        while True:
            time.sleep(30)
            for rel in relays.values():
                rel.touch()

    threading.Thread(target=keep_online, daemon=True).start()
    print(f"harness on http://127.0.0.1:{a.port}/ ({len(relays)} relays)", flush=True)
    try:
        serve(a.port, relays, Path(a.web) if a.web else None)
    finally:
        for rel in relays.values():
            rel.proc.terminate()


if __name__ == "__main__":
    os.umask(0o077)
    main()
