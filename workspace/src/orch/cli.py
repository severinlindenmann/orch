"""orch command line: argument parsing and plain-words output only."""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import re
import sys
from pathlib import Path

from orch import is_record_hook
from orch.errors import Refused, disk_full
from orch.lazy import lazy

# ORCH-2929: each module loads on first use, so a command pays only for what it runs (python -X importtime)
addons = lazy("orch.addons")
cardkinds = lazy("orch.cardkinds")
cli_clients = lazy("orch.cli_clients")
cli_review = lazy("orch.cli_review")
diag = lazy("orch.diag")
diag_incident = lazy("orch.diag_incident")
fields = lazy("orch.fields")
helptext = lazy("orch.helptext")
history = lazy("orch.history")
macheld = lazy("orch.macheld")
net = lazy("orch.net")
nextstep = lazy("orch.nextstep")
onesend = lazy("orch.onesend")
ownerpick = lazy("orch.ownerpick")
people = lazy("orch.people")
refs = lazy("orch.refs")
refusals = lazy("orch.refusals")
relay = lazy("orch.relay")
review = lazy("orch.review")
runs_live = lazy("orch.runs_live")
services = lazy("orch.services")
term = lazy("orch.term")
tickets = lazy("orch.tickets")
workcheck = lazy("orch.workcheck")
init_mod = lazy("orch.init")

MAX_CHECK_FILES = 10  # files one `orch check done` may attach

_noted = False


def _windows() -> bool:
    return os.name == "nt"


def _clear_root_lines() -> list[tuple[str, str]]:
    """(label, line) that clear ORCH_ROOT in this window only. Windows has two shells and orch can not tell
    which one started it, so both are named; other systems get the one POSIX line."""
    if _windows():
        return [("PowerShell", "Remove-Item Env:ORCH_ROOT"), ("Command Prompt", "set ORCH_ROOT=")]
    return [("Terminal", "unset ORCH_ROOT")]


def _hint() -> str:
    ways = ", ".join(f"{label}: {line}" for label, line in _clear_root_lines())
    return f"Clear ORCH_ROOT in this window only ({ways}), or point it at a folder with .orch in it."


def _other_root(here: Path) -> str:
    """When the folder this ran in is a workspace of its own: that it was left alone, and the line that works
    there (a helper's ORCH_ROOT sent its commands in another workspace to its own one, ORCH-4460)."""
    if not (here / ".orch").is_dir():
        return ""
    if _windows():
        ways = ", ".join(f"{label}: {line}" for label, line in _clear_root_lines())
        how = f"clear ORCH_ROOT in this window first ({ways})"
    else:
        how = "start the command with env -u ORCH_ROOT, for example: env -u ORCH_ROOT orch ticket list"
    return (
        f"\n  The workspace in {here} was not read or changed: ORCH_ROOT is set by whoever started this "
        f"terminal or helper, and it wins over the folder you are in.\n  To work in {here}: {how}"
    )


def _env_root() -> Path | None:
    """ORCH_ROOT, when set and not empty (an empty value counts as unset): the workspace of whoever started
    this process (an agent in a copy of the folder must write to the real tickets). Strict: absolute, an
    existing folder with .orch/ in it, symlinks resolved; anything else is refused, never a silent fall back
    to walking up (that could write a second, stale store)."""
    raw = os.environ.get("ORCH_ROOT")
    if not raw:
        return None
    p = Path(raw)
    if not p.is_absolute():
        raise Refused(f"ORCH_ROOT must be a full folder path, not '{raw}'. {_hint()} Nothing was changed.")
    try:
        p = p.resolve(strict=True)
    except (OSError, RuntimeError):
        raise Refused(
            f"ORCH_ROOT points to a folder that cannot be opened: {raw}. {_hint()} Nothing was changed."
        ) from None
    if not p.is_dir() or not (p / ".orch").is_dir():
        raise Refused(
            f"ORCH_ROOT points to a folder without orch in it: {raw}. {_hint()} Nothing was changed."
        )
    return p


def _walk_up() -> Path:
    """Only .orch/ marks a workspace: many agent tools make an .agents/ folder, often in the home folder, and
    a ticket must never land there (ORCH-4888)."""
    cwd = Path.cwd().resolve()
    return next((p for p in (cwd, *cwd.parents) if (p / ".orch").is_dir()), cwd)


def _needs_setup(root: Path) -> bool:
    """No `orch init` here yet: a ticket made now would leave a workspace without the skill (ORCH-4888)."""
    return not (root / ".orch").is_dir()


def _config_writes(args) -> bool:
    """An `orch config` line that saves something: without `orch init` it would leave a folder with only
    .orch/config.toml in it, half a workspace (ORCH-5341). The reading lines (get, changes, propose,
    ask-when show) still answer."""
    if args.cmd != "config":
        return False
    return args.sub in ("set", "agent") or (args.sub == "ask-when" and args.action != "show")


def _makes_space(args) -> bool:
    """`orch space new`: a space made before `orch init` left half a workspace too (ORCH-4984)."""
    return args.cmd == "space" and getattr(args, "space_cmd", None) == "new"


def _find_root() -> Path:
    """The workspace root, always resolved (parent and child must agree on the string): ORCH_ROOT when set,
    else the nearest folder upwards with .orch/, else the current folder."""
    global _noted
    env = _env_root()
    if env is None:
        return _walk_up()
    if not _noted:  # a stale export in a shell sends every command to that workspace: say so once
        _noted = True
        here = _walk_up()
        if here != env and not any(c in (here, *here.parents) for c in _copies_folders()):
            print(f"Note: ORCH_ROOT sends this to {env}, not to {here}.{_other_root(here)}", file=sys.stderr)
    return env


_DIR_WORDS = ("--dir", "--di", "--d")


def _addon_dir_root(rest: list[str], root: Path) -> Path:
    """The workspace an add-on command names with its own --dir (before a lone `--`), when that folder is a
    workspace (it has .orch/); else `root`. Without it, `orch dashboard --dir <ws> status` run outside the
    folder said the add-on was not on, although the add-on itself would have used <ws> (report
    r-1206-1524-t_n7ktu3)."""
    head = rest[: rest.index("--")] if "--" in rest else rest
    found = None
    for i, a in enumerate(head):
        # the add-ons' parsers take a short form too (--di <ws>): the checks must see the same workspace
        # the add-on will use (ORCH-5414)
        name, eq, value = a.partition("=")
        if name not in _DIR_WORDS:
            continue
        if eq:
            found = value
        elif i + 1 < len(head):
            found = head[i + 1]
    if not found:
        return root
    try:
        d = Path(found).expanduser().resolve()
    except (OSError, RuntimeError):
        return root
    # a folder inside a workspace is that workspace (some add-ons search upwards for .orch/)
    return next((p for p in (d, *d.parents) if (p / ".orch").is_dir()), root)


def _one_folder(rest: list[str], root: Path) -> list[str]:
    """An add-on's line with the --dir in front of its command as the one full path that was checked
    (_addon_dir_root). The program runs in the workspace, not where the person typed: a relative folder
    would be another one there (ORCH-5506). A --dir behind the command alone is the command's own."""
    head = rest[: rest.index("--")] if "--" in rest else rest
    at = [i for i, a in enumerate(head) if a.partition("=")[0] in _DIR_WORDS]
    if not at or any(not a.startswith("-") for a in head[: at[0]]):
        return rest
    if len(at) > 1:
        raise Refused("Give --dir once: the folder of one workspace, in front of the command.")
    i = at[0]
    _, eq, value = head[i].partition("=")
    after = i + 1 if eq else i + 2
    value = value if eq else "".join(head[i + 1 : after])
    if not value:
        return rest  # the add-on says what is missing
    try:
        d = Path(value).expanduser().resolve()
    except (OSError, RuntimeError):
        return rest
    if root.resolve() in (d, *d.parents):
        d = root.resolve()
    return [*rest[:i], "--dir", str(d), *rest[after:]]


def _copies_folders() -> list[Path]:
    """Where orch's copies live (addons.copies_base), and where they lived until 14 Nov 2026."""
    return [
        *addons.copies_candidates(include_real=True),
        *(h / "worktrees" for h in addons.home_candidates(include_real=True)),
    ]


def _out(args, data, text: str) -> None:
    if args.json:
        data = history.shown_json(history.args_root(args), data)
    nextstep.remember(args, data)
    try:
        if not args.json:
            print(text)
        elif isinstance(data, dict) and str(data.get("schema", "")).startswith("orch.addon-view/"):
            # a view is read by the dashboard, which takes at most 256 KB: no indent (halves the size)
            print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(data, indent=2, ensure_ascii=False))
        sys.stdout.flush()
    except OSError as e:
        if not _reader_left(e):  # a full disk behind `> file`: the output is lost, main says so (ORCH-5641)
            raise
        # the reader is gone: nobody wants the output; end quietly (ORCH-2927)
        with contextlib.suppress(OSError, ValueError):
            sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def _reader_left(e: OSError) -> bool:
    """A closed pipe behind stdout. Windows shows it as an invalid argument or handle, not a broken pipe."""
    return isinstance(e, BrokenPipeError) or (os.name == "nt" and e.errno in (errno.EINVAL, errno.EBADF))


def _tid(t: dict) -> str:
    return t["id"]


def _progress(t: dict) -> str:
    s = t.get("steps")
    if "checklist" not in t and isinstance(s, dict):  # a ticket index row: the step counts, no step list
        if not s.get("total"):
            return ""
        return (
            f"{s['done']} done, {s['wont']} won't do"
            if s.get("wont")
            else f"{s['done']} of {s['total']} done"
        )
    return tickets.progress_text(t)


def _stands_word(t: dict, held_by: dict | None = None) -> str:
    """What the status alone does not say (ORCH-4985): built and waiting for the merge, a pull request
    that needs work, a wait that cannot end. The rule is orch.standing's, as on the Tickets page."""
    if held_by:
        return f"cannot start: {held_by.get('key') or held_by.get('title')} is in Backlog"
    f = t.get("stands") or {}
    if f.get("built"):
        return "built, waits for the merge"
    if f.get("trouble"):
        return "pull request needs work: " + {"conflict": "a conflict"}.get(f["trouble"], "failed checks")
    return ""


def _places_line(root: Path, ts: list[dict], everything: list[dict]) -> str:
    """The last line of the text list: how many open tickets stand where, in the words of the Tickets page."""
    from collections import Counter

    from orch import parked, runs, runs_live, standing

    status_of = parked.lookup(everything)
    # only what standing.place asks: a place in line changes the answer of a built ticket alone, a helper that
    # of a ready or active one (at 10,000 tickets the whole line opened 4,500 files: twice the time)
    built = {t["id"] for t in ts if (t.get("stands") or {}).get("built")}
    line = {tid for tid, _ in runs_live.waiting_line(root, only=built)} if built else set()
    may = {t["id"] for t in ts if t["status"] in ("ready", "active")}
    live = {
        r["ticket"]
        for r in runs_live.records(root)
        if r["ticket"] in may
        and runs.snapshot(root, rec=r).state != "dead"
        and not tickets.is_general(root, r["ticket"])
    }

    def busy(t: dict) -> bool:
        return t["id"] in live

    n = Counter(
        standing.place(t, busy(t), t["id"] in line and runs_live.by_hand(root, t["id"]), status_of)
        for t in ts
        if not t.get("release")  # a release is the heading of its tickets, not work of its own
    )
    return " · ".join(f"{word} {n[k]}" for k, word in standing.PLACES.items() if n[k])


def _line(t: dict, held_by: dict | None = None) -> str:
    kind = ["Release"] if t.get("release") else ["Epic"] if t.get("epic") else []  # ORCH-906
    bits = kind + [tickets.status_word(t)] + ([_progress(t)] if _progress(t) else [])
    if tickets.priority(t) != "normal":
        bits.append(f"{tickets.priority(t)} priority")  # ORCH-813
    if due := tickets.due_label(t.get("due"), t["status"]):
        bits.append(due)  # only a due with a time shows in the list; a day-only due stays as it was
    if quiet := tickets.quiet_label(t.get("quiet_since")):
        bits.append(quiet)  # G2: only `ticket list` sets quiet_since
    if stands := _stands_word(t, held_by):
        bits.append(stands)
    return (f"{t['key']}  " if t.get("key") else "") + f"{t['title']}  ({', '.join(bits)})  [{t['id']}]"


def _picked_text(args, ts: list[dict], txt: str) -> str:
    """`orch ticket list --search/--waiting/--blocked` with no hit says so (nextstep says where to look)."""
    if ts:
        return txt
    words = (args.search or "").strip()
    if words:
        return f'No tickets match "{words}".'
    return "No tickets wait on a person." if args.waiting else "No tickets wait on something else."


def _ago(iso: str) -> str:
    import datetime as dt

    try:
        secs = (
            dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        ).total_seconds()
    except (ValueError, AttributeError):
        return "a while ago"
    return f"{int(secs // 3600)} h ago" if secs >= 3600 else f"{max(int(secs // 60), 1)} min ago"


def _short(ev: dict) -> str:
    t, ref = ev.get("type"), str(ev.get("ref", ""))
    if t == "commit":
        return ref[:7]
    if t == "command":
        return f"{ref} · {ev['text']}" if ev.get("text") else ref
    if t == "file" or ev.get("title"):
        return tickets.proof_label(ev)
    return ref if len(ref) <= 80 else ref[:77] + "..."


def _chip(root: Path | None, ev: dict) -> str:
    text = _short(ev)
    if ev.get("type") == "file" and root is not None and not tickets.proof_present(root, ev):
        text = (ev.get("title") or tickets.proof_label({**ev, "text": ""})) + " (file on another computer)"
    elif ev.get("type") == "file" and ev.get("text") and ev.get("title"):
        text = f"{ev['title']} (file, {ev['text']})"
    return text


def _who_added(t: dict, c: dict, ev: dict) -> str:
    """`t` is a SHOWN ticket (history.shown_ticket): unproven synced evidence is the sync role there."""
    return "● You" if history.evidence_author(t, c, ev) == "person" else "○ Helper says"


def _check_lines(root: Path | None, t: dict, c: dict, open_q: list[dict]) -> list[str]:
    q = next((q for q in open_q if c["id"] in tickets.checks_of(q)), None)
    wont = bool(c.get("wont_do"))
    mark = "✓" if c["done"] else ("–" if wont else ("◐" if c.get("state") == "doing" else "○"))
    line = f"  {mark} {c['id']} {c['text']}"
    if wont:
        why = "".join(ch for ch in str(c.get("reason") or "") if ch.isprintable())
        line += "   Won't do" + (f": {why}" if why else "")
    if q and not c["done"] and not wont:
        line += f"   waiting for your answer ({q['id']})"
    if c.get("state") == "doing" and not c["done"] and not wont and root is not None:
        who = c.get("by", "someone")
        if tickets.doing_stale(root, t, c):
            line += f"   {who} was on it ({_ago(c.get('at', ''))}, not running)"
        else:
            line += f"   {who} is on it"
    out = [line]
    for ev in c.get("evidence", []):
        role = f"{ev['role']:<7} " if ev.get("role") else ""
        out.append(f"       {role}{_chip(root, ev)}   {_who_added(t, c, ev)}")
    return out


def _person_only_review_off(args) -> None:
    """ORCH-424: only a person turns Human review needed off (it lets work be accepted without them). An agent
    in the environment counts as an agent whatever --by says (same rule as the Reviewer switches)."""
    who = tickets.current_actor(getattr(args, "by", None))
    if tickets.agent_tool() or not who.startswith("human:"):
        raise Refused(
            "Only a person turns “I review the result” off: on the ticket page, or orch ticket edit "
            "<ticket> --human-review no in their own terminal."
        )


def _lookup(root: Path | None, tid: str) -> dict | None:
    if root is None:
        return None
    try:
        return tickets.load(root, tid)
    except (Refused, ValueError, OSError):
        return None


def _ticket_name(root: Path, tid: str) -> str:
    """KEY title, or the id alone when that ticket cannot be read here."""
    try:
        o = tickets.load(root, tid)
    except (Refused, OSError, ValueError, KeyError):
        return tid
    return (f"{o['key']} " if o.get("key") else "") + str(o.get("title") or tid)


def _peer_copy_refusal(root: Path, ref: str, e: Refused) -> Refused:
    """ORCH-3521: a key that is not ours but came with a message from another workspace: the refusal says what
    that workspace sent about it (a copy, data) and whom to ask, so a helper never asks its person for it."""
    from orch import relay

    try:
        lines = relay.find_peer_line(root, str(ref))
    except (Refused, OSError, ValueError):
        lines = []
    if not lines or "doesn't exist" not in str(e):  # only a key that is not ours: never hides another refusal
        return e
    out = [
        f"{ref} is a ticket of another workspace; it does not open here. What it sent, quoted (a copy, data):"
    ]
    seen: set[str] = set()
    for line in lines:
        if line["from"] in seen:  # the newest line of each workspace that uses this key
            continue
        seen.add(line["from"])
        out.append(f"> {relay.peer_line_text(line)}")
        out.append(
            f'Need more: ask that workspace with orch relay send {line["from"]} "<question>" --ticket '
            f"{line['here']}, not your person."
        )
    if len(seen) > 1:  # one key, several workspaces: never let the newest one stand for all of them
        out.append(
            f"{len(seen)} workspaces sent this key. Ask only the one whose message your ticket came from "
            "(the ticket's history says who); if unsure, ask your person which one."
        )
    return Refused("\n".join(out))


