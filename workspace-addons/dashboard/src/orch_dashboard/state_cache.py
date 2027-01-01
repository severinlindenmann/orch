"""The last /api/state answer, served at once; a stale copy is rebuilt by one background thread.

A request never waits for a build once a copy exists (issue: 4 to 20 s per answer with five helpers, every helper
step changed a file and every page request rebuilt the whole state). A change starts one background build; the
open pages are told "changed" (Revisions.publish) only when the new copy is stored, so the answer they then fetch
already holds it."""

import contextlib
import gzip
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import zlib
from collections import OrderedDict
from datetime import UTC, datetime
from pathlib import Path

from . import state_delta
from .data import (
    CATCH_UP,
    addon_record,
    card_tickets,
    closed_cards,
    load_counts,
    load_paused,
    load_state,
    patch_ticket,
    patch_tickets,
    rows_read,
    start_line,
    without_cards,
)
from .parts import SLOW, Parts, iso, write_note

MAX_AGE = 2.0  # without a revision watcher the copy is this old at most
# with a watcher: a poll that changed nothing costs no process; time-based values refresh this often
SAFETY_AGE = 120.0
# ... and on a big workspace less often: a refresh nobody asked for may take 1/SAFETY_COST of one processor at
# most. A build of 6 s (10,000 tickets) comes every 4 minutes instead of every 2 (ORCH-2687); a build under
# 3 s keeps the 120 s. A changed file or a click still builds at once. 40, not 20 (ORCH-5790): with nothing going on
# this refresh alone was half of what all of orch may use at rest.
SAFETY_COST = 40
# ... and 1/IDLE_SAFETY_COST once nobody clicked for IDLE_AFTER seconds (ORCH-5790): with nothing changed, this
# refresh was nearly all the dashboard did at rest. The next click is back at SAFETY_COST.
IDLE_SAFETY_COST = 100
# rest between two background builds: helpers that change files every second do not keep a build running
# without a pause (one build is a dozen `orch` processes)
MIN_GAP = 0.5
# Background builds get a budget (ORCH-2507): at 4,000 tickets a build is seconds of a whole processor, and one
# changed file a second kept builds running back to back for hours. In the long run builds may take BUILD_SHARE
# of the time; after a quiet time BUILD_BURST seconds of building are free, so a handful of changes in a row (a
# helper finishing a step, a few commands in the terminal) reach the page as fast as before. A single changed
# ticket reaches the page at once anyway (the quick copy in _changed). A person's click (quick()) fills the budget
# up again and its build never waits: while somebody works on the page, every build comes as promptly as before.
# (A build that lands seconds late redraws the page under the person's next click; a click-through failed on that.)
BUILD_SHARE = 0.25
BUILD_BURST = 10.0
# ORCH-5740: a full build takes the processor from the clicks, and each click made the one before it build again. No
# build starts while a click is being answered; when clicks follow each other (the next within CLICK_ROW seconds)
# it waits until none came for that long. Never longer than CLICK_MOST: other changes must reach the page too.
CLICK_ROW = 2.0
CLICK_MOST = 30.0
# ORCH-6693: what was clicked while a build ran is read into it before the build takes the lock that every answer needs,
# at most this many times (each time only what came since); then the rest, with the lock.
REPLAY_ROUNDS = 3
# ... and the watcher reads other changed tickets this long at most before it looks at every file again (a new question)
CATCH_UP_MOST = 1.0
# ORCH-3671: an open page nobody clicked on for IDLE_AFTER seconds (a tab left open overnight, a phone on the
# table) gets IDLE_SHARE instead: on a workspace where helpers change files all the time the builds otherwise took
# a quarter of a processor for hours. A changed ticket then waits for that build too (no quick copy in _changed),
# and the next click is back at BUILD_SHARE with the budget full.
IDLE_AFTER = 300.0
# 0.05 until ORCH-6800: what a build starts and its pages fetch come on top (own_load.py: open_cpu)
IDLE_SHARE = 0.03
# ORCH-6800: ... and the minutes before that are no reason for a quarter either. A budget is a share of the time, so a
# cheaper build only came more often. Nobody clicked for CALM_AFTER seconds: CALM_SHARE, and CALM_BURST seconds of
# building saved up at most. The first changed ticket after a build still reaches the page at once (the quick copy in
# _changed), the rest waits no longer than while somebody clicks (BUILD_REST_MOST), and a click is back at BUILD_SHARE
# with the budget full.
CALM_AFTER = 45.0
CALM_SHARE = 0.08
CALM_BURST = 2.0
# ORCH-6691: ... and the budget never keeps a change from the page longer than this, however slow the last build was.
# One build of 40 s (a slow disk, a computer under load) put the next one off for two minutes, and the page stayed
# old with changes waiting. A debt over this is forgotten, so it does not slow the builds after the next one either.
BUILD_REST_MOST = 15.0
IDLE_REST_MOST = 120.0  # nobody clicked for IDLE_AFTER: as old as an unchanged copy may get (SAFETY_AGE)
# The first request after a rest (ORCH-3504): nobody asked for ATTENTION seconds (or never, the copy is the warm
# one built at start), so no watcher looked at the files meanwhile and the copy may be minutes old. When the files
# changed, that request waits for one build begun after it, at most this long, instead of showing the old copy
# (Windows walk R75: a ticket made after `orch init --recommended` started the dashboard was missing for seconds).
# ORCH-6428: on a big workspace those 15 s were an empty page. A small one is built within this time and its first page
# holds everything; else the old copy is shown at once, says since when it is, and the build reaches the open page.
REST_WAIT = 0.7
# ORCH-4802: that wait was 10 to 18 s on a big, busy computer. When at most this many ticket files changed since the
# last full build, those tickets are read into the copy instead (as a click's answer, patch_ticket), so the first
# page still holds them, and the whole build follows on the page's event stream.
REST_PATCH = 3
# The first open right after a start (ORCH-3652): the warm build takes seconds on a big workspace (2.7 s at 6,000
# tickets) and the first page waited for all of it. Each full build is kept in SAVED (the first one at once, then
# at most every SAVE_EVERY seconds, one writer at a time); the next start answers its first requests with that copy
# while the warm build runs, and the open page is told on its event stream when the new one is stored. Not .json:
# the change watcher (events.Revisions) counts only .json files, so a save never looks like a change.
SAVED = "last-state.gz"
SAVE_EVERY = 60.0
# an older copy is no stand-in: the first page waits. The page says since when it is (_mark_old), so also one from
# before a holiday is better than an empty page (ORCH-6428; it was a day before the page could say it).
SAVED_MAX_AGE = 30 * 24 * 3600.0
# How long a first request waits for the saved copy to be read (the warm thread reads it before it builds, so
# giving up earlier would only wait for that build instead). After `orch addon add|remove` the read asks orch for
# the add-ons once.
SAVED_READ_WAIT = 15.0
TABS_WAIT = 1.0  # ... for at most this long
# a build that went on without one of these may miss a card: it says so (behind())
CARD_PARTS = frozenset(("tickets", "review", "needs"))
# The keys a page's copy may set on its own (_served): left out of the kept bytes of a copy, added per answer
PAGE_KEYS = ("now", "rev", "auto_update_note", "update_check")


