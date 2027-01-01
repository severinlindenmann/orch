"""`orch run ...` (hidden from help until the whole set is built) and the after-command hook."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import threading
from pathlib import Path

from orch import (
    adapters,
    cli_screen,
    history,
    linekept,
    net,
    nextstep,
    ownpasses,
    people,
    runs,
    runs_live,
    runwatch,
    services,
    session_history,
    startnote,
    stopstep,
    tend,
    term,
    ticketindex,
    tickets,
    toread,
)
from orch.errors import Refused

RUN_ID = re.compile(r"r_[a-z0-9_]{6,32}")
# No idle cleanup before these: a hook must stay quiet, and the reads answer what is saved. The cleanup looks
# at every run and starts tickets waiting in line (seconds on a busy computer); the dashboard reads `run
# history` per ticket through its three read workers, so a slow one held up every page (r-1127-0535-ws).
NO_CLEANUP = ("event", "history", "session", "jobs", "allowed-list", "here-window", "own-passes", "to-read")
SUBCOMMANDS = (
    "claim",
    "release",
    "status",
    "session",
    "history",
    "argv",
    "start",
    "send",
    "continue",
    "local",
    "local-stop",
    "here",
    "here-window",
    "here-stop",
    "jobs",
    "once",
    "allowed",
    "allow",
    "allow-remove",
    "allowed-list",
    "take-back",
    "attach",
    "stop",
    "interrupt",
    "event",
    "done",
    "input",
    "list",
    "screen",
    "tend",
    "own-passes",
    "to-read",
    *cli_screen.SUBCOMMANDS,
)

HELP = {  # the subcommands a person uses; the rest are for tools and hooks and stay out of help
    "start": "start your helper on a ticket",
    "status": "what the run on a ticket is doing",
    "list": "every run at once",
    "attach": "open the live session of a ticket",
    "screen": "the last lines of a live session (read-only)",
    "send": "send the helper a message",
    "continue": "send a stopped helper a message: it goes on with the earlier conversation",
    "take-back": "take back a message that still waits",
    "allowed": "run a command the person allowed without asking (orch run allowed <ticket> -- <command>)",
    "allowed-list": "the commands helpers may run without asking here",
    "interrupt": "stop what the helper is doing now; the session stays",
    "stop": "stop the run on a ticket",
    "done": "your piece of work is finished; also frees a ticket you claimed yourself (orch run claim)",
    "history": "the earlier sessions of a ticket",
    "tend": "look after every run in one pass",
}


def add_parsers(sub, common) -> None:
    r = sub.add_parser("run", help="start your helper on a ticket, watch it, stop it").add_subparsers(
        dest="sub", metavar="<command>"
    )
    cli_screen.add_run_parsers(r, common)
    for name in SUBCOMMANDS:
        if name in cli_screen.SUBCOMMANDS:
            continue
        x = r.add_parser(name, parents=[common], help=HELP.get(name, argparse.SUPPRESS))
        if name == "list":
            continue  # every run; no ticket
        if name == "allowed-list":  # this workspace's list; no ticket
            continue
        if name == "allow-remove":  # an entry of the list, by its id; no ticket
            x.add_argument("entry", help="the entry's id (orch run allowed-list --json shows it)")
            continue
        if name == "own-passes":  # the background service's question, once a minute; no ticket (ORCH-5761)
            x.add_argument("--from", dest="source", default="", help="who asks")
            x.add_argument("--repeat", action="append", choices=ownpasses.PASSES, default=[])
            x.add_argument("--run", dest="own_pass", choices=ownpasses.PASSES)
            continue
        if name == "to-read":  # the background service: what a helper still has to read (ORCH-6255)
            toread.add_arguments(x)
            continue
        if name == "tend":  # every live run; no ticket
            x.add_argument("--dry-run", action="store_true", help="only say what it would do")
            x.add_argument(
                "--wakes",
                action="store_true",
                help="only start tickets whose wait on another ticket or a pull request is over, and the "
                "ones in line while a place is free",
            )
            continue
        x.add_argument(
            "ticket",
            nargs="?"
            if name in ("event", "done", "input")
            else "+"
            if name in ("status", "screen")
            else None,
        )
        if name in ("claim", "argv"):
            x.add_argument("--mode", choices=("oneshot", "live"), default="oneshot")
        if name == "start":
            x.add_argument("--mode", choices=("oneshot", "live"), help="default: live in tmux when possible")
        if name == "send":
            x.add_argument(
                "text",
                nargs="?",
                help="new information for a running or idle helper (the one way to reach it)",
            )
            x.add_argument("--file", help="read the text from this file")
            x.add_argument("--kind", choices=runs.PENDING_KINDS, default="message")
        if name == "continue":
            x.add_argument("text", help="what the helper should do next")
            x.add_argument(
                "--id", dest="client_id", required=True, help="the message's own id (a retry is safe)"
            )
            x.add_argument(
                "--background",
                action="store_true",
                help="answer once the message is queued; the helper starts right after (the dashboard)",
            )
        if name == "local":
            x.add_argument(
                "command", nargs="?", help="one line; runs in the workspace folder (the dashboard only)"
            )
        if name == "local-stop":
            x.add_argument("job", help="the command's id (orch run jobs shows it)")
        if name == "here":  # ORCH-4307: Run here in the chat (the dashboard only)
            x.add_argument("command", nargs="?", help="one line from a helper's chat message")
        if name in ("here-window", "here-stop"):  # the window Run here opened; its Stop (the dashboard only)
            x.add_argument("job", help="the command's id")
        if name == "once":  # ORCH-3274: Run once on a run card (the dashboard only)
            x.add_argument("question", help="the run card's question id")
            x.add_argument("--digest", required=True, help="the card's digest as it was shown")
            x.add_argument("--confirmed", action="store_true", help="the person confirmed the exact command")
            x.add_argument("--via", default="cli", help="where the click came from")
        if name == "allow":  # ORCH-3274: Allow without asking next time (the dashboard only)
            x.add_argument("job", help="the Run once command's id (orch run jobs shows it)")
            x.add_argument("--shown", help="the command as the person saw it in the confirm")
        if name == "allowed":
            x.add_argument("argv", nargs="*", help="-- then the command, word for word")
        if name == "take-back":
            x.add_argument("item", help="the id of the waiting message (orch run status shows it)")
        if name == "attach":
            x.add_argument("--watch", action="store_true", help="only watch, do not type")
        if name == "event":
            x.add_argument("--kind", required=True, choices=runs_live.KINDS)
            x.add_argument("--run", help="the run (the tool's hook passes it)")
            x.add_argument("--session-id", help="the tool's session id")
        if name == "history":
            x.add_argument("--session", help="show this earlier session (default: list the earlier sessions)")
            x.add_argument(
                "--continue", dest="resume", action="store_true", help="the next run continues --session"
            )
        if name in ("claim", "session", "argv", "start"):
            x.add_argument("--agent", help="which AI tool (default: the one chosen for this folder)")
        if name == "claim":
            x.add_argument("--session", help="the helper's session id, if known")
            x.add_argument("--pid", type=int, help="process of the helper")
            x.add_argument("--take-over", action="store_true")
            x.add_argument("--text", help="what to queue when the ticket is busy")
        if name == "release":
            x.add_argument("--run", help="only if this run holds the claim")
        if name in ("start", "argv"):
            x.add_argument("--fresh", action="store_true", help="do not continue the earlier conversation")
            x.add_argument(
                "--allow", action="append", default=[], metavar="TOOL", help="allow a tool for this run"
            )
        if name == "start":
            x.add_argument("--take-over", action="store_true", help="take over a claim nobody has written to")
            x.add_argument(
                "--session",
                dest="reopen",
                metavar="ID",
                help="continue this earlier session of the ticket (a person only; see orch run history)",
            )
            x.add_argument(
                "--text", help="the first brief of this start; a helper already at work gets orch run send"
            )
            x.add_argument(
                "--priority",
                choices=runs_live.PRIORITIES,
                default=None,
                help="when every slot is taken: where it waits in line (default normal)",
            )
            x.add_argument(
                "--prepare",
                action="store_true",
                help="only prepare the ticket (title, description, done-when, estimate, steps), no work: it "
                "stays in Backlog, marked Prepared, and a later start continues that conversation",
            )
            x.add_argument(
                "--wait-signin",
                action="store_true",
                help="when the helper is signed out, start nothing: the ticket waits for the sign-in",
            )
            x.add_argument(
                "--credit-keyname",
                metavar="NAME",
                help="run on an API key: the NAME of a key in this workspace's key store (never the key)",
            )
            x.add_argument(
                "--credit-account", metavar="LABEL", help="with --credit-keyname: the credit's name"
            )
            x.add_argument(
                "--credit-why", metavar="TEXT", help="with --credit-keyname: why it runs there, one line"
            )
        if name == "screen":
            x.add_argument(
                "--lines",
                type=int,
                default=runwatch.SCREEN_LINES,
                help="how many of the last lines (at most 500)",
            )
        if name == "argv":
            x.add_argument("--prompt-file", help="use this text as the prompt instead of the ticket summary")
    w = r.add_parser("_wrap", help=argparse.SUPPRESS)
    w.add_argument("rest", nargs=argparse.REMAINDER)
    w = r.add_parser("_resume", parents=[common], help=argparse.SUPPRESS)  # runs_live.resume_soon
    w.add_argument("ticket")
    w.add_argument("question")


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def _here_window(args, root: Path, tid: str) -> None:
    """`orch run here-window TICKET JOB` (ORCH-4307), only in the window a chat's Run here opened: shows the
    command, waits for Enter, runs it here and tells the chat and the helper how it ended."""
    import select

    from orch import chatrun, runcard

    nonce = os.environ.pop(runcard.CARDRUN_ENV, None)  # the command it runs never sees it

    def wait() -> None:  # the window stays until Enter (or 2 minutes), so the person reads how it went
        print("\nPress Enter to close this window.", flush=True)
        with contextlib.suppress(OSError, ValueError):
            select.select([sys.stdin], [], [], 120)

    args._exit = chatrun.window(root, tid, args.job, nonce, say=lambda s: print(s, flush=True), wait=wait)


def _allowed(args, root: Path, tid: str, by: str) -> None:
    """`orch run allowed <ticket> -- <argv...>` (ORCH-3274): starts the allowed command as a job the chat
    shows, prints its output (secret-looking lines hidden) when it ends and exits with its exit code (1 when
    it was stopped or failed)."""
    import time

    from orch import localrun, runonce

    argv = list(args.argv or [])
    if argv[:1] == ["--"]:
        argv = argv[1:]
    doc = runonce.start_allowed(root, tid, by, argv)
    d = localrun.jobs_dir(root, tid) / doc["id"]
    if not args.json:
        on = str(doc.get("allowed_on") or "")[:10]
        print(f"Runs without asking (you allowed it on {on}): {doc['command']}")
    while localrun._settle(root, d, localrun._read(d)).get("state") == "running":  # noqa: SLF001
        time.sleep(0.3)  # the person sees it live in the chat; the helper gets the kept, masked output
    res = localrun.show(root, tid, doc["id"], 2000)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print("\n".join(res["lines"]))
        print(f"[{res['state']}{' · exit ' + str(res['exit']) if res.get('exit') is not None else ''}]")
    code = res.get("exit")
    if code != 0:  # the helper sees the command's own exit code (1 when it was stopped or did not finish)
        sys.exit(code if isinstance(code, int) and 0 < code < 256 else 1)


def _wrap_cmd(root: Path, rest: list[str]) -> None:
    # ORCH-3615: inside a tmux server an older orch started in macOS's background band (priority 4) the helper
    # would run there too, and so would all it starts. Exec this same command as an app first (same pid, same
    # pane), before the env file below is read and removed. A no-op anywhere else.
    from orch import normalprio

    normalprio.lift_self()
    normalprio.step_back(root)  # ORCH-6863: helpers_priority = low; the agent and all it starts inherit it
    if "--" not in rest:
        raise Refused("orch run _wrap is internal.")
    i = rest.index("--")
    p = argparse.ArgumentParser(prog="orch run _wrap")
    p.add_argument("run")
    p.add_argument("--ticket", required=True)
    p.add_argument("--agent", required=True)
    p.add_argument("--fresh", action="store_true")
    p.add_argument("--live", action="store_true")
    p.add_argument("--env-file")
    p.add_argument("--resumed", action="store_true")
    p.add_argument("--allow", action="append", default=[])
    p.add_argument("--stdin-file")
    p.add_argument("--new-session")
    p.add_argument("--items", default="")
    a = p.parse_args(rest[:i])
    if not RUN_ID.fullmatch(a.run):
        raise Refused("orch run _wrap is internal.")  # before any path is built from it
    stdin, env = None, None
    if a.env_file:  # secrets: read and remove first, so no refusal below can leave the file behind
        f = Path(a.env_file)
        want = runs.run_dir(root).resolve() / f"env-{a.run}.json"
        if f.resolve().parent == want.parent and f.name == want.name:
            try:
                env = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                env = None
            finally:
                f.unlink(missing_ok=True)
    rec = runs.read(root, a.ticket)
    if not rec or rec["run"] != a.run or (a.env_file and (not a.live or env is None)):
        raise Refused("orch run _wrap is internal.")
    if a.stdin_file:
        f = Path(a.stdin_file)
        if f.resolve() != (runs.run_dir(root) / f"prompt-{a.run}.txt").resolve():
            raise Refused("orch run _wrap is internal.")  # never read or delete any other file
        stdin = f.read_text(encoding="utf-8")
        f.unlink(missing_ok=True)
    if isinstance(env, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        # from here on this process, and the agent, run in the starter's environment, except what belongs to
        # the pane's own terminal (the starter may have no terminal at all)
        pane = {k: os.environ[k] for k in ("TERM", "COLORTERM", "TMUX", "TMUX_PANE") if k in os.environ}
        os.environ.clear()
        os.environ.update({k: v for k, v in env.items() if k not in pane})
        os.environ.update(pane)
    if a.live:
        sys.exit(runs.wrap_live(root, a.run, a.ticket, a.agent, rest[i + 1 :], a.new_session))
    code = runs.wrap(
        root,
        a.run,
        a.ticket,
        a.agent,
        rest[i + 1 :],
        fresh=a.fresh,
        resumed=a.resumed,
        allow=a.allow,
        stdin=stdin,
        new_session=a.new_session,
        item_ids=[x for x in a.items.split(",") if x],
    )
    sys.exit(code)


def _chosen_or_generic(root: Path) -> str:
    try:
        return adapters.chosen(root)
    except Refused:
        return "generic"  # a hand-started agent we know nothing about


def _name(root: Path, tid: str) -> str:
    """How a person calls the ticket in a message: its key (DM1-12) when it has one, else the id."""
    try:
        return str(tickets.load(root, tid).get("key") or tid)
    except Exception:
        return tid


def _holder_line(rec: dict, tid: str, root: Path | None = None) -> str:
    who = adapters.load(rec["agent"])["label"] if rec["agent"] in adapters.builtin_names() else rec["agent"]
    since = net.when(rec.get("started_at"))  # local time, like every other time a person reads
    return f"{_name(root, tid) if root else tid} is being worked on by {rec['by']} ({who}) since {since}."


def _waiting_input(root: Path, tid: str) -> list[dict]:
    """The messages a person wrote that the agent has not read yet (what `run take-back` can remove)."""
    return [
        {"id": i["id"], "text": i["text"][:2000], "at": i.get("at")}
        for i in startnote.as_noted(root, tid, runs.undelivered(root, tid), unread=True)
        if runs._human_author(i.get("by", ""), i.get("via"), i.get("kind"), i.get("phone"))
        and i.get("kind") == "message"
        and i.get("via") not in ("start", "slots")
    ][-20:]


def _sent_input(root: Path, tid: str) -> list[dict]:
    """The person's own messages to the helper, read or not (the newest 20): the chat shows them on reload."""
    return [
        {
            "id": i["id"],
            "text": i["text"][:2000],
            "at": i.get("at"),
            "by": i.get("by"),
            "read": bool(i.get("delivered_at")),
        }
        for i in runs.human_sent(root, tid)
    ][-20:]


