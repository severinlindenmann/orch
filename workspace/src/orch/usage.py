"""Tokens per model, read from the conversation files a tool keeps for a ticket's sessions (ORCH-82).

Where they are comes from the adapter (session.transcript: dir_env, home, path such as
projects/{folder}/{session}.jsonl). Only <dir>/<first part>/*/<session>.jsonl (and <session>/subagents/*)
are read, one by one, in any start folder (a ticket may run in its own copy); a bad
line is skipped. Per file the result is cached by (path, size, mtime_ns) in .orch/run/usage-cache.json.
A conversation that worked on several tickets is split by ticket, step by step (_Sharing, ORCH-4717)."""

from __future__ import annotations

import contextlib
import json
import os
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from functools import cache as memoize
from pathlib import Path

from orch import adapters, modelpick, ticketindex, tickets
from orch.session_ids import valid_session_id

SCHEMA = "orch.usage/1"
FAMILIES = ("opus", "sonnet", "haiku", "fable")
CACHE_NAME = "usage-cache.json"


def family(model: object) -> str:
    low = str(model or "").lower()
    return next((f for f in FAMILIES if f in low), "other")


def _base(root: Path, agent: str, environ: Mapping[str, str] | None) -> Path | None:
    """The folder that holds one sub-folder per start folder, for an adapter whose transcript path is
    <first part>/{folder}/{session}.jsonl; None for an adapter that keeps none (or another layout)."""
    try:
        t = (adapters.load(agent, root).get("session") or {}).get("transcript")
    except Exception:
        return None
    if not t or list(t.get("path") or [])[1:] != ["{folder}", "{session}.jsonl"]:
        return None
    env = os.environ if environ is None else environ
    home = Path(env.get(t.get("dir_env") or "", "") or Path(env.get("HOME") or Path.home()) / t["home"])
    return home / t["path"][0]


