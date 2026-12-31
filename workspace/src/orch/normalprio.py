"""Out of macOS's background band (ORCH-3615).

Until ORCH-3569 every add-on start ran in a launchd job of ProcessType Background. What that job left running
(the dashboard, automation, the helper tmux server) and everything those start runs at kernel priority 4,
where macOS holds back every file write while the disk is busy. The fix of the start job does not reach
processes that already run: a process cannot lift itself out of the band (setpriority, QoS and the I/O policy
all stay; probed under a Background job), and its children inherit it. What does work: posix_spawn with the
process type of an app (POSIX_SPAWN_PROC_TYPE_APP_DEFAULT), also as an exec in place (POSIX_SPAWN_SETEXEC):
same pid, same terminal and session, priority 31, and its children inherit that.

low(pid)    True when that process runs in the background band (macOS; False elsewhere or when unsure).
lift_self() When this process runs in the band, become the same command again outside it (never returns then).
            A no-op anywhere else, on any failure, and the second time (ENV marks a lifted process).
step_back(root)  The other way, wanted: with `workspace.helpers_priority = low` a helper run gives way to
            other programs (ORCH-6863). macOS: the "utility" clamp, priority 20 like a launchd job, never the
            band above (measured: it protects others as well, and file writes do not wait). Linux: nice 10.
            Not on Windows.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import sys
from pathlib import Path

from orch import config, hostslots

BAND_MAX = 4  # `ps -o pri` of a process in the background band; an app's is 31, launchd's default 20
ENV = "ORCH_PRIORITY_LIFTED"
ENV_BACK = "ORCH_PRIORITY_LOWERED"
TASKPOLICY = "/usr/sbin/taskpolicy"
NICE = 10
_APP_DEFAULT = 0x100  # POSIX_SPAWN_PROC_TYPE_APP_DEFAULT (spawn_private.h)
_SETEXEC = 0x40  # POSIX_SPAWN_SETEXEC
_SETSIGDEF = 0x04  # POSIX_SPAWN_SETSIGDEF
_SETSIGMASK = 0x08  # POSIX_SPAWN_SETSIGMASK


def priority(pid: int) -> int | None:
    """The kernel priority `ps -o pri` shows for this process; None when it cannot be read."""
    if sys.platform != "darwin" or not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None
    try:
        r = subprocess.run(
            ["/bin/ps", "-o", "pri=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
        )
        return int(r.stdout.strip()) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def low(pid: int) -> bool:
    p = priority(pid)
    return p is not None and p <= BAND_MAX


def _exec_as_app(argv: list[str], env: dict[str, str]) -> int:
    """Replace this process with argv, spawned as an app. Returns only on failure (its error number).
    Signals start as a fresh process's would: default actions (Python ignores SIGPIPE and SIGXFSZ), nothing
    blocked."""
    libc = ctypes.CDLL(None, use_errno=True)
    attr_p = ctypes.POINTER(ctypes.c_void_p)
    sigset = ctypes.c_uint32  # sigset_t on macOS
    libc.posix_spawnattr_init.argtypes = [attr_p]
    libc.posix_spawnattr_destroy.argtypes = [attr_p]
    libc.posix_spawnattr_setprocesstype_np.argtypes = [attr_p, ctypes.c_int]
    libc.posix_spawnattr_setflags.argtypes = [attr_p, ctypes.c_short]
    libc.posix_spawnattr_setsigdefault.argtypes = [attr_p, ctypes.POINTER(sigset)]
    libc.posix_spawnattr_setsigmask.argtypes = [attr_p, ctypes.POINTER(sigset)]
    libc.posix_spawn.argtypes = [
        ctypes.POINTER(ctypes.c_int),
        ctypes.c_char_p,
        ctypes.c_void_p,
        attr_p,
        ctypes.POINTER(ctypes.c_char_p),
        ctypes.POINTER(ctypes.c_char_p),
    ]
    attr = ctypes.c_void_p()
    if libc.posix_spawnattr_init(ctypes.byref(attr)) != 0:
        return -1
    try:
        every = sigset(0xFFFFFFFF)  # SIGKILL and SIGSTOP in it are ignored by the kernel
        none = sigset(0)
        flags = _SETEXEC | _SETSIGDEF | _SETSIGMASK
        if (
            libc.posix_spawnattr_setprocesstype_np(ctypes.byref(attr), _APP_DEFAULT) != 0
            or libc.posix_spawnattr_setsigdefault(ctypes.byref(attr), ctypes.byref(every)) != 0
            or libc.posix_spawnattr_setsigmask(ctypes.byref(attr), ctypes.byref(none)) != 0
            or libc.posix_spawnattr_setflags(ctypes.byref(attr), flags) != 0
        ):
            return -1
        args = (ctypes.c_char_p * (len(argv) + 1))(*[os.fsencode(a) for a in argv], None)
        envp = (ctypes.c_char_p * (len(env) + 1))(*[os.fsencode(f"{k}={v}") for k, v in env.items()], None)
        pid = ctypes.c_int()
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except (OSError, ValueError):
                pass
        return libc.posix_spawn(ctypes.byref(pid), os.fsencode(argv[0]), None, ctypes.byref(attr), args, envp)
    finally:
        libc.posix_spawnattr_destroy(ctypes.byref(attr))


def lift_self(argv: list[str] | None = None, *, exec_as_app=None, is_low=None) -> bool:
    """When this process runs in the background band: exec the same command (`argv`, default the
    interpreter's own command line) as an app, in place. Returns False when nothing was done (not macOS, not
    low, lifted already, or the exec failed: the caller simply goes on at the priority it has).
    `exec_as_app`, `is_low`: test seams."""
    if exec_as_app is None and (sys.platform != "darwin" or "PYTEST_CURRENT_TEST" in os.environ):
        return False  # a test calls the command in its own process: never exec the test run
    if os.environ.pop(ENV, None) == "1":
        return False  # lifted once already: never a loop, whatever ps says (and the mark goes no further)
    if not (is_low or low)(os.getpid()):
        return False
    cmd = list(argv) if argv is not None else list(getattr(sys, "orig_argv", []) or [])
    if not cmd:
        return False
    if argv is None:
        cmd[0] = sys.executable  # orig_argv[0] may be a bare name; exec needs the path
    env = {**os.environ, ENV: "1"}
    try:
        (exec_as_app or _exec_as_app)(cmd, env)
    except (OSError, AttributeError, ValueError, TypeError):
        pass  # the symbol is missing on this macOS, or a word cannot be passed: go on as is
    return False


def step_back(root: Path, *, execve=None, platform: str = sys.platform) -> None:
    """Give way to other programs from here on when the person set this workspace's helpers to low. macOS can
    clamp only a program at its start: the same command runs again through taskpolicy, in place (same pid and
    terminal). Any failure: the helper runs at normal priority. `execve`, `platform`: test seams."""
    if os.environ.pop(ENV_BACK, None) == "1":
        return  # clamped just now: never a loop, and the mark goes no further
    if execve is None and "PYTEST_CURRENT_TEST" in os.environ:
        return  # a test calls the command in its own process: never exec or slow the test run
    if config.helpers_priority(root) != "low":
        return
    if platform == "darwin":
        argv = list(getattr(sys, "orig_argv", []) or [])
        if argv:
            cmd = [TASKPOLICY, "-c", "utility", sys.executable, *argv[1:]]
            with contextlib.suppress(OSError):
                (execve or os.execve)(TASKPOLICY, cmd, {**os.environ, ENV_BACK: "1"})
    elif hasattr(os, "nice"):
        hostslots.lower_priority(NICE)
