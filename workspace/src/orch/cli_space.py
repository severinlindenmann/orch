"""`orch space`: spaces, one place per bigger topic (ORCH-4222). The data and rules are in orch.spaces; this
module only reads the arguments and prints."""

from __future__ import annotations

import contextlib
import json
import re
from pathlib import Path

from orch import history, nextstep, spacefolder, spacelead, spaces, tickets
from orch.errors import Refused

_STAGE_HELP = "now, next, later or idea"


def add_parsers(sub, common) -> None:
    p = sub.add_parser("space", parents=[common], help="spaces: one place per bigger topic")
    ps = p.add_subparsers(dest="space_cmd", metavar="<command>")
    q = ps.add_parser("new", parents=[common], help="make a space")
    q.add_argument("name")
    q.add_argument("--goal", help="what it is for, one line")
    q.add_argument("--ends", metavar="YYYY-MM-DD", help="its end date, if it has one")
    q.add_argument("--icon", help="one emoji")
    q = ps.add_parser("list", parents=[common], help="show the open spaces (the default)")
    q.add_argument("--all", action="store_true", help="finished spaces too")
    q = ps.add_parser("show", parents=[common], help="show one space: its tickets and to-dos by stage")
    q.add_argument("space", help="its name or id")
    q = ps.add_parser("edit", parents=[common], help="change a space's name, goal, end date or icon")
    q.add_argument("space", help="its name or id")
    q.add_argument("--name")
    q.add_argument("--goal", help='one line ("" takes it away)')
    q.add_argument("--ends", metavar="YYYY-MM-DD", help='its end date ("" takes it away)')
    q.add_argument("--icon", help='one emoji ("" takes it away)')
    q = ps.add_parser("add", parents=[common], help="put tickets in a space, with their sub-tickets")
    q.add_argument("space", help="its name or id")
    q.add_argument("tickets", nargs="+", metavar="ticket")
    q.add_argument("--stage", help=f"{_STAGE_HELP} (default: next)")
    q = ps.add_parser("remove", parents=[common], help="take a ticket out of a space, or delete a to-do")
    q.add_argument("space", help="its name or id")
    q.add_argument("item", help="a ticket, or a to-do (d1, d2, ...)")
    q = ps.add_parser("move", parents=[common], help="move a ticket or to-do to a stage, a place or a space")
    q.add_argument("space", help="the space it is in now")
    q.add_argument("item", help="a ticket, or a to-do (d1, d2, ...)")
    q.add_argument("--stage", help=_STAGE_HELP)
    q.add_argument("--before", metavar="ITEM", help="put it right before this ticket or to-do")
    q.add_argument("--to", metavar="SPACE", help="move it to this space (a ticket with its sub-tickets)")
    q = ps.add_parser("todo", parents=[common], help="add a to-do to a space, or change one")
    q.add_argument("space", help="its name or id")
    q.add_argument("text", nargs="?", help="what to do, one line")
    q.add_argument("--stage", help=f"{_STAGE_HELP} (default: next)")
    q.add_argument(
        "--file", action="append", default=[], metavar="PATH", help="a file for it (again for more)"
    )
    q.add_argument("--item", metavar="TODO", help="change this to-do (d1, d2, ...) instead of adding one")
    q.add_argument("--note", help='a note for whoever does it ("" takes it away)')
    q.add_argument(
        "--remove-file",
        action="append",
        default=[],
        metavar="NAME",
        help="take this file off the to-do (with --item)",
    )
    q.add_argument(
        "--propose", action="store_true", help="propose it for the plan; the person keeps or drops it"
    )
    for name, what in (("keep", "keep proposed to-dos in the plan"), ("drop", "drop proposed to-dos")):
        q = ps.add_parser(name, parents=[common], help=what)
        q.add_argument("space", help="its name or id")
        q.add_argument(
            "items", nargs="*", metavar="todo", help="the to-dos (d1, d2, ...); none: all proposed"
        )
    q = ps.add_parser("lead", parents=[common], help="start or stop the space's lead helper, or see it")
    q.add_argument("lead_cmd", choices=("start", "stop", "show"), metavar="start|stop|show")
    q.add_argument("space", help="its name or id")
    q.add_argument("--model", choices=("haiku", "sonnet", "opus", "fable"), help="the model it starts on")
    q.add_argument("--agent", help="the helper tool it starts on")
    q = ps.add_parser("reports", parents=[common], help="the reports helpers sent to the space's lead")
    q.add_argument("space", help="its name or id")
    q.add_argument("--limit", type=int, default=50, help="the newest this many (default 50)")
    q = ps.add_parser("done", parents=[common], help="tick a to-do off")
    q.add_argument("space", help="its name or id")
    q.add_argument("item", help="the to-do (d1, d2, ...)")
    q.add_argument("--undo", action="store_true", help="open it again")
    q = ps.add_parser("notes", parents=[common], help="write a space's notes")
    q.add_argument("space", help="its name or id")
    q.add_argument("text")
    q.add_argument("--add", action="store_true", help="add to the notes instead of replacing them")
    q = ps.add_parser(
        "folder", parents=[common], help="the space's own folder for rules, skills and docs (made if missing)"
    )
    q.add_argument("space", help="its name or id")
    q = ps.add_parser("finish", parents=[common], help="finish a space (open tickets stay on the list)")
    q.add_argument("space", help="its name or id")
    q = ps.add_parser("reopen", parents=[common], help="open a finished space again")
    q.add_argument("space", help="its name or id")
    q = ps.add_parser("send", parents=[common], help="send a helper off on a ticket or to-do of a space")
    q.add_argument("space", help="its name or id")
    q.add_argument("item", help="a ticket, or a to-do (d1, d2, ...): it becomes a ticket first")
    q.add_argument("--model", help="the model for this helper (haiku, sonnet, opus or fable)")
    q.add_argument("--agent", help="the helper tool for this start, if not the workspace's")
    q = ps.add_parser(
        "run",
        parents=[common],
        help="run several to-dos or tickets of a space at once, some after others (the page's Run now)",
    )
    q.add_argument("space", help="its name or id")
    q.add_argument(
        "items", nargs="+", help="to-dos (d1, d2, ...) and tickets; a to-do becomes a ticket first"
    )
    q.add_argument(
        "--after",
        action="append",
        default=[],
        metavar="ITEM=OTHER",
        help="ITEM starts when OTHER (one of the items) is finished; the others start at once",
    )
    q.add_argument("--model", help="the model for these helpers (haiku, sonnet, opus or fable)")
    q.add_argument("--agent", help="the helper tool for these starts, if not the workspace's")
    q = ps.add_parser("unrun", parents=[common], help="take a ticket out of Run now before it starts")
    q.add_argument("space", help="its name or id")
    q.add_argument("item", help="the ticket")
    q = ps.add_parser(
        "hold",
        parents=[common],
        help="the lead helper takes tickets of its space and keeps the ones it holds",
    )
    q.add_argument("space", help="its name or id")
    q.add_argument(
        "tickets", nargs="*", metavar="ticket", help="tickets to take (none: only keep the held ones)"
    )
    q.add_argument("--agent", help="the lead's helper tool, if not the workspace's")
    q = ps.add_parser("release", parents=[common], help="the lead helper lets tickets of its space go")
    q.add_argument("space", help="its name or id")
    q.add_argument(
        "tickets", nargs="*", metavar="ticket", help="tickets to let go (none: every ticket it holds)"
    )


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def _head(sp: dict) -> str:
    icon = f"{sp['icon']} " if sp.get("icon") else ""
    return f"{icon}{sp['name']}  [{sp['id']}]"


