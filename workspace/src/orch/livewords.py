"""ORCH-7021: the Chat helper's words while it writes them, so the person reads the first line after two
seconds and not the whole answer at its end.

The helper's tool calls a hook for every finished line of its message (adapter `words_hooks`). The hook keeps
the line in one small file of this computer (.orch/run/words-<chat ticket>.jsonl), the Chat page reads it from
there, and a person who asked from a phone reads it there too (wordsend). The file holds one turn only. What
counts stays the message in the Chat: a plain answer is saved when the turn ends (ended), one with cards by
`orch chat reply --said`. Either way the helper writes its answer once.

Lines of the file: {"to": [message ids], "who": {id: writer}, "run", "at"} begins a turn,
{"also": [ids], "who"} are messages it took before its end, {"m", "i", "d", "f"} is one piece of message m
(its number, its words, the last one), {"saved": id, "re": message} says that the words are in the Chat as the
answer to `re`, {"end": true} that the turn is over.

Whom the words answer: when the messages of a turn come from people with different phones, orch sends none of
its words to a phone by itself. The helper gives each person's words with a --reply-to; what it only wrote
stays in the Chat. "p" is the tool's number of the turn: a line that comes late, when the next turn has begun
("old": the one before), counts for the people of both.
A turn nobody in the Chat began, or that somebody else joined ("other": another workspace's text, words typed
in the helper's terminal, a prompt orch did not see), sends nothing to a phone by itself either.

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
    joins it: no words get lost, and who waited before still waits. A turn that a person stopped is over.
    No items: a prompt that is not orch's notice went in (typed in the terminal)."""
    from orch import runs, stopstep

    items, other = _asked(root, tid, items)
    to = ["m_" + str(i["id"])[2:] for i in items]
    if not to and not other:
        return
    who = {"m_" + str(i["id"])[2:]: _writer(root, i) for i in items}
    old = read(root, tid)
    if old and old["run"] == run and not old["ended"]:
        if _age(stopstep.stopped_at(root, tid)) > time.time() - old["at"]:
            _add(path(root, tid), {"also": to, "who": who, "other": other})
            return _phone(root, tid, to)
    row = {"to": to, "who": who, "run": run, "at": time.time(), "other": other}
    if old and old["p"]:
        row["old"] = {"p": old["p"], "to": old["to"], "other": old["other"]}
    elif old and old["run"] == run and not old["ended"]:  # stopped before a line of it came: one may come yet
        row["old"] = {"p": "", "to": old["people"], "other": old["other"]}
    runs._atomic(path(root, tid), json.dumps(row) + "\n", 0o600)  # noqa: SLF001
    _phone(root, tid, to)


def _asked(root: Path, tid: str, items: list[dict]) -> tuple[list[dict], bool]:
    """(the people's messages among these, the answer may be for somebody else too). A start is no message
    itself: it stands for the ones it took over (runs.prompt_add_locked). One that is not found, or a start
    with none: nobody knows whose answer it is (ORCH-7039)."""
    from orch import runs

    asked, other = [], not items
    for i in items:
        if i.get("via") == "start":
            ids = i.get("carries") or []
            had = [x for x in runs._pending_read(root, tid) if x["id"] in ids]  # noqa: SLF001
            other = other or not ids or len(had) < len(ids)
        else:
            had = [i]
        for x in had:
            if str(x.get("by") or "").startswith("human:"):
                asked.append(x)
            elif x.get("via") != "slots":  # that one is orch's own
                other = True
    return asked, other


def _phone(root: Path, tid: str, to: list[str]) -> None:
    from orch import wordsend

    if to:
        wordsend.start(root, tid, to[-1])


def _writer(root: Path, item: dict) -> str:
    return f"{item.get('by')} {_phones(root, 'm_' + str(item['id'])[2:])}"


def _phones(root: Path, mid: str) -> tuple[str, ...]:
    """The phones an answer to this message goes to."""
    from orch import chat

    return tuple(chat._writer_phones(root, mid)[0])  # noqa: SLF001


