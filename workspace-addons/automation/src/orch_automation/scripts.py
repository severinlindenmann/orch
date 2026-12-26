"""Scripts: a repeat that runs a command on this computer instead of starting an agent.

The command lives only in this computer's `.orch/config.toml` (not committed, never synced), as
`[automation.scripts.<name>] command = ["prog", "arg", ...]`. A ticket names the script (`ext.automation.script`), never
the command, so a ticket that arrives by git or sync can never make this computer run something. The command runs
without a shell, in the workspace folder, in the background; its output goes to `.orch/run/logs/<ticket>-script-*.log`
and its exit code to runs.jsonl (the dashboard's run history). One run per ticket at a time. Only the newest
LOGS_KEPT logs of each script are kept (a failed run's output is with the ticket's files anyway).

The trust rule of agent commands (contracts/local-files.md) holds here too: a script runs only if a person approved
exactly that entry on this computer. The allowed entries are hashes (workspace path, name, command) in the orch home
(`automation-script-allowed.json`), never in the workspace. `script add` by a person approves what they typed; an
agent's entry waits until a person runs `script allow <name> --expect <hash>`. Any change asks again; any error = not approved.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import subprocess
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path

from orch import runfiles


def _orch_cmd() -> list[str]:
    """How orch is started: this Python's own orch where the launcher must not be (orch.exe on Windows, or no orch
    on the PATH; orch.procs.orch_cmd, ORCH-2138), else `$ORCH_BIN` / `orch` as before."""
    try:
        from orch import procs
    except ImportError:  # no orch in this Python (the add-on's own test env)
        return [os.environ.get("ORCH_BIN") or "orch"]
    return procs.orch_cmd()


NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
MAX_ARGS = 64
MAX_ARG = 4096
TABLE = re.compile(r"^\s*\[\s*automation\s*\.\s*scripts\s*\.\s*(\"?)([a-z][a-z0-9-]{0,31})\1\s*\]\s*(#.*)?$")
HEADER = re.compile(r"^\s*\[")


class ScriptError(Exception):
    """Plain words for the person."""


def _config(root: Path) -> Path:
    return root / ".orch" / "config.toml"


def _valid_command(cmd: object) -> list[str] | None:
    if (
        isinstance(cmd, list)
        and 0 < len(cmd) <= MAX_ARGS
        and all(isinstance(a, str) and a and len(a) <= MAX_ARG and "\x00" not in a for a in cmd)
    ):
        return list(cmd)
    return None


def load(root: Path) -> dict[str, list[str]]:
    """name -> argv of every well-formed [automation.scripts.<name>] entry. A broken file or entry gives nothing."""
    p = _config(root)
    if p.is_symlink() or not p.is_file():
        return {}
    try:
        # utf-8-sig, as the core reads this file: Notepad and Windows PowerShell 5 put a byte order mark first
        t = tomllib.loads(p.read_text(encoding="utf-8-sig"))
    except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError):
        return {}
    table = (t.get("automation") or {}).get("scripts") if isinstance(t.get("automation"), dict) else None
    out = {}
    for name, entry in (table or {}).items() if isinstance(table, dict) else ():
        cmd = _valid_command(entry.get("command")) if isinstance(entry, dict) else None
        if NAME_RE.match(str(name)) and cmd:
            out[name] = cmd
    return out


def command(root: Path, name: object) -> list[str] | None:
    """The argv of an APPROVED script, else None (unknown, broken or not allowed on this computer)."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        return None
    argv = load(root).get(name)
    return argv if argv and approved(root, name, argv) else None


def defined(root: Path, name: object) -> bool:
    return isinstance(name, str) and name in load(root)


# ---- allowed scripts (orch home, per computer)


def _allowed_path() -> Path:
    from orch import addons

    return addons.home() / "automation-script-allowed.json"


def key(root: Path, name: str, argv: list[str]) -> str:
    return hashlib.sha256(json.dumps([str(root.resolve()), name, argv]).encode("utf-8")).hexdigest()


