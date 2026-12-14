"""Where the sheets of a workspace live and what happened to them.

- The files: every `.xlsx` in `<workspace>/sheets/` plus any other workspace file a helper registered.
- `.orch/addons/sheets/sheets.json`: per sheet id its path, title, ticket (id and key), revision and whether it is
  shared by link (written by the share command, ORCH-3173).
- `.orch/addons/sheets/changes.jsonl`: one line per change {at, sheet, by, ticket, what, ref, old, new, rev}. A write
  of several cells is one line {what: "cells", ref: "<A1:J100>", count, text, cells?} (ORCH-3849, ORCH-3872; `cells`
  holds each cell's old and new text up to BULK_LOG cells). The file is read
  from its end (TAIL_BYTES) and cut back to its newest lines once it passes LOG_BYTES.

The page (ORCH-3172) uses list_sheets, overview, read_sheet, set_cell and changes. The orch sheets commands
(ORCH-3170) write through the same functions so the page and the helpers see one history."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from . import book, runfiles, safety

FOLDER = "sheets"
STATE = Path(".orch") / "addons" / "sheets"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_lock = threading.Lock()  # one writer in this process; the commands take the same lock (ORCH-3170)
KEEP_CHANGES = 5000  # lines the page and the commands read back
BULK_LOG = (
    50  # a several-cell line keeps each cell's old and new text up to this many cells (ORCH-3849, 3872)
)
LOG_TEXT = 500  # a typed text is kept this short in the log (the sheet holds the whole text)
TAIL_BYTES = 2 * 1024 * 1024  # a read takes at most this much from the end of the log
LOG_BYTES = 4 * 1024 * 1024  # past this size the log is cut back to its newest lines
_held = threading.local()  # this thread is inside writing(): only then is the log cut (no append is lost)


@contextlib.contextmanager
def writing(root: Path):
    """The one way in for every write: this process's lock, then the lock across processes."""
    with _lock, safety.write_lock(_state(Path(root))):
        _held.on = True
        try:
            yield
        finally:
            _held.on = False


class Conflict(Exception):
    """The sheet changed since the page loaded it."""


class Shared(ValueError):
    """The sheet is shared by link (ORCH-3173): the shared copy counts, a write here is refused in plain words (a
    ValueError, so the page answers it as a refusal with these words)."""


def _state(root: Path) -> Path:
    """.orch/addons/sheets/ (0700 when made here). Refused when any of its folders is a link."""
    orch = root / ".orch"
    d = root / STATE
    for p in (orch, orch / "addons", d):
        if runfiles.is_link(p):
            raise RuntimeError(f"{p} is a symbolic link; orch does not use it. Remove it and try again.")
        if p is not orch:
            runfiles.mkdir_private(p, root)
        elif not p.exists():
            p.mkdir(mode=0o700)
        if runfiles.is_link(p) or not p.is_dir():
            raise RuntimeError(f"{p} is not a folder.")
    return d


def _mark(name: str) -> str:
    """Six letters that tell two names apart (the same for a name typed here and one a Mac stored decomposed)."""
    return hashlib.sha256(unicodedata.normalize("NFC", name).encode("utf-8")).hexdigest()[:6]


def slug(name: str) -> str:
    """The id of a sheet name: Latin letters without their accents ('Müller' -> 'muller', R1.6). A name with no
    such letter ('Бюджет', '预算') gets 'sheet-' and a mark of the name, so two of them never share one id."""
    plain = unicodedata.normalize("NFKD", name.replace("ß", "ss").replace("ẞ", "SS"))
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:64].strip("-")
    if s:
        return s
    return f"sheet-{_mark(name)}" if name.strip() else "sheet"


def _title_from(stem: str) -> str:
    words = re.sub(r"[-_]+", " ", stem).strip()
    return words[:1].upper() + words[1:] if words else stem


MAX_LIST_BYTES = 4 * 1024 * 1024  # sheets.json and shares.json are read up to this size


class Unreadable(ValueError):
    """A list file of the add-on (sheets.json, shares.json) is there but cannot be read: writing over it would drop
    every other entry, so writes are refused in plain words (a ValueError: the page answers it as a refusal)."""


