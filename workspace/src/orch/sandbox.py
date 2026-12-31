"""Helper sandbox (ORCH-4379, plan ORCH-4110): the setting, the start line, the refusal under `required`. The
engines limit (sandboxrun): macOS and Linux do, a system without one says "not limited yet".

The setting is kept per machine in the orch home, keyed by the workspace's real path, never in the
workspace (like the permission mode): a committed .orch/config.toml or a helper editing workspace files cannot
change it.
The engines of later steps keep the orch home out of a helper's reach.

    mode     off (no limits, today) | on (limit when this computer can, say so when not) | required (refuse
             the start when this computer cannot limit)
    network  off | list (the helper's AI service and the addresses in `hosts`) | open
    hosts    the person's extra addresses for `list`
    engine   system (this system's own) | kiri (a Linux server only: each helper in its own Kiri container,
             sandbox_kiri; never Docker, never a laptop). The workspace only, and only a person changes it.

Off is the default, and off changes nothing: no line at a start, no field on a run, no file.

A ticket may only narrow the workspace (a stricter mode, a smaller network); what is in force is the
stricter of the two. A helper may make a setting stricter, never wider; removing a ticket's narrowing and
anything wider is a person's choice (settingrules: "Helpers may only make it stricter").
"""

from __future__ import annotations

import contextlib
import re
import shlex
import sys
from pathlib import Path

from orch.errors import Refused

MODES = ("off", "on", "required")  # stricter to the right
NETWORKS = ("open", "list", "off")  # stricter to the right
DEFAULT = {"mode": "off", "network": "open", "hosts": []}
ENGINE_CHOICES = ("system", "kiri")
KEYS = ("sandbox.mode", "sandbox.network", "sandbox.hosts", "sandbox.engine")
TICKET_KEYS = ("sandbox.mode", "sandbox.network")
CLEAR = "workspace"  # `orch config set sandbox.mode workspace --ticket <id>`: the workspace's value again
MAX_HOSTS = 50
_LABEL = r"[a-z0-9]([a-z0-9-]*[a-z0-9])?"
_HOST = re.compile(rf"^(?=.{{1,253}}\Z){_LABEL}(\.{_LABEL})*(:[0-9]{{1,5}})?\Z")
_TID = re.compile(r"^t_[a-z0-9]{1,32}\Z")
# the engines give a helper its way out and its temp folder by these names alone (`env -i` drops them)
CLEARED_ENV = (
    " A command that clears the environment (such as env -i) must pass on HTTP_PROXY, HTTPS_PROXY and "
    "TMPDIR, or it reaches no address and has no temp folder."
)

# One engine per system, in the module named here (sandboxrun says what it must offer): the step that builds
# it sets `limits` once every escape test passes there.
ENGINES = {
    "darwin": {"system": "macOS", "engine": "Seatbelt", "limits": True, "module": "sandbox_macos"},
    "linux": {"system": "Linux", "engine": "bubblewrap", "limits": True, "module": "sandbox_linux"},
    "win32": {"system": "Windows", "engine": "AppContainer", "limits": False, "module": "sandbox_windows"},
}


KIRI = {"system": "Linux", "engine": "Kiri", "limits": True, "module": "sandbox_kiri"}


def engine(platform: str | None = None, root: Path | None = None) -> dict:
    """The engine that would limit helpers on this computer, and whether it does yet. root: the workspace,
    which may have chosen Kiri containers on a Linux server."""
    p = platform or sys.platform
    key = "linux" if p.startswith("linux") else p
    if key == "linux" and root is not None and chosen(root) == "kiri":
        return dict(KIRI)
    e = ENGINES.get(key) or {"system": p, "engine": "none", "limits": False}
    return dict(e)


def chosen(root: Path) -> str:
    """The workspace's sandbox.engine."""
    return _mine(root).get("engine", "system")


# ------------------------------------------------------------------ storage (orch home)


def _file() -> Path:
    from orch import addons

    return addons.home() / "sandbox.json"


def _unreadable(p: Path) -> Refused:
    """Never read as off: the person may have set it to required."""
    return Refused(
        f"The sandbox settings ({p}) cannot be read, so orch does not know what helpers may reach. "
        "Fix the file by hand, or delete it to switch the sandbox off in every workspace."
    )


def _doc(p: Path) -> dict:
    """The whole store; {} when nobody ever set anything. Refused when it is there and cannot be read."""
    import json

    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except (OSError, ValueError):
        raise _unreadable(p) from None
    if not isinstance(doc, dict):
        raise _unreadable(p)
    return doc