def _cache_path(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / CACHE_NAME


def _load_cache(root: Path) -> dict:
    try:
        data = json.loads(_cache_path(root).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(root: Path, cache: dict) -> None:
    p = _cache_path(root)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass  # a cache that cannot be written only costs time


def _n(u: dict, k: str) -> int:
    v = u.get(k)
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


# List price in dollars per million tokens: (input, output, cache read); a cache write costs 1.25 x input.
# From Anthropic's price list (3 Nov 2026), keyed by model name without the vendor part. The longest name the
# model id contains wins; an unknown model
# of a known family takes the family's newest row, anything else counts no money (time still counts).
PRICES = {
    "fable-5-2": (8.0, 40.0, 0.20),
    "fable-5": (10.0, 50.0, 1.00),
    "opus-5-5": (4.0, 20.0, 0.20),
    "opus-5": (5.0, 25.0, 0.50),
    "opus-4": (5.0, 25.0, 0.50),
    "sonnet-5-5": (2.0, 10.0, 0.10),
    "sonnet-5": (2.0, 10.0, 0.20),
    "sonnet-4": (3.0, 15.0, 0.30),
    "haiku-5-5": (0.10, 0.50, 0.01),
    "haiku-4": (1.0, 5.0, 0.10),
}
FAMILY_PRICE = {"opus": "opus-5-5", "sonnet": "sonnet-5-5", "haiku": "haiku-5-5"}
# Helper working time: the gaps between two lines of a conversation, a gap longer than this counts as a pause.
PAUSE_SECONDS = 300
CACHE_VERSION = 4

# What says in a conversation which ticket its next steps are for (ORCH-4717): the line orch types at a start
# or for new input, and the agent's own orch commands that work on a ticket (never one that only reads it).
_REF = r"(t_[a-z0-9]{6,16}|[A-Za-z0-9]{2,4}-[1-9][0-9]{0,8})(?![\w-])"
_TYPED_FOR = re.compile(r"\s*(?:Your task for|New input on|Work on|Prepare|Continue) orch ticket " + _REF)
_WORKS_ON = re.compile(
    r"(?<![\w/.-])orch (?:check (?:start|done)|ask|run (?:input|claim)"
    r"|ticket (?:status|summary|tidy|prepared)) " + _REF
)


def price(model: object) -> tuple[float, float, float] | None:
    low = str(model or "").lower()
    best = max((k for k in PRICES if k in low), key=len, default=None)
    if best is None and family(low) in FAMILY_PRICE:
        best = FAMILY_PRICE[family(low)]
    return PRICES[best] if best else None


def _cost(model: object, plain: int, write: int, read: int, out: int) -> float:
    p = price(model)
    if p is None:
        return 0.0
    return (plain * p[0] + write * p[0] * 1.25 + read * p[2] + out * p[1]) / 1_000_000


def _stamp(d: dict) -> float | None:
    v = d.get("timestamp")
    if not isinstance(v, str):
        return None
    try:
        at = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp()


def _names_ticket(d: dict) -> str | None:
    """The ticket (id or key, lower case) this line turns the conversation to; None for most lines."""
    m = d.get("message")
    content = m.get("content") if isinstance(m, dict) else None
    if d.get("type") == "user":
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
        for b in blocks:
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str):
                hit = _TYPED_FOR.match(b["text"])
                if hit:
                    return hit.group(1).lower()
    elif d.get("type") == "assistant" and isinstance(content, list):
        found = None
        for b in content:
            given = b.get("input") if isinstance(b, dict) and b.get("type") == "tool_use" else None
            command = given.get("command") if isinstance(given, dict) else None
            if isinstance(command, str):
                found = (_WORKS_ON.findall(command) or [found])[-1]
        return found.lower() if found else None
    return None


def _nothing() -> dict:
    return {"use": {}, "cost": 0.0, "secs": 0}


def _read_file(path: Path, window: tuple[float, float] | None = None) -> dict:
    """One transcript: {"use": {family: {"in": n, "out": n}}, "cost": dollars at list price, "secs": working
    seconds, "at": its first dated line (inside `window`), "spans": [...]}. A span is a stretch of work on one
    ticket: the same use, cost and secs, "ref" (the ticket's id or key, "" before the first one is named) and
    "at" (when it began). Each message id counts once (its last usage), in the stretch it began in. Working
    time = the sum of the gaps between two dated lines, a gap over PAUSE_SECONDS left out; with `window` only
    the gaps inside (start, end)."""
    seen: dict[str, tuple[int, str, int, int, float]] = {}
    anon = 0
    first = last = None
    spans: list[dict] = [{"ref": "", "at": None, "use": {}, "cost": 0.0, "secs": 0.0}]
    try:
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                at = _stamp(d)
                if at is not None:
                    if first is None and (window is None or window[0] <= at <= window[1]):
                        first = at
                    inside = window is None or (last is not None and window[0] <= last and at <= window[1])
                    if last is not None and 0 < at - last <= PAUSE_SECONDS and inside:
                        spans[-1]["secs"] += at - last
                    last = at if last is None else max(last, at)
                m = d.get("message")
                u = m.get("usage") if isinstance(m, dict) and d.get("type") == "assistant" else None
                if isinstance(u, dict):
                    mid = m.get("id")
                    if not isinstance(mid, str) or not mid:
                        anon += 1
                        mid = f"_anon{anon}"
                    plain, write = _n(u, "input_tokens"), _n(u, "cache_creation_input_tokens")
                    read, out = _n(u, "cache_read_input_tokens"), _n(u, "output_tokens")
                    seen[mid] = (
                        seen[mid][0] if mid in seen else len(spans) - 1,
                        family(m.get("model")),
                        plain + write + read,
                        out,
                        _cost(m.get("model"), plain, write, read, out),
                    )
                ref = _names_ticket(d)
                if ref and ref != spans[-1]["ref"]:
                    spans.append({"ref": ref, "at": last, "use": {}, "cost": 0.0, "secs": 0.0})
    except OSError:
        return {**_nothing(), "at": None, "spans": []}
    for n, fam, i, o, c in seen.values():
        _add(spans[n]["use"], {fam: {"in": i, "out": o}})
        spans[n]["cost"] += c
    whole = _nothing()
    for sp in spans:
        _add(whole["use"], sp["use"])
        whole["cost"] += sp["cost"]
        whole["secs"] += sp["secs"]
    whole["secs"] = int(whole["secs"])
    return {**whole, "at": first, "spans": spans}


MISS_RETRY = 600  # a session whose conversation was not found is looked for again after this many seconds


_Candidates = Callable[[Path, str], list[Path]]


def _batch_folders(items: list[dict]) -> _Candidates:
    """Index only on a second cold lookup in this pass. One missing session just needs a filename probe."""
    folders: dict[Path, list[Path]] = {}

    @memoize
    def index(proj):
        wanted = {
            sid.casefold() + ".jsonl"
            for t in items
            if isinstance(t, dict) and isinstance(t.get("id"), str)
            for _, sid in _conversations(t)
            if valid_session_id(sid)
        }
        names: dict[str, list[Path]] = {}
        unlisted = []
        for folder in folders[proj]:
            try:
                files = os.listdir(folder)
            except NotADirectoryError:
                continue
            except OSError:
                unlisted.append(folder)  # a traversable folder need not allow listing
                continue
            for name in wanted.intersection(f.casefold() for f in files):
                names.setdefault(name, []).append(folder)
        return names, unlisted

    def candidates(proj, filename):
        if proj not in folders:
            folders[proj] = sorted(proj.iterdir())
            return folders[proj]
        names, unlisted = index(proj)
        return sorted([*names.get(filename.casefold(), ()), *unlisted])

    return candidates


def _files(proj: Path, sid: str, where: dict | None = None, lookup: _Candidates | None = None) -> list[Path]:
    """The conversation files of one session: <proj>/<folder>/<sid>.jsonl and its helpers' files. `where`
    remembers the folders a session was found in (and when it was missed), so a dashboard refresh does not
    list thousands of folders for every session (ORCH-189: 5 s per refresh before)."""
    if not proj.is_dir() or not valid_session_id(sid):
        return []
    import time

    where = {} if where is None else where
    known = where.get(sid)
    folders: list[Path] = []
    if (
        isinstance(known, list)
        and known
        and all((proj / d / f"{sid}.jsonl").is_file() for d in known if isinstance(d, str))
    ):
        folders = [proj / d for d in known if isinstance(d, str)]
    elif isinstance(known, dict) and time.time() - float(known.get("miss") or 0) < MISS_RETRY:
        return []
    else:
        try:
            filename = f"{sid}.jsonl"
            candidates = sorted(proj.iterdir()) if lookup is None else lookup(proj, filename)
            folders = [d for d in candidates if (d / filename).is_file()]
        except OSError:
            folders = []
        where[sid] = [d.name for d in folders] if folders else {"miss": time.time()}
    found: list[Path] = []
    for d in folders:
        found.append(d / f"{sid}.jsonl")
        sub = d / sid / "subagents"
        if sub.is_dir():
            found.extend(sorted(p for p in sub.glob("*.jsonl") if p.is_file()))
    return found


def _add(total: dict, part: dict) -> None:
    for fam, v in part.items():
        t = total.setdefault(fam, {"in": 0, "out": 0})
        t["in"] += v["in"]
        t["out"] += v["out"]


def _conversations(ticket: dict) -> list[tuple[str, str]]:
    """(agent, session id) of every conversation the ticket remembers, each once: the ones in use and the ones
    a fresh start replaced (`earlier`), whose work was paid for too."""
    out: dict[tuple[str, str], None] = {}
    sessions = ticket.get("sessions")
    for s in sessions if isinstance(sessions, list) else []:
        if not isinstance(s, dict) or not isinstance(s.get("agent"), str):
            continue
        for e in [s, *(s.get("earlier") if isinstance(s.get("earlier"), list) else [])]:
            if isinstance(e, dict) and isinstance(e.get("id"), str):
                out[(s["agent"], e["id"])] = None
    return list(out)


class _Sharing:
    """Whose steps are whose in a conversation that several tickets remember (ORCH-4717: each of five tickets
    showed the whole conversation). One per pass: it looks a ticket up at most once."""

    def __init__(self, root: Path, items: list[dict]):
        self.root = Path(root)
        self.names: dict[str, str] = {}  # id or key, lower case -> ticket id
        self.held: dict[str, set[str]] = {}  # ticket id -> its conversations
        self.near: dict[str, set[str]] = {}  # conversation -> tickets that may remember it
        self.listed = False  # whether `near` holds the tickets that are not in `items` too
        self.spans: dict[str, list[tuple[float | None, str | None]]] = {}  # conversation -> who, from when
        for t in items:
            if isinstance(t, dict) and isinstance(t.get("id"), str):
                self._know(t)

    def _know(self, t: dict) -> None:
        self.names[t["id"].lower()] = t["id"]
        if isinstance(t.get("key"), str):
            self.names[t["key"].lower()] = t["id"]
        self.held[t["id"]] = {sid for _, sid in _conversations(t)}
        for sid in self.held[t["id"]]:
            self.near.setdefault(sid, set()).add(t["id"])

    def _list(self) -> None:
        """Add to `near` what every ticket file remembers, from the ticket index (ORCH-5544: the computer's
        own record of sessions keeps only the newest 500 and knows nothing of another computer's)."""
        try:
            rows = ticketindex.rows(self.root, include_hidden=True)
        except Exception:  # noqa: BLE001 - no index (or a broken one): every ticket
            rows = [
                {"id": t["id"], "conversations": [sid for _, sid in _conversations(t)]}
                for t in tickets.list_all(self.root, include_general=True)
            ]
        for r in rows:
            for sid in r.get("conversations") or []:
                self.near.setdefault(sid, set()).add(r["id"])
        self.listed = True

    def _holders(self, sid: str) -> set[str]:
        """The tickets that remember this conversation. Only one of them that is not in `items` is read, once;
        a ticket that is gone or cannot be read holds nothing."""
        if not self.listed:
            self._list()
        out = set()
        for tid in list(self.near.get(sid, ())):
            if tid not in self.held:
                self.held[tid] = set()
                with contextlib.suppress(Exception):
                    self._know(tickets.load(self.root, tid))
            if sid in self.held[tid]:
                out.add(tid)
        return out

    def part(self, tid: str, sid: str, hit: dict, helper: bool) -> dict:
        """What of one file (`hit`: _read_file's answer) belongs to the ticket. `helper`: a file of a helper
        the conversation started, which works for the ticket the conversation was on then."""
        everyone = self._holders(sid) | {tid}
        if len(everyone) == 1:
            return hit
        spans = hit.get("spans") or []
        if not helper:
            owners: list[str | None] = []
            for sp in spans:  # a ticket that does not remember this conversation: work for the one before
                who = self.names.get(sp["ref"])
                owners.append(who if who in everyone else owners[-1] if owners else None)
            start = next((o for o in owners if o), None)  # reading in comes before the first ticket is named
            self.spans[sid] = [(sp["at"], o or start) for sp, o in zip(spans, owners, strict=True)]
        marks = self.spans.get(sid) or []
        if helper:
            at = hit.get("at")
            then = [o for since, o in marks if since is None or at is None or since <= at]
            parts = [(hit, then[-1] if then else None)]
        else:
            parts = [(sp, o) for sp, (_, o) in zip(spans, marks, strict=True)]
        out = _nothing()
        turn, n = sorted(everyone).index(tid), len(everyone)
        for sp, who in parts:
            if who == tid:
                _add(out["use"], sp["use"])
                out["cost"] += sp["cost"]
                out["secs"] += sp["secs"]
            elif who is None:  # nothing says which ticket: equal shares, so the sum stays the real one
                even = {f: {k: v // n + (turn < v % n) for k, v in u.items()} for f, u in sp["use"].items()}
                _add(out["use"], even)
                out["cost"] += sp["cost"] / n
                out["secs"] += sp["secs"] / n
        return out


def _scan(
    root: Path,
    ticket: dict,
    environ: Mapping[str, str] | None,
    cache: dict,
    live: set,
    bases: dict | None = None,
    lookup: _Candidates | None = None,
    sharing: _Sharing | None = None,
) -> dict:
    """{"use": tokens per family, "cost": dollars at list price, "seconds": helper working time} of a ticket's
    conversations; of one that other tickets share only this ticket's part. Time counts the main conversation
    only: helpers it starts run beside it, not after it.
    `bases`: the transcript folder per agent, shared by a pass over many tickets (ORCH-522: looking the agent
    up again for each of 9,000 finished tickets took 4 s); `sharing` likewise."""
    total: dict = {}
    cost, secs = 0.0, 0.0
    bases = {} if bases is None else bases
    sharing = _Sharing(root, [ticket]) if sharing is None else sharing
    for agent, sid in _conversations(ticket):
        if agent not in bases:
            bases[agent] = _base(root, agent, environ)
        base = bases[agent]
        if base is None:
            continue
        where = cache.setdefault("_where", {})
        if not isinstance(where, dict):
            where = cache["_where"] = {}
        for f in _files(base, sid, where, lookup):
            try:
                st = f.stat()
            except OSError:
                continue
            key = str(f)
            live.add(key)
            sig = [st.st_size, st.st_mtime_ns]
            hit = cache.get(key)
            if not (
                isinstance(hit, dict)
                and hit.get("sig") == sig
                and hit.get("v") == CACHE_VERSION
                and isinstance(hit.get("use"), dict)
            ):
                hit = {"sig": sig, "v": CACHE_VERSION, **_read_file(f)}
                cache[key] = hit
            helper = f.parent.name == "subagents"
            mine = sharing.part(ticket.get("id") or "", sid, hit, helper)
            _add(total, mine["use"])
            cost += float(mine.get("cost") or 0)
            if not helper:
                secs += mine.get("secs") or 0
    return {"use": total, "cost": round(cost, 4), "seconds": int(secs)}


def worked_seconds(
    root: Path, ticket: dict, start: float, end: float, environ: Mapping[str, str] | None = None
) -> int | None:
    """The helper's working time on this ticket between two moments (a run's start and end), counted as
    `_scan` does; None when no conversation of the ticket was at work then (a tool that keeps none)."""
    sharing = _Sharing(root, [ticket])
    secs, found = 0.0, False
    for agent, sid in _conversations(ticket):
        base = _base(root, agent, environ)
        for f in _files(base, sid) if base is not None else []:
            if f.parent.name == "subagents":
                continue
            hit = _read_file(f, (start, end))
            if hit["at"] is not None:  # at work then, though maybe with no two lines close together
                found = True
                secs += sharing.part(ticket["id"], sid, hit, False)["secs"]
    return int(secs) if found else None


def _usage(root: Path, ticket: dict, environ: Mapping[str, str] | None, cache: dict, live: set) -> dict:
    return _scan(root, ticket, environ, cache, live)["use"]


def spend(root: Path, items: list[dict], environ: Mapping[str, str] | None = None) -> dict:
    """{ticket id: {"cost": dollars, "seconds": n}} for tickets with helper sessions; one cache read and write
    for all of them (the dashboard asks for every listed ticket at once)."""
    root = Path(root)
    cache = _load_cache(root)
    before = json.dumps(cache, sort_keys=True)
    out = {}
    bases: dict = {}
    lookup = _batch_folders(items)
    sharing = _Sharing(root, items)
    for t in items:
        if not isinstance(t, dict) or not t.get("sessions") or not isinstance(t.get("id"), str):
            continue
        r = _scan(root, t, environ, cache, set(), bases, lookup, sharing)
        if r["use"] or r["seconds"]:
            out[t["id"]] = {"cost": r["cost"], "seconds": r["seconds"]}
    if json.dumps(cache, sort_keys=True) != before:
        _save_cache(root, cache)
    return out


def ticket_usage(root: Path, ticket: dict, environ: Mapping[str, str] | None = None) -> dict:
    root = Path(root)
    cache = _load_cache(root)
    before = json.dumps(cache, sort_keys=True)
    out = _usage(root, ticket, environ, cache, set())
    if json.dumps(cache, sort_keys=True) != before:
        _save_cache(root, cache)
    return out


def _moved_up(ticket: dict) -> bool:
    """orch or the helper moved this ticket up to Opus (the stored model choice says so, not the history)."""
    return modelpick.moved_up(ticket)


def _who(owner: object) -> str:
    return owner.strip() if isinstance(owner, str) else ""


def _member() -> dict:
    return {"finished": 0, "open": 0, "seconds": 0, "cost": 0.0}


def _counted(root: Path, cutoff: str):
    """The tickets workspace_usage counts, by creation time: every unfinished ticket and every ticket
    changed since `cutoff` (a finished ticket last changed before it was finished before it too, as done_at
    <= updated_at, and adds nothing). With the ticket index (ORCH-521) only those files are read (ORCH-522:
    `orch tokens` read every ticket, 7 s at 10,000); without it every ticket."""
    try:
        rows = ticketindex.rows(root)
    except Exception:  # noqa: BLE001 - no index (or a broken one): every ticket, as before
        yield from tickets.list_all(root)
        return
    for r in rows:
        changed = str(r.get("updated_at") or r.get("created_at") or "")
        if r.get("status") in ("done", "dropped") and changed < cutoff:
            continue
        try:
            yield tickets.load(root, r["id"])
        except Exception:  # noqa: BLE001, S112 - a ticket that cannot be read is left out (as list_all skips it)
            continue


def workspace_usage(root: Path, days: int = 30, environ: Mapping[str, str] | None = None) -> dict:
    root = Path(root)
    cutoff = (datetime.now(UTC) - timedelta(days=max(days, 0))).isoformat()
    cache = _load_cache(root)
    before = json.dumps(cache, sort_keys=True)
    live: set = set()
    rows, totals, moved, with_model = [], {}, 0, 0
    cost, secs = 0.0, 0
    team: dict = {}
    finished = 0
    # the finished tickets a helper worked on, and their own cost and time: the "each" beside Tickets finished
    # (the totals above hold the open tickets too, so they are no average of the finished ones)
    finished_use = {"tickets": 0, "cost": 0.0, "seconds": 0}
    bases: dict = {}
    counted = list(_counted(root, cutoff))  # every unfinished ticket is in it, so the Stuck count below holds
    lookup = _batch_folders(counted)
    sharing = _Sharing(root, counted)
    # ORCH-476: the one Stuck count (the ticket rule or a stuck helper), as every page shows
    from orch import counts

    try:
        # ORCH-3401: the one Blocked count (a stopped login or add-on too), as Home and `orch counts` say
        stuck = counts.now(root)["blocked"]["count"]
    except Exception:  # noqa: BLE001  (a run that cannot be read never breaks the usage view)
        stuck = sum(1 for t in counted if t.get("status") not in ("done", "dropped") and tickets.stuck_why(t))
    for t in counted:
        who = _who(t.get("owner"))
        status = t.get("status")
        done_now = False
        if status not in ("done", "dropped"):
            team.setdefault(who, _member())["open"] += 1
        elif status == "done" and str(t.get("done_at") or t.get("updated_at") or "") >= cutoff:
            team.setdefault(who, _member())["finished"] += 1
            finished += 1
            done_now = True
        if str(t.get("updated_at") or t.get("created_at") or "") < cutoff:
            continue
        m = t.get("model")
        name = m.get("name") if isinstance(m, dict) else None
        if name:
            with_model += 1
        r = _scan(root, t, environ, cache, live, bases, lookup=lookup, sharing=sharing)
        use = r["use"]
        if not use:
            continue
        cost += r["cost"]
        secs += r["seconds"]
        if done_now:
            finished_use["tickets"] += 1
            finished_use["cost"] = round(finished_use["cost"] + r["cost"], 4)
            finished_use["seconds"] += r["seconds"]
        member = team.setdefault(who, _member())
        member["cost"] = round(member["cost"] + r["cost"], 4)
        member["seconds"] += r["seconds"]
        up = _moved_up(t)
        moved += up
        _add(totals, use)
        rows.append(
            {
                "id": t["id"],
                "key": t.get("key") or t["id"],
                "title": t.get("title") or "",
                "models": use,
                "total": sum(v["in"] + v["out"] for v in use.values()),
                "moved_up": up,
                "model": name,
                "owner": t.get("owner") or "",
                "status": t.get("status") or "",
                "cost": r["cost"],
                "seconds": r["seconds"],
            }
        )
    rows.sort(key=lambda r: -r["total"])
    for k in [k for k in cache if not k.startswith("_") and k not in live and not Path(k).exists()]:
        del cache[k]
    if json.dumps(cache, sort_keys=True) != before:
        _save_cache(root, cache)
    return {
        "schema": SCHEMA,
        "days": days,
        "tickets": rows,
        "totals": totals,
        "cost": round(cost, 2),
        "seconds": secs,
        "finished": finished,
        "finished_use": finished_use,
        "stuck": stuck,
        # ORCH-189 manager view: per owner ("" = nobody), finished in the window, open now, helper time, money
        "team": [
            {"owner": k, **v} for k, v in sorted(team.items(), key=lambda kv: (-kv[1]["seconds"], kv[0]))
        ],
        "moved_up": moved,
        "with_model": with_model,
    }


MIN_FOR_RANGE = 3  # finished tickets needed before a range means anything


def _quantile(values: list[float], q: float) -> float:
    v = sorted(values)
    pos = (len(v) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def _round_minutes(m: float) -> int:
    step = 5 if m >= 10 else 1
    return max(1, int(round(m / step) * step))


def estimate_range(root: Path, environ: Mapping[str, str] | None = None) -> dict | None:
    """ORCH-297: the range shown before Start, a program's answer from this workspace's own finished tickets
    (no AI call): the middle half (25th to 75th percentile) of helper time and of cost. None while fewer than
    MIN_FOR_RANGE finished tickets have a recorded time.
    {"minutes": [lo, hi], "cost": [lo, hi] | None, "n": n}."""
    root = Path(root)
    cache = _load_cache(root)
    before = json.dumps(cache, sort_keys=True)
    mins: list[float] = []
    costs: list[float] = []
    bases: dict = {}
    items = list(tickets.list_all(root))
    # ORCH-6713: without it each conversation that is not on this computer looked through every project folder
    lookup = _batch_folders(items)
    sharing = _Sharing(root, items)
    for t in items:
        if t.get("status") != "done" or not t.get("sessions"):
            continue
        r = _scan(root, t, environ, cache, set(), bases, lookup=lookup, sharing=sharing)
        if r["seconds"] >= 60:
            mins.append(r["seconds"] / 60)
            if r["cost"] > 0:
                costs.append(r["cost"])
    if json.dumps(cache, sort_keys=True) != before:
        _save_cache(root, cache)
    if len(mins) < MIN_FOR_RANGE:
        return None
    lo, hi = _round_minutes(_quantile(mins, 0.25)), _round_minutes(_quantile(mins, 0.75))
    if hi <= lo:
        hi = lo + (5 if lo >= 10 else 1)
    cost = None
    if len(costs) >= MIN_FOR_RANGE:
        c_lo, c_hi = round(_quantile(costs, 0.25), 2), round(_quantile(costs, 0.75), 2)
        cost = [c_lo, max(c_hi, c_lo)]
    return {"minutes": [lo, hi], "cost": cost, "n": len(mins)}


def range_words(rng: object) -> str:
    """ "about 20-40 min · $1.00-$3.00" for estimate_range's answer; "" for none."""
    if not isinstance(rng, dict) or not isinstance(rng.get("minutes"), list) or len(rng["minutes"]) != 2:
        return ""
    lo, hi = rng["minutes"]
    time = f"{lo}-{hi} min" if hi < 60 else f"{duration(lo * 60)} to {duration(hi * 60)}"
    cost = rng.get("cost")
    extra = f" · {money(cost[0])}-{money(cost[1])}" if cost and cost[1] > 0 else ""
    return f"about {time}{extra}"


def _short(v: int) -> str:
    # 999,950 and up rounds to a million: "1.0M", never "1000.0k"
    return f"{v / 1_000_000:.1f}M" if v >= 999_950 else f"{v / 1000:.1f}k" if v >= 1000 else str(v)


def duration(seconds: object) -> str:
    """Working time in plain words: "45 min", "2 h 5 min", "–" for none."""
    n = int(seconds) if isinstance(seconds, int | float) and not isinstance(seconds, bool) else 0
    m = round(n / 60)
    if n <= 0:
        return "–"
    if m < 1:
        return "under 1 min"
    return (f"{m // 60} h" + (f" {m % 60} min" if m % 60 else "")) if m >= 60 else f"{m} min"


def money(cost: object) -> str:
    v = float(cost) if isinstance(cost, int | float) and not isinstance(cost, bool) else 0.0
    return f"${v:,.2f}" if round(v, 2) > 0 else "–"  # nothing recorded is not "free"


def text(data: dict, top: int = 5) -> str:
    if not data["tickets"]:
        return f"No model use in the last {data['days']} days."
    lines = [f"{f}: {_short(v['in'])} in, {_short(v['out'])} out" for f, v in sorted(data["totals"].items())]
    lines.append(f"Helper time: {duration(data.get('seconds'))} · {money(data.get('cost'))} at list price")
    lines.append(f"Moved up to Opus: {data['moved_up']} of {data['with_model']} tickets with a model")
    lines.append("Most tokens:")
    lines += [
        f"  {r['key']}  {_short(r['total'])}  {money(r.get('cost'))}  {r['title']}"
        for r in data["tickets"][:top]
    ]
    return "\n".join(lines)
