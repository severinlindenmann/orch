"""`orch start`, `orch stop`, `orch restart`, `orch status`: add-on background processes."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

from orch import addons, autostart, cardtext, config, history, look, pagelaunch, services, startguard, term
from orch.errors import Refused


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def add_parsers(sub, common) -> None:
    x = sub.add_parser("start", parents=[common], help="start the add-ons that run in the background here")
    x.add_argument(
        "addon", nargs="?", metavar="ADD-ON", help="start only this one; the others stay as they are"
    )
    x.add_argument("--no-open", action="store_true", help="do not open the dashboard in the browser")
    x.add_argument(
        "--install-service",
        action="store_true",
        help="Linux: also start them again by itself after a restart of this computer",
    )
    # retired for people (ORCH-3034); the test harnesses' hook on a dev or test install (pagelaunch), hidden
    x.add_argument("--print-launch-url", action="store_true", help=argparse.SUPPRESS)
    x = sub.add_parser(
        "stop", parents=[common], help="stop them (asks which workspace when you are outside one)"
    )
    x.add_argument("workspace", nargs="?", metavar="PATH|NAME", help="the workspace to stop")
    x.add_argument("--all", action="store_true", help="stop every running workspace")
    x.add_argument("--pick", action="store_true", help="choose from the running workspaces")
    x.add_argument(
        "--remove-service",
        action="store_true",
        help="Linux: also take out what orch start --install-service made here",
    )
    x = sub.add_parser(
        "restart", parents=[common], help="stop and start the add-ons that run in the background here"
    )
    x.add_argument("--no-open", action="store_true", help=argparse.SUPPRESS)  # a restart never opens a page
    x.add_argument("--print-launch-url", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("status", parents=[common], help="what runs in the background, and where")
    x = sub.add_parser("login", parents=[common], help="open the dashboard in your browser, signed in")
    x.add_argument("--status", action="store_true", help="how people sign in here, one line per way in")
    x.add_argument(
        "--setup",
        action="store_true",
        help="a setup link for the first person who signs in with password and code from another device",
    )
    x = sub.add_parser("pause", parents=[common], help="stop all automation in this workspace")
    x.add_argument("--reason", help="why, in one short line (shown when a start is held back)")
    sub.add_parser("resume", parents=[common], help="turn automation back on after orch pause")
    c = sub.add_parser("copy", help=argparse.SUPPRESS).add_subparsers(dest="sub", required=True)
    for name in ("update", "ask-update", "review", "approve"):
        item = c.add_parser(name, parents=[common])
        item.add_argument("ticket")
        if name == "approve":  # what the person was shown; compared with the copy as it is now
            item.add_argument("--approve-tip", help=argparse.SUPPRESS)
            item.add_argument("--control-paths", type=int, help=argparse.SUPPRESS)
            item.add_argument("--paths-hash", help=argparse.SUPPRESS)
    mk = c.add_parser("make", parents=[common], help="make this ticket's copy of one project to change it")
    mk.add_argument("ticket")
    mk.add_argument("project", help="the project's folder name in this workspace")
    cc = c.add_parser("clean", parents=[common], help="take back the separate copies nobody needs")
    cc.add_argument("--trash", action="store_true", help=argparse.SUPPRESS)  # empty the trash (detached run)
    cc.add_argument("--background", action="store_true", help=argparse.SUPPRESS)  # sweep + trash, silent
    rt = c.add_parser("retry", parents=[common], help="try again where git was interrupted (a person's call)")
    rt.add_argument("ticket")
    rt.add_argument("--approve-tip", help=argparse.SUPPRESS)
    rt.add_argument("--control-paths", type=int, help=argparse.SUPPRESS)
    rt.add_argument("--paths-hash", help=argparse.SUPPRESS)
    ro = c.add_parser(
        "remove-orphaned",
        parents=[common],
        help="remove the copies of a project that is gone (a person's call)",
    )
    ro.add_argument("ws8", help="the copies folder (8 characters), as `orch copy clean` lists it")
    ro.add_argument("--discard", action="store_true", help="also remove copies whose changes cannot be saved")


def _home_path(p: str) -> str:
    try:
        return "~/" + Path(p).relative_to(Path.home()).as_posix()
    except ValueError:
        return p


def _service_line(r: dict, w: int = 12, here: bool = False) -> str:
    """One background add-on. here: a row of the workspace the person is in, so its dashboard says how to
    open it signed in; the bare address only shows the Sign in page (ORCH-4897)."""
    w = max(w, len(r["addon"]) + 2)
    if r.get("error"):
        return f"  {r['addon']:<{w}}did not start: {r['error']}"
    if r.get("running") is False and r.get("idle"):
        return f"  {r['addon']:<{w}}off here (turned off in its settings)"
    if r.get("running") is False and "last_seen" not in r and "url" not in r:
        return f"  {r['addon']:<{w}}not running - start it: orch start"
    if r.get("running") is False and "last_seen" in r:
        seen = services.ago(r["last_seen"])
        return f"  {r['addon']:<{w}}not running (last seen {seen}) - start it: orch start"
    url = services.local_url(r.get("url"))
    how = " - open it: orch login" if here and url and r["addon"] == pagelaunch.LAUNCH_SERVERS[0] else ""
    pid = r.get("pid")  # none: a loop started by hand, known only by its heartbeat (ORCH-3906)
    return f"  {r['addon']:<{w}}" + (url + how if url else f"running (pid {pid})" if pid else "running")


def _failed_start_words(names: list[str], why: str) -> str:
    """The add-ons `orch start` could not start, the first one's own reason (ORCH-6486: an update's log keeps
    only this line), and what to do other than starting again (ORCH-5109)."""
    off = " or ".join(f"orch addon remove {n}" for n in names)
    return (
        f"{', '.join(names)} did not start: {why.rstrip('.')}. Report it with "
        f'orch report problem "{names[0]} does not start", or turn it off here with {off}'
    )


def _status_line(r: dict, w: int = 12, here: bool = False) -> str:
    """One add-on in `orch status`: running or not, in words; addresses and process numbers are in --json.
    `here`: this workspace's rows, where `orch login` opens the page people sign in to."""
    if r.get("error") or r.get("running") is False:
        return _service_line(r, w)
    line = f"  {r['addon']:<{max(w, len(r['addon']) + 2)}}running"
    opens = here and r["addon"] == pagelaunch.LAUNCH_SERVERS[0] and services.local_url(r.get("url"))
    return line + ("   open it: orch login" if opens else "")


