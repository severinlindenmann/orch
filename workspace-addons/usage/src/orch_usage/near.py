"""One sentence when an account is past 80% of a limit, with the fix. `orch usage list` prints it and the Usage page
takes it for its box: the same words from this one function (R4.3), so both say the same thing.

ORCH-4918: a full account is worth a line only when it holds work up. Another account that is on, has room and takes
the work means nothing is wrong; the fix named is always one that can be done in the state the accounts are in."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from . import onebox, store, when

NEAR_PCT = 80.0  # more than this share of a limit used: warn
LIMIT_WORDS = {"5h": "5-hour", "week": "weekly", "month": "monthly"}
SWITCH_ON = "orch usage switching on"
ADD = "add an API credit with orch usage add"


@dataclass
class Near:
    text: str
    fix: str  # the fix as words for the command line
    button: dict | None = None  # the page's one click that raises the limit ({account, period, value})
    all_full: bool = False


@dataclass
class _Win:
    share: float  # percent of the limit used
    name: str
    cap: float
    own: dict | None  # the person's own limit, None: the provider's
    pct: bool  # in percent, else dollars
    resets_at: str | None

    @property
    def raisable(self) -> bool:
        """The person's own stop below what the provider gives, with some of that left: raising it gives room."""
        return bool(self.own) and self.pct and self.cap < 100 and self.share * self.cap / 100.0 < 100


def _arg(label: str) -> str:
    return f'"{label}"' if any(c.isspace() for c in label) else label


def _windows(row: dict, at: datetime) -> list[_Win]:
    """Each window with a number and a limit; one that started again since it was read says nothing any more."""
    own = {lim["period"]: lim for lim in row["rule"]["limits"]}
    out = []
    for name, u in (row.get("use") or {}).items():
        lim = own.get(name)
        pct = "pct" in u
        if pct:
            used, cap = u.get("pct"), (lim["value"] if lim and lim["unit"] == "%" else 100.0)
        else:
            used, cap = u.get("spent"), (lim["value"] if lim and lim["unit"] == "$" else None)
        if not isinstance(used, (int, float)) or not isinstance(cap, (int, float)) or cap <= 0:
            continue
        back = onebox.to_time(u.get("resets_at"))
        if back is not None and back <= at:
            continue
        out.append(_Win(used * 100.0 / cap, name, cap, lim, pct, u.get("resets_at")))
    return out


def _full(row: dict, at: datetime) -> list[_Win]:
    return [w for w in _windows(row, at) if w.share >= 100]


def _room(row: dict, at: datetime) -> bool:
    """Its use was read and it is under every limit. A credit without a limit has room."""
    read = row["type"] != "subscription" or any(
        isinstance(u.get("pct"), (int, float)) for u in (row.get("use") or {}).values()
    )
    return read and not row.get("held_out") and not _full(row, at)


def _takes_work(row: dict) -> bool:
    """An ordinary helper may run on it: a subscription, or a credit with a helper tool, not kept for other work."""
    kinds = row["rule"].get("for") or []
    return (row["type"] == "subscription" or bool(row.get("tool"))) and (not kinds or "helpers" in kinds)


def _back(row: dict, at: datetime) -> datetime | None:
    """When a full account starts again: the last of its full windows; None when that is not known."""
    times = [onebox.to_time(w.resets_at) for w in _full(row, at)]
    return max(times) if times and all(times) else None


def _first_back(rows: list[dict], at: datetime) -> tuple[datetime, dict] | None:
    """The full account that starts again first. A subscription without a time may be the first: then none is named."""
    if any(r["type"] == "subscription" and not _back(r, at) for r in rows):
        return None
    known = [(t, r) for r in rows if (t := _back(r, at))]
    return min(known, key=lambda x: x[0]) if known else None


def _words(t: datetime, root: Path) -> str:
    return when.words(t.strftime("%Y-%m-%dT%H:%M:%SZ"), when.zone(root))


def _off_with_room(accounts: list[dict], kind: str, at: datetime) -> dict | None:
    """An account of this kind that is off and would take work once it is on."""
    for a in accounts:
        if a["type"] != kind or a.get("on") or a.get("removed") or a.get("missing"):
            continue
        if _room(a, at):
            return a
    return None


def _raise(rows: list[dict], at: datetime) -> tuple[dict, _Win] | None:
    """The account that has room again when one own stop is raised."""
    for r in rows:
        full = _full(r, at)
        if len(full) == 1 and full[0].raisable:
            return r, full[0]
    return None


def _raise_words(row: dict, w: _Win) -> str:
    return f"raise it with orch usage limit {_arg(row['label'])} {'100%' if w.pct else '<dollars>'} --period {w.name}"


def _all_full(
    accounts: list[dict],
    fulls: list[dict],
    count: int,
    root: Path,
    at: datetime,
    moves: bool,
    until: datetime | None,
) -> Near:
    """Nobody has room: when the first one starts again, and only a fix that gives room now. `count`: every account
    that takes work, also one that only the starts on their way fill (its own number is still under 100%)."""
    back = _first_back(fulls, at)
    text = onebox.many_full(count) + "."
    if until:  # one account per helper: the start's own judgement of the time
        first = next((r for r in fulls if _back(r, at) == until), None)
        back = (until, first)
    if back:
        text += f" {back[1]['label'] if back[1] else 'One'} starts again first ({_words(back[0], root)})."
    up, off = _raise(fulls, at), _off_with_room(accounts, "subscription", at)
    if up:
        row, w = up
        amount = f"{_arg(row['label'])} 100% --period {w.name}"
        fix = f"raise the stop you set for {row['label']} with orch usage limit {amount}"
    elif off:
        fix = f"turn another account on with orch usage on {_arg(off['label'])}"
    elif not moves and back and back[1] and not back[1].get("active"):
        fix = f"turn switching on with {SWITCH_ON}, so work goes on there by itself, or {ADD}"
    else:
        fix = f"wait, helpers go on by themselves, or {ADD}"
    return Near(text, fix, all_full=True)


