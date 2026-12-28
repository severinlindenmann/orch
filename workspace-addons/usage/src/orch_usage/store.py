"""Usage on disk, once per computer user (ORCH-943, computer.py: `<orch tool home>/usage/`; without orch the
workspace's .orch/addons/usage/): `accounts.json` (accounts and their rules) and `history.jsonl` (append-only;
past 2 MB it moves to `history.1.jsonl`, computer.append_lines).

Plain files a person can read and fix by hand. Only labels, numbers, times and rules: never a login, token, key or
address. Schema `orch.usage/1`:

    {"schema": "orch.usage/1", "accounts": [{
        "id": "a_xxxxxx", "label": "...", "type": "subscription|api-key|helper-tool", "provider": "...",
        "source": {"reader": "cswap", "key": "c_..."},          # how a reader finds it; never a secret
        "tool": "<helper tool>", "gateway": {"keyname": "..."},  # optional: a model gateway (gateway.py): the
                                                                 # key-store NAME of its address and token
        "keyname": "usage-key-...",                              # optional: an API key in the workspace's key
                                                                 # store its helper tool starts on (apikey.py)
        "workspace": "<workspace path>",                         # optional (ORCH-2746): an API credit or helper
                                                                 # tool added in one workspace belongs to it;
                                                                 # without it every workspace sees the account
        "workspace_key": "<32 hex>",                             # optional (ORCH-4313): that workspace's own id
                                                                 # (.orch/.local-id); it moves with the folder
        "on": true, "order": 1,
        "rule": {"limits": [{"value": 95, "unit": "%", "period": "5h"}], "for": [], "ends": null,
                 "model": "small" | "first",                     # optional: which model its kinds may use
                 "order": 1},                                    # optional: a place that is part of a temporary rule
        "prev": null}],                                          # the rule a temporary rule falls back to
     "together": [{"provider": "openai", "limit": {"value": 100, "unit": "$", "period": "month"}}]}
                                                                 # one money limit over all accounts of a provider

An account with `workspace` set is seen only in that workspace (load() keeps the others aside and writes them back
untouched): subscriptions belong to the computer user (ORCH-943), an API credit to the workspace it was added in.
With `workspace_key` the workspace is known by its own id, not its folder (ORCH-4313): a moved folder keeps its
credits, and a new workspace made in the old folder does not get them. A copy (the old folder still holds the same
id) does not get them either; they stay with the original, as its keys do (orch.home: a copy is refused). An older account with only the folder is
given the id the first time its workspace loads it (written with the next change).

History line: {"at", "who" (human:<name> | agent:<name> | usage), "what", "account", "before", "after",
"workspace" (the name of the workspace the change came from)}.
"""

from __future__ import annotations

import contextvars
import copy
import json
import os
import re
import secrets
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCHEMA = "orch.usage/1"
TYPES = ("subscription", "api-key", "helper-tool")
PERIODS = ("5h", "week", "month", "until")
UNITS = ("%", "$")
KINDS = (
    "lead",
    "code",
    "reviews",
    "builds",
    "scripts",
    "helpers",
)  # kinds of work; the owner picked the words
KIND_WORDS = {k: k.capitalize() for k in KINDS}
ANY = ("any", "all", "every", "none")  # `orch usage for <account> any`: no kinds = every kind of work
PERIOD_WORDS = {"5h": "5 hours", "week": "week", "month": "month", "until": "until a date"}
MAX_LIMITS = 2
USAGE = "usage"
MODELS = (
    "small",
    "first",
)  # small: the small model only; first: small first, the big one when orch moves it up
MODEL_FAMILIES = ("haiku", "sonnet", "opus", "fable")  # ORCH-2382: a stop per model (rule `model_stops`)
MODEL_WORDS = {"small": "small model only", "first": "small model first", None: "any model"}
MONEY_TYPES = (
    "api-key",
    "helper-tool",
)  # accounts that spend money (a limit over several of them adds them up)

_ID = re.compile(r"a_[a-z0-9]{6}")
_PROVIDER = re.compile(r"[a-z][a-z0-9-]{0,31}")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


class Refused(Exception):
    """Plain words for the person; the CLI prints them and exits 2."""


# A rule said in a sentence is tried first (sentence.py): inside dry() the same commands read and change a copy of
# the accounts in memory; the files and the history are never written.
_DRY: contextvars.ContextVar[dict | None] = contextvars.ContextVar("usage_dry", default=None)


@contextmanager
def dry():
    """Run Usage commands on a copy: yields {"data": <accounts.json as changed> | None, "rows": [history rows]}."""
    box: dict = {"data": None, "rows": []}
    token = _DRY.set(box)
    try:
        yield box
    finally:
        _DRY.reset(token)


def usage_dir(root: Path) -> Path:
    """The computer's Usage folder (every workspace on this computer sees the same accounts and rules)."""
    from . import computer

    return computer.shared_dir(root) or computer.local_dir(root)


_ENSURED: set[tuple[str, str]] = set()


def ensure(root: Path) -> Path:
    """usage_dir, after this workspace's old files were taken over once (computer.import_local)."""
    from . import computer

    d = usage_dir(root)
    k = (str(root), str(d))
    if k in _ENSURED:
        return d
    loc = computer.local_dir(root)
    if d != loc and loc.is_dir() and not (loc / computer.MOVED).exists():
        with computer.held(d / ".usage.lock"):
            computer.import_local(root, d)
    _ENSURED.add(k)
    return d


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_time(text) -> bool:
    """A stored UTC time that is also a real date and time (the pattern alone lets 2026-13-45 through)."""
    if not isinstance(text, str) or not _TIME.fullmatch(text):
        return False
    try:
        to_time(text)
    except ValueError:
        return False
    return True


def to_time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def local_text(at: str, tz=None) -> str:
    """A stored UTC time in the workspace's zone `tz` (when.zone; None: this computer's) with the zone, minutes
    only ('2026-11-20 18:00 CET')."""
    try:
        return to_time(at).astimezone(tz).strftime("%Y-%m-%d %H:%M %Z").strip()
    except (ValueError, TypeError):
        return str(at)[:16].replace("T", " ")


def last_day(at, tz=None) -> str:
    """The day a stored end names, as the person typed it ('YYYY-MM-DD'), in the workspace's zone `tz` (None:
    this computer's). The end of a day is kept as the midnight after it: that is still the day before. Never
    the first ten letters of the UTC time: at or west of UTC those are the day after."""
    try:
        t = to_time(str(at)).astimezone(tz)
    except (ValueError, TypeError):
        return str(at)[:10]
    if (t.hour, t.minute) == (0, 0):
        t -= timedelta(days=1)
    return t.strftime("%Y-%m-%d")


# The one rule for who did something is orch core's (orch.personid, ORCH-3473): agent:<tool> or human:<name or
# sign-in id>, letters of any language. This copy only serves an install without the core next to it; a core test
# keeps it equal to the core's.
_ACTOR_RULE = re.compile(r"(agent|human):(?! )[\w .@'-]{1,64}(?<! )")


def valid_actor(who) -> bool:
    """`who` may be written as who did something (the core's rule; agent:usage is Usage's own)."""
    if who == USAGE:
        return True
    try:
        from orch import personid
    except ImportError:
        import unicodedata

        return isinstance(who, str) and bool(_ACTOR_RULE.fullmatch(unicodedata.normalize("NFC", who)))
    return personid.valid_actor(who)


def login_actor(user) -> str:
    """`human:<computer login>` cleaned to the core's rule (umlauts kept), never empty."""
    try:
        from orch import personid
    except ImportError:
        name = re.sub(r"[^\w.@'-]", "_", user if isinstance(user, str) else "")[:64]
        return "human:" + (name or "user")
    return personid.login_actor(user)