def _status(args, root: Path) -> None:
    ids = args.ticket if isinstance(args.ticket, list) else [args.ticket]
    if len(ids) == 1:  # the one-ticket answer is unchanged
        data, text = status_of(root, ids[0])
        _out(args, data, text)
        return
    # Several tickets in one process (the dashboard asks for all runs at once): the same answer per ticket,
    # one ticket that cannot be read does not spoil the others.
    out: dict[str, dict] = {}
    lines = []
    for tid in dict.fromkeys(ids):
        try:
            out[tid], text = status_of(root, tid)
        except Refused as e:
            out[tid], text = {"ticket": tid, "error": str(e)}, str(e)
        lines.append(text)
    _out(args, {"runs": out}, "\n".join(lines))  # orch.reads.run_status: the same answer, in-process


def _background_runs(root: Path) -> bool:
    """True when a background add-on of this workspace runs now (it may look after the line and waiting
    input). Never raises: unknown reads as no."""
    try:
        here = str(root.resolve())
        return any(e.get("workspace") == here for e in services.running())
    except Exception:  # noqa: BLE001
        return False


def _line(root: Path) -> list[str]:
    return [t for t, _ in runs_live.waiting_line(root)]


def _line_place(root: Path, tid: str, line: list[str]) -> dict:
    """Where a start stands in the line for a free helper place, why it waits, and whether something here
    starts it by itself: {at, of, why, watched}."""
    hold = runs_live.line_why(root, tid)
    return {
        "at": line.index(tid) + 1,
        "of": len(line),
        "why": hold.why if hold else "a place is free now",
        "watched": _background_runs(root),
    }


