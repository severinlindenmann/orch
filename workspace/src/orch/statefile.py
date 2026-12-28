"""Small JSON state files, one way for every add-on (ORCH-3851 A). Add-ons import this
instead of keeping their own copy of read / write / lock, so one fix reaches them all:

- `read_json`: a file saved by Windows Notepad (a byte order mark first) reads like any other; a
  missing, broken, too big or linked file gives the default, and a broken one adds one plain-words
  line to `notes`, so the caller can show it instead of silently starting over. On Windows a file that
  another writer is renaming into place is waited for, not reported broken.
- `write_json` / `write_text`: a new file next to the target, then a rename (R8.2: a reader never
  sees half a file). On Windows a reader holding the target open refuses the rename for a moment;
  that is waited out (`procs.replace`).
- `locked`: one writer at a time through a lock file that names its holder (pid, start time and a
  word of its own). A holder that died frees it at once; a live holder is never pushed out unless
  the caller gives an age limit; a holder removes only the lock it made itself.

Plain stdlib plus `orch.procs`; `orch.tickets` (the stale-lock judge) is imported only when a lock
is found held.
"""

from __future__ import annotations

import contextlib
import json
import os
import stat
import time
from pathlib import Path
from typing import Any

from orch import procs
from orch.errors import Refused

MAX_BYTES = 4 * 1024 * 1024
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_WINDOWS = os.name == "nt"
_DICT = object()  # default: a fresh {} per call (never one shared dict a caller could change)


class Busy(Exception):
    """The lock stayed held for the whole wait. str() is the caller's plain-words busy line."""


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or bool(getattr(os.lstat(p), "st_file_attributes", 0) & 0x400)  # a junction
    except OSError:
        return False


def read_json(
    path,
    default: Any = _DICT,
    *,
    kind: type | tuple | None = dict,
    notes: list[str] | None = None,
    max_bytes: int = MAX_BYTES,
) -> Any:
    """The JSON value in `path` (utf-8, a leading byte order mark is skipped). Missing: `default` ({} unless
    given). A link, anything that is no file (a pipe would wait for ever), a file over `max_bytes`, bytes
    that are not JSON or a value that is not of `kind` (dict unless given; None = any): `default`, and one
    line in `notes` (when given) that names the file and says what to do."""
    if default is _DICT:
        default = {}
    p = Path(path)

    def bad(why: str) -> Any:
        if notes is not None:
            notes.append(f"{p.name} could not be read ({why}); orch used an empty one. Fix or delete {p}.")
        return default

    try:
        if _is_link(p):
            return bad("it is a link")
        # Windows: a writer renaming a new file over this one makes open refuse for a moment; wait that out
        # (procs.FILE_BUSY_SECONDS) so a busy file is never reported as a broken one (ORCH-4343)
        flags = os.O_RDONLY | _NOFOLLOW | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = procs._wait_free(lambda: os.open(p, flags))
    except FileNotFoundError:
        return default
    except OSError as e:
        return bad(e.strerror or type(e).__name__)
    try:
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return bad("it is not a file")
            raw = f.read(max_bytes + 1)
    except OSError as e:
        return bad(e.strerror or type(e).__name__)
    if len(raw) > max_bytes:
        return bad("too big")
    try:
        value = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return bad("not valid JSON")
    if kind is not None and not isinstance(value, kind):
        return bad("not the expected shape")
    return value


def write_text(path, text: str, *, fsync: bool = False) -> None:
    """Replace `path` with `text` (utf-8, line ends as given) through a new file in the same folder.
    Raises the OSError when the file stays busy or the disk refuses."""
    procs.write_text_atomic(path, text, fsync=fsync)


def write_json(path, data: Any, *, indent: int | None = 2, fsync: bool = False) -> None:
    """`data` as JSON (utf-8, other letters kept as they are) through `write_text`."""
    write_text(path, json.dumps(data, indent=indent, ensure_ascii=False) + "\n", fsync=fsync)


GONE = "This workspace folder was moved or removed, so nothing was written in its old place."


def make_folder(root, folder) -> Path:
    """Make `folder` below `<root>/.orch`, one level at a time and never `.orch` itself. A background process
    whose workspace was moved away would else bring the old folder back, and then the moved one counts as a
    copy of it and `orch workspace move-here` is refused."""
    base = Path(root).absolute() / ".orch"
    at = base
    try:
        for part in Path(folder).absolute().relative_to(base).parts:
            at /= part
            at.mkdir(exist_ok=True)
    except FileNotFoundError:
        raise Refused(GONE) from None
    return at


def replace(src, dst) -> None:
    """os.replace that waits out a reader holding `dst` open (Windows only)."""
    procs.replace(src, dst)


@contextlib.contextmanager
def locked(
    path,
    *,
    wait: float = 5.0,
    busy: str = "Another change is being saved. Try again in a moment.",
    stale_after: float | None = None,
    error: type[Exception] = Busy,
):
    """Hold the lock file `path` (made with O_EXCL, any OS) for the `with` block. Not reentrant. It
    holds its holder's token; it is taken over only when that holder is verifiably gone, or (with
    `stale_after`) when it is older than that many seconds. Raises `error(busy)` after `wait` seconds."""
    lock = Path(path)
    lock.parent.mkdir(parents=True, exist_ok=True)
    if _is_link(lock):
        raise error(f"{lock} is a link; orch will not use it. Remove it and try again.")
    token = procs.lock_token()
    looked: dict[str, float] = {}
    end = time.monotonic() + wait
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _NOFOLLOW, 0o600)
            try:
                os.write(fd, token)
            except OSError:  # a full disk: no lock without a name stays behind
                os.close(fd)
                with contextlib.suppress(OSError):
                    procs.unlink(lock)
                raise
            os.close(fd)
            break
        except PermissionError:
            # Windows: a lock another holder is deleting right now ("delete pending") refuses with EACCES
            if not _WINDOWS:
                raise
            if time.monotonic() > end:
                raise error(busy) from None
        except FileExistsError:
            if _stale(lock, stale_after, looked):
                continue
            if time.monotonic() > end:
                raise error(busy) from None
        time.sleep(0.02)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            if lock.read_bytes() == token:
                procs.unlink(lock)


def _stale(lock: Path, stale_after: float | None, looked: dict[str, float]) -> bool:
    """True when this call removed a lock whose holder is gone (or, with stale_after, too old)."""
    from orch import tickets

    if not tickets.left_behind(lock, float("inf") if stale_after is None else stale_after, looked):
        with contextlib.suppress(OSError):  # a lock with no name yet (its maker died between open and write)
            if lock.stat().st_size == 0 and time.time() - lock.stat().st_mtime > tickets.NAMELESS_STALE:
                return tickets.break_stale(lock, after=stale_after)
        return False
    return tickets.break_stale(lock, after=stale_after)
