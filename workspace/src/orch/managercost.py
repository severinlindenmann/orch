"""What the Manager uses, and its limit per day (ORCH-4696).

- The limit is [manager] limit_usd in .orch/config.toml, in dollars at list price. 0, the start value, means:
  no AI. Only the workspace's owner changes it.
- Counted: its own short runs, its chat, and the helpers it started or set going (what their conversations
  cost since then). A run is counted before it starts, at the most it can cost, and corrected when it ended:
  one that was cut off stays counted.
- From STEP_DOWN of the limit it stops using the big model. At the limit it starts no AI, the helpers it
  started by itself are stopped (their conversation is kept), its chat takes no new start, and the record
  says so once. Its checks go on without AI.
- The numbers are this computer's, in .orch/run/manager/spend.json, apart from the switch: off and on again
  does not give a new day. A file that cannot be read counts as the limit reached."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from orch import adapters, config, runs, runs_live, tickets, usage
from orch.errors import Refused

STEP_DOWN = 0.8
LIMIT_MAX = 500
HELPER_USD = 3.0  # what a started helper may cost, until this workspace's own finished tickets say it
CHAT = "chat"


def limit(root: Path) -> int:
    try:
        v = (config.read(root).get("manager") or {}).get("limit_usd")
    except (Refused, AttributeError):
        return 0
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= LIMIT_MAX else 0


def set_limit(root: Path, value: int, by: str) -> bool:
    from orch import managerrights, managerservice

    managerrights.owner_only(root, by)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= LIMIT_MAX:
        raise Refused(f"Give whole dollars a day from 0 (no AI) to {LIMIT_MAX}.")
    if value == limit(root):
        return False
    config.set_key(root, "manager", "limit_usd", value)
    managerservice.note(root, {"why": "you", "limit": value, "by": by})
    return True


# ---- the day's numbers ------------------------------------------------------------------------------------


def _path(root: Path) -> Path:
    from orch import managerservice

    return managerservice._dir(root) / "spend.json"


def _blank(day: str) -> dict:
    return {"day": day, "runs": {}, "count": 0, "helpers": {}, "said": False}


def _read(root: Path) -> dict | None:
    """Today's numbers; None when the file is damaged."""
    day = tickets.local_day()
    try:
        d = json.loads(_path(root).read_text(encoding="utf-8"))
        if not isinstance(d["day"], str) or not isinstance(d["helpers"], dict):
            return None
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 for v in d["runs"].values()):
            return None
        if any(not isinstance(h.get("base"), (int, float)) for h in d["helpers"].values()):
            return None
    except FileNotFoundError:
        return _blank(day)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if d["day"] == day:
        return d
    new = _blank(day)  # a helper still at work goes on counting, from what it had cost by now
    alive = {tid: h for tid, h in d["helpers"].items() if runs.running(root, tid)}
    costs = _costs(root, list(alive))
    new["helpers"] = {tid: {**h, "base": costs.get(tid, 0.0)} for tid, h in alive.items()}
    return new


@contextlib.contextmanager
def _change(root: Path):
    """Today's numbers for one change; a damaged file stays as it is (and holds everything)."""
    from orch import managerservice

    with managerservice._lock(root, "spend", 10.0) as got:
        if not got:
            raise OSError("The Manager's files are busy; try again in a moment.")
        d = _read(root)
        if d is None:
            raise Refused(
                f"The Manager's cost file cannot be read, so it uses no AI. Remove it: {_path(root)}"
            )
        yield d
        runs._atomic(_path(root), json.dumps(d, indent=1) + "\n")


def _costs(root: Path, tids: list[str]) -> dict[str, float]:
    items = []
    for tid in tids:
        with contextlib.suppress(Refused, OSError, ValueError):
            items.append(tickets.load(root, tid))
    return {tid: float(v["cost"] or 0) for tid, v in usage.spend(root, items).items()} if items else {}


def follow(root: Path, tid: str, task: str, alone: bool = False) -> None:
    """From now on what this ticket's helper costs counts as the Manager's. `alone`: nobody said yes to it."""
    base = _costs(root, [tid]).get(tid, 0.0)
    with _change(root) as d:
        row = d["helpers"].setdefault(tid, {"base": base, "task": task, "alone": alone})
        row["alone"] = bool(row.get("alone")) and alone  # a person's yes stands