def approved(root: Path, name: str, argv: list[str]) -> bool:
    try:
        data = json.loads(_allowed_path().read_text(encoding="utf-8"))
        return isinstance(data, list) and key(root, name, argv) in data
    except Exception:  # noqa: BLE001 - fail closed on anything
        return False


def _approve(root: Path, name: str, argv: list[str]) -> None:
    p = _allowed_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else []
    except (OSError, ValueError):
        data = []
    data = data if isinstance(data, list) else []
    k = key(root, name, argv)
    if k in data:
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps(data[-500:] + [k]), encoding="utf-8")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def revoke(root: Path, name: str) -> None:
    """ORCH-4566: Fix now changed a file the script runs, so its allow is taken back (a person allows it again)."""
    argv = load(root).get(name)
    p = _allowed_path()
    if argv is None or not p.is_file():
        return
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    k = key(root, name, argv)
    if not isinstance(data, list) or k not in data:
        return
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps([x for x in data if x != k]), encoding="utf-8")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def an_agent(by: str | None = None) -> str | None:
    """The helper making this change, including unattended callers. Without core: count as an agent."""
    try:
        from orch import tickets
    except ImportError:
        return "unknown"
    who = tickets.acting_actor(by)
    return who.removeprefix("agent:") if who.startswith("agent:") else None


def shown(argv: list[str]) -> str:
    """The command as a person reads it: each argument quoted where needed, so the text maps back to exactly one argv
    (["rm -rf ~"] and ["rm", "-rf", "~"] never look the same)."""
    import shlex

    return shlex.join(argv)


def showable(argv: list[str]) -> bool:
    """Plain printable text only (what is shown is exactly what is hashed); core's rule for agent commands."""
    import unicodedata

    text = " ".join(argv)
    return len(text) <= 500 and all(
        c == " " or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp", "Zs")
        for c in text
    )


def allow_line(root: Path, name: str, argv: list[str]) -> str:
    """The line a person runs, also from a run card (ORCH-4459): the command is part of it, so the card shows it."""
    import shlex

    line = ["orch", "automation", "script", "allow", name, "--expect", key(root, name, argv)]
    return shlex.join([*line, "--runs", shown(argv)] if showable(argv) else line)


def allow(root: Path, name: str, given_key: str, by: str | None = None, runs: str | None = None) -> None:
    """A person's yes for exactly ONE entry, and only if it is still what was shown (the key matches now).
    `runs`: the command the person read on a run card; another one is refused."""
    if an_agent(by):
        raise ScriptError("Only a person can allow a script, not a helper.")
    argv = load(root).get(name) if isinstance(name, str) else None
    if argv is None:
        raise ScriptError(f"There is no script named {name} on this computer.")
    if not isinstance(given_key, str) or key(root, name, argv) != given_key:
        raise ScriptError("That script changed since you looked. Look again: orch automation script list")
    if runs is not None and runs != shown(argv):
        raise ScriptError(f"That script runs something else: {shown(argv)[:200]}. Nothing was allowed.")
    if not showable(argv):
        raise ScriptError(
            "That command cannot be shown safely (too long or odd characters), so it cannot be allowed."
        )
    _approve(root, name, argv)


def _toml_str(s: str) -> str:
    # json's escapes (\" \\ \n \uXXXX ...) are all valid in a TOML basic string; no "\/" is ever written
    return json.dumps(s, ensure_ascii=True)


