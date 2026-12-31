"""Small process facts shared by the ticket lock and the run lock."""

from __future__ import annotations

import contextlib
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

_run = subprocess.run  # module-local seam: tests must not patch subprocess.run for other threads


def _launcher_children(pid: int) -> list[int]:
    """Windows: the real-python child of a venv launcher (`Scripts\\python.exe` starts the base interpreter
    as its child). Elsewhere, or when the process list cannot be read: none."""
    if sys.platform != "win32":
        return []
    try:
        return _win_launcher_children(pid, _win_processes())
    except (OSError, ValueError, AttributeError):
        return []


RUN_WITHIN_GRACE = 5.0  # after the kill: how long the output may still take to end


def run_within(argv: list[str], *, timeout: float, capture_output: bool = True, input=None, **popen):
    """`subprocess.run(argv, capture_output=True, timeout=...)` whose timeout really ends the call AND the
    program (ORCH-3072). On Windows `subprocess.run` kills only the venv launcher and then reads the output
    with no limit, while the real Python behind it holds the output and keeps running: the caller hung, and
    the orch command it had given up on could still do its work later. Here the launcher's real-python child
    is ended too (not the rest of the tree: a helper it already started keeps running) and the last read is
    limited. `input`: what the program reads, as with `subprocess.run` (Popen itself takes no `input`: a
    caller that handed one over got a TypeError here, on Windows only). Raises subprocess.TimeoutExpired like
    `subprocess.run`."""
    if input is not None:
        popen["stdin"] = subprocess.PIPE
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **popen)
    try:
        out, err = p.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired:
        for child in _launcher_children(p.pid):  # the child first, while its parent still says whose it is
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                _win_end(child)
        with contextlib.suppress(OSError):
            p.kill()
        with contextlib.suppress(subprocess.TimeoutExpired, OSError, ValueError):
            p.communicate(
                timeout=RUN_WITHIN_GRACE
            )  # never without a limit: something may still hold the output
        raise
    except BaseException:
        with contextlib.suppress(OSError):
            p.kill()
        raise
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def orch_python_argv(*args: str) -> list[str]:
    """argv that runs this orch again. Always `-I -P`: Python must not put the current folder on sys.path
    (and ignores PYTHON* variables), or a planted orch.py / json.py in a workspace would run as the user.
    Every `-m orch` spawn uses this."""
    return [sys.executable, "-I", "-P", "-m", "orch", *args]


SELF = "orch:self"  # an orch_bin that means "this Python's own orch" (pagesession.SELF)


def orch_cmd(orch_bin: str | None = None) -> list[str]:
    """The argv prefix an add-on (or any caller) starts orch with: `orch_bin` (default `$ORCH_BIN`) when it is
    a test's fake or the orch command on macOS/Linux, else this Python's `-I -P -m orch` (ORCH-2138). On
    Windows the orch launcher (`orch` / `orch.exe`) is never started: a company computer may block .exe files,
    and an add-on runs in orch's own Python anyway. Without any orch on the PATH it is this Python as well."""
    b = os.environ.get("ORCH_BIN") if orch_bin is None else orch_bin
    if b == SELF:
        return orch_python_argv()
    if os.name == "nt":
        if not b or Path(b.replace("\\", "/")).name.lower() in ("orch", "orch.exe"):
            return orch_python_argv()
        return [b]
    if not b or b == "orch":
        import shutil

        return ["orch"] if shutil.which("orch") else orch_python_argv()
    return [b]


def python_command_line() -> str:
    """How a person or a helper types orch without the launcher: `"<python>" -m orch`."""
    return f'"{sys.executable}" -m orch'


def plain_orch_shim() -> str | None:
    """Windows only: the orch.cmd that plain `orch` starts, when install.ps1 put one ahead of a blocked
    orch.exe (ORCH-4107). It starts this orch through its own Python. None when plain orch is anything
    else."""
    if os.name != "nt":
        return None
    import shutil

    found = shutil.which("orch")
    local = os.environ.get("LOCALAPPDATA")
    if not found or not local:
        return None
    ours = os.path.normcase(os.path.join(local, "orch", "bin", "orch.cmd"))  # only the installer's own
    return found if os.path.normcase(os.path.abspath(found)) == ours else None