def today(root: Path) -> dict:
    """{"limit", "used", "by_task": {task: dollars}, "runs", "state": off|ok|small|full}. off: no AI, no limit
    is set; small: over STEP_DOWN; full: the limit is reached (or the numbers cannot be read)."""
    root, top = Path(root), limit(root)
    d = _read(root)
    if d is None:
        return {"limit": top, "used": float(top), "by_task": {}, "runs": 0, "state": "full" if top else "off"}
    by = {k: float(v) for k, v in d["runs"].items()}
    costs = _costs(root, list(d["helpers"]))
    for tid, h in d["helpers"].items():
        by[h.get("task") or CHAT] = by.get(h.get("task") or CHAT, 0.0) + max(
            0.0, costs.get(tid, 0.0) - h["base"]
        )
    used = round(sum(by.values()), 4)
    state = "off" if not top else "full" if used >= top else "small" if used >= top * STEP_DOWN else "ok"
    return {
        "limit": top,
        "used": used,
        "by_task": {k: round(v, 4) for k, v in by.items() if v > 0},
        "runs": int(d.get("count") or 0),
        "state": state,
    }


def reserve(root: Path, task: str, most: float) -> bool:
    """Count a run at the most it can cost, before it starts; False when that does not fit under the limit."""
    top = limit(root)
    with _change(root) as d:
        used = today(root)["used"]
        if not top or used + most > top:
            return False
        d["runs"][task] = float(d["runs"].get(task) or 0) + most
        d["count"] = int(d.get("count") or 0) + 1
    return True


def correct(root: Path, task: str, most: float, real: float | None) -> None:
    """The run ended: its real cost in place of the most it could be (unknown: it stays)."""
    if real is None or real < 0:
        return
    with _change(root) as d:
        d["runs"][task] = max(0.0, float(d["runs"].get(task) or 0) - most + real)


# ---- helpers ----------------------------------------------------------------------------------------------


def _helper_most(root: Path) -> float:
    """What a helper may cost here: the upper end of this workspace's finished tickets, once a day."""
    from orch import managerservice

    day = tickets.local_day()
    kept = managerservice._state(root).get("helper_usd")
    if isinstance(kept, dict) and kept.get("day") == day and isinstance(kept.get("usd"), (int, float)):
        return float(kept["usd"])
    usd = HELPER_USD
    with contextlib.suppress(Exception):
        usd = float((usage.estimate_range(root) or {}).get("cost", [0, HELPER_USD])[1])
    with contextlib.suppress(OSError), managerservice._change(root) as state:
        state["helper_usd"] = {"day": day, "usd": usd}
    return usd


def no_room_for_helper(root: Path) -> bool:
    """Starting a helper now would go above the limit, or nobody could count what it costs."""
    top = limit(root)
    try:
        counted = usage._base(root, adapters.chosen(root), None) is not None
    except Refused:
        counted = False
    return not top or not counted or today(root)["used"] + _helper_most(root) > top


def at_work(root: Path) -> bool:
    """A helper it started, or its chat, runs now."""
    return any(runs.running(root, tid) for tid in (_read(root) or {"helpers": {}})["helpers"])


def hold(root: Path) -> dict | None:
    """At the limit: stop the helpers it started by itself and say so once a day. What was said, or None."""
    from orch import managerservice

    now = today(root)
    if now["state"] != "full":
        return None
    d = _read(root) or {"helpers": {}, "said": True}
    stopped = []
    for tid, h in d["helpers"].items():
        if not h.get("alone") or not runs.running(root, tid):
            continue
        with contextlib.suppress(Refused, OSError):
            if runs_live.stop(root, tid, hold=True):
                key = tickets.load(root, tid).get("key") or tid
                tickets.log(
                    root, tid,
                    f"Helper stopped: the Manager started it, and its limit of ${now['limit']} a day "
                    "is reached. Its conversation is kept: start it to go on.",
                    managerservice.BY,
                )  # fmt: skip
                stopped.append(key)
    if d.get("said") and not stopped:
        return None
    with contextlib.suppress(Refused), _change(root) as d:
        d["said"] = True
    row = {"why": "limit", "limit": now["limit"], "used": now["used"], "stopped": stopped}
    managerservice.note(root, row)
    return row


def words(now: dict) -> str:
    """One sentence for the person: what is used, and what that means."""
    if now["state"] == "off":
        return "It uses no AI: no limit is set. The owner sets one: orch manager limit <dollars>"
    if now["state"] == "full":
        return (
            f"The limit of ${now['limit']} for today is reached: the Manager still looks, without AI. "
            "It uses AI again tomorrow, or raise it: orch manager limit <dollars>"
        )
    tail = " It uses only the small model for the rest of the day." if now["state"] == "small" else ""
    return f"Used today: ${now['used']:.2f} of ${now['limit']}.{tail}"
