"""Files of one ticket for the Files tab: the list (from `orch ticket artifacts --json`) and a safe read.

A file is served only from `.orch/tickets/<ticket>/artifacts/` or `.orch/tickets/<ticket>/evidence/`, read through
orch.safefile (the one hardened reader). /api/file shows text, pictures, PDF, sound and video (a page is shown
as text there); a web page is shown by `read_page` only inside a sandboxed frame without this app's privileges.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import unicodedata
from pathlib import Path
from urllib.parse import quote

from .data import run_orch

TID = re.compile(r"t_[a-z0-9]{6,16}")
KINDS = ("artifacts", "evidence", "files")  # files: what a phone sent to the ticket
MAX_BYTES = 2 * 1024 * 1024
MAX_PHONE = 25 * 1024 * 1024  # a voice note or photo from the phone; also a PDF, sound or video preview
MAX_DOWNLOAD = 64 * 1024 * 1024  # Download is never held to the preview limits
MAX_SHEET = 8 * 1024 * 1024  # a workbook or archive read for its table or listing
PREVIEW_ROWS = 200
MAX_NAME = 240
TEXT = {
    "txt",
    "md",
    "csv",
    "tsv",
    "json",
    "log",
    "html",
    "htm",
    "xml",
    "yml",
    "yaml",
    "toml",
    "py",
    "js",
    "css",
    "ini",
    "markdown",
    "sh",
    "ts",
    "sql",
    "jsonl",
    "cfg",
    "conf",
    # what the result widgets read as text too (ORCH-697): a change, more code, a program's output
    "diff",
    "patch",
    "out",
    "rs",
    "go",
    "rb",
    "java",
    "swift",
    "kt",
    "c",
    "h",
    "cpp",
    "tsx",
    "jsx",
    "mjs",
    "ipynb",  # ORCH-3941: a notebook, drawn as its cells by the file viewer (never run)
}
AUDIO = {
    "m4a": "audio/mp4",
    "mp4": "audio/mp4",
    "aac": "audio/aac",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "caf": "audio/x-caf",
    "ogg": "audio/ogg",
    "oga": "audio/ogg",
}
VIDEO = {"webm": "video/webm", "mov": "video/quicktime", "m4v": "video/mp4", "ogv": "video/ogg"}
PDF = "application/pdf"
IMAGES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "svg": "image/svg+xml",
}
# What a page may load next to itself (a stylesheet, a script, a picture, a font, data).
PAGE_ASSETS = {
    "html": "text/html; charset=utf-8",
    "htm": "text/html; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "mjs": "text/javascript; charset=utf-8",
    "json": "application/json",
    "txt": "text/plain; charset=utf-8",
    "woff": "font/woff",
    "woff2": "font/woff2",
    "ttf": "font/ttf",
    "otf": "font/otf",
    "ico": "image/x-icon",
    "mp4": "video/mp4",
    **{k: v for k, v in IMAGES.items()},
    **AUDIO,
    **VIDEO,
}
PAGE_SUBRESOURCE_DEST = ("style", "script", "image", "font", "audio", "video")

# The key in a ticket page's address (/view/<ticket>/k/<key>/<kind>/<file>): HMAC of the sign-in and the ticket id
# under a secret made at server start. A signed-in request for /view/<ticket>/<kind>/<file> is sent on to the address
# with the key, so the page's own stylesheet, script and pictures (from its sandboxed, opaque origin: no cookie) load
# by the key; the page itself still needs the sign-in. The key belongs to the browser it was given to (its session
# record, ORCH-4976): a sign-out of that browser, or removing its person, makes it worthless; other browsers keep theirs.
# Browser headers anyone can forge are no proof (ORCH-481): without the key or the sign-in no ticket file is read.
_VIEW_SECRET = secrets.token_bytes(32)
_VIEW_SIDS: dict[str, str] = {}  # key -> the session record it was given to; the longest unused go first
_VIEW_SIDS_MAX = 4096
_VIEW_LOCK = threading.Lock()


def view_key(tid: str, signin: str = "") -> str:
    msg = (str(signin) + "\0" + str(tid)).encode()
    return hmac.new(_VIEW_SECRET, msg, hashlib.sha256).hexdigest()[:16]


def view_key_ok(tid: str, key: str, signin: str = "") -> bool:
    return hmac.compare_digest(view_key(tid, signin), str(key))


def view_key_for(tid: str, sid: str) -> str:
    """The key of one ticket's pages for the browser with the session record `sid`."""
    key = view_key(tid, "sid:" + sid)
    with _VIEW_LOCK:
        _VIEW_SIDS.pop(key, None)
        _VIEW_SIDS[key] = sid
        while len(_VIEW_SIDS) > _VIEW_SIDS_MAX:
            del _VIEW_SIDS[next(iter(_VIEW_SIDS))]
    return key


