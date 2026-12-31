"""`orch logins`: does every tool login, connection and key a helper needs here still work (health.py)?

Runs every check now, keeps the result for the dashboard and the phone, and prints one plain sentence per
thing. Only states, end times and ticket names are printed; never anything a tool said (R5.2).
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from pathlib import Path

from orch import health, history, net, nextstep, renew, tickets
from orch.errors import Refused

NONE_SET = "Nothing here tells orch whether it works."


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    print(json.dumps(data, indent=2, ensure_ascii=False) if args.json else text)


def add_parsers(sub, common) -> None:
    # hidden from help until the owner has chosen the words (ORCH-43); the dashboard and phone use it
    p = sub.add_parser("logins", parents=[common], help=argparse.SUPPRESS)
    acts = p.add_subparsers(dest="logins_action")
    r = acts.add_parser(
        "renew", parents=[common], help="sign in again to one tool"
    )  # ORCH-46: the tool's own sign-in
    r.add_argument("name")
    how = r.add_mutually_exclusive_group()
    how.add_argument("--code", metavar="-", help=argparse.SUPPRESS)  # '-' = the code on stdin (never argv)
    how.add_argument("--status", action="store_true", help=argparse.SUPPRESS)
    how.add_argument("--cancel", action="store_true", help=argparse.SUPPRESS)
    how.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)  # the background worker
    k = acts.add_parser(
        "replace", parents=[common], help="give a key its new value (read from stdin)"
    )  # a key: new value on stdin
    k.add_argument("name")
    # ORCH-48: a workspace's own check for any other tool, one entry (health.add_recipe)
    a = acts.add_parser("add", parents=[common], help="check the sign-in of one more tool")
    a.add_argument("name")
    a.add_argument("--command", required=True, dest="check_command", help=argparse.SUPPRESS)
    a.add_argument("--label", help=argparse.SUPPRESS)
    a.add_argument("--works", help=argparse.SUPPRESS)
    a.add_argument("--ends", help=argparse.SUPPRESS)
    a.add_argument("--kind", choices=health.KINDS, help=argparse.SUPPRESS)
    a.add_argument("--key", help=argparse.SUPPRESS)
    a.add_argument("--how", help=argparse.SUPPRESS)
    a.add_argument("--sign-in", dest="sign_in", help=argparse.SUPPRESS)  # the terminal command (ORCH-218)
    d = acts.add_parser("remove", parents=[common], help="stop checking a tool's sign-in")
    d.add_argument("name")
    # ORCH-529: the background run checks only what is due (each check keeps its own interval)
    p.add_argument("--due-only", action="store_true", dest="due_only", help=argparse.SUPPRESS)


def line(r: dict) -> str:
    """One plain sentence per row of health.overview."""
    label = r["label"]
    kind = r.get("kind") or "login"  # older saved results have no kind: they were all logins
    # "Printer login" already says what it is: never "The Printer login login works." (ORCH-6531)
    named = label if label.lower().endswith(" " + kind) else f"{label} {kind}"
    when = net.when(r["ends_at"]) if r["ends_at"] else ""
    n = len(r["stops"])
    on = "; ".join(f"{t['key']} {t['title']}".strip() for t in r["stops"])
    work = f"{n} ticket{'' if n == 1 else 's'}: {on}"
    how = f" {health.how_words(r)}" if health.how_words(r) and not r.get("renew") else ""
    if health.never_signed_in(r):  # ORCH-3402: it never worked here, so nothing "ran out"
        text = f"{label} is not signed in yet."
        text += f" The helper cannot go on with {work}." if n else ""
        text += " No new work starts until you sign in." if r["chosen"] else "" if how else " Sign in."
        return text + how
    if r["state"] == "renew":
        text = f"The {named} ran out {when}." if when else f"The {named} no longer works."
        text += f" The helper cannot go on with {work}." if n else ""
        text += " No new work starts until it is renewed." if r["chosen"] else "" if how else " Renew it."
        return text + how
    if r["state"] == "soon":
        text = f"The {named} runs out {when}." + (f" The helper then stops on {work}." if n else "")
        return text + how
    if r["state"] == "works":
        return f"The {named} works until {when}." if when else f"The {named} works."
    if r["state"] == "unchecked":  # ORCH-3154: nobody knows, so it is never "cannot be reached"
        return f"The {named} was not checked. {r.get('how') or health.UNCHECKED_HOW}"
    if r.get("approve") == "broken":
        return f"{label}: {r.get('how') or 'the check file cannot be read.'}"
    if r.get("approve"):
        return f"{label} waits until you approve it: run {r.get('sign_in') or 'orch checks list'}"
    return f"{label} did not answer, so orch cannot tell whether its {kind} works."


RENEW_SAYS = {
    "none": "No sign-in was started for this login.",
    "starting": "The sign-in is starting.",
    "link": "Open this link and sign in: {link}\nIf the page shows a code, paste it in the Renew window.",
    "checking": "orch is checking the login.",
    "done": "The login is renewed.",
    "failed": "The sign-in did not finish. Press Renew to try again.",
    "stopped": "The sign-in was closed.",
}


AGAIN = "The tool did not take that code. Copy the whole code from the sign-in page and paste it again."


def renew_line(st: dict) -> str:
    if st.get("state") == "link" and st.get("again"):
        return AGAIN
    text = RENEW_SAYS.get(st.get("state"), RENEW_SAYS["failed"]).format(
        link=st.get("link") or "", name=st.get("name") or ""
    )
    if st.get("state") == "done" and st.get("went_on"):
        text += " Helpers go on with " + ", ".join(st["went_on"]) + "."
    return text


def _stdin_line() -> str:
    return sys.stdin.read(4096).strip()


def dispatch(args, root: Path) -> bool:
    if args.cmd != "logins":
        return False
    action = getattr(args, "logins_action", None)
    if action == "renew":
        if args.worker:
            raise SystemExit(renew.work(root, args.name))
        by = tickets.acting_by(args)  # renew.person_only: only with the dashboard's one-time grant
        if args.code is not None:
            renew.person_only(root, by)  # before anything is read
            if args.code != "-":
                raise Refused("The code goes on stdin, never on the command line: --code -")
            st = renew.code(root, args.name, _stdin_line(), by=by)
        elif args.status:
            st = renew.status(root, args.name, by=by)
        elif args.cancel:
            st = renew.cancel(root, args.name, by=by)
        else:
            st = renew.start(root, args.name, by=by)
        _out(args, st, renew_line(st))
        return True
    if action == "add":
        try:
            command = shlex.split(args.check_command)
        except ValueError:
            command = []
        doc = {"label": args.label, "command": command, "works": args.works, "ends": args.ends}
        doc |= {"kind": args.kind, "key": args.key, "how": args.how, "sign_in": args.sign_in}
        r = health.add_recipe(root, args.name, doc, by=tickets.acting_by(args))
        _out(
            args, {"added": r["name"], "label": r["label"]}, f"orch now checks {r['label']} with the others."
        )
        return True
    if action == "remove":
        gone = health.remove_recipe(root, args.name, by=tickets.acting_by(args))
        text = f"orch no longer checks {args.name}." if gone else f"There is no own check called {args.name}."
        _out(args, {"removed": args.name if gone else None}, text)
        return True
    if action == "replace":
        by = tickets.acting_by(args)
        renew.person_only(root, by)  # before the value is read
        value = sys.stdin.read(65537)
        res = renew.replace_key(root, args.name, value, by=by)
        ok = res["state"] in ("works", "soon")
        text = "The new key is in and works." if ok else "The new key is in, but the check still fails."
        if res.get("went_on"):
            text += " Helpers go on with " + ", ".join(res["went_on"]) + "."
        _out(args, res, text)
        return True
    doc = health.check(root, due_only=bool(getattr(args, "due_only", False)))
    text = "\n".join(line(r) for r in doc["items"]) or NONE_SET
    _out(args, doc, text + (f"\n{doc['notice']}" if doc.get("notice") else ""))
    return True
