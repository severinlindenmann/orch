"""Sessions without a ticket (ORCH-364, draft D): empty helper, chat helper, plain terminal, Manager.

One start path for all four (`orch session new <kind>`, the dashboard's New menu): each lives on a hidden
ticket, so runs, slots, the idle close and `orch run attach` treat it like any helper session.
- chat: the workspace's Chat helper (chat.py, the hidden General ticket), started live when it is not on.
- manager: the Manager's chat (manager.py), started when it is not on.
- empty: a helper with no ticket and no task yet (tickets.ensure_session "empty"). A normal helper for
  slots and the idle close; it works in the workspace folder and waits for the person's first message.
- terminal: a plain terminal (tickets.ensure_session "terminal"): the person's login shell in the workspace
  folder, on orch's own tmux server under the hidden ticket's id (the dashboard's terminal bridge shows it).
  On Windows it runs PowerShell in orch's own terminal host (ORCH-2483, ORCH-2503). No helper and no slot;
  it shows open until it is ended (`orch session end terminal`), which ends the shell. Without a terminal
  host (tmux not installed, a Windows before 1809) it stays a placeholder.
Several empty helpers and plain terminals (ORCH-3976): each is numbered (1, 2, ... up to
tickets.SESSION_MAX), one hidden ticket per number. A New without a number goes to number 1 as before;
another=True opens the lowest number that is not open. The Chat helper and the Manager stay one each.
Binding (ORCH-3976): an open empty helper or plain terminal can be bound to a ticket (`orch session bind`, a
click on the dashboard, or `orch ticket new --bind` from inside the helper). A bound helper holds the ticket's
claim with its own process (so no second helper starts on it, and the claim ends with the session) and is told
to track the work there; a plain terminal only carries the link. Ending the session, or starting it fresh,
ends the binding."""

from __future__ import annotations

import os
import time
from pathlib import Path

from orch import (
    adapters,
    manager,
    runs,
    runs_live,
    runtoken,
    sandbox,
    sessionmode,
    stopstep,
    termserver,
    tickets,
)
from orch.errors import Refused

KINDS = ("empty", "chat", "terminal", "manager")
TITLES = {"empty": "Empty helper", "chat": "Chat helper", "terminal": "Plain terminal", "manager": "Manager"}
NUMBERED = tickets.SESSION_KINDS  # the kinds that come several times (ORCH-3976)
OPENING_SECONDS = 120  # a number picked for a New counts as taken this long while its helper starts


def empty_prompt(ticket: dict, news: str = "") -> str:
    """What a fresh empty helper starts with: no ticket, no task, wait for the person."""
    tid = ticket["id"]
    out = [
        f"You are a helper without a ticket and without a task yet. This hidden ticket ({tid}) is only your "
        "conversation: never add tasks to it, never finish it or move its status.",
        "Read .agents/skills/orch/SKILL.md first. The person talks to you here, in Focus or in a terminal "
        "joined to this session. Answer short and in plain words, in the person's language.",
        "Wait for the person's first message and do what they ask. When it becomes a piece of work, find or "
        "make its ticket first and bind this session to it, then track the steps there: a new one with "
        'orch ticket new "<title>" --bind, one that exists with orch session bind <ticket>. When the person '
        "asks you to make a ticket for this, that is the same: orch ticket new --bind.",
        "Ask before anything the orch skill's ask list names (cannot be undone, costs money, production, "
        "deletes real data, visible outside).",
        f"You start on a small model. When the person's work turns hard here (design, security, several "
        f'parts), move up first: orch ticket model {tid} up --why "<what makes it hard>".',
    ]
    if news:
        out.append("New since you last looked:\n" + news)
    return "\n\n".join(out)[:12000]


def _id(root: Path, kind: str, number: int = 1) -> str | None:
    if kind == "chat":
        return tickets.general_id(root)
    if kind == "manager":
        return tickets.manager_id(root)
    return tickets.session_id(root, kind, number)


