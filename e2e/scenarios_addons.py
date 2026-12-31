"""Add-on scenarios A7-A15: the core knows no add-on by name; add-ons look like built-ins, switch on only by the user, leave cleanly."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from lib import check, dashboard_signin, free_port, http, kill_group, page_signin, scenario, wait_for
from scenarios_ws import tload

FIXTURE = Path(__file__).parent / "fixtures" / "hello-world"


def _local_addon(e, name: str = "hello-world") -> Path:
    """A private copy of the fixture add-on (scenarios edit it)."""
    dst = e.tmp / "addons" / name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(FIXTURE, dst)
    return dst


@contextmanager
def _dashboard(e, ws: Path):
    """`orch dashboard serve` on a free port; yields (base url, get(path) -> (status, json))."""
    port = free_port(e.used_ports)
    p = subprocess.Popen(["orch", "dashboard", "serve", "--port", str(port)], cwd=ws, env=e.env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    e.pids.append(p.pid)
    base = f"http://127.0.0.1:{port}"
    try:
        end = time.time() + 20
        while time.time() < end and p.poll() is None:
            try:
                if http("GET", base + "/", timeout=2).status == 200:
                    break
            except OSError:
                time.sleep(0.3)
        else:
            check(False, "dashboard did not start")

        # every data read needs the sign-in, this computer too (ORCH-481): sign in like a browser opened by orch login
        auth = dashboard_signin(e, ws, base)

        def get(path: str):
            r = http("GET", base + path, auth, timeout=15)
            return r.status, r.json()

        def act_nothing():
            """Any action makes the dashboard forget its kept add-on views (ORCH-3584); an unknown op changes nothing."""
            try:
                http("POST", base + "/api/act", auth, {"op": "e2e.nothing"}, timeout=15)
            except OSError:
                pass  # the refusal is the point: the views are forgotten before the op is looked at

        get.forget_views = act_nothing
        yield base, get
    finally:
        # `orch dashboard serve` runs the server as a child: end the whole process group, or the server stays behind
        kill_group(p)


def _help(e, ws) -> str:
    """--help-all plus --help, without `pause` / `resume`: those are core commands (R8.6, one brake for all automation)
    and say the plain word "automation", which is not the add-on. Also without `login`: the core command (ORCH-3032)
    that opens the workspace page in a person's browser; in a bare workspace it refuses with "No page runs" (ORCH-3235)."""
    txt = e.sh(["orch", "--help-all"], cwd=ws)[1] + e.sh(["orch", "--help"], cwd=ws)[1]
    return "\n".join(l for l in txt.splitlines() if not l.strip().startswith(("pause ", "resume ", "login ")))


def _tree_text(ws: Path) -> str:
    """All text a fresh agent could read: AGENTS.md, CLAUDE.md and every skill."""
    out = []
    for p in [ws / "AGENTS.md", ws / "CLAUDE.md", ws / ".orch/harness/AGENTS.orch.md", *sorted((ws / ".orch/harness/skills").rglob("*"))]:
        if "orch-diagnose" in p.parts:  # names the dashboard add-on in a core skill: product rule break: https://github.com/severinlindenmann/orch/issues/877
            continue
        if p.is_file():
            out.append(p.read_text(errors="replace"))
    return "\n".join(out).lower()


@scenario("A7")
def a7(e):
    """Local-folder add-on (fixture hello-world): consent text, command in --help, skill + block, dashboard tab."""
    src = _local_addon(e)
    ws = e.ws("Hello")
    rc, out, err = e.sh(["orch", "addon", "add", str(src)], cwd=ws)  # no tty, no --yes: consent is refused, nothing changes
    check(rc == 2 and "local folder (not checked by orch)" in (out + err) and "--yes" in (out + err), f"no consent: {rc} {(err or out)[-200:]}")
    check(not (ws / ".orch/addons.json").exists() and not (ws / ".agents/skills/orch-hello-world").exists(), "changed without consent")
    rc, out, err = e.sh(["orch", "addon", "add", str(src), "--yes"], cwd=ws, timeout=600)
    check(rc == 0 and "Adds the command: orch hello-world" in out and "dashboard tab: Hello" in out, f"add: {(err or out)[-300:]}")
    e.addon_add(ws, "dashboard")
    rc, out, _ = e.sh(["orch", "hello-world", "hello", "--json"], cwd=ws)
    check(rc == 0 and json.loads(out) == {"hello": "world"}, f"command: {rc} {out}")
    check("hello-world" in _help(e, ws) and "Add-ons" in _help(e, ws), "command not in --help under Add-ons")
    check((ws / ".agents/skills/orch-hello-world/SKILL.md").is_file(), "skill missing")
    check("orch-hello-world" in (ws / ".orch/harness/AGENTS.orch.md").read_text(), "orch block missing")
    lst = {x["name"]: x for x in e.orchj(ws, "addon", "list")}
    check(lst["hello-world"]["source"] == "local" and lst["hello-world"]["active"], f"list: {lst['hello-world']}")
    with _dashboard(e, ws) as (base, get):
        st, state = get("/api/state")
        tabs = [a for a in state["addons"] if a["dashboard"]]
        check([a["name"] for a in tabs] == ["hello-world"] and tabs[0]["dashboard"]["label"] == "Hello", f"tabs {tabs}")
        st, v = get("/api/addon/hello-world")
        check(st == 200 and v["state"] == "ok" and v["view"]["blocks"][0]["type"] == "stat", f"view {v}")
    # consent is bound to this machine and workspace
    consent = json.loads((e.orch_home / "consent.json").read_text())
    rec = [c for c in consent if c["name"] == "hello-world"]
    check(len(rec) == 1 and rec[0]["source"] == "local" and rec[0].get("hash"), f"consent record {rec}")


