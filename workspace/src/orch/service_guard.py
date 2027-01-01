"""Keep helper shells from disrupting a workspace's running helpers or remote sign-in."""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
from pathlib import Path

from orch import addons, home, pagelaunch, runs, runs_live, tickets
from orch.errors import Refused


def isolated(root: Path) -> bool:
    if pagelaunch.is_test_workspace(root):
        return True
    # A temporary HOME alone must never exempt a real workspace elsewhere.
    base = Path.home().resolve()
    temp = Path(tempfile.gettempdir()).resolve()
    return (
        base != temp
        and base.is_relative_to(temp)
        and root.resolve().is_relative_to(base)
        and os.environ.get("ORCH_HOME_STRICT", "") not in ("", "0")
        and bool(os.environ.get("ORCH_HOME"))
        and Path(os.environ["ORCH_HOME"]).resolve().is_relative_to(base)
        and not home._same(str(base), str(home.account_home()))
    )


def _helpers_run(root: Path) -> bool:
    return any(runs.snapshot(root, rec=rec).alive for rec in runs_live.records(root))


def _other_workspaces(root: Path) -> list[Path]:
    """The other workspaces orch knows on this computer (the ones `orch status` lists) and the one the
    command was typed in, when ORCH_ROOT sent it elsewhere."""
    try:
        known = addons._registered_workspaces(None)  # noqa: SLF001
    except Exception:  # noqa: BLE001 - an unreadable list never stops the check of this workspace
        known = set()
    cwd = Path.cwd().resolve()
    known.add(next((p for p in (cwd, *cwd.parents) if (p / ".orch").is_dir()), cwd))
    here = root.resolve()
    return [p for p in known if p != here and (p / ".orch").is_dir()]


def _helpers_run_elsewhere(root: Path) -> bool:
    for ws in _other_workspaces(root):
        with contextlib.suppress(Exception):  # a damaged workspace elsewhere never blocks this one
            if _helpers_run(ws):
                return True
    return False


def require_change(root: Path, by: str | None = None, computer: bool = False) -> None:
    """`computer`: the change reaches every workspace of this computer (update, add-on add and remove), so
    helpers at work in any of them count, not only the ones here (ORCH-5169)."""
    if not tickets.agent_tool() and not (by or "").startswith("agent:"):
        return
    if isolated(root):
        return
    if computer and _helpers_run_elsewhere(root):
        raise Refused(
            "A helper shell cannot change orch on this computer while helpers work in another workspace; "
            "use orch ask to ask the person to do it from their own terminal or a card."
        )
    if any(pagelaunch.remote_base(root, a) for a in addons.active(root)) or _helpers_run(root):
        raise Refused(
            "A helper shell cannot change services here while helpers or remote sign-in are active; "
            "use orch ask to ask the person to do it from their own terminal or a card."
        )


def _checks_own_stop(cmd: str) -> bool:
    """Manifest `checks_own_stop`: the add-on calls require_change itself when its stop stops a service."""
    return bool(addons.discover().get(cmd, {}).get("checks_own_stop"))


# built-in add-ons whose `stop` acts on a server, not on a local service: `orch publish stop <app>` stops an
# app on the publish server, and no helper or remote sign-in here is touched by it (ORCH-3356)
REMOTE_STOP = frozenset({"publish"})


