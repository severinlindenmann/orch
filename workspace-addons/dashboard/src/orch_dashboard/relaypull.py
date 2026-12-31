"""ORCH-5125: while a page of the dashboard is open, fetch what the relay holds for this workspace
(`orch relay inbox`), so a new pair and a received text show without a terminal command. Only the automation
add-on fetched before. With automation on, its loop stays the one reader: it starts helpers from what the fetch
returns, so a second reader here would take those starts away."""

from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

from .actions import _without_agent
from .data import _argv0, _child_env

EVERY = 15.0  # seconds between two fetches
OPEN_FOR = 60.0  # a page asked for its state this recently: it is open (a hidden tab stops asking)
LOOK = 3.0  # how often the thread looks whether a fetch is due
TIMEOUT = 120.0


def wanted(root: Path) -> bool:
    """Relay is on and connected here, no automation add-on fetches, and `orch pause` is off (automation reads no
    inbox then either: what was already allowed would start)."""
    if not (Path(root) / ".orch" / "secrets" / "relay.json").is_file():
        return False
    try:
        from orch import addons, brake

        if brake.paused(Path(root)) is not None:
            return False
        on = addons.active(Path(root))
    except Exception:  # noqa: BLE001 - a stand-alone dashboard, or an unreadable answer: fetch nothing
        return False
    return "relay" in on and "automation" not in on


def env_for(root: Path, orch_bin: str) -> dict:
    """Nobody clicked: not a person's environment. Not a helper's either, when a helper started the dashboard
    (`orch relay inbox` leaves a person's review answers alone for a helper)."""
    return _child_env({**_without_agent(os.environ), "ORCH_ROOT": str(root)}, orch_bin)


def _mark(root: Path) -> tuple:
    """What a fetch changes when something came in: the record of arrivals and the list of workspaces (a new
    pair). The command's own output does not say it: a text put on a card is not in its list."""
    out = []
    for f in (".orch/inbox/arrivals.jsonl", ".agents/skills/orch-relay/workspaces.json"):
        try:
            st = (Path(root) / f).stat()
            out.append((st.st_size, st.st_mtime_ns))
        except OSError:
            out.append(None)
    return tuple(out)


def fetch(root: Path, orch_bin: str, env: dict) -> bool:
    """One `orch relay inbox`. True when something came in. Never raises; a relay that is away is no news
    (the Relay tab says so by itself)."""
    before = _mark(root)
    try:
        subprocess.run(
            [*_argv0(orch_bin), "relay", "inbox", "--json"],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return _mark(root) != before


class Puller:
    def __init__(self, root: Path, orch_bin: str, open_at, arrived, clock=time.monotonic):
        """`open_at()`: when a page last asked (None: never). `arrived()`: something came in."""
        self.root, self.orch_bin = root, orch_bin
        self.open_at, self.arrived, self.clock = open_at, arrived, clock
        self.last: float | None = None

    def step(self) -> bool:
        """Fetch when one is due. True when it fetched."""
        now, asked = self.clock(), self.open_at()
        if asked is None or now - asked > OPEN_FOR:
            return False
        if self.last is not None and now - self.last < EVERY:
            return False
        if not wanted(self.root):
            return False
        self.last = now
        if fetch(self.root, self.orch_bin, env_for(self.root, self.orch_bin)):
            self.arrived()
        return True


def start(
    root: Path, orch_bin: str, open_at, arrived, stop: threading.Event | None = None
) -> threading.Thread:
    puller = Puller(root, orch_bin, open_at, arrived)

    stop = stop or threading.Event()

    def loop():
        while not stop.wait(LOOK):
            try:
                puller.step()
            except Exception:  # noqa: BLE001, S110 - a broken fetch must never end the thread
                pass

    t = threading.Thread(target=loop, daemon=True, name="relay-pull")
    t.start()
    return t
