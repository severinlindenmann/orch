"""The Manager as a service (ORCH-4694): switched on or off per workspace, its tasks are checked without AI,
by clock and by event, and every look is on record.

It keeps no clock of its own: it is one of orch's own passes (ownpasses.py). The background service asks
once a minute, `due` says whether a task wants a look, and `run` looks in a background process.

- A task's check is a function here that reads the workspace and says what it found. No command comes from a
  file.
- An event only means "look now": the check reads how things are. A task compares events with the time of its
  own last look, so none is lost while it pauses, and the Manager's own history lines never count.
- One look per task at a time (a lock). A look is marked before its check runs, so one that never ended is
  put on record as failed.
- The switch is `[manager] on` in .orch/config.toml. What it saw is this computer's, in .orch/run/manager/:
  state.json and record.jsonl.
- Stopped: the service's once-a-minute question is the heartbeat (own-passes.json). No question, or a task
  long overdue although the service asks, is "stopped since"."""

from __future__ import annotations

import contextlib
import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from orch import brake, config, managerparts, managerroles, ownpasses, procs, runs, tickets

BY = "orch:manager"  # who writes the Manager's own history lines: they never wake it
PAUSE_BETWEEN = 5 * 60  # an event brings a task's next look at the earliest this long after its last one
LATE = 10 * 60  # no question from the service, or a task this far overdue: stopped
EVENT_WINDOW = 7 * 24 * 3600  # events older than this are never looked for (the activity reader's limit)
KEEP_LINES = 5000
FOUND_MAX = 50


def _open_questions(root: Path, now: float) -> list[tuple[str, str]]:
    """The sample task: every question that waits for an answer."""
    out = []
    for t in tickets.list_all(root):
        if t.get("status") in ("done", "dropped"):
            continue
        for q in t.get("questions") or []:
            if not isinstance(q, dict) or q.get("answer") is not None or q.get("taken_back"):
                continue
            if q.get("asked_by") == BY:
                continue  # its own question is not news to it
            text = " ".join(str(q.get("text") or "").split())[:120]
            out.append(
                (f"{t['id']}:{q.get('id')}", f"{t.get('key') or t['id']} waits for your answer: {text}")
            )
    return out


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    every: int  # minutes between two looks by the clock
    on: tuple[str, ...]  # event kinds of the activity stream (feed.KINDS) that bring a look sooner
    check: Callable[[Path, float], list[tuple[str, str]]]  # [(key of the thing, one line about it)]
    # what it wants done about what it found, as wishes orch decides on (managerrights.handle)
    want: Callable[[Path, float, list[tuple[str, str]]], list[dict]] | None = None
    # needs judgement: a new finding starts one short AI run (managerruns), told `brief` and `facts`
    judge: bool = False
    brief: str = ""
    facts: Callable[[Path], list[str]] | None = None
    own_words: bool = False  # what it finds outside tickets is this computer's own, never someone's words
    does: str = ""  # one plain sentence for the page
    may: str | Callable[[Path], str] = "tell"  # its level until the owner sets one (managerrights.LEVELS)
    levels: tuple[str, ...] | None = None  # the levels it can have; None: all it makes sense for
    # a job that had a switch before (managerparts): that switch on is Alone
    own: Callable[[Path], bool] | None = None
    set_own: Callable[..., None] | None = None  # (root, on=, by=)
    # the action that Alone covers while the owner did not set the task itself to Alone (managerrights._may)
    job: str = ""
    # a role with a pass of its own (ownpasses.PASSES), which runs it whether the Manager is on or off: the
    # Manager never looks at it, and its switch is all there is to set (managerroles)
    runs: str = ""
    # a task of the owner's own (managertasks): its time in words, the model, what to call once its run is
    # done, what "Look now" finds, and that its run may tell the person something
    when_words: str = ""
    model: str = ""
    done: Callable[[Path, float], None] | None = None
    asked: Callable[[Path, float], list[tuple[str, str]]] | None = None
    tells: bool = False


def _role(name: str, title: str, every: int, does: str) -> Task:
    return Task(
        managerroles.TASK[name],
        title,
        every // 60,
        (),
        lambda root, now: [],
        does=does,
        may="off",
        levels=("off", "alone"),
        own=partial(managerroles.on, name=name),
        set_own=partial(managerroles.switch, name=name),
        runs=name,
    )


