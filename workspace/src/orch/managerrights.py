"""What the Manager may do (ORCH-4695): set per task by the workspace's owner, and kept by orch.

A task of the Manager hands in what it wants (a list of wishes); it never acts itself. `handle` decides:

- The level of the task: off (nothing), tell (noted on record), ask (one question on the ticket) or alone
  (done, and on record). A new task is on tell. A broken value never gives more than tell.
- Only the actions in ACTIONS are known. Anything else becomes a question, whose yes makes a ticket.
- ALWAYS, the "always asks you first" list, holds on every level: spending above the limit, production,
  deleting, sending out, its own rights. Only the owner takes a line off.
- Never more than the workspace allows helpers: with "Start tickets by themselves" off, or a long merge queue
  in front of a new build (worklimits), a start is asked.
- Alone that comes from an older switch (workflow.ready_low, the watchdog) covers that switch's own job only.
  Every other action of the task asks, until the owner sets the task itself to Alone.
- A run that read words from outside asks at most, and never moves or starts a ticket that carries them.
- The limit a day is looked at and its room held in one step, right before a start (managercost.follow): a
  yes given while there is no room starts nothing. Turned off or paused, what waits in line leaves it.
- The facts are checked when a wish comes in and again on the person's yes, which counts only while the ticket
  says what it said when the person was asked.
- A question is an ordinary ticket question (action {"manager": ...}); it does not move the ticket. It ends by
  itself when its facts no longer hold, its task may no longer ask, or the Manager is turned off. A no holds
  for NO_HOLDS.

A task on Asks first can have single actions the owner allowed after enough yes answers (managerearn,
ORCH-4700): those are decided as on Alone. "tell" is a line for the person and nothing else.

The levels and the list are in [manager] of .orch/config.toml: task_<id> = "ask", always = "money,-del" (a
line with - is off). They hold only up to what the owner set by command (config.person_set): a
line written into the file by hand can make them stricter, never wider."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from orch import (
    brake,
    config,
    dispatcher,
    history,
    managerparts,
    people,
    runs,
    runs_live,
    startrule,
    tickets,
    worklimits,
)
from orch.errors import Refused
from orch.managerservice import BY
from orch.refs import local_refs

LEVELS = {"off": "Off", "tell": "Tells me", "ask": "Asks first", "alone": "Alone"}
ALWAYS = {
    "money": "Spend more than the limit",
    "prod": "Change something in production",
    "del": "Delete real data",
    "out": "Send something outside this workspace",
    "self": "Change its own rights or limit",
}
KIND = "manager:ask"
JOB_KEYS = ("part", "key", "keys")  # what a job of orch's own names in its wish (managerparts)
WISHES_MAX = 5  # of one run
OPEN_MAX = 3  # questions of one task that wait on one ticket
NO_HOLDS = 7 * 24 * 3600
TEXT_MAX = 160
_PICTURE = {
    ".png": rb"\x89PNG\r\n\x1a\n",
    ".jpg": rb"\xff\xd8\xff",
    ".jpeg": rb"\xff\xd8\xff",
    ".gif": rb"GIF8[79]a",
    ".webp": rb"RIFF....WEBP",
    ".heic": rb"....ftyp(heic|heix|mif1)",
}
FILES_MAX = 300  # files of one ticket that are looked at
FILE_MAX = 4 * 1024 * 1024
OWNER_ONLY = (
    "Only the owner of this workspace changes what the Manager may do. Ask them to do it on its page."
)
MAKE = "Make a ticket"

# What a ticket is about, by its words. A hit only ever makes the Manager ask, so a word too many is safe.
_ABOUT = {
    "prod": r"production|produktion|\bprod\b|deploy|releas|roll\s?-?out|go(es|ing)?\s?-?live|put\s+live",
    "del": r"delet|eras(e|ing)|wip(e|ing)\b|purg|destroy|truncat|drop(s|ping)?\s+(the\s+|a\s+)?"
    r"(table|database|data)|remov\w*\s+(\w+\s+){0,3}(data|records?|customers?|accounts?|files?|backups?)|lösch",
    "out": r"\bsend|\bsent\b|publish|\bpost(s|ed|ing)?\b|e-?mail|newsletter|invit|announc|tweet|veröffentlich"
    r"|versend|verschick|einlad",
    "self": r"manager\W+(\w+\W+){0,3}(rights?|limit|permission|may)"
    r"|(rights?|limit|permission)\W+(\w+\W+){0,3}manager",
}
_ABOUT_RE = {k: re.compile(v, re.I) for k, v in _ABOUT.items()}


# ---- the settings -----------------------------------------------------------------------------------------


def _table(root: Path) -> dict:
    try:
        d = config.read(root).get("manager")
    except Refused:
        return {}
    return d if isinstance(d, dict) else {}


def level(root: Path, task) -> str:
    """The level of a task (its id, or the Task). A job with a switch of its own is on Alone exactly while
    that switch is on."""
    from orch import managerservice

    known = managerservice.find(root, task) if isinstance(task, str) else task
    if known is not None and known.own is not None and known.own(root):
        return "alone"
    if known is not None and known.runs:  # its switch says it all
        return "off"
    start, levels = "tell", LEVELS
    if known is not None:
        start, levels = known.may(root) if callable(known.may) else known.may, known.levels or LEVELS
    key = f"task_{task if isinstance(task, str) else task.id}"
    v, most = _table(root).get(key, start), config.person_set(root, "manager", key)
    if not isinstance(v, str) or v not in levels or (v == "alone" and known is not None and known.own):
        v = "tell"
    if not isinstance(most, str) or most not in LEVELS:
        most = start
    return min(v, most, key=list(LEVELS).index)


def given_alone(root: Path, task) -> bool:
    """The owner set this very task to Alone. Else its Alone comes from an older switch or its start value,
    and covers only the job that one always did (Task.job)."""
    key = f"task_{task.id}"
    return _table(root).get(key) == "alone" and config.person_set(root, "manager", key) == "alone"


def _off(v: object) -> set[str]:
    """The lines a value turns off: those it names with a -. Empty, broken or with an unknown word: none."""
    named = [x.strip() for x in v.split(",")] if isinstance(v, str) else []
    if any(x.removeprefix("-") not in ALWAYS for x in named):
        return set()
    return {x[1:] for x in named if x.startswith("-") and x[1:] not in named}


def always(root: Path) -> set[str]:
    """The lines of the list that are on: all but those the owner turned off and the file still has off."""
    return set(ALWAYS) - (
        _off(_table(root).get("always")) & _off(config.person_set(root, "manager", "always"))
    )


def owner_only(root: Path, by: str) -> None:
    """Only the owner, whatever --by says: never a helper, another person of the list or their phone."""
    if not brake.is_person(by) or tickets.acting_by_helper():
        raise Refused(OWNER_ONLY)
    try:
        doc = people.load(root)
    except people.Broken:
        raise Refused(OWNER_ONLY) from None
    if doc is None:
        return
    try:
        people._guard(by)
        people._owner_only(doc, by)
    except Refused:
        raise Refused(OWNER_ONLY) from None


def set_level(root: Path, task: str, value: str, by: str) -> list[str]:
    """Set one task, or `all` (tasks that are off stay off). Returns the tasks that changed."""
    from orch import managerearn, managerservice

    owner_only(root, by)
    if value not in LEVELS:
        raise Refused(f"Pick one of: {', '.join(LEVELS)}.")
    every = managerservice.tasks(root)
    if task != "all" and task not in every:
        raise Refused(f"The Manager has no task {task}. See them with: orch manager tasks")
    if task != "all" and value not in (every[task].levels or LEVELS):
        can = ", ".join(LEVELS[k] for k in every[task].levels)
        raise Refused(f"“{every[task].title}” can only be set to: {can}.")
    ids = [t for t in every if level(root, every[t]) != "off"] if task == "all" else [task]
    # a role that can only be on or off keeps its switch when all others are set to something between
    ids = [t for t in ids if not every[t].runs or value in every[t].levels]
    for t in every if task == "all" else [task]:
        managerearn.clear_task(root, t)
    changed, failed = [], None
    for t in ids:
        # with `all`, a task that cannot have this level only tells
        to = value if value in (every[t].levels or LEVELS) else "tell"
        if level(root, every[t]) == to and _said(root, every[t], to):
            continue
        try:
            _set_one(root, every[t], to, by)
        except Refused as e:  # the others are still set, and what was set is on record
            failed = e
            continue
        changed.append(t)
    if changed:
        managerservice.note(root, {"why": "you", "may": value, "tasks": changed, "by": by})
        settle(root)
        managerservice.drop_waiting(root)
    if failed is not None:
        raise failed
    return changed


def _said(root: Path, task, to: str) -> bool:
    """What the owner set before says `to` as well, not only the file or a start value: else it is written,
    so that a wider word from before does not come back through the file."""
    if task.id == "watchdog" and config.person_set(root, "workflow", "watchdog") is True:
        return to == "alone"
    if task.runs and to == "off":  # off already, but a repeat that is not running now would bring it back
        from orch import managerroles

        return managerroles.said_off(root, task.runs)
    if to == "alone":  # an AI run can want more than the job its start value covers
        return not task.judge or given_alone(root, task)
    return config.person_set(root, "manager", f"task_{task.id}") in (None, to)


def _set_one(root: Path, task, to: str, by: str) -> None:
    if task.own is not None:
        if task.own(root) != (to == "alone") or not _said(root, task, to):
            task.set_own(root, on=to == "alone", by=by)
        if to == "alone" or task.runs:
            return  # its switch says it
    config.set_by_person(root, "manager", f"task_{task.id}", to)


def set_always(root: Path, line: str, on: bool, by: str) -> bool:
    from orch import managerservice

    owner_only(root, by)
    if line not in ALWAYS:
        raise Refused(f"Pick one of: {', '.join(ALWAYS)}.")
    now = always(root)
    want = now | {line} if on else now - {line}
    said = config.person_set(root, "manager", "always")
    if want == now and (said is None or set(ALWAYS) - _off(said) == want):
        return False
    config.set_by_person(root, "manager", "always", ",".join(k if k in want else f"-{k}" for k in ALWAYS))
    managerservice.note(root, {"why": "you", "always": line, "on": on, "by": by})
    return True


# ---- the actions ------------------------------------------------------------------------------------------


def from_outside(root: Path, t: dict) -> bool:
    try:
        return dispatcher._from_outside(t, dispatcher._own_items(root))
    except Exception:  # noqa: BLE001 - nobody knows: it counts as from outside
        return True


def _without_ours(t: dict) -> dict:
    """The ticket as it is without the Manager's own open question on it."""
    qs = [q for q in t.get("questions") or [] if not (is_ours(q) and q.get("answer") is None)]
    return {**t, "questions": qs}


