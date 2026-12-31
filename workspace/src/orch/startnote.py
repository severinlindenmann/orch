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
the same, so it is still known when a person turns the sandbox on.

An answer (ORCH-6679) can send words to another workspace, start work, merge or deploy, and a helper writes
the ticket's file. While the sandbox is on, every answer orch records is noted in `helper-answers.json`, a sum
over what was asked and answered, by whom and when:
{<workspace>: {<ticket>: {<question id>: {"sum", "used"?, "over"?, "merge"?, "at"?}}}}
Also noted: what a ticket waits for ("+request", "+plan"), so taking it out of the file does not end the wait.
Code that acts on an answer asks `answer_here` (history.acted_ticket, history.answer_proven) and leaves one
that is not noted. Turning the sandbox on notes the answers that stand then: until then the files counted.
One that was refused stays refused when the sandbox is turned off ("+refused", its sums).

A field an add-on's schema marks with "x-orch-recorded" (ORCH-6687) starts work a helper must not start by
writing it into a ticket's file. While the sandbox is on, orch notes who set it to what, among the answers
of the ticket: "+field:<add-on>.<key>": {"value", "by", "at"}; the add-on asks `field_here`. What stands in
the files when the sandbox is turned on counts, and once for a workspace that had it on before
(`fields_once`). One that did not count stays refused when it is turned off: {"refused": <value>}, until orch
sets the field again.

A question (ORCH-6680) lies in the file while it waits, and so does the message a ticket was made for, to
which its result goes back (ORCH-6681). While the sandbox is on, orch notes both among the answers of the
ticket: "+asked:<question id>": {"value": a sum of what the person sees}, "+from:<message id>": {"value":
<who sent it>}, and "+allow:<message id>" for the ticket whose card asks whether that task may start. A noted
question whose words changed takes no answer (`question_here`), and neither does one only orch itself asks
(`_only_orch`) that has no note; a helper's own question has none and is answered as it stands. A line about
what orch did by itself is noted like a question while its way back works. A result goes to a noted message
only (`from_here`). What stands in the files counts when the sandbox is turned on, and once at the update
(sandbox.note_fields) or after the note was lost.

A group task's result waits for the person's Done (ORCH-6697), and a helper writes the status and the group
mark in the file. So orch notes "+group:<message id>": {"title": as it was made} for such a ticket, and
"+done": {"value", "files"?: {name: sha256}} when it sets the ticket to Done outside a helper (tickets.write,
or sync from another computer). "value" is a sum of the title, the summary, the result files and what is in
them. The result goes only while both the file and that note say so (`accepted_here`), and once: "sent" in the
note, as a helper can take out of the file that it went.

A Merge card (ORCH-6686) holds its pull request for the person, and a helper can make it look answered, take
it back or take it out of the file. So every pull request orch made one for is noted for good in
`helper-merges.json`: {<workspace>: {"owner/name#12": <when>, "+off"?: [those made before the sandbox was
last turned off]}}, with the sandbox on or off. While it is on the merge queue merges none of them without
the person's own click, and none of "+off" after that (`carded`).

An encrypted copy of the workspace (ORCH-6791) carries of all this only what holds something back
(`_holds_back`): on the computer it is restored to, what was refused or held stays so (`from_copy`)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import time
from collections import Counter
from pathlib import Path

from orch.errors import Refused

FILE = "helper-starts.json"
ANSWERS = "helper-answers.json"
MERGES = "helper-merges.json"
_PULL = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([0-9]{1,9})")
# next to a ticket's question ids: it has another workspace's request card / a plan that waits for a yes
REQUEST, PLAN = "+request", "+plan"
FIELD = "+field:"  # with <add-on>.<key>: what orch set that field to (ORCH-6687)
ASKED = "+asked:"  # with a question's id: its words as orch asked it (ORCH-6680)
FROM, ALLOW = "+from:", "+allow:"  # with a message's id: made for it / asks about it (ORCH-6681)
DONE = "+done"  # the summary and files it was accepted with (ORCH-6697)
GROUP = "+group:"  # with a message's id: a task of a group, its result waits for DONE
VALUES = (FIELD, ASKED, FROM, ALLOW, DONE)  # noted as {"value"} or {"refused"}
CHANGED = "This question changed or can't be checked. Ask again."
REFUSED = "+refused"  # the answers orch refused when the sandbox was turned off
OFF = "+off"  # in MERGES: the cards made until then
ALL = ""  # no ticket has this id: under it, that the files were taken in (NOTED: the answers, MADE: the rest)
NOTED, MADE = "+noted", "+asked"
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
        with contextlib.suppress(Refused, OSError):  # not noted: then the add-on's next look does it
            fields_once(root)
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


def started(root: Path, tid: str, run: str | None) -> dict | None:
    """{"at", "mode", ...} of this run as orch noted it when it began; None when orch noted no such run, or
    noted that it ended (`ended`)."""
    try:
        noted = _entry(root, tid).get("run")
    except Refused:
        return None
    if not run or not isinstance(noted, dict) or noted.get("run") != run or noted.get("ended"):
        return None
    return noted