def _code_mark() -> str:
    """Which dashboard code made a copy: another install (`orch update`) may shape the state differently, and its
    page would read the old copy's shape. A hash of the dashboard's modules, no version number to keep. Not the
    file times: `orch addon add` reinstalls the same code, which must not cost the copy (ORCH-6427)."""
    from . import data

    mark = hashlib.sha256()
    try:
        for module in sorted(Path(data.__file__).parent.glob("*.py")):
            body = module.read_bytes()
            mark.update(f"{module.name}:{len(body)}:".encode() + body)
    except OSError:
        return ""
    return mark.hexdigest()


# The code this process runs: taken once at the start. `orch update` changes the files under a dashboard that still
# runs, and its copies have the old code's shape (ORCH-5775).
_CODE = _code_mark()


def _addons_mark(root: Path) -> list:
    """Which add-ons were on when a copy was made: `orch addon add|remove` while the page was stopped changes the
    tabs, and the last run's copy would show a removed add-on's tab until the first build (e2e A8, ORCH-4369)."""
    from . import data

    return json.loads(json.dumps(data._addon_files_mark(root)))  # as the saved JSON reads it back (lists)


def _saved_path(root: Path) -> Path:
    from orch import runfiles

    return runfiles.run_dir(root, "dashboard") / SAVED


def read_saved(root: Path, orch_bin: str | None = None) -> dict | None:
    """The copy the last run of this dashboard kept, or None (none, too old, broken). Add-ons added or removed since:
    with `orch_bin` the copy gets the tabs as they are now, without it it is refused. The same for a copy another
    version made: right after `orch update` it is shown for the seconds the first build takes (ORCH-6428: that page
    was empty), as a copy that says since when it is; without `orch_bin` it is refused."""
    try:
        path = _saved_path(root)
        if path.is_symlink() or not path.is_file():
            return None
        doc = json.loads(gzip.decompress(path.read_bytes()))
    except Exception:  # noqa: BLE001 - a missing or broken copy only means the first page waits for the build
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("state"), dict):
        return None
    if doc.get("code") != _code_mark() and orch_bin is None:
        return None
    at = doc.get("at")
    if not isinstance(at, (int, float)) or not 0 <= time.time() - at <= SAVED_MAX_AGE:
        return None
    state = doc["state"]
    if not isinstance(state.get("tickets"), list):
        return None
    mark = _addons_mark(root)
    if doc.get("addons") != mark:  # an add-on added or removed since: its tab would be wrong
        if orch_bin is None:
            return None
        from . import data

        # not read in time: the tabs of before for the seconds the build takes, better than no page
        state = _in_time(lambda: data.corrected_addons(root, orch_bin, state), TABS_WAIT) or dict(state)
        # another revision than the copy's: a page that holds that one must take the new tabs
        state["rev"] = f"{state.get('rev', '')}-t{hashlib.sha256(repr(mark).encode()).hexdigest()[:8]}"
    return {"state": state, "at": float(at)}


def _in_time(read, seconds: float):
    """What `read()` says, or None when it fails or takes longer."""
    got = []

    def work():
        with contextlib.suppress(Exception):
            got.append(read())

    t = threading.Thread(target=work, daemon=True, name="saved-copy")
    t.start()
    t.join(seconds)
    return got[0] if got else None


def _late_cards(state: dict) -> set[str]:
    return CARD_PARTS & {x.get("part") for x in state.get("late") or []}


def write_saved(root: Path, state: dict, addons: list | None = None) -> None:
    """Keep this copy for the next start (atomic: a new file in the same folder, then renamed over the old).
    addons: _addons_mark from before the copy was built (None: now). An add-on added since then is not in the
    copy, so the next start must see that it is old."""
    doc = {
        "code": _CODE,
        "addons": _addons_mark(root) if addons is None else addons,
        "at": time.time(),
        "state": state,
    }
    body = gzip.compress(json.dumps(doc).encode(), 1)
    path = _saved_path(root)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".last-state-", suffix=".tmp")  # not .json (see SAVED)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(body)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _listed_ticket(root: Path, tid: str) -> bool:
    """A ticket the lists show: not Chat, the Manager or a session without a ticket. False when it can't say."""
    try:
        from orch import tickets as core

        return not core.is_hidden(json.loads((root / ".orch" / "tickets" / f"{tid}.json").read_bytes()))
    except Exception:  # noqa: BLE001 - no orch or a file that cannot be read: the full build says
        return False


def _newly_waits(root: Path, held: dict, tid: str) -> bool:
    """The ticket now asks the person something the copy does not hold: a new open question, or it moved to Review."""
    try:
        from orch import tickets as core

        t = json.loads((root / ".orch" / "tickets" / f"{tid}.json").read_bytes())
        if core.is_hidden(t) or t.get("status") in ("done", "dropped"):
            return False
        old = next((x for x in held.get("tickets") or [] if x.get("id") == tid), {})
        if t.get("status") == "review" and old.get("status") != "review":
            return True
        asked, known = (
            {q.get("id") for q in x.get("questions") or [] if q.get("answer") is None} for x in (t, old)
        )
        return bool(asked - known)
    except Exception:  # noqa: BLE001 - no orch or a file that cannot be read: the full build says
        return False


class _Click:
    """One click that waits for its quick copy (StateCache.patch_click)."""

    def __init__(self, tid: str):
        self.tid = tid
        self.done = False
        self.state: dict | None = None
        self.error: Exception | None = None