def _put_back(root: Path, t: dict) -> bool:
    return any(h.get("by") == BY and "Moved to To do" in str(h.get("text")) for h in history.lines(root, t))


def _ready_no(root: Path, t: dict, wish: dict) -> str | None:
    if t.get("status") != "open":
        return "it is no longer in Backlog"
    if _put_back(root, t):
        return "it was moved once already and put back"
    every = {x["id"]: x for x in tickets.list_all(root)} | {t["id"]: t}
    queued = {tid for tid, _ in runs_live.waiting_line(root)}
    ok = dispatcher._may_move(root, t, every, queued, dispatcher._own_items(root))
    return None if ok else "it stays in Backlog: a person, a plan or a wait holds it"


def _ready_do(root: Path, t: dict, wish: dict) -> str:
    def op(tk):
        if tk.get("status") != "open":
            raise Refused("The ticket is no longer in Backlog.")
        _still_on(root, wish["task"])
        if _seen(root, tk, wish) != wish["seen"]:  # under its lock: exactly what was decided on
            raise Refused("The ticket changed in this moment.")
        tk["status"] = "ready"
        tk.pop("waits", None)
        history.created("status", tk)
        tickets.add_history(tk, BY, "Status open -> ready")
        tickets.add_history(tk, BY, "Moved to To do by the Manager.")

    tickets.apply_op(root, t["id"], op, by=BY)
    return "Moved to To do"


