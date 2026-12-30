"""`orch automation`: run, start, stop, status, list, repeat, view. Exit 0 ok, 2 refused (plain words), like the core."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from orch.plainargs import PlainParser

from . import actions, orchcli, plain, scripts, service
from .cron import fmt, next_after, valid
from .listen import NOT_LISTENING
from .loop import Scheduler, group_of, scheduled, workspace_paused
from .runner import load_state
from .view import count, cron_human, tickets_words


class Refused(Exception):
    pass


SCRIPT_OR_AGENT = "A repeat runs either a script or a helper, and a script never gets its own sub-tickets."


def find_workspace(start: Path) -> Path | None:
    p = start.resolve()
    for d in (p, *p.parents):
        if (d / ".orch").is_dir():
            return d
    return None


def local_text(at: str | None) -> str | None:
    """A UTC time as the computer's local time with its zone: "Fri 07 Nov 09:00 CET"."""
    try:
        return datetime.fromisoformat(at).astimezone().strftime("%a %d %b %H:%M %Z") if at else None
    except (ValueError, AttributeError):
        return None


def list_line(x: dict) -> str:
    name = x["key"] or x["ticket"]
    if x["kind"] == "wake":
        return f"{name}  Wakes {x.get('local') or x['at']}  {x['title']}"
    nxt = "switched off" if x.get("off") else f"next {x.get('local') or x['at'] or 'unknown'}"
    if x["kind"] == "script":
        return f"{name}  script {x['script']}: {x['when']}, {nxt}  {x['title']}"
    if x.get(
        "group"
    ):  # the ticket's own plan of a group of scripts: say what it is, not a third repeat (ORCH-3530)
        return f"{name}  the group ({', '.join(x['group'])}): {x['when']}, {nxt}  {x['title']}"
    return f"{name}  {x['when']}, {nxt}  {x['title']}"


def describe(root: Path) -> list[dict]:
    """Next wake-ups and repeats, soonest first: the tickets the scheduler plans (a repeat survives Done)."""
    state = load_state(root)
    rows = []
    for t in orchcli.tickets(root):
        if not scheduled(t):
            continue
        w = t.get("waiting_on") or {}
        if w.get("kind") == "time" and w.get("until"):
            rows.append(
                {
                    "ticket": t["id"],
                    "key": t.get("key"),
                    "title": t["title"],
                    "kind": "wake",
                    "at": w["until"],
                    "local": local_text(w["until"]),
                }
            )
        s = (t.get("ext") or {}).get("automation") or {}
        if s.get("recurring") is True and s.get("cron"):
            # the zone the scheduler reads it in (loop.tz_of): its own, else the workspace's, else UTC
            tz = plain.zone(plain.repeat_zone(root, s))
            if s.get("paused") is True:  # switched off: listed, no next time
                rows.append(
                    {
                        "ticket": t["id"],
                        "key": t.get("key"),
                        "title": t["title"],
                        "kind": "repeat",
                        "cron": s["cron"],
                        "at": None,
                        "off": True,
                        "when": cron_human(s["cron"], tz),
                    }
                )
                continue
            for n, c in sorted(group_of(t).items()):  # each script of a group on its own plan
                nx = next_after(c, datetime.now(UTC), tz)
                gat = fmt(nx) if nx else None
                rows.append(
                    {
                        "ticket": t["id"],
                        "key": t.get("key"),
                        "title": t["title"],
                        "kind": "script",
                        "script": n,
                        "cron": c,
                        "at": gat,
                        "when": cron_human(c, tz),
                        "local": local_text(gat),
                    }
                )
            nxt = next_after(s["cron"], datetime.now(UTC), tz)
            at = fmt(nxt) if nxt else state.get(t["id"], {}).get("next_run")
            rows.append(
                {
                    "ticket": t["id"],
                    "key": t.get("key"),
                    "title": t["title"],
                    "kind": "repeat",
                    "cron": s["cron"],
                    "at": at,
                    "when": cron_human(s["cron"], tz),
                    "local": local_text(at),
                    **({"group": sorted(group_of(t))} if group_of(t) else {}),
                }
            )
    return sorted(rows, key=lambda r: r["at"] or "")


