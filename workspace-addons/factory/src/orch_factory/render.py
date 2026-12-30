"""Owner-facing question text, rendered only from frozen files (authority compares against it).

Every agent-supplied string is cleaned first, so the owner sees one plain line per field and no hidden characters.
"""

import unicodedata
from datetime import datetime

from .store import Refused, handover_file_ok

START_OPTIONS = ("Start", "Edit", "Not now")
CHANGE_OPTIONS = ("Accept", "Edit", "Save for later")
SHIP_OPTIONS = ("Ship it", "Send back")
STOP_OPTIONS = ("Continue", "Send back")
ALWAYS_ASKS = "Always asks you: ship, scope, budget, new connections, can't-undo, other workspaces."
MAX_TASKS = 40  # schema maximum
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
QUOTES = str.maketrans({"“": "'", "”": "'", "‘": "'", "’": "'"})


def clean(value, cap=120):
    text = str(value).translate(QUOTES)
    # E2E r12 #25: printable text has no Cc, Cf, Zl or Zp character, so the walk below would change nothing (it was a
    # third of the Factory page's answer)
    if not text.isprintable():
        text = "".join(
            " "
            if unicodedata.category(c) in ("Cc", "Zl", "Zp")
            else ""
            if unicodedata.category(c) == "Cf"
            else c
            for c in text
        )
    text = " ".join(text.split())
    return text if cap is None or len(text) <= cap else text[: cap - 1].rstrip() + "…"


def minutes(n):
    h, m = divmod(int(n), 60)
    return " ".join(x for x in (f"{h} h" if h else "", f"{m} min" if m or not h else "") if x)


# `old=True` in the functions below draws a card with the punctuation and raw time it had until ORCH-5114 ('.;', '?.',
# '.).'): earlier_renders needs it for questions asked before that. Never change what it draws.
def bare(value, old=False):
    """One item inside a sentence of the card: without the full stop it was written with."""
    text = clean(value)
    return text if old else text.rstrip(". ") or text


def lines(items, old=False):
    return "; ".join(bare(x, old) for x in items)


def join(segments, suffix, tail="", old=False):
    parts = [s.rstrip(". ") for s in segments if s]
    if old:
        text = ". ".join(parts)
        return f"{text}. {tail} ({suffix})" if tail else f"{text} ({suffix})"
    # a part that ends with its own mark gets no full stop after it
    text = " ".join(s if s.endswith(("?", "!", "…")) else s + "." for s in parts if s)
    return f"{text} {tail} ({suffix})" if tail else f"{text.removesuffix('.')} ({suffix})"


# The Start card's labels. authority compares a question with what Factory renders from its frozen file, so a
# question asked under earlier words must still match: changing a label here, add the old set to
# EARLIER_START_LABELS (never edit an old set; those cards also had the old punctuation). tests/test_wording.py pins
# every card's words.
START_LABELS = {
    "stops": "Pauses",
    "steps": "Tasks",
    "crew": "Team",
    "cap": "Time limit",
    "ship": "Goes live",
    "cost": "AI cost about",
}
# "cost" was not a label before ORCH-478: every earlier set gets the word it said then ("target"), nothing else changes.
EARLIER_START_LABELS = (
    {
        "stops": "Stops",
        "steps": "Steps",
        "crew": "Crew",
        "cap": "Cap",
        "ship": "Ship",
        "cost": "target",
    },  # up to release 32
    {  # until the owner's word list (ORCH-300)
        "stops": "I will pause at",
        "steps": "Steps",
        "crew": "Who works on it",
        "cap": "Time limit",
        "ship": "What goes live",
        "cost": "target",
    },
    {  # until ORCH-478 (AI cost instead of target)
        "stops": "Pauses",
        "steps": "Tasks",
        "crew": "Team",
        "cap": "Time limit",
        "ship": "Goes live",
        "cost": "target",
    },
)