def _pick(running: list[dict]) -> list[Path]:
    if not running:
        return []
    if not term.is_terminal(sys.stdin):
        raise Refused(
            "Say which workspace to stop: orch stop <folder|name>, or orch stop --all. "
            "See what runs: orch status"
        )
    print("Running workspaces:")
    for i, w in enumerate(running, 1):
        names = ", ".join(a["addon"] for a in w["addons"])
        print(f"  {i}  {w['name']:<20}{_home_path(w['workspace'])}  ({names})")
    ans = input('Which one to stop? Number, "all", or Enter for none: ').strip().lower()
    if not ans:
        return []
    if ans == "all":
        return [Path(w["workspace"]) for w in running]
    if ans.isdigit() and 1 <= int(ans) <= len(running):
        return [Path(running[int(ans) - 1]["workspace"])]
    raise Refused(f"'{ans}' is not on the list. Nothing was stopped.")


def _launch_urls(root: Path, rows: list[dict]) -> list[tuple[str, str]]:

    out = []
    for r in rows:
        base = services.local_url(r.get("url"))
        if base and r.get("addon") in pagelaunch.LAUNCH_SERVERS:
            # listening for other computers: the link names this computer as they reach it
            base = pagelaunch.remote_base(root, r["addon"]) or base
            out.append((r["addon"], pagelaunch.printable_launch_url(root, r["addon"], base)))
    return out


SERVER_DOC = "https://github.com/severinlindenmann/orch#keep-it-running-on-a-linux-server"


