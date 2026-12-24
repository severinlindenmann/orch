"""Which model a ticket's helper runs on: Sonnet first, Opus only with a real reason (ORCH-4716).

orch picks before every start while no person chose (ticket field `model`, by "orch"); a person's choice
stays until they set it back to auto. Only adapters with `model_args` get the model passed; the others
keep their own default. orch's pick is only ever Sonnet or Opus. Haiku (a fast option) and Fable (drafts)
are a person's choice only: no agent and no rule picks them (owner 17 Nov, ORCH-257). A ticket on Fable
works the drafts way (runs.fresh_prompt: three or more drafts, each challenged on Opus, one card).
"""

from __future__ import annotations

MODELS = ("haiku", "sonnet", "opus", "fable")
LABELS = {"haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus", "fable": "Fable"}
PICKED = ("sonnet", "opus")  # all orch ever picks by itself
SMALL = ("haiku", "sonnet")  # orch moves these up to Opus (helper's "up", two failed checks)
STRONG = ("opus", "fable")  # "up" never changes these (Fable is not below Opus; it is for drafts)
BY_ORCH = "orch"

# Which model (owner 22 Dec, ORCH-4716; before: ORCH-82, ORCH-252): every ticket starts on Sonnet. No word in
# its text decides: "security" in a rule of the note or "part of a bigger plan" put 9 of 10 tickets on Opus.
# Opus needs a fact of the plan: its kind of work is a draft or design, or many tasks are open. An epic is no
# such fact (ORCH-5545): its helper only sets its tickets going, each of them gets its own helper and its own
# pick (runs._epic_plan, ORCH-4721). What a program cannot see (security, a hard design, parts that hang together) the helper
# judges once its plan is written (start_line) and moves the ticket up; so does orch after two
# failures (tickets.move_up).
# PARTS open tasks are several parts: 7 of 10 tickets have 4 or fewer tasks, 1 in 12 has 8 or more.
PARTS = 8
SMALL_FIRST = "every ticket starts small; it moves up when the work turns hard"
UP_PREFIX = "Model moved up to Opus"
# A role that makes routine tickets with long instructions of its own sets this field to "small".
HINT = "model_hint"
# The Empty helper (sessions.py) has no task yet, so no rule can tell how hard its work is: it starts on
# Sonnet and moves up to Opus when the work turns hard (owner 19 Nov, ORCH-710). The New menu shows it and
# the person can pick another; the page's first guess (livebar.js LIVEBAR_EMPTY_MODEL) is the same.
EMPTY_HELPER = "sonnet"


def kind_of(ticket: dict) -> str | None:
    k = ticket.get("kind")
    return k.get("name") if isinstance(k, dict) else None


def pick(ticket: dict, rules: dict | None = None) -> tuple[str, str]:
    """(model, why in one plain line). A person's rule for the ticket's kind of work (Settings, Model for each
    kind of work: `rules` = config.model_rules) comes first; any model there is the person's choice. Else from
    the ticket alone: Sonnet, or Opus when its plan shows design or several parts; never Haiku or Fable, and
    never from a word in the text. The reason names the fact that decided."""
    if ticket.get(HINT) == "small":  # orch's own routine ticket (Reviewer second look, daily review)
        return "sonnet", "orch's own routine check; it moves up when it turns hard"
    if ticket.get("session") == "empty":
        return EMPTY_HELPER, "the Empty helper has no task yet; it moves up when the work turns hard"
    if ticket.get("session") == "space":  # a space's lasting lead (ORCH-4225): plans and talks, small first
        return "sonnet", "the lead of a space keeps its plan; it moves up when the work turns hard"
    kind = kind_of(ticket)
    rule = (rules or {}).get(kind) if kind else None
    if rule in MODELS:
        from orch.tickets import KINDS

        return rule, f"your rule for {KINDS.get(kind, kind).lower()} tickets"
    if kind == "draft":
        return "opus", "its kind of work is a draft or design"
    todo = open_tasks(ticket)
    if todo >= PARTS:
        return "opus", f"its plan has {todo} open tasks"
    return "sonnet", SMALL_FIRST


def open_tasks(ticket: dict) -> int:
    """Tasks still to do (not done, not declined by a person)."""
    steps = [c for c in ticket.get("checklist") or [] if isinstance(c, dict)]
    return sum(1 for c in steps if not c.get("done") and not c.get("wont_do"))


def start_line(ticket: dict, rules: dict | None = None) -> str | None:
    """What a helper that starts on orch's small pick is told: judge your own plan, then move up or go on.
    None on Opus or Fable, for a person's choice or their rule for this kind of work (theirs stays), for
    orch's own routine tickets, and for an epic (its helper writes no plan: it only sets its tickets going)."""
    m = chosen(ticket)
    if ticket.get(HINT) == "small" or ticket.get("epic") is True or kind_of(ticket) in (rules or {}):
        return None
    if not m or by_person(ticket) or not {m["name"], started_on(ticket) or m["name"]} <= set(SMALL):
        return None
    return (
        "You start on the small model. Once your tasks are written, look at the plan: when the work itself "
        "is design, security or several parts that hang together, move up before you build: orch ticket "
        f'model {ticket["id"]} up --why "<what in the plan makes it hard>", then finish your reply (a '
        "live session goes on by itself on the big model). A word in the text is no reason. "
        "Otherwise go on; after two failures on the same problem move up too."
    )


def why(ticket: dict) -> str | None:
    """The one-line reason for orch's pick (or for moving up); None for a person's choice."""
    m = chosen(ticket)
    if not m or m.get("by") != BY_ORCH:
        return None
    return str(m.get("why") or "").strip()[:200] or None


def moved_up(ticket: dict) -> bool:
    """orch or the helper moved this ticket up to Opus (it stays there: never down by itself)."""
    m = chosen(ticket)
    return bool(m and m.get("by") == BY_ORCH and m.get("name") == "opus" and m.get("up"))


def chosen(ticket: dict) -> dict | None:
    """The stored choice {name, by, why?}, or None (never picked; an unknown value counts as none)."""
    m = ticket.get("model")
    if isinstance(m, dict) and m.get("name") in MODELS:
        return m
    return None


def by_person(ticket: dict) -> bool:
    m = chosen(ticket)
    return bool(m and m.get("by") != BY_ORCH)


def label(ticket: dict) -> str | None:
    """'Opus (picked by orch)' / 'Fable (chosen by Severin)', or None when nothing was picked yet."""
    m = chosen(ticket)
    if not m:
        return None
    who = "picked by orch" if m.get("by") == BY_ORCH else f"chosen by {_who(m.get('by'))}"
    own = f"{LABELS[m['name']]} ({who})"
    run = started_on(ticket)
    if run and run != m["name"]:
        by = str((m.get("start") or {}).get("by") or "an add-on")
        by = by if " " in by else by[:1].upper() + by[1:]  # an add-on's name: usage -> Usage
        return f"{LABELS[run]} for the last start (set by {by}); {own}"
    return own


def started_on(ticket: dict) -> str | None:
    """The model the last start ran on when an add-on (Usage) or the start itself set another than the
    ticket's own (model.start, tickets.start_model); None when it ran on the ticket's own model."""
    m = chosen(ticket)
    s = m.get("start") if m else None
    return s["name"] if isinstance(s, dict) and s.get("name") in MODELS else None


def _who(by: str | None) -> str:
    by = str(by or "a person")
    return by.split(":", 1)[1] if by.startswith("human:") else by
