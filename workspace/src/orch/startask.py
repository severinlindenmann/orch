"""Before a helper starts, ask the add-ons that want to be asked (manifest `before_start = true`) which
tool, model and account to use, or whether the start should wait (contracts/before-start.schema.json).

The core names no add-on. Without such an add-on nothing is called and a start is exactly as before. An
add-on that does not answer in time, fails or answers something else leaves the start as it is, with one
note. A person's own choice (the tool given for this start, a model a person set on the ticket) is never
changed by an answer.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from orch import addons, tickets

TIMEOUT = 15.0  # seconds; an add-on may switch an account before it answers
MAX_OUT = 64 * 1024
WHY_MAX = 200
SAY_MAX = 200
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")  # a key-store name (keystore.NAME_RE)


class Wait(Exception):
    """An add-on said the start should wait: `why` in plain words, `until` an ISO time or None."""

    def __init__(self, name: str, why: str, until: str | None):
        super().__init__(why)
        self.name, self.why, self.until = name, why, until


def askers(root: Path) -> dict[str, dict]:
    return {n: m for n, m in sorted(addons.active_manifests(root).items()) if m.get("before_start")}


def request(
    root: Path,
    tid: str,
    by: str,
    mode: str | None,
    agent: str,
    agent_given: bool,
    agents: list[str],
    credit: dict | None = None,
) -> dict:
    """What the add-on gets on stdin: the ticket's plain facts (no history, no note), the start and the
    choices. A start on an API key also names its credit (the label only, never the key's name)."""
    from orch import adapters, modelpick

    t = tickets.load(root, tid)
    cur = modelpick.chosen(t)
    active = set(addons.active_manifests(root))
    return {
        "schema": "orch.before-start/1",
        "ticket": t["id"],
        "key": t.get("key"),
        "title": t.get("title", ""),
        "parent": t.get("parent"),
        "manager": t.get("manager") is True,
        "chat": t.get("general") is True,
        "ext": {k: v for k, v in (t.get("ext") or {}).items() if k in active},
        "by": by,
        "mode": mode,
        "agent": agent,
        "agents": agents,
        "model": cur["name"] if cur else None,
        "model_up": modelpick.moved_up(t),
        "providers": adapters.providers(agents, root),
        "chosen": {"agent": agent_given, "model": bool(cur) and modelpick.by_person(t)},
        **({"credit": {"account": str(credit.get("account") or "")[:64]}} if credit else {}),
    }


def _clean(text: object, n: int) -> str:
    s = " ".join(str(text or "").split())
    return "".join(c for c in s if c.isprintable())[:n].strip()


def _ask(root: Path, name: str, m: dict, req: dict) -> dict | None:
    env = {**os.environ, "ORCH_ADDON": name, "ORCH_ROOT": str(root), "ORCH_BIN": addons.orch_bin()}
    try:
        r = subprocess.run(
            [sys.executable, "-P", "-m", m["run"], "before-start", "--json"],
            cwd=root,
            env=env,
            input=json.dumps(req),
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
        )
        if r.returncode != 0 or len(r.stdout) > MAX_OUT:
            return None
        data = json.loads(r.stdout)
    except (subprocess.SubprocessError, OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("go"), bool):
        return None
    return data


def ask(
    root: Path,
    tid: str,
    by: str,
    mode: str | None,
    agent: str,
    agent_given: bool,
    credit: dict | None = None,
) -> tuple[dict, list[str]]:
    """{"agent"?, "model"?, "account"?, "key"?, "why"?} to use for this start and the notes to show. Raises
    Wait. "key": the key-store name of the credit the start runs on (an answer's `keyname`, with its account).
    credit: a start on an API key ({"account": label, ...}); the request names it, so an add-on can refuse
    it."""
    from orch import adapters, modelpick

    names = askers(root)
    if not names:
        return {}, []
    found = adapters.found_names(root)
    if agent not in found:
        found.append(agent)
    req = request(root, tid, by, mode, agent, agent_given, found, credit)
    out: dict = {}
    notes: list[str] = []
    for name, m in names.items():
        ans = _ask(root, name, m, req)
        if ans is None:
            notes.append(f"{name} did not answer before the start; the helper starts as usual.")
            continue
        say = _clean(ans.get("say"), SAY_MAX)
        if ans["go"] is False:
            why = _clean(ans.get("why"), WHY_MAX) or f"{name} says this work has to wait."
            until = ans.get("until") if isinstance(ans.get("until"), str) else None
            if until and not _TIME.fullmatch(until):
                until = None
            raise Wait(name, why, until)
        a = ans.get("agent")
        if isinstance(a, str) and _NAME.fullmatch(a) and a != req["agent"]:
            if agent_given:
                pass  # the tool given for this start stays
            elif a in found and "agent" not in out:
                out["agent"] = a
            else:
                notes.append(f"{name} asked for a helper tool that is not set up here; using the usual one.")
        mo = ans.get("model")
        if (
            isinstance(mo, str)
            and mo in modelpick.MODELS
            and not req["chosen"]["model"]
            and "model" not in out
        ):
            out["model"] = mo
            out["model_by"] = name  # the ticket says which add-on set the model for this start
        acc = _clean(ans.get("account"), 64)
        if acc and "account" not in out:
            out["account"] = acc
            key = ans.get("keyname")
            if isinstance(key, str) and _KEY.fullmatch(key) and not req.get("credit"):
                out["key"] = key  # start on this credit (keystart.py checks it; the value is never sent)
                out["why"] = say
        if say:
            notes.append(say)
    return out, notes


def hold(root: Path, tid: str, w: Wait) -> None:
    """The ticket shows Waiting with the reason. With a time, the usual time wake starts it again. Without
    one the wait is a start hold (ORCH-4047): it names the add-on that said wait, when, and the status the
    ticket had, so the add-on can lift it when its reason ends (lift) and `orch run tend` asks the add-on
    again once it is older than RECHECK_S (recheck)."""
    if w.until:
        until = w.until

        def op(ticket):
            ticket["status"] = "waiting"
            ticket["waiting_on"] = {"kind": "time", "until": until, "ref": w.why}
            tickets.add_history(ticket, f"agent:{w.name}", f"Waiting: {w.why}")
    else:

        def op(ticket):
            was = ticket.get("status")
            ticket["status"] = "waiting"
            ticket["waiting_on"] = {
                "kind": "external",
                "ref": w.why,
                "hold": w.name,
                "at": tickets.now(),
                "was": was if was in BACK_TO else "ready",
            }
            tickets.add_history(ticket, f"agent:{w.name}", f"Waiting: {w.why}")

    w_now = (tickets.load(root, tid).get("waiting_on") or {}).get("ref")
    if w_now == w.why:
        return  # already waiting for this reason: one history line, not one per try
    tickets.apply_op(root, tid, op, by=f"agent:{w.name}")


# ---------------------------------------------------------------- start holds end (ORCH-4047)

RECHECK_S = 30 * 60  # a start hold older than this is asked again on each `orch run tend` pass
BACK_TO = ("open", "ready")  # a lifted hold puts the ticket back where it was; anything else: Ready
_ISO = "%Y-%m-%dT%H:%M:%SZ"


def _ts(iso: object) -> float | None:
    import calendar
    import time

    if not isinstance(iso, str):
        return None
    try:
        return float(calendar.timegm(time.strptime(iso[:19] + "Z", _ISO)))
    except ValueError:
        return None


def held_by(ticket: dict, names: set[str] | dict | None = None) -> tuple[str, float | None] | None:
    """(add-on, since) when the ticket is Waiting on a start hold, else None. A hold written before
    ORCH-4047 has no `hold` field: it is known by its own history line ("Waiting: <why>" by agent:<add-on>,
    the add-on one of `names`, the add-ons that answer before a start)."""
    w = ticket.get("waiting_on")
    if ticket.get("status") != "waiting" or not isinstance(w, dict) or w.get("kind") != "external":
        return None
    name = w.get("hold")
    if isinstance(name, str) and _NAME.fullmatch(name):
        return name, _ts(w.get("at"))
    if not names or not isinstance(w.get("ref"), str):
        return None
    want = f"Waiting: {w['ref']}"
    for h in reversed(ticket.get("history") or []):
        by = str(h.get("by") or "")
        if h.get("text") == want and by.startswith("agent:") and by[6:] in names:
            return by[6:], _ts(h.get("at"))
        if h.get("text", "").startswith("Waiting") or h.get("text") == "Wait cleared":
            return None  # the newest wait line is someone else's
    return None


def lift(root: Path, tid: str, name: str, why: str, by: str | None = None) -> bool:
    """End the start hold `name` put on the ticket: it is back in the status it had (Ready by default), one
    history line. Any other wait (a question, a person's own wait) is left as it is. True when lifted."""
    names = {name}

    def op(ticket):
        h = held_by(ticket, names)
        if not h or h[0] != name:
            return tickets.NO_WRITE
        w = ticket.get("waiting_on") or {}
        was = w.get("was")
        ticket["status"] = was if was in BACK_TO else "ready"
        ticket["waiting_on"] = None
        tickets.add_history(ticket, by or f"agent:{name}", f"No longer waiting: {why}")
        return True

    try:
        return tickets.apply_op(root, tid, op, by=by or f"agent:{name}")[1] is True
    except (tickets.Refused, FileNotFoundError):
        return False


def held(root: Path, names: set[str] | dict | None = None) -> list[tuple[dict, str, float | None]]:
    """Every ticket Waiting on a start hold: (ticket, add-on, since). Only Waiting tickets with an outside
    wait are read in full (the index says which)."""
    from orch import ticketindex

    names = set(askers(root)) if names is None else set(names)
    out = []
    for r in ticketindex.rows(root):
        w = r.get("waiting_on") or {}
        if r.get("status") != "waiting" or w.get("kind") != "external":
            continue
        try:
            t = tickets.load(root, r["id"])
        except (tickets.Refused, OSError):
            continue
        h = held_by(t, names)
        if h:
            out.append((t, h[0], h[1]))
    return out


def _checks_path(root: Path) -> Path:
    return root / ".orch" / "run" / "start-holds.json"


def last_checks(root: Path) -> dict:
    """{add-on: {"at": epoch, "go": bool, "why": str}}: the last re-check answer per add-on (recheck)."""
    try:
        d = json.loads(_checks_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _save_checks(root: Path, d: dict) -> None:
    from orch import runs

    try:
        _checks_path(root).parent.mkdir(parents=True, exist_ok=True)
        runs._atomic(_checks_path(root), json.dumps(d, indent=1) + "\n")
    except OSError:
        pass


def recheck(root: Path, now: float | None = None, older: float = RECHECK_S) -> list[str]:
    """ORCH-4047: a start hold older than `older` seconds is asked again. The add-on that set it answers the
    usual before-start question for the ticket; "go" lifts the hold, "wait" keeps it (and every other hold of
    that add-on, so one pass asks each add-on at most once with a "wait"). An add-on that is gone or does not
    answer any more cannot hold work: its holds are lifted too (R1.1). Returns one line per lifted ticket."""
    import time

    now = time.time() if now is None else now
    names = askers(root)
    rows = held(root, set(names) | _known_holders(root))
    if not rows:
        return []
    checks = last_checks(root)
    stuck: set[str] = set()
    lines: list[str] = []
    for t, name, since in rows:
        if name in stuck or (since is not None and now - since < older):
            continue
        key = t.get("key") or t["id"]
        m = names.get(name)
        why = ""
        if m is None:
            why = f"{name} is not on any more"
        else:
            ans = _ask(root, name, m, _recheck_request(root, t["id"]))
            if ans is None:
                why = f"{name} did not answer, so it holds nothing"
            elif ans["go"] is False:
                stuck.add(name)
                checks[name] = {"at": now, "go": False, "why": _clean(ans.get("why"), WHY_MAX)}
                continue
            else:
                why = f"{name} says new work may start again"
        checks[name] = {"at": now, "go": True, "why": why}
        if lift(root, t["id"], name, why, by="agent:helper-watcher"):
            lines.append(f"{key}: {why}")
    _save_checks(root, checks)
    return lines


def _recheck_request(root: Path, tid: str) -> dict:
    """The before-start question as an automatic start of this ticket would ask it."""
    from orch import adapters

    try:
        agent = adapters.chosen(root)
        found = adapters.found_names(root)
    except Exception:  # noqa: BLE001 - no tool set up here: the add-on still answers for the ticket
        agent, found = "", []
    if agent and agent not in found:
        found.append(agent)
    return request(root, tid, "agent:helper-watcher", None, agent, False, found)


def _known_holders(root: Path) -> set[str]:
    """Add-ons that held work before (also ones that were turned off since): read from the holds on file."""
    return set(last_checks(root))


def stale_line(ticket: dict, root: Path, now: float | None = None, checks: dict | None = None) -> str | None:
    """One plain line when the ticket waits on a start hold for RECHECK_S or more and its reason is over or
    was not checked again (`orch needs`, the release keeper); None while the hold is fresh or still true.
    Only holds written since ORCH-4047 are named here (older ones are lifted by recheck)."""
    import time

    now = time.time() if now is None else now
    h = held_by(ticket)
    if not h:
        return None
    name, since = h
    if since is not None and now - since < RECHECK_S:
        return None
    last = (last_checks(root) if checks is None else checks).get(name) or {}
    at = last.get("at") if isinstance(last.get("at"), (int, float)) else None
    if at is not None and (since is None or at >= since) and now - at < RECHECK_S and last.get("go") is False:
        return None  # asked again lately: the reason is still true
    from orch.net import when

    ref = (ticket.get("waiting_on") or {}).get("ref") or name
    started = when(time.strftime(_ISO, time.gmtime(since))) if since else "a while"
    if at is not None and last.get("go") is True and (since is None or at >= since):
        return f'waits on "{ref}" since {started}, but that is over'
    return f'waits on "{ref}" since {started}, not checked again'