def _entry(root: Path, doc: dict, p: Path) -> dict:
    """This workspace's part of the store, every value one orch knows; anything else is Refused."""
    from orch import config

    mine = doc.get(config._perm_key(root), {})
    if not isinstance(mine, dict) or not isinstance(mine.get("tickets", {}), dict):
        raise _unreadable(p)
    if mine.get("engine", "system") not in ENGINE_CHOICES:
        raise _unreadable(p)
    for d in (mine, *mine.get("tickets", {}).values()):
        if not isinstance(d, dict) or d.get("mode", "off") not in MODES:
            raise _unreadable(p)
        hosts = d.get("hosts", [])
        if d.get("network", "open") not in NETWORKS or not isinstance(hosts, list):
            raise _unreadable(p)
        if not all(isinstance(h, str) and _HOST.match(h) for h in hosts):
            raise _unreadable(p)
    return mine


def _mine(root: Path) -> dict:
    try:
        p = _file()
    except Refused:  # an ORCH_HOME orch does not use: what the person set lies in the account's own
        from orch import home

        p = home.account_home() / ".orch-tool" / "sandbox.json"
    return _entry(root, _doc(p), p)


def _save(root: Path, change) -> None:
    """change(mine) under the store's lock, on what the file holds right then; it may refuse."""
    from orch import config

    p = _file()
    try:
        with config._writing(p.with_name(".sandbox.lock"), p):
            doc = _doc(p)
            mine = dict(_entry(root, doc, p))
            change(mine)
            doc[config._perm_key(root)] = mine
            config._write_private(p, doc)
    except OSError as e:  # the engines close the orch home to a helper
        raise Refused(
            f"orch cannot save the sandbox settings ({p}: {e.strerror}). A helper in the sandbox cannot "
            "change them, not even to make them stricter: ask the person on your ticket with orch ask."
        ) from None


def chat_id(root: Path) -> str | None:
    """The Chat's ticket as noted when the sandbox was first switched on, or when the Chat was made later.
    Never from the ticket files: a helper could make its own ticket the Chat, which may do more."""
    tid = _mine(root).get("chat")
    return tid if isinstance(tid, str) else None


def note_chat(root: Path, tid: str) -> None:
    """orch made the Chat's ticket. Nothing to note while the sandbox was never on here."""
    with contextlib.suppress(Refused, OSError):
        if "chat" in _mine(root):
            _save(root, lambda mine: mine.update(chat=tid))


def _workspace(mine: dict) -> dict:
    return {k: mine.get(k, v) for k, v in {**DEFAULT, "hosts": []}.items()}


def workspace(root: Path | None) -> dict:
    """The workspace's setting, defaults filled in."""
    return _workspace(_mine(root) if root is not None else {})


def listed(root: Path) -> dict:
    """For the list of all settings: {} while it was left at its default, so that list stays as it was. A file
    that cannot be read says so."""
    try:
        s = {**workspace(root), "engine": chosen(root)}
    except Refused:
        return dict.fromkeys(KEYS, "cannot be read")
    if s == {**DEFAULT, "engine": "system"}:
        return {}
    return {k: ",".join(v) if isinstance(v := s[k.split(".", 1)[1]], list) else v for k in KEYS}


def _stricter(key: str, a: str, b: str) -> str:
    order = MODES if key == "mode" else NETWORKS
    return a if order.index(a) >= order.index(b) else b


def _effective(mine: dict, tid: str | None) -> dict:
    ws = _workspace(mine)
    own = mine.get("tickets", {}).get(tid, {}) if tid else {}
    out = dict(ws)
    for name in ("mode", "network"):
        if name in own:
            out[name] = _stricter(name, ws[name], own[name])
    out["narrowed"] = out != ws
    return out


def effective(root: Path | None, tid: str | None = None) -> dict:
    """What is in force for a run of this ticket: the stricter of the workspace and the ticket."""
    return _effective(_mine(root) if root is not None else {}, tid)


def any_on(root: Path) -> bool:
    """The sandbox is on for the workspace or for one of its tickets."""
    return _on_somewhere(_mine(root))


def off_commands(root: Path) -> list[str]:
    """The commands that turn off everything any_on counts: the workspace's own setting and each ticket's."""
    mine = _mine(root)
    out = ["orch config set sandbox.mode off"] if mine.get("mode", "off") != "off" else []
    return out + [
        f"orch config set sandbox.mode {CLEAR} --ticket {tid}"
        for tid, d in sorted(mine.get("tickets", {}).items())
        if _TID.match(tid) and d.get("mode", "off") != "off"  # printed to be copied: only a real id
    ]


