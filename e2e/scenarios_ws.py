"""Workspace (W) and add-on (A) scenarios: CLI only, fake agent for the automation."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from lib import Fail, Skip, check, scenario, wait_for


def snapshot(d: Path) -> dict:
    out = {}
    for p in sorted(d.rglob("*")):
        if ".git" in p.parts or "diag" in p.relative_to(d).parts[:2]:  # .orch/diag is the debug log: it grows with every command
            continue
        if p.is_symlink():
            out[str(p.relative_to(d))] = "link:" + os.readlink(p)
        elif p.is_file():
            out[str(p.relative_to(d))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def tload(ws: Path, tid: str) -> dict:
    return json.loads((ws / ".orch" / "tickets" / f"{tid}.json").read_text())


EVID = '{"type":"commit","ref":"abc1234"}'


@scenario("W0")
def w0(e):
    """The REAL one-liner from GitHub raw (ref from E2E_INSTALL_REF, default develop) in a bare HOME without uv."""
    ref = os.environ.get("E2E_INSTALL_REF", "develop")
    home = e.tmp / "w0home"
    home.mkdir(parents=True)
    # like lane C's test network: a TEST install, and the workspace + tool home under <real home>/.orch-test
    # (never the real ~/.orch-tool); update runs as a plain person command
    real = Path(os.environ.get("E2E_REAL_HOME") or Path.home())
    base = real / ".orch-test" / f"e2e-w0-{os.getpid()}"
    ohome = base / "home"
    (base / "proj").mkdir(parents=True)
    ohome.mkdir()
    e.cleanup.append(lambda: shutil.rmtree(base, ignore_errors=True))
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "USER": "e2e", "LANG": "C.UTF-8", "TERM": "dumb",
           "GIT_TERMINAL_PROMPT": "0", "ORCH_REF": ref, "ORCH_HOME": str(ohome), "ORCH_HOME_STRICT": "1",
           "ORCH_INSTALL_KIND": "test"}
    url = f"https://raw.githubusercontent.com/severinlindenmann/orch/{ref}/install.sh"

    def run(cmd, cwd=None, timeout=600, input=None):
        p = subprocess.run(cmd, cwd=cwd or home, env=env, capture_output=True, text=True, timeout=timeout, input=input)
        return p.returncode, p.stdout, p.stderr

    check(shutil.which("uv", path=env["PATH"]) is None, "uv must not be on the bare PATH")
    # Download first, with retries, then run it: in `curl ... | sh` a failed download is an empty script that
    # "succeeds", and W0 then said "installer did not fetch uv" (19 reruns on 24-26 Dec, ORCH-6239).
    script = home / "install.sh"
    rc, out, err = run(["curl", "-fsSL", "--retry", "5", "--retry-all-errors", "--retry-max-time", "120", "-o", str(script), url])
    check(rc == 0, f"install.sh could not be downloaded rc={rc}: {(err or out)[-300:]}")
    rc, out, err = run(["sh", str(script)])
    check(rc == 0, f"installer failed rc={rc}: {(err or out)[-300:]}")
    check(
        (home / ".local/bin/uv").exists() or (home / ".cargo/bin/uv").exists(),
        f"installer did not fetch uv: {(err or out)[-300:]}",
    )
    env["PATH"] = f"{home}/.local/bin:{env['PATH']}"
    rc, out, err = run(["orch", "--version"])
    check(rc == 0 and "orch" in out.lower(), f"orch --version: {out!r} {err[-200:]}")
    proj = base / "proj"
    rc, out, err = run(["orch", "init"], cwd=proj)
    check(rc == 0 and (proj / ".orch/tickets").is_dir(), f"orch init: {err[-200:]}")
    skill = proj / ".agents/skills/orch/SKILL.md"
    skill.write_text("tampered\n")
    rc, out, err = run(["orch", "update"], cwd=proj)
    check(rc == 0 and skill.read_text() != "tampered\n", f"orch update did not refresh the skill: rc={rc} {err[-200:]}")
    return f"one-liner ({ref}) -> uv fetched, version, init, update ok"


@scenario("W1")
def w1(e):
    """orch init on an empty folder; second run changes nothing."""
    d = e.tmp / "w1-empty"
    d.mkdir()
    rc, out, err = e.sh(["orch", "init"], cwd=d)
    check(rc == 0, f"init failed: {err}")
    check((d / ".orch/tickets").is_dir(), ".orch/tickets missing")
    check((d / ".agents/skills/orch/SKILL.md").is_file(), "orch skill missing")
    check((d / ".orch/harness/AGENTS.orch.md").is_file(), "orch block missing under .orch/harness")
    check(not (d / "AGENTS.md").exists() and not (d / "CLAUDE.md").exists() and not (d / ".gitignore").exists(), "init wrote a team file")
    check((d / ".claude/skills/orch").is_symlink() and (d / ".claude/skills/orch/SKILL.md").is_file(), ".claude/skills/orch is not a link")
    check("@.orch/harness/AGENTS.orch.md" in (d / "CLAUDE.local.md").read_text(), "CLAUDE.local.md lacks the import")
    gi = (d / ".orch/.gitignore").read_text()
    for line in (".local-id", "secrets/", "inbox/", "inbox-seen.json", "addons/"):
        check(line in gi.splitlines(), f".orch/.gitignore lacks {line}")
    before = snapshot(d)
    rc, _, err = e.sh(["orch", "init"], cwd=d)
    check(rc == 0, f"second init failed: {err}")
    after = snapshot(d)
    check(before == after, f"second init changed: {[k for k in after if after.get(k) != before.get(k)]}")
    return "Windows junction part not run (macOS host)"


@scenario("W2")
def w2(e):
    """Agent (claude -p) makes a ticket, adds checks, does the work."""
    raise Skip("agent scenario (another lane)")


@scenario("W3")
def w3(e):
    """check done without evidence is refused (exit 2); with evidence it is done."""
    ws = e.ws("Pilatus")
    t = e.orchj(ws, "ticket", "new", "W3 evidence")["id"]
    e.orch(ws, "check", "add", t, "Do the thing")
    rc, out, err = e.orch(ws, "check", "done", t, "c1", ok=False)
    check(rc == 2, f"expected exit 2, got {rc}")
    check(err.startswith("Refused:") and ("proof" in err.lower() or "evidence" in err.lower()), f"reason not plain: {err!r}")
    check(not tload(ws, t)["checklist"][0]["done"], "check was marked done anyway")
    e.orch(ws, "check", "done", t, "c1", "--evidence", EVID)
    c = tload(ws, t)["checklist"][0]
    check(c["done"] and c["evidence"][0]["ref"] == "abc1234", f"not done with evidence: {c}")


@scenario("W4")
def w4(e):
    """ticket status done by an agent is refused while a checked item lacks evidence (a person's Done is a plain
    action since #799 P4, so the scenario acts as the agent)."""
    ws = e.ws("Pilatus")
    t = e.orchj(ws, "ticket", "new", "W4 status")["id"]
    e.orch(ws, "check", "add", t, "Item A")
    p = ws / ".orch/tickets" / f"{t}.json"
    d = json.loads(p.read_text())
    d["checklist"][0]["done"] = True  # hand-edited: checked, no evidence
    p.write_text(json.dumps(d))
    rc, _, err = e.orch(ws, "ticket", "status", t, "done", ok=False, by="agent:e2e")
    check(rc == 2 and "evidence" in err.lower(), f"expected refusal, got rc={rc} {err!r}")
    d["checklist"][0]["evidence"] = [{"type": "note", "ref": "checked by hand"}]
    p.write_text(json.dumps(d))
    e.orch(ws, "ticket", "summary", t, "W4 done.", by="agent:e2e")
    e.orch(ws, "ticket", "status", t, "done", by="agent:e2e")
    # an UNCHECKED item blocks done too; a dropped ticket is not affected
    t2 = e.orchj(ws, "ticket", "new", "W4 unchecked")["id"]
    e.orch(ws, "check", "add", t2, "never done")
    rc, _, err = e.orch(ws, "ticket", "status", t2, "done", ok=False, by="agent:e2e")
    check(rc == 2 and "not checked" in err.lower(), f"unchecked item must refuse done, got rc={rc} {err!r}")
    e.orch(ws, "ticket", "status", t2, "dropped")
    return "refusal ok (checked without evidence, and unchecked)"


@scenario("W5")
def w5(e):
    """Question with options + recommendation, status waiting; human answers via CLI."""
    ws = e.ws("Pilatus")
    t = e.orchj(ws, "ticket", "new", "W5 question")["id"]
    e.orch(ws, "ask", t, "Which colour?", "--option", "red", "--option", "blue", "--recommend", "blue", by="agent:claude-code")
    d = tload(ws, t)
    check(d["status"] == "waiting" and d["waiting_on"] == {"kind": "question", "ref": "q1"}, f"not waiting: {d['status']}")
    # an option matches case-insensitively and is stored in its own spelling; other text is a free answer (#21)
    e.person(ws, "answer", t, "q1", "BLUE")
    q = tload(ws, t)["questions"][0]
    check(q["answer"] == "blue" and q["answered_by"].startswith("human:") and q["via"] == "cli", f"answer fields {q}")
    # The answer starts the helper again (a stub here): Working while that run holds the ticket, Ready once
    # the stub has ended. Which one the next read sees is timing (a busy Mac's local check saw Ready, 23 Nov,
    # ORCH-1124); resumed means it no longer waits.
    d = tload(ws, t)
    check(d["status"] in ("active", "ready") and d["waiting_on"] is None, f"ticket did not resume: {d['status']}")


@scenario("W5T")
def w5t(e):
    """Take a question back (G3): it leaves `orch needs`, the ticket stops waiting, an answer afterwards is refused."""
    ws = e.ws("Pilatus")
    t = e.orchj(ws, "ticket", "new", "W5T question")["id"]
    e.orch(ws, "ask", t, "Which size?", "--option", "S", "--option", "L", "--recommend", "S", by="agent:claude-code")
    check(any(r["ticket"] == t for r in e.orchj(ws, "needs")), "the question must be in needs")
    e.orch(ws, "ask", t, "--take-back", "q1", "no longer needed", by="agent:claude-code")
    d = tload(ws, t)
    check(d["questions"][0]["taken_back"]["reason"] == "no longer needed" and d["waiting_on"] is None, f"take back {d}")
    check(d["history"][-1]["text"] == "Taken back: no longer needed", "history line")
    check(not any(r["ticket"] == t for r in e.orchj(ws, "needs")), "a taken-back question must leave needs")
    rc, out, err = e.orch(ws, "review", "answer", t, "q1", "--verdict", "ok", "--picked", "S", by="human:sev", ok=False)
    check(rc != 0 and "taken back: no longer needed" in (out + err), f"answer must be refused: {out!r} {err!r}")
    return "taken back: left needs, refused an answer"


@scenario("W8")
def w8(e):
    """F2 loop: an item checked without evidence is refused at done; a fitting evidence entry makes it clean."""
    ws = e.ws("Pilatus")
    t = e.orchj(ws, "ticket", "new", "W8 evidence loop")["id"]
    e.orch(ws, "check", "add", t, "Write the fix")
    e.orch(ws, "check", "add", t, "Run the tests")
    e.orch(ws, "check", "done", t, "c2", "--command", "pytest -q", by="agent:e2e")
    p = ws / ".orch/tickets" / f"{t}.json"
    d = json.loads(p.read_text())
    d["checklist"][0]["done"] = True  # an agent's hand edit: checked, no evidence
    p.write_text(json.dumps(d))
    rc, _, err = e.orch(ws, "ticket", "status", t, "done", ok=False, by="agent:e2e")
    check(rc == 2 and "c1" in err and "without evidence" in err, f"c1 must be flagged: rc={rc} {err!r}")
    e.orch(ws, "check", "done", t, "c1", "--commit", "abc1234", by="agent:e2e")
    c = tload(ws, t)["checklist"]
    check(all(x["done"] and x["evidence"] for x in c), f"every item needs its evidence: {c}")
    e.orch(ws, "ticket", "summary", t, "W8 done.", by="agent:e2e")
    e.orch(ws, "ticket", "status", t, "done", by="agent:e2e")
    st = tload(ws, t)["status"]  # an agent's finish goes to a person's review
    check(st in ("done", "review"), f"ticket must finish once every item has evidence: {st}")
    return "flagged without evidence, clean with commit + command evidence"


@scenario("W9")
def w9(e):
    """F2 loop: ask sets waiting_on, the agent goes on with an independent item, the answer is there on its next run."""
    ws = e.ws("Pilatus")
    t = e.orchj(ws, "ticket", "new", "W9 waiting")["id"]
    e.orch(ws, "check", "add", t, "Needs the colour")
    e.orch(ws, "check", "add", t, "Independent step")
    e.orch(ws, "ask", t, "Which colour?", "--option", "red", "--option", "blue", "--recommend", "blue", by="agent:e2e")
    d = tload(ws, t)
    check(d["status"] == "waiting" and d["waiting_on"] == {"kind": "question", "ref": "q1"}, f"not waiting: {d['status']}")
    e.orch(ws, "check", "done", t, "c2", "--note", "did the part that needs no answer", by="agent:e2e")
    d = tload(ws, t)
    check(d["checklist"][1]["done"] and d["waiting_on"] == {"kind": "question", "ref": "q1"}, "waiting must survive the work")
    e.person(ws, "answer", t, "q1", "red")
    d = tload(ws, t)
    check(d["waiting_on"] is None and d["questions"][0]["answer"] == "red", f"answer not recorded: {d['questions'][0]}")
    _, out, _ = e.orch(ws, "ticket", "show", t, by="agent:e2e")  # the next run reads the ticket first
    check("Answered q1" in out and "red" in out, f"the answer must be in what the agent reads: {out[-300:]}")
    e.orch(ws, "check", "done", t, "c1", "--note", "used red", by="agent:e2e")
    check(tload(ws, t)["checklist"][0]["done"], "the dependent item is done after the answer")
    return "waiting_on set, independent item done meanwhile, answer picked up"


@scenario("W10")
def w10(e):
    """R2.7: every F2 command prints a Next: line in text mode (and none in --json)."""
    ws = e.ws("Pilatus")
    t = e.orchj(ws, "ticket", "new", "W10 next steps")["id"]
    steps = [
        ("ticket", "new", "W10 second"),
        ("check", "add", t, "One item"),
        ("ask", t, "Which size?", "--option", "S", "--option", "L"),
        ("check", "done", t, "c1", "--note", "done"),
        ("ticket", "show", t),
        ("ticket", "list"),
        ("ticket", "summary", t, "A short handover"),
        ("ticket", "wait", t, "--on", "external:the client"),
    ]
    for args in steps:
        _, out, _ = e.orch(ws, *args, by="agent:e2e")
        check("Next:" in out, f"no Next: line after `orch {' '.join(args)[:50]}`: {out[-200:]!r}")
    e.person(ws, "answer", t, "q1", "S")
    _, out, _ = e.orch(ws, "ticket", "show", t, "--json")
    check("Next:" not in out, "--json must stay pure")
    return "Next: after every command, none in --json"


@scenario("W6")
def w6(e):
    """3 links (known site, plain, titled) + orch ext set kept; an unknown hand-added field survives the next CLI write."""
    ws = e.ws("Pilatus")
    t = e.orchj(ws, "ticket", "new", "W6 links")["id"]
    for url in ("https://acme.atlassian.net/browse/X-1", "https://teams.microsoft.com/l/x", "https://intranet.example/a"):
        e.orch(ws, "ref", "add", t, url)
    e.orch(ws, "ext", "set", t, "demo", '{"k": 1}')
    p = ws / ".orch/tickets" / f"{t}.json"
    d = json.loads(p.read_text())
    d["x_hand"] = {"note": "keep me"}
    d["ext"]["unknown_addon"] = {"a": [1, 2]}
    p.write_text(json.dumps(d))
    e.orch(ws, "log", t, "another write")
    e.orch(ws, "check", "add", t, "again")
    d = tload(ws, t)
    check([l["kind"] for l in d["refs"]] == ["url", "url", "url"] and all(l.get("at") and l.get("by") for l in d["refs"]), f"links {d['refs']}")
    listed = e.orch(ws, "ref", "list", t)[1]
    check("Jira" in listed and "Teams" in listed and "intranet.example/a" in listed, f"link list {listed!r}")
    check(d["ext"]["demo"] == {"k": 1} and d["ext"]["unknown_addon"] == {"a": [1, 2]}, f"ext lost: {d['ext']}")
    check(d.get("x_hand") == {"note": "keep me"}, "unknown top-level field lost")


@scenario("W7")
def w7(e):
    """Same flow in Home (no git) and Reports (git + remote): ticket file works in local and remote git."""
    home = e.ws("Home")
    check(not (home / ".git").exists(), "Home must not be a git repo")
    t = e.orchj(home, "ticket", "new", "W7 home")["id"]
    e.orch(home, "check", "add", t, "x")
    e.orch(home, "check", "done", t, "c1", "--evidence", EVID)
    rep = e.ws("Reports")
    t2 = e.orchj(rep, "ticket", "new", "W7 reports")["id"]
    # tickets are personal by default (9 Nov): they stay out of the team repo and `git status` stays clean
    left = e.sh(["git", "status", "--porcelain"], cwd=rep)[1].strip()
    check(left == "", f"orch left files in `git status`: {left[:300]}")
    (rep / "README.md").write_text("team file\n")
    e.sh(["git", "add", "-A"], cwd=rep, check_rc=True)
    e.sh(["git", "commit", "-qm", "team file"], cwd=rep, check_rc=True)
    e.sh(["git", "push", "-q", "origin", "main"], cwd=rep, check_rc=True)
    clone = e.tmp / "reports-clone"
    e.sh(["git", "clone", "-q", str(e.tmp / "reports-remote.git"), str(clone)], check_rc=True)
    check(not (clone / ".orch").exists(), "a personal orch file reached the team remote")
    # a team that wants shared tickets opts in with git itself: the ticket file travels like any file
    e.sh(["git", "add", "-f", f".orch/tickets/{t2}.json"], cwd=rep, check_rc=True)
    e.sh(["git", "commit", "-qm", "ticket"], cwd=rep, check_rc=True)
    e.sh(["git", "push", "-q", "origin", "main"], cwd=rep, check_rc=True)
    e.sh(["git", "pull", "-q", "origin", "main"], cwd=clone, check_rc=True)
    got = json.loads((clone / ".orch/tickets" / f"{t2}.json").read_text())
    check(got["title"] == "W7 reports", "ticket not in the remote")
    st = e.sh(["git", "ls-files"], cwd=rep)[1]
    check(".orch/secrets" not in st, "secrets would be committed")
    e.person(home, "ticket", "status", t, "done")
    check(tload(home, t)["status"] == "done", "Home flow failed")
    return "codex exec part not run (agent)"


# ---- add-ons ---------------------------------------------------------------------------------------


@scenario("A0")
def a0(e):
    """addon add dashboard + automation (--yes), list --json shape, skills + AGENTS blocks, remove automation, add again."""
    ws = e.ws("Pilatus")
    for a in ("dashboard", "automation"):
        rc, out, err = e.addon_add(ws, a)
        check(rc == 0, f"addon add {a}: {(err or out)[-200:]}")
    lst = {x["name"]: x for x in e.orchj(ws, "addon", "list")}
    check(set(lst) >= {"dashboard", "automation"}, f"list: {list(lst)}")
    for a in ("dashboard", "automation"):
        x = lst[a]
        check(x["active"] is True and x["source"] == "built-in", f"{a}: {x}")
        check(set(x) >= {"name", "version", "description", "source", "active", "dashboard", "ticket_view", "background"}, f"keys {sorted(x)}")
        check((ws / f".agents/skills/orch-{a}/SKILL.md").is_file(), f"skill orch-{a} missing")
        check(f"orch-{a}" in (ws / ".orch/harness/AGENTS.orch.md").read_text(), f"orch block {a} missing")
    check(lst["automation"]["background"] is True and lst["automation"]["dashboard"]["label"], f"automation entry {lst['automation']}")
    act = json.loads((ws / ".orch/addons.json").read_text())["active"]
    check({"dashboard", "automation"} <= set(act) and act["automation"]["version"], f"addons.json {act}")
    check((ws / ".orch/.local-id").is_file(), ".orch/.local-id missing")
    reg = {x["name"] for x in json.loads((e.orch_home / "addons.json").read_text())}
    check({"dashboard", "automation"} <= reg, f"install registry {reg}")
    check((e.orch_home / "consent.json").is_file(), "consent record missing under ORCH_HOME")
    e.orch(ws, "addon", "remove", "automation")
    check(not (ws / ".agents/skills/orch-automation").exists(), "automation skill still there")
    check("orch-automation" not in (ws / ".orch/harness/AGENTS.orch.md").read_text(), "automation block still there")
    check("orch-dashboard" in (ws / ".orch/harness/AGENTS.orch.md").read_text(), "dashboard block was removed too")
    rc, out, err = e.addon_add(ws, "automation")  # back for A4/A5
    check(rc == 0, f"addon add automation again: {(err or out)[-200:]}")
    e._addons = True


def _fake_agent(e, ws: Path, interval: int = 2) -> Path:
    """Fake agent: records start/end with the ticket id from the prompt, takes 3 s. Which ticket each run was started
    on (ORCH_TICKET, one id per line) goes into a file of its own next to the log: `_runs_on`."""
    log = e.tmp / f"fake-agent-{ws.name}.log"
    script = e.tmp / f"fake-agent-{ws.name}.sh"
    script.write_text(f'#!/bin/sh\necho "$ORCH_TICKET" >> "{log}.tickets"\necho "start $(date +%s) $*" >> "{log}"\nsleep 3\necho "end $(date +%s)" >> "{log}"\n')
    script.chmod(0o755)
    e.sched_config(ws, f'agent = "sh {script} {{prompt}}"', interval)
    log.write_text("")
    Path(f"{log}.tickets").write_text("")
    return log


def _runs_on(log: Path) -> list[str]:
    """The ticket of every run of the fake agent, in the order they started."""
    return Path(f"{log}.tickets").read_text().splitlines()


def _sched(e, ws: Path, *args):
    return e.sh(["orch", "automation", *args], cwd=ws)


def _sched_start(e, ws: Path):
    """Start the automation so it reads the config written just before. Turning the add-on on already started
    it with its default pass every 60 s, and a running one sleeps that long before it reads the config again:
    a wait 8 s away was then started too late for the scenario (ORCH-2216). Stop it first, then start."""
    _sched(e, ws, "stop")
    return _sched(e, ws, "start")


def _wait(fn, secs: float, step: float = 1.0):
    return wait_for(fn, secs, step)


BUSY_SECS = 120  # how long A4 waits for one thing to happen on a busy computer


@scenario("A4")
def a4(e):
    """orch wait --until: the automation starts the (fake) agent at that time; history entry; waiting_on cleared."""
    e.ensure_addons()
    ws = e.ws("Pilatus")
    log = _fake_agent(e, ws)
    t = e.orchj(ws, "ticket", "new", "A4 wake")["id"]
    until = (datetime.now(UTC) + timedelta(seconds=8)).strftime("%Y-%m-%dT%H:%M:%SZ")
    e.orch(ws, "wait", t, "--until", until)
    check(tload(ws, t)["waiting_on"] == {"kind": "time", "until": until}, f"waiting_on: {tload(ws, t).get('waiting_on')}")
    check("wake_at" not in tload(ws, t), "legacy wake_at written")
    rc, out, err = _sched_start(e, ws)
    check(rc == 0, f"automation start: {err or out}")
    try:
        check(_sched(e, ws, "status")[0] == 0, "automation not running")
        # Long limits: a wait ends as soon as it is true, and this scenario is about what happens, not how fast. On a
        # Mac with a load of about 90 (16 cores) the fake agent's 3 s took 58 s, on plain develop too (ORCH-6800).
        started = _wait(lambda: "start" in log.read_text(), BUSY_SECS)
        check(started, f"agent was not started within {BUSY_SECS} s")
        _wait(lambda: "end" in log.read_text(), BUSY_SECS)
        _wait(lambda: not tload(ws, t).get("waiting_on"), BUSY_SECS)  # the automation reaps the finished run a moment later
        d = tload(ws, t)
        check(not d.get("waiting_on"), f"waiting_on not cleared: {d.get('waiting_on')}")
        check(any("Automation started a helper" in h["text"] for h in d["history"]), "no automation history entry")
        check(any(h["by"] == "agent:automation" for h in d["history"]), "history not by agent:automation")
        check(t in log.read_text(), "prompt did not name the ticket")
        check(len(list((ws / ".orch/run/logs").glob(f"{t}-*.log"))) == 1, "run log missing")
    finally:
        _sched(e, ws, "stop")
    check(_sched(e, ws, "status")[0] == 1, "automation did not stop")


@scenario("A5", slow=True)
def a5(e):
    """Recurring ticket (cron every minute): two runs, one at a time, logs written."""
    e.ensure_addons()
    ws = e.ws("Reports")
    for a in ("automation",):
        e.sh(["orch", "addon", "add", a, "--yes"], cwd=ws, check_rc=True, timeout=600)
    log = _fake_agent(e, ws)
    t = e.orchj(ws, "ticket", "new", "A5 weekly report")["id"]
    rep = e.orchj(ws, "automation", "repeat", t, "* * * * *")
    check(rep["recurring"] is True and rep["cron"] == "* * * * *", f"repeat: {rep}")
    check(tload(ws, t)["ext"]["automation"]["cron"] == "* * * * *" and "recurring" not in tload(ws, t), "ext.automation not set / legacy field")
    rc, out, err = _sched_start(e, ws)
    check(rc == 0, f"automation start: {err or out}")
    try:
        def finished():  # the prompt spans lines and may hold the words: count only the fake agent's own lines
            ls = log.read_text().split("\n")
            return (sum(1 for l in ls if l.startswith("start ")) >= 2
                    and sum(1 for l in ls if l.startswith("end ") and l[4:].isdigit()) >= 2)

        ok = _wait(finished, 170, 2)
        check(ok, f"fewer than 2 finished runs in 170 s: {log.read_text()!r}")
        # the automation reaps a finished run a moment later and keeps its log: wait for both logs, not a fixed time
        _wait(lambda: len(list((ws / ".orch/run/logs").glob(f"{t}-*.log"))) >= 2, 30, 0.5)
    finally:
        _sched(e, ws, "stop")
        # end the recurrence: an open every-minute ticket left in Reports would start the agent in later
        # scenarios (R6-R8 assert exact agent runs there)
        e.orch(ws, "ticket", "status", t, "dropped")
    lines = log.read_text().split("\n")
    kinds = [l.split()[0] for l in lines if l.startswith("start ") or (l.startswith("end ") and l[4:].isdigit())]  # the prompt spans lines
    check(all(kinds[i] != kinds[i + 1] for i in range(len(kinds) - 1)), f"runs overlapped: {kinds}")
    logs = sorted((ws / ".orch/run/logs").glob(f"{t}-*.log"))
    ends = [l for l in lines if l.startswith("end ") and l[4:].isdigit()]  # the fake agent writes one end line per finished run
    check(len(logs) >= 2 and len(ends) >= 2, f"run logs missing or unfinished: {len(logs)} logs, {len(ends)} ends")
    st = json.loads((ws / ".orch/addons/automation/state.json").read_text())
    check(st[t].get("next_run"), "state.json has no next_run")


@scenario("A6")
def a6(e):
    raise Skip("login-item start/stop on macOS and Windows: not built yet")
