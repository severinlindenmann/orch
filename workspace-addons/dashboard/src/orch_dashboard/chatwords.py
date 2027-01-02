"""GET /api/chat/words: the Chat helper's words while it writes them, as server-sent events (ORCH-7021).

Core keeps the lines of the turn now in one small file (orch.livewords); this looks at it ten times a second while
a Chat page waits for an answer, and sends the whole text again when it grew. A line that looks like a secret is
hidden, as in the helper's conversation. Read only."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

LOOK = 0.1  # seconds between two looks at the file
PING = 15
LONGEST = 900  # seconds: then the page asks again when it still waits
MOST = 16  # pages at once
_places = threading.BoundedSemaphore(MOST)


def join() -> bool:
    return _places.acquire(blocking=False)


def leave() -> None:
    _places.release()


def stream(root: Path, write: Callable[[bytes], None], gone: Callable[[], bool]) -> None:
    from orch import livewords, runcard, tickets

    tid = tickets.general_id(root)
    if not tid:
        return
    p = livewords.path(root, tid)
    begun = ping = time.monotonic()
    sig, last = None, None
    while time.monotonic() - begun < LONGEST:
        try:
            st = p.stat()
            now = (st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            now = None
        if now != sig:
            sig = now
            got = livewords.read(root, tid) or {}
            body = {k: got.get(k) for k in ("to", "at", "text", "saved")}
            if body["text"]:
                body["text"] = runcard.masked(root, body["text"])
                if body["text"] == runcard.UNCHECKED:
                    body["text"] = (
                        ""  # not checked, not shown: the page waits for the saved answer, as before
                    )
            if got and body != last:
                last = body
                write(f"data: {json.dumps(body)}\n\n".encode())
        if time.monotonic() - ping >= PING:
            write(b": ping\n\n")
            ping = time.monotonic()
        if gone():
            return
        time.sleep(LOOK)