def restart_hint(env=None, platform: str | None = None, root: Path | None = None) -> str | None:
    """ORCH-2919: on a Linux server what orch start runs is a plain background process, so nothing comes back
    after a restart until someone signs in and runs orch start. Said once per start on Linux without a desktop
    (no DISPLAY / WAYLAND_DISPLAY) or over ssh; never when systemd started it (INVOCATION_ID: set up
    already) or when this workspace has its service (orch start --install-service, ORCH-4460)."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if not platform.startswith("linux") or env.get("INVOCATION_ID"):
        return None
    if (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")) and not env.get("SSH_CONNECTION"):
        return None  # a laptop or desktop: it starts again when the person signs in and runs orch
    if root is not None and autostart.installed(root):
        return None
    return (
        "After a restart of this server this does not start again by itself. To change that: "
        f"orch start --install-service (more: {SERVER_DOC})"
    )


def _services_cmd(args, root: Path) -> None:
    if (
        args.cmd == "restart" and (root / ".orch").is_dir()
    ):  # the start would refuse: all stays up (ORCH-5552)
        addons.list_readable(root, "Nothing was stopped.")
    if args.cmd == "restart":  # this workspace only: stop, then the same start as orch start (no page opened)
        if not (root / ".orch").is_dir():
            raise Refused("No orch workspace here. Run orch restart inside a workspace folder.")
        from orch import runs_live, settingsfile

        bad = settingsfile.problem(root)  # the start would refuse: then everything stays down (ORCH-5110)
        if bad:
            raise Refused(f"{bad['text']} Nothing was stopped. {bad['fix']} Then run orch restart again.")
        stopped = services.stop(root.resolve())
        runs_live.stop_hidden(root.resolve())
        if not args.json:
            names = [r["addon"] for r in stopped if r.get("stopped")]
            failed = _failed_rows(stopped)
            if names or not failed:
                print(f"Stopped in {root.name}: " + (", ".join(names) or "nothing was running"), flush=True)
            for r in failed:
                print(f"Could not stop {r['addon']} in {root.name}: {r['error']}")
        if _failed_rows(stopped):
            args._exit = 1  # the old one may still run: the restart did not really happen
        args.cmd, args.no_open = "start", True
    if args.cmd == "start":
        if args.print_launch_url:  # refuse before anything starts: a person only, never an agent
            from orch import home as orch_home
            from orch import tickets

            if orch_home.install_kind() == "normal":  # retired (ORCH-3034): says how to sign in now
                raise Refused(pagelaunch.PRINT_RETIRED)
            # a helper (detected, or any process inside an orch run); a headless server or proxy setup prints
            # it from a script outside a run (pagelaunch)
            if tickets.helper_tool() is not None and not pagelaunch.is_test_workspace(root):
                raise Refused("Only a person can print a sign-in link. Run orch start in your own terminal.")
        # ORCH-5049: a Start button that names one add-on starts that one only
        one = getattr(args, "addon", None)
        from orch import home as orch_home

        if one and one not in services.background(root):
            moved = orch_home.moved_message(root) if one in addons.listed(root) else None  # #6608
            raise Refused(
                moved or f"No add-on '{one}' that is on here runs in the background. See them: orch status"
            )
        from orch import worktrees

        worktrees.schedule_sweep(root)  # B12: copies nobody needs, in a detached run (never raises)
        service = None
        if getattr(args, "install_service", False):  # orch restart comes here too, without the flag
            if one:  # the service starts every add-on at once: never beside "only this one"
                raise Refused(
                    "--install-service starts every add-on. Run orch start --install-service without a name."
                )
            if not (root / ".orch").is_dir():
                raise Refused("No orch workspace here. Run it inside a workspace folder.")
            service = autostart.install(root)  # its first start is this start: below finds them running
        rows = services.start(root, only={one}) if one else services.start(root)
        _warn_rows(rows)
        bad = [r["addon"] for r in rows if r.get("error")]
        why = next((r["error"] for r in rows if r.get("error")), "")
        launch = _launch_urls(root, rows) if args.print_launch_url else []
        if args.json:
            data = {"workspace": str(root.resolve()), "addons": rows}
            if service:
                data["service"] = service
            if args.print_launch_url:
                data["launch"] = [{"addon": a, "url": u} for a, u in launch]
            if bad:
                data["error"] = _failed_start_words(bad, why)
            print(json.dumps(data, indent=2))
        elif not rows:
            # #6608: in a moved folder every add-on is off; say that and the way out
            moved = orch_home.moved_message(root)
            print(moved or "No add-on that is on here runs in the background. Nothing to start.")
        else:
            print(f"Started in {root.name}:")
            w = addons.name_width(r["addon"] for r in rows)
            print("\n".join(_service_line(r, w, here=True) for r in rows))
            print("Stop: orch stop")
            if not service and (hint := restart_hint(root=root)):
                print(hint)
        if service and not args.json:
            print("\n".join(autostart.said(service)))
        if launch and not args.json:
            print("\n".join(f"launch {a}: {u}" for a, u in launch))
        row = next((r for r in rows if services.local_url(r.get("url"))), None)
        url = services.local_url(row.get("url")) if row else None
        args._next_data = {"link": bool(url)}  # the next step names a link only when one was printed
        opens = not args.no_open and not args.print_launch_url and not args.json
        opens = opens and (not one or one in pagelaunch.LAUNCH_SERVERS)  # one by name: only a page of orch
        if url and opens and term.is_terminal(sys.stdout):
            # a person opens the page: the launch token (URL fragment) lets it start a proof session (H1)
            pagelaunch.open_browser(pagelaunch.launch_url(root, row.get("addon"), url))
        if bad and args.json:  # its one JSON document is printed already, with the error in it
            print(f"Refused: {_failed_start_words(bad, why)}", file=sys.stderr)
            args._exit = 2
        elif bad:
            raise Refused(_failed_start_words(bad, why))
    elif args.cmd == "status":
        ws = services.status()
        if (root / ".orch").is_dir():  # this workspace: one row per background add-on, stopped ones too
            here = services.workspace_rows(root)
            if here:
                key = str(root.resolve())
                w = next((x for x in ws if x["workspace"] == key), None)
                if w is None:
                    w = {"workspace": key, "name": root.resolve().name, "addons": []}
                    ws = sorted([*ws, w], key=lambda x: (x["name"].lower(), x["workspace"]))
                w["addons"] = here
        ws = _with_known(ws)
        for w in ws:  # the workspace switcher draws each one with its badge and its own name
            w.update({k: look.read(Path(w["workspace"]))[k] for k in ("icon", "color")})
            w["name"] = config.workspace_name(Path(w["workspace"])) or w["name"]  # else the folder name
        ws.sort(key=lambda x: (x["name"].lower(), x["workspace"]))
        lines = []
        for w in ws:
            lines.append(f"{w['name']}  ({_home_path(w['workspace'])})")
            width = addons.name_width(a["addon"] for a in w["addons"])
            here = (root / ".orch").is_dir() and w["workspace"] == str(root.resolve())
            lines += [_status_line(a, width, here) for a in w["addons"]] or ["  nothing running"]
        if (
            root / ".orch"
        ).is_dir() and not args.json:  # ORCH-4920: do helpers start and does work get merged?
            from orch import standstill

            with contextlib.suppress(Exception):  # an unreadable run record: the rest still shows
                lines += standstill.status_lines(root)
        if (root / ".orch").is_dir() and not args.json:  # git notes for this workspace (a plain line each)
            from orch import cli_config

            lines += cli_config.private_lines(root)
        if not args.json and (bad := addons.consent_problem(root if (root / ".orch").is_dir() else None)):
            lines.append(f"{bad['text']} {bad['fix']}")  # ORCH-5696
        from orch import updateinfo

        if (root / ".orch").is_dir() and not args.json:
            from orch import brake

            rec = brake.paused(root)
            if rec is not None:
                lines.append(brake.paused_words(rec))
            elif (back := brake.resumed(root)) is not None:  # ORCH-2556: a lifted pause names who lifted it
                lines.append(brake.resumed_words(back, root))
            from orch import managerservice

            service = managerservice.status(root)
            if service["state"] == "stopped":  # ORCH-4694: a stopped Manager is said, with the time
                lines.append(service["words"])
        _out(
            args,
            ws,
            ("\n".join(lines) or "Nothing runs in the background. Start it in a workspace: orch start")
            + f"\n{updateinfo.current_label()}",  # which release this is (e.g. "orch 16")
        )
    else:
        if args.all:
            targets = [Path(w["workspace"]) for w in services.status()]
        elif args.workspace:
            targets = [services.find(args.workspace)]
        elif (root / ".orch").is_dir() and not args.pick:
            targets = [root.resolve()]
        else:
            targets = _pick(services.status())
        from orch import runs_live, service_guard

        if args.remove_service and len(targets) != 1:
            raise Refused(
                "Say which workspace: orch stop <folder|name> --remove-service. Nothing was stopped."
            )
        # Check every target before stopping any, including --all and explicit paths.
        for target in targets:
            service_guard.require_change(target, getattr(args, "by", None))
        done = [
            {"workspace": str(t), "addons": _stop_rows(t), "sessions": runs_live.stop_hidden(t)}
            for t in targets
        ]
        if args.remove_service:
            done[0]["service_removed"] = autostart.remove(targets[0])
        for d in done:
            _warn_rows(d["addons"])
        lines = []
        for d in done:
            name = Path(d["workspace"]).name
            names = [r["addon"] for r in d["addons"] if r["stopped"]]
            failed = _failed_rows(d["addons"])
            if names or not failed:
                lines.append(f"Stopped in {name}: " + (", ".join(names) or "nothing was running"))
            lines += [f"Could not stop {r['addon']} in {name}: {r['error']}" for r in failed]
            if "service_removed" in d:
                lines.append(
                    "Service removed: it does not start again after a restart."
                    if d["service_removed"]
                    else "There was no service of orch start --install-service here."
                )
        _out(args, done, "\n".join(lines) or "Nothing was stopped.")
        if any(_failed_rows(d["addons"]) for d in done):
            args._exit = 1  # something may still run: not a clean stop


def _stop_rows(target: Path) -> list[dict]:
    """services.stop for one workspace of orch stop. One whose add-on list cannot be read stops nothing
    (ORCH-5552): a "could not stop" row per process running there, and the other workspaces still stop."""
    bad = addons.list_problem(target)
    if not bad:
        return services.stop(target)
    here = next((w["addons"] for w in services.status() if w["workspace"] == str(target.resolve())), [])
    return [{"addon": a["addon"], "stopped": False, "error": f"{bad['text']} {bad['fix']}"} for a in here]


def _failed_rows(rows: list) -> list:
    """Add-ons whose stop failed (ORCH-3361): they may still run, so orch stop says so and keeps them."""
    return [r for r in rows if not r.get("stopped") and r.get("error")]


def _warn_rows(rows: list) -> None:
    """An add-on's warning for the person (stderr, so --json output stays clean)."""
    said = [w for r in rows for w in (*services.problem_lines(r), r.get("warning")) if w]
    for w in dict.fromkeys(said):
        print(f"Warning: {w}", file=sys.stderr)