def ended(root: Path, tid: str, run: str | None = None) -> None:
    """This run (None: whichever orch noted last for the ticket) ended or was stopped: a record a helper
    writes later never makes it one that a restart cut."""

    def mark(old: dict) -> dict:
        noted = old.get("run")
        mine = isinstance(noted, dict) and run in (None, noted.get("run"))
        return {"run": {**noted, "ended": True}} if mine else {}

    if counts(root):
        with contextlib.suppress(Refused, OSError):
            _change(root, tid, mark)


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
    no person's words; a note that cannot be written (the sandbox) then only means that it starts nothing.
    What starts nothing anyway (the copy of an answer, a start prompt) is noted as `told`: it is shown as from
    whoever sent it only then (as_noted, ORCH-6769)."""
    told = not (item.get("human") or item.get("wake"))
    if told and (inside or not counts(root)):
        return

    def add(old: dict) -> dict:
        new = {"sum": _sum(item), "at": time.time(), "wake": item.get("wake")}
        return {"words": {**_words(old), item["id"]: {**new, "told": True} if told else new}}

    if counts(root) and not inside and not told:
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
        if noted.get("sum") == _sum(i) and not noted.get("told") and (read or not noted.get("read")):
            i = {k: v for k, v in i.items() if k != "wake"}
            out.append({**i, "wake": noted["wake"]} if noted.get("wake") else i)
    return out


def input_sums(root: Path, tid: str, unread: bool = False) -> dict:
    """{input id: sum} of what orch took in for this ticket. unread: only what no helper has read."""
    with contextlib.suppress(Refused):
        words = _words(_entry(root, tid)).items()
        return {k: v["sum"] for k, v in words if v.get("sum") and not (unread and v.get("read"))}
    return {}


def as_noted(root: Path, tid: str, items: list[dict], unread: bool = False) -> list[dict]:
    """The inputs as a helper or a person may read them (ORCH-6769). With the sandbox on a helper may have put
    one into the file: one orch did not take in is from nobody, and no start prompt either.
    unread: so is one that was read before and stands there as new. Not for a start prompt: a start that hung
    is built again from what it just marked read."""
    from orch import history, sandbox_door

    def claims(i: dict) -> bool:
        # a phone is a person too, whatever stands in `by` (runs._human_author)
        return i.get("via") in ("start", "phone") or bool(i.get("phone")) or history.needs_proof(i.get("by"))

    if not any(claims(i) for i in items) or not counts(root):
        return items
    sums = sandbox_door.inputs(tid, unread) if sandbox_door.limited() else input_sums(root, tid, unread)
    return [
        {**i, "by": history.UNRECORDED_BY, "via": None, "phone": None, "human": False}
        if claims(i) and sums.get(i.get("id")) != _sum(i)
        else i
        for i in items
    ]


# ------------------------------------------------------------------ answers (ORCH-6679)

_SEEN: tuple[tuple | None, dict] = (None, {})  # the file as last read; nobody changes what is in it


def _inside() -> bool:
    """This is a limited helper's own orch command: it cannot read the note and takes its tickets as they are.
    What acts on an answer runs outside."""
    from orch import runtoken

    return runtoken._NOW is not None


def _answers(root: Path) -> dict:
    """This workspace's noted answers; {} when there are none or the file cannot be read: then none counts."""
    from orch import config

    global _SEEN
    try:
        p = _file().with_name(ANSWERS)
        st = p.stat()
        mark = (str(p), st.st_mtime_ns, st.st_size, st.st_ino)
        if _SEEN[0] != mark:  # asked for every ticket
            doc = json.loads(p.read_text(encoding="utf-8"))
            _SEEN = (mark, doc if isinstance(doc, dict) else {})
    except (OSError, ValueError, Refused):
        return {}
    mine = _SEEN[1].get(config._perm_key(root))
    return mine if isinstance(mine, dict) else {}


def _answers_change(root: Path, change) -> None:
    """change(this workspace's answers), read and written under the one lock."""
    from orch import config

    p = _file().with_name(ANSWERS)
    with config._writing(p.with_name(".helper-answers.lock"), p):
        doc, top = config._read_for_write(p), config._perm_key(root)
        mine = dict(doc[top]) if isinstance(doc.get(top), dict) else {}
        change(mine)
        doc[top] = mine
        config._write_private(p, doc)


_ON: tuple[tuple | None, bool] = (None, False)


def shown_counts(root: Path) -> bool:
    """`counts` for what reads every ticket (a list, a page): read once while the settings stay."""
    global _ON
    from orch import ticketindex

    try:
        p = ticketindex.orch_home(root) / "sandbox.json"
        st = p.stat()
        mark = (str(root), str(p), st.st_mtime_ns, st.st_size, st.st_ino)
    except FileNotFoundError:
        return False  # nobody ever set the sandbox here
    except (OSError, Refused):
        return counts(root)
    if _ON[0] != mark:
        _ON = (mark, counts(root))
    return _ON[1]


def recorded_sums(root: Path) -> dict:
    """{ticket: {question id: {"sum", "over"?}}} of the answers orch recorded here: checksums, for a helper's
    own view."""
    out = {}
    for tid, mine in _answers(root).items():
        if isinstance(mine, dict):
            sums = {
                k: {n: v[n] for n in ("sum", "over", "said") if v.get(n)}
                for k, v in mine.items()
                if isinstance(v, dict) and v.get("sum")
            }
            if sums:
                out[tid] = sums
    return out


def notes_of(root: Path, tid: object) -> dict:
    """{question id: {"sum", "over"?}} noted for this ticket. A helper asks orch outside."""
    from orch import sandbox_door

    if not isinstance(tid, str):
        return {}
    got = sandbox_door.recorded(tid) if sandbox_door.limited() else _answers(root).get(tid)
    if not isinstance(got, dict):
        return {}
    return {k: v for k, v in got.items() if isinstance(v, dict) and v.get("sum")}


def recorded(notes: dict, q: dict) -> bool:
    """Did orch record exactly this answer, so it may be shown as a person's (ORCH-6769)? notes: notes_of. One
    that was replaced since only while the ticket says so: put back in place of the newer one it is none."""
    noted = _note_of(notes, q)
    if noted is None or noted["sum"] != _answer_sum(q):
        return False
    d = q.get("decision")
    return not noted.get("over") or bool(isinstance(d, dict) and d.get("replaced_by"))


def line_of(q: dict) -> str:
    """The history line of an answer (tickets.answer)."""
    return f"Answered {q.get('id')}: {q.get('answer')}"


def _line_sum(by: object, text: object) -> str:
    return hashlib.sha256(json.dumps([by, text]).encode()).hexdigest()[:16]


def _said(had: dict, q: dict) -> list[str]:
    """The lines of every answer to this question so far, the new one last."""
    said = list(had.get("said") or [])
    if said and had.get("sum") == _answer_sum(q):  # noted once more, not given once more
        return said
    return [*said, _line_sum(q.get("answered_by"), line_of(q))][-20:]


def lines_of(notes: dict, now: list[dict]) -> Counter:
    """How often each history line about an answer may be shown as a person's: as often as orch noted it.
    now: the questions whose answer is recorded (all there is for one from before the sandbox was on)."""
    out: Counter = Counter()
    for noted in notes.values():
        out.update(noted.get("said") or ())
    for q in {str(q.get("id")): q for q in now}.values():  # a question written twice counts once
        if not (notes.get(q.get("id")) or {}).get("said"):
            out[_line_sum(q.get("answered_by"), line_of(q))] += 1
    return out


def line_recorded(left: Counter, h: dict) -> bool:
    """Is this history line one of them? It is used up then: a copy of a real line is nobody's."""
    k = _line_sum(h.get("by"), h.get("text"))
    left[k] -= 1
    return left[k] >= 0


def _answer_sum(q: dict) -> str | None:
    from orch import history

    d = history._digest("answers", q)  # what was asked, the answer, who and how; None: it proves nothing
    more = history._digest("request", q.get("request"))  # the card of another workspace's request
    said = json.dumps([d, more, q.get("answered_at"), q.get("person") is True])
    return d and hashlib.sha256(said.encode()).hexdigest()


def _noted(root: Path, tid: object, q: dict) -> dict | None:
    return _note_of(_answers(root).get(tid) if isinstance(tid, str) else None, q)


def _note_of(mine: object, q: dict) -> dict | None:
    noted = mine.get(q.get("id")) if isinstance(mine, dict) and isinstance(q.get("id"), str) else None
    return noted if isinstance(noted, dict) and noted.get("sum") else None


def _stands(noted: dict | None, q: dict) -> bool:
    """orch noted exactly this answer and the person has not changed it since."""
    return noted is not None and not noted.get("over") and noted["sum"] == _answer_sum(q)