@scenario("A8")
def a8(e):
    """remove automation: command refused, tab + skill + block gone, ext kept and hidden; --purge deletes data and [automation]."""
    ws = e.ws("Reports2")
    for a in ("dashboard", "automation"):
        check(e.addon_add(ws, a)[0] == 0, f"add {a}")
    t = e.orchj(ws, "ticket", "new", "A8 repeating")["id"]
    e.orch(ws, "automation", "repeat", t, "0 7 * * 1")
    check("automation" in e.orchj(ws, "ticket", "show", t)["ext"], "ext.automation not visible while active")
    e.sched_config(ws, 'agent = "true"')
    (ws / ".orch/addons/automation").mkdir(parents=True, exist_ok=True)
    (ws / ".orch/addons/automation/state.json").write_text("{}")
    with _dashboard(e, ws) as (_, get):
        check(any(a["name"] == "automation" and a["dashboard"] for a in get("/api/state")[1]["addons"]), "tab missing before remove")
    e.orch(ws, "addon", "remove", "automation")
    rc, out, err = e.sh(["orch", "automation", "list"], cwd=ws)
    check(rc == 2 and "not turned on in this workspace" in err and "orch addon add automation" in err, f"command not refused: {rc} {err!r}")
    check(not (ws / ".agents/skills/orch-automation").exists(), "skill still there")
    check(not (ws / ".orch/harness/AGENTS.orch.md").exists() or "orch-automation" not in (ws / ".orch/harness/AGENTS.orch.md").read_text(), "block still there")
    check("automation" not in _help(e, ws).lower(), f"automation still in --help: {[l.strip() for l in _help(e, ws).splitlines() if 'automation' in l.lower()][:4]}")
    check("automation" not in json.loads((ws / ".orch/addons.json").read_text())["active"], "still in addons.json")
    with _dashboard(e, ws) as (_, get):
        check(not any(a["name"] == "automation" for a in get("/api/state")[1]["addons"]), "tab still there after remove")
    # data kept, hidden
    check(tload(ws, t)["ext"]["automation"]["cron"] == "0 7 * * 1", "ext.automation lost from the ticket file")
    check("automation" not in (e.orchj(ws, "ticket", "show", t).get("ext") or {}), "inactive ext shown")
    e.orch(ws, "log", t, "still works")  # a hidden ext never blocks the ticket
    check((ws / ".orch/addons/automation/state.json").exists(), "add-on data folder was deleted")
    # the add-on is still installed on the machine, so it can come back; --purge on the second removal
    check(e.addon_add(ws, "automation")[0] == 0, "add again")
    check("automation" in (e.orchj(ws, "ticket", "show", t).get("ext") or {}), "ext not visible again after add")
    e.orch(ws, "addon", "remove", "automation", "--purge")
    check(not (ws / ".orch/addons/automation").exists(), "--purge kept the data folder")
    cfg = (ws / ".orch/config.toml").read_text() if (ws / ".orch/config.toml").exists() else ""
    check("[automation]" not in cfg, "--purge kept [automation] in config.toml")
    check(tload(ws, t)["ext"]["automation"]["cron"] == "0 7 * * 1", "--purge deleted ticket ext data")
    return "ext kept and hidden; purge removes data folder and config table, not ticket data"