def start_text(p, n, labels=None, old=False):
    # A version in the text also prevents core's text/options dedup from returning an older proposal.
    w = labels or START_LABELS
    head = [f"Start '{clean(p['title'])}'? ~{minutes(p['time']['active_min'])}"]
    if "api_usd_target" in p["budget"]:
        head.append(f"{w['cost']} ${p['budget']['api_usd_target']:g}")
    if "owner_min" in p["time"]:
        head.append(f"you're needed for ~{p['time']['owner_min']} min")
    segments = [
        " · ".join(head),
        "Goal: " + clean(p["goal"]),
        "Done means: " + lines(p["done_means"], old),
        f"{w['stops']}: " + ", ".join(clean(x["stage"], 40) for x in p["line"] if x["stop"]),
        f"{w['steps']}: "
        + "; ".join(f"{bare(t['title'], old)} ({clean(t['role'], 24)})" for t in p["tasks"][:MAX_TASKS]),
        f"{w['crew']}: " + ", ".join(f"{clean(x['role'], 40)} {clean(x['agent'], 40)}" for x in p["crew"]),
        f"{w['cap']}: {minutes(p['budget']['active_min_cap'])} active",
        f"{w['ship']}: {bare(p['ship']['does'], old)} (undo: {bare(p['ship']['undo'], old)})",
    ]
    if p.get("wont_do"):
        segments.append("Won't do: " + lines(p["wont_do"], old))
    if p.get("handovers"):
        segments.append("Handover: " + "; ".join(handover_line(h) for h in p["handovers"]))
    unsure = [a["text"] for a in p.get("assumptions", []) if a.get("uncertain")]
    if unsure:
        segments.append("Unsure: " + lines(unsure, old))
    return join(segments, f"Proposal {n}", old=old)


def handover_line(h):
    """What leaves this computer with a hand-over, in the Start text (R7.3): the receiving workspace and every
    file, uncut (paths are capped at freeze by the schema), so the person's Start answer, which is bound to the
    frozen proposal's hash, covers exactly these files and nothing added later."""
    files = (h.get("sends") or {}).get("files") or []
    for f in files:
        # what Start shows must be exactly what is shared: never a cleaned or cut version of the real path
        if not handover_file_ok(f) or clean(f, None) != f:
            raise Refused(
                "A hand-over file path cannot be shown as it is; rename the file or pick another.", "invalid"
            )
    gets = ", ".join(files) if files else "only the task's brief"
    return f"{clean(h['task'], 48)} → {clean(h['workspace'], 64)} (they get: {gets})"


HANDOVER_WORDS = {  # the relay task's state, in the plain words of the order page (one mapping)
    "waiting_start": "Waiting for {n} to start",
    "waiting_allow": "Waiting for {n} to allow",
    "queued": "Queued at {n}",
    "working": "Working at {n}",
    "review": "Ready for review at {n}",
    "done": "Done",
    "denied": "{n} said no",
    "failed": "Failed at {n}",
    "not_needed": "Done here instead",
}


def handover_words(name, state):
    """The state of a handed-over task for the order page; an unknown state reads as waiting."""
    n = clean(name or "the other workspace", 64)
    return HANDOVER_WORDS.get(state, "Waiting for {n}").format(n=n)


question_text = start_text


def local_time(value):
    """A date and time with this computer's offset, set once when Factory freezes the file: the card then always says
    the same time, wherever and whenever authority compares it."""
    return datetime.fromisoformat(value).astimezone().isoformat()


def eta_words(value):
    """The time in plain words ("23 Dec 08:33"), as written in the frozen file. Never "today": the card stays."""
    try:
        t = datetime.fromisoformat(value)
    except ValueError:  # frozen earlier in a form Python cannot read: never break the order over it
        return clean(value, 40)
    return f"{t.day} {MONTHS[t.month - 1]} {t:%H:%M}"


def change_text(c, n, old=False):
    if c.get("takes_back"):
        head = [f"Do it here instead: {clean(c['title'])} · +{c['adds_min']} min"]
    else:
        head = [f"Add '{clean(c['title'])}'? +{c['adds_min']} min"]
    if "adds_usd" in c:
        head.append(f"+${c['adds_usd']:g}")
    if "new_eta" in c:
        head.append(f"new ETA {clean(c['new_eta'], 40) if old else eta_words(c['new_eta'])}")
    head.append(f"lands in {clean(c['lands_in'], 40)}")
    segments = [" · ".join(head), "What: " + clean(c["what"])]
    if c.get("asked_by_owner"):
        segments.append("You said: " + clean(c["asked_by_owner"]))
    if c.get("adds_done_means"):
        segments.append("Adds done means: " + lines(c["adds_done_means"], old))
    if c.get("adds_tasks"):
        segments.append(
            "Adds tasks: "
            + ", ".join(f"{bare(t['title'], old)} ({clean(t['role'], 24)})" for t in c["adds_tasks"])
        )
    return join(segments, f"Change {n}", old=old)


def stop_options(s):
    return SHIP_OPTIONS if s["stage"] == "ship" else STOP_OPTIONS