def empty_rule() -> dict:
    return {"limits": [], "for": [], "ends": None}


# ---------------------------------------------------------------- reading and checking


def _check_limit(lim) -> bool:
    if not isinstance(lim, dict):
        return False
    v = lim.get("value")
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not v > 0:
        return False
    if lim.get("unit") not in UNITS or lim.get("period") not in PERIODS:
        return False
    return not (lim["period"] == "until" and not is_time(lim.get("until")))


def _check_rule(rule) -> bool:
    if not isinstance(rule, dict):
        return False
    limits, kinds, ends = rule.get("limits"), rule.get("for", []), rule.get("ends")
    if not isinstance(limits, list) or len(limits) > MAX_LIMITS or not all(_check_limit(x) for x in limits):
        return False
    if len({x["period"] for x in limits}) != len(limits):
        return False
    if not isinstance(kinds, list) or not all(k in KINDS for k in kinds):
        return False
    if rule.get("model") is not None and rule["model"] not in MODELS:
        return False
    stops = rule.get("model_stops")
    if stops is not None and (
        not isinstance(stops, dict)
        or not all(
            m in MODEL_FAMILIES and isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= 100
            for m, v in stops.items()
        )
    ):
        return False
    order = rule.get("order")
    if order is not None and (not isinstance(order, int) or isinstance(order, bool) or order < 1):
        return False
    return ends is None or is_time(ends)


def _check_together(t) -> bool:
    if not isinstance(t, dict) or not _PROVIDER.fullmatch(str(t.get("provider", ""))):
        return False
    lim = t.get("limit")
    return _check_limit(lim) and lim["unit"] == "$" and lim["period"] in ("week", "month")


LEFT_MAX = 10_000_000  # dollars: a bigger number is a typo, not a credit


def _check_left(x) -> bool:
    """What the person typed as left now: {"value": dollars >= 0, "at": when they set it (UTC)}."""
    if not isinstance(x, dict):
        return False
    v = x.get("value")
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= LEFT_MAX:
        return False
    return is_time(x.get("at"))


def _check_account(a) -> bool:
    if not isinstance(a, dict) or not _ID.fullmatch(str(a.get("id", ""))):
        return False
    if a.get("type") not in TYPES or not isinstance(a.get("label"), str) or not a["label"].strip():
        return False
    if (
        not isinstance(a.get("on"), bool)
        or not isinstance(a.get("order"), int)
        or isinstance(a["order"], bool)
    ):
        return False
    if not isinstance(a.get("source", {}), dict):
        return False
    if a.get("left") is not None and not _check_left(a["left"]):
        return False
    if a.get("credit_ends") is not None and not is_time(a["credit_ends"]):
        return False
    if a.get("removed") is not None and not isinstance(a["removed"], bool):
        return False
    if a.get("gateway") is not None and not _check_gateway(a):
        return False
    if a.get("keyname") is not None and not _check_keyed(a):
        return False
    if a.get("workspace") is not None and (not isinstance(a["workspace"], str) or not a["workspace"].strip()):
        return False
    if a.get("workspace_key") is not None and (
        not isinstance(a["workspace_key"], str) or not _LOCAL_ID.fullmatch(a["workspace_key"])
    ):
        return False
    return _check_rule(a.get("rule")) and (a.get("prev") is None or _check_rule(a["prev"]))


_KEYNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")  # a key-store name (orch.keystore.NAME_RE)
_LOCAL_ID = re.compile(r"[0-9a-f]{32}")  # a workspace's own id (orch.addons.ID_RE)


def _check_gateway(a: dict) -> bool:
    """A model gateway account (ORCH-2795, gateway.py): an API credit whose helper tool runs through the gateway
    kept under `keyname` in the workspace's key store. Only that name here: never the address or the token."""
    g = a["gateway"]
    return (
        a.get("type") == "api-key"
        and isinstance(g, dict)
        and bool(_KEYNAME.fullmatch(str(g.get("keyname", ""))))
        and isinstance(a.get("tool"), str)
    )


def _check_keyed(a: dict) -> bool:
    """An API credit whose helper tool starts on the API key kept under `keyname` in the workspace's key store
    (ORCH-2747, apikey.py). Only that name here: never the key."""
    return (
        a.get("type") == "api-key"
        and not a.get("gateway")
        and bool(_KEYNAME.fullmatch(str(a.get("keyname", ""))))
        and isinstance(a.get("tool"), str)
    )


def workspace_id(root: Path) -> str:
    """How an account names the workspace it belongs to: the workspace folder's full path."""
    try:
        return str(Path(root).resolve())
    except OSError:
        return str(Path(root).absolute())


def workspace_key(root: Path, create: bool = False) -> str | None:
    """The workspace's own id (the core's .orch/.local-id; it moves with the folder, a clone has none), or None.
    create: make it when there is none (a person adds a credit here)."""
    try:
        from orch import addons
        from orch.errors import Refused as CoreRefused
    except ImportError:
        return None
    try:
        return addons.workspace_id(Path(root), create=create)
    except (CoreRefused, OSError, ValueError):  # a damaged .orch folder or .local-id: the folder names it
        return None


def owner(root: Path) -> dict:
    """The fields that make an account this workspace's own: its folder and its own id (ORCH-4313)."""
    out = {"workspace": workspace_id(root)}
    k = workspace_key(root, create=True)
    if k:
        out["workspace_key"] = k
    return out