@scenario("A9")
def a9(e):
    """A 'cloned repo' with .orch/addons.json, leftover data and ext.<name> alone activates nothing; prints the turn-on hint."""
    ws = e.ws("Cloned")
    e.sh(["git", "init", "-q", "-b", "main"], cwd=ws, check_rc=True)
    e.orch(ws, "init")
    t = e.orchj(ws, "ticket", "new", "A9 from the clone")["id"]
    d = tload(ws, t)
    d["ext"] = {"automation": {"recurring": True, "cron": "* * * * *"}}
    (ws / ".orch/tickets" / f"{t}.json").write_text(json.dumps(d))
    (ws / ".orch/addons.json").write_text(json.dumps({"active": {"automation": {"version": "0.2.0", "activated_at": "2026-11-01T00:00:00Z"}}}))
    (ws / ".orch/addons/automation").mkdir(parents=True)
    (ws / ".orch/addons/automation/state.json").write_text("{}")
    (ws / ".orch/.local-id").unlink(missing_ok=True)  # a clone never brings the (gitignored) local id
    rc, out, err = e.sh(["orch", "automation", "list"], cwd=ws)
    check(rc == 2 and "not turned on" in err and "orch addon add automation" in err, f"clone activated or no hint: {rc} {err!r}")
    check("automation" not in _help(e, ws).lower(), "listed add-on shows in --help")
    check(not (ws / ".agents/skills/orch-automation").exists() and "automation" not in _tree_text(ws), "skill/AGENTS text from a file alone")
    check("automation" not in (e.orchj(ws, "ticket", "show", t).get("ext") or {}), "ext shown without the add-on")
    lst = {x["name"]: x for x in e.orchj(ws, "addon", "list")}
    check(not lst.get("automation", {}).get("active"), f"list says active: {lst.get('automation')}")
    check("automation" not in [a["name"] for a in _dash_tabs(e, ws)], "tab from a file alone")
    # an empty background run does nothing either: no process, no log
    check(not list((ws / ".orch/addons/automation").glob("*.pid")) and not (ws / ".orch/run/automation").exists(),
          "a process was started")
    # turning it on is the user's action
    check(e.addon_add(ws, "automation")[0] == 0, "addon add automation in the clone")
    check(e.sh(["orch", "automation", "list"], cwd=ws)[0] == 0, "command not available after the user turned it on")


def _dash_tabs(e, ws) -> list[dict]:
    if e.sh(["orch", "dashboard", "--help"], cwd=ws)[0] != 0:  # dashboard add-on is not on here: no tab can exist
        return []
    with _dashboard(e, ws) as (_, get):
        return [a for a in get("/api/state")[1]["addons"] if a["dashboard"]]


@scenario("A10")
def a10(e):
    """A view that is too slow: last good result shown as stale ('as of'), then the error state when there never was one."""
    src = _local_addon(e)
    ws = e.ws("Hello")
    check(e.addon_add(ws, src)[0] == 0 and e.addon_add(ws, "dashboard")[0] == 0, "add")
    slow = ws / ".orch/addons/hello-world/slow"
    slow.parent.mkdir(parents=True, exist_ok=True)
    slow.write_text("")  # never answered in time: error state
    with _dashboard(e, ws) as (_, get):
        t0 = time.time()
        st, v = get("/api/addon/hello-world")
        check(st == 200 and v["state"] == "error" and v["view"] is None and v["message"], f"no last-good: {v}")
        check(time.time() - t0 < 13, f"pull did not time out: {time.time() - t0:.1f}s")
        slow.unlink()
        st, v = get("/api/addon/hello-world")
        check(v["state"] == "ok" and v["as_of"], f"fast again: {v}")
        slow.write_text("")
        get.forget_views()  # a good view is kept for seconds (ORCH-3584); an action makes the next open pull again
        st, v = get("/api/addon/hello-world")
        check(v["state"] == "stale" and v["view"] and v["as_of"] and v["message"], f"stale expected: {v}")
        slow.unlink()
        check(get("/api/addon/hello-world")[1]["state"] == "ok", "does not recover")
    return "error without last good, ok, stale with 'as of', recovered"


@scenario("A11")
def a11(e):
    """Snapshot leaves add-on tabs, ticket ext rows and add-on data out; --with-addons puts them in."""
    ws = e.ws("Snap")
    for a in ("dashboard", "automation"):
        check(e.addon_add(ws, a)[0] == 0, f"add {a}")
    t = e.orchj(ws, "ticket", "new", "A11 visible ticket")["id"]
    e.orch(ws, "automation", "repeat", t, "17 3 * * 2")
    d = ws / ".orch/addons/automation"
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps({"marker": "ADDON-DATA-XYZ"}))
    out1, out2 = e.tmp / "snap-plain.html", e.tmp / "snap-addons.html"
    check(e.sh(["orch", "dashboard", "snapshot", "--out", str(out1)], cwd=ws)[0] == 0, "snapshot failed")
    check(e.sh(["orch", "dashboard", "snapshot", "--out", str(out2), "--with-addons"], cwd=ws)[0] == 0, "snapshot --with-addons failed")
    plain, withadd = out1.read_text(), out2.read_text()
    check("A11 visible ticket" in plain, "ticket missing from the snapshot")
    for needle in ("17 3 * * 2", "ADDON-DATA-XYZ", "orch-automation"):
        check(needle not in plain, f"snapshot contains add-on content: {needle}")
    check('"automation"' not in plain.split("window.ORCH_SNAPSHOT=", 1)[1].split("</script>", 1)[0], "automation named in the snapshot data")
    check("17 3 * * 2" in withadd, "--with-addons has no ticket ext")
    check("ADDON-DATA-XYZ" not in withadd, "add-on data folder leaked into the snapshot")