class StateCache:
    def __init__(self, root: Path, orch_bin: str | None, revisions=None):
        self.root, self.orch_bin, self.revisions = root, orch_bin, revisions
        self.lock = threading.Lock()
        self.first = threading.Lock()  # single flight for the first, synchronous build
        self.state: dict | None = None
        self.at = 0.0
        self.sig: str | None = None
        self.busy = False
        self.closed = False
        self.rebuild = threading.Lock()  # single flight for a synchronous rebuild after a change
        self.patching = threading.Lock()  # one quick copy at a time (see patch() and patch_click())
        self.waiting: list[_Click] = []  # the clicks on a ticket that wait for the next quick copy
        self.took = 0.0  # seconds the last full build took, of the clock or the processor (see SAFETY_COST)
        self.gen = 0  # bumped by every put(): a rebuild started earlier never overwrites a newer copy
        self.dirty = False  # a change arrived: the background builder builds (once more)
        self.ended = 0.0  # when the last background build ended (MIN_GAP)
        self.credit = BUILD_BURST  # seconds of building left in the budget; below 0 the next build waits
        self.credit_at = time.monotonic()  # when the budget was last filled up
        self.clicked = time.monotonic()  # a person's last action (active()), or the start (IDLE_AFTER)
        self.urgent = False  # a person clicked: the next build rests MIN_GAP only
        self.clicks = 0  # clicks being answered now (clicking())
        self.click_at = -CLICK_ROW  # when the last click began or was answered
        self.in_row = False  # the last click came within CLICK_ROW of the one before it
        # the quick copies made since the running full build began (see _loop): each one the function that made it, or
        # (tickets that must be read again, all tickets it read)
        self.changes: list = []
        self.owed = False  # one ticket was read in alone: what else changed follows (_catch_up)
        self.wake = threading.Event()  # ends the builder's rest early (a click, close)
        # ORCH-6428: each part of a build with its time limit and its last known value
        self.parts = Parts(again=self.kick, on_slow=self.note_slow)
        self.slow: dict[str, dict] = {}  # what Health names (note_slow)
        self.old_at: float | None = (
            None  # the copy is from before a rest, changes since are being read (_mark_old)
        )
        # fingerprints of the last revisions served (ORCH-517): a poll that holds one of them gets only the change
        self.prints: OrderedDict[str, dict] = OrderedDict()
        self.prints_lock = threading.Lock()
        self.body_lock = threading.Lock()
        self.kept_body: tuple | None = None  # the encoded and compressed stored copy: see _kept()
        self.stored = threading.Condition(self.lock)  # told whenever a copy is stored (see _wait_build)
        self.built_began = 0.0  # when the last stored full build began (a quick copy leaves it)
        self.requested: float | None = None  # the last page request (get/fresh), not the start's warm build
        self.tried_began = 0.0  # when the last background build that ended (stored or failed) began
        self.rest_since: float | None = (
            None  # a first request after a rest waits for a build begun after this
        )
        # the last run's copy (ORCH-3652), served only until the first build of this run is stored (see warm())
        self.saved: dict | None = None
        self.looks: dict = {}  # fingerprint -> the ticket files of that look, for the last few builds
        self.built_files: dict = {}  # the ticket files the last full build saw (a quick copy leaves them)
        self.rest_patching = threading.Lock()  # one request at a time brings the copy up to date after a rest
        self.looking = False  # warm() looks for the copy (set by expect_saved() before requests)
        self.saved_read = threading.Event()  # set once warm() has looked for the copy
        self.saving = False  # one writer of SAVED at a time
        self.saved_at: float | None = None  # when this run last wrote SAVED (monotonic)
        # ORCH-6431: when the first and the last change came that no stored full build holds (behind())
        self.behind_since: float | None = None
        self.behind_last = 0.0
        if revisions is not None:
            revisions.on_change = self._changed
            revisions.idle = self.idle
            revisions.cards = lambda: card_tickets(self.state)
            revisions.on_cards = self.follow_cards

    def _changed(self, tid):
        """Publish a single changed ticket and its run without waiting for unrelated workspace reads."""
        self._fell_behind()
        self._show_waiting(tid)
        with self.lock:
            # At most one quick copy between full builds: frequent run writes must not keep
            # advancing gen and discarding the build that refreshes the rest of the page.
            state, gen = self.state if self.sig is not None else None, self.gen
        try:
            # ORCH-3671: nobody acts on a page: the change waits for the next background build, which keeps to the
            # idle budget. Each quick copy reads the whole Review list again, and helpers that write a ticket every
            # few seconds kept that going for hours outside any budget.
            if tid and state and not self.idle() and any(t["id"] == tid for t in state["tickets"]):
                patched, unread = patch_tickets(self.root, self.orch_bin, state, [tid], beside=0)
                if not unread and self._store(patched, None, gen=gen):
                    self.owed = True
            self._catch_up()
        finally:
            self.kick()  # refresh the rest too, including simultaneous changes outside this ticket

    def _catch_up(self):
        """While clicks hold the full build back, what changed elsewhere (a ticket made in a terminal) does not wait
        for it: read into the copy, and into a build that runs now (_store_build). The same after one
        that was read in alone. One ticket at a time, and the cards are looked at in between: an answer given in the terminal
        waited until all of them were read (ORCH-6693)."""
        with self.lock:
            due = self.owed or self._click_rest(time.monotonic()) > 0
            self.owed = False
            if self.state is None or not due:
                return
        began = time.monotonic()
        for _ in range(CATCH_UP):
            if not self._read_in(beside=1):
                return
            if look := getattr(self.revisions, "look_at_cards", None):
                look()
            if (
                time.monotonic() - began > CATCH_UP_MOST
            ):  # clicks were read first: the next look goes on with it
                self.owed = True
                return

    def _show_waiting(self, tid):
        """ORCH-5935: somebody can watch Review for hours without a click. What newly waits for them does not wait
        for the idle budget's build: those tickets are read into the copy at once. It happens once per question or
        result, so helpers that only write to their tickets still cost nothing here. ORCH-6431: the same for what
        was decided elsewhere, and not only while idle: after one quick copy the next change waited for the whole
        build, minutes on a slow one."""
        named = [tid] if tid else list(getattr(self.revisions, "changed_tickets", ()))
        self.follow_cards(named, new=True)

    def follow_cards(self, named, new=False):
        """Read into the copy those of these tickets whose card is decided by now, and with `new` those that newly wait
        for the person: only these, so the pages have it at once (ORCH-6693)."""
        named = list(named)

        def due(held) -> list[str]:
            waits = [i for i in named if _newly_waits(self.root, held, i)] if new else []
            return list(dict.fromkeys([*waits, *closed_cards(self.root, held, named)]))

        with self.lock:
            state = self.state
        # looked at again with the lock: a click may have read the same ticket in meanwhile
        if state is not None and due(state) and self._read_in(due):
            self.owed = True

    def _settled(self, state):
        """A copy read from files a while ago, before it is stored or served: a card decided meanwhile is read again,
        so an old copy never brings it back (ORCH-6431)."""
        try:
            tids = closed_cards(self.root, state)
            return patch_tickets(self.root, self.orch_bin, state, tids, beside=0)[0] if tids else state
        except Exception:  # noqa: BLE001 - the copy as it was read; the next build says
            return state

    def _fell_behind(self):
        with self.lock:
            self.behind_last = time.monotonic()
            if self.behind_since is None:
                self.behind_since = self.behind_last

    def behind(self) -> float:
        """Seconds since the first change that is not all in the served copy (0: it holds everything). While the last
        run's copy is served: its age."""
        with self.lock:
            if self.state is None:
                return max(0.0, time.time() - self.saved["at"]) if self.saved else 0.0
            rested = 0.0 if self.old_at is None else time.time() - self.old_at  # see _mark_old
            return max(rested, 0.0 if self.behind_since is None else time.monotonic() - self.behind_since)

    def _read_in(self, due=None, beside=0) -> bool:
        """Read the tickets `due(copy)` names, and up to `beside` others that changed, into the copy and into a full
        build that runs now (_store_build). False: the copy holds it all already."""
        with self.patching:
            with self.lock:
                held = self.state
            tids = due(held) if due else []
            if not tids and not beside:
                return False
            state = patch_tickets(self.root, self.orch_bin, held, tids, beside=beside)[0]
            if state is held:
                return False
            self._note_read(held, state, tids)
            # a late part's reading from before this change must not undo it in the next build
            self.parts.learn(state, held)
            self._store(state, None)
            if state.get("late"):  # that reading no longer calls for a build when it ends
                self.kick()
            return True

    def _note_read(self, held, state, tids, must=()):
        """(with `patching` held) What this quick copy read, for a build that runs now (_replay)."""
        read = [*tids, *rows_read(held, state)]
        with self.lock:
            self.changes.append((must, read))

    def _replay(self, state, changes):
        """A build's copy with these quick copies in it: every ticket they read, read once more, all in one go. None
        when a clicked one cannot be read just now."""
        must, tids = set(), []
        for change in changes:
            if callable(change):
                state = change(state)
                if state is None:
                    return None
            else:
                must.update(change[0])
                tids += change[1]
        if tids:
            state, unread = patch_tickets(self.root, self.orch_bin, state, list(dict.fromkeys(tids)))
            if unread & must:
                return None
        return state

    def _files_look(self, tickets=None):
        """The files' fingerprint. `tickets` (a dict): also filled with each ticket file's and run record's time and
        size, when the watcher can say (see _tickets_same); left empty when it cannot."""
        try:
            if self.revisions is None:
                return None
            if tickets is None:
                return self.revisions.fingerprint()
            try:
                return self.revisions.fingerprint(ticket_files=tickets)
            except TypeError:  # a watcher that cannot list the ticket files: the plain look
                tickets.clear()
                return self.revisions.fingerprint()
        except OSError:
            return None

    def _current(self):
        """For a page request: the watcher's last look when it runs (no folder walk per request), else a new one."""
        look = getattr(self.revisions, "current", None)
        if look is None:
            return self._files_look()
        try:
            return look()
        except OSError:
            return None

    def _build(self):
        tickets: dict = {}
        sig = self._files_look(tickets)  # before the read: a change during the build makes the copy stale
        addons = _addons_mark(self.root)  # before the read too: see write_saved
        began, cpu = time.monotonic(), time.process_time()
        state = load_state(self.root, orch_bin=self.orch_bin, with_settings=True, parts=self.parts_now())
        self.took = max(time.monotonic() - began, time.process_time() - cpu)  # it reads side by side
        if (took := time.monotonic() - began) >= SLOW:
            self.note_slow("Reading the workspace", took)
        with self.lock:
            self.looks[sig] = tickets  # the ticket files this build saw (see _tickets_same)
            while len(self.looks) > 4:
                self.looks.pop(next(iter(self.looks)))
        return state, sig, began, addons

    def parts_now(self, fresh: bool = False):
        """The parts for one build, on top of the copy the pages hold (or the last run's, right after a start)."""
        with self.lock:
            held = self.state or (self.saved or {}).get("state")
        return self.parts.build(held, fresh)

    def note_slow(self, words: str, seconds: float):
        """Health names what took this long: a part, a whole build, a page answer."""
        if self.orch_bin is None:
            return
        with self.lock:
            self.slow = {**self.slow, words: {"seconds": seconds, "at": time.time()}}
            slow = self.slow
        with contextlib.suppress(Exception):  # Health says less; the page goes on
            write_note(self.root, slow)

    def _tickets_same(self, tickets: dict) -> bool:
        """(with the lock held) No ticket file and no run record changed since the stored copy's build: what
        changed since is something else (an add-on started after the dashboard wrote its run files and pid,
        ORCH-3652). False when either side is unknown."""
        seen = self.looks.get(self.sig) if self.sig is not None else None
        return bool(tickets) and seen == tickets

    def _safety_age(self):
        """How old the copy may get with a watcher and no change: SAFETY_AGE, longer after a costly build and longer
        still while nobody uses the page."""
        return max(SAFETY_AGE, (IDLE_SAFETY_COST if self.idle() else SAFETY_COST) * self.took)

    def _store(self, state, sig, began=None, addons=None, gen=None):
        late = _late_cards(state)
        if "tickets" in late:
            began = None  # the copy held before, not a build: never saved, nothing takes it for a new one
        with self.lock:
            if gen is not None and gen != self.gen:
                return False
            if "tickets" in late and self.behind_since is None:  # as old as the copy it is
                self.behind_since = time.monotonic() - (
                    max(0.0, time.time() - self.saved["at"]) if self.saved else 0.0
                )
            self.gen += 1
            self.state, self.at, self.sig = state, time.monotonic(), sig
            if began is not None:
                self.built_began = began
                # what came after this build began reading is still missing
                if late:  # a card part shows what it said before
                    self.behind_since = self.behind_since or began
                else:
                    self.behind_since = (
                        None if self.behind_last <= began else max(began, self.behind_since or began)
                    )
                self.built_files = self.looks.get(sig) or {}
                self.old_at = None
                self.saved = None  # a build of this run: the last run's copy is never served again
            gen = self.gen
            self.stored.notify_all()
        if began is not None:
            self._save_soon(state, addons)
        if self.revisions is not None and hasattr(self.revisions, "publish"):
            self.revisions.publish(f"s{gen}-{sig or ''}")  # the pages fetch now, and get this copy
        return True

    def expect_saved(self):
        """Before the server answers its first request (server.warm): warm() looks for the last run's copy, so a
        request that comes before the copy is read waits for that read (SAVED_READ_WAIT), not for a whole build."""
        self.looking = self.orch_bin is not None

    def warm(self):
        """The start's warm build (server.warm, in a thread of its own): first the last run's copy is read, so the
        first requests get it at once instead of waiting for this build (ORCH-3652), then the build."""
        try:
            if self.orch_bin is not None and self.state is None:
                saved = read_saved(self.root, self.orch_bin)
                if saved is not None:
                    held = saved["state"]
                    # not read again in time: the decided cards go, the build that follows has the rest
                    saved["state"] = _in_time(lambda: self._settled(held), TABS_WAIT) or without_cards(
                        held, closed_cards(self.root, held)
                    )
                with self.lock:
                    if self.state is None:
                        self.saved = saved
        finally:
            self.saved_read.set()
        try:
            self.get(request=False)  # not a request: the first page still checks the files
        finally:
            with self.lock:
                self.saved = None  # stored or failed: a later request builds (or serves) this run's own copy
                self.looking = False

    def _save_soon(self, state, addons=None):
        """Keep a full build for the next start: the first at once, then at most every SAVE_EVERY seconds. Written by
        one thread at a time, never by the request that stored the copy; a newer copy waits for the next build."""
        if self.orch_bin is None:  # a snapshot or a test harness without orch: nothing to keep
            return
        now = time.monotonic()
        with self.lock:
            if self.saving or self.closed or (self.saved_at is not None and now - self.saved_at < SAVE_EVERY):
                return
            self.saving, self.saved_at = True, now

        def write():
            try:
                write_saved(self.root, state, addons)
            except Exception:  # noqa: BLE001, S110 - a copy not kept only means the next first page waits
                pass
            finally:
                with self.lock:
                    self.saving = False

        threading.Thread(target=write, daemon=True, name="state-save").start()

    def _from_saved(self, since):
        """The last run's copy while this run's first build runs (ORCH-3652), or None. The build's own copy is
        published when stored and the open page fetches it then; this request does not wait for a build after the
        rest either (the watcher it woke builds again when the files changed meanwhile)."""
        if not self.looking:
            return None  # no warm start: no copy is looked for, the request builds (as before)
        self.saved_read.wait(SAVED_READ_WAIT)
        with self.lock:
            saved = self.saved
            if saved is None or self.state is not None:
                return None
            if self.rest_since == since:
                self.rest_since = None
        out, _age = self._served(saved["state"], 0.0)
        self._mark_old(out, saved["at"])
        return out, max(0.0, time.time() - saved["at"])

    @staticmethod
    def _mark_old(out: dict, at: float):
        """This copy is from before a stop or a rest, and what changed since is being read: the page says so."""
        out["late"] = [{"part": "all", "words": "", "since": iso(at)}]
        out["rev"] = f"{out.get('rev', '')}-o{int(at)}"

    def _served(self, state=None, at=None):
        if state is None:
            state, at = self.state, self.at
        age = time.monotonic() - at
        out = {**state, "now": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if "auto_update_note" in state:  # the live page: read each time (it lives in the orch home, which
            from . import update  # no workspace change signals), and a new note changes the revision

            note = update.auto_note()
            if note != state["auto_update_note"]:
                out["auto_update_note"] = note
                out["rev"] = f"{state.get('rev', '')}-u{note['at'] if note else 0}"
        if "update_check" in state:  # the card after a failed self-check: in the orch home too
            from . import update

            card = update.check_card()
            if card != state["update_check"]:
                out["update_check"] = card
                out["rev"] = f"{out.get('rev', state.get('rev', ''))}-c{card['at'] if card else 0}"
        # The live page (ORCH-3569): `orch pause` and `orch resume` are one small file, read each time, so the
        # line on Review goes with the resume at once and never waits for a full build (on a busy workspace a
        # build can be minutes away).
        if "paused" in state and state.get("settings") is not None:
            paused = load_paused(self.root)
            if paused != state["paused"]:
                out["paused"] = paused
                mark = hashlib.sha1(repr(paused).encode()).hexdigest()[:8]
                out["rev"] = f"{out.get('rev', state.get('rev', ''))}-p{mark}"
        if "addon_record" in state and state.get("settings") is not None:  # in the orch home too (ORCH-5696)
            record = addon_record(self.root)
            if record != state["addon_record"]:
                out["addon_record"] = record
                mark = hashlib.sha1(repr(record).encode()).hexdigest()[:8]
                out["rev"] = f"{out.get('rev', state.get('rev', ''))}-a{mark}"
        if self.orch_bin is not None:
            self._drop_stopped(state, out)
        if state.get("start_line"):  # why the line does not move changes with the load, not with a file
            line = self.parts.build(state).now(
                "line_now", start_line, self.root, default=state["start_line"], place=False
            )
            if line != state["start_line"]:
                out["start_line"] = line
                out["rev"] = f"{out.get('rev', '')}-l{hashlib.sha1(repr(line).encode()).hexdigest()[:8]}"
        return out, max(0.0, age)

    def _drop_stopped(self, state: dict, out: dict):
        """ORCH-6950: `orch start` starts this page before Monitor, so its first copy, also kept for the next
        start, says Monitor is not running. A copy that says "stopped" is checked again as it is served, and what
        runs by now is no longer called stopped. Never the other way round: a stop is for a build to say."""
        stopped = [
            r["addon"] for r in state.get("services") or [] if r.get("running") is False and not r.get("idle")
        ]
        if not stopped:
            return
        try:
            from orch import services

            up = services.up(self.root, stopped)
        except Exception:  # noqa: BLE001 - the copy as it is; the next build says
            return
        if not up:
            return
        out["services"] = [{**r, "running": True} if r["addon"] in up else r for r in state["services"]]
        if state.get("needs"):
            gone = {f"core:down:{name}" for name in up}
            out["needs"] = [n for n in state["needs"] if n.get("id") not in gone]
        if state.get("counts"):
            with contextlib.suppress(Exception):  # the old numbers beat a failed page
                out["counts"] = load_counts(
                    state["tickets"],
                    state.get("runs") or {},
                    self.root,
                    out.get("needs"),
                    logins=state.get("logins"),
                    services=out["services"],
                    line=state.get("start_line"),
                    signins=state.get("signins"),
                )
        # part of the base revision (no "-"): a delta is then made against this copy, not the one that said stopped
        base, dash, rest = str(out.get("rev", state.get("rev", ""))).partition("-")
        out["rev"] = f"{base}.up.{'.'.join(sorted(up)).replace('-', '_')}{dash}{rest}"

    def _asked(self):
        """A request for the state: the watcher keeps looking for changes (it rests when nobody asks)."""
        touch = getattr(self.revisions, "touch", None)
        if touch is not None:
            touch()

    def _rested(self, now) -> float | None:
        """Nobody asked for a while (or never): the watcher did not look at the files since the copy was made.
        Gives the time a build must have begun after for this request, also for a second request at the same
        moment (a page asks twice as it loads) while the first one waits; None: serve the copy."""
        from .events import ATTENTION

        with self.lock:
            last, self.requested = self.requested, now
            if self.revisions is not None and (last is None or now - last > ATTENTION):
                self.rest_since = now
            return self.rest_since

    def _built_since(self, since: float) -> bool:
        """(with the lock held) a full build begun after `since` was stored, or ended without a copy"""
        return self.closed or self.tried_began >= since or self.built_began >= since

    def _wait_build(self, since: float) -> bool:
        """Start a build and wait (at most REST_WAIT) until a full build begun after `since` has ended (False: it
        has not)."""
        self.kick(urgent=True)
        with self.lock:
            built = self.stored.wait_for(lambda: self._built_since(since), REST_WAIT)
            if self.rest_since == since:
                self.rest_since = None
        return built

    def _patch_rested(self, since: float, files: dict) -> bool:
        """After a rest: read the few tickets that changed since the last full build into the copy and start that
        build, instead of waiting for it. False when that cannot say everything (no look at the files, a ticket
        file gone, too many, a ticket that cannot be read or is never listed): the request waits as before."""
        with self.rest_patching:
            with self.lock:
                if self.rest_since != since:  # the page's other request did it meanwhile
                    return True
                old = self.built_files
            if not old or not files or any(k[0] == "ticket" and k not in files for k in old):
                return False
            changed = [k[1][:-5] for k, v in files.items() if k[0] == "ticket" and old.get(k) != v]
            if not 0 < len(changed) <= REST_PATCH:
                return False
            # twice: the woken watcher may store its own quick copy of one of them meanwhile
            for _ in range(2):
                with self.lock:
                    state, gen = self.state, self.gen
                listed = {t["id"] for t in state["tickets"]}
                try:
                    for tid in changed:
                        if tid not in listed and not _listed_ticket(self.root, tid):
                            return False
                        state = patch_ticket(self.root, self.orch_bin, state, tid)
                        if state is None:
                            return False
                except Exception:  # noqa: BLE001 - the full build says what is wrong
                    return False
                self._store(state, None, gen=gen)
                with self.lock:
                    if self.state is state:
                        self.rest_since = None
                        break
            else:
                return False
        self.kick(urgent=True)
        return True

    def get(self, request: bool = True) -> tuple[dict, float]:
        """The copy for a page. request=False: the start's warm build, which does not count as somebody asking."""
        self._asked()
        since = self._rested(time.monotonic()) if request else None
        if self.state is None and request:
            early = self._from_saved(since)
            if early is not None:
                return early
        if self.state is None:
            with self.first:
                if self.state is None:
                    self._store_whole(*self._build())
            with self.lock:  # this build is the one a request after a rest waits for
                if self.rest_since == since:
                    self.rest_since = None
        elif since is not None:
            # the first request after a rest (ORCH-3504): a new look at the files, not the watcher's last one (it
            # has not looked while it rested); once per rest. It waits for a build only when a ticket file or a
            # run record changed (a ticket made meanwhile must be on the first page). Other changes (the first
            # open after `orch start`: the add-ons that started after the dashboard wrote their run files and
            # pids, ORCH-3652) get the copy at once; the build they start reaches the page on its event stream.
            with self.lock:
                done = self._built_since(since)
            tickets: dict = {}
            look = None if done else self._files_look(tickets)
            with self.lock:
                same = done or look == self.sig or self._tickets_same(tickets)
                if same and self.rest_since == since:
                    self.rest_since = None
            if not same:
                if not self._patch_rested(since, tickets) and not self._wait_build(since):
                    with self.lock:
                        if not self._built_since(since):
                            self.old_at = time.time() - (time.monotonic() - self.at)
            elif look is not None and look != self.sig:
                self.kick(urgent=True)
        with self.lock:
            state, at, busy, old_at = self.state, self.at, self.busy, self.old_at
            safety = MAX_AGE if self.revisions is None else self._safety_age()
        served = self._served(state, at)  # outside the lock: it reads a few small files (ORCH-3709)
        if old_at is not None:
            self._mark_old(served[0], old_at)
        stale = served[1] >= safety
        if not busy and (stale or (self.revisions is not None and self._current() != self.sig)):
            # Changed or old: build in the background and answer with the copy now. With an open event stream the
            # page is told when the new copy is ready; without one its next poll gets it. Not while a build runs:
            # it makes the copy new, and a request for an old copy during it started one more build after it
            # (every safety rebuild ran twice while a page was open, ORCH-2507). The same for a second request
            # at the same moment (a page asks twice as it loads): its build has begun by now.
            self.kick(unless_busy=True)
        return served

    def fresh(self) -> tuple[dict, float]:
        """Rebuild now (single flight) unless a build that started after this call began has just finished."""
        self._asked()
        began = time.monotonic()
        with self.lock:
            self.requested = began
        with self.rebuild:
            look = self._files_look()  # the folder walk outside the lock: pages and the watcher wait on it
            with self.lock:
                done = self.at >= began and self.sig == look
            if not done:
                try:
                    self._store_whole(*self._build())
                except Exception:  # keep the old copy; the caller still gets an answer
                    if self.state is None:
                        raise
            with self.lock:
                state, at = self.state, self.at
            return self._served(state, at)  # its small file reads (start line, pause) outside the lock too

    def _print(self, state: dict) -> dict | None:
        rev = state_delta.base_rev(str(state.get("rev") or ""))
        if not rev:
            return None
        with self.prints_lock:  # one fingerprint per revision, made once (a few dozen ms for 500 tickets)
            fp = self.prints.get(rev)
            if fp is None:
                fp = state_delta.fingerprint(state)
                if fp is None:
                    return None
                self.prints[rev] = fp
                while len(self.prints) > state_delta.KEEP:
                    self.prints.popitem(last=False)
            return fp

    def answer(self, state: dict, have: str) -> dict:
        """The body for a poll that holds revision `have`: only what changed when `have` is one of the last
        revisions served, else the whole state. Either way this revision is remembered for the next poll."""
        cur = self._print(state)
        with self.prints_lock:
            base = self.prints.get(state_delta.base_rev(have)) if have else None
        if cur is None or base is None:
            return state
        return state_delta.delta(base, cur, state, have)

    def body(self, served: dict, gzipped: bool) -> tuple[bytes, int]:
        """The bytes of a whole copy for a page (gzip when asked) and their JSON size (ORCH-3569: every page load
        encoded and gzipped the whole state again, 0.2-0.7 s for 17 MB). The stored copy is encoded and compressed
        once without the keys a page's copy may set on its own (PAGE_KEYS, see _served); the page's values of those
        are added at the end of each answer. A copy is never changed once stored (every store is a new dict)."""
        with self.lock:
            base = self.state
        same = base is not None and all(
            k in served and served[k] is v for k, v in base.items() if k not in PAGE_KEYS
        )
        if not same or any(k not in base and k not in PAGE_KEYS for k in served):
            raw = json.dumps(served).encode()  # not a page's copy of the stored one: encoded whole
            return (gzip.compress(raw, 3) if gzipped else raw), len(raw)
        kept = self._kept(base)
        own = {k: served[k] for k in PAGE_KEYS if k in served}
        head = kept[1]
        tail = ((b", " if own and head != b"{" else b"") + json.dumps(own).encode()[1:]) if own else b"}"
        size = len(head) + len(tail)
        if not gzipped:
            return head + tail, size
        packer = kept[2].copy()  # the stream as it stood after the stored copy: only the tail is compressed
        return kept[3] + packer.compress(tail) + packer.flush(), size

    def _kept(self, base: dict) -> tuple:
        """(copy, its JSON without PAGE_KEYS and the closing brace, a gzip stream that has taken it, that stream's
        bytes so far), made once per copy: one builder at a time, the others wait for it and take its result."""
        with self.body_lock:
            kept = self.kept_body
            if kept is not None and kept[0] is base:
                return kept
            head = json.dumps({k: v for k, v in base.items() if k not in PAGE_KEYS}).encode()[:-1]
            packer = zlib.compressobj(3, zlib.DEFLATED, 31)  # 31: a gzip stream
            self.kept_body = (base, head, packer, packer.compress(head) + packer.flush(zlib.Z_SYNC_FLUSH))
            return self.kept_body

    def kick(self, *_ignored, urgent=False, unless_busy=False):
        """A change (or an old copy): one background build; a change during that build makes one more after it.
        unless_busy (a page request that found the copy changed or old): nothing when a build runs or waits."""
        with self.lock:
            if self.closed or (unless_busy and self.busy):
                return
            self.dirty = True
            if urgent:
                self.urgent = True
                self.wake.set()
            if self.busy:
                return
            self.busy = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            with self.lock:
                if not self.dirty or self.closed:
                    self.busy = False  # a kick after this check must start the next worker
                    return
            self._rest()
            with self.lock:
                if self.closed:
                    self.busy = False
                    return
                # taken after the rest: a click's quick copy stored meanwhile is what this build replaces
                self.dirty = False
                gen = self.gen
                self.changes = []
            began, cpu = time.monotonic(), time.process_time()
            try:
                self._store_build(gen, *self._build())
            except Exception as e:  # noqa: BLE001 - keep the old copy; a later change or request tries again
                with contextlib.suppress(
                    OSError, ValueError
                ):  # but say so: the page shows an old copy (ORCH-3701)
                    print(
                        f"dashboard: state build failed: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr
                    )
            finally:
                with self.lock:
                    self.ended = time.monotonic()
                    # a build reads side by side: what it took of the processor, when that is more than its time
                    # (ORCH-5741: at 10,000 tickets "a quarter" was in fact more than half of one)
                    self.credit = self._credit() - max(self.ended - began, time.process_time() - cpu)
                    self.tried_began = began  # a request waiting after a rest goes on, also when this failed
                    self.stored.notify_all()

    def _store_whole(self, state, sig, began, addons=None):
        """Store a full read that replaces whatever is held (the first build, or one a request waited for). Not
        under `patching`: a click holds that lock while it waits for the first copy."""
        for _ in range(5):
            with self.lock:
                # before the look at the tickets: a quick copy stored since makes it look again
                gen = self.gen
            state = self._settled(state)
            if self._store(state, sig, began, addons, gen=gen):
                return state
        self._store(state, sig, began, addons)
        return state

    def _store_build(self, gen, state, sig, began, addons=None):
        """Store a full build. Clicks answered while it ran are put into it (ORCH-5740: it was thrown away, and while
        somebody clicked on, no build ever landed); any other newer copy still wins. Nearly all of them are read
        before the lock is taken: an answer that came meanwhile waited for all (ORCH-6693: 13 s for 24 clicks where
        one ticket took a quarter second)."""
        done = 0
        for _ in range(REPLAY_ROUNDS):
            with self.lock:
                changes, moved = list(self.changes), self.gen - gen
            if moved > len(changes) or len(changes) - done <= 1:
                break
            state = self._replay(state, changes[done:])
            if state is None:  # cannot be read just now: the next build (it is due) has it
                return
            done = len(changes)
        with self.patching:
            with self.lock:
                changes, moved = self.changes, self.gen - gen
                self.changes = []
            if moved and moved == len(changes):
                state = self._replay(state, changes[done:])
                if state is None:  # as above
                    return
                gen += moved
            if not self._store(self._settled(state), sig, began, addons, gen=gen):
                # ORCH-6983: thrown away, yet it may hold what the newer copy still names as late. The reading it
                # took calls for no build of its own (it ended in time), so the page would keep "still loading".
                with self.lock:
                    if (self.state or {}).get("late"):
                        self.dirty = True

    @contextlib.contextmanager
    def clicking(self):
        """Around the answer to a person's click: no full build starts meanwhile (CLICK_ROW)."""
        with self.lock:
            now = time.monotonic()
            self.in_row = self.clicks > 0 or now - self.click_at < CLICK_ROW
            self.clicks, self.click_at = self.clicks + 1, now
        try:
            yield
        finally:
            with self.lock:
                self.clicks, self.click_at = self.clicks - 1, time.monotonic()
            self.wake.set()

    def _click_rest(self, since: float) -> float:
        """(with the lock held) Seconds a build that is due since `since` still leaves to the clicks."""
        if self.rest_since is not None:  # a request (it can be the click itself) waits for this build
            return 0.0
        now = time.monotonic()
        left = since + CLICK_MOST - now
        if self.clicks:
            return left
        return min(left, self.click_at + CLICK_ROW - now) if self.in_row else 0.0

    def active(self):
        """A person acted on a page (any click the server takes): the builds go back to BUILD_SHARE, and a
        builder resting at IDLE_SHARE looks at its budget again."""
        with self.lock:
            self._credit()  # the time until now still counts at the share it had
            now = time.monotonic()
            back = now - self.clicked >= IDLE_AFTER
            if now - self.clicked >= CALM_AFTER:  # somebody is back: nothing is held against the first builds
                self.credit = BUILD_BURST
            self.clicked = now
        self.wake.set()
        look_again = getattr(self.revisions, "look_again", None)
        if back and look_again is not None:  # outside the lock: the watcher takes it while it holds its own
            look_again()

    def idle(self) -> bool:
        """Nobody acted on a page for IDLE_AFTER seconds (the watcher asks too, see events.Revisions.idle)."""
        return time.monotonic() - self.clicked >= IDLE_AFTER

    def _share(self, now):
        """(with the lock held) The share of the time builds may take: less once nobody clicked for a while."""
        return self._pace(now)[0]

    def _pace(self, now):
        """(share of the time, longest rest, most saved up) for builds, by how long ago somebody clicked."""
        since = now - self.clicked
        if since >= IDLE_AFTER:
            return IDLE_SHARE, IDLE_REST_MOST, min(CALM_BURST, BUILD_BURST)
        if since >= CALM_AFTER:
            return CALM_SHARE, BUILD_REST_MOST, min(CALM_BURST, BUILD_BURST)
        return BUILD_SHARE, BUILD_REST_MOST, BUILD_BURST

    def _credit(self):
        """The budget now (with the lock held): it fills up by the share (_share) of the time that passed. It is never
        further below zero than the longest rest (_pace) pays back."""
        now = time.monotonic()
        share, most, burst = self._pace(now)
        credit = max(self.credit, -most * share)
        self.credit = min(burst, credit + (now - self.credit_at) * share)
        self.credit_at = now
        return self.credit

    def _rest(self):
        """The pause before a background build: MIN_GAP, and until the budget is back at zero unless a person
        clicked. Clicks go first (_click_rest)."""
        since = time.monotonic()
        while True:
            with self.lock:
                owed = 0.0 if self.urgent else max(0.0, -self._credit() / self._share(time.monotonic()))
                rest = max(MIN_GAP - (time.monotonic() - self.ended), owed, self._click_rest(since))
                self.wake.clear()
                if rest <= 0 or self.closed:
                    self.urgent = False
                    return
            self.wake.wait(rest)

    def patch(self, change):
        """A click's quick copy: `change(copy)` gives the last copy with the clicked part read again (or None). One at a
        time, so two clicks at once (several tickets changed together) each build on the other's copy instead of the
        later one serving the earlier ticket's old version until the full build."""
        with self.patching:
            state = change(self.get()[0])
            if state is not None:
                with self.lock:
                    self.changes.append(change)
                self.quick(state)
            return state

    def patch_click(self, tid: str) -> dict | None:
        """A click on one ticket: the last copy with that ticket read again (None when it cannot be read). Clicks
        that arrive while a quick copy is made share the next one, so a click waits for two copies at most, however
        many came before it (ORCH-5740: one copy per click, one after the other, and on a slow computer each click
        of a row waited longer than the one before)."""
        click = _Click(tid)
        with self.lock:
            self.waiting.append(click)
        with self.patching:
            if not click.done:  # else an earlier click's copy took it in
                with self.lock:
                    group, self.waiting = self.waiting, []
                self._patch_group(group)
        if click.error is not None:
            raise click.error
        return click.state

    def _patch_group(self, group: list[_Click]):
        """(with `patching` held) One quick copy for all these clicks."""
        tids = [c.tid for c in group]
        try:
            held = self.get()[0]
            state, unread = patch_tickets(self.root, self.orch_bin, held, tids)
            if state is not held:
                self._note_read(held, state, tids, must=tids)
                self.quick(state)
            for c in group:
                c.state = None if c.tid in unread else dict(state)
        except Exception as e:  # noqa: BLE001 - each of these clicks says so itself, none waits for ever
            for c in group:
                c.error = e
        finally:
            for c in group:
                c.done = True

    def quick(self, state: dict):
        """A click's answer (the last copy with the clicked ticket read again) is served at once, and a full build
        follows in the background: it replaces this copy, and the pages are told when it is stored."""
        self._fell_behind()
        self.parts.learn(state, self.state)
        self._store(dict(state), None)  # stored as changed: it counts as old until the build has run
        self._print(state)  # the page takes this revision from the click's answer: its next poll gets a delta
        with (
            self.lock
        ):  # a person works on the page: the builds that follow (this click's, and the one for the
            self.credit, self.credit_at = BUILD_BURST, time.monotonic()  # files it changed) do not wait
            self.clicked = self.credit_at
        self.kick(urgent=True)

    def look(self):
        """The files' fingerprint now: take it BEFORE reading a state that goes to invalidate()."""
        return self._files_look()

    def invalidate(self, state: dict, look=None):
        """After a change: `state` (the fresh answer of that change) replaces the copy; a rebuild already running
        cannot overwrite it with older data. A shallow copy: the caller may add its own keys to its dict. `look`:
        the fingerprint taken before `state` was read (ORCH-3709: one taken after counted a change made during the
        read as included); without it the copy counts as changed, so a build follows."""
        self.parts.learn(state, None)
        self._print(self._store_whole(dict(state), look, None))
        if look is not None:  # a whole read of files as they are now: only a late card part misses any
            with self.lock:
                self.behind_since = (self.behind_since or time.monotonic()) if _late_cards(state) else None

    def close(self):
        with self.lock:
            self.closed = True
            self.wake.set()
            self.stored.notify_all()
        self.parts.close()