def view_key_sid(tid: str, key: str) -> str | None:
    """The session record this ticket's key was given to (the caller checks that it still works), or None."""
    with _VIEW_LOCK:
        sid = _VIEW_SIDS.pop(key, None)
        if sid is not None:
            _VIEW_SIDS[key] = sid  # used just now
    return sid if sid is not None and view_key_ok(tid, key, "sid:" + sid) else None


def is_page(name: str) -> bool:
    """A web page by its (decoded) name: only for a signed-in browser, never by the key alone."""
    return name.lower().endswith((".html", ".htm"))


PAGE_CSP = (
    "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self' data:; media-src 'self'; connect-src 'none'; "
    "form-action 'none'; base-uri 'none'; sandbox allow-scripts"
)


# Esc typed inside a ticket's web page never reaches the viewer around its sandboxed frame. This one line tells the
# viewer that Esc was pressed (it can only ask the viewer to leave full screen or close; the frame stays sandboxed).
PAGE_ESC = b'<script>addEventListener("keydown",function(e){if(e.key==="Escape")parent.postMessage("orch-viewer-escape","*")})</script>'

# A link to another site cannot load inside the frame (the app's frame-src), and the frame may open no tab itself (a
# tab that leaves the sandbox could open the dashboard). So a click on such a link only tells the app the address; the
# app opens it (fileviewer.js, ORCH-4923). Heard on window, after the page's own handlers.
PAGE_LINKS = (
    b'<script>addEventListener("click",function(e){var a=e.target&&e.target.closest&&e.target.closest("a[href],area[href]"),'
    b'u=a&&a.getAttribute("href");if(u&&parent!==window&&!e.defaultPrevented&&/^\\s*(?:https?:|\\/\\/)/i.test(u))'
    b'{e.preventDefault();parent.postMessage({orchOpenLink:u},"*")}})</script>'
)


def phone_files(root: Path, tid: str) -> list[dict]:
    """[{name, size}] of what a phone sent to the ticket (.orch/tickets/<tid>/files/, the files themselves, never a
    sub-folder): the chat shows each one's size (ORCH-3603). No folder on the way may be a link; links and dot files
    are left out; nothing is read."""
    import os

    if not isinstance(tid, str) or not TID.fullmatch(tid):
        return []
    d = Path(root)
    for part in (".orch", "tickets", tid, "files"):
        d = d / part
        if d.is_symlink() or not d.is_dir():
            return []
    out = []
    try:
        with os.scandir(d) as it:
            for e in it:
                if e.name.startswith(".") or len(e.name) > MAX_NAME or not e.is_file(follow_symlinks=False):
                    continue
                out.append({"name": e.name, "size": e.stat(follow_symlinks=False).st_size})
    except OSError:
        return []
    return sorted(out, key=lambda f: f["name"])[:200]


def listing(root: Path, orch_bin: str | None, tid: str) -> dict:
    """{"available": bool, "files": [{name, size, mtime}], "phone": [{name, size}]}. `available` is False when orch
    cannot list files; "phone" is what a phone sent (phone_files)."""
    rows = run_orch(orch_bin, ["ticket", "artifacts", tid, "--json"], root)
    if not isinstance(rows, list):
        return {"available": False, "files": [], "phone": phone_files(root, tid)}
    files = []
    for r in rows[:200]:
        if (
            isinstance(r, dict)
            and isinstance(r.get("name"), str)
            and 0 < len(r["name"]) <= MAX_NAME
            and "\x00" not in r["name"]
            and isinstance(r.get("size"), int)
            and not isinstance(r.get("size"), bool)
        ):
            files.append(
                {
                    "name": r["name"],
                    "size": r["size"],
                    "mtime": r["mtime"] if isinstance(r.get("mtime"), str) else "",
                }
            )
    return {"available": True, "files": files, "phone": phone_files(root, tid)}


