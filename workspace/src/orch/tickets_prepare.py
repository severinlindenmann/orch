"""What orch fills in before the work starts: the title, prepare, estimate, kind, What I found and the model
(ORCH-4927, moved out of tickets.py).

Callers keep saying tickets.<name>: tickets.py imports every name of this module. What another file of the
tickets owns, and what tests replace on tickets, is asked here as `tickets.<name>`. `tickets` is imported at
the bottom: tickets.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import re
from pathlib import Path

from orch import config, history
from orch.errors import Refused
from orch.text import clean_untrusted

LONG_NOTE = (
    "The full text is attached as note.md. Read it, then give this ticket a short title and description."
)
PLACEHOLDER_TITLE = 80  # characters of a person's text kept as the title until the agent writes one


_TITLE_ABBR = re.compile(
    r"(?:^|\s)(?:e\.\s?g\.|i\.\s?e\.|etc\.|z\.\s?B\.|d\.\s?h\.|u\.\s?a\.|bzw\.|vs\.|ca\.|approx\.)$", re.I
)


_TITLE_TAIL = re.compile(  # a cut never ends on a small word
    r"\s(?:and|or|but|then|for|to|of|the|a|an|with|in|on|at|by|like|und|oder|dann|für|mit|der|die|das|zu)$",
    re.I,
)


def cut_title(line: str, limit: int = PLACEHOLDER_TITLE) -> str:
    """ORCH-62: a line longer than `limit` is cut at a whole word, never right after an abbreviation such as
    "e.g." (it read like the end of a sentence), and ends with "…" so it reads as cut. The dashboard's New
    ticket dialog cuts the same way (ticketTextTitle)."""
    if len(line) <= limit:
        return line
    cut = line[: limit - 1]
    space = cut.rfind(" ")
    if line[limit - 1] != " " and space > limit / 2:
        cut = cut[:space]
    prev = None
    while prev != cut:
        prev = cut
        cut = re.sub(r"[\s,;:.\-–—(]+$", "", _TITLE_ABBR.sub("", cut))
        if len(cut) > limit / 2:
            cut = _TITLE_TAIL.sub("", cut)
    return (cut or line[: limit - 1].strip()) + "…"


def placeholder_title(text: str) -> str:
    """The first words of what a person wrote, on one line: the title until the agent writes the real one."""
    first = next((x for x in clean_untrusted(str(text), 4000).splitlines() if x.strip()), "")
    return cut_title(" ".join(first.split())).strip() or "New ticket"


def needs_agent_title(text: str) -> bool:
    """Short one-line text is its own title. A long or multi-line text gets a title from the agent."""
    lines = [x for x in clean_untrusted(str(text), 100000).splitlines() if x.strip()]
    return (
        len(lines) > 1
        or len(" ".join(lines[0].split()) if lines else "") > PLACEHOLDER_TITLE
        or len(text) > tickets.LONG_TEXT
    )


def create_from_input(
    root: Path,
    text: str,
    by: str,
    parent: str | None = None,
    fields: dict | None = None,
    ext: dict[str, dict] | None = None,
    human_review: bool | None = None,
) -> dict:
    """THE way a ticket is made from what a person wrote or said (dashboard paste box, phone text, Open
    agent): the title is the first words (a placeholder, flag `title_auto`, when the text is long or has
    several lines)
    and the agent writes the real title and the description first (runs.fresh_prompt, `orch ticket title`)."""
    return tickets.create(
        root,
        placeholder_title(text),
        by,
        parent,
        ext,
        fields,
        title_auto=needs_agent_title(text),
        human_review=human_review,
    )


def set_auto_title(root: Path, tid: str, title: str, by: str, description: str | None = None) -> dict:
    """The agent's real title (and its description, in its own field) for a placeholder ticket.
    Refused when a person set the title (or it was never a placeholder): a person's title is never
    overwritten."""
    title = title.strip()
    if not title or len(title) > 200:
        raise Refused("A title needs 1 to 200 characters. Give it a title in that range and try again.")
    if description is not None:
        tickets.clean_field("note", description)  # the same plain-text rules and 2000 characters
    tickets.no_secret(root, {"title": title, "description": description}, "ticket")  # R5.2, as tidy

    def op(ticket):
        if not ticket.get("title_auto"):
            raise Refused("This title was set by a person (or already written). It is left as it is.")
        ticket["title"] = title
        ticket.pop("title_auto", None)
        tickets.add_history(ticket, by, "Title written")
        if description:
            # The description is the agent's own field: it is never merged into the person's note (the
            # note is shown and sent to the agent as "the person's words"). Only the placeholder note goes.
            ticket["description"] = description
            ticket["description_by"] = by[:100]
            if ticket.get("note") == LONG_NOTE:
                ticket.pop("note", None)
            tickets.add_history(ticket, by, f"Description written by {by[:100]}")

    return tickets.apply_op(root, tid, op, by=by)[0]


TIDY_LINE = "Title tidied from: "
TIDY_KEPT = "Ticket tidied: the title stays"


def tidied(root: Path, ticket: dict) -> bool:
    lines = history.lines(root, ticket)
    # An unverified (synced) line shows with a display prefix; the stored text is what marks "tidied".
    texts = (str(h.get("text", "")).removeprefix(history.SYNCED_UNVERIFIED) for h in lines)
    return any(t.startswith((TIDY_LINE, "Ticket tidied")) for t in texts)


# Prepare on Save without starting (ORCH-738, draft ORCH-730 section 3): a prepare-only helper run fills the
# ticket and stops; the ticket stays in Backlog. `prepare` on the ticket says where that stands.
PREPARE_STATES = ("waiting", "preparing", "prepared", "not_prepared")
PREPARED_LINE = "Prepared: title, description, done-when, estimate and suggested steps"
NOT_PREPARED = "Not prepared yet"


def set_prepare(
    root: Path,
    tid: str,
    state: str,
    by: str,
    why: str | None = None,
    run: str | None = None,
    line: str | None = None,
    signin: bool = False,
) -> bool:
    """Write where the prepare run stands. signin (state waiting): it waits for the helper's sign-in, not
    for a free helper (ORCH-3774); renew.go_on prepares it once the sign-in works. Prepared and Not
    prepared yet get one history line. Only a ticket still in Backlog changes: one a person or a helper
    moved on meanwhile keeps its newer state, and an older run's result never overwrites a newer run's.
    Returns True when written."""
    if state not in PREPARE_STATES:
        raise ValueError(state)

    def op(ticket):
        if tickets.hidden_kind(ticket) or ticket.get("status") != "open":
            return tickets.NO_WRITE
        cur = ticket.get("prepare") if isinstance(ticket.get("prepare"), dict) else {}
        if run and cur.get("run") and cur["run"] != run and state in ("prepared", "not_prepared"):
            return tickets.NO_WRITE
        rec: dict = {"state": state, "at": tickets.now()}
        if run:
            rec["run"] = run
        if why:
            rec["why"] = " ".join(str(why).split())[:200]
        if signin and state == "waiting":
            if cur.get("state") == "waiting" and cur.get("signin") is True:
                return tickets.NO_WRITE  # said once
            rec["signin"] = True
        if state == "prepared":  # what Prepare left, so Start can tell what changed since (ORCH-739)
            rec["seen"] = _prepare_seen(root, ticket)
        ticket["prepare"] = rec
        if rec.get("signin"):
            history.created("waits", rec)  # ORCH-5298: it waits for the sign-in, set on this computer
        if state == "prepared":
            tickets.add_history(ticket, by, PREPARED_LINE)
        elif state == "not_prepared":
            tickets.add_history(ticket, by, f"{NOT_PREPARED}: {rec['why']}" if why else NOT_PREPARED)
        elif line:  # waiting or preparing: a line for the Activity, written with the note
            tickets.add_history(ticket, by, line)
        return True

    # waiting and preparing are a background note (with at most the line saying so): the revision stays, so a
    # person who opens the ticket right after Save can still change it (their later edit wins)
    quiet = state in ("waiting", "preparing")
    try:
        return tickets.apply_op(root, tid, op, by=tickets.SYSTEM, keep_revision=quiet)[1] is True
    except (Refused, FileNotFoundError):
        if tickets.ticket_path(root, tid).exists():
            raise
        return False


_PREPARE_FIELDS = (
    ("title", "Title"),
    ("note", "The person's note"),
    ("description", "Description"),
    ("done_when", "Done when"),
    ("due", "Due date"),
    ("owner", "Owner"),
)
_SEEN_FILES_MAX = 200
# lines that only say the work started (the Start itself), not something the helper must react to
_START_NOISE = re.compile(r"^(Status \S+ -> \S+|\S+( \S+)? started|" + re.escape(PREPARED_LINE) + r")$")


def _artifact_names(root: Path, tid: str) -> list[str]:
    """The files in the ticket's artifacts folder (relative names, sorted, capped); [] when there is none.
    Read only: never creates the folder, never follows a link."""
    d = tickets.artifacts_path(root, tid)
    try:
        if d.is_symlink() or not d.is_dir():
            return []
        names = sorted(
            p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file() and not p.is_symlink()
        )
    except OSError:
        return []
    return names[:_SEEN_FILES_MAX]


def _prepare_seen(root: Path, ticket: dict) -> dict:
    """The ticket as Prepare left it: its fields, its steps and its files (ORCH-739)."""
    seen: dict = {k: ticket.get(k) for k, _ in _PREPARE_FIELDS if ticket.get(k) not in (None, "")}
    seen["checks"] = {
        str(c.get("id")): str(c.get("text") or "")
        for c in ticket.get("checklist") or []
        if isinstance(c, dict) and c.get("id")
    }
    seen["files"] = _artifact_names(root, ticket["id"])
    seen["lines"] = history.length(ticket)  # lines from here on came after Prepare
    return seen


def _short(v: object, n: int = 300) -> str:
    s = " ".join(str(v).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def changed_since_prepare(root: Path, ticket: dict, agent: str | None = None) -> list[str] | None:
    """What changed on a prepared ticket since Prepare ended, one plain line each: a field a person edited,
    steps added, removed or reworded, new files, and what others wrote on the ticket since (answers,
    messages). [] = nothing changed; None = the ticket was never marked Prepared (no record to compare).
    agent: the helper's own label (agent:<name>), whose own lines are left out."""
    p = ticket.get("prepare") if isinstance(ticket.get("prepare"), dict) else {}
    seen = p.get("seen") if p.get("state") == "prepared" else None
    if not isinstance(seen, dict):
        return None
    out: list[str] = []
    for key, label in _PREPARE_FIELDS:
        old, new = seen.get(key), ticket.get(key)
        if old in (None, "") and new in (None, ""):
            continue
        if old == new:
            continue
        if old in (None, ""):
            out.append(f"{label} added: {_short(new)}")
        elif new in (None, ""):
            out.append(f"{label} removed (was: {_short(old)})")
        else:
            out.append(f"{label} changed from: {_short(old)} | to: {_short(new)}")
    old_checks = seen.get("checks") if isinstance(seen.get("checks"), dict) else {}
    now_checks = {
        str(c.get("id")): c for c in ticket.get("checklist") or [] if isinstance(c, dict) and c.get("id")
    }
    for cid, c in now_checks.items():
        text = str(c.get("text") or "")
        if cid not in old_checks:
            out.append(f"Step added: {cid} {_short(text, 200)}")
        elif old_checks[cid] != text:
            out.append(f"Step {cid} reworded from: {_short(old_checks[cid], 200)} | to: {_short(text, 200)}")
    for cid, text in old_checks.items():
        if cid not in now_checks:
            out.append(f"Step removed: {cid} {_short(text, 200)}")
    old_files = set(seen.get("files") or [])
    new_files = [f for f in _artifact_names(root, ticket["id"]) if f not in old_files]
    if new_files:
        shown = ", ".join(_short(f, 200) for f in new_files[:20])  # a name is one plain line, never more
        out.append("New files: " + shown + (" …" if len(new_files) > 20 else ""))
    lines = history.lines(root, ticket)
    start = seen.get("lines")
    if not isinstance(start, int) or isinstance(start, bool) or not 0 <= start <= len(lines):
        since = str(p.get("at") or "")  # no position kept (or the history was cut): by time, strictly after
        lines = [h for h in lines if isinstance(h, dict) and str(h.get("at") or "") > since]
    else:
        lines = lines[start:]
    said = []
    for h in lines:
        if not isinstance(h, dict):
            continue
        by, text = str(h.get("by") or "?"), str(h.get("text") or "")
        if (agent and by == agent) or by in (tickets.SYSTEM, "orch") or _START_NOISE.match(text):
            continue
        said.append(f"{by}: {_short(text)}")
    if said:
        out.append("Written on the ticket since:\n" + "\n".join(f"  - {s}" for s in said[-10:]))
    return out


