"""The parts of a page build, each in a thread of its own with a time limit (ORCH-6428).

A build waited for its slowest part: on 27 Dec 2026 one read that asks the connected servers took 15 s, was started
a second time, and the page did not change for a minute. Now a part that is over its limit is left alone: the page
shows what that part said last, names it (`late` in the state), and is built again when the part has ended. A part
that never ends costs one waiting build, no later one: it is not started a second time while it hangs."""

from __future__ import annotations

import contextlib
import contextvars
import json
import os
import re
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

LIMIT = 5.0  # seconds a build waits for one part whose last value is known
FIRST_LIMIT = 10.0  # ... and with none: nothing can be shown for it yet
TICKETS_FIRST_LIMIT = 30.0  # the tickets with no copy at all: an empty list would read as "no tickets"
SIDE = 6  # parts at work side by side
BESIDE_TTL = 10.0  # a part that asks other computers is read again this often, never waited for
BESIDE_FIRST = 1.0  # ... only the very first time, this long
# A part that was over its limit rests as long as it took (at most REST_MOST) before it is read again.
REST_MOST = 60.0
GIVE_UP = 600.0  # a part that hangs this long is started once more
SLOW = 10.0  # seconds of a part, a build or a page answer that Health names
SLOW_SHOWN = 900.0  # Health names it this long
# What Health and the page call each part
WORDS = {
    "index": "Tickets",
    "tickets": "Tickets",
    "addon_rows": "Add-ons",
    "needs": "What needs you",
    "parked": "Parked tickets",
    "review": "Review",
    "general": "Chat",
    "chat": "Chat",
    "ticket_chats": "Ticket chats",
    "session_rows": "Sessions",
    "session_modes": "Sessions",
    "services": "Background services",
    "groups": "Group chats",
    "look": "Other workspaces",
    "settings": "Settings",
    "spend": "Time and cost",
    "runs": "Helpers at work",
    "logins": "Logins",
    "signins": "Logins",
    "start_line": "Waiting tickets",
    "counts": "Numbers",
    "spaces": "Spaces",
    "inbox": "Inbox",
    "broken_files": "Broken ticket files",
}


class Late(Exception):
    """The tickets are over their limit and a whole copy is held: the build keeps that copy."""


class _Run:
    """One reading of one part."""

    def __init__(self):
        self.began = 0.0  # monotonic, once it has a place (SIDE)
        self.wall = 0.0
        self.took = 0.0
        self.value = None
        self.error: BaseException | None = None
        self.placed = threading.Event()
        self.done = threading.Event()
        self.left = False  # a build went on without it
        self.beside = False
        self.place = True  # it takes one of the SIDE places


class _Part:
    """What is known of one part between builds."""

    def __init__(self):
        self.run: _Run | None = None
        self.has = False
        self.value = None
        self.wall = 0.0  # when the reading of `value` began
        self.began = self.ended = float("-inf")
        self.took = 0.0
        self.unread: _Run | None = None  # ended after its build went on: the next build takes it as it is
        self.asked = False  # a build wanted a new reading meanwhile


