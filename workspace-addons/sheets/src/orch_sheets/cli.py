"""`orch sheets`: the Sheets page (start, stop, status, open, serve).

The commands that read and write cells for helpers (list, new, get, set, range, history) come with ORCH-3170;
`chart` (bars by category, line over time, the proof picture) is in chart_cmd.py (ORCH-3171)."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import webbrowser
from pathlib import Path

from . import commands as sheet_commands
from . import service
from .server import DEFAULT_PORT, make_server


def find_workspace(start: Path) -> Path | None:
    path = start.resolve()
    return next((p for p in (path, *path.parents) if (p / ".orch").is_dir()), None)


def _serve(args, root: Path) -> int:
    try:
        server = make_server(root, args.port)
    except OSError:
        if not args.auto_port:
            raise
        server = make_server(root, 0)
    if args.ready_file:
        service.write_ready(Path(args.ready_file), server.server_address[1])

    def term(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, term)
    print(f"Sheets: {service.url(server.server_address[1])}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _manage(args, root: Path) -> int:
    if args.cmd in ("start", "open"):
        cur = service.start(root)
        url = service.url(cur["port"])
        data, message = {"running": True, "pid": cur["pid"], "url": url}, url
        if args.cmd == "open" and not args.no_open:
            webbrowser.open(url)
    elif args.cmd == "stop":
        result = service.stop(root)
        data, message = {"stopped": result == "stopped", "note": result}, f"Sheets: {result}."
    else:
        cur = service.running(root)
        data = {"running": bool(cur)}
        if cur:
            data.update(pid=cur["pid"], url=service.url(cur["port"]))
        message = f"Sheets: {data['url']}" if cur else "Sheets is not running."
    print(json.dumps(data) if args.json else message)
    if not args.json:
        if data.get("url"):
            print(f"Next: open the sheets at {data['url']}")
        else:
            print("Next: open Sheets with orch sheets open")
    return 1 if args.cmd == "status" and not data["running"] else 0


def _link(args, root: Path) -> int:
    from . import orchcli, store

    try:
        res = store.link_ticket(root, args.sheet, args.ticket)
    except FileNotFoundError:
        msg = f"No sheet {args.sheet!r} here. See the sheets on the Sheets page (orch sheets open)."
    except (ValueError, orchcli.Refused) as e:
        msg = str(e)
    else:
        print(json.dumps(res) if args.json else f"Sheet {res['sheet']} is on {res['key']} now.")
        if not args.json:
            print(f"Next: open it from the ticket: orch ticket show {res['key']}")
        return 0
    print(json.dumps({"error": msg}) if args.json else msg, file=sys.stdout if args.json else sys.stderr)
    return 2


def _chart(args, root: Path) -> int:
    from . import chart, chart_cmd

    try:
        code, answer = chart_cmd.run(args, root)
    except chart.ChartError as e:
        print(f"Refused: {e}", file=sys.stderr)
        return 2
    print(json.dumps(answer) if args.json else chart_cmd.human(answer))
    return code


def build_parser() -> tuple[argparse.ArgumentParser, argparse._SubParsersAction]:
    parser = argparse.ArgumentParser(
        prog="orch sheets", description="Excel files you and the helpers work on."
    )
    parser.add_argument("--dir", default=os.environ.get("ORCH_ROOT") or ".")
    commands = parser.add_subparsers(dest="cmd")
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--auto-port", action="store_true", help=argparse.SUPPRESS)
    serve.add_argument("--ready-file", help=argparse.SUPPRESS)
    ln = commands.add_parser(
        "link", help="put a sheet on a ticket: an Open button and a reference on the ticket"
    )
    ln.add_argument("ticket")
    ln.add_argument("sheet", help="the sheet's id as the Sheets page shows it in its address (travel-budget)")
    ln.add_argument("--json", action="store_true")
    from . import chart_cmd

    chart_cmd.add_parser(commands)
    for name in ("start", "stop", "status", "open"):
        c = commands.add_parser(name, help=f"{name} the Sheets page")
        c.add_argument("--json", action="store_true")
        if name == "open":
            c.add_argument("--no-open", action="store_true")
    sheet_commands.add_parsers(
        commands
    )  # list, new, get, set, range, history (ORCH-3170); share, unshare, pull (ORCH-3173)
    return parser, commands


def main(argv=None) -> int:
    parser, _ = build_parser()
    args = parser.parse_args(argv)
    root = find_workspace(Path(args.dir))
    if root is None:
        print("No orch workspace here (no .orch/ folder). Run `orch init` first.", file=sys.stderr)
        return 2
    if args.cmd is None:
        parser.print_help()
        return 0
    if args.cmd == "link":
        return _link(args, root)
    if args.cmd in sheet_commands.COMMANDS:
        return sheet_commands.run(root, args)
    if args.cmd == "chart":
        return _chart(args, root)
    try:
        return _serve(args, root) if args.cmd == "serve" else _manage(args, root)
    except (RuntimeError, OSError) as error:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(error)}))
        else:
            print(str(error), file=sys.stderr)
        return 2