def add(root: Path, name: str, cmd: list[str]) -> None:
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ScriptError("A script name may only have a-z, 0-9 and - (up to 32, starting with a letter).")
    argv = _valid_command(cmd)
    if not argv:
        raise ScriptError(
            "Say the command after --, for example: orch automation script add backup -- ./backup.sh"
        )
    p = _config(root)
    if p.is_symlink():
        raise ScriptError(f"{p} is a symbolic link; orch does not write to it.")
    if p.exists():
        try:
            tomllib.loads(p.read_text(encoding="utf-8-sig"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise ScriptError(f"The settings file cannot be read ({e}). Fix it first.") from None
    if name in load(root) or any(TABLE.match(x) and TABLE.match(x)[2] == name for x in _lines(p)):
        raise ScriptError(
            f"A script named {name} exists already. Remove it first: orch automation script remove {name}"
        )
    block = f"\n[automation.scripts.{name}]\ncommand = [{', '.join(_toml_str(a) for a in argv)}]\n"
    old = p.read_text(encoding="utf-8-sig") if p.exists() else ""
    new = old + ("" if not old or old.endswith("\n") else "\n") + block
    try:
        tomllib.loads(new)
    except tomllib.TOMLDecodeError as e:  # e.g. an [automation.scripts] written as an inline table by hand
        raise ScriptError(f"The script could not be added to the settings file ({e}).") from None
    _write(p, new)
    if not an_agent() and load(root).get(name) == argv and showable(argv):
        _approve(root, name, argv)  # a person typed it here: approve ONLY what they typed


def remove(root: Path, name: str) -> bool:
    p = _config(root)
    if p.is_symlink() or not p.is_file():
        return False
    lines = _lines(p)
    keep, skipping, found = [], False, False
    for line in lines:
        m = TABLE.match(line)
        if m:
            skipping = m[2] == name
            found = found or skipping
        elif skipping and HEADER.match(line):
            skipping = False
        if not skipping:
            keep.append(line)
    if not found:
        return False
    new = "".join(keep)
    try:
        tomllib.loads(new)
    except tomllib.TOMLDecodeError as e:
        raise ScriptError(
            f"The script could not be removed from the settings file ({e}). Edit it by hand."
        ) from None
    _write(p, new)
    return True


def _lines(p: Path) -> list[str]:
    try:
        return p.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    except OSError:
        return []


def _write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".config-{os.getpid()}-{time.time_ns()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | runfiles.NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, p)


def _pidfile(root: Path, tid: str, member: str | None = None) -> Path:
    """One lock per ticket; a repeat that runs a group of scripts has one lock per script of the group."""
    from .runner import sdir

    return sdir(root) / (f"script-{tid}-{member}.json" if member else f"script-{tid}.json")


def busy(root: Path, tid: str, member: str | None = None) -> bool:
    """A script run for this ticket is going on (its pid file names a live process with the recorded start time)."""
    try:
        rec = runfiles.read_json(_pidfile(root, tid, member))
    except RuntimeError:
        return True  # a link or an unreadable file: start nothing
    if not rec:
        return False
    pid = rec.get("pid")
    if not runfiles.alive(pid):
        return False
    started = runfiles.proc_start(pid)
    if started is None:
        return True  # alive, but its start time cannot be read now (a busy computer): start nothing
    return started == rec.get("started")


def _claim(root: Path, tid: str, member: str | None = None) -> bool:
    """Write this process's pid file; False when another live run holds it."""
    p = _pidfile(root, tid, member)
    if busy(root, tid, member):
        return False
    runfiles.remove(p)  # a stale file of a run that ended without cleaning up
    me = os.getpid()
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | runfiles.NOFOLLOW, 0o600)
    except FileExistsError:
        return False  # another run claimed it this very moment
    with os.fdopen(fd, "w") as f:
        json.dump({"pid": me, "started": runfiles.proc_start(me) or ""}, f)
    return True


def runner_argv(root: Path, tid: str, member: str | None = None) -> list[str]:
    """-P: the workspace folder is never on the import path (a planted orch_automation.py there is not run)."""
    import sys

    argv = [sys.executable, "-P", "-m", "orch_automation", "--dir", str(root), "script", "run", tid]
    return [*argv, "--name", member] if member else argv


# ORCH-5040: bytes of scripts.log; the newest half stays (weeks of a script that runs every 5 minutes)
SCRIPTS_LOG_MAX = 2_000_000


def trim_scripts_log(p: Path, limit: int = SCRIPTS_LOG_MAX) -> None:
    """Over `limit` bytes: keep the newest half, from the start of a line. Shortened in place, because a script that
    is running holds the file open to add its line. Never follows a link, never stops a start."""
    try:
        if p.is_symlink() or p.stat().st_size <= limit:
            return
        with os.fdopen(os.open(p, os.O_RDWR | getattr(os, "O_BINARY", 0) | runfiles.NOFOLLOW), "r+b") as f:
            f.seek(-(limit // 2), os.SEEK_END)
            tail = f.read()
            f.seek(0)
            # Windows: a running script writes on at its old place and leaves zero bytes before its line
            f.write(tail[tail.find(b"\n") + 1 :].replace(b"\0", b""))
            f.truncate()
    except OSError:
        pass


def _start_runner(root: Path, tid: str, member: str | None = None) -> None:
    """`orch automation script run <tid>` in the background; it waits for the script and records the result."""
    from orch.procs import background_popen_kwargs

    from .runner import sdir

    trim_scripts_log(sdir(root) / "scripts.log")
    with runfiles.open_append(sdir(root) / "scripts.log") as out:
        subprocess.Popen(
            runner_argv(root, tid, member),
            cwd=root,
            stdout=out,
            stderr=subprocess.STDOUT,
            env={**os.environ, "ORCH_ROOT": str(root.resolve())},
            **background_popen_kwargs(),
        )


def launch(root: Path, tid: str, name: str, member: bool = False) -> tuple[str, str | None]:
    """Start `orch automation script run <tid>` in the background. ("started"|"pending"|"failed", reason).
    member: the script is one of the ticket's group (its own lock, `script run <tid> --name <name>`)."""
    if command(root, name) is None:
        return "failed", missing(root, name)
    lock = name if member else None
    if busy(root, tid, lock):
        return "pending", None
    try:
        _start_runner(root, tid, lock)
    except OSError as e:
        return "failed", f"the script could not be started ({e.__class__.__name__})"
    return "started", None


def missing(root: Path, name: str) -> str:
    if defined(root, name):
        return (
            f"the script {name} is not allowed on this computer yet. "
            f"A person allows it once: orch automation script list (it prints the line to run: orch automation script allow {name} --expect <hash> ...)"
        )
    return (
        f"there is no script named {name} on this computer. "
        f"Add it: orch automation script add {name} -- <command>"
    )


def _attach_log(root: Path, tid: str, name: str, log: Path) -> str | None:
    """Keep the script's output with the ticket (its files, with an Open button); the name it was stored
    under, or None. A second file of the same name gets a number, so the name is the one orch answers with, never the
    one asked for (ORCH-5046)."""
    try:
        with log.open("rb") as f:
            p = subprocess.run(
                [*_orch_cmd(), "ticket", "attach", tid, "--name", f"{name}-output.txt", "--json"],
                stdin=f,
                cwd=root,
                capture_output=True,
                timeout=60,
                check=False,
            )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode != 0:
        return None
    try:
        kept = json.loads(p.stdout)
    except ValueError:
        return None
    stored = kept.get("name") if isinstance(kept, dict) else None
    return stored if isinstance(stored, str) and stored else None


# A repeat every 5 minutes writes 288 logs a day: the run folder of one workspace held 7,700 script logs after
# three weeks, and everything that lists the folder paid for them (ORCH-2687).
LOGS_KEPT = 20
SCRIPT_MINUTES = 60  # a script runs at most this long unless its repeat has a time limit (ORCH-3791)
TIMED_OUT = 124  # the exit code recorded for a script stopped at its time limit (as `timeout` does)


def _limit_minutes(root: Path, tid: str) -> float:
    """The repeat's own time limit (ext.automation.time_limit), else SCRIPT_MINUTES."""
    from . import orchcli
    from .loop import time_limit

    return time_limit(orchcli.ticket(root, tid)) or SCRIPT_MINUTES  # an unreadable ticket: the default


def _stop_script(p: subprocess.Popen) -> None:
    """End a script that went past its time limit, with everything it started (it runs in its own group)."""
    import signal

    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=30, check=False
            )
        else:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        p.kill()
    except OSError:
        pass
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def _run_script(argv: list[str], root: Path, tid: str, out, minutes: float) -> int:
    """The script in the foreground, in its own process group, stopped at its time limit (exit TIMED_OUT)."""
    group = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    p = subprocess.Popen(
        argv,
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=out,
        stderr=subprocess.STDOUT,
        env={**os.environ, "ORCH_ROOT": str(root.resolve()), "ORCH_TICKET": tid},
        **group,
    )
    try:
        return p.wait(timeout=minutes * 60)
    except subprocess.TimeoutExpired:
        _stop_script(p)
        return TIMED_OUT
    except BaseException:
        _stop_script(p)
        raise


_SCRIPT_LOG = re.compile(r"(t_[a-z0-9]{6,16}-script(?:-[a-z][a-z0-9-]{0,31})?)-\d{8}T\d{6}Z\.log")


def trim_logs(logs: Path, keep: int = LOGS_KEPT) -> int:
    """Remove all but the newest `keep` logs of every script (per ticket and script name) in the logs folder;
    other files there (helper runs, copies) are never touched. Returns how many were removed. Never raises."""
    by: dict[str, list[str]] = {}
    try:
        with os.scandir(logs) as it:
            for e in it:
                m = _SCRIPT_LOG.fullmatch(e.name)
                if m:
                    by.setdefault(m[1], []).append(e.name)
    except OSError:
        return 0
    gone = 0
    for names in by.values():
        for old in sorted(names)[: max(0, len(names) - keep)]:  # the time in the name sorts oldest first
            try:
                p = logs / old
                if not p.is_symlink() and p.is_file():
                    p.unlink()
                    gone += 1
            except OSError:
                pass
    return gone


def run(root: Path, tid: str, name: str, at: str, on_fail, member: bool = False) -> int:
    """Run the script in the foreground and wait: log file, runs.jsonl line, one question when it failed.
    Returns its exit code (75 = another run of it is going on, nothing was started).
    member: one script of the ticket's group (its own lock and log name, its name on the history line)."""
    from .runner import history

    argv = command(root, name)
    if argv is None:
        on_fail(missing(root, name))
        return 2
    lock = name if member else None
    if not _claim(root, tid, lock):
        return 75
    try:
        logs = root / ".orch" / "run" / "logs"
        for part in (root / ".orch" / "run", logs):
            if part.is_symlink():
                on_fail(f"{part} is a symbolic link; the script was not started")
                return 2
        logs.mkdir(parents=True, exist_ok=True)
        part = f"script-{name}" if member else "script"
        rel = f".orch/run/logs/{tid}-{part}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.log"
        t0 = time.time()
        if (
            not member
        ):  # one script: its run gets a number now (a group's scripts run side by side, numbered in order)
            from . import roles

            roles.begin(root, tid, at)
        minutes = _limit_minutes(root, tid)
        timed_out = False
        with runfiles.open_append(root / rel) as out:
            try:
                code = _run_script(argv, root, tid, out, minutes)
                if code == TIMED_OUT and time.time() - t0 >= minutes * 60:
                    timed_out = True
                    out.write(f"\norch: the script was stopped after {minutes:g} minutes (its time limit).\n")
            except OSError as e:
                out.write(f"orch: the script could not be started: {e}\n")
                code = 127
        history(root, tid, at, max(0, round(time.time() - t0)), code, script=name if member else None)
        if code == 0:
            from .loop import script_worked

            script_worked(root, tid, name)
        if code != 0:
            kept = _attach_log(root, tid, name, root / rel)
            where = f" Open {kept} under the ticket's files to read what it printed." if kept else ""
            if timed_out:
                on_fail(
                    f"the script {name} was still running after {minutes:g} minutes and was stopped. "
                    f"Check what it waits for.{where}",
                    ran=True,
                    output=kept,
                )
            else:
                on_fail(f"the script {name} stopped with exit code {code}.{where}", ran=True, output=kept)
        trim_logs(logs)
        return code
    finally:
        runfiles.remove(_pidfile(root, tid, lock))
