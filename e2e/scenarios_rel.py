"""Relay (R) scenarios: the orch CLI for what a workspace does, HTTP for rule violations and admin."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

from lib import Fail, Skip, check, http, scenario, tar_gz, wait_for
from scenarios_ws import _fake_agent, _runs_on, tload

SECRET = "SECRET-PLAIN-MARKER-7f3a"


def ids(e):
    return e.relay_all()


def inbox(e, ws):
    return e.orchj(ws, "relay", "inbox")


def tickets(e, ws):
    return [json.loads(p.read_text()) for p in sorted((e.ws(ws) / ".orch/tickets").glob("t_*.json"))]


@scenario("R1")
def r1(e):
    """Admin adds three workspaces with description/tags, sets rules; connect works; onboarding script served."""
    i = ids(e)
    for n in i:
        prompt = e.prompts[("rel", n)]
        check("orch addon add relay --yes" in prompt and "orch relay connect" in prompt and i[n] in prompt, f"{n} prompt: {prompt[:80]}")
        who = e.orchj(n, "relay", "whoami")
        check(who["id"] == i[n], f"whoami {who}")
        check((e.ws(n) / ".agents/skills/orch-relay/SKILL.md").is_file(), f"{n}: skill missing")
        check("orch-relay" in (e.ws(n) / ".orch/harness/AGENTS.orch.md").read_text(), f"{n}: orch block")
    rules = e.rel.admin.call("GET", "/admin/api/rules").json()["rules"]
    mine = [r for r in rules if r["from"] == i["Pilatus"] and r["to"] == i["Reports"]]
    check(mine and all(mine[0][k] for k in ("text", "files", "delegate", "start")), f"rules {rules}")
    check(http("GET", e.rel.url + "/onboarding.sh").status == 200, "onboarding.sh")
    return "onboarding line on a machine without orch not run (needs a fresh VM)"


@scenario("R14")
def r14(e):
    """After refresh Pilatus's workspaces.json lists Reports and Home as specified; tag edit shows next refresh."""
    i = ids(e)
    e.orch("Pilatus", "relay", "refresh")
    p = e.ws("Pilatus") / ".agents/skills/orch-relay/workspaces.json"
    d = json.loads(p.read_text())
    by = {w["id"]: w for w in d["workspaces"]}
    rep, home = by[i["Reports"]], by[i["Home"]]
    check(all(rep["can_send"].values()), f"Reports can_send {rep['can_send']}")
    check(home["accepts_from"] == {"text": True, "files": False, "delegate": False, "start": False}, f"Home accepts {home['accepts_from']}")
    check(rep["description"] and "reports" in rep["tags"], "Reports description/tags missing")
    r = e.rel.admin.call("PATCH", f"/admin/api/workspaces/{i['Reports']}", {"tags": ["reports", "weekly", "edited"]})
    check(r.status == 200, f"tag edit {r}")
    e.orch("Pilatus", "relay", "refresh")
    d = json.loads(p.read_text())
    check("edited" in {w["id"]: w for w in d["workspaces"]}[i["Reports"]]["tags"], "tag edit not in the next refresh")
    return "agent picking Reports from the file: agent lane"


@scenario("R2")
def r2(e):
    """Pilatus sends text + file to Reports; Reports sees both in its inbox; file sha256 matches."""
    i = ids(e)
    f = e.tmp / "r2-data.bin"
    # bytes the secret check cannot misread: random bytes are refused about 4 times in 10 at this size (#997)
    f.write_bytes(bytes(0x80 | b for b in os.urandom(200_000)))
    e.orch("Pilatus", "relay", "send", i["Reports"], "hello reports")
    e.orch("Pilatus", "relay", "send", i["Reports"], "the file", "--file", str(f))
    items = inbox(e, "Reports")
    txt = [m for m in items if m["type"] == "text" and m["body"]["text"] == "hello reports"]
    fil = [m for m in items if m["type"] == "file"]
    check(txt and fil, f"inbox lacks text or file: {[m['type'] for m in items]}")
    out = e.orchj("Reports", "relay", "download", fil[0]["id"])
    got = Path(out["path"]).read_bytes()
    check(hashlib.sha256(got).hexdigest() == hashlib.sha256(f.read_bytes()).hexdigest() == fil[0]["body"]["sha256"], "sha256 differs")
    check("/received/" in out["path"], f"download path {out['path']}")
    # a plain binary file must go out too; this one is refused today (known product bug #997, an XFAIL in main.py)
    import random

    g = e.tmp / "r2-random.bin"
    g.write_bytes(random.Random(42).randbytes(200_000))
    e.orch("Pilatus", "relay", "send", i["Reports"], "a binary file", "--file", str(g))


@scenario("R3")
def r3(e):
    """No rule -> 403 not_allowed; spoofed from -> 403; foreign blob id -> 403."""
    i = ids(e)
    m = e.msg(i["Reports"], i["Pilatus"], "text", {"text": "x"})
    r = e.rapi("Reports", "POST", "/v1/messages", m)
    check(r.status == 403 and (r.json() or {}).get("error") == "not_allowed", f"no rule: {r}")
    m = e.msg(i["Pilatus"], i["Reports"], "text", {"text": "spoof"})
    check(e.rapi("Reports", "POST", "/v1/messages", m).status == 403, "spoofed from accepted")
    blob = e.rapi("Pilatus", "POST", "/v1/blobs", b"pilatus-only bytes").json()
    # Reports has no files rule at all, and the blob is not its own: either way 403
    m = e.msg(i["Reports"], i["Pilatus"], "file", {"blob_id": blob["blob_id"], "name": "x", "size": blob["size"], "sha256": blob["sha256"]})
    check(e.rapi("Reports", "POST", "/v1/messages", m).status == 403, "foreign blob accepted")
    # stronger: Home may send text to Pilatus but has no files rule; Pilatus->Reports has files: Reports cannot read Pilatus's blob
    check(e.rapi("Reports", "GET", f"/v1/blobs/{blob['blob_id']}").status == 404, "Reports can read a blob nobody sent it")
    # and Pilatus cannot send Reports a file message with someone else's blob (Home's)
    hb = e.rapi("Home", "POST", "/v1/blobs", b"home bytes").json()
    m = e.msg(i["Pilatus"], i["Reports"], "file", {"blob_id": hb["blob_id"], "name": "x", "size": hb["size"], "sha256": hb["sha256"]})
    check(e.rapi("Pilatus", "POST", "/v1/messages", m).status == 403, "Pilatus sent Home's blob")