def _line_text(n: str, place: dict) -> str:
    at = f"number {place['at']} of {place['of']}"
    text = f"{n} waits in line for a free helper place ({at}): {place['why']}. "
    if place["watched"]:
        text += "It starts by itself when a place is free. "
    else:
        text += f"It starts when another helper finishes, or when you start the line: {LINE_START}. "
    return text + f"Take it out of the line: orch run stop {n}"


LINE_START = "orch run tend"


def _in_line(root: Path, tid: str, queued: list[dict]) -> dict | None:
    """The place of the ticket's queued start in the line (_line_place), or None when it stands in no line."""
    slots = any(i.get("via") == "slots" for i in queued)
    # inside ticketindex.reuse() (a dashboard state build) once for all that wait in it (ORCH-5790)
    line = ticketindex.once("line", root, lambda: _line(root)) if slots else []
    return _line_place(root, tid, line) if tid in line else None


def line_words(root: Path, t: dict) -> str | None:
    """`orch ticket show` of a ticket whose start waits in line: the words of `orch run status` (ORCH-5430: a
    person's start of a ticket that waits on another one showed only that wait)."""
    with contextlib.suppress(Exception):  # an unreadable line never hides the ticket
        if place := _in_line(root, t["id"], runs.undelivered(root, t["id"])):
            return _line_text(t.get("key") or t["id"], place)
    return None


