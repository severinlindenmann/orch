"""ORCH-5761: a switch that is on works by itself. orch's two passes, the helper watcher (`orch run
tend`, which runs the dispatcher) and the Reviewer (`orch review tend`), ran only where a person had set
up a script repeat for each by hand; everywhere else "Start tickets by themselves" and the Reviewer were
on and did nothing.

The Manager's task checks are a third pass (managerservice.py, ORCH-4694): started when a task is due.

Now the background service that keeps time in a workspace asks once a minute (`orch run own-passes --from
<its name>`), and this file decides, without an AI call:

- The watcher runs while `workflow.dispatcher` is on: every WATCHER_EVERY, and at the next minute when a
  ticket can start that no pass tried in that time (a new To do ticket, a place that got free, the next
  one in line: starts are paced, so one pass starts one helper). A ticket tried lately goes behind the
  others, so one whose helper stops early never keeps the rest waiting.
- The Reviewer runs while one of its switches is on (reviewer, auto_reviewer, away, reviewer_answers):
  every REVIEWER_EVERY.
- A switch counts only when a person turned it on on this computer (config.OWN_SWITCHES, ORCH-5821). One that
  came with a copied or cloned workspace starts nothing and is one notice (need).
- Nothing runs while automation is paused or the switch is off. The limits (helpers at once, budget,
  load) stay where they are, in the pass itself (dispatcher.target, runs_live).
- A pass a repeat of this workspace already runs (`--repeat watcher`) is left to that repeat.
- Never two at once: a pass holds its lock while it works and one that cannot have it does nothing. A
  pass ends after PASS_LIMIT, so one that hangs never keeps the next ones away.

The two roles are also tasks on the Manager page (managerroles.py, ORCH-4699). That is the same switch, not
a second runner: these passes stay the only place that runs them, whether the Manager is on or off.

The state is `.orch/run/own-passes.json`: when the service last asked, who it is and which passes a repeat
runs (runs() reads that, for the words next to the switches), and per pass when it last started and ran."""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from pathlib import Path

from orch import brake, config, procs, runs

PASSES = ("watcher", "reviewer", "manager")
WATCHER_EVERY = 5 * 60
REVIEWER_EVERY = 15 * 60
ASKED_FRESH = 10 * 60  # the service asks every minute; one long look of it is no reason to say it stopped
PASS_LIMIT = 15 * 60
OFF_WORDS = (
    "Nothing happens by itself yet: automation is off here. "
    "Turn it on: orch addon add automation, then: orch start"
)
CAME_WORDS = (
    "Nothing happens by itself yet: the switch came with this workspace's files. "
    "A person turns it on here: {}"
)
STOPPED_WORDS = "Nothing happens by itself yet: automation is not running here. Start it: orch start"


def _manager():
    from orch import managerservice  # it reads this module's heartbeat: imported when needed

    return managerservice


def _path(root: Path) -> Path:
    return runs.run_dir(Path(root)) / "own-passes.json"


def _read(root: Path) -> dict:
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _at(row: object) -> float | None:
    at = row.get("at") if isinstance(row, dict) else None
    return float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None


def one(root: Path, name: str, wait: float = 0.0):
    """The lock of one pass: yields False when another process is at that pass (after `wait` seconds)."""
    return procs.file_lock(runs.run_dir(Path(root)) / f"own-{name}.lock", wait)


SWITCHES = {  # the switches of config.OWN_SWITCHES by the name a person reads in Settings, and their pass
    "dispatcher": ("watcher", "Start tickets by themselves"),
    "reviewer": ("reviewer", "Accept small finished work for me"),
    "auto_reviewer": ("reviewer", "Check finished work"),
    "away": ("reviewer", "Away for the night"),
    "reviewer_answers": ("reviewer", "Reviewer answers routine questions"),
}
NEED = "switch:not-here"


def _on(root: Path, name: str) -> list[str]:
    return [k for k in config._switches_on(root) if SWITCHES[k][0] == name]


def wanted(root: Path, name: str) -> bool:
    """A switch of this pass is on, and a person turned on on this computer every one that is (ORCH-5821): one
    that came with the files, such as Away, never works along with the others."""
    if name == "manager":  # its own switch, which counts only as a person set it (config.manager_on)
        if config.manager_on(root):
            return True
        from orch import managercost  # switched off: what it started still counts against the limit

        return managercost.at_work(root)
    on = _on(root, name)
    return bool(on) and set(on) <= set(config.switches_here(root))