# ORCH-5169: what a helper session of another workspace may not do here: start or claim work, use keys,
# change settings. Tickets stay open to it as before (recorded as an agent).
_ALL: frozenset = frozenset()
_READS = {  # every other subcommand is refused
    "run": frozenset({"status", "history", "list", "screen", "jobs", "allowed-list"}),
    "secret": frozenset({"list", "scan"}),
    "config": frozenset({"get", "changes", "propose", "ask-when", "proof-list"}),
    "addon": frozenset({"list", "outdated", "check"}),
    "mcp": frozenset({"list"}),
    "look": frozenset({"list", "show", "link-previews", "shared-pages"}),
    "manager": frozenset({"status"}),
    "session": frozenset({"list"}),
    # ORCH-5296: the settings and keys behind parsers with their own name for the subcommand
    "checks": frozenset({"list", "templates", "show"}),
    "tools": frozenset({"list", "notes"}),
    "people": frozenset({"list"}),
    "doctor": frozenset(),  # plain `orch doctor` reads; its subcommands clean up, schedule or stop things
    # ORCH-5338: `orch share on|off` writes the team's AGENTS.md and .gitattributes there, `orch private
    # move|allow` changes what the team repo tracks and which helper command may run
    "share": frozenset({"status"}),
    "private": frozenset({"status"}),
    # ORCH-5361: everything else there sends, shares or changes something with that workspace's own keys.
    # A write behind one of these names gets a name of its own in subcommand().
    "relay": frozenset({"whoami", "status", "view", "needs", "contacts", "always", "outbox"}),
    "publish": frozenset({"whoami", "check", "list", "view", "pins"}),
}
_REFUSED = {  # these subcommands are refused (_ALL: the whole command)
    # they claim a ticket or start a helper on one, or take either away again (ORCH-5296: the lead too)
    "space": frozenset({"hold", "run", "send", "release", "unrun", "lead start", "lead stop"}),
    "triage": frozenset({"--start"}),  # opens a ticket and starts a helper on it
    # forward sends items and files with that workspace's own keys (ORCH-6211); the rest sets the Gatekeeper
    # and the spaces there, a person's settings (ORCH-6223; `rules` alone only shows, see subcommand)
    # ORCH-6294: and what the person there finds in their Inbox, where it goes and what goes by itself.
    # `inbox drop` stays open on purpose: like a new ticket it only hands something in, and what a helper
    # drops, also straight onto a ticket, starts nobody (the kind "agent" in startrule); `inbox list` reads
    "inbox": frozenset(
        ("forward", "space", "through", "gatekeeper", "level", "rules --change")
        + ("put", "new", "delete", "restore", "back", "sort")
    ),
    # sort and points ask that workspace's own AI and put items on tickets; put and move are the same act as
    # `inbox put` by another name (ORCH-6294). reply speaks as the helper there, also on that person's phones;
    # keep and kept hold that workspace's keys; daily --post writes its card in Chat (ORCH-6317)
    "chat": frozenset({"sort", "points", "put", "move", "reply", "keep", "kept", "daily --post"}),
    "logins": _ALL,  # plain `orch logins` runs every check with the logins here; the rest changes them
    # not `pause`: the brake (R8.6) works from anywhere
    **dict.fromkeys(("resume", "update", "start", "stop", "restart", "uninstall"), _ALL),
}
OTHER_WORKSPACE = (
    "This helper session belongs to another workspace: here it can read, but not start or claim work, "
    "use keys or change settings. Run this in your own workspace, or use orch ask there to ask the person."
)


def _run_is_of(ws: Path, run: str, tid: str) -> bool:
    """The run is one of workspace `ws`: the live claim of that ticket, or a run the ticket has on record."""
    try:
        rec = runs.read(ws, tid)
        if rec and rec.get("run") == run:
            return True
        kept = tickets.load(ws, tid).get("runs")
    except Exception:  # noqa: BLE001 - no such ticket there, or it cannot be read
        return False
    return isinstance(kept, list) and any(isinstance(r, dict) and r.get("id") == run for r in kept)


def run_from_elsewhere(root: Path) -> bool:
    """The helper run this process is in (ORCH_RUN + ORCH_TICKET) belongs to another workspace of this
    computer, not to `root`. A run found nowhere (ended long ago, or made up) is not told apart from this
    workspace's own: the checks that need a live run here refuse it with their own words."""
    run, tid = os.environ.get("ORCH_RUN"), os.environ.get("ORCH_TICKET")
    if not run or not tid or not re.fullmatch(r"t_[a-z0-9]{6,16}", tid) or _run_is_of(root, run, tid):
        return False
    return any(_run_is_of(ws, run, tid) for ws in _other_workspaces(root))


def subcommand(args) -> str | None:
    """The subcommand of a parsed line, as the lists above name it. Every parser keeps it under a name of
    its own (sub, space_cmd, checks_action, ...): cli's parser puts that name on the line (sub_dest), so no
    list can miss a command because of its parser (ORCH-5296). Two commands hide what they do one step
    further: `space lead <start|stop|show>` and `triage --start` (with --no-run it only opens a ticket);
    `share` and `private` take their action as a plain word (ORCH-5338). `relay contacts`, `relay always` and
    `relay outbox` show by default and change or send with one more word or switch (ORCH-5361), and so does
    `inbox rules` (ORCH-6223) and `chat daily` (ORCH-6317)."""
    sub = getattr(args, getattr(args, "sub_dest", None) or "sub", None)
    if args.cmd in (
        "share",
        "private",
    ):  # ORCH-5338: no subparser, the action is a plain word (default status)
        return getattr(args, "state", None)
    if args.cmd == "relay":
        if (
            sub == "contacts"
            and args.csub not in (None, "list", "refused")
            and not (args.csub == "unsigned" and args.state == "status")
        ):
            return f"contacts {args.csub}"
        if sub == "always" and args.asub != "list":
            return f"always {args.asub}"
        if sub == "outbox" and args.resend:
            return "outbox --resend"
    if (
        args.cmd == "inbox"
        and sub == "rules"
        and (args.always or args.not_always or args.forget or args.address or args.forget_address)
    ):
        return "rules --change"  # ORCH-6223
    if args.cmd == "chat" and sub == "daily" and args.post:
        return "daily --post"
    if args.cmd == "space" and sub == "lead":
        return f"lead {args.lead_cmd}"
    if args.cmd == "triage" and getattr(args, "start", False) and not getattr(args, "no_run", False):
        return "--start"
    return sub