def _mark(q: dict) -> str:
    """This one answer, also one with no sum, among the refused ones: whatever id its file gives it."""
    said = json.dumps(q, sort_keys=True, default=str)
    return _answer_sum(q) or hashlib.sha256(said.encode()).hexdigest()


def _refused(mine: object) -> set[str]:
    kept = mine.get(REFUSED) if isinstance(mine, dict) else None
    return set(kept.get("sums") or ()) if isinstance(kept, dict) else set()


def any_refused(root: Path, tid: object) -> bool:
    """The ticket had an answer orch refused when the sandbox was last turned off (answers_refused)."""
    return isinstance(tid, str) and bool(_refused(_answers(root).get(tid)))


def _sums(questions: list) -> dict:
    from orch import review

    out = {}
    for q in questions:
        if not (isinstance(q, dict) and isinstance(q.get("id"), str) and not q["id"].startswith("+")):
            continue  # "+": orch's own entries (note_wait), whatever id a file gives a question
        if q.get("answer") is not None:
            out[q["id"]] = {"sum": _answer_sum(q)}
            if url := review.merge_url(q):
                out[q["id"]] |= {"merge": url, "at": q.get("answered_at")}  # lost_merges
            if isinstance(q.get("decision"), dict) and q["decision"].get("replaced_by"):
                out[q["id"]]["over"] = True
    return out


def answered(root: Path, tid: str, questions: list[dict]) -> None:
    """orch itself records these answers (tickets.write, before they are in the file)."""
    if not questions or not counts(root):
        return
    new = _sums(questions)
    olds = {(q.get("decision") or {}).get("replaces") for q in questions}

    def change(mine: dict) -> None:
        had = {k: {**v, "over": True} if k in olds else v for k, v in (mine.get(tid) or {}).items()}
        for q in questions:  # the history lines of every answer it had, also one taken back since
            if q.get("id") in new:
                new[q["id"]]["said"] = _said(had.get(q["id"]) or {}, q)
        mine[tid] = {**had, **new}

    try:
        _answers_change(root, change)
    except (Refused, OSError) as e:
        if _inside() or not any(str(q.get("answered_by") or "").startswith("human:") for q in questions):
            return  # no person's answer: it only starts nothing
        if isinstance(e, Refused):
            raise
        raise Refused(
            f"Your answer is not saved: orch cannot write {ANSWERS} in its own folder ({e.strerror or e}). "
            "Free some space or make the folder writable, then answer again."
        ) from None


def _pulls(questions: object) -> set[str]:
    """The pull requests of the Merge cards among these questions, answered or not."""
    from orch import review

    urls = (
        [review.merge_url(q) for q in questions if isinstance(q, dict)] if isinstance(questions, list) else []
    )
    found = [_PULL.fullmatch(u) for u in urls if u]
    return {f"{m[1].lower()}#{int(m[2])}" for m in found if m}  # GitHub names do not care about case


def _merges(root: Path) -> dict:
    """This workspace's noted Merge cards. Refused when the file is there and cannot be read."""
    from orch import config

    p = _file().with_name(MERGES)
    try:
        mine = json.loads(p.read_text(encoding="utf-8")).get(config._perm_key(root), {})
        return mine if isinstance(mine, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError):
        raise Refused(
            f"{p} cannot be read, so orch does not know which pull requests a person merges. "
            "Make it readable, or delete it when it is damaged."
        ) from None


def cards_made(root: Path, questions: object, new: bool = False) -> None:
    """Note the pull requests of the Merge cards among these questions. Called by tickets.write before they
    are in the file, and by `carded`. new: orch makes a card now; one that cannot be noted while the sandbox
    is on is not made."""
    from orch import config

    pulls = _pulls(questions)
    if not pulls or _inside():
        return
    try:
        if pulls <= _merges(root).keys():
            return
        p = _file().with_name(MERGES)
        with config._writing(p.with_name(".helper-merges.lock"), p):
            doc, top = config._read_for_write(p), config._perm_key(root)
            mine = doc[top] if isinstance(doc.get(top), dict) else {}
            doc[top] = {**dict.fromkeys(sorted(pulls), time.time()), **mine}
            config._write_private(p, doc)
    except (Refused, OSError) as e:
        if not (new and counts(root)):
            return
        if isinstance(e, Refused):
            raise
        raise Refused(
            f"The Merge card is not made: orch cannot write {MERGES} in its own folder ({e.strerror or e}). "
            "Free some space or make the folder writable, then ask again."
        ) from None


def _all_questions(rows: list[dict]) -> list:
    return [q for t in rows if isinstance(t.get("questions"), list) for q in t["questions"]]


def _cards_stay(root: Path) -> None:
    """The sandbox is about to be turned off everywhere: what a helper did to a Merge card until now frees no
    pull request after it."""
    from orch import config, tickets

    cards_made(root, _all_questions(tickets.list_all(root, include_general=True)))
    if not _merges(root):
        return
    p = _file().with_name(MERGES)
    with config._writing(p.with_name(".helper-merges.lock"), p):
        doc, top = config._read_for_write(p), config._perm_key(root)
        mine = doc[top] if isinstance(doc.get(top), dict) else {}
        doc[top] = {**mine, OFF: sorted(k for k in mine if k != OFF)}
        config._write_private(p, doc)


def card_moved(root: Path, pull: str) -> None:
    """This pull request ("owner/name#12") is the one of a noted Merge card, under the address it has
    since its repository was renamed (ORCH-6687)."""
    from orch import config

    p = _file().with_name(MERGES)
    with config._writing(p.with_name(".helper-merges.lock"), p):
        doc, top = config._read_for_write(p), config._perm_key(root)
        mine = doc[top] if isinstance(doc.get(top), dict) else {}
        doc[top] = {pull: time.time(), **mine}
        config._write_private(p, doc)


def carded(root: Path, rows: list[dict] = ()) -> set[str]:
    """Every pull request ("owner/name#12") orch ever made a Merge card for, whatever the ticket files say.
    rows: tickets just read; a card in them that a limited helper asked for itself is noted here. While the
    sandbox is off the files count: then only those from before it was turned off. Refused when the note is
    there and cannot be read."""
    if not counts(root):
        return set(_merges(root).get(OFF) or ())
    seen = _all_questions(rows)
    cards_made(root, seen)
    answered_ = [
        _PULL.fullmatch(str(v["merge"]))
        for mine in _answers(root).values()
        for v in mine.values()
        if isinstance(v, dict) and v.get("merge")
    ]
    return {
        *(_merges(root).keys() - {OFF}),
        *_pulls(seen),
        *(f"{m[1].lower()}#{int(m[2])}" for m in answered_ if m),
    }