def _with_known(ws: list) -> list:
    """Add the person's other known workspaces (consent records) that run nothing, so the switcher can list
    them as "Not running". Only folders that still exist and hold .orch; de-duplicated by resolved path."""
    try:
        known = addons._registered_workspaces(None)
    except Exception:
        return ws
    seen = {str(Path(w["workspace"]).resolve()) for w in ws}
    extra = []
    for p in known:
        if str(p) in seen or not (p / ".orch").is_dir():
            continue
        seen.add(str(p))
        extra.append({"workspace": str(p), "name": p.name, "addons": []})
    return sorted([*ws, *extra], key=lambda x: (x["name"].lower(), x["workspace"])) if extra else ws


def _ticket_name(root: Path, tid: str) -> str:
    from orch import tickets

    try:
        return tickets.load(root, tid).get("key") or tid
    except Exception:  # noqa: BLE001
        return tid


def _not_back_text(root: Path, tid: str, result: dict) -> str:
    """Why a helper's finished work is not in the project folder yet, and the next step (ORCH-2298)."""
    from orch import worktrees

    again = f"orch copy approve {tid}"
    code, reason = result.get("reason_code"), str(result.get("reason") or "").rstrip(".")
    if code == "agent-folder":
        names = [_ticket_name(root, t) for t in worktrees.helpers_in_folder(root)]
        if names:
            who = "the helper on " + names[0] if len(names) == 1 else "the helpers on " + ", ".join(names)
            stop = " and ".join(f"orch run stop {n}" for n in names)
            has = "has" if len(names) == 1 else "have"
            return (
                f"Not brought back yet: {who} still {has} a session open in your project folder (an idle "
                f"one counts). Stop it or wait until it ends: {stop}. Then: {again}"
            )
    if code == "agent":
        n = _ticket_name(root, tid)
        return (
            f"Not brought back yet: the helper on {n} is still working in its separate copy. Wait until "
            f"it ends or stop it: orch run stop {n}. Then: {again}"
        )
    return f"Not brought back yet: {reason or 'something still holds it up'}. When that is sorted: {again}"


