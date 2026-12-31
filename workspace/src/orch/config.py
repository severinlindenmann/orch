"""`.orch/config.toml`: read it, and change the few keys orch owns ([workspace] agent, [agents.<name>]).

Everything else in the file (add-on tables, the user's own lines and comments) is left as it is.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import sys
import tomllib
import unicodedata
from pathlib import Path

from orch import procs
from orch.errors import LockBusy, Refused

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}\Z")
_HEADER = re.compile(r"^\s*\[\[?\s*([^\]\[]+?)\s*\]\]?\s*(#.*)?$")


def path(root: Path) -> Path:
    return root / ".orch" / "config.toml"


@contextlib.contextmanager
def _writing(lock: Path, what: Path):
    """One writer at a time for a settings file: the read, the change and the replace happen under one lock,
    so two writes at once never lose each other's settings (ORCH-3719)."""
    with procs.file_lock(lock, wait=10.0) as got:
        if not got:
            raise LockBusy(f"{what} is busy: another orch command is changing it. Try again in a moment.")
        yield


def _read_for_write(p: Path) -> dict:
    """The JSON document a write changes. A missing file is empty; a file that is there but cannot be read
    right now (antivirus, OneDrive, a sharing violation) refuses, so the write never wipes the other
    workspaces' entries in it. A broken file is replaced (it is unreadable for every reader anyway)."""
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise Refused(
            f"orch could not read {p} just now ({e.strerror or e}). Close the program that holds it, then "
            "try again."
        ) from None
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


SECTIONS = ("workspace", "agents")  # read as tables by every command