def _in_files(root: Path) -> dict:
    """What the ticket files say now, in the note's shape."""
    from orch import runs, tickets

    now = {}
    noted, fields = _answers(root), recorded_fields(root)
    for t in tickets.list_all(root, include_general=True):
        no = _refused(noted.get(t["id"]))
        sums = _sums(
            [q for q in t.get("questions") or [] if not (no and isinstance(q, dict) and _mark(q) in no)]
        )
        did = []  # acted on already, as each part notes it on the ticket
        for part in (t.get("ext") or {}).values():
            if isinstance(part, dict):
                for ids in (part.get("answers_done"), part.get("acted")):
                    did += ids if isinstance(ids, list) else []  # a helper may have written anything there
        sums = {k: {**v, "used": True} if k in did else v for k, v in sums.items()}
        if any(isinstance(q, dict) and q.get("kind") == "relay:request" for q in t.get("questions") or []):
            r = (t.get("ext") or {}).get("relay")
            sums[REQUEST] = {"to": r.get("from") if isinstance(r, dict) else None}
        if runs._plan_open(t):
            sums[PLAN] = {}
        sums |= {k: {"value": v} for k, v in _values(root, t, fields).items()} | _groups(t)
        if sums:
            now[t["id"]] = sums
    return now


def answers_stand(root: Path) -> None:
    """The sandbox is about to be turned on: the answers in the files now are the ones that count, but not one
    it refused before (answers_refused). A wait, and a Merge card's answer, is not forgotten."""
    from orch import tickets

    now = _in_files(root)
    cards_made(root, _all_questions(tickets.list_all(root, include_general=True)))

    def change(mine: dict) -> None:
        for tid, had in mine.items():
            for key, old in had.items():
                v = (now.get(tid) or {}).get(key)
                if key.startswith(VALUES):
                    if v is not None and (
                        old.get("refused") == v["value"] or (old.get("sent") and old["value"] == v["value"])
                    ):
                        now[tid][key] = old
                elif v is None:
                    if key.startswith("+") or "merge" in old or REFUSED in had:
                        now.setdefault(tid, {})[key] = old
                elif key.startswith("+"):
                    now[tid][key] = old
                elif old.get("sum") == v.get("sum"):
                    v |= {k: True for k in ("used", "over") if old.get(k)}
        now[ALL] = {NOTED: {}, MADE: {}}
        mine.clear()
        mine.update(now)

    _answers_change(root, change)


def answers_refused(root: Path) -> None:
    """The sandbox is about to be turned off everywhere: an answer in a file that orch did not note stays
    refused, now and when it is turned on again. Not for a workspace that was on before orch noted answers:
    there nobody can tell, and turning it off and on takes them in. The same for the recorded fields. The pull
    requests with a Merge card stay held for the person too (`carded`). Refused while the note is there and
    cannot be read."""
    from orch import tickets

    if unreadable(root):
        raise Refused(
            f"{_file().with_name(ANSWERS)} cannot be read, so orch does not know which answers a helper "
            "wrote itself. The sandbox stays on. Make the file readable, then turn the sandbox off again. "
            "When it is damaged, read the answered questions first, then delete it: every answer in the "
            "tickets counts then."
        )
    _cards_stay(root)
    if change := _refusing(root, tickets.list_all(root, include_general=True)):
        _answers_change(root, change)


def _refusing(root: Path, rows: list[dict]):
    """change(this workspace's answers): notes as refused what these tickets say and orch did not note, while
    the sandbox is on. None: nothing was ever taken in here, so nobody can tell."""
    from orch import sandbox

    noted, fields = NOTED in _answers(root).get(ALL, {}), sandbox.fields_noted(root)
    made = sandbox.asked_noted(root)
    if not noted and not fields and not made:
        return None

    def change(mine: dict) -> None:
        for t in rows:
            ours = {ASKED + str(q.get("id")) for q in _open(t) if _only_orch(q)}
            for key, value in _values(root, t, fields, made).items():
                had = mine.get(t["id"]) or {}
                if key.startswith(ASKED) and key not in had and key not in ours:
                    continue  # a helper's own question
                if key == DONE and not group_task(root, t):
                    continue  # nothing waits for its accept
                if (had.get(key) or {}).get("value") != value:
                    mine[t["id"]] = {**had, key: {"refused": value}}
            if not noted:
                continue
            had = mine.get(t["id"]) or {}
            given = [q for q in _all_questions([t]) if isinstance(q, dict) and q.get("answer") is not None]
            if new := {_mark(q) for q in given if not _stands(_note_of(had, q), q)}:
                mine[t["id"]] = {**had, REFUSED: {"sums": sorted(new | _refused(had))}}

    return change


# ------------------------------------------------------------------ the encrypted copy (ORCH-6791)


def _holds_back(key: str, note: object) -> dict | None:
    """The part of a note that only ever stops something, None when it has none. Nothing else goes into an
    encrypted copy or comes out of one: no copy can say that an answer counts."""
    if not isinstance(note, dict):
        return None
    if key == REFUSED:
        return {"sums": sorted(x for x in _refused({REFUSED: note}) if isinstance(x, str))}
    if key == PLAN:
        return {}
    if key == REQUEST:
        return {"to": note.get("to")}
    if key.startswith(GROUP):
        return {"title": note.get("title")}
    if key.startswith(VALUES):
        return {"refused": note["refused"]} if "refused" in note else None
    if key.startswith("+") or not isinstance(note.get("sum"), str):
        return None
    out = {"used": True} if note.get("used") else {}
    if note.get("over"):
        out |= {k: note[k] for k in ("merge", "at") if k in note} | {"over": True}
    return {"sum": note["sum"], **out} if out else None


def any_notes(root: Path) -> bool:
    """There is something for_copy may have to say of the tickets here. Refused when a note cannot be read."""
    fields_once(root)  # after a person deleted a damaged note: what the files say counts again
    return counts(root) or bool(_answers(root)) or unreadable(root)


def for_copy(root: Path, tid: str, data: bytes) -> tuple[dict | None, dict]:
    """(the ticket, its notes that go with it) for a ticket file as it goes into the copy, right after it was
    read: with what turning the sandbox off now would refuse in it. None: orch does not list such a file."""
    from orch import tickets

    try:
        t = json.loads(data)
    except ValueError:
        return None, {}
    if not isinstance(t, dict) or t.get("id") != tid or tickets.newer_format(t) or tickets.shape_problem(t):
        return None, {}
    t = tickets.fill_missing(t)
    had = _answers(root).get(tid)
    mine = {tid: had} if isinstance(had, dict) else {}
    if counts(root) and (change := _refusing(root, [t])):
        change(mine)
    # pairs: a helper can write a second question with the same id
    here = {(q.get("id"), _answer_sum(q)) for q in _all_questions([t]) if isinstance(q, dict)}
    kept = {}
    for k, v in (mine.get(tid) or {}).items():
        # an answer's own note only while the file holds that answer; one taken out of it: merges_for_copy
        if (k.startswith("+") or (k, v.get("sum")) in here) and (v := _holds_back(k, v)) is not None:
            kept[k] = v
    return t, kept