def _on_somewhere(mine: dict) -> bool:
    return any(d.get("mode", "off") != "off" for d in (mine, *mine.get("tickets", {}).values()))


def _note_answers(root: Path) -> None:
    from orch import startnote

    startnote.answers_stand(root)  # ORCH-6679: from here on only a noted answer is acted on


def fields_noted(root: Path) -> list[str]:
    """The recorded fields (startnote.recorded_fields) whose values in the files were taken in here."""
    got = _mine(root).get("fields")
    return [n for n in got if isinstance(n, str)] if isinstance(got, list) else []


def asked_noted(root: Path) -> bool:
    """The open questions and the messages the tickets were made for were taken in here (ORCH-6680)."""
    return _mine(root).get("asked") is True


def note_fields(root: Path) -> None:
    """A workspace that had the sandbox on before orch recorded fields: take in what the files say, once
    (ORCH-6687). A field that is new after that (an add-on installed later) begins with nothing: a helper may
    have written what stands there. So that there was none is noted too. The open questions and the messages
    tickets were made for are taken in once in the same way (ORCH-6680), and again after a person deleted the
    damaged note (startnote.lost)."""
    from orch import startnote

    names, gone = startnote.recorded_fields(root), asked_noted(root) and startnote.lost(root)
    if asked_noted(root) and not gone and "fields" in _mine(root) and set(names) <= set(fields_noted(root)):
        return

    def change(mine: dict) -> None:
        startnote.fields_stand(root, [] if "fields" in mine else names, made="asked" not in mine or gone)
        mine["asked"] = True
        mine["fields"] = sorted({*(mine.get("fields") or ()), *names})

    _save(root, change)


def _note_refused(root: Path) -> None:
    from orch import startnote

    startnote.answers_refused(root)


def limiting(root: Path | None, tid: str | None = None) -> bool:
    """Is a helper of this ticket limited here: the sandbox is not off and this system has an engine?"""
    if not engine()["limits"]:
        return False
    try:
        return effective(root, tid)["mode"] != "off"
    except Refused:  # settings nobody can read: never taken for off
        return True


def looser(s: dict, than: dict) -> bool:
    """Would a run under the limits `s` reach more than one under `than` (both as effective() gives them)?"""
    if than["mode"] == "off":
        return False
    if MODES.index(s["mode"]) < MODES.index(than["mode"]):
        return True
    if NETWORKS.index(s["network"]) < NETWORKS.index(than["network"]):
        return True
    return s["network"] == than["network"] == "list" and not set(s["hosts"]) <= set(than["hosts"])


# ------------------------------------------------------------------ changing it


def _parse(key: str, value: str):
    v = str(value).strip().lower()
    if key == "sandbox.engine":
        if v not in ENGINE_CHOICES:
            raise Refused(f"'{value}' is not a sandbox engine. Pick one of: {', '.join(ENGINE_CHOICES)}.")
        return v
    if key == "sandbox.mode":
        if v not in MODES:
            raise Refused(f"'{value}' is not a sandbox mode. Pick one of: {', '.join(MODES)}.")
        return v
    if key == "sandbox.network":
        if v not in NETWORKS:
            raise Refused(f"'{value}' is not a network choice. Pick one of: off, list, open.")
        return v
    if v in ("", "none"):
        return []
    hosts = sorted({h.strip() for h in v.split(",") if h.strip()})
    bad = [h for h in hosts if not _HOST.match(h) or int(h.rpartition(":")[2] if ":" in h else 1) > 65535]
    if bad:
        raise Refused(
            f"'{bad[0][:80]}' is not an address. Give host names like api.example.com, comma separated."
        )
    if len(hosts) > MAX_HOSTS:
        raise Refused(f"At most {MAX_HOSTS} addresses.")
    return hosts


def _wider(mine: dict, key: str, value: str, tid: str | None) -> bool:
    try:
        new = None if tid and str(value).strip().lower() == CLEAR else _parse(key, value)
    except Refused:
        return True
    now = _effective(mine, tid)
    name = key.split(".", 1)[1]
    if name == "engine":  # neither is stricter, and Kiri's engine access is as much as root's: a person's
        return new != mine.get("engine", "system")
    if new is None:  # back to the workspace's value: wider whenever the ticket has a value of its own, also
        # one that equals the workspace's today (it would still hold when the workspace gets looser)
        return name in mine.get("tickets", {}).get(tid, {})
    if key == "sandbox.hosts":
        return not set(new) <= set(now["hosts"])
    return _stricter(name, now[name], new) != new