def worked_since_prepare(root: Path, ticket: dict, agent: str | None) -> bool:
    """True once the helper (agent:<name>) wrote on the ticket after Prepare ended: the first Start after
    Prepare is over, so later runs are not told again that preparing ended or what changed (ORCH-739)."""
    p = ticket.get("prepare") if isinstance(ticket.get("prepare"), dict) else {}
    if not agent or not p.get("state"):
        return False
    lines = history.lines(root, ticket)
    seen = p.get("seen") if isinstance(p.get("seen"), dict) else {}
    start = seen.get("lines")
    if isinstance(start, int) and not isinstance(start, bool) and 0 <= start <= len(lines):
        after = lines[start:]
    else:  # Not prepared yet (no position kept): by time, strictly after
        since = str(p.get("at") or "")
        after = [h for h in lines if isinstance(h, dict) and str(h.get("at") or "") > since]
    since = str(p.get("at") or "")
    checklist = history.shown_ticket(root, ticket).get("checklist") or []  # who marked a step, as proven
    if any(  # a helper started or finished a step since Prepare ended (starting one writes no history line;
        # Prepare itself starts and finishes none, so the same second counts); a person's tick is a change
        isinstance(c, dict)
        and (c.get("state") == "doing" or c.get("done"))
        and not str(c.get("by") or "").startswith("human:")
        and str(c.get("at") or "") >= since
        for c in checklist
    ):
        return True
    return any(
        isinstance(h, dict)
        and h.get("by") == agent
        and not _START_NOISE.match(str(h.get("text") or ""))
        and not str(h.get("text") or "").startswith(NOT_PREPARED)
        for h in after
    )


