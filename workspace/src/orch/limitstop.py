"""Helpers that stopped on the subscription's usage limit (ORCH-179).

When the tool's usage limit is reached, every helper stops at once ("You've hit your 5-hour limit · resets
8:40am"). Before this, the helper watcher took them for idle helpers: it sent reminders that failed on the
limit, orch started them again, they failed again and stayed stopped until a person restarted each one.

Now:
- noticing: the last answer in a live helper's saved conversation is a limit error (tend), or a run ends with
  one (runs.wrap). The ticket is noted here with the reset time (from the tool's own data, else from its
  words, else an hour from now);
- holding: until the reset (plus GRACE) the watcher sends no reminders to helpers on that account, and an
  automatic start on it waits in line (runs_live._held) instead of failing on the limit;
- resuming: after it, the watcher starts each noted ticket again on its earlier conversation (tend).

ORCH-4784: a hold counts only for the account that hit the limit: a helper tool's own login, or the named
account the run started on (a credit or a stored subscription on its run record). Starts on any other go on.
With an add-on that picks the account before a start, a stopped ticket is started again at once: the add-on
passes over the used-up accounts (empties()). A hold ends at its time, when the login was switched, or as soon
as a reading made after the stop shows room on that account (`budget.json`, see dispatcher.py).

State: one small file, .orch/run/limit-stop.json: {"holds": {<source key>: {"agent", "account", "until",
"window"?, "text", "noted_at", "last_at", "firm"?}}, "tickets": {<id>: {"at", "source", "try"?, "wait"?}}}.
No AI call anywhere; a person's own start is never held.
"""

from __future__ import annotations

import contextlib
import json
import re
import time
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

from orch import runs

GRACE = 2 * 60  # wait this long after the reset time before anything starts again
UNKNOWN_WAIT = 60 * 60  # no reset time known: try again after this long
TAIL_BYTES = 64 * 1024  # only the end of a saved conversation is read
STATE_MAX = 256 * 1024
FILE = "limit-stop.json"
OLD = "?"  # the source of a hold written before ORCH-4784
READ_LAG = 60  # an account's numbers count as newer than a stop only when read this much later

_WORDS = re.compile(r"(hit|reached) your .{0,40}limit|usage limit reached", re.IGNORECASE)
# ORCH-642: newer tool versions save the stop as a `system` notice, not an answer: "Usage limit reached ·
# continuing automatically at 7:10pm · esc to cancel", and, when the login changes before then (Usage switched
# the account), "Automatic continue stopped · your login changed or ended · send a prompt to continue".
# Nothing continues it then.
_SWITCHED = re.compile(r"automatic continue stopped.{0,40}login changed", re.IGNORECASE)
_RESETS = re.compile(
    r"(?:resets|continuing automatically at|try again at)\s+"
    r"(?:(?P<mon>[A-Z][a-z]{2,8})\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+"
    r"(?:(?P<year>\d{4}),?\s+)?(?:at\s+)?)?"
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm)?(?:\s*\((?P<tz>[A-Za-z_/+-]+)\))?",
    re.IGNORECASE,
)
# "Try again in 3 days 4 hours 12 minutes", "try again in 2h 5m"
_IN = re.compile(r"(?:resets|try again) in\s+((?:\d+\s*[a-z]+[\s,]*(?:and\s+)?){1,4})", re.IGNORECASE)
_SPAN = re.compile(r"(\d+)\s*(d|h|m|s)[a-z]*", re.IGNORECASE)
_SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1}
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _num(v: object) -> float | None:
    return float(v) if type(v) in (int, float) and 0 < v < 1e11 else None  # type: ignore[arg-type]


