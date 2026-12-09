"""Start an add-on outside the process tree of the terminal that ran `orch start` (report
r-1206-1524-t_n7ktu3).

An add-on's `start` starts its long-running process and ends. That process used to stay a descendant of the
terminal: a terminal app that ends everything it started when it quits (cmux) stopped every add-on of every
workspace, even in its own process session. Here the `start` itself runs under the computer's own service
manager, so what it starts belongs to that manager and not to the terminal:

  macOS  a one-shot launchd job in the person's own login session (gui/<uid>): started at once, never started
         again (KeepAlive off), unloaded when the start ended. What the start left running stays (it was
         checked: unloading an ended job does not end the processes it started in their own session).
  Linux  `systemd-run --user --scope`: the start runs in a transient scope of the person's own systemd, not in
         the terminal's (a terminal that stops its own scope no longer reaches the add-on).

run() answers None when that is not possible here (Windows, no service manager, no login session, a test
install unless ORCH_ADDON_LAUNCH=manager); the caller then starts the add-on directly, as before. Nothing goes
through a shell; the job file holds only the add-on's clean environment (launchenv.service_env) and is removed
with its folder at the end.
"""

from __future__ import annotations

import os
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from orch import launchenv

MODE_ENV = (
    "ORCH_ADDON_LAUNCH"  # "direct": never through the service manager; "manager": also in a test install
)


@dataclass
class Done:
    returncode: int
    stdout: str
    stderr: str


class TimedOut(Exception):
    """The start did not end in time; it was stopped."""


def wanted() -> bool:
    mode = os.environ.get(MODE_ENV, "")
    if os.name == "nt" or mode == "direct":
        return False
    return mode == "manager" or not launchenv.strict()


def run(argv: list[str], cwd: Path, env: dict[str, str], timeout: float) -> Done | None:
    """Run `argv` to its end under the service manager and return its exit code and output; None when that
    is not possible here. TimedOut when it did not end within `timeout` seconds (it is stopped then)."""
    if not wanted():
        return None
    if sys.platform == "darwin":
        return _launchd(argv, cwd, env, timeout)
    if sys.platform.startswith("linux"):
        return _systemd(argv, cwd, env, timeout)
    return None


# ---- macOS ------------------------------------------------------------------------------------------------

_STATE = re.compile(
    r"^\tstate = (.+)$", re.MULTILINE
)  # the job's own state (one tab; deeper ones are endpoints)
_EXIT = re.compile(r"^\tlast exit code = (-?\d+)", re.MULTILINE)


def _launchctl() -> str | None:
    return shutil.which("launchctl") or ("/bin/launchctl" if os.path.exists("/bin/launchctl") else None)


def _launchd(argv: list[str], cwd: Path, env: dict[str, str], timeout: float) -> Done | None:
    tool = _launchctl()
    if tool is None:
        return None
    domain = f"gui/{os.getuid()}"
    label = f"ch.orch.start.{os.getpid()}.{secrets.token_hex(4)}"
    work = Path(tempfile.mkdtemp(prefix="orch-start-"))  # 0700, ours alone
    try:
        out, err = work / "out.txt", work / "err.txt"
        plist = work / "job.plist"
        data = {
            "Label": label,
            "ProgramArguments": list(argv),
            "WorkingDirectory": str(cwd),
            "EnvironmentVariables": dict(env),
            "StandardInPath": "/dev/null",
            "StandardOutPath": str(out),
            "StandardErrorPath": str(err),
            "RunAtLoad": True,
            "KeepAlive": False,
            "AbandonProcessGroup": True,  # what the start leaves running is not ended with the job
            # ORCH-3569: "Background" put what this starts (the dashboard a person waits on, and every
            # helper it starts) in macOS's background band: every file write waited behind other disk work
            # (0.5-1 s per dashboard request, a Review click 10 minutes on a busy computer), and a process
            # cannot raise itself out of it. "Standard" (as if started by hand) measured 0.1 ms for the same
            # write; "Interactive" would add an app's priority the helpers do not need.
            "ProcessType": "Standard",
        }
        fd = os.open(plist, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            plistlib.dump(data, f, fmt=plistlib.FMT_XML)
        boot = _tool([tool, "bootstrap", domain, str(plist)])
        if boot is None or boot.returncode != 0:
            return None  # no login session here (ssh), or launchd refused: start it directly
        try:
            code = _wait_launchd(tool, f"{domain}/{label}", time.monotonic() + timeout)
        finally:
            _tool([tool, "bootout", f"{domain}/{label}"])  # also stops a start that ran too long
        if code is None:
            raise TimedOut
        return Done(code, _read(out), _read(err))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _wait_launchd(tool: str, target: str, end: float) -> int | None:
    """The job's exit code once it ended; None when `end` passed first."""
    while time.monotonic() < end:
        r = _tool([tool, "print", target])
        if r is not None and r.returncode == 0:
            state = _STATE.search(r.stdout or "")
            code = _EXIT.search(r.stdout or "")
            if state and state.group(1).strip() == "not running" and code:
                return int(code.group(1))
        time.sleep(0.1)
    return None


# ---- Linux ------------------------------------------------------------------------------------------------

_NO_SCOPE = ("Failed to start transient scope", "Failed to connect to bus", "Failed to create bus connection")


def _systemd(argv: list[str], cwd: Path, env: dict[str, str], timeout: float) -> Done | None:
    tool = shutil.which("systemd-run", path=env.get("PATH") or os.defpath)
    runtime = env.get("XDG_RUNTIME_DIR") or ""
    if tool is None or not runtime or not os.path.exists(os.path.join(runtime, "bus")):
        return None
    unit = f"orch-start-{os.getpid()}-{secrets.token_hex(4)}"
    cmd = [tool, "--user", "--scope", "--quiet", "--collect", f"--unit={unit}", "--", *argv]
    try:
        r = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as e:
        raise TimedOut from e
    except OSError:
        return None
    if r.returncode != 0 and any(m in (r.stderr or "") for m in _NO_SCOPE):
        return None  # the user's systemd could not take it: start it directly
    return Done(r.returncode, r.stdout or "", r.stderr or "")


# ---- shared -----------------------------------------------------------------------------------------------


def _tool(cmd: list[str]) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