@scenario("R4")
def r4(e):
    """Reports offline (not polling), Pilatus sends 3 messages: all arrive in order on the next inbox."""
    i = ids(e)
    for n in (1, 2, 3):
        e.orch("Pilatus", "relay", "send", i["Reports"], f"r4-msg-{n}")
    raw = e.rapi("Reports", "GET", "/v1/inbox").json()["items"]
    order_raw = [m["body"]["text"] for m in raw if m["type"] == "text" and m["body"]["text"].startswith("r4-msg")]
    check(order_raw == ["r4-msg-1", "r4-msg-2", "r4-msg-3"], f"relay order {order_raw}")
    items = inbox(e, "Reports")
    cli = [m["body"]["text"] for m in items if m["type"] == "text" and m["body"]["text"].startswith("r4-msg")]
    check(cli == ["r4-msg-1", "r4-msg-2", "r4-msg-3"], f"CLI order {cli}")


@scenario("R5")
def r5(e):
    """Same message twice = duplicate; same id other text = 409; processed once (inbox-seen). A text from another
    workspace is passed on to a ticket by itself (#2051): listed once with where it went, already handled."""
    i = ids(e)
    m = e.msg(i["Pilatus"], i["Reports"], "text", {"text": "dup-test"})
    r1_ = e.rapi("Pilatus", "POST", "/v1/messages", m)
    r2_ = e.rapi("Pilatus", "POST", "/v1/messages", m)
    check(r1_.status == 201 and r2_.status == 200 and (r2_.json() or {}).get("duplicate") is True, f"dup {r1_} {r2_}")
    m2 = dict(m, body={"text": "other"})
    check(e.rapi("Pilatus", "POST", "/v1/messages", m2).status == 409, "same id other text not 409")
    raw = e.rapi("Reports", "GET", "/v1/inbox").json()["items"]
    check(sum(1 for x in raw if x["id"] == m["id"]) == 1, "stored twice")
    items = [x for x in inbox(e, "Reports") if x["id"] == m["id"]]
    check(len(items) == 1 and items[0]["note"], f"not passed on once in the CLI inbox: {items}")
    picked = [r for r in e.orchj("Reports", "relay", "pickups") if r["id"] == m["id"]]
    check(len(picked) == 1 and picked[0]["ticket"], f"not in the pickup list on a ticket: {picked}")
    done = e.orchj("Reports", "relay", "done", m["id"])
    check(done["new"] is False, f"a passed-on text was not marked handled: {done}")
    check(m["id"] in json.loads((e.ws("Reports") / ".orch/inbox-seen.json").read_text()), "inbox-seen.json lacks the id")
    # delivered again by the relay (not acked case): the same id is not printed twice
    again = [x for x in inbox(e, "Reports") if x["id"] == m["id"]]
    check(not again, "a processed message was printed again")


def _agent_runs(log: Path) -> int:
    import re
    return len(re.findall(r"^end \d+$", log.read_text(), re.M)) if log.exists() else 0  # one end line per finished run


def _agent_starts(log: Path) -> int:
    import re
    return len(re.findall(r"^start \d+ ", log.read_text(), re.M)) if log.exists() else 0  # the prompt may hold "start"


def _automation_on(e, ws):
    """R6-R8 need the automation add-on in this workspace; A5 turns it on too, but the R group runs alone as well."""
    e.sh(["orch", "addon", "add", "automation", "--yes"], cwd=e.ws(ws), check_rc=True, timeout=600)


def _sched_once(e, ws):
    rc, out, err = e.sh(["orch", "automation", "run", "--once"], cwd=e.ws(ws), timeout=120)
    check(rc == 0, f"automation run --once: {err or out}")
    for _ in range(40):  # core starts the agent detached: wait until no run holds a ticket any more
        if not list((e.ws(ws) / ".orch/run/tickets").glob("*.json")):
            break
        time.sleep(0.5)


class _Runs:
    """The helper runs from here on, told apart by their ticket. A bare number says too little: a ticket an earlier
    scenario left with a task open (R6's) is continued once by orch itself, 30 s or more after its helper stopped
    (ORCH-5709), so that run lands in whichever scenario runs then (release 106: R20, run 51748024716; R7 the same
    way). Only the runs on those tickets are left out; every other run counts, also one that names no ticket."""

    def __init__(self, e, ws: str, log: Path):
        self.e, self.ws, self.log, self.base = e, ws, log, len(_runs_on(log))
        self.left = {t["id"] for t in tickets(e, ws)
                     if t.get("started") and any(not c.get("done") for c in t.get("checklist") or [])}

    def on(self) -> list[str]:
        """The ticket of each run, in the order they started."""
        return [tid for tid in _runs_on(self.log)[self.base:] if tid not in self.left]

    def reach(self, want: list[str]) -> bool:
        """Exactly these runs, each to its end. Passes go on meanwhile, as the background loop makes them: orch
        starts one helper at a time, so next to a run left out above this one stands in line for a later pass."""
        end = time.time() + 40
        while len(self.on()) < len(want) and time.time() < end:
            time.sleep(1)
            _sched_once(self.e, self.ws)
        ended = wait_for(lambda: _agent_starts(self.log) <= _agent_runs(self.log), 30, 0.5)
        return bool(ended) and self.on() == want

    def __str__(self) -> str:
        return f"runs on {self.on()}, all {_runs_on(self.log)[self.base:]}, left by earlier scenarios {sorted(self.left)}"


@scenario("R6")
def r6(e):
    """delegate: nothing runs until the human allows once; then one ticket (no double) and the agent starts."""
    e.ensure_addons()
    _automation_on(e, "Reports")
    i = ids(e)
    log = _fake_agent(e, e.ws("Reports"))
    # texts earlier scenarios sent start a helper run by themselves (#2051): let that run first, count after it
    _sched_once(e, "Reports")
    wait_for(lambda: _agent_starts(log) <= _agent_runs(log), 30, 0.5)
    base = _agent_runs(log)
    before = len(tickets(e, "Reports"))
    e.orch("Pilatus", "relay", "delegate", i["Reports"], "R6 delegated work", "--text", "please do it", "--check", "step one")
    it = [m for m in inbox(e, "Reports") if m["type"] == "delegate"]
    check(it and it[-1]["allowed"] is False, f"delegate should wait for the human: {it}")
    mid = it[-1]["id"]
    _sched_once(e, "Reports")
    asking = [t for t in tickets(e, "Reports") if (t.get("ext", {}).get("relay") or {}).get("allow_message") == mid]
    check(len(asking) == 1 and asking[0]["status"] == "waiting", f"one waiting allow-question ticket expected: {asking}")
    check(_agent_runs(log) == base and len(tickets(e, "Reports")) == before + 1, "automation acted before the human allowed")
    e.person_at_terminal("Reports", "relay", "allow", mid, "--once")
    allow = [m for m in inbox(e, "Pilatus") if m["type"] == "allow"]
    check(allow and allow[-1]["reply_to"] == mid, f"allow message back to Pilatus: {allow}")
    _sched_once(e, "Reports")
    new = [t for t in tickets(e, "Reports") if "R6 delegated work" in t["title"] or (t.get("ext", {}).get("relay") or {}).get("message") == mid]
    check(_agent_runs(log) == base + 1, f"agent runs: {_agent_runs(log)} (before: {base})")
    check(len(tickets(e, "Reports")) - before == len(new), f"unrelated tickets appeared: {[t['title'] for t in tickets(e, 'Reports')]}")
    check(len(new) == 1, f"DOUBLE TICKET: {len(new)} tickets for one delegate: {[(t['id'], t['title']) for t in new]}")
    check(new[0]["id"] == asking[0]["id"], "the allow-question ticket is the one that runs")
    check([c["text"].endswith(": step one") and c["text"].startswith("From ") for c in new[0]["checklist"]] == [True], f"checklist not copied: {new[0]['checklist']}")
    _sched_once(e, "Reports")
    check(_agent_runs(log) == base + 1, "once-allow was used twice")


