"""The run token (ORCH-4379, step 2 of the helper sandbox, plan ORCH-4110): orch inside a helper run can only
narrow.

A run whose sandbox is not off gets a token for its own ticket. Its record lies in the orch home
(`sandbox-runs/<run>.json`: the ticket, the limits the run began with, the token's hash, the helper's
process), and beside it the token itself (`<run>.token`, private), named to the helper in ORCH_RUN_TOKEN_FILE.
An engine keeps the orch home closed but for these two files of its own run. Both go when the helper's process
ends.

`caller()` says which run an orch command comes from: by the token, or by the process tree when the helper
took the variables out of its environment. For such a command
- the marks of the run are put back (ORCH_RUN, ORCH_TICKET, ORCH_AGENT) and a person's grant is dropped, so
  every person-only guard orch has (ownerpick, renew) refuses it whatever its environment or --by says;
- only COMMANDS run, each with the arguments listed and, where it changes something, for its own ticket only.
  A new command or option is refused until it is listed;
- `check_start` refuses to start a helper with a looser sandbox than its own.

What this is not: a wall. Until the engine of a system is built, a helper that leaves its process tree and its
environment behind, or writes files directly, is not seen here. The engines (sandboxrun.engine_module) close
that; what runs outside for a helper (the network proxy, the GitHub sign-in) asks `verify`.

What a run may touch besides its ticket never comes from the ticket file, which the helper writes: the record
says whether its ticket is the Chat (`chat`), and names the folder (`bound`) where orch, outside, notes the
ticket a person bound the session to. The ticket's number, which names folders outside the workspace, is the
one noted before a limited helper could write the ticket (`ticket_key`). All of it lies in the orch home.

A workspace that leaves the sandbox off has no record: `caller()` looks for a folder that is not there."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
from pathlib import Path

from orch.errors import Refused

TOKEN_ENV = "ORCH_RUN_TOKEN_FILE"
_RUN = re.compile(r"r_[A-Za-z0-9_]{1,40}\Z")
_MAX = 64 * 1024
_PIDS = ("pid", "pid_started", "agent_pid", "agent_pid_started")
ENDED = (
    "This helper run has ended, so orch takes no more commands from it. Start the ticket again: "
    "orch run start <ticket>"
)

# ------------------------------------------------------------------ the records (orch home)


def _homes() -> list[Path]:
    """Where a record is written: the orch home in use, and the account's own when that is another one, so a
    helper that drops ORCH_HOME is still known. Never the account's own from a test."""
    from orch import addons, home

    own, used = home.account_home() / ".orch-tool", addons.home()
    strict = os.environ.get("ORCH_HOME_STRICT", "") not in ("", "0")
    return [used] if strict or home._same(str(own), str(used)) else [used, own]


def _dirs() -> list[Path]:
    """Where records lie: always the account's own orch home (the system names it, no variable hides it from a
    helper that sets ORCH_HOME), and the one in use."""
    from orch import addons  # not orch.home: this runs before every command

    env = os.environ.get("ORCH_HOME")
    out = [addons.real_home() / ".orch-tool", *([Path(env)] if env else [])]
    return [d / "sandbox-runs" for d in dict.fromkeys(out)]


def _test_folder(root: Path) -> bool:
    """A throw-away workspace: its folder and its .orch really lie under <account home>/.orch-test or the
    system's temporary folder, and it has an orch home of its own. A limited helper may run orch's own tests
    there."""
    from orch import home

    env = os.environ.get("ORCH_HOME")
    if not env or os.environ.get("ORCH_HOME_STRICT", "") in ("", "0"):
        return False
    account = home.account_home()
    if home._same(os.path.realpath(env), os.path.realpath(account / ".orch-tool")):
        return False
    test = home._join(os.path.realpath(account), ".orch-test")
    temp = ("/private/tmp", "/private/var/folders", "/tmp", "/var/tmp", "/private/var/tmp")
    real = [os.path.realpath(p) for p in (root, root / ".orch", root / ".orch" / "tickets")]
    return all(any(home._under(r, p) for p in (test, *temp)) for r in real)


def _read(p: Path) -> dict | None:
    try:
        with open(p, "rb") as f:
            rec = json.loads(f.read(_MAX))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("limits"), dict) else None


def _records() -> list[dict]:
    out = []
    for d in _dirs():
        with contextlib.suppress(OSError):
            out += [r for p in sorted(d.glob("r_*.json")) if (r := _read(p)) is not None]
    return out


def limits_of(run: object) -> dict | None:
    """The limits a run that still works began with; None when it began with the sandbox off."""
    return next((r["limits"] for r in _records() if r.get("run") == run and _alive(r)), None)