def _list_text(rows: list[dict]) -> str:
    if not rows:
        return 'No spaces yet. Make one: orch space new "<name>"'
    out = ["Spaces:"]
    for v in rows:
        c = v["counts"]
        bits = [
            f"{c['tickets_open']} open ticket{'s' if c['tickets_open'] != 1 else ''}",
            f"{c['todos_open']} to-do{'s' if c['todos_open'] != 1 else ''}",
        ]
        if v.get("ends"):
            bits.append(f"ends {v['ends']}")
        if v.get("finished_at"):
            bits.append("finished")
        out.append(f"  {_head(v)}  " + ", ".join(bits))
    return "\n".join(out)


def _row_text(r: dict, indent: str = "  ") -> list[str]:
    if r["kind"] == "todo":
        files = f"  ({len(r['files'])} file{'s' if len(r['files']) != 1 else ''})" if r["files"] else ""
        mark = "  (proposed: orch space keep or drop)" if r.get("proposed") else ""
        return [f"{indent}{'[x]' if r['done'] else '[ ]'} {r['id']}  {r['text']}{files}{mark}"]
    st = r["steps"]
    bits = [tickets.STATUS_WORDS.get(r["status"], r["status"])]
    if st["total"]:
        bits.append(f"{st['done']} of {st['total']} done")
    if r["questions_open"]:
        bits.append("needs you")
    lines = [f"{indent}{r['key'] or r['id']}  {r['title']}  ({', '.join(bits)})"]
    for k in r["sub"]:
        lines += _row_text(k, indent + "    ")
    return lines


