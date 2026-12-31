"""Spaces (ORCH-4202, ORCH-4222): one place per bigger topic of a workspace ("World Trip 2026", "Bachelor
thesis"). A space holds tickets and loose to-dos in stages (Now, Next, Later, Ideas), the files of its to-dos
and a few lines about it (goal, end date, notes). It is not a second ticket system:

- One file per space: `.orch/spaces/<space id>.json` (`orch.space/1`, contracts/space.schema.json), written
  under its own lock (`.orch/spaces/.lock-<id>`) through a new file and a rename, so a reader never sees half
  a file and two writers never lose each other's change.
- Which space a ticket is in lives on the ticket only: one optional field `space` (the space id). A sub-ticket
  is always in its parent's space: it is made there, it moves with its parent, and putting a ticket under a
  parent of another space is refused. The space file keeps only how its own page sorts the work: the stage of
  each ticket it names and the order of its rows.
- To-dos live in the space file; their files in `.orch/spaces/<id>/files/`.

Locks: the workspace's parent lock (tickets "parents") is held around every change of which space a ticket is
in; inside it a space lock and the ticket locks are taken one at a time, never one inside the other. A space
file is written before its tickets when they join it and after them when they leave, so a step that fails half
way leaves at most a stage entry the space no longer shows, never a ticket in a space that does not know it.
The names lock keeps two open spaces from getting the same name.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import shutil
from datetime import date
from pathlib import Path

from orch import statefile, tickets
from orch.errors import LockBusy, Refused

SCHEMA = "orch.space/1"
STAGES = ("now", "next", "later", "idea")
STAGE_WORDS = {"now": "Now", "next": "Next", "later": "Later", "idea": "Ideas"}
DEFAULT_STAGE = "next"
ID_RE = re.compile(r"^s_[a-z0-9]{6,16}$")
TODO_RE = re.compile(r"^d[1-9][0-9]{0,5}$")
TID_RE = re.compile(r"^t_[a-z0-9]{6,16}$")
MAX_NAME = 80
MAX_GOAL = 300
MAX_NOTES = 20_000
MAX_TODO = 300
MAX_TODOS = 1000
MAX_TODO_FILES = 20
MAX_TODO_NOTE = 2000
MAX_LOG = 300
MAX_LINE = 200  # tickets waiting for a free helper of one space (ORCH-4502)
MAX_ICON = 8  # one emoji (a flag or a family is several code points)
_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_BUSY = "Another change to this space is being saved. Try again in a moment."


def folder(root: Path) -> Path:
    return Path(root) / ".orch" / "spaces"


def path(root: Path, sid: str) -> Path:
    if not isinstance(sid, str) or not ID_RE.match(sid):
        raise Refused(f"{sid!r} is not a space id. See your spaces with: orch space list")
    return folder(root) / f"{sid}.json"


def files_dir(root: Path, sid: str, *, make: bool = False) -> Path:
    """The space's files folder. A link or a file anywhere on the way from .orch is refused; `make` creates
    the missing parts one at a time."""
    path(root, sid)  # a real space id
    cur = Path(root) / ".orch"
    for part in ("spaces", sid, "files"):
        cur = cur / part
        if cur.is_symlink():
            raise Refused("The files folder of this space is a link. orch will not use it.")
        if cur.exists() and not cur.is_dir():
            raise Refused("The files folder of this space is blocked by a file. Move that file away.")
        if make and not cur.exists():
            with contextlib.suppress(FileExistsError):  # a writer at the same moment made it first
                cur.mkdir()
            if cur.is_symlink() or not cur.is_dir():
                raise Refused("The files folder of this space could not be made. Try again in a moment.")
    return cur


FILE_RE = re.compile(r'^[^/\\\x00-\x1f<>:"|?*]{1,120}$')  # no path, no drive, no name Windows refuses


def file_ok(name) -> bool:
    """A to-do file name as stored: a plain name inside the files folder, never a path."""
    return (
        isinstance(name, str)
        and bool(FILE_RE.match(name))
        and name not in (".", "..")
        and not name.startswith(".")
    )


def _file(root: Path, sid: str, name) -> Path | None:
    """The stored file of a to-do, or None for a name that is not a plain file name or a link."""
    if not file_ok(name):
        return None
    d = files_dir(root, sid)
    p = d / name
    return None if p.parent != d or p.is_symlink() else p


def _drop_file(root: Path, sid: str, name) -> None:
    with contextlib.suppress(OSError, Refused):
        p = _file(root, sid, name)
        if p is not None:
            p.unlink()


@contextlib.contextmanager
def _names_lock(root: Path):
    with statefile.locked(folder(root) / ".lock-names", wait=10.0, busy=_BUSY, error=LockBusy):
        yield


def _name_taken(root: Path, name: str, but: str | None = None) -> bool:
    return any(
        s["name"].casefold() == name.casefold() and s["id"] != but
        for s in list_all(root, include_finished=False)
    )


@contextlib.contextmanager
def _locked(root: Path, sid: str):
    with statefile.locked(folder(root) / f".lock-{sid}", wait=10.0, busy=_BUSY, error=LockBusy):
        yield


# ---- checking ---------------------------------------------------------------------------------------------


def _text(value, what: str, limit: int, *, lines: bool = False) -> str:
    if not isinstance(value, str):
        raise Refused(f"The {what} must be text.")
    value = value.strip()
    if not value or len(value) > limit:
        raise Refused(f"The {what} needs 1 to {limit} characters.")
    if not lines and ("\n" in value or "\r" in value):
        raise Refused(f"The {what} is one line.")
    if "<" in value or ">" in value:
        raise Refused(f"The {what} cannot hold < or >.")
    return value


def clean_name(value) -> str:
    name = _text(value, "name", MAX_NAME)
    if name.lower() == "auto":  # ORCH-4500: `orch ticket new --space auto` means "the one it clearly fits"
        raise Refused("A space cannot be called auto. Pick another name.")
    return name


def clean_goal(value) -> str | None:
    return None if value is None or str(value).strip() == "" else _text(value, "goal", MAX_GOAL)


def clean_icon(value) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    v = str(value).strip()
    if len(v) > MAX_ICON or any(c.isspace() or c in "<>&\"'" for c in v):
        raise Refused("The icon is one emoji.")
    return v


def clean_ends(value) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        raise Refused("The end date is a day like 2027-03-01.") from None


def clean_stage(value) -> str:
    v = str(value or "").strip().lower()
    v = {"ideas": "idea"}.get(v, v)
    if v not in STAGES:
        raise Refused("A stage is one of: now, next, later, idea.")
    return v


def problems(doc) -> list[str]:
    """What is wrong with a space file, in plain words (empty: fine). The same rules as
    contracts/space.schema.json, kept here so orch needs no schema file at run time."""
    if not isinstance(doc, dict):
        return ["not a JSON object"]
    out = []
    if doc.get("schema") != SCHEMA:
        out.append(f"schema is not {SCHEMA}")
    if not isinstance(doc.get("id"), str) or not ID_RE.match(doc["id"]):
        out.append("id is not a space id")
    for k, limit in (("name", MAX_NAME), ("goal", MAX_GOAL), ("notes", MAX_NOTES)):
        v = doc.get(k)
        if k == "name" or v is not None:
            if not isinstance(v, str) or not (k == "notes" or v.strip()) or len(v) > limit:
                out.append(f"{k} is not text of at most {limit} characters")
    for k in ("created_at", "updated_at"):
        if not isinstance(doc.get(k), str):
            out.append(f"{k} is missing")
    if not isinstance(doc.get("revision"), int):
        out.append("revision is missing")
    todos = doc.get("todos")
    if not isinstance(todos, list) or len(todos) > MAX_TODOS:
        out.append("todos is not a list")
        todos = []
    ids = set()
    for d in todos:
        if not isinstance(d, dict) or not TODO_RE.match(str(d.get("id"))) or d["id"] in ids:
            out.append("a to-do has no id of its own")
            continue
        ids.add(d["id"])
        if not isinstance(d.get("text"), str) or not d["text"].strip() or len(d["text"]) > MAX_TODO:
            out.append(f"to-do {d['id']} has no text")
        if d.get("stage") not in STAGES:
            out.append(f"to-do {d['id']} has no stage")
        if not isinstance(d.get("done"), bool):
            out.append(f"to-do {d['id']} has no done")
        note = d.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > MAX_TODO_NOTE):
            out.append(f"to-do {d['id']} note is not text of at most {MAX_TODO_NOTE} characters")
        if "proposed" in d and d["proposed"] is not True:
            out.append(f"to-do {d['id']} proposed is not true")
        fl = d.get("files", [])
        if not isinstance(fl, list) or len(fl) > MAX_TODO_FILES or not all(file_ok(f) for f in fl):
            out.append(f"to-do {d['id']} files is not a list of plain file names")
    stage = doc.get("stage")
    if not isinstance(stage, dict) or any(v not in STAGES for v in stage.values()):
        out.append("stage is not a map of ticket ids to stages")
    if not isinstance(doc.get("order"), list):
        out.append("order is not a list")
    line = doc.get("line", [])
    if (
        not isinstance(line, list)
        or len(line) > MAX_LINE
        or not all(
            isinstance(x, dict)
            and set(x) <= {"ticket", "by", "model", "agent", "at"}
            and isinstance(x.get("ticket"), str)
            and TID_RE.match(x["ticket"])
            and isinstance(x.get("by"), str)
            and 0 < len(x["by"]) <= 200
            and (x.get("model") is None or (isinstance(x["model"], str) and len(x["model"]) <= 40))
            and (x.get("agent") is None or (isinstance(x["agent"], str) and 0 < len(x["agent"]) <= 60))
            and (x.get("at") is None or isinstance(x["at"], str))
            for x in line
        )
    ):
        out.append("line is not a list of tickets waiting for a free helper")
    if not isinstance(doc.get("log"), list):
        out.append("log is not a list")
    off = doc.get("folder_off", [])
    if not isinstance(off, list) or not all(isinstance(n, str) for n in off):
        out.append("folder_off is not a list of skill names")
    if not isinstance(doc.get("folder", ""), str):
        out.append("folder is not text")
    return out


# ---- reading ----------------------------------------------------------------------------------------------


def _read(root: Path, sid: str) -> dict:
    p = path(root, sid)
    if not p.exists():
        raise Refused(f"There is no space {sid}. See your spaces with: orch space list")
    notes: list[str] = []
    doc = statefile.read_json(p, None, notes=notes)
    if doc is None:  # not JSON, a link, too big, or kept busy by another program (Windows) past the wait
        why = notes[0].partition(" could not be read (")[2].partition(")")[0] if notes else ""
        raise Refused(
            f"The space file {p.name} could not be read ({why or 'not JSON'}): it is damaged or another "
            "program holds it. Try again; if it stays, fix it by hand or move it away."
        )
    if problems(doc):
        raise Refused(
            f"The space file {p.name} is damaged ({'; '.join(problems(doc))[:200]}). "
            "Fix it by hand or move it away."
        )
    return doc


def load(root: Path, sid: str) -> dict:
    return _read(root, sid)


def list_all(root: Path, *, include_finished: bool = True) -> list[dict]:
    """Every readable space, oldest first. A damaged file is left out (load names it)."""
    out = []
    d = folder(root)
    if not d.is_dir():
        return out
    for p in sorted(d.glob("s_*.json")):
        sid = p.stem
        if not ID_RE.match(sid):
            continue
        try:
            sp = _read(root, sid)
        except Refused:
            continue
        if include_finished or not sp.get("finished_at"):
            out.append(sp)
    out.sort(key=lambda s: (s.get("created_at") or "", s["id"]))
    return out


def resolve(root: Path, ref) -> dict:
    """A space by its id or its name (any case)."""
    ref = str(ref or "").strip()
    if not ref:
        raise Refused("Name the space: its name or id. See them with: orch space list")
    if ID_RE.match(ref):
        return _read(root, ref)
    want = ref.casefold()
    hits = [s for s in list_all(root) if s["name"].casefold() == want]
    if len(hits) > 1:  # a finished space may share its name with an open one: the open one is meant
        hits = [s for s in hits if not s.get("finished_at")] or hits
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        ids = ", ".join(s["id"] for s in hits)
        raise Refused(f"Several spaces are called {ref}: {ids}. Use the id.")
    raise Refused(f"There is no space called {ref}. See your spaces with: orch space list")


def words(sp: dict) -> str:
    return f"{sp['name']} ({sp['id']})"


# ---- writing ----------------------------------------------------------------------------------------------


def _log(sp: dict, by: str, text: str) -> None:
    sp.setdefault("log", []).append({"at": tickets.now(), "by": by, "text": text})
    del sp["log"][:-MAX_LOG]


def _write(root: Path, sp: dict) -> None:
    bad = problems(sp)
    if bad:  # never write a file this module would refuse to read
        raise Refused(f"The space was not saved: {bad[0]}.")
    statefile.write_json(path(root, sp["id"]), sp)


def _no_secret(root: Path, body: dict) -> None:
    tickets.no_secret(root, {k: v for k, v in body.items() if isinstance(v, str)}, "space")


def update(root: Path, sid: str, fn, by: str, text: str | None, *, if_revision: int | None = None) -> dict:
    """Change one space under its lock. fn(space) changes it in place; returning False means nothing
    changed (no write). `text` is the history line."""
    with _locked(root, sid):
        sp = _read(root, sid)
        if if_revision is not None and sp["revision"] != if_revision:
            raise Refused("The space changed meanwhile. Look at it again and retry.")
        if fn(sp) is False:
            return sp
        if text:
            _log(sp, by, text)
        sp["revision"] += 1
        sp["updated_at"] = tickets.now()
        _write(root, sp)
        return sp


def create(
    root: Path, name: str, by: str, *, goal=None, ends=None, icon=None, notes: str | None = None
) -> dict:
    fields = {
        "name": clean_name(name),
        "goal": clean_goal(goal),
        "ends": clean_ends(ends),
        "icon": clean_icon(icon),
        "notes": _notes(notes) if notes else None,
    }
    _no_secret(root, fields)
    folder(root).mkdir(parents=True, exist_ok=True)
    for _ in range(100):
        sid = "s_" + "".join(secrets.choice(_ALPHABET) for _ in range(6))
        if not path(root, sid).exists():
            break
    else:
        raise Refused("Could not find a free space id. Try again.")
    at = tickets.now()
    sp = {"schema": SCHEMA, "id": sid, "name": fields["name"]}
    sp.update({k: v for k, v in fields.items() if k != "name" and v is not None})
    sp.update(
        {
            "created_at": at,
            "updated_at": at,
            "created_by": by,
            "revision": 1,
            "todos": [],
            "stage": {},
            "order": [],
            "log": [],
        }
    )
    _log(sp, by, "Made the space")
    with _names_lock(root), _locked(root, sid):
        if _name_taken(root, fields["name"]):
            raise Refused(f"A space called {fields['name']} is open already. Pick another name.")
        if path(root, sid).exists():
            raise Refused("Could not find a free space id. Try again.")
        _write(root, sp)
    return sp


def _notes(text) -> str:
    if not isinstance(text, str) or len(text) > MAX_NOTES:
        raise Refused(f"Notes are text of at most {MAX_NOTES} characters.")
    return text.strip()


def edit(root: Path, ref, by: str, **changes) -> dict:
    """Name, goal, end date or icon. An empty value takes goal, end date or icon away."""
    sp = resolve(root, ref)
    want = {}
    if changes.get("name") is not None:
        want["name"] = clean_name(changes["name"])
    for k, clean in (("goal", clean_goal), ("ends", clean_ends), ("icon", clean_icon)):
        if changes.get(k) is not None:
            want[k] = clean(changes[k])
    if not want:
        raise Refused("Say what to change: --name, --goal, --ends or --icon.")
    _no_secret(root, want)

    def fn(s):
        changed = [k for k, v in want.items() if s.get(k) != v]
        for k in changed:
            if want[k] is None:
                s.pop(k, None)
            else:
                s[k] = want[k]
        return bool(changed)

    labels = {"name": "name", "goal": "goal", "ends": "end date", "icon": "icon"}
    line = "Changed the " + ", ".join(labels[k] for k in want)
    if "name" not in want:
        return update(root, sp["id"], fn, by, line)
    with _names_lock(root):
        if not sp.get("finished_at") and _name_taken(root, want["name"], but=sp["id"]):
            raise Refused(f"A space called {want['name']} is open already. Pick another name.")
        return update(root, sp["id"], fn, by, line)


def set_notes(root: Path, ref, text: str, by: str, *, add: bool = False) -> dict:
    sp = resolve(root, ref)
    text = _notes(text)
    _no_secret(root, {"notes": text})

    def fn(s):
        new = (s.get("notes", "").rstrip() + "\n\n" + text).strip() if add else text
        if len(new) > MAX_NOTES:
            raise Refused(f"Notes are text of at most {MAX_NOTES} characters.")
        if new == s.get("notes", ""):
            return False
        s["notes"] = new
        return True

    return update(root, sp["id"], fn, by, "Added to the notes" if add else "Wrote the notes")


def _open(sp: dict) -> None:
    if sp.get("finished_at"):
        raise Refused(f"{sp['name']} is finished. Open it again first: orch space reopen {sp['id']}")


def finish(root: Path, ref, by: str) -> dict:
    """Refused while a helper works on a ticket of the space. Open tickets keep their space and stay on
    the ticket list; a finished space can be opened again."""
    from orch import (
        runs,
        spacelead,  # spacelead and spaces_work import this module
        spaces_work,
    )

    sp = resolve(root, ref)
    if sp.get("finished_at"):
        raise Refused(f"{sp['name']} is finished already.")

    def sent_off(sid: str) -> list[dict]:
        """Tickets a helper works on, the lead's holds left out (they are let go below, ORCH-4226)."""
        return [
            t
            for t in tickets_of(root, sid)
            if runs.snapshot(root, t["id"]).held and runs.lead_of(runs.read(root, t["id"])) != sid
        ]

    busy = sent_off(sp["id"])
    if busy:
        k = busy[0].get("key") or busy[0]["id"]
        raise Refused(
            f"A helper works on {k} in this space. Let it finish or stop it first, then finish the space."
        )

    def fn(s):
        if s.get("finished_at"):
            return False
        late = sent_off(s["id"])
        if late:  # a helper started since the first look
            raise Refused(f"A helper works on {_key(late[0])} in this space. Let it finish first.")
        s["finished_at"] = tickets.now()
        s.pop("line", None)  # ORCH-4502: nothing waits for a free helper of a finished space

    with spaces_work.send_lock(root, sp["id"]):  # no send or hold between the look and the finish
        sp = update(root, sp["id"], fn, by, "Finished the space")
    # the lead lets go of its tickets once it is finished, and its session ends: a finished space has no lead.
    # Release first: the lead may run this command itself, and stopping it ends this process.
    spaces_work.release(root, sp["id"], [], by)
    spacelead.stop(root, sp["id"], by)
    return sp