def _copy_clean(args, root: Path) -> None:
    from orch import worktrees

    if args.sub == "make":  # ORCH-3008
        from orch import tickets

        tid = tickets.load(root, args.ticket)["id"]
        folder, made, notes = worktrees.make_project_copy(root, tid, args.project)
        _out(
            args,
            {"ticket": tid, "project": args.project, "folder": str(folder), "made": made, "notes": notes},
            (f"Made the copy of {args.project} for {tid}: " if made else f"The copy of {args.project} is: ")
            + f"{folder}\nChange {args.project} only there (branch orch/{tid}); hand it over with a pull "
            "request." + "".join(f"\n{n}" for n in notes),
        )
        return
    if args.sub in ("update", "ask-update"):
        from orch import tickets

        tid = tickets.load(root, args.ticket)["id"]
        message = (worktrees.update_copy if args.sub == "update" else worktrees.ask_update)(root, tid)
        _out(args, {"message": message}, message)
        return
    if args.sub == "review":
        target, tip, paths = worktrees.approval_view(root, args.ticket)
        # Path names are the agent's: each one is shown as one plain line (no newlines, no fake quotes).
        shown = [cardtext.part(p) for p in paths]
        summary = worktrees.control_summary(shown)
        size = worktrees.change_counts(root, tip)
        result = {
            "target": target,
            "tip": tip,
            **({"commits": size[0], "files": size[1]} if size else {}),
            "control_paths": len(paths),
            "paths_hash": target.rsplit(":", 1)[1],
            "paths": shown[:5],
            "paths_summary": summary,
        }
        brings = f"{size[0]} commits, {size[1]} files, " if size else ""
        text = f"Tip {tip}: {brings}{len(paths)} orch or git control paths." + (
            f" {summary}" if summary else ""
        )
        _out(args, result, text)
        return
    if args.sub == "approve" and worktrees.already_back(root, args.ticket):
        # ORCH-2298: orch brought it back by itself meanwhile (what held it up is gone): success, no git error
        name = _ticket_name(root, args.ticket)
        text = f"Already brought back: the work from {name} is in your project folder."
        _out(args, {"state": "merged", "already": True}, text)
        return
    if args.sub == "approve" or (args.sub == "retry" and getattr(args, "approve_tip", None)):
        target, tip, paths = worktrees.approval_view(root, args.ticket)
        count, digest = len(paths), target.rsplit(":", 1)[1]
        size = worktrees.change_counts(root, tip)
        shown = getattr(args, "approve_tip", None)
        if (shown is not None or args.sub == "retry") and (
            shown != tip or args.control_paths != count or args.paths_hash != digest
        ):
            raise Refused("The copy changed after it was shown. Review it again.")
        result = worktrees.approve_copy(root, args.ticket, target)
        if result.get("state") == "waiting":
            text = _not_back_text(root, args.ticket, result)
            if args.sub == "approve":  # ORCH-2298: not brought back is a refusal with its next step
                raise Refused(text)
            _out(args, result, text)  # the page's click: the card stays and shows why
            return
        name = _ticket_name(root, args.ticket)
        _out(args, result, f"Brought back: the work from {name} is in your project folder.")
        return
    if args.sub == "remove-orphaned":
        if not isinstance(args.ws8, str) or not worktrees._WS8.fullmatch(args.ws8):
            raise Refused("That is not a copies folder.")
        notes = worktrees.remove_orphaned(root, args.ws8, args.discard)
        _out(args, {"notes": notes}, "\n".join(notes) or "Removed.")
        return
    if args.sub == "retry":
        if not isinstance(args.ticket, str) or not worktrees._TID.fullmatch(args.ticket):
            raise Refused("That is not a ticket id.")
        notes = worktrees.retry(root, args.ticket)
        _out(args, {"notes": notes}, "\n".join(notes) or "Done.")
        return
    if args.trash:
        worktrees.empty_trash(root)
        return
    if args.background:
        worktrees.sweep(root)
        worktrees.empty_trash(root)
        return
    notes = worktrees.sweep(root)
    u = worktrees.usage(root)
    lines = [
        *notes,
        f"{u['copies']} separate copies are in use." if u["copies"] else "No separate copies left.",
    ]
    for o in u["orphaned"]:
        lines.append(
            f"{o['copies']} copies of a project that is gone or moved: orch copy remove-orphaned {o['ws8']}"
        )
    _out(
        args,
        {k: u[k] for k in ("copies", "bytes", "partial", "orphaned", "changed", "stuck")} | {"notes": notes},
        "\n".join(lines),
    )