def token_path(run: str) -> Path:
    from orch import addons

    return addons.home() / "sandbox-runs" / f"{run}.token"


def _alive(rec: dict) -> bool:
    from orch import runs

    return any(runs._running(rec.get(k), rec.get(f"{k}_started")) for k in ("agent_pid", "pid"))


def processes(root: Path, tid: str) -> dict:
    """The process numbers and start times of the limited run that works on this ticket, as orch noted them
    outside the helper's reach; {} when there is none."""
    top = str(Path(root).resolve())
    rec = next((r for r in _records() if (r.get("root"), r.get("ticket")) == (top, tid) and _alive(r)), {})
    return {k: rec[k] for k in _PIDS if k in rec}


def with_processes(root: Path, tid: str, rec: dict) -> dict:
    """The run record of the workspace, which a limited helper can write, with the processes orch noted
    outside its reach: these are ended at a stop, never others the record names. While a helper of the
    workspace may be limited, a number orch did not note is left out."""
    from orch import startnote

    known = processes(root, tid)
    if not known:
        if not startnote.counts(root):
            return rec
        known = startnote.processes(root, tid, rec.get("run"))
    return {**{k: v for k, v in rec.items() if k not in _PIDS}, **known}


def unnoted(rec: dict, known: dict) -> int | None:
    """The process number of a run that still works, when orch has no note of any for it (known: the record
    with_processes gave): started before orch noted them, or written by a helper."""
    from orch import runs

    if any(k in known for k in ("pid", "agent_pid")):
        return None
    return next(
        (rec[k] for k in ("pid", "agent_pid") if runs._running(rec.get(k), rec.get(f"{k}_started"))), None
    )


def _write(rec: dict) -> None:
    from orch import config

    for d in _homes():
        config._write_private(d / "sandbox-runs" / f"{rec['run']}.json", rec)


def mint(root: Path, run: str, tid: str, agent: str, limits: dict) -> dict:
    """A new token for the helper process about to start; its record. An older one of the same run ends."""
    from orch import home, runs, sandbox

    if not _RUN.match(run):
        raise Refused("That run cannot carry a sandbox token.")
    with contextlib.suppress(OSError):  # what a killed wrapper left behind
        for p in [p for d in _homes() for p in (d / "sandbox-runs").glob("r_*.json")]:
            old = _read(p)
            if old is None or not _alive(old):
                p.unlink(missing_ok=True)
                if old and _RUN.match(str(old.get("run"))):
                    token_path(old["run"]).unlink(missing_ok=True)
                    _tidy_bound(old)
    token = secrets.token_urlsafe(32)
    rec = {
        "run": run,
        "ticket": tid,
        "agent": agent,
        "root": str(Path(root).resolve()),
        "limits": {k: limits[k] for k in ("mode", "network", "hosts")},
        "chat": sandbox.chat_id(root) == tid,
        "bound": str(_bound_dir(root, tid)),
        "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
        "pid": os.getpid(),
        "pid_started": runs.pid_started(os.getpid()),
    }
    _write(rec)
    _bound_dir(root, tid).mkdir(exist_ok=True)  # there from the start: an engine opens it for reading
    home._write_private(token_path(run), token + "\n")
    return rec


def started(rec: dict, pid: int) -> None:
    """The helper's process runs: from now on its process tree is known as this run's."""
    from orch import runs

    rec.update(agent_pid=pid, agent_pid_started=runs.pid_started(pid))
    _write(rec)


def end(rec: dict) -> None:
    """The helper's process is gone: its token is worth nothing any more."""
    with contextlib.suppress(OSError, Refused):
        for d in _homes():
            (d / "sandbox-runs" / f"{rec['run']}.json").unlink(missing_ok=True)
    with contextlib.suppress(OSError, Refused):
        token_path(rec["run"]).unlink(missing_ok=True)
    _tidy_bound(rec)


# ------------------------------------------------------------------ the ticket a session is bound to


def _bound_dir(root: Path, tid: str) -> Path:
    from orch import addons

    top = hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:12]
    return addons.home() / "sandbox-runs" / f"bound-{top}-{tid}"


def _tidy_bound(rec: dict) -> None:
    """The run is over: its folder goes when nothing is noted in it and no newer run of the ticket has it."""
    if isinstance(rec.get("bound"), str) and not processes(Path(rec["root"]), rec["ticket"]):
        with contextlib.suppress(OSError):
            os.rmdir(rec["bound"])