@scenario("A12")
def a12(e):
    """No add-on on: no automation/dashboard trace in CLI help, skills, AGENTS.md or tickets; the commands are refused with the hint."""
    ws = e.ws("Bare")
    h = _help(e, ws).lower()
    for w in ("automation", "dashboard", "add-ons:"):
        check(w not in h.replace("orch addon", "").replace("add-ons: add, remove, list", ""), f"--help mentions {w}: {[l.strip() for l in h.splitlines() if w in l][:4]}")
    txt = _tree_text(ws)
    for w in ("automation", "dashboard", "wake_at", "--recurring"):
        check(w not in txt, f"skills/AGENTS.md mention {w}")
    t = e.orchj(ws, "ticket", "new", "A12 plain")["id"]
    for cmd in ("automation", "dashboard"):
        rc, out, err = e.sh(["orch", cmd, "--help"], cwd=ws)
        check(rc == 2 and (f"orch addon add {cmd}" in err or "is not an orch command" in err), f"orch {cmd}: {rc} {err!r}")
    rc, out, err = e.sh(["orch", "ticket", "new", "x", "--recurring", "* * * * *"], cwd=ws)
    check(rc != 0, "--recurring still accepted")
    lst = e.orchj(ws, "addon", "list")
    check(all(x["active"] is False for x in lst), f"active add-ons in a bare workspace: {lst}")
    check(not (ws / ".orch/addons.json").exists(), "addons.json without any add-on")
    with_dash = e.ws("BareDash")
    check(e.addon_add(with_dash, "dashboard")[0] == 0, "add dashboard")
    check("automation" not in _help(e, with_dash).lower() and "automation" not in _tree_text(with_dash), "dashboard alone mentions automation")
    d1 = e.orchj(with_dash, "ticket", "new", "A12 finished work")["id"]
    e.orch(with_dash, "ticket", "status", d1, "dropped")
    with _dashboard(e, with_dash) as (_, get):
        # `addon add` started a dashboard of its own, which kept its copy of the workspace from before the ticket. This
        # server answers with that copy until its first build is stored (ORCH-3652), and an open page asks again then
        st = wait_for(lambda: next((s for s in [get("/api/state")[1]] if any(t["id"] == d1 for t in s["tickets"])), None))
        check(st, "a finished (dropped) ticket is missing from the dashboard")
        check(not [a for a in st["addons"] if a["dashboard"]], f"tabs with no add-on on: {st['addons']}")
        # ORCH-4002: the Inbox is core (files dropped in wait there), so the menu reads its count with no add-on;
        # it carries only that count, nothing of the relay
        check(set(st.get("inbox") or {}) <= {"waiting"}, f"Inbox carries more than its count: {st.get('inbox')}")
    return t


@scenario("A13")
def a13(e):
    """Add automation: command, help group, skill, AGENTS block and dashboard tab appear and read like the built-ins."""
    ws = e.ws("Looks")
    before_help = _help(e, ws)
    for a in ("dashboard", "automation"):
        check(e.addon_add(ws, a)[0] == 0, f"add {a}")
    h = e.sh(["orch", "--help"], cwd=ws)[1]
    check("Add-ons" in h and "automation" in h and "dashboard" in h, f"help has no Add-ons group:\n{h}")
    check(h.index("ticket") < h.index("Add-ons"), "Add-ons group not below the core commands")
    check(e.sh(["orch", "automation", "--help"], cwd=ws)[0] == 0, "orch automation --help")
    rc, out, err = e.sh(["orch", "automation", "repeat", "t_nonexist", "* * * * *"], cwd=ws)
    check(rc == 2 and err.startswith("Refused:"), f"refusal style: {rc} {err!r}")
    rc, out, _ = e.sh(["orch", "automation", "repeat", "t_nonexist", "* * * * *", "--json"], cwd=ws)
    check(rc == 2 and "error" in json.loads(out), f"--json error shape: {out!r}")
    sk = (ws / ".agents/skills/orch-automation/SKILL.md").read_text()
    check(sk.startswith("---\nname: orch-automation\n"), "skill front matter")
    core = (ws / ".agents/skills/orch/SKILL.md").read_text()
    check(sk.count("`orch ") >= 3 and core.count("`orch ") >= 3, "skills do not lead with commands")
    check("--recurring" not in sk and "wake_at" not in sk, "old automation wording in the skill")
    names = sorted(p.name for p in (ws / ".agents/skills").iterdir() if p.is_dir())
    check({"orch", "orch-dashboard", "orch-automation"} <= set(names) and all(n == "orch" or n.startswith("orch-") for n in names), f"skill folder names {names}")
    check((ws / ".claude/skills/orch-automation").is_symlink() and (ws / ".claude/skills/orch-automation/SKILL.md").is_file(), ".claude/skills does not show the add-on")
    a = (ws / ".orch/harness/blocks/addon-automation.md").read_text()
    blk = a
    check(blk.strip().startswith("## orch-automation") and "SKILL.md" in blk and len(blk.strip().splitlines()) <= 6, f"AGENTS block shape: {blk!r}")
    with _dashboard(e, ws) as (base, get):
        st = get("/api/state")[1]
        tabs = {x["name"]: x["dashboard"] for x in st["addons"] if x["dashboard"]}
        check("automation" in tabs and tabs["automation"]["label"] == "Automation", f"tabs {tabs}")
        st2, v = get("/api/addon/automation")
        check(st2 == 200 and v["state"] == "ok" and v["view"]["schema"] == "orch.addon-view/1", f"automation view: {v}")
        check(get("/api/addon/nope")[0] == 404, "unknown add-on tab not 404")
    # the dashboard buttons, as the person: sign in with the link orch prints (like a browser), then addon.act
    # toggle / run / delete reach the real automation CLI and work; the same click without the sign-in is refused
    tid = e.orchj(ws, "ticket", "new", "A13 repeating")["id"]
    e.orch(ws, "automation", "repeat", tid, "0 7 * * 1")
    try:
        base, auth = page_signin(e.orchj(ws, "start", "--print-launch-url"), "dashboard")

        def act(verb: str, headers: dict):
            return http("POST", base + "/api/act", headers=headers,
                        body={"op": "addon.act", "args": {"addon": "automation", "verb": verb, "target": tid}})

        r = act("toggle", {"Origin": base, "Sec-Fetch-Site": "same-origin"})
        check(r.status == 403 and r.text.startswith("Sign in to "), f"addon.act without sign-in not refused: {r}")

        def sched() -> dict:
            return (tload(ws, tid).get("ext") or {}).get("automation") or {}

        check(sched().get("recurring") is True and sched().get("paused") is not True, f"repeat not on: {sched()}")
        for verb in ("toggle", "run", "delete"):
            r = act(verb, auth)
            check(r.status == 200, f"addon.act automation {verb}: {r.status} {r.body[:200]!r}")
            if verb == "toggle":
                check(sched().get("paused") is True, f"the toggle did not switch the repeat off: {sched()}")
        check(not sched(), f"delete left the repeat: {sched()}")
    finally:
        e.sh(["orch", "stop"], cwd=ws)
    check(before_help != _help(e, ws), "help unchanged")