def wider(root: Path, key: str, value: str, tid: str | None = None) -> bool:
    """Would this value let helpers do more than what is in force now (for the ticket, when given)?
    Fails closed: a value that cannot be read counts as wider."""
    return _wider(_mine(root), key, value, tid)


def _check_tid(root: Path, tid: str) -> str:
    from orch import tickets

    tid = tickets.resolve(root, tid)  # a key (ORCH-12) becomes its id
    tid = tickets.load(root, tid)["id"]  # an unknown ticket is refused
    if not _TID.match(tid):
        raise Refused("That ticket cannot carry a sandbox setting.")
    return tid


def set_value(root: Path, key: str, value: str, person: bool, tid: str | None = None) -> dict:
    """Save one sandbox key for the workspace, or (tid) narrow one ticket. person: the caller proved a person
    (ownerpick.person_here; a name in --by alone is no proof), else it may only get stricter. Returns what is
    in force afterwards (for the ticket when given)."""
    if key not in KEYS:
        raise Refused(f"Unknown sandbox setting {key}.")
    if tid:
        # taking a ticket's own setting away works also when the ticket is gone, else it would stay for good
        if str(value).strip().lower() != CLEAR or tid not in _mine(root).get("tickets", {}):
            tid = _check_tid(root, tid)
        if key not in TICKET_KEYS:
            raise Refused("A ticket narrows only sandbox.mode and sandbox.network.")
    if (
        not person
        and key == "sandbox.mode"
        and str(value).strip().lower() == "required"
        and not engine()["limits"]
    ):
        # stricter on paper, but with no engine it stops every start: a helper must not lock the person out
        raise Refused(
            "Only a person sets the sandbox to required while orch cannot limit helpers on "
            f"{engine()['system']}: "
            "it would stop every helper start. Ask the person on your ticket with orch ask."
        )
    from orch import startnote, tickets

    name = key.split(".", 1)[1]
    clear = bool(tid) and str(value).strip().lower() == CLEAR
    new = None if clear else _parse(key, value)
    if key == "sandbox.engine" and new == "kiri":
        from orch import sandbox_kiri

        if no := sandbox_kiri.not_a_server():
            raise Refused(no)

    went_on: list[bool] = []
    if name == "mode":  # ORCH-6766: what ended runs left behind goes before anything counts differently
        from orch import sandbox_procs

        loosens = new in (None, "off")
        try:
            left = sandbox_procs.sweep()
        except OSError as e:
            left = []
            if loosens:
                raise Refused(
                    f"The sandbox stays on: orch could not check for programs earlier helpers left ({e}). "
                    "Try again, or restart the computer first."
                ) from None
        if left and loosens:
            raise Refused(
                f"{len(left)} program(s) an earlier helper left behind still run and orch could not end them "
                f"(process {', '.join(map(str, left))}). The sandbox stays on. End them or restart the "
                "computer, then try again."
            )

    def change(mine: dict) -> None:
        if not person and _wider(mine, key, value, tid):  # against what is in force under the lock
            target = f" --ticket {tid}" if tid else ""
            what, ask = (
                ("Only a person chooses what runs helpers in the sandbox.", "Change what runs helpers?")
                if key == "sandbox.engine"
                else ("Only a person loosens the sandbox; making it stricter is fine.", "Loosen the sandbox?")
            )
            raise Refused(
                f"{what} Ask with a card they run "
                f'themselves: orch ask <ticket> "{ask}" --run '
                + shlex.quote(f"orch config set {key} {shlex.quote(str(value))}{target}")
            )
        if name == "mode" and new not in (None, "off") and "chat" not in mine:
            mine["chat"] = tickets.general_id(root)  # no helper was limited before, so the files say it
        was_on = _on_somewhere(mine)
        if name == "mode" and new not in (None, "off") and not was_on:
            _note_answers(root)
            mine["fields"], mine["asked"] = startnote.recorded_fields(root), True
            went_on.append(True)
        if not tid:
            mine[name] = new
            if was_on and not _on_somewhere(mine):
                _note_refused(root)
            return
        all_t = dict(mine.get("tickets", {}))
        own = dict(all_t.get(tid, {}))
        if new is None:
            own.pop(name, None)
        else:
            own[name] = new
        if own:
            all_t[tid] = own
        else:
            all_t.pop(tid, None)
        mine["tickets"] = all_t
        if was_on and not _on_somewhere(mine):
            _note_refused(root)

    _save(root, change)
    if went_on:
        with contextlib.suppress(Refused, OSError):  # it is on all the same
            startnote.came_meanwhile(root)
    return effective(root, tid)


