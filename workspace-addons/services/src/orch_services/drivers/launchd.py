"""macOS: a LaunchAgent in the person's ~/Library/LaunchAgents, run by launchd in their own login session.

Label ch.orch.svc.<workspace id>.<id>. The plist always says KeepAlive with SuccessfulExit false (launchd brings it
back after a crash while it is loaded; a job that ends with exit code 0 stays stopped, like systemd's Restart=on-failure
and the Windows keeper, ORCH-1844) and RunAtLoad = starts by itself. Starts by itself off also disables the label (`launchctl disable`), so
launchd does not load the plist at the next login; a start enables it for the moment and disables it again."""

from __future__ import annotations

import os
import plistlib
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

from . import Driver, Spec, Status, Unavailable, adopted_gone, run_tool, tool_failed

NOT_LOADED = (3, 113)  # "Could not find service" (113) / "No such process" (3)
# `launchctl bootout` can return while the job is still ending; a `bootstrap` in that moment fails (5: Input/output
# error) and the job stayed stopped after an update (ORCH-4727). So wait until it is gone, and try a start again.
GONE_WAIT = 25.0  # seconds: launchd kills a job that does not end by itself after 20
STOP_WAIT = 3.0  # a person's Stop answers soon; the job ends on its own time
START_TRIES = 5
START_PAUSE = 1.0


def label(spec: Spec) -> str:
    return spec.external or f"ch.orch.svc.{spec.workspace_id}.{spec.sid}"


def disabled_labels(text: str) -> set[str]:
    """Labels `launchctl print-disabled <domain>` lists as switched off. Newer macOS writes `"x" => disabled`,
    older `"x" => true`. A switched-off label is not loaded at login, whatever RunAtLoad says (ORCH-1003)."""
    out = set()
    for m in re.finditer(r'^\s*"([^"\n]+)"\s*=>\s*(\S+)', text, re.MULTILINE):
        if m.group(2) in ("disabled", "true"):
            out.add(m.group(1))
    return out


def render(spec: Spec) -> bytes:
    """The plist. XML escapes every path and word; nothing is passed through a shell."""
    data = {
        "Label": label(spec),
        "ProgramArguments": list(spec.argv),
        "WorkingDirectory": str(spec.cwd),
        "StandardOutPath": str(spec.log),
        "StandardErrorPath": str(spec.log),
        "RunAtLoad": bool(spec.auto),
        "KeepAlive": {"SuccessfulExit": False},  # True also starts a job that ended on its own (ORCH-1844)
        # no ProcessType: launchd's default. Background put a person's preview or local server in the background
        # band, where every file write waited on a busy disk (ORCH-3569).
    }
    if spec.env:
        data["EnvironmentVariables"] = dict(spec.env)
    return plistlib.dumps(data, fmt=plistlib.FMT_XML, sort_keys=False)