def _same_folder(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def computer_wide(root: Path) -> bool:
    """Are the accounts kept for the whole computer user (ORCH-943), not in this workspace's own folder?"""
    from . import computer

    return computer.shared_dir(root) is not None


def mine(a: dict, root: Path, here: str | None = None, key: str | None = "?") -> bool:
    """Does this workspace see the account: one kept for every workspace, or one added here (ORCH-2746). An
    account that holds a workspace's own id belongs to that id wherever its folder is now (ORCH-4313)."""
    w = a.get("workspace")
    if w is None:
        return True
    if key == "?":
        key = workspace_key(root)
    here = here or workspace_id(root)
    if a.get("workspace_key"):
        if a["workspace_key"] != key:
            return False
        return _same_folder(w, here) or not _still_there(w, key)  # moved: yes; a copy of a live folder: no
    return _same_folder(w, here)


def _still_there(folder: str, key: str | None) -> bool:
    """Does `folder` still hold the workspace with this id? Then this is a copy of it, not the folder moved."""
    if not key:
        return False
    try:
        return (Path(folder) / ".orch" / ".local-id").read_text(encoding="utf-8").strip() == key
    except (OSError, ValueError):
        return False


def load(root: Path) -> dict:
    """{"accounts": [...] (in order), "together": [...], "unreadable": n, "kept": [...], "others": [...],
    "damaged": bool}. A bad file or row is counted, never rewritten: "kept" holds the rows that could not be read,
    as they were, so a change writes them back untouched. "damaged": the file as a whole could not be read, so
    nothing of it can be written back (change_all refuses). "others": the accounts of other workspaces on this
    computer (ORCH-2746), never shown, offered or changed here; written back untouched too. "kept_together": the
    limits over all accounts of a provider that could not be read, written back untouched as well."""
    p = ensure(root) / "accounts.json"
    out = {
        "accounts": [],
        "together": [],
        "unreadable": 0,
        "kept": [],
        "others": [],
        "kept_together": [],
        "damaged": False,
    }
    box = _DRY.get()
    if box is not None and box["data"] is not None:
        data = copy.deepcopy(box["data"])  # a dry run reads what it changed so far
    else:
        if not p.exists():
            return out
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out["unreadable"], out["damaged"] = 1, True
            return out
    if (
        not isinstance(data, dict)
        or data.get("schema") != SCHEMA
        or not isinstance(data.get("accounts"), list)
    ):
        out["unreadable"], out["damaged"] = 1, True
        return out
    here, key = workspace_id(root), workspace_key(root)
    for a in data["accounts"]:
        if _check_account(a):
            a.setdefault("source", {})
            a.setdefault("provider", "")
            a.setdefault("prev", None)
            a["rule"].setdefault("for", [])
            own = mine(a, root, here, key)
            if own and a.get("workspace") is not None:  # kept with the next change (ORCH-4313)
                if key and not a.get("workspace_key"):
                    a["workspace_key"] = key
                if not _same_folder(a["workspace"], here):
                    a["workspace"] = here  # the folder moved: name where it is now
            out["accounts" if own else "others"].append(a)
        else:
            out["unreadable"] += 1
            out["kept"].append(a)
    seen = set()
    for t in data.get("together") or [] if isinstance(data.get("together"), list) else []:
        if _check_together(t) and t["provider"] not in seen:
            seen.add(t["provider"])
            out["together"].append({"provider": t["provider"], "limit": t["limit"]})
        else:
            out["unreadable"] += 1
            if not _check_together(t):  # kept as it was found (a second limit of one provider is dropped)
                out["kept_together"].append(t)
    _renumber(out["accounts"])  # in memory only; written with the next change
    return out


def _history_rows(p: Path, account: str | None) -> list[dict]:
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and (account is None or r.get("account") == account):
            rows.append(r)
    return rows


def history(root: Path, account: str | None = None, limit: int = 200) -> list[dict]:
    """The newest `limit` lines, newest first; from the older file too (computer.append_lines rotates) when the
    current one holds fewer."""
    from . import computer

    p = ensure(root) / "history.jsonl"
    rows = _history_rows(p, account)
    if len(rows) < limit:
        rows = _history_rows(computer.older(p), account) + rows
    return rows[-limit:][::-1]  # newest first


# ---------------------------------------------------------------- writing


@contextmanager
def _lock(root: Path):
    """The Usage lock of this computer (an OS lock: a crashed writer lets go by itself)."""
    from . import computer

    d = ensure(root)
    d.mkdir(parents=True, exist_ok=True)
    with computer.held(d / ".usage.lock"):
        yield


def _write_accounts(
    root: Path,
    accounts: list[dict],
    together: list[dict] | None = None,
    kept: list | None = None,
    kept_together: list | None = None,
) -> None:
    """`kept`: rows that could not be read, written back after the accounts exactly as they were found;
    `kept_together`: the same for the limits over all accounts of a provider."""
    from orch import statefile  # the core, imported when used (Usage starts fast)

    d = usage_dir(root)
    doc: dict = {"schema": SCHEMA, "accounts": accounts + list(kept or [])}
    if together or kept_together:
        doc["together"] = list(together or []) + list(kept_together or [])
    box = _DRY.get()
    if box is not None:
        box["data"] = copy.deepcopy(doc)
        return
    statefile.write_json(d / "accounts.json", doc, indent=1)  # Windows: a reader holding it is waited out


def _append_history(root: Path, rows: list[dict]) -> None:
    if not rows:
        return
    box = _DRY.get()
    if box is not None:
        box["rows"].extend(copy.deepcopy(rows))
        return
    from . import computer

    name = computer.label(root)
    rows = [r if r.get("workspace") else {**r, "workspace": name} for r in rows]
    computer.append_lines(usage_dir(root) / "history.jsonl", rows)
    from . import rulelines

    rulelines.record_rows(root, rows)  # the one rules log of this workspace (ORCH-4334); never raises


# History lines that name their account themselves ("switched to anna")
_NAMES_ITS_ACCOUNT = (
    "switched to ",
    "would switch to ",
    "could not switch to ",
    "another program switched to ",
    "stopped switching: ",
)


def history_words(row: dict) -> str:
    """One history line as a person reads it (page, `orch usage history`, the rules log): "anna: turned off", and
    without the name in front when the line is about no single account or names it itself."""
    what, label = str(row.get("what") or "").strip(), str(row.get("label") or "Usage")
    if label == "Usage" or what.startswith(_NAMES_ITS_ACCOUNT):
        return what[:1].upper() + what[1:]
    return f"{label}: {what}"


def _line(who: str, what: str, account: dict, before, after, at: datetime | None = None) -> dict:
    return {
        "at": at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if at else now(),
        "who": who,
        "what": what,
        "account": account["id"],
        "label": account["label"],
        "before": before,
        "after": after,
    }


@contextmanager
def change(root: Path):
    """Read, change, write: yields (accounts, history_rows). Writes only when something changed."""
    with change_all(root) as (doc, rows):
        yield doc["accounts"], rows


@contextmanager
def change_all(root: Path):
    """Like change(), with the whole file: yields ({"accounts", "together"}, history_rows)."""
    with _lock(root):
        d = load(root)
        # Refused only when a write would lose something: the whole file cannot be read, or (with no account to
        # show for it) something counted unreadable is not kept (a second limit of one provider). A row that
        # cannot be read is written back as it was, so it never stops a change.
        lost = d["damaged"] or (
            not d["accounts"] and d["unreadable"] > len(d["kept"]) + len(d["kept_together"])
        )
        if lost and (usage_dir(root) / "accounts.json").exists():
            raise Refused(
                f"The Usage accounts file could not be read. Fix or move {usage_dir(root) / 'accounts.json'}, then try again."
            )
        doc = {"accounts": d["accounts"], "together": d["together"]}
        before = json.dumps(doc, sort_keys=True)
        rows: list[dict] = []
        yield doc, rows
        _renumber(doc["accounts"])
        if json.dumps(doc, sort_keys=True) != before or rows:
            _write_accounts(
                root, doc["accounts"], doc["together"], d["others"] + d["kept"], d["kept_together"]
            )
            _append_history(root, rows)


def _renumber(accounts: list[dict]) -> None:
    """Places 1..n in the order kept. A removed account holds no place: it goes after the ones shown, so the
    list has no gap and a move up or down never trades places with an account nobody sees."""
    accounts.sort(key=lambda a: (bool(a.get("removed")), a["order"], a["label"].lower()))
    for i, a in enumerate(accounts, 1):
        a["order"] = i


def new_id(accounts: list[dict]) -> str:
    taken = {a["id"] for a in accounts}
    while True:
        i = "a_" + "".join(secrets.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(6))
        if i not in taken:
            return i


# ---------------------------------------------------------------- the changes


def find(accounts: list[dict], ref: str) -> dict:
    ref = (ref or "").strip()
    for a in accounts:
        if a["id"] == ref:
            return a
    hits = [a for a in accounts if a["label"].lower() == ref.lower()]
    if not hits and ref.isdecimal():  # the number `orch usage list` shows ("²" is a digit, and no number)
        hits = [a for a in accounts if a.get("order") == int(ref)]
    if not hits:
        hits = [a for a in accounts if a["label"].lower().startswith(ref.lower())] if ref else []
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise Refused(f"No account called '{ref}'. Run `orch usage list` to see the accounts.")
    raise Refused(f"More than one account matches '{ref}'. Use its full name or id from `orch usage list`.")


def limit_over(lim: dict, at: datetime) -> bool:
    """A limit that counts until a date whose date has passed (ORCH-3840): it no longer holds."""
    if not isinstance(lim, dict) or lim.get("period") != "until":
        return False
    try:
        return to_time(str(lim.get("until"))) <= at
    except ValueError:
        return False


def expire(accounts: list[dict], rows: list[dict], at: datetime | None = None, say=None) -> None:
    """A temporary rule whose end has passed (to the minute: an end of 07:59 acts from 07:59:00) falls back to the
    rule before it. `say(ends)`: the end in the workspace's words for the history line (when.words). A limit that
    counts until a date is dropped once that date has passed (ORCH-3840)."""
    at = at or datetime.now(UTC)
    for a in list(accounts):
        over = [lim for lim in a["rule"]["limits"] if limit_over(lim, at)]
        if over:
            old = copy.deepcopy(a["rule"])
            a["rule"]["limits"] = [lim for lim in a["rule"]["limits"] if lim not in over]
            ends = over[0]["until"]
            what = f"limit until a date ended {say(ends)}" if say else "limit until a date ended"
            rows.append(_line(USAGE, what, a, old, copy.deepcopy(a["rule"]), at=at))
        ends = a["rule"].get("ends")
        if ends and is_time(ends) and to_time(ends) <= at:
            old = copy.deepcopy(a["rule"])
            a["rule"] = copy.deepcopy(a["prev"]) if a.get("prev") else empty_rule()
            a["rule"]["ends"] = None
            back = a["rule"].pop("order", None)  # the place before a temporary order
            a["prev"] = None
            what = f"rule ended {say(ends)}" if say else "rule ended"
            if back is not None and "order" in old:
                _renumber(accounts)
                place = max(1, min(back, len(accounts)))
                if place != a["order"]:
                    what = f"rule ended, back to place {place} (was {a['order']})"
                    accounts.remove(a)
                    accounts.insert(place - 1, a)
                    for i, x in enumerate(accounts, 1):
                        x["order"] = i
            rows.append(_line(USAGE, what, a, old, copy.deepcopy(a["rule"]), at=at))


def sync_found(accounts: list[dict], rows: list[dict], found, provider: str, reader: str) -> None:
    """Add subscriptions the reader sees that Usage does not know yet (on, last in order, no limits)."""
    known = {a.get("source", {}).get("key"): a for a in accounts}
    for f in found:
        if (a := known.get(f.key)) is not None:
            if f.full and a["label"] == f.full[:40]:  # kept by an earlier orch, cut without …
                a["label"] = f.label
            continue
        a = {
            "id": new_id(accounts),
            "label": f.label,
            "type": "subscription",
            "provider": provider,
            "source": {"reader": reader, "key": f.key},
            "on": True,
            "order": len(accounts) + 1,
            "rule": empty_rule(),
            "prev": None,
        }
        accounts.append(a)
        known[f.key] = a
        rows.append(_line(USAGE, "account found", a, None, {"label": a["label"], "order": a["order"]}))


PROVIDERS = ("anthropic", "openai")  # API credits Usage can count for skills (Anthropic API, OpenAI)
# a credit skill's name for a credit; a declared one is <skill or add-on>/<name> (ORCH-600 format)
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}(/[A-Za-z0-9][A-Za-z0-9_.-]{0,31})?")
_SECRETISH = re.compile(
    r"@|sk-|key-[A-Za-z0-9_-]{8,}|[A-Za-z0-9_\-]{32,}"
)  # a key; a name like key-1 is fine