@scenario("R7")
def r7(e):
    """start weekly-report: allow --permanent; next start with the token runs without asking; admin allows list."""
    e.ensure_addons()
    _automation_on(e, "Reports")
    i = ids(e)
    log = _fake_agent(e, e.ws("Reports"))
    _sched_once(e, "Reports")  # work an earlier scenario left (R6 delegates a ticket) runs now, not inside the count below
    # a run started before (detached) may still be in its 3 s: wait until every start has its end line
    wait_for(lambda: _agent_starts(log) <= _agent_runs(log), 30, 0.5)
    runs = _Runs(e, "Reports", log)
    e.orch("Pilatus", "relay", "start", i["Reports"], "weekly-report", "run the weekly report")
    st = [m for m in inbox(e, "Reports") if m["type"] == "start" and m["body"]["key"] == "weekly-report"]
    check(st and st[-1]["allowed"] is False, "first start must wait for the human")
    e.person_at_terminal("Reports", "relay", "allow", st[-1]["id"], "--permanent")
    inbox(e, "Pilatus")  # stores the received allow token
    _sched_once(e, "Reports")
    keyed = [t["id"] for t in tickets(e, "Reports") if (t.get("ext", {}).get("relay") or {}).get("start_key") == "weekly-report"]
    check(len(keyed) == 1, f"one ticket for weekly-report: {keyed}")
    # the message that was just allowed runs right away (like --once) ...
    check(runs.reach(keyed), f"the message allowed with --permanent did not run once on {keyed}: {runs}; {log.read_text()[-600:]!r}")
    e.orch("Pilatus", "relay", "start", i["Reports"], "weekly-report", "second time")
    st2 = [m for m in inbox(e, "Reports") if m["type"] == "start" and m["body"].get("text") == "second time"]
    check(st2 and st2[-1]["allowed"] is True, f"second start with token must be allowed: {st2}")
    _sched_once(e, "Reports")
    check(runs.reach(keyed * 2), f"second start (with token) did not run once on {keyed}: {runs}")
    keyed = [t for t in tickets(e, "Reports") if (t.get("ext", {}).get("relay") or {}).get("start_key") == "weekly-report"]
    check(len(keyed) == 1, f"second start made another ticket: {len(keyed)}")
    al = e.rel.admin.call("GET", "/admin/api/allows").json()["items"]
    check(any(a["kind"] == "start" and a["key"] == "weekly-report" and a["mode"] == "permanent" and a["from"] == i["Reports"] for a in al), f"admin allows: {al}")


@scenario("R8")
def r8(e):
    """start with a wrong token, or with another key's token: not run, waits for the human."""
    e.ensure_addons()
    _automation_on(e, "Reports")
    i = ids(e)
    if not (e.ws("Pilatus") / ".orch/secrets/allows.json").exists():
        r7(e)
    # nothing else may be due in Reports, so any agent start below comes from the bad-token messages
    due = [t["id"] for t in tickets(e, "Reports") if t["status"] in ("open", "active", "waiting")
           and (((t.get("ext") or {}).get("automation") or {}).get("recurring") or (t.get("waiting_on") or {}).get("kind") == "time")]
    check(not due, f"Reports has scheduled tickets left from earlier scenarios: {due}")
    log = _fake_agent(e, e.ws("Reports"))
    started = _Runs(e, "Reports", log)
    allows = json.loads((e.ws("Pilatus") / ".orch/secrets/allows.json").read_text())
    tok = allows["received"][0]["token"]
    for key, token in (("weekly-report", "ora_" + "A" * 22), ("other-task", tok)):
        m = e.msg(i["Pilatus"], i["Reports"], "start", {"key": key, "text": "sneaky", "allow_token": token})
        check(e.rapi("Pilatus", "POST", "/v1/messages", m).status == 201, "relay should accept (receiver checks)")
        items = [x for x in inbox(e, "Reports") if x["id"] == m["id"]]
        check(items and items[0]["allowed"] is False, f"{key} with bad token must not be allowed: {items}")
    _sched_once(e, "Reports")
    ran = log.read_text()
    runs = sorted(p.name for p in (e.ws("Reports") / ".orch/run/logs").glob("*.log"))
    check(not started.on(), f"agent ran for a message with a bad token: {started}; fake agent log {ran!r}; run logs {runs}")


@scenario("R9")
def r9(e):
    """Webhook once: ticket waits on it, curl wakes the automation's agent; second call -> 410."""
    e.ensure_addons()
    ids(e)
    ws = e.ws("Pilatus")
    log = _fake_agent(e, ws)
    t = e.orchj("Pilatus", "ticket", "new", "R9 webhook")["id"]
    w = e.orchj("Pilatus", "relay", "webhook", "new", "--once", "--ticket", t)
    check(w["url"].startswith(e.rel.url + "/webhook/") or "/webhook/" in w["url"], f"url {w}")
    url = w["url"].replace("https://relay.severin.io", e.rel.url) if e.mode == "local" else w["url"]
    e.orch("Pilatus", "wait", t, "--on", f"external:{w['id']}")
    r = http("POST", url, {"Content-Type": "application/json"}, b'{"hello":"world"}')
    check(r.status == 202, f"webhook call {r}")
    check(http("POST", url, None, b"x").status == 410, "second call must be 410")
    _sched_once(e, "Pilatus")
    check(_agent_runs(log) == 1, f"automation did not wake the agent: {_agent_runs(log)}")
    d = tload(ws, t)
    check(any("Automation started" in h["text"] for h in d["history"]), "no history entry")