def reset_from_words(text: str, now: float | None = None) -> float | None:
    """The reset time in the tool's words ("resets 8:40am (Europe/Zurich)", "resets Nov 20, 9am", "try again
    at 11:36 AM", "try again at Dec 24th, 2026 8:58 AM", "try again in 2 hours 5 minutes"), as the next such
    moment after now; None when the words hold none."""
    now = time.time() if now is None else now
    m = _RESETS.search(text or "")
    if not m:
        span = _IN.search(text or "")
        secs = sum(int(n) * _SECONDS[u.lower()] for n, u in _SPAN.findall(span[1])) if span else 0
        return now + secs if 0 < secs <= 60 * 86400 else None
    tz = None
    if m["tz"]:
        with contextlib.suppress(Exception):
            from zoneinfo import ZoneInfo

            tz = ZoneInfo(m["tz"])
    base = datetime.fromtimestamp(now, tz) if tz else datetime.fromtimestamp(now).astimezone()
    h, mi = int(m["h"]), int(m["m"] or 0)
    if m["ap"]:
        h = h % 12 + (12 if m["ap"].lower() == "pm" else 0)
    if h > 23 or mi > 59:
        return None
    try:
        at = base.replace(hour=h, minute=mi, second=0, microsecond=0)
        if m["mon"]:
            mon = m["mon"][:3].lower()
            if mon not in _MONTHS:
                return None
            at = at.replace(month=_MONTHS.index(mon) + 1, day=int(m["day"]))
            if m["year"]:
                at = at.replace(year=int(m["year"]))
                if at.timestamp() <= now - GRACE:
                    return None  # old words: no time to go by
            elif at.timestamp() < now - 86400:
                at = at.replace(year=at.year + 1)
        elif at.timestamp() <= now - GRACE:
            at += timedelta(days=1)
    except ValueError:
        return None
    return at.timestamp()


def _info(limit: dict | None, text: str, now: float | None) -> dict:
    limit = limit if isinstance(limit, dict) else {}
    until = _num(limit.get("resetsAt")) or reset_from_words(text, now)
    window = limit.get("rateLimitType")
    out: dict = {"until": until, "text": " ".join(str(text or "").split())[:200]}
    if isinstance(window, str) and window:
        out["window"] = window[:32]
    return out


def _text(entry: dict) -> str:
    msg = entry.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, str):
        return content
    for block in content if isinstance(content, list) else []:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            return block["text"]
    r = entry.get("result")
    return r if isinstance(r, str) else ""


def _limit_entry(entry: dict, now: float | None) -> dict | None:
    """A saved-conversation or stream line that is a limit error, as {until, text, window?}; else None."""
    params = entry.get("apiErrorParams")
    info = params.get("rate_limit_info") if isinstance(params, dict) else None
    if entry.get("apiError") == "usage_limit_reached" or (
        isinstance(info, dict) and info.get("status") == "rejected" and entry.get("error") == "rate_limit"
    ):
        return _info(info or entry.get("quotaLimits"), _text(entry), now)
    if entry.get("is_error") is True and _WORDS.search(_text(entry)):
        return _info(None, _text(entry), now)
    return None


def _notice(entry: dict) -> str:
    c = entry.get("content")
    return c if entry.get("type") == "system" and isinstance(c, str) else ""


def _typed(entry: dict) -> bool:
    """A prompt that went in (a person's words or orch's notice line), not a tool's result."""
    msg = entry.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if entry.get("isMeta") or not content:
        return False
    if isinstance(content, str):
        return True
    return isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "text" for b in content)


def from_entries(entries: Iterable[dict], now: float | None = None) -> dict | None:
    """The limit stop shown by the LAST answer in these lines (a saved conversation, or one run's stream), or
    None when the last answer is a normal one (the helper went on after it). A `rate_limit_event` that was
    rejected gives the reset time when the error line itself carries none. The tool's own notices count too
    (ORCH-642): "Usage limit reached · continuing automatically at 7:10pm", and after it "Automatic continue
    stopped · your login changed": then the hit has switched=True (the account changed; one prompt carries it
    on). A prompt that went in after a notice means it goes on."""
    found, event = None, None
    for e in entries:
        if not isinstance(e, dict):
            continue
        words = _notice(e)
        if words and _SWITCHED.search(words):
            found = {**(found or {"until": None}), "text": " ".join(words.split())[:200], "switched": True}
            continue
        if words and _WORDS.search(words):
            found = {**_info(None, words, now), "notice": True}
            continue
        if e.get("type") == "user" and found is not None and found.get("notice") and _typed(e):
            found = None  # a prompt went in after the tool's notice: it goes on
            continue
        if e.get("type") == "rate_limit_event":
            info = e.get("rate_limit_info")
            if isinstance(info, dict) and info.get("status") == "rejected":
                event = info
            continue
        if e.get("type") not in ("assistant", "result"):
            continue
        found = _limit_entry(e, now)
        if found is not None and found.get("until") is None and event is not None:
            found = {
                **found,
                **{k: v for k, v in _info(event, "", now).items() if k != "text" and v is not None},
            }
        if found is None and e.get("type") == "result" and e.get("is_error") is not True:
            event = None  # the run went on and finished normally
    if found is not None and found.get("until") is None and event is not None:
        found = {**found, **{k: v for k, v in _info(event, "", now).items() if k != "text" and v is not None}}
    if found is not None:
        found.pop("notice", None)
    return found


