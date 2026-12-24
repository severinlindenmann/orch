"""Does everything a helper needs here still work? One generic check, a small recipe per thing.

A recipe says which command to run and how to read its answer:
  - a helper tool (built-in adapter with a `login` part, agents/login.json): the tool's own status
    command, which prints one JSON object. orch keeps exactly two facts from it: works or not, and the
    end time (re-written as a UTC time); without `logged_in` the exit code alone answers. The
    helpers it stops are the live runs on that tool. Only the helper this workspace uses is shown (the
    chosen one, and any other while a run here works with it): a helper that is merely installed on the
    computer never warns (ORCH-833).
  - a known tool (known_checks.json: GitHub, Databricks, ...): a template only. It runs for a workspace once
    the workspace added it as a check file (`orch checks add <name>`, checkfiles.py); a tool that is merely
    set up on this computer is never checked by itself (ORCH-833 ended the ORCH-529 fallback).
  - an outside connection set in this workspace (inventory.connections): asked through the chosen helper's
    own list command (adapter `connection_check`); only each connection's state word is read. The command
    runs in an empty folder of orch's own in the guarded orch home (home.check_dir), which orch marks as
    trusted for the tool (`connection_check.trust`): a tool that starts no local connection in a folder it
    does not trust would say "not checked" for every one of them (ORCH-3154).
  - a workspace recipe, written by a person on this computer into the guarded orch home (key folder record
    `checks`, keystore.RECORDS): never in the project folder, so a cloned project cannot bring commands that
    run by themselves:
    {"checks": {name: {"label", "command", "works"?, "ends"?, "kind"?, "key"?, "how"?, "sign_in"?}}}
    (`orch logins add`).
    Without "works" the exit code alone answers: 0 = works, anything else = needs renewing; "works" and
    "ends" may be a short path ('profiles.*.valid': every item must be true).
    "kind" says what it is for the person:
    login (the default), connection or key; a helper tool is always a login. "key" names the key (keystore)
    this check tests: when it fails, the person replaces that key from the warning (renew.replace_key).
    "how" is the one plain step the person takes to renew when orch cannot start it (shown on the warning).
    "sign_in" is the exact terminal command that signs in again ('az login'): the warning shows it with a
    Copy button (ORCH-218). orch never runs it; it is text for the person.

States: works | soon (runs out within WARN_DAYS) | renew (stopped working, a person renews it) |
unreachable (the command could not run or gave no readable answer) | unchecked (a connection the helper
tool did not test or did not name: nobody knows, so it is never a warning). A login row also keeps `worked`:
whether its check ever passed here (ORCH-3402). A login that never worked is "Not signed in yet", never
"stopped working" (worked_once). Nothing else the command prints is
kept, shown or logged, so no key and no account detail can leave through here (R5.2). The last result
is kept in the guarded orch home (key folder, health.json) for the dashboard and the phone, never in .orch/run
where a helper could write it; it holds the same few facts.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import adapters, net, runs, runs_live, tickets
from orch.errors import Refused

WARN_DAYS = 3  # the warning starts this many days before the end
TIMEOUT = 10  # seconds for one status command
STATES = ("works", "soon", "renew", "unreachable", "unchecked")
_MAX = 65536  # status answers are small; a longer one is not read
_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
_BINARY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_ARG = re.compile(r"-{0,2}[A-Za-z0-9][A-Za-z0-9._:=/@-]{0,63}")
# a recipe names a tool's own status command, never a shell or a script runner
_NOT_A_TOOL = frozenset(
    "sh bash zsh fish dash ksh csh tcsh ash busybox pwsh powershell cmd env sudo doas su xargs nohup nice "
    "timeout script time watch exec eval command builtin start open python py pypy node deno bun perl ruby "
    "php lua tclsh osascript wscript cscript awk gawk sed find make cmake git npm npx pnpm yarn uv uvx pip "
    "pipx cargo go java dotnet docker podman ssh scp curl wget rm mv cp".split()
)
# a field of the JSON answer: a name, or a short dotted path; '*' walks every item of a list (all must work)
_FIELD = re.compile(r"[A-Za-z_]{1,32}(\.(\*|[A-Za-z_]{1,32})){0,3}")
_HOW = re.compile(r"[^\x00-\x1f\x7f<>]{1,160}")  # what the person does when orch cannot renew it
# the terminal command that signs in again (shown and copied, never run): one line, plain characters
_SIGN_IN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:=/@,'\"+-]{0,119}")
_LABEL = re.compile(r"[^\x00-\x1f\x7f]{1,40}")
KINDS = ("login", "connection", "key", "tool")
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")  # keystore.NAME_RE


def _end(value) -> str | None:
    """The end time as 'YYYY-MM-DDTHH:MM:SSZ', or None. Only a real time passes: the tool's text is parsed
    and written anew, never copied."""
    try:
        if isinstance(value, bool):
            return None
        if isinstance(value, int | float):
            t = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
        elif isinstance(value, str) and len(value) <= 40:
            t = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=UTC)
        else:
            return None
        return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError, OSError):
        return None


# ------------------------------------------------------------------------------------------------ recipes


def _runner(binary: str) -> bool:
    """A shell, script runner or general tool, also with a version or .exe on its name (python3.12, bash5)."""
    base = binary.lower().removesuffix(".exe").rstrip("0123456789.-_")
    return base in _NOT_A_TOOL or binary.lower().removesuffix(".exe") in _NOT_A_TOOL


def command_ok(cmd) -> bool:
    """A tool's own status command with plain arguments: never a shell, a script runner or a general tool."""
    if not (isinstance(cmd, list) and 1 <= len(cmd) <= 9 and all(isinstance(a, str) for a in cmd)):
        return False
    return bool(_BINARY.fullmatch(cmd[0]) and all(_ARG.fullmatch(a) for a in cmd[1:])) and not _runner(cmd[0])