def status_of(root: Path, tid: str) -> tuple[dict, str]:
    n = tickets.load(root, tid).get("key") or tid  # how a person names it in the commands below
    with contextlib.suppress(Exception):  # ORCH-6766: before it says that no helper works here
        from orch import sandbox_procs

        sandbox_procs.sweep(seconds=1.0)
    runs.settle_orphan(root, tid)  # Working with no agent for a while: Ready (status matches reality)
    runs.check_start_timeout(root, tid)  # a start that never got an agent says why
    rec = runs.read(root, tid)
    queued = [i for i in runs.undelivered(root, tid) if not toread.points(i)]
    waiting = len(queued)
    if not rec:
        # human_pending_ids: input a person wrote that waits for a run (the automation host starts one for it,
        # once per id). An agent's queued input is never in it.
        human = [i["id"] for i in runs.human_waiting(root, tid)]
        data = {"ticket": tid, "running": False, "pending": waiting, "human_pending_ids": human}
        data.update(runwatch.describe(root, tid, rec))
        data["waiting_input"] = _waiting_input(root, tid)
        data["sent_input"] = _sent_input(root, tid)
        data["stop_held_ids"] = runs_live.stop_held(root, tid, human)  # a person stopped: no restart for them
        # ORCH-3671: only a ticket with a queued start that waits for a slot can be in the line, so only then
        # is the whole line read (every pending file of the workspace). The dashboard asks this for 30 tickets
        # on every state build; the line read for each of them was 94% of that (1.6 s at 2,800 pending files)
        # and kept an idle dashboard near one full processor on a busy workspace.
        if place := _in_line(root, tid, queued):  # ORCH-2296: say why its start waits, and who starts it
            data["line"] = place
            text = _line_text(n, place)
        elif waiting and _background_runs(root):  # something here may pick it up: never "nothing will"
            text = (
                f"{waiting} message{'s' if waiting != 1 else ''} waiting for the helper; no helper is "
                f"working on it now. Start one: orch run start {n}"
            )
        elif waiting:  # input is really queued for a run
            text = (
                "Queued. Nothing will start it: no background add-on is running here. "
                f"Start it: orch run start {n}"
            )
        else:
            text = f"No run is active for this ticket. Start one: orch run start {n}"
        return data, text
    st = runs.snapshot(root, rec=rec).state
    data = {"ticket": tid, "running": st == "alive", "state": st, "pending": waiting, "claim": rec}
    watch = runwatch.describe(root, tid, rec)  # waiting on / idle since: the stuck signal a monitor reads
    data.update(watch)
    data["waiting_input"] = _waiting_input(root, tid)
    data["sent_input"] = _sent_input(root, tid)
    if st == "alive" and rec.get("mode") == "live" and runs_live.hold_text(rec):
        data["hold"] = runs_live.hold_text(rec)  # why orch waits; gone when the hold clears
    if st == "dead":
        text = (
            f"The earlier run on {_name(root, tid)} ended without finishing. "
            f"Start it again: orch run start {n}"
        )
    elif st == "maybe-stale":
        text = (
            f"{_holder_line(rec, tid, root)} Nobody has written to the ticket for a while, "
            "so it may be blocked. "
            f"Take it over: orch run start {n} --take-over"
        )
    else:
        text = _holder_line(rec, tid, root) + (
            f" {waiting} message{'s' if waiting != 1 else ''} waiting to go in." if waiting else ""
        )
        if rec.get("mode") == "live":
            text += " " + runs_live.line(rec, root)
        if extra := runwatch.line(watch):
            text += "\n" + extra
    return data, text


