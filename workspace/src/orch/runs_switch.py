"""A live session's model change, and finding a notice that never arrived (ORCH-6921); used by runs_live.

31 Dec: two helpers stood still for hours. orch typed the model change and the notice one second later; the
notice was lost, and the identical notice of the turn before, still on screen, made it look delivered."""

from __future__ import annotations

import contextlib
import hashlib
import re
import subprocess
import time
from pathlib import Path

from orch import adapters, diag, modelpick, runs, tickets
from orch import runs_live as live

NOT_TAKEN_SECONDS = 120.0  # no prompt hook, the box empty, the screen still: the notice never arrived
NOT_TAKEN_LONG = 240.0  # "working" with no notice out: the same screen this long; inside the five minutes
STILL_LOOK = 10.0  # how often a "working" run with input in line is looked at for an empty, still prompt
MODEL_SWITCH_DELAY = 1.0  # the tool redraws after a model change: the notice waits this long
PICKER_WAIT = 5.0  # the tool's model list must show within this
CLEAR_LOOKS = 5  # looks in a row (PASTE_DELAY apart) with neither list nor question: the change is through


def on_screen(pane: str, line: str) -> int:
    """How often the line stands on the screen (spaces and wrapping apart)."""
    return live._squeeze(pane).count(live._squeeze(line))


def switch_locked(root: Path, rec: dict, line: str) -> None:
    """Under the run lock: change the live session's model. A tool with a model list (adapter
    live.model_pick) takes the choice for this session only, so this computer's default for new sessions
    stays. A list that never shows is closed and the work goes on on the old model, said on the ticket."""
    tid = rec["ticket"]
    to = rec["model_switch"]["to"]
    pick = adapters.load(rec["agent"], root).get("live", {}).get("model_pick")
    if not live._type_line(root, tid, line, live.QUICK):
        return  # nothing went in: the change still waits
    done = True
    if pick:
        try:
            done = _pick_in_list(root, tid, pick, modelpick.LABELS[to])
        except (subprocess.TimeoutExpired, OSError):  # a slow computer: never leave the list open
            done = False
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                live.tmux(root, "send-keys", "-t", live.target(tid), pick["close_press"], timeout=live.QUICK)
    rec.pop("model_switch", None)
    rec.pop("calm", None)
    rec["switched_at"] = time.time()
    if done:
        rec["model"] = to
    runs._write(root, rec)
    if not done:
        with contextlib.suppress(Exception):
            tickets.log(
                root,
                tid,
                f"The model could not be changed to {modelpick.LABELS[to]} in the running session. "
                "The helper goes on; the next start uses the new model.",
                f"agent:{rec['agent']}",
            )


def _pick_in_list(root: Path, tid: str, pick: dict, label: str) -> bool:
    """Walk the tool's model list to the row of `label` and press its "this session only" key. Never presses
    it unless the cursor is seen on that row."""
    row = re.compile(pick["row"].replace("{label}", re.escape(label)))
    any_row = re.compile(pick["cursor_row"])  # any row, whatever its words ("Default (recommended)")
    end = time.monotonic() + PICKER_WAIT
    while True:
        lines = live._pane_text(root, tid).split("\n")
        want = next((n for n, ln in enumerate(lines) if row.match(ln)), None)
        at = next((n for n, ln in enumerate(lines) if any_row.match(ln)), None)
        if want is not None and at is not None:
            break
        if time.monotonic() >= end:
            live.tmux(root, "send-keys", "-t", live.target(tid), pick["close_press"], timeout=live.QUICK)
            return False
        time.sleep(0.2)
    for _ in range(abs(want - at)):
        live.tmux(
            root, "send-keys", "-t", live.target(tid), "Down" if want > at else "Up", timeout=live.QUICK
        )
        time.sleep(live.PASTE_DELAY)
    on = next((ln for ln in live._pane_text(root, tid).split("\n") if row.match(ln)), "")
    if pick["cursor"] not in on:
        live.tmux(root, "send-keys", "-t", live.target(tid), pick["close_press"], timeout=live.QUICK)
        return False
    if (
        live.tmux(
            root, "send-keys", "-t", live.target(tid), pick["this_time_press"], timeout=live.QUICK
        ).returncode
        != 0
    ):
        return False
    return _confirm_switch(root, tid, pick)


def _confirm_switch(root: Path, tid: str, pick: dict) -> bool:
    """After the choice: a conversation with history is asked once more whether to switch. Answer only with
    the cursor seen on "yes"; True once neither the list nor the question shows."""
    end, clear = time.monotonic() + PICKER_WAIT, 0
    while True:
        time.sleep(live.PASTE_DELAY)
        pane = live._pane_text(root, tid)
        if re.search(pick["confirm"], pane):
            live.tmux(root, "send-keys", "-t", live.target(tid), "Enter", timeout=live.QUICK)
            return True
        gone = not re.search(pick["open"], pane)
        clear = clear + 1 if gone else 0
        if clear >= CLEAR_LOOKS:
            return True  # no question came: the lock is not held for the whole wait
        if time.monotonic() >= end:
            if not gone:
                live.tmux(root, "send-keys", "-t", live.target(tid), pick["close_press"], timeout=live.QUICK)
            return gone  # no question came


