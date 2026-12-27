"""`orch manager`: the Manager of the workspace. on|off, tasks, check and record are the service that looks
after its tasks without AI (ORCH-4694, managerservice.py); start|stop are its chat session (ORCH-147,
manager.py); status says both."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from orch import (
    brake,
    manager,
    managercost,
    managerearn,
    managerrights,
    managerruns,
    managerservice,
    managertasks,
    managerview,
    nextstep,
    tickets,
)


def add_parsers(sub, common) -> None:
    s = sub.add_parser("manager", help="the Manager: it looks after its tasks by itself").add_subparsers(
        dest="sub", required=True
    )
    s.add_parser("on", parents=[common], help="turn the Manager on in this workspace (a person only)")
    s.add_parser("off", parents=[common], help="turn it off: its tasks stop and its session ends")
    s.add_parser("tasks", parents=[common], help="what it looks after, and when")
    x = s.add_parser("check", parents=[common], help="look at one task now (a person only)")
    x.add_argument("task", help="its name, as orch manager tasks shows it")
    x = s.add_parser("record", parents=[common], help="what it saw and did")
    x.add_argument("--limit", type=int, default=20, help="the last N entries (default 20)")
    x = s.add_parser("may", parents=[common], help="what a task may do by itself (the owner only)")
    x.add_argument("task", help="its name, as orch manager tasks shows it, or all")
    x.add_argument("level", choices=list(managerrights.LEVELS))
    x = s.add_parser("always", parents=[common], help="what it always asks you first (the owner only)")
    x.add_argument("line", choices=list(managerrights.ALWAYS))
    x.add_argument("value", choices=["on", "off"])
    x = s.add_parser("read", parents=[common], help="turn one sentence into the form of a task")
    x.add_argument("sentence")
    x = s.add_parser("add", parents=[common], help="add a task of your own (the owner only)")
    x.add_argument("--what", required=True, help="one sentence")
    when = "every:60, day:08:00, week:0:08:00 (0 is Monday) or month:1:08:00"
    x.add_argument("--when", help=when)
    x.add_argument("--may", choices=list(managerrights.LEVELS))
    x.add_argument("--model", choices=list(managertasks.MODELS))
    x = s.add_parser("remove", parents=[common], help="remove a task of your own (the owner only)")
    x.add_argument("task")
    s.add_parser("propose", parents=[common], help="the tasks that would fit this workspace")
    x = s.add_parser("set-up", parents=[common], help="take lines of a proposed set (the owner only)")
    x.add_argument("kind", choices=[*managertasks.SETS, "none"])
    x.add_argument("lines", nargs="*", help="each as <number>:<off|tell|ask|alone>")
    s.add_parser("earned", parents=[common], help="what it may be allowed to do alone, and what it is")
    x = s.add_parser("alone", parents=[common], help="let one action of a task run alone (the owner only)")
    x.add_argument("task")
    x.add_argument("action")
    x.add_argument("value", choices=["on", "off"])
    x = s.add_parser("limit", parents=[common], help="the most it may use a day (the owner only sets it)")
    x.add_argument("dollars", type=int, nargs="?", help="whole dollars a day; 0 means no AI")
    s.add_parser("cost", parents=[common], help="what it used today")
    x = s.add_parser("memory", parents=[common], help="its memory page: read it, write it new or add a line")
    g = x.add_mutually_exclusive_group()
    g.add_argument("--set", dest="page", metavar="TEXT", help="the whole page")
    g.add_argument("--add", metavar="LINE", help="one more line")
    x = s.add_parser("undo", parents=[common], help="take back something it did")
    x.add_argument("id", help="the id orch manager record shows, m_...")
    x = s.add_parser("start", parents=[common], help="start the Manager (made the first time)")
    x.add_argument("--fresh", action="store_true", help="end the open conversation and start a new one")
    s.add_parser("stop", parents=[common], help="end the Manager's session")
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
                text += " Its session ended."
        _out(args, d, text)
    elif args.sub == "tasks":
        rows = [
            {
                "id": t.id,
                "title": t.title,
                "every_minutes": t.every,
                "on": list(t.on),
                "may": managerrights.level(root, t),
            }
            for t in managerservice.tasks(root).values()
        ]
        text = "\n".join(
            f"{r['id']}  {r['title']}: {managerrights.LEVELS[r['may']]}, every {r['every_minutes']} minutes"
            + (f", and when there is a new {' or '.join(r['on'])}" if r["on"] else "")
            for r in rows
        )
        on = managerrights.always(root)
        text += "\nAlways asks you first:" + "".join(
            f"\n  {k}  {words}{'' if k in on else ' (off)'}" for k, words in managerrights.ALWAYS.items()
        )
        _out(args, {"tasks": rows, "always": {k: k in on for k in managerrights.ALWAYS}}, text)
    elif args.sub == "may":
        changed = managerrights.set_level(root, args.task, args.level, _who(args))
        words = managerrights.LEVELS[args.level]
        every = managerservice.tasks(root) if changed else {}
        names = ", ".join(every[t].title for t in changed)
        _out(args, {"changed": changed, "may": args.level}, f"{names}: {words}." if changed else "No change.")
    elif args.sub == "always":
        changed = managerrights.set_always(root, args.line, args.value == "on", _who(args))
        words = managerrights.ALWAYS[args.line]
        text = f"{words}: it {'always asks you first' if args.value == 'on' else 'no longer always asks'}."
        _out(args, {"line": args.line, "on": args.value == "on", "changed": changed}, text)
    elif args.sub == "read":
        form = managertasks.read(args.sentence)
        _out(args, form, _form_text(form))
    elif args.sub == "add":
        form = managertasks.read(args.what)
        d = managertasks.add(
            root,
            form["what"],
            args.when or form["when"],
            args.may or form["may"],
            args.model or form["model"],
            _who(args),
        )
        words = managerrights.LEVELS[d["may"]]
        _out(args, d, f"Added {d['id']}: {d['title']}. {managertasks.when_words(d['when'])}, {words}.")
    elif args.sub == "remove":
        d = managertasks.remove(root, args.task, _who(args))
        _out(args, d, f"Removed: {managertasks.title_of(d['what'])}")
    elif args.sub == "propose":
        kind, why = managertasks.fit(root)
        name, lines = managertasks.SETS[kind]
        text = f"{name}. {why}" + "".join(f"\n  {n}  {line}" for n, line in enumerate(lines, 1))
        text += f"\nTake lines: orch manager set-up {kind} 1:tell 2:ask (or: orch manager set-up none)"
        _out(args, {"kind": kind, "why": why, "lines": list(lines)}, text)
    elif args.sub == "set-up":
        picks = []
        for x in args.lines:
            n, _, may = x.partition(":")
            if not n.isdecimal():
                raise tickets.Refused(f"Write each line as <number>:<level>, not {x}.")
            picks.append((int(n), may or "tell"))
        added = managertasks.set_up(root, args.kind, picks, _who(args))
        text = "".join(f"\n  {d['title']}" for d in added)
        _out(args, {"added": added}, f"Added {len(added)} tasks.{text}")
    elif args.sub == "earned":
        rows = [
            {"task": t.id, **r}
            for t in managerservice.tasks(root).values()
            for r in managerearn.rows(root, t)
        ]
        text = "\n".join(
            f"{r['task']} {r['action']}  {r['words']}: "
            + ("runs alone" if r["state"] == "alone" else f"you said yes {r['yes']} times in a row")
            for r in rows
        )
        _out(args, {"earned": rows}, text or "Nothing is offered yet.")
    elif args.sub == "alone":
        managerearn.allow(root, args.task, args.action, args.value == "on", _who(args))
        text = "It does this alone now." if args.value == "on" else "It keeps asking. The count starts again."
        _out(args, {"task": args.task, "action": args.action, "on": args.value == "on"}, text)
    elif args.sub in ("limit", "cost"):
        if args.sub == "limit" and args.dollars is not None:
            managercost.set_limit(root, args.dollars, _who(args))
        now = managercost.today(root)
        text = managercost.words(now)
        if args.sub == "cost":
            text += "".join(f"\n    {_cost_name(root, k)}: ${v:.2f}" for k, v in now["by_task"].items())
            text += f"\nAI runs today: {now['runs']}"
        _out(args, now, text)
    elif args.sub == "memory":
        page = managerruns.memory(root)
        if args.page is not None:
            page = managerruns.save_memory(root, args.page, _who(args))
        elif args.add is not None:
            new = f"{page['text'].rstrip()}\n{args.add}".strip()
            seen = managerruns.digest(page["text"])
            page = managerruns.save_memory(root, new, _who(args), seen=seen, read=False)
        text = page["text"].rstrip() or "The memory page is empty."
        if page["outside"]:
            text += "\n\nIt holds words from outside: until a person saves it, the Manager only asks."
        _out(args, page, text)
    elif args.sub == "undo":
        row = managerrights.undo(root, args.id, _who(args))
        _out(args, row, f"Undone: {row['text']} ({row['key']}).")
    elif args.sub == "check":
        if not brake.is_person(_who(args)):  # it can act and use the day's limit
            raise tickets.Refused(
                "Only a person starts a look. The Manager looks by itself: orch manager tasks"
            )
        if not managerservice.is_on(root):
            raise tickets.Refused("The Manager is off here. Turn it on: orch manager on")
        entry = managerservice.look(root, args.task, "you")
        if entry is None:
            raise tickets.Refused("This task is being looked at right now. Try again in a moment.")
        _out(args, entry, _entry_text(entry, managerservice.tasks(root)))
    elif args.sub == "record":
        rows, every = managerservice.record(root, args.limit), managerservice.tasks(root)
        _out(
            args, {"record": rows}, "\n".join(_entry_text(r, every) for r in rows) or "Nothing on record yet."
        )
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
            "Stopped the Manager. What was said is kept to read. The next one starts new."
            if d["stopped"]
            else "The Manager is not on.",
        )
    else:
        d = manager.status(root)
        service = managerservice.status(root)
        session = (
            "No Manager yet for chatting. Start it: orch manager start"
            if d["ticket"] is None
            else f"Its chat session is open. Join it in a terminal: {d['attach']}"
            if d["running"]
            else "Its chat session is not open. Start it: orch manager start"
        )
        now = managercost.today(root)
        text = "\n".join([service["words"], *([managercost.words(now)] if service["on"] else []), session])
        _out(args, {**d, "service": service, "cost": now, "page": managerview.view(root)}, text)
    return True


def _who(args) -> str:
    """--by, else the person or helper seen; a helper in the environment, or anything inside an orch run (its
    tool may be one orch does not know), counts as a helper whatever --by says."""
    return tickets.acting_by(args)


def _cost_name(root: Path, task: str) -> str:
    known = managerservice.find(root, task)
    return "Talking to it" if task == managercost.CHAT else known.title if known else task


def _entry_text(r: dict, every: dict) -> str:
    at = r.get("at", "")
    if "switch" in r:
        return f"{at}  Turned {r['switch']} by {r.get('by')}"
    if "gap_from" in r:
        return f"{at}  Nothing was looked at from {r['gap_from']} to {r['gap_to']}"
    if "undone" in r:
        return f"{at}  Undone by {r.get('by')}: {r.get('text')}"
    if r.get("why") == "limit":
        text = f"{at}  The limit of ${r.get('limit')} a day is reached: no more AI today"
        if not r.get("limit"):
            text = f"{at}  The limit is 0: no AI"
        return text + (f". Stopped: {', '.join(r['stopped'])}" if r.get("stopped") else "")
    if "limit" in r:
        return f"{at}  Limit set to ${r['limit']} a day by {r.get('by')}"
    if "may" in r:
        return f"{at}  {', '.join(r['tasks'])}: {managerrights.LEVELS.get(r['may'])}, set by {r.get('by')}"
    if "always" in r:
        words = managerrights.ALWAYS.get(r["always"])
        return f"{at}  {words}: always asks {'on' if r.get('on') else 'off'}, set by {r.get('by')}"
    for key, word in (("added", "Task added"), ("removed", "Task removed")):
        if key in r:
            return f"{at}  {word} by {r.get('by')}: {r[key]}"
    if "earned" in r:
        how = "runs alone" if r.get("on") else "keeps asking"
        return f"{at}  {r['earned']}: {how}, set by {r.get('by')}"
    did = "".join(f"\n    {_did_text(d)}" for d in r.get("did") or [])
    if r.get("why") == "yes":
        return f"{at}  {r.get('by')} said yes{did}"
    task = every.get(r.get("task"))
    if r.get("why") == "own":
        return f"{at}  {task.title if task else r.get('task')}{did}"
    head = f"{at}  {task.title if task else r.get('task')} ({r.get('why')})"
    if not r.get("ok"):
        return f"{head}: failed. {r.get('error', '')}"
    found = r.get("found") or []
    if not found:
        return f"{head}: nothing found"
    return (
        f"{head}: {r.get('count', len(found))} found"
        + "".join(f"\n    {line}" for line in found)
        + _ai_text(r)
        + did
    )


NO_AI = {
    "off": "no limit is set",
    "full": "the limit for today is reached",
    "again": "it thought about this lately",
    "paused": "automation is paused",
    "busy": "the AI subscription is at its own limit",
}


def _ai_text(r: dict) -> str:
    if why := NO_AI.get(r.get("no_ai")):
        return f"\n    Without AI: {why}"
    ai = r.get("ai")
    if not isinstance(ai, dict):
        return ""
    if ai.get("stopped") == "limit":
        return "\n    The AI run stopped: the limit for today is reached"
    return f"\n    {ai['error']}" if ai.get("error") else ""


def _form_text(f: dict) -> str:
    return (
        f"What: {f['what']}\nWhen: {f['when_words']} ({f['when']})\n"
        f"May: {managerrights.LEVELS[f['may']]}\nModel: {managertasks.MODELS[f['model']]}\n"
        'Add it with: orch manager add --what "..."'
    )


HOW = {
    "note": "Told you",
    "told": "Would do",
    "asked": "Asked you",
    "alone": "Did",
    "yes": "Did",
    "failed": "Could not do",
}


def _did_text(d: dict) -> str:
    tail = f" ({d['error']})" if d.get("error") else f" [{d['id']}]" if d.get("undo") else ""
    return f"{HOW.get(d.get('how'), '')}: {d.get('text')} {d.get('key') or ''}".rstrip() + tail