def read_list(path: Path, strict: bool = False) -> dict:
    """One of the add-on's JSON list files as a dict; {} when it is not there. A file that is there but broken,
    not a list of entries or larger than MAX_LIST_BYTES is {} for reading and refused (Unreadable) when
    `strict`: a writer must not write a new file with only its own entry (ORCH-3854)."""
    try:
        fd = os.open(path, os.O_RDONLY | runfiles.NOFOLLOW)
    except FileNotFoundError:
        return {}
    except OSError:
        data = None
    else:
        try:
            with os.fdopen(fd, "rb") as f:
                raw = f.read(MAX_LIST_BYTES + 1)
            data = json.loads(raw or b"{}") if len(raw) <= MAX_LIST_BYTES else None
        except (OSError, ValueError):
            data = None
    if isinstance(data, dict):
        return data
    if strict:
        raise Unreadable(
            f"orch cannot read {path.name} in {path.parent.as_posix()} (it is broken or too large), so nothing "
            "was changed: writing now would lose what it lists. Restore it from a backup or remove it, then try "
            "again."
        )
    return {}


def _registry(root: Path, strict: bool = False) -> dict:
    """sheets.json. Every writer passes strict=True (see read_list)."""
    return read_list(Path(root) / STATE / "sheets.json", strict)


def _write_registry(root: Path, data: dict) -> None:
    runfiles.write_json(_state(root) / "sheets.json", data)


def _inside(root: Path, rel: str) -> Path | None:
    """The file of a registered path, only when it stays in the workspace and is a plain .xlsx file."""
    if not isinstance(rel, str) or not rel.lower().endswith(".xlsx"):
        return None
    p = (root / rel).resolve()
    try:
        p.relative_to(root.resolve())
    except ValueError:
        return None
    return p if p.is_file() and not p.is_symlink() else None


def list_sheets(root: Path) -> list[dict]:
    """Every sheet: {id, title, path, ticket, ticket_key, rev, shared, changed (epoch), by}, newest change first."""
    root = Path(root)
    reg = _registry(root)
    found: dict[str, dict] = {}
    folder = root / FOLDER
    known = {
        sid: meta["path"]
        for sid, meta in reg.items()
        if ID_RE.match(sid) and isinstance(meta, dict) and _inside(root, meta.get("path", ""))
    }
    if folder.is_dir() and not folder.is_symlink():
        for f in sorted(folder.glob("*.xlsx")):
            if f.name.startswith((".", "~$")) or f.is_symlink():
                continue
            rel = f"{FOLDER}/{f.name}"
            if rel in known.values():
                continue  # it has its id already
            sid = slug(f.stem)
            if sid in found or sid in known:  # ORCH-3847: another file has that id: this one gets its own
                sid = f"{sid[:57].rstrip('-')}-{_mark(f.name)}"
            found.setdefault(sid, {"path": rel})
    for sid, meta in reg.items():
        if ID_RE.match(sid) and isinstance(meta, dict) and _inside(root, meta.get("path", "")):
            found[sid] = {**found.get(sid, {}), **meta}
    last = _last_changes(root)
    out = []
    for sid, meta in found.items():
        p = _inside(root, meta.get("path", ""))
        if p is None:
            continue
        ch = last.get(sid)
        mtime = int(p.stat().st_mtime)
        out.append(
            {
                "id": sid,
                "title": meta.get("title") or _title_from(Path(meta["path"]).stem),
                "path": meta["path"],
                "ticket": meta.get("ticket"),
                "ticket_key": meta.get("ticket_key"),
                "ticket_title": meta.get("ticket_title"),
                "rev": int(meta.get("rev") or 0),
                "shared": bool(meta.get("shared")),
                "changed": max(mtime, int(ch["at"])) if ch else mtime,
                "by": who(ch["by"]) if ch and ch["at"] >= mtime - 2 else None,
            }
        )
    out.sort(key=lambda s: s["changed"], reverse=True)
    return out