def _low_check(root: Path, now: float) -> list[tuple[str, str]]:
    from orch import managerruns

    return managerruns.low_check(root, now)


def _low_facts(root: Path) -> list[str]:
    from orch import managerruns

    return managerruns.low_facts(root)


def _low_may(root: Path) -> str:
    """The owner set workflow.ready_low: it moves tickets by itself today and keeps that (job: ready)."""
    return "alone" if config.ready_low(root) else "ask"


def set_watchdog(root: Path, on: bool, by: str) -> None:
    """The one way to the switch, from `orch config set` too. On is Alone for the Manager's task, so only the
    owner turns it on; anyone turns it off."""
    from orch import managerrights

    if on:
        managerrights.owner_only(root, by)
    config.set_watchdog(root, on)
    if not on:
        drop_waiting(root)


TASKS = {
    t.id: t
    for t in (
        Task(
            "questions",
            "Questions that wait",
            60,
            ("question",),
            _open_questions,
            does="Lists the questions of your tickets that wait for an answer. It only tells you.",
        ),
        Task(
            "low",
            "Ready work runs low",
            60,
            ("state",),
            _low_check,
            want=managerparts.low_want,
            judge=True,
            brief="Pick the Backlog tickets that should be worked on next and move them to To do "
            "(action ready): the most useful first, none that waits for something else, at most 5.",
            facts=_low_facts,
            own_words=True,  # it lists no ticket from outside
            does="While tickets start by themselves: when fewer than 3 are ready, it picks the next "
            "ones from the Backlog.",
            may=_low_may,
            job="ready",
        ),
        Task(
            "account",
            "Helpers held up by the account question",
            10,
            (),
            managerparts.account_check,
            want=managerparts.on_ticket("account", "The subscription was switched while it worked."),
            does="After a switch to another subscription a helper can stop at a question about accounts. "
            "It answers it, so that the helper goes on with the subscription in use.",
            may="alone",
            job="account",
        ),
        Task(
            "git",
            "Git steps that hang",
            10,
            (),
            managerparts.git_check,
            want=managerparts.on_ticket("git", "It runs for more than 20 minutes and holds up its helper."),
            does="Stops a git step that a helper's own tool started and that runs for more than 20 minutes.",
            may="alone",
            job="git",
        ),
        Task(
            "watchdog",
            "Something orch needs fails",
            10,
            (),
            managerparts.watchdog_check,
            want=managerparts.watchdog_want,
            own_words=True,
            does="Looks for a server that does not answer, a background part that stopped or checks that "
            "fail, twice in a row. Then it opens one ticket with a helper on it.",
            own=config.watchdog_on,
            set_own=set_watchdog,
            job="watchdog",
        ),
        _role(
            "watcher",
            "Helper watcher",
            ownpasses.WATCHER_EVERY,
            "Starts the tickets that are ready, reminds a helper that stopped, starts it fresh when that "
            "does not help and ends sessions that are finished. It uses no AI itself and goes on while the "
            "Manager is off.",
        ),
        _role(
            "reviewer",
            "Reviewer",
            ownpasses.REVIEWER_EVERY,
            "Checks finished work in Review and accepts it for you, sends it back or leaves it to you, as "
            "you set it in Settings. It goes on while the Manager is off.",
        ),
    )
}


def tasks(root: Path) -> dict[str, Task]:
    """Every task here: orch's own, the owner's, and those of the add-ons that are on."""
    from orch import managertasks

    return {**TASKS, **{t.id: t for t in (*managertasks.tasks(root), *managerparts.addon_tasks(root))}}


def find(root: Path, tid: object) -> Task | None:
    """One task; the others are asked only for an id that is not orch's own."""
    from orch import managertasks

    if not isinstance(tid, str):
        return None
    if tid in TASKS:
        return TASKS[tid]
    mine = managertasks.tasks(root) if tid.startswith(managertasks.PREFIX) else managerparts.addon_tasks(root)
    return next((t for t in mine if t.id == tid), None)


# ---- files ------------------------------------------------------------------------------------------------


def _dir(root: Path) -> Path:
    return runs.run_dir(Path(root)) / "manager"


def _lock(root: Path, name: str, wait: float):
    return procs.file_lock(_dir(root) / f"{name}.lock", wait)