@scenario("R10")
def r10(e):
    """Permanent webhook with a GitHub-style payload: one message per call; wrong token 401."""
    ids(e)
    w = e.orchj("Pilatus", "relay", "webhook", "new", "--permanent")
    url = w["url"].replace("https://relay.severin.io", e.rel.url) if e.mode == "local" else w["url"]
    payload = json.dumps({"action": "closed", "pull_request": {"merged": True, "number": 88}}).encode()
    for n in range(2):
        r = http("POST", url, {"X-GitHub-Event": "pull_request", "X-GitHub-Delivery": f"d{n}", "Content-Type": "application/json"}, payload)
        check(r.status == 202, f"call {n}: {r}")
    bad = url.split("token=")[0] + "token=whk_wrong"
    check(http("POST", bad, None, payload).status == 401, "wrong token not 401")
    got = [m for m in inbox(e, "Pilatus") if m["type"] == "webhook" and m["body"]["webhook_id"] == w["id"]]
    check(len(got) == 2 and got[0]["body"]["headers"].get("x-github-event") == "pull_request", f"webhook messages: {len(got)}")
    check(json.loads(got[0]["body"]["payload"])["pull_request"]["merged"] is True, "payload not kept")
    e.orch("Pilatus", "relay", "webhook", "delete", w["id"])


@scenario("R11")
def r11(e):
    """Shared skill + MCP + credential assigned to Home: refresh installs; unassign removes; ../ archive rejected."""
    i = ids(e)
    skill = tar_gz({"acme-sql/SKILL.md": "---\nname: acme-sql\ndescription: SQL helper\n---\nUse sql.\n"})
    ad = e.rel.admin
    check(ad.call("PUT", "/admin/api/shared/skills/acme-sql", raw=skill).status == 200, "upload skill")
    check(ad.call("PUT", "/admin/api/shared/mcp/acme-docs", {"config": {"command": "npx", "args": ["acme-docs"]}}).status == 200, "mcp")
    check(ad.call("PUT", "/admin/api/shared/credentials/ACME_TOKEN", {"value": "acme-secret-value"}).status == 200, "cred")
    try:
        check(ad.call("PUT", f"/admin/api/shared/assign/{i['Home']}", {"skills": ["acme-sql"], "mcp": ["acme-docs"], "credentials": ["ACME_TOKEN"]}).status == 200, "assign")
        # reading the inbox applies the admin's new settings by itself and then has nothing to tell (#221); a notice
        # that is still listed means it could not, and `orch relay refresh` does it
        home = e.ws("Home")
        hint = [m for m in inbox(e, "Home") if m["type"] == "refresh-hint"]
        check(hint or (home / ".agents/skills/acme-sql/SKILL.md").is_file(), "Home got neither the new settings nor a refresh-hint")
        e.orch("Home", "relay", "refresh")
        check((home / ".agents/skills/acme-sql/SKILL.md").is_file(), "skill not installed")
        # the admin's keys live in orch's own key store, never in the workspace (no credentials.json since W2b 1.1)
        check(not (home / ".orch/secrets/credentials.json").exists(), "the key was written into the workspace")
        check("ACME_TOKEN" in e.orch("Home", "secret", "list")[1], "the admin's key is not in the key list")
        check("acme-secret-value" not in e.orch("Home", "secret", "list", "--json")[1], "secret list shows the value")
        check("acme-docs" in json.loads((home / ".orch/secrets/mcp.json").read_text())["mcpServers"], "mcp.json")
        check(not (e.ws("Pilatus") / ".agents/skills/acme-sql").exists(), "Pilatus got the skill")
        e.orch("Pilatus", "relay", "refresh")
        check(not (e.ws("Pilatus") / ".agents/skills/acme-sql").exists(), "Pilatus got the skill after refresh")
        ad.call("PUT", f"/admin/api/shared/assign/{i['Home']}", {"skills": [], "mcp": [], "credentials": []})
        e.orch("Home", "relay", "refresh")
        check(not (home / ".agents/skills/acme-sql").exists(), "skill not removed after unassign")
        check("ACME_TOKEN" not in e.orch("Home", "secret", "list")[1], "credential not removed")
        evil = tar_gz({"../x": "evil", "SKILL.md": "x"})
        r = ad.call("PUT", "/admin/api/shared/skills/evil", raw=evil)
        check(r.status in (400, 422), f"a ../ archive was accepted by the admin API: {r.status}")
    finally:
        for kind, n in (("skills", "acme-sql"), ("mcp", "acme-docs"), ("credentials", "ACME_TOKEN"), ("skills", "evil")):
            ad.call("DELETE", f"/admin/api/shared/{kind}/{n}")


@scenario("R12")
def r12(e):
    raise Skip("agent scenario (another lane)")


@scenario("R13")
def r13(e):
    """Admin reads messages decrypted; the relay DB holds no plain bodies (local)."""
    i = ids(e)
    e.orch("Pilatus", "relay", "send", i["Reports"], SECRET)
    r = e.rel.admin.call("GET", f"/admin/api/messages?workspace={i['Reports']}&type=text")
    check(r.status == 200 and SECRET in r.text, f"admin cannot read the message: {r.status}")
    if e.mode == "local":
        blob = b"".join(p.read_bytes() for p in e.rel.data.glob("relay.db*"))
        check(SECRET.encode() not in blob, "plain message body found in the database files")
        check(b"acme-secret-value" not in blob, "credential value found in the database")
        for p in (e.rel.data / "blobs").glob("*"):
            check(b"pilatus-only bytes" not in p.read_bytes(), "plain blob on disk")


@scenario("R15")
def r15(e):
    """Phone paired with Pilatus writes (the text becomes a ticket); Pilatus answers it (relay send ph_ + ask --phone), refresh lists the phone;
    Home (not paired with that phone) cannot reach it and is told what to do."""
    from scenarios_misc import pair, phone

    i, ph = pair(e, ["Pilatus"], label="R15 iPhone")
    r = phone(e, ph, "POST", "/v1/phone/send", {"to": i["Pilatus"], "text": "can you answer my phone"})
    check(r.status == 201, f"phone send: {r}")
    _, out, _ = e.orch("Pilatus", "relay", "refresh")
    check("phone" in out and "0 phones" not in out, f"refresh: {out}")
    d = json.loads((e.ws("Pilatus") / ".agents/skills/orch-relay/workspaces.json").read_text())
    check(ph[0] in [p["id"] for p in d.get("phones", [])], f"workspaces.json phones: {d.get('phones')}")
    _, out, _ = e.orch("Pilatus", "relay", "inbox")
    # a text from the phone becomes a ticket (the inbox says which); the text is the ticket's content
    check("Message from R15 iPhone" in out and "new ticket" in out, f"inbox: {out}")
    made = [t for t in tickets(e, "Pilatus") if "can you answer my phone" in json.dumps(t)]
    check(len(made) == 1, f"the phone text did not become exactly one ticket: {[t.get('title') for t in tickets(e, 'Pilatus')]}")
    e.orch("Pilatus", "relay", "send", ph[0], "yes, I can answer your phone")
    e.orch("Pilatus", "relay", "send", "R15 iPhone", "by name too")
    t = e.orchj("Pilatus", "ticket", "new", "R15 phone question")["id"]
    e.orch("Pilatus", "ask", t, "Ship it?", "--option", "yes", "--option", "no", "--recommend", "yes", "--phone")
    got = [x["message"]["body"]["text"] for x in phone(e, ph, "GET", "/v1/phone/messages").json()["items"]]
    # ask --phone also sends the ticket snapshot as a quiet note (mobile chat, V2-M1)
    check(got[:4] == ["Waiting for your answer", "by name too", "yes, I can answer your phone", "Got it: can you answer my phone"]
          and any("can you answer my phone" in x for x in got[4:]), f"phone messages: {got}")  # then the quiet ticket notes
    qs = [q for q in phone(e, ph, "GET", "/v1/phone/questions").json()["items"] if q["message"].get("ticket") == t]
    check(len(qs) == 1, f"phone questions: {qs}")
    # Home is not on this phone's list: refused with what to do, and its directory lists no such phone
    rc, out, err = e.orch("Home", "relay", "send", ph[0], "hi", ok=False)
    check(rc != 0 and "Phones" in (out + err) and "admin" in (out + err), f"Home -> phone: {rc} {out} {err}")
    e.orch("Home", "relay", "refresh")
    d = json.loads((e.ws("Home") / ".agents/skills/orch-relay/workspaces.json").read_text())
    check(ph[0] not in [p["id"] for p in d.get("phones", [])], "Home lists a phone it may not reach")
    check(not [x for x in phone(e, ph, "GET", "/v1/phone/messages").json()["items"] if x["message"]["body"]["text"] == "hi"], "Home reached the phone")
    return "showing the reply in the iPhone app: mobile lane (GET /v1/phone/messages, text push)"