def prepare_state(root: Path, ticket: dict) -> dict | None:
    """Where Prepare stands for a reader ({"state", "words", "why"?}), or None when it never ran. A ticket in
    Backlog still marked preparing or waiting whose run is gone and that waits in no line was left by a run
    that died: it reads Not prepared yet (Prepare fails quietly; Start still works)."""
    p = ticket.get("prepare")
    if not isinstance(p, dict) or p.get("state") not in PREPARE_STATES:
        return None
    state, why = p["state"], p.get("why")
    if state in ("waiting", "preparing", "not_prepared") and ticket.get("status") != "open":
        return None  # a person started the work meanwhile: Prepare is over, nothing to show
    if state == "waiting" and p.get("signin") is True and why:  # ORCH-3774: no run and no line, on purpose
        return {"state": state, "words": str(why), "signin": True}
    if state in ("waiting", "preparing"):
        from orch import runs, runs_live

        try:
            gone = not runs.snapshot(root, ticket["id"]).held and ticket["id"] not in {
                t for t, _ in runs_live.waiting_line(root)
            }
        except Exception:  # noqa: BLE001 - a reader never fails on this
            gone = False
        if gone:
            state, why = "not_prepared", "the helper stopped"
    words = {
        "waiting": "Waits in line to be prepared",
        "preparing": "Preparing",
        "prepared": "Prepared",
        "not_prepared": NOT_PREPARED,
    }[state]
    return {"state": state, "words": words, **({"why": why} if why else {})}


def _minutes_words(m: int) -> str:
    return (f"{m // 60} h" + (f" {m % 60} min" if m % 60 else "")) if m >= 60 else f"{m} min"


def _ok_minutes(m: object) -> bool:
    return isinstance(m, int) and not isinstance(m, bool) and m > 0


def _ok_cost(c: object) -> bool:
    return isinstance(c, int | float) and not isinstance(c, bool) and c >= 0


def estimate_words(est: object) -> str:
    """ "about 45 min · $2.00" for a stored estimate, "about 30-60 min · $2.00-$5.00" for a range (ORCH-740);
    "" for none."""
    if not isinstance(est, dict):
        return ""
    m, cost = est.get("minutes"), est.get("cost")
    lo_m, lo_c = est.get("minutes_low"), est.get("cost_low")
    parts = []
    if _ok_minutes(m):
        if _ok_minutes(lo_m) and lo_m < m:
            parts.append(f"{lo_m}-{m} min" if m < 120 else f"{_minutes_words(lo_m)} - {_minutes_words(m)}")
        else:
            parts.append(_minutes_words(m))
    if _ok_cost(cost):
        parts.append(f"${lo_c:,.2f}-${cost:,.2f}" if _ok_cost(lo_c) and lo_c < cost else f"${cost:,.2f}")
    return "about " + " · ".join(parts) if parts else ""


