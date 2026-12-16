"""`orch activity`: what happened in this workspace since a time, in plain words, and what happens next as it
happens (--follow). The reader is orch.feed (contracts/feed.md); this module only reads the arguments and
prints. Read-only."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from orch import feed, tickets
from orch.errors import Refused


def add_parsers(sub, common) -> None:
    p = sub.add_parser(
        "activity",
        parents=[common],
        help="what happened in this workspace, also as it happens (read-only)",
        description=(
            "What helpers, people and orch did in this workspace, one plain line each: "
            "helper steps and files, "
            "questions, tickets moved, checks and pull requests, phone notices, who signed in."
        ),
    )
    p.add_argument(
        "--since",
        metavar="TIME",
        help="from when: 2026-12-16T09:00:00Z, 10m, 2h, 3d or today (default: the last hour)",
    )
    p.add_argument("--ticket", metavar="ID", help="only this ticket's lines")
    p.add_argument(
        "--follow", action="store_true", help="keep going: print each new line as it happens (Ctrl+C stops)"
    )


def dispatch(args, root: Path) -> bool:
    if args.cmd != "activity":
        return False
    try:
        since = feed.parse_time(args.since)
    except feed.FeedError as e:
        raise Refused(str(e)) from None
    ticket = tickets.resolve_cli(root, args.ticket, json_output=args.json) if args.ticket else None
    if args.follow:
        _follow(root, since, ticket, args.json)
        return True
    try:
        answer = feed.read(root, since, ticket=ticket)
    except feed.FeedError as e:
        raise Refused(str(e)) from None
    if args.json:
        print(json.dumps(answer, indent=2, ensure_ascii=False))
        return True
    if not answer["events"]:
        print("Nothing happened in that time.")
    for e in answer["events"]:
        print(feed.line(e))
    if answer["more"]:
        print(f"Only the newest {feed.MAX_EVENTS} lines are shown: ask for a shorter time with --since.")
    return True


def _follow(root: Path, since, ticket, as_json: bool) -> None:
    try:
        for item in feed.follow(root, since, ticket=ticket):
            if as_json:  # {"type": "event", "event": {...}} or {"type": "ping", "at": ...}, one per line
                print(feed.dumps(item), flush=True)
            elif item["type"] == "event":
                print(feed.line(item["event"]), flush=True)
    except feed.FeedError as e:
        raise Refused(str(e)) from None
    except KeyboardInterrupt:
        sys.stdout.flush()
