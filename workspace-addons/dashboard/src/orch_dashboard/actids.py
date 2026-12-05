"""Each click the page sends carries an id the page made (X-Orch-Act-Id, ORCH-580). The server remembers what an
id did for a while: a repeat of the same id (a retry after a lost answer, a double click) gets the first result
and is never run again, and the page can ask whether an id went through before it offers Retry.

Kept in memory only: a restarted dashboard forgets them. Every status answer names this run of the dashboard
(`boot`, also sent as X-Orch-Boot on /api/state): an "unknown" from another run than the one the page sent the
click to means "forgotten", never "not done", and the page says it could not tell."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections import OrderedDict

ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
TTL = 15 * 60  # seconds an id is remembered after it finished
KEEP = 256  # at most this many ids
WAIT = 600  # a repeat waits this long for the first run of its id (ticket.new with files can take a while)


class Entry:
    __slots__ = ("at", "caller", "done", "op", "reply", "result", "what")

    def __init__(self, op: str, caller: tuple = (), what: str = ""):
        self.op = op
        self.caller = caller  # who sent it: (has the person's session, the add-on page's pass or None)
        self.what = what  # ActIds.what(op, args): a repeat must send the same
        self.done = threading.Event()
        self.result: tuple[int, str, object] | None = None  # (status, text, extra) of the op
        self.reply: dict | None = (
            None  # the small keys the answer carried (the new ticket's id, saved files ...)
        )
        self.at = time.monotonic()


class ActIds:
    def __init__(self):
        self.lock = threading.Lock()
        self.boot = secrets.token_hex(6)  # this run of the dashboard
        self._key = secrets.token_bytes(32)  # this run's own; never sent, never written (ORCH-2692)
        self.items: OrderedDict[str, Entry] = OrderedDict()

    def _prune(self):
        now = time.monotonic()
        for key in [k for k, e in self.items.items() if e.done.is_set() and now - e.at > TTL]:
            del self.items[key]
        while len(self.items) > KEEP:
            key = next((k for k, e in self.items.items() if e.done.is_set()), None)
            if key is None:
                break
            del self.items[key]

    def what(self, op, args) -> str:
        """The mark of a click's contents that is kept with its id, to tell a repeat from other contents under
        the same id. Some clicks carry a password or a key in their arguments (app.env.set, logins.replace,
        link.connect), so the mark is keyed with a random value of this run (ORCH-2692): a plain hash in memory
        would let a weak password be guessed offline from a copy of that memory."""
        text = json.dumps([op, args], sort_keys=True, default=str).encode()
        return hmac.new(self._key, text, hashlib.sha256).hexdigest()

    def claim(self, act_id: str, op: str, caller: tuple = (), what: str = "") -> tuple[Entry, bool]:
        """(entry, True) when this request runs the op; (entry, False) when an earlier request with the same id
        did or does: wait on `entry.done`, then use `entry.result` (None = it ran into a refusal; run it now)."""
        with self.lock:
            self._prune()
            e = self.items.get(act_id)
            if e is not None and (not e.done.is_set() or e.result is not None):
                return e, False
            e = Entry(op, caller, what)
            self.items[act_id] = e
            return e, True

    def finish(self, entry: Entry, result, reply: dict | None = None):
        """Only a done op (status 200) is remembered. `result` None or a refusal (orch said no, nothing was done):
        the id is forgotten, so a repeat (after the person fixed what was refused) runs again."""
        if result is not None and result[0] != 200:
            result = None
        with self.lock:
            entry.result, entry.reply, entry.at = result, reply, time.monotonic()
            if result is None:
                for k, e in list(self.items.items()):
                    if e is entry:
                        del self.items[k]
            entry.done.set()

    def status(self, act_id: str, caller: tuple = ()) -> dict:
        """What the page's question "did my click go through?" gets: done (with its status and small reply),
        running, or unknown (never arrived, refused, or forgotten)."""
        with self.lock:  # one snapshot: finish() may drop the entry and clear its result meanwhile
            self._prune()
            e = self.items.get(act_id)
            if e is None or e.caller != caller:  # only who sent the click learns about it
                return {"state": "unknown", "boot": self.boot}
            if not e.done.is_set():
                return {"state": "running", "op": e.op, "boot": self.boot}
            if e.result is None:  # refused: nothing was done
                return {"state": "unknown", "boot": self.boot}
            out: dict = {"state": "done", "op": e.op, "status": e.result[0], "boot": self.boot}
            if e.reply:
                out["reply"] = e.reply
            return out