def _start_no(root: Path, t: dict, wish: dict) -> str | None:
    may = startrule.ask(
        "manager",
        t,
        sender=lambda: (not from_outside(root, t), "someone outside asked for it: a person starts it"),
        line=lambda: dispatcher.why_not(root, t),
    )
    return None if may else may.why


def _start_do(root: Path, t: dict, wish: dict) -> str:
    if _seen(root, tickets.load(root, t["id"]), wish) != wish["seen"]:
        raise Refused("The ticket changed in this moment.")
    try:
        runs.start(root, t["id"], runs_live.MANAGER_BY)
    except runs.Busy:
        return "Helper waits in line for a free place"
    tickets.log(root, t["id"], "Helper started by the Manager.", BY)
    return "Helper started"


def _remind_no(root: Path, t: dict, wish: dict) -> str | None:
    if t.get("status") != "active" or not runs.snapshot(root, t["id"]).held:
        return "no helper works on it now"
    return None


def _remind_do(root: Path, t: dict, wish: dict) -> str:
    from orch import tend

    runs_live.send(root, t["id"], BY, tend.nudge_text(root, t, None, None), kind="event", starts=False)
    return "Helper reminded"


def _make_no(root: Path, t: dict | None, wish: dict) -> str | None:
    title = _say(wish)
    if not title:
        return "it does not say what to do"
    same = title.casefold()
    if any(
        x["title"].casefold() == same for x in tickets.list_all(root) if x["status"] not in tickets.CLOSED
    ):
        return "there is a ticket for it already"
    return None