def _check(kind: str, number: int | None = None) -> None:
    if kind not in KINDS:
        raise Refused(f"No such session without a ticket: {kind}. Choose one of: {', '.join(KINDS)}.")
    if number is not None and number != 1 and kind not in NUMBERED:
        raise Refused(f"There is only one {TITLES[kind]}: start it without a number.")
    if number is not None and not (isinstance(number, int) and 1 <= number <= tickets.SESSION_MAX):
        raise Refused(f"Sessions are numbered 1 to {tickets.SESSION_MAX}.")


def words(kind: str, number: int | None) -> str:
    """How a command names this session: `empty`, `empty 2` (a next step never sends number 2 to number 1)."""
    return f"{kind} {number}" if number and number > 1 else kind


def _title(kind: str, number: int) -> str:
    return tickets.session_title(kind, number) if kind in NUMBERED else TITLES[kind]


def find(root: Path, ref: str, number: int | None = None) -> tuple[str, int]:
    """(kind, number) of a session named by its kind (and number) or by its hidden ticket's id. Refused when
    the id is no session without a ticket."""
    if ref in KINDS:
        _check(ref, number)
        return ref, number or 1
    try:
        t = tickets.load(root, ref)
    except Exception:  # noqa: BLE001 - not a ticket here
        t = None
    kind = tickets.hidden_kind(t) if isinstance(t, dict) else None
    if kind is None:
        raise Refused(f"No such session without a ticket: {ref}. See them with: orch session list")
    if kind == tickets.SPACE_LEAD:
        raise Refused(
            f"{ref} is the lead helper of a space. Start or stop it with: orch space lead start|stop <space>"
        )
    kind = "chat" if kind == "general" else kind
    return kind, (tickets.session_number(t) if kind in NUMBERED else 1)


def _is_open(root: Path, kind: str, tid: str) -> bool:
    return (not _closed(root, tid)) if kind == "terminal" else runs.snapshot(root, tid).held


def free_number(root: Path, kind: str, first: int = 1) -> int:
    """The lowest number of this kind (from `first`) whose session is not open and not being opened (another
    New, ORCH-3976). Refused when all are taken."""
    taken: set[int] = set()
    at = time.time()
    for t in tickets.sessions_of(root, kind):
        n = tickets.session_number(t)
        opening = runs._ts(t.get("opening_at"))
        if _is_open(root, kind, t["id"]) or (opening is not None and at - opening < OPENING_SECONDS):
            taken.add(n)
    for n in range(first, tickets.SESSION_MAX + 1):
        if n not in taken:
            return n
    raise Refused(
        f"All {tickets.SESSION_MAX} of the {TITLES[kind].lower()}s are open. End one first: "
        f"orch session end {kind} <number>"
    )


def _closed(root: Path, tid: str) -> bool:
    try:
        t = tickets.load(root, tid)
    except Exception:  # noqa: BLE001 - a broken ticket shows as closed
        return True
    return closed(root, t)


def closed(root: Path, t: dict) -> bool:
    """This plain terminal's ticket says it is closed. One that runs a single command (ORCH-7015) is open only
    while that command's terminal is there, so one that died with this computer frees its number by itself."""
    if t.get("closed_at"):
        return True
    at = runs._ts(t.get("opening_at"))
    opening = at is not None and time.time() - at < OPENING_SECONDS
    return bool(t.get("one_command")) and not opening and not shell_on(root, t["id"])


def _login_shell() -> str:
    """The person's own shell ($SHELL, else the account's), an absolute path that runs; else /bin/sh."""
    cands = [os.environ.get("SHELL") or ""]
    try:
        import pwd

        cands.append(pwd.getpwuid(os.getuid()).pw_shell)
    except (ImportError, KeyError, OSError):
        pass
    for c in cands:
        if c and os.path.isabs(c) and os.access(c, os.X_OK):
            return c
    return "/bin/sh"


