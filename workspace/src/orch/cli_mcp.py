"""`orch mcp list | add | import | block | remove | ok | signin | signout | log`: the workspace's one MCP
server list, for every helper tool (mcplist.py, ORCH-4405), servers moved in from a tool (mcpimport.py,
ORCH-4622), and one sign-in per server kept by orch (mcpsignin.py, mcpoauth.py, ORCH-4406). Servers the
relay admin shared are listed too; only the admin changes those."""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import time
from pathlib import Path

from orch import mcplist, term
from orch.errors import Refused

STATE_WORDS = {
    "on": "helpers get it",
    "off": "off here",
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
    b = a.add_mutually_exclusive_group()
    b.add_argument(
        "--block",
        action="append",
        metavar="TOOL",
        help="a tool of this server helpers do not get, by its exact name; repeat it or separate with commas",
    )
    b.add_argument("--block-none", action="store_true", help="helpers get every tool of this server again")
    c = a.add_mutually_exclusive_group()
    c.add_argument(
        "--scope",
        action="append",
        metavar="SCOPE",
        help="a permission the sign-in asks for, by its exact name, instead of every one the server lists; "
        "repeat it or separate with commas",
    )
    c.add_argument(
        "--scope-default",
        action="store_true",
        help="the sign-in asks for every permission the server lists again",
    )
    a.add_argument("command", nargs="*", help="after --: the program and its arguments")
    m = s.add_parser(
        "import",
        parents=[common],
        help="the servers set up inside a helper tool; with names: move those into this workspace",
    )
    m.add_argument("name", nargs="*", help="the servers to move; none: only list them")
    m.add_argument("--from", dest="from_tool", metavar="TOOL", help="take it from this tool (as listed)")
    m.add_argument("--as", dest="rename", metavar="NAME", help="another name for it in this workspace")
    m.add_argument(
        "--signs-in-here",
        action="store_true",
        help="mark a program that opens its own browser to sign in: signs in on this computer",
    )
    k = s.add_parser(
        "block",
        parents=[common],
        help="keep tools of a server the relay admin shares from helpers here; no tool named: list them",
    )
    k.add_argument("name")
    k.add_argument("tool", nargs="*", help="a tool by its exact name")
    k.add_argument("--none", action="store_true", help="helpers get every tool the admin allows again")
    r = s.add_parser("remove", parents=[common], help="remove a workspace server")
    r.add_argument("name")
    o = s.add_parser(
        "ok",
        parents=[common],
        help="a person's OK for a new or changed server, or a program the relay admin shared",
    )
    o.add_argument("name")
    o.add_argument(
        "--seen", help="the short version orch mcp list showed: refused when the server changed since"
    )
    i = s.add_parser(
        "signin",
        parents=[common],
        help="sign in to a server once for every helper tool; the sign-in stays outside the folder",
    )
    i.add_argument("name")
    i.add_argument("--token", action="store_true", help="paste a token or API key (read hidden, from stdin)")
    i.add_argument(
        "--header", help="with --token: the header the server reads the key from (default: Bearer)"
    )
    i.add_argument("--env", help="with --token, for a program server: the variable it reads its key from")
    i.add_argument("--client", help="an orch key holding the sign-in client this server's provider gave you")
    how = i.add_mutually_exclusive_group()
    how.add_argument("--start", action="store_true", help="only print the sign-in address (another device)")
    how.add_argument("--finish", action="store_true", help="paste the address the browser landed on (stdin)")
    how.add_argument(
        "--page", choices=("start", "status", "paste", "keep", "cancel", "work"), help=argparse.SUPPRESS
    )
    i.add_argument("--id", help=argparse.SUPPRESS)  # --page: which attempt (the dashboard's Sign in window)
    i.add_argument("--another", action="store_true", help=argparse.SUPPRESS)
    i.add_argument("--at", help=argparse.SUPPRESS)  # --page start: the origin the person's page is open at
    i.add_argument("--no-browser", action="store_true", help="print the address instead of opening a browser")
    o2 = s.add_parser("signout", parents=[common], help="forget the sign-in of a server")
    o2.add_argument("name")
    g = s.add_parser("log", parents=[common], help="which helper used which tool of a server, newest last")
    g.add_argument("--ticket", help="only the calls made for this ticket")
    g.add_argument("--server", help="only the calls to this server")
    g.add_argument("--last", type=int, default=50, help="how many calls to show (default: 50)")


def _actor(args) -> str | None:
    return getattr(args, "by", None)


def _out(args, data, text: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(data, indent=2))
    else:
        print(text)


_where = mcplist.where


SIGNIN_WORDS = {
    "signed-in": "signed in",
    "again": "sign in again",
    "other-address": "signed in for another address; sign in again",
}


OWN_SIGNIN = "signs in on this computer"


def _signin(root: Path, e: dict) -> str | None:
    from orch import mcpsignin

    try:
        return mcpsignin.state(root, e["name"], e["source"], e["server"])
    except Exception:  # noqa: BLE001 - the list never fails on a sign-in record
        return None


TEAM_SIGNIN = "signed in by your relay admin"


def _line(e: dict, raw: dict | None) -> str:
    source = {"admin": "admin", "relay": "admin", "addon": "add-on"}.get(e["source"], "workspace")
    head = f"{mcplist.plain(e['name'])}  ({source}): {STATE_WORDS[e['state']]}"
    if e.get("signin"):
        head += f", {SIGNIN_WORDS[e['signin']]}"
    elif e["source"] == "relay":
        head += f", {TEAM_SIGNIN}"
    elif e.get("own_signin"):
        head += f", {OWN_SIGNIN}"
    tail = f" - {mcplist.plain(e['why'])}" if e["why"] else ""
    where = _where(e["server"] or raw)
    ver = f"  [version {mcplist.short(e['version'])}]" if e["state"] == "needs-ok" else ""
    off = _limits_text(e)
    return f"{head}{tail}" + (f"\n    {where}{ver}" if where else "") + (f"\n    {off}" if off else "")


def _blocked_text(names: list[str] | None) -> str:
    return f"Blocked tools: {', '.join(names)}" if names else ""


def _limits_text(e: dict) -> str:
    """The limits of an entry, one per line: its blocked tools and the only scopes its sign-in asks for."""
    ask = e.get("scopes")
    lines = [_blocked_text(e.get("blocked_tools")), f"Sign-in asks only for: {', '.join(ask)}" if ask else ""]
    return "\n    ".join(x for x in lines if x)


def dispatch(args, root: Path) -> bool:
    if args.cmd != "mcp":
        return False
    if args.sub == "list":
        found = mcplist.entries(root)
        for e in found:
            e["signin"] = _signin(root, e)
        items = [{k: v for k, v in e.items() if k != "server" or v} for e in found]
        mode = mcplist.tool_mcp(root)
        tail = (
            "Helpers get only these servers (the tools' own servers are off in helper runs)."
            if mode == "off"
            else "Helpers get these servers and the tools' own servers too (workspace.tool_mcp on)."
        )
        raw = {"workspace": mcplist.workspace_servers(root), "admin": mcplist.admin_servers(root)}
        text = "\n".join(
            _line(
                e,
                raw[e["source"]].get(e["name"])
                if e["source"] == "workspace" or (e["source"] == "admin" and e["state"] == "needs-ok")
                else None,
            )
            for e in found
        )
        text = text or "No MCP servers in this workspace yet."
        if any(e["state"] == "needs-ok" for e in items):
            text += "\nA person gives a new server its OK with: orch mcp ok <name> --seen <version>"
        _out(args, {"servers": items, "tool_mcp": mode}, f"{text}\n{tail}")
        return True
    if args.sub == "add":
        cmd = list(args.command or [])
        block = [t.strip() for x in args.block or [] for t in x.split(",") if t.strip()]
        if args.block and not block:
            raise Refused("Name the tool to block after --block, or use --block-none to block none.")
        scope = [t.strip() for x in args.scope or [] for t in x.split(",") if t.strip()]
        if args.scope and not scope:
            raise Refused("Name the scope after --scope, or use --scope-default to ask for every one.")
        if scope and not args.url:
            raise Refused("--scope goes with --url: a program signs in by itself or takes a key.")
        got = mcplist.add(
            root,
            args.name,
            command=cmd or None,
            url=args.url,
            label=args.label,
            block=block or ([] if args.block_none else None),
            scope=scope or ([] if args.scope_default else None),
        )
        approved = False
        if mcplist.is_person(root, _actor(args)):
            mcplist.approve(root, got["name"], _actor(args), checked=True)
            approved = True
        text = (
            f"Added {got['name']}. Every helper tool gets it from its next start."
            if approved
            else f"Added {got['name']}. Helpers get it after a person's OK: orch mcp ok {got['name']}"
        )
        off = _limits_text(got)
        _out(args, {**got, "ok": approved}, text + (f"\n{off}" if off else ""))
        return True
    if args.sub == "import":
        _import_cmd(args, root)
        return True
    if args.sub == "block":
        _block(args, root)
        return True
    if args.sub == "remove":
        gone = mcplist.remove(root, args.name)
        if not gone:
            raise Refused(f"There is no workspace server named {args.name}.")
        _out(args, {"name": args.name, "removed": True}, f"Removed {args.name}. Helpers no longer get it.")
        return True
    if args.sub == "signin":
        _signin_cmd(args, root)
        return True
    if args.sub == "signout":
        from orch import mcpsignin

        mcpsignin.require_person(root, _actor(args))
        gone = mcpsignin.forget(root, mcplist.check_name(args.name))
        text = (
            f"Signed out of {args.name}. Helpers no longer get its sign-in."
            if gone
            else f"{args.name} was not signed in."
        )
        _out(args, {"name": args.name, "signed_out": gone}, text)
        return True
    if args.sub == "log":
        _log(args, root)
        return True
    if args.sub == "ok":
        got = mcplist.approve(root, args.name, _actor(args), seen=args.seen)
        text = f"OK given for {got['name']}: {_where(got['server'])}\nHelpers get it from their next start."
        off = _limits_text({k: got["server"].get(k) for k in ("blocked_tools", "scopes")})
        text += f"\n{off}" if off else ""
        _out(args, {"name": got["name"], "version": got["version"]}, text)
        return True
    return False


RESULT_WORDS = {
    "ok": "ok",
    "error": "error",
    "refused": "refused",
    "no-answer": "no answer",
    "unknown": "cut, it may have happened",
}


def _result(r: dict) -> str:
    """The outcome of one logged call; through the relay also why (its code, as words)."""
    word, code = RESULT_WORDS.get(r.get("result"), "unknown"), r.get("code")
    if r.get("result") == "refused" and "code" not in r:  # a server of this workspace: only for one reason
        code = "blocked"
    return f"{word} ({str(code).replace('_', ' ')})" if code else word


def _block(args, root: Path) -> None:
    from orch import mcpdoor

    name = mcplist._from_admin(root, args.name)
    tools = [t.strip() for x in args.tool for t in x.split(",") if t.strip()]
    if args.none:
        if tools:
            raise Refused("Name the tools to block, or use --none to block none.")
        changed = mcplist.unblock(root, name, _actor(args))
        text = f"Helpers here get every tool of {name} the relay admin allows, from their next start."
        return _out(args, {"name": name, "blocked_tools": [], "changed": changed}, text)
    if tools:
        now = mcplist.block(root, name, tools)
        text = f"{_blocked_text(now)}\nHelpers here do not get them from their next start."
        return _out(args, {"name": name, "blocked_tools": now}, text)
    found, now = mcpdoor.tool_names(root, name), mcplist.blocked_here(root, name)
    lines = [f"{mcplist.plain(t)}{'  (blocked here)' if t in now else ''}" for t in found]
    text = "\n".join(lines) or f"{name} offers no tools to this workspace."
    _out(args, {"name": name, "tools": found, "blocked_tools": now}, text)


def _log(args, root: Path) -> None:
    from orch import mcpdoor, net, tickets
    from orch.cli_run import _name

    tid = tickets.resolve(root, args.ticket) if args.ticket else None
    rows = mcpdoor.read_calls(root, ticket=tid, server=args.server, last=args.last)
    names = {t: _name(root, t) for t in {str(r.get("ticket")) for r in rows}}  # PIL-5, as everywhere else
    lines = [
        f"{net.when(r.get('at'))}  {names[str(r.get('ticket'))]}  {r.get('server')} {r.get('tool')}: "
        f"{_result(r)}, {r.get('ms')} ms"
        for r in rows
    ]
    _out(
        args,
        {"calls": rows},
        "\n".join(mcplist.CONTROL.sub("?", x) for x in lines)
        or "No helper used an MCP server's tool here in the last 30 days.",
    )


# ------------------------------------------------------------------------------------ move from a tool


def _import_cmd(args, root: Path) -> None:
    from orch import mcpimport

    known = {name: label for name, label, _ in mcpimport.tools(root)}
    tool = (args.from_tool or "").strip().lower() or None
    if tool and tool not in known:
        raise Refused(f"--from takes one of: {', '.join(sorted(known))}.")
    if args.name:
        got = mcpimport.move(
            root,
            args.name,
            tool=tool,
            rename=args.rename,
            own_signin=args.signs_in_here,
            by=_actor(args),
        )
        _out(args, {"moved": got}, "\n".join(_moved(g) for g in got) + "\n" + _still(got))
        return
    if args.rename or args.signs_in_here:
        raise Refused("Name the server too: orch mcp import <name>")
    rows = [mcpimport.public(r) for r in mcpimport.found(root) if tool in (None, r["tool"])]
    labels = [known[tool]] if tool else sorted(known.values())
    text = "\n".join(_import_line(r) for r in rows)
    if any(r["state"] == "can" for r in rows):
        text += "\nA person moves the ones they choose: orch mcp import <name> [<name> ...]"
    _out(args, {"servers": rows}, text or f"No MCP servers are set up inside {', '.join(labels)}.")


def _shown(s: str | None) -> str:
    return "".join(c for c in s or "" if c.isprintable())[:64]


def _import_line(r: dict) -> str:
    facts = []
    if r["state"] == "there":
        facts.append(
            "the relay admin shares one of this name" if r["there"] == "admin" else "already in orch"
        )
    elif r["state"] == "cannot":
        facts.append(f"cannot move: {r['why']}")
    else:
        facts.append("can move")
        if r["as"] != r["name"]:
            facts.append(f"its name here will be {r['as']}" if r["as"] else "needs a new name (--as)")
        if r["has_key"]:
            facts.append("its key goes to orch's key store")
        if r["needs_key"]:
            facts.append(f"its key ({_shown(r['needs_key'])}) is not set here")
        if r["own_signin"]:
            facts.append(OWN_SIGNIN)
    if r["from_folder"] and r["state"] == "can":
        facts.append("from a file in this folder, so it needs your OK after the move")
    if r["off_in_tool"]:
        facts.append(f"turned off in {r['label']}")
    where = r["host"] or r["program"]
    return f"{_shown(r['name'])}  ({r['label']}{', ' + where if where else ''}): {', '.join(facts)}"


def _moved(g: dict) -> str:
    name = g["name"]
    out = [f"Moved {name} from {g['label']}: {_where(g['server'])}"]
    if g["needs_ok"]:
        why = "It is not as it was at the last OK" if g["changed"] else "It comes from a file in this folder"
        no = ", ".join(mcplist.blocked(g["server"]) or []) or "none"
        ask = mcplist.scopes(g["server"])
        only = f" Sign-in asks only for: {', '.join(ask)}." if ask else ""
        out.append(
            f"{why}. Blocked tools: {no}.{only} Is it what you want to run? "
            f"orch mcp ok {name} --seen {g['needs_ok']}"
        )
    elif off := _limits_text({k: g["server"].get(k) for k in ("blocked_tools", "scopes")}):
        out.append(off)  # as orch mcp add and ok name them
    if g["key"] == "waits":
        out.append(f"Its key moves after that: orch mcp import {name}")
    elif g["key"] == "moved":
        out.append("Its key is in orch's key store, not in the list.")
    elif g["key"] == "kept":
        out.append("orch keeps the sign-in it already has for it.")
    elif g["own_signin"]:
        out.append(
            f"It {OWN_SIGNIN}: it opens its own browser, and orch cannot do that for it. "
            "If the server has an https address, add that instead: orch mcp add <name> --url <address>"
        )
    elif g["needs_key"]:
        # an address: the header it reads the key from; a program: the variable
        how = f"--env {g['needs_key']}"
        if g["server"].get("url"):
            how = "" if g["needs_key"].lower() == "authorization" else f"--header {_shown(g['needs_key'])}"
        out.append(f"Its key was not set here. Give it once: orch mcp signin {name} --token {how}".rstrip())
    elif g["server"].get("url"):
        out.append(f"If it needs a sign-in, sign in once: orch mcp signin {name}")
    else:
        out.append(f"If it opens its own browser to sign in, mark it: orch mcp import {name} --signs-in-here")
    if g["dropped"]:
        out.append(f"Not kept: {', '.join(g['dropped'])}.")
    return "\n    ".join(out)


def _still(got: list[dict]) -> str:
    tools = sorted({g["label"] for g in got})
    return (
        "" if any(g["needs_ok"] for g in got) else "Every helper tool gets it from its next start. "
    ) + f"The copy in {' and '.join(tools)} still works outside orch until you remove it there."


# ------------------------------------------------------------------------------------------ sign in

WAIT_SECONDS = 300


def _read_hidden(prompt: str) -> str:
    """A secret from the person: hidden at a terminal, else one line of stdin. Never from the command line."""
    if term.is_terminal(sys.stdin):
        return getpass.getpass(prompt)
    return sys.stdin.readline()


def _signin_cmd(args, root: Path) -> None:
    from orch import mcpoauth, mcpsignin

    name = mcplist.check_name(args.name)
    if args.page:  # the dashboard's Sign in window (mcpweb.py): its own person check, the page's grant
        from orch import mcpweb

        got = mcpweb.dispatch(
            root, name, args.page, args.id, _actor(args), args.another, sys.stdin.read, args.at
        )
        if isinstance(got, dict):
            _out(args, got, f"{name}: {got['state']}")
        return
    mcpsignin.require_person(root, _actor(args))
    if args.token:
        if args.start or args.finish or args.client:
            raise Refused(
                "A pasted token needs no sign-in in the browser: leave out --start, --finish, --client."
            )
        got = mcpsignin.save_token(
            root,
            name,
            _read_hidden(f"Token or API key for {name} (not shown): "),
            header=args.header,
            env=args.env,
        )
        how = f"as {got['env']}" if got.get("env") else f"in the {got['header']} header"
        _out(args, got, f"Signed in to {name} {how}. Every helper tool uses it from its next start.")
        return
    if args.header or args.env:
        raise Refused("--header and --env go with --token.")
    if args.finish:
        got = mcpoauth.finish(root, name, _read_hidden("The address the browser shows after Allow: "))
        _out(args, got, f"Signed in to {name}. Every helper tool uses it from its next start.")
        return
    if args.start:
        got = mcpoauth.start(root, name, port=None, client_key=args.client)
        got.pop("sock", None)
        _out(
            args,
            got,
            f"You sign in at {got['host']}\nOpen this address in a browser and allow orch:\n  {got['url']}\n"
            f"The browser then shows an address that does not load. Copy it and paste it here:\n"
            f"  orch mcp signin {name} --finish",
        )
        return
    t = mcpsignin.target(root, name)
    print(f"Sign in to {name} at {_where(t['server'])}", file=sys.stderr)
    got = mcpoauth.start(root, name, port=None, client_key=args.client, bind=True)
    sock = got.pop("sock")
    try:
        print(f"You sign in at {got['host']}", file=sys.stderr)
        print(f"Sign in to {name} in your browser:\n  {got['url']}", file=sys.stderr)
        if not args.no_browser:
            import webbrowser

            webbrowser.open(got["url"])
        print(
            f"Waiting up to {WAIT_SECONDS // 60} minutes. Browser on another device? Run instead: "
            f"orch mcp signin {name} --start",
            file=sys.stderr,
        )
        pend = mcpsignin.pending_read(root, name) or {}
        address = mcpoauth.wait_callback(sock, time.time() + WAIT_SECONDS, str(pend.get("state") or ""))
    finally:
        sock.close()
    if address is None:
        mcpsignin.pending_drop(root, name)
        raise Refused(f"No answer from the browser in time. Try again: orch mcp signin {name}")
    done = mcpoauth.finish(root, name, address)
    _out(args, done, f"Signed in to {name}. Every helper tool uses it from its next start.")
