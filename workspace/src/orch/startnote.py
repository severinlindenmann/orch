"""How a start was asked for, noted outside every helper's reach (ORCH-6575).

A start that waits in line stands in the ticket's pending file, a run's choices in its run record, and a
helper in the sandbox writes both. orch, outside, would then start the ticket on the saved key, the account or
the extra permissions the helper wrote there, for whoever it says asked. So the same is noted in the orch
home, in `helper-starts.json`:
{<workspace>: {<ticket>: {"line": [the queued starts], "run": {"run", "at", FIELDS},
"pressed": {"run", "at", "by"}, "procs": {"run", "at", PIDS}, "words": {<input id>: {"sum", "at", "wake"}}}}}.

The same goes for a person's Start while Prepare works (it turns that run into work) and for a run's process
numbers (a stop ends them).

A waiting message (ORCH-6631) that can start the ticket, a person's words or what came from outside, is noted
when orch puts it in the file: a sum over who wrote what and when, and its `wake` (orch.toread). Read, taken
back or moved, its note ends, so the same line written there once more starts nothing. A helper that reads it
in the sandbox cannot end the note; the end of its run does.

While the sandbox is on for the workspace or any of its tickets (one helper may reach the files of another
ticket), only the note counts. With it off everywhere the files count as before; a waiting start is noted all
the same, so it is still known when a person turns the sandbox on."""

from __future__ import annotations

import contextlib
import hashlib
import json
import time
from pathlib import Path

from orch.errors import Refused

FILE = "helper-starts.json"
FIELDS = ("by", "agent", "mode", "start_opts", "retry_of", "prepare", "credit", "subscription")
PIDS = ("pid", "pid_started", "agent_pid", "agent_pid_started")
WORDS = ("id", "at", "by", "kind", "text", "via", "phone", "human")  # of an input: what its note covers
KEEP_SECONDS = 14 * 86400  # a run's note is needed while it works; nothing else takes it away


def counts(root: Path) -> bool:
    """Only the note counts: a helper of this workspace may work in the sandbox."""
    from orch import sandbox

    try:
        return sandbox.any_on(root)
    except Refused:  # settings nobody can read: as if it were on
        return True


def _file() -> Path:
    from orch import addons

    return addons.home() / FILE


def _entry(root: Path, tid: str) -> dict:
    """The ticket's note; {} when there is none. Refused when the file is there and cannot be read."""
    from orch import config

    p = _file()
    try:
        got = json.loads(p.read_text(encoding="utf-8")).get(config._perm_key(root), {}).get(tid, {})
        return got if isinstance(got, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError):
        raise Refused(
            f"{p} cannot be read, so orch does not know how the ticket was started. Delete it to go on; what "
            "waits in line is then to be started again."
        ) from None


def _change(root: Path, tid: str, make=None, **parts) -> None:
    """make(old entry) gives more parts, read and written under the one lock."""
    from orch import config

    p = _file()
    with config._writing(p.with_name(".helper-starts.lock"), p):
        doc, top = config._read_for_write(p), config._perm_key(root)
        mine = dict(doc[top]) if isinstance(doc.get(top), dict) else {}
        old = mine.get(tid) if isinstance(mine.get(tid), dict) else {}
        parts = {**parts, **(make(old) if make else {})}
        mine[tid] = {k: v for k, v in {**old, **parts}.items() if v}
        since = time.time() - KEEP_SECONDS
        for t, e in list(mine.items()):
            if isinstance(e, dict):
                e = {k: v for k, v in e.items() if not (isinstance(v, dict) and v.get("at", since) < since)}
                if "words" in e:
                    e = {**e, "words": {k: v for k, v in _words(e).items() if v.get("read", since) >= since}}
                    e = {k: v for k, v in e.items() if v}
            if e:
                mine[t] = e
            else:
                del mine[t]
        if mine:
            doc[top] = mine
        else:
            doc.pop(top, None)
        config._write_private(p, doc)


