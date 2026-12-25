"""`orch manager`: the Manager of the workspace. on|off, tasks, check and record are the service that looks
after its tasks without AI (ORCH-4694, managerservice.py); start|stop are its chat session (ORCH-147,
manager.py); status says both."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from orch import manager, managerservice, nextstep, tickets


def add_parsers(sub, common) -> None:
    s = sub.add_parser("manager", help="the Manager: it looks after its tasks by itself").add_subparsers(
        dest="sub", required=True
    )
    s.add_parser("on", parents=[common], help="turn the Manager on in this workspace (a person only)")
    s.add_parser("off", parents=[common], help="turn it off: its tasks stop and its session ends")
    s.add_parser("tasks", parents=[common], help="what it looks after, and when")
    x = s.add_parser("check", parents=[common], help="look at one task now")
    x.add_argument("task", choices=list(managerservice.TASKS))
    x = s.add_parser("record", parents=[common], help="what it saw and did")
    x.add_argument("--limit", type=int, default=20, help="the last N entries (default 20)")
    x = s.add_parser("start", parents=[common], help="start the Manager (made the first time); it stays on")
    x.add_argument("--fresh", action="store_true", help="end its conversation and start an empty one")
    s.add_parser("stop", parents=[common], help="end the Manager's session (its conversation is kept)")
    s.add_parser("status", parents=[common], help="is the Manager on, and does it run")


def _out(args, data, text: str) -> None:
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def dispatch(args, root: Path) -> bool:
    if args.cmd != "manager":
        return False
    if args.sub in ("on", "off"):
        d = managerservice.switch(root, args.sub == "on", _who(args))
        if d["on"]:
            words = managerservice.status(root)["words"]
            text = words if d["changed"] else "The Manager was already on."
        else:
            text = "The Manager is off." if d["changed"] else "The Manager was already off."
            if d["session_stopped"]:
                text += " Its session ended; the conversation is kept."
        _out(args, d, text)
    elif args.sub == "tasks":
        rows = [
            {"id": t.id, "title": t.title, "every_minutes": t.every, "on": list(t.on)}
            for t in managerservice.TASKS.values()
        ]
        text = "\n".join(
            f"{r['id']}  {r['title']}: every {r['every_minutes']} minutes"
            + (f", and when there is a new {' or '.join(r['on'])}" if r["on"] else "")
            for r in rows
        )
        _out(args, {"tasks": rows}, text)
    elif args.sub == "check":
        if not managerservice.is_on(root):
            raise tickets.Refused("The Manager is off here. Turn it on: orch manager on")
        entry = managerservice.look(root, args.task, "you")
        if entry is None:
            raise tickets.Refused("This task is being looked at right now. Try again in a moment.")
        _out(args, entry, _entry_text(entry))
    elif args.sub == "record":
        rows = managerservice.record(root, args.limit)
        _out(args, {"record": rows}, "\n".join(_entry_text(r) for r in rows) or "Nothing on record yet.")
    elif args.sub == "start":
        d = manager.start(root, tickets.acting_by(args), fresh=args.fresh)
        for note in d.get("notes") or []:
            print(note, file=sys.stderr)
        how = (
            "Started the Manager fresh."
            if d["fresh"]
            else "Started the Manager."
            if d["started"]
            else "The Manager is already on."
        )
        _out(args, d, f"{how} Join it in a terminal: {d['attach']}")
    elif args.sub == "stop":
        d = manager.stop(root)
        _out(
            args,
            d,
            "Stopped the Manager. Its conversation is kept." if d["stopped"] else "The Manager is not on.",
        )
    else:
        d = manager.status(root)
        service = managerservice.status(root)
        session = (
            "No Manager yet for chatting. Open its session: orch manager start"
            if d["ticket"] is None
            else f"Its chat session is open. Join it in a terminal: {d['attach']}"
            if d["running"]
            else "Its chat session is not open. Open it: orch manager start"
        )
        _out(args, {**d, "service": service}, f"{service['words']}\n{session}")
    return True


def _who(args) -> str:
    """--by, else the person or helper seen; a helper in the environment counts as one whatever --by says."""
    tool = tickets.agent_tool()
    return "agent:" + str(tool) if tool else tickets.current_actor(getattr(args, "by", None))


def _entry_text(r: dict) -> str:
    at = r.get("at", "")
    if "switch" in r:
        return f"{at}  Turned {r['switch']} by {r.get('by')}"
    if "gap_from" in r:
        return f"{at}  Nothing was looked at from {r['gap_from']} to {r['gap_to']}"
    task = managerservice.TASKS.get(r.get("task"))
    head = f"{at}  {task.title if task else r.get('task')} ({r.get('why')})"
    if not r.get("ok"):
        return f"{head}: failed. {r.get('error', '')}"
    found = r.get("found") or []
    if not found:
        return f"{head}: nothing found"
    return f"{head}: {r.get('count', len(found))} found" + "".join(f"\n    {line}" for line in found)