def merges_for_copy(root: Path, rows: list[dict] | None, notes: dict) -> dict:
    """All notes of a copy with these tickets (notes: {ticket: its own}, for_copy). A noted answer on a Merge
    card that its ticket no longer holds, or in a ticket that is hidden now, goes along as one that only ends
    an older Merge (lost_merges), and every pull request that a person merges stays held. rows None: there was
    no note when the copy began, so its files count as they are. Refused when a note cannot be read."""
    from orch import tickets

    if unreadable(root):
        raise Refused(f"{_file().with_name(ANSWERS)} cannot be read.")
    held = carded(root, rows or [])
    here = {
        (t["id"], q.get("id"), _answer_sum(q))
        for t in rows or []
        if not tickets.is_hidden(t)  # the merge queue does not read those
        for q in _all_questions([t])
        if isinstance(q, dict)
    }
    out = {tid: dict(v) for tid, v in notes.items() if v}
    for tid, mine in _answers(root).items() if rows is not None else ():
        for k, v in mine.items():
            if v.get("merge") and (tid, k, v.get("sum")) not in here:
                out.setdefault(tid, {})[k] = _holds_back(k, {**v, "over": True})
    return {"answers": out, "merges": sorted(_merges(root).keys() - {OFF}), "held": sorted(held)}


def from_copy(root: Path, notes: object) -> None:
    """Take in the notes of a copy, before its tickets are here. They tell of the very files that come, so one
    wins over a note this folder had for the same thing; no other note goes away. Refused when a note here
    cannot be read: writing would end what it says."""
    from orch import config

    notes = notes if isinstance(notes, dict) else {}
    answers = notes.get("answers") if isinstance(notes.get("answers"), dict) else {}
    held = {x for x in notes.get("held") or () if isinstance(x, str) and x != OFF}
    pulls = held | {x for x in notes.get("merges") or () if isinstance(x, str) and x != OFF}
    if not answers and not pulls:
        return
    _merges(root)
    if unreadable(root):
        raise Refused(
            f"{_file().with_name(ANSWERS)} cannot be read. Make it readable, or delete it when it is damaged."
        )

    def change(mine: dict) -> None:
        for tid, new in answers.items():
            if tid == ALL or not isinstance(new, dict):
                continue
            had = dict(mine.get(tid) or {})
            for k, v in new.items():
                if (v := _holds_back(k, v)) is None:
                    continue
                old = had.get(k) or {}
                if k == REFUSED:
                    v = {"sums": sorted(_refused(new) | _refused(had))}
                elif "sum" in v and old.get("sum") == v["sum"]:
                    v = {**old, **v}
                had[k] = v
            if had:
                mine[tid] = had

    if answers:
        _answers_change(root, change)
    if pulls:
        p = _file().with_name(MERGES)
        with config._writing(p.with_name(".helper-merges.lock"), p):
            doc, top = config._read_for_write(p), config._perm_key(root)
            mine = doc[top] if isinstance(doc.get(top), dict) else {}
            off = {*(mine.get(OFF) or ()), *held}
            doc[top] = {**dict.fromkeys(sorted(pulls), time.time()), **mine, OFF: sorted(off)}
            config._write_private(p, doc)


def note_wait(root: Path, tid: str, name: str, on: bool = True, **more) -> None:
    """While the sandbox is on: keep out of a helper's reach that this ticket waits (REQUEST, with `to`: the
    workspace that asked; PLAN). on False: it does not after all."""

    def change(mine: dict) -> None:
        had = {k: v for k, v in (mine.get(tid) or {}).items() if k != name}
        mine[tid] = {**had, name: more} if on else had

    if counts(root):
        _answers_change(root, change)


def unreadable(root: Path) -> bool:
    """The note is there and cannot be read now: nobody can tell what waits."""
    try:
        return not isinstance(json.loads(_file().with_name(ANSWERS).read_text(encoding="utf-8")), dict)
    except FileNotFoundError:
        return False
    except (OSError, ValueError, Refused):
        return True


def waits_for(root: Path, tid: object, name: str) -> bool:
    if not counts(root) or _inside() or not isinstance(tid, str):
        return False
    mine = _answers(root)
    return name in (mine.get(tid) or {}) if mine else unreadable(root)


def goes_to(root: Path, tid: str, frm: object) -> bool:
    """Is `frm` the workspace whose request this ticket was made for? The ticket's file and the cards in it
    are a helper's to write, the note is not."""
    if not waits_for(root, tid, REQUEST):
        return True
    return ((_answers(root).get(tid) or {}).get(REQUEST) or {}).get("to") == frm


def plan_ticket(root: Path, t: dict) -> dict:
    """The ticket as whoever asks "has the person said yes to its plan?" reads it: "Show plan first" as it was
    set, and no yes that orch did not record."""

    def real(q) -> bool:
        return not isinstance(q, dict) or q.get("answer") is None or answer_here(root, t.get("id"), q)

    first = t.get("plan_first") or waits_for(root, t.get("id"), PLAN)
    qs = [q if real(q) else {**q, "answer": None} for q in t.get("questions") or []]
    return {**t, "plan_first": first, "questions": qs}


def answer_here(root: Path, tid: object, q: dict) -> bool:
    """May orch act on this answer, as the ticket's file has it? With the sandbox on only when orch noted
    exactly this one and the person has not changed it since. Turned off, one it refused stays refused."""
    if _inside():
        return True
    if not counts(root):
        return not any_refused(root, tid) or _mark(q) not in _refused(_answers(root)[tid])
    return _stands(_noted(root, tid, q), q)


def lost_merges(root: Path, rows: list[dict]) -> list[tuple[str, str]]:
    """(pull request, when) of every noted answer on a Merge card that `rows`, the very tickets the caller
    goes by, do not hold as noted. The newest answer decides there: a "send back" taken out of its file, or a
    ticket a helper made drop out of the list, must not bring an older Merge back, also once the sandbox is
    off."""
    if _inside():
        return []
    noted = [
        (tid, qid, v) for tid, mine in _answers(root).items() for qid, v in mine.items() if v.get("merge")
    ]
    of = {tid for tid, _, _ in noted}
    here = {
        (t["id"], q.get("id"), _answer_sum(q))
        for t in rows
        if t.get("id") in of
        for q in t.get("questions") or []
        if isinstance(q, dict)
    }
    return [(v["merge"], str(v.get("at") or "")) for tid, qid, v in noted if (tid, qid, v["sum"]) not in here]


def answer_used(root: Path, tid: str, qid: str, used: bool = True) -> bool:
    """orch acts on this answer (used False: it did not after all): once, whatever the ticket's file says
    later. False when that could not be noted: then nothing may start on it."""
    if not counts(root):
        return True
    found: list[bool] = []

    def change(mine: dict) -> None:
        got = mine.get(tid)
        if isinstance(got, dict) and isinstance(got.get(qid), dict):
            new = {k: v for k, v in got[qid].items() if k != "used"}
            mine[tid] = {**got, qid: {**new, "used": True} if used else new}
            found.append(True)

    with contextlib.suppress(Refused, OSError):
        _answers_change(root, change)
        return bool(found)
    return False