def _recipe(name, doc, *, script: bool = False) -> dict | None:
    """A checked workspace recipe, or None when it is not one (a bad entry is left out, never run). With
    script=True the check is a script next to its check file (checkfiles.py), which brings no command."""
    if not (isinstance(name, str) and _NAME.fullmatch(name) and isinstance(doc, dict)):
        return None
    cmd, label = doc.get("command"), doc.get("label", name)
    if not script and not command_ok(cmd):
        return None
    if not (isinstance(label, str) and _LABEL.fullmatch(label)):
        return None
    works, ends, key = doc.get("works"), doc.get("ends"), doc.get("key")
    if key is not None and not (isinstance(key, str) and _KEY.fullmatch(key)):
        return None
    for f in (works, ends):
        if f is not None and not (isinstance(f, str) and _FIELD.fullmatch(f)):
            return None
    if ends and not works:
        return None
    kind, how = doc.get("kind", "login"), doc.get("how")
    if kind not in KINDS:
        return None
    if how is not None and not (isinstance(how, str) and _HOW.fullmatch(how)):
        return None
    sign_in = doc.get("sign_in")
    if sign_in is not None and not sign_in_ok(sign_in):
        return None
    return {
        "name": name,
        "label": label.strip(),
        "command": None if script else cmd,
        "works": works,
        "ends": ends,
        "kind": kind,
        "helper": None,
        "key": key,
        "how": how.strip() if how else None,
        "sign_in": sign_in.strip() if sign_in else None,
    }


def how_words(r: dict) -> str:
    """What the person does to renew, in words: the check's own step, else the sign-in command to run."""
    if r.get("how"):
        return r["how"]
    return f"Open a terminal and run: {r['sign_in']}" if r.get("sign_in") else ""


def sign_in_ok(value) -> bool:
    """A terminal command a person may be shown and copy: one short line of plain characters."""
    return (
        isinstance(value, str)
        and bool(_SIGN_IN.fullmatch(value.strip()))
        and value.strip() == " ".join(value.split())
    )


def workspace_recipes(root: Path) -> list[dict]:
    """The person's own recipes, from the guarded orch home only (never a file of the project)."""
    from orch import keystore

    try:
        doc = keystore.record_read(Path(root), "checks") or {}
    except Exception:  # noqa: BLE001  a damaged or unsafe record runs nothing
        return []
    items = doc.get("checks") if isinstance(doc, dict) else None
    if not isinstance(items, dict):
        return []
    return [r for r in (_recipe(n, d) for n, d in items.items()) if r]


BAD_CHECK = (
    "That check cannot be kept: give a short name (small letters, digits, dash), a label of at most 40 "
    "characters and the tool's own status command with plain arguments (no shell, script or general tool)."
)


def add_recipe(root: Path, name: str, doc: dict, by: str | None = None) -> dict:
    """Keep one workspace recipe (the person's own check, `orch logins add`) in the guarded orch home and
    return it. Refused when it is not a recipe or names a built-in check."""
    from orch import keystore, renew
    from orch.errors import Refused

    renew.not_helper(by)  # the command runs later by itself: a helper must not save one
    doc = {k: v for k, v in doc.items() if v not in (None, "")}
    r = _recipe(name, doc)
    if not r:
        raise Refused(BAD_CHECK)
    from orch import checkfiles

    known = set() if checkfiles.present(root) else _known_names()
    if name in {x["name"] for x in helper_recipes()} or name in known:
        raise Refused(f"orch already checks {name} by itself; pick another name.")
    have = keystore.record_read(Path(root), "checks") or {}
    items = have.get("checks") if isinstance(have.get("checks"), dict) else {}
    items[name] = doc
    keystore.record_write(Path(root), "checks", {**have, "checks": items})
    return r


def remove_recipe(root: Path, name: str, by: str | None = None) -> bool:
    """Forget one workspace recipe; False when there was none by that name."""
    from orch import keystore, renew

    renew.not_helper(by)

    have = keystore.record_read(Path(root), "checks") or {}
    items = have.get("checks") if isinstance(have.get("checks"), dict) else {}
    if name not in items:
        return False
    del items[name]
    keystore.record_write(Path(root), "checks", {**have, "checks": items})
    return True


def _known_names() -> set[str]:
    try:
        doc = json.loads(Path(__file__).with_name("known_checks.json").read_text(encoding="utf-8"))
        return set(doc.get("checks") or {})
    except (OSError, ValueError):
        return set()


