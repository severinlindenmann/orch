"""Serve, open, and manage the workspace's background Insights page."""

import argparse
import errno
import json
import signal
import sys
import webbrowser
from pathlib import Path

from . import service
from .server import DEFAULT_PORT, make_server, warm


def find_workspace(start):
    path = start.resolve()
    return next((p for p in (path, *path.parents) if (p / ".orch").is_dir()), None)


def _serve(args, root):
    try:
        server = make_server(root, args.port)
    except OSError as error:
        if not args.auto_port:
            if error.errno != errno.EADDRINUSE:
                raise
            raise RuntimeError(
                f"Port {args.port} is in use: the Insights page may already run here, or another program has it. "
                "Open the page: orch insights open. Another port: orch insights serve --port <number>"
            ) from None
        server = make_server(root, 0)
    if args.ready_file:
        service.write_ready(Path(args.ready_file), server.server_address[1])
    warm(root)  # the page's slow reads, once, so the first open finds answers (ORCH-3584)

    def term(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, term)
    print(f"Insights: {service.url(server.server_address[1])}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _manage(args, root):
    if args.cmd in ("start", "open"):
        current = service.start(root)
        url = service.url(current["port"])
        data = {"running": True, "pid": current["pid"], "url": url}
        message = url
        if args.cmd == "open" and not args.no_open:
            webbrowser.open(url)
    elif args.cmd == "stop":
        result = service.stop(root)
        data, message = {"stopped": result == "stopped", "note": result}, f"Insights: {result}."
    else:
        current = service.running(root, slow_ok=True)
        data = {"running": bool(current)}
        if current:
            data.update(pid=current["pid"], url=service.url(current["port"]))
        busy = bool(current and current.get("slow"))
        if busy:
            data["busy"] = True
        message = f"Insights: {data['url']}" if current else "Insights is not running."
        if busy:
            message = "Insights is busy and does not answer. Try again, or first: orch insights stop"
    print(json.dumps(data) if args.json else message)
    return 1 if args.cmd == "status" and not data["running"] else 0


def _needs(args, root):
    from .needs import from_env

    try:
        rows = from_env(root)
    except Exception:  # noqa: BLE001 - a failing check-up read is "nothing to show", never an error
        rows = []
    print(
        json.dumps(rows)
        if args.json
        else "\n".join(f"{r['title']}: {r['text']}" for r in rows) or "Nothing needs you here."
    )
    return 0


def _week(args, root):
    """`orch insights week`: the last 7 days from ticket history; --json is the answer the page reads."""
    from . import weekly

    try:
        answer = weekly.collect(root)
    except Exception:  # noqa: BLE001 - an unreadable ticket store is said in one line, never a trace
        print(json.dumps({"error": weekly.ERROR}) if args.json else weekly.ERROR + " Run `orch doctor`.")
        return 2
    print(json.dumps(answer, ensure_ascii=False) if args.json else weekly.text(weekly.view(answer)))
    return 0


def _checkup(args, root):
    """`orch insights checkup <verb>` and `orch insights propose`: the same code the dashboard calls (via this CLI)."""
    from . import checkup_core as cc

    try:
        if args.cmd == "propose" and args.done:
            res = cc.done(root)
        elif args.cmd == "propose":
            try:
                draft = json.loads(args.draft if args.draft is not None else sys.stdin.read(1_000_000))
            except ValueError:
                raise cc.CheckupError("The proposal is not valid JSON.", "invalid") from None
            res = cc.propose(root, draft)
        else:
            verb = args.verb
            res = {
                "start": lambda: cc.start(root),
                "list": lambda: cc.listing(root),
                "show": lambda: cc.show(root, args.id),
                "test": lambda: cc.run_test(root, args.id),
                "accept": lambda: cc.accept(root, args.id),
                "rollback": lambda: cc.rollback(root, args.id),
                "reject": lambda: cc.reject(root, args.id),
                "weekly": lambda: cc.weekly(root, args.state == "on"),
            }[verb]()
    except cc.CheckupError as e:
        res, error = None, e
    except OSError:  # a read-only or locked .orch/insights folder: a plain refusal, never a traceback
        res = None
        error = cc.CheckupError(
            "The .orch/insights folder cannot be written; make it writable and try again.", "not_available"
        )
    except ValueError:  # an unreadable file there; never reported as a bad proposal
        res = None
        error = cc.CheckupError(
            "A file in .orch/insights cannot be read; check it and try again.", "not_available"
        )
    if res is None:
        print(json.dumps({"error": str(error), "code": error.code}) if args.json else f"Refused: {error}")
        return 2
    print(
        json.dumps(res, ensure_ascii=False, separators=(",", ":")) if args.json else json.dumps(res, indent=2)
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="orch insights", description="What your helpers used.")
    parser.add_argument("--dir", default=".")
    commands = parser.add_subparsers(dest="cmd")
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--auto-port", action="store_true", help=argparse.SUPPRESS)
    serve.add_argument("--ready-file", help=argparse.SUPPRESS)
    check = commands.add_parser("checkup", help="the weekly check-up").add_subparsers(
        dest="verb", required=True
    )
    for verb in ("start", "list"):
        check.add_parser(verb).add_argument("--json", action="store_true")
    for verb in ("show", "test", "accept", "rollback", "reject"):
        c = check.add_parser(verb)
        c.add_argument("id")
        c.add_argument("--json", action="store_true")
    w = check.add_parser("weekly")
    w.add_argument("state", choices=("on", "off"))
    w.add_argument("--json", action="store_true")
    pr = commands.add_parser("propose", help="a check-up run sends one proposal (JSON)")
    what = pr.add_mutually_exclusive_group()
    what.add_argument("--draft")
    what.add_argument(
        "--done", action="store_true", help="the check is finished, also with nothing to propose"
    )
    pr.add_argument("--json", action="store_true")
    week = commands.add_parser("week", help="the last 7 days: tickets done, blocked now, time to done")
    week.add_argument("--json", action="store_true")
    needs = commands.add_parser("needs", help="rows for `orch needs`")
    needs.add_argument("--json", action="store_true")
    for name in ("start", "stop", "status", "open"):
        command = commands.add_parser(name)
        command.add_argument("--json", action="store_true")
        if name == "open":
            command.add_argument("--no-open", action="store_true")
    args = parser.parse_args(argv)
    root = find_workspace(Path(args.dir))
    if root is None:
        print("No orch workspace here (no .orch/ folder). Run `orch init` first.", file=sys.stderr)
        return 2
    if args.cmd is None:
        args = parser.parse_args(["--dir", str(root), "serve"])
    if args.cmd in ("checkup", "propose"):
        return _checkup(args, root)
    if args.cmd == "needs":
        return _needs(args, root)
    if args.cmd == "week":
        return _week(args, root)
    try:
        return _serve(args, root) if args.cmd == "serve" else _manage(args, root)
    except (RuntimeError, OSError) as error:
        if isinstance(error, OSError):  # a full disk or quota: the start file answers it (ORCH-5423)
            from orch.errors import disk_full

            if disk_full(error):
                raise
        if getattr(args, "json", False):
            print(json.dumps({"error": str(error)}))
        else:
            print(str(error), file=sys.stderr)
        return 2
