"""`orch files`: search every file in the workspace by name or by what is written in it, and run the Files page."""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import signal
import sqlite3
import sys
import time
from pathlib import Path

from orch.plainargs import PlainParser

from . import index, service
from .server import DEFAULT_PORT, make_server

SEARCH_TEXT_SECONDS = 3.0  # the very first search reads at most this long of the files' text
SEARCH_WAIT = (
    3.0  # later ones wait at most this long for the check for changed files, which then goes on by itself
)


def find_workspace(start: Path) -> Path | None:
    path = start.resolve()
    return next((p for p in (path, *path.parents) if (p / ".orch").is_dir()), None)


def _serve(args, root: Path) -> int:
    try:
        server = make_server(root, args.port)
    except OSError as error:
        if not args.auto_port:
            if error.errno != errno.EADDRINUSE:
                raise
            raise RuntimeError(
                f"Port {args.port} is in use: the Files page may already run here, or another program has it. "
                "Open the page: orch files open. Another port: orch files serve --port <number>"
            ) from None
        server = make_server(root, 0)
    if args.ready_file:
        service.write_ready(Path(args.ready_file), server.server_address[1])

    def term(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, term)
    print(f"Files: {service.url(server.server_address[1])}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.indexer.stop.set()
        server.server_close()
    return 0


def _dashboard_page(root: Path) -> str:
    """The Files page in the dashboard: it is behind the sign-in, so the page's own address shows no files."""
    from orch import pagelaunch

    base, why = pagelaunch.dashboard_url(root, "Files")
    if base is None:
        raise RuntimeError(why)
    return f"{base}/#addon/files"


def _open_browser(root: Path, url: str) -> None:
    from orch import pagelaunch, term

    # a person at a terminal is signed in by the one-time token; anyone else gets the dashboard's own sign-in
    pagelaunch.open_browser(
        pagelaunch.launch_url(root, "dashboard", url) if term.is_terminal(sys.stdout) else url
    )


def _manage(args, root: Path) -> int:
    if args.cmd in ("start", "open"):
        page = (
            _dashboard_page(root) if args.cmd == "open" else None
        )  # no dashboard: said before anything starts
        cur = service.start(root)
        url = page or service.url(cur["port"])
        data, message = {"running": True, "pid": cur["pid"], "url": url}, url
        if args.cmd == "open" and not args.no_open:
            _open_browser(root, url)
    elif args.cmd == "stop":
        result = service.stop(root)
        data, message = {"stopped": result == "stopped", "note": result}, f"Files: {result}."
    else:
        cur = service.running(root, slow_ok=True)
        data = {"running": bool(cur)}
        if cur:
            data.update(pid=cur["pid"], url=service.url(cur["port"]))
        busy = bool(cur and cur.get("slow"))
        if busy:
            data["busy"] = True
        message = f"Files: {data['url']}" if cur else "Files is not running."
        if busy:
            message = "Files is busy and does not answer. Try again, or first: orch files stop"
    print(json.dumps(data) if args.json else message)
    if not args.json:
        if data.get("busy"):
            print("Next: try again in a moment with orch files status")
        elif data.get("url"):
            print(
                f"Next: browse the files at {data['url']}"
                if args.cmd == "open"
                else "Next: browse the files with orch files open"
            )
        else:
            print("Next: open Files with orch files open")
    return 1 if args.cmd == "status" and not data["running"] else 0


def _when(ts: int) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _search(args, root: Path) -> int:
    words = " ".join(args.words).strip()
    if not words:
        print('Say what to look for: orch files search "<words>"', file=sys.stderr)
        return 2
    fresh = args.no_refresh or _look_for_changes(root)
    res = index.search(root, words, args.limit)
    res["checking"] = not fresh  # the check for changed files goes on: the newest files may be missing here
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if not res["items"]:
        print(f'Nothing found for "{words}".')
    for it in res["items"]:
        where = f"  (ticket {it['ticket']})" if it["ticket"] else ""
        print(f"{it['path']}{where}  ·  {it['word']}  ·  {_when(it['changed'])}")
        if it.get("line"):
            print(f"    {it['line']}")
    tail = f"{len(res['items'])} found among {res['total']:,} files in {res['ms']} ms"
    if res["unread"]:
        tail += f"; the text of {res['unread']:,} files is still being read"
    print(tail + ".")
    if res["checking"]:
        print("orch still looks for new and changed files. Is a new file missing? Search again in a moment.")
    if res["items"]:
        print("Next: open a matching file in the workspace.")
    elif res["unread"]:
        print("Next: finish reading the files with orch files index, then search again.")
    else:
        print('Next: try another word with orch files search "<word>".')
    return 0


def _look_for_changes(root: Path) -> bool:
    """Bring the index up to date before a search, for at most SEARCH_WAIT: on a big workspace whose folders are no
    longer in the computer's memory the check took 21 to 46 s, the search itself 0.02 s (ORCH-4755). True when every
    file is listed as it is now; False when the check goes on in the background and the index answers as it was."""
    asked = time.time()
    if not index.status(root)["ready"]:  # the very first search: there is nothing to answer from yet
        index.refresh(root, text_seconds=SEARCH_TEXT_SECONDS)
        return True
    if not service.refresh_in_background(
        root
    ):  # enough background work already: here, unless another one does it
        try:
            index.refresh(root, text_seconds=SEARCH_TEXT_SECONDS, wait=SEARCH_WAIT)
        except index.Busy:
            return False
        return True
    end = time.monotonic() + SEARCH_WAIT
    while True:
        names, texts = index.checked_since(root, asked)
        if texts or time.monotonic() > end:
            return names
        time.sleep(0.05)


def _index(args, root: Path) -> int:
    pr = index.refresh(root)
    st = index.status(root)
    data = {**pr.as_dict(), "index_bytes": index.size_on_disk(root), "ready": st["ready"]}
    if args.json:
        print(json.dumps(data))
    else:
        print(
            f"{pr.total:,} files; {pr.changed:,} new or changed, {pr.removed:,} gone, "
            f"text read of {pr.read:,}, in {pr.seconds} s."
        )
        print('Next: find a file with orch files search "<word>".')
    return 0


def _hand(e: Exception, parser: argparse.ArgumentParser, argv: list[str] | None) -> None:
    """The core counts this refusal with its words and its command (#6821)."""
    with contextlib.suppress(Exception):
        from orch import refusals

        refusals.hand(e, parser, argv)


def main(argv=None) -> int:
    parser = PlainParser(prog="orch files", description="Every file in this workspace, found fast.")
    parser.add_argument("--dir", default=os.environ.get("ORCH_ROOT") or ".")
    commands = parser.add_subparsers(dest="cmd")
    s = commands.add_parser("search", help="find files by name or by what is written in them")
    s.add_argument("words", nargs="+")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument(
        "--no-refresh", action="store_true", help="use the index as it is (no check for changed files)"
    )
    s.add_argument("--json", action="store_true")
    i = commands.add_parser("index", help="bring the search index up to date now (all text)")
    i.add_argument("--json", action="store_true")
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    serve.add_argument("--auto-port", action="store_true", help=argparse.SUPPRESS)
    serve.add_argument("--ready-file", help=argparse.SUPPRESS)
    for name in ("start", "stop", "status", "open"):
        c = commands.add_parser(name)
        c.add_argument("--json", action="store_true")
        if name == "open":
            c.add_argument("--no-open", action="store_true")
    args = parser.parse_args(argv)
    root = find_workspace(Path(args.dir))
    if root is None:
        print("No orch workspace here (no .orch/ folder). Run `orch init` first.", file=sys.stderr)
        return 2
    if args.cmd is None:
        parser.print_help()
        return 0
    if args.cmd in ("search", "index") and not index.has_fts5():
        msg = "Files cannot search with this Python (SQLite FTS5 is missing); search in your file manager instead."
        print(json.dumps({"error": msg}) if getattr(args, "json", False) else msg, file=sys.stdout)
        return 2
    try:
        if args.cmd == "search":
            return _search(args, root)
        if args.cmd == "index":
            return _index(args, root)
        return _serve(args, root) if args.cmd == "serve" else _manage(args, root)
    except (RuntimeError, OSError, sqlite3.OperationalError) as error:
        if isinstance(error, OSError):  # a full disk or quota: the start file answers it (ORCH-5423)
            from orch.errors import disk_full

            if disk_full(error):
                raise
        said = str(error)
        if said == "database or disk is full":  # SQLite's own error: the start file answers it too
            raise OSError(errno.ENOSPC, said) from None
        if isinstance(error, sqlite3.OperationalError):  # a full disk can end in this one too
            if said != "disk I/O error":
                raise
            said = (
                "Files could not write its search list: the disk is probably full. Free some disk space (empty "
                "the trash, delete large files you no longer need), then try again."
            )
        _hand(error, parser, argv)
        if getattr(args, "json", False):
            print(json.dumps({"error": said}))
        else:
            print(said, file=sys.stderr)
        return 2
