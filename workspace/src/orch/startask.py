"""Before a helper starts, ask the add-ons that want to be asked (manifest `before_start = true`) which
tool, model and account to use, or whether the start should wait (contracts/before-start.schema.json).

The core names no add-on. Without such an add-on nothing is called and a start is exactly as before. An
add-on that does not answer in time, fails or answers something else leaves the start as it is, with one
note; while the setting its manifest names (`before_start_required`) is on, no answer means wait instead
(ORCH-5454), and so does an answer whose key cannot be used here (ORCH-5550, runs.start). A person's own
choice (the tool given for this start, a model a person set on the ticket) is
never changed by an answer.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

from orch import addons, config, history, tickets
from orch.errors import Refused

TIMEOUT = 15.0  # seconds; an add-on may switch an account before it answers
BEGAN_TIMEOUT = 5.0  # seconds to take note of a start that began; the helper is at work already
TELL_MAX = 100
MAX_OUT = 64 * 1024
WHY_MAX = 200
SAY_MAX = 200
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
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
    from orch import adapters, limitstop, modelpick

    t = tickets.load(root, tid)
    cur = modelpick.chosen(t)
    active = set(addons.active_manifests(root))
    empty = [
        {**e, "until": time.strftime(_ISO, time.gmtime(e["until"]))}
        for e in limitstop.empties(root)
        if e["agent"]
    ]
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
        **({} if credit else {"tells": True}),  # an answer may ask to be told when the start began (began)
        **({"empty": empty[:20]} if empty else {}),
        **({"credit": {"account": str(credit.get("account") or "")[:64]}} if credit else {}),
    }


def _clean(text: object, n: int) -> str:
    s = " ".join(str(text or "").split())
    return "".join(c for c in s if c.isprintable())[:n].strip()


def _call(root: Path, name: str, m: dict, verb: str, req: dict, timeout: float) -> dict | None:
    # UTF-8 both ways whatever the Windows code page: the request and the answer carry names a person typed
    # (an account); in cp1252 a name outside it lost the answer, and with it a wait (ORCH-5619)
    env = addons._child_env(root, name)
    try:
        r = subprocess.run(
            [sys.executable, "-P", "-m", m["run"], verb, "--json"],
            cwd=root,
            env=env,
            input=json.dumps(req),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
        )
        if r.returncode != 0 or len(r.stdout) > MAX_OUT:
            return None
        data = json.loads(r.stdout)
    except (subprocess.SubprocessError, OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _ask(root: Path, name: str, m: dict, req: dict) -> dict | None:
    data = _call(root, name, m, "before-start", req, TIMEOUT)
    return data if data is not None and isinstance(data.get("go"), bool) else None


def began(
    root: Path,
    tid: str,
    run: str,
    agent: str,
    tells: dict[str, str],
    *,
    account: str | None = None,
    key: str | None = None,
    why: str | None = None,
    retry_of: str | None = None,
) -> None:
    """ORCH-5433: the start an add-on answered has begun: each add-on whose answer had a `tell` hears it once,
    with what the run really uses (`start-began --json`, before-start.schema.json `began`). A start that waits
    in line or is refused tells nobody. account: the credit's or subscription's label, key: the subscription's
    stable id; no account: the tool's own login. why: core's words when it took another account than the
    answer's first. Never raises and changes nothing about the start."""
    if not tells:
        return
    try:
        names = askers(root)
    except Exception:
        return
    for name, tell in tells.items():
        if name not in names:
            continue
        msg = {
            "schema": "orch.start-began/1",
            "ticket": tid,
            "run": run,
            "agent": agent,
            "tell": tell,
            "account": account,
            **({"key": key} if key else {}),
            **({"why": _clean(why, WHY_MAX)} if why else {}),
            **({"retry_of": retry_of} if retry_of else {}),
        }
        _call(root, name, names[name], "start-began", msg, BEGAN_TIMEOUT)


def must_answer(root: Path, name: str, m: dict) -> bool:
    """The add-on's own switch (`[<name>] <before_start_required> = true` in .orch/config.toml) is on: a start
    waits when it does not answer. A file that cannot be read as TOML but names the switch counts as on, so a
    typing mistake never lets a start through."""
    key = m.get("before_start_required")
    if not key:
        return False
    try:
        raw = config.path(root).read_bytes()
    except FileNotFoundError:
        return False
    except OSError:  # there, but not readable right now: the switch may be on, so the start waits
        return True
    try:
        table = tomllib.loads(raw.decode("utf-8-sig")).get(name)
    except ValueError:  # not TOML, or not UTF-8
        return key.encode() in raw
    return isinstance(table, dict) and table.get(key) is True


class NoSignIn(Refused):
    """A short answer has no sign-in it may use now (for_answer): nothing was started."""