def repeat(
    root: Path,
    tid: str,
    phrase: str | None,
    off: bool,
    agent: str | None = None,
    tz: str | None = None,
    each_run: bool = False,
    by: str | None = None,
    script: str | list[str] | None = None,
    when_changed: str | None = None,
    plan_only: bool = False,
) -> dict:
    """plan_only (Save in the repeat window, which sends only the plan): what the repeat runs stays as it is, a
    group of scripts and a ticket for each run included. The command line says all of a repeat each time."""
    want = tid.strip().upper()  # the ticket id, or its key (DM1-12, any case)
    t = next(
        (x for x in orchcli.tickets(root) if x["id"] == tid or str(x.get("key") or "").upper() == want), None
    )
    if t is None:
        raise Refused(f"There is no ticket {tid}.")
    tid = t["id"]
    if off:
        return _off(root, t, tid, script, by)
    if not phrase:
        raise Refused(f"Say when. For example: {plain.EXAMPLES}.")
    zone_name = tz or plain.new_repeat_zone(root)
    try:
        plan = plain.Plan(cron=phrase) if valid(phrase) else plain.parse(phrase, zone_name)
    except plain.Plain as e:
        raise Refused(str(e)) from None
    if plan.until:  # a one-off is a core wait
        if each_run:
            raise Refused("Each run as its own ticket is only for repeats.")
        if orchcli.call(root, "wait", tid, "--until", plan.until, by=by or True) is None:
            raise Refused("The wait was not accepted. Try again.")
        return {"ticket": tid, "recurring": False, "until": plan.until}
    if plain.zone(zone_name) is None:
        raise Refused(f"'{zone_name}' is not a time zone. Use a name like Europe/Zurich.")
    changes = {"recurring": True, "cron": plan.cron, "tz": zone_name}
    nxt = next_after(plan.cron, datetime.now(UTC), plain.zone(zone_name))
    if nxt:  # read by core's scheduled health checks: a repeat whose planned time passed long ago stopped
        changes["next_run"] = fmt(nxt)
    if each_run and not plain.daily_or_slower(plan.cron):
        raise Refused('Each run as its own ticket needs a repeat daily or slower, like "daily 07:30".')
    remove = [] if each_run or (plan_only and plain.daily_or_slower(plan.cron)) else ["each_run"]
    group = _group(root, script, zone_name, agent, each_run, plan.cron) if isinstance(script, list) else None
    if group is not None:
        if len(group) == 1 and next(iter(group.values())) == plan.cron:
            script = next(iter(group))  # one script on the repeat's own plan: a plain script repeat
        else:
            changes["group"] = group
            remove.append("script")
            script = None
    if (group is None or "group" not in changes) and not plan_only:
        remove.append("group")
    if when_changed is not None:
        from .loop import CHANGE_RE, change_mark

        if when_changed.strip().lower() in ("", "off", "none"):
            remove.append("when_changed")
        elif not CHANGE_RE.match(when_changed) or ".." in when_changed.split("@")[0].split("/"):
            raise Refused(
                "Say the folder in this workspace and the branch, for example: --when-changed orch@origin/develop"
            )
        elif change_mark(root, when_changed) is None:
            raise Refused(
                f"{when_changed} cannot be read: is the folder a git project here and the branch right?"
            )
        else:
            changes["when_changed"] = when_changed
    if script is not None:
        if agent or each_run:
            raise Refused(SCRIPT_OR_AGENT)
        if not scripts.NAME_RE.match(script):
            raise Refused(
                "A script name may only have a-z, 0-9 and -. It names a script (orch automation script list)."
            )
        if not scripts.defined(root, script):
            why = scripts.missing(root, script)
            raise Refused(why[0].upper() + why[1:] + ".")
        changes["script"] = script
    if agent:
        remove.append("script")  # an agent again instead of a script
        if not orchcli.AGENT_RE.match(agent):
            raise Refused("The helper name may only have a-z, 0-9 and -. See the names: orch agents")
        changes["agent"] = agent
    if each_run:
        changes["each_run"] = "sub-ticket"
    if not orchcli.set_ext(root, t, remove=tuple(remove), by=by, **changes):
        key = t.get("key") or tid
        raise Refused(
            orchcli.refusal(
                f"The repeat was not saved; turn it off with orch automation repeat {key} --off and set it again."
            )
        )
    return {"ticket": tid, **changes}


def _count(n: int) -> str:
    return "1 script" if n == 1 else f"{n} scripts"


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"