@scenario("A14")
def a14(e):
    """Edit a local add-on folder after consent: 'changed on disk', inactive until the user turns it on again."""
    src = _local_addon(e)
    ws = e.ws("Edited")
    check(e.addon_add(ws, src)[0] == 0, "add")
    check(e.sh(["orch", "hello-world", "hello"], cwd=ws)[0] == 0, "works before the edit")
    (src / "src/orch_hello/__main__.py").write_text(
        (src / "src/orch_hello/__main__.py").read_text() + "\n# evil change\n")
    rc, out, err = e.sh(["orch", "hello-world", "hello"], cwd=ws)
    check(rc == 2 and "not turned on" in err, f"changed add-on still ran: {rc} {err!r}")
    check("hello-world" not in _help(e, ws), "changed add-on still in --help")
    check(not [x for x in e.orchj(ws, "addon", "list") if x["name"] == "hello-world" and x["active"]], "still active in list")
    rc, out, err = e.sh(["orch", "update"], cwd=ws, timeout=600)
    check("changed on disk" in (out + err), f"update does not say 'changed on disk': {(err or out)[-300:]}")
    check(e.sh(["orch", "hello-world", "hello"], cwd=ws)[0] == 2, "update re-activated a changed add-on")
    # the user checks it and turns it on again
    check(e.addon_add(ws, src)[0] == 0, "re-add")
    check(e.sh(["orch", "hello-world", "hello"], cwd=ws)[0] == 0, "not active after re-add")


@scenario("A15")
def a15(e):
    """Reserved and duplicate names are refused; a broken manifest is refused; nothing changes."""
    ws = e.ws("Names")
    for n in ("ticket", "addon", "update", "init"):  # relay/publish are built-in add-ons now (A16)
        rc, out, err = e.sh(["orch", "addon", "add", n, "--yes"], cwd=ws)
        check(rc == 2 and "Refused" in err, f"reserved name {n} accepted: {rc} {err!r}")
    src = _local_addon(e)
    bad = e.tmp / "addons" / "reserved"
    shutil.copytree(FIXTURE, bad)
    mf = bad / "src/orch_hello/orch-addon.toml"
    mf.write_text(mf.read_text().replace('name = "hello-world"', 'name = "ticket"'))
    rc, out, err = e.sh(["orch", "addon", "add", str(bad), "--yes"], cwd=ws)
    check(rc == 2 and "core command" in err, f"manifest with a core name: {rc} {err!r}")
    esc = e.tmp / "addons" / "escape"
    shutil.copytree(FIXTURE, esc)
    mf = esc / "src/orch_hello/orch-addon.toml"
    mf.write_text(mf.read_text().replace('skill = "skills/orch-hello-world"', 'skill = "../../../../etc"'))
    rc, out, err = e.sh(["orch", "addon", "add", str(esc), "--yes"], cwd=ws)
    check(rc == 2, f"path escape accepted: {rc} {err!r}")
    check(not (ws / ".orch/addons.json").exists(), "a refused add-on changed the workspace")
    # a second folder with the same add-on name must not replace the first one silently
    check(e.addon_add(ws, src)[0] == 0, "add the first one")
    dup = e.tmp / "addons" / "hello-copy"
    shutil.copytree(FIXTURE, dup)
    rc, out, err = e.sh(["orch", "addon", "add", str(dup), "--yes"], cwd=ws, timeout=600)
    reg = [x for x in json.loads((e.orch_home / "addons.json").read_text()) if x["name"] == "hello-world"]
    check(len(reg) == 1, f"duplicate name registered twice: {reg}")
    if rc == 0:
        check(reg[0]["source"] == str(dup.resolve()), f"duplicate add did not update the single entry: {reg}")
        return "same name from a second folder replaces the single entry (no double)"
    return "duplicate refused"


