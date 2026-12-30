"""One small interface over the computer's own service tool, one module per platform (picked by sys.platform).

Every driver works for the person's own account only: never sudo or admin rights, never a system-wide folder,
never `User=`.
The home folder for its files is `Path.home()` (tests point HOME at a temp folder)."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..store import Refused

NO_TOOL = "This computer cannot keep services running for you: {}."


class Unavailable(Refused):
    """The platform tool is missing or cannot be reached; the sentence says why."""

    def __init__(self, reason: str):
        super().__init__(NO_TOOL.format(reason))


class NoAnswer(Refused):
    """The platform tool hung: nothing is known, which is not the same as stopped."""


@dataclass
class Spec:
    """What a driver needs to know about one service, with every path made absolute."""

    sid: str
    name: str
    workspace_id: str
    argv: list[str]  # argv[0] is the program's full path
    cwd: Path
    log: Path
    auto: bool
    env: dict[str, str] = field(default_factory=dict)
    # An adopted service ("Manage with orch"): the existing label or unit and its file. The driver acts on that
    # entry and never writes, moves or renames it.
    external: str | None = None
    external_path: Path | None = None
    closes_itself: bool = (
        False  # a stop tells only its main program, which ends the ones it started (ORCH-4534)
    )


@dataclass
class Status:
    running: bool
    pid: int | None = None
    since: str | None = None  # RFC 3339 UTC, when the platform says it
    starting: bool = False  # not running yet, but the platform is still launching it (slow start under load)
    # False: the computer's service tool does not have the job loaded at all (launchd), so nothing will start it
    # again by itself; None: the platform cannot say. A job that is not loaded is stopped, not failing (ORCH-3659).
    loaded: bool | None = None
    # Windows: not running, and it cannot run now because the person is not signed in at the computer (ORCH-6669)
    signed_out: bool = False
    # the computer's service tool could not be asked: `running=False` then says nothing
    unknown: bool = False


class Driver:
    """The interface. `install` writes the platform entry and leaves the service stopped."""

    name = "none"

    def check(self) -> None:
        raise NotImplementedError

    def entry_path(self, spec: Spec) -> Path:
        raise NotImplementedError

    def install(self, spec: Spec) -> None:
        raise NotImplementedError

    def installed(self, spec: Spec) -> bool:
        """orch made this service's entry on this computer (its name holds the workspace's local id, which is never
        shared). False for a record that came with a copied, synced or cloned workspace."""
        return self.entry_path(spec).exists()

    def start(self, spec: Spec) -> None:
        raise NotImplementedError

    def stop(self, spec: Spec) -> None:
        raise NotImplementedError

    def restart(self, spec: Spec) -> None:
        raise NotImplementedError

    def set_auto(self, spec: Spec) -> None:
        """Make the entry match `spec.auto` (starts by itself after a restart or not)."""
        raise NotImplementedError

    def status(self, spec: Spec) -> Status:
        raise NotImplementedError

    def uninstall(self, spec: Spec) -> None:
        """Stop it and remove the platform entry (the log file stays)."""
        raise NotImplementedError

    def refresh(self, spec: Spec) -> bool:
        """Bring an entry an older orch wrote up to date (ORCH-3615); True when it changed. Default: nothing."""
        return False

    def switched_off(self, spec: Spec) -> bool:
        """True when the computer's service tool will not start this entry by itself, whatever the entry says
        (a launchd label switched off with `launchctl disable`). Only asked for adopted jobs."""
        return False

    def runs(self, spec: Spec) -> int | None:
        """How often the computer's service tool started it so far (a growing count), or None when it cannot say.
        The health check counts the starts orch did not ask for as failures."""
        return None


def _env_for(argv: list[str]) -> dict | None:
    """A shell without XDG_RUNTIME_DIR (a card's terminal, cron, sudo -u) still reaches the person's own service
    manager: fill it in for `--user` calls. None: the environment as it is."""
    if "--user" not in argv or os.environ.get("XDG_RUNTIME_DIR"):
        return None
    try:
        from orch.userbus import user_bus_env
    except ImportError:  # an older core: the environment as it is
        return None

    found = user_bus_env()
    return {**found, **os.environ, "XDG_RUNTIME_DIR": found["XDG_RUNTIME_DIR"]} if found else None


def run_tool(argv: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            argv,
            check=False,
            capture_output=True,
            text=True,
            errors="replace",  # Windows tools print in the console code page: never fail on one letter
            timeout=timeout,
            env=_env_for(argv),
            stdin=subprocess.DEVNULL,
            creationflags=0x08000000 if sys.platform == "win32" else 0,  # CREATE_NO_WINDOW: no console flash
        )
    except FileNotFoundError:
        raise Unavailable(f"{Path(argv[0]).name} is missing") from None
    except subprocess.TimeoutExpired:
        raise NoAnswer(
            f"{Path(argv[0]).name} did not answer within {timeout} seconds. Try again in a moment."
        ) from None


def adopted_gone(spec: Spec) -> Refused:
    return Refused(
        f"The computer's entry for {spec.name} is gone. Forget it with orch services remove {spec.sid}."
    )


def tool_failed(what: str, cp: subprocess.CompletedProcess) -> Refused:
    detail = (cp.stderr or cp.stdout or "").strip().splitlines()
    tail = f" ({detail[-1][:160]})" if detail else ""
    return Refused(f"Could not {what}{tail}. Run orch services list and try again.")


def get() -> Driver:
    """The driver for this computer, or Unavailable."""
    if sys.platform == "darwin":
        from .launchd import Launchd

        return Launchd()
    if sys.platform.startswith("linux"):
        from .systemd import Systemd

        return Systemd()
    if sys.platform == "win32":
        from .windows import Windows

        return Windows()
    raise Unavailable("only macOS, Linux and Windows are supported so far")