def alone(root: Path, now: dict) -> bool:
    """These words (read) are for people in the Chat with the same phones, and for nobody else."""
    return not now["other"] and len({_phones(root, x) for x in now["people"]}) == 1


def _age(at: str | None) -> float:
    try:
        return time.time() - datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("inf")  # nobody stopped it


def read(root: Path, tid: str) -> dict | None:
    """{to, people, other, run, at, open, text, sure, done, saved, over, ended, p} of the turn, or None.

    to: every message of the turn; people: the messages whose writers its words may be for; other: they
    may be for somebody else too; open: the messages that wait for an answer. text: the words that are not
    in the Chat yet; sure: of these only what no missing line stands before; done: no piece of them is
    missing. over: all is answered, what comes now (the closing word) is no answer."""
    try:
        raw = path(root, tid).read_bytes()[:FILE_MAX].decode("utf-8", "replace")
    except OSError:
        return None
    turn, parts, last, saved, over, end = None, {}, {}, None, False, False
    wait: list[str] = []
    who: dict[str, str] = {}
    number, people, before, other = "", [], {}, False
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue  # cut while it is written: the next look has it
        if not isinstance(d, dict):
            continue
        row = d if isinstance(d.get("to"), list) else None
        if end and "d" in d and d.get("p") and d["p"] not in (number, before.get("p")):
            # the turn was over, and what began this one never came here: it is nobody's in the Chat
            old = {"p": number, "to": turn["to"], "other": other}
            row = {**turn, "to": [], "who": {}, "other": True, "old": old}
        if row:
            turn, parts, last, saved, over, end = row, {}, {}, None, False, False
            wait = [str(x) for x in row["to"]]
            turn["to"], who = list(wait), dict(row.get("who") or {})
            before, number, people, other = row.get("old") or {}, "", [], bool(row.get("other"))
            if before and not before.get("p"):  # no number to know its late line by: count its people in
                people, other = [str(x) for x in before.get("to") or []], other or bool(before.get("other"))
        if turn is None or row is d:
            continue
        if isinstance(d.get("also"), list):
            more = [str(x) for x in d["also"]]
            turn["to"] += more
            who.update(d.get("who") or {})
            wait, over, other = wait + more, False, other or bool(d.get("other"))
        elif "saved" in d:
            saved, re_ = d["saved"], d.get("re")
            # answered: this message, and what the same person wrote before it; the others still wait
            upto = wait[: wait.index(re_) + 1] if re_ in wait else wait
            wait = [x for x in wait if x not in upto or (re_ in wait and who.get(x) != who.get(re_))]
            if len({who.get(x) for x in turn["to"]}) == 1 or not wait:
                parts, last = {}, {}  # else somebody's words may be among them: they stay
            over = not wait and not d.get("on")
        elif d.get("end"):
            wait, end, number = [], True, str(d.get("p") or number)
        elif isinstance(d.get("d"), str) and isinstance(d.get("i"), int):
            m = str(d.get("m"))
            parts.setdefault(m, {})[d["i"]] = d["d"]
            if d.get("p") and d["p"] == before.get("p"):
                people = [str(x) for x in before.get("to") or []]
                other = other or bool(before.get("other"))
            else:
                number = str(d.get("p") or number)
            if d.get("f"):
                last[m] = d["i"]
    if turn is None:
        return None
    texts = ["".join(p[i] for i in sorted(p)).strip() for p in parts.values()]
    texts = [t for t in texts if t and not (saved and t.rstrip(".!") == CLOSING)]
    sure: list[str] = []
    for m, p in parts.items():
        n = next(i for i in range(len(p) + 1) if i not in p)  # the first line that is not here yet
        sure.append("".join(p[i] for i in range(n)).strip())
        if m not in last or n <= last[m]:
            break
    sure = [t for t in sure if t and not (saved and t.rstrip(".!") == CLOSING)]
    return {
        "to": turn["to"],
        "people": [*people, *turn["to"]],
        "other": other,
        "run": str(turn.get("run") or ""),
        "at": float(turn.get("at") or 0),
        "open": wait,
        "text": "" if over else "\n\n".join(texts)[:TEXT_MAX],
        "sure": "" if over else "\n\n".join(sure)[:TEXT_MAX],
        "done": all(m in last and len(p) == last[m] + 1 for m, p in parts.items()),
        "saved": saved,
        "over": over,
        "ended": end,
        "p": number,
    }


