"""ORCH-7021: the Chat helper's words while it writes them, so the person reads the first line after two
seconds and not the whole answer at its end.

The helper's tool calls a hook for every finished line of its message (adapter `words_hooks`). The hook keeps
the line in one small file of this computer (.orch/run/words-<chat ticket>.jsonl), the Chat page reads it from
there. Nothing is sent, and the file holds one turn only. What counts stays the message in the Chat: a plain
answer is saved when the turn ends (ended), one with cards by `orch chat reply --said`. Either way the helper
writes its answer once.

Lines of the file: {"to": [message ids], "run", "at"} begins a turn, {"also": [ids]} are messages it took
while it wrote, {"m", "i", "d", "f"} is one piece of message m (its number, its words, the last one),
{"saved": id} says that the words are in the Chat, with "on" when the turn may still say more.

Runs as `python -m orch.livewords` many times in one answer: a line loads only the standard library."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from datetime import datetime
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
    """The helper takes a person's message: its answer begins. A message it takes while it still writes joins
    that turn, so no words get lost; a turn that a person stopped is over."""
    from orch import runs, stopstep

    to = ["m_" + str(i["id"])[2:] for i in items if str(i.get("by") or "").startswith("human:")]
    if not to:
        return
    old = read(root, tid)
    if old and old["run"] == run and old["text"] and not old["saved"]:
        if _age(stopstep.stopped_at(root, tid)) > time.time() - old["at"]:
            return _add(path(root, tid), {"also": to})
    runs._atomic(path(root, tid), json.dumps({"to": to, "run": run, "at": time.time()}) + "\n", 0o600)  # noqa: SLF001


def _age(at: str | None) -> float:
    try:
        return time.time() - datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("inf")  # nobody stopped it


def read(root: Path, tid: str) -> dict | None:
    """{to, run, at, text, done, saved, over} of the turn now; None when there is none. `text`: the words
    that are not in the Chat yet; `done`: no piece of them is missing; `over`: the answer is saved,
    what comes now (its closing word) is none. `groups`: the same words as [message they answer, words]: the
    one that was open when they were written. A message taken later never gets them, nor its writer."""
    try:
        raw = path(root, tid).read_bytes()[:FILE_MAX].decode("utf-8", "replace")
    except OSError:
        return None
    turn, parts, last, asked, saved, over = None, {}, {}, {}, None, False
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue  # cut while it is written: the next look has it
        if not isinstance(d, dict):
            continue
        if isinstance(d.get("to"), list):
            turn, parts, last, saved, over = d, {}, {}, None, False
        elif turn is not None and isinstance(d.get("also"), list):
            turn["to"] += d["also"]
        elif "saved" in d:
            saved, parts, last, over = d["saved"], {}, {}, not d.get("on")
        elif isinstance(d.get("d"), str) and isinstance(d.get("i"), int):
            m = str(d.get("m"))
            parts.setdefault(m, {})[d["i"]] = d["d"]
            asked.setdefault(m, str(turn["to"][-1]) if turn and turn["to"] else "")
            if d.get("f"):
                last[m] = d["i"]
    if turn is None:
        return None
    groups: list[list[str]] = []
    for m, p in {} if over else parts.items():
        words = "".join(p[i] for i in sorted(p)).strip()
        if words and groups and groups[-1][0] == asked[m]:
            groups[-1][1] += "\n\n" + words
        elif words:
            groups.append([asked[m], words])
    return {
        "to": [str(x) for x in turn["to"]],
        "run": str(turn.get("run") or ""),
        "at": float(turn.get("at") or 0),
        "text": "\n\n".join(words for _, words in groups)[:TEXT_MAX],
        "groups": groups,
        "done": all(m in last and len(p) == last[m] + 1 for m, p in parts.items()),
        "saved": saved,
        "over": over,
    }


def said(root: Path, tid: str, run: str | None) -> list[list[str]]:
    """The groups (read) of this run's turn that are not saved yet. None when a line is missing: half an
    answer is never saved as the whole one."""
    end = time.monotonic() + LAST_WAIT
    while True:
        now = read(root, tid)
        if not now or not run or now["run"] != run or now["over"]:
            return []
        if now["done"] and now["groups"]:
            return now["groups"]
        if time.monotonic() >= end:
            return []
        time.sleep(0.05)


def saved(root: Path, tid: str, mid: str, on: bool = False) -> None:
    """The answer stands in the Chat as `mid`: the page shows that one. on: the turn may still say more."""
    p = path(root, tid)
    with contextlib.suppress(OSError):
        if p.is_file():
            _add(p, {"saved": mid, **({"on": True} if on else {})})


def piece(root: Path, tid: str, run: str, payload: dict) -> bool:
    """One finished line of the helper's message, from the hook; only in a turn begun for this run."""
    p = path(root, tid)
    text, i = payload.get("delta"), payload.get("index")
    if not isinstance(text, str) or not isinstance(i, int):
        return False
    try:
        with p.open("rb") as fh:
            head = json.loads(fh.readline())
        if head.get("run") != run or p.stat().st_size > FILE_MAX - len(text) * 4:
            return False
        m = str(payload.get("message_id"))[:64]
        _add(p, {"m": m, "i": i, "d": text, "f": payload.get("final") is True})
    except (OSError, ValueError, AttributeError):
        return False
    return True


def _save(root: Path, tid: str, to: str, text: str) -> str:
    from orch import chat, msgsummary

    text, short = text[:TEXT_MAX], None
    if not msgsummary.is_own_summary(text):
        short = " ".join(text.split("\n", 1)[0].split())[: msgsummary.MAX - 1].rstrip()
        if not msgsummary.is_own_summary(short):
            short = "The whole answer is under Details."
    return chat.reply(root, text, tid, to, summary=short)["id"]


def take(root: Path, tid: str, run: str | None) -> str:
    """The words for `orch chat reply --said`. Words for an earlier message are saved to that one first."""
    groups = said(root, tid, run)
    for to, text in groups[:-1]:
        _save(root, tid, to, text)
    return groups[-1][1][:TEXT_MAX] if groups else ""


def ended(root: Path, tid: str, run: str, whole: str = "") -> list[str]:
    """The turn is over. Words with no reply would go away from the page: they are saved as the answer. whole:
    the tool's own copy of the last message, when a line of it never came."""
    groups = said(root, tid, run)
    if not groups and whole.strip():
        now = read(root, tid)
        if now and now["run"] == run and now["groups"]:
            groups = [[now["groups"][-1][0], whole.strip()]]
    mids = [_save(root, tid, to, text) for to, text in groups]
    if mids:
        saved(root, tid, mids[-1], on=True)  # the turn may be sent back by another hook and say more
    return mids


def main() -> int:
    """The hook. Always 0 and no output: it never gets in the helper's way."""
    with contextlib.suppress(Exception):
        root, tid, run = (os.environ.get(k) or "" for k in ("ORCH_ROOT", "ORCH_TICKET", "ORCH_RUN"))
        if root and TID.fullmatch(tid) and RUN.fullmatch(run):
            payload = json.loads(sys.stdin.buffer.read(1024 * 1024))
            if payload.get("hook_event_name") == "Stop":
                from orch import adapters

                tool = adapters.load(os.environ.get("ORCH_AGENT") or adapters.chosen(Path(root)), Path(root))
                key = ((tool.get("reminder") or {}).get("stop_input") or {}).get("reply")
                ended(Path(root), tid, run, str(payload.get(key) or ""))
            else:
                piece(Path(root), tid, run, payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