def preview_kind(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return "text" if ext in TEXT else "image" if ext in IMAGES else "none"


# A reviewed copy of a card (.orch/tickets/<tid>/reviewed/<sha12>/<name>, written by `orch ask` for a card): the
# name is "<sha12>/<name>", exactly two plain parts. Only what a card may show; a page runs sandboxed and inert.
REVIEWED_SHA = re.compile(r"[0-9a-f]{12}")
REVIEWED_TYPES = {
    **IMAGES,
    "html": "text/html; charset=utf-8",
    "htm": "text/html; charset=utf-8",
    "md": "text/plain; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
}
REVIEWED_CSP = (
    "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; font-src data:; "
    "frame-ancestors 'self'; base-uri 'none'; form-action 'none'; sandbox"
)


def read_reviewed(root: Path, tid: str, name) -> tuple[int, bytes, str, dict]:
    """One file of a reviewed copy. Anything outside the shape is a plain 404; the read is the one hardened reader."""
    nope = (404, b"not found", "text/plain", {})
    try:
        from orch import safefile
    except ImportError:
        return nope
    if not (isinstance(tid, str) and TID.fullmatch(tid) and isinstance(name, str)):
        return nope
    sha, _, fname = name.partition("/")
    # the name is whatever `orch ask` copied (letters of every language, Büro.png): one part, as the reader takes it
    if not (REVIEWED_SHA.fullmatch(sha) and safefile._parts(fname) == [fname]):  # noqa: SLF001
        return nope
    ctype = REVIEWED_TYPES.get(fname.rsplit(".", 1)[-1].lower() if "." in fname else "")
    if ctype is None:
        return nope
    try:
        data = safefile._read_parts(root, [".orch", "tickets", tid, "reviewed", sha], [fname], MAX_BYTES * 5)
    except safefile.TooLarge:
        return 413, b"That file is too large to show.", "text/plain", {}
    if data is None:
        return nope
    return 200, data, ctype, {}


def real_name(name: str, limit: int = 100) -> str:
    """A file name as a person reads it: letters of every script stay (Frühling, 東京; NFC, so a decomposed macOS
    name keeps one ü), only the characters no file system takes become `_`. The one name rule of the dashboard
    (ORCH-5609): what orch keeps is decided by orch (tickets.attach_name)."""
    real = unicodedata.normalize("NFC", re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "_", name)).strip(" .")
    if len(real) > limit:  # a long name loses letters of its stem, never its type (no .exe.pdf cut to .exe)
        stem, dot, ext = real.rpartition(".")
        if dot and len(ext) <= 16:
            real = stem[: limit - len(ext) - 1].rstrip(" .") + "." + ext
        else:  # no type worth keeping: the cut must not show an inner one either
            real = real[:limit].replace(".", "_")
    return real or "file"


def download_disposition(name: str, inline: bool = False) -> str:
    """The Content-Disposition of a download. The browser saves under this name (it wins over the page's
    `download` attribute), so the real name with its spaces and umlauts goes in `filename*` (RFC 6266/5987);
    `filename` is a plain ASCII stand-in for old clients. Characters no file system takes become `_`.
    `inline`: a picture shown on the page, saved under the same name."""
    real = real_name(name)
    plain = re.sub(r"[^A-Za-z0-9._ -]", "_", real) or "file"
    kind = "inline" if inline else "attachment"
    return f"{kind}; filename=\"{plain}\"; filename*=UTF-8''{quote(real, safe='')}"


