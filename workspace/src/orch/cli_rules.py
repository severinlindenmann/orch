"""`orch rules show|add|keep|change|remove|old`: the rules of this workspace (ORCH-4724, orch.workrules)."""

from __future__ import annotations

import json
from pathlib import Path

from orch import history, nextstep, workrules

PART = "words of the line, enough to tell it from the others"


def add_parsers(sub, common) -> None:
    s = sub.add_parser("rules", help="the services, people and style of this workspace").add_subparsers(
        dest="sub", required=True, metavar="<command>"
    )
    s.add_parser("show", parents=[common], help="every line and the day it was last checked")
    x = s.add_parser("add", parents=[common], help="add a line every helper here reads")
    x.add_argument("section", choices=tuple(workrules.SECTIONS))
    x.add_argument("line", help="one plain line, in quotes")
    x = s.add_parser("keep", parents=[common], help="a line is still true: checked today")
    x.add_argument("part", help=PART)
    x = s.add_parser("change", parents=[common], help="a line says something else now")
    x.add_argument("part", help=PART)
    x.add_argument("line", help="the new line, in quotes")
    x = s.add_parser("remove", parents=[common], help="take a line out")
    x.add_argument("part", help=PART)
    s.add_parser("old", parents=[common], help="the lines nobody checked for 4 weeks")


def _list(rows: list[dict]) -> str:
    out, section = [], None
    for r in rows:
        if r["section"] != section:
            section = r["section"]
            out.append(section or "Other")
        out.append(f"  - {r['text']}" + (f"  (checked {r['checked']})" if r["checked"] else ""))
    return "\n".join(out)


def dispatch(args, root: Path) -> bool:
    if args.cmd != "rules":
        return False
    changed = True
    if args.sub == "show":
        changed, text = False, _list(workrules.read(root)) or "No rules of this workspace yet."
    elif args.sub == "old":
        rows = workrules.old(root)
        _out(args, {"lines": rows}, _list(rows) or "Every line was checked in the last 4 weeks.")
        return True
    elif args.sub == "add":
        changed = workrules.add(root, args.section, args.line)
        text = (
            "Added. Helpers read it from their next start."
            if changed
            else "It is there already: checked today."
        )
    elif args.sub == "keep":
        text = f"Checked today: {workrules.keep(root, args.part)['text']}"
    elif args.sub == "change":
        text = f"Changed. Before: {workrules.change(root, args.part, args.line)['text']}"
    else:
        text = f"Removed: {workrules.remove(root, args.part)['text']}"
    _out(args, {"file": f".orch/{workrules.FILE}", "changed": changed, "lines": workrules.read(root)}, text)
    return True


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)