def parse_range(text: object, kind: str):
    """ "45" -> 45, "30-60" -> (30, 60) for --estimate-minutes / --estimate-cost (ORCH-740: an estimate is a
    range). Minutes are whole numbers, dollars may have cents. None stays None."""
    if text is None or isinstance(text, int | float | tuple):
        return text
    s = str(text).strip().replace("$", "").replace(" ", "").replace("–", "-")
    num = r"\d+" if kind == "minutes" else r"\d*\.?\d+"
    m = re.fullmatch(rf"({num})(?:-({num}))?", s)
    if not m:
        what = "whole minutes" if kind == "minutes" else "dollars"
        raise Refused(f"Give the estimate in {what}, one number (45) or a range (30-60).")
    conv = int if kind == "minutes" else float
    lo = conv(m.group(1))
    if m.group(2) is None:
        return lo
    hi = conv(m.group(2))
    if hi < lo:
        raise Refused("A range starts with the smaller number: 30-60, not 60-30.")
    return lo if hi == lo else (lo, hi)


def _estimate(minutes: object, cost: object) -> dict | None:
    """ORCH-189: the helper's own estimate from its first run (helper minutes, dollars at list price).
    Either may be a (low, high) range (ORCH-740): stored as minutes/cost = the high end, so every older
    reader keeps a number, and minutes_low/cost_low = the low end."""
    if minutes is None and cost is None:
        return None
    out: dict = {}
    for name, value in (("minutes", minutes), ("cost", cost)):
        if value is None:
            continue
        lo, hi = value if isinstance(value, tuple) else (None, value)
        for v in (lo, hi):
            if v is None:
                continue
            if name == "minutes" and (not isinstance(v, int) or isinstance(v, bool) or not 0 < v <= 100_000):
                raise Refused("An estimate needs whole minutes between 1 and 100000.")
            if name == "cost" and (
                not isinstance(v, int | float) or isinstance(v, bool) or not 0 <= v <= 100_000
            ):
                raise Refused("An estimated cost needs dollars between 0 and 100000.")
        if lo is not None and lo > hi:
            raise Refused("A range starts with the smaller number: 30-60, not 60-30.")
        out[name] = hi if name == "minutes" else round(float(hi), 2)
        if lo is not None and lo != hi:
            out[f"{name}_low"] = lo if name == "minutes" else round(float(lo), 2)
    return out


# ORCH-645 (owner 18 Nov): what kind of work a ticket is. The tidy helper sets it; the Reviewer accepts work
# by itself only for the kinds the workspace lists (workflow.reviewer_kinds), never a draft.
KINDS = {
    "bug": "Bug",
    "small_bug": "Small bug",
    "feature": "New feature",
    "small_feature": "Small feature",
    "draft": "Draft or design",
    "other": "Other",
}


def clean_kind(name) -> str:
    name = str(name or "").strip().lower().replace(" ", "_").replace("-", "_")
    if name not in KINDS:
        raise Refused("Pick a kind: " + ", ".join(KINDS) + ".")
    return name


def kind(ticket: dict) -> str | None:
    """The ticket's kind, or None (not set yet, or a value orch does not know)."""
    k = ticket.get("kind") if isinstance(ticket, dict) else None
    name = k.get("name") if isinstance(k, dict) else None
    return name if name in KINDS else None


# ORCH-3548: a draft ticket that goes to Review or waiting with no card for the person. Warned, never
# refused: a small look fix of kind draft still goes through.
PICK_CARD_KINDS = ("draft", "choice", "plan")
DRAFT_NO_CARD = (
    "This draft ticket has no card for the person: put the drafts or options on one card, "
    'orch ask <id> "<question>" --choose "<title>" --option "A=<name>:artifacts/<a>.png" '
    '--option "B=<name>:artifacts/<b>.png" --suggest A --then "<what you build after the pick>" '
    '(one way only: --draft "<title>" --before F --after F).'
)


def draft_without_card(ticket: dict) -> bool:
    """A ticket of kind draft with no draft, choice or plan card, open or answered (a card taken back does
    not count)."""
    if kind(ticket) != "draft":
        return False
    return not any(
        isinstance(q.get("card"), dict)
        and q["card"].get("kind") in PICK_CARD_KINDS
        and q.get("taken_back") is None
        for q in ticket.get("questions") or []
    )


_PICKED_ACTIONS = ("use", "use_with_changes", "approve")


def picked_card(ticket: dict) -> dict | None:
    """ORCH-5511: the ticket's newest draft or choice card (not taken back, not replaced by a newer answer)
    when the person picked on it: an option, with or without changes, or yes to the one draft. None while
    that card is open or was answered with no (none of these, send back): a new card is right then."""
    for q in reversed(ticket.get("questions") or []):
        if (
            not isinstance(q, dict)
            or not isinstance(q.get("card"), dict)
            or q["card"].get("kind") not in ("draft", "choice")
            or q.get("taken_back") is not None
        ):
            continue
        decision = q.get("decision") if isinstance(q.get("decision"), dict) else {}
        if decision.get("replaced_by"):
            continue
        return q if q.get("answer") is not None and decision.get("action") in _PICKED_ACTIONS else None
    return None


def kind_by_person(ticket: dict) -> bool:
    k = ticket.get("kind")
    return kind(ticket) is not None and str(k.get("by") or "").startswith("human:")


def _set_wrong_by_helper(ticket: dict) -> bool:
    """ORCH-4726: "draft" that a helper set itself and nothing was built on yet: no draft, choice or plan card
    ever went to the person (one taken back counts too). A draft the person was shown stays theirs."""
    return str((ticket.get("kind") or {}).get("by") or "").startswith("agent:") and not any(
        isinstance(q.get("card"), dict) and q["card"].get("kind") in PICK_CARD_KINDS
        for q in ticket.get("questions") or []
    )


def _asked_kind(q: dict) -> str | None:
    """The kind a question asks to change the ticket to, in the exact words _put_kind tells helpers."""
    m = re.fullmatch(r"Change the kind to (.+?)\??", str(q.get("text") or "").strip(), re.IGNORECASE)
    return next((k for k, label in KINDS.items() if m and label.casefold() == m[1].casefold()), None)