def _brake_cmd(args, root: Path) -> None:
    from orch import brake, tickets

    if not (root / ".orch").is_dir():
        raise Refused("This folder is not an orch workspace. Go into one, or run: orch init")
    if args.cmd == "pause":
        rec = brake.pause(root, tickets.current_actor(args.by), getattr(args, "reason", None))
        why = f" ({rec['reason']})" if rec.get("reason") else ""
        _out(
            args,
            {"paused": True, **rec},
            f"Automation paused in this workspace{why}. Nothing starts on its own until you run: orch resume",
        )
    else:
        who = tickets.acting_actor(args.by)  # a helper is named as itself (ORCH-2556)
        brake.refuse_helper_resume(root, who)  # a person's pause is lifted by a person only (ORCH-5171)
        was = brake.resume(root, who)
        _out(
            args,
            {"paused": False, "was_paused": was},
            "Automation is on again in this workspace."
            if was
            else "Automation was not paused. Nothing to do.",
        )


LOGIN_LINE = "Run orch login in your own terminal, or click Open dashboard in the orch menu."


def login_lines(root: Path) -> list[str]:
    """`orch login --status` (ORCH-3032): how people sign in to this workspace, one line per way in, each the
    one thing the person does. Read only: it makes no link and starts nothing. Agents pass the line on word
    for
    word (skill orch-dashboard, "Log me in")."""
    lines = [f"This computer: {LOGIN_LINE[0].lower()}{LOGIN_LINE[1:]}"]
    closed = " ".join(_not_open(root))
    base = pagelaunch.remote_base(root, pagelaunch.LAUNCH_SERVERS[0])  # the page server people sign in to
    relay_door = _relay_door(root)
    if relay_door:  # ORCH-3033: the owner pinned the door through the relay (only said while the relay is on)
        lines.append(
            f"Other devices: open the dashboard's https address and click Sign in with {relay_door}."
            " Your relay admin adds people on the relay admin page (People)."
            " To turn it off: orch relay signin off"
        )
        if closed:
            lines.append(f"Network address: {closed}")
    elif closed:  # never "open <address>" for one that did not open (ORCH-5419)
        lines.append(f"Network address: {base or 'it'} does not open on other devices now. {closed}")
    elif base:
        from orch import signin

        if signin.has_people(root):  # ORCH-3035: the password door is set up
            lines.append(
                f"Network address: open the https address of {base} on the other device and sign in with your"
                " name, password and authenticator code."
            )
        else:
            lines.append(
                f"Network address: open {base} on the other device and sign in with a one-time link:"
                " on a signed-in page, Settings > Sign-in > Create sign-in link."
                " To sign in there with a password and an authenticator app instead: orch login --setup"
            )
    return lines