@scenario("R16", local_only=True)
def r16(e):
    """Subscriber: admin creates it; pull; live stream sees a new event; signed push to a local receiver; rotate stops
    the old token; delete."""
    import hmac
    import threading
    import urllib.request
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from lib import free_port

    wid = e.connect_relay("Pilatus")[0]
    ad = e.rel.admin
    got: list[tuple[dict, bytes]] = []
    arrived = threading.Event()

    class Recv(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            got.append(({k.lower(): v for k, v in self.headers.items()}, body))
            arrived.set()
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a):
            pass

    port = free_port(e.used_ports)
    srv = HTTPServer(("127.0.0.1", port), Recv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    e.cleanup.append(srv.shutdown)

    def update(text, kind="result"):
        m = e.msg(wid, "phones", "text", {"text": text, "update": {"kind": kind, "title": "R16 export"}}, ticket="t_r16sub")
        r = e.rapi("Pilatus", "POST", "/v1/messages", m)
        check(r.status == 201, f"post update: {r}")
        return m["id"]

    # create (admin API): results on, push to the local receiver
    r = ad.call("POST", "/admin/api/subscribers", {"name": "R16 bot", "workspaces": [wid],
                                                    "push_url": f"http://127.0.0.1:{port}/hook"})
    check(r.status == 201, f"create subscriber: {r}")
    j = r.json()
    sid, tok, secret = j["subscriber"]["id"], j["token"], j["push_secret"]
    e.cleanup.append(lambda: ad.call("DELETE", f"/admin/api/subscribers/{sid}"))
    check(tok.startswith("sub_") and secret.startswith("whsec_") and j["link"].endswith(f"/v1/sub/{tok}"), f"create: {j}")
    sub = e.rel.url + f"/v1/sub/{tok}"

    # pull
    first = update("R16 first result")
    r = http("GET", sub + "/events")
    check(r.status == 200 and first in [i["id"] for i in r.json()["items"]], f"pull: {r}")
    r = http("GET", e.rel.url + "/v1/sub/-/events", {"Authorization": f"Bearer {tok}"})
    check(r.status == 200 and r.json()["items"][-1]["text"] == "R16 first result", f"pull with Bearer: {r}")

    # push of the first event, signed as relay-api.md says: v1=hex HMAC-SHA256(secret, ts + "." + body)
    check(arrived.wait(15), "no push within 15 s")
    h, body = got[0]
    ts = h["x-orch-timestamp"]
    want = "v1=" + hmac.new(secret.encode(), ts.encode() + b"." + body, "sha256").hexdigest()
    check(hmac.compare_digest(h["x-orch-signature"], want), "push signature does not verify")
    check(abs(time.time() - int(ts)) < 300 and h["x-orch-event-id"] == first == json.loads(body)["id"], f"push headers: {h}")

    # live stream (SSE): a new event arrives
    resp = urllib.request.urlopen(sub + "/stream", timeout=15)
    check(resp.status == 200 and resp.headers["content-type"].startswith("text/event-stream"), "stream did not open")
    second = update("R16 second result")
    frame: dict[str, str] = {}
    while "data" not in frame:
        raw = resp.readline()
        check(raw != b"", "the stream ended before an event")
        line = raw.decode().rstrip("\r\n")
        if ":" in line and not line.startswith(":"):
            k, _, v = line.partition(":")
            frame[k] = v.lstrip()
    ev = json.loads(frame["data"])
    check(frame.get("id") == second and frame.get("event") == "update" and ev["text"] == "R16 second result", f"stream: {frame}")

    # rotate: the old token stops working, the open stream ends, the new one works
    r = ad.call("POST", f"/admin/api/subscribers/{sid}/token")
    check(r.status == 200 and r.json()["token"] != tok, f"rotate: {r}")
    new = r.json()["token"]
    check(http("GET", sub + "/events").status == 401, "old token still works after rotate")
    try:
        rest = resp.read()
    except OSError as x:
        raise Fail(f"stream not closed after rotate: {x}") from None
    check(b"R16" not in rest, f"the stream sent more after rotate: {rest[:200]!r}")
    check(http("GET", e.rel.url + f"/v1/sub/{new}/events").status == 200, "new token refused")

    # delete
    check(ad.call("DELETE", f"/admin/api/subscribers/{sid}").status in (200, 204), "delete")
    check(http("GET", e.rel.url + f"/v1/sub/{new}/events").status == 401, "token works after delete")
    check(sid not in [s["id"] for s in ad.call("GET", "/admin/api/subscribers").json()["items"]], "still listed after delete")


@scenario("R17")
def r17(e):
    """#865 F1: a workspace text arrives, the receiver's Chat thread (what the dashboard shows) holds the peer's
    message under the peer's workspace id, and the reply reaches the sender's thread. Scripted, no agent."""
    try:
        i = ids(e)
    except Fail as exc:  # expected-fail until #799 makes `orch relay connect` a plain CLI action
        if "Do this in the dashboard" in str(exc):
            raise Skip(f"xfail #799: relay connect from the CLI is refused ({str(exc)[:80]})") from None
        raise
    me = "human:e2e"
    # the reply needs a rule too (relay_all only lets Pilatus write to Reports)
    cur = e.rel.admin.call("GET", "/admin/api/rules").json() or {"rules": []}
    old = cur.get("rules", [])
    r = e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old + [
        {"from": i["Reports"], "to": i["Pilatus"], "text": True, "files": False, "delegate": False, "start": False}]})
    check(r.status == 200, f"rule for the reply: {r}")
    e.cleanup.append(lambda: e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old}))
    e.accept_relay_peers()  # the reply rule lists Pilatus for Reports' side too (message keys, ORCH-1202)
    text, back = "R17 hello from Pilatus", "R17 reply from Reports"
    e.orch("Pilatus", "chat", "send", i["Reports"], text, by=me)
    e.orch("Reports", "relay", "inbox")  # the pull imports a workspace text into its Chat thread
    t = e.orchj("Reports", "chat", "thread", i["Pilatus"], "--sync", by=me)
    got = [m for m in t["messages"] if m.get("text") == text]
    check(len(got) == 1 and got[0]["by"] == i["Pilatus"], f"receiver thread lacks the peer text: {t['messages']}")
    check(e.orchj("Reports", "chat", "sync", by=me), "contacts after sync")
    e.orch("Reports", "chat", "send", i["Pilatus"], back, by=me)
    e.orch("Pilatus", "relay", "inbox")
    t = e.orchj("Pilatus", "chat", "thread", i["Reports"], "--sync", by=me)
    sides = {m["text"]: m["by"] for m in t["messages"] if m.get("text")}  # O-26: a file or a handed-over task is a line without text
    check(sides.get(text) == "you" and sides.get(back) == i["Reports"], f"sender thread: {sides}")


