"""One test environment of the full test (e2e/fulltest/README.md), held open until its limit or `kit.sh stop`.

Started by keeper.sh in a clean environment. Everything lies in one folder under ~/.orch-test, with its own HOME and
ORCH_HOME. It makes, with this checkout's orch:

  workspace   the workspace "Studio" with a dashboard, the add-ons of the area and sample data: many old tickets
              (e2e/perf/seed.py) and one ticket, Space, chat and Inbox drop per state a person meets
  network     the same, and a second workspace "Printshop", an own test relay and an own test publish server, both on
              127.0.0.1, with each workspace connected to them and allowed to write to the other

In both, Anna owns Studio and Lea may only write (docs/people.md); person.py signs a browser in as either of them.
Helpers are the scripted one of e2e/fixtures/generic-agent: it does the next open task of its ticket and ends.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import fake_github  # noqa: E402
import lib  # noqa: E402
import main as e2emain  # noqa: E402

ONE, TWO, OWNER, WRITER = "Studio", "Printshop", "Anna", "Lea"
AGENT = HERE.parent / "fixtures" / "generic-agent" / "agent.py"
SAMPLES = HERE.parents[1] / "workspace-addons" / "dashboard" / "mockup" / "previews" / "assets"
OLD_TICKETS = 150


def say(text: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {text}", flush=True)


def stand_ins(e, folder: Path) -> None:
    """Programs named like the built-in agent tools that only say what they are, and a gh with a made-up GitHub.
    Refuses to go on when one of these names would start anything else."""
    code = ("import json; from orch import adapters as a; "
            "print(json.dumps([b for n in a.builtin_names() if (b := (a.load(n).get('detect') or {}).get('binary'))]))")
    names = json.loads(e.sh([lib.tool_python(e.bin), "-c", code], check_rc=True)[1])
    lib.check(names, "orch lists no built-in agent program: refusing to start")
    for name in names:
        (folder / name).write_text('#!/bin/sh\necho "stand-in 0.0 (not a real agent)"\n')
        (folder / name).chmod(0o755)
    fake_github.setup(e.home, fakebin=folder)
    e.env["FAKE_GH_STATE"] = str(e.home / "fakegh" / "state.json")
    for name in [*names, "gh"]:
        lib.check(shutil.which(name, path=e.path) == str(folder / name), f"{name} would not be the stand-in: refusing to start")


def workspace(e, name: str, addons: list[str]) -> None:
    e.ws(name)
    for a in addons:
        rc, out, err = e.addon_add(name, a)
        lib.check(rc == 0, f"{name}: add-on {a}: {(err or out)[-300:]}")
    e.env["ORCH_TEST_AGENT_LOG"] = str(e.tmp / "helper.log")
    e.sched_config(name, f'agent = "{lib.tool_python(e.bin)} {AGENT} {{prompt}}"', interval=5)


def samples(e, ws: str) -> dict:
    """One ticket, Space, chat and Inbox drop per state a person meets. Returns the ids the walk addresses name."""
    def new(title: str, *tasks: str) -> str:
        t = e.orchj(ws, "ticket", "new", title)["id"]
        for x in tasks:
            e.orch(ws, "check", "add", t, x)
        return t

    def output(ticket: str) -> Path:
        """The folder for the files a ticket made; orch takes a file as a result only from there."""
        d = e.ws(ws) / e.orch(ws, "ticket", "artifacts-dir", ticket)[1].strip().splitlines()[0]  # printed relative to it
        d.mkdir(parents=True, exist_ok=True)
        return d

    helper = "agent:claude"
    ask = new("Plan the team lunch", "Collect who comes", "Pick the restaurant", "Send the invite")
    e.orch(ws, "ticket", "status", ask, "active", by=helper)
    e.orch(ws, "check", "done", ask, "c1", "--summary", "Nine of twelve come; two eat vegetarian.", "--note", "Asked in the team chat.", by=helper)
    e.orch(ws, "ask", ask, "Which restaurant?", "--option", "Pilatus Stube", "--option", "Seehaus am See mit der grossen Terrasse",
           "--recommend", "Pilatus Stube", "--because", "It has two vegetarian dishes", by=helper)
    files = new("Collect everything for the opening day", "Sort the files", "Write the summary")
    folder = output(files)
    for f in sorted(p for p in SAMPLES.iterdir() if p.is_file()):
        shutil.copy(f, folder / f.name)
    (folder / "Preisliste für Zürich, ein sehr langer Dateiname mit Umlauten und Leerzeichen.md").write_text("# Preise\n\n- Kaffee 4.50\n")
    review = new("Write the menu for the opening day", "Write the menu text")
    e.orch(ws, "ticket", "status", review, "active", by=helper)
    menu = output(review) / "menu.md"
    menu.write_text("# Opening day\n\n1. Pumpkin soup\n2. Barley risotto\n3. Plum tart\n")
    e.orch(ws, "check", "done", review, "c1", "--summary", "Menu written, three dishes.", "--file", str(menu), by=helper)
    e.orch(ws, "ticket", "summary", review, "The menu text is written and ready to read.", by=helper)
    e.orch(ws, "ticket", "status", review, "review", by=helper)
    new("Book a table for Friday", "Call the restaurant", "Confirm the time")
    new("Donaudampfschifffahrtsgesellschaftskapitänsmützen für alle bestellen und an die neue Adresse liefern lassen")
    space = e.orchj(ws, "space", "new", "Opening day", "--goal", "The shop opens on the first Friday")
    space = space.get("id") or space["space"]["id"]
    e.orch(ws, "space", "add", space, ask, files, "--stage", "now")
    e.orch(ws, "space", "todo", space, "Order the flowers")
    e.person(ws, "chat", "say", "--new", "What is still open for the opening day?")
    e.orch(ws, "inbox", "drop", str(SAMPLES / "notes.txt"), "--text", "Ask the printer for a price")
    return {"question": ask, "files": files, "review": review, "space": space}


def person(e, ws: str, *words: str) -> dict:
    rc, out, err = e.sh([lib.tool_python(e.bin), str(HERE / "person.py"), str(e.ws(ws)), *words], cwd=e.ws(ws))
    lib.check(rc == 0, f"sign-in {words[0]}: {(err or out)[-300:]}")
    return json.loads(out)


def people(e, ws: str) -> str:
    """Anna owns the workspace, Lea may only write: on the people list and with sign-ins of their own."""
    e.person(ws, "people", "on", "--name", OWNER)
    e.person(ws, "people", "add", WRITER)
    return person(e, ws, "make", OWNER, WRITER)["id"]


def network(e) -> dict:
    ids = {n: e.connect_relay(n, tags=[n.lower()], desc=d)[0]
           for n, d in ((ONE, "Plans the opening day"), (TWO, "Prints flyers and menus"))}
    both = {"text": True, "files": True, "delegate": True, "start": True}
    r = e.rel.admin.call("PUT", "/admin/api/rules", {"rules": [{"from": ids[ONE], "to": ids[TWO], **both},
                                                               {"from": ids[TWO], "to": ids[ONE], **both, "start": False}]})
    lib.check(r.status == 200, f"relay rules: {r}")
    e.accept_relay_peers()
    for n in ids:
        e.connect_publish(n)
    r = e.rel.admin.call("PUT", f"/admin/api/workspaces/{ids[ONE]}/web-app", {"on": True})
    lib.check(r.status == 200, f"web app: {r}")
    e.orch(ONE, "relay", "refresh")
    e.person(TWO, "relay", "send", ids[ONE], "The flyers are ready on Thursday. Shall we deliver them?", "--no-ticket")
    e.orch(ONE, "relay", "inbox")
    return {"peer": ids[TWO]}


def up(e, area: dict, bins: dict) -> dict:
    problem = e2emain.install(e)
    lib.check(not problem, f"orch install: {problem}")
    say("orch installed")
    stand_ins(e, e.tmp / "stand-ins")
    names = [ONE] + ([TWO] if area["start"] == "network" else [])
    out: dict = {"workspaces": {}, "servers": {}, "ids": {}}
    if area["start"] == "network":
        e.pub, e.rel = lib.start_local(e, e.tmp, bins, e.used_ports)
        for n, s in (("relay", e.rel), ("publish", e.pub)):
            out["servers"][n] = {"url": s.url}
            out["servers"][n + "-admin"] = {"url": s.admin_url, "key": s.admin.token}
        say("test relay and test publish server run")
    for n in names:
        workspace(e, n, area["addons"] if n == ONE else ["dashboard", "automation"])
    say("workspaces and add-ons made")
    e.sh([lib.tool_python(e.bin), str(HERE.parent / "perf" / "seed.py"), str(e.ws(ONE)), "--tickets", str(OLD_TICKETS), "--live", "0"],
         check_rc=True)
    out["ids"].update(samples(e, ONE))
    if len(names) > 1:
        out["ids"].update(network(e))
    out["ids"]["writer"] = people(e, ONE)
    say("sample data and people made")
    for n in names:
        e.orch(n, "start", "--no-open")
        url = next((a["url"] for r in e.orchj(n, "status") if r.get("name") == n for a in r["addons"] if a["addon"] == "dashboard"), "")
        lib.check(url and lib.wait_http(url.rstrip("/") + "/", 60), f"{n}: the dashboard did not start")
        out["workspaces"][n] = {"path": str(e.ws(n)), "url": url.rstrip("/")}
    return out


def down(e) -> None:
    for step in (*reversed(e.cleanup), lambda: e.sh(["orch", "stop", "--all"], cwd=e.tmp, timeout=120), lambda: e2emain.stop_automation(e),
                 lambda: lib.end_processes(e.pids), lambda: e2emain.leaked_servers(e.tmp), lambda: e2emain.leaked_jobs(e.tmp)):
        try:
            step()
        except Exception as x:  # noqa: BLE001 - keeper.sh ends whatever is left
            say(f"while ending: {type(x).__name__}: {str(x)[:200]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--area", required=True)
    ap.add_argument("--hours", type=float, required=True)
    ap.add_argument("--commit", default="")
    ap.add_argument("--bins", default="{}")
    a = ap.parse_args()
    folder, ends = Path(a.dir), time.time() + a.hours * 3600
    area = json.loads((HERE / "parts.json").read_text())["areas"][a.area]
    e = e2emain.E("local", folder / "run", HERE.parents[1], folder.name.rsplit("-", 1)[-1])
    try:
        got = up(e, area, json.loads(a.bins))
        doc = {"schema": "orch.fulltest-env/1", "name": folder.name, "area": a.area, "commit": a.commit, "first": ONE,
               "ends": time.strftime("%Y-%m-%d %H:%M", time.localtime(ends)), "python": lib.tool_python(e.bin), "env": e.env, **got}
        new = folder / "env.json.new"  # holds the test servers' admin keys: only this account reads it
        new.touch(0o600)
        new.write_text(json.dumps(doc, indent=1))
        os.replace(new, folder / "env.json")
        say("ready")
        while time.time() < ends and not (folder / "stop").exists():
            time.sleep(1)
        say("stopping")
        return 0
    except (Exception, KeyboardInterrupt) as x:  # noqa: BLE001 - said in the log kit.py shows
        detail = x.stderr if isinstance(x, subprocess.CalledProcessError) else ""
        say(f"FAILED {type(x).__name__}: {x} {detail or ''}")
        return 1
    finally:
        (folder / "env.json").unlink(missing_ok=True)
        down(e)


if __name__ == "__main__":
    sys.exit(main())
