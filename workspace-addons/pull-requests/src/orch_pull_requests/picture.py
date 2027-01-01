"""The one answer to "why does this entry wait" in the merge queue (ORCH-4929). Reads only, no GitHub, no AI call.

`picture` joins what the queue knows (queue.json, blocked.json, whether a runner lives) into one row per
unfinished entry. `orch pull-requests queue list`, `--wait` and the Pull requests page show it; the runner holds
entries back by the same block (`block_now`)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from . import store

START_GRACE = 120  # seconds: a pull request that just joined waits for the runner to start, that is no fault
STOPPED = "The merge queue has stopped. Adding a pull request again starts it."
STOPPED_PAGE = "The merge queue has stopped."  # the page has a button below it (ORCH-6915)
BLOCKED = "the merge queue is stopped"  # the start of the why of entries held back by a blocking check
CHECKED, LINE = "being checked", "in line"
DEFAULT_WHY = ("waiting in line", "in the group being checked")  # says no more than its state does
PAUSED, NO_RUNNER, HELD = "paused", "no runner", "blocked"


def names(jobs) -> str:
    """Up to four check names for a sentence."""
    some = sorted(str(j) for j in jobs)
    return ", ".join(some[:4]) + (f" and {len(some) - 4} more" if len(some) > 4 else "")


def block_text(b: dict) -> str:
    """The why of what a blocking check holds back, for the queue list, orch needs and the log (ORCH-3947)."""
    groups = " and ".join(str(g) for g in b.get("groups") or [])
    return (
        f"{BLOCKED}: {names(b.get('checks') or [])} failed in two groups in a row"
        + (f" ({groups})" if groups else "")
        + f"; no new group on {b.get('base')} until a fix merges (orch pull-requests queue add <url> --first)"
    )


def block_now(blocks: list[dict], repo: str, base: str | None, now: float) -> dict | None:
    """The block of this repository and base branch while it holds groups back (not yet time to try one group
    again), else None. An entry kept without its base: any block of its repository."""
    for b in blocks:
        if b["repo"] == repo and (b["base"] == base or not base):
            return b if now < float(b.get("retry_at") or 0) else None
    return None


def since(stamp, now: float) -> float | None:
    """Seconds since a UTC stamp of the queue file, None when it is none."""
    try:
        at = datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None
    return max(0.0, now - at)


def paused_words(root: Path) -> str | None:
    """Core's sentence while `orch pause` is on in this workspace, else None."""
    from orch import brake

    rec = brake.paused(root)
    return brake.paused_words(rec) if rec is not None else None


def _is_fix(root: Path, row: dict) -> bool:
    from .runner import _release_fix

    return bool(row.get("first")) or _release_fix(root, row.get("ticket"))


def why_waits(
    root: Path, row: dict, alive: bool, blocks: list[dict], now: float
) -> tuple[str, str, float | None]:
    """(state, why, tried again at) of one unfinished entry, the worst reason first: no runner lives, a check
    blocks the queue, automation or the entry is paused, else what the runner wrote."""
    why = str(row.get("why") or "")
    if row.get("state") == store.RUNNING:
        return CHECKED, why if alive else STOPPED, None  # nobody looks at its checks now
    if not alive and (since(row.get("added"), now) or 0) >= START_GRACE:
        return NO_RUNNER, STOPPED, None
    held = paused_words(root)
    if held:  # `orch pause`: the runner lives and waits
        return PAUSED, held, None
    b = block_now(blocks, row.get("repo") or "", row.get("base"), now)
    if b is not None and not _is_fix(root, row):  # a fix runs while the block holds the others
        return HELD, _again(block_text(b), float(b["retry_at"]), now), float(b["retry_at"])
    later = float(row.get("not_before") or 0)
    if later > now:
        return PAUSED, _again("" if why.lower() in DEFAULT_WHY else why, later, now), later
    return LINE, why, None


def _again(why: str, at: float, now: float) -> str:
    return f"{why or 'Paused'}; tries again by itself in {max(1, round((at - now) / 60))} min."


def picture(root: Path, alive: bool, rows: list[dict] | None = None, now: float | None = None) -> list[dict]:
    """[{url, state, why, again_at, place, tries, rounds}] of every unfinished entry, in line order. place: its
    place in the line of its repository and base branch, 0 while it is checked. tries: counted tries with
    trouble in this stay; rounds: how often the watcher put this commit in line (both kept in queue.json)."""
    now = time.time() if now is None else now
    rows = store.read(root) if rows is None else rows
    blocks, places, out = store.blocks(root), {}, []
    for r in rows:
        if r.get("state") in store.FINISHED:
            continue
        state, why, again = why_waits(root, r, alive, blocks, now)
        place = 0
        if state != CHECKED:
            line = (r.get("repo"), r.get("base"))
            places[line] = place = places.get(line, 0) + 1
        out.append(
            {
                "url": r["url"],
                "state": state,
                "why": why,
                "again_at": again,
                "place": place,
                "tries": int(r.get("tries") or 0),
                "rounds": int(r.get("rounds") or 0),
            }
        )
    return out