def _keep(root: Path, tid: str, **parts) -> None:
    """Where only the note counts a start that cannot be noted is refused; else the note is an extra."""
    if counts(root):
        _change(root, tid, **parts)
        return
    with contextlib.suppress(Refused, OSError):
        _change(root, tid, **parts)


def queued(root: Path, tid: str, items: list[dict]) -> None:
    """The ticket's queued starts are these now (none: it left the line)."""
    with contextlib.suppress(Refused):
        if _entry(root, tid).get("line", []) == items:
            return
    if items:
        _keep(root, tid, line=items)
        return
    with contextlib.suppress(Refused, OSError):  # a helper that finishes its ticket cannot write the note
        _change(root, tid, line=[])


def over(root: Path, tid: str, prepare: bool = False) -> None:
    """A start began. prepare: it was a prepare-only run, so a start for the work still waits."""
    left: list[dict] = []
    if prepare:
        with contextlib.suppress(Refused):
            left = [i for i in _entry(root, tid).get("line") or [] if not i.get("prepare")]
    with contextlib.suppress(Refused, OSError):
        queued(root, tid, left)


def line(root: Path, tid: str, items: list[dict]) -> list[dict]:
    """Of the queued starts in the pending file those orch noted, as it noted them."""
    if not items or not counts(root):
        return items
    ids = {i.get("id") for i in items}
    noted = _entry(root, tid).get("line")
    return [i for i in noted or [] if isinstance(i, dict) and i.get("id") in ids]


def began(root: Path, tid: str, rec: dict, credit: dict | None, subscription: dict | None) -> None:
    """A run has the ticket: rec is the record orch just made, before the helper can write it."""
    if counts(root):
        got = {**rec, "credit": credit, "subscription": subscription}
        _change(root, tid, run={"run": rec["run"], "at": time.time(), **{k: got.get(k) for k in FIELDS}})


def trusted(root: Path, tid: str, rec: dict | None) -> dict:
    """The run record with the choices orch noted for that run; a key, an account or permissions that stand
    only in the record are left out."""
    rec = rec or {}
    if not rec or not counts(root):
        return rec
    noted = _entry(root, tid).get("run")
    if isinstance(noted, dict) and noted.get("run") == rec.get("run"):
        return {**rec, **{k: noted.get(k) for k in FIELDS}}
    return {k: v for k, v in rec.items() if k not in ("credit", "subscription", "start_opts")}


def pressed(root: Path, tid: str, run: str, by: str) -> None:
    """A person pressed Start while this run works. From inside a helper it cannot be noted."""
    with contextlib.suppress(Refused, OSError):
        _change(root, tid, pressed={"run": run, "by": by, "at": time.time()})


def pressed_by(root: Path, tid: str, run: str) -> str | None:
    """Who pressed Start while this run worked, as orch noted it; one of an earlier run does not count."""
    try:
        noted = _entry(root, tid).get("pressed") or {}
    except Refused:
        return None
    return noted.get("by") if noted.get("run") == run else None


def ran(root: Path, tid: str, run: str, fields: dict) -> None:
    """orch set these process numbers of the run."""
    got = {k: fields[k] for k in PIDS if k in fields}
    if not got:
        return

    def add(old: dict) -> dict:
        before = old.get("procs") or {}
        before = before if before.get("run") == run else {}
        return {"procs": {**before, **got, "run": run, "at": time.time()}}

    with contextlib.suppress(Refused, OSError):
        _change(root, tid, add)


def processes(root: Path, tid: str, run: str | None) -> dict:
    """The process numbers orch noted for this run; {} when none."""
    try:
        noted = _entry(root, tid).get("procs") or {}
    except Refused:
        return {}
    return {k: noted[k] for k in PIDS if k in noted} if noted.get("run") == run else {}


# ------------------------------------------------------------------ waiting messages (ORCH-6631)


def _sum(item: dict) -> str:
    said = json.dumps([item.get(k) for k in WORDS], ensure_ascii=True)
    return hashlib.sha256(said.encode()).hexdigest()


