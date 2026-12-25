"""`orch automation needs --json`: rows for `orch needs` (needs.schema.json). Warnings only, nothing is blocked.
1. A run that failed and was not asked as a question. 2. "Ran N× today without you" (N >= 10, LS-07 c / SA-16 c)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import orchcli
from .cron import fmt, parse
from .loop import KINDS, OPEN
from .runner import load_state

LOOP_WARN = 10


def _failed_runs(root: Path) -> list[dict]:
    try:
        lines = (root / ".orch" / "addons" / "automation" / "runs.jsonl").read_text().splitlines()
    except OSError:
        return []
    newest: dict[tuple, str] = {}  # when the ticket (each script of a group) ran last: a later run settles it
    out = []
    for ln in lines[-200:]:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict) or not isinstance(r.get("at"), str) or r.get("skipped"):
            continue
        key = (r.get("ticket"), r.get("script"))
        newest[key] = max(newest.get(key, ""), r["at"])
        if r.get("exit") not in (0, None):
            out.append(r)
    return [r for r in out if r["at"] == newest[r.get("ticket"), r.get("script")]]


def rows(root: Path, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    today = now.astimezone().date()  # the person's day on this computer, as the Automation page counts it
    day_ago = fmt(now - timedelta(days=1))
    state = load_state(root)
    out: list[dict] = []
    known: dict[str, dict | None] = {}

    def ticket(
        tid,
    ) -> dict | None:  # only the few tickets a row can be about, never the whole list (ORCH-5741)
        if tid not in known:
            known[tid] = orchcli.ticket(root, tid)
        return known[tid]

    for r in _failed_runs(root):
        t = ticket(r.get("ticket")) if r["at"] >= day_ago else None
        if t is None or t["status"] not in OPEN:
            continue
        if any(
            q.get("kind") in KINDS and (q.get("answer") is None or str(q.get("asked_at") or "") >= r["at"])
            for q in t.get("questions") or []
        ):
            continue  # a question about it: core shows it while open, and the person answered one asked since

        out.append(
            {
                "id": f"automation:failed-{t['id']}-{r['at']}",
                "source": "automation",
                "kind": "automation:failed-run",
                "ticket": t["id"],
                "title": t["title"][:200],
                "text": "The last automatic run did not work.",
                "tone": "bad",
                "since": r["at"],
                "cli": f"orch run start {t['id']}",
            }
        )
    for tid, st in state.items():
        starts = [
            s
            for s in ((st.get("starts") if isinstance(st, dict) else None) or [])
            if isinstance(s, str) and (at := parse(s)) and at.astimezone().date() == today
        ]
        t = ticket(tid) if len(starts) >= LOOP_WARN else None
        if t is None or t["status"] not in OPEN:
            continue
        human = max(
            (h.get("at", "") for h in t.get("history") or [] if str(h.get("by", "")).startswith("human:")),
            default="",
        )
        starts = [s for s in starts if s > human]
        if len(starts) >= LOOP_WARN:
            out.append(
                {
                    "id": f"automation:loop-{tid}-{today}",
                    "source": "automation",
                    "kind": "automation:loop",
                    "ticket": tid,
                    "title": t["title"][:200],
                    "text": f"Ran {len(starts)}× today without you",
                    "tone": "warn",
                    "since": starts[-1],
                }
            )
    return out