def _answer_askers(root: Path) -> dict[str, dict]:
    """The add-ons to ask before a short answer: each names a setting of its own (manifest `before_answer`),
    and counts while that is set in `.orch/config.toml`. Raises NoSignIn when the file cannot be read but may
    set it."""
    named = {n: m for n, m in askers(root).items() if m.get("before_answer")}
    if not named:
        return {}
    try:
        raw = config.path(root).read_bytes()
    except FileNotFoundError:
        return {}
    except OSError:
        raise NoSignIn("orch could not read .orch/config.toml. Try again.") from None
    try:
        doc = tomllib.loads(raw.decode("utf-8-sig"))
    except ValueError:  # not TOML, or not UTF-8
        if any(m["before_answer"].encode() in raw for m in named.values()):
            raise NoSignIn("orch could not read .orch/config.toml. Look at it: orch doctor") from None
        return {}
    return {n: m for n, m in named.items() if isinstance(doc.get(n), dict) and doc[n].get(m["before_answer"])}


def for_answer(root: Path, agent: str) -> dict | None:
    """The model gateway a short answer without tools runs through (keystart.check's credit), or None for the
    tool's own sign-in (ORCH-6478, #5817). An add-on that decides this for helper starts is asked the same
    question with `answer: true`. Nothing waits in line for it, so a no, no answer and a key that cannot be
    used refuse it (NoSignIn, with the reason): it never goes through another sign-in in silence."""
    from orch import adapters, keystart

    for name, m in _answer_askers(root).items():
        req = {
            "schema": "orch.before-start/1",
            "ticket": "",
            "title": "",
            "manager": False,
            "chat": False,
            "ext": {},
            "by": "agent:orch",
            "agent": agent,
            "agents": [agent],
            "providers": adapters.providers([agent], root),
            "chosen": {"agent": True, "model": False},
            "answer": True,
        }
        ans = _ask(root, name, m, req)
        if ans is None:
            raise NoSignIn(f"{name} did not answer, and no helper starts here without its answer.")
        if ans["go"] is False:
            raise NoSignIn(_clean(ans.get("why"), WHY_MAX) or f"{name} says this work has to wait.")
        if not ans.get("keyname"):
            continue
        try:
            credit = keystart.check(
                root, agent, {"account": ans.get("account"), "key": ans["keyname"], "why": ""}, picked=True
            )
        except Refused as e:
            raise NoSignIn(str(e)) from None
        if credit.get("via") != "gateway":
            raise NoSignIn(f"The key {credit['key']} is not a gateway key.")
        return credit
    return None