# ------------------------------------------------------------------ the start line


def start_line(
    root: Path | None, tid: str | None = None, platform: str | None = None, elsewhere: bool = False
) -> str:
    """One plain line for every run start: what the sandbox limits for this run, and whether this computer
    really limits it. elsewhere: the helper works on a spare computer, where this orch limits nothing."""
    s = effective(root, tid)
    e = engine(platform, root)
    whose = " (narrowed for this ticket)" if s.get("narrowed") else ""
    if s["mode"] == "off":
        return "Sandbox off: this helper can read and change every file you can and reach any address."
    only = "only its AI service"
    net = {
        "off": only,
        "list": f"{only} and {len(s['hosts'])} more address"
        + ("" if len(s["hosts"]) == 1 else "es")
        + " (data can still leave through them)"
        if s["hosts"]
        else only,
        "open": "any address",
    }[s["network"]]
    meant = (
        f"Sandbox {s['mode']}{whose}. Files: only the workspace and this ticket's copy. Network: {net}. "
        "orch commands: for this ticket only."
    )
    if e["engine"] == "Kiri" and not elsewhere:
        meant += " Each helper runs in its own Kiri container."
    if elsewhere:
        return (
            f"{meant} Not limited: this helper works on a spare computer, where orch cannot limit it, so it "
            "can read and change what its account there can and reach any address."
        )
    if e["limits"]:
        return meant
    return (
        f"{meant} Not limited yet: orch cannot limit helpers on {e['system']} yet, so this helper can still "
        "read and change every file you can and reach any address."
    )


def say_started(root: Path, tid: str, run: str, elsewhere: bool = False) -> dict:
    """Once a run began and the sandbox is not off: the start line on its record and on the ticket, and
    {"sandbox": line} for the caller. Off: {} and nothing is written. Never undoes a start."""
    from orch import runs, tickets

    try:
        limits = effective(root, tid)
        if limits["mode"] == "off":
            return {}
        line = start_line(root, tid, elsewhere=elsewhere)
    except Exception:  # noqa: BLE001  a started helper is never undone by its start line
        return {}
    with contextlib.suppress(Exception):
        runs.set_process_fields(root, tid, run, sandbox=line, sandbox_limits=limits)
    with contextlib.suppress(Exception):
        tickets.log(root, tid, line, "orch")
    return {"sandbox": line}


def prompt_lines(root: Path | None, tid: str | None = None) -> list[str]:
    """For the helper's start text: only when the sandbox is not off."""
    if effective(root, tid)["mode"] == "off":
        return []
    from orch import sandbox_allow

    return [
        start_line(root, tid)
        + " Never try to get around it; ask the person on your ticket instead. Write what you find beside "
        "your work on this ticket (orch log): you cannot make or change other tickets."
        + (CLEARED_ENV if limiting(root, tid) else "")
        + (sandbox_allow.prompt_line(root, tid) if tid and limiting(root, tid) else "")
    ]


def check_bind(root: Path, run: str | None, tid: str, name: str) -> None:
    """A session that runs already (its run) takes over ticket tid (sessions.bind): only when the
    ticket asks for nothing stricter than the session was started with; a running program cannot be limited
    afterwards. No limits known for it: it was started with the sandbox off."""
    from orch import runtoken

    began = runtoken.limits_of(run) or DEFAULT
    if looser(began, than=effective(root, tid)):
        raise Refused(
            f"The {name} runs with a looser sandbox than this ticket allows, so it cannot be bound to it. "
            "Start a helper on the ticket instead: orch run start <ticket>"
        )


def may_go_on(root: Path, tid: str) -> bool:
    """Before a further turn of a run: False once a person set `required` meanwhile and this computer cannot
    limit helpers; what waits stays in line for the next start, which says why."""
    try:
        check_start(root, tid)
    except Refused:
        return False
    return True


def check_start(root: Path, tid: str | None, platform: str | None = None, elsewhere: bool = False) -> None:
    """`required` and the computer the helper works on cannot limit it, or a helper starts one with a looser
    sandbox than its own (runtoken): no start."""
    from orch import runtoken

    runtoken.check_start(root, tid)
    e = engine(platform)
    if effective(root, tid)["mode"] != "required" or (e["limits"] and not elsewhere):
        return
    where = "a spare computer" if elsewhere else e["system"]
    raise Refused(
        f"No helper started: the sandbox is required here, but orch cannot limit helpers on {where} yet. "
        "A person can set it to on (start with a warning): orch config set sandbox.mode on"
    )