def _show_text(v: dict) -> str:
    out = [_head(v)]
    if v.get("finished_at"):
        out.append(f"Finished: {v['finished_at'][:10]}")
    if v.get("goal"):
        out.append(f"Goal: {v['goal']}")
    if v.get("ends"):
        out.append(f"Ends: {v['ends']}")
    if v.get("folder"):
        out.append(f"Folder: {v['folder']} (its rules, skills and docs)")
    if v.get("notes"):
        first = v["notes"].strip().splitlines()[0]
        out.append(f"Notes: {first[:120]}{' ...' if len(v['notes'].strip()) > len(first[:120]) else ''}")
    if (v.get("lead") or {}).get("id"):
        out.append(_lead_line(v["name"], v["lead"]))
    rows = v["rows"]
    if not rows:
        out.append("Nothing in it yet.")
    open_rows = [r for r in rows if not _finished(r)]
    for st in spaces.STAGES:
        mine = [r for r in open_rows if r["stage"] == st]
        if mine:
            out.append(spaces.STAGE_WORDS[st])
            for r in mine:
                out += _row_text(r)
    finished = [r for r in rows if _finished(r)]
    if finished:
        out.append("Done")
        for r in finished:
            out += _row_text(r)
    return "\n".join(out)


def _finished(r: dict) -> bool:
    return r["done"] if r["kind"] == "todo" else r["status"] in tickets.CLOSED


