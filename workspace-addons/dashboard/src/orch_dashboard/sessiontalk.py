"""The helper's real conversation for a Focus pane's Chat view (ORCH-2204, read-only).

Since ORCH-3273 each answer also carries what the helper did before it (its steps, from orch.session_steps: what
ran, ok or failed, the first and last lines of the output) and what came out (pull requests, links orch printed
for sharing, previews, files it added to this ticket), so the person never needs the terminal to copy a link or
see a picture. Steps after the last answer come as an answer with no words ("working" while one still runs).
A file shows only when it is in this ticket's own folder now (the file pass checks it again when it is opened).

orch reads the newest turns of the ticket's session in use from the tool's own saved conversation
(orch.session_history, where the adapter says it is); nothing is copied or stored. A tool that keeps no readable
conversation (or a file that is gone) answers {"available": false}: the Chat then shows the ticket's summary and
says so. orch's own notices to the helper (its start text, "New input on ...") are left out: the person's messages
come from the ticket, where orch keeps them. Each answer is kept while the file stays the same, so polling panes
read a long conversation only when it grew.

What looks like a key, token or password, and every stored key value of the workspace, is shown as [hidden]
(ORCH-2352, security L3 of #3328): the same scrub the phone view uses, so a secret the helper printed does not
land on a shared screen or in a screenshot (R5.2).
"""

from __future__ import annotations

import time
from pathlib import Path

from orch_dashboard import notices

TURNS = 60  # turns returned, the newest
TEXT = 4000  # characters of one turn; a longer one says "long" and "Show all" reads it whole (turn_text)
STEPS = 50  # steps shown per answer (failed and running ones first kept); the rest is counted
RESULTS = 12  # results shown per answer
LINE = 400  # characters of one shown output line
SHOW_MAX = 20000  # characters of one answer Show all can show (the scrub's own limit, phone_view.TEXT_CUT)
TOO_LONG = "The rest of this answer is too long to show here."
CMD = 4000  # characters of a shown command
CARDS = 20  # subagent cards shown, the newest (ORCH-3564)
_CACHE: dict[tuple, tuple[dict, float | None]] = {}  # key -> (answer, kept until: see talk)
_CACHE_MAX = 32
NONE = {"available": False, "turns": [], "more": False}


def _current(ticket: dict) -> tuple[str, str] | None:
    """(agent, session id) of the session in use: the newest one the ticket remembers."""
    from orch.session_ids import valid_session_id

    best = None
    for s in ticket.get("sessions") or []:
        if (
            not isinstance(s, dict)
            or not isinstance(s.get("agent"), str)
            or not valid_session_id(s.get("id"))
        ):
            continue
        if best is None or str(s.get("last_used") or "") > str(best.get("last_used") or ""):
            best = s
    return (best["agent"], best["id"]) if best else None


def _cut(text: str) -> str:
    return text if len(text) <= TEXT else text[: TEXT - 1].rstrip() + "…"


def _safe(text: str, hide) -> str:
    """One turn's text with secrets as [hidden], in the phone view's order (phone_view._clip): the stored
    values on the raw text, the pattern scrub, the stored values again (cleaning can join a split value), all
    on the whole turn before any cut. A scrub that fails shows nothing of the turn, never the raw text."""
    try:
        from orch import phone_view

        return hide.hide_text(phone_view.redact(hide.hide_text(text)))
    except Exception:  # noqa: BLE001 - never a pass
        return "[hidden]"


def _ticket_file(root: Path, tid: str, r: dict) -> bool:
    """A result file of this ticket that is there now: inside its artifacts or evidence folder, no link on the way,
    never a secrets or key file."""
    if r.get("ticket") != tid or r.get("where") not in ("artifacts", "evidence"):
        return False
    name = str(r.get("name") or "")
    low = name.lower().rsplit("/", 1)[-1]
    if not name or low.startswith(".env") or low.endswith((".pem", ".key", ".p12", ".p8")) or "secret" in low:
        return False
    top = root / ".orch" / "tickets"
    raw = top / tid / r["where"]
    f = raw / name
    try:
        # no link anywhere from the tickets folder down: not the ticket, its folder nor a folder inside
        chain = [p for p in [f, *f.parents] if p.is_relative_to(top) and p != top]
        if any(p.is_symlink() for p in chain):
            return False
        return f.resolve().is_relative_to(raw.resolve()) and f.is_file()
    except (OSError, ValueError):
        return False