class Parts:
    """The parts of one workspace's page. `again()` is called when a part that was left alone has ended."""

    def __init__(self, again=None, on_slow=None):
        self.again = again or (lambda: None)
        self.on_slow = on_slow or (lambda words, seconds: None)
        self.lock = threading.Lock()
        self.known: dict[str, _Part] = {}
        self.places = threading.Semaphore(SIDE)
        self.times: dict[str, float] = {}  # seconds each part took last (e2e/perf/first_page.py prints them)
        self.timer: threading.Timer | None = None
        self.closed = False

    def build(self, held: dict | None = None, fresh: bool = False) -> Build:
        """fresh: a person's click waits for this build, so nothing kept is taken for a part that can be read."""
        return Build(self, held, fresh)

    def learn(self, state: dict, before: dict | None) -> None:
        """A click changed these parts of the copy: their last value is what the click left, and a reading begun
        before it no longer counts. A part a whole answer (before: None) names as late keeps its reading: its value
        there is the old one. With the tickets late the whole answer is the copy held before."""
        late = {x.get("part") for x in state.get("late") or []} if before is None else set()
        if "tickets" in late:
            return
        with self.lock:
            for name, part in self.known.items():
                if (
                    name not in late
                    and name in state
                    and (before is None or state[name] is not before.get(name))
                ):
                    part.has, part.value, part.wall = True, state[name], time.time()
                    part.began = time.monotonic()
                    part.run = part.unread = None

    def _start(self, name: str, part: _Part, fn, args, keep: bool, beside=False, place=True) -> _Run:
        """(with the lock held)"""
        run = part.run = _Run()
        run.beside = beside
        run.place = place and not beside  # one that waits for another computer takes none from the others
        ctx = contextvars.copy_context()  # the build's one look at the ticket files (data.ThreadPoolExecutor)

        def work():
            if run.place:
                self.places.acquire()
            run.wall, run.began = time.time(), time.monotonic()
            run.placed.set()
            try:
                run.value = ctx.run(fn, *args)
            except BaseException as e:  # noqa: BLE001 - the build that waits says it, or keeps the last value
                run.error = e
            run.took = time.monotonic() - run.began
            self._ended(name, part, run, keep)

        threading.Thread(target=work, daemon=True, name=f"part-{name}").start()
        return run

    def _ended(self, name: str, part: _Part, run: _Run, keep: bool) -> None:
        with self.lock:
            left = run.left
            if not left and run.place:
                self.places.release()  # one left alone gave its place back already (leave)
            mine = part.run is run
            if mine:
                part.began, part.ended, part.took = run.began, time.monotonic(), run.took
                if run.error is None and keep:
                    part.has, part.value, part.wall = True, run.value, run.wall
                if left and run.error is None:
                    part.unread = run
            self.times[name] = run.took
            run.done.set()
            closed = self.closed
        if run.took >= SLOW and not run.beside:
            self.on_slow(WORDS.get(name, name), run.took)
        if left and mine and not closed:
            self.again()

    def leave(self, name: str, run: _Run) -> None:
        """A build goes on without this reading."""
        with self.lock:
            if run.done.is_set() or run.left:
                return
            run.left = True
            if run.place:
                self.places.release()
        look = threading.Timer(max(0.0, run.began + SLOW - time.monotonic()), self._hangs, (name, run))
        look.daemon = True
        look.start()

    def _hangs(self, name: str, run: _Run) -> None:
        """Health names a part that still does not end, also at every later build."""
        if not run.done.is_set() and not self.closed:
            self.on_slow(WORDS.get(name, name), time.monotonic() - run.began)

    def _later(self, seconds: float) -> None:
        """(with the lock held) Build again once a resting part may be read."""
        if self.timer is None and not self.closed:

            def go():
                with self.lock:
                    self.timer = None
                    if self.closed:
                        return
                self.again()

            self.timer = threading.Timer(max(0.1, seconds), go)
            self.timer.daemon = True
            self.timer.start()

    def close(self) -> None:
        with self.lock:
            self.closed = True
            if self.timer is not None:
                self.timer.cancel()


class _Taken:
    """What a build gets for one part: result() never waits longer than its limit."""

    def __init__(self, build: Build, name: str, run: _Run | None, limit: float, default, late=False):
        self.build, self.name, self.run, self.limit, self.default = build, name, run, limit, default
        self.late = late  # known already: it still hangs from an earlier build
        build.taken.append(self)

    def result(self):
        b, run = self.build, self.run
        if run is None:
            return b.last(self.name, self.default, late=self.late)
        run.placed.wait(FIRST_LIMIT * len(WORDS))  # the parts before it have a limit too
        if run.done.wait(max(0.0, run.began + self.limit - time.monotonic()) if run.began else 0.0):
            if run.error is None:
                return run.value
            if not b.knows(self.name):
                raise run.error
            return b.last(self.name, self.default)
        if not run.beside:
            b.parts.leave(self.name, run)
        return b.last(self.name, self.default, late=True)