def ask(
    root: Path,
    tid: str,
    by: str,
    mode: str | None,
    agent: str,
    agent_given: bool,
    credit: dict | None = None,
) -> tuple[dict, list[str]]:
    """{"agent"?, "model"?, "account"?, "key"?, "why"?, "key_by"?, "subscriptions"?, "tells"?} for this
    start, and notes. Raises Wait. "tells": {add-on: its `tell`}, for began() once the start began.
    "key": the key-store name of the credit the start runs on (an answer's `keyname`, with its account);
    "key_by": the add-on that named it.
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
            # a start on an API key already has its account: no answer never holds it (nor ends a running one)
            if credit is None and must_answer(root, name, m):
                why = f"{name} did not answer, and no helper starts here without its answer."
                raise Wait(name, why, None)
            notes.append(f"{name} did not answer before the start; the helper starts as usual.")
            continue
        say = _clean(ans.get("say"), SAY_MAX)
        if ans["go"] is False:
            why = _clean(ans.get("why"), WHY_MAX) or f"{name} says this work has to wait."
            until = ans.get("until") if isinstance(ans.get("until"), str) else None
            if until and not _TIME.fullmatch(until):
                until = None
            raise Wait(name, why, until)
        tell = _clean(ans.get("tell"), TELL_MAX)
        if tell and req.get("tells"):
            out.setdefault("tells", {})[name] = tell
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
                out["key_by"] = name
                out["why"] = say
            elif not req.get("credit"):
                from orch import acctrun

                subs = acctrun.clean(ans.get("subscriptions"))
                if subs:  # ORCH-4396: this helper alone on a stored subscription (acctrun.pick)
                    out["subscriptions"] = subs
        if say:
            notes.append(say)
    return out, notes


def hold(root: Path, tid: str, w: Wait) -> None:
    """The ticket shows Waiting with the reason. It is a start hold (ORCH-4047): it names the add-on that said
    wait, when, and the status the ticket had, so the add-on can lift it when its reason ends (lift). With a
    time, the usual time wake starts it again at the latest then (ORCH-6729: Usage lifts it when an account
    has room earlier). Without one `orch run tend` lifts it once it is older than HOLD_S (expire) and the next
    start asks again.
    A held start waits in line (ORCH-4807), so it is asked about again every few minutes: the same add-on
    saying the same with other numbers ("load 1.2" after "load 1.1") changes nothing, and another reason of
    it keeps where the ticket goes back to."""
    before = tickets.load(root, tid)
    waits = before.get("waiting_on") or {}
    ref = str(waits.get("ref") or "")
    if ref == w.why:
        # already waiting for this reason: one history line, not one per try. A new wake time is still
        # taken, or the ticket keeps the old one and shows "Wake time passed" while the add-on says wait.
        if w.until and waits.get("kind") == "time" and waits.get("until") != w.until:
            until = w.until

            def later(ticket):
                now = ticket.get("waiting_on") or {}
                if now.get("kind") == "time" and now.get("ref") == w.why:
                    now["until"] = until

            tickets.apply_op(root, tid, later, by=f"agent:{w.name}")
        return
    prev = held_by(before)
    again = bool(prev) and prev[0] == w.name
    same = _NUMBER.sub("#", ref) == _NUMBER.sub("#", w.why)
    if again and same and not w.until and waits.get("kind") == "external":
        return

    def op(ticket):
        was = ticket.get("status")
        if again and was == "waiting":
            was = (ticket.get("waiting_on") or {}).get("was")
        ticket["status"] = "waiting"
        ticket["waiting_on"] = {
            **({"kind": "time", "until": w.until} if w.until else {"kind": "external"}),
            "ref": w.why,
            "hold": w.name,
            "at": tickets.now(),
            "was": was if was in BACK_TO else "ready",
        }
        if w.until:
            history.created("waits", ticket["waiting_on"])  # ORCH-5175: set on this computer
        tickets.add_history(ticket, f"agent:{w.name}", f"Waiting: {w.why}")

    tickets.apply_op(root, tid, op, by=f"agent:{w.name}")


# ---------------------------------------------------------------- start holds end (ORCH-4047)

HOLD_S = 30 * 60  # a start hold lasts this long; `orch run tend` lifts an older one (expire)
HOLD_KINDS = ("external", "time")  # time: the add-on named when it can start again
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


def held_by(
    ticket: dict, names: set[str] | dict | None = None, root: Path | None = None
) -> tuple[str, float | None] | None:
    """(add-on, since) when the ticket is Waiting on a start hold, else None. A hold written before
    ORCH-4047 (with a time: before ORCH-6729) has no `hold` field:
    it is known by its own history line ("Waiting: <why>" by agent:<add-on>,
    the add-on one of `names`, the add-ons that answer before a start; read as shown in `root`, so a synced
    line nobody can prove here never counts)."""
    w = ticket.get("waiting_on")
    if ticket.get("status") != "waiting" or not isinstance(w, dict) or w.get("kind") not in HOLD_KINDS:
        return None
    name = w.get("hold")
    if isinstance(name, str) and _NAME.fullmatch(name):
        return name, _ts(w.get("at"))
    if not names or root is None or not isinstance(w.get("ref"), str):
        return None
    want = f"Waiting: {w['ref']}"
    for h in reversed(history.lines(root, ticket)):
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
        h = held_by(ticket, names, root)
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
    or a time wait are read in full (the index says which)."""
    from orch import ticketindex

    names = set(askers(root)) if names is None else set(names)
    out = []
    for r in ticketindex.rows(root):
        w = r.get("waiting_on") or {}
        if r.get("status") != "waiting" or w.get("kind") not in HOLD_KINDS:
            continue
        try:
            t = tickets.load(root, r["id"])
        except (tickets.Refused, OSError):
            continue
        h = held_by(t, names, root)
        if h:
            out.append((t, h[0], h[1]))
    return out


def expire(root: Path, now: float | None = None, older: float = HOLD_S) -> list[str]:
    """ORCH-4047: a start hold lasts HOLD_S. An older one is lifted, so the ticket is back where it was and
    the next start asks the add-ons again (a reason still true holds it again, with a fresh time). Asking here
    instead would not be a plain question: an add-on may switch an account on a go. Also holds written before
    ORCH-4047 (known by their history line) and holds of an add-on that is not on any more (R1.1: a missing
    add-on never holds work). A hold with a time ends at that time, not here, while its add-on
    is on. Returns one "<key>: <why>" line per lifted ticket."""
    import time

    now = time.time() if now is None else now
    names = set(askers(root))
    lines: list[str] = []
    for t, name, since in held(root, names):
        timed = (t.get("waiting_on") or {}).get("kind") == "time"
        if name in names and (timed or since is not None and now - since < older):
            continue
        why = (
            f"{name} is not on any more"
            if name not in names
            else f"the hold ran for {int(older // 60)} minutes; the next start asks again"
        )
        if lift(root, t["id"], name, why, by="agent:helper-watcher"):
            lines.append(f"{t.get('key') or t['id']}: {why}")
    return lines


NAMED_S = HOLD_S + 15 * 60  # `orch needs` names a hold this old: nothing lifted it (no `orch run tend`)


def stale_line(ticket: dict, now: float | None = None) -> str | None:
    """One plain line when the ticket still waits on a start hold that should have ended (`orch needs`, the
    release keeper); None for any other ticket or a hold under NAMED_S. Only holds written since ORCH-4047."""
    import time

    now = time.time() if now is None else now
    h = held_by(ticket)
    if not h or (ticket.get("waiting_on") or {}).get("kind") == "time":  # that one ends at its time
        return None
    since = h[1]
    if since is not None and now - since < NAMED_S:
        return None
    from orch.net import when

    ref = (ticket.get("waiting_on") or {}).get("ref") or h[0]
    started = when(time.strftime(_ISO, time.gmtime(since))) if since else "a while"
    return f'waits on "{ref}" since {started}, longer than a hold lasts'
