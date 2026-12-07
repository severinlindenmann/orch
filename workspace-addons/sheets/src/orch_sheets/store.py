"""Where the sheets of a workspace live and what happened to them.

- The files: every `.xlsx` in `<workspace>/sheets/` plus any other workspace file a helper registered.
- `.orch/addons/sheets/sheets.json`: per sheet id its path, title, ticket (id and key), revision and whether it is
  shared by link (written by the share command, ORCH-3173).
- `.orch/addons/sheets/changes.jsonl`: one line per change {at, sheet, by, ticket, what, ref, old, new, rev}.

The page (ORCH-3172) uses list_sheets, overview, read_sheet, set_cell and changes. The orch sheets commands
(ORCH-3170) write through the same functions so the page and the helpers see one history."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from . import book, runfiles

FOLDER = "sheets"
STATE = Path(".orch") / "addons" / "sheets"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_lock = threading.Lock()  # one writer in this process; the commands take the same lock (ORCH-3170)


class Conflict(Exception):
    """The sheet changed since the page loaded it."""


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


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64]
    return s or "sheet"


def _title_from(stem: str) -> str:
    words = re.sub(r"[-_]+", " ", stem).strip()
    return words[:1].upper() + words[1:] if words else stem


def _registry(root: Path) -> dict:
    try:
        fd = os.open(root / STATE / "sheets.json", os.O_RDONLY | runfiles.NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            data = json.loads(f.read(4 * 1024 * 1024) or b"null")
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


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
    if folder.is_dir() and not folder.is_symlink():
        for f in sorted(folder.glob("*.xlsx")):
            if f.name.startswith((".", "~$")) or f.is_symlink():
                continue
            sid = slug(f.stem)
            found.setdefault(sid, {"path": f"{FOLDER}/{f.name}"})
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


def _all_changes(root: Path) -> list[dict]:
    try:
        lines = _changes_file(root).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-5000:]:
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
    entry = {"at": int(time.time()), **entry}
    with runfiles.open_append(_state(root) / "changes.jsonl") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def overview(root: Path) -> dict:
    sheets = list_sheets(root)
    day = time.time() - 24 * 3600
    today = [c for c in _all_changes(root) if c["at"] >= day]
    return {
        "sheets": sheets,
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
    root = Path(root)
    with _lock:
        meta = get(root, sid)
        if meta is None:
            raise FileNotFoundError(sid)
        if rev is not None and rev != meta["rev"]:
            raise Conflict("This sheet changed since you opened it.")
        path = _inside(root, meta["path"])
        model = book.load(path)
        old, new = book.set_cell(model, tab, ref, text)
        if old == new:
            return {"rev": meta["rev"], "changed": False}
        book.save(model, path)
        reg = _registry(root)
        cur = reg.get(sid) if isinstance(reg.get(sid), dict) else {"path": meta["path"]}
        cur["rev"] = meta["rev"] + 1
        reg[sid] = cur
        _write_registry(root, reg)
        record(
            root,
            {
                "sheet": sid,
                "by": by,
                "ticket": meta.get("ticket_key") or meta.get("ticket"),
                "what": "cell",
                "tab": tab,
                "ref": ref.upper(),
                "old": old,
                "new": new,
                "rev": cur["rev"],
            },
        )
        return {"rev": cur["rev"], "changed": True}


def new_sheet(root: Path, title: str | None = None, by: str = "human:dashboard") -> dict:
    """An empty sheet in <workspace>/sheets/: "Sheet 1", "Sheet 2", ... unless a title is given."""
    root = Path(root)
    with _lock:
        folder = root / FOLDER
        if folder.is_symlink():
            raise RuntimeError("The sheets folder is a link; orch does not write there.")
        folder.mkdir(exist_ok=True)
        taken = {s["id"] for s in list_sheets(root)}
        n = 1
        while not title and slug(f"Sheet {n}") in taken:
            n += 1
        title = title or f"Sheet {n}"
        sid = slug(title)
        if sid in taken or (folder / f"{sid}.xlsx").exists():
            raise ValueError(f'A sheet named "{title}" is here already.')
        model = book.create()
        book.save(model, folder / f"{sid}.xlsx")
        reg = _registry(root)
        reg[sid] = {"path": f"{FOLDER}/{sid}.xlsx", "title": title, "rev": 0}
        _write_registry(root, reg)
        record(root, {"sheet": sid, "by": by, "what": "new", "text": "made this sheet", "rev": 0})
        return {"id": sid, "title": title}


def link_ticket(root: Path, sid: str, ticket: str, call=None) -> dict:
    """Put a sheet on a ticket: the ticket's Sheet row opens it (ext.sheets.sheet), every sheet of the ticket is in
    ext.sheets.sheets. The sheet keeps the ticket's key and title for the page."""
    from . import orchcli

    call = call or orchcli.call
    root = Path(root)
    meta = get(root, sid)
    if meta is None:
        raise FileNotFoundError(sid)
    t = call(root, "ticket", "show", ticket, by=None)
    if not isinstance(t, dict) or not isinstance(t.get("id"), str):
        raise ValueError("That ticket is not here.")  # noqa: TRY004 - the caller shows the words
    ext = dict((t.get("ext") or {}).get("sheets") or {})
    ids = [s for s in ext.get("sheets") or [] if isinstance(s, str) and ID_RE.match(s) and s != sid]
    ext.update(sheet=f"sheet/{sid}", sheets=[*ids, sid][-50:])
    call(root, "ext", "set", t["id"], "sheets", json.dumps(ext))
    with _lock:
        reg = _registry(root)
        cur = reg.get(sid) if isinstance(reg.get(sid), dict) else {"path": meta["path"]}
        cur.update(ticket=t["id"], ticket_key=t.get("key") or t["id"], ticket_title=t.get("title") or "")
        reg[sid] = cur
        _write_registry(root, reg)
    return {"sheet": sid, "ticket": t["id"], "key": cur["ticket_key"]}