def model_line(rec: dict, root: Path) -> str | None:
    """The fixed line that switches a live session's model (adapter live.model_line), when a switch waits."""
    to = (rec.get("model_switch") or {}).get("to")
    tmpl = adapters.load(rec["agent"], root).get("live", {}).get("model_line")
    if to not in modelpick.MODELS or not tmpl:
        return None
    return tmpl.replace("{model}", to)


def switch_model(root: Path, tid: str, model: str, by: str, up: bool = True) -> bool:
    """The ticket moved up (or a person chose another model, up=False) while a live session runs: at its
    next turn end orch types the adapter's fixed model line, then the notice for one fixed message saying so
    (the reason stays in the history only: no caller's words go into the session). True when a live session
    will switch; False when none runs or its tool cannot switch (then the next start uses the new model).
    A one-step run cannot switch in the middle of its turn: after a move-up its wrapper takes the next turn
    on the new model (runs.switch_next_turn, ORCH-5710); the answer here stays False."""
    if model not in modelpick.MODELS:
        return False
    if up and runs.switch_next_turn(root, tid, model):
        return False
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec.get("mode") != "live" or not runs.snapshot(root, rec=rec).alive:
            return False
        if not adapters.load(rec["agent"], root).get("live", {}).get("model_line"):
            return False
        rec["model_switch"] = {"to": model, "at": tickets.now()}
        runs._write(root, rec)
    said = "moved up to" if up else "set to"
    text = f"Model {said} {modelpick.LABELS[model]}. Go on with the ticket."
    if model == "fable":
        text += " " + runs.drafts_text(tid)
    live.send(root, tid, by, text)
    return True


def want_model(root: Path, tid: str, model: str) -> bool:
    """ORCH-4588: the Chat's next message asks for another model: a live helper session switches before
    it reads it (the same fixed model line as switch_model), with no notice of its own (the message is the
    input). True when a switch waits; False when none runs, it already runs on that model or its tool cannot
    switch."""
    if model not in modelpick.MODELS:
        return False
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec.get("mode") != "live" or not runs.snapshot(root, rec=rec).alive:
            return False
        if not adapters.load(rec["agent"], root).get("live", {}).get("model_line"):
            return False
        if (rec.get("model_switch") or {}).get("to", rec.get("model")) == model:
            return False
        rec["model_switch"] = {"to": model, "at": tickets.now()}
        runs._write(root, rec)
    return True


def hooked(root: Path, rec: dict) -> bool:
    """The tool says by itself when a prompt went in, so silence means none did."""
    return bool(adapters.load(rec["agent"], root).get("hooks"))


def not_taken(root: Path, rec: dict, s: dict, age: float, quiet: float, dialog: str | None) -> bool:
    if s.get("stale") or s.get("taken") or age < NOT_TAKEN_SECONDS or not hooked(root, rec):
        return False
    if quiet < live.SUBMIT_QUIET_SECONDS:
        return False  # a working tool keeps drawing, its empty box says nothing
    tid = rec["ticket"]
    return bool(runs.undelivered(root, tid)) and (
        live._hold_reason(root, tid, dialog, live._prompt_box(rec["agent"], root)) is None
    )


def idle_if_unchanged(root: Path, seen: dict) -> bool:
    """Set the run idle only if it is still as judged: a prompt that went in meanwhile wins."""
    tid = seen["ticket"]
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec["run"] != seen["run"] or rec.get("live") != seen.get("live") or rec.get("submit"):
            return False
        rec["live"] = {"state": "idle", "since": tickets.now()}
        runs._write(root, rec)
    diag.log("run.live_state", "info", root=root, ticket=tid, run=seen["run"], state="idle", why="still")
    return True


def stands_still(root: Path, rec: dict, memo: dict, t: float) -> bool:
    """A "working" run with input in line whose empty prompt has not changed for NOT_TAKEN_LONG: nothing
    works there (a working tool keeps drawing), and no turn end will come."""
    last = memo.get("still")
    if last and t - last[2] < STILL_LOOK:
        return False
    if not hooked(root, rec) or not live._prompt_box(rec["agent"], root):
        return False
    tid = rec["ticket"]
    if not runs.undelivered(root, tid):
        return False
    digest = hashlib.sha256(live._pane_text(root, tid).encode()).hexdigest()[:16]
    since = last[1] if last and last[0] == digest else t
    memo["still"] = (digest, since, t)
    return t - since >= NOT_TAKEN_LONG and (
        live._hold_reason(root, tid, live._dialog_rule(rec["agent"], root)) is None
    )


def taken(root: Path, tid: str, run: str) -> None:
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if rec and rec["run"] == run and rec.get("submit"):
            rec["submit"] = {**rec["submit"], "taken": True}
            runs._write(root, rec)
