"""The counts memory (ORCH-3589). `record counts` is a program of its own (Insights runs it), so the
in-process memory of read_run_for never helps it: it parsed every run file on every call (11.8 s at 4,400
runs). It keeps each run's summary (run_summary) in .orch/cache/record-counts.json (compressed JSON) and uses
it only while a plain look (record._quick) shows the run file exactly as it was when it was read clean:
same device, inode, size, change and modification time, no pending writes, and the record folders the same
ones. Any other run is read as before. The file is local
(.orch/cache/ is ignored), mode 0600, read without following a link, and any doubt about it (another orch,
a bad entry, a size over the cap) means it is not used. Who can write it can also write the run files; a
planted summary would change the counts without a "changed outside orch" alert, which is accepted for
usage counts. Not used on Windows (record._quick gives no answer there) nor for one ticket's counts.
"""

import contextlib
import json
import os
import stat
import time
import zlib
from pathlib import Path

_USED_KINDS = ("skill", "tool", "mcp", "key", "helper")  # cli_record._USED_KINDS (a test keeps them equal)
_V = 1
_MAX = 64 * 1024**2  # the file (compressed)
_MAX_JSON = 512 * 1024**2  # what it holds
_RESULTS = ("ok", "failed", "refused", "unknown")
_SETTLED_NS = 2 * 10**9  # a file changed in the last 2 s may change again within the same clock tick


def path(root: Path) -> Path:
    return Path(root) / ".orch" / "cache" / "record-counts.json"


_STAMP: list = []


def stamp() -> str | None:
    """Which orch made a summary: the code that reads and sums a run (record.py, cli_record.py, this file).
    Another orch (an update, a downgrade) starts the memory over. None (no memory) when that code cannot be
    read as files."""
    if not _STAMP:
        import hashlib

        h = hashlib.sha256(f"v{_V}".encode())
        here = Path(__file__).parent
        try:
            for name in ("record.py", "cli_record.py", "counts_memo.py"):
                h.update((here / name).read_bytes())
            _STAMP.append(h.hexdigest()[:32])
        except OSError:
            _STAMP.append(None)
    return _STAMP[0]


def _ours(info, *, folder: bool) -> bool:
    """A plain folder or file of this user that nobody else may write (no link: lstat or O_NOFOLLOW)."""
    kind = stat.S_ISDIR if folder else stat.S_ISREG
    owner = not hasattr(os, "geteuid") or info.st_uid == os.geteuid()
    return kind(info.st_mode) and owner and not info.st_mode & 0o022


def _folder_ok(root: Path) -> bool:
    try:
        return _ours(os.lstat(path(root).parent), folder=True)
    except OSError:
        return False


_FIELDS = ("kind", "name", "action", "source", "version", "result", "at")  # one use, kept as a row of these


def load(root: Path, dirs) -> dict:
    """The kept summaries {run: entry}, or {} when the file is missing or anything about it is off."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    if not _folder_ok(root):
        return {}
    try:
        fd = os.open(path(root), flags)
    except OSError:
        return {}
    try:
        st = os.fstat(fd)
        if not _ours(st, folder=False) or st.st_size > _MAX:
            return {}
        with os.fdopen(fd, "rb", closefd=False) as f:
            packed = f.read(_MAX + 1)
        unz = zlib.decompressobj()
        raw = unz.decompress(packed, _MAX_JSON)
        if unz.unconsumed_tail or not unz.eof:
            return {}  # cut off, or more than any memory orch writes
        data = json.loads(raw)
    except (OSError, ValueError, UnicodeError, RecursionError, zlib.error):
        return {}
    finally:
        os.close(fd)
    if (
        not isinstance(data, dict)
        or data.get("v") != _V
        or data.get("stamp") != stamp()
        or data.get("dirs") != json.loads(json.dumps(dirs))
        or not isinstance(data.get("runs"), dict)
    ):
        return {}
    return data["runs"]


def _str_or_none(value) -> bool:
    return value is None or isinstance(value, str)


def entry_ok(entry) -> bool:
    """One kept run: its file's identity and its summary (None = no line counts), every field checked."""
    if not isinstance(entry, dict) or set(entry) != {"id", "s"}:
        return False
    ident = entry["id"]
    if not (
        isinstance(ident, list)
        and len(ident) == 5
        and all(isinstance(x, int) and not isinstance(x, bool) for x in ident)
    ):
        return False
    s = entry["s"]
    if s is None:
        return True
    if not isinstance(s, dict) or set(s) != {"ticket", "first", "day", "sees", "harness", "partial", "uses"}:
        return False
    if not (
        isinstance(s["first"], str)
        and s["day"] == s["first"][:10]
        and _str_or_none(s["ticket"])
        and _str_or_none(s["harness"])
        and isinstance(s["partial"], bool)
        and (s["sees"] is None or (isinstance(s["sees"], list) and all(k in _USED_KINDS for k in s["sees"])))
        and isinstance(s["uses"], list)
    ):
        return False
    for u in s["uses"]:
        if not (
            isinstance(u, list)
            and len(u) == len(_FIELDS)
            and all(isinstance(u[i], str) for i in (0, 1, 3, 6))
            and _str_or_none(u[2])
            and _str_or_none(u[4])
            and u[5] in _RESULTS
        ):
            return False
    return True


def pack(summary: dict | None):
    """A run_summary as kept (each use a row of _FIELDS), or False when a use has other fields than those
    (that run is then not kept)."""
    if summary is None:
        return None
    if any(set(u) != set(_FIELDS) for u in summary["uses"]):
        return False
    return {**summary, "uses": [[u[k] for k in _FIELDS] for u in summary["uses"]]}


def uses(summary: dict) -> list[dict]:
    """The uses of a summary, kept (rows) or just read (dicts), as dicts."""
    return [dict(zip(_FIELDS, u, strict=True)) if isinstance(u, list) else dict(u) for u in summary["uses"]]


def save(root: Path, dirs, runs: dict) -> None:
    """Write the memory in one step (a new file renamed over the old one, never through a link). It is only a
    memory: when it cannot be written, counts answers the same, it is just as slow next time. Two counts at
    once: the last one written wins."""
    import tempfile

    target = path(root)
    raw = json.dumps({"v": _V, "stamp": stamp(), "dirs": dirs, "runs": runs}, separators=(",", ":")).encode()
    if len(raw) > _MAX_JSON:
        return
    data = zlib.compress(raw, 1)
    if len(data) > _MAX:
        return
    tmp = None
    try:
        if not target.parent.exists():
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not _folder_ok(root):
            return  # a link, another user's folder or one others may write: no memory
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")  # mode 0600
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
        tmp = None
    except OSError:
        pass
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def settled(ident) -> bool:
    now = time.time_ns()
    return now - ident[3] >= _SETTLED_NS and now - ident[4] >= _SETTLED_NS
