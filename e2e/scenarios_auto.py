"""AUTO-1 (ORCH-5761): in a fresh workspace "Start tickets by themselves" really starts tickets, with no repeat made
by hand: nothing while the switch is off or automation is paused, within about a minute once it is on; the Reviewer's
pass runs too; a workspace with its own script repeats keeps them and no pass runs twice. The helper is the scripted
fake agent, so no model is called."""

from __future__ import annotations

import json
import shlex
import sys
import time
from pathlib import Path

from lib import check, scenario, wait_for

AGENT = Path(__file__).parent / "fixtures" / "generic-agent" / "agent.py"
STARTED = "Started by the dispatcher"
SOON = 90  # seconds: one minute's look, plus the start
QUIET = 65  # one look has passed


@scenario("AUTO-1", slow=True, local_only=True)
def auto1(e):
    """Start tickets by themselves: off, on, paused, with hand-made repeats, and with Automation stopped."""
    ws = e.ws("Auto")
    rc, out, err = e.addon_add(ws, "automation")
    check(rc == 0, f"addon add automation: {(err or out)[-300:]}")
    helper = f"{shlex.quote(sys.executable)} {shlex.quote(str(AGENT))} {{prompt}}"  # one text, as a person sets it
    e.sched_config(ws, f"agent = {json.dumps(helper)}", interval=60)

    def todo(title: str) -> str:
        tid = e.orchj(ws, "ticket", "new", title)["id"]
        e.orch(ws, "check", "add", tid, "Do it")
        e.orch(ws, "ticket", "status", tid, "ready")
        return tid

    def started(tid: str) -> bool:
        t = e.orchj(ws, "ticket", "show", tid)
        return any(STARTED in str(h.get("text")) for h in t.get("history") or [])

    def passes() -> dict:
        try:
            return json.loads((ws / ".orch/run/own-passes.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def told(tid: str) -> str:
        """What the pass and the ticket say, for a failure."""
        log = ws / ".orch/run/resident/own-passes.log"
        said = log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.is_file() else "no log"
        lines = [h.get("text") for h in e.orchj(ws, "ticket", "show", tid).get("history") or []]
        return f"{passes()}; the pass: {said}; the ticket: {lines[-6:]}"

    def soon(tid: str, what: str) -> None:
        t0 = time.time()
        ok = wait_for(lambda: started(tid), SOON, 1)
        check(ok, "" if ok else f"{what}: not started in {SOON} s: {told(tid)}")
        print(f"AUTO-1 {what}: started after {time.time() - t0:.0f} s", flush=True)

    e.orch(ws, "start", "--no-open")
    first = todo("Write the opening hours")
    time.sleep(QUIET)
    check(not started(first) and "watcher" not in passes(), "a ticket started while the switch is off")

    _, out, _ = e.person(ws, "config", "set", "workflow.dispatcher", "on")
    check("every minute" in out, f"the switch says that it works: {out!r}")
    e.person(ws, "config", "set", "workflow.reviewer", "on")
    soon(first, "switched on")
    check(wait_for(lambda: "reviewer" in passes(), SOON, 1), f"the Reviewer's pass did not run: {passes()}")

    e.orch(ws, "pause")
    held = todo("Write the price list")
    time.sleep(QUIET)
    check(not started(held), "a ticket started while automation is paused")
    e.person(ws, "resume")
    soon(held, "resumed")

    e.person(ws, "config", "set", "workflow.dispatcher", "off")
    for tid in (first, held):  # starts are paced: these two must not take the next ones (their helper stopped early)
        e.person(ws, "ticket", "status", tid, "backlog")
    off = todo("Write the menu")
    time.sleep(QUIET)
    check(not started(off), "a ticket started after the switch was turned off")

    # the same two repeats as a workspace from before: orch stands back, the repeat starts the ticket
    e.person(ws, "automation", "script", "add", "helper-tend", "--", "orch", "run", "tend")
    role = e.orchj(ws, "ticket", "new", "Role: helper watcher")["id"]
    e.person(ws, "automation", "repeat", role, "* * * * *", "--script", "helper-tend")
    e.person(ws, "config", "set", "workflow.dispatcher", "on")
    soon(off, "with a repeat made by hand")
    check("watcher" not in passes(), f"orch's own pass ran next to the repeat: {passes()}")

    e.orch(ws, "stop")
    _, out, _ = e.person(ws, "config", "set", "workflow.dispatcher", "on")
    check("not running here. Start it: orch start" in out, f"the switch says what is missing: {out!r}")
