"""ORCH-7021: the Chat helper's words on the phone while it writes them.

livewords keeps the lines of the turn in one file of this computer. When the newest message of the turn came
from a phone, `start` runs this module for that turn: it looks at the file ten times a second and gives the
relay the whole text so far (`POST /v1/live-words`), which hands it to the one device that asked and keeps
nothing. The answer itself goes out as always when it is saved; an older relay, no connection or a refusal
changes nothing else.

Only words that orch would send to that person by itself go out (livewords.alone): as soon as somebody
else is part of the turn the phone is told that there is nothing more to show. Passwords and keys are
hidden as in the answer (relay.chat_wire); a line goes only when every line before it is here (`sure`), or
the body of a key could leave before the line that shows it is one."""

from __future__ import annotations

import contextlib
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

from orch import livewords

LOOK = 0.1  # seconds between two looks at the file
GAP = 0.35  # seconds between two sends: under three a second
AGAIN = (
    30  # seconds: the same words once more, so the relay (it forgets them after 90) knows they still stand
)
LONGEST = 900
FORGET = 90  # seconds after which the relay has forgotten the words by itself
PAUSE = 5  # seconds after a relay that is busy or not reached
TIMEOUT = 8


def _mark(root: Path, tid: str) -> Path:
    return livewords.path(root, tid).with_suffix(".send")


def phone_of(root: Path, mid: str) -> str | None:
    """The phone that wrote this message, None when it came from elsewhere."""
    from orch import relay
    from orch.errors import Refused

    try:
        frm = str(relay.load_message(root, mid).get("from") or "")
    except (Refused, OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return frm if frm.startswith("ph_") else None


def start(root: Path, tid: str, mid: str) -> bool:
    """Send the words of the turn that answers `mid` in the background, when a phone wrote it. No error."""
    from orch import addons, procs

    try:
        if "relay" not in addons.active(root) or not phone_of(root, mid):
            return False
        return procs.background_start(
            root,
            [*procs.orch_python_argv()[:-1], "orch.wordsend", str(root), tid],
            env={**os.environ, "ORCH_ROOT": str(root)},
            person=True,  # the person looks at the chat right now
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=os.name != "nt",
        )
    except Exception:  # noqa: BLE001 - live words are extra: the message and its answer go their way
        return False


def _post(root: Path, phone: str, mid: str, text: str) -> None:
    from orch import msgtrust, net, relay

    body = {"text": text or "-", "general": True, "live": {"n": time.time_ns() // 1_000_000}}
    if text:
        body["text"] = relay.chat_wire(root, phone, text)[1][: livewords.TEXT_MAX]
    else:
        body["live"]["end"] = True
    msg = msgtrust.seal_outgoing(root, relay._build_message(root, phone, "text", body, None, mid))  # noqa: SLF001
    cfg = relay._cfg(root)  # noqa: SLF001
    net.call_json(
        "POST",
        cfg["url"] + "/v1/live-words",
        net.auth_headers(cfg),
        msg,
        TIMEOUT,
        redirects=False,
        retry=False,
    )


def _later(e: Exception) -> bool:
    """Worth another try: no answer, a busy relay. Any other refusal (404: an older relay) ends it."""
    status = getattr(e, "status", 0)
    return status is None or status in (408, 429) or (status or 0) >= 500


def run(root: Path, tid: str) -> int:
    """Until the turn is over, a newer one began, or the relay says no: how many times words went out."""
    from orch.errors import Refused

    me, mark = secrets.token_hex(8), _mark(root, tid)
    mark.write_text(me, encoding="utf-8")
    begun, sig, now, turn = time.monotonic(), None, None, None
    shown: tuple[str, str, str] | None = None  # phone, message, words the relay has
    sent_at, wait_until, n, over_at = 0.0, 0.0, 0, None
    while True:
        try:
            st = livewords.path(root, tid).stat()
            new = (st.st_ino, st.st_mtime_ns, st.st_size)
            if new != sig:
                sig, now = new, livewords.read(root, tid)
            newer = mark.read_text(encoding="utf-8") != me
        except OSError:
            now, newer = None, False
        if newer:  # a newer message has its own sender; words of a phone it does not write to end here
            goes_on = now and now["to"] and livewords.alone(root, now)
            if shown and shown[2] and not (goes_on and phone_of(root, now["to"][-1]) == shown[0]):
                with contextlib.suppress(Refused):
                    _post(root, shown[0], shown[1], "")
            return n
        t = time.monotonic()
        turn = turn or (now and now["at"])
        over = not now or now["at"] != turn or now["ended"] or t - begun > LONGEST
        over_at = over_at or (t if over else None)
        want = None
        if not over and now["sure"] and now["to"] and livewords.alone(root, now):
            phone = phone_of(root, now["to"][-1])
            want = (phone, now["to"][-1], now["sure"]) if phone else None
        if want is None and shown and shown[2]:
            want = (shown[0], shown[1], "")  # nothing more to show
        if (
            want
            and t >= wait_until
            and t - sent_at >= GAP
            and (want != shown or (want[2] and t - sent_at > AGAIN))
        ):
            sent_at = t
            try:
                _post(root, *want)
                shown, n = want, n + 1
            except Refused as e:
                if not _later(e):
                    return n
                wait_until = t + PAUSE
        if over and (not shown or not shown[2] or t - over_at > FORGET):
            return n
        time.sleep(LOOK)


def main() -> int:
    with contextlib.suppress(Exception):
        root, tid = Path(sys.argv[1]), sys.argv[2]
        if livewords.TID.fullmatch(tid):
            run(root, tid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