def work(root: Path) -> None:
    """The floor under every command: runs.claim and runs.start call it, so a claim or a helper start by a
    run of another workspace is refused whichever command asked for it (ORCH-5296)."""
    if visiting(root):
        raise Refused(OTHER_WORKSPACE)


def visiting(root: Path) -> bool:
    """This process is in a helper run of another workspace than `root`."""
    return bool(os.environ.get("ORCH_RUN")) and run_from_elsewhere(root)


def own_workspace(root: Path, cmd: str, sub: str | None = None) -> None:
    if not os.environ.get("ORCH_RUN"):
        return
    if cmd in _READS:
        refused = sub is not None and sub not in _READS[cmd]
    else:
        refused = cmd in _REFUSED and (_REFUSED[cmd] is _ALL or sub in _REFUSED[cmd])
        # an add-on's own service here (orch dashboard stop); a stop on a server is no change here
        refused = refused or (
            sub in ("start", "stop", "restart") and cmd not in REMOTE_STOP and cmd in addons.active(root)
        )
    if refused and run_from_elsewhere(root):
        raise Refused(OTHER_WORKSPACE)


def addon_lines(argv: list[str]) -> list[list[str]]:
    """What `orch <add-on> <argv>` can mean: the line from each word on that can be the add-on's subcommand.
    The core does not know an add-on's parser, so a word behind an option it does not know may be that
    option's value or the subcommand: both are returned and every check reads both. `--dir <folder>` is the
    one option every add-on takes in front (cli._addon_dir_root reads it too). Before, the checks saw only the
    first word: `orch <name> --dir . stop` passed as "--dir" (ORCH-5414). No word at all (`--help`): []."""
    out, i = [], 0
    while i < len(argv):
        a = argv[i]
        i += 1
        if a == "--" or not a.startswith("-") or a == "-":
            line = argv[i:] if a == "--" else argv[i - 1 :]
            return [*out, line] if line else out
        if a == "--dir":
            i += 1
        elif "=" not in a and i < len(argv) and not argv[i].startswith("-"):
            out.append(argv[i:])
            i += 1
    return out


def _reads(cmd: str) -> list[list[str]] | None:
    """Manifest `read_commands`: the add-on's commands that only show. None: the add-on names none."""
    rows = addons.discover().get(cmd, {}).get("read_commands")
    return None if rows is None else [r.split() for r in rows]


def addon(root: Path, cmd: str, argv: list[str]) -> list[list[str]]:
    """The checks of `orch <add-on> <argv>`, on every reading of the line (addon_lines, returned). An add-on
    that names its read commands is open to a helper run of another workspace for those only: its settings
    (a repeat that starts helpers) are in no list of the core, which never names an add-on (ORCH-5414)."""
    lines = addon_lines(argv)
    for line in lines or [[]]:
        command(root, cmd, line[0] if line else None)
    reads = _reads(cmd) if os.environ.get("ORCH_RUN") else None
    if reads is None:
        return lines
    # no word at all is the add-on's default command (it may serve): only its help counts as a read
    head = argv[: argv.index("--")] if "--" in argv else argv
    shows = (
        all(any(line[: len(r)] == r for r in reads) for line in lines)
        if lines
        else bool({"-h", "--help"} & set(head))
    )
    if not shows and run_from_elsewhere(root):
        raise Refused(OTHER_WORKSPACE)
    return lines


def command(root: Path, cmd: str, sub: str | None = None, by: str | None = None) -> None:
    own_workspace(root, cmd, sub)
    computer = cmd == "update" or (cmd == "addon" and sub in ("add", "remove"))
    if (
        cmd in ("start", "stop", "restart", "update", "uninstall")  # uninstall stops every helper (ORCH-5171)
        or (cmd == "addon" and sub in ("add", "remove"))
        # an add-on's own stop (orch dashboard stop), unless the add-on checks it itself or stops a remote app
        or (
            sub == "stop"
            and cmd not in REMOTE_STOP
            and cmd in addons.active(root)
            and not _checks_own_stop(cmd)
        )
    ):
        try:
            require_change(root, by, computer)
        except Refused as e:
            if cmd == "update" and "relay" in addons.active(root):
                # ORCH-3016: another workspace's update request goes to orch, which updates by itself
                raise Refused(
                    f"{e} When another workspace asked for this update: "
                    "orch relay update-request <message id> (orch updates by itself once it is allowed)."
                ) from None
            raise