def reopen(root: Path, ref, by: str) -> dict:
    sp = resolve(root, ref)
    if not sp.get("finished_at"):
        raise Refused(f"{sp['name']} is open already.")

    def fn(s):
        s.pop("finished_at", None)

    with _names_lock(root):
        if _name_taken(root, sp["name"], but=sp["id"]):
            raise Refused(f"Another open space is called {sp['name']}. Rename one first: orch space edit")
        return update(root, sp["id"], fn, by, "Opened the space again")


# ---- tickets in a space -----------------------------------------------------------------------------------


def tickets_of(root: Path, sid: str) -> list[dict]:
    """Every ticket whose space is `sid` (sub-tickets too), oldest first."""
    return [t for t in tickets.list_all(root) if t.get("space") == sid]


def _family(all_: list[dict], tid: str) -> list[str]:
    """The ticket and every ticket below it (loop-safe)."""
    out, todo, seen = [], [tid], set()
    while todo and len(out) < 5000:
        cur = todo.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        out.append(cur)
        todo += [t["id"] for t in tickets.children_of(all_, cur)]
    return out


def _ticket(root: Path, ref) -> dict:
    tid = tickets.resolve(root, str(ref).strip())
    t = tickets.load(root, tid)
    if tickets.is_hidden(t):
        raise Refused(f"{ref} is not a ticket that can be in a space.")
    return t


