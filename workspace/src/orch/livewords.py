"""ORCH-7021: the Chat helper's words while it writes them, so the person reads the first line after two
seconds and not the whole answer at its end.

The helper's tool calls a hook for every finished line of its message (adapter `words_hooks`). The hook keeps
the line in one small file of this computer (.orch/run/words-<chat ticket>.jsonl), the Chat page reads it from
there. Nothing is sent, and the file holds one turn only. What counts stays the message in the Chat: a plain
answer is saved when the turn ends (ended), one with cards by `orch chat reply --said`. Either way the helper
writes its answer once.

Lines of the file: {"to": [message ids], "run", "at"} begins a turn, {"also": [ids]} are messages it took
before its end, {"m", "i", "d", "f"} is one piece of message m (its number, its words, the last one),
{"saved": id, "re": message} says that the words are in the Chat as the answer to `re`, {"end": true} that the
turn is over.

Whom the words answer is kept with them: only the messages that waited when they were written. They never go
to the phone of somebody else (_save).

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
CLOSING = "Done"  # the word the helper ends with after a saved answer (chat.helper_prompt)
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
    """The helper takes a person's message: its answer begins. A message it takes in the middle of a turn
    joins it: no words get lost, and who waited before still waits. A turn that a person stopped is over."""
    from orch import runs, stopstep

    to = ["m_" + str(i["id"])[2:] for i in items if str(i.get("by") or "").startswith("human:")]
    if not to:
        return
    old = read(root, tid)
    if old and old["run"] == run and old["open"]:
        if _age(stopstep.stopped_at(root, tid)) > time.time() - old["at"]:
            return _add(path(root, tid), {"also": to})
    runs._atomic(path(root, tid), json.dumps({"to": to, "run": run, "at": time.time()}) + "\n", 0o600)  # noqa: SLF001


def _age(at: str | None) -> float:
    try:
        return time.time() - datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("inf")  # nobody stopped it


def read(root: Path, tid: str) -> dict | None:
    """{to, run, at, open, text, groups, done, saved, over} of the turn now; None when there is none.

    open: the messages that wait for an answer. groups: the words that are not in the Chat yet, as [the
    messages that waited when they were written, words]; text: the same in one. done: no piece is missing.
    over: everything is answered, what comes now (the closing word) is no answer."""
    try:
        raw = path(root, tid).read_bytes()[:FILE_MAX].decode("utf-8", "replace")
    except OSError:
        return None
    turn, parts, last, asked, saved, over = None, {}, {}, {}, None, False
    wait: list[str] = []  # the messages that wait
    now: list[str] = []  # the messages that words written now answer
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue  # cut while it is written: the next look has it
        if not isinstance(d, dict):
            continue
        if isinstance(d.get("to"), list):
            turn, parts, last, asked, saved, over = d, {}, {}, {}, None, False
            wait = now = [str(x) for x in d["to"]]
            turn["to"] = list(wait)
        elif turn is None:
            continue
        elif isinstance(d.get("also"), list):
            more = [str(x) for x in d["also"]]
            turn["to"] += more
            wait, over = wait + more, False
            now = more if parts else wait  # who has words already is answered by those
        elif "saved" in d:
            saved, parts, last, asked = d["saved"], {}, {}, {}
            wait = [x for x in wait if x != d["re"]] if d.get("re") in wait else []
            now, over = wait or now, not wait and not d.get("on")
        elif d.get("end"):
            wait = []
        elif isinstance(d.get("d"), str) and isinstance(d.get("i"), int):
            m = str(d.get("m"))
            parts.setdefault(m, {})[d["i"]] = d["d"]
            asked.setdefault(m, now)
            if d.get("f"):
                last[m] = d["i"]
    if turn is None:
        return None
    groups: list[list] = []
    for m, p in {} if over else parts.items():
        words = "".join(p[i] for i in sorted(p)).strip()
        if not words or (saved and words.rstrip(".!") == CLOSING):
            continue
        if groups and groups[-1][0] == asked[m]:
            groups[-1][1] += "\n\n" + words
        else:
            groups.append([asked[m], words])
    return {
        "to": turn["to"],
        "run": str(turn.get("run") or ""),
        "at": float(turn.get("at") or 0),
        "open": wait,
        "text": "\n\n".join(words for _, words in groups)[:TEXT_MAX],
        "groups": groups,
        "done": all(m in last and len(p) == last[m] + 1 for m, p in parts.items()),
        "saved": saved,
        "over": over,
    }


def said(root: Path, tid: str, run: str | None) -> list[list]:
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


def saved(root: Path, tid: str, mid: str, re: str | None = None, on: bool = False) -> None:
    """An answer stands in the Chat as `mid`, to the message `re` (None: to all that wait): the page shows
    that one. on: the turn may still say more."""
    p = path(root, tid)
    with contextlib.suppress(OSError):
        if p.is_file():
            _add(p, {"saved": mid, **({"re": re} if re else {}), **({"on": True} if on else {})})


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


def _save(root: Path, tid: str, asked: list[str], text: str) -> str:
    """Words nobody gave a --reply-to for. When the messages they may answer come from different people,
    nobody knows whose answer it is: it stays in the Chat and goes to no phone."""
    from orch import chat, msgsummary
    from orch.errors import Refused

    text, short = text[:TEXT_MAX], None
    if not msgsummary.is_own_summary(text):
        short = " ".join(text.split("\n", 1)[0].split())[: msgsummary.MAX - 1].rstrip()
        if not msgsummary.is_own_summary(short):
            short = "The whole answer is under Details."
    one = bool(asked) and len({tuple(chat._writer_phones(root, x)[0]) for x in asked}) == 1  # noqa: SLF001
    if one:
        with contextlib.suppress(Refused):  # not sent: nobody is there to read why, so it stays in the Chat
            return chat.reply(root, text, tid, asked[-1], summary=short)["id"]
    return chat.reply(root, text, tid, None, summary=short, send=False)["id"]


def take(root: Path, tid: str, run: str | None, to: str | None) -> tuple[str, str | None]:
    """(the words, the message they answer) for `orch chat reply --said [--reply-to <to>]`. Only words written
    while `to` waited; words for other messages are saved to those. Nothing when none fits."""
    from orch import chat
    from orch.errors import Refused

    groups = said(root, tid, run)
    mine = [g for g in groups if to in g[0]] if to else groups[-1:]
    if not mine:
        return "", to
    if not to:
        if len({tuple(chat._writer_phones(root, x)[0]) for x in mine[0][0]}) != 1:  # noqa: SLF001
            raise Refused(
                "Several people wait for an answer. Say whom this one is for: --reply-to <message id>"
            )
        to = mine[0][0][-1]
    for asked, text in groups:
        if not any(asked is g[0] and text is g[1] for g in mine):
            _save(root, tid, asked, text)
    return "\n\n".join(text for _, text in mine)[:TEXT_MAX], to


def ended(root: Path, tid: str, run: str, whole: str = "") -> list[str]:
    """The turn is over. Words with no reply would go away from the page: they are saved as the answer. whole:
    the tool's own copy of the last message, when a line of it never came."""
    groups = said(root, tid, run)
    now = read(root, tid)
    if not now or now["run"] != run:
        return []
    if not groups and now["groups"] and whole.strip():
        groups = [[now["groups"][-1][0], whole.strip()]]
    try:
        mids = [_save(root, tid, asked, text) for asked, text in groups]
        if mids:
            saved(root, tid, mids[-1], on=True)  # the turn may be sent back by another hook and say more
    finally:
        _add(path(root, tid), {"end": True})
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
