"""`orch needs` and `orch counts`. `orch agents` lives in cli_config.py."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from orch import needs as needs_mod
from orch import nextstep, tickets


def add_parsers(sub, common) -> None:
    x = sub.add_parser("needs", parents=[common], help="what waits for a person")
    # orch's own detached run: asks GitHub about pull requests left open (stuck.py), prints nothing
    x.add_argument("--look-at-pulls", action="store_true", help=argparse.SUPPRESS)
    # orch's own detached run: saves a fresh answer of an add-on that was late (needs.refresh), prints nothing
    x.add_argument("--refresh-addon", metavar="NAME", help=argparse.SUPPRESS)
    x.add_argument(
        "--parked",
        action="store_true",
        help="list what is parked instead: in Backlog with a question, or waiting on a time, a ticket or "
        "something outside. A parked ticket asks nothing until it comes back",
    )
    sub.add_parser(
        "counts", parents=[common], help="the numbers every page shows (needs you, working, blocked)"
    )


def _helpers_now(n: int) -> str:
    if not n:
        return "no helper running right now"
    return f"{n} {'helper' if n == 1 else 'helpers'} running right now"


def _not_started_why(root: Path, c: dict) -> str:
    """ORCH-2967: while the dispatcher is off, Ready tickets never start by themselves; say so next to the
    number, or "no helper running" beside 30 Ready tickets reads as broken."""
    from orch import config, ownpasses, ticketindex

    try:
        if config.dispatcher_on(root):
            if "workflow.dispatcher" not in ownpasses.not_here(root):
                return ""
            return f" ({ownpasses.missing(root)})"
        waiting = set(c.get("not_started") or [])
        ready = sum(
            1 for r in ticketindex.rows(root) if r.get("id") in waiting and r.get("status") == "ready"
        )
    except Exception:  # noqa: BLE001 - the numbers never stall on a bad file
        return ""
    if not ready:
        return ""
    return (
        f" ({ready} in To do; the dispatcher is off: tickets start only when someone starts them, "
        "or turn it on: orch config set workflow.dispatcher on)"
    )


def _counts_text(c: dict, why_not_started: str = "") -> str:
    n, p = c["needs_you"], lambda k, one, many: f"{k} {one if k == 1 else many}"
    return "\n".join(
        [
            f"Needs you: {n['count']} ({p(n['questions'], 'question', 'questions')}, "
            f"{p(n['results'], 'result to review', 'results to review')}"
            + (
                f", {p(n['failed'], 'helper that could not start', 'helpers that could not start')}"
                if n.get("failed")
                else ""
            )
            + (f", {n['stopped']} stopped short" if n.get("stopped") else "")
            + ")",
            f"In progress: {len(c.get('in_progress') or [])} ({_helpers_now(c.get('running', 0))})",
            f"Not started: {len(c.get('not_started') or [])}{why_not_started}",
            # owner, ORCH-2626: one word, Blocked; ORCH-3401: the one Blocked count (a stopped login too)
            f"Blocked: {(c.get('blocked') or {}).get('count', c['stuck'])}",
        ]
    )


def _line(r: dict, keys: dict[str, str]) -> str:
    who = keys.get(r["ticket"], r["ticket"]) if r["ticket"] else r["source"]
    pad = " " * 14
    ans = r.get("answer")
    stale = "  (not up to date)" if r.get("stale") else ""
    # A ticket question: one line to answer it, never a choice filled in for the person.
    if ans and r["ticket"]:
        opts = "  [" + " | ".join(ans.get("labels") or ans["options"]) + "]" if ans.get("options") else ""
        how = f'{pad}you answer: orch answer {who} {ans["question"]} "<your choice>"'
        if ans.get("draft"):  # `orch answer` refuses a draft card: only a person picks it, on the review page
            how = f"{pad}you pick this draft on the review page: orch review"
        return f"  {who:<10}  Question: {r['text']}{opts}{stale}\n{how}"
    extra = ""
    if ans and ans["options"]:
        extra = "  [" + " | ".join(ans.get("labels") or ans["options"]) + "]"
    elif r.get("cli"):
        extra = f"  ({r['cli']})"
    if r.get("kind") == "addon:not-running":
        # ORCH-2149: "core  factory: factory is not running" named the core for an add-on and the add-on twice
        return f"  {'add-on':<10}  {r['text']}{extra}{stale}"
    # a text that begins with its title says it once ("web does not answer: web does not answer", ORCH-6674)
    said = r["text"] if r["title"] and r["text"].startswith(r["title"]) else f"{r['title']}: {r['text']}"
    return f"  {who:<10}  {said}{extra}{stale}"


def _person_line(item: dict, t: dict) -> str:
    """ORCH-2140: a result to review or a helper that could not start, the rest of the needs-you number."""
    who, pad = t.get("key") or t["id"], " " * 14
    if item.get("start"):
        return (
            f"  {who:<10}  Helper could not start: {t.get('title', who)}\n"
            f"{pad}try again: orch run start {who}"
        )
    first = next((x.strip() for x in str(t.get("summary") or "").splitlines() if x.strip()), "")
    what = first or t.get("title", who)
    return (
        f"  {who:<10}  Result to review: {what[:200]}\n"
        f"{pad}looks good: orch ticket status {who} done\n"
        f'{pad}send back: orch ticket changes {who} "<what should change>"'
    )


def _person_rows(root: Path, rows: list[dict]) -> list[tuple[dict, dict]]:
    """The needs-you items `orch counts` counts that are no needs row: a result to review and a helper that
    could not start (the same items, by the same rule, as counts.needs_you), with their tickets."""
    from orch import counts, history, ticketindex

    def keep(r: dict) -> bool:
        w = r.get("waiting_on") or {}
        return r.get("status") == "review" or (r.get("status") == "waiting" and w.get("start") is True)

    try:
        shown = history.shown_json(root, ticketindex.load_where(root, keep))
        items = counts.needs_you(shown, counts.quiet(root, shown), rows)["items"]
    except Exception:  # noqa: BLE001 - a listing never stalls on a bad file
        return []
    by = {t["id"]: t for t in shown}
    return [(i, by[i["ticket"]]) for i in items if not i["question"] and not i.get("stopped")]


def _keys(root: Path, rows: list[dict]) -> dict[str, str]:
    """Each row's ticket id -> the key a person reads (MPU-2); the id when it has none. From the ticket index
    (inside the pass it is already in memory): reading every listed ticket's file once more for its key was
    600 file reads at 10,000 tickets (ORCH-2398). Only a ticket the index does not hold is read."""
    from orch import ticketindex

    try:
        known = {r["id"]: r.get("key") for r in ticketindex.rows(root, include_hidden=True)}
    except Exception:  # noqa: BLE001 - no usable index: every key from its file, as before
        known = {}
    out = {}
    for tid in {r["ticket"] for r in rows if r.get("ticket")}:
        if tid in known:
            out[tid] = known[tid] or tid
            continue
        try:
            out[tid] = tickets.load(root, tid).get("key") or tid
        except Exception:  # a listing never stalls on a bad file
            out[tid] = tid
    return out


def _parked_text(rows: list[dict]) -> str:
    """`orch needs --parked`: each parked ticket with its reason and the one line that brings it back."""
    if not rows:
        return "Nothing is parked."
    pad, out = " " * 14, [f"Parked ({len(rows)})"]
    for r in rows:
        held = f" ({r['questions']} open {'question' if r['questions'] == 1 else 'questions'})"
        out.append(f"  {r['key']:<10}  {r['title']}: {r['reason']}{held if r['questions'] else ''}")
        out.append(f"{pad}bring it back: {r['cli']}")
    return "\n".join(out)


def dispatch(args, root: Path) -> bool:
    if args.cmd == "counts":
        from orch import counts

        c = counts.now(root)
        nextstep.remember(args, c)
        print(
            json.dumps(c, indent=2, ensure_ascii=False)
            if args.json
            else "\n".join(
                [_counts_text(c, _not_started_why(root, c)), *(b["text"] for b in c["broken_files"])]
            )
        )
        return True
    if args.cmd != "needs":
        return False
    if args.look_at_pulls:
        from orch import history, stuck

        stuck.look(root, history.shown_json(root, tickets.list_all(root)))
        return True
    if args.refresh_addon:
        needs_mod.refresh(root, args.refresh_addon)
        return True
    from orch import parked, ticketindex

    if args.parked:
        rows = parked.rows(root)
        nextstep.remember(args, {"parked": len(rows)})
        print(json.dumps(rows, indent=2, ensure_ascii=False) if args.json else _parked_text(rows))
        return True
    # one read-only pass: the ticket files are looked at once, not once per list (ORCH-2289: the rows, the
    # shown fields and the results to review each stat'ed all 10,000 files again)
    with ticketindex.reuse():
        rows = needs_mod.needs(root)
        if args.json:
            nextstep.remember(args, rows)
            print(json.dumps(rows, indent=2, ensure_ascii=False))
            return True
        more = _person_rows(root, rows)
        nextstep.remember(args, {"rows": rows, "more": len(more)})
        rest = len(parked.rows(root))
        if not rows and not more:
            print("Nothing needs you.")
        else:
            print(f"Needs you ({len(rows) + len(more)})")
            keys = _keys(root, rows)
            print("\n".join([*(_line(r, keys) for r in rows), *(_person_line(i, t) for i, t in more)]))
        if rest:  # ORCH-2431: nothing is lost, one line says where the parked ones are
            print(f"{rest} parked, not listed here: orch needs --parked")
        for b in tickets.broken_files(root):  # ORCH-5108: never left out silently
            print(b["text"])
    return True