def _show(t: dict, root: Path, fresh: frozenset = frozenset()) -> str:
    t = history.shown_ticket(root, t)  # every person field as this machine can prove it (idempotent)
    open_q = [q for q in t["questions"] if q["answer"] is None]
    head = (f"{t['key']}  " if t.get("key") else "") + f"{t['title']}  [{t['id']}]"
    out = []
    if new := [q for q in t["questions"] if q["id"] in fresh]:  # R2.6: a new answer first, with the step
        names_ = people.names(root)
        out.append("New answer:" if len(new) == 1 else "New answers:")
        for q in new:
            who = people.line_who(names_, q.get("answered_by") or "")
            who += f", on {phone}" if (phone := tickets.answered_device(q)) else ""
            out.append(f"  {q['id']}: {q.get('text') or ''} - {q['answer']} ({who})")
        out.append(f"Next step: {nextstep.work_on(t, t['id'], root)}\n")
    out.append(head)
    if t.get("summary"):
        out.append(t["summary"])
    d, n = tickets.checks_done(t)
    out.append(f"Status: {tickets.status_word(t)}" + (f" - {_progress(t)}" if _progress(t) else ""))
    if t["status"] == "dropped" and t.get("superseded_by"):
        out.append(f"Replaced by: {_ticket_name(root, t['superseded_by'])}")
    prep = tickets.prepare_state(root, t)  # Save without starting (ORCH-738)
    if prep:
        out.append(prep["words"] + (f": {prep['why']}" if prep.get("why") else ""))
    if n and d == n:
        out.append(
            f"✓ All done · {_progress(t)}"
            if tickets.checks_split(t)[1] == 0
            else f"✓ All resolved · {_progress(t)}"
        )
    proof = tickets.proof_state(t, root)
    failed = [c for c in t.get("checklist") or [] if proof["per_item"].get(c.get("id")) == "failed"]
    named = "".join(f" ({c['id']}: {c.get('text', '')})" for c in failed[:3])
    out.append(f"Evidence: {proof['line']}{named}")
    extra = [f"Owner: {t['owner']}"] if t.get("owner") else []
    if tickets.priority(t) != "normal":
        extra.append(f"Priority: {tickets.priority(t)}")  # ORCH-813
    if tickets.kept_open(t):
        extra.append("Kept open")  # ORCH-2581
    if tickets.pinned(t):
        extra.append("Pinned")  # ORCH-6227
    if t.get("due"):
        extra.append(tickets.due_label(t["due"], t["status"]) or f"Due: {t['due']}")
    from orch import modelpick

    if modelpick.label(t):
        reason = modelpick.why(t)
        extra.append(f"Model: {modelpick.label(t)}" + (f": {reason}" if reason else ""))
    if tickets.kind(t):  # ORCH-645
        extra.append(f"Kind: {tickets.KINDS[tickets.kind(t)]}")
    extra.append("I review the result: " + ("yes" if tickets.human_review(t) else "no"))  # ORCH-424
    if extra:
        out.append("  ".join(extra))
    if t.get("note"):
        out.append(f"Note: {t['note']}")
    if t.get("done_when"):
        out.append(f"Done when: {t['done_when']}")
    if t.get("estimate"):
        out.append(f"Estimate: {tickets.estimate_words(t['estimate'])}")
    out.extend(tickets.prepare_lines(t, root))
    if t.get("status") == "done" and t.get("outcome"):
        for k, label in (("changed", "Changed"), ("why", "Why"), ("not_included", "Not included")):
            if t["outcome"].get(k):
                out.append(f"{label}: {t['outcome'][k]}")
    if t.get("release"):
        out.append("Release: the epics and tickets under it ship together")
    elif t.get("epic"):  # ORCH-906: an epic says so too, as a release does
        out.append("Epic: its sub-tickets are the work; a run goes through them in order")
    if t.get("parent"):
        p = _lookup(root, t["parent"])
        out.append(
            f"Sub-ticket of: {p['title']} ({p['id']})"
            if p
            else f"Sub-ticket of: {t['parent']} (parent missing)"
        )
    if t.get("space") and root is not None:  # ORCH-4222
        from orch import spaces

        out.append(f"Space: {spaces.join_words(root, t['space'])} ({t['space']})")
    if root is not None:
        from orch import ticketindex  # the index rows, not every ticket file (ORCH-1622)

        cc = ticketindex.children_counts(ticketindex.rows(root)).get(t["id"]) or ticketindex.no_children()
        if cc["total"]:
            out.append(f"Sub-tickets: {cc['closed']} of {cc['total']} closed")
    if t.get("waiting_on"):
        w = t["waiting_on"]
        if w["kind"] == "time":
            out.append(f"Waiting until: {net.when(w['until'])}")
        elif w["kind"] == "ticket":
            b = _lookup(root, w["ref"])
            out.append(
                f"Blocked by: {b['title']} ({b.get('key') or b['id']}, {tickets.status_word(b)})"
                if b
                else f"Blocked by: {w['ref']}"
            )
        elif w["kind"] == "pr":
            out.append(f"Waiting for: pull request {w['ref']} to be merged")
        elif w["kind"] == "tickets":  # ORCH-4302: an epic
            out.append(
                "Waiting for: its sub-tickets; it moves to Review by itself when the last one is finished"
            )
        else:
            out.append(
                "Waiting for: " + ("an answer" if w["kind"] == "question" else f"{w['kind']} {w['ref']}")
            )
        if root is not None:
            from orch import startwhen

            if line := startwhen.start_line(root, t):  # ORCH-5105: no promise when nothing starts it
                out.append(line)
    more = [w for w in tickets.waits_of(t) if w != t.get("waiting_on")]
    if more:  # ORCH-4656: every other wait it keeps (any one wakes it)
        lead = "Also waiting " if t.get("status") == "waiting" else "Waits again after this run "
        out.append(lead + "; ".join(tickets.wait_words(w, root) for w in more))
    if root is not None:
        from orch import cli_run

        if said := cli_run.line_words(root, t):  # ORCH-5430: a start that waits for a free helper place
            out.append(said)
    if open_q:
        out.append("\nNeeds an answer:")
        for q in open_q:
            opts = f" ({' / '.join(q['options'])})" if q["options"] else ""
            rec = f" - suggested: {q['recommended']}" if q["recommended"] else ""
            out.append(f"  {q['text']}{opts}{rec}  [{q['id']}]")
    if t["checklist"]:
        out.append("\nChecklist:")
        for c in t["checklist"]:
            out += _check_lines(root, t, c, open_q)
    if block := review.applies_now_block(t, root):
        out.append("\n" + block.rstrip("\n"))
    names_ = people.names(root)  # person ids -> names (people list on); empty otherwise
    for q in (x for x in t["questions"] if x["answer"] is not None):
        if (gone := tickets.taken_back_text(q)) is not None:
            out.append(f"  Taken back {q['id']}: {q['text']} - {gone[len(tickets.TAKEN_BACK) :]}")
        else:
            who = people.line_who(names_, q.get("answered_by") or "")
            who += f", on {phone}" if (phone := tickets.answered_device(q)) else ""
            out.append(f"  Answered {q['id']}: {q['text']} - {q['answer']} ({who})")
    rows = refs.all_refs(root, t)
    if rows:
        kinds = refs.active_kinds(root)
        out.append("\nLinks:")
        for n, ln in rows:
            d = refs.describe(ln, kinds, root)
            st = f" ({d['status']})" if d["status"] else ""
            out.append(f"  {n}  {d['type']}: {d['title']}{st}  {refs.one_line(refs.target(ln), 300)}")
    if root is not None:
        from orch import relay_view

        if sent := relay_view.sent_lines(root, t["id"]):  # ORCH-4711: nothing without a message sent
            out.append("\nSent to other workspaces:")
            out += [f"  {ln}" for ln in sent]
    if shown_lines := history.lines(root, t):
        out.append("\nRecent:")
        out += [
            f"  {net.when(h['at'])}  {people.line_who(names_, h['by'], h.get('person'))}: "
            f"{tickets.history_line(h['text'], t['checklist'])}"
            for h in shown_lines[-3:]
        ]
    return "\n".join(out)


def _tree(all_: list[dict], t: dict, prefix: str = "", seen: frozenset = frozenset()) -> list[str]:
    kids = tickets.children_of(all_, t["id"])
    out = []
    for i, k in enumerate(kids):
        last = i == len(kids) - 1
        closed = k["status"] in tickets.CLOSED
        mark = "✓" if closed else ("○" if k["status"] in ("open", "ready") else "◐")
        state = ""
        if not closed:
            asks = any(q["answer"] is None for q in k["questions"])
            state = "   " + (
                "waiting for your answer" if k["status"] == "waiting" and asks else tickets.status_word(k)
            )
        out.append(f"{prefix}{'└─' if last else '├─'} {mark} {k['title']}{state}")
        if k["id"] not in seen:
            out += _tree(all_, k, prefix + ("   " if last else "│  "), seen | {t["id"]})
    return out


CORE_EXT = {"relay"}  # ext keys the core itself writes (relay-created tickets)


_SHOWN_EXT: dict[str, tuple[float, object, frozenset[str]]] = {}
SHOWN_EXT_SECONDS = 2.0  # one listing asks once: addons.active reads the registry and consents (ORCH-518)


def _switch_stamp(root: Path) -> object:
    try:
        st = os.stat(addons.activation_path(root))
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns, st.st_ino)


def visible_ext(root: Path) -> frozenset[str]:
    """The ext keys shown here: the add-ons that are on, and the core's own. Kept for SHOWN_EXT_SECONDS while
    the workspace's add-on switch file is unchanged, so a listing of 10,000 tickets reads the add-on registry
    and consents once instead of once per ticket (65 s at 10,000). It only hides fields: an add-on turned on
    from another process shows its fields at most SHOWN_EXT_SECONDS later."""
    import time

    key, now, stamp = str(root), time.monotonic(), _switch_stamp(root)
    hit = _SHOWN_EXT.get(key)
    if hit is not None and 0 <= now - hit[0] < SHOWN_EXT_SECONDS and hit[1] == stamp:
        return hit[2]
    on = frozenset(set(addons.active(root)) | CORE_EXT)
    _SHOWN_EXT[key] = (now, stamp, on)
    return on


def visible(root: Path, t: dict) -> dict:
    """Ticket data as the CLI shows it: ext keys of add-ons that are not on stay in the file, hidden."""
    ext = t.get("ext")
    if not ext:
        return t
    on = visible_ext(root)
    return {**t, "ext": {k: v for k, v in ext.items() if k in on}}


_PLACEHOLDERS = {"share", "chat", "private"}  # hidden until built
ADVANCED_TOP = {
    "rules",
    "wait",
    "log",
    "answer",
    "ref",
    "ext",
    "tokens",
    "changes",
    "github",
    "manager",
    "session",
    "triage",
    "checks",  # ORCH-529: --help-all only
    "skill",  # ORCH-532: for helpers and scripts
    "tools",  # ORCH-589: --help-all only (updates are a person's choice in Settings)
    "run",  # ORCH-1877: --help-all only
    "inbox",  # ORCH-4001: --help-all only (people use the Inbox page)
    "space",  # ORCH-4222: --help-all only (people will use the Spaces page)
    "activity",  # ORCH-4231: --help-all only (people will use the Pulse page)
    "mcp",  # ORCH-4405: --help-all only (people use the Skills page)
    "lock",  # ORCH-4723: --help-all only (helpers use it, from the skill)
    "agents",
    "config",
}
ADVANCED_SUB = {"relay": {"allow"}}


_EXAMPLES = {
    "orch ticket new": 'A ticket needs a title, for example: orch ticket new "Fix the login"',
    "orch check add": 'A task needs a ticket and text, for example: orch check add ABC-1 "Write the text"',
    "orch check done": 'Say which ticket and task, e.g.: orch check done ABC-1 c1 --note "what you did"',
    "orch ticket show": "Say which ticket, for example: orch ticket show ABC-1. List them: orch ticket list",
    "orch relay send": 'Say who and what, for example: orch relay send "Design" "The report is ready"',
}


# `orch` alone: the four commands to start with (ORCH-4900); the full list is in --help
START_WORDS = """\
orch keeps your work in tickets. Start with one of these:
  orch init                 set up this folder
  orch ticket new "<title>" write a ticket
  orch needs                what waits for you
  orch login                open the dashboard
All commands: orch --help
"""


class _Parser(argparse.ArgumentParser):
    """Plain-words usage errors instead of argparse's own text. No abbreviated options (`--tok` for
    `--token`): a hand-off must see every secret option by its full name (H1)."""

    _reached = None  # the parser of the last command read: `orch ticket show` when that is what was typed

    def __init__(self, *a, **kw):
        kw.setdefault("allow_abbrev", False)
        super().__init__(*a, **kw)

    def parse_known_args(self, args=None, namespace=None):
        _Parser._reached = self  # the top parser first, then each command below it as argparse walks down
        return super().parse_known_args(args, namespace)

    def add_subparsers(self, **kw):
        # ORCH-5296: a command's parser names its subcommand as it likes (sub, space_cmd, checks_action);
        # the name goes on the parsed line, so the checks every command passes read it (service_guard)
        if len(self.prog.split()) == 2 and kw.get("dest"):  # `orch <command>`: its first level only
            self.set_defaults(sub_dest=kw["dest"])
        return super().add_subparsers(**kw)

    def error(self, message):
        import re

        if message.startswith("unrecognized arguments:") and isinstance(_Parser._reached, _Parser):
            # argparse reports an extra word through the top parser: name the help of the command itself
            self.exit(2, f"{message}. Run {_Parser._reached.prog} --help.\n")
        m = re.search(r"invalid choice: '([^']*)'", message)
        quoted = r"""('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""  # the value as argparse quotes it (repr)
        opt = re.search(r"^argument (-[^\s:/]+): invalid choice: " + quoted, message)
        if opt:  # a wrong value for an option, e.g. --status, is not a command either
            import ast

            flag, value = opt.group(1), ast.literal_eval(opt.group(2))
            choices = next((a.choices for a in self._actions if flag in a.option_strings), None) or ()
            names = ", ".join(map(str, choices))
            if tuple(choices) == tickets.STATUSES:  # the dashboard's words map one to one to these
                stored = {w.lower(): s for s, w in tickets.STATUS_WORDS.items()}.get(value.lower())
                word = tickets.STATUS_WORDS.get(stored)
                tip = f"\nThe dashboard says {word} for {stored}: {self.prog} {flag} {stored}"
                tip = tip if stored else ""
                self.exit(2, f'"{value}" is not a status to filter by. Choose one of: {names}.{tip}\n')
            self.exit(2, f'"{value}" is not a value for {flag}. Choose one of: {names}.\n')
        if m:
            if self.prog == "orch ticket status":  # a status is a value, not a command
                names = ", ".join(tickets.STATUSES)
                self.exit(2, f'"{m.group(1)}" is not a ticket status. Choose one of: {names}.\n')
            named = re.match(r"argument ([^:]+): invalid choice", message)
            sp = next((a for a in self._actions if isinstance(a, argparse._SubParsersAction)), None)
            if named and (sp is None or named.group(1) not in (sp.dest, sp.metavar)):
                # a fixed-choice value of this command (orch ticket kind <id> <name>), not a command
                takes = next(
                    (a.choices for a in self._actions if named.group(1) in (a.dest, a.metavar) and a.choices),
                    (),
                )
                names = ", ".join(map(str, takes))
                self.exit(2, f'"{m.group(1)}" is not a value for {self.prog}. Choose one of: {names}.\n')
            what = self.prog + " command" if self.prog != "orch" else "orch command"
            self.exit(2, f'"{m.group(1)}" is not an {what}. Run {self.prog} --help.\n')
        if self.prog in _EXAMPLES and "arguments are required: " in message:  # only when one is missing
            self.exit(2, _EXAMPLES[self.prog] + "\n")
        m = re.search(r"required: (.*)", message)
        sp = next((a for a in self._actions if isinstance(a, argparse._SubParsersAction)), None)
        if m and sp is not None and m.group(1) in (sp.dest, sp.metavar):  # a command is missing, not a value
            if self.prog == "orch":
                self.exit(2, START_WORDS)
            seen: set[int] = set()  # an alias names the same command once
            hidden = getattr(sp, "_hidden", set())
            names = ", ".join(
                n for n, c in sp.choices.items() if n not in hidden and not (id(c) in seen or seen.add(id(c)))
            )
            self.exit(
                2, f"Say what to do: {self.prog} <command>, one of: {names}.\nMore help: {self.prog} --help\n"
            )
        if m:
            usage = self.format_usage().replace("usage: ", "").strip()
            self.exit(2, f"Missing {m.group(1)}. Usage: {usage}\nMore help: {self.prog} --help\n")
        self.exit(2, f"{message}. Run {self.prog} --help.\n")


def _drop_hidden(parser: argparse.ArgumentParser) -> None:
    """argparse prints a subcommand added with help=SUPPRESS as "name  ==SUPPRESS==" in --help.
    Leave such subcommands out of every help list, at every level (they still run)."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            action._hidden = {a.dest for a in action._choices_actions if a.help == argparse.SUPPRESS}
            action._choices_actions[:] = [a for a in action._choices_actions if a.help != argparse.SUPPRESS]
            for child in {id(c): c for c in action.choices.values()}.values():
                _drop_hidden(child)


def _hide_advanced(parser: argparse.ArgumentParser) -> None:
    """Help lists the everyday commands; `orch --help-all` (or `orch <cmd> --help-all`) lists the rest."""

    def hide(sp, names):
        sp._hidden = getattr(sp, "_hidden", set()) | set(names)
        sp._choices_actions[:] = [a for a in sp._choices_actions if a.dest not in names]

    top = parser._subparsers._group_actions[0]
    hide(top, ADVANCED_TOP)
    for name, names in ADVANCED_SUB.items():
        if name not in top.choices:  # a one-command parser (build_parser's branch) holds only that command
            continue
        for a in top.choices[name]._subparsers._group_actions:
            a.metavar = "<command>"
            hide(a, names)


class _Version(argparse.Action):
    """`orch --version`: the release the install records ("orch 16"), its build and install kind, read only
    when asked."""

    def __init__(self, option_strings, dest=argparse.SUPPRESS, default=argparse.SUPPRESS, help=None):  # noqa: A002
        super().__init__(
            option_strings,
            dest,
            default=default,
            nargs=0,
            help=help or "show program's version number and exit",
        )

    def __call__(self, parser, namespace, values, option_string=None):
        from orch import updateinfo

        print(updateinfo.version_text())
        parser.exit()


# ORCH-1936: the two everyday goals come before the command list; lines stay short for a narrow terminal
_INTRO = """\
orch keeps your work in tickets: each
with a checklist and the evidence of
what was done, for any AI tool.

Examples, inside a workspace:
  See your tickets: orch ticket list
  See what needs your answer: orch needs"""