def was_used(root: Path, tid: str, q: dict) -> bool:
    return counts(root) and bool((_noted(root, tid, q) or {}).get("used"))


# ------------------------------------------------------------------ recorded fields (ORCH-6687)

# an add-on marks the field of its ticket_ext schema it starts work on
MARK = "x-orch-recorded"


def _marked(schema: object) -> list[str]:
    props = schema.get("properties") if isinstance(schema, dict) else None
    props = props if isinstance(props, dict) else {}
    return [k for k, v in props.items() if isinstance(v, dict) and v.get(MARK) is True]


def recorded_fields(root: Path) -> list[str]:
    """Every "<add-on>.<key>" that is recorded, also of an add-on that is not on in this workspace now."""
    from orch import addons

    out = []
    for name, m in addons.discover().items():
        rel = m.get("ticket_ext") or (m.get("ticket_fields") or {}).get("schema")
        with contextlib.suppress(OSError, ValueError):  # a schema nobody can read: its add-on writes nothing
            schema = json.loads((m["dir"] / rel).read_text(encoding="utf-8")) if rel else None
            out += [f"{name}.{k}" for k in _marked(schema)]
    return sorted(out)


def _field_of(ticket: dict, name: str) -> object:
    addon, _, key = name.partition(".")
    ext = ticket.get("ext")
    part = ext.get(addon) if isinstance(ext, dict) else None
    return part.get(key) if isinstance(part, dict) else None


def _values(root: Path, ticket: dict, fields: list[str], made: bool = True) -> dict:
    """What the ticket's file says now of what is noted by its value (VALUES). made: also its open questions,
    its messages and that it is done."""
    out = {FIELD + n: v for n in fields if (v := _field_of(ticket, n)) is not None}
    if made:
        out |= {ASKED + str(q.get("id")): v for q in _open(ticket) if (v := _question_sum(q))}
        out |= _messages_of(ticket)
        went = _relay_of(ticket).get("result_sent")
        if ticket.get("status") == "done" and not went and any(k.startswith(FROM) for k in out):
            out[DONE] = _result_sum(ticket, _file_marks(root, ticket))
    return out


def _value_note(root: Path, tid: object, key: str) -> dict:
    mine = _answers(root).get(tid) if isinstance(tid, str) else None
    noted = mine.get(key) if isinstance(mine, dict) else None
    return noted if isinstance(noted, dict) else {}


def _field_note(root: Path, tid: object, name: str) -> dict:
    return _value_note(root, tid, FIELD + name)


def field_set(root: Path, tid: str, addon: str, values: dict, by: str, schema: dict | None = None) -> None:
    """orch sets these fields of the add-on's data, before they are in the file; the caller holds the ticket.
    Refused when that cannot be noted. With the sandbox off only an earlier refusal ends."""
    if _inside() or not values:
        return
    on = counts(root)
    if not on and not any(_field_note(root, tid, f"{addon}.{k}") for k in values):
        return
    if schema is None:
        from orch import addons

        schema = addons.active_ext_schema(root, addon)
    new = {f"{FIELD}{addon}.{k}": values[k] for k in _marked(schema) if k in values}
    if not new:
        return

    def change(mine: dict) -> None:
        had = {k: v for k, v in (mine.get(tid) or {}).items() if k not in new}
        noted = {k: {"value": v, "by": by, "at": time.time()} for k, v in new.items()} if on else {}
        mine[tid] = {**had, **noted}

    try:
        _answers_change(root, change)
    except OSError as e:
        raise Refused(
            f"Not set: orch cannot write {ANSWERS} in its own folder ({e.strerror or e}). "
            "Free some space or make the folder writable, then set it again."
        ) from None


def field_gone(root: Path, tid: str, addon: str, key: str = "") -> None:
    """orch takes this field, or without key all of the add-on's data, off the ticket."""
    name = f"{FIELD}{addon}.{key}"

    def ends(k: str) -> bool:
        return k == name if key else k.startswith(name)

    if _inside() or not any(ends(k) for k in _answers(root).get(tid) or {}):
        return
    with contextlib.suppress(Refused, OSError):  # the file says off all the same

        def change(mine: dict) -> None:
            mine[tid] = {k: v for k, v in (mine.get(tid) or {}).items() if not ends(k)}

        _answers_change(root, change)


def field_here(root: Path, ticket: dict, addon: str, key: str) -> bool:
    """May the add-on act on this field, as the ticket's file has it? With the sandbox on only when orch set
    it to that. Turned off, one that did not count stays refused."""
    if _inside():
        return True
    value, noted = _field_of(ticket, f"{addon}.{key}"), _field_note(root, ticket.get("id"), f"{addon}.{key}")
    if not counts(root):
        return "refused" not in noted or noted["refused"] != value
    return "value" in noted and noted["value"] == value


def field_left(root: Path, ticket: dict, addon: str, key: str) -> None:
    """The file no longer says what orch noted (another computer switched it off, or a helper did): the note
    ends, so that the old value written there once more does not count."""
    from orch import tickets

    name, tid = f"{addon}.{key}", ticket.get("id")
    noted = _field_note(root, tid, name)
    if "value" not in noted or noted["value"] == _field_of(ticket, name):
        return
    with (
        contextlib.suppress(Refused, OSError),
        tickets.locked(root, tid),
    ):  # orch notes it before the file has it
        if _field_of(tickets.load_raw(root, tid), name) != noted["value"]:
            field_gone(root, tid, addon, key)


def fields_once(root: Path) -> None:
    """A workspace that had the sandbox on before orch recorded a field: what the files say now counts, once.
    Refused when that cannot be noted, or the note cannot be read."""
    from orch import sandbox

    if _inside() or not counts(root):
        return
    if unreadable(root):
        raise Refused(
            f"{_file().with_name(ANSWERS)} cannot be read, so orch does not know what a person set on the "
            "tickets. Make the file readable, or delete it when it is damaged and set those switches again."
        )
    sandbox.note_fields(root)


def lost(root: Path) -> bool:
    """The note of what the tickets were made for is gone: a person deleted the file, damaged as it was."""
    return MADE not in _answers(root).get(ALL, {})


def came_meanwhile(root: Path) -> None:
    """The sandbox is on now: what came into the files after answers_stand read them and before the setting
    was saved was not noted, and it counts too."""
    now = _in_files(root)

    def change(mine: dict) -> None:
        for tid, new in now.items():
            mine[tid] = {**new, **(mine.get(tid) or {})}

    _answers_change(root, change)


