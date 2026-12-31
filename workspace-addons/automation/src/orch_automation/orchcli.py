"""Calls to the orch CLI (`$ORCH_BIN`, else `orch`) with --json. The scheduler touches tickets only through it."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
from pathlib import Path


def _orch_cmd() -> list[str]:
    """How orch is started: this Python's own orch where the launcher must not be (orch.exe on Windows, or no orch
    on the PATH; orch.procs.orch_cmd, ORCH-2138), else `$ORCH_BIN` / `orch` as before."""
    try:
        from orch import procs
    except ImportError:  # no orch in this Python (the add-on's own test env)
        return [os.environ.get("ORCH_BIN") or "orch"]
    return procs.orch_cmd()


BY = "agent:automation"
ID_RE = re.compile(r"^t_[a-z0-9]{6,16}$")


# `orch run start` waits up to 150 s for the copies lock (core: worktrees.LOCK_WAIT) and then says in its own
# words why it did not start. The limit here is above that, so the person reads orch's reason, not
# "TimeoutExpired" (ORCH-3072).
RUN_START_TIMEOUT = 180


def _run(*args, **kwargs):
    """subprocess.run, looked up at each call: tests patch this (or this module's subprocess), never the global.
    Windows: core's run_within, whose timeout also ends the real Python behind the venv launcher (plain
    subprocess.run ends only the launcher, waits on, and the orch call given up on could still start a run)."""
    if os.name == "nt":
        try:
            from orch import procs
        except ImportError:  # no orch in this Python (the add-on's own test env)
            procs = None
        if procs is not None:
            return procs.run_within(*args, **kwargs)
    return subprocess.run(*args, check=False, **kwargs)


# commands answered without a new process: in this one, by the permanent one (tests count them)
READS = {"here": 0, "resident": 0}
# commands that change nothing; every other one counts in CHANGES, so a pass reads its tickets again only after it
# changed something itself (loop.Scheduler.rows, ORCH-5741)
_ONLY_READ = {("ticket", "list"), ("ticket", "show"), ("run", "status"), ("addon", "list"), ("chat", "id")}
CHANGES = 0
_REFUSED = threading.local()  # core's own words for the last refused write of this thread (#1771)


def refusal(default: str) -> str:
    """Core's reason for the last refused set_ext / ext_unset of this thread (for example "This ticket is closed, so
    the agent can't change it."), else `default`: the person reads the real reason, not a blind "try again".
    A schema check's raw words ("ext.automation: {...} should not be valid under ...") are no reason a person can
    act on: `default` then (ORCH-3598, R8.4)."""
    error = getattr(_REFUSED, "error", None)
    return default if not error or error.startswith("ext.") else error


def call(root: Path, *args: str, by: bool | str = True, stdin: str | None = None, timeout: int = 120):
    """Run `orch <args> --json`. Returns parsed JSON, or None on failure / no JSON.
    `by`: True = the scheduler (BY), a string = that actor (a person pressing a dashboard button), False = no --by.
    `stdin`: text for orch to read (a ticket's texts with --texts-stdin, ORCH-3417), never shown as an argument."""
    try:
        return _call(root, args, by, stdin, timeout)
    finally:
        if tuple(args[:2]) not in _ONLY_READ:
            _changed()


def _changed() -> None:
    global CHANGES
    CHANGES += 1


def _call(root: Path, args: tuple, by: bool | str, stdin: str | None, timeout: int):
    if by is False and "--" not in args and stdin is None:
        got = _here(root, args)
        if got is not None:
            return got
        answered = _resident(root, args)
        if answered is not None:
            return _value(answered)
    actor = by if isinstance(by, str) else BY
    head = list(args)
    tail = []
    if "--" in head:
        cut = head.index("--")
        head, tail = head[:cut], head[cut:]
    cmd = [*_orch_cmd(), *head, "--json"] + (["--by", actor] if by else []) + tail
    try:
        extra = {"input": stdin} if stdin is not None else {}
        # orch reads and prints UTF-8; without this Windows uses its own code page both ways (ORCH-5450)
        extra |= {"text": True, "encoding": "utf-8", "errors": "replace"}
        p = _run(cmd, cwd=root, capture_output=True, timeout=timeout, **extra)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        _REFUSED.error = _error(p.stdout)
        return None
    try:
        return json.loads(p.stdout)
    except ValueError:
        return None


def _error(out) -> str | None:
    try:
        value = json.loads(out or "")
    except ValueError:
        return None
    error = value.get("error") if isinstance(value, dict) else None
    return " ".join(error.split())[:300] if isinstance(error, str) and error.strip() else None


def _here(root: Path, args):
    """A read the core answers in this process (orch.reads.answer, no worker) when ORCH_BIN is this very orch:
    the parsed JSON, or None to start the command as before (a write, a long wait, a test's fake orch, an older
    core, a read the core does not answer here or a refusal). One process per read was most of the machine
    load with many helpers (ORCH-634)."""
    reads = _core_reads(root)
    if reads is None:
        return None
    try:
        value = reads.answer(Path(root), [*args, "--json"])
    except Exception:  # noqa: BLE001 - NotHere, Refused or anything else: the command gets its chance
        return None
    READS["here"] += 1
    return value


def _core_reads(root: Path):
    """The core's reads module when ORCH_BIN is this very orch, else None."""
    try:
        from orch import procs, reads
    except ImportError:
        return None
    if not (hasattr(reads, "answer") and hasattr(reads, "same_orch")):
        return None
    try:
        cmd = _orch_cmd()
        same = cmd == procs.orch_python_argv() or reads.same_orch(_launcher(root, cmd[0]))
    except Exception:  # noqa: BLE001 - cannot tell: the command
        return None
    return reads if same else None


def _resident(root: Path, args, **how) -> tuple[int, str] | None:
    """One of the commands every round asks again (core's resident.POLLS: the relay inbox, the pickups ...), run
    by the workspace's one permanent process instead of a new process each (ORCH-4725): (exit code, stdout), or
    None to start the command as before (it does not run or could not take it, a test's fake orch, an older
    core)."""
    try:
        from orch import procs, resident
    except ImportError:
        return None
    argv = [*args, "--json"]
    try:
        cmd = _orch_cmd()
        if not resident.is_poll(argv):
            return None
        if cmd != procs.orch_python_argv() and not _same_orch(root, cmd[0]):
            return None
        got = resident.ask(Path(root), argv, **{"timeout": 120.0, **how})
    except Exception:  # noqa: BLE001 - whatever went wrong, the command gets its chance
        return None
    if got is not None:
        READS["resident"] += 1
    return got


def _same_orch(root: Path, orch_bin: str) -> bool:
    from orch import reads

    return hasattr(reads, "same_orch") and reads.same_orch(_launcher(root, orch_bin))


def _value(answered: tuple[int, str]):
    """The JSON of an answered command, None when it failed (as `call` for a command it started)."""
    code, out = answered
    if code != 0:
        _REFUSED.error = _error(out)
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


def _launcher(root: Path, orch_bin: str) -> str | None:
    """The file `orch_bin` runs as the command starts it (cwd=root): a bare name through PATH, a relative path
    from the workspace."""
    if os.sep not in orch_bin and (os.altsep is None or os.altsep not in orch_bin):
        return shutil.which(orch_bin)
    return str(Path(root) / orch_bin)


def log(root: Path, tid: str, text: str) -> None:
    call(root, "log", tid, text)


def _good(t) -> bool:
    return (
        isinstance(t, dict)
        and isinstance(t.get("id"), str)
        and bool(ID_RE.match(t["id"]) and t.get("status"))
    )


def _listed(root: Path, *flags: str) -> list[dict]:
    data = call(root, "ticket", "list", *flags, by=False)
    items = data.get("tickets", []) if isinstance(data, dict) else data
    return [t for t in items if _good(t)] if isinstance(items, list) else []


def tickets(root: Path) -> list[dict]:
    """`orch ticket list --all --json` (a list, or {"tickets": [...]}); only well-formed tickets, done ones too.
    Every ticket with its whole history (105 MB at 10,000 tickets): for a person's command or page, never for a
    loop (loop_tickets) and never to find one ticket (ticket)."""
    return _listed(root, "--all")


def loop_tickets(root: Path) -> list[dict]:
    """What a scheduler pass needs: every ticket that is not finished, and the finished ones with this add-on's
    data (a repeat goes on after its ticket was finished). ORCH-5741: a pass read every ticket six times."""
    with _one_look():
        rows = _listed(root)
        mine = _listed(root, "--all", "--ext", "automation")
    seen = {t["id"] for t in rows}
    return rows + [t for t in mine if t["id"] not in seen]


def _one_look():
    """Both lists from one look at the ticket files (ORCH-5790)."""
    try:
        from orch import ticketindex

        return ticketindex.reuse()
    except (ImportError, AttributeError):  # no orch in this Python, or an older one
        return contextlib.nullcontext()


def line_stands(root: Path) -> bool:
    """Core is sure that no start in the line for a free helper place could go now (ORCH-5790); False also when
    it cannot be asked in this process."""
    reads = _core_reads(root)
    try:
        return reads is not None and hasattr(reads, "line_stands") and reads.line_stands(Path(root)) is True
    except Exception:  # noqa: BLE001 - cannot tell: the command looks
        return False


def ticket_states(root: Path) -> list[dict]:
    """id, key and status of every ticket (startwaits: the finished ticket another one waited on)."""
    reads = _core_reads(root)
    if reads is not None and hasattr(reads, "ticket_states"):
        try:
            return reads.ticket_states(Path(root))
        except Exception:  # noqa: BLE001, S110 - the command gets its chance
            pass
    return tickets(root)


def addon_on(root: Path, name: str) -> bool | None:
    """Is add-on `name` turned on here? None = could not find out."""
    data = call(root, "addon", "list", by=False)
    if not isinstance(data, list):
        return None
    for a in data:
        if isinstance(a, dict) and a.get("name") == name:
            return bool(a.get("active"))
    return False


def is_active(root: Path) -> bool | None:
    """Is this add-on turned on here? None = could not find out (keep running)."""
    with contextlib.suppress(Exception):  # the listing below says what it can
        from orch import addons

        if addons.list_problem(root):  # a damaged add-on list reads as "off": not known (ORCH-5552)
            return None
    return addon_on(root, "automation")


def closed_to_loop(t: dict) -> bool:
    """ORCH-5916: would core refuse the loop's own write because the ticket is closed? Such a refusal is final until a
    person opens the ticket, so the loop does not ask (it would ask again on every pass). As in core: on a done
    ticket the add-on still keeps up its own ext block, on a dropped one nothing. Only for the loop's own passes:
    a person's or helper's command is core's to decide (switching a repeat off works on a closed ticket)."""
    status = t.get("status")
    return status == "dropped" or (
        status == "done" and not isinstance((t.get("ext") or {}).get("automation"), dict)
    )


def take_back(root: Path, t: dict, q: dict, reason: str):
    """The loop's `orch ask <id> --take-back`, or None without asking when the ticket is closed to it. Core lets
    who asked settle its own open question on a closed ticket too (ORCH-4727)."""
    if closed_to_loop(t) and q.get("asked_by") != BY:
        return None
    return call(root, "ask", t["id"], "--take-back", str(q.get("id")), reason)


def set_ext(root: Path, t: dict, remove: tuple = (), by: str | None = None, **changes) -> bool:
    """Write ext.automation (merged with what is there); checked against the ticket revision when it has one."""
    cur = dict((t.get("ext") or {}).get("automation") or {})
    cur.update(changes)
    gone = [k for k in remove if k in cur]
    for k in gone:
        cur.pop(k)
    args = ["ext", "set", t["id"], "automation", json.dumps(cur)]
    if gone:  # core merges with what is there: the whole block, so a removed key stays removed (ORCH-3598)
        args.append("--replace")
    if isinstance(t.get("revision"), int):
        args += ["--if-revision", str(t["revision"])]
    from .syncapproval import record_local

    _REFUSED.error = None
    if call(root, *args, by=by or True) is None:
        return False
    record_local(root, t, cur)
    return True


def ext_unset(root: Path, t: dict, by: str | None = None) -> bool:
    """`orch ext unset <id> automation`: remove the whole entry; checked against the ticket revision when it has one."""
    args = ["ext", "unset", t["id"], "automation"]
    if isinstance(t.get("revision"), int):
        args += ["--if-revision", str(t["revision"])]
    _REFUSED.error = None
    return call(root, *args, by=by or True) is not None


AGENT_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


def _is_chat_ticket(root: Path, tid: str) -> bool:
    st = call(root, "chat", "id", by=False)
    if not isinstance(st, dict):
        return False
    leads = st.get("leads")  # the chat of a Space where a text from a phone waits (ORCH-4228)
    return st.get("ticket") == tid or (isinstance(leads, list) and tid in leads)


def not_allowed_text(t: dict) -> str:
    """Plain words for a repeat that is not allowed on this computer, with the one command a person runs to allow it."""
    from .syncapproval import allow_key

    return (
        "This repeat came by sync and is not allowed on this computer yet. "
        f"To allow it, run: orch automation allow {t.get('key') or t['id']} --key {allow_key(t)}"
    )


def synced_wait_text(t: dict) -> str:
    """Plain words for a time wait that came by sync and so starts nothing here, with the one command to go on."""
    return (
        "The time this ticket waited for is over, but the wait was not set on this computer, so no helper starts "
        f"by itself here. To go on here: orch run start {t.get('key') or t['id']}"
    )


def sync_refusal(root: Path, tid: str) -> str | None:
    """Plain words when sync is on and this ticket's automation block is not approved on this computer, else None."""
    from .syncapproval import allowed, sync_on

    if sync_on(root):  # never the record's presence: removing it must not skip the check
        current = ticket(root, tid)
        # The Chat's hidden ticket is in no ticket list and never carries a synced automation block: only it, by its
        # stored id (core's `orch chat id`, as the Scheduler reads it), is exempt. Any other ticket the lookup does not
        # return (not found, or the list failed) stays refused: fail closed.
        if current is None and not _is_chat_ticket(root, tid):
            return "This synced automation needs local approval."
        if current is not None and not allowed(root, current):
            return not_allowed_text(current)
    return None


NO_HELPER = "No helper is set yet. Choose one in Settings, Helper."


def run_start(
    root: Path,
    tid: str,
    text: str | None = None,
    agent: str | None = None,
    by: str | None = None,
    mode: str | None = "oneshot",
) -> dict:
    """`orch run start <tid> --by agent:automation`: all of resume / fresh / busy is decided inside core.
    mode None lets core choose (a live session the person can open when the machine can).
    Returns {"result": "started", "run", "log"} | {"result": "pending"} (ticket busy, text queued;
    "line": True when it waits in line for a free place)
    | {"result": "failed", "reason": plain words}."""
    refused = sync_refusal(root, tid)
    if refused:
        return {"result": "failed", "reason": refused}
    cmd = [*_orch_cmd(), "run", "start", tid, "--json", "--by", by or BY]
    if mode:
        cmd += ["--mode", mode]
    if agent and AGENT_RE.match(agent):  # only a name; core refuses one it does not know
        cmd += ["--agent", agent]
    if text:
        cmd += ["--text", text]
    try:
        p = _run(
            cmd, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=RUN_START_TIMEOUT,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"result": "failed", "reason": f"orch could not be run ({e.__class__.__name__})"}
    finally:
        _changed()
    try:
        data = json.loads(p.stdout)
    except ValueError:
        data = None
    if p.returncode == 0 and isinstance(data, dict):
        return {"result": "started", "run": data.get("run"), "log": data.get("log")}
    if isinstance(data, dict) and data.get("pending") is True:
        # held or limit: no helper works on it, core starts it from the line by itself later
        return {"result": "pending", **({"line": True} if data.get("held") or data.get("limit") else {})}
    reason = (
        str(data.get("error"))
        if isinstance(data, dict) and data.get("error")
        else (p.stderr.strip() or "unknown")
    )
    if "No agent found" in reason:
        reason = NO_HELPER
    return {"result": "failed", "reason": reason[:300]}


def run_status(root: Path, tid: str) -> dict | None:
    """`orch run status <tid> --json`: running, pending_ids (input waiting for a run). None = could not find out."""
    data = call(root, "run", "status", tid, by=False)
    return data if isinstance(data, dict) else None


def run_running(root: Path, tid: str) -> bool | None:
    """Is a run holding the ticket right now? None = could not find out."""
    data = call(root, "run", "status", tid, by=False)
    return bool(data.get("running")) if isinstance(data, dict) else None


def ticket(root: Path, tid: str) -> dict | None:
    """One ticket as the list shows it (`orch ticket show`, one file read), or None: not found, or a hidden one
    (the Chat's), which is in no list."""
    if not isinstance(tid, str) or not ID_RE.match(tid):
        return None
    t = call(root, "ticket", "show", tid, by=False)
    return t if _good(t) and t["id"] == tid and not _hidden(t) else None


def _hidden(t: dict) -> bool:
    try:
        from orch.tickets import is_hidden
    except ImportError:  # no orch in this Python (the add-on's own test env)
        return t.get("general") is True or t.get("manager") is True or bool(t.get("session"))
    return is_hidden(t)


# ORCH-3599 (validation r4-r6): after `orch stop` an `orch relay inbox --wait 30` of the listener was left running
# without its loop (parent 1), once even started 27 s after the stop. The loop's stop signal now ends the long
# poll in flight and no new one starts.
STOPPING = threading.Event()
_WAITS: set[subprocess.Popen] = set()
_WAITS_LOCK = threading.Lock()


def end_waits() -> None:
    """The loop is stopping: end the relay long poll in flight and start no other."""
    STOPPING.set()
    with _WAITS_LOCK:
        running = list(_WAITS)
    for p in running:
        _end(p)


def _end(p: subprocess.Popen) -> None:
    if os.name != "nt":  # Windows has no os.killpg (and relay_since starts no group there)
        with contextlib.suppress(OSError):
            os.killpg(p.pid, signal.SIGTERM)
    with contextlib.suppress(OSError):
        p.terminate()


def relay_since(root: Path, cursor: int, wait: int = 30):
    """`orch relay inbox --since <cursor> --wait N --json` (marks nothing seen). None on failure or when the loop
    is stopping (end_waits)."""
    if STOPPING.is_set():
        return None
    args = ("relay", "inbox", "--since", str(cursor), "--wait", str(wait))
    answered = _resident(root, args, timeout=wait + 60.0, wait=True, gone=STOPPING.is_set)
    if answered is not None:
        data = None if STOPPING.is_set() else _value(answered)
        return data if isinstance(data, dict) else None
    if os.name == "nt":  # run_within ends the real Python behind the launcher; the orphan was seen on POSIX
        data = call(root, *args, by=False)
        return data if isinstance(data, dict) else None
    try:
        p = subprocess.Popen(
            [*_orch_cmd(), *args, "--json"],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,  # its own group: a stop ends a launcher and what it started
        )
    except OSError:
        return None
    with _WAITS_LOCK:
        _WAITS.add(p)
    try:
        if STOPPING.is_set():  # the stop came while it started
            _end(p)
        try:
            out, _ = p.communicate(timeout=wait + 90)
        except subprocess.TimeoutExpired:
            _end(p)
            p.kill()
            p.communicate()
            return None
    finally:
        with _WAITS_LOCK:
            _WAITS.discard(p)
    if p.returncode != 0 or STOPPING.is_set():
        return None
    try:
        data = json.loads(out)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def relay_ready(root: Path) -> bool:
    return (root / ".orch" / "secrets" / "relay.json").is_file() and bool(addon_on(root, "relay"))