def helper_recipes() -> list[dict]:
    """One recipe per built-in helper tool that can tell about its login (adapter `login` part)."""
    out = []
    for name in adapters.builtin_names():
        a = adapters.load(name)
        spec, binary = a.get("login"), (a.get("detect") or {}).get("binary")
        if spec and binary:
            out.append(
                {
                    "name": name,
                    "label": a["label"],
                    "command": [binary, *spec["status"]],
                    "works": spec.get("logged_in"),  # absent: the exit code answers (0 = works)
                    "ends": spec.get("ends"),
                    "kind": "login",
                    "helper": name,
                    "renew": bool(spec.get("renew") and spec.get("links")),
                    "how": spec.get("how"),
                    "sign_in": spec.get("sign_in") if sign_in_ok(spec.get("sign_in")) else None,
                }
            )
    return out


def _home() -> Path:
    return Path(os.environ.get("HOME") or os.environ.get("USERPROFILE") or Path.home())


def _set_here(doc: dict) -> bool:
    """A known tool counts as set on this computer when one of its environment names is set or one of its
    settings files exists ({home}; {config} = XDG_CONFIG_HOME or ~/.config; {appdata} = %APPDATA%)."""
    home = _home()
    places = {
        "home": str(home),
        "config": os.environ.get("XDG_CONFIG_HOME") or str(home / ".config"),
        "appdata": os.environ.get("APPDATA") or "",
    }
    if any(os.environ.get(env) for env in doc.get("env_if") or ()):
        return True
    for f in doc.get("set_if") or ():
        where = Path(f.format(**places))
        if (
            where.is_absolute() and where.is_file()
        ):  # an unset place ({appdata} off Windows) is never relative
            return True
    return False