def check_known(k) -> dict:
    """One credit a skill knows (`orch usage ask --known -`), checked; Refused in plain words when it is not right.

    {"name", "label", "log", "limit" ($ a month, optional), "since" (the reset day, optional), "for" (kinds),
    "first" (place it first), "unnamed"}. Never a key: a label that looks like a login or key is refused."""
    if not isinstance(k, dict):
        raise Refused("A known credit must be an object.")
    name, label, log = k.get("name"), k.get("label"), k.get("log")
    if not isinstance(name, str) or not _NAME.fullmatch(name) or _SECRETISH.search(name):
        raise Refused("A known credit needs a short name, like main.")
    if not isinstance(label, str) or not label.strip() or len(label) > 64 or _SECRETISH.search(label):
        raise Refused(f"The label of credit {name} is missing, too long or looks like a login or key.")
    if not isinstance(log, str) or not log.strip() or len(log) > 512:
        raise Refused(f"Credit {name} needs the path of its spend log.")
    lim = k.get("limit")
    if lim is not None and (not isinstance(lim, (int, float)) or isinstance(lim, bool) or not lim > 0):
        raise Refused(f"The limit of credit {name} must be a number above 0.")
    since = k.get("since")
    if since is not None and not is_time(since):
        raise Refused(f"The reset day of credit {name} must look like 2026-11-17T00:00:00Z.")
    kinds = k.get("for") or []
    if not isinstance(kinds, list) or not all(x in KINDS for x in kinds):
        raise Refused(f"Credit {name}: kinds of work must be from " + ", ".join(KINDS) + ".")
    return {
        "name": name,
        "label": label.strip(),
        "log": log.strip(),
        "limit": lim,
        "since": since,
        "for": [x for x in KINDS if x in kinds],
        "first": k.get("first") is True,
        "unnamed": k.get("unnamed") is True,
    }


def provider_slug(words: str) -> str:
    """A provider in plain words ("OpenAI", "Weatherly") as the short name Usage keeps ("openai", "weatherly")."""
    slug = re.sub(r"[^a-z0-9]+", "-", (words or "").strip().lower()).strip("-")[:32].strip("-")
    return slug if _PROVIDER.fullmatch(slug) else "other"


def sync_declared(accounts: list[dict], rows: list[dict], credits: list[dict]) -> None:
    """Add the API credits skills and add-ons declare (orch.apicredits.declared, ORCH-625) that Usage does not list
    yet: on, last in order, no limits; one history line each. No code per provider: a new skill that declares a
    credit shows up by itself. Only the label, the provider, the full name (<skill>/<name>), the declaring skill and,
    for spend = "log:<file>", where its spend log is; never `key` or `balance`.

    A credit already listed is kept as the person set it (also a removed one: it stays removed). One a person added
    by hand with the same label (or a credit skill told Usage with `--known`) is linked to the declaration instead of
    listed twice (same provider, not yet linked); it keeps its own name and answers to the declared one too. Only
    credits counted in dollars: Usage counts money (tokens and calls are not counted yet)."""
    for c in credits:
        if not isinstance(c, dict) or c.get("unit") != "$":
            continue
        full, label, owner = c.get("credit"), (c.get("label") or "").strip(), c.get("owner")
        if not isinstance(full, str) or not _NAME.fullmatch(full) or _SECRETISH.search(full):
            continue
        if not label or len(label) > 64 or _SECRETISH.search(label):
            continue
        provider = provider_slug(c.get("provider") or "")
        src = {"reader": "none", "name": full}
        if isinstance(owner, str):
            src["skill"] = owner
        spend = c.get("spend") or ""
        if isinstance(spend, str) and spend.startswith("log:") and isinstance(c.get("file"), str):
            src.update(reader="spend-log", path=str(Path(c["file"]).parent / spend[4:]))
        money = [a for a in accounts if a["type"] in MONEY_TYPES]
        if any(full in credit_names(a) for a in money):
            continue
        short = full.split("/", 1)[1]
        have = next(
            (
                a
                for a in money
                if a.get("provider") == provider
                and not a.get("source", {}).get("declared")
                and "/" not in str(a.get("source", {}).get("name") or "")
                and (a["label"].lower() == label.lower() or a.get("source", {}).get("name") == short)
            ),
            None,
        )
        if have:
            # keep its own name: its spend log and a skill's `--known` still find it by that; the declaration is
            # an extra name it answers to
            old = have.setdefault("source", {})
            old["declared"] = full
            if isinstance(owner, str):
                old["skill"] = owner
            if old.get("reader", "none") == "none" and src["reader"] == "spend-log":
                old.update(reader="spend-log", path=src["path"])
            rows.append(_line(USAGE, "credit declared", have, None, {"name": full}))
            continue
        a = {
            "id": new_id(accounts),
            "label": label,
            "type": "api-key",
            "provider": provider,
            "source": src,
            "on": True,
            "order": len(accounts) + 1,
            "rule": empty_rule(),
            "prev": None,
        }
        accounts.append(a)
        _renumber(accounts)
        rows.append(_line(USAGE, "credit declared", a, None, {"label": label, "order": a["order"]}))