# Spreadsheet files orch does not open (ORCH-3872): they sit in the sheets folder but are not on the page, so the
# page says so instead of leaving them out without a word.
OTHER_SHEETS = (".xls", ".xlsm", ".xlsb", ".xltx", ".xltm", ".ods", ".numbers", ".csv", ".tsv")
MAX_SKIPPED = 50


def skipped(root: Path) -> list[dict]:
    """The files a person would expect on the Sheets page that are not there, each {path, why} in plain words:
    another spreadsheet format in the sheets folder, an .xlsx there that is a link, and a registered sheet whose
    file is gone. Excel's own lock files (~$...) and hidden files are no one's sheets and are left out."""
    root = Path(root)
    out: list[dict] = []
    folder = root / FOLDER
    if folder.is_dir() and not folder.is_symlink():
        for f in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
            if f.name.startswith((".", "~$")):
                continue
            suffix = f.suffix.lower()
            rel = f"{FOLDER}/{f.name}"
            if suffix == ".xlsx" and f.is_symlink():
                out.append(
                    {
                        "path": rel,
                        "why": "a link to a file elsewhere: put the file itself in the sheets folder",
                    }
                )
            elif suffix in OTHER_SHEETS and (f.is_file() or f.is_symlink()):
                out.append({"path": rel, "why": "only .xlsx files open here: save as .xlsx in Excel"})
    for sid, meta in _registry(root).items():
        if not (ID_RE.match(sid) and isinstance(meta, dict)) or not isinstance(meta.get("path"), str):
            continue
        if _inside(root, meta["path"]) is None:
            out.append({"path": meta["path"], "why": "the file is gone"})
    return out[:MAX_SKIPPED]


def get(root: Path, sid: str) -> dict | None:
    if not isinstance(sid, str) or not ID_RE.match(sid):
        return None
    return next((s for s in list_sheets(root) if s["id"] == sid), None)


def who(by: str | None) -> dict:
    """How a change's author reads on the page: a helper, you, or the typed name of someone on the shared link."""
    by = by or ""
    if by.startswith("agent:") or by == "helper":
        return {"kind": "helper", "name": "Helper"}
    if by.startswith("link:"):
        return {"kind": "link", "name": by[5:].strip()[:40] or "Someone"}
    return {"kind": "you", "name": "You"}


def _changes_file(root: Path) -> Path:
    return root / STATE / "changes.jsonl"