def _step_out(s: dict, safe, root: Path | None = None) -> dict:
    out = {k: s[k] for k in ("id", "at", "state") if s.get(k) is not None}
    out["words"] = safe(str(s.get("words") or "Used a tool"))
    for k in ("exit", "plus", "minus", "out_lines", "end"):
        if s.get(k) is not None:
            out[k] = s[k]
    # ORCH-4589: the Chat's Files and links. The file a step read or wrote (relative to the workspace, or only its
    # name when it lies outside), the tool's name, the page it read; whether "See change" can show the change
    # (the change itself is read on the click: /api/chat-file?s=<step>)
    if isinstance(s.get("tool"), str) and len(s["tool"]) <= 64:
        out["tool"] = s["tool"]
    if s.get("path") and root is not None:
        from orch_dashboard import chatfiles

        where = chatfiles.shown(root, str(s["path"]))
        p = safe(where["path"])
        if "[hidden]" not in p:
            out["file"] = {**where, "path": p}
            if where.get("outside") or not chatfiles.allowed(p):
                out["file"]["locked"] = True  # listed by name, never opened (a key-like or hidden file)
            elif s.get("change"):
                out["change"] = True
    if s.get("url"):
        u = safe(str(s["url"]))
        if u == s["url"] and u.startswith(("https://", "http://")):
            out["url"] = u
    # secrets are hidden on the whole text first, then it is cut for showing
    if s.get("cmd"):
        c = safe(s["cmd"])
        out["cmd"] = c if len(c) <= CMD else c[: CMD - 1] + "…"
    if s.get("out"):
        out["out"] = "\n".join(
            x if len(x) <= LINE else x[: LINE - 1] + "…" for x in safe(s["out"]).split("\n")
        )
    n = s.get("note")
    if isinstance(n, dict) and isinstance(n.get("kind"), str):
        out["note"] = _note_out(n, safe)
    t = s.get("test")
    if isinstance(t, dict):
        out["test"] = {
            "passed": t["passed"],
            "failed": t["failed"],
            "names": [safe(n) for n in t.get("names") or []],
        }
    return out


_NOTE_FIXED = {"kind", "sev", "what", "fixed", "ok", "new", "by"}  # a program's own words, never the helper's


def _note_out(n: dict, safe) -> dict:
    """A step's note (ORCH-3275: orch said no, a handover, a ticket changed, ...) with every text scrubbed.
    The scrub runs on the whole text the note was taken from ("src"): when it hid anything there, the note's
    own texts are left out too (a key cut away from its label would no longer look like a key)."""
    src = n.get("src")
    dirty = isinstance(src, str) and safe(src) != src

    def clean(v, key=""):
        if isinstance(v, str):
            if dirty and key not in _NOTE_FIXED:
                return "[hidden]"
            return safe(v)
        if isinstance(v, bool) or v is None or isinstance(v, (int, float)):
            return v
        if isinstance(v, list):
            return [clean(x, key) for x in v[:20]]
        if isinstance(v, dict):
            return {str(k): clean(x, str(k)) for k, x in v.items() if k != "src"}
        return None

    return clean({k: v for k, v in n.items() if k != "src"})


def _pick_steps(steps: list[dict]) -> tuple[list[dict], int]:
    """At most STEPS, in order: every failed or running one kept first, then the newest of the rest."""
    if len(steps) <= STEPS:
        return steps, 0
    must = [i for i, s in enumerate(steps) if s.get("state") in ("failed", "running")][-STEPS:]
    rest = [i for i in range(len(steps)) if i not in set(must)]
    keep = sorted(must + rest[len(rest) - (STEPS - len(must)) :] if STEPS > len(must) else must)
    return [steps[i] for i in keep], len(steps) - len(keep)