def note_bound(root: Path, session: str, tid: str | None) -> None:
    """orch, outside, bound the session on this hidden ticket to ticket tid; None: to none any more."""
    from orch import config

    if tid is not None:
        config._write_private(_bound_dir(root, session) / "ticket.json", {"ticket": tid})
        return
    with contextlib.suppress(FileNotFoundError, NotADirectoryError, Refused):  # Refused: no orch home in use
        (_bound_dir(root, session) / "ticket.json").unlink()


def noted(root: Path, session: str) -> str | None:
    """The ticket noted for this session, for orch outside the sandbox."""
    with contextlib.suppress(Refused):
        return _noted(_bound_dir(root, session))
    return None


def _noted(d: Path) -> str | None:
    try:
        got = json.loads((d / "ticket.json").read_bytes())
    except (OSError, ValueError):
        return None
    tid = got.get("ticket") if isinstance(got, dict) else None
    return tid if isinstance(tid, str) else None


def ticket_key(root: Path, tid: str) -> str:
    """The ticket's number (WEB-12) as it was before a limited helper could write the ticket: noted at its
    first limited start, or when a limited session is bound to it. Folders all workspaces share are opened by
    it, so a number that is not of this workspace is noted as none (""), for good."""
    from orch import addons, config, tickets

    p, top = addons.home() / "sandbox-keys.json", config._perm_key(root)
    with config._writing(p.with_name(".sandbox-keys.lock"), p):
        try:
            doc = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            mine = doc.get(top, {})
            key = mine.get(tid)
        except (OSError, ValueError, AttributeError):  # never read as a first start, which would note anew
            raise Refused(
                f"{p} cannot be read, so orch does not know which folders belong to the ticket. Close the "
                "program that holds it, or repair the file by hand."
            ) from None
        if not isinstance(key, str):
            key = str(tickets.load(root, tid).get("key") or "")
            code = config.workspace_code(root)
            if not code or not re.fullmatch(re.escape(code) + "-[1-9][0-9]{0,8}", key, re.I):
                key = ""
            config._write_private(p, {**doc, top: {**mine, tid: key}})
    return key


def own_tickets(root: Path, rec: dict) -> list[str]:
    """The run's ticket; for a session also the one it is bound to, while it holds that ticket's claim."""
    from orch import sessions

    tid = _noted(Path(rec["bound"])) if isinstance(rec.get("bound"), str) else None
    with contextlib.suppress(Refused, OSError, ValueError):
        if tid is not None and sessions._claim_of(root, tid, rec["ticket"]) is not None:
            return [rec["ticket"], tid]
    return [rec["ticket"]]


# ------------------------------------------------------------------ who calls


def verify(token: str) -> dict | None:
    """The record of the run this token belongs to, while its helper runs; else None. For what works outside
    the sandbox on a helper's behalf (the proxy, the GitHub sign-in): never trust a run or ticket it names."""
    h = hashlib.sha256(token.strip().encode()).hexdigest()
    rec = next((r for r in _records() if hmac.compare_digest(str(r.get("token_sha256")), h)), None)
    return rec if rec is not None and _alive(rec) else None  # a killed start leaves no usable token


def _by_process(recs: list[dict]) -> dict | None:
    """The run whose helper is an ancestor of this process; its wrapper counts too (between the helper's start
    and the record of its process), but for the wrapper itself."""
    from orch import record_hook, runs

    me = os.getpid()
    known = [(r, k) for k in ("agent_pid", "pid") for r in recs if isinstance(r.get(k), int)]
    known = [(r, k) for r, k in known if k == "agent_pid" or r[k] != me]
    if not known:
        return None
    mine = record_hook._ancestors()
    if mine is None:
        if os.name == "nt":  # only the token and the run's marks tell
            return None
        raise Refused("orch cannot tell which helper this command comes from right now. Run it again.")
    return next((r for r, k in known if r[k] in mine and runs._running(r[k], r.get(f"{k}_started"))), None)


def caller() -> dict | None:
    """The record of the limited run this process belongs to, or None. Refused for a token that is worth
    nothing (its run ended) or that belongs to another run than the process does."""
    path = os.environ.get(TOKEN_ENV)
    recs = _records()
    if not path and not recs:
        return None
    here = _by_process(recs)
    if not path:
        run = os.environ.get("ORCH_RUN")
        return here or next((r for r in recs if run and r.get("run") == run and _alive(r)), None)
    try:
        with open(path, encoding="utf-8") as f:
            rec = verify(f.read(256))
    except (OSError, ValueError):
        rec = None
    if rec is None:
        raise Refused(ENDED)
    if here is not None and here["run"] != rec["run"]:
        raise Refused("That token belongs to another helper run.")
    return here or rec  # the process tree first: its record is the account's own, whatever the token's says


