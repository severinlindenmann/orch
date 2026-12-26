"""The owner's own tasks of the Manager, and the sets a new workspace is proposed (ORCH-4700).

- A sentence becomes a form (`read`): what, when, what it may do, which model. A program reads it, no AI, so
  it is free and at once; what it does not understand gets a start value the person sees and changes.
- Only the owner adds or removes a task. A task is kept as one line under [manager] in .orch/config.toml and
  believed only as a person set it by command on this computer (config.person_set): a line written or changed
  by hand, or one that came with the files, does nothing.
- When its time has come, the task goes to one short run (managerruns) with the sentence and the open tickets.
  It tells (action "tell"), or hands in wishes that managerrights decides on.
- A starting set is only a proposal: the person picks the kind, the lines and what each may do."""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from orch import brake, config, managerrights, managerservice, tickets
from orch.errors import Refused

PREFIX = "own-"
WHAT_MAX = 200
TITLE_MAX = 60
OWN_MAX = 20
FACTS_ROWS = 80
FACTS_DAYS = 7  # closed tickets this new are in the facts too ("what was finished this week")
MODELS = {"auto": "Small first, bigger when needed", "small": "Always small", "big": "Always the bigger one"}
CHECK_EVERY = 10  # minutes between two looks whether a time of day has come
WHENS = (
    "every:60",
    "day:08:00",
    "week:0:08:00",
    "month:1:08:00",
)  # what the form offers, beside the one read

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DAY_RE = (
    r"mon|montag",
    r"tue|tues|dienstag",
    r"wed|wednes|mittwoch",
    r"thu|thur|thurs|donnerstag",
    r"fri|freitag",
    r"sat|satur|samstag|sonnabend",
    r"sun|sonntag",
)


# ---- a sentence becomes a form ----------------------------------------------------------------------------


def _clock_of(text: str, start: int) -> str:
    """The time of day the sentence names ("at 15:00", "um 9 Uhr", "in the evening"), else `start`."""
    m = re.search(r"(?:\bat\b|\bum\b)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(am\b|pm\b|uhr\b)?", text)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3) == "pm" and hour < 12:
            hour += 12
        if m.group(3) == "am" and hour == 12:
            hour = 0
        if hour < 24 and minute < 60:
            return f"{hour:02d}:{minute:02d}"
    if re.search(r"\bevening\b|\babends?\b", text):
        return "18:00"
    return f"{start:02d}:00"


def _when_of(text: str) -> str:
    t = text.lower()
    if m := re.search(r"\b(?:every|alle)\s+(\d{1,4})\s*(min|hour|stunden|h\b)", t):
        n = int(m.group(1)) * (1 if m.group(2) == "min" else 60)
        return f"every:{min(max(n, CHECK_EVERY), 24 * 60)}"
    if re.search(r"\bhourly\b|\bevery hour\b|\bstündlich\b|\bjede stunde\b", t):
        return "every:60"
    clock = _clock_of(t, 8)
    if m := re.search(r"\b(?:on the|am)\s+(first|\d{1,2})(?:st|nd|rd|th|\.)?\s+(?:of\s+)?", t):
        day = 1 if m.group(1) == "first" else int(m.group(1))
        if 1 <= day <= 28 and re.search(r"month|monat", t):
            return f"month:{day}:{clock}"
    if re.search(r"\bmonthly\b|\bevery month\b|\bmonatlich\b|\bjeden monat\b", t):
        return f"month:1:{clock}"
    for n, names in enumerate(_DAY_RE):
        if re.search(
            rf"\b(?:every|on|each|jeden|am)\s+(?:{names})(?:day|days)?s?\b|\b(?:{names})(?:days|s)\b", t
        ):
            return f"week:{n}:{clock}"
    if re.search(r"\bweekly\b|\bevery week\b|\bwöchentlich\b|\bjede woche\b", t):
        return f"week:0:{clock}"
    return f"day:{clock}"


def when_words(code: str) -> str:
    kind, _, rest = code.partition(":")
    if kind == "every":
        n = int(rest)
        if n % 60:
            return f"Every {n} minutes"
        return "Every hour" if n == 60 else f"Every {n // 60} hours"
    if kind == "day":
        return f"Every day at {rest}"
    first, _, clock = rest.partition(":")
    if kind == "week":
        return f"Every {_DAYS[int(first)]} at {clock}"
    n = int(first)
    end = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"On the {n}{end} of the month at {clock}"


