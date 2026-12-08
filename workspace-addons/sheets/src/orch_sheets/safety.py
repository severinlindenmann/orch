"""What keeps a person's .xlsx safe when orch writes it (ORCH-3170).

- parts(): the parts of a file the engine (IronCalc 0.9) would drop on save (ORCH-3169 report). A file with any of them
  is refused for writing, in plain words, before anything is touched. Reading still works when the engine can load it.
- fingerprint(): sha256 of the file bytes. orch keeps the fingerprint of its own last write; a different one means the
  file was changed outside orch (Excel, Numbers, a copy): that counts as a new local edit (a new revision) and the file is
  backed up again before orch writes over it.
- backup(): a copy in .orch/addons/sheets/backups/ before orch's first write to a file, and again after an outside edit.
- write_lock(): one writer across processes (the page server and the commands), on top of store's thread lock.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import os
import re
import shutil
import time
import zipfile
from pathlib import Path

BACKUPS = Path(".orch") / "addons" / "sheets" / "backups"  # inside store._state(root)
KEEP_BACKUPS = 10  # per sheet; the oldest go first
MAX_PART_BYTES = 64 * 1024 * 1024  # a sheet part larger than this is not scanned (zip bomb guard): refused

# Part name patterns (inside the zip) -> what the person calls it. Order = order in the refusal.
_PART_NAMES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^xl/charts/"), "charts"),
    (re.compile(r"^xl/media/"), "pictures or shapes"),
    (re.compile(r"^xl/(comments[^/]*\.xml|comments/|threadedComments/)"), "comments"),
    (re.compile(r"^xl/tables/"), "tables"),
    (re.compile(r"^xl/pivot(Tables|CacheDefinitions|Cache)/"), "pivot tables"),
    (re.compile(r"^xl/vbaProject\.bin$"), "macros"),
    (re.compile(r"^xl/externalLinks/"), "links to other files"),
    (re.compile(r"^xl/(slicers|slicerCaches|timelines|timelineCaches)/"), "slicers"),
]
# Things inside a sheet's own xml.
_SHEET_TAGS: list[tuple[bytes, str]] = [
    (b"<dataValidations", "dropdown lists (data validation)"),
    (b"dataValidations", "dropdown lists (data validation)"),  # the x14: extension form
    (b"sparklineGroups", "sparklines"),
    (b"<sheetProtection", "sheet protection"),
]
# Every worksheet part, whatever its file name (the workbook's relationships may point anywhere under worksheets/).
_SHEET_XML = re.compile(r"^xl/worksheets/[^/]+\.xml$")
# A drawing part also anchors charts and holds comment boxes (vml); only these tags in it are shapes or pictures.
_DRAWING_XML = re.compile(r"^xl/drawings/[^/]+\.xml$")
_SHAPE_TAGS = (b"<xdr:sp>", b"<xdr:sp ", b"<xdr:pic>", b"<xdr:pic ", b"<xdr:cxnSp")
NOT_XLSX = "it is not an Excel workbook (.xlsx)"
UNREADABLE = "parts orch cannot check"


class Unsafe(ValueError):
    """The file has parts orch would lose; the message says which, in plain words. A ValueError, so the page
    answers it as a refusal (400) with these words."""


def parts(source: Path | bytes) -> list[str]:
    """What orch would lose if it saved this file (a path or its bytes): plain words, no duplicates, in a fixed
    order. [] = safe. A part that cannot be read counts as unsafe (fails closed)."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source)
    except (OSError, zipfile.BadZipFile):
        return [NOT_XLSX]
    found: list[str] = []
    try:
        with zf:
            names = zf.namelist()
            for pattern, label in _PART_NAMES:
                if any(pattern.match(n) for n in names) and label not in found:
                    found.append(label)
            for info in zf.infolist():
                sheet, drawing = _SHEET_XML.match(info.filename), _DRAWING_XML.match(info.filename)
                if not (sheet or drawing):
                    continue
                if info.file_size > MAX_PART_BYTES:
                    return ["a sheet larger than orch can check"]
                data = zf.read(info)
                if drawing:
                    if any(t in data for t in _SHAPE_TAGS) and "pictures or shapes" not in found:
                        found.append("pictures or shapes")
                    continue
                for tag, label in _SHEET_TAGS:
                    if tag in data and label not in found:
                        found.append(label)
    except (OSError, zipfile.BadZipFile, EOFError, ValueError, NotImplementedError):
        return [UNREADABLE]
    order = [label for _, label in _PART_NAMES] + [label for _, label in _SHEET_TAGS]
    return sorted(found, key=order.index)