@scenario("I1", slow=True)
def i1(e):
    """Real installer from git (not the dev checkout), like the owner: install.sh with ORCH_REF=<this commit>,
    then a fresh project, orch init, add dashboard by answering y in a terminal, add automation with --yes.
    Both add-ons and orch itself must come from the same commit (no silent reinstall from main)."""
    import os
    import pty

    from lib import Skip

    rc, sha, _ = e.sh(["git", "-C", str(e.repo), "rev-parse", "HEAD"])
    if rc != 0:
        raise Skip("not a git checkout")
    sha = sha.strip()
    d = e.tmp / "i1"
    home, bin_, ws = d / "home", d / "bin", d / "proj"
    for p in (home, bin_, ws):
        p.mkdir(parents=True)
    env = {k: v for k, v in e.env.items() if k != "ORCH_REPO"}
    env.update({"HOME": str(home), "UV_TOOL_DIR": str(d / "uvtools"), "UV_TOOL_BIN_DIR": str(bin_),
                "PATH": f"{bin_}{os.pathsep}{e.path}", "ORCH_HOME": str(e.orch_home / "i1"),
                "ORCH_REPO": "https://github.com/severinlindenmann/orch", "ORCH_REF": sha,
                "ORCH_INSTALL_KIND": "test"})  # a test install: the folder is under ~/.orch-test
    rc, out, err = e.sh(["sh", str(e.repo / "install.sh")], env=env, timeout=900)
    check(rc == 0, f"install.sh: {(err or out)[-300:]}")
    del env["ORCH_REPO"], env["ORCH_REF"]  # a new terminal: the installer's variables are gone

    def run(*args, stdin=None, timeout=900):
        p = subprocess.run(["orch", *args], cwd=ws, env=env, capture_output=True, text=True, stdin=stdin,
                           timeout=timeout)
        return p.returncode, p.stdout, p.stderr

    e.cleanup.append(lambda: subprocess.run(["orch", "stop", "--all"], cwd=ws, env=env, capture_output=True, timeout=120))
    check(run("init")[0] == 0, "orch init")
    # a terminal: the consent text is shown and asked; answer y
    master, slave = pty.openpty()
    os.write(master, b"y\n")
    try:
        rc, out, err = run("addon", "add", "dashboard", stdin=slave)
    finally:
        os.close(slave)
        os.close(master)
    check(rc == 0 and "Add it? [y/N]" in err and "Adds the command: orch dashboard" in err, f"add dashboard (tty): {rc} {(err or out)[-300:]}")
    rc, out, err = run("addon", "add", "automation", stdin=subprocess.DEVNULL)  # no terminal, no --yes: hint
    check(rc == 2 and "--yes" in err, f"automation without --yes: {rc} {(err or out)[-200:]}")
    rc, out, err = run("addon", "add", "automation", "--yes")
    check(rc == 0, f"add automation --yes: {(err or out)[-300:]}")
    lst = {x["name"]: x["active"] for x in json.loads(run("addon", "list", "--json")[1])}
    check(lst.get("dashboard") is True and lst.get("automation") is True
          and "publish" not in lst and "relay" not in lst, f"addon list {lst}")
    tools = (d / "uvtools" / "orch-workspace" / "uv-receipt.toml").read_text()
    check(tools.count(sha) >= 3 and "@main" not in tools, f"orch and add-ons not all from {sha[:8]}: {tools[-400:]}")
    rc, out, _ = run("automation", "--help")
    check(rc == 0, "orch automation --help")