def _good_when(code: object) -> bool:
    if not isinstance(code, str):
        return False
    clock = r"(?:[01]\d|2[0-3]):[0-5]\d"
    if m := re.fullmatch(r"every:(\d{2,4})", code):
        return CHECK_EVERY <= int(m.group(1)) <= 24 * 60
    return bool(re.fullmatch(rf"day:{clock}|week:[0-6]:{clock}|month:([1-9]|1\d|2[0-8]):{clock}", code))


def _clean(text: object) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())


def read(sentence: str) -> dict:
    """{"what", "when", "when_words", "may", "model", "choices"}: the filled form for one sentence."""
    what = _clean(sentence)
    if not what:
        raise Refused("Write in one sentence what the Manager should look after.")
    if len(what) > WHAT_MAX:
        raise Refused(f"One task is at most {WHAT_MAX} characters. Say it shorter.")
    low = what.lower()
    tells = (
        r"\btell me\b|\blist\b|\bremind me\b|\breport\b|\bshow me\b"
        r"|\bsag(?: es)? mir\b|\bzeig mir\b|\bmelde\b"
    )
    big = r"\bcareful|\bthorough|\bgründlich|\bsorgfältig"
    when = _when_of(what)
    return {
        "what": what,
        "when": when,
        "when_words": when_words(when),
        "may": "tell" if re.search(tells, low) else "ask",  # a sentence alone never gives Alone
        "model": "big" if re.search(big, low) else "auto",
        "choices": [{"id": w, "words": when_words(w)} for w in dict.fromkeys((when, *WHENS))],
    }


def title_of(what: str) -> str:
    """The sentence without its "every ... at ...,", cut."""
    text = re.sub(
        r"^(?:(?:every|each|on|jeden|jede|alle|am|daily|weekly|monthly|hourly)\b[^,]{0,40},\s*)", "", what,
        flags=re.I,
    ).rstrip(".")  # fmt: skip
    text = text[:1].upper() + text[1:] or what
    return text if len(text) <= TITLE_MAX else text[: TITLE_MAX - 1].rstrip() + "…"


# ---- the owner's tasks ------------------------------------------------------------------------------------


def specs(root: Path) -> list[dict]:
    """The tasks a person added here, oldest first: [{"id", "what", "when", "model", "since"}]."""
    try:
        table = config.read(root).get("manager")
    except Refused:
        return []
    out = []
    for key, value in (table if isinstance(table, dict) else {}).items():
        tid = key.replace("_", "-", 1)
        if not re.fullmatch(r"own_[0-9a-f]{6}", key) or config.person_set(root, "manager", key) != value:
            continue
        try:
            d = json.loads(value)
            what, when, model, since = _clean(d["what"]), d["when"], d["model"], float(d["since"])
        except (ValueError, KeyError, TypeError):
            continue
        if what and _good_when(when) and model in MODELS:
            out.append({"id": tid, "what": what[:WHAT_MAX], "when": when, "model": model, "since": since})
    return sorted(out, key=lambda s: (s["since"], s["id"]))


def add(root: Path, what: str, when: str, may: str, model: str, by: str, now: float | None = None) -> dict:
    """Keep one task, as the person confirmed the form. Only the owner."""
    managerrights.owner_only(root, by)
    what = read(what)["what"]
    if not _good_when(when):
        raise Refused("Pick when it looks from the choices shown.")
    if may not in managerrights.LEVELS:
        raise Refused(f"Pick one of: {', '.join(managerrights.LEVELS)}.")
    if model not in MODELS:
        raise Refused(f"Pick one of: {', '.join(MODELS)}.")
    tickets.no_secret(root, {"what": what}, "task")
    have = specs(root)
    if len(have) >= OWN_MAX:
        raise Refused(f"The Manager has {OWN_MAX} tasks of your own already. Remove one first.")
    if any(s["what"].casefold() == what.casefold() for s in have):
        raise Refused("The Manager has this task already.")
    tid = PREFIX + secrets.token_hex(3)
    since = datetime.now().timestamp() if now is None else now
    line = json.dumps({"what": what, "when": when, "model": model, "since": since}, ensure_ascii=False)
    config.set_by_person(root, "manager", tid.replace("-", "_"), line)
    managerservice.note(root, {"why": "you", "added": what, "by": by})
    managerrights.set_level(root, tid, may, by)
    return {"id": tid, "title": title_of(what), "what": what, "when": when, "may": may, "model": model}


