"""Wakes the helper of a stuck pull request wait (ORCH-6171): stuckwait decides what is stuck, this starts the
helper once. No AI call, no GitHub call.

- Only a "conflict" or "checks failed" wait wakes; every other stuck wait is only shown.
- Once per (pull request, head commit, state). The merge queue's and the failed checks watcher's own wake of
  that commit count (note). Waiting again unchanged, or a fourth wake of one pull request: shown, not woken.
- At most MAX_AT_ONCE helpers woken here work at once, and none while other starts wait in line.
- As core's wakes: nothing while automation is paused or the usage limit holds, and a wait that came through
  sync starts nothing. Nor a helper a person stopped, or one that crashed twice.

Every stuck wait that wakes nobody is listed on one row of "Needs you" (card_rows, ORCH-6172). The pass writes
them to shown.json; an old file (no watcher) says nothing.

woken.json in the add-on's folder: {"schema", "prs": {"<owner/name#n>": [{"head", "state", "at", "by",
"ticket"}]}}. state null: every state of that commit. head null: the commit the next look sees.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path

from . import poll, store, stuckwait
from .runner import pr_key

MAX_AT_ONCE = 3
MAX_PER_PR = 3
FORGET_SECS = 30 * 24 * 3600  # a pull request nobody was woken for in this long is forgotten
SCHEMA = "orch.pull-requests-woken/1"
SHOWN_SCHEMA = "orch.pull-requests-shown/1"
SHOWN_SECS = 600  # the watcher writes every minute
TEXT_MAX = 500  # a row's text (contracts/needs.schema.json)
BY = "agent:stuck-wait"
VIA = "stuck-wait"
HERE = "stuck"  # "by" of the wakes made here: only these count against MAX_AT_ONCE
SAID = {
    "draft": "is a draft",
    "not queued": "is not in the merge queue",
    "taken out": "was taken out by hand",
    "conflict": "still has a conflict",
    "checks failed": "still has failed checks",
}
WHY = {"conflict": "has a conflict with its base branch", "checks failed": "has failed checks"}


def _file(root: Path) -> Path:
    return store.folder(root) / "woken.json"


def _read(root: Path) -> dict[str, list[dict]]:
    """{pull request key: its wakes}. No file yet: none. A damaged one is refused: wakes must not repeat."""
    try:
        data = json.loads(_file(root).read_text(encoding="utf-8"))
        if data["schema"] != SCHEMA:
            raise ValueError
        return {k: [e for e in v if isinstance(e, dict)] for k, v in data["prs"].items()}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise store.Refused(
            "The list of woken helpers cannot be read. Delete .orch/addons/pull-requests/woken.json."
        ) from None


def _save(root: Path, path: Path, data: dict) -> None:
    from orch import procs

    d = poll._safe_dir(root, create=True)  # never through a planted link
    fd, tmp = tempfile.mkstemp(dir=d, prefix=f".{path.stem}-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    procs.replace(tmp, path)


def _write(root: Path, prs: dict) -> None:
    _save(root, _file(root), {"schema": SCHEMA, "prs": prs})


def _shown_file(root: Path) -> Path:
    return store.folder(root) / "shown.json"


def _keep_shown(root: Path, rows: list[dict], now: float) -> None:
    if rows or _shown_file(root).exists():
        _save(root, _shown_file(root), {"schema": SHOWN_SCHEMA, "at": now, "rows": rows})


def _shown(root: Path, now: float) -> list[dict]:
    """The waits the last pass left for a person, longest stuck first; none of a ticket that is parked now."""
    from orch import parked

    try:
        data = json.loads(_shown_file(root).read_text(encoding="utf-8"))
        if data["schema"] != SHOWN_SCHEMA or now - data["at"] > SHOWN_SECS or not data["rows"]:
            return []
        rows = sorted(data["rows"], key=lambda r: (r["since"], r["pr"]))
        resting = parked.ids(root)
        return [r for r in rows if r["ticket"] not in resting and r["state"] in SAID]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def card_rows(root: Path, now: float | None = None) -> list[dict]:
    """The one row for all of them (contracts/needs.schema.json); [] when there is none."""
    rows = _shown(root, time.time() if now is None else now)
    if not rows:
        return []
    n = len(rows)
    title = (
        f"{n} pull request will not merge by itself"
        if n == 1
        else f"{n} pull requests will not merge by themselves"
    )
    keys = [r["key"] for r in rows]
    parts = [
        r["key"]
        + (f" (#{r['pr'].rsplit('#', 1)[1]})" if keys.count(r["key"]) > 1 else "")
        + f" {SAID[r['state']]}"
        for r in rows
    ]
    shown = n
    while True:
        more = f", and {n - shown} more" if shown < n else ""
        text = f"{title}: {', '.join(parts[:shown])}{more}."
        if len(text) <= TEXT_MAX or shown == 1:
            break
        shown -= 1
    return [
        {
            "id": "pull-requests:stuck:waits",
            "source": "pull-requests",
            "kind": "pull-requests:stuck",
            "ticket": None,
            "title": title,
            "text": text[:TEXT_MAX],
            "tone": "warn",
            "since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(rows[0]["since"])),
            "actions": [{"label": "Not now", "later": True}],
        }
    ]


def _had(entries: list[dict], head: str | None, state: str | None) -> bool:
    return any(e.get("head") == head and (state is None or e.get("state") in (None, state)) for e in entries)


def note(
    root: Path, url: str, head: str | None, by: str, state: str | None = None, ticket: str | None = None
) -> None:
    """A helper was woken for this pull request at this commit (head None: the one the poll read now)."""
    key, now = pr_key(url), time.time()
    if not key:
        return
    head = head or (poll.fresh(root, now).get(key) or {}).get("head_sha")
    with store.locked(root):
        prs = _read(root)
        entries = prs.setdefault(key, [])
        if head and _had(entries, head, state):
            return  # two wakers told about one failure: one wake
        entries.append({"head": head, "state": state, "at": now, "by": by, "ticket": ticket})
        _write(root, prs)


def woken(root: Path, url: str, head: str, state: str) -> bool:
    """True when this module already woke a helper for this commit and state: no other waker does it again."""
    with contextlib.suppress(store.Refused):
        return _had([e for e in _read(root).get(pr_key(url) or "", []) if e.get("by") == HERE], head, state)
    return False


def _at_work(root: Path, prs: dict) -> set[str]:
    """The tickets woken here whose helper works or waits in line now."""
    from orch import runs, tickets

    out = set()
    for tid in {e.get("ticket") for es in prs.values() for e in es if e.get("by") == HERE}:
        with contextlib.suppress(Exception):
            busy = tickets.load(root, tid).get("status") in ("ready", "active")
            if busy and (runs.held(root, tid) or runs.undelivered(root, tid)):
                out.add(tid)
    return out


def sort(rows: list[dict], prs: dict[str, list[dict]]) -> tuple[list[dict], list[dict]]:
    """(rows to wake, rows to show) of stuckwait's rows. A remembered wake without a commit takes this row's."""
    wake, show = [], []
    for r in rows:
        entries = prs.get(r["pr"], [])
        for e in entries:
            e["head"] = e.get("head") or r["head"]
        fresh = r["act"] == "wake" and len(entries) < MAX_PER_PR and not _had(entries, r["head"], r["state"])
        (wake if fresh else show).append(r if fresh else {**r, "act": "show"})
    return wake, show


def wake_text(rows: list[dict]) -> str:
    """The message for the helper: only orch's own words, the address and the short commit."""
    key = rows[0]["key"]
    out = []
    for r in rows:
        out.append(
            f"The pull requests add-on: {r['url']}, which you wait for, {WHY[r['state']]} at commit "
            f"{str(r['head'])[:7]} and is not in the merge queue. It will not merge by itself."
        )
    out.append("")
    out.append(
        "Fix it (a conflict: merge the base branch into the branch by hand), push, mark it ready, then:"
    )
    out += [f"orch pull-requests queue add {r['url']} --ticket {key}" for r in rows]
    out.append("Held on purpose? Wait on what holds it instead (orch wait).")
    return "\n".join(out)