def check_start(root: Path, tid: str | None) -> None:
    """From inside a limited run: no helper with a looser sandbox than its own, on whatever ticket."""
    from orch import sandbox

    rec = caller()
    if rec is not None and sandbox.looser(sandbox.effective(root, tid), than=rec["limits"]):
        raise Refused(
            "No helper started: it would have a looser sandbox than the helper that starts it. Ask the "
            f"person with orch ask {rec['ticket']}."
        )


# ------------------------------------------------------------------ what such a command may do

READ, OWN = "read", "own"  # READ: any ticket, nothing changes. OWN: only the run's ticket.
# (command, sub-command): (kind, the arguments it takes, the ones that name the ticket). Checked against the
# parser by test_runtoken, so a renamed argument cannot slip out of the list.
COMMANDS: dict[tuple[str, str | None], tuple[str, frozenset[str], tuple[str, ...]]] = {
    k: (kind, frozenset(allowed.replace("/", " ").split()), tuple(names.split()))
    for k, (kind, allowed, names) in {
        ("ticket", "show"): (READ, "id", ""),
        ("ticket", "list"): (READ, "status all pinned ext search waiting blocked", ""),
        ("ticket", "tree"): (READ, "id", ""),
        ("ticket", "export"): (READ, "id", ""),
        ("ticket", "artifacts"): (READ, "id", ""),
        ("ticket", "artifacts-dir"): (OWN, "id", "id"),
        ("ticket", "status"): (OWN, "id status summary no_picture", "id"),
        ("ticket", "edit"): (OWN, "id title owner due note done_when texts_stdin if_revision", "id"),
        ("ticket", "summary"): (OWN, "id text", "id"),
        ("ticket", "outcome"): (OWN, "id changed why not_included", "id"),
        ("ticket", "title"): (OWN, "id title description", "id"),
        ("ticket", "tidy"): (
            OWN,
            "id title owner due done_when description estimate_minutes estimate_cost asked_by maybe_same "
            "needs_ok kind",
            "id",
        ),
        ("ticket", "found"): (OWN, "id", "id"),
        ("ticket", "prepared"): (OWN, "id", "id"),
        ("ticket", "kind"): (OWN, "id name", "id"),
        ("ticket", "model"): (OWN, "id name why", "id"),
        ("ticket", "plan"): (OWN, "id goal not_included", "id"),
        ("ticket", "attach"): (OWN, "id name", "id"),
        ("ticket", "wait"): (OWN, "id until on event clear also", "id"),
        ("wait", None): (OWN, "id until on event clear also", "id"),
        ("log", None): (OWN, "id text", "id"),
        ("check", "add"): (OWN, "id text covers", "id"),
        ("check", "edit"): (OWN, "id check text covers if_revision was", "id"),
        ("check", "move"): (OWN, "id check after", "id"),
        ("check", "remove"): (OWN, "id check", "id"),
        ("check", "reopen"): (OWN, "id check", "id"),
        ("check", "start"): (OWN, "id check", "id"),
        ("check", "stop"): (OWN, "id check", "id"),
        ("check", "wont-do"): (OWN, "id check reason", "id"),
        ("check", "record"): (OWN, "id check ran exit_code output", "id"),
        ("check", "note"): (OWN, "id check text", "id"),
        ("check", "done"): (
            OWN,
            "id check evidence command note pr commit url file title role summary proves",
            "id",
        ),
        ("ref", "add"): (OWN, "id target kind title", "id"),
        ("ref", "list"): (READ, "id", ""),
        ("ref", "rm"): (OWN, "id target", "id"),
        ("ref", "set"): (OWN, "id target status", "id"),
        ("ref", "wait"): (OWN, "id targets timeout", "id"),
        # a question for the person, a command card included: only their click runs it
        ("ask", None): (
            OWN,
            "id text option recommend because if_wait fact idea due said take_back in_conversation preview "
            "scope kind action check draft link plan choose run changes undo login then why need ok suggest "
            "before ref describe group after file ci_shots open merge release folder address",
            "id",
        ),
        ("review", "wait"): (OWN, "ticket question timeout", "ticket"),
        ("copy", "make"): (OWN, "ticket project", "ticket"),
        ("copy", "update"): (OWN, "ticket", "ticket"),
        ("lock", "take"): (OWN, "name ticket hold wait", "ticket"),
        ("lock", "free"): (OWN, "name ticket", "ticket"),
        ("lock", "list"): (READ, "", ""),
        # the run's own hooks and its reading of new input
        ("run", "input"): (OWN, "ticket", "ticket"),
        ("run", "event"): (OWN, "ticket kind run session_id", "ticket"),
        ("run", "session"): (OWN, "ticket/agent", "ticket"),
        ("run", "done"): (OWN, "ticket", "ticket"),
        ("run", "release"): (OWN, "ticket run", "ticket"),
        ("run", "status"): (READ, "ticket", ""),
        ("run", "list"): (READ, "", ""),
        ("config", "get"): (READ, "key ticket", ""),
        ("config", "set"): (OWN, "key value ticket", "ticket"),  # the sandbox of its own ticket only: guard
        ("needs", None): (READ, "parked", ""),
        ("status", None): (READ, "", ""),
        ("counts", None): (READ, "", ""),
        ("changes", None): (READ, "since", ""),
        ("activity", None): (READ, "since ticket", ""),
        ("work-check", None): (READ, "", ""),
        ("rules", "show"): (READ, "", ""),
        ("skill", "list"): (READ, "", ""),
        ("skill", "show"): (READ, "name", ""),
        ("skill", "check"): (READ, "names path", ""),
        ("tools", "list"): (READ, "", ""),
    }.items()
}
_WORDS = frozenset(c for c, _ in COMMANDS)
_NOW: dict | None = None  # the run the command of this process comes from (set by enter, read by guard)