def read_file(root: Path, tid: str, kind: str, name, download: bool = False) -> tuple[int, bytes, str, dict]:
    """(status, body, content type, extra headers). Anything outside the rules is a plain 404. The read itself is
    orch's one hardened reader (orch.safefile: no links, no hard links, no FIFOs, folders opened one by one)."""
    nope = (404, b"not found", "text/plain", {})
    if kind == "reviewed":
        return nope if download else read_reviewed(root, tid, name)
    try:
        from orch import safefile
    except ImportError:  # no orch to read with: refuse, never read by hand
        return nope
    if not isinstance(name, str) or not name or len(name) > MAX_NAME:
        return nope
    last = name.rsplit("/", 1)[-1]
    ext = last.rsplit(".", 1)[-1].lower() if "." in last else ""
    phone = kind == "files"
    media = ext in AUDIO or ext in VIDEO or ext == "pdf"
    if not download and ext not in TEXT and ext not in IMAGES and not media:
        return nope
    # a picture is held to the 25 MB upload limit, not the 2 MB text one; a notebook too (its plots are inside it)
    big = phone or media or download or ext in IMAGES or ext == "ipynb"
    try:
        data = safefile.read_ticket_file(
            root, tid, kind, name, MAX_DOWNLOAD if download else MAX_PHONE if big else MAX_BYTES
        )
    except safefile.TooLarge:
        return 413, b"That file is too large to show.", "text/plain", {}
    if data is None:
        return nope
    if download:
        return 200, data, "application/octet-stream", {"Content-Disposition": download_disposition(last)}
    if ext == "pdf":
        return 200, data, PDF, {}
    if ext in AUDIO:
        return 200, data, AUDIO[ext], {}
    if ext in VIDEO:
        return 200, data, VIDEO[ext], {}
    ctype = (
        IMAGES.get(ext) or "text/plain; charset=utf-8"
    )  # a page or a picture format that can run code is shown as text
    return 200, data, ctype, {}


def read_page(root: Path, tid: str, kind: str, name) -> tuple[int, bytes, str, dict]:
    """One file of a ticket's web page (the page and what sits next to it), served with its real type so its own
    stylesheet and script work. Always sandboxed (see PAGE_CSP): the frame cannot reach this app."""
    nope = (404, b"not found", "text/plain", {})
    try:
        from orch import safefile
    except ImportError:
        return nope
    if kind not in KINDS or not isinstance(name, str) or not name or len(name) > MAX_NAME:
        return nope
    ext = name.rsplit("/", 1)[-1].rsplit(".", 1)[-1].lower() if "." in name.rsplit("/", 1)[-1] else ""
    ctype = PAGE_ASSETS.get(ext)
    if ctype is None:
        return nope
    try:
        data = safefile.read_ticket_file(root, tid, kind, name, MAX_PHONE)
    except safefile.TooLarge:
        return 413, b"That file is too large to show.", "text/plain", {}
    if data is None:
        return nope
    if ext in ("html", "htm"):
        low = data.lower()
        at = low.rfind(b"</body>")
        added = PAGE_ESC + PAGE_LINKS
        data = data + added if at < 0 else data[:at] + added + data[at:]
    # A page is only for this app's own frame. What it loads next to itself comes from the frame's opaque origin,
    # which can only be allowed by "cross-origin"; those files are inert (style, script, picture, font, media).
    return (
        200,
        data,
        ctype,
        {"Cross-Origin-Resource-Policy": "same-origin" if ext in ("html", "htm") else "cross-origin"},
    )


PREVIEW_COLS = 200
MAX_CELL_TEXT = 500


def _col(ref: str) -> int:
    """Zero-based column of a cell reference like "C7"; never loops past the preview width."""
    n = 0
    for ch in ref:
        if not ("A" <= ch <= "Z"):
            break
        n = n * 26 + ord(ch) - 64
        if n > 100_000:
            return 100_000
    return max(n - 1, 0)