def _off(root: Path, t: dict, tid: str, script: str | list[str] | None, by: str | None) -> dict:
    """--off. With --script X (once or more) only X leaves the repeat's group; the rest keeps running (ORCH-3516).
    Without it, or when every script is named, the whole repeat stops and the answer names the scripts that stop."""
    a = (t.get("ext") or {}).get("automation") or {}
    group = dict(a["group"]) if isinstance(a.get("group"), dict) else {}
    have = list(group) or ([a["script"]] if isinstance(a.get("script"), str) and a.get("script") else [])
    given = script if isinstance(script, list) else [script] if script else []
    names = list(dict.fromkeys(n.partition("=")[0].strip() for n in given))
    if "" in names:
        raise Refused("Name the script to turn off, for example --script perf-nightly --off.")
    if names:
        if not a.get("recurring"):
            raise Refused("This ticket does not repeat, so it runs no script to turn off.")
        unknown = [n for n in names if n not in have]
        if unknown:
            its = f"Its scripts: {', '.join(have)}." if have else "It runs no script."
            what = f"{_names(unknown)} {'is' if len(unknown) == 1 else 'are'} not"
            raise Refused(f"{what} one of the scripts of this repeat. {its}")
        left = {n: r for n, r in group.items() if n not in names}
        if left:
            if not orchcli.set_ext(root, t, by=by, group=left):
                raise Refused(
                    orchcli.refusal("The ticket changed or the change was not accepted. Try again.")
                )
            return {"ticket": tid, "recurring": True, "removed": names, "group": left}
    if not orchcli.set_ext(root, t, remove=("each_run", "next_run"), by=by, recurring=False):
        raise Refused(orchcli.refusal("The ticket changed or the change was not accepted. Try again."))
    return {"ticket": tid, "recurring": False, "stopped": have if a.get("recurring") else []}


def allow(root: Path, tid: str, key: str) -> dict:
    """`orch automation allow <ticket> --key <key>`: a person (never an agent) allows the ticket's repeat on this computer."""
    from . import syncapproval

    if scripts.an_agent():
        raise Refused("Only a person can allow a repeat on this computer, not a helper.")
    want = tid.strip().upper()
    t = next(
        (x for x in orchcli.tickets(root) if x["id"] == tid or str(x.get("key") or "").upper() == want), None
    )
    if t is None:
        raise Refused(f"There is no ticket {tid}.")
    try:
        syncapproval.allow_here(root, t, key)
    except ValueError as e:
        raise Refused(str(e)) from None
    return {"ticket": t["id"], "key": t.get("key"), "allowed": True}


def _hand(e: Exception, parser: argparse.ArgumentParser, argv: list[str] | None) -> None:
    """The core counts this refusal with its words and its command (#6821)."""
    with contextlib.suppress(Exception):
        from orch import refusals

        refusals.hand(e, parser, argv)


