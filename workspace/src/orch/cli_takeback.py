"""The commands that end something without an answer: `orch ask --take-back`, `orch answer --discard` and
`orch answer --take-back`. Taken out of cli.py, which calls them with its own `out`."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from orch import cli_review, history, relay, tickets
from orch.errors import Refused


def ask_take_back(args: argparse.Namespace, root: Path, by, out) -> None:
    """orch ask --take-back"""
    if (
        args.phone
        or args.option
        or args.recommend
        or args.because is not None
        or args.if_wait is not None
        or args.fact
        or args.idea
        or args.said is not None
        or args.due is not None
        or args.kind
        or args.action
        or args.check
        or (cli_review.has_card_flags(args))
    ):
        raise Refused("--take-back goes with the reason only: orch ask <ticket> --take-back q3 'why'.")
    t, q, changed = tickets.take_back(root, args.id, args.take_back, args.text, by())
    if changed:
        relay.send_taken_back(root, t["id"], q)  # the phones drop the card (only when it was sent there)
    out(
        args,
        q,
        f"Taken back {q['id']}." if changed else f"{q['id']} was already taken back.",
    )


def discard(args: argparse.Namespace, root: Path, out) -> None:
    """orch answer --discard"""
    if args.answer is not None:
        raise Refused("--discard goes without an answer: orch answer <ticket> q3 --discard.")
    # ORCH-5522: a page's Discard names the question as it showed it: one changed since stays open
    given = getattr(args, "question_digest", None)
    if given is not None and not re.fullmatch(r"[0-9a-f]{64}", given):
        raise Refused("This question changed or can't be checked. Ask again.")
    who = tickets.acting_by(args)
    # the one Discard path (the phone's too): the phones drop the card, the helper is told
    t, q, changed = relay.discard_question(root, args.id, args.question, who, expected_question_digest=given)
    out(
        args,
        history.shown_item(root, t, "questions", q),
        f"Discarded {q['id']}. The helper is told; the ticket can move on."
        if changed
        else f"{q['id']} was already discarded.",
    )


def close_allowed(args: argparse.Namespace, root: Path, out) -> None:
    """orch answer --take-back"""
    from orch import runs, sandbox_allow

    if args.answer is not None or args.discard:
        raise Refused("--take-back goes alone: orch answer <ticket> q3 --take-back")
    row = sandbox_allow.close_again(root, args.id, args.question, tickets.acting_by(args))
    said = "The ticket's helper cannot use it any more."
    # ORCH-6766: a folder is fixed when a helper starts, so one that works now keeps it (an address closes)
    if row["kind"] == "folder" and runs.read(root, tickets.load(root, args.id)["id"]):
        said = f"A helper that works right now keeps it until it stops: orch run stop {args.id}"
    out(args, row, f"Took back: {row['what']}. {said}")