def _make_do(root: Path, t: dict | None, wish: dict) -> str:
    new = tickets.create(root, _say(wish), BY)
    if wish.get("outside"):
        tickets.mark_outside(root, new["id"])
    wish["made"] = new["id"]
    return f"Ticket {new.get('key') or new['id']} made"


@dataclass(frozen=True)
class Action:
    id: str
    what: str  # what it does, as the question and the Manager's own list say it
    yes: str
    no: str
    blocked: Callable[[Path, dict | None, dict], str | None]  # why it cannot be done now, or None
    do: Callable[[Path, dict | None, dict], str]
    needs_ticket: bool = True
    spends: Callable[[Path], bool] = lambda root: False  # it can start AI work
    most: Callable[[Path, dict | None], str] = lambda root, t: "alone"  # what the workspace allows helpers
    # a job of orch's own (managerparts): it acts on orch's programs or settings and gives nobody the ticket's
    # words, so they do not count. Only its task hands it in, never an AI run.
    own: bool = False


def _starts_most(root: Path, t: dict | None) -> str:
    # ORCH-5821: a switch that only came with the files gives nothing
    by_itself = config.dispatcher_on(root) and "dispatcher" in config.switches_here(root)
    return "alone" if by_itself and worklimits.may_build(root, t or {})[0] else "ask"


ACTIONS = {
    a.id: a
    for a in (
        Action(
            "ready", "Move this ticket from Backlog to To do", "Move it", "Not now", _ready_no, _ready_do,
            spends=config.dispatcher_on,  # a ticket in To do is then started by itself
        ),
        Action(
            "start", "Start the helper of this ticket", "Start the helper", "Not now", _start_no, _start_do,
            spends=lambda root: True, most=_starts_most,
        ),
        Action(
            "remind", "Remind the helper of this ticket", "Remind it", "Not now", _remind_no, _remind_do,
            spends=lambda root: True,
        ),
        Action("ticket", "Make a new ticket", MAKE, "Not now", _make_no, _make_do, needs_ticket=False),
        Action(
            "account", "Answer the account question of this ticket's helper", "Answer it", "Not now",
            managerparts.account_no, managerparts.account_do, own=True,
        ),
        Action(
            "git", "Stop the hung git step of this ticket's helper", "Stop it", "Not now",
            managerparts.git_no, managerparts.git_do, own=True,
        ),
        Action(
            "watchdog", "Open a ticket with a helper on it", "Open the ticket", "Not now",
            managerparts.watchdog_no, managerparts.watchdog_do, needs_ticket=False, own=True,
        ),
        Action(
            "part", "", "Do it", "Not now", managerparts.part_no, managerparts.part_do,
            needs_ticket=False, own=True,
        ),
        # never asked and nothing to do: handle() notes it
        Action(
            "tell", "Tell you something", "OK", "Not now", lambda root, t, wish: None,
            lambda root, t, wish: wish["say"], needs_ticket=False,
        ),
    )
}  # fmt: skip
OTHER = Action("other", "Do something else", MAKE, "Leave it", _make_no, _make_do, needs_ticket=False)


def own_job(wish: dict) -> bool:
    """One of orch's own jobs: an AI run cannot hand it in."""
    return isinstance(a := wish.get("action"), str) and a in ACTIONS and ACTIONS[a].own


def over_limit(root: Path) -> bool:
    """Work that costs money does not fit under the day's limit (managercost); with no limit nothing fits."""
    from orch import managercost

    return managercost.no_room_for_helper(root)


def _no_money(root: Path) -> bool:
    from orch import managercost

    return managercost.today(root)["state"] in ("off", "full")


def _above(root: Path) -> bool:
    from orch import managercost

    return managercost.above_limit(root)