# routine says nothing: it is the plain case
TAG_WORDS = {"taste": "your call", "cant-undo": "can't be undone"}


def stop_text(s, n, ship=None, old=False):
    """`ship`: what the started proposal says putting it live does and how to undo it (the ship stage only, R7.3)."""
    # no image names, no internal tags (owners read this line); a suggestion shows only when it is one of the buttons
    buttons = {o.casefold(): o for o in stop_options(s)}
    items = []
    for i in s["items"]:
        notes = [TAG_WORDS[i["tag"]]] if i["tag"] in TAG_WORDS else []
        pick = buttons.get(clean(i.get("recommend") or "", 40).casefold())
        if pick:
            notes.append(f"suggested: {pick}")
        items.append(bare(i["title"], old) + (f" ({', '.join(notes)})" if notes else ""))
    segments = [f"Stop at {clean(s['stage'], 40)}. Decide", "; ".join(items)]
    segments[0] += ": " + segments.pop(1)
    if ship and not old:
        segments += [f"Ship it: {bare(ship['does'])}", f"Undo: {bare(ship['undo'])}"]
    for label, key in (
        ("Checked", "checked"),
        ("Not checked", "not_checked"),
        ("Changed during run", "changed_during_run"),
    ):
        if s.get(key):
            segments.append(f"{label}: {lines(s[key], old)}")
    return join(segments, f"Stop {n}", old=old)


def earlier_stop_text(s, n):
    """The Stop card's words up to release 33 (internal tags, free-text suggestion): asked questions still match."""
    items = [
        f"{clean(i['title'])} ({i['tag']}"
        + (f", suggested: {clean(i['recommend'], 40)})" if i.get("recommend") else ")")
        for i in s["items"]
    ]
    segments = [f"Stop at {clean(s['stage'], 40)}. Decide: " + "; ".join(items)]
    for label, key in (
        ("Checked", "checked"),
        ("Not checked", "not_checked"),
        ("Changed during run", "changed_during_run"),
    ):
        if s.get(key):
            segments.append(f"{label}: {lines(s[key], old=True)}")
    return join(segments, f"Stop {n}", old=True)


def autopilot_text(a, n, old=False, plural=False):
    """`plural`: the words before 28 Dec 2026, which said "1 days" and "up to 1 orders"."""
    limits = a["limits"]
    days, orders = limits["days"], limits["max_orders"]
    head = [
        f"Start autopilot '{clean(a['title'])}'? May decide: {', '.join(a['may_decide'])}",
        f"{days} day" if days == 1 and not plural else f"{days} days",
        "1 order" if orders == 1 and not plural else f"up to {orders} orders",
    ]
    target = f"target {limits['active_min_per_day']} min active per day"
    if "api_usd_per_day" in limits:
        target += f", ${limits['api_usd_per_day']:g} per day"
    head.append(target + " (not enforced yet)")
    segments = [" · ".join(head), "Goal: " + clean(a["goal"])]
    if a.get("examples"):
        segments.append("Examples: " + lines(a["examples"], old))
    segments.append("Done means: " + lines(a["done_means"], old))
    if a.get("report_at"):
        segments.append("Report at " + clean(a["report_at"], 5))
    return join(segments, f"Autopilot {n}", ALWAYS_ASKS, old)


def render(kind, data, n, ship=None):
    """(text, options) of the question Factory asks for a frozen file (`ship`: see stop_text)."""
    if kind == "factory:start":
        return start_text(data, n), list(START_OPTIONS)
    if kind == "factory:autopilot":
        return autopilot_text(data, n), list(START_OPTIONS)
    if kind == "factory:change":
        return change_text(data, n), list(CHANGE_OPTIONS)
    return stop_text(data, n, ship), list(stop_options(data))


def earlier_renders(kind, data, n):
    """(text, options) Factory asked for this frozen file under earlier words."""
    if kind == "factory:stop":
        olds = [earlier_stop_text(data, n), stop_text(data, n, old=True)]
        return [(text, list(stop_options(data))) for text in olds]
    if kind == "factory:change":
        return [(change_text(data, n, old=True), list(CHANGE_OPTIONS))]
    if kind == "factory:autopilot":
        olds = dict.fromkeys(autopilot_text(data, n, old, plural=True) for old in (False, True))
        return [(text, list(START_OPTIONS)) for text in olds]
    return [
        (start_text(data, n, labels, old=True), list(START_OPTIONS))
        for labels in (START_LABELS, *EARLIER_START_LABELS)
    ]