def _key(t: dict) -> str:
    return t.get("key") or t["id"]


def set_space_of(root: Path, tid: str, sid: str | None, by: str, line: str) -> None:
    """The one write of a ticket's `space` field (None takes it out), with one history line."""

    def op(t):
        if t.get("space") == sid:
            return tickets.NO_WRITE
        if sid is None:
            t.pop("space", None)
        else:
            t["space"] = sid
        tickets.add_history(t, by, line)

    tickets.apply_op(root, tid, op, by=by, closed_ok=lambda t: True)


def _set_space(root: Path, ids: list[str], sid: str | None, by: str, line: str) -> None:
    for tid in ids:
        set_space_of(root, tid, sid, by, line)


def family_ids(root: Path, tid: str) -> list[str]:
    return _family(tickets.list_all(root), tid)


def join_words(root: Path, sid: str) -> str:
    try:
        return load(root, sid)["name"]
    except Refused:
        return sid


def _parents_lock(root: Path):
    return tickets.locked(root, "parents", wait=15.0)


def add(
    root: Path, ref, ticket_refs: list[str], by: str, *, stage: str | None = None
) -> tuple[dict, list[dict]]:
    """Put tickets in a space, each with its sub-tickets. A sub-ticket follows its parent, so it is refused
    (add the parent); a ticket of another space is refused (move it)."""
    st = clean_stage(stage) if stage is not None else DEFAULT_STAGE
    if not ticket_refs:
        raise Refused("Name the tickets to add.")
    with _parents_lock(root):
        sp = resolve(root, ref)
        _open(sp)
        picked = []
        for r in ticket_refs:
            t = _ticket(root, r)
            if t.get("parent"):
                p = _lookup(root, t["parent"])
                pk = _key(p) if p else t["parent"]
                raise Refused(
                    f"{_key(t)} is a sub-ticket of {pk}; it is always in its parent's space. "
                    f"Add {pk} instead: its sub-tickets come along."
                )
            if t.get("space") and t["space"] != sp["id"]:
                raise Refused(
                    f"{_key(t)} is in another space already. Move it with: "
                    f"orch space move {t['space']} {_key(t)} --to {sp['id']}"
                )
            picked.append(t)

        def fn(s):
            _open(s)  # finished meanwhile
            for t in picked:
                if stage is not None or t["id"] not in s["stage"]:
                    s["stage"][t["id"]] = st  # added again without --stage: it stays where the person put it
                if t["id"] not in s["order"]:
                    s["order"].append(t["id"])

        names = ", ".join(_key(t) for t in picked)
        sp = update(root, sp["id"], fn, by, f"Added {names} to {STAGE_WORDS[st]}")
        all_ = tickets.list_all(root)
        for t in picked:
            _set_space(root, _family(all_, t["id"]), sp["id"], by, f"Added to the space {sp['name']}")
    return sp, picked