def launcher_problem() -> str | None:
    """Windows only: "missing" when no orch launcher is on the PATH, "blocked" when it is there but does not
    start (a company rule that blocks .exe files); None when it works, and always None on macOS/Linux."""
    if os.name != "nt":
        return None
    import shutil

    # orch.exe itself, never the orch.cmd install.ps1 puts ahead of it when the exe is blocked (ORCH-4107):
    # that one always starts, but a helper's bash shell does not run .cmd files by their plain name.
    exe = shutil.which("orch.exe")
    if not exe:
        return "missing"
    try:
        r = _run([exe, "--version"], capture_output=True, timeout=15, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return "blocked"
    return None if r.returncode == 0 else "blocked"


def background_popen_kwargs() -> dict[str, int | bool]:
    """Start a background process without a visible Windows console; callers supply log streams.

    Windows: CREATE_NO_WINDOW gives the process a hidden console that its children inherit. Not
    DETACHED_PROCESS: Windows ignores CREATE_NO_WINDOW next to it, and a venv's python.exe is a launcher
    whose real-python child then allocates a NEW (visible) console, which is the stray terminal window."""
    if sys.platform == "win32":
        return {
            "creationflags": 0x00000200 | 0x08000000,  # CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
            "stdin": subprocess.DEVNULL,
            "close_fds": True,
        }
    return {"start_new_session": True, "stdin": subprocess.DEVNULL}


# ---- orch limits its own power (ORCH-2407) ------------------------------------------------------------
# Release 52 had an `orch needs` that started itself again without end and filled a computer until it had to
# be restarted (ORCH-2372). Three brakes, all here, so every background start of orch's own passes them:
#   1. one budget per workspace: at most `workspace.background_max` background tasks at once, each
#      holding a slot file in .orch/run/bg/ (a slot whose process is gone is taken over). The add-ons a
#      command asks for their needs have a pool of their own, BG_ASK_TIMES as large but never more than the
#      computer has cores (ask_pool): one `orch needs` asks its add-ons side by side and never waits behind
#      background work, yet many at once stay bounded and a 2-core laptop is not flooded (ORCH-2929);
#   2. a busy computer: while the 1-minute load per core is over `workspace.background_load`, heavy
#      background work (checks, looks, cleanups) is not started (it is started by a later command);
#   3. no start from inside: a background process carries ORCH_BG_DEPTH and never starts another one.
# Helpers have a rule of their own (runs_live.may_start, ORCH-4929): how many at once and when the computer is
# too busy for one more. `workspace.background_load` is only about background tasks.

BG_DEPTH = "ORCH_BG_DEPTH"  # set for every background process orch starts: how deep under a command it runs
BG_MAX_DEFAULT = 4  # background processes at once per workspace ([workspace] background_max)
BG_MAX_MOST = 64
BG_LOAD_DEFAULT = 1.5  # 1-minute load per core over which background work waits ([workspace] background_load)
BG_ASK_TIMES = 8  # add-ons asked at once (`needs --json` children, their refreshes): times background_max
BG_OVER = 16  # slots of their own for a start a person asked for (never skipped, still counted)
BG_SERVICES = 32  # long-running processes of the add-ons at once per workspace (service_start)
BG_OLD = 600  # a slot older than this is checked for a pid that now belongs to another program
_BG_LOCK_WAIT = 1.0  # the longest a start waits for the slot lock; then it is skipped


DEADLINE = "ORCH_DEADLINE_S"  # set on a probe orch starts: the process ends itself after this many seconds
_job_handle = None  # Windows: the job object that ends its programs with this process (kept open on purpose)


def arm_deadline() -> bool:
    """A probe whose caller died first was never stopped (ORCH-2927: hours-old `needs --json` probes held the
    tool folder and every Windows update failed). When ORCH_DEADLINE_S is set, end this process after it."""
    try:
        secs = float(os.environ.get(DEADLINE) or 0)
    except ValueError:
        return False
    if secs <= 0:
        return False
    t = threading.Timer(secs, os._exit, args=(1,))
    t.daemon = True
    t.start()
    return True


def die_with_me(proc: subprocess.Popen) -> bool:
    """Windows: the child ends when this process ends, even if this one is killed (a job object with
    kill-on-close; one for the whole process). Best effort: False where it is not possible."""
    global _job_handle
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)

        class Basic(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class Extended(ctypes.Structure):
            _fields_ = [
                ("Basic", Basic),
                ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        if _job_handle is None:
            h = k.CreateJobObjectW(None, None)
            if not h:
                return False
            info = Extended()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            args = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            k.SetInformationJobObject.argtypes = args
            if not k.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
                return False
            _job_handle = h
        return bool(k.AssignProcessToJobObject(_job_handle, int(proc._handle)))  # type: ignore[attr-defined]
    except Exception:
        return False


def bg_depth() -> int:
    """0 in a command a person or a helper typed; 1 in a background process orch started; 2 in its child."""
    try:
        return max(0, int(os.environ.get(BG_DEPTH) or 0))
    except ValueError:
        return 1  # set, but not a number: counts as inside


def bg_env(env: dict | None = None) -> dict:
    """The environment of a background child: one level deeper than this process."""
    return {**(os.environ if env is None else env), BG_DEPTH: str(bg_depth() + 1)}


def bg_limits(root: Path | None) -> tuple[int, float]:
    """(background processes at once, load per core) as config.toml says, else the defaults. Never raises."""
    most, load = BG_MAX_DEFAULT, BG_LOAD_DEFAULT
    try:
        from orch import config

        table = config.read(Path(root)).get("workspace") if root is not None else None
    except Exception:  # noqa: BLE001  a file that cannot be read: the safe defaults
        table = None
    if isinstance(table, dict):
        m, lo = table.get("background_max"), table.get("background_load")
        if type(m) is int and 1 <= m <= BG_MAX_MOST:
            most = m
        if type(lo) in (int, float) and lo > 0:
            load = float(lo)
    return most, load


def _load_per_core() -> float | None:
    """The 1-minute load average per core; None where the system has none (Windows). Tests replace this."""
    try:
        return os.getloadavg()[0] / (os.cpu_count() or 1)
    except (OSError, AttributeError):
        return None


def bg_busy(root: Path | None) -> bool:
    """True while this computer is too busy for background work. Windows has no load average: there only
    the budget counts. ORCH_NO_LOAD_HOLD=1 (test runners): never held back by the machine's load."""
    if os.environ.get("ORCH_NO_LOAD_HOLD") == "1":
        return False
    load = _load_per_core()
    return load is not None and load > bg_limits(root)[1]


def _bg_dir(root: Path) -> Path:
    return Path(root) / ".orch" / "run" / "bg"


@contextlib.contextmanager
def _bg_lock(root: Path):
    """The slot files are read and written by one process at a time. Yields False when the lock could not be
    had in _BG_LOCK_WAIT (the start is skipped). The lock ends with its process: never left behind."""
    with file_lock(_bg_dir(root) / "lock") as got:
        yield got


def _workspace_gone(path: Path) -> bool:
    """True when `path` lies below a workspace's `.orch` and that workspace folder is not there any more
    (moved or deleted). A background process that still runs for the old place would else make the folder
    again with its lock, and then the moved workspace counts as a copy of it and `orch workspace move-here`
    is refused."""
    orch = next((p for p in path.parents if p.name == ".orch"), None)
    return orch is not None and not orch.parent.exists()


@contextlib.contextmanager
def file_lock(path: Path, wait: float = _BG_LOCK_WAIT):
    """One process at a time holds the lock file `path`. Yields False when it could not be had within
    `wait` seconds (the caller skips or waits in line). The lock ends with its process: never left behind.
    Also False, with nothing made, for a lock in a workspace whose folder is gone (ORCH-5507)."""
    if _workspace_gone(path):
        yield False
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # never through a link: a helper in the sandbox may write in the folder of `orch lock`
    follow = getattr(os, "O_NOFOLLOW", 0)
    with open(path, "a+b", opener=lambda p, flags: os.open(p, flags | follow, 0o666)) as f:
        end = time.monotonic() + wait
        got = False
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                got = True
                break
            except OSError:
                if time.monotonic() > end:
                    break
                time.sleep(0.01)
        try:
            yield got
        finally:
            if got and os.name == "nt":
                import msvcrt

                with contextlib.suppress(OSError):
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            # POSIX: closing the file ends the lock


def _slot_pid(slot: Path) -> int | None:
    try:
        return int(slot.read_text(encoding="ascii").split()[0])
    except (OSError, ValueError, IndexError):
        return None


def _slot_write(slot: Path, pid: int) -> None:
    """The slot now names `pid`. Written beside the slot and put in its place in one step, so a reader gets
    the whole old holder or the whole new one. Rewritten in place, a start that was part-way through the
    starter's pid read the rest from the child's ("2453" + "000206"): a process that does not exist, the
    slot looked free and one task more than the budget ran (develop red, 30 Nov). Raises OSError."""
    new = slot.with_name(f"{slot.name}.{os.getpid()}-{threading.get_ident()}.new")
    try:
        new.write_text(str(pid), encoding="ascii")
        replace(new, slot)
    except OSError:
        with contextlib.suppress(OSError):
            new.unlink(missing_ok=True)
        raise


def _slot_held(slot: Path) -> bool:
    """True while the slot's process runs. A slot nobody can read counts as held (never over the limit); an
    old slot whose pid now belongs to a program that started after the slot was written is free."""
    try:
        age = time.time() - slot.stat().st_mtime
    except OSError:
        return False  # gone meanwhile
    pid = _slot_pid(slot)
    if pid is None:
        return age < BG_OLD  # half written, or damaged: held for a while, then taken over
    from orch import services

    if not services.pid_alive(pid):
        return False
    if age > BG_OLD:
        started = pid_started(pid)
        if started:
            with contextlib.suppress(ValueError):
                born = datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
                if born > slot.stat().st_mtime + APPROX_SECONDS:
                    return False
    return True


def bg_count(root: Path, kind: str | None = None) -> int:
    """How many background tasks of this workspace run right now (slots whose process is alive): orch's own
    and the ones a person asked for. `kind="ask"`: the add-ons being asked for their needs right now;
    `kind="service"`: the add-ons' long-running processes (service_start), never part of the task count."""
    try:
        own = {"ask": "ask-", "service": "service-"}
        slots = [
            s
            for s in _bg_dir(root).glob("*.slot")
            if (s.name.startswith(own[kind]) if kind in own else not s.name.startswith(tuple(own.values())))
        ]
        return sum(1 for s in slots if _slot_held(s))
    except OSError:
        return 0


def _cores() -> int:
    """The processor cores this process may use (its affinity where Python can tell). Tests replace this."""
    return (getattr(os, "process_cpu_count", None) or os.cpu_count)() or 1


def ask_pool(root: Path | None) -> int:
    """Add-ons asked for their needs at once in this workspace: background_max times BG_ASK_TIMES, but never
    more than the cores (at least 2). ORCH-2929: on a 2-core laptop `orch needs` started 7-9 Python children
    at once, each slowed the others, and the answer took 4 s instead of about one."""
    return _ask_size(bg_limits(root)[0])


def _ask_size(most: int) -> int:
    return max(2, min(most * BG_ASK_TIMES, _cores()))


def bg_claim(root: Path, kind: str = "task") -> Path | None:
    """Take one free slot for a process about to start, or None when that pool is used up. The slot names
    this process until bg_bind hands it to the child. Pools: "task" (orch's own background work, at most
    background_max), "ask" (an add-on asked for its needs, ask_pool as many), "person" (a start a
    person asked for: its own slots, so it is never skipped and never takes a task's place), "service" (an
    add-on's long-running process, BG_SERVICES at once). Never raises."""
    try:
        most = bg_limits(root)[0]
        size = {"task": most, "ask": _ask_size(most), "person": BG_OVER, "service": BG_SERVICES}[kind]
        name = "" if kind == "task" else f"{kind}-"
        with _bg_lock(root) as got:
            if not got:
                return None
            d = _bg_dir(root)
            for i in range(size):
                slot = d / f"{name}{i}.slot"
                if slot.exists() and _slot_held(slot):
                    continue
                _slot_write(slot, os.getpid())
                return slot
    except OSError:
        pass
    return None


def bg_bind(slot: Path, pid: object) -> None:
    """The slot now belongs to the started child: held until that process ends. Never raises."""
    try:
        if type(pid) is int and pid > 1:
            _slot_write(slot, pid)
        else:
            slot.unlink(missing_ok=True)
    except OSError:
        pass


def bg_release(slot: Path | None, pid: int | None = None) -> None:
    """Give the slot back at once: the child `pid` has ended, or (no pid) the start never happened and the
    slot still names this process. Only while the slot names exactly that process: a slot that became free
    and was taken by another start meanwhile is left alone. Without the lock it is left as well (a slot
    whose process is gone is free anyway). Never raises."""
    if slot is None:
        return
    try:
        with _bg_lock(slot.parent.parent.parent.parent) as got:
            if got and _slot_pid(slot) == (os.getpid() if pid is None else pid):
                slot.unlink(missing_ok=True)
    except OSError:
        pass


def background_start(
    root: Path,
    argv: list[str],
    *,
    env: dict | None = None,
    person: bool = False,
    light: bool = False,
    **popen,
) -> bool:
    """THE way orch starts background work of its own (a refresh, a look, a check, a cleanup). True when it
    was started; False when not: this process is itself background work (it never starts more), the
    computer is busy, or the workspace's budget is used up. Callers treat False as "not now": a later
    command starts it. `person`: a start a person asked for (a sign-in they pressed) is never
    held back by the load or the budget, only counted. `light`: the refresh of one add-on's needs, which
    is what a command would otherwise wait for itself: it shares the pool of the asked add-ons and is not
    held back by the load (the rows people look at must not go out of date on a busy computer). Raises
    what Popen raises."""
    if bg_depth() >= 1:
        return False
    if not (person or light) and bg_busy(root):
        return False
    slot = bg_claim(root, "person" if person else "ask" if light else "task")
    if slot is None:
        return False
    try:
        p = subprocess.Popen(argv, env=bg_env(env), **popen)  # noqa: S603
    except BaseException:
        bg_release(slot)
        raise
    bg_bind(slot, getattr(p, "pid", None))
    if callable(getattr(p, "wait", None)):
        # a long-lived starter (a page's service) must take the ended child off the process table, or it
        # would look alive and hold its slot for as long as the starter runs; the slot is free at once
        threading.Thread(target=_bg_reap, args=(p, slot), daemon=True, name="orch-bg-reap").start()
    return True


class NotStarted(RuntimeError):
    """service_start did not start the process; the message says why and what to do, in one sentence."""


def service_start(root: Path, argv: list[str], *, start=None, **popen) -> subprocess.Popen:
    """THE way an add-on starts a long-running process of its own (its service loop, a queue's runner): the
    started process, for the caller to watch. Such a process lives as long as the workspace is on, so it is no
    task of the budget and is never held back by the load (a person's `orch start` asked for it, and nothing
    would start it later). It passes the same door all the same (ORCH-2409):
      - never from inside background work (ORCH_BG_DEPTH set): a refresh, a look or a check starts no service,
        so nothing orch started by itself can start more of orch;
      - one slot of the "service" pool while it runs, BG_SERVICES at once per workspace: a start that came
        again and again (each add-on also keeps its own "one per workspace" record) ends there.
    The process itself is a root, not background work: it carries no depth marker, so the work it starts later
    is counted and limited like a command's. `start`: the caller's own Popen (a module's test seam).
    NotStarted when refused; raises what Popen raises.
    It never carries the names or the handed keys of a helper that ran the command: it stays after the helper
    is gone. The command that starts it keeps the names, so its own check of who may start comes first."""
    from orch import adapters, launchenv, runtoken  # they import this module

    env = popen.get("env")
    env = adapters.human_environ(launchenv.without_handed(dict(os.environ if env is None else env)))
    env.pop(runtoken.TOKEN_ENV, None)  # a limited run's own sign-in: refused once that run ended
    popen["env"] = env
    if bg_depth() >= 1:
        raise NotStarted("Not started from inside orch's own background work. Start it yourself: orch start")
    slot = bg_claim(Path(root), "service")
    if slot is None:
        raise NotStarted(
            f"Not started: {BG_SERVICES} long-running processes of this workspace run already. "
            "Stop what is not needed (orch stop), then: orch start"
        )
    try:
        p = (start or subprocess.Popen)(argv, **popen)  # noqa: S603
    except BaseException:
        bg_release(slot)
        raise
    bg_bind(slot, getattr(p, "pid", None))
    if callable(getattr(p, "wait", None)):  # as background_start: a long-lived starter frees the slot at once
        threading.Thread(target=_bg_reap, args=(p, slot), daemon=True, name="orch-bg-reap").start()
    return p


def _bg_reap(p: subprocess.Popen, slot: Path) -> None:
    try:
        p.wait()
    except Exception:  # noqa: BLE001  nothing to wait for: the slot is free once its process is gone
        return
    bg_release(slot, getattr(p, "pid", None))


def power_words(root: Path) -> str:
    """One plain sentence for `orch doctor`: the limits and how much background work runs now."""
    most, load = bg_limits(root)
    n = bg_count(root)
    now = "none runs now" if n == 0 else f"{n} run{'s' if n == 1 else ''} now"
    per = _load_per_core()
    if os.environ.get("ORCH_NO_LOAD_HOLD") == "1":
        busy = " The load check is turned off (ORCH_NO_LOAD_HOLD)."
    elif per is None:
        busy = " This system reports no load, so only that limit counts."
    else:
        state = "over it: background work waits" if per > load else "under it"
        busy = f" It waits while the load per processor core is over {load:g} (now {per:.1f}, {state})."
    tasks = f"orch runs at most {most} background tasks at once in this workspace ({now})."
    return f"{tasks}{busy}{_helper_words(root)}"


def _helper_words(root: Path) -> str:
    """ORCH-2502, for `orch doctor`: how many helpers orch starts by itself at once, and how many work now."""
    try:
        from orch import config, runs_live

        most, n = config.auto_max(root), len(runs_live.auto_alive(root))
    except Exception:  # noqa: BLE001  doctor never fails on this line
        return ""
    now = "none works now" if n == 0 else f"{n} work{'s' if n == 1 else ''} now"
    held = runs_live.busy_words(own=True)
    wait = f"; none starts now: {held}" if held else ""
    return (
        f" It starts no more helpers by itself while {most} work, yours counted too ({now}{wait}); "
        f"change it with: orch config set workspace.auto_max <1-{config.HELPERS_MOST}>."
    )


def _win_processes() -> list[tuple[int, int, str]]:
    """(pid, parent pid, exe file name) of every process, from a Toolhelp snapshot (Windows only)."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    out: list[tuple[int, int, str]] = []
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = k32.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            out.append((entry.th32ProcessID, entry.th32ParentProcessID, entry.szExeFile))
            more = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return out


def _win_launcher_children(pid: int, table: list[tuple[int, int, str]]) -> list[int]:
    """The real-python child a venv launcher starts for itself: a direct child with the launcher's own image
    name (python.exe) and nothing else. Only when pid has exactly one such child; with more, which one is the
    launcher's is not certain and none is taken."""
    own = next((exe for p, _, exe in table if p == pid), None)
    if not own:
        return []
    same = [p for p, parent, exe in table if parent == pid and exe.lower() == own.lower()]
    return same if len(same) == 1 else []


def _win_terminate(pid: int) -> bool:
    """End one process with OpenProcess(PROCESS_TERMINATE) + TerminateProcess (ORCH-3361). Needs no WMI, so it
    works where taskkill answers "Access denied": a standard user signed in over SSH (a network sign-in).
    True when it ended or was already gone; False when Windows refused it (then taskkill tries)."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    # PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    h = k32.OpenProcess(0x00101001, False, pid)
    if not h:
        return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER: no such process, it is gone
    try:
        if k32.TerminateProcess(h, 1):
            # it only starts the end: True once it has ended, so the record is not dropped too early
            return k32.WaitForSingleObject(h, 5000) == 0  # WAIT_OBJECT_0
        code = wintypes.DWORD()  # refused: fine when it has ended already (someone still holds a handle)
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value != 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _win_end(pid: int) -> None:
    """End one process on Windows: TerminateProcess first, taskkill only when Windows refused that.
    Raises (OSError / SubprocessError) when both failed."""
    try:
        if _win_terminate(pid):
            return
    except (OSError, AttributeError, ValueError):
        pass  # no ctypes call possible here: taskkill decides
    _win_taskkill(pid)


def _win_taskkill(pid: int) -> None:
    _run(
        ["taskkill", "/PID", str(pid), "/F"],  # no /T: it would also end helpers the service started detached
        capture_output=True,
        timeout=5,
        check=True,
        creationflags=0x08000000,  # CREATE_NO_WINDOW
    )


def stop_tree(pid: int, *, verified: Callable[[], bool]) -> bool:
    """Stop only a recorded service, after its caller's full identity check.

    Windows: the service and the real-python child its venv launcher starts, never the rest of the tree
    (a tree kill would end merge queue runners and helpers the service started, which must keep working).
    Never walk up to a parent (which may not be ours). POSIX retains single-pid SIGTERM.
    Each process ends by TerminateProcess (no WMI: it works over SSH too), taskkill only as a fallback.
    A failure is surfaced so callers keep the record for a later stop attempt.
    """
    if type(pid) is not int or pid <= 1 or not verified():
        return False
    if sys.platform == "win32":
        try:
            try:
                targets = [pid, *_win_launcher_children(pid, _win_processes())]
            except (OSError, ValueError, AttributeError):
                targets = [pid]  # no process list: the recorded pid alone
            for target in reversed(targets):  # the child first, so the launcher does not start another
                _win_end(target)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError("The service could not be stopped. Try again in a moment.") from exc
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    return True


def _port_free(port: int) -> bool:
    """One look: is nothing listening on 127.0.0.1:port? Windows refuses a connection to a free port only
    after 2 s (ORCH-6486: a short probe never saw one), so there the port is taken for a moment instead."""
    if os.name == "nt":
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                return False
        return True
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.1):
            return False
    except ConnectionRefusedError:
        return True
    except OSError:
        return False  # an inconclusive probe does not establish that the port is free


def end_on_stop_signal(last: Callable[[], object] | None = None) -> None:
    """How a server ends on the stop signal (`stop_tree`, `orch stop`): its main thread leaves with
    SystemExit(0), so its `finally` parts run; `last` is called first. Call it once, in the main thread.

    A handler alone is not enough (ORCH-6498): Linux can hand the signal to a side thread that is just
    starting a program. Python runs the handler in the main thread only, once that wakes up: a server asleep
    for an hour kept its port that long, though stop had said "stopped". So a thread wakes the main one."""
    told = threading.Event()

    def stop(*_):
        told.set()
        if last is not None:
            last()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    if sys.platform == "win32":
        return  # a stop is TerminateProcess there: no handler runs
    main = threading.main_thread().ident
    r, w = os.pipe()  # Python writes the number of every signal here at once, whichever thread it landed on
    os.set_blocking(w, False)
    signal.set_wakeup_fd(w, warn_on_full_buffer=False)

    def wake() -> None:
        while got := os.read(r, 1):
            while got[0] == signal.SIGTERM and not told.wait(0.2):
                signal.pthread_kill(main, signal.SIGTERM)

    threading.Thread(target=wake, daemon=True, name="orch-stop-signal").start()


def wait_port_free(port: int, timeout: float = 5.0) -> bool:
    """Allow an exiting local server time to release its listening port before starting another."""
    end = time.monotonic() + timeout
    while True:
        if _port_free(port):
            return True
        remaining = end - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.1, remaining))


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# the system's own ps, never one a caller's PATH puts first: a start time and the process tree are proofs
PS = next((p for p in ("/bin/ps", "/usr/bin/ps") if os.path.exists(p)), "ps")


def pid_started(pid: int) -> str | None:
    """Start time of a process as the OS reports it (guards against pid reuse), else None."""
    if not isinstance(pid, int) or pid <= 1:
        return None
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k = ctypes.windll.kernel32
            k.OpenProcess.restype = wintypes.HANDLE
            h = k.OpenProcess(0x1000, False, pid)
            if not h:
                return None
            try:
                c, e, kt, ut = (wintypes.FILETIME() for _ in range(4))
                if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in (c, e, kt, ut))):
                    return None
                ticks = (c.dwHighDateTime << 32) | c.dwLowDateTime
                return _iso(ticks / 1e7 - 11644473600)
            finally:
                k.CloseHandle(h)
        try:
            r = subprocess.run(
                [PS, "-o", "lstart=", "-p", str(pid)],
                capture_output=True,
                text=True,
                timeout=5,
                env={**os.environ, "LC_ALL": "C", "LANG": "C"},
            )
            text = " ".join(r.stdout.split())
        except (OSError, subprocess.SubprocessError):  # no ps here (minimal Linux container)
            text = ""
        if not text:
            return _proc_started(pid)  # Linux /proc; None elsewhere or when the process is gone
        return _iso(time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y")))
    except Exception:
        return None


_btime: int | None = None
APPROX_SECONDS = 2  # start times of one pid compare within this (boot time drifts a second; ps has 1 s steps)


def _proc_started(pid: int) -> str | None:
    """Linux: start time from /proc (no ps, no locale: minimal containers have no procps), else None.
    Plain ISO like every stored start time; the boot time is read once per process so one process always
    sees one value."""
    global _btime
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        ticks = int(fields[19])  # field 22 (starttime), after pid and comm
        if _btime is None:
            with open("/proc/stat", encoding="utf-8") as f:
                _btime = next(int(line.split()[1]) for line in f if line.startswith("btime "))
        return _iso(_btime + ticks // os.sysconf("SC_CLK_TCK"))
    except (OSError, IndexError, ValueError, StopIteration, AttributeError):
        return None


def same_start(a: str, b: str) -> bool:
    """Two start times of one pid are the same process: equal within APPROX_SECONDS.
    (A reused pid that close in time would need a full pid wraparound within 2 s.)"""
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    if a == b:
        return True
    try:
        fa, fb = (datetime.strptime(x, "%Y-%m-%dT%H:%M:%SZ") for x in (a, b))
    except ValueError:
        return False
    return abs((fa - fb).total_seconds()) <= APPROX_SECONDS


# Windows refuses to replace or delete a file another process has open (Python opens files without
# FILE_SHARE_DELETE), and our small JSON files are read lock-free all the time. That refusal is
# momentary, so it is waited out here, in the one place every replace/delete of such a file goes through.
_FILE_BUSY = os.name == "nt"
FILE_BUSY_SECONDS = 5.0


def replace(src, dst) -> None:
    """os.replace that waits out a reader holding the target open (Windows only)."""
    _wait_free(lambda: os.replace(src, dst))


_swept: set[str] = set()
STALE_TMP_SECONDS = 3600


def sweep_tmp(folder, older_than: float = STALE_TMP_SECONDS) -> int:
    """Delete `.tmp-*` files in folder not touched for `older_than` seconds (a dead writer's leftovers)."""
    n, cutoff = 0, time.time() - older_than
    try:
        names = [e for e in Path(folder).glob(".tmp-*") if e.is_file()]
    except OSError:
        return 0
    for e in names:
        try:
            if e.stat().st_mtime < cutoff:
                e.unlink()
                n += 1
        except OSError:
            pass
    return n


def write_text_atomic(
    path, text: str, *, prefix: str = ".tmp-", suffix: str = ".json", fsync: bool = False
) -> None:
    """Write text to path through a temp file in the same folder. The temp never outlives a failed write
    (Windows: os.replace fails while another program holds the target), and the first write of a process
    sweeps old `.tmp-*` leftovers of the folder. fsync: the new text is on disk before it replaces the old
    (a record that must survive a power cut). Raises the OSError; best-effort callers catch it."""
    import tempfile

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    key = os.path.normcase(str(p.parent))
    if key not in _swept:
        _swept.add(key)
        sweep_tmp(p.parent)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=prefix, suffix=suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            if fsync:
                f.flush()
                os.fsync(f.fileno())
        replace(tmp, p)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def unlink(path) -> None:
    """Path.unlink(missing_ok=True) that waits out a reader holding the file open (Windows only)."""
    _wait_free(lambda: Path(path).unlink(missing_ok=True))


def _wait_free(op) -> None:
    end = time.monotonic() + FILE_BUSY_SECONDS
    while True:
        try:
            return op()
        except PermissionError:
            if not _FILE_BUSY or time.monotonic() > end:
                raise
            time.sleep(0.005)


_tokens: dict[int, str] = {}
_SPACE = "/proc/self/ns/pid"  # Linux: the process space this process counts its pids in
_FIRST_SPACE = "pid:[4026531836]"  # the system's own one: the same number on every Linux (PROC_PID_INIT_INO)
BOX = "/run/orch/net.sock"  # there only inside orch's Linux sandbox (sandbox_linux.DOOR)
OTHER_SPACE_STALE = 300.0  # the oldest a lock of another process space gets: longer than any lock is held


def own_space() -> str | None:
    """Linux: the name of this process's space when it is not the system's own (a helper in orch's sandbox,
    a container); None for everybody else, also on macOS and Windows, which have one space."""
    try:
        name = os.readlink(_SPACE)
    except OSError:
        return None
    return None if name == _FIRST_SPACE else name


def boxed() -> bool:
    """Is this process inside orch's Linux sandbox? There the pids of everybody outside mean nothing: one that
    is not found, or is another program, says nothing about the process that was written down."""
    return os.path.exists(BOX)


def own_token() -> str:
    """What a lock file holds: our pid and start time, so a reused pid is not mistaken for the holder, and our
    process space when it is not the system's own (ORCH-4382).
    Cached per pid, so a forked child does not claim its parent's token."""
    pid = os.getpid()
    if pid not in _tokens:
        space = own_space()
        _tokens[pid] = f"{pid} {pid_started(pid) or '-'}" + (f" {space}" if space else "")
    return _tokens[pid]


def lock_token() -> bytes:
    """What a lock with an age limit holds (the relay inbox, the phone view state): its holder (pid and start
    time, so a holder that died is seen at once) and a word of its own, so two threads of one process never
    hold the same token and a holder removes only the lock it made itself."""
    import secrets

    return f"{own_token()} {secrets.token_hex(4)}".encode()


def owner_dead(text: str, age: float | None = None) -> bool:
    """True only when the lock's holder is verifiably gone (pid dead, or the pid now has another start time).
    Anything we cannot read or verify counts as alive: never two holders.
    `age`: seconds since the lock was written. A holder in another process space cannot be looked up (its pid
    is not there, or is another program): only OTHER_SPACE_STALE ends such a lock. Without `age` (a mark that
    is held for hours: a service, a watcher) it stays held for a helper in the sandbox; for everybody else the
    pid decides as before, so a container that was started again finds the marks of its last life free."""
    from orch import services

    parts = text.split()
    try:
        pid = int(parts[0])
    except (IndexError, ValueError):
        return False
    space = next((p for p in parts[2:] if p.startswith("pid:[")), None)
    if space != own_space():
        if age is not None:
            return age > OTHER_SPACE_STALE
        if boxed():
            return False
    if not services.pid_alive(pid):
        return True
    started = parts[1] if len(parts) > 1 and parts[1] != "-" else None
    now = pid_started(pid) if started else None
    return bool(started and now and not same_start(now, started))


# ------------------------------------------------------------------ a browser whose sandbox Linux blocks

# ORCH-6820. Ubuntu 23.10 and later let only programs with an AppArmor profile make user namespaces; a
# downloaded Chromium has none and ends with this. orch names it and the one-time admin fix, for `orch shot`
# and the browse add-on. It never starts a browser without its sandbox to get past it.
NO_SANDBOX_SAID = "No usable sandbox"  # Chromium's own words in its error output

# Below the person's own .cache only, where Playwright puts its browser: the path goes into a command an admin
# runs, and a helper can name any other program (ORCH_SHOT_BROWSER, PLAYWRIGHT_BROWSERS_PATH). No character
# that means something to AppArmor's patterns or ends its quotes.
_USER_HOME = re.compile(r"/[\w@+ ./-]+")
_CHROMIUM = re.compile(r"/\.cache/ms-playwright/chromium-\d+/chrome-linux[\w-]*/chrome")


def userns_restricted() -> bool:
    try:
        return Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns").read_text().strip() == "1"
    except OSError:
        return False


def _in_container() -> bool:
    """Docker or Podman: the host's setting shows here, and no AppArmor profile can be added from inside."""
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")


def _user_home() -> str:
    """The person's home from the system's list of users: $HOME is whatever the caller says."""
    import pwd  # not on Windows, where nothing asks

    return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)


def browser_sandbox_message(program: str) -> str:
    """What the person reads when this browser ended because its sandbox is blocked. The first line stands
    alone: some places show only that one."""
    first = "This Linux does not let the browser protect itself (its sandbox is blocked), so it cannot start."
    if _in_container() or not userns_restricted():
        return f"{first}\nIn a container this is common: run orch outside of it. Else ask who looks after it."
    home, real = _user_home(), os.path.realpath(program)
    known = "Ubuntu allows it only for programs it knows."
    if not (_USER_HOME.fullmatch(home) and real.startswith(home) and _CHROMIUM.fullmatch(real[len(home) :])):
        which = program if program.isprintable() else "it"
        return f"{first}\n{known} Someone with admin rights adds an AppArmor profile for {which}."
    name = f"orch-chromium-{os.getuid()}"  # one per person: a second one never takes the first one's place
    lines = (
        "abi <abi/4.0>,",
        "include <tunables/global>",
        # every build, so the next update of the browser needs no new profile
        f'profile {name} "{home}/.cache/ms-playwright/chromium-*/chrome-linux*/chrome" flags=(unconfined) {{',
        "  userns,",
        "}",
    )
    file = f"/etc/apparmor.d/{name}"
    text = " ".join(map(shlex.quote, lines))
    return (
        f"{first}\n{known} Someone with admin rights runs this once, then you try again:\n"
        f"printf '%s\\n' {text} | sudo tee {file} >/dev/null && sudo apparmor_parser -r {file}\n"
    )