def not_here(root: Path) -> list[str]:
    """The settings that are on only because the workspace's files say so (ORCH-5821), named as `orch config
    set` does."""
    on = config._switches_on(root)
    here = config.switches_here(root) if on else []
    return [f"workflow.{k}" for k in on if k not in here]


def _turn_on(keys: list[str]) -> str:
    return " && ".join(f"orch config set {k} on" for k in keys)


def need(root: Path) -> dict | None:
    """The one notice for them on Home and in `orch needs`; only where something here would start them, or it
    would be about nothing."""
    keys = not_here(root)
    if not keys or not runs_here(root):
        return None
    names = " and ".join(f"“{SWITCHES[k.split('.')[1]][1]}”" for k in keys)
    does, it = ("It does", "it") if len(keys) == 1 else ("They do", "them")
    try:  # when the file last changed: a time that stays, not a new one at every look
        at = config.path(root).stat().st_mtime
    except OSError:
        at = time.time()
    return {
        "id": "core:switch",
        "source": "core",
        "kind": NEED,
        "ticket": None,
        "title": f"Turn {it} on here too?",
        "text": f"{names} came turned on with this workspace. "
        f"{does} nothing on this computer until you turn {it} on here.",
        "tone": "warn",
        "since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)),
        "cli": _turn_on(keys),
    }


def asked_at(root: Path) -> float | None:
    """When the service last asked here, or None."""
    return _at(_read(Path(root)).get("asked"))


def by_repeats(root: Path) -> list[str]:
    """The passes a script repeat of this workspace runs, as the service said when it asked last."""
    asked = _read(Path(root)).get("asked")
    names = asked.get("repeats") if isinstance(asked, dict) else None
    return [n for n in names if n in PASSES] if isinstance(names, list) else []


def ran_at(root: Path, name: str) -> float | None:
    """When a whole pass was last made here, whoever made it: orch itself, a repeat or a person."""
    ran = _read(Path(root)).get("ran")
    at = ran.get(name) if isinstance(ran, dict) else None
    return _at({"at": at})


def note_ran(root: Path, name: str) -> None:
    """A whole pass is over. Only for the Manager page; never stops the pass."""
    with contextlib.suppress(OSError):
        runs.run_dir(Path(root)).mkdir(parents=True, exist_ok=True)
        with one(root, "passes", 5.0) as got:
            if not got:
                return
            state = _read(root)
            ran = state.get("ran")
            state["ran"] = {**(ran if isinstance(ran, dict) else {}), name: time.time()}
            runs._atomic(_path(root), json.dumps(state, indent=1) + "\n")


def _startable(root: Path, now: float) -> list[str]:
    """The tickets a watcher pass would start this moment; [] while a limit holds or no place is free."""
    from orch import dispatcher

    return [c["ticket"] for c in dispatcher.run(root, dry_run=True, now=now).get("would") or []]


