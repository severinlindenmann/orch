"""The Work part of the Usage page: what the helpers did (ORCH-4795; it was the Insights page).

Three reads, one per card, each by the command a person can run too (R4.3): `orch tokens`, `orch usage week` and
`orch record counts`. They take seconds in a workspace with a long record, so nothing here runs until a person opens
Work: the Accounts part never waits for them (ORCH-4438), and nothing is read ahead. Each read is a process of its
own, so it never holds up the switching loop this server lives beside."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

TOKENS = ("tokens", "--days", "30", "--json")
WEEK = ("usage", "week", "--json")
COUNTS = ("record", "counts", "--days", "30", "--json")
FRESH = 30.0  # seconds an answer is served without reading again
LIVES = 600.0  # seconds an answer is shown at all while a new one is read
WAIT = 15.0  # seconds a request waits for a first answer (the dashboard gives an add-on 20 s)
TIMEOUT = 90  # seconds one read may take
BUSY = {"busy": True}  # the first read is still running: the page asks again


def run(root: Path, argv: tuple[str, ...]):
    """One read-only orch command's JSON answer, or None when it fails."""
    command = [sys.executable, "-I", "-P", "-m", "orch", *argv]
    try:
        r = subprocess.run(
            command, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT, check=False
        )
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        return None


class Kept:
    """One command's answer. A young one is served as it is; an older one is served at once while one read in the
    background renews it (ORCH-3584); a failed read is never kept. At most one read of it runs at a time."""

    def __init__(self, root: Path, argv: tuple[str, ...], read=run):
        self.root, self.argv, self.read = root, argv, read
        self._lock = threading.Lock()
        self._at = float("-inf")
        self._value = None
        self._job: threading.Event | None = None

    def _renew(self, job: threading.Event) -> None:
        try:
            got = self.read(self.root, self.argv)
        except Exception:  # noqa: BLE001 - a read that broke is an unknown answer, never a dead page server
            got = None
        with self._lock:
            if got is not None:
                self._at, self._value = time.monotonic(), got
            self._job = None
        job.set()

    def get(self, wait: float = WAIT):
        """The answer; None when it cannot be read; BUSY when the first read takes longer than `wait`."""
        with self._lock:
            age = time.monotonic() - self._at
            if age < FRESH:
                return self._value
            job = self._job
            if job is None:
                job = self._job = threading.Event()
                threading.Thread(target=self._renew, args=(job,), daemon=True, name="usage-work").start()
            if age < LIVES:
                return self._value
        if not job.wait(wait):
            return BUSY
        with self._lock:
            return self._value if time.monotonic() - self._at < LIVES else None


class Work:
    """The three cards of the Work part, each its own answer (GET /api/work/<card>)."""

    CARDS = ("people", "week", "used")

    def __init__(self, root: Path, read=run):
        self.root = root
        self._kept = {argv: Kept(root, argv, read) for argv in (TOKENS, WEEK, COUNTS)}

    def card(self, name: str) -> dict:
        from . import (  # with the first look at Work: the switching loop starts without them
            lists,
            team,
            weekly,
        )

        argv = {"people": TOKENS, "week": WEEK, "used": COUNTS}[name]
        answer = self._kept[argv].get()
        if answer is BUSY:
            return dict(BUSY)
        if name == "people":
            return team.build(answer, team.chosen_person(self.root))
        return weekly.view(answer) if name == "week" else lists.build(answer)