def _lookup(root: Path, tid: str) -> dict | None:
    try:
        return tickets.load(root, tid)
    except (Refused, OSError, ValueError):
        return None


def _member(root: Path, sp: dict, ref) -> dict:
    t = _ticket(root, ref)
    if t.get("space") != sp["id"]:
        raise Refused(f"{_key(t)} is not in {sp['name']}.")
    return t


def _forget(s: dict, ids) -> None:
    for tid in ids:
        s["stage"].pop(tid, None)
    s["order"] = [x for x in s["order"] if x not in set(ids)]


def remove(root: Path, ref, item: str, by: str) -> tuple[dict, dict]:
    """Take a ticket (with its sub-tickets) out of the space, or delete a to-do and its files.
    Returns (space, {"kind": "ticket"|"todo", ...})."""
    item = str(item or "").strip()
    if TODO_RE.match(item):
        sp = resolve(root, ref)
        gone: dict = {}

        def fn(s):
            d = _todo(s, item)
            s["todos"].remove(d)
            _forget(s, [item])
            gone.update(d)

        sp = update(root, sp["id"], fn, by, f"Deleted the to-do {item}")
        for name in gone.get("files") or []:
            _drop_file(root, sp["id"], name)
        return sp, {"kind": "todo", "todo": gone}
    with _parents_lock(root):
        sp = resolve(root, ref)
        t = _member(root, sp, item)
        if t.get("parent") and (_lookup(root, t["parent"]) or {}).get("space") == sp["id"]:
            raise Refused(
                f"{_key(t)} is a sub-ticket; it stays in its parent's space. Take the parent out, or take "
                f'{_key(t)} out of its parent first: orch ticket edit {_key(t)} --parent ""'
            )
        ids = _family(tickets.list_all(root), t["id"])
        _set_space(root, ids, None, by, f"Taken out of the space {sp['name']}")
        sp = update(root, sp["id"], lambda s: _forget(s, ids), by, f"Took {_key(t)} out")
    return sp, {"kind": "ticket", "ticket": {"id": t["id"], "key": t.get("key")}}


