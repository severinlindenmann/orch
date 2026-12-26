"""What the Manager uses, and its limit per day (ORCH-4696).

- The limit is [manager] limit_usd in .orch/config.toml, in dollars at list price. 0, the start value, means:
  no AI. Only the workspace's owner changes it.
- Counted: its own short runs, its chat, and the helpers it started or set going (what their conversations
  cost since then). A run is counted before it starts, at the most it can cost, and corrected when it ended:
  one that was cut off stays counted.
- From STEP_DOWN of the limit it stops using the big model. At the limit it starts no AI, the helpers it
  started by itself and its chat are stopped (what was said is kept), its chat takes no new start, and the
  record says so once. Its checks go on without AI.
- The numbers are this computer's, in .orch/run/manager/spend.json, apart from the switch: off and on again
  does not give a new day. A file that cannot be read counts as the limit reached."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from orch import adapters, brake, config, runs, runs_live, tickets, usage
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
        numbers = [d.get("count", 0), *d["runs"].values()]
        for h in d["helpers"].values():
            numbers += [h["base"], h.get("most", 0)]
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not v >= 0 for v in numbers):
            return None
    except FileNotFoundError:
        return _blank(day)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if d["day"] == day:
        return d
    new = _blank(day)  # a helper on a ticket still open goes on counting, from what it had cost by now
    kept = {}
    for tid, h in d["helpers"].items():
        with contextlib.suppress(Refused, OSError, ValueError):
            if tickets.load(root, tid).get("status") not in tickets.CLOSED:
                kept[tid] = h
    costs = _costs(root, list(kept))
    for tid, h in kept.items():
        base, most = costs.get(tid, 0.0), 0.0  # nothing runs or waits to start: no room is held for it
        if runs.running(root, tid):
            most = h.get("most", 0)
        elif _will_start(root, tid):
            most = max(0.0, h.get("most", 0) - max(0.0, base - h["base"]))
        new["helpers"][tid] = {**h, "base": base, "most": most}
    return new


def _will_start(root: Path, tid: str) -> bool:
    """No helper runs on it yet, but orch starts one by itself: it waits in line, or in To do."""
    with contextlib.suppress(Refused, OSError, ValueError):
        if tid in {x for x, _ in runs_live.waiting_line(root)}:
            return True
        return config.dispatcher_on(root) and tickets.load(root, tid).get("status") == "ready"
    return True


def _roll(root: Path) -> None:
    """The first look of a new day is written down: what a helper had cost by then stays its start value."""
    try:
        day = json.loads(_path(root).read_text(encoding="utf-8")).get("day")
    except (OSError, ValueError, AttributeError):
        return
    if day != tickets.local_day():
        with contextlib.suppress(Refused, OSError), _change(root):
            pass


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


def follow(root: Path, tid: str, task: str, alone: bool | None = False, agent: str | None = None) -> None:
    """From now on what this ticket's helper costs is the Manager's. `alone`: it starts it
    with nobody's yes; False: a person said yes; None: neither, what holds stays.
    Room for what it may cost is held until the ticket is finished, so several starts never share it."""
    base = _costs(root, [tid]).get(tid, 0.0)
    most = 0.0 if task == CHAT else _helper_most(root)
    blind = not countable(root, agent)
    with _change(root) as d:
        row = d["helpers"].setdefault(tid, {"base": base, "task": task})
        row["yes"] = bool(row.get("yes")) or alone is False  # a person's yes stands
        row["alone"] = not row["yes"] and (bool(row.get("alone")) or alone is True)
        # on top of what the ticket's helpers cost since the first start: a second one needs its own room
        row["most"] = max(0.0, base - row["base"]) + most if most else 0.0
        row["blind"] = blind


def release(root: Path, tid: str) -> None:
    """The action failed: hold no room for a helper that does not run."""
    if runs.running(root, tid):
        return
    with contextlib.suppress(Refused, OSError), _change(root) as d:
        if tid in d["helpers"]:
            d["helpers"][tid]["most"] = 0.0


def countable(root: Path, agent: str | None = None) -> bool:
    """orch can read what this agent tool's conversations cost."""
    try:
        return usage._base(root, agent or adapters.chosen(root), None) is not None
    except Refused:
        return False


