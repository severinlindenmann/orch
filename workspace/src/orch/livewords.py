"""ORCH-7021: the Chat helper's words while it writes them, so the person reads the first line after a second and
not the whole answer at its end.

The helper's tool calls a hook for every finished line of its message (adapter
`words_hooks`). The hook keeps the line in one small file of this computer (.orch/run/words-<chat ticket>.jsonl),
the Chat page reads it from there. Nothing is sent, and the file holds one turn only: the next message of the person
begins a new one. What counts stays `orch chat reply`: with `--said` it saves the words the person has just read, so
the helper writes its answer once. A turn that ends with words and no reply is saved by the hook itself (ended).

Lines of the file: {"to": [message ids], "run", "at"} begins a turn, {"m", "i", "d", "f"} is one piece of message m
(its number, its words, the last one), {"saved": message id} says that the words are in the Chat.

Runs as `python -m orch.livewords` many times in one answer: only the standard library is loaded for a line."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

TID = re.compile(r"t_[a-z0-9]{6,16}")
RUN = re.compile(r"r_[A-Za-z0-9_-]{1,64}")
TEXT_MAX = 20000  # as long as a Chat text may be (chat.MAX_TEXT)
FILE_MAX = 512 * 1024
LAST_WAIT = 3.0  # seconds: a line's hook may still run, or not have begun, when the reply is saved


def path(root: Path, tid: str) -> Path:
    return Path(root) / ".orch" / "run" / f"words-{tid}.jsonl"


def _add(p: Path, row: dict) -> None:
    fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.write(fd, (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8", "replace"))
    finally:
        os.close(fd)


def begin(root: Path, tid: str, run: str, items: list[dict]) -> None:
    """The helper takes a person's message: its answer begins. Words of the turn before are over."""
    from orch import runs

    to = ["m_" + str(i["id"])[2:] for i in items if str(i.get("by") or "").startswith("human:")]
    if to:
        line = json.dumps({"to": to, "run": run, "at": time.time()}) + "\n"
        runs._atomic(path(root, tid), line, 0o600)  # noqa: SLF001


def read(root: Path, tid: str) -> dict | None:
    """{to, run, text, done, saved} of the turn now; None when there is none. `done`: no piece is missing."""
    try:
        raw = path(root, tid).read_bytes()[:FILE_MAX].decode("utf-8", "replace")
    except OSError:
        return None
    turn, parts, last, saved = None, {}, {}, None
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue  # cut while it is written: the next look has it
        if not isinstance(d, dict):
            continue
        if isinstance(d.get("to"), list):
            turn, parts, last, saved = d, {}, {}, None
        elif "saved" in d:
            saved, parts, last = d["saved"], {}, {}
        elif isinstance(d.get("d"), str) and isinstance(d.get("i"), int):
            m = str(d.get("m"))
            parts.setdefault(m, {})[d["i"]] = d["d"]
            if d.get("f"):
                last[m] = d["i"]
    if turn is None:
        return None
    texts = ["".join(p[i] for i in sorted(p)).strip() for p in parts.values()]
    return {
        "to": [str(x) for x in turn["to"]],
        "run": str(turn.get("run") or ""),
        "text": "\n\n".join(t for t in texts if t)[:TEXT_MAX],
        "done": all(m in last and len(p) == last[m] + 1 for m, p in parts.items()),
        "saved": saved,
    }


def said(root: Path, tid: str, run: str | None) -> tuple[str, list[str]]:
    """(the words of this run's turn that are not saved yet, the messages they answer)."""
    end = time.monotonic() + LAST_WAIT
    while True:
        now = read(root, tid)
        if not now or not run or now["run"] != run:
            return "", []
        if now["saved"] or (now["done"] and now["text"]) or time.monotonic() >= end:
            return ("" if now["saved"] else now["text"]), now["to"]
        time.sleep(0.05)


def saved(root: Path, tid: str, mid: str) -> None:
    """The answer stands in the Chat as `mid`: the page shows that one."""
    p = path(root, tid)
    with contextlib.suppress(OSError):
        if p.is_file():
            _add(p, {"saved": mid})


def piece(root: Path, tid: str, run: str, payload: dict) -> bool:
    """One finished line of the helper's message, from the hook. Only a turn that `begin` opened for this run."""
    p = path(root, tid)
    text, i = payload.get("delta"), payload.get("index")
    if not isinstance(text, str) or not isinstance(i, int):
        return False
    try:
        with p.open("rb") as fh:
            head = json.loads(fh.readline())
        if head.get("run") != run or p.stat().st_size > FILE_MAX - len(text) * 4:
            return False
        _add(p, {"m": str(payload.get("message_id"))[:64], "i": i, "d": text, "f": payload.get("final") is True})
    except (OSError, ValueError, AttributeError):
        return False
    return True


def ended(root: Path, tid: str, run: str) -> str | None:
    """The turn is over. Words with no reply would go away from the page: they are saved as the answer."""
    from orch import chat, msgsummary

    text, to = said(root, tid, run)
    if not text or not to:
        return None
    short = None
    if not msgsummary.is_own_summary(text):
        short = " ".join(text.split("\n", 1)[0].split())[: msgsummary.MAX - 1].rstrip()
        if not msgsummary.is_own_summary(short):
            short = "The whole answer is under Details."
    return chat.reply(root, text, tid, to[-1], summary=short)["id"]


def main() -> int:
    """The hook. Always 0 and no output: it never gets in the helper's way."""
    with contextlib.suppress(Exception):
        root, tid, run = (os.environ.get(k) or "" for k in ("ORCH_ROOT", "ORCH_TICKET", "ORCH_RUN"))
        if root and TID.fullmatch(tid) and RUN.fullmatch(run):
            payload = json.loads(sys.stdin.buffer.read(1024 * 1024))
            if payload.get("hook_event_name") == "Stop":
                ended(Path(root), tid, run)
            else:
                piece(Path(root), tid, run, payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