def _windows_shell() -> list[str]:
    """The plain terminal's shell on Windows: PowerShell 7 when installed, else the Windows PowerShell every
    Windows has, else the command prompt (no profile tricks; the person's own profile loads as usual)."""
    import shutil

    found = shutil.which("pwsh")
    # Windows may look in the current folder first: only an installed one, never a pwsh.exe lying there
    if found and os.path.isabs(found) and Path(found).parent.resolve() != Path.cwd().resolve():
        return [found, "-NoLogo"]
    system = os.environ.get("SystemRoot") or r"C:\Windows"
    ps = os.path.join(system, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if os.path.isfile(ps):
        return [ps, "-NoLogo"]
    return [os.environ.get("COMSPEC") or os.path.join(system, "System32", "cmd.exe")]


def shell_argv() -> list[str]:
    """The program the plain terminal runs: a login shell on a Mac and Linux, PowerShell on Windows."""
    return _windows_shell() if os.name == "nt" else [_login_shell(), "-l"]


def shell_on(root: Path, tid: str) -> bool:
    """The plain terminal's shell runs (its terminal host session is there)."""
    return runs_live.session_exists(root, tid)


def start_shell(root: Path, tid: str) -> bool:
    """Start the plain terminal's shell (in the workspace folder, 200 x 50 like a helper's session) unless it
    runs: tmux on a Mac and Linux, orch's own terminal host on Windows (the same commands, ORCH-2483). False:
    this machine has no terminal host, or it could not start the shell."""
    if not runs_live.tmux_bin():
        return False
    if runs_live.session_exists(root, tid):
        return True
    r = runs_live.tmux(
        root, "new-session", "-d", "-x", "200", "-y", "50", "-s", tid, "-c", str(root),
        "-e", f"ORCH_ROOT={root}", "--", *shell_argv(), server=termserver.ready(root),
    )  # fmt: skip
    return r.returncode == 0


SIGNIN_WINDOW = "sign-in"  # the window name runcard gives a sign-in card's window
CARDRUN_WINDOW = "card-run"  # the window of a card's command run in the terminal (ORCH-3600)
SIGNIN_TITLE = "Sign-in"
COMMAND_TITLE = "Command"


# ORCH-7015 (owner, 1 Jan 2027): a command a person runs from a card or a chat gets a terminal of its own,
# never a window of the plain terminal: with a shared one every page jumped to the newest window, and Enter
# under one card ran another card's command. It is a numbered plain terminal (never number 1, the person's
# own) whose only program is that command's window, so it ends with it.


def reserve_command(root: Path, by: str, ticket: str, use: str) -> str:
    """Hold a terminal for one command of this ticket: its id. use names this command: a number is used again,
    and what belongs to the command before (its runner, a Stop) must never touch the next one."""
    with tickets.locked(root, "pick-terminal"):
        try:
            n = free_number(root, "terminal", first=2)
        except Refused:
            raise Refused("Too many commands wait in a terminal. Finish or cancel one first.") from None
        tid = tickets.ensure_session(root, "terminal", by, n)
        stop_shell(root, tid)  # one that was closed but never ended

        def op(t):
            _reopen(t)
            t.update(one_command=True, opening_at=tickets.now(), bound_to=ticket, command_use=use)

        tickets.apply_op(root, tid, op, by=by)
    return tid


def start_command(root: Path, tid: str, window: str, cwd: str, env: list[str], argv: list[str]) -> str | None:
    """Open the held terminal with argv as its only program (no shell). Its window's id ("" when the terminal
    does not say it), None when it did not start."""
    r = runs_live.tmux(
        root, "new-session", "-d", "-P", "-F", "#{window_id}", "-x", "200", "-y", "50", "-s", tid,
        "-n", window, "-c", cwd, *env, "--", *argv, server=termserver.ready(root),
    )  # fmt: skip
    if r.returncode != 0:
        return None
    tickets.apply_op(root, tid, lambda t: t.pop("opening_at", None), by="orch")
    return str(getattr(r, "stdout", "") or "").strip()


def end_command(root: Path, tid: str | None, use: str, *, kill: bool = False) -> bool:
    """The command of this terminal is over: its number is free. kill: also end the terminal when it still
    runs (its program is told and stops the command). Only ever the terminal of this use."""
    try:
        t = tickets.load(root, tid)
    except Exception:  # noqa: BLE001 - no such terminal
        return False
    if not t.get("one_command") or tickets.hidden_kind(t) != "terminal" or t.get("command_use") != use:
        return False
    if kill:
        stop_shell(root, t["id"])
    if not t.get("closed_at"):

        def op(x):
            if x.get("command_use") != use:
                return
            x["closed_at"] = tickets.now()
            x.pop("bound_to", None)
            x.pop("opening_at", None)

        tickets.apply_op(root, t["id"], op, by="orch")
    return True


def command_terminal(root: Path, tid, use) -> bool:
    """tid is the open terminal of this use (reserve_command)."""
    try:
        t = tickets.load(root, tid)
    except Exception:  # noqa: BLE001 - no such terminal
        return False
    return bool(use and t.get("one_command")) and t.get("command_use") == use and not closed(root, t)


def _signin_shown(root: Path, tid: str) -> bool:
    """The plain terminal shows a sign-in card's window now (its window in front)."""
    try:
        r = runs_live.tmux(
            root, "display-message", "-p", "-t", runs_live.target(tid), "#{window_name}", timeout=5
        )
    except Exception:  # noqa: BLE001  tmux gone or slow: the plain terminal as usual
        return False
    return r.returncode == 0 and r.stdout.strip() == SIGNIN_WINDOW


def stop_shell(root: Path, tid: str) -> bool:
    """End the plain terminal's shell; True when one was running."""
    if not shell_on(root, tid):
        return False
    return runs_live.tmux(root, "kill-session", "-t", runs_live.target(tid)).returncode == 0


def one(root: Path, kind: str, number: int = 1) -> dict | None:
    """{id, kind, number, title, running, open, bound} of a session without a ticket, None when it was never
    made. bound: {id, key, title} of the ticket it is bound to while it is open (ORCH-3976), else None.
    open: a helper whose session is on, or the plain terminal until it is closed. The plain terminal also
    says whether its shell runs (shell) and, when it does, its tmux session (tmux: {socket, session}, as a
    live run's claim names it)."""
    tid = _id(root, kind, number)
    if tid is None:
        return None
    on = runs.snapshot(root, tid).held if kind != "terminal" else False
    is_open = on if kind != "terminal" else not _closed(root, tid)
    out = {
        "id": tid,
        "kind": kind,
        "number": number,
        "title": _title(kind, number),
        "running": on,
        "open": is_open,
        "bound": bound(root, tid) if kind in NUMBERED and is_open else None,
    }
    if on:  # the tool it runs on (ORCH-3976: each helper may run on its own)
        out["agent"] = (runs.read(root, tid) or {}).get("agent")
    if kind == "terminal":
        sh = is_open and shell_on(root, tid)
        out["shell"] = sh
        if sh:
            out["tmux"] = {"socket": termserver.where(root, tid), "session": tid}
            if tickets.load(root, tid).get("one_command"):  # ORCH-7015: a card's or chat's own terminal
                out["title"], out["command"] = COMMAND_TITLE, True
            if _signin_shown(root, tid):  # a sign-in card's window is in front (ORCH-865)
                out["title"], out["signin"] = SIGNIN_TITLE, True
    if kind != "terminal":  # the model it starts on (or runs on): the New menu's Runs on row (ORCH-1660)
        out["model"] = start_model(root, tid)
    if kind in sessionmode.KINDS:
        out["permissions"] = _mode_row(root, kind, tid if on else None, out.get("agent"))
    return out


def _running_mode(root: Path, tid: str) -> str | None:
    rec = runs.read(root, tid) or {}
    v = rec.get("permissions")
    return v if v in sessionmode.RANK else None


def _mode_row(root: Path, kind: str, running_tid: str | None, agent: str | None = None) -> dict:
    """ORCH-818: the Start choice's modes for this kind, and the mode the running session has (the pane
    header shows it in words), in the words of the tool it runs on. Never fails a listing: a tool orch cannot
    load shows no choices."""
    try:
        name = agent or adapters.chosen(root)
        row = sessionmode.offer(root, kind, name)
    except Exception:  # noqa: BLE001 - no tool here: nothing to choose
        return {"current": None, "label": None, "choices": [], "full_warned": False, "running": None}
    run = _running_mode(root, running_tid) if running_tid else None
    row["running"] = run
    row["running_label"] = sessionmode.label(name, run, root) if run else None
    return row


def start_model(root: Path, tid: str) -> str | None:
    """The model a helper without a ticket starts on (or runs on), read only: the New menu shows it and
    preselects it (ORCH-710, ORCH-1660). None when its ticket cannot be read."""
    try:
        return tickets.next_model(tickets.load(root, tid))
    except Exception:  # noqa: BLE001 - a broken ticket shows no model
        return None


def listing(root: Path) -> list[dict]:
    """Every session without a ticket that was made, in the New menu's order, numbered ones by number.
    One read-only pass: the ticket files are looked at once, not once per kind and per id (ORCH-5299)."""
    from orch import ticketindex

    out = []
    with ticketindex.reuse():
        for k in KINDS:
            nums = [tickets.session_number(t) for t in tickets.sessions_of(root, k)] if k in NUMBERED else [1]
            out += [s for n in nums if (s := one(root, k, n)) is not None]
    return out


def new(
    root: Path,
    kind: str,
    by: str,
    model: str | None = None,
    mode: str | None = None,
    person: bool = False,
    agent: str | None = None,
    number: int | None = None,
    another: bool = False,
) -> dict:
    """Start (or go to) the session without a ticket of this kind: {id, kind, number, title, running, open,
    started, notes}. Already on: nothing new starts (started False). model: the person's pick (haiku, sonnet,
    opus, fable), set before it starts (ORCH-710); agent: the tool it starts on (a name from `orch agents`)
    instead of the workspace's usual one (ORCH-1660). One already running keeps its tool and model.
    number: which empty helper or plain terminal (1 when not given); another: a new one, the lowest number
    that is not open (ORCH-3976).
    mode (ORCH-818): the permission mode to start in (sessionmode.MODES), remembered for this kind; refused
    above what the workspace allows, and above the kind's current mode unless person (the signed-in grant).
    A session that is on in another mode ends and continues the same conversation in the new one."""
    _check(kind, number)
    if another and kind not in NUMBERED:
        raise Refused(f"There is only one {TITLES[kind]}: start it without --another.")
    if another and number is not None:
        raise Refused("Give a number or ask for another one, not both.")
    if (model or agent) and kind == "terminal":
        raise Refused("A plain terminal runs no helper, so it has no tool or model. Start it without them.")
    if agent:
        adapters.load(agent, root)  # refuses a tool nobody knows, before anything starts
    if mode is not None and kind not in sessionmode.KINDS:
        raise Refused(f"The {TITLES[kind]} runs no helper, so it has no permission mode.")
    notes: list[str] = []
    started = False
    # a mode the workspace refuses is refused before a number is held for this New
    chosen = sessionmode.resolve(root, kind, mode, person) if mode is not None else None
    fresh = False  # a terminal made or opened again by this New
    if kind in NUMBERED:
        number, tid, fresh = _reserve(root, kind, by, number, another)
    else:
        number, tid = 1, _id(root, kind)
    if chosen is not None:
        sessionmode.remember(root, kind, chosen)
        if tid and runs.snapshot(root, tid).held:
            name = (runs.read(root, tid) or {}).get("agent") or adapters.chosen(root)
            want = sessionmode.tool_mode(name, chosen, root)
            if _running_mode(root, tid) != want:  # restart in the new mode, same conversation
                runs_live.stop(root, tid)
                notes.append(f"The {_title(kind, number)} goes on in {sessionmode.label(name, want, root)}.")
    if kind == "manager":
        tid = tickets.ensure_manager(root, by)
        if model and not runs.snapshot(root, tid).held and model != start_model(root, tid):
            tickets.set_model(root, tid, model, by)
        d = manager.start(root, by, agent=agent)
        started, notes = bool(d.get("started")), notes + list(d.get("notes") or [])
    elif kind == "terminal":
        assert tid is not None
        started = fresh or _closed(root, tid)
        if _closed(root, tid):
            tickets.apply_op(root, tid, _reopen, by=by)
        if not shell_on(root, tid):  # also after a restart of this computer: the shell comes back
            started = start_shell(root, tid) or started
    else:
        tid = tickets.ensure_general(root, by) if kind == "chat" else tid
        assert tid is not None
        on = runs.snapshot(root, tid).held
        # the pick is for the start; a running one keeps its model (its pane's model line switches it)
        if model and not on and model != start_model(root, tid):
            tickets.set_model(root, tid, model, by)
        if not on:
            try:
                r = runs.start(root, tid, by, mode="live", agent=agent)
            finally:
                if kind == "empty":
                    _opened(root, tid, by)
            started, notes = True, notes + list(r.get("notes") or [])
            if kind == "empty":
                notes += _rebind(root, tid, by)
    return {**(one(root, kind, number) or {}), "started": started, "notes": notes}


def _reopen(t: dict) -> None:
    t.pop("closed_at", None)
    t.pop("opening_at", None)
    t.pop("bound_to", None)  # a terminal opened again starts without a ticket
    t.pop("one_command", None)


def _opened(root: Path, tid: str, by: str) -> None:
    """The start is over (it runs, or it failed): the number is no longer held for it."""
    try:
        tickets.apply_op(root, tid, lambda t: t.pop("opening_at", None), by=by)
    except Exception:  # noqa: BLE001 - the hold ends by itself after OPENING_SECONDS
        pass


def _reserve(root: Path, kind: str, by: str, number: int | None, another: bool) -> tuple[int, str, bool]:
    """(number, hidden id, fresh) of the empty helper or plain terminal this New is for, made when needed.
    another: the lowest free number, picked and held under one lock so two News at once get two numbers (a
    terminal is open from here on; an empty helper's number is held while it starts). fresh: a terminal this
    call made or opened again."""
    if not another:
        n = number or 1
        made = tickets.session_id(root, kind, n) is None
        return n, tickets.ensure_session(root, kind, by, n), made
    with tickets.locked(root, f"pick-{kind}"):
        n = free_number(root, kind)
        tid = tickets.ensure_session(root, kind, by, n)
        if kind == "terminal":
            tickets.apply_op(root, tid, _reopen, by=by)
        else:
            tickets.apply_op(root, tid, lambda t: t.__setitem__("opening_at", tickets.now()), by=by)
    return n, tid, True


def close(root: Path, kind: str, by: str, number: int | None = None) -> dict:
    """End the session without a ticket of this kind: a helper's session stops (its conversation is kept,
    the next New resumes it); the plain terminal closes and its shell ends. Its binding to a ticket ends
    (ORCH-3976). Not there or not on: nothing happens."""
    _check(kind, number)
    number = number or 1
    tid = _id(root, kind, number)
    closed = False
    if tid and kind in NUMBERED:
        unbind(root, tid, by)
    if tid and kind == "terminal":
        if not _closed(root, tid):
            tickets.apply_op(root, tid, lambda t: t.__setitem__("closed_at", tickets.now()), by=by)
            closed = True
        closed = stop_shell(root, tid) or closed
    elif tid and runs.snapshot(root, tid).held:
        closed = bool(runs_live.stop(root, tid, hold=True))
    gone = {"kind": kind, "number": number, "title": _title(kind, number)}
    return {**(one(root, kind, number) or gone), "closed": closed}


def kept(root: Path, kind: str, number: int | None = None) -> bool:
    """A conversation of this session is in its History (a tool that keeps none leaves it empty)."""
    tid = _id(root, kind, number or 1)
    return bool(tid and tickets.load(root, tid).get("sessions"))


def interrupt(root: Path, kind: str, number: int | None = None) -> dict:
    """Stop only the current step of the session without a ticket of this kind (`orch session stop`,
    ORCH-817): the session stays open. A plain terminal has no step to stop."""
    _check(kind, number)
    if kind == "terminal":
        raise Refused(
            f"A plain terminal has no step to stop. End it with: orch session end {words(kind, number)}"
        )
    number = number or 1
    tid = _id(root, kind, number)
    done = stopstep.stop(root, tid) if tid and runs.snapshot(root, tid).held else None
    gone = {"kind": kind, "number": number, "title": _title(kind, number)}
    return {**(one(root, kind, number) or gone), "interrupted": bool(done), "ended": done == "ended"}


# ---------------------------------------------------------------- binding to a ticket (ORCH-3976)


def _claim_of(root: Path, tid: str, hidden: str) -> dict | None:
    """The claim on ticket tid that the session on hidden holds, alive; None otherwise."""
    rec = runs.read(root, tid)
    if rec and rec.get("via_session") == hidden and runs.snapshot(root, rec=rec).alive:
        return rec
    return None


def bound(root: Path, hidden: str) -> dict | None:
    """{id, key, title} of the ticket the session on this hidden ticket is bound to, None when it is not. A
    helper's binding holds only while its claim on the ticket does (a session that died is bound to nothing);
    a plain terminal's while the terminal is open."""
    try:
        h = tickets.load(root, hidden)
        tid = runtoken.noted(root, hidden) or h.get("bound_to")
        if not isinstance(tid, str):
            return None
        if h.get("session") == "empty" and _claim_of(root, tid, hidden) is None:
            return None
        t = tickets.load(root, tid)
    except Exception:  # noqa: BLE001 - a ticket that is gone binds nothing
        return None
    return {"id": tid, "key": t.get("key") or "", "title": t.get("title") or ""}


def _bind_text(t: dict, hidden: str) -> str:
    from orch.runs_prompt import _title_text

    ref = t.get("key") or t["id"]
    return (
        f"This session is now bound to ticket {ref}{_title_text(t)}\nWork on it there: read it "
        f"(orch ticket show {ref}), add its steps and record evidence on {ref} as the orch skill says "
        f"(orch check add {ref} ..., orch check done {ref} ...), and end with orch ticket summary {ref} and "
        f"orch ticket status {ref} done. Always name {ref} in orch commands. This hidden ticket ({hidden}) "
        "stays only your conversation."
    )


def bind(root: Path, kind: str, number: int | None, ticket: str, by: str) -> dict:
    """Bind the open empty helper or plain terminal (kind, number) to a ticket. A helper takes the ticket's
    claim with its own process (refused while another helper works on it; it ends with the session), the
    ticket keeps its conversation for later, and the helper is told to work there. A plain terminal only
    carries the link. Bound to another ticket before: that binding ends. {session..., bound, changed}."""
    _check(kind, number)
    if kind not in NUMBERED:
        raise Refused(
            f"The {TITLES[kind]} is not bound to a ticket. Bind an empty helper or a plain terminal."
        )
    number = number or 1
    hidden = _id(root, kind, number)
    name = _title(kind, number)
    if hidden is None or not _is_open(root, kind, hidden):
        raise Refused(f"The {name} is not open. Open it first: orch session new {words(kind, number)}")
    tid = tickets.resolve(root, ticket)
    t = tickets.load(root, tid)
    if tickets.is_hidden(t):
        raise Refused("A session can only be bound to a ticket, not to the Chat, the Manager or a session.")
    if t.get("status") in ("done", "dropped"):
        raise Refused(f"{t.get('key') or tid} is finished. Bind the session to an open ticket.")
    cur = bound(root, hidden)
    if cur and cur["id"] == tid:
        return {**(one(root, kind, number) or {}), "changed": False}
    limited = False
    if kind == "empty":
        # the helper writes this record: only process numbers orch noted are taken over
        named = runs.read(root, hidden) or {}
        rec = runtoken.with_processes(root, hidden, named)
        if runtoken.unnoted(named, rec):
            raise Refused(
                f"The {name} began before orch noted its process. End it, open it again, then bind it."
            )
        if not isinstance(rec.get("pid"), int) or not runs.snapshot(root, rec=rec).alive:
            raise Refused(f"The {name} is still starting. Bind it once it runs.")
        agent = str(rec.get("agent") or adapters.chosen(root))
        sandbox.check_bind(root, rec.get("run"), tid, name)  # ORCH-4379
        off = sandbox.effective(root, hidden)["mode"] == "off"
        limited = not off or runtoken.limits_of(rec.get("run")) is not None
        if limited:  # from here on it can write the ticket's file
            runtoken.ticket_key(root, tid)
        # one atomic claim: refused (Busy) while another helper works on the ticket
        try:
            claim = runs.claim(
                root, tid, by, agent, "oneshot", pid=rec["pid"], hand=True, reason=f"bound to the {name}"
            )
        except runs.Busy:
            raise Refused(
                f"A helper works on {t.get('key') or tid} already, so the {name} cannot be bound to it."
            ) from None
        try:
            runs.set_process_fields(
                root, tid, claim["run"], via_session=hidden,
                agent_pid=rec.get("agent_pid"), agent_pid_started=rec.get("agent_pid_started"),
            )  # fmt: skip
        except BaseException:  # never a claim nobody can name as this session's
            runs.release(root, tid, claim["run"])
            raise
        # the ticket keeps the conversation to continue it later; a limited helper writes this record itself
        # and could name any conversation there
        if isinstance(rec.get("session"), str) and not limited:
            try:
                tickets.record_session(root, tid, agent, rec["session"], runs.host())
            except Exception:  # noqa: BLE001 - an extra; the binding stands without it
                pass
    if cur:
        _end_binding(root, hidden, cur["id"], by)
    # a limited session gets the right to the ticket from this note alone, never from bound_to
    runtoken.note_bound(root, hidden, tid if limited else None)
    tickets.apply_op(root, hidden, lambda h: h.__setitem__("bound_to", tid), by=by)
    key = t.get("key") or tid

    def line(x: dict) -> None:
        tickets.add_history(x, by, f"The {name} is bound to this ticket")

    tickets.apply_op(root, tid, line, by=by)
    notes = []
    if kind == "empty":
        try:
            runs_live.send(root, hidden, by, _bind_text(t, hidden), kind="event")
        except Exception:  # noqa: BLE001 - bound all the same; the person tells the helper
            notes.append(f"The {name} could not be told; tell it to work on {key}.")
    return {**(one(root, kind, number) or {}), "changed": True, "notes": notes}


def _end_binding(root: Path, hidden: str, tid: str, by: str) -> None:
    """The session on hidden lets go of ticket tid: its claim there ends (only its own)."""
    rec = runs.read(root, tid)
    if rec and rec.get("via_session") == hidden:
        runs.release(root, tid, rec["run"])


def unbind(root: Path, hidden: str, by: str) -> str | None:
    """End the binding of the session on this hidden ticket (its end, or `orch session unbind`): the claim it
    holds on the ticket ends. The id of the ticket it was bound to, None when it was not."""
    try:
        tid = runtoken.noted(root, hidden) or tickets.load(root, hidden).get("bound_to")
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(tid, str):
        return None
    runtoken.note_bound(root, hidden, None)
    _end_binding(root, hidden, tid, by)
    tickets.apply_op(root, hidden, lambda h: h.pop("bound_to", None), by=by)
    return tid


def _rebind(root: Path, hidden: str, by: str) -> list[str]:
    """After a new start of the empty helper on hidden (a new permission mode, or after it ended by itself):
    still bound to an open ticket whose claim it lost, it takes the claim again with its new process; when
    another helper took the ticket meanwhile, the binding ends. A limited helper is bound again only to the
    ticket noted outside its reach."""
    try:
        h = tickets.load(root, hidden)
    except Exception:  # noqa: BLE001
        return []
    tid = runtoken.noted(root, hidden)
    if tid is None and sandbox.effective(root, hidden)["mode"] == "off":
        tid = h.get("bound_to")
    if not isinstance(tid, str) or _claim_of(root, tid, hidden) is not None:
        return []
    try:  # its old claim is dead, so bind() sees no binding and takes the claim again
        bind(root, "empty", tickets.session_number(h), tid, by)
    except Exception as e:  # noqa: BLE001 - busy, finished or gone: it starts without a ticket
        runtoken.note_bound(root, hidden, None)
        tickets.apply_op(root, hidden, lambda x: x.pop("bound_to", None), by=by)
        return [f"It starts without a ticket: {e}"]
    return []


def binding_of_caller(root: Path) -> tuple[str, int] | None:
    """(kind, number) of the empty helper this command runs inside (its ORCH_TICKET is that session's hidden
    ticket), None elsewhere: `orch ticket new --bind` and `orch session bind` with no session given."""
    hidden = os.environ.get("ORCH_TICKET") or ""
    if not hidden.startswith("t_"):
        return None
    try:
        t = tickets.load(root, hidden)
    except Exception:  # noqa: BLE001
        return None
    if t.get("session") != "empty" or tickets.hidden_kind(t) != "empty":
        return None
    return "empty", tickets.session_number(t)