@scenario("R18", local_only=True)
def r18(e):
    """The relay admin page like a person (ORCH-895): sign in with the token form, make a group with two workspaces,
    allow one way under Who can do what (with a connection already listed, as in the full run), make a phone code for
    a person with a right on one workspace; the admin API and a phone pairing with that code show the result. Every page also at 390 wide
    without sideways scrolling. Browser half: relay_admin.cjs."""
    import secrets as _s

    from scenarios_look import browser_half

    names = {}
    for n in ("R18-Alp", "R18-Bern", "R18-Chur"):
        r = e.rel.admin.call("POST", "/admin/api/workspaces", {"name": e.label(n), "description": f"{n} test", "tags": ["r18"]})
        check(r.status == 201, f"admin add {n}: {r}")
        names[n] = r.json()["id"]
        e.cleanup.append(lambda i=r.json()["id"]: e.rel.admin.call("DELETE", f"/admin/api/workspaces/{i}"))
    a, b = e.label("R18-Alp"), e.label("R18-Bern")
    # One connection already exists, as in the full run where earlier scenarios leave theirs: the page then shows its
    # list, not the empty state, and R18 alone walks the same page the full run does (ORCH-3513, ORCH-3514)
    old = (e.rel.admin.call("GET", "/admin/api/rules").json() or {}).get("rules", [])
    seed = {"from": names["R18-Chur"], "to": names["R18-Alp"],
            "text": True, "files": True, "delegate": False, "start": False}
    r = e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old + [seed]})
    check(r.status == 200, f"seed a connection: {r}")
    e.cleanup.append(lambda: e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old}))
    group = "R18 " + _s.token_hex(2)
    # ORCH-4504: a phone code is for a person and reaches what that person may; the page picks this person
    person = "R18 person " + _s.token_hex(2)
    r = e.rel.admin.call("POST", "/admin/api/people", {"name": person, "workspaces": {names["R18-Alp"]: "owner"}})
    check(r.status == 201, f"admin add {person}: {r}")
    e.cleanup.append(lambda i=r.json()["id"]: e.rel.admin.call("DELETE", f"/admin/api/people/{i}"))
    tok = e.tmp / "r18-admin-token"
    tok.write_text(e.rel.admin.token)
    tok.chmod(0o600)
    def drop_group():
        gs = (e.rel.admin.call("GET", "/admin/api/groups").json() or {}).get("items", [])
        for g in gs:
            if g.get("name") == group:
                e.rel.admin.call("DELETE", f"/admin/api/groups/{g['id']}")
    e.cleanup.append(drop_group)  # also when the browser half fails half way
    try:
        got = browser_half(e, "relay_admin.cjs", e.rel.admin_url, str(tok), a, b, group, os.environ.get("E2E_SHOTS", ""),
                           person)
    finally:
        tok.unlink()
    check(got.get("signedIn") and got.get("groupDone") and got.get("ruleSaved"), f"browser steps: {got}")
    check(not got["errors"], f"script errors on the admin page: {got['errors'][:3]}")
    wide = [r for r, h in got["narrow"].items() if h]
    check(not wide, f"admin pages scroll sideways at 390: {wide}")
    # ORCH-4159 (e2e r12 #13, #14): the QR fits its white box at both widths; Groups was shot after its refresh
    check(got.get("qrFits") == {"1440": True, "390": True}, f"the pairing QR leaves its box: {got.get('qrFits')}")
    check(got.get("groupCount") == 2, f"Groups did not show the 2 new members: {got.get('groupCount')}")
    groups = (e.rel.admin.call("GET", "/admin/api/groups").json() or {}).get("items", [])
    mine = [g for g in groups if g.get("name") == group]
    check(len(mine) == 1, f"group {group} not in the admin API: {str(groups)[:300]}")
    members = {m if isinstance(m, str) else m.get("id") for m in mine[0].get("members", [])}
    check({names["R18-Alp"], names["R18-Bern"]} <= members, f"group members {members}")
    rules = (e.rel.admin.call("GET", "/admin/api/rules").json() or {}).get("rules", [])
    check(any(x["from"] == names["R18-Alp"] and x["to"] == names["R18-Bern"] and x.get("text") for x in rules),
          f"no saved rule {a} -> {b}: {rules[-3:]}")
    code = got.get("pairLink", "").partition("code=")[2]
    check(code.startswith("pc_"), f"phone code link: {got.get('pairLink')}")
    p = http("POST", e.rel.url + "/v1/phone/pair", None, {"code": code, "name": "R18 phone"})
    check(p.status == 201, f"pair with the page's code: {p}")
    e.cleanup.append(lambda i=p.json()["phone_id"]: e.rel.admin.call("DELETE", f"/admin/api/phones/{i}"))
    check([w["id"] for w in p.json()["workspaces"]] == [names["R18-Alp"]], f"phone reaches {p.json()['workspaces']}")
    return "group, rule and phone code made on the page; admin pages at 390"