def main(argv: list[str] | None = None) -> int:
    ap = PlainParser(
        prog="orch automation",
        description="Starts helper runs: at a time or on a repeat.",
    )
    ap.add_argument(
        "--dir",
        default=os.environ.get("ORCH_ROOT", "."),
        help="workspace folder (default: ORCH_ROOT or current)",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true")
    r = sub.add_parser("run", parents=[common], help="run in the foreground")
    r.add_argument("--once", action="store_true", help="one pass, wait for the helpers, then stop")
    sub.add_parser("start", parents=[common], help="run in the background")
    sub.add_parser("stop", parents=[common], help="stop the background run")
    sub.add_parser("status", parents=[common], help="is it running? (exit 0 when running, 1 when stopped)")
    sub.add_parser("list", parents=[common], help="next wake-ups and repeats")
    sub.add_parser("needs", parents=[common], help="rows for `orch needs`")
    sub.add_parser("view", parents=[common], help="dashboard tab data")
    rp = sub.add_parser(
        "repeat", parents=[common], help="repeat a ticket, or wake it once; say when in plain words"
    )
    rp.add_argument("ticket")
    rp.add_argument("when", nargs="?", help=f"for example: {plain.EXAMPLES}")
    rp.add_argument("--agent", help="name of the helper for this repeat (see orch agents)")
    rp.add_argument("--tz", help="time zone of the times (default: this computer's, e.g. Europe/Zurich)")
    rp.add_argument(
        "--each-run", choices=("sub-ticket",), help="give every run its own sub-ticket (daily or slower)"
    )
    rp.add_argument(
        "--script",
        action="append",
        help="run this script (orch automation script list) instead of a helper; give it more than once for a group, "
        'each as name or "name=every 15 minutes" (its own plan)',
    )
    rp.add_argument(
        "--when-changed",
        metavar="FOLDER@BRANCH",
        help="start only when this git branch moved since the last run, e.g. orch@origin/develop (off: any time)",
    )
    rp.add_argument(
        "--off", action="store_true", help="stop the repeat; with --script only that script leaves the group"
    )
    al = sub.add_parser(
        "allow", parents=[common], help="a person allows a repeat that came by sync on this computer"
    )
    al.add_argument("ticket")
    al.add_argument("--key", required=True, help="the key the refusal on the ticket shows")
    sc = sub.add_parser(
        "script", parents=[common], help="commands a repeat can run instead of a helper (this computer only)"
    )
    scs = sc.add_subparsers(dest="script_cmd", required=True)
    sa = scs.add_parser(
        "add", parents=[common], help="add a script: orch automation script add <name> -- <command>"
    )
    sa.add_argument("name")
    sa.add_argument("command", nargs=argparse.REMAINDER)
    scs.add_parser("list", parents=[common], help="the scripts on this computer")
    sw = scs.add_parser("allow", parents=[common], help="a person allows a script on this computer")
    sw.add_argument("name")
    # --expect, not --key: a line with "--key <value>" reads as a secret everywhere orch checks for one, so it
    # could not go on a card (ORCH-4459). --key still works for a line somebody copied before.
    sw.add_argument(
        "--expect", "--key", dest="key", metavar="HASH", required=True, help="the hash script list shows"
    )
    sw.add_argument(
        "--runs", metavar="COMMAND", help="what it runs, as shown: refused when it is something else"
    )
    sw.add_argument("--by", help="who allows it (a run card passes the person)")
    sr = scs.add_parser("remove", parents=[common], help="remove a script")
    sr.add_argument("name")
    sx = scs.add_parser(
        "run", parents=[common], help="run a ticket's script now and wait (what a repeat does)"
    )
    sx.add_argument("ticket")
    sx.add_argument("--name", help="one script of the ticket's group")
    ff = sub.add_parser(
        "fix-failed",
        parents=[common],
        help="when a script fails, let a helper find out why (on, off, status)",
    )
    ff.add_argument("state", choices=("on", "off", "status"))
    ff.add_argument(
        "--ticket", help="only this repeat (off keeps it off for this repeat, on follows the switch)"
    )
    ff.add_argument("--by", help="who changes it (recorded); a person turns it on")
    fx = sub.add_parser("fix", parents=[common], help="the helper that looked at a failed script")
    fxs = fx.add_subparsers(dest="fix_cmd", required=True)
    fp = fxs.add_parser("propose", parents=[common], help="the cause, and the fix as a diff, for the card")
    fp.add_argument("ticket")
    fp.add_argument("--script", required=True)
    fp.add_argument("--cause", required=True, help="the cause in one or two plain lines")
    fp.add_argument("--fix", help="what the change does, one line")
    fp.add_argument("--diff", help="a unified diff (a/ b/ paths relative to the workspace folder)")
    rs = sub.add_parser("result", parents=[common], help="a role's helper writes the result of its run")
    rs.add_argument("ticket")
    rs.add_argument("text", help="what the run found, one line")
    rs.add_argument("--outcome", required=True, choices=("ok", "problems", "not-finished", "failed"))
    rs.add_argument("--checked", action="append", help="one thing it checked and how that went (repeat it)")
    rs.add_argument("--file", action="append", help="a file of the ticket this run made (repeat it)")
    rs.add_argument("--cost", type=float, help="what the run cost in dollars, when known")
    rs.add_argument("--run", type=int, help="the run number (default: the run going on now)")
    fd = sub.add_parser(
        "finding", parents=[common], help="a role's run found a problem: make or reuse its ticket"
    )
    fd.add_argument("ticket", help="the role ticket")
    fd.add_argument("title", help="the problem in a few words")
    fd.add_argument(
        "--ticket", dest="into", help="put it on this ticket (for example the day's review ticket)"
    )
    fd.add_argument("--same-as", help="a short name that marks the same problem again (default: the title)")
    fd.add_argument("--file", action="append", help="a file of the role ticket that shows it (repeat it)")
    fd.add_argument("--run", type=int, help="the run number (default: the run going on now)")
    ro = sub.add_parser("role", parents=[common], help="a repeating ticket's runs and what came of them")
    ro.add_argument("ticket")
    ac = sub.add_parser(
        "act",
        parents=[common],
        help="what the dashboard buttons do: on, off, toggle, run, delete, repeat, copy",
    )
    ac.add_argument("--value", help="when to repeat, in plain words")
    ac.add_argument("verb", choices=actions.VERBS)
    ac.add_argument("target", help="ticket id")
    ac.add_argument("--by", help="who pressed the button (recorded on the ticket); the add-on act contract")
    ac.add_argument(
        "--proof-target", action="store_true", help="say what the person confirms (the dashboard asks first)"
    )
    args = ap.parse_args(argv)
    try:
        root = find_workspace(Path(args.dir))
        if root is None:
            raise Refused("No orch workspace here (no .orch/ folder). Run `orch init` first.")
        return _run(args, root)
    except Refused as e:
        _hand(e, ap, argv)
        print(
            json.dumps({"error": str(e)}) if args.json else f"Refused: {e}",
            file=None if args.json else sys.stderr,
        )
        return 2


def _group(root: Path, given: list[str], zone_name: str, agent, each_run, own: str) -> dict[str, str]:
    """--script given once or more: "name" (on the repeat's own plan) or "name=<plan in plain words>".
    Returns name -> cron rule; every script must be set up on this computer."""
    if agent or each_run:
        raise Refused(SCRIPT_OR_AGENT)
    out: dict[str, str] = {}
    for item in given:
        name, _, words = item.partition("=")
        name = name.strip()
        if not scripts.NAME_RE.match(name):
            raise Refused(
                "A script name may only have a-z, 0-9 and -. It names a script (orch automation script list)."
            )
        if not scripts.defined(root, name):
            why = scripts.missing(root, name)
            raise Refused(why[0].upper() + why[1:] + ".")
        words = words.strip()
        try:
            rule = own if not words else words if valid(words) else plain.parse(words, zone_name).cron
        except plain.Plain as e:
            raise Refused(f"{name}: {e}") from None
        if not rule:
            raise Refused(f'{name}: a script of a group repeats, for example "{name}=every 15 minutes".')
        out[name] = rule
    return out


def _run(args, root: Path) -> int:
    def out(data, text: str) -> None:
        print(json.dumps(data) if args.json else text)

    if args.cmd == "run":
        from orch.procs import end_on_stop_signal

        def _stopped() -> None:  # ORCH-2740: every end of the loop leaves one line in automation.log
            orchcli.end_waits()  # ORCH-3599: no relay long poll is left behind without its loop
            with contextlib.suppress(OSError, ValueError):
                print(
                    f"orch automation stopped {datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}: stop signal", flush=True
                )

        end_on_stop_signal(_stopped)
        # ORCH-2556: one automation process per workspace. The loop holds this lock as long as it lives (the
        # system frees it when the process ends, however it ends); a second one stops here, before it
        # records itself or starts anything. A single pass (--once) is no second loop and takes no lock.
        with service.only_one(root, wanted=not args.once) as free:
            if not free:
                raise Refused(service.SECOND)
            print(
                f"orch automation for {root.name} started {datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}", flush=True
            )
            nonce = service.announce(root)  # background run: record pid + start time in .orch/run/automation/
            try:
                Scheduler(root).run_forever(once=args.once)
            except KeyboardInterrupt:
                pass
            finally:
                service.forget(root, nonce)
    elif args.cmd == "start":
        try:
            pid = service.start(root)
        except RuntimeError as e:
            raise Refused(str(e)) from None
        out({"running": True, "pid": pid}, f"Automation is running (pid {pid}).")
    elif args.cmd == "stop":
        try:
            res = service.stop(root)
        except RuntimeError as e:  # it is ours and still runs: orch stop keeps its record (ORCH-3361)
            out({"stopped": False, "error": str(e)}, str(e))
            return 1
        if res in ("stopped", "not running"):
            out(
                {"stopped": res == "stopped"},
                "Automation stopped." if res == "stopped" else "Automation was not running.",
            )
        else:
            note = (
                "A file in .orch/run/automation/ names a process that is not this automation; nothing was stopped."
                if res == "not verified"
                else res
            )
            out({"stopped": False, "note": note}, note)
    elif args.cmd == "status":
        from . import listen

        pid = service.running_pid(root)
        # R1.1: with the relay off here, the status names neither the phone nor the relay
        relay = bool(pid and orchcli.addon_on(root, "relay"))
        ls = listen.read(root) if relay else {}
        listening = bool(relay and ls.get("listening"))
        heard = (
            " Listening for the phone and other workspaces."
            if listening
            else f" {ls.get('note') or NOT_LISTENING}"
            if relay
            else ""
        )
        held = workspace_paused(root)
        line = f"Automation is running (pid {pid}).{heard}" if pid else "Automation is not running."
        if held:
            line += " This workspace is paused: nothing starts by itself until orch resume."
        out({"running": bool(pid), "pid": pid, "listening": listening, "paused": held}, line)
        return 0 if pid else 1
    elif args.cmd == "needs":
        from . import needs

        rs = needs.rows(root)
        out(rs, "\n".join(f"{r['title']}: {r['text']}" for r in rs) or "Nothing needs you here.")
    elif args.cmd == "list":
        rows = describe(root)
        text = "\n".join(list_line(x) for x in rows) or "Nothing scheduled."
        # the times above are the plan; nothing keeps it while paused or stopped (ORCH-5369)
        if rows and workspace_paused(root):
            text += "\nThis workspace is paused: nothing starts by itself until orch resume."
        elif rows and not service.running_pid(root):
            text += "\nAutomation is stopped: nothing starts by itself. Start it: orch automation start"
        out(rows, text)
    elif args.cmd == "view":
        from .view import build

        print(json.dumps(build(root)))
    elif args.cmd == "act" and args.proof_target:
        try:
            print(json.dumps(actions.review(root, args.verb, _target(root, args.target))))
        except actions.Bad as e:
            raise Refused(str(e)) from None
    elif args.cmd == "act":
        try:
            res = actions.act(root, args.verb, _target(root, args.target), args.by, args.value)
        except actions.Bad as e:
            raise Refused(str(e)) from None
        out(res, res["text"])
    elif args.cmd == "allow":
        res = allow(root, args.ticket, args.key)
        out(res, f"Allowed on this computer. The repeat of {res['key'] or res['ticket']} runs again.")
    elif args.cmd == "script":
        return _script(args, root, out)
    elif args.cmd in ("fix-failed", "fix"):
        return _fix_cmd(args, root, out)
    elif args.cmd in ("result", "finding", "role"):
        return _role_cmd(args, root, out)
    elif args.cmd == "repeat":
        res = repeat(
            root,
            args.ticket,
            args.when,
            args.off,
            args.agent,
            args.tz,
            bool(args.each_run),
            script=args.script,
            when_changed=args.when_changed,
        )
        if res.get("removed"):
            left = res["group"]
            text = (
                f"{_names(res['removed'])} no longer {'runs' if len(res['removed']) == 1 else 'run'} "
                f"in the repeat of {args.ticket}. It still repeats with {_count(len(left))}: {', '.join(left)}."
            )
        elif res.get("until"):
            text = f"{args.ticket} wakes once at {local_text(res['until']) or res['until']}."
        elif res["recurring"]:
            text = f"{args.ticket} repeats: {cron_human(res['cron'], plain.zone(res['tz']), local=plain.zone(res['tz']))} ({res['tz']})."
            if res.get("script"):
                text += f" Each time it runs the script {res['script']}, no helper."
            for name, rule in sorted((res.get("group") or {}).items()):
                text += f"\n  {name}: {cron_human(rule, plain.zone(res['tz']), local=plain.zone(res['tz']))}"
            if res.get("when_changed"):
                text += f"\nIt starts only when {res['when_changed']} changed since its last run."
        elif res.get("stopped"):
            n = len(res["stopped"])
            text = f"{args.ticket} no longer repeats: " + (
                f"its script {res['stopped'][0]} stops."
                if n == 1
                else f"all {n} of its scripts stop ({', '.join(res['stopped'])})."
            )
        else:
            text = f"{args.ticket} no longer repeats."
        running = bool(service.running_pid(root))
        res["running"] = running
        if not running and not args.off:
            text += "\nRepeating work isn't running here. Start it: orch start"
        out(res, text)
    return 0


def _on_fail(root: Path, t: dict, name: str):
    """The card for a failed script run; ran=True (the script ran and failed) may start a helper check (ORCH-4566)."""
    from . import fixcheck
    from .loop import ask_failure

    def fail(why: str, ran: bool = False, output: str | None = None) -> None:
        text = f"The script did not work: {why}"
        if ran:
            fixcheck.start_or_card(root, t, name, text, datetime.now(UTC), output)
        else:
            ask_failure(root, t["id"], text)

    return fail


def _script(args, root: Path, out) -> int:
    from .loop import script_of

    if args.script_cmd == "add":
        cmd = list(args.command)
        if "--" in cmd:  # options before -- (only --json) belong to orch; everything after it is the command
            cut = cmd.index("--")
            args.json = args.json or "--json" in cmd[:cut]
            cmd = cmd[cut + 1 :]
        try:
            scripts.add(root, args.name, cmd)
        except scripts.ScriptError as e:
            raise Refused(str(e)) from None
        ok = scripts.command(root, args.name) is not None
        text = f"Script {args.name} added on this computer. Use it: orch automation repeat <ticket> " + (
            f'"every 15 minutes" --script {args.name}'
        )
        if not ok:
            text += f"\nIt runs only after a person allows it: {scripts.allow_line(root, args.name, cmd)}"
        out({"script": args.name, "command": cmd, "allowed": ok}, text)
    elif args.script_cmd == "list":
        rows = []
        for n, c in sorted(scripts.load(root).items()):
            ok = scripts.approved(root, n, c)
            rows.append(
                {"script": n, "command": c, "allowed": ok, **({} if ok else {"key": scripts.key(root, n, c)})}
            )
        out(
            rows,
            "\n".join(
                f"{r['script']}  {scripts.shown(r['command'])}"
                + (
                    ""
                    if r["allowed"]
                    else f"\n  not allowed yet: {scripts.allow_line(root, r['script'], r['command'])}"
                )
                for r in rows
            )
            or "No scripts on this computer.",
        )
    elif args.script_cmd == "allow":
        try:
            scripts.allow(root, args.name, args.key, args.by, runs=args.runs)
        except scripts.ScriptError as e:
            raise Refused(str(e)) from None
        from . import fixcheck

        fixcheck.settle_allowed(root, args.name)
        out({"script": args.name, "allowed": True}, f"Script {args.name} allowed on this computer.")
    elif args.script_cmd == "remove":
        try:
            gone = scripts.remove(root, args.name)
        except scripts.ScriptError as e:
            raise Refused(str(e)) from None
        if not gone:
            raise Refused(f"There is no script named {args.name} on this computer.")
        out(
            {"script": args.name, "removed": True},
            f"Script {args.name} removed. Repeats that name it stop with a question.",
        )
    elif args.script_cmd == "run":
        want = args.ticket.strip().upper()
        t = next(
            (
                x
                for x in orchcli.tickets(root)
                if x["id"] == args.ticket or str(x.get("key") or "").upper() == want
            ),
            None,
        )
        if t is None:
            raise Refused(f"There is no ticket {args.ticket}.")
        group = group_of(t)
        if args.name and args.name not in group:
            raise Refused(f"{args.name} is not one of the scripts of {args.ticket}.")
        if args.name:
            todo = [(args.name, True)]
        elif script_of(t):
            todo = [(script_of(t), False)]
        elif group:
            todo = [(n, True) for n in sorted(group)]  # what Start now does: the whole group
        else:
            raise Refused(
                f"{args.ticket} runs no script. Set one: orch automation repeat {args.ticket} <when> --script <name>"
            )
        refused = orchcli.sync_refusal(root, t["id"])
        if refused:
            raise Refused(refused)
        results, worst = [], 0

        def ended(text: str) -> str:
            # in the background these lines are scripts.log: say when and for which ticket (ORCH-5040)
            return f"{fmt(datetime.now(UTC))} {t.get('key') or t['id']}: {text}"

        unknown = {n: scripts.missing(root, n) for n, _ in todo if scripts.command(root, n) is None}

        def said(name: str, code: int) -> str:
            # a script that is not here or not allowed never ran: no exit code to tell (ORCH-6674)
            if name in unknown:
                return ended(f"Script {name} did not run: {unknown[name]}")
            return ended(f"Script {name} ended with exit code {code}.")

        for name, member in todo:
            code = scripts.run(
                root,
                t["id"],
                name,
                fmt(datetime.now(UTC)),
                _on_fail(root, t, name),
                member=member,
            )
            results.append((name, code))
            if code == 0:
                from . import fixcheck

                fixcheck.clear_after_fix(root, t["id"], name)
            if code not in (0, 75) and worst == 0:
                worst = code
        if len(results) == 1:
            name, code = results[0]
            if code == 75:
                out(
                    {"ticket": t["id"], "running": True},
                    ended(f"Script {name} is still running from before."),
                )
                return 0
            out({"ticket": t["id"], "exit": code}, said(name, code))
            return 0 if code == 0 else 1
        lines = [
            ended(f"Script {n} is still running from before.") if c == 75 else said(n, c) for n, c in results
        ]
        out({"ticket": t["id"], "exit": worst, "scripts": dict(results)}, "\n".join(lines))
        return 0 if worst == 0 else 1
    return 0


def _target(root: Path, ref: str) -> str:
    """The ticket id `act` works on: the pages send the id, a person or a helper may type the ticket's number."""
    return (
        ref
        if ref == actions.WORKSPACE_TARGET or actions.TID.fullmatch(ref)
        else _role_ticket(root, ref)["id"]
    )


def _role_ticket(root: Path, ref: str) -> dict:
    want = str(ref).strip().lower()
    t = next(
        (x for x in orchcli.tickets(root) if x["id"] == want or str(x.get("key") or "").lower() == want), None
    )
    if not t:
        raise Refused(f"There is no ticket {ref}.")
    return t


def _fix_cmd(args, root: Path, out) -> int:
    """ORCH-4566: the switch (fix-failed on|off|status) and the checking helper's proposal (fix propose)."""
    from . import fixcheck

    if args.cmd == "fix":
        t = _role_ticket(root, args.ticket)
        try:
            res = fixcheck.propose(root, t["id"], args.script, args.cause, args.fix, args.diff)
        except fixcheck.FixError as e:
            raise Refused(str(e)) from None
        out(
            res,
            "The card now has the cause"
            + (" and Fix now." if res["fix_now"] else ".")
            + " Stop here: the person answers it.",
        )
        return 0
    if args.ticket:
        t = _role_ticket(root, args.ticket)
        if args.state == "status":
            on = fixcheck.on_for(root, t)
        else:
            if not orchcli.set_ext(root, t, by=args.by, **{fixcheck.EXT_OFF: args.state == "on"}):
                raise Refused("The ticket changed or the change was not accepted. Try again.")
            on = args.state == "on" and fixcheck.turned_on(root)
        out(
            {"ticket": t["id"], "on": on},
            f"{t.get('key') or t['id']}: a failed script gets a helper check: {'on' if on else 'off'}.",
        )
        return 0
    if args.state == "on":
        if scripts.an_agent(args.by):
            raise Refused("Only a person turns this on: it starts helpers when scripts fail.")
        fixcheck.set_switch(root, True)
    elif args.state == "off":
        fixcheck.set_switch(root, False)
    on = fixcheck.turned_on(root)
    out(
        {"on": on},
        "When a script fails, a helper finds out why: " + ("on." if on else "off."),
    )
    return 0


def _role_cmd(args, root: Path, out) -> int:
    """result / finding / role (ORCH-827): the runs of a repeating ticket and what came of them."""
    from . import roles

    t = _role_ticket(root, args.ticket)
    tid, key = t["id"], t.get("key") or t["id"]
    if args.cmd == "result":
        try:
            line = roles.result(
                root, tid, args.text, args.outcome, args.checked, args.file, args.cost, args.run
            )
        except ValueError as e:
            raise Refused(str(e)) from None
        out(line, f"Result of run {line['run']} saved: {roles.OUTCOME_WORDS[line['outcome']]}.")
        return 0
    if args.cmd == "role":
        all_t = {x["id"]: x for x in orchcli.tickets(root)}
        running = bool(orchcli.run_running(root, tid))
        rl = roles.runs(root, t, running)
        tot = roles.totals(root, t, all_t, rl)
        lines = [
            f"{key}: {count(tot['runs'], 'run')}, {count(tot['findings'], 'finding')}, {tickets_words(tot)}."
        ]
        lines += [
            f"  Run {r['run']} · {r['words']}" + (f": {r['text']}" if r["text"] else "") for r in rl[:10]
        ]
        out({"ticket": tid, "runs": rl, "totals": tot, "schedule": _role_schedule(root, t)}, "\n".join(lines))
        return 0
    run = roles.named(root, tid, args.run)
    if not isinstance(run, int) or run < 1:
        raise Refused("This ticket has no run yet. Say which one with --run.")
    title = " ".join(str(args.title).split())[:200]
    if not title:
        raise Refused("Say the problem in a few words.")
    match = roles.match_name(args.same_as or title)
    if not match:
        raise Refused("Say the problem in a few words (letters or digits).")
    all_t = {x["id"]: x for x in orchcli.tickets(root)}
    earlier = None
    if args.into:
        into = _role_ticket(root, args.into)
        target, made = into["id"], False
    else:
        reuse, earlier = roles.finding_ticket(roles.findings_of(root, tid), all_t, tid, match)
        if reuse:
            target, made = reuse, False
        else:
            res = orchcli.call(root, "ticket", "new", title)
            if not isinstance(res, dict) or not res.get("id"):
                raise Refused("The ticket for the finding could not be made. Nothing was saved.")
            target, made = res["id"], True
    roles.finding_line(root, tid, run, title, target, match, args.file)
    words = f"Found by {key} ({t.get('title', '')[:80]}), run {run}: {title}"
    if earlier:
        words += f". Seen again after {(all_t.get(earlier) or {}).get('key') or earlier} was closed"
    orchcli.log(root, target, words + ".")
    tkey = (all_t.get(target) or {}).get("key") or (res.get("key") if made else None) or target
    orchcli.log(root, tid, f"Run {run} found: {title} ({'new ticket' if made else 'on'} {tkey}).")
    out(
        {"role": tid, "run": run, "ticket": target, "made": made, "match": match},
        f"{'Made' if made else 'Added to'} {tkey} for run {run}.",
    )
    return 0


def _role_schedule(root: Path, t: dict) -> dict:
    """The Repeats tab in words: how it repeats, the next three times (none while paused or while it waits for an answer), quick check, time limit."""
    from . import fixcheck
    from .loop import script_of, time_limit

    sched = (t.get("ext") or {}).get("automation") or {}
    cron = (
        sched.get("cron") if sched.get("recurring") is True and isinstance(sched.get("cron"), str) else None
    )
    tz = plain.zone(sched.get("tz")) or plain.zone(plain.workspace_tz(root))
    paused = sched.get("paused") is True
    asks = fixcheck.waits_for_answer(root, t)
    nxt: list[str] = []
    if cron and not paused and not asks:
        at = datetime.now(UTC)
        for _ in range(3):
            at = next_after(cron, at, tz)
            if not at:
                break
            nxt.append(fmt(at))
    return {
        "repeats": cron_human(cron, tz, local=tz) if cron else None,
        "cron": cron,
        "paused": paused,
        "asks": asks,
        "next": nxt,
        "quick": "on" if sched.get("when_changed") else "off" if sched.get("when_changed_off") else "none",
        "time_limit": time_limit(t),
        "script": bool(script_of(t)) or "group" in sched,
        "running": bool(service.running_pid(root)),
    }


if __name__ == "__main__":
    sys.exit(main())