def describe(found: list[str]) -> str:
    return found[0] if len(found) == 1 else ", ".join(found[:-1]) + " and " + found[-1]


def refusal(path: Path, found: list[str]) -> str:
    if found == [NOT_XLSX]:
        return f"{path.name} is not an Excel workbook (.xlsx). orch only reads and writes .xlsx files."
    return (
        f"{path.name} has {describe(found)}, which orch would lose when it saves the file. "
        "Nothing was changed. Keep editing this file in Excel, or remove those parts there and try again."
    )


def check_writable(path: Path, data: bytes | None = None) -> None:
    """Refuse (Unsafe) a file orch must not write. `data` = the bytes already read (one snapshot)."""
    if path.suffix.lower() != ".xlsx":
        raise Unsafe(f"{path.name} is not an .xlsx file. orch only writes .xlsx files (no macros).")
    found = parts(data if data is not None else path)
    if found:
        raise Unsafe(refusal(path, found))


def fingerprint(source: Path | bytes) -> str:
    h = hashlib.sha256()
    if isinstance(source, bytes):
        h.update(source)
    else:
        with open(source, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    return "sha256:" + h.hexdigest()


_BACKUP_NAME = r"-(\d{8}-\d{6})-(\d{3,})\.xlsx"


def backup(root: Path, sid: str, data: Path | bytes, state: Path | None = None) -> str:
    """Keep a copy (a path or the bytes already read) in the backups folder; returns its workspace-relative path.
    Names sort by time and then by a counter, so the newest few are kept and the oldest go first."""
    folder = (state / "backups") if state is not None else Path(root) / BACKUPS
    folder.mkdir(mode=0o700, exist_ok=True) if state is not None else folder.mkdir(
        parents=True, exist_ok=True
    )
    if folder.is_symlink():
        raise OSError("The backups folder is a link; orch does not write there.")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    used = [
        int(m.group(2))
        for p in folder.glob(f"{sid}-{stamp}-*.xlsx")
        if (m := re.fullmatch(re.escape(sid) + _BACKUP_NAME, p.name))
    ]
    n = max(used, default=0) + 1  # after the highest, never a pruned gap: the newest always sorts last
    while (dest := folder / f"{sid}-{stamp}-{n:03d}.xlsx").exists():
        n += 1
    tmp = dest.with_name("." + dest.name + ".tmp")
    if isinstance(data, bytes):
        tmp.write_bytes(data)
    else:
        shutil.copyfile(data, tmp)
    os.replace(tmp, dest)
    mine = []
    for p in folder.glob(f"{sid}-*.xlsx"):
        m = re.fullmatch(re.escape(sid) + _BACKUP_NAME, p.name)
        if m:
            mine.append(((m.group(1), int(m.group(2))), p))
    for _, old in sorted(mine)[:-KEEP_BACKUPS]:
        with contextlib.suppress(OSError):
            old.unlink()
    return dest.relative_to(Path(root)).as_posix()


@contextlib.contextmanager
def write_lock(state: Path, timeout: float = 15.0):
    """One writer at a time across processes (the page and helpers), a lock file in the add-on's state folder
    (store._state: never a link). Waits up to `timeout` seconds."""
    folder = Path(state)
    with open(folder / "write.lock", "a+b") as f:
        deadline = time.monotonic() + timeout
        while True:
            try:
                _lock(f)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        "Another change to the sheets is still being saved. Try again in a moment."
                    )
                time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(f)


if os.name == "nt":  # pragma: no cover - CI runs Windows separately
    import msvcrt

    def _lock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