def _lines(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            with contextlib.suppress(ValueError):
                out.append(json.loads(line))
    return out


def from_output(out: str, why: str | None = None, now: float | None = None) -> dict | None:
    """A one-step run's output (stream lines) or its failure words: the limit stop, or None."""
    found = from_entries(_lines(out or ""), now)
    if found is None and why and _WORDS.search(why):
        # `why` is cut short for the history: the time is read from the tool's whole sentence
        found = _info(None, runs._stream_error(out or "") or why, now)
    return found


def from_transcript(path: Path | None, now: float | None = None) -> dict | None:
    """The end of a saved conversation: the limit stop its last answer shows, or None."""
    if path is None:
        return None
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - TAIL_BYTES))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    return from_entries(_lines(tail), now)


# ---------------------------------------------------------------- whose limit it is


def source(agent: str | None, credit: dict | None = None, subscription: dict | None = None) -> dict:
    """What a start runs on: the helper tool and, when it is not the tool's own login, the account's label."""
    for named in (credit, subscription):
        label = str(named.get("account") or "").strip() if isinstance(named, dict) else ""
        if label:
            return {"agent": agent or None, "account": label[:64]}
    return {"agent": agent or None, "account": None}


def rec_source(rec: dict) -> dict:
    return source(rec.get("agent"), rec.get("credit"), rec.get("subscription"))


def usual(root: Path) -> dict:
    """The usual helper tool on its own login: what a start uses when nobody picks anything else."""
    from orch import adapters

    try:
        return source(adapters.chosen(root))
    except Exception:  # noqa: BLE001 - no tool found: still one place to note the stop
        return source(None)


def _key(src: dict) -> str:
    return f"{src.get('agent') or ''}|{(src.get('account') or '').lower()}"


def picks_account(root: Path) -> bool:
    """An add-on is asked before each start which account it uses (startask): it goes past a used-up one."""
    from orch import startask

    try:
        return bool(startask.askers(root))
    except Exception:  # noqa: BLE001 - unreadable add-ons: a start is as without one
        return False


def _switches(src: dict) -> bool:
    """The account switcher changes this login: the tool's own one, when that tool can run on them."""
    if src.get("account"):
        return False
    if not src.get("agent"):
        return True  # noted without a known tool
    from orch import adapters

    try:
        return isinstance(adapters.load(src["agent"]).get("account_runner"), dict)
    except Exception:  # noqa: BLE001 - an unknown tool: the switcher does not know it either
        return False


# ---------------------------------------------------------------- the workspace's record


def _path(root: Path) -> Path:
    return runs.run_dir(root) / FILE


def read(root: Path) -> dict:
    try:
        p = _path(root)
        if p.stat().st_size > STATE_MAX:
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("tickets"), dict):
        return {}
    ticks = {t: v for t, v in data["tickets"].items() if isinstance(v, dict)}
    holds = data.get("holds")
    if not isinstance(holds, dict):
        # written before ORCH-4784, one hold for everything: whose limit it was is not known, so it only says
        # when its tickets go on and holds no start
        old = {k: data[k] for k in ("until", "window", "text", "noted_at") if k in data}
        old["last_at"] = max([_num(v.get("at")) or 0 for v in ticks.values()], default=0)
        return {
            "holds": {OLD: old} if ticks else {},
            "tickets": {t: {**v, "source": OLD} for t, v in ticks.items()},
        }
    ticks = {t: v for t, v in ticks.items() if isinstance(v.get("source"), str)}  # a file edited by hand
    return {"holds": {k: h for k, h in holds.items() if isinstance(h, dict)}, "tickets": ticks}