class Build:
    """The parts of one build. `held`: the copy the page shows now, for a part that never ended in this run."""

    def __init__(self, parts: Parts, held: dict | None, fresh: bool = False):
        self.parts, self.held, self.fresh = parts, held, fresh
        self.missing: dict[str, float | None] = {}  # late part -> when its shown value was read
        self.taken: list[_Taken] = []

    def settle(self) -> None:
        """This build ends early: the tickets are late. The parts it started are still waited for, each at most its
        limit, so one that hangs is named and gives its place back; else the next build would start it once more. One
        that hangs from an earlier build stays named too, as its value is the old one."""
        for taken in self.taken:
            if taken.name not in self.missing:
                with contextlib.suppress(Exception):  # the page keeps the copy it has
                    taken.result()
        with self.parts.lock:
            left = [
                n for n, p in self.parts.known.items() if p.run and p.run.left and not p.run.done.is_set()
            ]
        for name in left:
            if name not in self.missing:
                self.last(name, None, late=True)

    def knows(self, name: str) -> bool:
        part = self.parts.known.get(name)
        return bool(part and part.has) or (self.held is not None and name in self.held)

    def last(self, name: str, default, late: bool = False):
        run = self.parts.known[name].run if late and name in self.parts.known else None
        if run is not None and run.left and time.monotonic() - run.began >= SLOW:
            self.parts._hangs(name, run)
        with self.parts.lock:
            part = self.parts.known.get(name)
            has, value, wall = (part.has, part.value, part.wall) if part else (False, None, 0.0)
        if late:
            self.missing[name] = wall if has else None
        if name == "tickets":
            if self.held is not None:
                raise Late(name)
            return default
        if has:
            return value
        return self.held[name] if self.held is not None and name in self.held else default

    def start(self, name: str, fn, *args, default=None, beside: bool = False, place: bool = True) -> _Taken:
        """Read this part now, side by side with the others. `beside`: it asks other computers, so its last value
        is taken at once and a new one is shown when it is there."""
        p, now = self.parts, time.monotonic()
        with p.lock:
            part = p.known.setdefault(name, _Part())
            run = part.run
            known = part.has or (self.held is not None and name in self.held)
            hangs = run is not None and not run.done.is_set() and now - run.began < GIVE_UP
            if beside:
                if hangs or (part.has and not self.fresh and now - part.began < BESIDE_TTL):
                    return _Taken(self, name, None, 0.0, default, late=not known)
                before = part.value if part.has else (self.held or {}).get(name)
                run = p._start(name, part, fn, args, True, beside=True)
                if self.fresh:
                    return _Taken(self, name, run, LIMIT, default)
                threading.Thread(
                    target=self._beside, args=(run, before), daemon=True, name=f"beside-{name}"
                ).start()
                return _Taken(self, name, None if known else run, BESIDE_FIRST, default)
            if hangs and run.left:
                part.asked = True
                return _Taken(self, name, None, 0.0, default, late=True)
            if part.unread is not None:
                run, part.unread = part.unread, None
                if not self.fresh:
                    if part.asked:  # something changed while it was read
                        part.asked = False
                        p._later(min(part.took, REST_MOST))
                    return _Taken(self, name, run, 0.0, default)
            rest = part.ended + min(part.took, REST_MOST) - now
            if part.has and part.took > LIMIT and rest > 0 and not self.fresh:
                p._later(rest)
                return _Taken(self, name, None, 0.0, default)
            limit = LIMIT if known else FIRST_LIMIT
            if name == "tickets" and self.held is None:
                limit = TICKETS_FIRST_LIMIT
            return _Taken(
                self, name, p._start(name, part, fn, args, name != "tickets", place=place), limit, default
            )

    def _beside(self, run: _Run, before) -> None:
        """A new reading beside the build ended: build again when it says something else than the page shows."""
        run.done.wait()
        if run.error is None and run.value != before and not self.parts.closed:
            self.parts.again()

    def now(self, name: str, fn, *args, default=None, place: bool = True):
        """Read this part and wait for it, at most its limit. place=False: a page answer waits for it, so it does not
        queue behind the parts of a build that runs meanwhile (10 to 20 s on a busy computer)."""
        return self.start(name, fn, *args, default=default, place=place).result()

    def late(self) -> list[dict]:
        """The parts this build went on without, for the page: [{part, words, since}] (since: when the shown value
        was read; None when nothing is known yet)."""
        return [
            {"part": n, "words": WORDS.get(n, n), "since": iso(at) if at else None}
            for n, at in self.missing.items()
        ]


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