def move(
    root: Path,
    ref,
    item: str,
    by: str,
    *,
    stage: str | None = None,
    to=None,
    before: str | None = None,
) -> dict:
    """Change where an item stands: its stage (--stage), its place in the order (--before another item), or
    its space (--to: a ticket with its sub-tickets, or a to-do with its files)."""
    if stage is None and to is None and before is None:
        raise Refused("Say where to: --stage <now|next|later|idea>, --before <item> or --to <space>.")
    st = clean_stage(stage) if stage is not None else None
    item = str(item or "").strip()
    if to is not None:
        if before is not None:
            raise Refused(
                "--before and --to go one at a time: move it to the space first, then put it in place."
            )
        return _move_to(root, ref, item, to, st, by)
    sp = resolve(root, ref)
    if TODO_RE.match(item):
        tid = item
    else:
        t = _member(root, sp, item)
        if t.get("parent") and (_lookup(root, t["parent"]) or {}).get("space") == sp["id"]:
            raise Refused(f"{_key(t)} is a sub-ticket; it stands with its parent. Move the parent instead.")
        tid = t["id"]
    if before is not None:
        b = str(before).strip()
        bid = b if TODO_RE.match(b) else _member(root, sp, b)["id"]
        if bid == tid:
            raise Refused("An item cannot go before itself.")

    def fn(s):
        changed = False
        if TODO_RE.match(tid):
            d = _todo(s, tid)
            if st and d["stage"] != st:
                d["stage"], changed = st, True
        elif st and s["stage"].get(tid) != st:
            s["stage"][tid], changed = st, True
        if before is not None:
            if TODO_RE.match(bid):
                _todo(s, bid)  # a to-do that is not there is refused, never kept in the order
            order = [x for x in s["order"] if x != tid]
            if bid not in order:
                order.append(bid)
            order.insert(order.index(bid), tid)
            if order != s["order"]:
                s["order"], changed = order, True
        return changed

    what = []
    if st:
        what.append(f"to {STAGE_WORDS[st]}")
    if before is not None:
        what.append(f"before {before}")
    return update(root, sp["id"], fn, by, f"Moved {item} " + " and ".join(what))