def _tail(path: Path, limit: int) -> list[str]:
    """The last lines of the log within its last `limit` bytes (a cut first line is dropped); [] when missing."""
    try:
        fd = os.open(path, os.O_RDONLY | runfiles.NOFOLLOW | getattr(os, "O_BINARY", 0))
    except OSError:
        return []
    with os.fdopen(fd, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        start = max(0, size - limit - 1)  # one byte more: a cut that falls on a line start keeps that line
        f.seek(start)
        data = f.read(size - start)
    if start:
        data = data[data.find(b"\n") + 1 :] if b"\n" in data else b""
    # only \n ends a line: a typed text may hold other line breaks (U+2028) unescaped
    return [x for x in data.decode("utf-8", "replace").split("\n") if x.strip()]


def _all_changes(root: Path) -> list[dict]:
    out = []
    for line in _tail(_changes_file(root), TAIL_BYTES)[-KEEP_CHANGES:]:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and isinstance(d.get("sheet"), str) and isinstance(d.get("at"), (int, float)):
            out.append(d)
    return out


def _last_changes(root: Path) -> dict[str, dict]:
    last: dict[str, dict] = {}
    for c in _all_changes(root):
        last[c["sheet"]] = c
    return last


def changes(root: Path, sid: str | None = None, limit: int = 20) -> list[dict]:
    """Newest first, each with `who` added."""
    items = [c for c in _all_changes(root) if sid is None or c["sheet"] == sid]
    items = items[-limit:][::-1]
    return [{**c, "who": who(c.get("by"))} for c in items]


def record(root: Path, entry: dict) -> None:
    record_many(root, [entry])


def record_many(root: Path, entries: list[dict]) -> None:
    """Append the entries in one write (a long typed text kept short). Past LOG_BYTES the log is cut back, only by a
    caller inside writing() (every cell write is), so no append of another writer is lost to the cut."""
    if not entries:
        return
    now = int(time.time())
    lines = []
    for e in entries:
        e = {"at": now, **e}
        for k in ("old", "new"):
            if isinstance(e.get(k), str) and len(e[k]) > LOG_TEXT:
                e[k] = e[k][:LOG_TEXT] + "…"
        lines.append(json.dumps(e, ensure_ascii=False) + "\n")
    path = _state(root) / "changes.jsonl"
    with runfiles.open_append(path) as f:
        os.write(
            f.fileno(), "".join(lines).encode("utf-8")
        )  # one write: a writer without the lock cannot split it
        size = os.fstat(f.fileno()).st_size
    if size > LOG_BYTES and getattr(_held, "on", False):
        _cut(path)


def _cut(path: Path) -> None:
    """Keep only the newest KEEP_CHANGES lines that fit in half of LOG_BYTES, written through a new sibling file."""
    keep = _tail(path, LOG_BYTES // 2)[-KEEP_CHANGES:]
    try:
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".jsonl")
    except OSError:
        return  # the next write tries again
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("".join(line + "\n" for line in keep))
        os.replace(tmp, path)
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def cell_entries(base: dict, items: list[dict]) -> list[dict]:
    """The change-list lines for one write of cells ({ref, old, new} each, in the order written): one cell is one
    line with its old and new text; several cells are ONE line (ORCH-3872) naming them, or the range around them
    and how many; up to BULK_LOG of them keep each cell's old and new text in `cells` (ORCH-3849: a bigger write
    keeps only the range, so the log and the lock stay short)."""
    if not items:
        return []
    if len(items) == 1:
        c = items[0]
        return [
            {
                **base,
                "what": "cell",
                "ref": c["ref"],
                "old": _short(c.get("old")),
                "new": _short(c.get("new")),
            }
        ]
    refs = [c["ref"] for c in items]
    cells = [book.parse_ref(r) for r in refs]
    rows = [r for r, _ in cells]
    cols = [c for _, c in cells]
    first = f"{book.col_name(min(cols))}{min(rows)}"
    last = f"{book.col_name(max(cols))}{max(rows)}"
    ref = first if first == last else f"{first}:{last}"
    n = len(refs)
    text = f"changed {', '.join(refs[:-1])} and {refs[-1]}" if n <= 4 else f"changed {n:,} cells in {ref}"
    entry = {**base, "what": "cells", "ref": ref, "count": n, "text": text}
    if n <= BULK_LOG:
        entry["cells"] = [
            {"ref": c["ref"], **{k: _short(c.get(k)) for k in ("old", "new") if k in c}} for c in items
        ]
    return [entry]


def _short(text):
    return text[:LOG_TEXT] + "…" if isinstance(text, str) and len(text) > LOG_TEXT else text


def overview(root: Path) -> dict:
    sheets = list_sheets(root)
    day = time.time() - 24 * 3600
    today = [c for c in _all_changes(root) if c["at"] >= day]
    return {
        "sheets": sheets,
        "skipped": skipped(root),
        "count": len(sheets),
        "shared": sum(1 for s in sheets if s["shared"]),
        "changes_today": len(today),
        "changes_today_helper": sum(1 for c in today if who(c.get("by"))["kind"] == "helper"),
        "recent": [{**c, "title": _title_of(sheets, c["sheet"])} for c in changes(root, None, 8)],
    }


def _title_of(sheets: list[dict], sid: str) -> str:
    return next((s["title"] for s in sheets if s["id"] == sid), sid)


def read_sheet(root: Path, sid: str, tab: int = 0) -> dict:
    meta = get(root, sid)
    if meta is None:
        raise FileNotFoundError(sid)
    model = book.load(_inside(Path(root), meta["path"]))
    return {**meta, **book.read(model, tab)}


def set_cell(root: Path, sid: str, tab: int, ref: str, text: str, by: str, rev: int | None = None) -> dict:
    """Type into one cell and save. `rev` is the revision the writer saw: a newer one refuses (Conflict)."""
    out = set_cells(root, sid, tab, {ref: text}, by, rev)
    return {
        "rev": out["rev"],
        "changed": bool(out["changed"]),
        **({"note": out["note"]} if out.get("note") else {}),
    }


def set_cells(
    root: Path, sid: str, tab: int | str | None, cells: dict[str, str], by: str, rev: int | None = None
) -> dict:
    """Type into several cells of one tab as a person would, recalculate, save once: one new revision.

    `tab`: the position among visible tabs (the page), a tab name, or None (the first visible tab); resolved on
    the very file that is written.
    The file is read once; that snapshot is checked, fingerprinted, backed up and edited. Before the write: the file
    must have no part the engine would drop (safety.Unsafe); a file changed outside orch since orch's last write
    counts as a new revision of its own and is backed up first; orch's first write to a file it did not make backs
    it up. The new file replaces the old only when the old is still the snapshot (else Conflict, nothing written).
    `rev` is the revision the writer saw: another one refuses (Conflict).
    Returns {rev, tab, changed: [refs], old, new: {ref: typed}, values: {ref: computed}, backup?, note?}."""
    root = Path(root)
    with writing(root):
        meta = get(root, sid)
        if meta is None:
            raise FileNotFoundError(sid)
        if meta.get("shared"):
            raise Shared(
                f"{sid} is shared by link: the shared copy counts now. Write there with "
                f"orch sheets set {sid} <cell> <value> --remote, or bring it back here with orch sheets unshare {sid}."
            )
        path = _inside(root, meta["path"])
        if path is None:
            raise FileNotFoundError(sid)
        data = path.read_bytes()
        safety.check_writable(path, data)
        before = safety.fingerprint(data)
        reg = _registry(root, strict=True)
        cur = reg.get(sid) if isinstance(reg.get(sid), dict) else {"path": meta["path"]}
        revision = int(cur.get("rev") or 0)
        note, saved = None, None
        if cur.get("fingerprint") != before:
            saved = safety.backup(root, sid, data, _state(root))
            if cur.get("fingerprint"):
                revision += 1
                note = f"This file was changed outside orch; that change is kept as revision {revision}."
                record(
                    root,
                    {
                        "sheet": sid,
                        "by": "outside",
                        "what": "file",
                        "rev": revision,
                        "ticket": meta.get("ticket_key") or meta.get("ticket"),
                    },
                )
            cur.update(fingerprint=before, rev=revision, backup=saved)
            reg[sid] = cur
            _write_registry(root, reg)
        if rev is not None and rev != revision:
            raise Conflict(f"This sheet is at revision {revision} now, not {rev}. Read it again and retry.")
        model = book.load_bytes(data, _state(root))
        try:
            index = book.resolve_tab(model, tab)
        except LookupError as e:
            raise ValueError(str(e).strip("'\"")) from None
        old: dict[str, str] = {}
        for ref, text in cells.items():
            old[ref.upper()] = book.type_into(model, index, ref, text)
        model.evaluate()
        new = {ref: model.get_cell_content(index, *book.parse_ref(ref)) for ref in old}
        values = {ref: book.value(model, index, *book.parse_ref(ref)) for ref in old}
        changed = [ref for ref in old if old[ref] != new[ref]]
        out: dict = {
            "rev": revision,
            "tab": book.all_tabs(model)[index],
            "changed": changed,
            "old": old,
            "new": new,
            "values": values,
        }
        if saved:
            out["backup"] = saved
        if note:
            out["note"] = note
        if not changed:
            return out
        result = bytes(model.to_xlsx())
        if safety.fingerprint(path) != before:  # changed outside orch while we worked: write nothing
            raise Conflict("This file was changed outside orch just now. Nothing was written; try again.")
        book.write_bytes(result, path)
        revision += 1
        cur.update(rev=revision, fingerprint=safety.fingerprint(result))
        reg[sid] = cur
        _write_registry(root, reg)
        base = {"sheet": sid, "by": by, "ticket": meta.get("ticket_key") or meta.get("ticket"), "tab": index}
        entries = cell_entries(
            {**base, "rev": revision}, [{"ref": r, "old": old[r], "new": new[r]} for r in changed]
        )
        record_many(root, entries)
        out["rev"] = revision
        return out


def new_sheet(
    root: Path,
    title: str | None = None,
    by: str = "human:dashboard",
    sid: str | None = None,
    tab: str | None = None,
    ticket: tuple[str, str | None] | None = None,
) -> dict:
    """An empty sheet in <workspace>/sheets/: "Sheet 1", "Sheet 2", ... unless a title (or an id) is given.
    `tab` names its first tab; `ticket` = (id, key) is kept with it. orch made the file, so its fingerprint is kept
    from the start (an edit in Excel later counts as an outside change)."""
    root = Path(root)
    with writing(root):
        reg = _registry(root, strict=True)  # before any file is made
        folder = root / FOLDER
        if folder.is_symlink():
            raise RuntimeError("The sheets folder is a link; orch does not write there.")
        folder.mkdir(exist_ok=True)
        taken = {s["id"] for s in list_sheets(root)}
        n = 1
        while not title and not sid and slug(f"Sheet {n}") in taken:
            n += 1
        title = title or (None if sid else f"Sheet {n}")
        sid = sid or slug(title)
        path = folder / f"{sid}.xlsx"
        if sid in taken or path.exists() or path.is_symlink():
            raise ValueError(f'A sheet named "{title or sid}" is here already.')
        model = book.create()
        if tab:
            model.rename_sheet(0, tab[:31])
        data = bytes(model.to_xlsx())
        book.write_bytes(data, path)
        entry = {"path": f"{FOLDER}/{sid}.xlsx", "rev": 0, "fingerprint": safety.fingerprint(data)}
        if title:
            entry["title"] = title[:120]
        if ticket:
            entry["ticket"], entry["ticket_key"] = ticket[0], ticket[1] or ticket[0]
        reg[sid] = entry
        _write_registry(root, reg)
        record(
            root,
            {
                "sheet": sid,
                "by": by,
                "what": "new",
                "text": "made this sheet",
                "rev": 0,
                **({"ticket": entry["ticket_key"]} if ticket else {}),
            },
        )
        return {"id": sid, "title": title or _title_from(sid)}


def link_ticket(root: Path, sid: str, ticket: str, call=None) -> dict:
    """Put a sheet on a ticket: the ticket's Sheet row opens it (ext.sheets.sheet), every sheet of the ticket is in
    ext.sheets.sheets. The sheet keeps the ticket's key and title for the page."""
    from . import orchcli

    call = call or orchcli.call
    root = Path(root)
    meta = get(root, sid)
    if meta is None:
        raise FileNotFoundError(sid)
    _registry(root, strict=True)  # a broken list refuses before the ticket is changed (read again below)
    t = call(root, "ticket", "show", ticket, by=None)
    if not isinstance(t, dict) or not isinstance(t.get("id"), str):
        raise ValueError("That ticket is not here.")  # noqa: TRY004 - the caller shows the words
    ext = dict((t.get("ext") or {}).get("sheets") or {})
    ids = [s for s in ext.get("sheets") or [] if isinstance(s, str) and ID_RE.match(s) and s != sid]
    ext.update(sheet=f"sheet/{sid}", sheets=[*ids, sid][-50:])
    call(root, "ext", "set", t["id"], "sheets", json.dumps(ext))
    with writing(root):  # the lock across processes too: a page save at the same time keeps its revision
        reg = _registry(root, strict=True)
        cur = reg.get(sid) if isinstance(reg.get(sid), dict) else {"path": meta["path"]}
        cur.update(ticket=t["id"], ticket_key=t.get("key") or t["id"], ticket_title=t.get("title") or "")
        reg[sid] = cur
        _write_registry(root, reg)
    return {"sheet": sid, "ticket": t["id"], "key": cur["ticket_key"]}