def _not_open(root: Path) -> list[str]:
    """What the running dashboard says about an address for other computers it could not open (ORCH-5419);
    [] when it is open, off, or no dashboard runs. The process is the one in the dashboard's own record, which
    every way of starting it writes (`orch dashboard restart` leaves orch's list of services as it was)."""
    server = pagelaunch.LAUNCH_SERVERS[0]
    try:
        rec = json.loads((root / ".orch" / "run" / server / "server.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    pid = rec.get("pid") if isinstance(rec, dict) else None
    if not isinstance(pid, int) or pid <= 1 or not services.pid_alive(pid):
        return []
    return services.network_problems(root, server, pid)


def _relay_door(root: Path) -> str | None:
    """The relay's name when people sign in through it here, else None (and nothing about it while the relay
    add-on is off, R1.1)."""
    from orch import signin_relay

    try:
        if "relay" not in addons.active(root) or not signin_relay.door_on(root):
            return None
    except Exception:  # noqa: BLE001 - a broken add-on list or key folder: no relay line
        return None
    return signin_relay.relay_name(root)


def _setup(args, root: Path) -> None:
    """`orch login --setup` (ORCH-3035): a setup link for the first person who signs in with name, password
    and an authenticator code (one use, 10 minutes). Only while nobody is set up; a person only."""
    from orch import signin

    if not (root / ".orch").is_dir():
        raise Refused("This folder is not an orch workspace. Go into one, or run: orch init")
    closed = _not_open(root)
    if closed:  # no link and no address to open while other devices cannot get there (ORCH-5419)
        raise Refused(
            f"No setup link: other devices cannot open the dashboard now. {' '.join(closed)}"
            " Then run orch login --setup again."
        )
    token = signin.setup_link(root)
    base = pagelaunch.remote_base(root, pagelaunch.LAUNCH_SERVERS[0])
    fragment = f"#setup={token}"
    mins = signin.SETUP_LIFE // 60
    if base:
        text = (
            f"Setup link (works once, for {mins} minutes): open it over https, at the address that leads to"
            f" {base}:\n  {base}/{fragment}\n"
            "If that address is an https name in front of this dashboard, use that name with the same part"
            f" after it: {fragment}"
        )
    else:
        text = (
            f"Setup part (works once, for {mins} minutes): {fragment}\n"
            "Open this dashboard's https address on the other device and add it to the end of the address."
            " To let other computers in first: orch dashboard remote on"
        )
    _out(args, {"fragment": fragment, "base": base, "valid_seconds": signin.SETUP_LIFE}, text)


def _login(args, root: Path) -> None:
    """`orch login`: open the dashboard in the person's browser, already signed in (a fresh one-time launch
    token in the address, spent by the page). Starts the background add-ons first when they are not running.
    `--status`: the lines of login_lines. A person only: under an agent tool it says the one line instead."""
    if getattr(args, "setup", False):
        _setup(args, root)
        return
    if args.status:
        lines = login_lines(root)
        _out(args, {"lines": lines}, "\n".join(lines))
        return
    from orch import tickets

    if tickets.helper_tool() is not None and not pagelaunch.is_test_workspace(root):
        raise Refused(f"Only a person can sign in. {LOGIN_LINE}")
    if not (root / ".orch").is_dir():
        raise Refused("This folder is not an orch workspace. Go into one, or run: orch init")
    rows = services.start(root)
    row = next(
        (r for r in rows if r.get("addon") in pagelaunch.LAUNCH_SERVERS and services.local_url(r.get("url"))),
        None,
    )
    if row is None:
        page = pagelaunch.LAUNCH_SERVERS[0]
        if page not in addons.active(root):  # orch status and orch start know of no page either: a circle
            raise Refused(f"The {page} is not turned on in this workspace. Turn it on: orch addon add {page}")
        raise Refused(
            "No page runs in this workspace, so there is nothing to sign in to. See why: orch status"
        )
    url = services.local_url(row.get("url"))
    if not pagelaunch.open_browser(pagelaunch.launch_url(root, row["addon"], url)):
        if pagelaunch.remote_base(root, pagelaunch.LAUNCH_SERVERS[0]) or _relay_door(root):
            raise Refused(
                "No browser could be opened here. To sign in from another device: orch login --status"
            )
        # ORCH-3393: a session with no screen (SSH, a background job), no network address and no relay door:
        # --status has no other way in to offer, so name the step that makes one
        raise Refused(
            "No browser could be opened here (a session without a screen), and only this computer can reach"
            " the dashboard. To open it from another device, let other computers in first:"
            " orch dashboard remote on --port 8791 --name <this computer's name>, then orch login --status"
        )
    _out(args, {"opened": url}, f"Opened the dashboard, signed in: {url}")


def dispatch(args, root: Path) -> bool:
    if args.cmd == "login":
        _login(args, root)
        return True
    if args.cmd == "copy":
        _copy_clean(args, root)
        return True
    if args.cmd in ("pause", "resume"):
        _brake_cmd(args, root)
        return True
    if args.cmd not in ("start", "stop", "restart", "status"):
        return False
    if args.cmd in ("start", "restart"):
        from orch import normalprio

        normalprio.lift_self()  # ORCH-3615: what it starts inherits this process's priority
        with startguard.armed(root, args.json):  # ORCH-6675: never a start that does not come back
            _services_cmd(args, root)
        return True
    _services_cmd(args, root)
    return True