HOOK_INPUT_SECONDS = 2.0  # a tool writes its hook input at once and closes the pipe; nobody else gets more


def _read_bounded(stream, limit: int = 65536, seconds: float | None = None) -> str:
    """Up to `limit` bytes of stdin, waiting at most `seconds` for its end. A caller that leaves stdin open
    (a script that never closes it, an inherited pipe) must never block a hook: whatever came in time counts,
    an unfinished read is given up (the process may exit while it waits)."""
    try:
        fd = stream.fileno()
    except (AttributeError, OSError, ValueError):  # not a real file (tests): a plain read
        return stream.read(limit)
    buf: list[bytes] = []
    done = threading.Event()

    def pump() -> None:
        n = 0
        try:
            while n < limit:
                b = os.read(fd, limit - n)  # the raw fd: an abandoned read holds no lock of sys.stdin
                if not b:
                    break
                buf.append(b)
                n += len(b)
        except OSError:
            pass
        finally:
            done.set()

    threading.Thread(target=pump, daemon=True, name="orch-hook-input").start()
    if not done.wait(HOOK_INPUT_SECONDS if seconds is None else seconds):
        return ""  # never finished: a partial JSON document is no input
    return b"".join(buf).decode("utf-8", "replace")


def _hook_input(args) -> dict:
    """The tool's hook input (JSON on stdin), or {}. Never waits more than HOOK_INPUT_SECONDS."""
    hooked = args.kind in ("session", "attention", "working")  # working: the prompt (ORCH-2509)
    if not hooked or sys.stdin is None or term.is_terminal(sys.stdin):
        return {}
    try:
        data = json.loads(_read_bounded(sys.stdin) or "{}")
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _session_id(args, data: dict) -> str | None:
    if args.kind != "session":
        return None
    if args.session_id:
        return args.session_id
    sid = data.get("session_id")
    return sid if isinstance(sid, str) else None


def _done(args, root: Path, tid: str | None) -> None:
    """A generic agent says it finished a piece of work (idle). A claim made by hand ends here (ORCH-5103):
    no process of orch's stands behind it, so nothing else would free the ticket."""
    run = os.environ.get("ORCH_RUN")
    if not tid:
        raise Refused("Say which ticket: orch run done <ticket>")
    rec, n = runs.read(root, tid), _name(root, tid)
    if runs.is_hand(rec):
        if not runs.own_hand_claim(rec, run):
            raise Refused(
                f"{_holder_line(rec, tid, root)} Only that session ends its claim. "
                f"If it is finished, free the ticket: orch run release {n}"
            )
        res = runs.release(root, tid, rec["run"])
        # still Working: To do again now, as run status would make it two minutes later
        runs.settle(root, tid, rec["by"], say=False, ignore_input=True)
        waits = " New input waits for whoever goes on with it." if res["pending"] else ""
        _out(args, {"sent": 0, "released": res["released"]}, f"Your claim on {n} is over; it is free.{waits}")
        return
    if not rec and not run:
        _out(args, {"sent": 0, "released": False}, f"Nobody holds {n}: there is no claim to end.")
        return
    n = runs_live.event(root, "idle", run, tid, None)
    _out(
        args,
        {"sent": n},
        "Noted." + (f" {n} message{'s' if n != 1 else ''} from you waiting: sent." if n else ""),
    )


def _send(args, root: Path, tid: str, by: str) -> None:
    if not (tickets.agent_tool() or by.startswith("agent:")):
        by = tickets.acting_by(args)
    if args.file:
        p = Path(args.file)
        if p.stat().st_size > 64_000:
            raise Refused("That file is too long to send (8000 characters at most).")
        text = p.read_text(encoding="utf-8")
    else:
        text = args.text
    if not text:
        raise Refused('Say what to send: orch run send <ticket> "text"  (or --file <path>)')
    res = runs_live.send(root, tid, by, text, args.kind)
    _out(args, res, runs_live.send_text(res, tid))


def _unsend(args, root: Path, tid: str, by: str) -> None:
    """Take back one message the agent has not read yet; the answer carries its text for the message box."""
    if tickets.agent_tool() or by.startswith("agent:") or os.environ.get("ORCH_RUN"):
        raise Refused("Only a person can take back a message.")
    tickets.load(root, tid)
    item = runs.unsend_input(root, tid, args.item)
    _out(
        args,
        {"ticket": tid, "id": item["id"], "text": item["text"]},
        f"Took the message back. The helper will not see it. Send it again when it is right: "
        f'orch run send {tid} "<text>"',
    )


def _history(args, root: Path, tid: str) -> None:
    t = tickets.load(root, tid)
    if not args.session:
        rows = session_history.sessions(t, root=root)
        lines = [
            f"{r['last_used'] or '?'}  {r['agent']}  {r['id']}  "
            f"{r['title'] or ('(empty)' if r['readable'] else '(history not on this computer)')}"
            for r in rows
        ]
        _out(args, {"sessions": rows}, "\n".join(lines) or "No earlier chat sessions on this ticket.")
        return
    rec = next((r for r in session_history.sessions(t, root=root) if r["id"] == args.session), None)
    if rec is None:
        raise Refused("That session does not belong to this ticket. List them: orch run history <ticket>")
    if args.resume:
        session_history.reopen(root, tid, args.session, tickets.acting_by(args))
        _out(args, {"continued": args.session}, "The next run continues that conversation.")
        return
    h = session_history.read(rec["agent"], args.session, root=root)
    if not h["found"]:
        raise Refused("The history of that session is not on this computer.")
    text = "\n\n".join(f"{'You' if x['role'] == 'user' else 'Helper'}: {x['text']}" for x in h["turns"])
    _out(args, {"agent": rec["agent"], "session": args.session, **h}, text or "That session has no messages.")


