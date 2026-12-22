"""Does the merge queue stand still? (ORCH-4920) One answer, read by Home (its row in Blocked now and the Health
card), the watchdog ([[watch]] in orch-addon.toml), the daily summary and `orch status`. Reads the queue's own file.

It stands when pull requests wait and nothing was merged for QUEUE_AFTER, counted as `queue audit` counts it
(audit.stood_still): from the last merge, or from when the line last filled up. A pull request that only waits for
its security review waits for a person, not for the queue.
"""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime
from pathlib import Path

from . import audit, store

QUEUE_AFTER = 90  # minutes, fixed (R4.4)
START = datetime(2020, 1, 1, tzinfo=UTC)
FOR_REVIEW = "waits for its security review"  # runner.security_hold


def _open(r: dict) -> bool:
    return r.get("state") not in store.FINISHED


def _longest(rows: list[dict], at: datetime) -> float:
    return max(((at - t).total_seconds() for t in (audit._t(r.get("added")) for r in rows) if t), default=0.0)


def _merges(rows: list[dict]) -> list[datetime]:
    return [t for t in (audit._t(r.get("ended")) for r in rows if r.get("state") == store.MERGED) if t]


def _standing(rows: list[dict], at: datetime) -> datetime | None:
    """Since when these pull requests of one branch stand, None while they move."""
    able = [r for r in rows if not (_open(r) and str(r.get("why") or "").startswith(FOR_REVIEW))]
    if not any(map(_open, able)):
        return None
    last = (audit.stood_still(able, _merges(rows), START, at) or [None])[-1]
    return last["start"] if last and last["end"] == at and last["minutes"] >= QUEUE_AFTER else None


def look(root: Path, now: float | None = None) -> dict:
    """{"waiting": n, "longest": seconds, "merged": seconds since the last merge or None, "stands": [{"repo", "base",
    "since", "title", "text"}]}, the longest standstill first."""
    from orch.standstill import words

    from .view import _finished_groups

    at = datetime.fromtimestamp(int(time.time() if now is None else now), UTC)
    rows = store.read(root)
    line = [r for r in rows if _open(r)]
    branches = sorted({(str(r.get("repo") or ""), str(r.get("base") or "")) for r in line})
    stands = []
    for repo, base in branches:
        mine = [r for r in rows if (str(r.get("repo") or ""), str(r.get("base") or "")) == (repo, base)]
        since = _standing(mine, at)
        if since is None:
            continue
        wait = [r for r in mine if _open(r)]
        n, longest = len(wait), words(_longest(wait, at))
        facts = (
            [f"{n} pull requests wait", f"the longest for {longest}"]
            if n > 1
            else [f"1 pull request waits for {longest}"]
        )
        back = sum(1 for g in _finished_groups(mine) if g["ended"] > since.timestamp())
        if back:
            facts.append(
                "the last group was sent back" if back == 1 else f"the last {back} groups were sent back"
            )
        name = "The merge queue" + (f" of {repo.rsplit('/', 1)[-1]}" if len(branches) > 1 else "")
        stands.append(
            {
                "repo": repo,
                "base": base,
                "since": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "title": f"{name} has merged nothing for {words((at - since).total_seconds())}.",
                "text": " · ".join(facts),
            }
        )
    merged = max(_merges(rows), default=None)
    return {
        "waiting": len(line),
        "longest": _longest(line, at),
        "merged": None if merged is None else max(0.0, (at - merged).total_seconds()),
        "stands": sorted(stands, key=lambda s: s["since"]),
    }


def label(got: dict) -> str:
    """'6 waiting, last merge 12 min ago'."""
    from orch.standstill import short

    line = f"{got['waiting']} waiting" if got["waiting"] else "nobody waiting"
    return line + ("" if got["merged"] is None else f", last merge {short(got['merged'])} ago")


def check(root: Path, now: float | None = None) -> tuple[int, str]:
    """`orch pull-requests queue standstill`: (1, what stands) or (0, the numbers)."""
    got = look(root, now)
    if got["stands"]:
        return 1, " ".join(f"{s['title']} {s['text']}." for s in got["stands"])
    return 0, label(got)


def needs_rows(root: Path) -> list[dict]:
    """A row of Home's Blocked now for each branch whose queue stands (contracts/needs.schema.json)."""
    out = []
    for s in look(root)["stands"]:
        key = re.sub(r"[^A-Za-z0-9_.:-]", ".", f"{s['repo']}:{s['base']}")[:170]
        out.append(
            {
                "id": f"pull-requests:standstill:{key}",
                "source": "pull-requests",
                "kind": "pull-requests:standstill",
                "ticket": None,
                "title": s["title"][:200],
                "text": s["text"][:500],
                "tone": "bad",
                "since": s["since"],
                "cli": "orch pull-requests queue list",
                "actions": [{"label": "Open Pull requests", "page": True}],
            }
        )
    return out