def _no(rec: dict, what: str) -> Refused:
    return Refused(
        f"{what} This helper works with the sandbox on: its orch commands are for its own ticket only. "
        f'Write it on the ticket (orch log {rec["ticket"]} "<text>") or ask the person (orch ask '
        f"{rec['ticket']} ...)."
    )


def enter(root: Path, argv: list[str], addon: bool = False) -> None:
    """Before anything of a command runs (cli._main), an add-on's command included (addon: not
    even from a test folder, for an add-on may read the workspace from words of its own)."""
    global _NOW
    _NOW = rec = caller()
    if rec is None:
        return
    from orch import renew, resident

    os.environ.update(ORCH_RUN=rec["run"], ORCH_TICKET=rec["ticket"], ORCH_AGENT=rec["agent"])
    for k in (renew.GRANT_ENV, renew.GRANT_ENV + "_FD", renew.TOKEN_ENV, renew.TOKEN_ENV + "_FD"):
        os.environ.pop(k, None)
    os.environ[resident.OFF] = "1"  # the workspace's permanent process is never a child of a limited run
    if str(Path(root).resolve()) != rec["root"]:
        if not addon and _test_folder(Path(root)):
            _NOW = None
            return
        raise _no(rec, f"{root} is not the workspace of this run.")
    if argv in ([], ["-h"], ["--help"], ["--version"]):
        return
    if argv[0] not in _WORDS:
        raise _no(rec, f"orch {argv[0][:40]} is not for a helper.")


def guard(root: Path, args) -> None:
    """The parsed command (cli.run): listed, with listed arguments only, on the run's own ticket."""
    rec = _NOW
    if rec is None:
        return
    from orch import chat, sandbox, tickets

    if rec.get("chat") is True:  # as noted outside: a helper can write "general" into its own ticket
        if not chat.is_helper(root):
            raise _no(rec, "orch cannot tell which run this is.")
        return  # the Chat helper has a list of its own, checked just before (chat.guard)
    cmd, sub = getattr(args, "cmd", None), getattr(args, "sub", None)
    said = f"orch {cmd}" + (f" {sub}" if sub else "")
    entry = COMMANDS.get((cmd, sub))
    if entry is None:
        raise _no(rec, f"{said} is not for a helper.")
    kind, allowed, names = entry
    used = chat._given(args, cmd, sub)
    by = getattr(args, "by", None)
    if by is not None and by != f"agent:{rec['agent']}":
        raise _no(rec, "Leave --by out: orch notes which helper this is.")
    if more := sorted(used - allowed - {"by"}):
        raise _no(rec, f"{said} with {', '.join(more)} is not for a helper.")
    if kind == OWN:
        own = own_tickets(root, rec)
        for name in names:
            v = getattr(args, name, None)
            for ref in v if isinstance(v, list) else [v]:
                if ref is not None and tickets.resolve(root, ref) not in own:
                    raise _no(rec, f"{ref} is not the ticket of this run.")
    if (cmd, sub) == ("config", "set") and (args.key not in sandbox.TICKET_KEYS or not args.ticket):
        raise _no(rec, "Settings are the person's.")
    if getattr(args, "run", None) not in (None, rec["run"]) and cmd == "run":
        raise _no(rec, "That is another run.")