def said(root: Path, tid: str, run: str | None) -> str:
    """The words of this run's turn that are not saved yet. None when a line is missing: half an answer is
    never saved as the whole one."""
    end = time.monotonic() + LAST_WAIT
    while True:
        now = read(root, tid)
        if not now or not run or now["run"] != run or now["over"]:
            return ""
        if now["done"] and now["text"]:
            return now["text"]
        if time.monotonic() >= end:
            return ""
        time.sleep(0.05)


def saved(root: Path, tid: str, mid: str, re: str | None = None, on: bool = False) -> None:
    """An answer stands in the Chat as `mid`, to the message `re` (None: to all that wait): the page shows
    that one. on: the turn may still say more."""
    p = path(root, tid)
    with contextlib.suppress(OSError):
        if p.is_file():
            _add(p, {"saved": mid, **({"re": re} if re else {}), **({"on": True} if on else {})})


def _number(payload: dict) -> str:
    return str(payload.get("prompt_id") or "")[:64]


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
        _add(p, {"m": m, "i": i, "d": text, "f": payload.get("final") is True, "p": _number(payload)})
    except (OSError, ValueError, AttributeError):
        return False
    return True


def _save(root: Path, tid: str, now: dict, text: str) -> str:
    """Words nobody gave a --reply-to for, as the answer to the messages of this turn (read)."""
    from orch import chat, msgsummary
    from orch.errors import Refused

    text, short = text[:TEXT_MAX], None
    if not msgsummary.is_own_summary(text):
        short = " ".join(text.split("\n", 1)[0].split())[: msgsummary.MAX - 1].rstrip()
        if not msgsummary.is_own_summary(short):
            short = "The whole answer is under Details."
    if alone(root, now):
        with contextlib.suppress(Refused):  # not sent: nobody is there to read why, so it stays in the Chat
            return chat.reply(root, text, tid, now["to"][-1], summary=short)["id"]
    return chat.reply(root, text, tid, None, summary=short, send=False)["id"]


def take(root: Path, tid: str, run: str | None, to: str | None) -> tuple[str, str | None]:
    """(the words, the message they answer) for `orch chat reply --said [--reply-to <to>]`. Nothing when `to`
    is no message of this turn."""
    from orch.errors import Refused

    text, now = said(root, tid, run), read(root, tid)
    if not text or not now or (to and to not in now["to"]):
        return "", to
    if not alone(root, now):
        raise Refused(
            "Several people wait, or somebody outside the Chat asked too: orch cannot know whose words "
            "these are. "
            "Give each person's own: "
            'orch chat reply "<answer>" --reply-to <message id>'
        )
    return text, to or now["to"][-1]


def ended(root: Path, tid: str, run: str, whole: str = "", number: str = "") -> str | None:
    """The turn is over. Words with no reply would go away from the page: they are saved as the answer. whole:
    the tool's own copy of the last message, when a line of it never came."""
    text, now = said(root, tid, run), read(root, tid)
    if not now or now["run"] != run:
        return None
    if number and now["p"] and number != now["p"]:
        return None  # the late end of the turn before: this one goes on
    if not text and now["text"]:
        text = whole.strip()
    try:
        mid = _save(root, tid, now, text) if text else None
        if mid:
            saved(root, tid, mid, on=True)  # the turn may be sent back by another hook and say more
    finally:
        _add(path(root, tid), {"end": True, "p": number})
    return mid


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
                ended(Path(root), tid, run, str(payload.get(key) or ""), _number(payload))
            else:
                piece(Path(root), tid, run, payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