def build_parser(
    show_all: bool = False,
    addon_lines: list[str] | None = None,
    on: frozenset[str] = frozenset(),
    *,
    command: str | None = None,
    helps: bool = True,
) -> argparse.ArgumentParser:
    """`on`: the built-in add-ons (relay, publish) that are on here; help names the others nowhere (R1.1).
    Help, examples and next steps are only built for a help request (`command` is None)."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output")
    common.add_argument("--by", help="actor, agent:<tool> or human:<name> (default: detected)")

    p = _Parser(prog="orch", description=_INTRO)
    p.add_argument("--version", action=_Version)
    sub = p.add_subparsers(dest="cmd", required=True, metavar="<command>")

    # For an everyday invocation argparse only needs this command's branch, and only its module is
    # imported (ORCH-2929). Help, discovery and unrecognised commands still use the complete tree, in the
    # original display order.
    if command == "--version":
        return p
    branch = _branch(command) if command else None
    if branch:
        branch(sub, common)
        _hide_advanced(p)
        _drop_hidden(p)
        return p

    for build in _PARSERS:
        _builder(build)(sub, common)
    p.formatter_class = argparse.RawDescriptionHelpFormatter
    notes = []
    if addon_lines:
        notes.append("Add-ons:\n" + "\n".join(addon_lines))
    if not show_all:
        _hide_advanced(p)
        notes.append("More commands: orch --help-all")
    p.epilog = "\n\n".join(notes) or None
    # publish and relay are built-in add-ons: listed under "Add-ons" only when on (never as core commands)
    top = p._subparsers._group_actions[0]
    top._choices_actions[:] = [
        a for a in top._choices_actions if a.dest not in addons.CORE_ADDONS and a.dest not in _PLACEHOLDERS
    ]
    _drop_hidden(p)
    if helps:
        helptext.apply(p, on)
    return p


TEXTS_STDIN_MAX = 1024 * 1024  # UTF-8 bytes of the JSON on stdin; the ticket's own limits apply after it
LONG_STDIN_MAX = (
    3 * 1024 * 1024
)  # a new ticket's texts with a long text (ORCH-4312): 500000 characters at most


def _ticket_texts_stdin(root: Path, edit: bool = False) -> dict:
    """{"title", "note"?, "done_when"?, "long_text"?} for `orch ticket new --texts-stdin` (ORCH-3417).
    Refused unless stdin holds a JSON object with a text title and only these texts. `long_text` (ORCH-4312,
    new only): a text kept as note.md on the ticket, checked for secrets with the others. A refusal never
    repeats what was read. `edit` (`orch ticket edit --texts-stdin`): every text is optional, at least one is
    there, and an empty note or done-when stays (it clears the field)."""
    limit = TEXTS_STDIN_MAX if edit else LONG_STDIN_MAX
    raw = b"" if term.is_terminal(sys.stdin) else sys.stdin.buffer.read(limit + 1)
    shape = '{"title": "...", "note": "...", "done_when": "..."}'
    if len(raw) > limit:
        raise Refused("The texts on stdin are too long.")
    macheld.refuse_if_held(root, raw, "stdin")  # mac.md §2.1: the texts become part of the ticket
    try:
        data = json.loads(raw.decode("utf-8")) if raw.strip() else None
    except (ValueError, RecursionError):  # RecursionError: `[[[[...` nested too deep
        raise Refused(f"--texts-stdin reads JSON from stdin: {shape}. This was not valid JSON.") from None
    if edit:
        if not isinstance(data, dict) or not data:
            raise Refused(f"--texts-stdin reads JSON with the texts to change from stdin: {shape}")
    elif not isinstance(data, dict) or not isinstance(data.get("title"), str):
        raise Refused(f"--texts-stdin reads JSON with a title from stdin: {shape}")
    extra = set(data) - {"title", "note", "done_when", *(() if edit else ("long_text",))}
    if extra or any(not isinstance(v, str) for v in data.values()):
        raise Refused(f"--texts-stdin takes only texts for title, note and done_when: {shape}")
    if len(data.get("long_text") or "") > tickets.LONG_TEXT_MAX:
        raise Refused(f"A long text is at most {tickets.LONG_TEXT_MAX} characters. Nothing was saved.")
    if edit:
        return dict(data)
    return {k: v for k, v in data.items() if k == "title" or v}


def _leading_parsers(sub, common):
    """The commands cli.py itself runs that come before the ticket commands in help."""
    x = sub.add_parser("init", parents=[common], help="set up this folder (safe to repeat)")
    x.add_argument("--yes", action="store_true", help="do not ask; take the first AI tool found")
    x.add_argument("--recommended", action="store_true", help="also turn on the recommended add-ons")
    x.add_argument(
        "--code",
        help="code for ticket keys: 2 to 4 letters or digits, e.g. MEC gives MEC-1 "
        "(default: the first letters of the folder name's words, "
        "or the first 3 characters of a one-word name; kunde-a gives KA)",
    )
    x.add_argument(
        "--starter",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="new folder: add a starter task that lets the helper fill in the workspace profile "
        "(default: on when you run it in a terminal)",
    )
    x = sub.add_parser("work-check", parents=[common], help="say so when files changed without a ticket")
    x.add_argument("--hook", help=argparse.SUPPRESS)  # a tool's hook
    x = sub.add_parser("tokens", parents=[common], help="tokens per model and per ticket (read-only)")
    x.add_argument("--days", type=int, default=30, help="tickets changed in the last N days (default 30)")
    x = sub.add_parser(
        "changes", parents=[common], help="release notes: done tickets by kind, with their links (read-only)"
    )
    x.add_argument("--since", required=True, metavar="DATE|TAG", help="a date like 2026-11-01 or a git tag")
    x = sub.add_parser(
        "triage", parents=[common], help="tidy the ticket list by fixed rules, with one card for the rest"
    )
    x.add_argument("--list", action="store_true", help="only list the tickets that need a look (read-only)")
    x.add_argument(
        "--undo",
        nargs="?",
        const="",
        metavar="TICKET",
        help="take back the last triage, or its last change of one ticket",
    )
    x.add_argument("--nightly", action="store_true", help=argparse.SUPPRESS)  # the automation, once an hour
    x.add_argument(
        "--start", action="store_true", help="open a Triage ticket with the list and start one helper on it"
    )
    x.add_argument("--no-run", action="store_true", help="with --start: open the ticket, start no helper yet")
    x.add_argument(
        "--lanes",
        help="lanes to go through, e.g. backlog,todo,working,needs-you,waiting,check,done,wont-do,superseded "
        "(default: every lane except Done, Won't do and Superseded)",
    )
    u = sub.add_parser("update", parents=[common], help="install the latest orch and the add-ons you use")
    u.add_argument("--project-only", action="store_true", help=argparse.SUPPRESS)
    u.add_argument("--update-nonce", help=argparse.SUPPRESS)
    u.add_argument("--after-install", action="store_true", help=argparse.SUPPRESS)
    u.add_argument(
        "--to",
        metavar="release|development|N",
        help="switch to the release or to the development build (the official source), or go back to "
        "release number N (later updates wait for a release newer than the one you left)",
    )


def _ticket_parsers(sub, common):
    t = sub.add_parser("ticket", help="tickets").add_subparsers(dest="sub", required=True)
    x = t.add_parser("new", parents=[common], help="make a ticket")
    x.add_argument("title", nargs="?")
    x.add_argument(
        "--start-when",
        metavar="KEY",
        help="it waits until this other ticket is in Review (or Done, with --event done); no Prepare",
    )
    x.add_argument(
        "--event", choices=("review", "done"), help="with --start-when: in Review (default) or Done"
    )
    x.add_argument(
        "--workspace",
        metavar="NAME",
        help="with --start-when: the ticket is one of this connected workspace (private relay)",
    )
    x.add_argument("--parent", metavar="ID", help="make it a sub-ticket of this ticket")
    x.add_argument(
        "--space",
        metavar="SPACE",
        help="put it in this space (name or id), or auto: the one space it clearly fits; "
        "a sub-ticket is in its parent's",
    )
    x.add_argument("--owner", help="who owns it (a name)")
    x.add_argument(
        "--due", metavar="DAY[ HH:MM]|HH:MM", help="due day, with an optional time (18:30 = today)"
    )
    x.add_argument("--note", help="a free note")
    x.add_argument("--done-when", help="what should be true when it is done")
    x.add_argument(
        "--texts-stdin",
        action="store_true",
        help='read the title, note and done-when as JSON from stdin ({"title": ..., "note": ..., '
        '"done_when": ..., "long_text": ...}), so they never show in the list of running programs; a '
        "long_text is kept as note.md on the ticket",
    )
    x.add_argument(
        "--keep-key",
        metavar="NAME",
        help="a person: keep the password or token in the text as the key NAME for this ticket",
    )
    x.add_argument(
        "--title-auto", action="store_true", help="the title is a placeholder; the helper writes it"
    )
    x.add_argument(
        "--plan-first", action="store_true", help="the helper plans first and waits for you to start"
    )
    x.add_argument(
        "--epic",
        action="store_true",
        help="an epic: its sub-tickets (--parent) are the work; a run goes through them in order",
    )
    x.add_argument(
        "--release",
        action="store_true",
        help="a release: the epics and tickets that ship together go under it (--parent)",
    )
    x.add_argument(
        "--human-review",
        choices=("yes", "no"),
        help="I review the result (default yes; no while the Auto Reviewer is on); only a person says no",
    )
    x.add_argument(
        "--pinned", action="store_true", help="pin it: the person follows it, also after it is closed"
    )
    x.add_argument(
        "--bind",
        action="store_true",
        help="inside an empty helper: bind this session to the new ticket (it works on it from here)",
    )
    x.add_argument(
        "--ext",
        action="append",
        default=[],
        metavar="ADDON=JSON",
        help="add-on data, written with the ticket",
    )
    x = t.add_parser("tree", parents=[common], help="a ticket and its sub-tickets")
    x.add_argument("id")
    x = t.add_parser("list", parents=[common], help="the tickets that are not done")
    x.add_argument(
        "--status",
        type=tickets.status_name,
        choices=tickets.STATUSES,
        help="only tickets with this status (Working = active, Backlog = open)",
    )
    x.add_argument("--all", action="store_true", help="include done and dropped tickets")
    x.add_argument("--pinned", action="store_true", help="only the pinned tickets, also the closed ones")
    x.add_argument(
        "--ext",
        metavar="ADDON",
        help="only tickets with this add-on's data (no children counts); fast for an add-on's own tickets",
    )
    x.add_argument(
        "--search",
        metavar="TEXT",
        help="only tickets with these words in the title, tasks, note, description or result, or this number",
    )
    wait = x.add_mutually_exclusive_group()
    wait.add_argument("--waiting", action="store_true", help="only tickets waiting on a person: a question")
    wait.add_argument(
        "--blocked", action="store_true", help="only tickets waiting on a time, a ticket or the outside"
    )
    x = t.add_parser("show", parents=[common], help="one ticket: its tasks, evidence and questions")
    x.add_argument("id")
    x = t.add_parser(
        "export", parents=[common], help="the ticket as a markdown handover to paste into any AI tool"
    )
    x.add_argument("id")
    x = t.add_parser("status", parents=[common], help="move a ticket to another status")
    x.add_argument("id")
    x.add_argument("status", type=tickets.status_name, choices=tickets.STATUSES, metavar="STATUS")
    x.add_argument(
        "--superseded-by",
        metavar="TICKET",
        help="with dropped: the ticket that replaces this one (Superseded)",
    )
    x.add_argument("--shown-tip", help=argparse.SUPPRESS)  # the review tip the person's page showed
    x.add_argument(
        "--summary",
        metavar="TEXT",
        help="write the ticket summary first (at most 200 characters), then move it: one command to finish",
    )
    x.add_argument(
        "--no-picture",
        metavar="REASON",
        help="visual work with no picture of the result possible: ci-only or not-visible-yet (shown in red)",
    )
    x = t.add_parser("edit", parents=[common], help="change a ticket's title, owner, due day or note")
    x.add_argument("id")
    x.add_argument("--title")
    x.add_argument("--owner", help="who owns it (a name; empty clears)")
    x.add_argument(
        "--due",
        metavar="DAY[ HH:MM]|HH:MM",
        help="due day, with an optional time (18:30 = today; empty clears)",
    )
    x.add_argument("--note", help="a free note (empty clears)")
    x.add_argument("--done-when", help="what should be true when it is done (empty clears)")
    x.add_argument(
        "--texts-stdin",
        action="store_true",
        help='read the new title, note or done-when as JSON from stdin ({"note": ...}; an empty text clears '
        "it), so they never show in the list of running programs",
    )
    x.add_argument(
        "--keep-key",
        metavar="NAME",
        help="a person: keep the password or token in the new text as the key NAME for this ticket",
    )
    x.add_argument(
        "--parent", metavar="ID", help="put it under this ticket, e.g. an epic (empty takes it out)"
    )
    x.add_argument(
        "--release", choices=("yes", "no"), help="yes marks it as a release, no takes the mark off"
    )
    x.add_argument(
        "--human-review",
        choices=("yes", "no"),
        help="I review the result: yes (nothing is accepted without a person) or no (only a person says no)",
    )
    x.add_argument(
        "--priority",
        choices=tickets.PRIORITIES,
        help="high tickets start before normal ones, low ones after (when helpers wait for a free slot)",
    )
    x.add_argument(
        "--keep-open",
        choices=("yes", "no"),
        help="yes: it stays open for good and shows under Ongoing on the Tickets page; no takes the mark off",
    )
    x.add_argument(
        "--pinned",
        choices=("yes", "no"),
        help="yes pins it: the person follows it, also after it is closed; no unpins it",
    )
    x.add_argument("--if-revision", type=int, metavar="N", help="refused when the ticket changed meanwhile")
    x = t.add_parser("order", parents=[common], help="the order of the tickets in one board lane")
    x.add_argument("lane", help="the lane, e.g. todo or backlog")
    x.add_argument("ids", nargs="+", metavar="ID", help="the tickets of the lane, first to last")
    x = t.add_parser("set", parents=[common], help="set an add-on field, e.g. marketing.budget 2400")
    x.add_argument("id")
    x.add_argument("field", metavar="ADDON.FIELD")
    x.add_argument("value", help="the new value (empty clears it)")
    x.add_argument("--if-revision", type=int, metavar="N", help="refused when the ticket changed meanwhile")
    x = t.add_parser(
        "summary", parents=[common], help="where things stand, one or two sentences, at most 200 characters"
    )
    x.add_argument("id")
    x.add_argument("text")
    x = t.add_parser("outcome", parents=[common], help="what changed and why, for the Notes page")
    x.add_argument("id")
    x.add_argument("--changed", help="what changed, one or two sentences (empty clears)")
    x.add_argument("--why", help="why it was done (empty clears)")
    x.add_argument("--not-included", dest="not_included", help="what was left out (empty clears)")
    x = t.add_parser("artifacts", parents=[common], help="the files this ticket produced")
    x.add_argument("id")
    x = t.add_parser(
        "title", parents=[common], help="write the real title (and description) of a placeholder ticket"
    )
    x.add_argument("id")
    x.add_argument("title")
    x.add_argument(
        "--description", help="what it is about, 1 to 3 sentences (shown as the helper's description)"
    )
    x = t.add_parser(
        "tidy",
        parents=[common],
        help="tidy a new ticket when work starts: clear title, owner, due, done when",
    )
    x.add_argument("id")
    x.add_argument("title")
    x.add_argument("--owner")
    x.add_argument("--due", metavar="DAY[ HH:MM]|HH:MM")
    x.add_argument("--done-when", dest="done_when")
    x.add_argument(
        "--description", help="what it is about and why, 1 to 3 sentences (the helper's own field)"
    )
    x.add_argument(
        "--estimate-minutes", help="your estimate of the helper time in whole minutes: 45, or a range 30-60"
    )
    x.add_argument(
        "--estimate-cost", help="your estimate of the cost in dollars at list price: 3, or a range 2-5"
    )
    x.add_argument("--asked-by", dest="asked_by", help="who asked for the work, e.g. the sender of the email")
    x.add_argument(
        "--maybe-same", dest="maybe_same", metavar="TICKET", help="a ticket that looks like the same work"
    )
    x.add_argument(
        "--needs-ok",
        dest="needs_ok",
        help="what the plan will need the person's OK for (production, money...)",
    )
    x.add_argument(
        "--kind",
        choices=("bug", "small_bug", "feature", "small_feature", "draft", "other"),
        help="what kind of work it is (draft = drafts, mockups, designs, look changes)",
    )
    x = t.add_parser(
        "found",
        parents=[common],
        help="write the ticket's What I found part (JSON from stdin): the sources read, key facts and the "
        "sources that could not be opened",
    )
    x.add_argument("id")
    x = t.add_parser(
        "prepared", parents=[common], help="end Prepare: one history line of what was read and filled"
    )
    x.add_argument("id")
    x = t.add_parser(
        "kind",
        parents=[common],
        help="what kind of work a ticket is: bug, small_bug, feature, small_feature, draft or other",
    )
    x.add_argument("id")
    x.add_argument("name", choices=("bug", "small_bug", "feature", "small_feature", "draft", "other"))
    x = t.add_parser(
        "model",
        parents=[common],
        help="the model of this ticket's helper: haiku, sonnet, opus, fable or auto (a person); "
        "up --why (the helper)",
    )
    x.add_argument("id")
    x.add_argument("name", choices=("haiku", "sonnet", "opus", "fable", "auto", "up"))
    x.add_argument("--why", help="with up: why the work needs Opus, in a few plain words")
    x = t.add_parser("plan", parents=[common], help="write the goal and what is not included of a plan")
    x.add_argument("id")
    x.add_argument("--goal", required=True)
    x.add_argument("--not-included", dest="not_included")
    x = t.add_parser(
        "attach",
        parents=[common],
        help="keep a file (read from stdin) with the ticket: text, a picture, a PDF or an Office document",
    )
    x.add_argument("id")
    x.add_argument("--name", required=True, help="a name hint; orch picks the final name")
    x.add_argument(
        "--feedback", action="store_true", help="a person's feedback file: kept in the feedback folder"
    )
    x.add_argument("--request", action="store_true", help="the file came with the request of a new ticket")
    x = t.add_parser("artifacts-dir", parents=[common], help="the folder for this ticket's output files")
    x.add_argument("id")
    x = t.add_parser("wait", parents=[common], help="the ticket waits for a time, a ticket or an answer")
    x.add_argument("id")
    x.add_argument("--until", metavar="TIME", help="a time, e.g. 2026-12-04T09:00 (your local time)")
    x.add_argument(
        "--on", metavar="KIND:REF", help="ticket:<key>, pr:<address>, question:<q1> or external:<what>"
    )
    x.add_argument(
        "--event",
        choices=("review", "done"),
        help="with --on ticket:<key>: start when that ticket is in Review (default) or Done",
    )
    x.add_argument(
        "--workspace",
        metavar="NAME",
        help="with --on ticket:<key>: the ticket is one of this connected workspace (private relay)",
    )
    x.add_argument(
        "--clear",
        action="store_true",
        help="stop waiting; with --until or --on only that wait goes, the others stay",
    )
    x.add_argument(
        "--also",
        action="store_true",
        help="keep the waits the ticket has and add this one: any of them wakes it",
    )
    x = t.add_parser("changes", parents=[common], help="send a ticket in Review back with a note (a person)")
    x.add_argument("id")
    x.add_argument("text")
    x = t.add_parser(
        "patch", parents=[common], help="change several fields at once (JSON, for pages and scripts)"
    )
    x.add_argument("id")
    x.add_argument(
        "data",
        help='JSON object: status, waiting_on, owner, due, note, done_when, e.g. \'{"title": "New"}\'',
    )
    x.add_argument("--if-revision", type=int, required=True, metavar="N")
    x.add_argument("--shown-tip", help=argparse.SUPPRESS)  # the review tip the person's page showed


def _remaining_parsers(sub, common):
    """The commands cli.py itself runs that come after the ticket commands in help."""
    x = sub.add_parser("wait", parents=[common], help="same as: ticket wait")
    x.add_argument("id")
    x.add_argument("--until", metavar="TIME", help="a time, e.g. 2026-12-04T09:00 (your local time)")
    x.add_argument(
        "--on", metavar="KIND:REF", help="ticket:<key>, pr:<address>, question:<q1> or external:<what>"
    )
    x.add_argument(
        "--event",
        choices=("review", "done"),
        help="with --on ticket:<key>: start when that ticket is in Review (default) or Done",
    )
    x.add_argument(
        "--workspace",
        metavar="NAME",
        help="with --on ticket:<key>: the ticket is one of this connected workspace (private relay)",
    )
    x.add_argument(
        "--clear",
        action="store_true",
        help="stop waiting; with --until or --on only that wait goes, the others stay",
    )
    x.add_argument(
        "--also",
        action="store_true",
        help="keep the waits the ticket has and add this one: any of them wakes it",
    )

    c = sub.add_parser("check", help="checklist").add_subparsers(dest="sub", required=True)
    x = c.add_parser("add", parents=[common], help="add a task to a ticket")
    x.add_argument("id")
    x.add_argument("text")
    x.add_argument("--covers", metavar="TEXT", help='part of "Done when" this task covers')
    x = c.add_parser("edit", parents=[common], help="rename a task or link it to a part of Done when")
    x.add_argument("id")
    x.add_argument("check")
    x.add_argument("text", nargs="?")
    x.add_argument("--covers", metavar="TEXT", help='part of "Done when" this task covers')
    x.add_argument("--if-revision", type=int, metavar="N", help="refused when the ticket changed meanwhile")
    x.add_argument("--was", metavar="TEXT", help="refused when the task text is no longer this")
    x = c.add_parser("move", parents=[common], help="put a task after another")
    x.add_argument("id")
    x.add_argument("check")
    x.add_argument("--after", required=True, metavar="CID")
    for name, hlp in (
        ("remove", "remove a task (kept in the history)"),
        ("reopen", "open a done or won't-do task again"),
        ("start", "mark a task as being worked on"),
        ("stop", "clear the working mark"),
    ):
        x = c.add_parser(name, parents=[common], help=hlp)
        x.add_argument("id")
        x.add_argument("check")
    x = c.add_parser("wont-do", parents=[common], help="a person decides a task will not be done")
    x.add_argument("id")
    x.add_argument("check")
    x.add_argument("--reason", metavar="TEXT", help="one line, why (optional)")
    x = c.add_parser("record", parents=[common], help="record that a command ran (orch does not run it)")
    x.add_argument("id")
    x.add_argument("check")
    x.add_argument("--cmd", required=True, metavar="TEXT", dest="ran", help="what ran, as text")
    x.add_argument("--exit", type=int, metavar="N", dest="exit_code", help="its exit code")
    x.add_argument(
        "--output",
        metavar="FILE",
        help="a plain log file with its output, in this workspace or this ticket's own working copy",
    )
    x = c.add_parser("note", parents=[common], help="a note on a task that is still open (it stays open)")
    x.add_argument("id")
    x.add_argument("check")
    x.add_argument("text")
    x = c.add_parser("done", parents=[common], help="a task is done, with its evidence")
    x.add_argument("id")
    x.add_argument("check")
    x.add_argument("--evidence", action="append", default=[], metavar="JSON", help=argparse.SUPPRESS)
    for k in ("command", "note", "pr", "commit", "url"):
        x.add_argument(f"--{k}", metavar="TEXT", help=f"evidence: a {k}")
    # several pictures (1280, 1920, 390) are one step's evidence: each --file is kept, not only the last
    x.add_argument(
        "--file", action="append", default=[], metavar="FILE", help="evidence: a file (up to 10 times)"
    )
    x.add_argument("--title", help="short name of the evidence")
    x.add_argument("--role", help="result, check or support")
    x.add_argument("--summary", help="one line: what came out of this step (shown on the task)")
    x.add_argument(
        "--proves", action="append", default=[], metavar="TEXT", help='the part of "Done when" this proves'
    )

    x = sub.add_parser("log", parents=[common], help="add a history entry")
    x.add_argument("id")
    x.add_argument("text")

    x = sub.add_parser("ask", parents=[common], help="ask a question and wait for the answer")
    x.add_argument("id")
    x.add_argument("text")
    x.add_argument("--option", action="append", default=[])
    x.add_argument("--recommend", "--recommended", dest="recommend")
    x.add_argument(
        "--because",
        help="with --recommend: the reason for the answer you suggest, one line (shown under the question)",
    )
    x.add_argument(
        "--if-wait",
        dest="if_wait",
        metavar="LINE",
        help="what happens while nobody answers, one line (shown first on the card: If you wait)",
    )
    x.add_argument(
        "--fact",
        action="append",
        default=[],
        metavar="LINE",
        help="a fact that decides it, one line (up to 4; shown first on the card: What matters)",
    )
    x.add_argument(
        "--idea",
        action="append",
        default=[],
        metavar="LINE",
        help="one idea for the person to sort (2 to 12; each gets Keep, Later or No; no --option)",
    )
    x.add_argument(
        "--due",
        metavar="TIME",
        help="when the answer is needed (a time; without a zone it is this computer's local time)",
    )
    x.add_argument(
        "--said",
        metavar="REF",
        help="quote the person on the card: a chat message id (m_...), history:<time of their line> or "
        "rules:<line of .orch/ask-when.md>; orch copies their words from there",
    )
    x.add_argument(
        "--take-back",
        metavar="QID",
        help='take back your question; the text is the reason: --take-back q3 "why"',
    )
    x.add_argument(
        "--in-conversation",
        metavar="QID",
        help="the person answered in your window, not on the card: write their words on it and close it: "
        '--in-conversation q3 "their words"',
    )
    x.add_argument("--phone", action="store_true", help="also send the question to the phones (relay)")
    x.add_argument(
        "--preview",
        action="append",
        default=[],
        metavar="OPTION=ID",
        help="with --phone (relay): show an attachment next to an option",
    )
    x.add_argument("--scope", help='with --phone (relay), options Once/Always/No: what "Always" covers')
    x.add_argument("--kind", metavar="KIND", help="plain (default) or <add-on>:<name>")
    x.add_argument("--action", metavar="JSON", help="data for the add-on that acts on the answer")
    x.add_argument(
        "--check",
        metavar="CID",
        action="append",
        help="the task this question belongs to (several only for one won't-do question)",
    )
    g = x.add_argument_group("show it as a card (something to look at and decide)")
    k = g.add_mutually_exclusive_group()
    k.add_argument("--draft", metavar="TITLE", help="a draft to approve")
    k.add_argument("--link", metavar="TITLE", help="a link to approve before it goes public")
    k.add_argument("--plan", metavar="TITLE", help="a plan that needs a yes")
    k.add_argument(
        "--choose", metavar="TITLE", help='options A/B/C to pick from (use --option "ID=Title[:file]")'
    )
    k.add_argument(
        "--run",
        metavar="COMMAND",
        help="one command the person runs with one click (Run it now); the card answers itself I ran it",
    )
    g.add_argument("--changes", metavar="LINE", help="with --run: what it changes (not for Run it now)")
    g.add_argument("--undo", metavar="LINE", help="with --run: how to undo it (not for Run it now)")
    g.add_argument(
        "--login", action="store_true", help="with --run: a sign-in for the person (needs a terminal)"
    )
    g.add_argument("--then", help="what happens after the answer (needed with a card)")
    g.add_argument("--why", help="why this is asked (one line)")
    g.add_argument("--need", help="what is needed, e.g. 'before Friday'")
    g.add_argument("--ok", metavar="LABEL", help="the word on the approve button")
    g.add_argument(
        "--suggest", metavar="ID", help="the option you suggest (with --choose), or ok / no on another card"
    )
    g.add_argument(
        "--before",
        metavar="FILE",
        help="the file as it is now (with --after, or beside the --choose options)",
    )
    g.add_argument(
        "--ref",
        action="append",
        default=[],
        metavar="LABEL=URL",
        help="a link to look at beside the card, e.g. 'Mockup=http://...' (up to 5)",
    )
    g.add_argument(
        "--describe",
        action="append",
        default=[],
        metavar="ID=TEXT",
        help="a description under one --choose option, e.g. 'A=Keeps the menu as it is'",
    )
    g.add_argument(
        "--group",
        metavar="NAME",
        help="cards that belong together, shown as one set on Review (e.g. 'Home look')",
    )
    g.add_argument("--after", metavar="FILE", help="the file as it would become")
    g.add_argument(
        "--file",
        metavar="FILE",
        help="one file to show (image, page, text); with --choose: the file about the whole question",
    )
    g.add_argument(
        "--ci-shots",
        metavar="PR_URL",
        help="show the pictures CI took of the dashboard pages this pull request changes "
        "(1280, 1920 and 390 px); no screenshots of your own",
    )
    g.add_argument("--open", metavar="URL", help="an http(s) address to look at")
    g.add_argument(
        "--merge",
        action="store_true",
        help="with --link and a GitHub pull request in --open: the person's Merge click merges it "
        "with their own GitHub login",
    )
    g.add_argument(
        "--release",
        action="store_true",
        help="with --merge: a release; when the owner allowed it in Settings (workflow.release_merge) it "
        "merges by itself once every check is green (orch review tend-releases)",
    )
    x = sub.add_parser("answer", parents=[common], help="answer a question")
    x.add_argument("id")
    x.add_argument("question")
    x.add_argument("answer", nargs="?")
    x.add_argument(
        "--discard",
        action="store_true",
        help="settle a question that no longer matters, without an answer (the person only)",
    )
    x.add_argument("--via", default="cli", metavar="WORD", help="where the answer comes from (default cli)")
    x.add_argument(
        "--question-digest", metavar="D", help=argparse.SUPPRESS
    )  # the question as the page showed it (bound into the person's proof)

    lk = sub.add_parser("ref", help="links to useful work").add_subparsers(dest="sub", required=True)
    x = lk.add_parser("add", parents=[common], help="add a link to a ticket")
    x.add_argument("id")
    x.add_argument("target")
    x.add_argument("--kind")
    x.add_argument("--title")
    x = lk.add_parser("list", parents=[common], help="the ticket's links, numbered")
    x.add_argument("id")
    x = lk.add_parser("rm", parents=[common], help="remove a link")
    x.add_argument("id")
    x.add_argument("target")
    x = lk.add_parser("set", parents=[common], help="record the state of a web link (open, closed, merged)")
    x.add_argument("id")
    x.add_argument("target", help="the number from `orch ref list`, or the address")
    x.add_argument("--status", required=True, metavar="WORD", help='a short lower-case word; "" clears it')
    x = lk.add_parser(
        "merge",
        parents=[common],
        help="a person merges the ticket's GitHub pull request with their own GitHub login",
    )
    x.add_argument("id")
    x.add_argument("target", help="the number from `orch ref list`, or the address")
    x.add_argument(
        "--head", required=True, metavar="COMMIT", help="merge only while this is its newest commit"
    )

    x = lk.add_parser(
        "wait",
        parents=[common],
        help="wait for the ticket's pull requests' checks (no AI call), write the verdict, merge on green",
    )
    x.add_argument("id")
    x.add_argument(
        "targets", nargs="*", metavar="target", help="numbers from `orch ref list` or addresses, in order "
        "(default: every pull request not merged or closed yet)"
    )  # fmt: skip
    x.add_argument("--merge", action="store_true", help="merge each one on green, one after the other")
    x.add_argument("--timeout", type=int, default=60, metavar="MIN", help="give up after this (default 60)")

    e = sub.add_parser("ext", help="add-on data on a ticket").add_subparsers(dest="sub", required=True)
    x = e.add_parser("set", parents=[common], help="write an add-on's data on a ticket")
    x.add_argument("id")
    x.add_argument("addon")
    x.add_argument("data", help="JSON object")
    x.add_argument("--if-revision", type=int, metavar="N", help="refused when the ticket changed meanwhile")
    x.add_argument(
        "--replace", action="store_true", help="the data is the whole block: keys it leaves out are removed"
    )
    x = e.add_parser("unset", parents=[common], help="remove an add-on's data, or one key of it")
    x.add_argument("id")
    x.add_argument("target", help="<add-on> or <add-on>.<key>")
    x.add_argument("--if-revision", type=int, metavar="N", help="refused when the ticket changed meanwhile")


# ORCH-2929: who builds (add_parsers) and runs (dispatch) each command, so a command imports only its own
# module. A name with "_" is a group cli.py builds and runs itself; any other is the orch module of that name.
# The order of _PARSERS is the order of `orch --help-all`. tests/test_cli_lazy.py keeps both tables true.
_PARSERS = (
    "_leading_parsers",
    *("cli_status", "cli_addons", "cli_diag", "cli_report", "cli_leave", "cli_people", "cli_workspace"),
    *("cli_health", "cli_checks", "cli_skill", "cli_tools"),
    "_ticket_parsers",
    "_remaining_parsers",
    *("cli_clients", "cli_run", "cli_needs", "cli_review", "cli_conn", "cli_job", "cli_record", "cli_secret"),
    *("cli_screen", "cli_shot", "cli_config", "cli_github", "cli_look", "cli_chat", "cli_manager"),
    "cli_session",
    "cli_inbox",
    "cli_space",
    "cli_activity",
    "cli_mcp",
    "cli_rules",
    "cli_lock",
)
_OWNER = {
    **dict.fromkeys(("init", "work-check", "tokens", "changes", "triage", "update"), "_leading_parsers"),
    "ticket": "_ticket_parsers",
    **dict.fromkeys(("wait", "check", "log", "ask", "answer", "ref", "ext"), "_remaining_parsers"),
    **dict.fromkeys(("start", "stop", "restart", "status", "pause", "resume", "copy", "login"), "cli_status"),
    "addon": "cli_addons",
    "diag": "cli_diag",
    "report": "cli_report",
    "doctor": "cli_leave",
    "uninstall": "cli_leave",
    "people": "cli_people",
    "workspace": "cli_workspace",
    "logins": "cli_health",
    "checks": "cli_checks",
    "skill": "cli_skill",
    "tools": "cli_tools",
    "publish": "cli_clients",
    "relay": "cli_clients",
    "run": "cli_run",
    "needs": "cli_needs",
    "counts": "cli_needs",
    "review": "cli_review",
    "conn": "cli_conn",
    "job": "cli_job",
    "record": "cli_record",
    "secret": "cli_secret",
    "shot": "cli_shot",
    **dict.fromkeys(("agents", "share", "private", "config"), "cli_config"),
    "github": "cli_github",
    "look": "cli_look",
    "chat": "cli_chat",
    "inbox": "cli_inbox",
    "manager": "cli_manager",
    "session": "cli_session",
    "space": "cli_space",
    "activity": "cli_activity",
    "mcp": "cli_mcp",
    "rules": "cli_rules",
    "lock": "cli_lock",
}
_RUN_HERE = frozenset({"cli_clients", "cli_job", "cli_record", "cli_chat"})  # run() calls these by name


def _module(name: str):
    import importlib

    return importlib.import_module(f"orch.{name}")


def _builder(name: str):
    return globals()[name] if name.startswith("_") else _module(name).add_parsers


def _branch(command: str):
    """The parsers of one command only (None: unknown here, e.g. an add-on; the full tree decides)."""
    name = _OWNER.get(command)
    return _builder(name) if name else None


def _held_command(root: Path, text: str) -> tuple[str, bool] | None:
    """The orch command a plain question holds, and whether Run it now takes it; None when it holds none."""
    from orch import addons, runcard

    held = [m.group() for m in re.finditer(r"\borch [a-z][a-z-]+ [a-z][^`\n]*", text)]
    for rest in held:
        if found := runcard.command_in(root, rest):
            return found, True
    known = {*_OWNER, *addons.active(root)} if held else set()
    return next(((rest, False) for rest in held if rest.split()[1] in known), None)


def _command_hint(t: dict, q: dict, held: tuple[str, bool]) -> str:
    """ORCH-4855: the hint fills in a command that Run it now takes. Any other orch command is for the
    helper, or for a run card the person starts in the terminal (ORCH-4903); where it ends is unknown."""
    tid = t.get("key") or t["id"]
    back = f'orch ask {tid} "<reason>" --take-back {q["id"]}'
    if held[1]:
        return (
            "Hint: the question holds an orch command. A person copies or runs it in one click on "
            f"a run card: orch ask {tid} \"<question>\" --run '{held[0]}' (then take this one back: {back})."
        )
    return (
        "Hint: the question holds an orch command. If you may run it, run it and take this question back: "
        f"{back}. If only the person may, make it a run card, which has Copy and Run in terminal: "
        f'orch ask {tid} "<question>" --run "<command>" (then take this one back).'
    )


def _core_only(cmd: str) -> bool:
    """A core command: never a built-in add-on (relay, publish: both in cli_clients), so it needs no add-on
    check and orch.addons is not imported for it."""
    return _OWNER.get(cmd, "cli_clients") != "cli_clients"


def _module_runs(cmd: str) -> bool:
    """True when a cli_* module's dispatch runs `cmd` (the others are run() branches below)."""
    name = _OWNER.get(cmd, "_")
    return not name.startswith("_") and name not in _RUN_HERE