def dispatch(args, root: Path) -> bool:
    if args.cmd != "space":
        return False
    cmd = getattr(args, "space_cmd", None) or "list"
    by = tickets.acting_by(args)
    if cmd == "list":
        rows = [
            spaces.view(root, s) for s in spaces.list_all(root, include_finished=getattr(args, "all", False))
        ]
        _out(args, {"spaces": rows}, _list_text(rows))
        return True
    if cmd == "new":
        sp = spaces.create(root, args.name, by, goal=args.goal, ends=args.ends, icon=args.icon)
        _out(args, {"ok": True, "space": sp}, f"Made the space {_head(sp)}")
        return True
    if cmd == "show":
        sp = spaces.resolve(root, args.space)
        v = spaces.view(root, sp)
        folder = spacefolder.path_of(root, sp)
        text = _show_text(v)
        if folder is not None:
            v["folder_path"] = str(folder)
            v["skills"] = [{**s, "path": str(s["path"])} for s in spacefolder.skills(root, sp)]
            on = [s["name"] for s in v["skills"] if s["on"] and not s["clash"]]
            text += f"\nIts rules: {folder / 'AGENTS.md'}; docs: {folder / 'docs'}"
            text += f"; skills: {', '.join(on) or 'none'}"
        _out(args, v, text)
        return True
    if cmd == "folder":
        sp, folder = spacefolder.make(root, args.space, by)
        _out(
            args,
            {"ok": True, "space": sp, "folder": str(folder)},
            f"The folder of {sp['name']}: {folder}\nIts rules go in AGENTS.md, a skill in "
            "skills/<name>/SKILL.md, what stays true in docs/.",
        )
        return True
    if cmd == "edit":
        sp = spaces.edit(root, args.space, by, name=args.name, goal=args.goal, ends=args.ends, icon=args.icon)
        _out(args, {"ok": True, "space": sp}, f"Saved {_head(sp)}")
        return True
    if cmd == "add":
        sp, added = spaces.add(root, args.space, args.tickets, by, stage=args.stage)
        keys = ", ".join(t.get("key") or t["id"] for t in added)
        _out(
            args,
            {"ok": True, "space": sp, "added": [{"id": t["id"], "key": t.get("key")} for t in added]},
            f"Added {keys} to {sp['name']}",
        )
        return True
    if cmd == "remove":
        sp, gone = spaces.remove(root, args.space, args.item, by)
        line = (
            f"Deleted the to-do {args.item} from {sp['name']}"
            if gone["kind"] == "todo"
            else f"Took {args.item} out of {sp['name']}; it stays on the ticket list"
        )
        _out(args, {"ok": True, "space": sp, "removed": gone}, line)
        return True
    if cmd == "move":
        sp = spaces.move(root, args.space, args.item, by, stage=args.stage, to=args.to, before=args.before)
        _out(args, {"ok": True, "space": sp}, f"Moved {args.item} in {sp['name']}")
        return True
    if cmd == "todo":
        sp, d = spaces.todo(
            root,
            args.space,
            by,
            text=args.text,
            stage=args.stage,
            files=args.file,
            item=args.item,
            note=args.note,
            drop=args.remove_file,
            proposed=args.propose,
        )
        verb = "Changed" if args.item else "Proposed" if args.propose else "Added"
        _out(
            args,
            {"ok": True, "space": sp, "todo": d},
            f"{verb} the to-do {d['id']} in {sp['name']} ({spaces.STAGE_WORDS[d['stage']]})",
        )
        return True
    if cmd in ("keep", "drop"):
        fn = spaces.keep if cmd == "keep" else spaces.drop
        sp, ids = fn(root, args.space, args.items or None, by)
        verb = "Kept" if cmd == "keep" else "Dropped"
        _out(args, {"ok": True, "space": sp, cmd: ids}, f"{verb} {', '.join(ids)} in {sp['name']}")
        return True
    if cmd == "lead":
        _lead(args, root, by)
        return True
    if cmd == "reports":
        res = spacelead.reports(root, args.space, args.limit)
        _out(args, res, _reports_text(res))
        return True
    if cmd == "done":
        sp, d = spaces.done(root, args.space, args.item, by, undo=args.undo)
        _out(
            args,
            {"ok": True, "space": sp, "todo": d},
            f"{'Opened' if args.undo else 'Ticked off'} {d['id']}: {d['text']}",
        )
        return True
    if cmd == "notes":
        sp = spaces.set_notes(root, args.space, args.text, by, add=args.add)
        _out(args, {"ok": True, "space": sp}, f"Saved the notes of {sp['name']}")
        return True
    if cmd == "finish":
        try:
            sp = spaces.finish(root, args.space, by)
        except Refused as e:  # the page (--json) has its own way to the helper (ORCH-6731)
            m = re.match(r"A helper works on (\S+) in this space", str(e))
            if m is None or getattr(args, "json", False):
                raise
            raise Refused(f"{e} See it: orch run status {m[1]}") from None
        _out(
            args,
            {"ok": True, "space": sp},
            f"Finished {sp['name']}. Its open tickets stay on the ticket list.",
        )
        return True
    if cmd == "reopen":
        sp = spaces.reopen(root, args.space, by)
        _out(args, {"ok": True, "space": sp}, f"Opened {sp['name']} again")
        return True
    if cmd in ("send", "hold", "release", "run", "unrun"):
        return _work(args, root, cmd, by)
    raise Refused(f"Unknown: orch space {cmd}")


def _lead_line(name: str, lead: dict) -> str:
    if lead["running"]:
        line = f"The lead of {name} runs."
    elif lead["id"]:
        line = f"The lead of {name} is stopped. Its chat is kept."
    else:
        line = f"{name} has no lead yet."
    if lead["waiting"]:
        n = lead["waiting"]
        line += f" {n} report{'s' if n != 1 else ''} wait{'s' if n == 1 else ''} for its next start."
    return line


def _lead(args, root: Path, by: str) -> None:
    sub = args.lead_cmd
    if sub == "start":
        res = spacelead.start(root, args.space, by, model=args.model, agent=args.agent)
        sp = spaces.resolve(root, args.space)
        line = (
            f"Started the lead of {sp['name']}. Talk to it: orch focus open {res['lead']['id']}"
            if res["started"]
            else f"The lead of {sp['name']} runs already."
        )
        _out(args, res, "\n".join([line, *res["notes"]]))
        return
    if (args.model or args.agent) and sub != "start":
        raise Refused("--model and --agent go with orch space lead start.")
    if sub == "stop":
        res = spacelead.stop(root, args.space, by)
        sp = spaces.resolve(root, args.space)
        line = (
            f"Stopped the lead of {sp['name']}. Its chat is kept; reports wait for its next start."
            if res["stopped"]
            else f"The lead of {sp['name']} was not running."
        )
        _out(args, res, line)
        return
    sp = spaces.resolve(root, args.space)
    lead = spacelead.state(root, sp)
    _out(args, {"space": sp["id"], "lead": lead}, _lead_line(sp["name"], lead))