def remove(root: Path, tid: str, by: str) -> dict:
    managerrights.owner_only(root, by)
    spec = next((s for s in specs(root) if s["id"] == tid), None)
    if spec is None:
        raise Refused(f"There is no task of your own called {tid}. See them with: orch manager tasks")
    from orch import managerearn

    managerearn.clear_task(root, tid)
    config.set_by_person(root, "manager", f"task_{tid}", "off")  # first: nothing of it goes on
    config.set_by_person(root, "manager", tid.replace("-", "_"), None)
    config.set_by_person(root, "manager", f"task_{tid}", None)
    managerservice.note(root, {"why": "you", "removed": spec["what"], "by": by})
    managerrights.settle(root)
    managerservice.drop_waiting(root)
    return spec


# ---- the task as the service sees it ----------------------------------------------------------------------


def _last_time(when: str, now: float) -> float:
    """The latest moment at or before `now` that the time names, in this computer's time."""
    kind, _, rest = when.partition(":")
    parts = rest.split(":")
    hour, minute = int(parts[-2]), int(parts[-1])
    at = datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if kind == "month":
        at = at.replace(day=int(parts[0]))
        if at.timestamp() > now:
            at = (at.replace(day=1) - timedelta(days=1)).replace(day=int(parts[0]))
        return at.timestamp()
    if kind == "week":
        at -= timedelta(days=(at.weekday() - int(parts[0])) % 7)
    if at.timestamp() > now:
        at -= timedelta(days=7 if kind == "week" else 1)
    return at.timestamp()


def ran_at(root: Path, tid: str) -> float:
    """When the last run of this task was done; 0: never."""
    row = (managerservice._state(root).get("tasks") or {}).get(tid)
    return managerservice._num(row.get("ran")) if isinstance(row, dict) else 0.0


def _done(tid: str, root: Path, now: float) -> None:
    with managerservice._change(root) as state:
        managerservice._task_row(state, tid)["ran"] = now


def _finding(spec: dict, slot: float) -> list[tuple[str, str]]:
    return [(f"{spec['id']}:{int(slot)}", f"Time for: {title_of(spec['what'])}")]


def _check(spec: dict, root: Path, now: float) -> list[tuple[str, str]]:
    last = ran_at(root, spec["id"])
    if last > now:  # a future time is not believed
        last = 0.0
    kind, _, rest = spec["when"].partition(":")
    if kind == "every":
        return [] if last and now - last < int(rest) * 60 else _finding(spec, last)
    slot = _last_time(spec["when"], now)
    return _finding(spec, slot) if slot > max(last, spec["since"]) else []


def _now(spec: dict, root: Path, now: float) -> list[tuple[str, str]]:
    """ "Look now": the person asks, whatever the time says."""
    return _finding(spec, now)


def facts(root: Path) -> list[str]:
    """The open tickets and those closed lately; none that carries words from outside."""
    now = datetime.now()
    out = [
        f"Now: {now.strftime('%A %d %B %Y %H:%M')}",
        "Tickets (key | title | status | priority | due | last change | summary):",
    ]
    since = (datetime.now().astimezone() - timedelta(days=FACTS_DAYS)).timestamp()
    rows = [
        t
        for t in tickets.list_all(root)
        if (t.get("status") not in tickets.CLOSED or managerservice._epoch(t.get("updated_at")) > since)
        and not managerrights.from_outside(root, t)
    ]
    rows.sort(key=lambda t: str(t.get("updated_at") or ""), reverse=True)
    for t in rows[:FACTS_ROWS]:
        cells = (
            t.get("key"), t.get("title"), tickets.STATUS_WORDS.get(t.get("status"), t.get("status")),
            tickets.priority(t), t.get("due"), t.get("updated_at"), t.get("summary"),
        )  # fmt: skip
        out.append(" | ".join(_clean(x)[:160] for x in cells))
    return out


def brief(what: str) -> str:
    return (
        f"The owner of this workspace wrote this task for you: “{what}”. "
        "Do what it says with the facts below. To tell the owner something, use action tell with "
        "say = the message, one short line per thing."
    )