def read(root: Path) -> dict:
    p = path(root)
    if not p.is_file():
        return {}
    try:
        # utf-8-sig: Notepad and Set-Content -Encoding utf8 put a byte order mark first (ORCH-3724)
        doc = tomllib.loads(p.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise Refused(
            f"{p} is not valid TOML ({e}). Fix it (save it as UTF-8), or remove the line you added last."
        ) from None
    for name in SECTIONS:  # ORCH-5048: `workspace = "x"` (a section written as a key) crashed every command
        if name in doc and not isinstance(doc[name], dict):
            raise Refused(
                f"{p} has a line '{name} = ...', but {name} is a section: write [{name}] on its own line "
                "and its settings below it, or remove that line."
            )
    return doc


# ---- THE trust rule: orch runs a settings-supplied agent command only if THIS person approved exactly that
# command on THIS machine. Approvals live in the orch home (like permissions.json), never in the workspace,
# and do not depend on git, links or where the file came from. Any error = not approved.


def _approvals_path() -> Path:
    from orch import addons

    return addons.home() / "agent-approvals.json"


def _entry_key(root: Path, name: str, e: dict, scripts: bool = True, folder: Path | None = None) -> str:
    """What a yes is bound to: the entry's text and, when it runs a file of this folder, what that file holds
    (agentscript; folder: in this copy of it). scripts=False: the text alone, as a yes was kept before
    ORCH-6495."""
    from orch import agentscript

    ws = str(root.resolve())
    doc = [ws, name, e.get("adapter"), e.get("command"), e.get("interactive"), e.get("prompt")]
    if scripts and (d := agentscript.digest(root, e, folder)):
        doc.append(d)
    return hashlib.sha256(json.dumps(doc).encode("utf-8")).hexdigest()


def _runs_command(e: dict) -> bool:
    return bool(e.get("command") or e.get("interactive"))


def agent_approved(root: Path, name: str, e: dict, folder: Path | None = None) -> bool:
    """A person said yes to this entry here. folder: with the scripts as they are in this copy of it."""
    if not _runs_command(e):
        return True
    try:
        data = json.loads(_approvals_path().read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return False
        if _entry_key(root, name, e, folder=folder) in data:
            return True
        if folder is not None:
            return False
        old = _entry_key(root, name, e, scripts=False)
        if old not in data:
            return False
    except Exception:  # noqa: BLE001 - fail closed on anything
        return False
    # a yes from before the script counted: an update asks nobody again, from now on it is bound to the script
    # as it is; cannot be written just now: no yes this time, the next look tries again
    try:
        approve_agent(root, name, e, instead=old)
    except (OSError, Refused):
        return False
    return True


def agent_copy_refused(root: Path, name: str, folder: Path) -> str | None:
    """Why this workspace's own agent command does not start in `folder`, a ticket's own copy of the
    workspace: the script it runs there is not one the person allowed. None when it may."""
    from orch import agentscript

    e = _raw_entries(root).get(name)
    if e is None or not _runs_command(e) or folder.resolve() == root.resolve():
        return None
    if agentscript.same(root, folder, e) or agent_approved(root, name, e, folder):  # or an earlier version
        return None
    return (
        f"The script that '{name}' runs is another one in this ticket's own copy of the folder than the one "
        "you allowed. Put the same script in both, then start it again."
    )


def approve_agent(root: Path, name: str, e: dict, instead: str | None = None, key: str | None = None) -> None:
    """A person's yes for exactly this command here (the hash covers workspace, name, adapter, command,
    interactive, prompt and the folder's files it runs: any change asks again). instead: the kept yes this
    one takes the place of; gone meanwhile, nothing is written.
    key: the one the person was shown, so a script that changes right now is not what they said yes to."""
    p = _approvals_path()
    k = key or _entry_key(root, name, e)
    # read, change and replace under one lock: two people's yes at once both stay (ORCH-3855, as ORCH-3719)
    # the lock keeps the file's own name, so the helpers' deny rule for that name covers it too
    with _writing(p.with_name(f".{p.stem}.lock"), p):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = []
        except OSError as err:  # held by another program right now: refuse, never wipe the other entries
            raise Refused(
                f"orch could not read {p} just now ({err.strerror or err}). Try again in a moment."
            ) from None
        except ValueError:
            data = []
        if not isinstance(data, list):
            data = []
        if instead is not None:
            if instead not in data:
                return
            data = [x for x in data if x != instead]
        if k in data and instead is None:
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
        try:
            tmp.write_text(json.dumps([x for x in data if x != k][-500:] + [k]), encoding="utf-8")
            procs.replace(tmp, p)
        finally:
            tmp.unlink(missing_ok=True)


def _raw_entries(root: Path) -> dict[str, dict]:
    out = {}
    try:
        agents = read(root).get("agents") or {}
    except Refused:
        return {}
    for name, e in agents.items():
        if isinstance(e, dict) and NAME_RE.fullmatch(name) and isinstance(e.get("adapter"), str):
            out[name] = {
                k: e[k] for k in ("adapter", "command", "interactive", "prompt") if isinstance(e.get(k), str)
            }
    return out


SHOW_MAX = 500  # an entry with a longer field cannot be shown in full, so it cannot be approved


def _safe_text(v: str) -> bool:
    """Plain printable text only: no control (C0/C1, ESC), format (bidi, zero-width), line/paragraph
    separator, private-use or unassigned character, and no space but the plain one.
    What is shown is exactly what is hashed."""
    import unicodedata

    return len(v) <= SHOW_MAX and all(
        c == " " or (unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp", "Zs"))
        for c in v
    )


def pending_agents(root: Path) -> list[dict]:
    """Entries of this workspace's settings that name a command nobody approved here. Every field the approval
    covers is returned in full, plus `key` (the hash the approval is bound to) and `showable`."""
    out = []
    for n, e in _raw_entries(root).items():
        if agent_approved(root, n, e):
            continue
        fields = {k: e.get(k) for k in ("adapter", "command", "interactive", "prompt")}
        out.append(
            {
                "name": n,
                **fields,
                "key": _entry_key(root, n, e),
                "showable": all(_safe_text(v) for v in fields.values() if isinstance(v, str))
                and _safe_text(n),
            }
        )
    return out


def allow_agent(root: Path, name: str, key: str, by: str | None = None) -> str:
    """Approve exactly ONE entry, and only if it is still what was shown (its key matches now). Never
    approves several entries. A person only: a helper could write the entry by hand and allow it itself."""
    person_only(by, "allows a helper command here")
    e = _raw_entries(root).get(name) if isinstance(name, str) else None
    if e is None:
        raise Refused("That agent is not in this workspace's settings (any more). Please look again.")
    if not isinstance(key, str) or _entry_key(root, name, e) != key:
        raise Refused("That command changed since you looked. Please look again.")
    if not (_safe_text(name) and all(_safe_text(v) for v in e.values() if isinstance(v, str))):
        raise Refused(
            "That command cannot be shown safely (too long or odd characters), so it cannot be allowed."
        )
    approve_agent(root, name, e, key=key)
    return name


def untrusted_note(root: Path) -> str | None:
    """Plain line for a command this machine has not approved; None when nothing waits."""
    p = pending_agents(root)
    if not p:
        return None
    if not p[0]["showable"]:
        return "This workspace asks to run a command orch can't show safely. It is not run."
    c = p[0]["command"] or p[0]["interactive"] or ""
    return f"This workspace asks to run `{c[:200]}`. Allow it on this machine first: orch private"


def _builtin_names() -> set[str]:
    from orch import adapters

    return set(adapters.builtin_names())


def agent_name(root: Path) -> str | None:
    """The agent that does the work here ([workspace] agent), or None when nobody chose. A name that is not
    built in counts only when its command is approved here."""
    v = (read(root).get("workspace") or {}).get("agent")
    if not (isinstance(v, str) and v):
        return None
    if v not in _builtin_names() and v not in agent_entries(root):
        return None
    return v


PERMISSION_MODES = ("ask", "auto", "full")
DEFAULT_PERMISSIONS = "auto"
DEFAULT_LIVE_IDLE_MINUTES = 60


def _perm_file() -> Path:
    from orch import addons

    return addons.home() / "permissions.json"


def _perm_key(root: Path) -> str:
    return hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:32]


def permissions(root: Path | None) -> str:
    """What agents may do here without asking: ask | auto | full. Kept per machine in the orch home, keyed by
    the workspace's real path, never in the workspace: a committed config.toml (a cloned repo, or an agent
    editing it) cannot raise it. A permissions key in .orch/config.toml is ignored. Default: auto."""
    if root is None:
        return DEFAULT_PERMISSIONS
    try:
        v = json.loads(_perm_file().read_text(encoding="utf-8")).get(_perm_key(root))
    except (OSError, ValueError, AttributeError):
        return DEFAULT_PERMISSIONS
    return v if v in PERMISSION_MODES else DEFAULT_PERMISSIONS


def set_permissions(root: Path, value: str, by: str = "human:owner") -> str:
    """Save the mode for this machine. An agent may lower it, never raise it."""
    if value not in PERMISSION_MODES:
        raise Refused(f"'{value}' is not a mode. Pick one of: {', '.join(PERMISSION_MODES)}.")
    if by.startswith("agent:") and PERMISSION_MODES.index(value) > PERMISSION_MODES.index(permissions(root)):
        raise Refused(
            "Only a person can allow an agent more. Ask them to run: "
            f"orch config set workspace.permissions {value}"
        )
    p = _perm_file()
    with _writing(p.with_name(".permissions.lock"), p):
        doc = _read_for_write(p)
        doc[_perm_key(root)] = value
        _write_private(p, doc)
    return value


def _write_private(p: Path, doc: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)  # private
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps(doc, indent=1).encode("utf-8"))
        procs.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


# ------------------------------------------------------------------ separate copies (per machine)
#
# `workflow.copies`, `workflow.copies_max` and `workflow.copy_setup` are kept like the permission mode: per
# machine in the orch home, keyed by the workspace's real path, never in the workspace. copy_setup is a
# command
# orch RUNS: a committed .orch/config.toml (a cloned repo, or an agent editing it) must not be able to
# choose it.

COPIES_MODES = ("off", "together", "always")
DEFAULT_COPIES = "together"
DEFAULT_COPIES_MAX = 3
MAX_COPIES_MAX = 20
MAX_COPY_SETUP = 500


def _copies_file() -> Path:
    from orch import addons

    return addons.home() / "copies.json"


def _copies_doc() -> dict:
    try:
        doc = json.loads(_copies_file().read_text(encoding="utf-8"))
    except (OSError, ValueError, Refused):  # no usable orch home: the defaults
        return {}
    return doc if isinstance(doc, dict) else {}


def _copies_get(root: Path | None, key: str):
    if root is None:
        return None
    try:
        mine = _copies_doc().get(_perm_key(root))
    except Refused:
        return None
    return mine.get(key) if isinstance(mine, dict) else None


def _copies_set(root: Path, key: str, value) -> None:
    p = _copies_file()
    with _writing(p.with_name(".copies.lock"), p):
        doc = _read_for_write(p)
        mine = doc.get(_perm_key(root))
        mine = dict(mine) if isinstance(mine, dict) else {}
        if value is None:
            mine.pop(key, None)
        else:
            mine[key] = value
        doc[_perm_key(root)] = mine
        _write_private(p, doc)


# ORCH-5821: the switches that make orch start work by itself count only where a person turned them on. The
# file (.orch/config.toml) says on or off and may come with a copied or cloned workspace; which ones a
# person turned on on this computer is kept here, per workspace: "on_here". SWITCHES_SINCE marks that this
# computer had its one changeover from an older orch: every workspace with an add-on turned on here then
# keeps the switches it had on.
OWN_SWITCHES = ("dispatcher", "reviewer", "auto_reviewer", "away", "reviewer_answers")
# which of orch's own passes each belongs to (ownpasses.PASSES), the first being what a first "on" turns on
ROLE_SWITCHES = {
    "watcher": ("dispatcher",),
    "reviewer": ("reviewer", "auto_reviewer", "away", "reviewer_answers"),
}
SWITCHES_SINCE = "switches_since"


def _switches_on(root: Path) -> list[str]:
    return [k for k in OWN_SWITCHES if file_switch(root, "workflow", k, False) is True]


def _switch_state() -> dict:
    """copies.json, after the changeover. That reads the add-ons a person turned on (addons.record_consent,
    which calls this first): this computer's own record, older than anything that arrives after the update."""
    doc = _copies_doc()
    if SWITCHES_SINCE in doc:
        return doc
    from datetime import UTC, datetime

    from orch import addons

    p = _copies_file()
    with _writing(p.with_name(".copies.lock"), p):
        doc = _read_for_write(p)
        if SWITCHES_SINCE in doc:
            return doc
        for e in addons._consents():
            try:
                ws = Path(e["workspace"])
                if addons.read_local_id(ws) != e.get("workspace_id"):
                    continue
                if on := _switches_on(ws):
                    mine = doc.get(_perm_key(ws))
                    doc[_perm_key(ws)] = {**(mine if isinstance(mine, dict) else {}), "on_here": on}
            except (KeyError, TypeError, ValueError, OSError, Refused):
                continue  # a workspace that is gone or cannot be read has nothing to carry over
        doc[SWITCHES_SINCE] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        _write_private(p, doc)
    return doc


def switches_here(root: Path) -> list[str]:
    """The switches of OWN_SWITCHES a person turned on on this computer; none when that cannot be read."""
    try:
        mine = _switch_state().get(_perm_key(root))
    except (OSError, Refused):
        return []
    on = mine.get("on_here") if isinstance(mine, dict) else None
    return [k for k in on if k in OWN_SWITCHES] if isinstance(on, list) else []


def _set_switch(root: Path, key: str, value: bool, by: str | None) -> None:
    """One of OWN_SWITCHES. by: who; None is orch's own code acting for the person. A helper's "on" is only
    the file's: it starts nothing until a person says it too. "On" is recorded here before the file says it,
    so an orch home that cannot be written refuses it whole; "off" always works."""
    here = switches_here(root)
    if value and by and not by.startswith("human:"):
        set_key(root, "workflow", key, value)
        return
    now = [k for k in OWN_SWITCHES if (value if k == key else k in here)]
    if value and now != here:
        _copies_set(root, "on_here", now)
    if value:  # a person wants its role again: it is no longer switched off on the Manager page
        for name, keys in ROLE_SWITCHES.items():
            if key in keys and role_off(root, name) is not None:
                set_role_off(root, name, None)
    set_key(root, "workflow", key, value)
    if not value and now != here:
        _copies_set(root, "on_here", now or None)


def diag_enabled(root: Path | None) -> bool:
    """The always-on debug log (contracts/diag.md): on unless a person switched it off on this computer."""
    v = _copies_get(root, "diag_enabled")
    return v if isinstance(v, bool) else True


def set_diag_enabled(root: Path, on: bool) -> bool:
    _copies_set(root, "diag_enabled", bool(on))
    return bool(on)


def copies_mode(root: Path | None) -> str:
    """off | together (default: a copy when another agent already works in the folder) | always."""
    v = _copies_get(root, "copies")
    return v if v in COPIES_MODES else DEFAULT_COPIES


def copies_max_set(root: Path | None) -> bool:
    """The person chose the number of copies themselves."""
    v = _copies_get(root, "copies_max")
    return isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= MAX_COPIES_MAX


def copies_max_by_person(root: Path | None) -> bool | None:
    """Did a person store the number? None: no number, or one stored before orch kept this."""
    if not copies_max_set(root):
        return None
    by = _copies_get(root, "copies_max_by")
    return {"person": True, "helper": False}.get(by) if isinstance(by, str) else None


def copies_max(root: Path | None) -> int:
    """The person's own number. Unless one is set: as many as helpers may work at once (auto_max), at least
    DEFAULT_COPIES_MAX. ORCH-6539: 7 helpers with 3 copies refused the fourth its copy again and again."""
    if copies_max_set(root):
        return _copies_get(root, "copies_max")
    return min(MAX_COPIES_MAX, max(DEFAULT_COPIES_MAX, auto_max(root)))


def copy_setup(root: Path | None) -> str | None:
    """The command the person chose to prepare a new copy (e.g. "npm ci"), or None."""
    v = _copies_get(root, "copy_setup")
    return v if isinstance(v, str) and v.strip() and len(v) <= MAX_COPY_SETUP and "\n" not in v else None


def set_copies_mode(root: Path, value: str) -> str:
    if value not in COPIES_MODES:
        raise Refused(f"'{value}' is not a choice. Pick one of: {', '.join(COPIES_MODES)}.")
    _copies_set(root, "copies", value)
    return value


def set_copies_max(root: Path, value: str, by: str | None = None) -> int | None:
    """A number, or "auto" to remove the person's number (None): the limit follows the helpers again."""
    if value == "auto":
        _copies_set(root, "copies_max", None)
        _copies_set(root, "copies_max_by", None)
        return None
    if not value.isdigit() or not 1 <= int(value) <= MAX_COPIES_MAX:
        raise Refused(f"Give a whole number of copies, from 1 to {MAX_COPIES_MAX}, or auto.")
    _copies_set(root, "copies_max", int(value))
    # by: who; None is orch's own code acting for the person (as in _set_switch)
    _copies_set(root, "copies_max_by", "helper" if by and not by.startswith("human:") else "person")
    return int(value)


def set_copy_setup(root: Path, value: str) -> str | None:
    """ "" or "none" clears it. One line, at most MAX_COPY_SETUP characters; it is split into words, never run
    through a shell."""
    v = value.strip()
    if v in ("", "none"):
        _copies_set(root, "copy_setup", None)
        return None
    if "\n" in v or "\r" in v or "\x00" in v or len(v) > MAX_COPY_SETUP:
        raise Refused(f"Give one line of at most {MAX_COPY_SETUP} characters.")
    _copies_set(root, "copy_setup", v)
    return v


def live_idle_minutes(root: Path | None) -> int:
    """[workspace] live_idle_minutes: how long a live session may sit idle (or the ticket stay Done) before
    it is closed. Default 60; a value that is not a whole number above 0 is the default."""
    if root is None:
        return DEFAULT_LIVE_IDLE_MINUTES
    try:
        v = (read(root).get("workspace") or {}).get("live_idle_minutes")
    except Refused:
        return DEFAULT_LIVE_IDLE_MINUTES
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else DEFAULT_LIVE_IDLE_MINUTES


HELPERS_MOST = 20  # the most a person can choose for both helper limits (owner, 22 Dec 2026, ORCH-4737)
LIVE_MAX_CHOICES = range(2, HELPERS_MOST + 1)  # Settings > Limits > Never more than: No limit, or 2 to 20


def live_max(root: Path | None) -> int | None:
    """[workspace] live_max: how many helpers may work at once in this workspace. None (the default, also 0 or
    any value outside 2..20) is no limit; a number makes the next start wait in line until one closes."""
    if root is None:
        return None
    try:
        v = (read(root).get("workspace") or {}).get("live_max")
    except Refused:
        return None
    return v if isinstance(v, int) and not isinstance(v, bool) and v in LIVE_MAX_CHOICES else None


AUTO_MAX_DEFAULT = 3  # Settings > Limits > Helpers working at once ([workspace] auto_max), ORCH-4530
AUTO_MAX_CHOICES = range(1, HELPERS_MOST + 1)


def _whole(v: object, choices: range) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v in choices else None


def auto_max(root: Path | None) -> int:
    """[workspace] auto_max, Settings > Limits > Helpers working at once (ORCH-4530): how many helpers may
    work at once before orch starts no more by itself (a repeat, a wait that is over, the line, the budget
    start, a role, a problem report). Every helper at work counts, a person's own too, so orch makes room
    for them; a person's own start never waits for it. Default 3.

    It took the place of [workflow] dispatcher_helpers (the budget start's own number, which this one silently
    capped): while that is still in the file and the budget start is on, it is the number, so a workspace that
    had "about 3 at once" keeps 3; saving this setting removes it (set_auto_max)."""
    if root is None:
        return AUTO_MAX_DEFAULT
    try:
        data = read(root)
    except Refused:
        return AUTO_MAX_DEFAULT
    old = _whole((data.get("workflow") or {}).get("dispatcher_helpers"), DISPATCHER_HELPERS_CHOICES)
    if old is not None and dispatcher_on(root):
        return old
    mine = _whole((data.get("workspace") or {}).get("auto_max"), AUTO_MAX_CHOICES)
    return mine if mine is not None else old if old is not None else AUTO_MAX_DEFAULT


DEFAULT_FOCUS_LIVE_SESSION = True
# owner pick B a of ORCH-2188 (26 Nov): typing into a helper's screen is on; watch only is a setting
DEFAULT_FOCUS_SESSION_TYPING = True
DEFAULT_FOCUS_TERMINAL_TYPING = (
    False  # the plain terminal is a shell: its own switch, off (owner, ORCH-261 q7)
)
DEFAULT_RECORD_KEEP_DAYS = 90
DEFAULT_RECORD_MAX_MB = 2048
DEFAULT_INSIGHTS_SHARE_COUNTS = True
DEFAULT_INSIGHTS_SHARE_NAMES = False


def _reserved(
    root: Path | None, section: str, key: str, default: bool | int, positive: bool = True
) -> bool | int:
    if root is None:
        return default
    try:
        table = read(root).get(section)
    except Refused:
        return default
    value = table.get(key) if isinstance(table, dict) else None
    if type(value) is not type(default):
        return default
    return value if isinstance(value, bool) or not positive or value > 0 else default


# Retention settings (Settings, This workspace): a number, not a switch. A file value is snapped DOWN to the
# allowed list and never below the floor (30 days / 512 MB), so an edit of config.toml can never make
# pruning delete nearly the whole record.
RETENTION_DEFAULTS = {"insights.keep_days": 90, "insights.max_mb": 2048}
RETENTION_ALLOWED = {"insights.keep_days": (30, 90, 365), "insights.max_mb": (512, 1024, 2048, 4096)}
RETENTION_FLOOR = {setting: min(allowed) for setting, allowed in RETENTION_ALLOWED.items()}


def retention_snap(setting: str, value: int) -> int:
    """A FILE retention number as it can count: snapped DOWN to the allowed list (keep_days 100 -> 90,
    99999 -> 365) and never below the floor (a whole number <= 0 reads as "as little as possible"). Anything
    but a whole number (true, a float, a string) is the default."""
    if type(value) is not int:
        return RETENTION_DEFAULTS[setting]
    if value <= 0:
        return RETENTION_FLOOR[setting]
    return max((v for v in RETENTION_ALLOWED[setting] if v <= value), default=RETENTION_FLOOR[setting])


# Limits of orch's own data (datalimits.py, ORCH-5937): [data] in config.toml, a number of a fixed list. A
# value that is not on the list is snapped DOWN to it, never below the lowest.
DATA_KEYS = {  # setting -> (default, allowed)
    "data.run_days": (30, (7, 30, 90, 365)),
    "data.run_log_mb": (50, (10, 50, 200)),
    "data.search_index_mb": (1024, (256, 512, 1024, 4096)),
}


def data_limit(root: Path | None, setting: str) -> int:
    default, allowed = DATA_KEYS[setting]
    v = _reserved(root, "data", setting.split(".", 1)[1], default)
    return max((a for a in allowed if a <= v), default=min(allowed))


def set_data_limit(root: Path, setting: str, value: str) -> int:
    allowed = DATA_KEYS[setting][1]
    if not (value.isascii() and value.isdigit()) or int(value) not in allowed:
        raise Refused("Choose one of: " + ", ".join(str(a) for a in allowed) + ".")
    set_key(root, "data", setting.split(".", 1)[1], int(value))
    return int(value)


RESERVED_DEFAULTS = {
    ("focus", "live_session"): DEFAULT_FOCUS_LIVE_SESSION,
    ("focus", "session_typing"): DEFAULT_FOCUS_SESSION_TYPING,
    ("focus", "terminal_typing"): DEFAULT_FOCUS_TERMINAL_TYPING,
    ("record", "keep_days"): DEFAULT_RECORD_KEEP_DAYS,
    ("record", "max_mb"): DEFAULT_RECORD_MAX_MB,
    ("insights", "share_counts"): DEFAULT_INSIGHTS_SHARE_COUNTS,
    ("insights", "share_names"): DEFAULT_INSIGHTS_SHARE_NAMES,
}


def file_value(root: Path | None, section: str, key: str) -> bool | int:
    """The value as the FILE says it (a wrong type or a bool for a number is the default). A retention number
    is snapped DOWN to its allowed list with a floor (retention_snap); any other number <= 0 is the
    default."""
    setting = _RETENTION_SETTINGS.get((section, key))
    value = _reserved(root, section, key, RESERVED_DEFAULTS[(section, key)], positive=setting is None)
    return value if setting is None else retention_snap(setting, value)


def file_switch(root: Path, section: str, key: str, default: bool) -> bool | None:
    """A switch as the FILE says it: the parsed true / false (no key: `default`), or None when the file cannot
    be read (not valid TOML, mid-write) or the value is not true / false. None counts as off."""
    try:
        table = read(root).get(section, {})
    except (Refused, OSError):
        return None
    value = table.get(key, default) if isinstance(table, dict) else None
    return value if isinstance(value, bool) else None


_RETENTION_SETTINGS = {("record", "keep_days"): "insights.keep_days", ("record", "max_mb"): "insights.max_mb"}


def focus_live_session(root: Path | None) -> bool:
    return _reserved(root, "focus", "live_session", DEFAULT_FOCUS_LIVE_SESSION)


def focus_session_typing(root: Path | None) -> bool:
    """On unless the workspace turned it off. A config file that cannot be read, or a value that is not
    true / false, counts as off: a person who chose watch only never gets typing back by a broken file."""
    if root is None:
        return DEFAULT_FOCUS_SESSION_TYPING
    return file_switch(root, "focus", "session_typing", DEFAULT_FOCUS_SESSION_TYPING) is True


SESSION_TYPING_KEY = "focus.session_typing"  # the `orch config` key of the setting below


def set_focus_session_typing(root: Path, value: bool) -> bool:
    """[focus] session_typing (default on, ORCH-2314): may the person type into the helper's screen."""
    set_key(root, "focus", "session_typing", bool(value))
    return bool(value)


def focus_terminal_typing(root: Path | None) -> bool:
    return _reserved(root, "focus", "terminal_typing", DEFAULT_FOCUS_TERMINAL_TYPING)


TERMINAL_TYPING_KEY = "focus.terminal_typing"  # the `orch config` key of the setting below


def set_focus_terminal_typing(root: Path, value: bool) -> bool:
    """[focus] terminal_typing (default off): may the person type into the plain terminal, a shell on this
    computer. Its own switch, apart from typing into a helper's screen (owner, ORCH-261)."""
    set_key(root, "focus", "terminal_typing", bool(value))
    return bool(value)


def record_keep_days(root: Path | None) -> int:
    """[record] keep_days as the file says it (snapped to the allowed list, default 90)."""
    return file_value(root, "record", "keep_days")


def record_max_mb(root: Path | None) -> int:
    """[record] max_mb as the file says it (snapped to the allowed list, default 2048)."""
    return file_value(root, "record", "max_mb")


def insights_share_counts(root: Path | None) -> bool:
    """[insights] share_counts (default on). A file that cannot be read, or a value that is not true / false,
    is off."""
    if root is None:
        return False
    return file_switch(root, "insights", "share_counts", DEFAULT_INSIGHTS_SHARE_COUNTS) is True


def insights_share_names(root: Path | None) -> bool:
    """[insights] share_names (default off). A file that cannot be read, or a value that is not true / false,
    is off."""
    if root is None:
        return False
    return file_switch(root, "insights", "share_names", DEFAULT_INSIGHTS_SHARE_NAMES) is True


def conn_grants(root: Path) -> dict:
    """[conn.allow] grants by connection name ("*" or a list of action names). A wrong shape is no grant."""
    try:
        table = (read(root).get("conn") or {}).get("allow")
    except (Refused, OSError, AttributeError):
        return {}
    if not isinstance(table, dict):
        return {}
    return {
        name: val
        for name, val in table.items()
        if val == "*" or (isinstance(val, list) and all(isinstance(a, str) for a in val))
    }


SHARE_BLOCKED_MSG = {
    "not_connected": "Sharing counts is not available: this workspace is not connected to a relay.",
    "off_by_admin": "Sharing counts is not available: your admin turned it off for this workspace.",
}


def share_counts_state(root: Path) -> str:
    """The state of the daily counts upload (counts.md `sharing.counts`, usage-counts.md): `not_connected` (no
    relay connection, `.orch/secrets/relay.json`), `off_by_admin` (the last relay policy said
    `usage_counts: "off"`; kept by relay.refresh in `.orch/secrets/policy.json`), else `on` / `off` (the
    effective `insights.share_counts`). The core and the Insights page read the same state. The policy file
    counts only while there is a connection, and relay.connect clears it (a new connection never inherits the
    last relay's policy)."""
    from orch import net

    sec = net.secrets_dir(root)
    relay = net.read_json(sec / "relay.json", None)
    if not isinstance(relay, dict) or not {"url", "workspace", "token"} <= relay.keys():
        return "not_connected"
    policy = net.read_json(sec / "policy.json", None)
    if isinstance(policy, dict) and policy.get("usage_counts") == "off":
        return "off_by_admin"
    return "on" if insights_share_counts(root) else "off"


def share_counts_blocked(root: Path) -> str | None:
    """`not_connected` / `off_by_admin` when share_counts cannot be turned on here, else None."""
    state = share_counts_state(root)
    return state if state in SHARE_BLOCKED_MSG else None


INSIGHTS_KEYS = {  # setting -> ([table], key) in config.toml
    "insights.share_counts": ("insights", "share_counts"),
    "insights.share_names": ("insights", "share_names"),
    "insights.keep_days": ("record", "keep_days"),
    "insights.max_mb": ("record", "max_mb"),
}


def set_insights(root: Path, setting: str, value: bool | int, by: str | None = None) -> bool | int:
    """An Insights setting, written to config.toml. Lowering retention deletes nothing now: the next pruning
    applies it."""
    table, key = INSIGHTS_KEYS[setting]
    set_key(root, table, key, value)
    return value


class InsightsRefused(Refused):
    """A refusal of change_insights with its contract code (`{"error", "code"}`)."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code
        self.extra = {"code": code}


def insights_value(root: Path, setting: str) -> bool | int:
    """The EFFECTIVE value of an Insights setting (share_* with the person's record, retention the lower of
    file and record)."""
    return {
        "insights.share_counts": insights_share_counts,
        "insights.share_names": insights_share_names,
        "insights.keep_days": record_keep_days,
        "insights.max_mb": record_max_mb,
    }[setting](root)


def insights_text(value: bool | int) -> str:
    """How a value is written in a command: on/off, or the number."""
    return ("on" if value else "off") if isinstance(value, bool) else str(value)


def _same_text(setting: str, text: str, current: bool | int) -> bool:
    t = str(text).strip().lower()
    if isinstance(current, bool):
        t = {"true": "on", "false": "off"}.get(t, t)
    elif t.isascii() and t.isdigit():
        t = str(int(t))
    return t == insights_text(current)


def change_insights(
    root: Path,
    setting: str,
    value: bool | int,
    *,
    by: str | None = None,
    if_current: str | None = None,
) -> dict:
    """Change an Insights setting: refuse a stale `if_current` (code `changed`), classify widen / same, write
    the file. `insights.share_counts` = on is refused (`not_available`, nothing written) while the share state
    is off_by_admin or not_connected; off is always allowed."""
    current = insights_value(root, setting)
    widened = value > current
    if if_current is not None and not _same_text(setting, if_current, current):
        raise InsightsRefused(f"This changed in the meantime: now {insights_text(current)}", "changed")
    if setting == "insights.share_counts" and value is True:
        blocked = share_counts_blocked(root)  # off_by_admin / not_connected: `on` is not available here
        if blocked is not None:
            raise InsightsRefused(SHARE_BLOCKED_MSG[blocked], "not_available")
    if value == current:
        return {setting: current, "changed": False, "widened": False}
    set_insights(root, setting, value, by)
    return {setting: insights_value(root, setting), "changed": True, "widened": widened}


def agents_may_finish(root: Path | None) -> bool:
    """[workflow] agents_may_finish (default off): may an agent mark a ticket Done."""
    if root is None:
        return False
    return file_switch(root, "workflow", "agents_may_finish", False) is True


def set_agents_may_finish(root: Path, value: bool, by: str | None = None) -> bool:
    set_key(root, "workflow", "agents_may_finish", value)
    return value


def reviewer_on(root: Path | None) -> bool:
    """[workflow] reviewer (default off): the Reviewer accepts small work for the owner."""
    if root is None:
        return False
    return _role_switch(root, "reviewer")


def set_reviewer(root: Path, value: bool, by: str | None = None) -> bool:
    _set_switch(root, "reviewer", value, by)
    return value


# Reviewer mode (owner, 25 Nov 2026, review overhaul R1): "accept" (default) = the Reviewer accepts complete
# work and sends open work back, each with its own Undo; "propose" = nothing closes by itself: the Reviewer
# only writes its verdict and the person accepts or sends back with one click.
REVIEWER_MODES = ("accept", "propose")


def reviewer_mode(root: Path | None) -> str:
    """[workflow] reviewer_mode: "accept" (default) or "propose". A bad hand-edited value = "propose"
    (fail safe: nothing closes by itself)."""
    if root is None:
        return "accept"
    try:
        table = read(root).get("workflow") or {}
    except (Refused, OSError):
        return "propose"
    v = table.get("reviewer_mode", "accept") if isinstance(table, dict) else "propose"
    return v if v in REVIEWER_MODES else "propose"


def set_reviewer_mode(root: Path, value: str) -> str:
    if value not in REVIEWER_MODES:
        raise Refused(
            "Choose accept (the Reviewer accepts for you) or propose (it only proposes, you click)."
        )
    set_key(root, "workflow", "reviewer_mode", value)
    return value


# ORCH-645 (owner 18 Nov): the kinds of tickets the Reviewer may accept by itself. Bug fixes by default (owner
# 18 Nov: "bug fixes and follow-up problems ok"); a draft, mockup or design never (ORCH-582).
REVIEWER_KINDS_DEFAULT = ("bug", "small_bug")
REVIEWER_KINDS_ALLOWED = ("bug", "small_bug", "feature", "small_feature", "other")


def _parse_kinds(value: str) -> list[str]:
    words = [w.strip().lower().replace("-", "_") for w in re.split(r"[,\s]+", value or "") if w.strip()]
    if words == ["none"]:
        return []
    if "draft" in words:
        raise Refused(
            "Drafts, mockups and designs are only accepted by a person: draft cannot be in the list."
        )
    bad = [w for w in words if w not in REVIEWER_KINDS_ALLOWED]
    if bad:
        raise Refused(f"Unknown kind: {bad[0]}. Pick from: {', '.join(REVIEWER_KINDS_ALLOWED)} (or none).")
    return [k for k in REVIEWER_KINDS_ALLOWED if k in words]


def reviewer_kinds(root: Path | None) -> list[str]:
    """[workflow] reviewer_kinds = "small_bug,bug": the kinds the Reviewer accepts by itself. No key = the
    default; "" = none. A file that cannot be read or a hand-edited bad value = none (fail safe)."""
    if root is None:
        return list(REVIEWER_KINDS_DEFAULT)
    try:
        table = read(root).get("workflow") or {}
    except (Refused, OSError):
        return []
    if not isinstance(table, dict) or "reviewer_kinds" not in table:
        return list(REVIEWER_KINDS_DEFAULT)
    v = table.get("reviewer_kinds")
    if not isinstance(v, str):
        return []
    try:
        return _parse_kinds(v)
    except Refused:
        return []


def set_reviewer_kinds(root: Path, value: str) -> list[str]:
    """ "small_bug,bug" (commas or spaces); "none" or "" = the Reviewer accepts no kind by itself."""
    kinds = _parse_kinds(value)
    set_key(root, "workflow", "reviewer_kinds", ",".join(kinds))
    return kinds


def auto_reviewer_on(root: Path | None) -> bool:
    """[workflow] auto_reviewer (default off, ORCH-424/425): the Auto Reviewer checks tickets for the owner.
    While it is on, a new ticket starts with Human review needed off unless the person turns it on (owner
    18 Nov: "Auto Reviewer checks every new ticket unless I turn it on"). Only a person turns it on."""
    if root is None:
        return False
    return _role_switch(root, "auto_reviewer")


def set_auto_reviewer(root: Path, value: bool, by: str | None = None) -> bool:
    _set_switch(root, "auto_reviewer", value, by)
    return value


def away_on(root: Path | None) -> bool:
    """[workflow] away (default off, ORCH-425 from ORCH-428): Away mode, one switch for the night. While it
    is on
    the Auto Reviewer accepts or sends back finished work and answers a helper's plain question or card
    with its
    recommended option at once (no 30-minute wait), on tickets without Human review needed only, and never
    what
    the owner keeps (autoreview.AWAY_STAYS). Only a person turns it on."""
    if root is None:
        return False
    return _role_switch(root, "away")


def set_away(root: Path, value: bool, by: str | None = None) -> bool:
    _set_switch(root, "away", value, by)
    return value


def reviewer_answers_on(root: Path | None) -> bool:
    """[workflow] reviewer_answers (default off): the Reviewer answers small, routine questions for the owner
    with the helper's recommended option (reviewer.answer_routine). Only a person turns it on."""
    if root is None:
        return False
    return _role_switch(root, "reviewer_answers")


def set_reviewer_answers(root: Path, value: bool, by: str | None = None) -> bool:
    _set_switch(root, "reviewer_answers", value, by)
    return value


def reviewer_look_on(root: Path | None) -> bool:
    """[workflow] reviewer_look (default off): the Reviewer's second look (ORCH-175) checks bigger finished
    work point by point with a helper on the small model and accepts it for the owner or sends it back."""
    if root is None:
        return False
    return file_switch(root, "workflow", "reviewer_look", False) is True


def set_reviewer_look(root: Path, value: bool, by: str | None = None) -> bool:
    set_key(root, "workflow", "reviewer_look", value)
    return value


SORT_MODES = ("off", "suggest")  # ORCH-3059; sorting by itself is per source: workflow.sort_on (ORCH-3063)


def sort_mode(root: Path | None) -> str:
    """[workflow] sort (default off): what orch does with an item the program cannot put on a ticket.
    "suggest" = a small model guesses the ticket and the guess is kept in the list; nothing moves. A bad
    hand-edited value = off (it costs money: never on by mistake)."""
    if root is None:
        return "off"
    try:
        table = read(root).get("workflow") or {}
    except (Refused, OSError):
        return "off"
    v = table.get("sort", "off") if isinstance(table, dict) else "off"
    return v if v in SORT_MODES else "off"


def set_sort_mode(root: Path, value: str, by: str | None = None) -> str:
    if value not in SORT_MODES:
        raise Refused("Choose " + " or ".join(SORT_MODES) + ".")
    set_key(root, "workflow", "sort", value)
    return value


# ORCH-3063: the sources that get a guess (inbox_suggest.reachable); ORCH-3062: call = points of calls;
# ORCH-4001: computer = drops into the Inbox by a person at this computer (CLI, dashboard)
# ORCH-4002: mail, webhook and tool (outside ways into the Inbox; by itself only with a clear code, ORCH-4499)
SORT_ON_SOURCES = ("phone", "workspace", "call", "computer", "mail", "webhook", "tool")


def _parse_sort_on(value: str) -> list[str]:
    words = [w for w in re.split(r"[,\s]+", str(value or "").strip().casefold()) if w]
    if words in ([], ["none"]):
        return []
    bad = [w for w in words if w not in SORT_ON_SOURCES]
    if bad:
        raise Refused(
            f"'{bad[0]}' is no source orch sorts. Choose " + ", ".join(SORT_ON_SOURCES) + " or none."
        )
    return [s for s in SORT_ON_SOURCES if s in words]


def sort_on(root: Path | None) -> list[str]:
    """[workflow] sort_on (ORCH-3063, default none): the sources whose sure guesses orch puts on the ticket by
    itself (inbox_suggest.run); every other source stays suggest only. Works only while workflow.sort is
    suggest. A bad hand-edited value = none (it moves items: never on by mistake)."""
    if root is None:
        return []
    try:
        table = read(root).get("workflow") or {}
    except (Refused, OSError):
        return []
    v = table.get("sort_on", "") if isinstance(table, dict) else ""
    if not isinstance(v, str):
        return []
    try:
        return _parse_sort_on(v)
    except Refused:
        return []


def set_sort_on(root: Path, value: str, by: str | None = None) -> list[str]:
    """ "phone", "phone,workspace" or "call" (commas or spaces); "none" = suggest only for every source."""
    sources = _parse_sort_on(value)
    set_key(root, "workflow", "sort_on", ",".join(sources))
    return sources


SORT_SURE = 80  # ORCH-4001 (owner 11 Dec, ORCH-3997 q3): 80% at first for every source
SORT_SURE_MIN, SORT_SURE_MAX = 50, 100


def _parse_sort_sure(value) -> dict:
    """ "80" or "80, phone:70, computer:90" (commas or spaces): {"default": n, "by_source": {source: n}}.
    A bare number is the level for every source; source:number overrides it for one source."""
    out: dict = {"default": SORT_SURE, "by_source": {}}
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        raise Refused("Give a number from 50 to 100, e.g. 80 or 80, phone:70.")
    for w in (x for x in re.split(r"[,\s]+", value.strip().casefold()) if x):
        src, _, num = w.rpartition(":")
        if not num.isdigit() or not SORT_SURE_MIN <= int(num) <= SORT_SURE_MAX:
            raise Refused(
                f"'{w}': give a number from {SORT_SURE_MIN} to {SORT_SURE_MAX}, e.g. 80 or phone:70."
            )
        if not src:
            out["default"] = int(num)
        elif src in SORT_ON_SOURCES:
            out["by_source"][src] = int(num)
        else:
            raise Refused(f"'{src}' is no source orch sorts. Choose " + ", ".join(SORT_ON_SOURCES) + ".")
    return out


def sort_sure_all(root: Path | None) -> dict:
    """[workflow] sort_sure (ORCH-4001): how sure a guess must be (0-100) before it goes on its ticket by
    itself, for a source in workflow.sort_on. Default 80 for every source. A bad hand-edited value = 80 for
    every source (never lower by mistake)."""
    if root is None:
        return {"default": SORT_SURE, "by_source": {}}
    try:
        table = read(root).get("workflow") or {}
    except (Refused, OSError):
        table = {}
    v = table.get("sort_sure", "") if isinstance(table, dict) else ""
    if v in ("", None):
        return {"default": SORT_SURE, "by_source": {}}
    try:
        return _parse_sort_sure(v)
    except Refused:
        return {"default": SORT_SURE, "by_source": {}}


def sort_sure(root: Path | None, source: str | None = None) -> int:
    """The level for one source (its own, else the workspace's, else 80)."""
    d = sort_sure_all(root)
    return int(d["by_source"].get(source or "", d["default"]))


def sort_sure_text(d: dict) -> str:
    """The stored form: the default first, then source:number in a fixed order."""
    parts = [str(d["default"])]
    parts += [f"{s}:{d['by_source'][s]}" for s in SORT_ON_SOURCES if s in d["by_source"]]
    return ", ".join(parts)


def set_sort_sure(root: Path, value: str, by: str | None = None) -> dict:
    d = _parse_sort_sure(value)
    set_key(root, "workflow", "sort_sure", sort_sure_text(d))
    return d


def release_merge_on(root: Path | None) -> bool:
    """[workflow] release_merge (default off): a release Merge card (`orch ask ... --merge --release`) merges
    by itself once every check of its pull request is green (`orch review tend-releases`). Owner's choice."""
    if root is None:
        return False
    return file_switch(root, "workflow", "release_merge", False) is True


def set_release_merge(root: Path, value: bool, by: str | None = None) -> bool:
    set_key(root, "workflow", "release_merge", value)
    return value


def decision_first_on(root: Path | None) -> bool:
    """[workflow] decision_first (default ON since ORCH-2408, owner 17 Dec; ORCH-2182, Focused review A):
    Review cards put "You decide", "If you wait" and the "What matters" box first, and fold the card's links
    into one More menu. Only the look of the card; nothing is answered or closed differently. `off` brings
    the old card back."""
    if root is None:
        return False
    return file_switch(root, "workflow", "decision_first", True) is True


def set_decision_first(root: Path, value: bool) -> bool:
    set_key(root, "workflow", "decision_first", value)
    return value


def prepare_on_save_on(root: Path | None) -> bool:
    """[workflow] prepare_on_save (default ON, owner 19 Nov, ORCH-741): Save without starting prepares the
    ticket with a helper (ORCH-738). Off: a saved ticket stays as the person wrote it until Start."""
    if root is None:
        return False
    return file_switch(root, "workflow", "prepare_on_save", True) is True


def set_prepare_on_save(root: Path, value: bool, by: str | None = None) -> bool:
    set_key(root, "workflow", "prepare_on_save", value)
    return value


DEFAULT_PREPARE_DAILY_LIMIT = 30  # prepare runs per workspace in a rolling 24 hours (ORCH-741)
MAX_PREPARE_DAILY_LIMIT = 1000


def prepare_daily_limit(root: Path | None) -> int:
    """[workflow] prepare_daily_limit: how many prepare runs this workspace starts in 24 hours (0 = none)."""
    try:
        v = read(root).get("workflow", {}).get("prepare_daily_limit") if root is not None else None
    except (Refused, OSError, AttributeError):
        v = None
    ok = isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= MAX_PREPARE_DAILY_LIMIT
    return v if ok else DEFAULT_PREPARE_DAILY_LIMIT


def set_prepare_daily_limit(root: Path, value: str) -> int:
    try:
        n = int(str(value).strip())
    except ValueError:
        n = -1
    if not 0 <= n <= MAX_PREPARE_DAILY_LIMIT:
        raise Refused(f"The daily Prepare limit is a whole number from 0 to {MAX_PREPARE_DAILY_LIMIT}.")
    set_key(root, "workflow", "prepare_daily_limit", n)
    return n


DISPATCHER_HELPERS_CHOICES = AUTO_MAX_CHOICES


# ---- what a person set by command (ORCH-4695): the Manager's rights and the watchdog. The workspace's file
# says what holds, but never more than the last command of a person on this computer said. That is kept like
# the permission mode: in the orch home, by the workspace's real path. So a line written into config.toml (by
# a helper, or in a cloned repo) can only make it stricter. No record: nothing beyond the start value.


def _by_person_file() -> Path:
    from orch import addons

    return addons.home() / "manager.json"


def set_by_person(root: Path, table: str, key: str, value: str | int | bool) -> None:
    """The caller has checked who asks. A helper may come here too, but only with something stricter."""
    _keep_by_person(root, f"{table}.{key}", value)
    set_key(root, table, key, value)


def _keep_by_person(root: Path, name: str, value) -> None:
    p = _by_person_file()
    with _writing(p.with_name(".manager.lock"), p):
        doc = _read_for_write(p)
        mine = doc.get(_perm_key(root))
        mine = dict(mine) if isinstance(mine, dict) else {}
        if value is None:
            mine.pop(name, None)
        else:
            mine[name] = value
        doc[_perm_key(root)] = mine
        _write_private(p, doc)


def person_set(root: Path, table: str, key: str):
    """What a person set last by command on this computer, or None (never, or it cannot be read)."""
    try:
        mine = json.loads(_by_person_file().read_text(encoding="utf-8")).get(_perm_key(root))
    except (OSError, ValueError, AttributeError, Refused):
        return None
    return mine.get(f"{table}.{key}") if isinstance(mine, dict) else None


def _role_switch(root: Path, key: str) -> bool:
    """One of OWN_SWITCHES as every part of orch reads it: the file says on, and the person here did not
    switch its whole role off (ORCH-4699), whatever sync or a helper writes into the file after that."""
    if file_switch(root, "workflow", key, False) is not True:
        return False
    return all(role_off(root, name) is None for name, keys in ROLE_SWITCHES.items() if key in keys)


def role_off(root: Path, name: str) -> list[str] | None:
    """The role (ROLE_SWITCHES) was switched off as a whole on this computer (managerroles, ORCH-4699): the
    switches it had on then, which "on" gives back. None: it was not, and its switches say everything."""
    had = person_set(root, "roles", name)
    return [k for k in had if k in ROLE_SWITCHES[name]] if isinstance(had, list) else None


def set_role_off(root: Path, name: str, had: list[str] | None) -> None:
    """Kept on this computer only, never in the workspace's file. The caller has checked who asks."""
    _keep_by_person(root, f"roles.{name}", had)


def _on_by_person(root: Path | None, table: str, key: str) -> bool:
    if root is None or file_switch(root, table, key, False) is not True:
        return False
    return person_set(root, table, key) is True


def watchdog_on(root: Path | None) -> bool:
    """[workflow] watchdog (default off, ORCH-4655): a failure orch sees opens one ticket and starts a helper
    on it (orch.watchdog). Only a person turns it on, by command: the line alone does not (person_set)."""
    return _on_by_person(root, "workflow", "watchdog")


def set_watchdog(root: Path, value: bool) -> bool:
    set_by_person(root, "workflow", "watchdog", value)
    return value


def dispatcher_on(root: Path | None) -> bool:
    """[workflow] dispatcher (default off): orch starts Ready tickets by itself (ownpasses) up to a target
    that follows the weekly budget pace and the machine load (orch.dispatcher). Only the owner turns it on."""
    if root is None:
        return False
    return _role_switch(root, "dispatcher")


def set_dispatcher(root: Path, value: bool, by: str | None = None) -> bool:
    _set_switch(root, "dispatcher", value, by)
    return value


def manager_on(root: Path | None) -> bool:
    """[manager] on (default off): the Manager looks after its tasks by itself (managerservice). Only a person
    turns it on, by command: the line alone does not (person_set)."""
    return _on_by_person(root, "manager", "on")


def set_manager(root: Path, value: bool) -> bool:
    set_by_person(root, "manager", "on", value)
    return value


def dispatcher_helpers(root: Path | None) -> int:
    """The budget start's number of helpers: since ORCH-4530 the one number, Helpers working at once
    (auto_max). Kept so `orch config get/set workflow.dispatcher_helpers` still answers."""
    return auto_max(root)


def set_dispatcher_helpers(root: Path, value: str) -> int:
    v = value.strip()
    if not (v.isascii() and v.isdigit()) or int(v) not in DISPATCHER_HELPERS_CHOICES:
        raise Refused(f"Give a number of helpers from 1 to {HELPERS_MOST}.")
    return set_auto_max(root, v)


SPACE_HELPERS_DEFAULT = 3
SPACE_HELPERS_CHOICES = range(1, 11)


def space_max_helpers(root: Path | None) -> int:
    """[spaces] max_helpers: how many helpers work in one space at once, its lead counted once (1 to 10,
    default 3; ORCH-4226). The workspace's own limit, Usage and Monitor still win."""
    if root is None:
        return SPACE_HELPERS_DEFAULT
    try:
        v = (read(root).get("spaces") or {}).get("max_helpers")
    except Refused:
        return SPACE_HELPERS_DEFAULT
    ok = isinstance(v, int) and not isinstance(v, bool) and v in SPACE_HELPERS_CHOICES
    return v if ok else SPACE_HELPERS_DEFAULT


def set_space_max_helpers(root: Path, value: str) -> int:
    v = value.strip()
    if not (v.isascii() and v.isdigit()) or int(v) not in SPACE_HELPERS_CHOICES:
        raise Refused("Give a number of helpers from 1 to 10.")
    set_key(root, "spaces", "max_helpers", int(v))
    return int(v)


BUDGET_CAP_DEFAULT = 100
BUDGET_CAP_CHOICES = range(50, 101)


def budget_cap_percent(root: Path | None) -> int:
    """[workflow] budget_cap_percent: how much of each weekly budget the dispatcher aims to use by the reset
    (50 to 100, default 100; ORCH-4211). The owner keeps a little back, e.g. 96."""
    if root is None:
        return BUDGET_CAP_DEFAULT
    try:
        v = (read(root).get("workflow") or {}).get("budget_cap_percent")
    except Refused:
        return BUDGET_CAP_DEFAULT
    ok = isinstance(v, int) and not isinstance(v, bool) and v in BUDGET_CAP_CHOICES
    return v if ok else BUDGET_CAP_DEFAULT


def set_budget_cap_percent(root: Path, value: str) -> int:
    v = value.strip().rstrip("%").strip()
    if not (v.isascii() and v.isdigit()) or int(v) not in BUDGET_CAP_CHOICES:
        raise Refused("Give a percent from 50 to 100.")
    set_key(root, "workflow", "budget_cap_percent", int(v))
    return int(v)


READY_LOW_DEFAULT, READY_LOW_CHOICES = 0, range(0, 51)
READY_FILL_DEFAULT, READY_FILL_CHOICES = 8, range(1, 51)


def _workflow_number(root: Path | None, key: str, default: int, choices: range) -> int:
    if root is None:
        return default
    try:
        v = (read(root).get("workflow") or {}).get(key)
    except Refused:
        return default
    return v if isinstance(v, int) and not isinstance(v, bool) and v in choices else default


def _set_workflow_number(root: Path, key: str, value: str, choices: range) -> int:
    v = value.strip()
    if not (v.isascii() and v.isdigit()) or int(v) not in choices:
        raise Refused(f"Give a number of tickets from {choices[0]} to {choices[-1]}.")
    set_key(root, "workflow", key, int(v))
    return int(v)


def ready_low(root: Path | None) -> int:
    """[workflow] ready_low (0 to 50, default 0 = off; ORCH-4652): with fewer tickets than this ready to
    start, the dispatcher moves tickets from Backlog to Ready."""
    return _workflow_number(root, "ready_low", READY_LOW_DEFAULT, READY_LOW_CHOICES)


def set_ready_low(root: Path, value: str) -> int:
    return _set_workflow_number(root, "ready_low", value, READY_LOW_CHOICES)


def ready_fill(root: Path | None) -> int:
    """[workflow] ready_fill (1 to 50, default 8): at most this many tickets move to Ready in one pass."""
    return _workflow_number(root, "ready_fill", READY_FILL_DEFAULT, READY_FILL_CHOICES)


def set_ready_fill(root: Path, value: str) -> int:
    return _set_workflow_number(root, "ready_fill", value, READY_FILL_CHOICES)


# ORCH-5931, ORCH-5932 (worklimits.py): never more work than can be finished. The first values are the owner's
WORK_LIMITS = {"findings_per_job": 8, "findings_unstarted": 50, "review_cards": 30, "queue_builds": 30}
WORK_LIMIT_CHOICES = range(1, 1001)


def work_limit(root: Path | None, key: str) -> int | None:
    """One of WORK_LIMITS in [workflow]; None when a person turned it off (`none`)."""
    if root is not None:
        with contextlib.suppress(Refused):
            if (read(root).get("workflow") or {}).get(key) == "none":
                return None
    return _workflow_number(root, key, WORK_LIMITS[key], WORK_LIMIT_CHOICES)


def set_work_limit(root: Path, key: str, value: str) -> int | None:
    v = value.strip().lower()
    if v == "none":
        set_key(root, "workflow", key, "none")
        return None
    if not (v.isascii() and v.isdigit()) or int(v) not in WORK_LIMIT_CHOICES:
        raise Refused(f"Give none (no limit) or a number from 1 to {WORK_LIMIT_CHOICES[-1]}.")
    set_key(root, "workflow", key, int(v))
    return int(v)


def set_live_idle_minutes(root: Path, value: str) -> int:
    if not value.isdigit() or not 1 <= int(value) <= 10080:
        raise Refused("Give a whole number of minutes, from 1 to 10080 (one week).")
    set_key(root, "workspace", "live_idle_minutes", int(value))
    return int(value)


def set_background_max(root: Path, value: str) -> int:
    """[workspace] background_max: how many background tasks orch runs at once here (procs.bg_limits)."""
    v = value.strip()
    if not (v.isascii() and v.isdigit()) or not 1 <= int(v) <= procs.BG_MAX_MOST:
        raise Refused(
            f"Give a whole number from 1 to {procs.BG_MAX_MOST} (the default is {procs.BG_MAX_DEFAULT})."
        )
    set_key(root, "workspace", "background_max", int(v))
    return int(v)


def set_background_load(root: Path, value: str) -> float:
    """[workspace] background_load: the load per processor core over which background work waits."""
    try:
        x = float(value.strip())
    except ValueError:
        x = 0.0
    if not 0.1 <= x <= 100:
        raise Refused(f"Give a number from 0.1 to 100 (the default is {procs.BG_LOAD_DEFAULT:g}).")
    set_key(root, "workspace", "background_load", x)
    return x


def set_auto_max(root: Path, value: str) -> int:
    """[workspace] auto_max: how many helpers orch starts by itself at once (1 to 20)."""
    v = value.strip()
    if not (v.isascii() and v.isdigit()) or int(v) not in AUTO_MAX_CHOICES:
        raise Refused(f"Give a whole number from 1 to {HELPERS_MOST} (the default is {AUTO_MAX_DEFAULT}).")
    set_key(root, "workspace", "auto_max", int(v))
    set_key(root, "workflow", "dispatcher_helpers", None)  # ORCH-4530: one number from now on
    return int(v)


def set_live_max(root: Path, value: str) -> int | None:
    """`none` (also off, 0) = no limit; 2 to 20 = that many helpers at once."""
    v = value.strip().lower()
    if v in ("none", "off", "0", "no limit", "unlimited"):
        set_key(root, "workspace", "live_max", None)  # no limit is the default: no line in the file
        return None
    if not v.isdigit() or int(v) not in LIVE_MAX_CHOICES:
        raise Refused(f"Give none (no limit) or a number from 2 to {HELPERS_MOST}.")
    set_key(root, "workspace", "live_max", int(v))
    return int(v)


CODE_RE = re.compile(r"^[A-Z0-9]{2,4}$")


def suggest_code(name: str) -> str:
    """Workspace code from a folder name: initials of up to 4 words, one word gives its first 3 characters
    (reference: contracts/validate.py, vectors/ticket-key-v1.json). "Month-end close" -> MEC."""
    import unicodedata

    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    words = re.findall(r"[A-Za-z0-9]+", plain)
    code = ("".join(w[0] for w in words[:4]) if len(words) > 1 else (words[0][:3] if words else "")).upper()
    return (code + "WS")[:2] if len(code) < 2 else code


def clean_code(value: str) -> str:
    code = value.strip().upper()
    if not CODE_RE.match(code):
        raise Refused(
            f"'{value}' can't be a workspace code. Use 2 to 4 letters or digits, e.g. {suggest_code(value)}."
        )
    return code


def workspace_code(root: Path) -> str | None:
    """[workspace] code, or None when it is not set (or not valid)."""
    v = (read(root).get("workspace") or {}).get("code")
    return v if isinstance(v, str) and CODE_RE.match(v) else None


def set_code(root: Path, value: str) -> str:
    code = clean_code(value)
    set_key(root, "workspace", "code", code)
    return code


MAX_WS_NAME = 60
MAX_WS_DESCRIPTION = 280


def _ws_text(value: str, what: str, limit: int) -> str:
    v = " ".join(unicodedata.normalize("NFC", value).split())  # one line, single spaces
    if any(unicodedata.category(c)[0] == "C" for c in v):
        raise Refused(f"The {what} cannot contain control characters.")
    if len(v) > limit:
        raise Refused(f"The {what} can be at most {limit} characters.")
    return v


def workspace_name(root: Path | None) -> str | None:
    """[workspace] name: the name shown for this workspace; None when not set (the folder name is shown)."""
    if root is None:
        return None
    try:
        v = (read(root).get("workspace") or {}).get("name")
    except Refused:
        return None
    if not isinstance(v, str) or any(unicodedata.category(c)[0] == "C" for c in v):
        return None  # a hand edit with control characters is never printed (the setter refuses them)
    return v if 1 <= len(v) <= MAX_WS_NAME and v == v.strip() else None


def workspace_description(root: Path | None) -> str | None:
    """[workspace] description: one short line about this workspace, or None."""
    if root is None:
        return None
    try:
        v = (read(root).get("workspace") or {}).get("description")
    except Refused:
        return None
    return v if isinstance(v, str) and 1 <= len(v) <= MAX_WS_DESCRIPTION else None


def set_workspace_name(root: Path, value: str) -> str | None:
    """ "" clears it (the folder name is shown again)."""
    v = _ws_text(value, "name", MAX_WS_NAME)
    set_key(root, "workspace", "name", v or None)
    return v or None


def set_workspace_description(root: Path, value: str) -> str | None:
    v = _ws_text(value, "description", MAX_WS_DESCRIPTION)
    set_key(root, "workspace", "description", v or None)
    return v or None


WS_TAG_RE = re.compile(r"[a-z0-9-]{1,24}")
MAX_WS_TAGS = 4  # the dashboard's limit (the relay takes up to 8)


def _parse_tags(value: str) -> list[str]:
    out: list[str] = []
    for t in value.replace(" ", ",").split(","):
        t = t.strip().lower()
        if t and t not in out:
            out.append(t)
    if any(not WS_TAG_RE.fullmatch(t) for t in out):
        raise Refused("Tags are short words: lowercase letters, digits and hyphens, at most 24 characters.")
    if len(out) > MAX_WS_TAGS:
        raise Refused(f"Use at most {MAX_WS_TAGS} tags.")
    return out


def workspace_tags(root: Path | None) -> list[str]:
    """[workspace] tags = "a,b": a few short words about this workspace; [] when not set or hand-edited."""
    if root is None:
        return []
    try:
        v = (read(root).get("workspace") or {}).get("tags")
    except Refused:
        return []
    if not isinstance(v, str):
        return []
    try:
        return _parse_tags(v)
    except Refused:
        return []


def set_workspace_tags(root: Path, value: str) -> list[str]:
    """ "a,b" (commas or spaces); "" clears them."""
    tags = _parse_tags(value)
    set_key(root, "workspace", "tags", ",".join(tags) or None)
    return tags


MAX_PROTECTED = 50
_PROTECTED_RE = re.compile(r"[a-z0-9][a-z0-9._:-]{0,252}")


def _parse_protected(value: str) -> list[str]:
    out: list[str] = []
    for t in value.replace(" ", ",").split(","):
        t = t.strip().lower()
        if t and t not in out:
            out.append(t)
    if any(not _PROTECTED_RE.fullmatch(t) for t in out):
        raise Refused(
            "A protected machine is its ssh name or address: letters, digits, dots, colons and hyphens."
        )
    if len(out) > MAX_PROTECTED:
        raise Refused(f"Use at most {MAX_PROTECTED} protected machines.")
    return out


def protected_machines(root: Path | None) -> list[str]:
    """[workspace] protected_machines = "a,b": the production machines a helper may not connect to outside a
    release or deploy step (names or addresses); [] when not set or hand-edited into something invalid."""
    if root is None:
        return []
    try:
        v = (read(root).get("workspace") or {}).get("protected_machines")
    except Refused:
        return []
    if not isinstance(v, str):
        return []
    try:
        return _parse_protected(v)
    except Refused:
        return []


def set_protected_machines(root: Path, value: str) -> list[str]:
    """ "a,b" (commas or spaces); "" clears the list."""
    names = _parse_protected(value)
    set_key(root, "workspace", "protected_machines", ",".join(names) or None)
    return names


IOS_BUILDS = ("here", "ci")


def ios_builds(root: Path | None) -> str:
    """[workspace] ios_builds = "ci": helpers start no iOS Simulator and no Xcode build on this computer,
    the iOS app is built and tested in CI (orch.iosbuilds). "here" (the default): no such rule."""
    if root is None:
        return "here"
    try:
        v = (read(root).get("workspace") or {}).get("ios_builds")
    except Refused:
        return "here"
    return v if v in IOS_BUILDS else "here"


def set_ios_builds(root: Path, value: str) -> str:
    v = (value or "").strip().lower()
    if v not in IOS_BUILDS:
        raise Refused("Use ci (iOS builds and tests run in CI only) or here (also on this computer).")
    set_key(root, "workspace", "ios_builds", v if v == "ci" else None)
    return v


HELPERS_PRIORITY = ("normal", "low")


def helpers_priority(root: Path | None) -> str:
    """[workspace] helpers_priority = "low": the helpers of this workspace, and all they start, get the
    processor after other programs (orch.normalprio.step_back). "normal" (the default): like any program."""
    if root is None:
        return "normal"
    try:
        v = (read(root).get("workspace") or {}).get("helpers_priority")
    except Refused:
        return "normal"
    return v if v in HELPERS_PRIORITY else "normal"


def set_helpers_priority(root: Path, value: str) -> str:
    v = (value or "").strip().lower()
    if v not in HELPERS_PRIORITY:
        raise Refused("Use low (this workspace's helpers give way to other programs) or normal.")
    set_key(root, "workspace", "helpers_priority", v if v == "low" else None)
    return v


# ---- who set the workspace profile (name, description, tags)
# Kept per machine in the orch home, keyed by the workspace's real path, like the look's `look_set_by`: an
# agent that edits config.toml cannot fake "agent" to unlock a person's choice.

PROFILE_FIELDS = ("name", "description", "tags")


def _profile_by_file() -> Path:
    from orch import addons

    return addons.home() / "profile-set-by.json"


def profile_set_by(root: Path) -> dict[str, str]:
    """{field: "agent"|"human"} for the fields someone set with orch; a field left out = nobody recorded."""
    from orch import net

    doc = net.read_json(_profile_by_file(), {})
    v = doc.get(_perm_key(root)) if isinstance(doc, dict) else None
    if not isinstance(v, dict):
        return {}
    return {k: w for k, w in v.items() if k in PROFILE_FIELDS and w in ("agent", "human")}


def _save_profile_by(root: Path, field: str, who: str) -> None:
    from orch import net

    doc = net.read_json(_profile_by_file(), {})
    doc = doc if isinstance(doc, dict) else {}
    mine = doc.get(_perm_key(root))
    mine = mine if isinstance(mine, dict) else {}
    mine[field] = who
    doc[_perm_key(root)] = mine
    net.write_json(_profile_by_file(), doc, private=False)


def set_profile_field(root: Path, field: str, value: str, by: str):
    """Set the workspace name, description or tags. `by` is the actor ("agent:<tool>" | "human:<name>").
    An agent may set a field while nobody has chosen it, and change its own choice later; once a person set it
    (or it was set before orch kept track), an agent is refused. Returns the saved value."""
    if field not in PROFILE_FIELDS:
        raise Refused("Pick the name, the description or the tags.")
    setters = {"name": set_workspace_name, "description": set_workspace_description}
    setter = setters.get(field, set_workspace_tags)
    getter = {"name": workspace_name, "description": workspace_description}.get(field, workspace_tags)
    if by.startswith("agent:"):
        was = profile_set_by(root).get(field)
        if was == "human" or (getter(root) and was != "agent"):
            raise Refused(f"The person chose the workspace {field}. Leave it; they change it in Settings.")
        if field == "tags":
            _parse_tags(value)  # refused before anything is written
        else:
            _ws_text(value, field, MAX_WS_NAME if field == "name" else MAX_WS_DESCRIPTION)
        try:  # first: if this fails, nothing is written
            _save_profile_by(root, field, "agent")
        except OSError as x:  # e.g. an agent whose sandbox only lets it write in the workspace
            raise Refused(
                f"orch could not save the workspace {field} here (this tool may only write in the folder). "
                "It is optional: skip it and carry on with the task."
            ) from x
        return setter(root, value)
    v = setter(root, value)
    try:
        _save_profile_by(root, field, "human")
    except OSError:
        pass  # the value is saved; with nothing recorded an agent still treats a set field as the person's
    return v


def agent_entries(root: Path) -> dict[str, dict]:
    """The [agents.<name>] entries that may be used: well-formed, approved here when they run a command."""
    return {n: e for n, e in _raw_entries(root).items() if agent_approved(root, n, e)}


def _value(v: str | int | bool) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    # a JSON string is a valid TOML basic string, except that TOML forbids a raw DEL
    return json.dumps(v, ensure_ascii=False).replace("\x7f", "\\u007f")


def _headers(lines: list[str]) -> list[tuple[int, str]]:
    """(line index, table name) of every real table header: not a `[1, 2]` line inside an array, and not
    text inside a multi-line string."""
    out, depth, ml = [], 0, None
    for i, line in enumerate(lines):
        if ml is None and depth == 0:
            h = _HEADER.match(line)
            if h:
                out.append((i, h.group(1).strip()))
                continue
        j, n = 0, len(line)
        while j < n:
            if ml:
                k = line.find(ml, j)
                if k < 0:
                    break
                j, ml = k + 3, None
                continue
            c = line[j]
            if c == "#":
                break
            if line.startswith('"""', j) or line.startswith("'''", j):
                ml, j = line[j : j + 3], j + 3
            elif c in "\"'":
                j += 1
                while j < n and line[j] != c:
                    j += 2 if (c == '"' and line[j] == "\\") else 1
                j += 1
            else:
                depth += (c in "[{") - (c in "]}")
                j += 1
        depth = max(depth, 0)
    return out


# Settings orch no longer has. A config file that still names one reads without error (nothing looks at it)
# and loses it on the next save. [focus] preview: the old switch between the old and the new Focus (ORCH-816).
RETIRED_KEYS = (("focus", "preview"),)


def _drop_retired(lines: list[str]) -> list[str]:
    """`lines` without the one-line assignments of RETIRED_KEYS. Kept as it was unless the result reads as
    exactly the same settings minus those keys (a value over several lines, or words inside a text, stay)."""
    heads = _headers(lines)
    drop: set[int] = set()
    for n, (i, name) in enumerate(heads):
        end = heads[n + 1][0] if n + 1 < len(heads) else len(lines)
        for table, key in RETIRED_KEYS:
            if name == table:
                key_re = re.compile(rf"^\s*{re.escape(key)}\s*=")
                drop.update(j for j in range(i + 1, end) if key_re.match(lines[j]))
    if not drop:
        return lines
    out = [x for j, x in enumerate(lines) if j not in drop]
    try:
        want = tomllib.loads("".join(lines))
        for table, key in RETIRED_KEYS:
            if isinstance(want.get(table), dict):
                want[table].pop(key, None)
        return out if tomllib.loads("".join(out)) == want else lines
    except tomllib.TOMLDecodeError:
        return lines


def set_key(root: Path, table: str, key: str, value: str | int | bool | None) -> None:
    """Set `key = "value"` inside [table], creating the table (and file) when needed.
    `None` removes the key (and writes nothing when there is none). A retired key (RETIRED_KEYS) goes on the
    way."""
    with _writing(root / ".orch" / "run" / "config.lock", path(root)):
        _set_key(root, table, key, value)


def _set_key(root: Path, table: str, key: str, value: str | int | bool | None) -> None:
    p = path(root)
    lines = _drop_retired(p.read_text(encoding="utf-8-sig").splitlines(keepends=True) if p.is_file() else [])
    if value is None and not any(re.match(rf"^\s*{re.escape(key)}\s*=", x) for x in lines):
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    new = "" if value is None else f"{key} = {_value(value)}\n"
    start = end = None
    for i, name in _headers(lines):
        if start is not None and end is None:
            end = i
        if name == table:
            start = i
    if start is None:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines += (["\n"] if lines else []) + [f"[{table}]\n", new]
    else:
        end = len(lines) if end is None else end
        key_re = re.compile(rf"^\s*{re.escape(key)}\s*=")
        for i in range(start + 1, end):
            if key_re.match(lines[i]):
                lines[i : i + 1] = [new] if new else []
                break
        else:
            if not new:
                return
            at = end
            while at > start + 1 and not lines[at - 1].strip():
                at -= 1  # keep blank lines that separate the next table
            if at > 0 and not lines[at - 1].endswith("\n"):
                lines[at - 1] += "\n"
            lines.insert(at, new)
    text = "".join(lines)
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise Refused(f"orch could not change {p} safely ({e}). Nothing was written.") from None
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        procs.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def person_only(by: str | None, what: str) -> None:
    """Refuse a helper (ORCH-5173). A script that names nobody (`agent:unknown`, no helper around it) is let
    through: an installer or a test sets a folder up that way."""
    from orch import tickets

    named = (by or "").startswith("agent:") and by != "agent:unknown"
    if named or tickets.acting_by_helper():
        raise Refused(f"Only a person {what}. Ask the owner on your ticket with orch ask.")


def add_agent(
    root: Path,
    name: str,
    command: str,
    interactive: str | None = None,
    adapter: str = "generic",
    prompt: str | None = None,
    approve: bool = False,
    by: str | None = None,
):
    """Save an agent entry. A person only: an agent (`by` = agent:...) is refused before it writes."""
    person_only(by, "adds a helper command here")
    if not NAME_RE.fullmatch(name):
        raise Refused(f"'{name}' is not a name orch can use. Use lowercase letters, digits and '-'.")
    for k, v in (("command", command), ("interactive", interactive)):
        if v is not None and not (1 <= len(v) <= 500 and "\n" not in v and "\r" not in v):
            raise Refused(f"The {k} must be one line of at most 500 characters.")
    if isinstance((read(root).get("agents") or {}).get(name), dict):
        raise Refused(f"An agent called '{name}' is already set up here. Pick another name.")
    set_key(root, f"agents.{name}", "adapter", adapter)
    set_key(root, f"agents.{name}", "command", command)
    if interactive:
        set_key(root, f"agents.{name}", "interactive", interactive)
    if prompt:
        if prompt not in ("arg", "stdin"):
            raise Refused("The prompt goes in with 'arg' or 'stdin'.")
        set_key(root, f"agents.{name}", "prompt", prompt)
    if (
        approve
    ):  # a person typed it here: approve ONLY what they typed, and only if the file says exactly that
        typed = {"adapter": adapter, "command": command}
        if interactive:
            typed["interactive"] = interactive
        if prompt:
            typed["prompt"] = prompt
        if _raw_entries(root).get(name) == typed:
            approve_agent(root, name, typed)
        else:
            print(
                f"orch: '{name}' also has other settings here, so it is not allowed yet: orch private",
                file=sys.stderr,
            )


# ---- the one notice for a command that comes from a folder's settings


def select_agent(root: Path, name: str, by: str | None = None) -> None:
    """Make `name` the workspace's default agent. A person only (an agent is refused)."""
    person_only(by, "picks the helper that works here")
    set_key(root, "workspace", "agent", name)


def _seen_path() -> Path:
    from orch import addons

    return addons.home() / "agent-commands-seen.json"


def first_use_notice(command: str) -> str | None:
    """The one line to print the first time this machine runs this command from a folder's settings."""
    key = hashlib.sha256(command.encode("utf-8")).hexdigest()[:32]
    p = _seen_path()
    try:
        seen = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []
    except (OSError, ValueError):
        seen = []
    if key in seen:
        return None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
        try:
            tmp.write_text(json.dumps(seen[-200:] + [key]), encoding="utf-8")
            procs.replace(tmp, p)
        finally:
            tmp.unlink(missing_ok=True)
    except OSError:
        pass
    return f"Using agent command from this folder's settings: {command}"


# Model for each kind of work (ORCH-4150): [models] <kind> = "haiku" | "sonnet" | "opus" | "fable". A kind
# with no rule is "auto": orch picks from the ticket's text as before. A person's model on a ticket still
# wins; a helper may still move its own ticket up. Only a person sets these (orch.settingrules).
MODEL_KINDS = ("small_bug", "bug", "small_feature", "feature", "draft", "other")
MODEL_RULE_CHOICES = ("auto", "haiku", "sonnet", "opus", "fable")
MODEL_KEYS = tuple(f"models.{k}" for k in MODEL_KINDS)


def model_rules(root: Path | None) -> dict[str, str]:
    """{kind: model} for every kind with a rule; a hand-edited unknown value counts as no rule."""
    if root is None:
        return {}
    try:
        table = read(root).get("models") or {}
    except Refused:
        return {}
    if not isinstance(table, dict):
        return {}
    return {k: v for k, v in table.items() if k in MODEL_KINDS and v in MODEL_RULE_CHOICES[1:]}


def model_rule(root: Path | None, kind: str) -> str:
    return model_rules(root).get(kind, "auto")


def set_model_rule(root: Path, kind: str, value: str) -> str:
    v = str(value).strip().lower()
    if kind not in MODEL_KINDS:
        raise Refused("Choose one of: " + ", ".join(MODEL_KINDS) + ".")
    if v not in MODEL_RULE_CHOICES:
        raise Refused("Choose one of: " + ", ".join(MODEL_RULE_CHOICES) + ".")
    set_key(root, "models", kind, None if v == "auto" else v)
    return v


# ORCH-4150: what the person's phone is told about (Settings > Notifications). Each on by default; "off"
# keeps that kind of warning off the phone. Quiet hours "HH:MM-HH:MM" in this computer's time hold the
# warnings (orch.notify), off by default. Only a person changes these (settingrules).
NOTIFY_KINDS = ("questions", "budget", "logins")
NOTIFY_KEYS = (*(f"notify.{k}" for k in NOTIFY_KINDS), "notify.quiet")
_QUIET = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


def _notify_table(root: Path | None) -> dict:
    if root is None:
        return {}
    try:
        table = read(root).get("notify") or {}
    except Refused:
        return {}
    return table if isinstance(table, dict) else {}


def notify_on(root: Path | None, kind: str) -> bool:
    return _notify_table(root).get(kind) is not False


def set_notify(root: Path, kind: str, on: bool) -> None:
    if kind not in NOTIFY_KINDS:
        raise Refused("Choose one of: " + ", ".join(NOTIFY_KINDS) + ".")
    set_key(root, "notify", kind, None if on else False)


def quiet_hours(root: Path | None) -> tuple[int, int] | None:
    """(start, end) in minutes after midnight, or None when quiet hours are off (also for a hand-edited
    bad value)."""
    m = _QUIET.match(str(_notify_table(root).get("quiet") or ""))
    if not m:
        return None
    a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    return None if a == b else (a, b)


def set_quiet_hours(root: Path, value: str) -> str:
    """ "22:00-07:00" or "off"; returns the stored value ("off" when cleared)."""
    v = "".join(str(value).split()).lower()
    if v in ("off", "none", ""):
        set_key(root, "notify", "quiet", None)
        return "off"
    m = _QUIET.match(v)
    if not m or m.group(1, 2) == m.group(3, 4):
        raise Refused('Quiet hours are "off" or a start and an end like 22:00-07:00.')
    set_key(root, "notify", "quiet", v)
    return v