def _xlsx(zf, sheet: int) -> dict:
    import xml.etree.ElementTree as ET

    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"

    def read(member: str) -> bytes:
        info = zf.getinfo(member)
        if info.file_size > MAX_SHEET:
            raise ValueError("too large")
        data = zf.read(member)
        if len(data) > MAX_SHEET:
            raise ValueError("too large")
        # No document type or entity declarations: they are never needed in a workbook and allow expansion bombs.
        if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
            raise ValueError("declarations are not allowed")
        return data

    wb = ET.fromstring(read("xl/workbook.xml"))
    sheets = [(s.get("name") or "Sheet", s.get(rel_ns + "id")) for s in wb.iter(ns + "sheet")]
    rels = {}
    if "xl/_rels/workbook.xml.rels" in zf.namelist():
        for r in ET.fromstring(read("xl/_rels/workbook.xml.rels")):
            rels[r.get("Id")] = r.get("Target") or ""
    strings: list[str] = []
    if "xl/sharedStrings.xml" in zf.namelist():
        for si in ET.fromstring(read("xl/sharedStrings.xml")).iter(ns + "si"):
            if len(strings) >= 100_000:
                break
            strings.append("".join(t.text or "" for t in si.iter(ns + "t"))[:MAX_CELL_TEXT])
    sheet = sheet if 0 <= sheet < len(sheets) else 0
    target = rels.get(sheets[sheet][1], f"worksheets/sheet{sheet + 1}.xml").lstrip("/")
    member = target if target.startswith("xl/") else "xl/" + target
    rows, total, width = [], 0, 0
    for row in ET.fromstring(read(member)).iter(ns + "row"):
        total += 1
        if len(rows) > PREVIEW_ROWS:  # counted, not read: the preview holds the first rows only
            continue
        cells: list[str] = []
        for c in row.iter(ns + "c"):
            # `r` is optional: a cell without it is the next one of its row (it was read as A1, so a workbook
            # from a writer that leaves it out showed its first column only)
            idx = _col(c.get("r")) if c.get("r") else len(cells)
            if idx >= PREVIEW_COLS:  # a crafted reference (XFD1, ZZZZZZ1) must not grow anything
                width = PREVIEW_COLS
                continue
            while len(cells) < idx:
                cells.append("")
            v = c.find(ns + "v")
            t = c.get("t")
            if t == "s" and v is not None and (v.text or "").isdigit() and int(v.text) < len(strings):
                val = strings[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(ns + "t"))
            else:
                val = v.text if v is not None and v.text is not None else ""
            if len(cells) == idx:
                cells.append(val[:MAX_CELL_TEXT])
        width = max(width, len(cells))
        rows.append(cells)
    columns = rows[0] if rows else []
    return {
        "sheets": [n for n, _ in sheets],
        "sheet": sheet,
        "columns": columns,
        "rows": rows[1:],
        "rowCount": max(total - 1, 0),
        "colCount": width,
    }


def info(root: Path, tid: str, kind: str, name, sheet: int = 0) -> tuple[int, dict]:
    """Facts a viewer needs that the browser cannot read itself: PDF page count, archive listing, workbook cells."""
    try:
        from orch import safefile
    except ImportError:
        return 404, {}
    if kind not in KINDS or not isinstance(name, str) or not name or len(name) > MAX_NAME:
        return 404, {}
    ext = name.rsplit(".", 1)[-1].lower() if "." in name.rsplit("/", 1)[-1] else ""
    if ext not in ("pdf", "zip", "xlsx"):
        return 404, {}
    try:
        data = safefile.read_ticket_file(root, tid, kind, name, MAX_PHONE if ext == "pdf" else MAX_SHEET)
    except safefile.TooLarge:
        return 413, {"error": "too large"}
    if data is None:
        return 404, {}
    if ext == "pdf":
        return 200, {"pages": len(re.findall(rb"/Type\s*/Page(?![s\w])", data))}
    import io
    import zipfile

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        if ext == "zip":
            infos = [i for i in zf.infolist() if not i.is_dir()]
            return 200, {
                "entries": [{"name": i.filename[:200], "size": i.file_size} for i in infos[:200]],
                "count": len(infos),
            }
        return 200, _xlsx(zf, sheet)
    except Exception:  # noqa: BLE001  a broken archive or workbook (zip, XML) is a plain "cannot be shown", never a crash
        return 422, {"error": "unreadable"}