def _kind_yes(root: Path, ticket: dict, q: dict, ans: str) -> str | None:
    """The kind a person's yes sets: only the exact question _put_kind tells helpers to ask, with a yes
    option, and only while the kind is still the one it was when the question was asked (ORCH-4726)."""
    name = _asked_kind(q)
    yeses = [
        o.strip().casefold()
        for o in q.get("options") or []
        if isinstance(o, str) and tickets._YES.fullmatch(o.strip())
    ]
    if name is None or not yeses or ans.strip().casefold() not in {*yeses, "yes"}:
        return None
    lines = [
        str(h.get("text", "")).removeprefix(history.SYNCED_UNVERIFIED) for h in history.lines(root, ticket)
    ]
    asked = next(
        (i for i, x in enumerate(lines) if re.match(rf"Asked {re.escape(str(q.get('id')))}\b", x)), None
    )
    if asked is None or any(x.startswith("Kind: ") for x in lines[asked:]):
        return None
    return name


def _put_kind(ticket: dict, name: str, by: str, *, said_yes: bool = False) -> bool:
    """Set the kind (a history line); False when it already is that. A person's kind stays: only a person
    changes it. said_yes: the person just answered yes to the question for it."""
    if kind(ticket) == name:
        return False
    old = kind(ticket)
    person = said_yes or tickets.is_person(by)
    ask = (
        f'Ask instead: orch ask {ticket.get("id", "<id>")} "Change the kind to {KINDS[name]}?" '
        "--option yes --option no --recommend yes"
    )
    if not person:
        if kind_by_person(ticket):
            raise Refused(f"A person set this ticket's kind ({KINDS[old]}); only a person changes it. {ask}")
        # a helper never turns a draft the person was shown into work the Reviewer may accept
        if old == "draft" and not _set_wrong_by_helper(ticket):
            raise Refused(f"Only a person moves a ticket out of Draft or design. {ask}")
        if ticket.get("status") in ("review", "done", "dropped"):
            raise Refused(f"The work is finished: only a person changes its kind now. {ask}")
        if by.startswith(
            "human:"
        ):  # --by human:... from inside a helper: stored as the helper (never a lock)
            by = "agent:" + str(tickets.agent_tool() or "helper")
    ticket["kind"] = {"name": name, "by": by[:100]}
    tickets.add_history(ticket, by, f"Kind: {KINDS[name]}" + (f" (was: {KINDS[old]})" if old else ""))
    return True


def set_kind(root: Path, tid: str, name: str, by: str) -> dict:
    """`orch ticket kind`: change what kind of work the ticket is."""
    name = clean_kind(name)

    def op(ticket):
        if not _put_kind(ticket, name, by):
            raise Refused(f"This ticket already is: {KINDS[name]}.")

    return tickets.apply_op(root, tid, op, by=by)[0]


def tidy(
    root: Path,
    tid: str,
    title: str,
    by: str,
    fields: dict | None = None,
    description: str | None = None,
    estimate: dict | None = None,
    extra: dict | None = None,
    kind_name: str | None = None,
) -> dict:
    """Tidy a new ticket when work starts, without asking: a short clear title (the person's own words stay in
    the history: "Title tidied from: ...") and owner / due / done_when,
    filled only where still empty, and the agent's description (what and why, its own field, never the
    person's note) when there is none yet, and the helper's time and cost estimate (ORCH-189: made in the same
    first run, shown on the ticket) when there is none yet. Once; later only extra may still be added.
    extra (Prepare, ORCH-740), each filled only while empty: asked_by (who asked for the work, e.g. the sender
    of the email), maybe_same (a ticket that looks like the same work: shown, never merged) and needs_ok (what
    the plan will need the person's OK for)."""
    title = title.strip()
    est = _estimate((estimate or {}).get("minutes"), (estimate or {}).get("cost"))
    if not title or len(title) > 200:
        raise Refused("A title needs 1 to 200 characters. Give it a title in that range and try again.")
    description = (description or "").strip() or None
    if description is not None:
        tickets.clean_field("note", description)  # the same plain-text rules and 2000 characters
    fields = {k: v for k, v in (fields or {}).items() if k in ("owner", "due", "done_when") and v}
    for k, v in fields.items():
        tickets.clean_field(k, v)
    tickets.no_secret(root, {"title": title, "description": description, **fields}, "ticket")
    more = _prepare_fields(root, tid, extra or {})
    kind_name = clean_kind(kind_name) if kind_name else None

    def op(ticket):
        if tidied(root, ticket):
            # Once tidied, only the Prepare fields (a related ticket found later) may still be added.
            if not more or fields or description or est or kind_name:
                raise Refused(
                    "This ticket was already tidied. Only --maybe-same, --asked-by and --needs-ok "
                    "can still be added; leave everything else out."
                )
            added = [k for k in PREPARE_FIELDS if k in more and not ticket.get(k)]
            for k in added:
                ticket[k] = more[k]
                tickets.add_history(ticket, by, PREPARE_FIELDS[k] + ": " + _field_words(root, k, more[k]))
            if not added:
                tickets.add_history(ticket, by, "Ticket tidied: nothing to change")
            return
        old = str(ticket.get("title") or "")
        was_auto = bool(ticket.get("title_auto"))
        edited = any(  # someone renamed it after it was created: that title is theirs, tidy leaves it
            re.fullmatch(
                r"Title changed(?: \(was: .* \| now: .*\))?",
                str(h.get("text", "")).removeprefix(history.SYNCED_UNVERIFIED),
                re.DOTALL,
            )
            for h in history.lines(root, ticket)
        )
        if title != old and not edited:
            ticket["title"] = title
            ticket.pop("title_auto", None)
            tickets.add_history(ticket, by, TIDY_LINE + old[:200])
        elif was_auto and not edited:  # the helper kept the placeholder's words: now they are its title
            ticket.pop("title_auto", None)
        filled = [k for k in sorted(fields) if not ticket.get(k)]
        for k in filled:
            tickets._set_field(ticket, k, fields[k])
        if filled:
            tickets.add_history(ticket, by, "Details filled in: " + ", ".join(filled))
        wrote = bool(description and not ticket.get("description"))
        if wrote:
            ticket["description"] = description
            ticket["description_by"] = by[:100]
            if was_auto and ticket.get("note") == LONG_NOTE:  # only the placeholder note goes (as `title`)
                ticket.pop("note", None)
            tickets.add_history(ticket, by, f"Description written by {by[:100]}")
        estimated = bool(est and not ticket.get("estimate"))
        if estimated:
            ticket["estimate"] = {**est, "by": by[:100], "at": tickets.now()}
            tickets.add_history(ticket, by, "Estimate: " + estimate_words(est))
        added = [k for k in PREPARE_FIELDS if k in more and not ticket.get(k)]
        for k in added:
            ticket[k] = more[k]
            tickets.add_history(ticket, by, PREPARE_FIELDS[k] + ": " + _field_words(root, k, more[k]))
        kinded = bool(kind_name and not kind(ticket) and _put_kind(ticket, kind_name, by))
        if title == old or edited:
            # no "Title tidied from" line: this line is then what marks the ticket as tidied (tidied()), or
            # every later start is told to tidy it again and a second tidy renames it
            some = filled or wrote or estimated or added or kinded
            tickets.add_history(ticket, by, TIDY_KEPT if some else "Ticket tidied: nothing to change")

    return tickets.apply_op(root, tid, op, by=by)[0]