def _move_to(root: Path, ref, item: str, to, st: str | None, by: str) -> dict:
    with _parents_lock(root):
        sp = resolve(root, ref)
        dest = resolve(root, to)
        if dest["id"] == sp["id"]:
            raise Refused(f"{item} is in {sp['name']} already.")
        _open(dest)
        if TODO_RE.match(item):
            moved: dict = {}

            def take(s):
                d = _todo(s, item)
                s["todos"].remove(d)
                _forget(s, [item])
                moved.update(d)

            # files first copied, then the to-do leaves its space: a failure leaves a copy, never a loss
            src_sp = load(root, sp["id"])
            d = dict(_todo(src_sp, item))
            names = []
            for name in d.get("files") or []:
                src = _file(root, sp["id"], name)
                if src is not None and src.is_file():
                    names.append(_copy_in(root, dest["id"], src))

            def put(s):
                _open(s)
                if len(s["todos"]) >= MAX_TODOS:
                    raise Refused(f"{s['name']} holds {MAX_TODOS} to-dos already. Delete done ones first.")
                nd = dict(d, id=_next_todo_id(s), files=names)
                if st:
                    nd["stage"] = st
                s["todos"].append(nd)
                s["order"].append(nd["id"])

            try:
                dest = update(root, dest["id"], put, by, f"Took a to-do from {sp['name']}")
            except Exception:
                for name in names:  # not saved there: its copied files go too
                    _drop_file(root, dest["id"], name)
                raise
            update(root, sp["id"], take, by, f"Moved the to-do {item} to {dest['name']}")
            for name in moved.get("files") or []:
                _drop_file(root, sp["id"], name)
            return dest
        t = _member(root, sp, item)
        if t.get("parent") and (_lookup(root, t["parent"]) or {}).get("space") == sp["id"]:
            raise Refused(f"{_key(t)} is a sub-ticket; it moves with its parent. Move the parent instead.")
        ids = _family(tickets.list_all(root), t["id"])
        old_stage = sp["stage"].get(t["id"], DEFAULT_STAGE)

        def put_t(s):
            _open(s)
            s["stage"][t["id"]] = st or old_stage
            if t["id"] not in s["order"]:
                s["order"].append(t["id"])

        dest = update(root, dest["id"], put_t, by, f"{_key(t)} came from {sp['name']}")
        _set_space(root, ids, dest["id"], by, f"Moved to the space {dest['name']}")
        update(root, sp["id"], lambda s: _forget(s, ids), by, f"Moved {_key(t)} to {dest['name']}")
        return dest


def ticket_space_on_new(root: Path, space_ref, parent: dict | None) -> str | None:
    """The space a new ticket goes in: its parent's (always), or the one asked for. Refused: a space that
    is finished, or one that differs from the parent's."""
    asked = None
    if space_ref is not None and str(space_ref).strip():
        sp = resolve(root, space_ref)
        _open(sp)
        asked = sp["id"]
    inherited = (parent or {}).get("space")
    if asked and parent is not None and asked != inherited:
        raise Refused(
            "A sub-ticket is always in its parent's space. Leave out --space, or pick a parent in that space."
        )
    return asked or inherited


def check_new_parent(me: dict, parent: dict | None) -> str | None:
    """`orch ticket edit --parent`: the space the ticket and its sub-tickets get (None: unchanged).
    A ticket of a space can only go under a parent of the same space; a ticket of no space under a parent
    of a space joins that space."""
    if parent is None:
        return None
    mine, theirs = me.get("space"), parent.get("space")
    if mine and mine != theirs:
        raise Refused(
            "That parent is in another space (or in none). A sub-ticket is always in its parent's space: "
            "move this ticket to the parent's space first (orch space move), or pick another parent."
        )
    return theirs if theirs and not mine else None


# ---- to-dos -----------------------------------------------------------------------------------------------


def _todo(s: dict, item: str) -> dict:
    for d in s["todos"]:
        if d["id"] == item:
            return d
    raise Refused(f"There is no to-do {item} in {s['name']}. See them with: orch space show {s['id']}")


def _next_todo_id(s: dict) -> str:
    n = max((int(d["id"][1:]) for d in s["todos"]), default=0)
    n = max(n, int(s.get("todo_last") or 0))
    s["todo_last"] = n + 1
    return f"d{n + 1}"


def _copy_in(root: Path, sid: str, src: Path) -> str:
    """Copy one file into the space's files folder; the name it got (a number added when taken)."""
    name = tickets.attach_name(src.name, originals=True)
    d = files_dir(root, sid, make=True)
    stem, _, ext = name.rpartition(".")  # attach_name always keeps an extension
    for n in range(1, 1000):
        target = d / (name if n == 1 else f"{stem}-{n}.{ext}")
        try:  # O_EXCL: a name that is taken, also by a writer at the same moment, is never written over
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
                shutil.copyfileobj(inp, out)
        except BaseException:
            with contextlib.suppress(OSError):
                target.unlink()
            raise
        return target.name
    raise Refused("Too many files of that name in this space.")