def _reports_text(res: dict) -> str:
    if not res["cards"]:
        return "No reports yet. Helpers sent off on the space's tickets report here when they ask or finish."
    out = []
    for c in res["cards"]:
        q = c.get("question")
        tail = ""
        if q and not q["answered"]:
            t = c["ticket"] or {}
            tail = f'  (answer: orch answer {t.get("key") or t.get("id")} {q["id"]} "<answer>")'
        elif q:
            tail = f"  (answered: {q['said']})"
        out.append(f"{(c.get('at') or '')[:16]}  {c['text']}{tail}")
    return "\n".join(out)


def _work(args, root: Path, cmd: str, by: str) -> bool:
    from orch import spaces_work

    if cmd == "send":
        r = spaces_work.send(root, args.space, args.item, by, model=args.model, agent=args.agent)
        made = f"Made the to-do {args.item} into {r['key']}. " if r["made"] else ""
        kept = spaces_work.kept_words(args.item, r["kept"])
        _out(
            args,
            {"ok": True, **r},
            f"{made}Sent a helper off on {r['key']}. Its work shows on the ticket.{kept}",
        )
        return True
    if cmd == "run":
        return _run_now(args, root, by)
    if cmd == "unrun":
        r = spaces_work.take_out(root, args.space, args.item, by)
        said = ["Taken out of Run now: " + ", ".join(r["taken"])]
        said += [f"{k} still waits {words} and starts later" for k, words in r["waits"].items()]
        _out(args, {"ok": True, **r}, "\n".join(said))
        return True
    if cmd == "hold":
        import os

        from orch import adapters, runs

        agent = args.agent or adapters.detect_env(os.environ)
        if not agent:
            try:
                agent = adapters.chosen(root)
            except Refused:
                agent = "generic"
        for ref in args.tickets:  # ORCH-4721: a lead orch started sends helpers off, one per ticket
            with contextlib.suppress(FileNotFoundError):  # an unknown ticket is said by hold itself
                runs.one_ticket(root, tickets.resolve(root, ref))
        r = spaces_work.hold(root, args.space, args.tickets, by, agent, claimant=runs.claimant())
        lines = []
        if r["held"]:
            lines.append("Holds now: " + ", ".join(r["held"]))
        if r["renewed"]:
            lines.append("Still holds: " + ", ".join(r["renewed"]))
        if r["lost"]:
            lines.append("No longer holds (let go meanwhile): " + ", ".join(r["lost"]))
        for x in r["refused"]:
            lines.append(f"Not taken: {x['why']}")
        if not lines:
            lines.append("The lead holds no ticket of this space.")
        if r["refused"] and not r["held"] and args.tickets:
            raise Refused("\n".join(lines))  # nothing asked for was taken: exit 2, the reasons said
        _out(args, {"ok": not r["refused"], **r}, "\n".join(lines))
        return True
    gone = spaces_work.release(root, args.space, args.tickets, by)
    _out(
        args,
        {"ok": True, "released": gone},
        ("Let go: " + ", ".join(gone)) if gone else "The lead held none of them.",
    )
    return True


def _run_now(args, root: Path, by: str) -> bool:
    from orch import spaces_work

    after: dict[str, str] = {}
    for pair in args.after:
        item, sep, other = str(pair).partition("=")
        if not sep or not item.strip() or not other.strip():
            raise Refused("--after is ITEM=OTHER, e.g. --after d2=d1.")
        after[item.strip().casefold()] = other.strip()
    names = {x.casefold() for x in args.items}
    for k in after:
        if k not in names:
            raise Refused(f"--after names {k}, which is not one of the items to run.")
    items = [{"item": x, "after": after.get(x.casefold())} for x in args.items]
    r = spaces_work.run_now(root, args.space, items, by, model=args.model, agent=args.agent)
    lines = []
    for x in r["items"]:
        made = f" (was {x['item']})" if x["made"] else ""
        if x["state"] == "started":
            lines.append(f"{x['key']}{made}: a helper started")
        elif x["state"] == "after":
            lines.append(f"{x['key']}{made}: starts when {x['after']} is finished")
        else:
            why = f" ({x['why']})" if x.get("why") else ""
            lines.append(f"{x['key']}{made}: {spaces_work.FREE_WORDS}{why}")
    _out(args, {"ok": True, **r}, "\n".join(lines))
    return True