def _state(root: Path) -> dict:
    try:
        data = json.loads((_dir(root) / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@contextlib.contextmanager
def _change(root: Path):
    """The state for one change, saved when the block ends; the record is written under the same lock."""
    with _lock(root, "state", 10.0) as got:
        if not got:
            raise OSError("The Manager's files are busy; try again in a moment.")
        state = _state(root)
        yield state
        runs._atomic(_dir(root) / "state.json", json.dumps(state, indent=1) + "\n")


def _task_row(state: dict, tid: str) -> dict:
    rows = state.get("tasks")
    if not isinstance(rows, dict):
        rows = state["tasks"] = {}
    row = rows.get(tid)
    if not isinstance(row, dict):
        row = rows[tid] = {}
    return row


def _num(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(text) -> float:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _clock(at: float, now: float) -> str:
    """A time as a person reads it, in this computer's time: 14:02, or with the day when it is not today."""
    then = datetime.fromtimestamp(at)
    today = then.date() == datetime.fromtimestamp(now).date()
    return then.strftime("%H:%M" if today else "%d %b %H:%M")


def record(root: Path, limit: int | None = None) -> list[dict]:
    """What was looked at, oldest first; a broken line is left out."""
    try:
        lines = (_dir(root) / "record.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict):
                out.append(row)
    return out if limit is None else out[-limit:] if limit > 0 else []


def _write(root: Path, row: dict) -> None:
    """One more line on record (the caller holds the state lock); the oldest leave when it grows too long."""
    path = _dir(root) / "record.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    lines.append(json.dumps(row, ensure_ascii=False))
    runs._atomic(path, "\n".join(lines[-KEEP_LINES:]) + "\n")


def note(root: Path, row: dict, now: float | None = None) -> None:
    """One more line on record, now."""
    with _change(root):
        _write(root, {"at": _iso(time.time() if now is None else now), **row})


# ---- the switch -------------------------------------------------------------------------------------------


def is_on(root: Path) -> bool:
    return config.manager_on(root)


def turned_on(root: Path) -> bool:
    """A person turned it on and no command turned it off since. With `on = false` written into the file by
    hand it does nothing, but what it holds back stays held: off gives some jobs more rights."""
    return config.person_set(root, "manager", "on") is True


def switch(root: Path, value: bool, by: str, now: float | None = None) -> dict:
    """Turn the Manager on or off here. Only a person turns it on, or off where that
    lets a job do more by itself. Turning it off also ends its session."""
    now = time.time() if now is None else now
    if value and not brake.is_person(by):
        raise tickets.Refused(
            "Only a person turns the Manager on. Ask them with a card they run in one click: "
            'orch ask <ticket> "Turn on the Manager?" --run "orch manager on"'
        )
    if not value and not brake.is_person(by) and managerparts.looser_when_off(root):
        raise tickets.Refused(
            "Only a person turns the Manager off here: a job it holds back would run by itself again. "
            "Stop all automation instead: orch pause"
        )
    was = is_on(root)
    if not value and not was and config.person_set(root, "manager", "on") is True:
        config.set_manager(root, False)  # off by hand in the file before: now a person's on is over too
    session = False
    if value != was:
        if not value:  # first: whatever happens to the files below, its session is not left open
            from orch import manager

            session = manager.stop(root)["stopped"]
        with _change(root) as state:  # the files are ours before the switch moves: never half done
            config.set_manager(root, value)
            state.clear()  # nothing from before counts: every task is due, no old event is replayed
            if value:
                state["on_since"] = now
            _write(
                root,
                {
                    "at": _iso(now),
                    "why": "you" if brake.is_person(by) else "helper",
                    "switch": "on" if value else "off",
                    "by": by,
                },
            )
        if not value:
            from orch import managerrights

            drop_waiting(root)
            managerrights.settle(root)  # nothing it asked stands any more
    return {"on": value, "changed": value != was, "session_stopped": session}


def over(root: Path, task: object) -> str | None:
    """Why nothing of this task may happen now, or None."""
    from orch import managerrights

    if brake.paused(root) is not None:
        return "automation is paused"
    if not is_on(root):
        return "the Manager is off"
    return "this task is off" if managerrights.level(root, task) == "off" else None


def start_over(root: Path, tid: str, by: str) -> str | None:
    """Why a helper the Manager (or the watchdog, one of its tasks) wanted on this ticket may not begin now,
    or None. Asked when it would begin: a start can wait in line for hours."""
    from orch import managercost, managerrights, watchdog

    own = by == watchdog.BY and not is_on(root)  # it goes by its own switch
    if own and (brake.paused(root) is not None or not config.watchdog_on(root)):
        return "the watchdog is off or automation is paused"
    if own and not turned_on(root):
        return None
    row = (managercost._read(root) or {"helpers": {}})["helpers"].get(tid)
    if row is None:
        return "its cost cannot be counted"
    task = row.get("for") or row.get("task")
    if not own and (why := over(root, task)) is not None:
        return why
    state = managercost.today(root)["state"]
    asked = row.get("asked") is True  # a person said yes to this very start, not to one before it
    if state == "full" or (state == "off" and not asked):
        return (
            "the Manager's limit for today is reached"
            if state == "full"
            else "the Manager has no limit a day"
        )
    from orch import managerearn

    known = find(root, task)
    level = "off" if known is None else managerrights.level(root, known)
    alone = level == "alone"
    if by != watchdog.BY:  # a start is no older switch's job: the owner set the task itself to Alone
        alone = alone and managerrights.given_alone(root, known)
        # or allowed this one action after enough yes answers (ORCH-4700)
        alone = alone or (level == "ask" and managerearn.granted(root, known.id, "start"))
    if not asked and not alone:
        return "this task no longer acts by itself"
    return None


def leave_if_over(root: Path, tid: str) -> bool:
    """The Manager's own start that waits in line on this ticket leaves it when it may not begin any more. A
    start that anyone else asked for too stays."""
    from orch import managercost, runs_live

    items = [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"]
    if not items or not all(i.get("own") in runs_live.MANAGED for i in items):
        return False
    if (why := start_over(root, tid, items[0]["own"])) is None or not runs_live.leave_line(root, tid):
        return False
    managercost.release(root, tid)
    with contextlib.suppress(tickets.Refused, OSError):
        tickets.log(root, tid, f"The helper no longer waits in line: {why}.", BY)
    return True


def drop_waiting(root: Path) -> list[str]:
    """Something was turned off, paused or lowered: the Manager's starts that wait in line and may not begin
    any more leave it. One that fails is asked again when it would begin (runs_live.start_waiting)."""
    from orch import runs_live

    out = []
    for tid, _, _ in runs_live._queued(root):
        with contextlib.suppress(Exception):
            if leave_if_over(root, tid):
                out.append(tid)
    return out


def _since(root: Path, state: dict, now: float) -> float:
    """When it was switched on here; a switch made by hand in the file counts from when it is first seen."""
    since = _num(state.get("on_since"))
    if since:
        return since
    with _change(root) as fresh:
        return fresh.setdefault("on_since", now)


# ---- due and looking --------------------------------------------------------------------------------------


def _events(root: Path, task: Task, row: dict, on_since: float, now: float) -> list[str]:
    """The ids of the task's events since its last look that this look has not seen."""
    from orch import feed

    since = max(_num(row.get("looked")) or on_since, now - EVENT_WINDOW)
    since = math.floor(since)  # history times have whole seconds
    seen = set(row.get("seen") or [])
    found = feed.changes(root, datetime.fromtimestamp(since, UTC), skip_by=BY)
    return [e["id"] for e in found if e["kind"] in task.on and e["id"] not in seen]


def _on_tasks(root: Path) -> list[Task]:
    from orch import managerrights

    return [t for t in tasks(root).values() if not t.runs and managerrights.level(root, t) != "off"]


def _outside(root: Path, task: Task, found: list[tuple[str, str]]) -> bool:
    """The look read words from outside: a ticket (its id is the start of the key) that carries some, or
    anything else, unless the task says that it is this computer's own."""
    from orch import managerrights

    for tid in {str(k).split(":")[0] for k, _ in found}:
        if tid.startswith("t_"):
            try:
                if managerrights.from_outside(root, tickets.load(root, tid)):
                    return True
            except (tickets.Refused, OSError, ValueError):
                return True
        elif not task.own_words:
            return True
    return False


def due(root: Path, now: float | None = None) -> list[tuple[str, str]]:
    """[(task id, "clock" | "event")] that want a look now, the one looked at longest ago first."""
    root = Path(root)
    if not is_on(root):
        return []
    now = time.time() if now is None else now
    state = _state(root)
    on_since = _since(root, state, now)
    out = []
    for task in _on_tasks(root):
        row = (state.get("tasks") or {}).get(task.id) or {}
        looked = _num(row.get("looked"))
        if not looked or looked > now or now - looked >= task.every * 60:  # a future time is not believed
            out.append((looked, task.id, "clock"))
        elif task.on and now - looked >= PAUSE_BETWEEN and _events(root, task, row, on_since, now):
            out.append((looked, task.id, "event"))
    return [(tid, why) for _, tid, why in sorted(out)]


WATCH_EVERY = 5 * 60  # while helpers it started are at work: is the limit still kept


def wants_pass(root: Path, now: float | None = None) -> bool:
    """A task is due, or helpers it started are at work and nobody looked at the limit lately."""
    from orch import managercost

    now = time.time() if now is None else now
    if due(root, now):
        return True
    held = _num(_state(root).get("held_at"))
    # switched off too: what it started still counts against the limit
    return not 0 <= now - held < WATCH_EVERY and managercost.at_work(root)


def look(root: Path, tid: str, why: str, now: float | None = None) -> dict | None:
    """One look of one task, on record; None when another look of it is at work or the Manager is off."""
    root = Path(root)
    task = find(root, tid)
    if task is None:
        raise tickets.Refused(f"The Manager has no task {tid}. See them with: orch manager tasks")
    if task.runs:
        raise tickets.Refused(
            f"“{task.title}” works by itself every {task.every} minutes. "
            "Turn it on or off: orch manager may " + task.id + " alone"
        )
    now = time.time() if now is None else now
    with _lock(root, f"task-{tid}", 0.0) as free:
        if not free or not is_on(root):
            return None
        state = _state(root)
        on_since = _since(root, state, now)
        row = (state.get("tasks") or {}).get(tid) or {}
        _note_dead(root, tid)
        seen = _events(root, task, row, on_since, now) if task.on else []
        with _change(root) as state:
            row = _task_row(state, tid)
            row["looked"], row["seen"] = now, seen  # before the check: one that hangs goes last next time
            row["running"] = {"at": now, "why": why}
        entry: dict = {
            "at": _iso(now),
            "task": tid,
            "why": why,
            "found": [],
            "new": [],
            "did": [],
            "ok": True,
        }
        try:
            ask = task.asked if why == "you" and task.asked else task.check
            found = ask(root, now)
        except Exception as error:  # noqa: BLE001 - a check that fails is a look on record, never a dead pass
            entry["ok"], entry["error"] = (
                False,
                f"{type(error).__name__}: {' '.join(str(error).split())}"[:300],
            )
            found = None
        if found is not None:
            entry["outside"] = _outside(root, task, found)
            _want(root, task, found, entry, now, row)
        with _change(root) as state:
            row = _task_row(state, tid)
            row.pop("running", None)
            if found is not None:
                before = set(row.get("keys") or [])
                row["keys"] = [k for k, _ in found]
                row["ok_at"] = now
                entry["found"] = [line for _, line in found][:FOUND_MAX]
                entry["new"] = [line for k, line in found if k not in before][:FOUND_MAX]
                entry["count"] = len(found)
            _write(root, entry)
        return entry


def _want(root: Path, task: Task, found: list[tuple[str, str]], entry: dict, now: float, row: dict) -> None:
    """Hand in what the task wants done; orch decides (managerrights). A failure goes on record."""
    from orch import managerrights, managerruns

    level = managerrights.level(root, task)
    if not found or level == "off":
        return
    try:
        # what it would do is said once, not at every look
        told = set(row.get("keys") or []) if level == "tell" else set()
        fresh = [f for f in found if f[0] not in told]
        wishes = task.want(root, now, fresh or found) if task.want else None  # None: it leaves this to the AI
        if wishes and not fresh:
            wishes = []
        if task.judge and wishes is None:
            keys = [k for k, _ in found]
            if (why := managerruns.wanted(root, row, keys, now)) is not None:
                entry["no_ai"] = why
            else:
                with _change(root) as state:
                    old = _task_row(state, task.id).get("judged") or {}
                    kept = {k: at for k, at in old.items() if 0 <= now - at < managerruns.AGAIN}
                    _task_row(state, task.id)["judged"] = {**kept, **dict.fromkeys(keys, now)}
                ran = managerruns.judge(root, task, found, entry["outside"])
                ran["wishes"] = [w for w in ran["wishes"] if not managerrights.own_job(w)]
                entry["outside"] = ran["outside"]
                entry["ai"] = {k: v for k, v in ran.items() if k not in ("wishes", "outside")}
                wishes = ran["wishes"]
                if task.done and "error" not in ran and "stopped" not in ran:
                    task.done(root, now)
        entry["did"] = managerrights.handle(root, task.id, wishes or [], outside=entry["outside"])
    except Exception as error:  # noqa: BLE001 - the look itself worked
        entry["error"] = f"{type(error).__name__}: {' '.join(str(error).split())}"[:300]


def _note_dead(root: Path, tid: str) -> None:
    """The caller holds the task's lock, so a look still marked as running never ended."""
    if not ((_state(root).get("tasks") or {}).get(tid) or {}).get("running"):
        return
    with _change(root) as state:
        mark = _task_row(state, tid).pop("running", None)
        if isinstance(mark, dict):
            _write(
                root,
                {
                    "at": _iso(_num(mark.get("at"))),
                    "task": tid,
                    "why": mark.get("why"),
                    "found": [],
                    "new": [],
                    "did": [],
                    "ok": False,
                    "error": "This look did not end.",
                },
            )


def run(root: Path, now: float | None = None) -> dict:
    """The Manager's own pass: every due task, one after the other. The switch and the pause are asked again
    before each."""
    from orch import managercost, managerrights

    looks = []
    if is_on(root) and brake.paused(root) is None:
        managerrights.settle(root)
    if brake.paused(root) is None and (is_on(root) or managercost.at_work(root)):
        managercost.hold(root)
        with _change(root) as state:
            state["held_at"] = time.time() if now is None else now
    for tid, why in due(root, now):
        if brake.paused(root) is not None:
            break
        if (entry := look(root, tid, why, now)) is not None:
            looks.append(entry)
    if looks:
        managercost.hold(root)  # the last run may have reached it
    return {"looks": looks}


# ---- stopped ----------------------------------------------------------------------------------------------


def beat(root: Path, asked_before: float | None, now: float) -> None:
    """The service asked (ownpasses). After a gap, the record says from when to when nothing was looked at."""
    root = Path(root)
    if not is_on(root):
        return
    state = _state(root)
    start = max(asked_before or 0.0, _num(state.get("on_since")) or now)
    if now - start <= LATE:
        return
    with _change(root) as state:
        state["back_at"] = now
        _write(root, {"at": _iso(now), "why": "clock", "gap_from": _iso(start), "gap_to": _iso(now)})


def status(root: Path, now: float | None = None) -> dict:
    """{"on", "state": off|running|paused|stopped, "since" (of that state), "words"}."""
    root = Path(root)
    now = time.time() if now is None else now
    if not is_on(root):
        words = "The Manager is off."
        if config.file_switch(root, "manager", "on", False):  # written by hand, or it came with the folder
            words += " Its settings file says on, but only a person turns it on here: orch manager on"
        elif turned_on(root):
            words += " Only its settings file says so: what it holds back stays so until orch manager off"
        return {"on": False, "state": "off", "since": None, "words": words}
    state = _state(root)
    on_since = _since(root, state, now)
    asked = ownpasses.asked_at(root)

    def out(kind: str, since: float, words: str, **more) -> dict:
        return {"on": True, "state": kind, "since": _iso(since), "words": words, **more}

    if (rec := brake.paused(root)) is not None:
        at = _epoch(rec.get("at")) or now
        return out("paused", at, f"The Manager is paused since {_clock(at, now)}. Go on with: orch resume")
    start = "Start it: orch start"
    heard = asked if asked and asked >= on_since else None
    if now - (heard or on_since) > LATE:
        at = heard or on_since
        return out(
            "stopped", at, f"The Manager stopped: nothing runs since {_clock(at, now)}. {start}", fix="start"
        )
    if heard:  # the service asks: is every task looked at in time?
        resumed = brake.resumed(root, now) or {}
        base = max(on_since, _num(state.get("back_at")), _epoch(resumed.get("at")))
        for task in _on_tasks(root):
            row = (state.get("tasks") or {}).get(task.id) or {}
            done = _num(row.get("ok_at"))
            if now - max(done, base) > task.every * 60 + LATE:
                at = done or on_since
                return out(
                    "stopped",
                    at,
                    f"The Manager stopped: no look at “{task.title}” worked since {_clock(at, now)}. "
                    "See why: orch manager record",
                    fix=task.id,
                )
        return out("running", on_since, "The Manager is on.")
    words = ownpasses.missing(root)
    return out("running", on_since, "The Manager is on." + (f" {words}" if words else ""))