def _check_file(root: Path, given: str) -> Path:
    p = Path(given)
    if not p.is_absolute():
        p = Path.cwd() / p
    if p.is_symlink() or not p.is_file():
        raise Refused(f"{given} is not a file here.")
    real = p.resolve()
    with contextlib.suppress(ValueError):
        real.relative_to((Path(root) / ".orch").resolve())
        raise Refused(
            f"{given} is inside .orch; orch keeps its own files there. Copy it somewhere else first."
        )
    if real.stat().st_size > tickets.ATTACH_MAX:
        raise Refused(f"{given} is larger than {tickets.ATTACH_MAX // (1024 * 1024)} MB.")
    if real.stat().st_size == 0:
        raise Refused(f"{given} is empty.")
    tickets.attach_name(real.name, originals=True)  # refuses a kind of file that cannot be kept
    return real


def todo(
    root: Path,
    ref,
    by: str,
    *,
    text: str | None = None,
    stage: str | None = None,
    files: list[str] | None = None,
    item: str | None = None,
    note: str | None = None,
    drop: list[str] | None = None,
    proposed: bool = False,
) -> tuple[dict, dict]:
    """Add a to-do (text, stage, files, note), or with `item` change one: new text, stage, note, more files,
    or files taken off (`drop`, their plain names; the file goes from the space's folder too).
    proposed (ORCH-4225): a new to-do the lead suggests for the first plan; the person keeps or drops it
    (keep / drop)."""
    sp = resolve(root, ref)
    _open(sp)
    clean = _text(text, "to-do", MAX_TODO) if text is not None else None
    if clean:
        _no_secret(root, {"to-do": clean})
    note_c = (
        _text(note, "note", MAX_TODO_NOTE, lines=True)
        if isinstance(note, str) and note.strip()
        else ("" if note is not None else None)
    )
    if note_c:
        _no_secret(root, {"note": note_c})
    drop = [str(x) for x in drop or []]
    if drop and item is None:
        raise Refused("Name the to-do whose file goes: --item d1")
    st = clean_stage(stage) if stage is not None else None
    srcs = [_check_file(root, f) for f in files or []]
    if item is None and clean is None:
        raise Refused('Write the to-do: orch space todo <space> "<text>"')
    if proposed and item is not None:
        raise Refused("Only a new to-do is proposed. Change this one without --propose.")
    if item is not None and not TODO_RE.match(str(item)):
        raise Refused(f"{item} is not a to-do (they are called d1, d2, ...).")
    if item is not None:
        _todo(sp, item)  # it exists before any file is copied
    if len(srcs) > MAX_TODO_FILES:
        raise Refused(f"A to-do holds at most {MAX_TODO_FILES} files.")
    names = [_copy_in(root, sp["id"], f) for f in srcs]
    out: dict = {}

    def fn(s):
        if item is None:
            if len(s["todos"]) >= MAX_TODOS:
                raise Refused(f"A space holds at most {MAX_TODOS} to-dos. Delete done ones first.")
            d = {
                "id": _next_todo_id(s),
                "text": clean,
                "stage": st or DEFAULT_STAGE,
                "done": False,
                "created_at": tickets.now(),
                "files": names,
            }
            if note_c:
                d["note"] = note_c
            if proposed:
                d["proposed"] = True
            s["todos"].append(d)
            s["order"].append(d["id"])
        else:
            d = _todo(s, item)
            # counted without the files this change takes off: a full to-do can swap one file for another
            if len([x for x in d.get("files") or [] if x not in drop]) + len(names) > MAX_TODO_FILES:
                raise Refused(f"A to-do holds at most {MAX_TODO_FILES} files.")
            if clean:
                d["text"] = clean
            if st:
                d["stage"] = st
            if note_c is not None:
                if note_c:
                    d["note"] = note_c
                else:
                    d.pop("note", None)
            have = list(d.get("files") or [])
            missing = [x for x in drop if x not in have]
            if missing:
                raise Refused(f"The to-do {item} has no file called {missing[0]}.")
            d["files"] = [x for x in have if x not in drop] + names
        out.update(d)

    try:
        sp = update(
            root,
            sp["id"],
            fn,
            by,
            f"{'Proposed' if proposed else 'Added'} a to-do to {STAGE_WORDS[st or DEFAULT_STAGE]}"
            if item is None
            else f"Changed the to-do {item}",
        )
    except Exception:
        for name in names:  # the to-do was not saved: its copied files go too
            _drop_file(root, sp["id"], name)
        raise
    for name in drop:  # saved without them: the files themselves go now
        _drop_file(root, sp["id"], name)
    return sp, out


def done(root: Path, ref, item: str, by: str, *, undo: bool = False) -> tuple[dict, dict]:
    """Tick a to-do done (or not done again). A ticket is finished on its own ticket, never here."""
    sp = resolve(root, ref)
    item = str(item or "").strip()
    if not TODO_RE.match(item):
        raise Refused(
            f"{item} is not a to-do. A ticket is finished on the ticket itself: "
            f"orch ticket status {item} done"
        )
    out: dict = {}

    def fn(s):
        d = _todo(s, item)
        out.update(d)
        if d["done"] == (not undo):
            return False
        d["done"] = not undo
        if undo:
            d.pop("done_at", None)
        else:
            d["done_at"] = tickets.now()
        out.update(d)
        return True

    sp = update(root, sp["id"], fn, by, f"{'Opened' if undo else 'Ticked off'} the to-do {item}")
    return sp, out


