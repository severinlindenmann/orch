"""One bounded revision watcher per server, running only while streams are open."""

import contextlib
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

# Files in .orch/run that a state build reads AND writes itself (a cache, a "last seen" time): a change there is no
# news for the page. Counted, every build changed them, the change started the next build and told every open page
# to fetch the state again, over and over while nothing happened (ORCH-522).
READER_CACHES = frozenset(
    {"last-seen.json", "ticket-index.json", "pull-checks.json", "usage-cache.json", "needs-cache"}
)
# Files in .orch/run that a background pass writes once a minute with the time of its look (ORCH-5790). The page shows
# little of them, so that part counts and not the file (Revisions.notes_mark).
MINUTE_NOTES = frozenset({"tend.json", "own-passes.json"})
# Folders in .orch/run that hold no state of their own: output logs, messages waiting for a helper (.jsonl) and
# the record of the lines this computer wrote (written only together with its ticket file, which is counted).
# They are the big ones (13,000 of 13,500 files in one workspace), and a look listed every entry in them
# (ORCH-2687).
NOT_STATE = frozenset({"logs", "pending", "own-lines"})
# The watcher rests at least this many times as long as one look took: a big workspace is looked at less often
# instead of keeping a processor busy. After QUIET_LOOKS looks that found nothing new it rests QUIET_FACTOR times
# as long, until the next change (ORCH-2507: with 11,000 files in .orch/run the looks alone were a fifth of a
# processor for as long as a tab stayed open). 16, not 8 (ORCH-5741): at 10,000 tickets a look of 0.1 s still sees a
# change within 1.6 s, for half the processor; a small workspace looks 4 times a second as before.
REST_FACTOR = 16
QUIET_FACTOR = 24
QUIET_LOOKS = 3
# ORCH-6800: nobody acted on a page for a while (Revisions.idle): looks at QUIET_FACTOR, each at every file because
# helpers write all the time, were the biggest part of what an untouched page cost. It then looks at every file only when
# a folder moved, and rests IDLE_FACTOR times a full look, at most IDLE_MOST seconds (somebody may watch Review without
# a click: a new question shows after the next look). Somebody coming back ends the rest (look_again).
IDLE_FACTOR = 80
IDLE_MOST = 5.0
# ORCH-5790: orch writes a file by putting a new one in the old one's place, which moves the folder's own time. A quiet
# watcher therefore looks at the few folders each time, and at every file only when a folder moved or FULL_FACTOR times
# a full look has passed (at most FULL_MOST seconds): that finds a file somebody changed in place, by hand.
FULL_FACTOR = 100
FULL_MOST = 15.0
# Nobody asked for the state this long (a hidden tab keeps its stream open but does not poll, a shown one asks
# every 20 s): the watcher stops looking and no build starts, until the next request (ORCH-2507: a forgotten tab
# on a busy workspace kept one processor at 100% for hours, one full build after the other for nobody).
ATTENTION = 60.0
# ORCH-6431: a look at every file comes seconds apart on a big workspace. The few tickets with a card on Review are
# looked at this often in between (one stat each), so an answer given elsewhere leaves the open pages at once.
CARD_LOOK = 0.5