def _sum(root: Path, d: dict) -> tuple[dict, float, bool]:
    """(dollars per task, room still held for helpers at work, one of them cannot be counted)."""
    by = {k: float(v) for k, v in d["runs"].items()}
    costs, held, blind = _costs(root, list(d["helpers"])), 0.0, False
    for tid, h in d["helpers"].items():
        spent = max(0.0, costs.get(tid, 0.0) - h["base"])
        by[h.get("task") or CHAT] = by.get(h.get("task") or CHAT, 0.0) + spent
        blind = blind or bool(h.get("blind"))
        if h.get("most", 0) > spent and not _finished(root, tid):
            held += h["most"] - spent
    return by, held, blind


def _finished(root: Path, tid: str) -> bool:
    try:
        return tickets.load(root, tid).get("status") in ("review", *tickets.CLOSED)
    except (Refused, OSError, ValueError):
        return True


def today(root: Path) -> dict:
    """{"limit", "used", "held", "by_task": {task: dollars}, "runs", "blind", "state":
    off|ok|small|full}. off: no AI, no limit is set; small: over STEP_DOWN; full: the limit is reached (or the
    numbers cannot be read); held: room kept for helpers at work; blind: the cost of one
    cannot be counted."""
    root = Path(root)
    _roll(root)
    return _today(root, _read(root))


def _today(root: Path, d: dict | None) -> dict:
    top = limit(root)
    if d is None:
        none = {"held": 0.0, "by_task": {}, "runs": 0, "blind": False}
        return {"limit": top, "used": float(top), **none, "state": "full" if top else "off"}
    by, held, blind = _sum(root, d)
    used = round(sum(by.values()), 4)
    state = "off" if not top else "full" if used >= top else "small" if used >= top * STEP_DOWN else "ok"
    return {
        "limit": top,
        "used": used,
        "held": round(held, 4),
        "by_task": {k: round(v, 4) for k, v in by.items() if v > 0},
        "runs": int(d.get("count") or 0),
        "blind": blind,
        "state": state,
    }


def reserve(root: Path, task: str, most: float) -> bool:
    """Count a run at the most it can cost, before it starts; False when that does not fit under the limit."""
    top = limit(root)
    with _change(root) as d:
        now = _today(root, d)
        if not top or now["used"] + now["held"] + most > top:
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


def no_room_for_helper(root: Path, agent: str | None = None) -> bool:
    """Starting a helper (on this tool) now could go above the limit, or nobody could count what it costs."""
    now = today(root)
    if not now["limit"] or not countable(root, agent):
        return True
    return above_limit(root, now)


def above_limit(root: Path, now: dict | None = None) -> bool:
    """A helper started now could take today above the limit."""
    now = now or today(root)
    return now["used"] + now["held"] + _helper_most(root) > now["limit"]


def at_work(root: Path) -> bool:
    """A helper it started, or its chat, runs now."""
    return any(runs.running(root, tid) for tid in (_read(root) or {"helpers": {}})["helpers"])


def _person_started(root: Path, tid: str) -> bool:
    return brake.is_person(str((runs.read(root, tid) or {}).get("by") or ""))


def hold(root: Path) -> dict | None:
    """The limit is reached: stop the helpers it started by itself and its chat, and say so once a day. The
    limit was taken away (0) while such a helper runs: stop it too. What was said, or None."""
    from orch import managerservice

    now = today(root)
    if now["state"] not in ("off", "full"):
        return None
    d = _read(root) or {"helpers": {}, "said": True}
    full = now["state"] == "full"
    why = f"its limit of ${now['limit']} a day is reached" if full else "it may use no AI any more (limit 0)"
    stopped = []
    for tid, h in d["helpers"].items():
        chat = h.get("task") == CHAT
        if not runs.running(root, tid) or not (full if chat else h.get("alone")):
            continue
        if not chat and _person_started(root, tid):
            continue  # a person started it again: theirs
        with contextlib.suppress(Refused, OSError):
            if runs_live.stop(root, tid, hold=True):
                text = f"Helper stopped: the Manager started it, and {why}. "
                text += "Its conversation is kept: start it to go on."
                if not chat:
                    tickets.log(root, tid, text, managerservice.BY)
                stopped.append("its chat" if chat else tickets.load(root, tid).get("key") or tid)
    if not stopped and (d.get("said") or not full):
        return None
    if full:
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
    if now.get("blind"):
        tail += " The cost of its chat or of a helper cannot be read with this AI tool and is not in here."
    return f"Used today: ${now['used']:.2f} of ${now['limit']}.{tail}"