def _answer(root: Path, tid: str, turn: dict | None, steps: list[dict], seen: set, safe) -> dict:
    """One helper answer: its words, the steps before it and what they made (each result once per session)."""
    out: list[dict] = []
    for s in steps:
        for r in s.get("found") or []:
            if r.get("kind") == "file":
                if not _ticket_file(root, tid, r):
                    continue
                key = ("file", r["where"], r["name"])
                item = {
                    "kind": "file",
                    "where": r["where"],
                    "name": safe(r["name"]),
                    "at": s.get("end") or s.get("at"),
                }
            else:
                url = safe(str(r.get("url") or ""))
                if not url.startswith(("https://", "http://")) or "[hidden]" in url.split("#")[0]:
                    continue
                key = ("url", url)
                item = {"kind": r["kind"], "url": url, "at": s.get("end") or s.get("at")}
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
    shown, hidden = _pick_steps(steps)
    a: dict = {"w": "h", "text": "", "at": None}
    if turn is not None:
        text = safe(turn["text"])
        a = {"w": "h", "text": _cut(text), "at": turn.get("at"), "id": turn.get("id")}
        if len(text) > TEXT:
            a["long"] = True
        if isinstance(turn.get("cost"), (int, float)) and turn["cost"] > 0:  # ORCH-3275: at list price
            a["cost"] = round(float(turn["cost"]), 4)
            if turn.get("model") in ("opus", "sonnet", "haiku", "fable"):
                a["model"] = turn["model"]
    elif steps:
        a["at"] = steps[-1].get("end") or steps[-1].get("at")
        a["working"] = any(s.get("state") == "running" for s in steps)
    if steps:
        a["steps"] = [_step_out(s, safe, root) for s in shown]
        if hidden:
            a["steps_more"] = hidden
    if out:
        a["out"] = out[:RESULTS]
        if len(out) > RESULTS:
            a["out_more"] = len(out) - RESULTS
    return a


def _read(root: Path, tid: str):
    """(agent, sid, file stat) of the session in use, or None."""
    from orch import adapters, tickets

    cur = _current(tickets.load(root, tid))
    if cur is None:
        return None
    hit = adapters.history_file(cur[0], cur[1], root)
    if hit is None:
        return None
    return cur, hit[0].stat()


def _launched(root: Path, tid: str) -> dict:
    """{tool use id: {what, since}} of the subagents the session in use started and that have not finished
    (orch.bgwork reads them from the same saved conversation); empty when it cannot be read."""
    try:
        from orch import adapters, bgwork, tickets

        cur = _current(tickets.load(root, tid))
        hit = adapters.history_file(cur[0], cur[1], root) if cur else None
        return bgwork.read(hit[0])["agents"] if hit else {}
    except Exception:  # noqa: BLE001 - no running cards, never an error
        return {}


def scrubber(root: Path):
    """A function that hides secrets in a text the way the Chat's steps are hidden, or None when the stored keys
    cannot be read (then nothing is shown)."""
    hide = _hider(root)
    if hide is None:
        return None
    return lambda text: _safe(text, hide)


def _hider(root: Path):
    try:
        from orch import phone_results

        return phone_results.value_hider(root)
    except Exception:  # noqa: BLE001 - no stored keys readable: no conversation
        return None