def _person_at_terminal() -> bool:
    from orch import msgtrust

    return msgtrust.current_origin() == "person"


def _addon_note(root: Path, q: dict) -> str | None:
    """An answer to an add-on question is only recorded when that add-on is off or not running."""
    owner = str(q.get("kind", "plain")).partition(":")[0]
    if owner == "plain" or ":" not in str(q.get("kind", "")):
        return None
    if owner in addons.active(root) and any(
        e.get("addon") == owner and Path(e.get("workspace", "")) == root for e in services.running()
    ):
        return None
    return f"Recorded. The {owner} acts on it when it runs."


def _child_warning(root: Path, t: dict) -> list[str]:
    """Closing a parent with open sub-tickets is saved anyway: a warning on stderr and in --json."""
    if t["status"] != "done":
        return []
    kids = tickets.open_children(root, t["id"])
    if not kids:
        return []
    names = ", ".join(k["title"] for k in kids)
    print(f"Warning: {len(kids)} sub-tickets are still open ({names}). Closed anyway.", file=sys.stderr)
    return [f"{len(kids)} sub-tickets are still open: " + ", ".join(k["id"] for k in kids)]


def _init_guard(cwd: Path) -> None:
    """`orch init` works on the current folder, so it refuses where that folder is a copy of a workspace."""
    other = addons.home_override()
    if other is not None:
        raise Refused(addons.home_override_text(other))
    here = cwd.resolve()
    env = _env_root()
    if env is not None and env != here:
        ways = _clear_root_lines()
        width = max(len(label) for label, _ in ways) + 2
        raise Refused(
            "\n".join(
                [
                    f"ORCH_ROOT is set to {env}, a different workspace, so orch init stops here. "
                    "Nothing was written.",
                    f"  To use that workspace: go to {env} and run orch init there.",
                    f"  To start a new workspace in this folder ({here}): clear ORCH_ROOT in this window "
                    "only (other windows are not changed), then run orch init.",
                    *(f"    {label + ':':<{width}}{line}" for label, line in ways),
                    f"    {'Then:':<{width}}orch init",
                ]
            )
        )
    if any(c in (here, *here.parents) for c in _copies_folders()):
        raise Refused("This folder is a copy that orch made. Run orch init in the original folder.")


def _is_done_by_person(root: Path, args, tid: str, status) -> bool:
    """A person's own Done (or leaving Review) from a command: the person is named, an agent keeps its own."""
    if status is None or (getattr(args, "by", None) or "").startswith("agent:") or tickets.agent_tool():
        return False
    if status == "done":
        return True
    try:
        return tickets.load(root, tid)["status"] == "review" and status != "review"
    except (KeyError, Refused):
        return False


def _status_who(root: Path, args, tid: str, data: str, by: str) -> tuple[str, bool]:
    """(actor, person): the person's name for their own Done, or the plain actor otherwise."""
    try:
        status = json.loads(data).get("status")
    except (ValueError, AttributeError):
        status = None
    if not _is_done_by_person(root, args, tid, status):
        return by, False
    who = tickets.acting_by(args)
    return who, who.startswith("human:")