def _write(root: Path, data: dict) -> None:
    now, ticks = time.time(), data.get("tickets") or {}
    used = {v.get("source") for v in ticks.values()}
    data["holds"] = {k: h for k, h in (data.get("holds") or {}).items() if k in used or now < _end(h)}
    with contextlib.suppress(OSError):
        if not ticks and not data["holds"]:
            _path(root).unlink(missing_ok=True)
            return
        runs.run_dir(root).mkdir(parents=True, exist_ok=True)
        runs._atomic(_path(root), json.dumps(data, indent=1) + "\n")


@contextlib.contextmanager
def _locked(root: Path):
    """One writer at a time: helpers stopped by the limit end within the same second (17 Nov: six in one)."""
    from orch import relay

    lock = relay.locked(root, wait=5.0, name="run/limit-stop.lock")
    try:
        lock.__enter__()
    except relay.Refused:  # busy for 5 s: write anyway rather than lose the note
        lock = None
    try:
        yield
    finally:
        if lock is not None:
            lock.__exit__(None, None, None)


def _end(hold: dict) -> float:
    """When starting on the account again makes sense by the clock: its reset plus GRACE."""
    u = _num(hold.get("until"))
    if u is None:
        u = (_num(hold.get("noted_at")) or time.time()) + UNKNOWN_WAIT - GRACE
    return u + GRACE


def _hold_of(data: dict, tid: str) -> dict | None:
    v = (data.get("tickets") or {}).get(tid)
    return (data.get("holds") or {}).get(v.get("source")) if isinstance(v, dict) else None


def until(data: dict, tid: str) -> float | None:
    """When the noted ticket goes on by the clock, or None when it (or its hold) is not noted."""
    h = _hold_of(data, tid)
    return None if h is None else _end(h)


def _switched_since(hold: dict) -> bool:
    if not _switches(hold):
        return False
    at = _stamp(computer_switch().get("at"))
    return at is not None and at + 1 > (_num(hold.get("last_at")) or 0)  # the log has whole seconds


def _stamp(iso: object) -> float | None:
    if not isinstance(iso, str):
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _room(root: Path, hold: dict, now: float) -> bool:
    """A reading made after the stop shows room on this account (the provider started it again early)."""
    from orch import adapters, dispatcher

    last, agent, label = _num(hold.get("last_at")), hold.get("agent"), hold.get("account")
    if last is None:
        return False

    def newer(row: dict) -> bool:
        at = _stamp(row.get("read_at"))
        return at is not None and last + READ_LAG <= at <= now + READ_LAG

    if not label:
        for row in dispatcher.budget_accounts(root, now, "tools"):
            used = dispatcher._num(row.get("used"))
            if agent and row.get("agent") == agent and used is not None:
                return newer(row) and used < 100
    provider = None if label or not agent else adapters.providers([agent], root).get(agent)
    for row in dispatcher.budget_accounts(root, now):
        if label:
            mine = str(row.get("account") or "").lower() == label.lower()
        else:
            mine = row.get("active") is True and provider is not None and row.get("provider") == provider
        if mine:
            return newer(row) and not dispatcher.at_limit(row)
    return False


def _over(root: Path, hold: dict, now: float) -> str | None:
    """Why the hold no longer counts ("reset", "switched", "room"), or None while it does."""
    if now >= _end(hold):
        return "reset"
    if _switched_since(hold):
        return "switched"
    with contextlib.suppress(Exception):  # numbers nobody can read never end a hold
        if not hold.get("firm") and _room(root, hold, now):
            return "room"
    return None