def credit_names(a: dict) -> set[str]:
    """The names a credit answers to (ask --name, spent): the one its skill uses and the declared <skill>/<name>."""
    src = a.get("source", {})
    return {n for n in (src.get("name"), src.get("declared")) if isinstance(n, str) and n}


def closed(a: dict, at: datetime, tz=None) -> str | None:
    """Why an account may not be used at all now, in one plain sentence: removed, switched off or past its own end
    (`credit_ends`, in the workspace's zone `tz`). None when it is open. One check for `orch usage ask` and helper
    starts (routing.decide)."""
    label = a["label"]
    if a.get("removed"):
        return f"{label} was removed. Bring it back on the Usage page."
    if not a.get("on"):
        return f"{label} is switched off. Turn it on on the Usage page."
    ends = a.get("credit_ends")
    if ends:
        try:
            end = to_time(str(ends))
        except ValueError:
            return None
        if end <= at:
            return f"{label} ended on {end.astimezone(tz).strftime('%a %d %b %H:%M')}."
    return None


def credit_of(accounts: list[dict], provider: str, name: str) -> dict | None:
    for a in accounts:
        src = a.get("source", {})
        if a["type"] == "api-key" and a.get("provider") == provider and src.get("name") == name:
            return a
    return None


def sync_known(accounts: list[dict], rows: list[dict], provider: str, known: list[dict]) -> None:
    """Add the API credits a credit skill knows that Usage does not list yet, with the skill's own starting rule
    (a monthly $ limit from its reset day, its kinds of work). A credit already listed is left as the person set it."""
    if provider not in PROVIDERS:
        raise Refused("Usage counts API credits of Anthropic (anthropic) and OpenAI (openai) only.")
    for k in known:
        have = credit_of(accounts, provider, k["name"]) or next(
            (
                a
                for a in accounts
                if a["type"] == "helper-tool"
                and a.get("provider") == provider
                and a.get("source", {}).get("name") == k["name"]
            ),
            None,
        )
        if have:
            src = have.setdefault("source", {})
            if (
                src.get("reader", "none") == "none"
            ):  # added by a person: the skill now says where it logs spend
                src.update({"reader": "spend-log", "path": k["log"]})
                if k["unnamed"]:
                    src["unnamed"] = True
            continue
        limits = []
        if k["limit"] is not None:
            lim = {"value": k["limit"], "unit": "$", "period": "month"}
            if k["since"]:
                lim["since"] = k["since"]
            limits.append(lim)
        src = {"reader": "spend-log", "path": k["log"], "name": k["name"]}
        if k["unnamed"]:
            src["unnamed"] = True
        a = {
            "id": new_id(accounts),
            "label": k["label"],
            "type": "api-key",
            "provider": provider,
            "source": src,
            "on": True,
            "order": 0 if k["first"] else len(accounts) + 1,
            "rule": {"limits": limits, "for": k["for"], "ends": None},
            "prev": None,
        }
        accounts.append(a)
        _renumber(accounts)
        rows.append(_line(USAGE, "account found", a, None, {"label": a["label"], "order": a["order"]}))


def _rule_change(a: dict, rows: list[dict], who: str, what: str, new_rule: dict, end: str | None) -> None:
    old = copy.deepcopy(a["rule"])
    if not _check_rule(new_rule):
        raise Refused("That rule cannot be saved. Run `orch usage list` and try again.")
    if end:
        new_rule["ends"] = end
    if new_rule == old:
        return
    if not old.get("ends"):
        a["prev"] = old  # the rule before this change; a temporary rule falls back to it
    elif "order" in old:
        new_rule.setdefault("order", old["order"])  # a temporary place stays part of the temporary rule
    a["rule"] = new_rule
    rows.append(_line(who, what, a, old, copy.deepcopy(new_rule)))


def parse_kinds(words: list[str]) -> list[str]:
    """Kind words (any case, commas allowed) to the stored list in the fixed order; 'any' = [] (every kind)."""
    flat = [w.strip().lower() for x in words for w in x.split(",") if w.strip()]
    if not flat:
        raise Refused("Say which kinds of work: " + ", ".join(KIND_WORDS.values()) + ", or any.")
    if any(w in ANY for w in flat):
        if len(flat) > 1:
            raise Refused("Say 'any' alone, or name the kinds of work.")
        return []
    bad = [w for w in flat if w not in KINDS]
    if bad:
        raise Refused(f"'{bad[0]}' is not a kind of work. Pick from: " + ", ".join(KIND_WORDS.values()) + ".")
    return [k for k in KINDS if k in flat]


def kinds_text(kinds: list[str]) -> str:
    return ", ".join(KIND_WORDS[k] for k in kinds) if kinds else "every kind of work"


def set_for(a: dict, rows: list[dict], who: str, kinds: list[str], end: str | None) -> None:
    """Which kinds of work may use the account; [] = every kind (as before stage 2)."""
    rule = copy.deepcopy(a["rule"])
    rule["for"] = [k for k in KINDS if k in kinds]
    _rule_change(a, rows, who, f"for {kinds_text(rule['for'])}", rule, end)


def default_unit(a: dict) -> str:
    return "%" if a["type"] == "subscription" else "$"


def allowed_periods(a: dict) -> tuple[str, ...]:
    return ("5h", "week") if a["type"] == "subscription" else ("week", "month", "until")


def limit_noun(a: dict) -> str:
    """docs/wording.md (owner, ORCH-4914): a percent of a subscription is its stop, dollars are a limit."""
    return "stop" if a["type"] == "subscription" else "limit"