def _looked_at_this(root: Path, args, tid: str, status, person: bool) -> bool:
    """A person's Done from a page names the review tip the page showed (--shown-tip). Bound here, before
    the Done is written: False when new changes arrived after they looked (the Done still happens; bringing
    the work back waits for their approval). Without a shown tip (the terminal, older pages) nothing
    changes."""
    if status != "done" or not person:
        return True
    try:
        if tickets.load(root, tid)["status"] == "done":
            return True
    except (KeyError, Refused):
        return True
    from orch import worktrees

    return worktrees.bind_shown(root, tid, getattr(args, "shown_tip", None))


def _with_notice(t: dict, warn, looked: bool) -> dict:
    out = {**t, "warnings": warn} if warn else t
    if looked or t.get("status") != "done":
        return out
    from orch import worktrees

    return {**out, "notice": worktrees.NEW_CHANGES}


def run(args: argparse.Namespace) -> None:
    root = _find_root()
    by = lambda: tickets.current_actor(getattr(args, "by", None))  # noqa: E731
    cmd, sub = args.cmd, getattr(args, "sub", None)
    from orch import service_guard

    service_guard.command(root, cmd, service_guard.subcommand(args), getattr(args, "by", None))
    if os.environ.get("ORCH_TICKET"):  # only a run can be the Chat helper (chat.is_helper): skip the import
        from orch import chat

        chat.guard(root, args)  # the Chat helper's role is enforced here (every command, init too)
    args.orch_root = root  # (after the guard: not an option) JSON output shows tickets as provable here

    if cmd == "init":
        root = args.orch_root = Path.cwd()
        _init_guard(root)
        asking = term.is_terminal(sys.stdin) and not args.json
        new = init_mod.is_new(root)  # before anything is written
        warns: list[str] = []
        lines = init_mod.init(root, args.code, new, warns)  # local tickets work from here on
        first = init_mod.first_run(root, new)  # also the run after a first one that was stopped at a question
        text = [init_mod.READY, *warns]  # the other facts: --json and orch doctor

        def shown() -> None:  # a person in a terminal reads what is in place before the next question
            if asking and text:
                print("\n".join(text), flush=True)
                text.clear()

        try:
            shown()
            agent = init_mod.choose_agent(root, args.yes, asking)
            # ORCH-4887: then Next: is the sign-in, not a start that is refused
            args._signin_first = init_mod.picked_signed_out(root)
            more: list[str] = []
            start = None
            if first and (asking if args.starter is None else args.starter):
                t = init_mod.starter(root, by())
                start = t["key"]
                more.append(
                    f'Starter task {start} "{t["title"]}": your helper fills in the workspace profile'
                )
            init_mod.first_run_over(root)  # the starter task is decided: a later init adds none
            text += [agent, init_mod.tickets_line(root), *more]
            on = []
            if args.recommended:
                shown()
                on = init_mod.recommended(root, args.yes, asking)
                if you := init_mod.ask_name(root, asking and not args.yes):  # the name is for the dashboard
                    more.append(you)
                    text.append(you)
                text.append(init_mod.turned_on_line(on))
            elif names := init_mod.recommended_names(root):
                more.append(init_mod.optional_line(names))
                text.append(more[-1])
            for note in (
                init_mod.reach_note(root),  # ORCH-4460: what the helper can not reach here
                init_mod.passed_over_note(root),  # ORCH-4460: a helper it found is not signed in yet
            ):
                if note:
                    more.append(note)
                    text.append(note)
            if new:  # ORCH-4729: what is not ready yet, in one line each
                from orch import setupcheck

                for ln in setupcheck.init_lines(root, helper_said=bool(args._signin_first)):
                    more.append(ln)
                    text.append(ln)
            text.append(init_mod.DETAILS)
        except (EOFError, KeyboardInterrupt):  # Ctrl-D / Ctrl-C at a question: no traceback
            raise init_mod.stopped(
                "Stopped. orch is set up in this folder; the rest was skipped. Run orch init again to finish."
            ) from None
        _out(
            args,
            {
                "ok": True,
                "root": str(root),
                "details": lines + more,
                "agent": agent,
                "recommended": on,
                "starter": start,
            },
            "\n".join(text),
        )
    elif cmd == "work-check":
        workcheck.run(root, args.json)
    elif cmd == "tokens":
        from orch import usage

        # ORCH-5152: a number no calendar holds (--days 99999999999) ended in a traceback: 100 years is all
        data = usage.workspace_usage(root, min(max(args.days, 1), 36500))
        _out(args, data, usage.text(data))
    elif cmd == "changes":
        from orch import changes

        data = changes.collect(root, changes.since_time(root, args.since))
        _out(args, data, changes.text(data, args.since))
    elif cmd == "triage":
        from orch import triage, triagerules

        picked = [n for n in ("start", "list", "nightly") if getattr(args, n)]
        picked += ["undo"] if args.undo is not None else []
        if len(picked) > 1:
            raise Refused("Use one of --start, --list and --undo.")
        if args.nightly:
            r = triagerules.nightly(root)
            _out(args, r, triagerules.text(r, root) if r["due"] else "Triage is not due now.")
        elif args.undo is not None:
            tid = tickets.resolve(root, args.undo) if args.undo else None
            r = triagerules.undo(root, tickets.acting_by(args), tid)
            said = [f"Put back: {', '.join(r['undone'])}."] if r["undone"] else []
            said += [f"Left alone: {k['key']}, {k['why']}" for k in r["kept"]]
            _out(args, r, "\n".join(said))
        elif not args.start and not args.list and args.lanes is None:
            r = triagerules.run(root, tickets.acting_by(args))
            _out(args, r, triagerules.text(r, root))
        elif args.start:
            r = triage.start(
                root, tickets.acting_by(args), lanes=triage.parse_lanes(args.lanes), run=not args.no_run
            )
            how = (
                "a helper started on it"
                if r["started"]
                else f"the workspace is paused, so a person has to start it: orch run start {r['ticket']}"
                if r["paused"]  # ORCH-5387: orch resume does not start it
                else "start a helper on it when you are ready"
                if args.no_run
                else f"it waits for a helper ({r['why']})"
            )
            _out(
                args,
                r,
                f"Opened {r['ticket']} with {r['open']} tickets, {r['findings']} worth a look: {how}.",
            )
        else:
            res = triage.collect(root, lanes=triage.parse_lanes(args.lanes))
            _out(args, res, triage.list_text(res))
    elif cmd == "update":
        from orch import normalprio

        normalprio.lift_self()  # ORCH-3615: what it restarts inherits this process's priority
        if not args.project_only:  # first: with another ORCH_HOME there is nothing to update
            addons.tool_env_change_ok()
        if args.to and (args.project_only or args.after_install):
            raise Refused("--to goes with a plain orch update.")
        report, notes = [], []
        with contextlib.ExitStack() as hold:
            if not args.project_only and not args.after_install:
                hold.enter_context(addons.hold_as_before_on_failure())  # a failed install changes no hold
            if args.to:
                addons.switch_to(args.to)
            elif not args.project_only and not args.after_install:
                how, text = addons.leave_pin_if_newer()
                if how == "stay":
                    _out(args, {"ok": True, "updated": False, "held": addons.pinned()}, text)
                    return
                if text:
                    print(text, file=sys.stderr)
            if not args.project_only and not args.after_install and not args.json:
                from orch import updateinfo

                for line in updateinfo.announce_lines(root):  # the versions, before the install starts
                    print(line, file=sys.stderr)
            done = addons.update(
                root,
                args.project_only,
                args.after_install,
                json_output=args.json,
                report=report,
                nonce=args.update_nonce,
                notes=notes,
            )
        if args.after_install:
            pass
        elif args.project_only and (args.json or not report):
            data = {"ok": True, "refreshed": done, **({"notes": notes} if args.json and notes else {})}
            _out(args, data, "Refreshed: " + ", ".join(done or ["nothing"]))
    elif _module_runs(cmd):  # ORCH-2929: only the module that runs this command is imported
        if (_config_writes(args) or _makes_space(args)) and _needs_setup(root):
            raise Refused(nextstep.NOT_SET_UP)  # before .orch/ is written (ORCH-5341)
        _module(_OWNER[cmd]).dispatch(args, root)
    elif cmd == "job":
        from orch import cli_job

        cli_job.dispatch(args, root)
    elif cmd == "record":
        from orch import cli_record

        cli_record.dispatch(args, root)
    elif cmd == "chat":
        from orch import cli_chat

        cli_chat.dispatch(args, root)
    elif cmd == "ticket" and sub == "new":
        if _needs_setup(root):
            raise Refused(nextstep.NOT_SET_UP)  # before anything is read or written
        if args.human_review == "no":
            _person_only_review_off(args)
        title = args.title
        long_text = None  # ORCH-4312: a long text from stdin, kept as note.md
        fields = {k: getattr(args, k) for k in ("owner", "due", "note", "done_when") if getattr(args, k)}
        if args.texts_stdin:  # ORCH-3417: a refused password in a text never shows in the process list
            if title is not None or args.note or args.done_when:
                raise Refused("With --texts-stdin the title, note and done-when come only on stdin.")
            texts = _ticket_texts_stdin(root)
            title = texts.pop("title")
            long_text = texts.pop("long_text", None)
            fields.update(texts)
        elif title is None:  # the same usage error as before the title became optional
            sys.stderr.write(_EXAMPLES["orch ticket new"] + "\n")
            raise SystemExit(2)
        binding = None
        if getattr(args, "bind", False):  # ORCH-3976: checked before anything is made
            from orch import sessions

            binding = sessions.binding_of_caller(root)
            if binding is None:
                raise Refused(
                    "--bind works inside an empty helper (a session without a ticket). Elsewhere bind one "
                    "with: orch session bind <ticket> --session empty <number>"
                )
        start_when = None
        if args.event and not args.start_when:
            raise Refused("--event goes with --start-when <key>.")
        if args.workspace and not args.start_when:
            raise Refused("--workspace goes with --start-when <key>.")
        if args.start_when and args.workspace:  # ORCH-4062: a ticket of another workspace, asked by relay
            from orch import startwhen, watch

            start_when = watch.value(root, args.start_when, args.workspace, args.event or startwhen.DEFAULT)
        elif args.start_when:  # ORCH-4060: checked before anything is made
            from orch import startwhen

            ev = args.event or startwhen.DEFAULT
            ref = tickets.resolve_cli(root, args.start_when, json_output=getattr(args, "json", False))
            startwhen.check(root, None, ref, ev)
            start_when = startwhen.value(ref, ev)
        kept = None
        if args.keep_key is not None:  # ORCH-3022: keep the text's password or token as a key for this ticket
            from orch import keepkey, renew

            renew.not_helper(by(), renew.KEY_PERSON_ONLY)  # a person's action, like orch secret add
            texts = {"title": title, **{k: fields[k] for k in ("note", "done_when") if k in fields}}
            if long_text:
                texts[tickets.LONG_TEXT_FIELD] = long_text
            texts, kept = keepkey.take(root, args.keep_key, texts)
            title = texts.pop("title")
            long_text = texts.pop(tickets.LONG_TEXT_FIELD, None)
            fields.update(texts)
        elif long_text:  # ORCH-4312: the long text is checked with the other texts, before anything is made
            short = {k: fields[k] for k in ("note", "done_when") if k in fields}
            tickets.no_secret(root, {"title": title, **short, tickets.LONG_TEXT_FIELD: long_text}, "ticket")
        found_on = None
        if tickets.agent_actor(by()):  # ORCH-5931: a ticket a helper makes beside its own work is a finding
            from orch import worklimits

            found_on = worklimits.finding_of(root, _asking_ticket(root), args.parent)
            if found_on is not None:
                worklimits.refuse_finding(root, found_on)
        t = tickets.create(
            root,
            title,
            by(),
            args.parent,
            tickets.parse_ext_args(args.ext, lambda a: addons.active_ext_schema(root, a)),
            fields,
            title_auto=args.title_auto,
            plan_first=args.plan_first,
            epic=args.epic,
            release=args.release,
            human_review=None if args.human_review is None else args.human_review == "yes",
            waiting_on=start_when,
            space=args.space,
            pinned=args.pinned,
            found_on=found_on,
        )
        if kept is not None:
            keepkey.store(root, args.keep_key, kept, t, by())
            kept = None  # the value is in the key store now; nothing here holds it any more
            t = {**t, "kept_key": args.keep_key}
        if long_text:  # ORCH-4312: kept as note.md (a request file); a refused file leaves the ticket, named
            try:
                note_file = tickets.attach(
                    root, t["id"], tickets.PASTED_NAME, long_text.encode("utf-8"), by(), request=True
                )
                t = {**t, "long_text_file": note_file["name"]}
            except Refused:
                t = {**t, "long_text_failed": tickets.PASTED_NAME}
        watch_line = ""
        if start_when and start_when.get("workspace"):  # the ticket is kept: now the watch goes
            from orch import watch

            watch_line = watch.send_watch(root, t["id"])
        part = f" (sub-ticket of: {_lookup(root, args.parent)['title']})" if args.parent else ""
        bound_line = ""
        if binding is not None:
            from orch import sessions

            try:
                b = sessions.bind(root, binding[0], binding[1], t["id"], by())
                t = {**t, "bound_session": b.get("id")}
                bound_line = f"This session is bound to {t['key']} now: track the work there"
            except Refused as e:  # the ticket stays; only the binding failed
                bound_line = f"The session could not be bound to it: {e}"
        _out(
            args,
            t,
            f'Created {t["key"]} "{t["title"]}" [{t["id"]}]{part}'
            + (
                f". Kept the key {args.keep_key}; the text says [key {args.keep_key}]."
                if args.keep_key
                else ""
            )
            + (f". {_start_when_line(root, start_when, t)}" if start_when else "")
            + (f". {watch_line}" if watch_line else "")
            + (f". {bound_line}." if bound_line else ""),
        )
    elif cmd == "ticket" and sub == "tree":
        top = visible(root, tickets.load(root, args.id))
        everything = tickets.list_all(root)
        _out(args, top, "\n".join([top["title"], *_tree(everything, top)]))
    elif cmd == "ticket" and sub == "list":
        from orch import reads, standing, ticketindex, ticketsearch

        search = ticketsearch.needle(args.search)
        every = args.all or args.pinned  # ORCH-6227: a pinned ticket stays listed after it is closed
        picked = bool(search or args.waiting or args.blocked)
        places = ""
        if args.ext:  # an add-on's own tickets, read once (ORCH-603)
            ts, everything = reads.ticket_rows(root, args.status, every, args.ext), []
        elif args.json or search:  # the dashboard reads these rows in-process; a search needs the full texts
            ts = reads.ticket_rows(root, args.status, every)
            everything = ticketindex.rows(root)
        else:  # the text list needs only the index rows (ORCH-521), and the broken files from the same look
            with ticketindex.reuse():
                ts, everything = reads.index_list(root, args.status, every)
                args._broken_tickets = ticketindex.broken(root)
                if ts and not (
                    args.status or picked or args.pinned
                ):  # the whole list: the page's numbers, from the same look
                    places = _places_line(root, ts, everything)
        if args.pinned:
            ts = [t for t in ts if tickets.pinned(t)]
        if picked:  # the dashboard's own search and waiting split (R4.3)
            ts = ticketsearch.pick(ts, search, only_blocked=args.blocked, only_waiting=args.waiting)
        ids = {x["id"] for x in everything}
        hidden = (
            0
            if args.status or every or args.ext or picked
            else sum(1 for t in everything if t["status"] in ("done", "dropped"))
        )
        held_by = {} if args.json else standing.cannot_start(everything)
        txt = "\n".join(
            _line(t, held_by.get(t["id"]))
            + (" - parent missing" if not args.ext and t.get("parent") and t["parent"] not in ids else "")
            for t in ts
        ) or (
            "No orch workspace here yet."
            if _needs_setup(root)
            # an empty pick is not "no open tickets": the open ones are just not in it
            else "No pinned tickets."
            if args.pinned
            else f"No tickets in {tickets.STATUS_WORDS[args.status]}."
            if args.status
            else "No tickets yet."
            if args.all and not args.ext
            else "No open tickets."
        )
        txt += f"\n\n{places}" if places else ""
        if hidden and not args.json:
            txt += f"\n({hidden} finished - show them with: orch ticket list --all)"
        for name in getattr(args, "_broken_tickets", ()):  # ORCH-2019: never left out silently
            txt += "\n" + tickets.broken_file(name)
        if picked and not args.json and not _needs_setup(root):
            txt = _picked_text(args, ts, txt)
        _out(args, ts, txt)
    elif cmd == "ticket" and sub == "show":
        t = tickets.load(root, args.id)
        fresh = frozenset() if args.json else frozenset(q["id"] for q in tickets.new_answers(root, t))
        try:
            who = by()
        except Refused:
            who = ""
        if tickets.needs_pick_up(root, t, who, mark=not args.json):  # R2.6: the helper picks the answer up
            try:
                t = tickets.pick_up_answers(root, t["id"], who or tickets.SYSTEM, mark=not args.json)
            except (Refused, OSError):
                pass  # showing never fails on that note
        t = visible(root, t)
        _out(args, t, _show(t, root, fresh))
    elif cmd == "ticket" and sub == "export":
        from orch import ticketexport

        tid = visible(root, tickets.load(root, args.id))["id"]
        md = ticketexport.export(root, tid)
        _out(args, {"id": tid, "markdown": md}, md.rstrip("\n"))
    elif cmd == "ticket" and sub == "status":
        if (
            args.summary is not None and args.summary.strip()
        ):  # ORCH-3553 (a long one changes nothing); ORCH-4802: an empty one is left out
            tickets.set_summary(root, args.id, args.summary, by())
        who, person = _status_who(root, args, args.id, json.dumps({"status": args.status}), by())
        looked = _looked_at_this(root, args, args.id, args.status, person)
        hint = tickets.recheck_hint(root, args.id, args.status, who)
        granted = ownerpick.person_granted(root, who)  # ORCH-582: always used up; a draft's Done needs it
        t = tickets.set_status(
            root,
            args.id,
            args.status,
            who,
            superseded_by=args.superseded_by,
            person=person and granted,
            no_picture=args.no_picture,
        )
        closed = None
        if t["status"] == "review":  # ORCH-1741: merged with nothing open, or a security ok: no card
            from orch import reviewer

            closed = reviewer.close_now(root, t["id"])
            t = closed or t
        warn = _child_warning(root, t)
        if args.status in ("done", "waiting") and who.startswith("agent:") and tickets.draft_without_card(t):
            line = tickets.DRAFT_NO_CARD.replace("<id>", t.get("key") or t["id"])
            print(f"Warning: {line}", file=sys.stderr)  # ORCH-3548: warned, never refused
            warn = [*warn, line]
        shown = _with_notice(t, warn, looked)
        if not hint and who.startswith("agent:") and not closed:
            from orch import stuck

            hint = stuck.finish_hint(root, t)  # its pull request is still open
        if hint and t["status"] == "review":
            shown = {**shown, "next_step": hint}
        text = (
            tickets.KIDS_MESSAGE
            if args.status in ("done", "review") and tickets.waits_for_kids(t)
            else tickets.REVIEW_MESSAGE
            if args.status == "done" and t["status"] == "review"
            else tickets.PULL_WAIT_MESSAGE
            if args.status == "done" and t["status"] == "waiting"
            else tickets.CLOSED_ITSELF_MESSAGE
            if closed
            else shown.get("notice") or f"{t['title']} - {tickets.status_word(t)}"
        )
        _out(args, shown, text)
    elif cmd == "ticket" and sub == "edit":
        keys = ("owner", "due", "note", "done_when")
        fields = {k: getattr(args, k) for k in keys if getattr(args, k) is not None}
        if args.texts_stdin:  # ORCH-3417: a refused password in a text never shows in the process list
            if args.title is not None or args.note is not None or args.done_when is not None:
                raise Refused("With --texts-stdin the title, note and done-when come only on stdin.")
            texts = _ticket_texts_stdin(root, edit=True)
            args.title = texts.pop("title", None)
            fields.update(texts)
        kept = None
        if args.keep_key is not None:  # ORCH-4312: keep the new text's password or token as a key for it
            from orch import keepkey, renew

            renew.not_helper(by(), renew.KEY_PERSON_ONLY)  # a person's action, like orch secret add
            texts = {
                **({"title": args.title} if args.title is not None else {}),
                **{k: fields[k] for k in ("note", "done_when") if isinstance(fields.get(k), str)},
            }
            texts, kept = keepkey.take(root, args.keep_key, texts)
            if args.title is not None:
                args.title = texts.pop("title")
            fields.update(texts)
        if (
            args.title is None
            and not fields
            and args.parent is None
            and args.release is None
            and args.human_review is None
            and args.priority is None
            and args.keep_open is None
            and args.pinned is None
        ):
            raise Refused(
                "Say what to change: --title, --owner, --due, --note, --done-when, --parent, --release, "
                "--human-review, --priority, --keep-open or --pinned."
            )
        if args.human_review == "no":
            _person_only_review_off(args)
        if args.parent is not None:  # first, so a refused parent changes nothing else
            t = tickets.set_parent(root, args.id, args.parent, by(), args.if_revision)
            if args.if_revision is not None and t.get("revision") != args.if_revision:
                args.if_revision = t.get("revision")  # our own write: the other fields follow it
        if args.release is not None:
            t = tickets.set_release(root, args.id, args.release == "yes", by(), args.if_revision)
            if args.if_revision is not None and t.get("revision") != args.if_revision:
                args.if_revision = t.get("revision")  # our own write: the other changes follow it
        if args.human_review is not None:
            t = tickets.set_human_review(root, args.id, args.human_review == "yes", by(), args.if_revision)
            if args.if_revision is not None and t.get("revision") != args.if_revision:
                args.if_revision = t.get("revision")  # our own write: the other changes follow it
        if args.priority is not None:
            t = tickets.set_priority(root, args.id, args.priority, by(), args.if_revision)
            if args.if_revision is not None and t.get("revision") != args.if_revision:
                args.if_revision = t.get("revision")  # our own write: the other changes follow it
        if args.keep_open is not None:  # ORCH-2581
            t = tickets.set_kept_open(root, args.id, args.keep_open == "yes", by(), args.if_revision)
            if args.if_revision is not None and t.get("revision") != args.if_revision:
                args.if_revision = t.get("revision")  # our own write: the other changes follow it
        if args.pinned is not None:  # ORCH-6227
            t = tickets.set_pinned(root, args.id, args.pinned == "yes", by(), args.if_revision)
            if args.if_revision is not None and t.get("revision") != args.if_revision:
                args.if_revision = t.get("revision")  # our own write: the other changes follow it
        if args.title is not None or fields:
            t = tickets.edit(root, args.id, args.title, by(), fields, args.if_revision)
        if kept is not None:
            keepkey.store(root, args.keep_key, kept, t, by())
            kept = None  # the value is in the key store now; nothing here holds it any more
            t = {**tickets.load(root, t["id"]), "kept_key": args.keep_key}
        kept_line = (
            f" Kept the key {args.keep_key}; the text says [key {args.keep_key}]." if args.keep_key else ""
        )
        _out(args, t, f"Saved (revision {t['revision']}).{kept_line}")
    elif cmd == "ticket" and sub == "order":
        changed = tickets.set_lane_order(root, args.lane, args.ids, by())
        _out(
            args,
            {"lane": args.lane, "order": args.ids, "changed": [t["id"] for t in changed]},
            f"Order saved for {len(args.ids)} tickets ({len(changed)} moved).",
        )
    elif cmd == "ticket" and sub == "set":
        _ticket_set(args, root, by)
    elif cmd == "ticket" and sub == "summary":
        t = tickets.set_summary(root, args.id, args.text, by())
        _out(args, t, "Summary saved.")
    elif cmd == "ticket" and sub == "outcome":
        t = tickets.set_outcome(
            root, args.id, by(), changed=args.changed, why=args.why, not_included=args.not_included
        )
        _out(args, t, "Outcome saved.")
    elif cmd == "ticket" and sub == "artifacts":
        from orch import copyfiles

        copyfiles.gather(root, args.id)  # ORCH-4726: also what a helper made in a working copy
        rows = tickets.artifacts_list(root, args.id)
        lines = [f"{r['name']}  {tickets.size_text(r['size'])}  {r['mtime']}  {r['path']}" for r in rows]
        words = {"proof": "evidence of a task", "phone": "from the phone"}
        lines += [
            f"{r['name']}  {tickets.size_text(r['size'])}  {words[r['from']]}  {r['path']}"
            for r in tickets.other_files(root, args.id)
        ]
        _out(
            args,
            rows,
            "\n".join(lines) or "No files yet. Put them in: orch ticket artifacts-dir " + args.id,
        )
    elif cmd == "ticket" and sub == "title":
        t = tickets.set_auto_title(root, args.id, args.title, by(), args.description)
        _out(args, t, f'Title written: "{t["title"]}"')
    elif cmd == "ticket" and sub == "tidy":
        fields = {k: getattr(args, k) for k in ("owner", "due", "done_when") if getattr(args, k)}
        est = {
            "minutes": tickets.parse_range(args.estimate_minutes, "minutes"),
            "cost": tickets.parse_range(args.estimate_cost, "cost"),
        }
        extra = {k: getattr(args, k) for k in tickets.PREPARE_FIELDS if getattr(args, k)}
        t = tickets.tidy(root, args.id, args.title, by(), fields, args.description, est, extra, args.kind)
        _out(args, t, f'Tidied: "{t["title"]}"')
    elif cmd == "ticket" and sub == "found":
        raw = sys.stdin.buffer.read() if not term.is_terminal(sys.stdin) else b""
        macheld.refuse_if_held(root, raw, "stdin")  # mac.md §2.1: it becomes part of the ticket
        try:
            data = json.loads(raw.decode("utf-8")) if raw.strip() else None
        except ValueError:
            raise Refused(
                'What I found is read as JSON from stdin: {"sources": [{"name": ..., "link": ..., '
                '"lines": ...}], "facts": [...]}. This was not valid JSON.'
            ) from None
        if data is None:
            raise Refused(f"Pipe the What I found JSON in: orch ticket found {args.id} < found.json")
        t = tickets.set_found(root, args.id, data, by())
        _out(
            args,
            t,
            f"What I found: {tickets.sources_words(t['found'])}.",
        )
    elif cmd == "ticket" and sub == "prepared":
        t = tickets.prepared(root, args.id, by())
        _out(args, t, history.lines(root, t)[-1].get("text", "Prepared"))
    elif cmd == "ticket" and sub == "kind":
        t = tickets.set_kind(root, args.id, args.name, by())
        _out(args, t, f"Kind: {tickets.KINDS[tickets.kind(t)]}")
    elif cmd == "ticket" and sub == "model" and args.name == "up":
        from orch import modelpick, runs
        from orch import runs_live as _live

        tid = tickets.resolve(root, args.id)
        mine = os.environ.get("ORCH_TICKET")
        helper = os.environ.get("ORCH_RUN") or tickets.agent_tool()
        if helper and mine and tickets.resolve(root, mine) != tid:
            raise Refused(
                f"This run works on {mine}, not on {args.id}: a helper moves up only its own ticket."
            )
        t, moved = tickets.move_up(root, tid, args.why or "", by())
        live = _live.switch_model(root, t["id"], "opus", by()) if moved else False
        step = moved and not live and bool((runs.read(root, t["id"]) or {}).get("model_switch"))
        _out(
            args,
            t,
            f"It already runs on {modelpick.LABELS[(modelpick.chosen(t) or {}).get('name') or 'opus']}."
            if not moved
            else "Moved up to Opus. "
            + (
                "Finish this reply now: orch switches this conversation to Opus and you go on from there."
                if live
                # ORCH-5710: a one-step run: "the next start" read as the end of the helper's part
                else "End this reply now: orch starts the next turn on Opus by itself and you go on there."
                if step
                else "The next start runs on Opus."
            ),
        )
    elif cmd == "ticket" and sub == "model":
        from orch import modelpick

        if args.why:
            raise Refused("--why goes with up only.")
        from orch import runs_live as _live

        t = tickets.set_model(root, args.id, args.name, by())
        # a person's choice reaches a running helper at its next turn end (owner 17 Nov: no /model by hand)
        live = args.name in modelpick.MODELS and _live.switch_model(root, t["id"], args.name, by(), up=False)
        _out(
            args,
            t,
            f"Model: {modelpick.label(t)}. "
            + (
                "The running helper switches when its turn ends."
                if live
                else "It applies from the next start."
            )
            if modelpick.label(t)
            else "orch picks the model again on the next start.",
        )
    elif cmd == "ticket" and sub == "plan":
        t = tickets.set_plan(root, args.id, args.goal, args.not_included, by())
        _out(args, t, "Plan written.")
    elif cmd == "ticket" and sub == "attach":
        data = sys.stdin.buffer.read(tickets.ATTACH_MAX + 1)
        folder = tickets.FEEDBACK_DIR if args.feedback else None
        hit = None if folder or args.request else tickets.already_in_results(root, args.id, args.name, data)
        if hit:  # ORCH-3940: a file in the artifacts folder is on the ticket already, any type
            _out(
                args,
                {**hit, "already": True},
                f"Already on the ticket under Files: {hit['name']}. Every file in the artifacts folder shows "
                "there by itself; nothing to attach.",
            )
        else:
            # ORCH-2437: the command line keeps the original a helper made (pptx, docx, xlsx, pdf), not only
            # pictures of it; ORCH-2742: a person's request or feedback file from the page may be a PDF or an
            # Office document too (the dashboard attaches through this command)
            r = tickets.attach(
                root,
                args.id,
                args.name,
                data,
                by(),
                folder=folder,
                request=args.request,
                originals=True,
                any_type=True,  # ORCH-3941: a helper's result or the person's own file, any type
            )
            _out(args, r, f"Attached {r['name']} ({tickets.size_text(r['size'])}): {r['path']}")
    elif cmd == "ticket" and sub == "artifacts-dir":
        d = tickets.artifacts_dir(root, args.id)
        # the short form only where it resolves: a helper in its ticket copy (or a sub-folder) gets the full
        # folder of the real ticket, else its files land in the copy and never reach the ticket (ORCH-3547)
        here = Path.cwd().resolve() == Path(root).resolve()
        shown = d.relative_to(root).as_posix() if here else str(d)
        _out(args, {"path": shown}, shown)
    elif cmd == "ticket" and sub == "changes":
        who = tickets.acting_by(args)
        t = tickets.ask_for_changes(root, args.id, args.text, who)
        _out(args, t, f"{t['title']} - sent back with your note. A helper picks it up.")
    elif cmd == "ticket" and sub == "patch":
        who, person = _status_who(root, args, args.id, args.data, by())
        try:
            status = json.loads(args.data).get("status")
        except (ValueError, AttributeError):
            status = None
        looked = _looked_at_this(root, args, args.id, status, person)
        granted = ownerpick.person_granted(root, who)  # ORCH-582: always used up; a draft's Done needs it
        t = tickets.patch(root, args.id, args.if_revision, args.data, who, person=person and granted)
        warn = _child_warning(root, t)
        shown = _with_notice(t, warn, looked)
        _out(
            args,
            shown,
            tickets.REVIEW_MESSAGE
            if status == "done" and t["status"] == "review"
            else shown.get("notice") or f"{t['id']} changed (revision {t['revision']})",
        )
    elif (cmd == "ticket" and sub == "wait") or cmd == "wait":
        t = tickets.wait(
            root,
            args.id,
            args.until,
            args.on,
            by(),
            args.clear,
            getattr(args, "event", None),
            getattr(args, "workspace", None),
            getattr(args, "also", False),
        )
        said = (
            _wait_said(root, t, args)
            if args.clear or len(tickets.waits_of(t)) > 1 or t.get("kept_question")
            else f"{t.get('key') or t['id']} is waiting"
            + (
                f" until {net.when(t['waiting_on']['until'])} (local time)"
                if args.until
                else f" {tickets.wait_words(t['waiting_on'], root)}"
            )
            + (f". {t['watch_note']}" if t.get("watch_note") else "")
            + (f". Added the link {t['added_link']} to the ticket" if t.get("added_link") else "")
            + (
                f". Note: this replaced the wait {t['replaced_wait']}; to keep it too, add --also"
                if t.get("replaced_wait")
                else ""
            )
        )
        later = _wait_start(root, t, args)
        _out(args, t, said.rstrip(".") + later if later else said)  # `later` starts with its own full stop
    elif cmd == "check" and sub == "add":
        t, c = tickets.check_add(root, args.id, args.text, by(), args.covers)
        c = history.shown_item(root, t, "checklist", c)
        _out(args, c, f"Added to the checklist: {c['text']}  [{c['id']}]")
    elif cmd == "check" and sub == "wont-do":
        who = tickets.acting_by(args)
        t, c = tickets.check_wont_do(root, args.id, args.check, who, args.reason)
        c = history.shown_item(root, t, "checklist", c)
        _out(args, c, f"{c['id']}: Won't do. Open it again: orch check reopen {args.id} {c['id']}")
    elif cmd == "check" and sub == "record":
        t, c = tickets.check_record(root, args.id, args.check, args.ran, args.exit_code, args.output, by())
        c = history.shown_item(root, t, "checklist", c)
        _out(args, c, f"Recorded for {c['id']}: {c['evidence'][-1]['ref']}")
    elif cmd == "check" and sub == "note":
        t, c = tickets.check_note(root, args.id, args.check, args.text, by())
        c = history.shown_item(root, t, "checklist", c)
        state = "done" if c.get("done") else "still open"
        _out(args, c, f"Note kept on {c['id']} ({state}).")
    elif cmd == "check" and sub in ("edit", "move", "remove", "reopen", "start", "stop"):
        who = by()
        if sub == "edit":
            t, c = tickets.check_edit(
                root, args.id, args.check, args.text, who, args.if_revision, args.was, args.covers
            )
            msg = f"{c['id']} renamed."
        elif sub == "move":
            t, c = tickets.check_move(root, args.id, args.check, args.after, who)
            msg = f"{c['id']} now follows {args.after}."
        elif sub == "remove":
            t, c = tickets.check_remove(root, args.id, args.check, who)
            msg = f"{c['id']} removed. It and its evidence are kept in the history."
        elif sub == "reopen":
            t, c = tickets.check_reopen(root, args.id, args.check, who)
            msg = f"{c['id']} is open again. Its evidence stays in the history."
        elif sub == "start":
            t, c = tickets.check_start(root, args.id, args.check, who)
            msg = f"{c['id']}: {who} is on it."
            from orch import holders

            if warn := holders.family_warnings(root, t, c):  # ORCH-2510: a parent/sub-ticket on the same step
                msg += "\n" + "\n".join(warn)
        else:
            t, c = tickets.check_stop(root, args.id, args.check, who)
            msg = f"{c['id']}: no longer marked as being worked on."
        _out(args, history.shown_item(root, t, "checklist", c), msg)
    elif cmd == "check":
        extra = {k: getattr(args, k) for k in ("title", "role") if getattr(args, k)}
        # the summary says what came out of the step: it goes on ONE proof (the file, else the first one)
        kinds = [k for k in ("command", "note", "pr", "commit", "url") if getattr(args, k)]
        shorthand = [json.dumps({"type": k, "ref": getattr(args, k), **extra}) for k in kinds]
        if args.summary and shorthand and not args.file:
            shorthand[0] = json.dumps({**json.loads(shorthand[0]), "summary": args.summary})
        tickets.refuse_secret_in_evidence(root, args.evidence + shorthand)  # before a file is copied (R5.2)
        if len(args.file) > MAX_CHECK_FILES:
            raise Refused(f"At most {MAX_CHECK_FILES} files per step.")
        if args.file:
            # no orphan copy for a wrong id, a step set aside or evidence that is refused afterwards
            tickets.check_takes_evidence(root, args.id, args.check, args.evidence + shorthand, args.proves)
            for i, f in enumerate(args.file):  # the summary goes on the first file only
                attached = tickets.attach_file(
                    root, args.id, f, args.title, args.role, args.summary if i == 0 else None, by=by()
                )
                shorthand.append(json.dumps(attached))
        t, c = tickets.check_done(
            root, args.id, args.check, args.evidence + shorthand, by(), args.proves, args.summary
        )
        kept = c["evidence"][-len(args.file) :] if args.file else []  # the files of this call, in order
        shown = kept or c["evidence"][-1:]
        copied = [e for e in kept if tickets.proof_present(root, e)]
        _out(
            args,
            history.shown_item(root, t, "checklist", c),
            f"Done: {c['text']} (evidence: {', '.join(e['ref'] for e in shown)})"
            + "".join(f"\nEvidence copied: {e['ref']} ({e['text']})" for e in copied),
        )
    elif cmd == "log":
        t = tickets.log(root, args.id, args.text, by())
        h = history.lines(root, t)[-1]
        _out(args, h, f"{h['at']} {h['by']}: {tickets.history_line(h['text'], t['checklist'])}")
    elif cmd == "ask" and args.in_conversation:
        if (
            args.take_back
            or args.phone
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
            raise Refused(
                "--in-conversation goes with the person's words only: "
                "orch ask <ticket> --in-conversation q3 '<their words>'."
            )
        q = tickets.answered_in_conversation(root, args.id, args.in_conversation, args.text, by())
        _out(args, q, f"Closed {q['id']}: answered in the conversation.")
    elif cmd == "ask" and args.take_back:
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
        _out(
            args,
            q,
            f"Taken back {q['id']}." if changed else f"{q['id']} was already taken back.",
        )
    elif cmd == "ask":
        if args.phone and "relay" not in addons.active(root):
            raise Refused(addons.not_on_message(root, "relay"))
        if (args.preview or args.scope) and not args.phone:
            raise Refused("--preview and --scope go with --phone.")
        card = cli_review.has_card_flags(args)
        if card and args.because is not None:
            # ORCH-6331: helpers write a card's reason as --because, like a plain question's: it is --why
            if args.why is not None:
                raise Refused("A card has one reason: give --why or --because, not both.")
            args.why, args.because = args.because, None
        if card and (args.phone or args.kind or args.action):
            flags = {"--phone": False, "--kind": True, "--action": True}
            raise Refused(
                "A card does not go with --phone, --kind or --action.",
                hint=refusals.again(drop=flags),
            )
        if card and args.idea:
            raise Refused("--idea goes with a plain question, not a card: each idea gets Keep, Later or No.")
        if (args.group is not None or args.ref or args.describe) and not card:
            raise Refused(
                "--group, --ref and --describe go with a card (--draft, --choose, --plan or --link)."
            )
        if not card and (shown := [f for f in ("file", "before", "after", "open") if getattr(args, f)]):
            # ORCH-2511: a plain question shows only its text; the file was dropped without a word
            flags = " and ".join(f"--{f}" for f in shown)
            raise Refused(
                f"A plain question shows only its text, so {flags} would not be seen. Put it on a card: "
                f'orch ask {args.id} "<question>" --draft "<title>" --{shown[0]} <{_ASK_SHOWN[shown[0]]}> '
                '--then "<what happens after the answer>"'
                + (" (--before goes with --after)." if shown == ["before"] else ".")
            )
        if args.merge and not card:
            raise Refused("--merge goes with a link card: --link TITLE --open <pull request address>.")
        if args.ci_shots and not card:
            raise Refused(
                "--ci-shots goes with a card, e.g. --draft TITLE --ci-shots <pull request address>."
            )
        if args.release and not args.merge:
            raise Refused("--release goes with --merge.")
        if not args.kind and not args.action:  # an add-on's or orch's own question words itself
            cardkinds.refuse_bad_question(args.text or "", list(args.option or []), bool(card))
            if tickets.agent_actor(by()):  # ORCH-5931: Review never fills up without end
                from orch import worklimits

                worklimits.refuse_card(root, tickets.resolve(root, args.id), args.text or "")
        if card:  # the card goes where every question goes; a phone shows it from the stack
            t, q = cli_review.ask_card(
                args,
                root,
                tickets.resolve_cli(root, args.id, json_output=args.json),
                by(),
                from_ticket=_asking_ticket(root),  # ORCH-5659: a card names the asking helper's ticket too
            )
        else:
            t, q = tickets.ask(
                root,
                args.id,
                args.text,
                args.option,
                args.recommend,
                by(),
                args.kind,
                args.action,
                args.check,
                because=args.because,
                if_wait=args.if_wait,
                facts=args.fact,
                said=args.said,
                due=args.due,
                ideas=args.idea,
                # a helper's plain question brings answers to pick (ORCH-2177); an add-on's or orch's own
                # question (--kind, --action) words itself, and a person's own question gets the hint
                needs_answers=cardkinds.ASK_NEEDS_ANSWERS
                if not args.kind and not args.action and tickets.agent_actor(by())
                else None,
                from_ticket=_asking_ticket(root),
                reuse_answer=not args.kind and not args.action and tickets.agent_actor(by()),
                previewed=bool(args.preview or args.scope),
            )
            if q.get("answer") is not None:  # ORCH-4722: the person said it already: no second card
                _out(
                    args,
                    history.shown_item(root, t, "questions", q),
                    f"Not asked again: {q['id']} on this ticket is the same question, answered at "
                    f"{q.get('answered_at')}: {q['answer']}\nNext: go on with that answer. If this is a new "
                    "case, say in the question what is different.",
                )
                return 0
        lone = False
        pic_warn: list[str] = []
        if card:
            # ORCH-3205: a picture the phone will not get is said now, while the helper can still fix it
            with contextlib.suppress(Refused, OSError, ValueError, KeyError, TypeError):
                from orch import phone_view

                if isinstance(q.get("card"), dict):
                    pic_warn = phone_view.card_phone_problems(root, t["id"], q["card"], q.get("shown") or {})
        elif not _questions_to_phone(root, t["id"], q):
            pass  # ORCH-4150: questions are off on the phone or it is quiet hours: sent later (orch.notify)
        elif args.phone:
            lone = relay.no_phone(root, check=True)  # ORCH-2550: before the send, so its log says the same
            cli_clients.send_phone_question(root, t["id"], q, args.preview, args.scope)
        elif onesend.relay_ready(root):
            # D3 (ORCH-2833): every question goes to all the person's devices; no Mobile mode, no choice. A
            # relay that does not answer costs `orch ask` a few seconds at most: the outbox sends it later
            tok = relay._post_timeout.set(onesend.ASK_POST_TIMEOUT)
            try:
                with contextlib.suppress(Refused):  # the question is saved either way
                    cli_clients.send_phone_question(root, t["id"], q)
            finally:
                relay._post_timeout.reset(tok)
        _out(
            args,
            q,
            f"Asked {q['id']}"
            + (f" on {', '.join(tickets.checks_of(q))}" if q.get("check") else "")
            + f", waiting. {t['title']} is now waiting for an answer."
            + _changed_hint(root, t, q, by())
            + ("\n" + relay.NO_PHONE.format("question") if lone else "")
            + "".join("\nWarning: " + w for w in pic_warn[:20])
            + (
                "\n" + _command_hint(t, q, held)
                if (held := None if card else _held_command(root, args.text or ""))
                else "\n" + cardkinds.FILE_OPTIONS_HINT
                if not card
                and not args.kind
                and not q.get("ideas")
                and cardkinds.options_in_file(args.text, list(args.option or []))
                else ""  # the Next line says what happens with the ideas (nextstep)
                if q.get("ideas")
                else "\n" + cardkinds.ASK_HINT
                if not card and not args.kind and not (args.option and args.recommend)
                else ""
            ),
        )
    elif cmd == "answer" and args.discard:
        if args.answer is not None:
            raise Refused("--discard goes without an answer: orch answer <ticket> q3 --discard.")
        # ORCH-5522: a page's Discard names the question as it showed it: one changed since stays open
        given = getattr(args, "question_digest", None)
        if given is not None and not re.fullmatch(r"[0-9a-f]{64}", given):
            raise Refused("This question changed or can't be checked. Ask again.")
        who = tickets.acting_by(args)
        # the one Discard path (the phone's too): the phones drop the card, the helper is told
        t, q, changed = relay.discard_question(
            root, args.id, args.question, who, expected_question_digest=given
        )
        _out(
            args,
            history.shown_item(root, t, "questions", q),
            f"Discarded {q['id']}. The helper is told; the ticket can move on."
            if changed
            else f"{q['id']} was already discarded.",
        )
    elif cmd == "answer":
        if args.answer is None:
            raise Refused('Give the answer: orch answer <ticket> q3 "<your answer>" (or --discard).')
        # a person's answer needs the person's proof (H1); an agent answers as itself, whatever --by says.
        # The question is read BEFORE it is shown for the proof: if it changes after that, the answer refuses.
        shown_q = next(
            (x for x in tickets.load(root, args.id).get("questions") or [] if x.get("id") == args.question),
            None,
        )
        if shown_q is not None:
            tickets.refuse_if_taken_back(shown_q)  # said before anything is asked of the person
        shown_digest = tickets.question_digest(shown_q)  # no question shown: any answer is refused
        given = getattr(args, "question_digest", None)
        if given is not None and not re.fullmatch(r"[0-9a-f]{64}", given):
            raise Refused("This question changed or can't be checked. Ask again.")
        if given is not None and given != shown_digest:
            raise Refused(
                f"{args.question} changed after it was shown. Look at the question again, then answer."
            )
        who = tickets.acting_by(args)
        if who.startswith("agent:") and relay.asked_to_phones(root, args.id, args.question):
            raise Refused("This question was sent to the phones. Only a person answers it.")
        if who.startswith("agent:") and (shown_q or {}).get("kind") == "relay:answer":
            raise Refused("Only your person presses Send on this answer to another workspace.")
        if who.startswith("agent:") and (shown_q or {}).get("kind") == "relay:request":
            # ORCH-2575: whether a workspace's new request is worked on here is the person's call
            raise Refused(
                "This new request from another workspace waits for your person's OK. Only they answer it."
            )
        if who.startswith("agent:") and (shown_q or {}).get("kind") == "relay:allow":
            # ORCH-5295: the Allow for a task, a start request or a command from outside is the person's
            # (R3.2); a helper that answered the card itself gave it. Refused here, so the card stays open
            raise Refused(
                "This Allow for a task from another workspace waits for your person. Only they answer it."
            )
        if who.startswith("agent:") and (shown_q or {}).get("kind") == "relay:loop":
            # ORCH-6254: a helper never carries its own talk with another workspace on
            raise Refused("Whether this talk with another workspace goes on waits for your person.")
        if who.startswith("agent:") and (shown_q or {}).get("kind") == "relay:webhook-hold":
            # ORCH-4404: a held webhook call is released or dropped only by the person
            raise Refused(
                "This held webhook call waits for your person's Release or Drop. Only they answer it."
            )
        # ORCH-582: a draft is answered only with the signed-in dashboard's one-time person grant
        granted = ownerpick.person_granted(root, who)  # always used up, so no child inherits it
        person = ownerpick.is_draft_card(shown_q) and granted
        t, q = tickets.answer(
            root,
            args.id,
            args.question,
            args.answer,
            who,
            args.via,
            expected_question_digest=shown_digest,
            person=person,
        )
        with contextlib.suppress(
            Refused
        ):  # the answer is saved; a busy run only delays it reaching the agent
            runs_live.pass_answer(root, t["id"], q, who, wait=False)
        if q.get("kind") == "relay:answer" or (
            q.get("kind") == "relay:request" and str(q.get("answer")).startswith(relay.REQUEST_NO)
        ):
            with contextlib.suppress(Refused, OSError, ValueError):
                relay.apply_request_answers(root)  # ORCH-6261: Send and Decline leave at once
        note = _addon_note(root, q)
        key = re.search(r"\[key ([a-z][a-z0-9-]*)\]", str(q.get("answer") or ""))
        if key and "[key " not in args.answer:  # ORCH-5203: the pasted key was kept, the answer names it
            kept = (
                f"Your answer held a key. orch kept it as {key[1]} for this ticket, and the ticket says "
                f"[key {key[1]}] in its place. Its helper uses it with: orch secret env {key[1]} -- <command>"
            )
            note = f"{kept}\n{note}" if note else kept
        if q.get("kind") == "wait:start-when" and q.get("answer") not in (q.get("options") or []):
            from orch import startwhen  # ORCH-5397: own words start nothing; say so and what does

            said = [str(h.get("text") or "") for h in history.lines(root, t) if isinstance(h, dict)]
            # only the line written right after this answer, never an earlier answer's
            at = max((i for i, x in enumerate(said) if x.startswith(f"Answered {q['id']}: ")), default=None)
            line = (
                next((x for x in said[at + 1 : at + 2] if x.startswith(startwhen.NOTHING_STARTED)), None)
                if at is not None
                else None
            )
            if line:
                note = f"{line}\n{note}" if note else line
        if q.get("kind") == "relay:allow" and args.via in (None, "cli") and _person_at_terminal():
            # ORCH-2530: a person answered the card at a terminal: applied now, in their own process, so the
            # allow that goes back is theirs (the later automation pass has no terminal, and an allow it sends
            # for a CLI answer is a helper's, which the other workspace refuses). Answers from the dashboard
            # or a phone are applied by the next relay pass, as before.
            with contextlib.suppress(Refused, OSError):
                if relay.apply_allow_answers(root):
                    note = None
        _out(
            args,
            history.shown_item(root, t, "questions", q),
            f"Answered: {q['answer']}" + (f"\n{note}" if note else ""),
        )
    elif cmd == "ref":
        _ref(args, root, by)
    elif cmd == "publish":
        cli_clients.run_publish(args, root, _out)
    elif cmd == "relay":
        cli_clients.run_relay(args, root, _out)
    elif cmd == "ext" and args.sub == "unset":
        addon = args.target.partition(".")[0]
        t = tickets.ext_unset(
            root, args.id, args.target, by(), args.if_revision, addons.active_ext_schema(root, addon)
        )
        _out(args, (t.get("ext") or {}).get(addon, {}), f"ext.{args.target} removed from {t['id']}")
    elif cmd == "ext":
        t = tickets.ext_set(
            root,
            args.id,
            args.addon,
            args.data,
            by(),
            args.if_revision,
            addons.active_ext_schema(root, args.addon),
            replace=args.replace,
        )
        _out(args, t["ext"][args.addon], f"ext.{args.addon} set on {t['id']}")


def _ref_merge(args, root: Path, who: str) -> None:
    """A person's Merge on a pull request left open (Home, `orch needs`): the same merge as the Merge card
    (ghmerge: the person's own GitHub login, only the commit that was shown); the reference then says
    merged."""
    from orch import ghmerge

    if not who.startswith("human:") or tickets.agent_tool():
        raise Refused("Only a person merges this. Ask the person to press Merge on Home.")
    t = tickets.load(root, args.id)
    rows = refs.all_refs(root, t)
    ref = next(
        (
            r
            for n, r in rows
            if (str(n) == args.target if args.target.isdigit() else r.get("url") == args.target)
        ),
        None,
    )
    key = t.get("key") or t["id"]
    if ref is None or not ghmerge.is_pr_url(ref.get("url")):
        raise Refused(f"{key} has no GitHub pull request {args.target}. See them: orch ref list {key}")
    url = ref["url"]
    # What the row said is checked again now, at GitHub: the kept look is a file any helper can write.
    now = ghmerge.checks(url)
    if now is None:
        raise Refused(f"GitHub did not show the pull request, so nothing was merged. {ghmerge.OPEN_IT}")
    if now["state"] != "MERGED":  # merged before (a second click) is fine; anything else must be ready
        if now["state"] != "OPEN":
            raise Refused(f"The pull request is not open on GitHub, so nothing was merged. {ghmerge.OPEN_IT}")
        if now["head"] != args.head:
            raise Refused("The pull request changed after it was shown. Look at it again, then merge.")
        if now["green"] is not True:
            raise Refused(
                f"Its checks have not all passed right now, so nothing was merged. {ghmerge.OPEN_IT}"
            )
    # the merge itself takes only this commit (--match-head-commit), so nothing newer than what was checked
    got = ghmerge.merge(url, args.head, add_review=False)  # one click never adds the person's review
    line = (
        f"The pull request was merged already on GitHub ({got['login']}): {url}"
        if got["already"]
        else f"Merged the pull request on GitHub as {got['login']}: {url}"
    )
    with contextlib.suppress(Refused, OSError):  # merged on GitHub; the note and the shown state are extras
        tickets.ref_set(root, t["id"], url, "merged", who)
        tickets.note_history(root, t["id"], who, line)
    _out(args, {"merged": True, "already": got["already"], "url": url}, line)


def _past_the_queue(root: Path, urls: list[str], key: str) -> None:
    """ORCH-450: with the merge queue on, every merge into its base branches goes through the queue, where it
    is checked in a queue group on top of the base. `orch ref wait --merge` refuses those, before any wait."""
    from orch import mergequeue, prwait

    queue = mergequeue.Queue(root)
    bases = queue.snapshot["bases"]
    if not bases:
        return
    for url in urls:
        v = prwait.Live(url).view()
        base = str((v or {}).get("baseRefName") or "")
        if v is None or base in bases:
            into = base or " / ".join(bases)
            raise Refused(
                f"Merges into {into} go through the merge queue, never past it. Mark {url} ready, then run: "
                f"orch {' '.join(queue.add_args(url, key))}"
            )


def _owner_merges(root: Path, t: dict, url: str, who: str, carded: list):
    """ORCH-305 (owner 17 Nov, option A): GitHub holds a pull request that changes a CI workflow until the
    owner approves it, so on green it is not merged here: one Merge card for the owner is made instead, with
    the check of the workflow lines (ghmerge.workflow_check), and the owner's click approves and merges it
    with their own login. The answer is the reason prwait gives for not merging; None (no workflow file)
    lets the merge go on."""
    from orch import ghmerge

    def check(head: str) -> str | None:
        if ghmerge.workflow_check(url, head) is None:
            return None
        key = t.get("key") or t["id"]
        ns = build_parser(helps=False).parse_args(
            ["ask", t["id"], f"Merge the CI workflow change of {key}?", "--link", "CI workflow change",
             "--open", url, "--merge", "--then", "It is merged on GitHub with your own login."]
        )  # fmt: skip
        _, q = cli_review.ask_card(ns, root, t["id"], who)
        carded.append(q["id"])
        return f"it changes a CI workflow, so the owner merges it with the Merge card {q['id']} on {key}"

    return check


def _reopened(root: Path, t: dict, who: str) -> list[str]:
    """#1318: the ticket's pull requests recorded as closed that GitHub shows open again (reopened).
    A recorded state is only what was last seen, so it is asked about before ref wait refuses;
    each one found open is recorded as open. Merged stays final. No answer from GitHub keeps the
    recorded state."""
    from orch import prwait

    out = []
    for r in t.get("refs") or []:
        url = r.get("url") if isinstance(r, dict) else None
        if not prwait.is_pr_url(url) or (r.get("status") or "") != "closed" or url in out:
            continue
        try:
            state = (prwait.Live(url).view() or {}).get("state")
        except (Refused, OSError):
            continue
        if state == "OPEN":
            out.append(url)
            with contextlib.suppress(Refused, OSError):
                tickets.ref_set(root, t["id"], url, "open", who)
    return out


def _ref_wait(args, root: Path, who: str) -> None:
    """Wait for the ticket's pull requests' checks one after the other, without an AI call (prwait). Each
    verdict goes on the ticket (a history line and the reference's state); with --merge each one is merged on
    green before the next is waited for. Stops at the first that is not green (or not merged). Exit 1 then."""
    from orch import prwait, stuck

    t = tickets.load(root, args.id)
    key = t.get("key") or t["id"]
    rows = refs.all_refs(root, t)
    if args.targets:
        urls = []
        for target in args.targets:
            ref = next(
                (r for n, r in rows if (str(n) == target if target.isdigit() else r.get("url") == target)),
                None,
            )
            if ref is None or not prwait.is_pr_url(ref.get("url")):
                raise Refused(f"{key} has no GitHub pull request {target}. Link it: orch ref add {key} <url>")
            urls.append(ref["url"])
    else:
        urls = stuck.open_pulls(t) or _reopened(root, t, who)
        if not urls:
            raise Refused(f"{key} has no open GitHub pull request. Link one: orch ref add {key} <url>")
    if args.merge:
        for q in t.get("questions") or []:
            if q.get("answer") is None and review.merge_url(q) in urls:
                url = review.merge_url(q)
                raise Refused(f"A person merges {url} with the Merge card on {key}; it is not merged here.")
    if args.merge:
        _past_the_queue(root, urls, key)
    if args.timeout < 1:
        raise Refused("--timeout is a number of minutes, at least 1.")
    done = []
    for url in urls:
        carded: list[str] = []
        o = prwait.run_one(
            url,
            args.merge,
            timeout=args.timeout * 60,
            before_merge=_owner_merges(root, t, url, who, carded) if args.merge else None,
        )
        if carded and o.status == "held":  # green, and the owner's Merge card is made: no hand push
            o.status = "owner merges"
        done.append(o)
        if not args.json:
            for name, state in o.verdict.checks if o.verdict else []:
                print(f"  {name}\t{state}")
            print(o.line)
        with contextlib.suppress(Refused, OSError):  # the verdict is said; the ticket lines are extras
            tickets.note_history(root, t["id"], who, o.line)
            if o.status:
                tickets.ref_set(root, t["id"], url, o.status, who)
        if not o.ok:
            break
    args._exit = 0 if all(o.ok for o in done) and len(done) == len(urls) else 1
    shown = [
        {
            "url": o.url,
            "ok": o.ok,
            "status": o.status,
            "line": o.line,
            "green": bool(o.verdict and o.verdict.green),
        }
        for o in done
    ]
    if args.json:
        _out(args, shown, "")
    else:
        nextstep.remember(args, shown)


def _ref(args, root: Path, by) -> None:
    kinds = refs.active_kinds(root)
    if args.sub == "add":
        t, ref, added = tickets.ref_add(root, args.id, args.target, by(), args.kind, args.title, kinds)
        key = t.get("key") or t["id"]
        message = (
            f"Added link to {key}: {refs.target(ref)}"
            if added
            else f"{key} already has this link: {refs.target(ref)}"
        )
        _out(args, history.shown_item(root, t, "refs", ref), message)
    elif args.sub == "list":
        t = history.shown_ticket(root, tickets.load(root, args.id))  # the rows carry each ref's `by`
        rows = refs.all_refs(root, t)
        if args.json:
            _out(args, [{"n": n, **ref, "view": refs.describe(ref, kinds, root)} for n, ref in rows], "")
        elif not rows:
            key = t.get("key") or t["id"]
            print(f"{key} has no links yet. Add one: orch ref add {key} <url>")
        else:
            for n, ref in rows:
                d = refs.describe(ref, kinds, root)
                value = refs.one_line(d["title"], 300)
                suffix = " (On this computer only)" if ref.get("local") else ""
                print(
                    f"  {n}  {d['type']}  {value}{suffix}"
                    + (f"  {d['status'].capitalize()}" if d["status"] else "")
                )
    elif args.sub == "merge":
        _ref_merge(args, root, by())
    elif args.sub == "wait":
        _ref_wait(args, root, by())
    elif args.sub == "set":
        t, ref, changed = tickets.ref_set(root, args.id, args.target, args.status, by())
        d = refs.describe(ref, kinds, root)
        n = next(i for i, r in refs.all_refs(root, t) if r is ref or r == ref)
        shown = {"n": n, **history.shown_item(root, t, "refs", ref), "view": d}
        _out(
            args,
            shown,
            f"Shown on the ticket as: {d['label']}" + (f" · {ref['status']}" if ref.get("status") else "")
            if changed
            else "Nothing to change.",
        )
    else:
        t, ref = tickets.ref_remove(root, args.id, args.target, by())
        _out(
            args,
            history.shown_item(root, t, "refs", ref),
            f"Removed link {args.target} from {t.get('key') or t['id']}",
        )


def _wait_start(root: Path, t: dict, args) -> str:
    """How the ticket starts once its wait is over: nothing here starts it by itself (ORCH-5105), or what does
    is not running just now (ORCH-4802)."""
    from orch import startwhen, tend

    if tend.wakes_running(root):
        return ""
    if line := startwhen.start_line(root, t):
        over = startwhen.ready_why(root, t)
        return f". {line}" + ("" if over else " (`orch needs` lists it when that is over)")
    on = str(args.on or "")
    if args.clear or getattr(args, "workspace", None) or not on.startswith(("ticket:", "pr:")):
        return ""
    return (
        ". If no helper starts it when that is over, `orch needs` lists it; start it with: "
        f"orch run start {t.get('key') or t['id']}"
    )


def _wait_said(root: Path, t: dict, args) -> str:
    """ORCH-4656: what `orch wait` left: cleared, or every wait the ticket keeps now."""
    ws = tickets.waits_of(t)
    name = t.get("key") or t["id"]
    if args.clear and not ws:
        return f"{name} wait cleared"
    if q := t.get("kept_question"):  # ORCH-6250
        line = f"{name}: {q} is still open and stays on the person's list; after the answer it waits "
    else:
        line = f"{name} " + ("is waiting " if t.get("status") == "waiting" else "keeps the waits ")
    line += "; ".join(tickets.wait_words(w, root) for w in ws)
    line += " (any one wakes it)" if len(ws) > 1 else ""
    if t.get("replaced_wait"):
        line += f". Note: this replaced the wait {t['replaced_wait']}"
    return line + (f". {t['watch_note']}" if t.get("watch_note") else "")


def _ticket_set(args, root: Path, by) -> None:
    """`orch ticket set <id> <add-on>.<field> <value>`: one add-on field, typed and checked in plain words."""
    addon, _, key = args.field.partition(".")
    m = addons.active_manifests(root).get(addon)
    sec = fields.section(m) if m else None
    if sec is None:
        if addon in addons.discover():
            raise Refused(addons.not_on_message(root, addon))
        raise Refused(
            f"There is no add-on field {args.field}. "
            "Fields look like <add-on>.<field>, e.g. marketing.budget."
        )
    f = next((x for x in sec["fields"] if x["key"] == key), None)
    if f is None:
        names = ", ".join(
            f"{addon}.{x['key']}" for x in sec["fields"] if not x["read_only"] and not x["hidden"]
        )
        raise Refused(f"{sec['section']} has no field {key}. Fields: {names}.")
    who = (m.get("dashboard") or {}).get("label") or addon.capitalize()
    if f["read_only"]:
        shown = tickets.load(root, args.id).get("key") or args.id
        hint = f" Run: orch {addon} act refresh -- {shown}" if "refresh" in m["acts"] else ""
        raise Refused(f"{f['title']} is filled in by the {who} add-on.{hint}")
    schema = addons.active_ext_schema(root, addon) or {}
    value = fields.parse_value(f, args.value, (schema.get("properties") or {}).get(key) or {})
    if value is None:
        t = tickets.ext_unset(root, args.id, f"{addon}.{key}", by(), args.if_revision, schema)
    else:
        t = tickets.ext_set(root, args.id, addon, json.dumps({key: value}), by(), args.if_revision, schema)
    cur = ((t.get("ext") or {}).get(addon) or {}).get(key)
    _out(
        args,
        (t.get("ext") or {}).get(addon, {}),
        f"{t.get('key') or t['id']} {sec['section']} · {f['title']}: {fields.shown(f, cur)}",
    )


# The arguments that really name a ticket: (command, argument). Only these take a key; an `id` of another
# command (a publish file or app, a relay message, a webhook) is passed through untouched.
_TICKET_ARGS = {
    *{(c, "id") for c in ("ticket", "check", "log", "ask", "answer", "ref", "ext", "wait")},
    ("ticket", "parent"),
    ("ticket", "ids"),  # orch ticket order <lane> <id> ...
    ("copy", "ticket"),  # ORCH-5152: `orch copy update TP-1`, as the skill tells a helper to run it
    ("people", "ticket"),  # orch people may-start <ticket>
    ("run", "ticket"),
    ("relay", "ticket"),
    ("diag", "ticket"),
    ("job", "ticket"),
    ("chat", "ticket"),
}


def _resolve_keys(args: argparse.Namespace, root: Path | None) -> None:
    """A ticket key (DM1-12, any case) works wherever a ticket id does: turned into the id here, once."""
    cmd = getattr(args, "cmd", None)
    if root is None:
        return
    js = getattr(args, "json", False)
    for c, name in _TICKET_ARGS:
        val = getattr(args, name, None) if c == cmd else None
        if isinstance(val, str):
            try:
                setattr(args, name, tickets.resolve_cli(root, val, json_output=js))
            except Refused as e:
                if cmd == "ticket" and getattr(args, "sub", None) == "show":
                    raise _peer_copy_refusal(root, val, e) from None  # ORCH-3521: another workspace's key
                raise
        elif isinstance(val, list):  # `orch run status A B ...`: every key in the list, not only a single one
            setattr(
                args,
                name,
                [tickets.resolve_cli(root, v, json_output=js) if isinstance(v, str) else v for v in val],
            )
    on = getattr(args, "on", None)
    if (
        cmd in ("ticket", "wait")
        and isinstance(on, str)
        and on.startswith("ticket:")
        and not getattr(args, "workspace", None)  # ORCH-4062: a key of another workspace stays as written
    ):
        ref = on[len("ticket:") :]
        try:
            args.on = "ticket:" + tickets.resolve_cli(root, ref, json_output=getattr(args, "json", False))
        except Refused as e:
            from orch import watch

            tid, event = getattr(args, "id", None), getattr(args, "event", None)
            if "doesn't exist" in str(e) and isinstance(tid, str):  # never hides another refusal
                raise (watch.their_key_refusal(root, tid, ref, event) or e) from None
            raise


def _start_when_line(root: Path, w: dict, t: dict) -> str:
    from orch import startwhen

    if w.get("workspace"):
        from orch import watch

        return f"Waiting: it starts by itself when {watch.other_words(root, w)} is {startwhen.event_words(w)}"
    try:
        other = tickets.load(root, w["ref"])
        name = other.get("key") or other["id"]
    except Exception:  # noqa: BLE001 - the stored ref then
        name = w["ref"]
    if not startwhen.starts_waits(root):  # ORCH-5105
        return f"Waiting until {name} is {startwhen.event_words(w)}. {startwhen.start_line(root, t)}"
    return f"Waiting: it starts by itself when {name} is {startwhen.event_words(w)}"


def _sub_word(argv: list[str]) -> str:
    """The second word of a command if it is a plain word (`orch ticket list` -> list); never a value."""
    w = argv[1] if len(argv) > 1 else ""
    return w if re.fullmatch(r"[a-z][a-z-]{0,30}", w) else ""


_ASK_SHOWN = {"file": "file", "before": "file", "after": "file", "open": "address"}


def _questions_to_phone(root, tid: str, q: dict) -> bool:
    """Settings > Notifications (ORCH-4150): True when a new question may go to the phones now. While its
    switch is off or in quiet hours it stays off the phone (owner, q4); orch.notify sends it once allowed."""
    from orch import notify

    try:
        if notify.questions_allowed(root):
            return True
    except (Refused, OSError, ValueError):
        return True  # a broken setting never keeps a question from the phone
    if onesend.relay_ready(root):
        notify.hold_question(root, tid, q["id"])  # a failure here is said; the question is still saved
    return False


def _changed_hint(root, t: dict, q: dict, by: str) -> str:
    """ORCH-4722: the person wrote on the ticket and the helper asks without having read it: said now, so an
    outdated question is taken back before it is looked at. Only the helper sees this line."""
    from orch import runs

    if not tickets.agent_actor(by):
        return ""
    with contextlib.suppress(Refused, OSError, ValueError):
        if any(str(i.get("by") or "").startswith("human:") for i in runs.unread_for_finish(root, t["id"])):
            key = t.get("key") or t["id"]
            return (
                f"\nHint: the ticket changed before you asked. Read it now: orch run input {key}. If it "
                f'settles this question: orch ask {key} --take-back {q["id"]} "<why>"'
            )
    return ""


def _asking_ticket(root) -> str | None:
    """ORCH-2509: the ticket of the helper run this question comes from (ORCH_RUN + ORCH_TICKET)."""
    mine = os.environ.get("ORCH_TICKET")
    if not os.environ.get("ORCH_RUN") or not mine:
        return None
    try:
        return tickets.resolve(root, mine)
    except Refused:
        return None


def _after_command(args, root: Path) -> None:
    """Runs after every command inside an agent run: the footer, on stderr only (stdout stays as it was)."""
    if getattr(args, "cmd", None) == "run" or (
        getattr(args, "cmd", None) == "record" and getattr(args, "sub", None) == "hook"
    ):
        return  # the hook entry runs before every tool call and stays silent
    from orch import runs

    try:
        line = runs.footer(root, getattr(args, "by", None), getattr(args, "id", None))
    except Exception:  # a footer must never break the command it follows
        return
    if line:
        print(line, file=sys.stderr)


def _quiet_stdout() -> None:
    """The reader of orch's output left (`orch ticket list | head -1`): point stdout at devnull, so neither a
    later print nor Python's flush at exit prints 'Exception ignored ... BrokenPipeError' (ORCH-3343)."""
    with contextlib.suppress(OSError, ValueError):
        fd = os.open(os.devnull, os.O_WRONLY)
        os.dup2(fd, sys.stdout.fileno())
        os.close(fd)


def _last_flush(unsaid: bool) -> bool:
    """Flush stdout while a reader that left can still be met quietly. True: the output of a command that has
    not said so itself did not fit on a full disk (`orch ... > file`), which is said here (ORCH-5641)."""
    try:
        if sys.stdout is not None:
            sys.stdout.flush()
    except (OSError, ValueError) as e:
        _quiet_stdout()
        if unsaid and (full := disk_full(e)):
            print(f"Refused: {full}", file=sys.stderr)
            return True
    return False


def main(argv: list[str] | None = None, watchdog=None) -> int:
    try:
        code = _main(argv, watchdog)
    except BrokenPipeError:
        _quiet_stdout()
        code = 0  # the command ran; only its output was not wanted past the first lines
    except SystemExit as e:  # --help, --version
        if _last_flush(e.code != 2):
            return 2
        raise
    except BaseException:
        _last_flush(False)
        raise
    return 2 if _last_flush(code != 2) else code  # 2: a refusal, already said


def _main(argv: list[str] | None, watchdog) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if is_record_hook(argv):  # a tool's hook: exit 0 whatever happens (only --strict refuses), no parser
        from orch import cli_record

        return cli_record.hook_main(argv, watchdog)
    from orch import procs

    procs.arm_deadline()  # a probe orch started ends itself after its deadline (ORCH-2927)
    for s_ in (sys.stdout, sys.stderr):
        if hasattr(s_, "reconfigure"):
            s_.reconfigure(encoding="utf-8")
    if argv[:1] == ["protected-check"] and "--hook" in argv:  # a tool's before-tool hook: always exit 0
        from orch import protected

        return protected.hook_main(argv, watchdog)
    if argv[:1] == ["work-check"] and "--hook" in argv:  # a tool's hook: no parser, no error may reach it
        return workcheck.hook_main(argv, watchdog)
    show_all = "--help-all" in argv
    argv = ["--help" if a == "--help-all" else a for a in argv]
    want_json = "--json" in argv
    root, typed = None, argparse.Namespace()
    parser = None  # once built: a refusal keeps the shape of what was typed

    def refuse(e: Refused) -> int:
        words = (getattr(typed, "cmd", None) or (argv[0] if argv else ""), getattr(typed, "sub", None))
        line = (parser, argv) if parser is not None else None
        refusals.count(root, " ".join(str(w) for w in words if w), e, line)
        known = refusals.names(typed)
        said, hint = refusals.fill(str(e), known), refusals.fill(e.hint, known)
        # a confirmation that could not be asked (no terminal) is a question: no "Refused:" in front
        plain = getattr(e, "confirm", False) or str(e).startswith("Refused:")  # many messages carry their own
        print(said if plain else f"Refused: {said}", file=sys.stderr)
        if hint:
            print(f"Next: {hint}", file=sys.stderr)
        if want_json:
            more = {"hint": hint} if hint else {}
            try:
                print(json.dumps({"error": said, **more, **getattr(e, "extra", {})}, ensure_ascii=False))
            except OSError as lost:  # stdout sits on the full disk itself: stderr has said it (ORCH-5641)
                if not disk_full(lost):
                    raise
        return 2

    try:
        root = _find_root()  # an invalid ORCH_ROOT is refused here, before anything is read or written
        diag.bind(root, "cli")  # the debug log: one trace per invocation (joins an inherited TRACEPARENT)
        diag.new_trace(os.environ.get("TRACEPARENT"))
        from orch import holders

        holders.cli_mode(holders.works_ticket(argv))  # ORCH-2510: an outside session working a ticket
        help_requested = "-h" in argv or "--help" in argv or not argv
        lines = addons.help_lines(root) if help_requested else None
        on = (
            frozenset(addons.active(root)) & set(addons.CORE_ADDONS)
            if help_requested and root
            else frozenset()
        )
        parser = build_parser(show_all, lines, on, command=None if help_requested else argv[0])
        if argv and argv[0] not in parser._subparsers._group_actions[0].choices:
            root = _addon_dir_root(argv[1:], root)  # `orch dashboard --dir <ws> status` from anywhere
        if (
            argv
            and not _core_only(argv[0])
            and argv[0] in addons.CORE_ADDONS
            and argv[0] not in addons.active(root)
        ):
            raise Refused(addons.not_on_message(root, argv[0]))  # built-in add-on that is off: no command
        if (
            argv
            and not argv[0].startswith("-")
            and argv[0] not in parser._subparsers._group_actions[0].choices
        ):
            if argv[0] in addons.active(root) or argv[0] in addons.discover():
                code = addons.dispatch(root, argv[0], _one_folder(argv[1:], root))
                if code == 2:  # refused by the add-on's own program, which printed why
                    refusals.count(root, argv[0], None)  # its next word may be the person's
                return code
            outside = {} if addons.in_workspace(root) else addons.outside_manifests()
            if argv[0] in outside:  # a fleet server's shared orch, from /root (ORCH-4477)
                return addons.dispatch(root, argv[0], argv[1:])
            owner = addons.word_owner(argv[0], outside or None)  # `orch server ...` of fleet (ORCH-4479)
            if owner:
                return addons.dispatch(root, owner, argv)
            if argv[0] in addons.SHIPPED_ADDONS:  # a shipped add-on that is off here: say how to turn it on
                raise Refused(addons.not_on_message(root, argv[0]))
            from orch import addonown

            if (  # it left orch and another add-on answers its commands for one release (ORCH-4795)
                argv[0] in addons.REMOVED_ADDONS and root is not None and not addonown.is_own(root, argv[0])
            ):
                from orch import addonmoved

                if addonmoved.successors(argv[0]):
                    return addonmoved.dispatch(root, argv[0], argv[1:])
            if addonown.is_own(root, argv[0]):  # made here, not on (or changed): say how (ORCH-4321)
                raise Refused(addons.not_on_message(root, argv[0]))
        args = parser.parse_args(argv)
        refusals.typed(argv)
        typed = argparse.Namespace(**vars(args))  # as typed, before a key becomes an id
        with diag.span(
            "cli.command", "info", root=root, command=argv[0] if argv else "", sub=_sub_word(argv)
        ):
            _resolve_keys(args, root)  # inside: a ticket that is not found is in the debug log too
            run(args)
        if not want_json:
            line = nextstep.hint(nextstep.leaf_path(parser, args), getattr(args, "_next_data", None), args)
            if line:
                # export: stdout is the handover itself (to paste or redirect), so its hint goes to stderr
                to = sys.stderr if nextstep.leaf_path(parser, args) in nextstep.HINT_TO_STDERR else sys.stdout
                print(f"Next: {line}", file=to)
        _after_command(args, root)
    except Refused as e:
        return refuse(e)
    except BrokenPipeError:  # the reader left (`| head`): not a crash, main ends quietly
        raise
    except Exception as e:  # an unexpected crash: freeze what is there before the traceback ends the program
        if full := disk_full(e):  # any write of any command: a sentence, not a crash (ORCH-5107)
            return refuse(full)
        diag_incident.on_crash(diag._state.get("root"), e, argv)
        raise
    return getattr(args, "_exit", 0)  # 1: a waited-for check is not green (orch ref wait)