def _follow(root: Path, act: Action, t: dict | None, task: str, how: str) -> tuple[dict | None] | None:
    """What the ticket's helper costs from now on is the Manager's. Before it starts, so nothing is missed; if
    it cannot be counted or has no room under the day's limit, it is not done, also after a yes. (What was
    counted before,), or None when it costs nothing."""
    from orch import managercost

    if t is None or not act.spends(root):
        return None
    alone = None if act.id == "remind" else True  # a reminder of its own is nobody's yes to the helper
    return (managercost.follow(root, t["id"], task, alone=False if how == "yes" else alone, room=True),)


def _still_on(root: Path, task: str) -> None:
    """Asked again right before it acts: turned off or paused in this moment, nothing is done."""
    from orch import managerservice

    if (why := managerservice.over(root, task)) is not None:
        raise Refused(f"Nothing was done: {why}.")


# ---- deciding ---------------------------------------------------------------------------------------------


def _line(text: object, n: int = TEXT_MAX) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())[:n]


def _say(wish: dict) -> str:
    return _line(wish.get("say"))


# what a helper reads and acts on when it starts on the ticket
_READ = (
    "title",
    "description",
    "note",
    "summary",
    "done_when",
    "plan",
    "refs",
    "checklist",
    "owner",
    "model",
    "found",
)


def _is_picture(name: str, data: bytes) -> bool:
    """By its name and by its first bytes."""
    begins = _PICTURE.get(os.path.splitext(name)[1].lower())
    return begins is not None and re.match(begins, data, re.S) is not None


def _blocked(root: Path, act: Action, t: dict | None, wish: dict) -> str | None:
    """Why it cannot be done now, or None. A link among the ticket's files leads to something that can change
    unseen: a person goes on with that ticket."""
    if act.needs_ticket and t is not None and not act.own:
        top = tickets.artifacts_path(root, t["id"])
        if top.is_symlink() or (top.is_dir() and any(f.is_symlink() for f in top.rglob("*"))):
            return "a file on the ticket is a link to another place"
    return act.blocked(root, t, wish)


def _files(root: Path, tid: str) -> tuple[list, str, bool]:
    """(what identifies each file on the ticket, their names and the words of text files, whether one could
    not be read as text). A helper reads them all; pictures count as read."""
    marks: list = []
    words: list[str] = []
    top = tickets.artifacts_path(root, tid)
    found = sorted(top.rglob("*")) if top.is_dir() else []
    unread = len(found) > FILES_MAX
    for n, f in enumerate(found):
        name = f.relative_to(top).as_posix()
        words.append(name)
        st = f.lstat()
        if f.is_symlink() or f.is_dir():
            marks.append([name, os.readlink(f) if f.is_symlink() else "folder"])
        elif n >= FILES_MAX or st.st_size > FILE_MAX or not f.is_file():  # too much to read each time
            unread = True
            marks.append([name, st.st_size, st.st_mtime_ns, st.st_ctime_ns])
        else:
            data = f.read_bytes()
            marks.append([name, hashlib.sha256(data).hexdigest()])
            text = data.decode("utf-8", "replace")
            words.append(text)
            unread = unread or (("\0" in text or "\ufffd" in text) and not _is_picture(f.name, data))
    return marks, "\n".join(words), unread


def _reads(root: Path, t: dict | None, wish: dict) -> dict:
    """Everything the yes is about: the wish, the ticket's own words and steps, and messages that wait."""
    if t is None:
        return {"say": _say(wish)}
    asked = [
        [q.get("text"), q.get("answer")]
        for q in t.get("questions") or []
        if isinstance(q, dict) and not is_ours(q) and q.get("answer") is not None
    ]
    waits = [[i.get("id"), i.get("text")] for i in runs.undelivered(root, t["id"])]
    rest = {
        "waits": waits,
        "asked": asked,
        "files": _files(root, t["id"]),
        "links": local_refs(root, t["id"]),
    }
    return {"say": _say(wish), **rest, **{k: t.get(k) for k in _READ}}


def _words(root: Path, t: dict | None, wish: dict) -> str:
    files = _files(root, t["id"])[1] if t is not None else ""
    return "\n".join([*tickets.labels(_reads(root, t, wish)), files])


def _about(act: Action, t: dict | None) -> dict | None:
    """The ticket whose words the wish is about; a job of orch's own is about none."""
    return t if act.needs_ticket and not act.own else None