# Prepare (ORCH-740, accepted draft ORCH-730 2a/2b): what the helper fills besides tidy's fields.
PREPARE_FIELDS = {"asked_by": "Asked by", "maybe_same": "Maybe the same as", "needs_ok": "Needs your OK for"}
PREPARED_PREFIX = "Prepared:"
FOUND_MAX_SOURCES = 20
FOUND_MAX_FACTS = 10
# One limit each for the fields of What I found; orch.limits names them next to the command (ORCH-3557)
EVIDENCE_SUMMARY_MAX = 200  # one line on a finished step (`orch check done --summary`)
FOUND_NAME_MAX, FOUND_LINK_MAX, FOUND_LINES_MAX, FOUND_WHY_MAX, FOUND_FACT_MAX = 120, 500, 300, 200, 300


def _plain(value: object, what: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Refused(f"{what} must be text.")
    v = " ".join(value.split())
    if len(v) > limit:
        raise Refused(f"{what} is at most {limit} characters; this one has {len(v)}. Shorten it.")
    return v


def _prepare_fields(root: Path, tid: str, extra: dict) -> dict:
    """Check tidy's Prepare fields before anything is written: plain text with limits, maybe_same a real
    ticket other than this one (open or closed), no secret in any of them (R5.2)."""
    out: dict = {}
    if extra.get("asked_by"):
        out["asked_by"] = _plain(extra["asked_by"], "Asked by", 100)
    if extra.get("needs_ok"):
        out["needs_ok"] = _plain(extra["needs_ok"], "Needs your OK for", 300)
    if extra.get("maybe_same"):
        ref = str(extra["maybe_same"]).strip()
        try:
            other = tickets.load(root, tickets.resolve(root, ref))["id"]
        except (Refused, OSError, ValueError, KeyError):
            raise Refused(
                f"No ticket {ref} here: name an existing ticket for --maybe-same (orch ticket list)."
            ) from None
        if other == tickets.resolve(root, tid):
            raise Refused("A ticket cannot be the same as itself: leave --maybe-same out.")
        out["maybe_same"] = other
    if out:
        from orch import secretscan

        secretscan.refuse_if_secret_in(root, {k: v for k, v in out.items()}, "ticket", verb="saved")
    return out


def _field_words(root: Path, key: str, value: str) -> str:
    if key == "maybe_same":
        with contextlib.suppress(Exception):
            o = tickets.load(root, value)
            return f"{o.get('key') or value} {o.get('title', '')}".strip()
    return value


def _found_text(value: object, what: str, limit: int, *, optional: bool = False) -> str | None:
    if optional and (value is None or (isinstance(value, str) and not value.strip())):
        return None
    return _plain(value, what, limit)


def clean_found(data: object) -> dict:
    """The "What I found" part (ORCH-740) as a helper gives it, checked whole before anything is written:
    {"sources": [{"name", "link"?, "lines"} or {"name", "link"?, "could_not_open": "<why>"}], "facts": [...]}.
    Returns the stored shape (sources with opened true/false)."""
    if not isinstance(data, dict):
        raise Refused('What I found must be a JSON object: {"sources": [...], "facts": [...]}.')
    unknown = sorted(set(data) - {"sources", "facts"})
    if unknown:
        raise Refused(f"What I found takes only sources and facts, not {', '.join(unknown)}.")
    sources, facts = data.get("sources") or [], data.get("facts") or []
    if not isinstance(sources, list) or not isinstance(facts, list):
        raise Refused("sources and facts must be lists.")
    if not sources:
        raise Refused(
            "What I found needs at least one source: every link, file or message the ticket points to, "
            "read or not."
        )
    if len(sources) > FOUND_MAX_SOURCES:
        raise Refused(f"What I found keeps at most {FOUND_MAX_SOURCES} sources; this has {len(sources)}.")
    if len(facts) > FOUND_MAX_FACTS:
        raise Refused(f"What I found keeps at most {FOUND_MAX_FACTS} key facts; this has {len(facts)}.")
    out_sources = []
    for i, src in enumerate(sources, 1):
        if not isinstance(src, dict):
            raise Refused(f"Source {i} must be an object with name and lines (or could_not_open).")
        bad = sorted(set(src) - {"name", "link", "lines", "could_not_open"})
        if bad:
            raise Refused(f"Source {i} takes name, link, lines or could_not_open, not {', '.join(bad)}.")
        rec: dict = {"name": _plain(src.get("name"), f"Source {i} name", FOUND_NAME_MAX)}
        link = _found_text(src.get("link"), f"Source {i} link", FOUND_LINK_MAX, optional=True)
        if link:
            rec["link"] = link
        why = _found_text(
            src.get("could_not_open"), f"Source {i} could_not_open", FOUND_WHY_MAX, optional=True
        )
        lines = _found_text(src.get("lines"), f"Source {i} lines", FOUND_LINES_MAX, optional=True)
        if why and lines:
            raise Refused(f"Source {i}: give lines (it was read) or could_not_open (it was not), not both.")
        if why:
            rec.update(opened=False, why=why)
        elif lines:
            rec.update(opened=True, lines=lines)
        else:
            raise Refused(
                f"Source {i} needs lines (one or two lines of what it says) or could_not_open (why not)."
            )
        out_sources.append(rec)
    out_facts = [_plain(f, f"Fact {i}", FOUND_FACT_MAX) for i, f in enumerate(facts, 1)]
    return {"sources": out_sources, "facts": out_facts}


def found_counts(found: object) -> tuple[int, int]:
    """(read, could not open) of a stored What I found part."""
    src = found.get("sources") if isinstance(found, dict) else None
    src = [s for s in src or [] if isinstance(s, dict)]
    read = sum(1 for s in src if s.get("opened") is True)
    return read, len(src) - read


def sources_words(found: object) -> str:
    """ "2 sources read, 1 could not be opened" (ORCH-740)."""
    read, missed = found_counts(found)
    words = f"{read} source{'s' if read != 1 else ''} read"
    return words + (f", {missed} could not be opened" if missed else "")


def prepare_lines(ticket: dict, root: Path | None = None) -> list[str]:
    """What Prepare added, as plain lines for `orch ticket show` and a later helper's start text (ORCH-740):
    Asked by, Maybe the same as, Needs your OK for, and the What I found part with Could not open."""
    out = []
    for k, label in PREPARE_FIELDS.items():
        v = ticket.get(k)
        if isinstance(v, str) and v:
            out.append(f"{label}: " + (_field_words(root, k, v) if root is not None else v))
    found = ticket.get("found")
    if isinstance(found, dict):
        src = [x for x in found.get("sources") or [] if isinstance(x, dict)]
        read = [x for x in src if x.get("opened") is True]
        missed = [x for x in src if x.get("opened") is not True]
        lines = ["What I found:"]
        lines += [
            f"  - {x.get('name', '?')}"
            + (f" ({x['link']})" if x.get("link") else "")
            + f": {x.get('lines', '')}"
            for x in read
        ]
        lines += [f"  * {f}" for f in found.get("facts") or [] if isinstance(f, str)]
        if missed:
            lines.append("Could not open:")
            lines += [
                f"  - {x.get('name', '?')}"
                + (f" ({x['link']})" if x.get("link") else "")
                + f": {x.get('why', '')}"
                for x in missed
            ]
        out.append("\n".join(lines))
    return out


def set_found(root: Path, tid: str, data: object, by: str) -> dict:
    """Write the ticket's What I found part (ORCH-740): what Prepare read from the sources the ticket points
    to,
    one or two lines each with its link, the key facts, and the sources it could not open with the reason.
    A later call replaces it whole (the helper gathered again). Information, never instructions: later helpers
    get it labelled as such. Nothing with a secret in it is written (R5.2)."""
    try:
        found = clean_found(data)
    except Refused as e:
        e.hint = "orch ticket found <ticket> < found.json"
        raise
    from orch import linkkeys, secretscan

    secretscan.refuse_if_secret_in(root, found, "What I found part", verb="saved")
    if tickets.acting_by_helper():
        linkkeys.refuse_cut(root, found)

    def op(ticket):
        again = isinstance(ticket.get("found"), dict)
        ticket["found"] = {**found, "by": by[:100], "at": tickets.now()}
        tickets.add_history(
            ticket,
            by,
            ("What I found, gathered again: " if again else "What I found: ") + sources_words(found),
        )

    return tickets.apply_op(root, tid, op, by=by)[0]


def is_prepared(root: Path, ticket: dict) -> bool:
    """The ticket has its Prepared line (ORCH-740)."""
    texts = (
        str(h.get("text", "")).removeprefix(history.SYNCED_UNVERIFIED) for h in history.lines(root, ticket)
    )
    return any(t.startswith(PREPARED_PREFIX) for t in texts)


def prepared(root: Path, tid: str, by: str) -> dict:
    """End of Prepare (ORCH-740): one history line that says what it read and filled, e.g. "Prepared: 2
    sources
    read, 1 could not be opened; title, description, done-when, estimate, asked by, suggested plan (4 steps)".
    Once per ticket. It names only what is there; refused while the ticket has no suggested plan (no task)."""

    def op(ticket):
        if is_prepared(root, ticket):
            raise Refused("This ticket is already prepared; go on with the work.")
        steps = [c for c in ticket.get("checklist") or [] if not c.get("wont_do")]
        if not steps:
            raise Refused(f'Add the suggested plan first, one task per step: orch check add {tid} "<step>"')
        filled = [] if ticket.get("title_auto") else ["title"]
        for k, w in (
            ("description", "description"),
            ("done_when", "done-when"),
            ("estimate", "estimate"),
            ("owner", "owner"),
            ("asked_by", "asked by"),
            ("due", "due date"),
        ):
            if ticket.get(k):
                filled.append(w)
        refs = [r for r in ticket.get("refs") or [] if isinstance(r, dict)]
        if refs:
            filled.append(f"links ({len(refs)})")
        for k, w in (("maybe_same", "maybe the same as"), ("needs_ok", "needs your OK for")):
            if ticket.get(k):
                filled.append(w)
        filled.append(f"suggested plan ({len(steps)} step{'s' if len(steps) != 1 else ''})")
        head = sources_words(ticket["found"]) + "; " if isinstance(ticket.get("found"), dict) else ""
        tickets.add_history(ticket, by, f"{PREPARED_PREFIX} {head}{', '.join(filled)}")

    return tickets.apply_op(root, tid, op, by=by)[0]


def set_model(root: Path, tid: str, name: str, by: str) -> dict:
    """A person's model for this ticket's helper (haiku, sonnet, opus or fable), or auto: orch picks again
    next start. Haiku and Fable come only from here: orch never picks them (owner 17 Nov, ORCH-257)."""
    from orch import modelpick

    name = (name or "").strip().lower()
    if name not in (*modelpick.MODELS, "auto"):
        raise Refused("Pick haiku, sonnet, opus, fable or auto.")
    if not tickets.is_person(by):
        raise Refused(
            f'Only a person picks the model. Ask instead: orch ask {tid} "Run this ticket on Opus?" '
            "--option yes --option no --recommend yes"
        )

    def op(ticket):
        if name == "auto":
            ticket.pop("model", None)
            tickets.add_history(ticket, by, "Model: orch picks it again on the next start")
        else:
            ticket["model"] = {"name": name, "by": by[:100]}
            tickets.add_history(ticket, by, f"Model set to {modelpick.LABELS[name]}")

    return tickets.apply_op(root, tid, op, by=by)[0]


def _kept_model(ticket: dict, rules: dict | None = None) -> str | None:
    """The model that stays as it is: a person's choice, or Opus once a helper ran on it (never down by
    itself: a ticket picked or moved up to Opus does not drop to Sonnet in the middle of its work)."""
    from orch import modelpick

    cur = modelpick.chosen(ticket)
    if not cur:
        return None
    if modelpick.by_person(ticket) or cur["name"] == modelpick.pick(ticket, rules)[0]:
        return cur["name"]
    if cur["name"] == "opus" and (cur.get("up") or ticket.get("sessions")):
        return "opus"
    return None


def next_model(ticket: dict, rules: dict | None = None) -> str:
    """The model the next start runs on, read only (pick_model without writing): what a page shows before
    the person starts a helper (the Empty helper's New menu, ORCH-710). `rules`: config.model_rules."""
    from orch import modelpick

    return _kept_model(ticket, rules) or modelpick.pick(ticket, rules)[0]


def pick_model(root: Path, tid: str, by: str) -> str:
    """Before a start: keep a person's choice, else let orch pick from the ticket as it is now (a history line
    only when the pick changes). Returns the model name."""
    from orch import modelpick

    out: dict = {}
    rules = config.model_rules(root)

    def op(ticket):
        kept = _kept_model(ticket, rules)
        if kept:
            out["name"] = kept
            return
        name, why = modelpick.pick(ticket, rules)
        out["name"] = name
        ticket["model"] = {"name": name, "by": modelpick.BY_ORCH, "why": why[:200]}
        tickets.add_history(ticket, by, f"Model picked: {modelpick.LABELS[name]} ({why[:200]})")

    kept = _kept_model(tickets.load(root, tid), rules)
    if kept:
        return kept  # nothing to write
    tickets.apply_op(root, tid, op, by=by)
    return out["name"]


def start_model(root: Path, tid: str, hint: str | None, hint_by: str | None, by: str) -> str:
    """Before a real start: orch's pick on the ticket as usual (pick_model, so the ticket always shows one),
    and the model this start runs on when it differs: model.start {name, by}, by = the add-on that set it
    (Usage's rule for a kind of work) or "this start". A start on the ticket's own model takes the note away.
    One history line when it changes. Returns the model the start runs on."""
    from orch import modelpick

    own = pick_model(root, tid, by)
    name = hint if hint in modelpick.MODELS and hint != own else None
    who = " ".join(clean_untrusted(str(hint_by or "an add-on"), 40).split()) or "an add-on"
    want = {"name": name, "by": who} if name else None
    m = modelpick.chosen(tickets.load(root, tid)) or {}
    if m.get("start") == want or (want is None and "start" not in m):
        return name or own

    def op(ticket):
        cur = ticket.get("model")
        if not isinstance(cur, dict):
            return
        if want is None:
            cur.pop("start", None)
            return
        cur["start"] = want
        tickets.add_history(
            ticket,
            by,
            f"This start runs on {modelpick.LABELS[name]}, set by {who} "
            f"(the ticket's model is {modelpick.LABELS.get(cur.get('name'), cur.get('name'))})",
        )

    tickets.apply_op(root, tid, op, by=by)
    return name or own


def move_up(root: Path, tid: str, why: str, by: str) -> tuple[dict, bool]:
    """Move a ticket orch put on Sonnet up to Opus (the helper when its plan shows design, security or
    several parts; orch after two failed checks on one step). One history line says why. A person's choice
    is never changed. Returns (ticket, moved): moved False when it already runs on Opus or Fable."""
    from orch import modelpick

    why = " ".join(clean_untrusted(why or "", 200).split())
    if len(why) < 3:
        raise Refused('Say why in a few words, e.g. --why "the plan needs a new design".')
    out = {"moved": False}

    def op(ticket):
        cur = modelpick.chosen(ticket)
        if cur and modelpick.by_person(ticket):
            if cur["name"] in modelpick.STRONG:
                return
            raise Refused(
                f"A person chose {modelpick.LABELS[cur['name']]} for this ticket. Ask instead: "
                f'orch ask {tid} "Move this ticket up to Opus? {why[:80]}" '
                "--option yes --option no --recommend yes"
            )
        if cur and cur["name"] in modelpick.STRONG:
            return
        ticket["model"] = {
            "name": "opus",
            "by": modelpick.BY_ORCH,
            "why": why,
            "up": {"from": (cur or {}).get("name") or "sonnet", "at": tickets.now(), "by": by[:100]},
        }
        tickets.add_history(ticket, by, f"{modelpick.UP_PREFIX}: {why}")
        out["moved"] = True

    t = tickets.load(root, tid)
    if (modelpick.chosen(t) or {}).get("name") in modelpick.STRONG:
        return t, False  # already on Opus or Fable: nothing to write
    t = tickets.apply_op(root, tid, op, by=by)[0]
    return t, out["moved"]


from orch import tickets  # noqa: E402  (see the module text above)