def tasks(root: Path) -> list:
    out = []
    for s in specs(root):
        kind, _, rest = s["when"].partition(":")
        out.append(
            managerservice.Task(
                s["id"],
                title_of(s["what"]),
                int(rest) if kind == "every" else CHECK_EVERY,
                (),
                partial(_check, s),
                judge=True,
                brief=brief(s["what"]),
                facts=facts,
                own_words=True,  # the sentence is the owner's, and the facts leave out what came from outside
                does=s["what"],
                when_words=when_words(s["when"]),
                model=s["model"],
                done=partial(_done, s["id"]),
                asked=partial(_now, s),
                tells=True,
            )
        )
    return out


# ---- the proposal for a new workspace ---------------------------------------------------------------------

SETS = {
    "software": (
        "Software",
        (
            "Every day at 08:00, tell me which tickets in Working did not move for two days",
            "Every day at 08:00, tell me which tickets wait for a check or a release",
            "Every Friday at 15:00, tell me which tickets nobody touched for two weeks",
        ),
    ),
    "office": (
        "Office and customers",
        (
            "Every day at 08:00, suggest a next step for the new requests in Backlog",
            "Every day at 08:00, tell me which promised dates are due in the next two days",
            "Every day at 08:00, tell me which tickets wait for someone for more than two days",
            "Every Friday at 15:00, tell me what was finished this week",
        ),
    ),
    "marketing": (
        "Marketing and content",
        (
            "Every day at 08:00, tell me which drafts wait for my review",
            "Every day at 08:00, tell me which publish dates are due in the next week",
            "Every Monday at 08:00, tell me what was finished last week",
            "On the first of the month, suggest a ticket to check for links that no longer work",
        ),
    ),
    "quiet": ("Quiet project", ("Every Monday at 08:00, tell me only what is due this week",)),
}
_WORDS = {
    "office": r"customer|client|offer|invoice|request|contract|kunde|angebot|rechnung|anfrage|vertrag",
    "marketing": r"newsletter|campaign|publish|article|blog|social|website|content|kampagne|beitrag|artikel",
}


def _has_code(root: Path) -> bool:
    try:
        return (root / ".git").exists() or any(
            (d / ".git").exists() for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")
        )
    except OSError:
        return False


def fit(root: Path) -> tuple[str, str]:
    """(the set that fits this workspace, why), read by a program."""
    if _has_code(Path(root)):
        return "software", "This folder holds code."
    titles = [str(t.get("title") or "").lower() for t in tickets.list_all(root)]
    hits = {k: sum(bool(re.search(r, x)) for x in titles) for k, r in _WORDS.items()}
    best = max(hits, key=hits.get)
    if hits[best] >= 2:
        return best, f"{hits[best]} of your tickets are about {SETS[best][0].lower()}."
    return "quiet", "There is little here yet, so this one only looks once a week."


def proposal(root: Path) -> dict | None:
    """The proposed sets while the person has not answered and has no task of their own; else None."""
    if config.person_set(root, "manager", "start_set") is not None or specs(root):
        return None
    kind, why = fit(root)
    return {
        "kind": kind,
        "why": why,
        "sets": [
            {"id": k, "name": name, "tasks": [read(line) | {"title": title_of(line)} for line in lines]}
            for k, (name, lines) in SETS.items()
        ],
    }


def set_up(root: Path, kind: str, picks: list[tuple[int, str]], by: str) -> list[dict]:
    """Add the lines of one set the person picked, each with the level they chose. `none`: no thanks."""
    managerrights.owner_only(root, by)
    if kind != "none" and kind not in SETS:
        raise Refused(f"Pick one of: {', '.join([*SETS, 'none'])}.")
    lines = SETS[kind][1] if kind != "none" else ()
    for n, may in picks:
        if not 1 <= n <= len(lines) or may not in managerrights.LEVELS:
            raise Refused(f"This set has the lines 1 to {len(lines)}, each with: off, tell, ask or alone.")
    have = {s["what"].casefold() for s in specs(root)}
    added = []
    for n, may in dict(picks).items():
        line = lines[n - 1]
        if line.casefold() in have:
            continue
        form = read(line)
        added.append(add(root, line, form["when"], may, form["model"], by))
    if brake.is_person(by):
        config.set_by_person(root, "manager", "start_set", kind)
    return added
