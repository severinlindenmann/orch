"""`orch mcp list | add | remove | ok`: the workspace's one MCP server list, handed to every helper tool
(mcplist.py, ORCH-4405). Servers the relay admin shared are listed too; only the admin changes those."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from orch import mcplist
from orch.errors import Refused

STATE_WORDS = {
    "on": "helpers get it",
    "needs-ok": "needs a person's OK",
    "shadowed": "not used",
    "bad-name": "not used",
    "waits": "not used yet",
}


def add_parsers(sub, common) -> None:
    s = sub.add_parser("mcp", help="the MCP servers of this workspace, for every helper tool").add_subparsers(
        dest="sub", required=True
    )
    s.add_parser("list", parents=[common], help="every server helpers get here, and the ones they do not get")
    a = s.add_parser(
        "add",
        parents=[common],
        help="add a server once for every helper tool: orch mcp add <name> -- <program> [args], or --url",
    )
    a.add_argument("name", help="lower-case letters, digits, dash and underscore")
    a.add_argument("--url", help="an https address of a server that runs elsewhere")
    a.add_argument("--label", help="a short name shown on the Skills page")
    a.add_argument("command", nargs="*", help="after --: the program and its arguments")
    r = s.add_parser("remove", parents=[common], help="remove a workspace server")
    r.add_argument("name")
    o = s.add_parser("ok", parents=[common], help="a person's OK for a new or changed workspace server")
    o.add_argument("name")
    o.add_argument(
        "--seen", help="the short version orch mcp list showed: refused when the server changed since"
    )


def _actor(args) -> str | None:
    return getattr(args, "by", None)


def _out(args, data, text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2))
    else:
        print(text)


def _where(server: dict | None) -> str:
    s = server or {}
    if s.get("url"):
        return s["url"]
    cmd = s.get("command")
    parts = cmd if isinstance(cmd, list) else [cmd or "", *(s.get("args") or [])]
    # quoted as a shell would read it, control characters shown escaped: the person sees exactly what runs
    return mcplist.CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", shlex.join(str(p) for p in parts if p))


def _line(e: dict, raw: dict | None) -> str:
    head = f"{e['name']}  ({'admin' if e['source'] == 'admin' else 'workspace'}): {STATE_WORDS[e['state']]}"
    tail = f" - {e['why']}" if e["why"] else ""
    where = _where(e["server"] or raw)
    ver = f"  [version {mcplist.short(e['version'])}]" if e["state"] == "needs-ok" else ""
    return f"{head}{tail}" + (f"\n    {where}{ver}" if where else "")


def dispatch(args, root: Path) -> bool:
    if args.cmd != "mcp":
        return False
    if args.sub == "list":
        items = [{k: v for k, v in e.items() if k != "server" or v} for e in mcplist.entries(root)]
        mode = mcplist.tool_mcp(root)
        tail = (
            "Helpers get only these servers (the tools' own servers are off in helper runs)."
            if mode == "off"
            else "Helpers get these servers and the tools' own servers too (workspace.tool_mcp on)."
        )
        raw = mcplist.workspace_servers(root)
        text = "\n".join(
            _line(e, raw.get(e["name"]) if e["source"] == "workspace" else None)
            for e in mcplist.entries(root)
        )
        text = text or "No MCP servers in this workspace yet."
        if any(e["state"] == "needs-ok" for e in items):
            text += "\nA person gives a new server its OK with: orch mcp ok <name> --seen <version>"
        _out(args, {"servers": items, "tool_mcp": mode}, f"{text}\n{tail}")
        return True
    if args.sub == "add":
        cmd = list(args.command or [])
        got = mcplist.add(root, args.name, command=cmd or None, url=args.url, label=args.label)
        approved = False
        if mcplist.is_person(root, _actor(args)):
            mcplist.approve(root, got["name"], _actor(args), checked=True)
            approved = True
        text = (
            f"Added {got['name']}. Every helper tool gets it from its next start."
            if approved
            else f"Added {got['name']}. Helpers get it after a person's OK: orch mcp ok {got['name']}"
        )
        _out(args, {**got, "ok": approved}, text)
        return True
    if args.sub == "remove":
        gone = mcplist.remove(root, args.name)
        if not gone:
            raise Refused(f"There is no workspace server named {args.name}.")
        _out(args, {"name": args.name, "removed": True}, f"Removed {args.name}. Helpers no longer get it.")
        return True
    if args.sub == "ok":
        got = mcplist.approve(root, args.name, _actor(args), seen=args.seen)
        text = f"OK given for {got['name']}: {_where(got['server'])}\nHelpers get it from their next start."
        _out(args, {"name": got["name"], "version": got["version"]}, text)
        return True
    return False