@scenario("R19", local_only=True)
def r19(e):
    """R3.1 at-least-once (ORCH-1998): Reports offline while Pilatus sends; the relay restarts with two messages
    waiting in Pilatus's outbox; a Chat send after the restart never overtakes them; the relay keeps what it stored
    before the restart; a raw duplicate is shown once; unknown fields from a newer peer are ignored, not refused."""
    import subprocess

    from lib import wait_http
    from scenarios_v2 import _restart_relay

    i = ids(e)
    rep = i["Reports"]
    e.orch("Pilatus", "relay", "send", rep, "r19-msg-1")
    binary, env = _restart_relay(e)
    e.rel.proc.terminate()
    e.rel.proc.wait(timeout=15)
    try:
        for n in (2, 3):
            r = e.orchj("Pilatus", "relay", "send", rep, f"r19-msg-{n}")
            check(r.get("sent") is False, f"a send with the relay down must report sent=false: {r}")
        waiting = e.orchj("Pilatus", "relay", "outbox")["waiting"]
        check(len(waiting) == 2, f"orch relay outbox does not show the two queued messages: {waiting}")
    finally:
        log = open(e.tmp / "relay-r19.log", "w")
        e.rel.proc = subprocess.Popen([binary], env=env, stdout=log, stderr=log, cwd=e.tmp)
        e.pids.append(e.rel.proc.pid)
    check(wait_http(e.rel.url + "/health", 30), "relay did not come back")
    # Chat sends through the same path as every helper, without the CLI's resend first: it must wait its turn
    e.orch("Pilatus", "chat", "send", rep, "r19-msg-4", by="human:e2e")
    check(not e.orchj("Pilatus", "relay", "outbox")["waiting"], "outbox not empty after the relay came back")
    raw = e.rapi("Reports", "GET", "/v1/inbox").json()["items"]
    want = [f"r19-msg-{n}" for n in (1, 2, 3, 4)]
    order = [m["body"].get("text") for m in raw if m["type"] == "text" and str(m["body"].get("text", "")).startswith("r19-msg")]
    check(order == want, f"relay order after restart: {order}")
    # a newer peer: unknown top-level and body fields; the same message posted twice
    m = e.msg(i["Pilatus"], rep, "text", {"text": "r19-newer", "future_body_field": {"x": 1}}, future_top_field="v9")
    a, b = e.rapi("Pilatus", "POST", "/v1/messages", m), e.rapi("Pilatus", "POST", "/v1/messages", m)
    check(a.status == 201 and b.status == 200 and (b.json() or {}).get("duplicate") is True, f"dup post {a} {b}")
    items = inbox(e, "Reports")
    cli = [x["body"].get("text") for x in items if x["type"] == "text" and str(x["body"].get("text", "")).startswith("r19-")]
    check(cli == want + ["r19-newer"], f"CLI inbox (order, once each, newer fields): {cli}")
    again = [x for x in inbox(e, "Reports") if str(x.get("body", {}).get("text", "")).startswith("r19-")]
    check(not again, f"a delivered message was shown again: {again}")
    seen = json.loads((e.ws("Reports") / ".orch/inbox-seen.json").read_text())
    check(m["id"] in seen, "the newer peer's message is not marked seen")


@scenario("R20")
def r20(e):
    """ORCH-2575: a plain text from a connected workspace that names no ticket there becomes a ticket of its own (never
    Chat) and the sender hears its key. Without a standing allow it waits for the person's OK (Work on it), then a helper
    starts by itself; a follow-up about the same request lands on that ticket. A workspace the person lets give tasks
    (Always) gets its next request started with no click at all."""
    e.ensure_addons()
    _automation_on(e, "Reports")
    # Turning the add-on on starts its background loop; a pass of `run --once` takes no lock, so both passes could
    # start a helper for the same released request (nightly 30 Nov: 3 runs of 2, ORCH-2652). Every pass is a step
    # of this scenario (_sched_once), as in V3-P10 and the W2W scenarios.
    e.sh(["orch", "automation", "stop"], cwd=e.ws("Reports"))
    check(e.sh(["orch", "automation", "status"], cwd=e.ws("Reports"))[0] == 1, "the background automation did not stop")
    i = ids(e)
    # the receipt needs a rule back (relay_all only lets Pilatus write to Reports); R17 may have added it already
    cur = (e.rel.admin.call("GET", "/admin/api/rules").json() or {}).get("rules", [])
    if not any(r["from"] == i["Reports"] and r["to"] == i["Pilatus"] and r.get("text") for r in cur):
        r = e.rel.admin.call("PUT", "/admin/api/rules", {"rules": cur + [
            {"from": i["Reports"], "to": i["Pilatus"], "text": True, "files": False, "delegate": False, "start": False}]})
        check(r.status == 200, f"rule for the receipt: {r}")
        e.cleanup.append(lambda: e.rel.admin.call("PUT", "/admin/api/rules", {"rules": cur}))
        e.accept_relay_peers()
        e.orch("Reports", "relay", "refresh")
    log = _fake_agent(e, e.ws("Reports"))
    _sched_once(e, "Reports")  # what earlier scenarios left runs first, not inside the counts below
    wait_for(lambda: _agent_starts(log) <= _agent_runs(log), 30, 0.5)
    runs = _Runs(e, "Reports", log)

    def made(words):
        return [t for t in tickets(e, "Reports") if t["title"].endswith(words)]

    pt = e.orchj("Pilatus", "ticket", "new", "R20 invoice check")["id"]
    e.orch("Pilatus", "relay", "send", i["Reports"], "R20 please check the November invoice", "--ticket", pt)
    _sched_once(e, "Reports")
    new = made("R20 please check the November invoice")
    check(len(new) == 1 and not new[0].get("general"), f"one new ticket for the request: {[t['title'] for t in new]}")
    t = new[0]
    q = [x for x in t["questions"] if x.get("kind") == "relay:request"]
    check(len(q) == 1 and q[0]["answer"] is None, f"the request waits for the person's OK: {t['questions']}")
    check(not runs.on(), f"a helper started before the person's OK: {runs}")
    def heard():  # the receipt leaves Reports's outbox a moment after the pass: Pilatus pulls until it is there
        inbox(e, "Pilatus")
        return any(f"On their ticket {t['key']}" in h["text"] for h in tload(e.ws("Pilatus"), pt)["history"])

    ok = wait_for(heard, 40, 2)
    said = [h["text"] for h in tload(e.ws("Pilatus"), pt)["history"]]
    check(ok, f"the sender did not hear the ticket key: {said[-4:]}")

    e.orch("Pilatus", "relay", "send", i["Reports"], "R20 it is urgent", "--ticket", pt)
    _sched_once(e, "Reports")
    lines = [h["text"] for h in tload(e.ws("Reports"), t["id"])["history"]]
    check(any("R20 it is urgent" in s for s in lines), f"the follow-up is not on the request's ticket: {lines[-4:]}")
    check(len(made("R20 it is urgent")) == 0 and not runs.on(), f"the follow-up made a ticket or a run: {runs}")

    e.person_at_terminal("Reports", "answer", t["id"], q[0]["id"], "Work on it")
    _sched_once(e, "Reports")
    check(runs.reach([t["id"]]), f"not one helper on the request's ticket {t['id']} after Work on it: {runs}")

    # Always for Pilatus's tasks: its next request starts with no click
    e.orch("Pilatus", "relay", "delegate", i["Reports"], "R20 standing task", "--text", "the first task")
    dm = [m for m in inbox(e, "Reports") if m["type"] == "delegate"]
    e.person_at_terminal("Reports", "relay", "allow", dm[-1]["id"], "--permanent")
    inbox(e, "Pilatus")  # stores the received allow token
    _sched_once(e, "Reports")
    task = made("R20 standing task")
    check(len(task) == 1, f"one ticket for the allowed task: {[x['title'] for x in task]}")
    check(runs.reach([t["id"], task[0]["id"]]), f"the allowed task {task[0]['id']} did not run once: {runs}")
    e.orch("Pilatus", "relay", "send", i["Reports"], "R20 a second request")
    _sched_once(e, "Reports")
    second = made("R20 a second request")
    check(len(second) == 1 and second[0]["questions"] == [], f"a started ticket with no card: {second}")
    check(runs.reach([t["id"], task[0]["id"], second[0]["id"]]),
          f"the second request {second[0]['id']} did not start by itself, once: {runs}")