def look(
    accounts: list[dict],
    root: Path,
    starts: dict | None = None,
    moves: bool = False,
    at: datetime | None = None,
) -> Near | None:
    """The one line about the accounts, or None when no work is held up.

    `starts`: with one account per helper, where the next one starts (routing.next_start, ORCH-4911).
    `moves`: work goes to another account by itself (switching is on here or in the workspace that switches)."""
    at = at or datetime.now(UTC)
    on = [a for a in accounts if a.get("on") and not a.get("removed") and not a.get("missing")]
    takers = [a for a in on if _takes_work(a) and (a.get("active") or not a.get("held_out"))]
    rooms = [a for a in takers if _room(a, at)]
    fulls = [a for a in takers if _full(a, at)]
    until = onebox.to_time(starts["until"]) if starts and not starts["account"] else None
    if len(fulls) > 1 and (until or len(fulls) == len(takers)):
        return _all_full(accounts, fulls, len(takers), root, at, moves or starts is not None, until)
    if starts and starts["account"]:
        about = [a for a in takers if a.get("id") == starts["account"]] if starts["rooms"] == 1 else []
    elif starts or moves:
        about = takers if len(takers) == 1 else rooms if len(rooms) == 1 else []
    else:  # nothing moves: only the account in use matters
        about = [a for a in takers if a.get("active") or a["type"] != "subscription"]
    about = about + [
        a for a in on if not _takes_work(a)
    ]  # a credit for other work: no account takes its place
    found = [(w, row) for row in about for w in _windows(row, at) if w.share > NEAR_PCT]
    if not found:
        return None
    found.sort(key=lambda x: -x[0].share)
    w, row = found[0]
    text = _sentence(w, row, len(found) - 1, root)
    spare = [a for a in rooms if a is not row and a["type"] == "subscription"]
    if row.get("active") and starts is None and not moves and spare:
        return Near(text, f"turn switching on with {SWITCH_ON} ({spare[0]['label']} has room)")
    if w.own and not (w.pct and w.cap >= 100) and (w.raisable or not w.pct):
        button = (
            {"account": row["id"], "period": w.name, "value": "100%"} if w.pct and row.get("id") else None
        )
        return Near(text, _raise_words(row, w), button)
    off = _off_with_room(accounts, row["type"], at)
    if off:
        return Near(text, f"turn another account on with orch usage on {_arg(off['label'])}")
    back = onebox.to_time(w.resets_at)
    return Near(text, f"wait until it resets{f' ({_words(back, root)})' if back else ''} or {ADD}")


def _sentence(w: _Win, row: dict, more: int, root: Path) -> str:
    """One way of counting (ORCH-2522): what was used of the limit the person sees, so an own limit of 90% that has
    100% used reads "used 90% of its 5 hours and stops at 90%", the same as the account card (never 111%)."""
    word = LIMIT_WORDS.get(w.name)
    if w.name == "until" and w.own and w.own.get("until"):
        what = f"its limit until {store.last_day(w.own['until'], when.zone(root))}"
    else:
        what = f"its {word} limit" if word else "its limit"
    if (
        w.own and w.pct and w.cap < 100
    ):  # its own stop, in the card's words (docs/wording.md: a percent is a stop)
        used = w.share * w.cap / 100.0
        text = f"{row['label']} used {used:.0f}% of its {store.PERIOD_WORDS.get(w.name, w.name)} and stops at {w.cap:g}%"
    elif w.own and not w.pct:
        used = w.share * w.cap / 100.0
        text = f"{row['label']} used ${used:.2f} of {what} of ${w.cap:g}"
    else:
        text = f"{row['label']} used {min(w.share, 999):.0f}% of its {store.PERIOD_WORDS.get(w.name, w.name)}"
    return text + (f" ({more} more past {NEAR_PCT:.0f}%)." if more else ".")


def line(got: Near | None) -> str | None:
    return f"{got.text} Fix: {got.fix}" if got else None


def needs_text(accounts: list[dict], root: Path, at: datetime) -> str:
    """The text under "every account is full or near its stop" in `orch usage needs`, on Home and on the phone: when
    work goes on and what can be done, without a command. Home shows it without the title, so it says all by itself."""
    on = [a for a in accounts if a.get("on") and not a.get("removed") and not a.get("missing")]
    takers = [a for a in on if _takes_work(a) and (a.get("active") or not a.get("held_out"))]
    fulls = [a for a in takers if _full(a, at)]
    back = _first_back(fulls, at) if fulls and len(fulls) == len(takers) else None
    if back:
        who = f"{fulls[0]['label']} is full" if len(fulls) == 1 else onebox.many_full(len(fulls))
        text = f"{who}. Helpers wait and go on by themselves when {back[1]['label']} starts again ({_words(back[0], root)})."
    else:
        text = "Usage has no account to switch to, so helpers may stop until one starts again."
    up, off = _raise(fulls, at), _off_with_room(accounts, "subscription", at)
    if up:
        return f"{text} To go on sooner, raise the stop you set for {up[0]['label']} in Usage."
    if off:
        return f"{text} To go on sooner, turn on {off['label']} in Usage."
    return f"{text} To go on sooner, add an API key in Usage."