def dispatch(args, root: Path) -> bool:
    if args.cmd != "run":
        return False
    if cli_screen.dispatch(args, root):
        return True
    sub = args.sub
    if sub == "_wrap":
        _wrap_cmd(root, args.rest)
        return True
    if sub == "_resume":  # detached after a person's answer: start the agent that asked, if still due
        tid = tickets.resolve(root, args.ticket)
        q = next(
            (x for x in tickets.load(root, tid).get("questions") or [] if x.get("id") == args.question), None
        )
        if q is None or q.get("answer") is None:
            raise Refused("orch run _resume is internal.")
        runs_live.resume_after_answer(root, tid, q, args.by or tickets.current_actor())
        return True
    if sub is None:
        raise Refused(
            "Say what to do: orch run list, or "
            "orch run start|status|screen|send|attach|interrupt|stop <ticket>"
        )
    if sub == "allowed-list":  # read-only (ORCH-3274): the commands helpers may run without asking here
        from orch import runonce

        rows = runonce.listing(root)
        none = "No commands are allowed without asking."
        text = "\n".join(f"{r['id']}  {r['command']}" for r in rows) or none
        _out(args, {"allowed": rows}, text)
        return True
    if sub == "allow-remove":
        from orch import ownerpick, runonce

        who = tickets.acting_by(args)
        res = runonce.remove(root, args.entry, who, person=ownerpick.person_granted(root, who))
        _out(args, res, "Removed. Helpers ask again before they run it.")
        return True
    if sub == "list":  # read-only: no cleanup, no writes
        rows = runwatch.list_runs(root)
        line = tend.queue(
            root
        )  # tickets waiting for a free helper place (ORCH-1026: invisible during the move)
        _out(args, {"runs": rows, "line": line}, runwatch.list_text(rows, line))
        return True
    if sub == "own-passes":  # orch's own passes, while their switches are on (ORCH-5761)
        if args.own_pass:
            res = ownpasses.run(root, args.own_pass)
            _out(args, res, "The pass ran." if res["ran"] else "Nothing to do now.")
            return True
        res = ownpasses.ask(root, args.source, tuple(args.repeat))
        _out(args, res, "Started: " + ", ".join(res["started"]) if res["started"] else "Nothing is due.")
        return True
    if sub == "to-read":  # what a helper still has to read, for the pass that starts helpers (ORCH-6255)
        res = toread.command(root, args, sys.stdin)
        _out(args, res, toread.text(res))
        return True
    if sub == "tend":  # the helper watcher's pass (ORCH-78): end, remind, start fresh, start the line
        # the watcher first, so a session at the idle limit gets its history line (or its fresh start)
        # before the plain cleanup closes it silently (ORCH-149)
        if args.wakes:  # ORCH-4298: the background pass in every workspace (once a minute)
            res = tend.wakes(root, dry_run=args.dry_run)
            _out(args, res, tend.text(res, args.dry_run))
            return True
        res = tend.run(root, dry_run=args.dry_run)
        if not args.dry_run:
            with contextlib.suppress(Exception):
                runs_live.cleanup(root)
        _out(args, res, tend.text(res, args.dry_run))
        return True
    if sub == "screen":  # read-only: nothing is typed into the session
        if not args.ticket:
            raise Refused("Say which ticket: orch run screen <ticket>")
        ids = args.ticket if isinstance(args.ticket, list) else [args.ticket]
        if len(ids) == 1:  # the one-ticket answer is unchanged
            data = runwatch.screen(root, ids[0], args.lines)
            _out(args, data, "\n".join(data["lines"]))
            return True
        # several sessions in one tmux call (the dashboard's live sessions): only the lines, sessions that are
        # gone are left out; orch.reads answers the same in-process
        ids = [tickets.resolve(root, i) for i in ids]
        shots = runwatch.tails(root, ids, args.lines)
        text = "\n\n".join(f"{runs_live.ref(root, t)}:\n" + "\n".join(v["lines"]) for t, v in shots.items())
        _out(args, {"screens": shots}, text or "No live session among these tickets.")
        return True
    if sub not in NO_CLEANUP:  # everything else first closes sessions idle for an hour
        with contextlib.suppress(Exception):
            runs_live.cleanup(root)
    by = args.by or tickets.current_actor()
    if not 1 <= len(by) <= 64 or any(ord(c) < 32 for c in by):
        raise Refused("--by must be 1 to 64 characters, e.g. agent:helper.")
    tid = args.ticket or tickets.resolve(root, os.environ.get("ORCH_TICKET"))  # a key works there too
    if sub == "event":
        data = _hook_input(args)
        run_id = args.run or os.environ.get("ORCH_RUN")
        # ORCH-2509: orch's notice went in; a tool that reads its hook's output gets the input right here
        ctx = runs_live.notice_context(root, tid, run_id, data) if args.kind == "working" else None
        runs_live.event(root, args.kind, run_id, tid, _session_id(args, data), data)
        if ctx:
            print(ctx)  # the tool adds what its prompt-submit hook prints to the agent's context
    elif sub == "done":
        _done(args, root, tid)
    elif sub == "input":
        if not tid:
            raise Refused("Say which ticket: orch run input <ticket>")
        tickets.load(root, tid)
        run_env = os.environ.get("ORCH_RUN")
        # ORCH-3917: the same rule as the Review check (tickets.finish_status): a caller labelled agent: (an
        # unrecognised helper, --by agent:..., a caller with no terminal) is a helper, so its read counts;
        # otherwise it only looked and the move to Review stayed refused for good
        agent = bool(run_env or tickets.agent_tool() or by.startswith("agent:"))
        if (
            agent
            and os.environ.get("ORCH_TICKET")
            and tickets.resolve(root, os.environ["ORCH_TICKET"]) != tid
            and not runs.own_hand_claim(runs.read(root, tid), run_env)  # it claimed this one too (ORCH-5103)
        ):
            raise Refused(f"This run works on {os.environ['ORCH_TICKET']}, not on {tid}.")
        text, n = runs_live.read_input(root, tid, run_env, agent)
        _out(args, {"ticket": tid, "items": n, "text": text}, text or f"Nothing new on {_name(root, tid)}.")
    elif sub == "send":
        _send(args, root, tid, by)
    elif sub == "take-back":
        _unsend(args, root, tid, by)
    elif sub == "continue":
        from orch import runcontinue

        res = runcontinue.run(
            root, tickets.resolve(root, tid), tickets.acting_by(args), args.text, args.client_id,
            background=args.background,
        )  # fmt: skip
        _out(args, res, runcontinue.text_of(res))
    elif sub in ("local", "local-stop"):
        from orch import localrun, ownerpick

        who, tid = tickets.acting_by(args), tickets.resolve(root, tid)
        granted = ownerpick.person_granted(root, who)  # always used up, so no child inherits it
        if sub == "local":
            res = localrun.start(root, tid, who, args.command, person=granted)
            _out(args, res, f"Runs on this computer: {res['command']} (command {res['id']}).")
        else:
            res = localrun.stop(root, tid, who, args.job, person=granted)
            _out(args, res, "Stopped it." if res["stopped"] else "It is not running any more.")
    elif sub == "here":
        from orch import chatrun, ownerpick

        who, tid = tickets.acting_by(args), tickets.resolve(root, tid)
        granted = ownerpick.person_granted(root, who)  # always used up, so no child inherits it
        res = chatrun.open_window(root, tid, who, args.command, person=granted)
        _out(args, res, f"Typed into the terminal, waiting for your Enter there: {res['command']}")
    elif sub == "here-window":
        _here_window(args, root, tickets.resolve(root, tid))
    elif sub == "here-stop":
        from orch import chatrun, ownerpick

        who, tid = tickets.acting_by(args), tickets.resolve(root, tid)
        granted = ownerpick.person_granted(root, who)  # always used up, so no child inherits it
        res = chatrun.stop(root, tid, who, args.job, person=granted)
        _out(args, res, "Stopped it." if res["stopped"] else "It is not running any more.")
    elif sub in ("once", "allow"):
        from orch import ownerpick, runonce

        who, tid = tickets.acting_by(args), tickets.resolve(root, tid)
        granted = ownerpick.person_granted(root, who)  # always used up, so no child inherits it
        if sub == "once":
            res = runonce.once(root, tid, args.question, args.digest, by=who, person=granted, via=args.via,
                               confirmed=args.confirmed)  # fmt: skip
            _out(args, res, f"Runs once on this computer: {res['command']} (command {res['id']}).")
        else:
            res = runonce.add(root, tid, args.job, who, person=granted, shown=args.shown)
            _out(args, res, f"Allowed without asking: {res['command']}")
    elif sub == "allowed":
        _allowed(args, root, tickets.resolve(root, tid), by)
    elif sub == "jobs":  # read-only: the commands a person ran from the ticket's chat
        from orch import localrun

        rows = localrun.listing(root, tickets.resolve(root, tid))
        _out(
            args,
            {"jobs": rows},
            "\n".join(f"{r['id']}  {r['state']}  {r['command']}" for r in rows) or "No commands.",
        )
    elif sub == "attach":
        runs_live.attach(root, tid, args.watch)
    elif sub == "stop":
        ok = runs_live.stop(  # a person's stop (also --by focus) holds what waits; the automation's own never
            root, tid, hold=by != runs_live.AUTOMATION_BY
        )
        # ORCH-2295: nothing runs, but its start waits in line: the stop takes it out of the line
        left = not ok and runs_live.leave_line(root, tid)
        n = tickets.load(root, tid).get("key") or tid
        _out(
            args,
            {"stopped": ok, "left_line": left},
            f"Stopped {_name(root, tid)}. The work done so far is kept."
            if ok
            else f"{_name(root, tid)} no longer waits in line. Start it when you want: orch run start {n}"
            if left
            else f"Nothing is running on {_name(root, tid)}.",
        )
    elif sub == "interrupt":
        done = stopstep.stop(root, tid)
        if done is None:
            name = _name(root, tid)
            if name == tid:  # a raw id (the chat's own ticket, or one that is gone) says nothing to a person
                raise Refused("Nothing is running right now, so there is nothing to stop.")
            raise Refused(f"No live session on {name}, so there is no step to stop.")
        ended = done == "ended"
        _out(
            args,
            {"interrupted": True, "ended": ended},
            f"Stopped {_name(root, tid)}. The work done so far is kept; send it a message to go on."
            if ended
            else f"Stopped the current step of {_name(root, tid)}. "
            "The session stays; send it a message to go on.",
        )
    elif sub == "claim":
        name = args.agent or adapters.detect_env(os.environ) or _chosen_or_generic(root)
        if not args.pid:  # a job with a process of its own is its own session
            runs.one_ticket(root, tid)
        try:
            rec = runs.claim(
                root,
                tid,
                by,
                name,
                args.mode,
                pid=args.pid,
                take_over=args.take_over,
                busy_text=args.text,
                hand=not args.pid,  # no process of orch's: never judged as a failed start (ORCH-3658)
                claimant=None if args.pid else runs.claimant(),  # run tend frees it once gone (ORCH-4073)
            )
        except runs.Busy as e:
            e.extra["claimed"] = False
            raise
        if args.session:
            tickets.record_session(root, tid, name, args.session, runs.host())
        _out(args, {"claimed": True, "run": rec["run"]}, f"Claimed {_name(root, tid)} (run {rec['run']}).")
    elif sub == "release":
        run_id = args.run or os.environ.get("ORCH_RUN")
        rec = runs.read(root, tid)
        if rec and not run_id and isinstance(rec.get("pid"), int) and runs.snapshot(root, rec=rec).alive:
            raise Refused(
                f"A helper process is working on {tid}. Only that run can release it (--run {rec['run']})."
            )
        res = runs.release(root, tid, run_id)
        _out(args, res, "Released." if res["released"] else "Nothing to release.")
    elif sub == "status":
        _status(args, root)
    elif sub == "session":
        name = args.agent or adapters.chosen(root)
        sid = tickets.sessions_for(root, tid, tickets.load(root, tid), name, runs.host())
        _out(args, {"agent": name, "session": sid}, sid or "")
    elif sub == "history":  # read-only: the tool's own saved conversation, never changed
        _history(args, root, tid)
    elif sub == "argv":
        prompt = Path(args.prompt_file).read_text(encoding="utf-8") if args.prompt_file else None
        if args.mode != "oneshot":
            raise Refused("Only --mode oneshot is available here.")
        p = runs.plan(
            root,
            tid,
            fresh=args.fresh,
            mode=args.mode,
            allow=args.allow,
            prompt=prompt,
            agent=args.agent,
            tell=False,
        )
        p = {k: v for k, v in p.items() if k not in ("stdin", "item_ids")}
        _out(args, p, "\n".join(p["argv"]))
    elif sub == "start":
        agent = args.agent
        if args.prepare:
            if args.reopen or args.credit_keyname or args.take_over or args.allow or args.text:
                raise Refused("--prepare takes only --agent: it is always a fresh, one-step run.")
            if args.priority not in (None, "low") or args.mode not in (None, "oneshot"):
                raise Refused("--prepare always runs one step at a time, in the low-priority line.")
            r = runs.start(root, tid, by, agent=agent, prepare=True)
            if r.get("skipped") and r.get("signin"):  # the helper is signed out (ORCH-3774)
                _out(args, r, f"Not prepared now. {r['skipped']}; it is prepared after the sign-in.")
                return True
            if r.get("skipped"):  # a guard said no, without an AI call (ORCH-741)
                _out(args, r, f"Not prepared: {r['skipped']}. The ticket stays as it is; Start still works.")
                return True
            _out(
                args,
                r,
                f"Preparing the ticket ({r['agent']}); it stays in Backlog. Run {r['run']}. Log: {r['log']}",
            )
            return True
        from orch import health

        def waits(line: str) -> bool:
            """ORCH-4755: no run that can only fail; the ticket waits and starts after the sign-in. Nothing
            waits for a person who may not start work (ORCH-4926): their start is refused now."""
            if not people.start_allowed(root, tid, by)[0]:
                return False
            if not tickets.wait_for_signin(root, tid, line, "orch"):
                return False
            health.soon(root, force=True)  # the saved check may be old: a sign-in since then goes on at once
            r = {"ticket": tid, "started": False, "signin": True, "line": line}
            _out(args, r, f"Not started now. {line}; it starts after the sign-in.")
            return True

        if args.wait_signin:  # as an answer's start (ORCH-3774)
            signed_out = health.signed_out(root, agent)
            if signed_out and waits(signed_out["line"]):
                return True
        if args.reopen:
            if args.fresh:
                raise Refused("Pick one: --fresh starts without a conversation, --session continues one.")
            rec = session_history.reopen(root, tid, args.reopen, tickets.acting_by(args))
            if agent and agent != rec["agent"]:
                raise Refused(f"That session belongs to {rec['label']}; it can only be continued there.")
            agent = rec["agent"]
        try:
            r = runs.start(
                root,
                tid,
                by,
                fresh=args.fresh,
                take_over=args.take_over,
                allow=args.allow,
                mode=args.mode,
                text=args.text,
                agent=agent,
                priority=args.priority or "normal",
                credit=_credit(args),
                signin_first=True,
            )
        except Refused as e:
            # ORCH-5416: the start asked the login itself (nothing was saved yet, right after orch init)
            # and found the helper signed out: the same wait as above, not a refusal
            extra = getattr(e, "extra", None) or {}
            if extra.get("pending"):  # ORCH-7011: it said "starts by itself", so the line must keep it
                linekept.keep_asked(root, tid)
            line = extra.get("line") if extra.get("signin") else None
            if not (args.wait_signin and line and waits(line)):
                raise
            return True
        for note in r["notes"]:
            print(note, file=sys.stderr)
        if r.get("sandbox") and not args.json:  # in --json it is the "sandbox" field
            print(r["sandbox"], file=sys.stderr)
        _out(args, r, _started_line(r, runs_live.ref(root, tid)))
    return True


def _started_line(r: dict, name: str) -> str:
    """What `orch run start` says after a start: whole sentences, and where to see the helper."""
    how = "Continued the earlier conversation" if r["resumed"] else "Started fresh from the ticket"
    if r["mode"] == "live":
        return f"{how} ({r['agent']}), in a live session. Run {r['run']}. See it: orch run attach {name}"
    return f"{how} ({r['agent']}). Run {r['run']}. Log: {r['log']}"


def _credit(args) -> dict | None:
    """--credit-keyname/--credit-account/--credit-why as runs.start's credit (keystart.py checks it)."""
    name, account, why = args.credit_keyname, args.credit_account, args.credit_why
    if name is None:
        if account is not None or why is not None:
            raise Refused("--credit-account and --credit-why go with --credit-keyname (the key's name).")
        return None
    if args.reopen:
        raise Refused(
            "Pick one: --session continues a conversation as it was, --credit-keyname starts on a key."
        )
    return {"key": name, "account": account or "", "why": why or ""}