def _wake(root: Path, tid: str, rows: list[dict]) -> str | None:
    """Wake one ticket's helper for its stuck pull requests; None when it may not start now or no longer
    waits. The wakes are remembered before the start, so a failed start is never tried again."""
    from orch import crashstop, history, runs, runs_live, tend, tickets

    t = tickets.load(root, tid)
    keys = {r["pr"] for r in rows}
    wait = next(
        (w for w in tickets.active_waits(t) if w.get("kind") == "pr" and pr_key(str(w.get("ref"))) in keys),
        None,
    )
    if (
        wait is None
        or runs.held(root, tid)
        or runs_live.person_stopped(root, tid)
        or crashstop.held(root, tid)
    ):
        return None
    if not history.wait_here(root, t, wait):  # ORCH-5175: a wait that came through sync starts nothing
        return None
    if not tickets.wake_wait(root, tid, wait, BY):
        return None
    for r in rows:
        note(root, r["url"], r["head"], HERE, r["state"], tid)
    runs.pending_add(root, tid, BY, "event", wake_text(rows), VIA)
    try:
        return tend.start_again(root, tid, priority="low")
    except Exception as e:  # noqa: BLE001 - the reason goes into the history
        return f"it could not start: {e}"


def run(root: Path, now: float | None = None) -> dict:
    """One pass. {"woke": [ticket key], "show": [stuck waits for a person]}."""
    from orch import brake, crashstop, limitstop, runs_live, tickets

    now = time.time() if now is None else now
    rows = stuckwait.look(root, now)
    with store.locked(root):
        prs = _read(root)
        wake, show = sort(rows, prs)
        kept = {k: v for k, v in prs.items() if v and now - max(e.get("at") or 0 for e in v) < FORGET_SECS}
        if kept or prs:
            _write(root, kept)
    # a helper a person stopped, or one that crashed twice, is never woken: the person sees its wait instead
    halted = {
        r["ticket"]
        for r in wake
        if runs_live.person_stopped(root, r["ticket"]) or crashstop.held(root, r["ticket"])
    }
    show += [{**r, "act": "show"} for r in wake if r["ticket"] in halted]
    wake = [r for r in wake if r["ticket"] not in halted]
    _keep_shown(root, show, now)
    out: dict = {"woke": [], "show": show}
    if not wake or brake.paused(root) is not None or limitstop.active(root, now) is not None:
        return out
    by_ticket: dict[str, list[dict]] = {}
    for r in sorted(wake, key=lambda r: r["since"]):  # the longest stuck first
        by_ticket.setdefault(r["ticket"], []).append(r)
    for tid, mine in by_ticket.items():
        # other waiting starts go first, and a start of ours that waits counts too
        if len(_at_work(root, _read(root))) >= MAX_AT_ONCE or runs_live.waiting_line(root):
            break
        how = _wake(root, tid, mine)
        if how is None:
            continue
        what = "; ".join(f"{r['url']} {WHY[r['state']]}" for r in mine)
        with contextlib.suppress(Exception):
            tickets.note_history(root, tid, BY, f"{what}: started the helper ({how}).")
        out["woke"].append(mine[0]["key"])
    return out
