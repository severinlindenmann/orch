"""`orch mcp list | add | remove | ok | signin | signout | log`: the workspace's one MCP server list, for
every helper tool (mcplist.py, ORCH-4405), and one sign-in per server kept by orch (mcpsignin.py, mcpoauth.py,
ORCH-4406). Servers the relay admin shared are listed too; only the admin changes those."""

from __future__ import annotations

import getpass
import json
import shlex
import sys
import time
from pathlib import Path

from orch import mcplist, term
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
    b = a.add_mutually_exclusive_group()
    b.add_argument(
        "--block",
        action="append",
        metavar="TOOL",
        help="a tool of this server helpers do not get, by its exact name; repeat it or separate with commas",
    )
    b.add_argument("--block-none", action="store_true", help="helpers get every tool of this server again")
    a.add_argument("command", nargs="*", help="after --: the program and its arguments")
    r = s.add_parser("remove", parents=[common], help="remove a workspace server")
    r.add_argument("name")
    o = s.add_parser("ok", parents=[common], help="a person's OK for a new or changed workspace server")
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


def _where(server: dict | None) -> str:
    s = server or {}
    if s.get("url"):
        return s["url"]
    cmd = s.get("command")
    parts = cmd if isinstance(cmd, list) else [cmd or "", *(s.get("args") or [])]
    # quoted as a shell would read it, control characters shown escaped: the person sees exactly what runs
    return mcplist.CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", shlex.join(str(p) for p in parts if p))


SIGNIN_WORDS = {
    "signed-in": "signed in",
    "again": "sign in again",
    "other-address": "signed in for another address; sign in again",
}


def _signin(root: Path, e: dict) -> str | None:
    from orch import mcpsignin

    try:
        return mcpsignin.state(root, e["name"], e["source"], e["server"])
    except Exception:  # noqa: BLE001 - the list never fails on a sign-in record
        return None


def _line(e: dict, raw: dict | None) -> str:
    head = f"{e['name']}  ({'admin' if e['source'] == 'admin' else 'workspace'}): {STATE_WORDS[e['state']]}"
    if e.get("signin"):
        head += f", {SIGNIN_WORDS[e['signin']]}"
    tail = f" - {e['why']}" if e["why"] else ""
    where = _where(e["server"] or raw)
    ver = f"  [version {mcplist.short(e['version'])}]" if e["state"] == "needs-ok" else ""
    off = _blocked_text(e.get("blocked_tools"))
    return f"{head}{tail}" + (f"\n    {where}{ver}" if where else "") + (f"\n    {off}" if off else "")


def _blocked_text(names: list[str] | None) -> str:
    return f"Blocked tools: {', '.join(names)}" if names else ""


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
        raw = mcplist.workspace_servers(root)
        text = "\n".join(_line(e, raw.get(e["name"]) if e["source"] == "workspace" else None) for e in found)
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
        got = mcplist.add(
            root,
            args.name,
            command=cmd or None,
            url=args.url,
            label=args.label,
            block=block or ([] if args.block_none else None),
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
        off = _blocked_text(got["blocked_tools"])
        _out(args, {**got, "ok": approved}, text + (f"\n{off}" if off else ""))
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
        off = _blocked_text(mcplist.blocked(got["server"]))
        text += f"\n{off}" if off else ""
        _out(args, {"name": got["name"], "version": got["version"]}, text)
        return True
    return False


RESULT_WORDS = {"ok": "ok", "error": "error", "refused": "refused (blocked)", "no-answer": "no answer"}


def _log(args, root: Path) -> None:
    from orch import mcpdoor, net, tickets

    tid = tickets.resolve(root, args.ticket) if args.ticket else None
    rows = mcpdoor.read_calls(root, ticket=tid, server=args.server, last=args.last)
    lines = [
        f"{net.when(r.get('at'))}  {r.get('ticket')}  {r.get('server')} {r.get('tool')}: "
        f"{RESULT_WORDS.get(r.get('result'), 'unknown')}, {r.get('ms')} ms"
        for r in rows
    ]
    _out(
        args,
        {"calls": rows},
        "\n".join(mcplist.CONTROL.sub("?", x) for x in lines)
        or "No helper used an MCP server's tool here in the last 30 days.",
    )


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
            f"Open this address in a browser and allow orch:\n  {got['url']}\n"
            f"The browser then shows an address that does not load. Copy it and paste it here:\n"
            f"  orch mcp signin {name} --finish",
        )
        return
    t = mcpsignin.target(root, name)
    print(f"Sign in to {name} at {_where(t['server'])}", file=sys.stderr)
    got = mcpoauth.start(root, name, port=None, client_key=args.client, bind=True)
    sock = got.pop("sock")
    try:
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