class Launchd(Driver):
    name = "launchd"

    def __init__(self) -> None:
        self.tool = shutil.which("launchctl") or "/bin/launchctl"
        self.domain = f"gui/{os.getuid()}"

    # -- helpers
    def _run(self, *args: str) -> subprocess.CompletedProcess:
        return run_tool([self.tool, *args])

    def _target(self, spec: Spec) -> str:
        return f"{self.domain}/{label(spec)}"

    def _write(self, spec: Spec) -> None:
        if spec.external:  # adopted: the person's own plist is never rewritten
            return
        p = self.entry_path(spec)
        p.parent.mkdir(parents=True, exist_ok=True)
        spec.log.parent.mkdir(parents=True, exist_ok=True)
        spec.cwd.mkdir(parents=True, exist_ok=True)  # the home folder of a job on an external disk
        tmp = p.with_name(f".{p.name}.tmp")
        tmp.write_bytes(render(spec))
        os.replace(tmp, p)

    def _print(self, spec: Spec) -> subprocess.CompletedProcess:
        return self._run("print", self._target(spec))

    def _loaded(self, spec: Spec) -> bool:
        return self._print(spec).returncode == 0

    def _bootout(self, spec: Spec, what: str, wait: float) -> None:
        cp = self._run("bootout", self._target(spec))
        if cp.returncode in NOT_LOADED:
            return
        end = time.monotonic() + (wait if cp.returncode in (0, 36) else 0)  # 36: "now in progress"
        while self._loaded(spec):
            if time.monotonic() >= end:
                if cp.returncode != 0:
                    raise tool_failed(what, cp)
                return  # launchd said yes: it ends on its own time
            time.sleep(0.2)

    def _bootstrap(self, spec: Spec) -> None:
        for left in range(START_TRIES - 1, -1, -1):
            cp = self._run("bootstrap", self.domain, str(self.entry_path(spec)))
            if cp.returncode == 0 or self._loaded(spec):
                return
            if left:
                time.sleep(START_PAUSE)
        raise tool_failed("start it", cp)

    def _enable(self, spec: Spec, on: bool) -> None:
        cp = self._run("enable" if on else "disable", self._target(spec))
        if cp.returncode != 0:
            raise tool_failed("change whether it starts by itself", cp)

    # -- interface
    def check(self) -> None:
        if not Path(self.tool).exists():
            raise Unavailable("launchctl is missing")
        cp = self._run("print", self.domain)
        if cp.returncode != 0:
            raise Unavailable("there is no login session for your account (log in on this Mac's screen once)")

    def entry_path(self, spec: Spec) -> Path:
        if spec.external_path:
            return spec.external_path
        return Path.home() / "Library" / "LaunchAgents" / f"{label(spec)}.plist"

    def install(self, spec: Spec) -> None:
        self._write(spec)
        self._enable(spec, spec.auto)

    def start(self, spec: Spec) -> None:
        if not self.entry_path(spec).exists():
            if spec.external:
                raise adopted_gone(spec)
            self._write(spec)
        if self._loaded(spec):
            if not self.status(spec).running:
                cp = self._run("kickstart", self._target(spec))
                if cp.returncode != 0:
                    raise tool_failed("start it", cp)
            return
        if (
            not spec.external
        ):  # not loaded: launchd reads the plist now, so the job gets today's log and folder
            self._write(spec)
        self._enable(spec, True)  # a disabled label cannot be loaded
        self._bootstrap(spec)
        if not self.status(spec).running:  # a taken-over job without RunAtLoad or KeepAlive only loads
            cp = self._run("kickstart", self._target(spec))
            if cp.returncode != 0:
                raise tool_failed("start it", cp)
        if not spec.auto:
            self._enable(spec, False)  # the running job stays; launchd only skips it at the next login

    def stop(self, spec: Spec) -> None:
        if not self._loaded(spec):
            return
        self._bootout(spec, "stop it", STOP_WAIT)

    def refresh(self, spec: Spec) -> bool:
        """A plist written before ORCH-3569 says ProcessType Background: launchd runs that job, and all it starts,
        at priority 4, where every file write waits on a busy disk. Drop only that key (ORCH-3615). A loaded job
        is booted out so launchd forgets the old plist; a running (or starting) one is started again through
        start(), which reads the new one. An adopted job's plist is the person's own and never touched."""
        if spec.external:
            return False
        p = self.entry_path(spec)
        try:
            data = plistlib.loads(p.read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException):
            return False
        if not isinstance(data, dict) or data.get("ProcessType") != "Background":
            return False
        del data["ProcessType"]
        was_on = False
        if self._loaded(
            spec
        ):  # out first: when launchd refuses, the plist stays old and the next start retries
            st = self.status(spec)
            was_on = st.running or st.starting
            self._bootout(spec, "reload it", GONE_WAIT)
        tmp = p.with_name(f".{p.name}.tmp")
        tmp.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_XML, sort_keys=False))
        os.replace(tmp, p)
        if was_on:
            self.start(spec)
        return True

    def restart(self, spec: Spec) -> None:
        if not self._loaded(spec):
            self.start(spec)
            return
        cp = self._run("kickstart", "-k", self._target(spec))
        if cp.returncode != 0:
            raise tool_failed("restart it", cp)

    def set_auto(self, spec: Spec) -> None:
        self._write(spec)
        self._enable(spec, spec.auto)

    def status(self, spec: Spec) -> Status:
        cp = self._print(spec)
        if cp.returncode != 0:
            # launchd does not know the label: not loaded (after a login with auto off, ...)
            return Status(running=False, loaded=False)
        state = re.search(r"^[ \t]*state = (\S+(?: \S+)*)", cp.stdout, re.MULTILINE)  # "spawn scheduled"
        pid = re.search(r"^\s*pid = (\d+)", cp.stdout, re.MULTILINE)
        if not (state and state.group(1) == "running" and pid):
            # launchd says "spawn scheduled" or "xpcproxy" while a job is only being launched (slow under load)
            launching = bool(state) and state.group(1) in ("spawn scheduled", "xpcproxy", "running")
            return Status(running=False, starting=launching)
        n = int(pid.group(1))
        return Status(running=True, pid=n, since=_started(n))

    def switched_off(self, spec: Spec) -> bool:
        cp = self._run("print-disabled", self.domain)
        return cp.returncode == 0 and label(spec) in disabled_labels(cp.stdout)

    def last_exit(self, spec: Spec) -> int | None:
        """`last exit code = N` of `launchctl print` (78: launchd could not open the log or the folder)."""
        cp = self._print(spec)
        m = re.search(r"^\s*last exit code = (\d+)", cp.stdout, re.MULTILINE) if cp.returncode == 0 else None
        return int(m.group(1)) if m else None

    def runs(self, spec: Spec) -> int | None:
        """`runs = N` of `launchctl print` (KeepAlive starts it again after every crash)."""
        cp = self._print(spec)
        m = re.search(r"^\s*runs = (\d+)", cp.stdout, re.MULTILINE) if cp.returncode == 0 else None
        return int(m.group(1)) if m else None

    def uninstall(self, spec: Spec) -> None:
        if (
            spec.external
        ):  # never reached through the CLI (remove only forgets an adopted one); kept safe anyway
            return
        self.stop(spec)
        try:
            self.entry_path(spec).unlink()
        except FileNotFoundError:
            pass


def _started(pid: int) -> str | None:
    """Start time of a process in RFC 3339 UTC, from ps (C locale, local time)."""
    try:
        cp = subprocess.run(
            ["/bin/ps", "-o", "lstart=", "-p", str(pid)],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
        )
        t = time.strptime(" ".join(cp.stdout.split()), "%a %b %d %H:%M:%S %Y")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return datetime.fromtimestamp(time.mktime(t), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