def known_recipes() -> list[dict]:
    """The known tools (known_checks.json: GitHub, Databricks, ...) installed and set up on this computer.
    Never run by themselves: they are what setup offers the person to add as check files (ORCH-833)."""
    try:
        doc = json.loads(Path(__file__).with_name("known_checks.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for name, d in (doc.get("checks") or {}).items():
        r = _recipe(name, d)
        if r and shutil.which(r["command"][0]) and _set_here(d):
            out.append(r)
    return out


def recipes(root: Path) -> list[dict]:
    """Helper tools first, then the workspace's own (orch logins add), then its approved check files; a
    later name never replaces an earlier one. The known tools run only as check files the workspace added
    (ORCH-833): a tool set up somewhere on this computer does not mean this workspace uses it."""
    from orch import checkfiles

    out, taken = [], set()
    for r in helper_recipes() + workspace_recipes(root) + checkfiles.recipes(root):
        if r["name"] not in taken:
            taken.add(r["name"])
            out.append(r)
    return out


# ------------------------------------------------------------------------------------------------ one check


def ask(
    binary: str,
    recipe: dict,
    *,
    argv: list[str] | None = None,
    env: dict | None = None,
    pass_fds: tuple = (),
) -> tuple[bool | None, str | None]:
    """(works, end time) from the recipe's command (or the given argv: a check file's script); (None, None)
    when it gave no readable answer or ran past its time limit."""
    json_answer = bool(recipe.get("works"))
    # an exit-code recipe never reads what the command prints; a JSON one keeps only stdout, parsed below
    out = subprocess.PIPE if json_answer else subprocess.DEVNULL
    extra = {"env": env} if env is not None else {}
    if pass_fds:
        extra["pass_fds"] = pass_fds
    try:
        r = subprocess.run(
            argv or [binary, *recipe["command"][1:]],
            stdout=out,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            timeout=recipe.get("timeout") or TIMEOUT,
            stdin=subprocess.DEVNULL,
            **extra,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None
    if not json_answer:
        return r.returncode == 0, None
    try:
        doc = json.loads((r.stdout or "")[:_MAX])
    except ValueError:
        return None, None
    if not isinstance(doc, dict):
        return None, None
    found = _values(doc, recipe["works"])
    works = None
    if found and all(isinstance(v, bool) for v in found):
        works = all(found)
    ends = [e for e in (_end(v) for v in _values(doc, recipe.get("ends") or "")) if e]
    return works, (min(ends) if ends else None)


def _values(doc, path: str) -> list:
    """Every value at a field path ('a', 'a.b', 'items.*.valid'); [] when the path leads nowhere."""
    if not path:
        return []
    found = [doc]
    for part in path.split("."):
        nxt = []
        for v in found:
            if part == "*" and isinstance(v, list):
                nxt.extend(v)
            elif part != "*" and isinstance(v, dict) and part in v:
                nxt.append(v[part])
        found = nxt
    return found[:64]


def state(works: bool | None, ends_at: str | None, now: datetime | None = None) -> str:
    """works | soon | renew | unreachable."""
    now = now or datetime.now(UTC)
    if works is False:
        return "renew"
    if ends_at:
        end = datetime.strptime(ends_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        if end <= now:
            return "renew"
        if end - now <= timedelta(days=WARN_DAYS):
            return "soon"
    return "unreachable" if works is None else "works"


def stops(root: Path, adapter: str | None, chosen: bool = False) -> list[dict]:
    """Tickets a helper works on right now with this tool: [{id, key, title}]. Only a helper tool's own runs
    are known to need it; a workspace recipe names none. For the chosen helper also every ticket whose start
    failed (Waiting, "could not start"; its run record is gone): ORCH-1687, the banner said "stops 1 ticket"
    beside three such cards."""
    if not adapter:
        return []
    out = []
    for rec in runs_live.records(root):
        tid = rec.get("ticket")
        try:
            if runs.state(rec) != "alive" or tickets.is_general(root, tid):
                continue
            if adapters.load(str(rec.get("agent") or ""), root)["adapter"] != adapter:
                continue
            t = tickets.load(root, tid)
        except Exception:  # noqa: BLE001  a broken record or ticket never hides the warning
            continue
        out.append({"id": tid, "key": t.get("key") or tid, "title": t.get("title") or ""})
    if chosen:
        seen = {x["id"] for x in out}
        for t in tickets.list_all(root):
            tid = t.get("id")
            if (
                tid in seen
                or t.get("status") != "waiting"
                or (t.get("waiting_on") or {}).get("start") is not True
            ):
                continue
            if t.get("general") is True or tickets.hidden_kind(t):
                continue
            out.append({"id": tid, "key": t.get("key") or tid, "title": t.get("title") or ""})
    return out


# ------------------------------------------------------------------------------------------------ all of them


def _stamp(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(at) -> datetime | None:
    try:
        return datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def _fresh(row: dict | None, r: dict, now: datetime) -> bool:
    """The last row of this check is still within its interval (the check's own, else CHECK_EVERY)."""
    at = _parse((row or {}).get("checked_at"))
    if not at or row.get("v") != r.get("v"):
        return False
    return now < at + timedelta(seconds=r.get("interval") or CHECK_EVERY)


def run_one(root: Path, r: dict) -> tuple[bool | None, str | None, bool]:
    """(works, end time, could run) for one recipe. A tool or a needed tool that is missing gives (None,
    None, False): unreachable, never "renew"."""
    from orch import checkfiles

    if r.get("script"):
        with checkfiles.prepared(root, r) as (argv, env, fds):
            if not argv:
                return None, None, False
            works, ends = ask(argv[0], r, argv=argv, env=env, pass_fds=fds)
        return works, ends, True
    if any(not shutil.which(b) for b in r.get("requires") or ()):
        return None, None, False
    binary = shutil.which(r["command"][0])
    if not binary:
        return None, None, False
    works, ends = ask(binary, r)
    return works, ends, True


def overview(
    root: Path, now: datetime | None = None, *, due_only: bool = False, only: str | None = None
) -> list[dict]:
    """One row per thing set here: {name, label, kind, state, ends_at, helper, chosen, stops, renew, key,
    checked_at}. A helper tool that is not installed, or that this workspace does not use (_used_here), is
    left out; a workspace recipe
    whose command is missing is unreachable. due_only: a check whose last row is still within its interval
    keeps that row (the background run, ORCH-529); only: run just this check and keep the other rows.
    A check file the person has not approved (yet, or again) gets a row that says how to approve it, and runs
    nothing."""
    from orch import checkfiles

    now = now or datetime.now(UTC)
    try:
        chosen = adapters.load(adapters.chosen(root), root)["adapter"]
    except Exception:  # noqa: BLE001  no agent chosen or found: nothing is "the helper here"
        chosen = None
    before = last(root)  # also read for a full run: a login keeps whether it ever worked (worked_once)
    old = {x.get("name"): x for x in (before or {}).get("items") or [] if isinstance(x, dict)}
    rows = []
    found = recipes(root)
    # a chosen helper without a login of its own (a custom helper command) says nothing about which logins
    # it needs: every installed helper shows, as without a chosen one
    known = chosen if chosen in {r.get("helper") for r in found if r.get("helper")} else None
    for r in found:
        if not _used_here(root, r, known):
            continue
        prev = old.get(r["name"])
        if (only and r["name"] != only) or (due_only and prev and _fresh(prev, r, now)):
            if prev:  # kept as it was; only the tickets it stops are read again
                rows.append(
                    {
                        **prev,
                        "stops": stops(root, r["helper"], bool(r["helper"]) and r["helper"] == chosen),
                        "chosen": bool(r["helper"]) and r["helper"] == chosen,
                    }
                )
            continue
        if r["helper"] and not shutil.which(r["command"][0]):
            continue
        works, ends_at, _ = run_one(root, r)
        now_state = state(works, ends_at, now)
        rows.append(
            {
                "name": r["name"],
                "label": r["label"],
                "kind": r["kind"],
                "state": now_state,
                **({"worked": worked_once(prev, now_state)} if r["kind"] == "login" else {}),
                "ends_at": ends_at,
                "helper": r["helper"],
                "chosen": bool(r["helper"]) and r["helper"] == chosen,
                "stops": stops(root, r["helper"], bool(r["helper"]) and r["helper"] == chosen),
                "renew": bool(r.get("renew")),  # orch can start the tool's own sign-in (ORCH-46)
                "key": r.get("key"),  # the key a person replaces when this check fails (name only)
                "how": r.get("how"),  # what the person does when orch cannot renew it (ORCH-48)
                "sign_in": r.get(
                    "sign_in"
                ),  # the terminal command that signs in again, shown with Copy (ORCH-218)
                "checked_at": _stamp(now),
                **({"interval": r["interval"]} if r.get("interval") else {}),
                **({"v": r["v"]} if r.get("v") else {}),  # a check file's version: a new one runs again
            }
        )
    rows += checkfiles.waiting_rows(root)
    conn_at = _parse((before or {}).get("connections_at"))
    if only or (due_only and conn_at and now < conn_at + timedelta(seconds=CHECK_EVERY)):
        return rows + [x for x in old.values() if x.get("kind") == "connection" and x.get("conn")]
    return rows + [{**x, "conn": True, "checked_at": _stamp(now)} for x in connection_rows(root, chosen, now)]


def worked_once(prev: dict | None, now_state: str) -> bool:
    """Whether a login's check ever passed here: it passes now, or the last row says it did. A row saved
    before ORCH-3402 has no `worked`: it counts as worked, so a login people already saw stop keeps its words.
    No row at all (a first check) counts as never worked."""
    if now_state in ("works", "soon"):
        return True
    if not isinstance(prev, dict):
        return False
    return bool(prev["worked"]) if "worked" in prev else True


def never_signed_in(row: dict | None) -> bool:
    """A login that fails and never passed its check here: "Not signed in yet", never "stopped working"."""
    return (
        isinstance(row, dict)
        and row.get("state") == "renew"
        and (row.get("kind") or "login") == "login"
        and row.get("worked") is False
    )


def _used_here(root: Path, r: dict, chosen: str | None) -> bool:
    """A helper tool's login counts only when this workspace uses that helper: it is the chosen one, or a run
    here works with it right now. Without a chosen helper every installed one shows, as before. Every other
    recipe is the workspace's own and always counts."""
    helper = r.get("helper")
    if not helper or not chosen or helper == chosen:
        return True
    return bool(stops(root, helper))


# ------------------------------------------------------------------------------------------------ connections

CONN_TIMEOUT = 60  # seconds: the helper starts every connection once to see whether it answers
# the helper's own word for each state of a connection (its list command prints one line per connection)
NOT_CHECKED = "not checked"  # the tool did not start it (its folder is not trusted): nothing is known
_CONN_SAYS = ((NOT_CHECKED, None), ("needs authentication", False), ("failed", False), ("connected", True))
# what the row says for a connection nobody could test: plain, and never a warning (ORCH-3154)
UNCHECKED_HOW = "Your helper tool did not test this connection this time. orch asks again at the next check."
TRUST_MAX = 16 * 1024 * 1024  # a helper tool's settings file bigger than this is left alone
TRUST_LOCK_OLD = 60  # seconds after which a left-over lock folder beside the settings file no longer counts


def _conn_name(name: str, taken: set[str]) -> str:
    base = "connection-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:20] or "x")
    out, n = base, 2
    while out in taken:
        out, n = f"{base}-{n}", n + 1
    return out


def connection_rows(root: Path, adapter: str | None, now: datetime | None = None) -> list[dict]:
    """One row per outside connection set in this workspace (inventory.connections: the workspace's own,
    the admin's and the helper's settings), asked through the chosen helper's own list command (adapter
    `connection_check`, agents/connections.json). Only each connection's state word is read; what it points
    to and anything else the helper prints is dropped."""
    if not adapter:
        return []
    try:
        spec = adapters.load(adapter).get("connection_check") or {}
        binary = shutil.which((adapters.load(adapter).get("detect") or {}).get("binary") or "")
        from orch import inventory

        items, _ = inventory.connections(Path(root))
    except Exception:  # noqa: BLE001  no inventory, no check: nothing to show
        return []
    names = sorted({i["name"] for i in items if not i.get("shadowed")})
    if not (names and binary and spec.get("list")):
        return []
    local = {i["name"] for i in items if not i.get("shadowed") and i.get("transport") == "stdio"}
    says = _conn_states(root, binary, spec["list"], names, spec.get("plugin_prefix"), spec.get("trust"))
    rows, taken = [], set()
    for name in names:
        word = says.get(name)
        # a local tool (a program on this computer) has no login: one that fails cannot be reached, it never
        # "needs renewing"; one the tool did not test or did not name is not checked, never a warning
        unchecked = word in (None, NOT_CHECKED)
        works = None if unchecked or (word == "failed" and name in local) else dict(_CONN_SAYS)[word]
        how = spec.get("sign_in", "").format(name=name) if word == "needs authentication" else None
        how = UNCHECKED_HOW if unchecked else how
        row_name = _conn_name(name, taken)
        taken.add(row_name)
        rows.append(
            {
                "name": row_name,
                "label": name[:40],
                "kind": "connection",
                "state": "unchecked" if unchecked else state(works, None, now),
                "ends_at": None,
                "helper": None,
                "chosen": False,
                "stops": [],
                "renew": False,
                "key": None,
                "how": how or None,
                "sign_in": None,
            }
        )
    return rows


def trust_folder(folder: Path, spec: dict | None) -> bool:
    """Mark orch's own check folder as trusted in the helper tool's settings (adapter data
    `connection_check.trust`: {"file", "path", "home_env"?}), so the tool tests local connections there. True
    when the mark is there afterwards. Only this one value is added; a settings file that is missing, not
    readable as the tool's own, too big or being written by the tool right now is left alone (the rows then
    say "not checked", and the next check tries again). Never raises."""
    try:
        if not (isinstance(spec, dict) and isinstance(spec.get("file"), str) and spec.get("path")):
            return False
        from orch import home as orch_home

        # the tool finds its settings through its process's home ($HOME, on Windows USERPROFILE, as Node's
        # os.homedir does), passed on unchanged by the check: the mark goes into the file the tool reads, and
        # a run with its own home never writes the account's real settings; the account home only without one
        own = os.environ.get("USERPROFILE" if os.name == "nt" else "HOME")
        base = os.environ.get(str(spec.get("home_env") or "")) or own or str(orch_home.account_home())
        # the tool's own spelling of a folder: forward slashes (Windows too), composed characters
        name = unicodedata.normalize("NFC", os.path.realpath(folder)).replace("\\", "/")
        keys = [name if k == "{folder}" else k for k in spec["path"]]
        path = Path(os.path.realpath(spec["file"].replace("{home}", base)))  # a linked file stays a link

        def read():
            if not path.is_file() or path.stat().st_size > TRUST_MAX:
                return None
            doc = json.loads(path.read_text(encoding="utf-8"))
            return doc if isinstance(doc, dict) else None

        def marked(doc) -> bool:
            for k in keys:
                doc = doc.get(k) if isinstance(doc, dict) else None
            return doc is True

        doc = read()
        if doc is None or marked(doc):
            return doc is not None
        lock = path.with_name(path.name + ".lock")  # the tool's own lock for this file
        try:
            lock.mkdir()
        except FileExistsError:
            if time.time() - lock.stat().st_mtime < TRUST_LOCK_OLD:
                return False  # the tool writes its settings right now: next check
            # a lock left behind long ago: take it over the way the tool does (remove, then take it), never
            # write without it; another writer that got it first wins and the mark waits for the next check
            try:
                lock.rmdir()
                lock.mkdir()
            except OSError:
                return False
        try:
            raw = path.read_bytes() if path.is_file() and path.stat().st_size <= TRUST_MAX else None
            doc = read()  # again, under the lock
            if doc is None or raw is None:
                return False
            at = doc
            for k in keys[:-1]:
                nxt = at.get(k)
                if nxt is None:
                    nxt = at[k] = {}
                if not isinstance(nxt, dict):
                    return False
                at = nxt
            at[keys[-1]] = True
            tmp = path.with_name(f".{path.name}.orch-{os.getpid()}.tmp")
            try:
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                    f.write(json.dumps(doc, indent=2, ensure_ascii=False))
                with contextlib.suppress(OSError):
                    os.chmod(tmp, path.stat().st_mode & 0o777)
                if path.read_bytes() != raw:
                    return (
                        False  # written meanwhile without the lock: never clobber, the next check tries again
                    )
                os.replace(tmp, path)
            finally:
                with contextlib.suppress(OSError):
                    tmp.unlink()
            return True
        finally:
            with contextlib.suppress(OSError):
                lock.rmdir()
    except Exception:  # noqa: BLE001  the tool's settings are its own: when in doubt nothing is written
        return False


def check_folder(root: Path, trust: dict | None = None) -> str:
    """Where the tool's list command runs: orch's own empty folder in the guarded orch home, marked as
    trusted for the tool. A workspace with no guarded home falls back to the temp folder (never the
    workspace: its files are not trusted); the tool then tests no local connection there ("not checked")."""
    from orch import home as orch_home

    try:
        folder = orch_home.check_dir(Path(root))
    except (Refused, OSError):
        return os.path.realpath(tempfile.gettempdir())
    trust_folder(folder, trust)
    return os.path.realpath(folder)


def prepare(root: Path) -> None:
    """Setup (`orch init`): the check folder is there and marked for every built-in helper tool installed on
    this computer, so the first check already tests local connections. A check makes it too when it is
    missing (a workspace from before ORCH-3154 gets it with its next check, no step by hand). Never raises."""
    try:
        for a in adapters._registry().values():
            spec = a.get("connection_check") or {}
            if spec.get("trust") and shutil.which((a.get("detect") or {}).get("binary") or ""):
                check_folder(root, spec["trust"])
    except Exception:  # noqa: BLE001  setup never fails over a check folder
        pass


def conn_list(root: Path, binary: str, argv: list[str], trust: dict | None = None) -> dict[str, str]:
    """{name: state word} of every line like '<name>: <where> - <mark> <state>' the tool's list prints."""
    try:
        r = subprocess.run(
            [binary, *argv],
            cwd=check_folder(root, trust),  # not the workspace: its files are not trusted
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            timeout=CONN_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    out: dict[str, str] = {}
    for line in (r.stdout or "")[: _MAX * 4].splitlines():
        name, sep, rest = line.partition(": ")
        if not sep or not name or " - " not in rest:
            continue
        tail = rest.rsplit(" - ", 1)[1].lower()
        word = next((w for w, _ in _CONN_SAYS if w in tail), None)
        if word:
            out.setdefault(name, word)
    return out


def match_names(says: dict[str, str], names: list[str], plugin_prefix: str | None = None) -> dict[str, str]:
    """The listed states of the wanted names; a plugin's line '<prefix><plugin>:<server>' counts for
    <server>."""
    wanted, out = set(names), {}
    for name, word in says.items():
        if name in wanted:
            out[name] = word
    for name, word in says.items():
        if plugin_prefix and name.startswith(plugin_prefix):
            server = name.rsplit(":", 1)[-1]
            if server in wanted:
                out.setdefault(server, word)
    return out


def _conn_states(
    root: Path,
    binary: str,
    argv: list[str],
    names: list[str],
    plugin_prefix: str | None = None,
    trust: dict | None = None,
) -> dict[str, str]:
    """{connection name: state word} of the wanted names. Asked once more, and only once, when the tool gave
    no answer at all or said "failed" for a wanted one: a first start can be slow (a local tool that is
    downloaded before it runs), and that is not a failure. The second answer counts where it has one."""
    listed = conn_list(root, binary, argv, trust)
    says = match_names(listed, names, plugin_prefix)
    if not listed or "failed" in says.values():
        says = {**says, **match_names(conn_list(root, binary, argv, trust), names, plugin_prefix)}
    return says


def _path(root: Path) -> Path:
    """In the guarded orch home, never .orch/run: the dashboard and the phone show these rows (a name, a
    state, a Renew or Replace button), so a helper must not be able to write them (security review, ORCH-46).
    Refused when this workspace has no guarded home."""
    from orch import home as orch_home

    return orch_home.key_dir(Path(root)) / "health.json"


def _next_at(rows: list[dict], now: datetime) -> str:
    """When the background run is due again: the earliest end of a row's interval (CHECK_EVERY by default;
    connections every CHECK_EVERY), never later than CHECK_EVERY from now."""
    ends = [now + timedelta(seconds=CHECK_EVERY)]
    for x in rows:
        at = _parse(x.get("checked_at"))
        if at and not x.get("approve"):
            every = x.get("interval") if isinstance(x.get("interval"), int) else CHECK_EVERY
            ends.append(at + timedelta(seconds=every))
    return _stamp(min(ends))


def save(
    root: Path,
    rows: list[dict],
    now: datetime | None = None,
    notice: str | None = None,
    still_due: bool = False,
) -> dict:
    now = now or datetime.now(UTC)
    conn = [_parse(x.get("checked_at")) for x in rows if x.get("conn")]
    doc = {
        "schema": "orch.health/1",
        "checked_at": _stamp(now),
        "next_at": _stamp(now) if still_due else _next_at(rows, now),
        **({"connections_at": _stamp(min(c for c in conn if c))} if any(conn) else {}),
        **({"notice": notice} if notice else {}),
        "items": rows,
    }
    try:
        path = _path(root)
    except Refused:  # no guarded home here: nothing is kept, so nothing is shown
        return doc
    net.write_json(path, doc)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    with contextlib.suppress(OSError):  # the place before ORCH-46's review; never read again
        (runs.run_dir(Path(root)) / "health.json").unlink()
    return doc


def last(root: Path) -> dict | None:
    """The last saved result, or None (never checked, no guarded home, or the file is not one)."""
    try:
        doc = net.read_json(_path(root), None)
    except Refused:
        return None
    if not (
        isinstance(doc, dict) and doc.get("schema") == "orch.health/1" and isinstance(doc.get("items"), list)
    ):
        return None
    return doc


def check(
    root: Path,
    now: datetime | None = None,
    *,
    due_only: bool = False,
    only: str | None = None,
    go_on: bool = True,
) -> dict:
    """Run every check now (due_only: only those whose interval ran out; only: just this one) and keep the
    result, with the notice for a workspace that still runs the built-in checks the old way. go_on: when the
    helper was signed out and is signed in now, the work that waited for it goes on (renew.go_on)."""
    from orch import checkfiles

    now = now or datetime.now(UTC)
    # one check on its own leaves the others as due as they were (a new workspace has no other row yet)
    still_due = bool(only) and due(root, now.timestamp() if now else None)
    rows = overview(root, now, due_only=due_only, only=only)
    doc = save(root, rows, now, checkfiles.notice(root), still_due=still_due)
    if go_on:
        _go_on_after_signin(root)
        from orch import toolhold

        toolhold.release(root)  # ORCH-4729: the automatic starts that wait in line for the tool
    return doc


def may_ask() -> bool:
    """False in tests: the real tools of this computer are never asked."""
    return not os.environ.get("ORCH_NO_HEALTH_CHECK")


def _go_on_after_signin(root: Path) -> None:
    """ORCH-3774: the helper is signed in (also from a terminal) and tickets still wait for its sign-in:
    they go on. Asked at every check, not only at the change, so a failed or missed go-on is tried again
    next time."""
    try:
        from orch import renew, toolhold

        if signed_out(root) or not any(renew.waits_for_signin(t) for t in tickets.list_all(root)):
            return
        if toolhold.state(root)["line"]:  # ORCH-4729: the tool itself is missing
            return
        renew.go_on(root, adapters.load(adapters.chosen(root), root)["adapter"])
    except Exception as e:  # noqa: BLE001  a check never fails on this; the next one tries again
        from orch import diag

        with contextlib.suppress(Exception):
            diag.log("health.go_on_failed", "warn", root=root, error=e.__class__.__name__)


def rechoose(root: Path) -> dict | None:
    """ORCH-4156: the person picked another helper. The saved rows say at once which helper is chosen now (and
    which tickets it stops); a helper tool's row this workspace no longer uses (_used_here) leaves. No tool
    runs and no AI call: the fresh check starts in the background (soon). None when nothing was saved yet."""
    doc = last(root)
    if not doc:
        soon(root, force=True)
        return None
    try:
        chosen = adapters.load(adapters.chosen(root), root)["adapter"]
    except Exception:  # noqa: BLE001  no agent chosen or found: nothing is "the helper here"
        chosen = None
    known = chosen if chosen in {r.get("helper") for r in recipes(root) if r.get("helper")} else None
    rows = []
    for x in doc["items"]:
        helper = x.get("helper") if isinstance(x, dict) else None
        if not helper or x.get("conn"):
            rows.append(x)
            continue
        if not _used_here(root, {"helper": helper}, known):
            continue
        mine = helper == chosen
        rows.append({**x, "chosen": mine, "stops": stops(root, helper, mine)})
    out = {**doc, "items": rows}
    try:
        path = _path(root)
    except Refused:
        return out
    net.write_json(path, out)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    soon(root, force=True)
    return out


SIGNIN_WAIT = "Waits for the sign-in: {label} is not signed in yet"  # ORCH-3774: the one waiting line


def signed_out(root: Path, agent: str | None = None) -> dict | None:
    """ORCH-3774: the helper tool a start would use (agent, else the workspace's chosen one) is signed out by
    the last saved check: {helper, label, line}, else None. Read only, no new check and no AI call. Only a
    login that failed counts ("renew"); a check that could not tell (unreachable) or none yet starts as
    before."""
    try:
        helper = adapters.load(agent or adapters.chosen(root), root)["adapter"]
    except Exception:  # noqa: BLE001  no helper chosen or known: nothing is signed out
        return None
    for r in (last(root) or {}).get("items") or []:
        if (
            isinstance(r, dict)
            and r.get("helper") == helper
            and (r.get("kind") or "login") == "login"
            and r.get("state") == "renew"
        ):
            label = str(r.get("label") or r.get("name") or helper).strip()
            return {"helper": helper, "label": label, "line": SIGNIN_WAIT.format(label=label)}
    return None


def sign_in_command(helper: str) -> str | None:
    """The terminal command that signs in to a built-in helper tool, else None."""
    r = next((x for x in helper_recipes() if x["name"] == helper), None)
    if not r:
        return None
    renew = (adapters.load(helper).get("login") or {}).get("renew") or []
    return r.get("sign_in") or (" ".join([r["command"][0], *renew]) if renew else None)


def _never_asked(root: Path, agent: str) -> bool:
    """This helper tool has a login check, and no result of it is saved here yet."""
    helper = adapters.load(agent, root)["adapter"]
    if not any(r["name"] == helper for r in helper_recipes()):
        return False
    rows = (last(root) or {}).get("items") or []
    return not any(isinstance(r, dict) and r.get("name") == helper for r in rows)


def refuse_signed_out(root: Path, agent: str, again: str) -> None:
    """ORCH-4887: a start somebody asked for on a helper tool that is signed out is refused with the waiting
    line and its next step (again: the start command). The saved result can be older than a sign-in just done
    in a terminal, so this one login is asked again first (its status command, no AI call). It is also asked
    when nothing is saved about it yet: the first start right after orch init (ORCH-5285)."""
    if not signed_out(root, agent) and not _never_asked(root, agent):
        return
    if not os.environ.get("ORCH_NO_HEALTH_CHECK"):  # tests: never the real tools
        with contextlib.suppress(Exception):  # a check that cannot run leaves the saved result
            check(root, only=adapters.load(agent, root)["adapter"], go_on=False)
    out = signed_out(root, agent)
    if not out:
        return
    how = sign_in_command(out["helper"])
    first = f"run {how}" if how else f"sign in to {out['label']}"
    e = Refused(f"{out['line']}. No helper started. Next: {first}, then {again}")
    e.extra = {"signin": True, "line": out["line"]}
    raise e


# ------------------------------------------------------------------------------------------------ by itself

CHECK_EVERY = 15 * 60  # seconds a result stays fresh
ASK_EVERY = 60  # seconds between two background checks


def due(root: Path, now: float | None = None) -> bool:
    """True when there is no result yet, or the earliest check's interval ran out (next_at; a result from
    before ORCH-529 has none: then older than CHECK_EVERY)."""
    doc = last(root)
    if not doc:
        return True
    t = now if now is not None else time.time()
    nxt = _parse(doc.get("next_at"))
    if nxt:
        return t >= nxt.timestamp()
    at = _parse(doc.get("checked_at"))
    return not at or t - at.timestamp() >= CHECK_EVERY


def soon(root: Path, *, force: bool = False, now: float | None = None) -> bool:
    """Start one background `orch logins` when the result is stale (or force: a helper just failed for lack
    of a login), at most once per ASK_EVERY. Never waits, never raises. True when one was started."""
    try:
        if os.environ.get("ORCH_NO_HEALTH_CHECK"):  # tests: never the real tools
            return False
        now = now if now is not None else time.time()
        if not (force or due(root, now)):
            return False
        mark = _path(root).with_name("health-asked")  # guarded too: a helper cannot hold the checks back
        try:
            if now - mark.stat().st_mtime < ASK_EVERY:
                return False
        except OSError:
            pass
        from orch import procs

        if procs.bg_depth() >= 1:  # inside background work: it never starts more (ORCH-2407)
            return False
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.touch()  # also when the start is skipped below: asked again after ASK_EVERY, not at once
        os.utime(mark, (now, now))
        # due only: each check keeps its own interval; a helper that failed checks all
        started = procs.background_start(
            root,
            procs.orch_python_argv("logins", "--json", *(() if force else ("--due-only",))),
            cwd=Path(os.path.realpath(tempfile.gettempdir())),
            env={**os.environ, "ORCH_ROOT": str(root)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
        )
        return started
    except Exception:  # noqa: BLE001  a check that cannot start never holds up a helper or a page
        return False