class Revisions:
    def __init__(self, root):
        self.root = root
        self.condition = threading.Condition()
        self.clients = 0
        self.thread = None
        self.rev = ""  # what the event stream sends: the files' state, or the stored copy's mark
        self.seen = ""  # the files' state the watcher saw last
        self.ticket_files = {}
        self.changed_tickets = []  # the tickets of the last change the watcher saw
        self.closed = False
        self.folders = []  # the folders the last full look went through (_folders_mark)
        self.asked = time.monotonic()  # the last request for the state, or the last stream opened (ATTENTION)
        # look_again() was called: the watcher's rest ends, also one that has not begun yet
        self.again = False
        self.resting = False  # the watcher waits for the next request: its last look may be old
        self._health = None  # the login check results file in the guarded home, once found
        self._gone = (
            None  # (tend.json's time and size, its part that counts): read again only when it changed
        )
        self._running = None  # (the running file's time and size, its mark): read again only when it changed
        # set by the state cache: a file change starts its background build, and the pages are told by publish()
        # when the new copy is ready (told at the change itself, every page asked while the copy was old)
        self.on_change = None
        # set by the state cache too: True when nobody acted on a page for a while (ORCH-3671). The watcher then
        # rests IDLE_FACTOR times a look even while files change: helpers at work change some file every few
        # seconds, and looks at REST_FACTOR alone were a tenth of a processor for a tab nobody used.
        self.idle = None
        # set by the state cache: the tickets with a card on Review, and what to call when some of them changed
        self.cards = None
        self.on_cards = None
        self.card_marks = {}

    def _folders_mark(self):
        """The times of the folders the last full look went through and of the settings files: a few dozen stats."""
        rows = []
        for path in [*self.folders, *self.settings_files()]:
            try:
                st = os.stat(path, follow_symlinks=False)
                rows.append((str(path), st.st_mtime_ns, st.st_size, st.st_ino))
            except OSError:
                rows.append((str(path), None))
        from .data import _own_files_mark

        return rows, self.running_mark(), _own_files_mark(self.root)

    def fingerprint(self, ticket_files=None):
        rows, folders = [], []
        # one level of .json files (ticket artifacts are not state): one scandir pass, a few dozen ms at 10,000
        # tickets where a walk with a stat per path took a quarter second (ORCH-522)
        # checks: the workspace's own login checks (`orch logins add|remove`), shown on Home and Settings > Helper
        # chat/dm: the conversations with other workspaces (the state's dm_mark, ORCH-5724)
        for name in ("tickets", "chat", "chat/dm", "inbox", "checks"):
            folders.append(str(self.root / ".orch" / name))
            try:
                with os.scandir(self.root / ".orch" / name) as it:
                    for e in it:
                        if not e.name.endswith(".json"):
                            continue
                        try:
                            if e.is_dir():
                                continue
                            st = e.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        rows.append((e.path, st.st_mtime_ns, st.st_size))
                        if ticket_files is not None and name == "tickets":
                            ticket_files[("ticket", e.name)] = (st.st_mtime_ns, st.st_size)
            except OSError:
                pass
        run = self.root / ".orch" / "run"
        for parent, dirs, files in os.walk(run, followlinks=False):  # run records can be nested
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(parent, d))]
            if parent == str(run):
                dirs[:] = [d for d in dirs if d not in READER_CACHES and d not in NOT_STATE]
            folders.append(parent)
            for name in files:
                if name.endswith(".json") and not (
                    parent == str(run) and (name in READER_CACHES or name in MINUTE_NOTES)
                ):
                    path = os.path.join(parent, name)
                    try:
                        st = os.stat(path, follow_symlinks=False)
                        rows.append((path, st.st_mtime_ns, st.st_size))
                        if ticket_files is not None and parent == str(run / "tickets"):
                            ticket_files[("run", name)] = (st.st_mtime_ns, st.st_size)
                    except OSError:
                        pass
        # Settings come from these files: a changed helper command (committed config) or a person's Allow (the
        # machine's approvals) must reach the open page and the cached /api/state, not only ticket changes.
        for path in self.settings_files():
            try:
                st = os.stat(path, follow_symlinks=False)
                rows.append((str(path), st.st_mtime_ns, st.st_size))
            except OSError:
                pass
        rows.append(("running", repr(self.running_mark()), 0))
        rows.append(("notes", repr(self.notes_mark()), 0))
        # add-ons made in this workspace (ORCH-4321): a helper makes or changes one while the page is open, and
        # its Made here row, banner and changed card show at once, not with the 120 s safety rebuild
        from .data import _own_files_mark

        rows.append(("own-addons", repr(_own_files_mark(self.root)), 0))
        self.folders = folders
        return hashlib.sha256(repr(sorted(rows)).encode()).hexdigest()

    def notes_mark(self):
        """What the page shows of the MINUTE_NOTES: the tickets orch continued already (core tend.continues: their
        row on Home), and whether the background service looks after this workspace (core ownpasses.runs_here)."""
        gone = ()
        with contextlib.suppress(Exception):
            path = Path(self.root) / ".orch" / "run" / "tend.json"
            st = os.stat(path)
            key = (st.st_mtime_ns, st.st_size, st.st_ino)
            if self._gone is None or self._gone[0] != key:
                data = json.loads(path.read_text(encoding="utf-8"))
                self._gone = (
                    key,
                    tuple(sorted((k, repr(v)) for k, v in data.items() if k.startswith("gone:"))),
                )
            gone = self._gone[1]
        with contextlib.suppress(Exception):
            from orch import ownpasses

            return gone, ownpasses.runs_here(self.root)
        return gone, None

    def running_mark(self):
        """Which add-ons of this workspace run now, as (add-on, pid) pairs (ORCH-2149): one started again or
        stopped changes it, so Home's "... is not running" row leaves at once and not with the 120 s safety
        rebuild. By what the file says, never by its time: `orch start` with nothing to start writes the same
        list again, and a rebuild for that cost seconds at 10,000 tickets (perf check: Review a third slower).
        The file is read again only when it changed."""
        try:
            from orch import services

            path = services.running_path()
            st = os.stat(path)
            key = (st.st_mtime_ns, st.st_size)
            if self._running is not None and self._running[0] == key:
                return self._running[1]
            here = str(Path(self.root).resolve())
            data = json.loads(path.read_text(encoding="utf-8"))
            mark = tuple(
                sorted(
                    (str(e.get("addon")), e.get("pid") if isinstance(e.get("pid"), int) else 0)
                    for e in (data if isinstance(data, list) else [])
                    if isinstance(e, dict) and e.get("workspace") == here
                )
            )
            self._running = (key, mark)
            return mark
        except Exception:  # noqa: BLE001 - no orch, no file yet or one being written: nothing runs, as far as we know
            return ()

    def current(self):
        """The files' state: what the running watcher saw last (it looks again within a moment), else a new look.
        A page request then costs no folder walk while a page is open (ORCH-522)."""
        with self.condition:
            if self.thread is not None and self.seen and not self.closed and not self.resting:
                return self.seen
        return self.fingerprint()

    def touch(self):
        """Somebody asked for the state: the watcher looks (again) for the next ATTENTION seconds."""
        with self.condition:
            self.asked = time.monotonic()
            if self.resting:
                self.condition.notify_all()

    def look_again(self):
        """Somebody is back on a page nobody used: the watcher's long rest ends now."""
        with self.condition:
            self.again = True
            self.condition.notify_all()

    def _unwatched(self):
        """Nobody asked for a while (with the lock held). Only with a state cache: without one the streams
        themselves carry every change, and nothing ever asks."""
        return self.on_change is not None and time.monotonic() - self.asked > ATTENTION

    def settings_files(self):
        files = [
            self.root / ".orch" / "config.toml",
            self.root / ".orch" / "workspace.toml",
            self.root / "workspace.toml",
            # When helpers ask you: a person writes it by hand too (ORCH-5451: the page showed the old list for 120 s)
            self.root / ".orch" / "ask-when.md",
            self.root / ".orch" / "proof.md",  # What finished work must show (ORCH-4329), the same
            # written when the relay refuses this computer, gone when it accepts it again (ORCH-5547): Settings, Relay
            # and Home's row change at once
            self.root / ".orch" / "outbox" / ".key-refused",
            # Settings, Relay: the workspaces and each one's rule (ORCH-6262), also changed in chat, on a phone or in
            # the terminal (time and size only)
            self.root / ".orch" / "secrets" / "allows.json",
            self.root / ".agents" / "skills" / "orch-relay" / "workspaces.json",
        ]
        # no orch installed or no home: the workspace files still count
        with contextlib.suppress(Exception):
            from orch import addons

            files.append(addons.home() / "agent-approvals.json")
            # the helper sandbox on or off: what a ticket is allowed shows only while it is on (ORCH-6781)
            files.append(addons.home() / "sandbox.json")
            # the add-on list (`orch addon uninstall` rewrites it): without it a removed add-on stayed in the
            # cached Settings list until the 120 s safety rebuild (ORCH-1034)
            files.append(addons.registry_path())
            # the add-ons on in this workspace (`orch addon add|remove` rewrites it): a removed add-on's tab and
            # ticket rows leave the open page at once, not after the 120 s safety rebuild
            files.append(addons.activation_path(self.root))
        # Changes made in the terminal that the page shows (ORCH-308 / #1402): the last login check result
        # (`orch logins`), git (`git add` of the orch files: the private-files card; a remote) and the saved
        # problem reports folder (its own mtime moves when a report is added or deleted; the busy notes beside
        # it are not watched).
        with contextlib.suppress(Exception):
            if self._health is None:  # found once: the guarded home does not move while the server runs
                from orch import home as orch_home

                self._health = orch_home.key_dir(self.root, create=False) / "health.json"
            files.append(self._health)
        git = self.git_dir()
        # config: a remote added or removed (the pull-request switches)
        files += [git / "index", git / "config"]
        files.append(self.root / ".orch" / "diag" / "reports")
        return files

    def git_dir(self):
        """The folder git keeps its index in: .git, or where a worktree's .git file points."""
        dot = self.root / ".git"
        with contextlib.suppress(OSError, ValueError):
            if dot.is_file():
                line = dot.read_text(encoding="utf-8", errors="replace").strip()
                if line.startswith("gitdir:"):
                    target = Path(line[len("gitdir:") :].strip())
                    return target if target.is_absolute() else self.root / target
        return dot

    def join(self):
        files = {}
        first = self.fingerprint(files)  # the folder walk happens outside the lock
        with self.condition:
            if self.closed or self.clients >= 20:
                return False
            self.clients += 1
            self.asked = time.monotonic()  # a page just opened: it is looked at
            if self.resting:
                self.condition.notify_all()
            if self.thread is None:
                self.seen = first
                self.ticket_files = files
                if self.on_change is None:
                    self.rev = first
                self.thread = threading.Thread(target=self.watch, daemon=True)
                self.thread.start()
            return True

    def leave(self):
        with self.condition:
            self.clients -= 1
            self.condition.notify_all()

    def watch(self):
        quiet = 0  # looks in a row that found nothing new
        idle = False
        mark, full, took = None, 0.0, 0.0  # the folders before the last full look, when it began, its seconds
        while True:
            began = time.monotonic()
            files = {}
            now = (
                self._folders_mark()
            )  # before the look at the files: a write during it moves a folder after this
            calm = idle or quiet >= QUIET_LOOKS
            if calm and now == mark and began - full < min(FULL_MOST, FULL_FACTOR * took):
                rev, files = self.seen, self.ticket_files
            else:
                rev = self.fingerprint(files)  # the folder walk happens outside the lock; it only publishes
                mark, full, took = now, began, time.monotonic() - began
            changed = None
            with self.condition:
                if not self.clients or self.closed:
                    self.thread = None
                    return
                quiet = quiet + 1 if rev == self.seen else 0
                if rev != self.seen:
                    self.seen = rev
                    before, self.ticket_files = self.ticket_files, files
                    if self.on_change is None:
                        self.rev = rev
                        self.condition.notify_all()
                    else:
                        changed = self.on_change
            if changed is not None:
                names = {key[1] for key in before.keys() | files.keys() if before.get(key) != files.get(key)}
                name = next(iter(names)) if len(names) == 1 else ""
                # several at once: the state cache still looks whether one of these now waits for the person
                self.changed_tickets = sorted(
                    n[:-5] for n in names if re.fullmatch(r"t_[a-z0-9]{6,16}\.json", n)
                )
                with contextlib.suppress(Exception):  # the watcher keeps running whatever the cache does
                    changed(name[:-5] if re.fullmatch(r"t_[a-z0-9]{6,16}\.json", name) else None)
            idle = False
            with contextlib.suppress(Exception):
                idle = bool(self.idle and self.idle())
            rest = max(0.25, (QUIET_FACTOR if quiet >= QUIET_LOOKS else REST_FACTOR) * took)
            if idle:
                rest = max(rest, min(IDLE_MOST, IDLE_FACTOR * took))
            self._pause(rest)
            with self.condition:
                # nobody asks: no look and no build until the next request (touch) or a newly opened page (join)
                while self.clients and not self.closed and self._unwatched():
                    self.resting = True
                    self.condition.wait(30)
                self.resting = False
                if not self.clients or self.closed:
                    self.thread = None
                    return

    def _cards_moved(self):
        """The tickets with a card whose file changed since the last such look, or that are new in the list."""
        marks = {}
        for tid in self.cards():
            with contextlib.suppress(OSError):
                st = os.stat(self.root / ".orch" / "tickets" / f"{tid}.json", follow_symlinks=False)
                marks[tid] = (st.st_mtime_ns, st.st_size, st.st_ino)
        before, self.card_marks = self.card_marks, marks
        return [t for t, m in marks.items() if before.get(t) != m]

    def look_at_cards(self):
        """Tell the state cache which tickets with a card changed. In the watcher's own thread: between two looks at
        every file, and between the other changed tickets the cache reads (ORCH-6693)."""
        if self.cards is None:
            return
        moved = []
        try:
            moved = self._cards_moved()
            if moved:
                self.on_cards(moved)
        except Exception:  # noqa: BLE001 - the watcher keeps running; the next look tries these again
            for tid in moved:
                self.card_marks.pop(tid, None)

    def _pause(self, rest):
        """The rest between two looks at every file; the tickets with a card are looked at meanwhile."""
        end = time.monotonic() + rest
        while True:
            self.look_at_cards()
            left = end - time.monotonic()
            with self.condition:
                if not self.clients or self.closed or left <= 0 or self.again:
                    self.again = False
                    return
                told = self.condition.wait(left if self.cards is None else min(left, CARD_LOOK))
            if told:  # a new copy was stored: look at every file again
                return

    def publish(self, rev):
        """The state cache stored a new copy: the open pages fetch it now."""
        with self.condition:
            if rev != self.rev:
                self.rev = rev
                self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