def set_limit(
    a: dict,
    rows: list[dict],
    who: str,
    value: float | None,
    unit: str | None,
    period: str | None,
    until: str | None,
    end: str | None,
) -> None:
    unit, noun = unit or default_unit(a), limit_noun(a)
    if a["type"] == "subscription" and unit != "%":
        raise Refused("A subscription's stop is a percent, for example 90%.")
    if a["type"] != "subscription" and unit != "$":
        raise Refused(f"{a['label']} counts dollars, for example $25.")
    if value is not None and not value > 0:
        raise Refused(f"A {noun} is a number above 0. To take a {noun} away, write none.")
    if unit == "%" and value is not None and value > 100:
        raise Refused(f"A {noun} in percent is at most 100%.")
    rule = copy.deepcopy(a["rule"])
    limits = rule["limits"]
    if period is None:
        if len(limits) == 1:
            period = limits[0]["period"]
        elif not limits:
            period = "week" if a["type"] == "subscription" else "month"
        else:
            raise Refused(
                f"{a['label']} has two {noun}s. Say which one: --period "
                + " or --period ".join(x["period"] for x in limits)
                + "."
            )
    if period not in allowed_periods(a):
        raise Refused(
            f"A {limit_noun(a)} of {a['label']} counts over "
            + " or ".join(PERIOD_WORDS[p] for p in allowed_periods(a))
            + "."
        )
    same = [x for x in limits if x["period"] == period]
    if period == "until" and value is not None and not until:
        if not same:
            raise Refused("Say until when it counts: --until YYYY-MM-DD.")
        until = same[0]["until"]  # a new number for the limit it has: the date stays
    if until and period != "until":
        raise Refused(
            "--until only goes with a limit that counts until a date. To make this limit temporary use --end <date>."
        )
    if value is None:
        if not same:
            raise Refused(f"{a['label']} has no {PERIOD_WORDS[period]} {noun}. Nothing changed.")
        limits.remove(same[0])
        what = f"{noun} removed ({PERIOD_WORDS[period]})"
    else:
        lim = {"value": value, "unit": unit, "period": period}
        if period == "until":
            lim["until"] = until
        if same:
            if period in ("month", "until") and same[0].get("since"):
                # a new number keeps the credit's reset day (month), or what the limit counted so far (until a
                # date: `since` is when its count began)
                lim["since"] = same[0]["since"]
            limits[limits.index(same[0])] = lim
        elif len(limits) >= MAX_LIMITS:
            raise Refused(
                f"{a['label']} already has two {noun}s. Change one of them or remove one with 'none'."
            )
        else:
            limits.append(lim)
        what = (
            f"{'stops at' if noun == 'stop' else 'limit'} {fmt_value(value, unit)} ({PERIOD_WORDS[period]})"
        )
    limits.sort(key=lambda x: PERIODS.index(x["period"]))
    _rule_change(a, rows, who, what, rule, end)


def set_resets(a: dict, rows: list[dict], who: str, day: str) -> None:
    """The day a monthly $ limit starts again (a credit reset on the 17th counts from the 17th to the 17th)."""
    rule = copy.deepcopy(a["rule"])
    hit = [x for x in rule["limits"] if x["period"] == "month" and x["unit"] == "$"]
    if not hit:
        raise Refused(
            f"{a['label']} has no monthly $ limit. Set one first: orch usage limit {a['label']} $100."
        )
    hit[0]["since"] = day
    _rule_change(a, rows, who, f"month starts again on day {to_time(day).astimezone().day}", rule, None)


def set_period(
    a: dict, rows: list[dict], who: str, new: str, of: str | None, until: str | None, end: str | None
) -> None:
    if until and new != "until":
        raise Refused(
            "--until only goes with a limit that counts until a date. To make this limit temporary use --end <date>."
        )
    rule = copy.deepcopy(a["rule"])
    limits = rule["limits"]
    if not limits:
        raise Refused(
            f"{a['label']} has no {limit_noun(a)} yet. Set one first: orch usage limit {a['label']} <number>."
        )
    if of is None:
        if len(limits) > 1:
            raise Refused(
                f"{a['label']} has two {limit_noun(a)}s. Say which one: --of "
                + " or --of ".join(x["period"] for x in limits)
                + "."
            )
        of = limits[0]["period"]
    hit = [x for x in limits if x["period"] == of]
    if not hit:
        raise Refused(f"{a['label']} has no {PERIOD_WORDS.get(of, of)} {limit_noun(a)}.")
    if new not in allowed_periods(a):
        raise Refused(
            f"A {limit_noun(a)} of {a['label']} counts over "
            + " or ".join(PERIOD_WORDS[p] for p in allowed_periods(a))
            + "."
        )
    if new != of and any(x["period"] == new for x in limits):
        raise Refused(f"{a['label']} already has a {PERIOD_WORDS[new]} {limit_noun(a)}.")
    if new == "until" and not until:
        raise Refused("Say until when it counts: --until YYYY-MM-DD.")
    lim = hit[0]
    if new != of:
        # `since` belongs to the period: a month's reset day, or when a limit until a date began to count. Kept
        # across, a month's day (any day, also long ago) became the start of the new limit's count.
        lim.pop("since", None)
    lim["period"] = new
    if new == "until":
        lim["until"] = until
    else:
        lim.pop("until", None)
    limits.sort(key=lambda x: PERIODS.index(x["period"]))
    _rule_change(a, rows, who, f"counts over {PERIOD_WORDS[new]}", rule, end)


def set_model_stop(
    a: dict, rows: list[dict], who: str, model: str, value: float | None, end: str | None
) -> None:
    """ORCH-2382: stop starting `model` on this subscription at `value` percent of the switcher's week window of
    that model (None: no stop). Other models keep starting there."""
    if a["type"] != "subscription":
        raise Refused(f"{a['label']} is not a subscription. A model stop is for a subscription's model week.")
    if model not in MODEL_FAMILIES:
        raise Refused("Say which model: " + ", ".join(MODEL_FAMILIES) + ".")
    if value is not None and not 0 < value <= 100:
        raise Refused("A model stop is a percent above 0 and at most 100%. To take it away, write none.")
    rule = copy.deepcopy(a["rule"])
    stops = dict(rule.get("model_stops") or {})
    if value is None:
        if model not in stops:
            raise Refused(f"{a['label']} has no {model.capitalize()} stop. Nothing changed.")
        stops.pop(model)
        what = f"stop removed ({model.capitalize()} week)"
    else:
        stops[model] = value
        what = f"stops at {fmt_value(value, '%')} ({model.capitalize()} week)"
    if stops:
        rule["model_stops"] = {m: stops[m] for m in MODEL_FAMILIES if m in stops}
    else:
        rule.pop("model_stops", None)
    _rule_change(a, rows, who, what, rule, end)


def limits_words(rule: dict | None, subscription: bool = False, tz=None) -> str:
    """Where a rule stops, in a few words (docs/wording.md, ORCH-4914): a subscription 'stops at 90% (5 hours,
    default), 70% (week), 48% (Fable week)', an API credit or helper tool has a limit: '$100 per month' or 'no limit'.
    The 5 hours without a stop of their own say the default that applies then (ORCH-4848)."""
    if subscription:
        from .switching import DEFAULT_EARLY

        own = {lim["period"]: lim for lim in (rule or {}).get("limits") or []}
        stops = []
        for p in PERIODS:
            early = DEFAULT_EARLY.get(p, 100.0)
            if p in own:
                stops.append(f"{fmt_value(own[p]['value'], own[p]['unit'])} ({PERIOD_WORDS[p]})")
            elif early < 100.0:
                stops.append(f"{fmt_value(early, '%')} ({PERIOD_WORDS[p]}, default)")
        for m, v in ((rule or {}).get("model_stops") or {}).items():
            stops.append(f"{fmt_value(v, '%')} ({m.capitalize()} week)")
        return "stops at " + ", ".join(stops) if stops else "no stop"
    parts = []
    for lim in (rule or {}).get("limits") or []:
        v = fmt_value(lim["value"], lim["unit"])
        parts.append(
            f"{v} until {last_day(lim.get('until'), tz)}"
            if lim["period"] == "until"
            else f"{v} per {PERIOD_WORDS[lim['period']]}"
        )
    return ", ".join(parts) or "no limit"


def after_end(a: dict, tz=None) -> str:
    """What a temporary rule falls back to when it ends (expire), in words: 'then stops at 90% (week)' (ORCH-3852).
    `tz`: the workspace's zone (when.zone), for the last day of a limit until a date."""
    return f"then {limits_words(a.get('prev'), a['type'] == 'subscription', tz)}"


