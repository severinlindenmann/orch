"""The shared copy of ONE sheet, run by publish (`orch sheets share`, ORCH-3173): the partner page and the small
JSON API that `orch sheets get|range|set|pull --remote` use.

One app holds one sheet: DATA_DIR has only that sheet's file, so no link can ever reach another sheet.

Who may do what, checked on every API call (`Authorization: Bearer <key>`):
- SHEET_EDIT_KEY   the partner link "Look and change cells": read, download, type into cells (with a typed name).
- SHEET_VIEW_KEY   the partner link "Only look": read and download; every write is refused.
- SHEET_HELPER_KEY the CLI of the workspace that shared it (never in a link): read, download, write as a helper.
The keys come from `orch publish env set` (never in the bundle). A missing or short key turns that kind of access
off (fails closed). Publish itself checks the app's private link first (auth = true); these keys sit behind it, so a
view-only link can be handed out without handing out writes, and `orch sheets share --reset` makes every old link
stop working.

Stdlib only plus the spreadsheet engine (requirements.txt). Files in DATA_DIR:
  sheet.xlsx, state.json {rev, sha, title, by}, changes.jsonl (one line per changed cell).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import book

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DATA_DIR") or HERE / "data")
MAX_BODY = 256 * 1024
MAX_CELLS = 1000  # cells one write may change
MAX_FILLED = 40_000  # filled cells the shared copy may grow to (it starts at 20,000 at most)
MAX_FILE = 8 * 1024 * 1024  # bytes of the shared copy after a write
MAX_TEXT = 4000  # characters typed into one cell
MAX_NAME = 40
MIN_KEY = 24
KEEP_CHANGES = 20_000  # lines of the change list ...
LOG_BYTES = 4 * 1024 * 1024  # ... and bytes, whichever is reached first
LOG_TEXT = 200  # characters of a typed text kept in one change line
FILES = {
    "": ("partner.html", "text/html; charset=utf-8"),
    "index.html": ("partner.html", "text/html; charset=utf-8"),
    "partner.js": ("partner.js", "text/javascript; charset=utf-8"),
}
KIT = ("tokens.css", "components.css", "interaction.css", "widgets.css")
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
REF_RE = re.compile(r"^[A-Za-z]{1,3}[1-9][0-9]{0,6}$")
BY_RE = re.compile(r"^[a-z]{3,8}:[A-Za-z0-9_.@ -]{1,64}$")  # who the helper's CLI says made it (never link:)
_lock = threading.Lock()


# ---------- keys ----------


def _key(name: str) -> str | None:
    v = os.environ.get(name) or ""
    return v if len(v) >= MIN_KEY else None


def role_of(header: str | None) -> str | None:
    """'edit' | 'view' | 'helper' for a Bearer key, else None. Constant-time over every key."""
    if not header or not header.startswith("Bearer "):
        return None
    given = hashlib.sha256(header[7:].strip().encode("utf-8", "replace")).digest()
    found = None
    for role, name in (
        ("helper", "SHEET_HELPER_KEY"),
        ("edit", "SHEET_EDIT_KEY"),
        ("view", "SHEET_VIEW_KEY"),
    ):
        k = _key(name)
        if k is None:
            continue  # that kind of access is off
        if hmac.compare_digest(given, hashlib.sha256(k.encode()).digest()) and found is None:
            found = role
    return found


# ---------- the data ----------


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".w-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def setup() -> None:
    """First start: the sheet the workspace shared (seed/) becomes the shared copy. Later starts and new uploads
    keep DATA_DIR as it is: from now on this copy counts."""
    DATA.mkdir(parents=True, exist_ok=True)
    if not (DATA / "sheet.xlsx").is_file():
        seed = (HERE / "seed" / "sheet.xlsx").read_bytes()
        meta = json.loads((HERE / "seed" / "state.json").read_text(encoding="utf-8"))
        _write(DATA / "sheet.xlsx", seed)
        _write(DATA / "state.json", json.dumps({**meta, "sha": _sha(seed)}).encode())


def state() -> dict:
    try:
        s = json.loads((DATA / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        s = {}
    return s if isinstance(s, dict) else {}


def changes(limit: int = 30) -> list[dict]:
    try:
        lines = (DATA / "changes.jsonl").read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _record(items: list[dict]) -> None:
    """Append to the change list, kept to KEEP_CHANGES lines and LOG_BYTES (the oldest go first); a long typed text
    is kept short there (the sheet holds the whole text)."""
    path = DATA / "changes.jsonl"
    try:
        old = path.read_text(encoding="utf-8").splitlines()[-KEEP_CHANGES:]
    except OSError:
        old = []
    for i in items:
        for k in ("old", "new"):
            if isinstance(i.get(k), str) and len(i[k]) > LOG_TEXT:
                i[k] = i[k][:LOG_TEXT] + "…"
    lines = old + [json.dumps(i, ensure_ascii=False) for i in items]
    size = sum(len(x) + 1 for x in lines)
    while lines and size > LOG_BYTES:
        size -= len(lines.pop(0)) + 1
    _write(path, ("\n".join(lines) + "\n").encode())


def _load():
    data = (DATA / "sheet.xlsx").read_bytes()
    return data, book.load_bytes(data, DATA)


class Refused(Exception):
    def __init__(self, code: int, message: str, **extra):
        super().__init__(message)
        self.code, self.extra = code, extra


def clean_name(name) -> str:
    """The typed name of the person on the link: plain text, one line, at most 40 characters."""
    if not isinstance(name, str):
        return ""
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return re.sub(r"\s+", " ", name)[:MAX_NAME]


def set_cells(role: str, body: dict) -> dict:
    """Type into cells of one tab as a person would; one new revision. `rev` must be the revision the writer read."""
    if role not in ("edit", "helper"):
        raise Refused(
            403, "This link can only look. Ask the person who shared it for a link that can change cells."
        )
    cells, rev, tab = body.get("cells"), body.get("rev"), body.get("tab")
    if not isinstance(cells, dict) or not cells or len(cells) > MAX_CELLS:
        raise Refused(400, f"Send 1 to {MAX_CELLS} cells.")
    if not isinstance(rev, int) or isinstance(rev, bool):
        raise Refused(400, "Say which revision you read (rev).")
    if tab is not None and not (isinstance(tab, (int, str)) and not isinstance(tab, bool)):
        raise Refused(400, "tab is a number or a name.")
    for ref, text in cells.items():
        if (
            not (isinstance(ref, str) and REF_RE.match(ref))
            or not isinstance(text, str)
            or len(text) > MAX_TEXT
        ):
            raise Refused(400, f"{str(ref)[:12]} is not a cell like B3 with up to {MAX_TEXT} characters.")
    if role == "edit":
        name = clean_name(body.get("name"))
        if not name:
            raise Refused(400, "Type your name first: each change shows who made it.")
        by = "link:" + name
    else:
        by = body.get("by")
        if not (isinstance(by, str) and BY_RE.match(by)) or by.startswith("link:"):
            by = "helper"
    with _lock:
        st = state()
        cur = int(st.get("rev") or 0)
        if rev != cur:
            raise Refused(
                409, f"This sheet is at revision {cur} now, not {rev}. Read it again and retry.", rev=cur
            )
        _, model = _load()
        try:
            index = book.resolve_tab(model, tab)
        except LookupError as e:
            raise Refused(404, str(e).strip("'\"")) from None
        try:
            old = {ref.upper(): book.type_into(model, index, ref, text) for ref, text in cells.items()}
        except ValueError as e:
            raise Refused(400, str(e).strip("'\"")) from None
        model.evaluate()
        new = {ref: model.get_cell_content(index, *book.parse_ref(ref)) for ref in old}
        values = {ref: book.value(model, index, *book.parse_ref(ref)) for ref in old}
        changed = [ref for ref in old if old[ref] != new[ref]]
        out = {
            "rev": cur,
            "tab": book.all_tabs(model)[index],
            "changed": changed,
            "old": old,
            "new": new,
            "values": values,
        }
        if not changed:
            return out
        if sum(1 for _ in model.get_all_cells()) > MAX_FILLED:
            raise Refused(413, "The shared sheet is full. Clear some cells or ask the person who shared it.")
        result = bytes(model.to_xlsx())
        if len(result) > MAX_FILE:
            raise Refused(413, "The shared sheet is full. Clear some cells or ask the person who shared it.")
        _write(DATA / "sheet.xlsx", result)
        st.update(rev=cur + 1, sha=_sha(result))
        _write(DATA / "state.json", json.dumps(st).encode())
        now = int(time.time())
        _record(
            [
                {
                    "at": now,
                    "by": by,
                    "what": "cell",
                    "tab": index,
                    "ref": r,
                    "old": old[r],
                    "new": new[r],
                    "rev": cur + 1,
                }
                for r in changed
            ]
        )
        out["rev"] = cur + 1
        return out


def who(by: str) -> dict:
    if by.startswith("link:"):
        return {"kind": "link", "name": by[5:] or "Someone"}
    return {"kind": "helper", "name": "Helper"}


def sheet(role: str, tab) -> dict:
    with _lock:
        st = state()
        _, model = _load()
    try:
        index = int(tab) if isinstance(tab, str) and tab.isdigit() else 0
        grid = book.read(model, index)
    except ValueError as e:
        raise Refused(404, str(e)) from None
    items = [{**c, "who": who(str(c.get("by") or ""))} for c in changes(20)]
    for c in items:
        c.pop("by", None)  # a helper's own name stays with the workspace
    return {
        "title": st.get("title") or "Sheet",
        "by": st.get("by") or "",
        "rev": int(st.get("rev") or 0),
        "role": role,
        "changes": items,
        **grid,
    }


# ---------- HTTP ----------


class Handler(BaseHTTPRequestHandler):
    timeout = 30
    server_version = "sheet"
    sys_version = ""

    def log_message(self, *args):  # never log paths: they hold the app's secret address
        pass

    def _send(self, code: int, body: bytes, ctype="text/plain; charset=utf-8", extra=None):
        self.send_response(code)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, code=200, extra=None):
        self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json", extra)

    def _path(self) -> tuple[str, dict]:
        path, _, q = self.path.partition("?")
        query = {}
        for part in q.split("&"):
            k, _, v = part.partition("=")
            if k and k not in query:
                query[k] = v
        return path.lstrip("/"), query

    def _role(self) -> str:
        role = role_of(self.headers.get("Authorization"))
        if role is None:
            raise Refused(
                401, "This link is not valid any more. Ask the person who shared the sheet for a new one."
            )
        return role

    def _guard(self, fn):
        try:
            return fn()
        except Refused as e:
            return self._json({"error": str(e), **e.extra}, e.code)
        except (OSError, RuntimeError, ValueError):
            return self._json({"error": "That did not work. Try again in a moment."}, 500)

    def do_GET(self):
        path, q = self._path()
        if path == "health":
            return self._send(200, b"ok")
        if path in FILES:
            name, ctype = FILES[path]
            return self._send(200, (HERE / "web" / name).read_bytes(), ctype)
        if path.startswith("kit/") and path[4:] in KIT:
            f = HERE / "kit" / path[4:]
            if not f.is_file():
                return self._send(404, b"not found")
            return self._send(200, f.read_bytes(), "text/css; charset=utf-8")
        if path == "api/sheet":
            return self._guard(lambda: self._json(sheet(self._role(), q.get("tab"))))
        if path == "api/xlsx":
            return self._guard(self._xlsx)
        if path == "api/state":
            return self._guard(self._state)
        if path == "api/changes":
            return self._guard(self._changes)
        return self._send(404, b"not found")

    def _changes(self):
        role = self._role()
        items = changes(KEEP_CHANGES)
        for c in items:
            by = str(c.get("by") or "")
            c["who"] = who(by)
            if role != "helper":
                c.pop("by", None)  # a helper's own name stays with the workspace that shared it
        return self._json({"changes": items})

    def _state(self):
        role = self._role()
        st = state()
        return self._json({"rev": int(st.get("rev") or 0), "title": st.get("title") or "", "role": role})

    def _xlsx(self):
        self._role()
        with _lock:
            data = (DATA / "sheet.xlsx").read_bytes()
            st = state()
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", st.get("title") or "sheet").strip("-")[:60] or "sheet"
        return self._send(
            200,
            data,
            XLSX,
            {
                "Content-Disposition": f'attachment; filename="{name}.xlsx"',
                "X-Sheet-Revision": str(int(st.get("rev") or 0)),
            },
        )

    def do_POST(self):
        path, _ = self._path()
        if path != "api/set":
            return self._send(404, b"not found")

        def run():
            role = self._role()
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                raise Refused(415, "Send JSON.")
            try:
                n = int(self.headers.get("Content-Length") or "")
            except ValueError:
                n = -1
            if not 0 < n <= MAX_BODY:
                raise Refused(413, "That is too much for one change.")
            try:
                body = json.loads(self.rfile.read(n))
            except (ValueError, RecursionError):
                raise Refused(400, "That request could not be read.") from None
            if not isinstance(body, dict):
                raise Refused(400, "That request could not be read.")
            return self._json(set_cells(role, body))

        return self._guard(run)

    def _refuse(self):
        return self._send(405, b"not allowed")

    do_PUT = do_DELETE = do_PATCH = do_TRACE = do_CONNECT = _refuse


def main() -> None:
    setup()
    server = ThreadingHTTPServer(
        (os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8000"))), Handler
    )
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()