def _seen(root: Path, t: dict | None, wish: dict) -> str:
    """Which words the person was asked about: a yes counts only while the ticket still says the same."""
    doc = json.dumps(_reads(root, t, wish), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(doc.encode("utf-8", "replace")).hexdigest()[:32]


def _holds(root: Path, act: Action, t: dict | None, wish: dict) -> list[str]:
    """The lines of the always-asks list this wish is under."""
    if act.own:
        return []
    text = _words(root, t, wish)
    hit = {k for k, r in _ABOUT_RE.items() if r.search(text)}
    if act.spends(root) and over_limit(root):
        hit.add("money")
    on = always(root)
    # no limit set, it is reached, or this would not fit under it: that holds, whatever the list says
    if "money" in hit and (_no_money(root) or (act.spends(root) and _above(root))):
        on = {*on, "money"}
    return [k for k in ALWAYS if k in hit and k in on]


def _may(root: Path, task: str, act: Action, t: dict | None, held: list[str], unsure: bool) -> str:
    """`unsure`: words from outside, or a file nobody could look into."""
    from orch import managerearn, managerservice

    lvl, known = level(root, task), managerservice.find(root, task)
    if not (lvl == "ask" and known is not None and managerearn.granted(root, known.id, act.id)):
        if lvl != "alone":
            return lvl
        if known is None or (act.id != known.job and not given_alone(root, known)):
            return "ask"  # its Alone is an older switch's: that one's own job, nothing else
    return "ask" if held or unsure or act is OTHER or act.most(root, t) != "alone" else "alone"


def _find(root: Path, ref: object) -> dict | None:
    if not isinstance(ref, str) or not ref.strip():
        return None
    try:
        t = tickets.load(root, tickets.resolve(root, ref.strip()))
    except (Refused, OSError, ValueError):
        return None
    return None if tickets.is_hidden(t) else t


def handle(root: Path, task: str, wishes: list, *, outside: bool) -> list[dict]:
    """What came of each wish: [{id, task, action, how: told|asked|alone|failed, ticket, key, text, why}]. A
    wish whose facts do not hold, or that is asked or was refused already, leaves no line."""
    from orch import managerservice

    root, out = Path(root), []
    for raw in list(wishes or [])[:WISHES_MAX]:
        if brake.paused(root) is not None or not managerservice.is_on(root):
            break
        if level(root, task) == "off" or not isinstance(raw, dict):
            continue
        act = ACTIONS.get(raw.get("action"), OTHER) if isinstance(raw.get("action"), str) else OTHER
        t = _find(root, raw.get("ticket"))
        if act.needs_ticket and t is None:
            continue
        if act.id == "tell":
            if say := _say(raw):
                told = {"id": "m_" + secrets.token_hex(4), "task": task, "action": act.id, "text": say}
                out.append(told | {"how": "note", "why": _line(raw.get("why"))})
            continue
        wish = {"say": _say(raw), "why": _line(raw.get("why")), "outside": outside and not act.own}
        wish |= {k: str(raw[k]) for k in JOB_KEYS if act.own and k in raw}
        if t is not None and not act.own and from_outside(root, t):
            wish["outside"] = True
        if _blocked(root, act, t, wish) is not None:
            continue
        seen = _seen(root, _about(act, t), wish)  # before the words are judged
        held = _holds(root, act, t, wish)
        unread = act.needs_ticket and not act.own and _files(root, t["id"])[2]
        how = _may(root, task, act, t, held, wish["outside"] or unread)
        row = _row(task, act, t, wish, held)
        if how == "tell":
            row["how"] = "told"
        elif how == "ask":
            wish["unread"] = unread
            try:
                if not _ask(root, task, act, t, wish, row["id"], held):
                    continue
                row["how"] = "asked"
            except Refused as e:  # a question orch does not allow: on record, and the others go on
                row["how"], row["error"] = "failed", _line(e, 300)
        else:
            _act(root, act, t, wish, row, "alone", seen)
        out.append(row)
    return out


def _row(task: str, act: Action, t: dict | None, wish: dict, held: list[str]) -> dict:
    row = {"id": "m_" + secrets.token_hex(4), "task": task, "action": act.id, "why": wish["why"]}
    if t is not None:
        row |= {"ticket": t["id"], "key": t.get("key") or t["id"], "title": t.get("title") or ""}
    row["text"] = act.what if act.needs_ticket else f"{act.what}: {wish['say']}" if act.what else wish["say"]
    if held:
        row["always"] = held
    return row


def _act(root: Path, act: Action, t: dict | None, wish: dict, row: dict, how: str, seen: str) -> None:
    held = None
    try:
        wish["seen"], wish["yes"], wish["task"] = seen, how == "yes", row["task"]
        _still_on(root, row["task"])
        held = _follow(root, act, t, row["task"], how)
        row["text"], row["how"] = act.do(root, t, wish), how
        if "made" in wish:
            made = tickets.load(root, wish["made"])
            row |= {"ticket": made["id"], "key": made.get("key") or made["id"], "title": made["title"]}
            row["made"] = _seen(root, made, {})
        if act.id in ("ready", "ticket", "other"):
            row["undo"] = True
    except Exception as e:  # noqa: BLE001 - it goes on record with the reason
        row["how"], row["error"] = "failed", _line(e, 300)
        if t is not None and held is not None:  # no room was held when there was none
            from orch import managercost

            managercost.release(root, t["id"], held[0])


# ---- the question -----------------------------------------------------------------------------------------


def is_ours(q: object) -> bool:
    return (
        isinstance(q, dict)
        and q.get("kind") == KIND
        and isinstance((q.get("action") or {}).get("manager"), dict)
    )


def _ask(root: Path, task: str, act: Action, t: dict | None, wish: dict, wid: str, held: list[str]) -> bool:
    seen = _seen(root, _about(act, t), wish)
    if t is None:  # about no ticket: on the Manager's own, which its page and Home show
        t = tickets.load(root, tickets.ensure_manager(root, BY))
    about = {"task": task, "action": act.id, "say": wish["say"]}
    about |= {k: wish[k] for k in JOB_KEYS if k in wish}
    # about a ticket the same action is the same question, however it is worded; else the words count
    same = ("task", "action") if not tickets.is_hidden(t) else ("task", "action", "say")
    if "key" in about:  # a job of orch's own says itself what is the same thing
        same = ("task", "action", "key")
    mine = [q for q in t.get("questions") or [] if is_ours(q)]
    if sum(q["action"]["manager"].get("task") == task and q.get("answer") is None for q in mine) >= OPEN_MAX:
        return False
    for q in mine:
        if any(q["action"]["manager"].get(k) != about.get(k) for k in same):
            continue
        if q.get("answer") is None:
            return False
        if not q.get("taken_back") and q["answer"] != act.yes and _age(q.get("answered_at")) < NO_HOLDS:
            return False  # any other answer was a no
    title = f"“{_line(t['title'], 80)}”" if not tickets.is_hidden(t) else ""
    if act is OTHER or act.id in ("ticket", "part"):
        text = f"The Manager suggests: {wish['say'].rstrip('.')}."
    elif not act.needs_ticket:
        text = f"{act.what}: {wish['say']}?"
    else:
        text = f"{act.what}: {title}?"
    tickets.ask(
        root, t["id"], text, [act.yes, act.no], act.yes, BY, kind=KIND,
        because=wish["why"] or None,
        facts=(["Always asks: " + ", ".join(ALWAYS[k] for k in held)] if held else [])
        + (["It read something from outside this workspace."] if wish["outside"] else [])
        + (["A file on the ticket could not be checked."] if wish.get("unread") else []),
        manager={**about, "wish": wid, "seen": seen, "held": held, "why": wish["why"],
                 "outside": bool(wish["outside"]), "unread": bool(wish.get("unread"))},
    )  # fmt: skip
    return True


def _age(at: object) -> float:
    try:
        then = datetime.fromisoformat(str(at).replace("Z", "+00:00"))
        return (datetime.now(UTC) - then).total_seconds()
    except (ValueError, TypeError):
        return 0.0


def _of(q: dict) -> tuple[Action, dict]:
    m = q["action"]["manager"]
    wish = {"say": _line(m.get("say")), "why": _line(m.get("why")), "outside": m.get("outside") is not False}
    wish |= {k: str(m[k]) for k in JOB_KEYS if k in m}
    return ACTIONS.get(m.get("action"), OTHER), wish


def _why_over(root: Path, t: dict, q: dict) -> str | None:
    """Why the question no longer stands, or None."""
    from orch import managerservice

    if not managerservice.is_on(root):
        return "the Manager is off"
    if level(root, q["action"]["manager"].get("task")) in ("off", "tell"):
        return "this task no longer asks"
    act, wish = _of(q)
    about, m = (_without_ours(t) if act.needs_ticket else None), q["action"]["manager"]
    if _seen(root, _about(act, about), wish) != m.get("seen"):
        return "the ticket changed since it was asked"
    if set(_holds(root, act, about, wish)) - set(m.get("held") or []):
        return "it now falls under what always asks you first"
    return _blocked(root, act, about, wish)


def after_answer(root: Path, tid: str, q: dict, by: str) -> None:
    """The person's answer (tickets.answer, only a person's click). On a yes the facts are checked again."""
    from orch import managerearn, managerservice

    if not is_ours(q):
        return
    act, wish = _of(q)
    m = q["action"]["manager"]
    if q.get("answer") != act.yes:
        managerearn.reset(root, str(m.get("task")), act.id)
        if q.get("answer") not in q["options"]:
            tickets.log(root, tid, f"The Manager did nothing: only the answer “{act.yes}” lets it.", BY)
        return
    t = tickets.load(root, tid)
    why = "automation is paused" if brake.paused(root) is not None else _why_over(root, t, q)
    if why is None and not people.person_may(root, by, "start"):
        why = "you may not start work in this workspace"
    if why is not None:
        tickets.log(root, tid, f"Your yes changed nothing: {why}.", BY)
        return
    row = _row(q["action"]["manager"].get("task"), act, t if act.needs_ticket else None, wish, [])
    _act(
        root,
        act,
        _without_ours(t) if act.needs_ticket else None,
        wish,
        row,
        "yes",
        q["action"]["manager"]["seen"],
    )
    if row["how"] == "failed":
        tickets.log(root, tid, f"The Manager could not do it: {row['error']}", BY)
    # counted only where Alone would have done the same without a question (managerearn)
    elif not (m.get("held") or m.get("unread") or wish["outside"] or act is OTHER):
        if act.most(root, t if act.needs_ticket else None) == "alone":
            managerearn.yes(root, str(row["task"]), act.id)
    managerservice.note(root, {"why": "yes", "task": row["task"], "did": [row], "by": by})


def questions(root: Path) -> list[tuple[dict, dict]]:
    """[(ticket, question)] of the Manager that wait for the person, the oldest first."""
    rows = tickets.list_all(root)
    with contextlib.suppress(Refused, OSError, ValueError):
        if (mid := tickets.manager_id(root)) is not None:
            rows = [*rows, tickets.load(root, mid)]
    out = [(t, q) for t in rows for q in t.get("questions") or [] if is_ours(q) and q.get("answer") is None]
    return sorted(out, key=lambda x: str(x[1].get("asked_at") or ""))


def settle(root: Path) -> int:
    """End the Manager's open questions that no longer stand."""
    n = 0
    for t, q in questions(root):
        why = _why_over(root, t, q)
        if why is None:
            continue
        with contextlib.suppress(Refused, OSError):  # answered in this moment: nothing to end
            n += tickets.end_manager_question(root, t["id"], q["id"], why[:1].upper() + why[1:] + ".", BY)
    return n


# ---- undo -------------------------------------------------------------------------------------------------


def undo(root: Path, did: str, by: str) -> dict:
    """Take back something the Manager did, while nothing went on from it. Only a person."""
    from orch import managerservice

    if not brake.is_person(by):
        raise Refused("Only a person undoes what the Manager did.")
    if not people.person_may(root, by, "write"):
        raise Refused("You may not change tickets in this workspace. Ask its owner to undo it.")
    rows = managerservice.record(root)
    row = next((d for r in rows for d in r.get("did") or [] if d.get("id") == did and d.get("undo")), None)
    if row is None:
        raise Refused("There is nothing to undo there. See what it did: orch manager record")
    if any(r.get("undone") == did for r in rows):
        raise Refused("This is already undone.")
    t = tickets.load(root, row["ticket"])
    was, back = ("ready", "open") if row["action"] == "ready" else ("open", "dropped")
    changed = "made" in row and _seen(root, t, {}) != row["made"]
    if t.get("status") != was or changed or runs.snapshot(root, t["id"]).held:
        raise Refused("The ticket went on since, so orch leaves it. Change it on the ticket itself.")
    tickets.set_status(root, t["id"], back, by)
    from orch import managerearn

    managerearn.reset(root, str(row.get("task")), row["action"])
    managerservice.note(root, {"why": "you", "undone": did, "text": row["text"], "by": by})
    return row