def note(root: Path, tid: str, info: dict, now: float | None = None, src: dict | None = None) -> bool:
    """Note a ticket as stopped on the limit of what its run started on (`src`, else its run record). True
    when it was not noted for it yet (say it once in the history)."""
    now = time.time() if now is None else now
    if src is None:
        rec = runs.read(root, tid)
        src = rec_source(rec) if rec and rec.get("agent") else usual(root)
    with _locked(root):
        return _note(root, tid, info, now, src)


def _note(root: Path, tid: str, info: dict, now: float, src: dict) -> bool:
    data = read(root) or {"holds": {}, "tickets": {}}
    ticks, holds, key = data["tickets"], data["holds"], _key(src)
    u, h = _num(info.get("until")), holds.get(key)
    over = _over(root, h, now) if h else None
    firm = False
    if h and over == "room":
        # it stopped on the same limit again although the numbers showed room: now only its time ends it
        old = _num(h.get("until"))
        firm = u is None or old is None or abs(u - old) <= GRACE
    if not h or over in ("reset", "switched") or (over == "room" and not firm):
        h = {"agent": src.get("agent"), "account": src.get("account"), "until": None, "noted_at": now}
    old = _num(h.get("until"))
    if old is None or (u is not None and u > old):
        h.update({"until": u, **{k: info[k] for k in ("window", "text") if info.get(k)}})
    h["last_at"] = now
    if firm:
        h["firm"] = True
    holds[key] = h
    mine = ticks.get(tid)
    fresh = mine is None or mine.get("source") != key or "wait" in mine
    if fresh:
        ticks[tid] = {"at": now, "source": key, **({"try": True} if picks_account(root) else {})}
    _write(root, data)
    return fresh


def active(root: Path, now: float | None = None, src: dict | None = None) -> dict | None:
    """The hold still in force for a start on `src`: {"until", "resume_at": <when starting again makes sense>,
    ...}, else None. Without `src`: the hold that stops every automatic start here, i.e. the usual tool's own
    login is used up and no add-on picks another account."""
    now = time.time() if now is None else now
    holds = read(root).get("holds")
    if not holds:
        return None
    if src is None:
        if picks_account(root):
            return None
        src = usual(root)
    h = holds.get(_key(src))
    return None if h is None or _over(root, h, now) else {**h, "resume_at": _end(h)}


def empties(root: Path, now: float | None = None) -> list[dict]:
    """Every account that said it is used up and is still held: {"agent", "account" (None: the tool's own
    login), "until": when it has room again}. For the add-on that picks the account of a start."""
    now = time.time() if now is None else now
    return [
        {"agent": h.get("agent"), "account": h.get("account"), "until": _end(h)}
        for k, h in (read(root).get("holds") or {}).items()
        if k != OLD and not _over(root, h, now)
    ]


def ready(root: Path, now: float | None = None) -> dict[str, str]:
    """{ticket: why} of the noted tickets to start again now: "reset", "switched", "room", or "elsewhere"
    (still held, but an add-on may pick another account; tried once, then the ticket waits: kept())."""
    now = time.time() if now is None else now
    data = read(root)
    if not data.get("tickets"):
        return {}
    over = {k: _over(root, h, now) for k, h in data["holds"].items()}
    out = {}
    for tid, v in data["tickets"].items():
        why = over.get(v.get("source"), "reset")
        if why is None and v.get("try") is True:
            why = "elsewhere"
        if why:
            out[tid] = why
    return out


def due(root: Path, now: float | None = None) -> list[str]:
    """Noted tickets whose limit is over: start them again now."""
    return [t for t, why in ready(root, now).items() if why != "elsewhere"]


def forget(root: Path, tids: Iterable[str]) -> None:
    """These tickets are no longer stopped. The account they stopped on stays held until its own end."""
    with _locked(root):
        data = read(root)
        for tid in tids:
            (data.get("tickets") or {}).pop(tid, None)
        _write(root, data)


def kept(root: Path, tid: str, entry: dict, wait: dict) -> None:
    """No other account had room: the ticket stays noted with the wait it got, so it starts again as soon as
    its hold ends, also before the time of that wait."""
    with _locked(root):
        data = read(root) or {"holds": {}, "tickets": {}}
        data["tickets"].setdefault(tid, {**{k: v for k, v in entry.items() if k != "try"}, "wait": wait})
        _write(root, data)