def fields_stand(root: Path, names: list[str], made: bool = False) -> None:
    """What the ticket files say in these fields counts, but not where orch noted something already. made:
    also the open questions, the messages the tickets were made for and which are done."""
    from orch import tickets

    rows = tickets.list_all(root, include_general=True)

    def change(mine: dict) -> None:
        for t in rows:
            had = mine.get(t["id"]) or {}
            new = {k: {"value": v} for k, v in _values(root, t, names, made).items()}
            if new := {k: v for k, v in (new | (_groups(t) if made else {})).items() if k not in had}:
                mine[t["id"]] = {**had, **new}
        if made:
            mine[ALL] = {**(mine.get(ALL) or {}), MADE: {}}

    _answers_change(root, change)


# ------------------------------------------------------------------ questions as asked (ORCH-6680)

# `orch ask` takes none of these from a caller (tickets.ask): only orch's own code asks such a question
_ACTS = {"add_workspace", "start_when", "triage", "manager", "offer"}


def _open(ticket: dict) -> list[dict]:
    """Its questions a person can still click on, also the way back of what orch did by itself."""
    from orch import tickets

    rows = [q for q in _all_questions([ticket]) if isinstance(q, dict)]
    return [q for q in rows if q.get("answer") is None or tickets.itself_open(q)]


def _only_orch(q: dict) -> bool:
    act = q.get("action")
    return (
        q.get("request") is not None
        or str(q.get("kind") or "").startswith(("relay:", "update:"))
        or (isinstance(act, dict) and not _ACTS.isdisjoint(act))
    )


def _question_sum(q: dict) -> str | None:
    """What the person is shown of the question. A plain one may be asked again with another suggestion, also
    by a limited helper (tickets.ask), so its suggestion is not in it. None: it cannot be written down."""
    from orch import tickets

    if q.get("card") is None and not _only_orch(q):
        q = {k: v for k, v in q.items() if k not in ("recommended", "because")}
    d = tickets.question_digest(q)
    return None if d == tickets.QUESTION_UNENCODABLE else d


def asked(root: Path, tid: str, questions: list[dict]) -> None:
    """orch itself asks these (tickets.write, before they are in the file). Inside a limited helper nothing
    can be noted: its question is its own words."""
    if not questions or _inside() or not counts(root):
        return
    new = {ASKED + q["id"]: {"value": _question_sum(q)} for q in questions}

    def change(mine: dict) -> None:
        mine[tid] = {**(mine.get(tid) or {}), **new}

    _answers_change(root, change)


def question_here(root: Path, tid: str, q: dict) -> None:
    """Refused when the question in the file is not the one orch asked: asked before anything happens on the
    person's answer. Turned off, one that did not hold then stays refused."""
    if _inside():
        return
    on = counts(root)
    if on:
        fields_once(root)
    now, noted = _question_sum(q), _value_note(root, tid, ASKED + str(q.get("id")))
    if not on:
        fine = "refused" not in noted or noted["refused"] != now
    elif noted:
        fine = now is not None and noted.get("value") == now
    else:  # one answered already has its answer noted
        fine = not _only_orch(q) or (q.get("answer") is not None and answer_here(root, tid, q))
    if not fine:
        raise Refused(CHANGED)


# ------------------------------------------------------------------ what a ticket was made for (ORCH-6681)


def _messages_of(ticket: dict) -> dict:
    """{key: who sent it} of the messages the file names: where its result goes, what its card asks of."""
    if not (r := _relay_of(ticket)):
        return {}
    asks = r["asks"] if isinstance(r.get("asks"), list) else []
    rows = [(ALLOW, r.get("allow_message"), r.get("from"))]
    if not r.get("several"):  # it holds words of others too: nothing goes back, whoever takes the mark away
        rows += [(FROM, r.get("message"), r.get("from"))]
    rows += [(FROM, a.get("message"), a.get("from")) for a in asks if isinstance(a, dict)]
    return {k + mid: frm for k, mid, frm in rows if isinstance(mid, str) and isinstance(frm, str)}


def made_for(root: Path, tid: str, frm: str, mid: str, what: str = FROM, group: bool = False) -> None:
    """orch makes this ticket for message `mid` of `frm` (group: a group's task). Sandbox off: only an earlier
    refusal ends."""
    on, key = counts(root), what + mid
    if _inside() or not (on or _value_note(root, tid, key)):
        return

    task = {}
    if group and on:
        from orch import tickets

        task = {GROUP + mid: {"title": tickets.load_raw(root, tid).get("title")}}

    def change(mine: dict) -> None:
        had = {k: v for k, v in (mine.get(tid) or {}).items() if k != key}
        mine[tid] = {**had, key: {"value": frm}, **task} if on else had

    _answers_change(root, change)


def from_here(root: Path, ticket: dict, frm: object, mid: object, what: str = FROM) -> bool:
    """Was this ticket made for message `mid` of `frm`? With the sandbox on the note says so, not the file."""
    if _inside():
        return True
    noted = _value_note(root, ticket.get("id"), f"{what}{mid}")
    if not counts(root):
        return "refused" not in noted or noted["refused"] != frm
    return "value" in noted and noted["value"] == frm


def senders_mixed(root: Path, ticket: dict, senders: set) -> None:
    """Words of `senders` went on the ticket, its file says by now whom it still answers
    (inbox_drop.several): a message it no longer answers cannot be named there again."""
    if _inside() or not counts(root):
        return
    here = _messages_of(ticket)

    def change(mine: dict) -> None:
        had = mine.get(ticket["id"]) or {}
        named = {v.get("value") for k, v in had.items() if k.startswith(FROM)}
        gone = [
            k
            for k, v in had.items()
            if k.startswith(FROM) and senders - {v.get("value")} and (senders - named or k not in here)
        ]
        mine[ticket["id"]] = {k: v for k, v in had.items() if k not in gone}

    if any(k.startswith(FROM) for k in _answers(root).get(ticket["id"]) or {}):
        _answers_change(root, change)


# ------------------------------------------------------------------ a group task's accept (ORCH-6697)


def _relay_of(ticket: dict) -> dict:
    ext = ticket.get("ext")
    r = ext.get("relay") if isinstance(ext, dict) else None
    return r if isinstance(r, dict) else {}


def _groups(ticket: dict) -> dict:
    r = _relay_of(ticket)
    if not (r.get("group_task") and isinstance(r.get("message"), str)):
        return {}
    return {GROUP + r["message"]: {"title": ticket.get("title")}}


def group_task(root: Path, ticket: dict) -> bool:
    """Its result waits for the person's Done: its file says so, or orch noted it. Any group task noted for
    the ticket: a helper also writes which message its file names."""
    if _relay_of(ticket).get("group_task"):
        return True
    mine = {} if _inside() else _answers(root).get(ticket.get("id")) or {}
    return any(k.startswith(GROUP) for k in mine)


def _file_marks(root: Path, ticket: dict, files: list | None = None) -> dict:
    """{name: sha256 of its bytes} of the result files that go, None for one of the newest that cannot be
    sent. files: the (name, bytes) that are about to leave, so that what is checked is what goes."""
    from orch import relay

    names = [str(ev.get("ref")).rsplit("/", 1)[-1] for ev in reversed(relay._result_evidence(ticket))]
    marks = dict.fromkeys(list(dict.fromkeys(names))[: relay.PEER_RESULT_FILES])
    for name, data in relay._result_files(root, ticket) if files is None else files:
        marks[name] = hashlib.sha256(data).hexdigest()
    return marks