def set_end(a: dict, rows: list[dict], who: str, end: str | None, said: str = "", tz=None) -> None:
    """End the current rule at a time; it then falls back to the rule before its last change (the history line says
    to what; the owner kept this on ORCH-3852). None: no end.
    `said`: the end in the workspace's words for the history line ('2026-11-19 08:00')."""
    old = copy.deepcopy(a["rule"])
    if end is None:
        if not old.get("ends"):
            return
        a["rule"]["ends"] = None
        # the place that was part of the temporary rule is the account's own now: left in the rule, a later
        # rule with an end took the account back to it, and order by pace stayed off (it yields to `order`)
        a["rule"].pop("order", None)
        rows.append(_line(who, "rule kept, no end", a, old, copy.deepcopy(a["rule"])))
        return
    a["rule"]["ends"] = end
    if a["rule"] != old:
        what = f"rule ends {said or local_text(end, tz)}, {after_end(a, tz)}"
        rows.append(_line(who, what, a, old, copy.deepcopy(a["rule"])))


def set_left(a: dict, rows: list[dict], who: str, value: float | None, at: str | None = None) -> None:
    """What is left on an API credit now, as the person read it at the provider. orch counts down from it with the
    spend reported since (left.py). None takes it away. Setting it again, even to the same amount, starts the count
    again from now: the person read a new figure."""
    if a["type"] not in MONEY_TYPES:
        raise Refused(f"{a['label']} is a subscription; it has limits in %, not an amount left.")
    old = copy.deepcopy(a.get("left"))
    if value is None:
        if old is None:
            return
        a.pop("left", None)
        rows.append(_line(who, "amount left taken away", a, old, None))
        return
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= LEFT_MAX:
        raise Refused("Say what is left as an amount of dollars, like $74 or 0.")
    a["left"] = {"value": round(float(value), 4), "at": at or now()}
    rows.append(
        _line(who, f"left set to {fmt_value(a['left']['value'], '$')}", a, old, copy.deepcopy(a["left"]))
    )


def set_credit_end(a: dict, rows: list[dict], who: str, end: str | None) -> None:
    """The time an API credit or helper tool stops being used (UTC text), or None: no end. Unlike a rule's end
    (which falls back to the rule before), the credit itself ends: a call on it is refused from then on."""
    if a["type"] not in MONEY_TYPES:
        raise Refused(f"{a['label']} is a subscription; give its rule an end instead.")
    old = a.get("credit_ends")
    if old == end:
        return
    if end is None:
        a.pop("credit_ends", None)
        rows.append(_line(who, "credit end taken away", a, old, None))
        return
    a["credit_ends"] = end
    rows.append(_line(who, f"credit ends {end[:16].replace('T', ' ')} UTC", a, old, end))


def restore_account(a: dict, rows: list[dict], who: str) -> None:
    """Bring a removed API credit or helper tool back, with the rule and amount left it had."""
    if not a.get("removed"):
        return
    a.pop("removed", None)
    rows.append(_line(who, "account brought back", a, True, None))


def set_on(a: dict, rows: list[dict], who: str, on: bool) -> None:
    if a["on"] == on:
        return
    a["on"] = on
    rows.append(_line(who, "turned on" if on else "turned off", a, not on, on))


def set_order(
    accounts: list[dict], a: dict, rows: list[dict], who: str, place: int, end: str | None = None, tz=None
) -> None:
    """Move an account to a place (1 = used first). With an end, or while its rule is temporary, the place is part
    of that temporary rule: when the rule ends the account goes back to its place before (expire).
    `tz`: the workspace's zone (when.zone), for the day the history line names."""
    _renumber(accounts)
    n = len(accounts) if a.get("removed") else sum(1 for x in accounts if not x.get("removed"))
    if not 1 <= place <= n:
        raise Refused(
            f"There {'is' if n == 1 else 'are'} {n} account{'' if n == 1 else 's'}. Pick a place from 1 to {n}."
        )
    old = a["order"]
    temporary = bool(end or a["rule"].get("ends"))
    if place == old:
        return
    what = f"order {old} to {place}"
    if temporary:
        rule = copy.deepcopy(a["rule"])
        if not rule.get("ends"):  # a new temporary rule: the rule and place before it come back at its end
            prev = copy.deepcopy(rule)
            prev.pop("order", None)
            prev["order"] = old
            a["prev"] = prev
        elif a.get("prev") is None:
            a["prev"] = {**empty_rule(), "order": old}
        elif "order" not in a["prev"]:
            a["prev"]["order"] = old
        rule["order"] = place
        if end:
            rule["ends"] = end
        a["rule"] = rule
        what += f" until {last_day(a['rule']['ends'], tz)}"
    accounts.remove(a)
    accounts.insert(place - 1, a)
    for i, x in enumerate(accounts, 1):
        x["order"] = i
    rows.append(_line(who, what, a, old, place))


def set_model(a: dict, rows: list[dict], who: str, model: str | None, end: str | None) -> None:
    """Which model the kinds of work on this account may use: small, first or None (any: orch's own pick).
    Usage only narrows orch's pick; a model a person set on a ticket always wins (routing)."""
    if model is not None and model not in MODELS:
        raise Refused("Say small, first or any.")
    rule = copy.deepcopy(a["rule"])
    if model is None:
        rule.pop("model", None)
    else:
        rule["model"] = model
    _rule_change(a, rows, who, MODEL_WORDS[model], rule, end)


# ---------------------------------------------------------------- one money limit over several accounts


PROVIDER_WORDS = {"anthropic": "Anthropic", "openai": "OpenAI", "databricks": "Databricks"}


def provider_words(provider: str) -> str:
    return PROVIDER_WORDS.get(provider) or provider[:1].upper() + provider[1:]  # a declared one: "weatherly"


def together_label(provider: str) -> str:
    return f"All {provider_words(provider)} accounts together"


def money_accounts(accounts: list[dict], provider: str) -> list[dict]:
    """Every account of a provider that spends money, on or off: spending on any of them counts."""
    return [a for a in accounts if a["type"] in MONEY_TYPES and a.get("provider") == provider]


def set_together(
    doc: dict, rows: list[dict], who: str, provider: str, value: float | None, period: str, since: str | None
) -> None:
    """One $ limit over all money accounts of a provider (a week or a month); value None takes it away."""
    provider = (provider or "").strip().lower()
    if not _PROVIDER.fullmatch(provider):
        raise Refused("Say the provider, like openai or anthropic.")
    if value is not None and not money_accounts(doc["accounts"], provider):
        raise Refused(f"No API credit or helper tool of {provider} is listed. Add one first: orch usage add.")
    if period not in ("week", "month"):
        raise Refused("A limit over several accounts counts over a week or a month.")
    cur = next((t for t in doc["together"] if t["provider"] == provider), None)
    label = together_label(provider)
    line = {"at": now(), "who": who, "account": None, "label": label}
    if value is None:
        if cur is None:
            raise Refused(f"{label} have no limit. Nothing changed.")
        doc["together"].remove(cur)
        rows.append({**line, "what": "limit removed", "before": cur["limit"], "after": None})
        return
    lim = {"value": value, "unit": "$", "period": period}
    since = since or (cur["limit"].get("since") if cur and period == "month" else None)
    if since and period == "month":
        lim["since"] = since
    if cur and cur["limit"] == lim:
        return
    if cur:
        before = cur["limit"]
        cur["limit"] = lim
    else:
        before = None
        doc["together"].append({"provider": provider, "limit": lim})
    rows.append(
        {
            **line,
            "what": f"limit {fmt_value(value, '$')} ({PERIOD_WORDS[period]})",
            "before": before,
            "after": lim,
        }
    )