def _times(row: object) -> dict[str, float]:
    tried = row.get("tried") if isinstance(row, dict) else None
    tried = tried if isinstance(tried, dict) else {}
    return {k: float(v) for k, v in tried.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def tried_lately(root: Path, now: float | None = None) -> dict[str, float]:
    """{ticket: when} the own watcher pass asked to start in the last WATCHER_EVERY seconds."""
    now = time.time() if now is None else now
    return {k: v for k, v in _times(_read(Path(root)).get("watcher")).items() if 0 <= now - v < WATCHER_EVERY}


def _note_tried(root: Path, tids: list[str]) -> None:
    """The pass is over: what it really tried, instead of what it was started for."""
    with one(root, "passes", 5.0) as got:
        state = _read(root)
        row = state.get("watcher")
        if not got or not isinstance(row, dict):  # turned off meanwhile
            return
        row.pop("would", None)
        row["tried"] = {**tried_lately(root), **dict.fromkeys(tids, time.time())}
        runs._atomic(_path(root), json.dumps(state, indent=1) + "\n")


def ask(root: Path, source: str, repeats: tuple[str, ...] = (), now: float | None = None) -> dict:
    """The service asks, once a minute: {"paused": bool, "started": [pass names]}. Starts each pass
    that is due in the background and never waits for it. A start that is not possible now (the computer is
    busy) is asked for again a minute later."""
    root = Path(root)
    now = time.time() if now is None else now
    paused = brake.paused(root) is not None
    started: list[str] = []
    runs.run_dir(root).mkdir(parents=True, exist_ok=True)
    with one(root, "passes", 5.0) as got:
        if not got:  # another ask is at it
            return {"paused": paused, "started": started}
        state = _read(root)
        with contextlib.suppress(OSError):  # the Manager's record of a gap; never stops the other passes
            _manager().beat(root, _at(state.get("asked")), now)
        state["asked"] = {"at": now, "from": source, "repeats": list(repeats)}
        for name in PASSES:
            if not wanted(root, name):
                state.pop(name, None)  # turned on again: due at once
                continue
            if paused or name in repeats:
                continue
            last = _at(state.get(name))
            age = None if last is None or last > now else now - last  # a time in the future is not believed
            due = age is None or age >= (WATCHER_EVERY if name == "watcher" else REVIEWER_EVERY)
            row: dict = {"at": now}
            if name == "manager":  # its tasks have their own times and events
                try:
                    due = _manager().wants_pass(root, now)
                except Exception:  # noqa: BLE001 - one broken look never stops the other passes
                    due = False
            if name == "watcher":
                # "would" stays only when the last pass ended before it could say what it tried: not again
                # every minute then, but at the next full look
                before = state.get(name) if isinstance(state.get(name), dict) else {}
                left = before.get("would") if isinstance(before.get("would"), list) else []
                row["tried"], row["would"] = tried_lately(root, now), _startable(root, now)
                due = due or any(t not in row["tried"] and t not in left for t in row["would"])
            if not due:
                continue
            with contextlib.suppress(OSError):  # a full disk, a link in place of the log: again in a minute
                if _start(root, name):
                    state[name] = row
                    started.append(name)
        runs._atomic(_path(root), json.dumps(state, indent=1) + "\n")
    return {"paused": paused, "started": started}


def _start(root: Path, name: str) -> bool:
    with one(root, name) as free:
        if not free:
            return False  # the last one is still at work
    from orch import resident

    # the last pass's words only, so it never grows; a link in the folder or the file is refused (resident.py)
    with resident._open_log(resident._made_dir(root) / "own-passes.log") as out:
        return procs.background_start(
            root,
            procs.orch_python_argv("run", "own-passes", "--run", name, "--json"),
            cwd=root,
            env={**os.environ, "ORCH_ROOT": str(root)},
            stdout=out,
            stderr=out,
            **procs.background_popen_kwargs(),
        )


def run(root: Path, name: str) -> dict:
    """The background process of one pass. Everything is asked again here: the switch or the pause may have
    changed since it was started."""
    root = Path(root)
    # a helper started here is no background work of orch's: its own commands must not count as such
    os.environ.pop(procs.BG_DEPTH, None)
    if brake.paused(root) is not None or not wanted(root, name):
        return {"pass": name, "ran": False}
    end = threading.Timer(PASS_LIMIT, os._exit, args=(124,))
    end.daemon = True
    end.start()
    try:
        with one(root, name) as got:
            if not got:
                return {"pass": name, "ran": False}
            if name == "manager":
                return {"pass": name, "ran": True, "result": _manager().run(root)}
            if name == "reviewer":
                from orch import reviewer

                return {"pass": name, "ran": True, "result": reviewer.run(root)}
            from orch import runs_live, tend

            res = tend.run(root, alone=True)
            if res.get("busy"):
                return {"pass": name, "ran": False}
            with contextlib.suppress(OSError):
                _note_tried(root, list((res.get("dispatcher") or {}).get("tried") or []))
            with contextlib.suppress(Exception):  # as `orch run tend` does
                runs_live.cleanup(root)
            return {"pass": name, "ran": True, "result": res}
    finally:
        end.cancel()


def runs_here(root: Path, now: float | None = None) -> bool:
    """The service that starts these passes runs in this workspace: it asked lately and is still up."""
    from orch import addons

    asked = _read(Path(root)).get("asked")
    at, now = _at(asked), time.time() if now is None else now
    if at is None or not -ASKED_FRESH < now - at < ASKED_FRESH:
        return False
    try:
        return asked.get("from") in addons._running_here(Path(root))
    except Exception:  # noqa: BLE001 - the list of services cannot be read: the recent question counts
        return True


def missing(root: Path) -> str | None:
    """What a person has to do before a switch that is on does anything, in one sentence; None = nothing."""
    from orch import addons

    if runs_here(root):
        came = not_here(Path(root))
        return CAME_WORDS.format(_turn_on(came)) if came else None
    source = (_read(Path(root)).get("asked") or {}).get("from")
    return STOPPED_WORDS if source and source in addons.active(Path(root)) else OFF_WORDS