def proposed_ids(sp: dict) -> list[str]:
    """The to-dos of the first plan the person has not kept or dropped yet (ORCH-4225)."""
    return [d["id"] for d in sp["todos"] if d.get("proposed") is True]


def _pick_proposed(s: dict, items: list[str] | None) -> list[str]:
    want = proposed_ids(s)
    if not items:
        if not want:
            raise Refused(f"{s['name']} has no proposed to-dos.")
        return want
    for i in items:
        if i not in want:
            _todo(s, i)  # names a to-do that is not there
            raise Refused(f"The to-do {i} is not proposed; it is in the plan already.")
    return list(dict.fromkeys(items))


def keep(root: Path, ref, items: list[str] | None, by: str) -> tuple[dict, list[str]]:
    """Keep proposed to-dos (all of them when none are named): they become normal to-dos of the plan."""
    sp = resolve(root, ref)
    _open(sp)
    ids = _pick_proposed(sp, items)

    def fn(s):
        ids[:] = _pick_proposed(s, ids)  # again under the lock
        for d in s["todos"]:
            if d["id"] in ids:
                d.pop("proposed", None)

    sp = update(root, sp["id"], fn, by, f"Kept the proposed {', '.join(ids)}")
    return sp, ids


def drop(root: Path, ref, items: list[str] | None, by: str) -> tuple[dict, list[str]]:
    """Drop proposed to-dos (all of them when none are named): they are deleted with their files."""
    sp = resolve(root, ref)
    _open(sp)
    ids = _pick_proposed(sp, items)
    files: list[str] = []

    def fn(s):
        ids[:] = _pick_proposed(s, ids)  # again under the lock
        files[:] = [f for d in s["todos"] if d["id"] in ids for f in d.get("files") or []]
        s["todos"] = [d for d in s["todos"] if d["id"] not in ids]
        _forget(s, ids)

    sp = update(root, sp["id"], fn, by, f"Dropped the proposed {', '.join(ids)}")
    for name in files:
        _drop_file(root, sp["id"], name)
    return sp, ids


# ---- one view for show and the pages ----------------------------------------------------------------------


def ticket_waits(t: dict) -> list[dict]:
    """The tickets of this workspace it waits for now; a ticket can wait on other things too (ORCH-4656)."""
    return [w for w in tickets.active_waits(t) if w.get("kind") == "ticket" and not w.get("workspace")]


def _run_now_fields(root: Path, t: dict, line: list[str]) -> dict:
    """ORCH-4502: a ticket that waits to be started by Run now: on the space's line (waits for a free helper,
    its place from 1) or waiting for another ticket to be finished (that one's key and title)."""
    out: dict = {}
    if t["id"] in line:
        out["in_line"] = line.index(t["id"]) + 1
    if waits := ticket_waits(t):
        from orch import startwhen

        w = waits[0]
        other = startwhen._load(root, str(w.get("ref") or ""))
        out["after"] = {
            "id": (other or {}).get("id"),
            "key": (other or {}).get("key") or w.get("ref"),
            "title": (other or {}).get("title") or "",
            "status": (other or {}).get("status"),
        }
    return out


def view(root: Path, sp: dict) -> dict:
    """The space with its rows: tickets (top ones, with their sub-tickets), to-dos, by stage and order."""
    members = tickets_of(root, sp["id"])
    ids = {t["id"] for t in members}
    top = [t for t in members if t.get("parent") not in ids]
    rank = {x: i for i, x in enumerate(sp["order"])}
    line = [x["ticket"] for x in sp.get("line") or []]

    def row_t(t):
        done_n, total = tickets.checks_done(t)
        return {
            "kind": "ticket",
            "id": t["id"],
            "key": t.get("key"),
            "title": t.get("title"),
            "status": t.get("status"),
            "stage": sp["stage"].get(t["id"], DEFAULT_STAGE),
            "steps": {"done": done_n, "total": total},
            "questions_open": sum(1 for q in t.get("questions") or [] if q.get("answer") is None),
            **_run_now_fields(root, t, line),
            "sub": [row_t(k) for k in members if k.get("parent") == t["id"]],
        }

    rows = [row_t(t) for t in top] + [
        {
            "kind": "todo",
            **{k: d[k] for k in ("id", "text", "stage", "done")},
            "files": d.get("files") or [],
            "note": d.get("note") or "",
            **({"done_at": d["done_at"]} if d.get("done_at") else {}),
            "proposed": d.get("proposed") is True,
        }
        for d in sp["todos"]
    ]
    rows.sort(key=lambda r: (rank.get(r["id"], len(rank)), r["id"]))
    closed = sum(1 for t in members if t.get("status") in tickets.CLOSED)
    from orch import spacelead  # the lead lives on a hidden ticket of its own (ORCH-4225)

    return {
        **{k: v for k, v in sp.items() if k != "log"},
        "lead": spacelead.state(root, sp),
        "rows": rows,
        "counts": {
            "tickets": len(members),
            "tickets_open": len(members) - closed,
            "todos": len(sp["todos"]),
            "todos_open": sum(1 for d in sp["todos"] if not d["done"]),
            "proposed": len(proposed_ids(sp)),
        },
    }