def own_wait(data: dict, tid: str, w: dict) -> bool:
    """The ticket's wait `w` only stands for this hold (kept(), or a time wait until the hold's own end)."""
    v, h = (data.get("tickets") or {}).get(tid) or {}, _hold_of(data, tid)
    if v.get("wait") == w:
        return True
    at = _stamp(w.get("until")) if w.get("kind") == "time" else None
    return h is not None and at is not None and abs(at - _end(h)) <= 1


def on_switched_login(data: dict, tid: str) -> bool:
    h = _hold_of(data, tid)
    return h is not None and _switches(h)


def lift(root: Path, now: float | None = None) -> None:
    """The account changed (ORCH-642: Usage switched it): the limit of the login that was in use no longer
    holds anyone back. Its noted tickets are due at once. A named account or a tool the switcher does not know
    is still used up."""
    now = time.time() if now is None else now
    with _locked(root):
        data = read(root)
        for h in (data.get("holds") or {}).values():
            if _switches(h):
                h["until"] = now - GRACE
        if data:
            _write(root, data)


COMPUTER_SWITCH_FRESH = 10 * 60  # a switch from before tend first looked counts only when this recent


def computer_switch() -> dict:
    """The last account switch on this computer (ORCH-943): the Usage add-on of whichever workspace switches
    writes one numbered line per switch to <tool home>/usage/switched.jsonl ({"n", "at", "name", "from",
    "to"}).
    Every workspace reads it, with or without Usage, so its helpers held at the limit start again.
    {} when none."""
    try:
        from orch import addons

        p = addons.home() / "usage" / "switched.jsonl"
        with open(p, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4096))
            tail = f.read().decode("utf-8", errors="replace").splitlines()
    except Exception:  # noqa: BLE001 - no tool home, no file: no switch
        return {}
    for line in reversed(tail):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and isinstance(r.get("n"), int) and not isinstance(r.get("n"), bool):
            return r
    return {}


def computer_switched_text(row: dict) -> str:
    name = str(row.get("name") or "another workspace")[:80]
    return f"Account switched by {name}: the helper starts again now instead of waiting for the usage limit."


def switched_text() -> str:
    return (
        "The account was switched while you waited at the usage limit. Carry on with the open tasks where "
        "you stopped (orch ticket show shows them)."
    )


def clock(ts: float) -> str:
    """The reset time a person reads, on this computer's clock: 08:40, or a date when it is not today."""
    lt, today = time.localtime(ts), time.localtime()
    if (lt.tm_year, lt.tm_yday) == (today.tm_year, today.tm_yday):
        return time.strftime("%H:%M", lt)
    return time.strftime("%d %b %H:%M", lt)


def held_words(root: Path, src: dict | None = None) -> str | None:
    """Why an automatic start (on `src`; without it: any) waits in line now, or None (runs_live._held)."""
    a = active(root, None, src)
    if not a:
        return None
    at = _num(a.get("until"))
    return "the usage limit is reached" + (f" until {clock(at)}" if at else "; no reset time is known")


def stopped_text(info: dict) -> str:
    """The one line of a stop on the limit. No reset time known: the start is tried after UNKNOWN_WAIT."""
    at = _num(info.get("until"))
    when = f"after the reset at {clock(at)}" if at else "in about an hour"
    return f"Stopped on the usage limit; it continues by itself {when}."


def why_words(data: dict, tid: str, why: str) -> str:
    """Why a stopped ticket goes on now, as one part of a sentence."""
    if why == "room":
        return "the account has room again"
    if why == "switched":
        return "the account was switched"
    if why == "elsewhere":
        return "its account is used up, so it goes on where there is room"
    at = _num((_hold_of(data, tid) or {}).get("until"))
    return f"the usage limit reset at {clock(at)}" if at else "the wait for the usage limit is over"


def resume_text(key: str, words: str) -> str:
    return (
        f"You stopped on the usage limit; {words}. Go on with {key} where you stopped (orch ticket show "
        "shows the open tasks)."
    )