PAGES = {"/api/tickets": "Tickets page", "/api/sessions": "Live page", "/api/links": "Shared files"}


class Waiting:
    """The page answers being made now. One over SLOW seconds is named in Health, also while it still does not
    answer: each new request looks at the ones before it."""

    def __init__(self, on_slow):
        self.on_slow, self.lock, self.now = on_slow, threading.Lock(), {}

    @staticmethod
    def counts(path: str) -> bool:
        """An answer a person waits for: not a stream that stays open, not an add-on's own page."""
        return path == "/" or (
            path.startswith("/api/") and not re.search(r"event|stream|activity|term", path)
        )

    @contextlib.contextmanager
    def on(self, path: str):
        if not self.counts(path):
            yield
            return
        key, began = object(), time.monotonic()
        with self.lock:
            others = [(p, began - at) for p, at in self.now.values() if began - at >= SLOW]
            self.now[key] = (path, began)
        for p, took in others:
            self._say(p, took)
        try:
            yield
        finally:
            with self.lock:
                self.now.pop(key, None)
            if (took := time.monotonic() - began) >= SLOW:
                self._say(path, took)

    def _say(self, path: str, took: float) -> None:
        self.on_slow(PAGES.get(path, "The page"), took)


# ---- what Health says -------------------------------------------------------------------------------------------

NOTE = "slow-parts"  # in .orch/run/dashboard; not .json: the change watcher counts those as news (events.py)


def note_path(root: Path) -> Path:
    from orch import runfiles

    return runfiles.run_dir(root, "dashboard") / NOTE


def write_note(root: Path, slow: dict[str, dict]) -> None:
    """Keep what was slow for `orch dashboard health` (atomic). slow: {words: {"seconds", "at"}}."""
    path = note_path(root)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".slow-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(slow, f)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def read_note(root: Path, now: float | None = None) -> list[dict]:
    """[{words, seconds}] of the last SLOW_SHOWN seconds, slowest first."""
    now = time.time() if now is None else now
    try:
        path = note_path(root)
        doc = {} if path.is_symlink() else json.loads(path.read_text(encoding="utf-8"))
        rows = [
            {"words": str(k)[:60], "seconds": float(v["seconds"])}
            for k, v in doc.items()
            if 0 <= now - float(v["at"]) <= SLOW_SHOWN
        ]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return []
    return sorted(rows, key=lambda r: -r["seconds"])


def health_doc(root: Path, now: float | None = None) -> dict:
    """The dashboard's part of the Health card on Home: a chip per slow part, nothing on a normal day."""
    now = time.time() if now is None else now
    chips = [
        {"label": f"Slow: {r['words']}, {r['seconds']:.0f} s", "tone": "warn"} for r in read_note(root, now)
    ][:4]
    return {
        "schema": "orch.addon-view/1",
        "generated_at": iso(now),
        "blocks": [{"type": "chips", "items": chips}] if chips else [],
    }