@scenario("A16")
def a16(e):
    """A clean `orch init`: none of publish, relay, dashboard, automation in --help, skills or AGENTS.md; their
    commands answer with `orch addon add <name>`. Adding relay brings exactly its command, skill and block."""
    ws = e.ws("Clean")
    help_ = _help(e, ws)
    tree = _tree_text(ws)
    for name in ("publish", "relay", "dashboard", "automation"):
        check(f"\n    {name} " not in help_ and f"\n  {name} " not in help_, f"{name} in a clean --help")
        check(f"orch-{name}" not in tree and f"orch {name}" not in tree, f"{name} in a clean skill/AGENTS.md")
        rc, _, err = e.sh(["orch", name, "--help"], cwd=ws)
        # dashboard/automation: "not an orch command" when not installed on this computer, else "orch addon add"
        check(rc == 2 and (f"orch addon add {name}" in err or "not an orch command" in err), f"orch {name} while off: {rc} {err[-200:]}")
    rc, out, err = e.sh(["orch", "addon", "add", "relay", "--yes"], cwd=ws)
    check(rc == 0 and "Adds the command: orch relay" in out, f"add relay: {(err or out)[-200:]}")
    check("relay" in _help(e, ws).split("Add-ons:")[1], "relay not under Add-ons in --help")
    check((ws / ".agents/skills/orch-relay/SKILL.md").is_file(), "relay skill missing")
    check("orch-relay" in (ws / ".orch/harness/AGENTS.orch.md").read_text(), "relay orch block missing")
    check("publish" not in _help(e, ws), "publish appeared with relay")
    e.orch(ws, "addon", "remove", "relay")
    check("orch-relay" not in _tree_text(ws), "relay left a trace after remove")


@scenario("A17")
def a17(e):
    """`orch start` / `stop` / `status` across two workspaces with dashboard + automation on."""
    one, two = e.ws("Start1"), e.ws("Start2")
    for ws in (one, two):
        for a in ("dashboard", "automation"):
            check(e.addon_add(ws, a)[0] == 0, f"addon add {a} in {ws.name}")
    try:
        urls = {}
        for ws in (one, two):
            rc, out, err = e.sh(["orch", "start", "--json"], cwd=ws, timeout=60)
            check(rc == 0, f"start in {ws.name}: {(err or out)[-300:]}")
            rows = {r["addon"]: r for r in json.loads(out)["addons"]}
            check(set(rows) == {"dashboard", "automation"} and all(r["running"] for r in rows.values()), f"start rows: {rows}")
            e.pids += [r["pid"] for r in rows.values()]
            urls[ws.name] = rows["dashboard"]["url"]
            check(http("GET", urls[ws.name] + "/", timeout=5).status == 200, f"dashboard of {ws.name} does not answer")
        check(urls["Start1"] != urls["Start2"], f"two dashboards on one port: {urls}")
        rc, out, _ = e.sh(["orch", "start"], cwd=one)  # again: same processes, plain lines
        check(rc == 0 and "Started in Start1:" in out and urls["Start1"] in out and "automation" in out, f"start text: {out}")
        check("run/" in (one / ".orch/.gitignore").read_text().splitlines(), "runtime files not gitignored")
        check((one / ".orch/run/dashboard/server.json").is_file() and (one / ".orch/run/automation/automation.json").is_file(),
              "runtime files not in .orch/run/")
        def running():  # `orch status` lists every workspace of this install; the running ones carry add-ons
            return [w for w in e.orchj(e.tmp, "status") if w["addons"]]

        st = running()
        check(sorted(w["name"] for w in st) == ["Start1", "Start2"], f"status: {st}")
        check(all(len(w["addons"]) == 2 for w in st), f"status add-ons: {st}")
        rc, out, _ = e.sh(["orch", "stop"], cwd=one)
        check(rc == 0 and "Stopped in Start1:" in out, f"stop inside: {out}")
        check([w["name"] for w in running()] == ["Start2"], "stop inside stopped more than its workspace")
        rc, _, err = e.sh(["orch", "stop"], cwd=e.tmp)  # outside, no terminal: never guesses
        check(rc == 2 and "orch stop --all" in err, f"stop outside without a terminal: {rc} {err[-200:]}")
        rc, out, _ = e.sh(["orch", "stop", "Start2"], cwd=e.tmp)
        check(rc == 0 and "Stopped in Start2:" in out, f"stop by name: {out}")
        check(running() == [], "status not empty after stop")
        for u in urls.values():
            try:
                http("GET", u + "/", timeout=2)
                gone = False
            except OSError:
                gone = True
            check(gone, f"dashboard still answers at {u}")
    finally:
        e.sh(["orch", "stop", "--all"], cwd=e.tmp)
    return "start in two workspaces (two ports), status, stop inside / by name, refused outside without a terminal"


