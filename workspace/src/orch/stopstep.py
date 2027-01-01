"""Stop what a helper does right now, and leave it ready for the next message (`orch run interrupt`, the Stop
of every message box, ORCH-6911).

A live session gets its tool's own stop key (runs_live.interrupt). The tool sends no end-of-turn signal for a
turn a person stopped, so orch looks at the screen itself: once it stands still at an empty prompt the helper
is free, else it would read as working for good and the next message would never go in. A person stopped it,
so the watcher does not send it on (`by_person`, tend) until it gets something new to do.

A helper that has no step to stop alone ends instead: one that works one turn at a time (that turn is the
whole answer), one that is still starting, one whose task just went in unread, or a tool with no stop key. The
conversation stays on the ticket and the next message starts it again. A claim made by hand stays as it is."""

from __future__ import annotations

import contextlib
import time
from pathlib import Path

from orch import adapters, runs, runs_live

SETTLE_SECONDS = 6.0  # the longest look at the screen after the stop key
STILL_SECONDS = 1.5  # a tool at work redraws its clock every second: this long unchanged is at rest
LOOK_EVERY = 0.25
CLEAR_LINE = "C-u"
CLEAR_MOST = 3


def stop(root: Path, tid: str) -> str | None:
    """'step': the step stopped, the session stays. 'ended': the run ended, a message starts it again.
    None: nothing runs."""
    rec = runs.read(root, tid)
    if not rec:
        return "step" if runs_live.interrupt(root, tid) else None
    if rec.get("mode") == "live" and not runs_live.session_exists(root, tid):
        return None
    if rec.get("mode") == "live" and _one_step(root, rec):
        if not runs_live.interrupt(root, tid):
            return None
        if (rec.get("live") or {}).get("state") != "idle":
            _settle(root, rec)
        return "step"
    if runs.is_hand(rec) or not runs.snapshot(root, rec=rec).alive:
        return None
    return "ended" if runs_live.stop(root, tid, hold=True, run=rec["run"]) else None


def by_person(rec: dict) -> bool:
    """The idle this run is in now began with a person's stop."""
    live = rec.get("live") or {}
    since = live.get("since")
    return live.get("state") == "idle" and bool(since) and rec.get("stopped_since") == since


def stopped_at(root: Path, tid: str) -> str | None:
    """When a person stopped this helper, while nothing new began since. None: it works, or nobody did."""
    rec = runs.read(root, tid)
    if rec:
        return rec["stopped_since"] if by_person(rec) else None
    if not runs_live.person_stopped(root, tid):
        return None
    with contextlib.suppress(OSError):
        return runs._iso(runs_live._held_path(root, tid).stat().st_mtime)
    return None


def _one_step(root: Path, rec: dict) -> bool:
    """The stop key reaches what the person means: the tool has one, is up, and read its task (`submit`: orch
    typed a notice that was not taken yet, the wrapper would press Enter for it again)."""
    if (rec.get("live") or {}).get("state", "starting") == "starting" or rec.get("submit"):
        return False
    return bool((adapters.load(rec["agent"], root).get("live") or {}).get("interrupt_keys"))


def _settle(root: Path, rec: dict) -> bool:
    """Wait until the screen stands still at an empty prompt, then say idle as the tool's own signal would.
    False: not seen in time (the helper still reads as working, and Stop can be pressed again)."""
    tid, run = rec["ticket"], rec["run"]
    dialog = runs_live._dialog_rule(rec["agent"], root)
    boxed = runs_live._prompt_box(rec["agent"], root)
    end = time.monotonic() + SETTLE_SECONDS
    last, since, cleared = None, time.monotonic(), 0
    while time.monotonic() < end:
        now = runs.read(root, tid)
        if not now or now["run"] != run:
            return False
        if (now.get("live") or {}).get("state") == "idle":
            return _mark(root, tid, run)  # the tool said so itself
        pane = runs_live._pane_text(root, tid)
        if not pane or pane != last:
            last, since = pane, time.monotonic()
        elif time.monotonic() - since >= STILL_SECONDS:
            why = runs_live._hold_reason(root, tid, dialog, boxed)
            if why is None:
                runs_live.event(root, "idle", run, tid, None)
                return _mark(root, tid, run)
            if why == "text" and cleared < CLEAR_MOST and _own_line(root, tid, dialog):
                # stopped before its first word, the tool puts the last input back into its box: orch's own
                # notice, never a person's text
                runs_live.tmux(root, "send-keys", "-t", runs_live.target(tid), CLEAR_LINE)
                cleared += 1
        time.sleep(LOOK_EVERY)
    return False


def _own_line(root: Path, tid: str, dialog: str | None) -> bool:
    return any(
        runs_live._look(root, tid, runs_live.notice_line(tid, first), dialog)[0] is True
        for first in (True, False)
    )


def _mark(root: Path, tid: str, run: str) -> bool:
    """Note that a person stopped it. Input that waited may have gone in already: then it works again."""
    with contextlib.suppress(OSError), runs.locked(root, tid):
        rec = runs.read(root, tid)
        if rec and rec["run"] == run and (rec.get("live") or {}).get("state") == "idle":
            rec["stopped_since"] = rec["live"]["since"]
            runs._write(root, rec)
    return True