def _words(old: dict) -> dict:
    return {k: v for k, v in (old.get("words") or {}).items() if isinstance(v, dict)}


def came(root: Path, tid: str, item: dict, inside: bool) -> None:
    """orch takes this input in, before it is in the file. inside: written from inside an agent, so it is
    no person's words; a note that cannot be written (the sandbox) then only means that it starts nothing."""
    if not (item.get("human") or item.get("wake")):
        return

    def add(old: dict) -> dict:
        new = {"sum": _sum(item), "at": time.time(), "wake": item.get("wake")}
        return {"words": {**_words(old), item["id"]: new}}

    if counts(root) and not inside:
        _change(root, tid, add)
        return
    with contextlib.suppress(Refused, OSError):
        _change(root, tid, add)


def kept(root: Path, tid: str, items: list[dict], whole: bool = True) -> None:
    """The file holds these now: the note of one that was read, or is gone (whole: these are all), ends. What
    a prompt carried that was read (holds) is never given back."""
    here = {i.get("id"): bool(i.get("delivered_at")) for i in items}

    def ended(words: dict) -> dict:
        now, out = time.time(), {}
        for k, v in words.items():
            new = v if v.get("read") or not here.get(k, whole) else {**v, "read": now}
            if new.get("held") and here.get(new["held"]):
                new = {n: x for n, x in new.items() if n != "held"}
            if new is not v:
                out[k] = new
        return out

    with contextlib.suppress(Refused, OSError):
        if ended(_words(_entry(root, tid))):

            def end(old: dict) -> dict:
                words = _words(old)
                return {"words": {**words, **ended(words)}}

            _change(root, tid, end)


def holds(root: Path, tid: str, prompt: str, ids: list[str]) -> None:
    """This first prompt of a live start carries these inputs (only ones that counted: fresh)."""
    _set(root, tid, ids, held=prompt)


def fresh(root: Path, tid: str, items: list[dict]) -> list[str]:
    """The ids of those that count now: asked before a start takes them in, so that a start that fails gives
    back these, and no older one a helper wrote there once more."""
    return [i["id"] for i in messages(root, tid, items)]


def back(root: Path, tid: str, ids: list[str], prompts: list[str] | None = None) -> None:
    """These were not read after all and wait again (ids: from fresh). prompts: only those that one of these
    prompts carried, as orch noted it (the list in the file is not enough)."""
    _set(root, tid, ids, prompts, read=None, held=None)


def woke(root: Path, tid: str, items: list[dict]) -> None:
    """What became of their start (orch.toread), of the inputs that have a note."""
    wakes = {i["id"]: i.get("wake") for i in items}
    with contextlib.suppress(Refused):
        words = _words(_entry(root, tid))
        for k, w in wakes.items():
            if k in words and words[k].get("wake") != w:
                _set(root, tid, [k], wake=w)


def _set(root: Path, tid: str, ids: list[str], prompts: list[str] | None = None, **fields) -> None:
    def change(old: dict) -> dict:
        words = _words(old)
        for k in ids:
            if k in words and (prompts is None or words[k].get("held") in prompts):
                words[k] = {n: v for n, v in {**words[k], **fields}.items() if v is not None}
        return {"words": words}

    if ids:
        with contextlib.suppress(Refused, OSError):
            _change(root, tid, change)


def messages(root: Path, tid: str, items: list[dict], read: bool = False) -> list[dict]:
    """Of these inputs those orch itself took in, each with the `wake` orch noted. read: also those a helper
    has read. A note nobody can read: none, so nothing starts, and the inputs stay in the file."""
    if not items or not counts(root):
        return items
    words: dict = {}
    with contextlib.suppress(Refused):
        words = _words(_entry(root, tid))
    out = []
    for i in items:
        noted = words.get(i.get("id")) or {}
        if noted.get("sum") == _sum(i) and (read or not noted.get("read")):
            i = {k: v for k, v in i.items() if k != "wake"}
            out.append({**i, "wake": noted["wake"]} if noted.get("wake") else i)
    return out