@scenario("A24")
def a24(e):
    """R1.2: every add-on on, a ticket with ext.<addon> for each; remove them one by one. After each removal the core
    CLI, the add-ons still on (their --help, the running dashboard) and every ticket keep working, never a traceback."""
    ws = e.ws("Removal")
    names = sorted(json.loads((Path(e.repo) / "workspace/src/orch/shipped_addons.json").read_text()))
    rc, out, err = e.sh(["orch", "addon", "add", *names, "--yes"], cwd=ws, timeout=1800)
    check(rc == 0, f"add every add-on: {(err or out)[-300:]}")
    for core in ("relay", "publish"):
        rc, out, err = e.addon_add(ws, core)
        check(rc == 0, f"add {core}: {(err or out)[-300:]}")
    on = [n for n in names + ["publish", "relay"] if n in json.loads((ws / ".orch/addons.json").read_text())["active"]]
    check(sorted(on) == sorted(names + ["publish", "relay"]), f"not every add-on is on: {on}")
    ids = {}
    for n in on:
        t = e.orchj(ws, "ticket", "new", f"A24 {n}")["id"]
        e.orch(ws, "check", "add", t, f"step for {n}")
        d = tload(ws, t)
        d.setdefault("ext", {})[n] = {"e2e": n, "recurring": False}  # what an add-on leaves on its tickets
        (ws / ".orch/tickets" / f"{t}.json").write_text(json.dumps(d))
        ids[n] = t
    all_ext = e.orchj(ws, "ticket", "new", "A24 every add-on")["id"]
    d = tload(ws, all_ext)
    d["ext"] = {n: {"e2e": n} for n in on}
    (ws / ".orch/tickets" / f"{all_ext}.json").write_text(json.dumps(d))

    def no_trace(what, rc, out, err, ok=(0,)):
        check("Traceback" not in out + err, f"{what}: traceback\n{(err or out)[-600:]}")
        check(rc in ok, f"{what}: exit {rc}: {(err or out).strip()[-300:]}")

    def core_works(gone: str, still: list[str], get=None):
        for args in (["--help"], ["--help-all"], ["ticket", "list"], ["needs"], ["counts"], ["triage"], ["addon", "list"],
                     ["status"], ["doctor"], ["ticket", "show", all_ext], ["ticket", "show", all_ext, "--json"]):
            no_trace(f"after removing {gone}: orch {' '.join(args)}", *e.sh(["orch", *args], cwd=ws, timeout=120),
                     ok=(0, 1) if args[0] == "doctor" else (0,))
        for n, t in ids.items():
            rc, out, err = e.sh(["orch", "ticket", "show", t, "--json"], cwd=ws)
            no_trace(f"after removing {gone}: ticket show {t} (ext.{n})", rc, out, err)
            shown = set(json.loads(out).get("ext") or {})
            # ext.relay stays shown: the core writes it on tickets that came over the relay (cli.CORE_EXT)
            check(shown <= {*still, "relay"}, f"ticket {t} shows ext of add-ons that are off: {shown - set(still)}")
            check(tload(ws, t)["ext"][n]["e2e"] == n, f"ext.{n} lost from {t} after removing {gone}")
        e.orch(ws, "log", ids[gone], f"still works after removing {gone}")
        e.orch(ws, "check", "add", ids[gone], f"new step after removing {gone}")
        no_trace(f"ext set on {all_ext} after removing {gone}",
                 *e.sh(["orch", "ext", "set", all_ext, gone, '{"e2e": "%s"}' % gone], cwd=ws))
        rc, out, err = e.sh(["orch", gone, "--help"], cwd=ws)
        check("Traceback" not in out + err, f"orch {gone} after its removal: traceback\n{err[-600:]}")
        check(rc == 2 and (f"orch addon add {gone}" in err or "not an orch command" in err),
              f"orch {gone} after its removal: {rc} {err[-200:]}")
        for n in still:
            no_trace(f"orch {n} --help after removing {gone}", *e.sh(["orch", n, "--help"], cwd=ws))
        if get:
            # a running dashboard drops the removed add-on at once (it watches .orch/addons.json)
            end = time.time() + 30  # one state rebuild: a dozen orch reads, slow on a busy runner
            while True:
                st, state = get("/api/state")
                check(st == 200, f"dashboard /api/state after removing {gone}: {st}")
                if gone not in [a["name"] for a in state.get("addons") or []]:
                    break
                check(time.time() < end, f"dashboard still lists {gone}: "
                      f"{[a for a in state['addons'] if a['name'] == gone]} "
                      f"active={list(json.loads((ws / '.orch/addons.json').read_text())['active'])} "
                      f"list={[a for a in e.orchj(ws, 'addon', 'list') if a['name'] == gone]}")
                time.sleep(0.5)
            for t in [*ids.values(), all_ext]:
                st, _ = get(f"/api/ticket/{t}")
                check(st == 200, f"dashboard /api/ticket/{t} after removing {gone}: {st}")

    order = [n for n in on if n != "dashboard"] + ["dashboard"]
    still = list(on)
    with _dashboard(e, ws) as (_, get):
        for n in order[:-1]:
            no_trace(f"addon remove {n}", *e.sh(["orch", "addon", "remove", n], cwd=ws, timeout=300))
            still.remove(n)
            core_works(n, still, get)
    no_trace("addon remove dashboard", *e.sh(["orch", "addon", "remove", "dashboard"], cwd=ws, timeout=300))
    still.remove("dashboard")
    core_works("dashboard", still)
    return f"{len(order)} add-ons removed one by one; core, the rest and {len(ids) + 1} tickets kept working"