def talk(root: Path, tid: str) -> dict:
    """{"available", "turns": [{w: "h"|"y", text, at, id?, long?, steps?, steps_more?, out?, working?}, and the
    subagent cards {w: "n", at, end?, since?, name, engine, state, teaser, text, tech?} after them], "more"},
    oldest first."""
    try:
        from orch import session_history, session_steps
    except ImportError:
        return dict(NONE)
    try:
        got = _read(root, tid)
        if got is None:
            return dict(NONE)
        cur, st = got
    except Exception:  # noqa: BLE001 - an unknown ticket or an odd file is simply no conversation
        return dict(NONE)
    key = (str(root), tid, *cur, st.st_mtime_ns, st.st_size)
    kept = _CACHE.get(key)
    # kept while the file is unchanged, but not past the time a running card in it is let go (notices.running):
    # a helper stopped while its own helper ran never writes the file again, and the card said "running" for good
    if kept is not None and (kept[1] is None or time.time() < kept[1]):
        return kept[0]
    h = session_steps.read(cur[0], cur[1], root=root)
    if not h["found"]:
        return dict(NONE)
    hide = _hider(root)
    if hide is None:  # the stored keys cannot be read: no conversation (the Chat shows the ticket's summary)
        return dict(NONE)
    memo: dict[str, str] = {}

    def safe(text: str) -> str:
        if text not in memo:
            memo[text] = _safe(text, hide)
        return memo[text]

    # (kind, turn, steps): a person's message, or an answer with the steps before it (no words: the helper is
    # still at it, or stopped before it said something)
    groups: list[tuple[str, dict | None, list[dict]]] = []
    pending: list[dict] = []
    cards: list[dict] = []  # ORCH-3564: the helper's own subagents, one card per task
    launched = {it["id"]: it.get("at") for it in h["items"] if it["t"] == "step"}
    for it in h["items"]:
        if it["t"] == "step":
            pending.append(it)
        elif it["role"] == "user":
            if it["text"].startswith(session_history.ORCH_TYPED):
                continue
            got = notices.parse(it["text"])
            if got is not None:
                # shown from its launch on (the running card it turns into), else from the notice
                start = launched.get("s" + got["tool"][-40:]) if got.get("tool") else None
                notices.merge(cards, got, it.get("at"), safe)
                c = next(c for c in cards if (got.get("task") or got.get("tool")) in c["_keys"])
                if start and (not c.get("at") or start < c["at"]):
                    c["at"] = start
                continue
            if pending:
                groups.append(("h", None, pending))
                pending = []
            groups.append(("y", it, []))
        else:
            groups.append(("h", it, pending))
            pending = []
    if pending:
        groups.append(("h", None, pending))
    groups = [g for g in groups if g[2] or (g[1] and g[1]["text"].strip())]
    seen: set = set()
    turns = []
    for w, it, steps in groups[-TURNS:]:
        if w == "y":
            turns.append({"w": "y", "text": _cut(safe(it["text"])), "at": it.get("at")})
        else:
            turns.append(_answer(root, tid, it, steps, seen, safe))
    agents = _launched(root, tid)
    now = time.time()
    notices.running(cards, agents, safe, now)
    ends = [
        a["since"] + notices.RUNNING_MAX
        for a in agents.values()
        if isinstance(a.get("since"), (int, float)) and a["since"] + notices.RUNNING_MAX >= now
    ]
    first = turns[0].get("at") if turns else None
    # a card from before the turns shown is left out with them, unless it still runs
    turns += [
        c
        for c in notices.finish(cards[-CARDS:])
        if c["state"] == "running" or not first or not c.get("at") or c["at"] >= first
    ]
    out = {"available": True, "turns": turns, "more": h["cut"] or len(groups) > TURNS}
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[key] = (out, min(ends) if ends else None)
    return out


def turn_text(root: Path, tid: str, turn: str) -> dict:
    """{"found", "text"}: the whole text of one answer of the session in use (Show all), secrets hidden."""
    try:
        from orch import session_steps

        got = _read(root, tid)
        if got is None or not isinstance(turn, str) or not 0 < len(turn) <= 64:
            return {"found": False, "text": ""}
        cur, _ = got
        h = session_steps.read(cur[0], cur[1], root=root)
    except Exception:  # noqa: BLE001 - as talk
        return {"found": False, "text": ""}
    hide = _hider(root)
    hit = next((x for x in h["items"] if x["t"] == "turn" and x.get("id") == turn), None)
    if hit is None or hide is None:
        return {"found": False, "text": ""}
    text = _safe(hit["text"], hide)
    if len(hit["text"]) > SHOW_MAX:
        # the scrub looks at this much of one text and hides the rest (never split: a secret across a cut
        # would slip through); say so plainly
        text += "\n\n" + TOO_LONG
    return {"found": True, "text": text}