def _result_sum(ticket: dict, marks: dict) -> str:
    """The title, words and files that leave as its result, and what is in the files (_file_marks)."""
    from orch import relay

    marked = [ev.get("ref") for ev in relay._result_evidence(ticket)]  # only these are sent
    said = [ticket.get("title"), relay._told_mark(ticket), marked, sorted(marks.items())]
    return hashlib.sha256(json.dumps(said).encode()).hexdigest()[:16]


def accepted_here(root: Path, ticket: dict, files: list | None = None) -> bool:
    """Is this group task done, with the result it has now? With the sandbox on only when orch set it to Done
    itself, not a helper in the file; one refused then stays refused when it is turned off. Where the person
    lets helpers finish tickets themselves (a setting closed to a limited helper) no accept is waited for.
    files: the result files as read for sending (_file_marks)."""
    from orch import config

    if ticket.get("status") != "done":
        return False
    if _inside() or config.agents_may_finish(root):
        return True
    noted = _value_note(root, ticket.get("id"), DONE)
    key = "value" if counts(root) else "refused"
    if key not in noted:
        return key == "refused"  # no file is read for it
    same = noted[key] == _result_sum(ticket, _file_marks(root, ticket, files))
    return same if key == "value" else not same


def words_wait(root: Path, ticket: dict) -> bool:
    """A group task without its accept: no message about it carries its summary (relay_send.ticket_line).
    Sandbox off: only one refused then."""
    if not group_task(root, ticket) or accepted_here(root, ticket):
        return False
    return counts(root) or "refused" in _value_note(root, ticket.get("id"), DONE)


def shown_title(root: Path, ticket: dict) -> str:
    """The title other workspaces get: a group task's new one waits for the accept like its other words
    (words_wait), until then the one orch made the ticket with."""
    if not words_wait(root, ticket):
        return str(ticket.get("title") or "")
    mine = {} if _inside() else _answers(root).get(ticket.get("id")) or {}
    made = (v.get("title") for k, v in mine.items() if k.startswith(GROUP) and isinstance(v, dict))
    return next((t for t in made if isinstance(t, str) and t), "Task")


def result_went(root: Path, ticket: dict) -> bool:
    """The result of this accept left already, whatever the ticket's file says; sandbox off too."""
    return bool(_value_note(root, ticket.get("id"), DONE).get("sent"))


def result_goes(root: Path, tid: str) -> None:
    """It left now: one accept sends once. The caller holds the ticket."""
    if not counts(root) or "value" not in _value_note(root, tid, DONE):
        return

    def change(mine: dict) -> None:
        had = mine.get(tid) or {}
        if DONE in had:
            mine[tid] = {**had, DONE: {**had[DONE], "sent": True}}

    _answers_change(root, change)


GIVEN, KEPT = "given", "kept"


def accepted(root: Path, ticket: dict, stands: str, known: dict | None = None) -> None:
    """orch writes this ticket, before it is in the file. stands: GIVEN, it was not done until now; KEPT, it
    was done as noted (accepted_here); "": it was done, but not by orch. Refused when an accept cannot be
    noted. Sandbox off: only an earlier refusal ends. known (sync): the only files that count, {name: sha256}
    of those accepted here before; whoever accepted elsewhere did not have the files that are here."""
    if _inside() or not group_task(root, ticket):
        return
    noted, on = _value_note(root, ticket["id"], DONE), counts(root)
    done = ticket.get("status") == "done"
    if done and (not stands or (stands == KEPT and not on)):
        return
    sent = {"sent": True} if stands == KEPT and noted.get("sent") else {}
    new = {}
    if done and on:
        marks = _file_marks(root, ticket, None if known is None else [])
        if known is not None:
            marks = {k: known.get(k) for k in marks}
        elif stands == KEPT:  # a file accepted before stays as it was, also when it changes just now
            old = noted.get("files") or {}
            marks = {k: old.get(k, v) for k, v in marks.items()}
        files = {"files": marks} if marks else {}
        new = {DONE: {"value": _result_sum(ticket, marks), **files, **sent}}
    if new.get(DONE, {}) == noted:
        return

    def change(mine: dict) -> None:
        mine[ticket["id"]] = {k: v for k, v in (mine.get(ticket["id"]) or {}).items() if k != DONE} | new

    try:
        _answers_change(root, change)
    except OSError as e:
        raise Refused(
            f"Not saved: orch cannot write {ANSWERS} in its own folder ({e.strerror or e}). "
            "Free some space or make the folder writable, then try again."
        ) from None


def synced(root: Path, old: dict | None, new: dict, remote: dict | None) -> None:
    """Sync writes `new` over `old`, this computer's last synced state (the sync add-on, before the file is
    written); `remote`: what came. A Done that is new was given on another computer, for the result that came
    with it: not for words of this computer that only the merge put beside it, and not for result files that
    are here, as those are not synced. An open question of ours that
    got a new number keeps its note; an answered one does not, or orch could act on its answer twice."""
    if _inside() or not (counts(root) or _value_note(root, new["id"], DONE)):
        return
    old = old or {}
    stands = ""
    if old.get("status") != "done" or accepted_here(root, old):
        stands = KEPT if old.get("status") == "done" else GIVEN
        ours = old if stands == KEPT else {}
        theirs = remote if remote and remote.get("status") == "done" else {}
        sums = [_result_sum(t, _file_marks(root, t)) for t in (new, ours, theirs) if t]
        if new.get("status") == "done" and sums[0] not in sums[1:]:
            stands = ""
    known = {}
    if stands == KEPT:
        known = _value_note(root, new["id"], DONE).get("files") or _file_marks(root, old)
    accepted(root, new, stands, known)
    tid, before = new["id"], {q.get("id") for q in _all_questions([old]) if isinstance(q, dict)}
    now = {q.get("id"): q for q in _all_questions([new]) if isinstance(q, dict)}
    moved = {}
    for q in _all_questions([old]):
        if not isinstance(q, dict) or q.get("answer") is not None or not (value := _question_sum(q)):
            continue
        if _value_note(root, tid, ASKED + str(q.get("id"))).get("value") != value:
            continue  # changed since orch asked it, or a helper's own
        if _question_sum(now.get(q["id"]) or {}) == value:
            continue
        for i, to in now.items():
            if i not in before and _question_sum(to) == _question_sum({**q, "id": i}):
                moved[ASKED + str(q["id"])] = (ASKED + str(i), {"value": _question_sum(to)})
                break
    if not moved or not counts(root):
        return

    def change(mine: dict) -> None:
        had = {k: v for k, v in (mine.get(tid) or {}).items() if k not in moved}
        mine[tid] = had | dict(moved.values())

    _answers_change(root, change)