@scenario("R21")
def r21(e):
    """ORCH-5122: a message the relay refused is not shown as sent. Pilatus and Reports are paired and have talked;
    the admin takes the pair away; before Pilatus refreshes its list, its helper writes to Reports by name and hands
    it a task. Both are refused, in words that name Reports and the next step (never "this id"). After the admin gave
    the pair back: neither is a line of the sent log, nothing waits, Reports never gets them, and the conversation
    and `orch ticket show` say "Not sent" with the reason (before: "Sent" and "Waiting for Reports"). With a browser
    here, Chat > Reports in the dashboard is checked too (pictures at 1280, 1920 and 390 into E2E_SHOTS)."""
    i = ids(e)
    name = e.label("Reports")
    text, task = "R21 are you still there?", "R21 draw the logo"
    e.orch("Pilatus", "relay", "refresh")
    pt = e.orchj("Pilatus", "ticket", "new", "R21 parts order")["id"]
    e.orch("Pilatus", "relay", "send", name, "R21 first hello", "--ticket", pt)
    rules = (e.rel.admin.call("GET", "/admin/api/rules").json() or {}).get("rules", [])
    apart = [r for r in rules if {r["from"], r["to"]} != {i["Pilatus"], i["Reports"]}]

    def put(rs, what):
        r = e.rel.admin.call("PUT", "/admin/api/rules", {"rules": rs})
        check(r.status == 200, f"{what}: {r}")

    put(apart, "take the pair away")
    try:
        rc, out, err = e.orch("Pilatus", "relay", "send", name, text, "--ticket", pt, ok=False)
        said = out + err
        check(rc != 0, f"a text to a workspace the admin took away was not refused: {said[-200:]}")
        check(f"{name} is not in your list yet" in said and "orch relay refresh" in said and "with this id" not in said,
              f"the refusal does not name {name} and the next step: {said[-300:]}")
        rc, out, err = e.orch("Pilatus", "relay", "delegate", name, task, "--text", "in blue", "--ticket", pt, ok=False)
        check(rc != 0 and f"{name} is not in your list yet" in out + err, f"the task was not refused in words: {(out + err)[-300:]}")
    finally:
        put(rules, "give the pair back")
    e.accept_relay_peers()
    e.orch("Pilatus", "relay", "refresh")

    log = e.ws("Pilatus") / ".orch" / "run" / "relay" / "sent.jsonl"
    sent = [json.loads(ln).get("preview") for ln in log.read_text().splitlines()] if log.is_file() else []
    check("R21 first hello" in sent and text not in sent and task not in sent, f"the sent log keeps a refused message: {sent[-5:]}")
    waits = list((e.ws("Pilatus") / ".orch" / "outbox").glob("m_*.json"))
    check(not waits, f"a refused message waits in the outbox: {[w.name for w in waits]}")
    got = [str((m.get("body") or {}).get("text") or (m.get("body") or {}).get("title") or "") for m in inbox(e, "Reports")]
    check("R21 first hello" in got and text not in got and task not in got, f"Reports' inbox: {got[-5:]}")

    rows = e.orchj("Pilatus", "chat", "thread", i["Reports"], by="human:e2e")["messages"]
    label = lambda m: (m.get("status") or {}).get("label") or ""  # noqa: E731
    first = [m for m in rows if m.get("text") == "R21 first hello"]
    refused = [m for m in rows if m.get("text") == text]
    handed = [m for m in rows if (m.get("task") or {}).get("title") == task]
    check(len(first) == 1 and not label(first[0]).startswith("Not sent"), f"the text that went out: {first}")
    check(len(refused) == 1 and label(refused[0]).startswith(f"Not sent: {name} is not in your list yet"),
          f"Chat does not say the refused text was not sent: {refused}")
    check(len(handed) == 1 and label(handed[0]) == "Not sent" and "not in your list yet" in handed[0]["task"].get("note", ""),
          f"Chat does not say the refused task was not sent: {handed}")
    shown = e.orch("Pilatus", "ticket", "show", pt)[1]
    check(f"{name}: Not sent: " in shown and "Waiting for" not in shown, f"orch ticket show: {shown[-400:]}")
    return "refused text and task are Not sent, with the reason" + _r21_dashboard(e, i["Reports"], text, task)


def _r21_dashboard(e, ws: str, text: str, task: str) -> str:
    """Chat > Reports in Pilatus' dashboard, like a person sees it. Needs node and Playwright; without them the
    checks above still count."""
    from scenarios_look import browser_half, find_node, find_pw_dir

    if not find_pw_dir() or not find_node(e.path):
        return "; dashboard not checked (no browser here)"
    rc, out, err = e.addon_add("Pilatus", "dashboard")
    check(rc == 0, f"addon add dashboard: {(err or out)[-300:]}")
    try:
        e.orch("Pilatus", "start", "--no-open")
        url = next((a["url"] for r in e.orchj("Pilatus", "status") for a in r["addons"] if a["addon"] == "dashboard"), "")
        launch = next((x["url"] for x in e.orchj("Pilatus", "start", "--print-launch-url").get("launch") or []
                       if x.get("addon") == "dashboard"), "")
        check(url and "#launch=" in launch, "the dashboard did not start with a sign-in link")
        got = browser_half(e, "dash_refused_text.cjs", url, launch, ws, text, task, os.environ.get("E2E_SHOTS", ""))
        check(not got["errors"] and got["noOverflow"], f"dashboard: errors or a cut-off layout: {got}")
        return f"; Chat in the dashboard says so too ({len(got['shots'])} pictures)"
    finally:
        e.sh(["orch", "stop", "--all"], cwd=e.path_of("Pilatus"))