# ---------------------------------------------------------------- adding and removing an account


def add_account(
    accounts: list[dict],
    rows: list[dict],
    who: str,
    *,
    label: str,
    provider: str,
    type_: str,
    name: str,
    kinds: list[str],
    limit: float | None,
    period: str = "month",
    since: str | None = None,
    tool: str | None = None,
    first: bool = False,
    workspace: str | None = None,
    workspace_key: str | None = None,
) -> dict:
    """An API credit or helper tool, added by a person: its label, provider, kinds of work, limit and the NAME the
    credit skill already uses to find its key (never the key: a name or label that looks like one is refused).
    workspace: the workspace it belongs to (workspace_id); None keeps it for every workspace on the computer.
    workspace_key: that workspace's own id (owner()), so the credit stays with it when its folder moves."""
    label = (label or "").strip()
    provider = (provider or "").strip().lower()
    if type_ not in MONEY_TYPES:
        raise Refused(
            "Add an API credit (api-key) or a helper tool (helper-tool). Subscriptions are found by themselves."
        )
    if not label or len(label) > 64 or _SECRETISH.search(label):
        raise Refused("Give the account a short name (at most 64 letters) that is not a login or key.")
    if not _PROVIDER.fullmatch(provider):
        raise Refused("Say the provider, like openai or anthropic.")
    if not isinstance(name, str) or not _NAME.fullmatch(name) or _SECRETISH.search(name):
        raise Refused("Give the name the credit skill uses for it, like main. Never the key itself.")
    gone = next((a for a in accounts if a.get("removed") and a["label"].lower() == label.lower()), None)
    if gone:
        raise Refused(
            f"'{gone['label']}' was removed. Bring it back: orch usage restore \"{gone['label']}\"."
        )
    if any(a["label"].lower() == label.lower() for a in accounts):
        raise Refused(f"An account called '{label}' is already listed.")
    same = [a for a in accounts if a.get("provider") == provider and a.get("source", {}).get("name") == name]
    if same and all(a.get("removed") for a in same):  # on no list: only bringing it back gets the person on
        raise Refused(
            f"'{same[0]['label']}', the account of {provider} with the name {name}, was removed. "
            f'Bring it back: orch usage restore "{same[0]["label"]}".'
        )
    if same:
        raise Refused(f"An account of {provider} with the name {name} is already listed.")
    if tool is not None and not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", tool):
        raise Refused("A helper tool is named like it is in Settings, for example in small letters.")
    if period not in ("week", "month"):
        raise Refused("A limit of a new account counts over a week or a month.")
    limits = []
    if limit is not None:
        lim = {"value": limit, "unit": "$", "period": period}
        if since and period == "month":
            lim["since"] = since
        limits.append(lim)
    a = {
        "id": new_id(accounts),
        "label": label,
        "type": type_,
        "provider": provider,
        "source": {"reader": "none", "name": name},
        "on": True,
        "order": 0 if first else len(accounts) + 1,
        "rule": {"limits": limits, "for": [k for k in KINDS if k in kinds], "ends": None},
        "prev": None,
    }
    if tool:
        a["tool"] = tool
    if workspace:
        a["workspace"] = workspace
        if workspace_key:
            a["workspace_key"] = workspace_key
    accounts.append(a)
    _renumber(accounts)
    rows.append(_line(who, "account added", a, None, {"label": label, "order": a["order"]}))
    return a


def add_gateway(
    accounts: list[dict],
    rows: list[dict],
    who: str,
    *,
    label: str,
    provider: str,
    keyname: str,
    spend_log: str,
    tool: str,
    kinds: list[str] | None = None,
    limit: float | None = None,
    first: bool = False,
    workspace: str | None = None,
    workspace_key: str | None = None,
) -> dict:
    """A model gateway account (an API credit its helper tool runs through, gateway.py). Its address and token are
    in the key store under `keyname`; Usage keeps only that name, the label and where orch logs the spend of the
    helper runs on it (keystart.py, `.orch/run/helper-spend.jsonl`, counted by the label)."""
    label = (label or "").strip()
    if not label or len(label) > 64 or _SECRETISH.search(label):
        raise Refused("Give the gateway a short name (at most 64 letters) that is not a login or key.")
    if not _PROVIDER.fullmatch(provider) or not _KEYNAME.fullmatch(keyname):
        raise Refused("That gateway cannot be saved. Try again.")
    gone = next((a for a in accounts if a.get("removed") and a["label"].lower() == label.lower()), None)
    if gone:
        raise Refused(
            f"'{gone['label']}' was removed. Bring it back: orch usage restore \"{gone['label']}\"."
        )
    if any(a["label"].lower() == label.lower() for a in accounts):
        raise Refused(f"An account called '{label}' is already listed.")
    limits = [{"value": limit, "unit": "$", "period": "month"}] if limit is not None else []
    a = {
        "id": new_id(accounts),
        "label": label,
        "type": "api-key",
        "provider": provider,
        "source": {"reader": "spend-log", "path": spend_log, "name": label},
        "on": True,
        "order": 0 if first else len(accounts) + 1,
        "rule": {"limits": limits, "for": [k for k in KINDS if k in (kinds or [])], "ends": None},
        "prev": None,
        "tool": tool,
        "gateway": {"keyname": keyname},
    }
    if workspace:
        a["workspace"] = workspace
        if workspace_key:
            a["workspace_key"] = workspace_key
    accounts.append(a)
    _renumber(accounts)
    rows.append(_line(who, "gateway added", a, None, {"label": label, "order": a["order"]}))
    return a


def remove_account(accounts: list[dict], a: dict, rows: list[dict], who: str) -> None:
    """Take an API credit or helper tool off the list (its history stays): it is kept marked removed, never used,
    and comes back with restore_account(). A subscription is turned off instead: the account switcher would find it
    again."""
    if a["type"] not in MONEY_TYPES:
        raise Refused(
            f"{a['label']} is a subscription Usage finds by itself. Turn it off instead: orch usage off."
        )
    if a.get("removed"):
        return
    a["removed"] = (
        True  # kept, so a credit skill listing it again does not add it back on; restore brings it back
    )
    rows.append(_line(who, "account removed", a, {"label": a["label"], "order": a["order"]}, None))


def _add_months(d: datetime, n: int) -> datetime:
    import calendar

    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return d.replace(year=y, month=m, day=min(d.day, calendar.monthrange(y, m)[1]))


def month_window(lim: dict, at: datetime) -> tuple[datetime, datetime]:
    """(start, next start) of a monthly limit at `at`. With `since` (the day the credit starts again, e.g. a reset on
    the 17th) a month runs from that day to the same day of the next month; without it, the calendar month. Both in
    this computer's time, worked out on the local calendar so a change of summer time never moves the reset."""
    local = at.astimezone().replace(tzinfo=None)
    anchor = None
    if is_time(lim.get("since")):
        anchor = to_time(lim["since"]).astimezone().replace(tzinfo=None)
    if anchor is None:
        start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        nxt = _add_months(start, 1)
    else:  # a reset day in the future counts back: a reset on the 17th typed on the 10th ran from last month's 17th
        n = (local.year - anchor.year) * 12 + local.month - anchor.month
        if _add_months(anchor, n) > local:
            n -= 1
        start, nxt = _add_months(anchor, n), _add_months(anchor, n + 1)
    return start.astimezone(), nxt.astimezone()  # naive local -> aware, with the right offset for that day


def utc_text(d: datetime) -> str:
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt_value(value: float, unit: str) -> str:
    n = f"{value:g}"
    return f"${n}" if unit == "$" else f"{n}%"
