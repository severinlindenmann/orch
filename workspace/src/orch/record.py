"""Private, hidden activity records and explicit retention.

All path I/O is confined to the core below. Windows re-lstat narrows but cannot
close the path replacement race; POSIX walks use pinned directory descriptors.
"""

import errno
import hashlib
import json
import os
import re
import stat
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Generic, Literal, TypeVar

from jsonschema import Draft202012Validator, FormatChecker

from orch import hider as hiding
from orch.collect_execjson import _hash, detail_name
from orch.errors import Refused
from orch.hider import Hider, NoHiderError
from orch.phone_view import redact
from orch.record_files import MAX_INPUT, file_ok

_OFF = "Recording is off until key hiding is ready."
# The one place for the plain words about records made before orch checked them (Focus and the phone show it).
UNCHECKED_TEXT = "These records were made before orch checked them."
_INVALID = "This record entry is not valid."
_RUN = r"r_[a-z0-9_]{6,32}"
_FILE = r"[0-9a-f]{32}"
_PART = r"[A-Za-z0-9_.-]{1,80}"
_MAX_FILES = 8
TAMPER_REASONS = (
    "link",
    "reparse",
    "hardlink",
    "foreign_owner",
    "not_regular",
    "not_dir",
    "swapped",
    "content",
    "removed",
    "unverified",
    "old_key",
)
_MESSAGES = {
    "tampered": (
        "Some records of this run were changed outside orch. "
        "To be safe, orch does not show them. Nothing was deleted."
    ),
    "content": (
        "Some records of this run were changed outside orch. "
        "To be safe, orch does not show them. Nothing was deleted."
    ),
    "removed": "Some records of this run were removed outside orch.",
    "unverified": "orch cannot check these records, so it does not show them.",
    "old_key": (
        "These records were made before orch's protection was reset. "
        "orch cannot check them any more, so it does not show them."
    ),
    "unchecked": UNCHECKED_TEXT,
    "swapped_detail": "Details changed outside orch.",
    "io": "The records of this run cannot be read right now. Try again later.",
    "missing": "There are no records for this run.",
    "pending": "Some records of this run are waiting to be written.",
    "torn": "The last entry of this job was cut off.",
}


class RecordRefused(Refused):
    code = "refused"

    def __init__(self, message=_INVALID, *, reason=None):
        super().__init__(message)
        self.reason = reason
        self.alert = None


class RecordInvalid(RecordRefused):
    code = "invalid"


class RecordOff(RecordRefused):
    code = "refused"


class RecordFull(RecordRefused):
    code = "cap"


class RecordBusy(RecordRefused):
    code = "busy"


class RecordUnavailable(RecordRefused):
    code = "not_available"

    def __init__(self, reason="io"):
        super().__init__(_MESSAGES[reason], reason=reason)


class RecordTampered(RecordRefused):
    code = "tampered"

    def __init__(self, reason, message=None):
        super().__init__(message or _MESSAGES.get(reason, _MESSAGES["tampered"]), reason=reason)


T = TypeVar("T")
Status = Literal["ok", "unavailable", "tampered"]


@dataclass(frozen=True)
class ReadResult(Generic[T]):
    status: Status
    value: T | None = None
    reason: str | None = None
    message: str | None = None
    changed: int = 0  # lines of the run that are not genuine (planted, edited, replayed, no auth)
    removed: int = 0  # genuine lines that are gone
    unchecked: int = 0  # lines made before orch checked them (never counted as orch-checked)
    rejected: int = 0  # of `changed`: spool entries refused (they never keep a finished run from retention)
    legacy: bool = False  # the whole run is such (no sealed line, no chain head)
    pending: int = 0
    alert: dict | None = None

    def unwrap(self) -> T:
        if self.status != "ok":
            error = (
                RecordTampered(self.reason, self.message)
                if self.status == "tampered"
                else RecordUnavailable(self.reason)
            )
            error.alert = self.alert
            raise error
        return self.value

    @classmethod
    def from_error(cls, error, workspace, target, run=None, seen_by="reader"):
        alert = None
        if isinstance(error, RecordTampered):
            alert = _alert(workspace, target=target, run=run, reason=error.reason, seen_by=seen_by)
            error.alert = alert
        return cls(
            "tampered" if isinstance(error, RecordTampered) else "unavailable",
            reason=error.reason,
            message=str(error),
            alert=alert,
        )


RunRead = ReadResult[list[dict]]


def record_dir(workspace: Path) -> Path:
    return Path(workspace) / ".orch" / "record"


def registered_writer(workspace: Path) -> "RecordWriter":
    try:
        return RecordWriter(workspace, hider=hiding.current_hider())
    except NoHiderError:
        raise RecordOff(_OFF) from None


def _name(value: Any, pattern: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise RecordInvalid(_INVALID)
    return value


# I/O core. Only this section uses filesystem operations, including fd operations.
# os.replace uses rename's dir_fd implementation but is absent from supports_dir_fd
# on some Python builds; os.rename is the corresponding capability probe.
def _io_setup():
    try:
        import fcntl
    except ImportError:
        fcntl = None
    try:
        import msvcrt
    except ImportError:
        msvcrt = None
    return (
        os.name == "posix"
        and {os.open, os.mkdir, os.unlink, os.rmdir, os.rename, os.stat} <= os.supports_dir_fd
        and os.scandir in os.supports_fd,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0),
        getattr(os, "O_NOFOLLOW", 0),
        fcntl,
        msvcrt,
    )


_FD, _DIR, _NOFOLLOW, _FCNTL, _MSVCRT = _io_setup()
_REPARSE = 0x400
_SURROGATE = 0x20000000
_LOCK_WAIT = 30.0


def _io_error(error):
    if error.errno in (errno.ELOOP, errno.EMLINK):
        return RecordTampered("link")
    if error.errno == errno.ENOTDIR:
        return RecordTampered("not_dir")
    if error.errno in (errno.ENXIO, errno.EISDIR, errno.EWOULDBLOCK):
        return RecordTampered("not_regular")
    return RecordUnavailable("missing" if error.errno == errno.ENOENT else "io")


@contextmanager
def _io(target=None):
    try:
        yield
    except (RecordTampered, RecordUnavailable) as error:
        if target is not None and not hasattr(error, "target"):
            error.target = target
        raise
    except OSError as error:
        converted = _io_error(error)
        if target is not None:
            converted.target = target
        raise converted from None


def _parts(rel):
    if not isinstance(rel, tuple):
        raise RecordInvalid()
    for part in rel:
        _name(part, _PART)
        if part in (".", ".."):
            raise RecordInvalid()


def _check_info(info, *, want_dir=False, owner=True):
    if want_dir:
        if not stat.S_ISDIR(info.st_mode):
            raise RecordTampered("not_dir")
    else:
        if not stat.S_ISREG(info.st_mode):
            raise RecordTampered("not_regular")
        if info.st_nlink == 0:
            raise RecordUnavailable("missing")
        if info.st_nlink != 1:
            raise RecordTampered("hardlink")
    if owner and os.name == "posix" and info.st_uid != os.geteuid():
        raise RecordTampered("foreign_owner")


def _check_fd(fd, *, want_dir=False):
    with _io():
        _check_info(os.fstat(fd), want_dir=want_dir)


def _reparse(info):
    tag = getattr(info, "st_reparse_tag", None)
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE) and (tag is None or bool(tag & _SURROGATE))


def _path_info(path, *, want_dir=False):
    info = os.lstat(path)
    if _reparse(info):
        raise RecordTampered("reparse")
    if stat.S_ISLNK(info.st_mode):
        raise RecordTampered("link")
    _check_info(info, want_dir=want_dir)
    return info


@dataclass
class _Dir:
    fd: int | None
    path: Path
    walked: list


@contextmanager
def _walk(ws, rel_dir, *, create=False):
    _parts(rel_dir)
    fd = None
    with _io():
        try:
            if _FD:
                fd = os.open(ws, _DIR)
            path, walked = Path(ws), []
            for part in (".orch", "record", *rel_dir):
                made = False
                if create:
                    try:
                        os.mkdir(part if _FD else path / part, 0o700, **({"dir_fd": fd} if _FD else {}))
                        made = True
                    except FileExistsError:
                        pass
                path = path / part
                if _FD:
                    # lstat only classifies a failed O_DIRECTORY open; never authorizes it.
                    try:
                        child = os.open(part, _DIR | _NOFOLLOW, dir_fd=fd)
                    except NotADirectoryError:
                        if stat.S_ISLNK(os.stat(part, dir_fd=fd, follow_symlinks=False).st_mode):
                            raise RecordTampered("link") from None
                        raise
                    os.close(fd)
                    fd = child
                    _check_fd(fd, want_dir=True)
                    if made and hasattr(os, "fchmod"):
                        os.fchmod(fd, 0o700)
                else:
                    info = _path_info(path, want_dir=True)
                    walked.append((path, info))
            yield _Dir(fd, path, walked)
        finally:
            if fd is not None:
                os.close(fd)


def _verify_walk(directory):
    for path, before in directory.walked:
        after = os.lstat(path)
        if (
            _reparse(after)
            or stat.S_ISLNK(after.st_mode)
            or (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
        ):
            raise RecordTampered("swapped")


def _open(ws, rel, mode, *, create_dirs=False, _directory=None):
    _parts(rel)
    flags = {
        "lock": os.O_RDWR,
        "read": os.O_RDONLY,
        "append": os.O_WRONLY | os.O_APPEND | os.O_CREAT,
        "create_excl": os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        "read_append": os.O_RDWR | os.O_APPEND | os.O_CREAT,
    }[mode]
    flags |= _NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
    target = (
        "lock"
        if rel[-1].endswith(".lock")
        else "meta"
        if rel == ("meta.json",)
        else {
            "runs": "run",
            "detail": "detail",
            "alerts": "alerts",
        }.get(rel[0], "folder")
    )
    walk = nullcontext(_directory) if _directory is not None else _walk(ws, rel[:-1], create=create_dirs)
    with _io(target), walk as directory:
        fd = None
        try:
            if not _FD:
                try:
                    _path_info(directory.path / rel[-1])
                except FileNotFoundError:
                    pass
            try:
                fd = os.open(
                    rel[-1] if _FD else directory.path / rel[-1],
                    flags,
                    0o600,
                    **({"dir_fd": directory.fd} if _FD else {}),
                )
            except FileExistsError:
                if mode == "create_excl":
                    return None
                raise
            _check_fd(fd)
            if not _FD:
                after = os.lstat(directory.path / rel[-1])
                before = os.fstat(fd)
                if _reparse(after) or (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino):
                    raise RecordTampered("swapped")
                _verify_walk(directory)
            if mode != "read" and hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            result, fd = fd, None
            return result
        finally:
            if fd is not None:
                if mode == "create_excl" and rel[-1].endswith(".lock"):
                    _release_lock(ws, rel, fd, _directory=directory)
                else:
                    os.close(fd)


def _close(fd):
    with _io():
        os.close(fd)


def _read_bytes(fd):
    with _io():
        os.lseek(fd, 0, os.SEEK_SET)
        chunks = []
        while chunk := os.read(fd, 65536):
            chunks.append(chunk)
        return b"".join(chunks)


def _read_capped(fd, limit):
    """The bytes of an open regular file, or None when it is larger than `limit`: the size is taken from the
    SAME fd, before anything is read, and no more than limit + 1 bytes are ever read."""
    with _io():
        if os.fstat(fd).st_size > limit:
            return None
        os.lseek(fd, 0, os.SEEK_SET)
        chunks, total = [], 0
        while total <= limit and (chunk := os.read(fd, min(65536, limit + 1 - total))):
            chunks.append(chunk)
            total += len(chunk)
        return None if total > limit else b"".join(chunks)


def _write(fd, payload):
    with _io():
        if os.write(fd, payload) != len(payload):
            raise RecordUnavailable("io")


def _entries(ws, rel_dir):
    with _walk(ws, rel_dir) as directory:
        with os.scandir(directory.fd if _FD else directory.path) as entries:
            return [entry.name for entry in entries]


def _unlink(ws, rel, *, expected=None):
    _parts(rel)
    try:
        with _walk(ws, rel[:-1]) as directory:
            name = rel[-1] if _FD else directory.path / rel[-1]
            kw = {"dir_fd": directory.fd} if _FD else {}
            if expected is not None:
                current = os.stat(name, follow_symlinks=False, **kw)
                before = expected if isinstance(expected, os.stat_result) else os.fstat(expected)
                if (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino):
                    return False
            os.unlink(name, **kw)
            return True
    except RecordUnavailable as error:
        if error.reason != "missing":
            raise
        return False


def _write_new(ws, rel, payload, *, expected=None):
    temporary = (*rel[:-1], "tmp_" + uuid.uuid4().hex)
    with _walk(ws, rel[:-1], create=True) as directory:
        # Keep the same parent descriptor through creation and publication.
        name = temporary[-1] if _FD else directory.path / temporary[-1]
        kw = {"dir_fd": directory.fd} if _FD else {}
        fd = _open(ws, temporary, "create_excl", _directory=directory)
        if fd is None:
            raise RecordUnavailable("io")
        try:
            _check_fd(fd)
            _write(fd, payload)
            with _io():
                os.fsync(fd)
            if not _FD:  # Windows cannot rename a file that is still open
                done, fd = fd, None
                os.close(done)
            _verify_walk(directory)
            if expected is not None:
                # the file we read through `expected` must still be the one at this name (no swap in between)
                with _io():
                    current = os.stat(
                        rel[-1] if _FD else directory.path / rel[-1], follow_symlinks=False, **kw
                    )
                    before = expected if isinstance(expected, os.stat_result) else os.fstat(expected)
                if (current.st_dev, current.st_ino, current.st_nlink) != (
                    before.st_dev,
                    before.st_ino,
                    before.st_nlink,
                ):
                    raise RecordTampered("swapped")
            try:
                existing = _open(ws, rel, "read", _directory=directory)
            except RecordUnavailable as error:
                if error.reason != "missing":
                    raise
            else:
                _close(existing)
            # temp file + rename: a reader sees the old file or the new one, never a half-written one; a
            # failed rename leaves the old file as it was (a RecordUnavailable: the caller marks detail_lost)
            with _io():
                os.replace(
                    name,
                    rel[-1] if _FD else directory.path / rel[-1],
                    **({"src_dir_fd": directory.fd, "dst_dir_fd": directory.fd} if _FD else {}),
                )
            if _FD:
                with _io():
                    os.fsync(directory.fd)
        finally:
            if fd is not None:
                os.close(fd)
            try:
                os.unlink(name, **kw)
            except FileNotFoundError:
                pass
    return True


_MAX_DEPTH = 8  # no folder tree of orch's own is deeper; a planted deeper one is refused, never walked


def _size(ws, rel):
    if len(rel) > _MAX_DEPTH:
        raise RecordTampered("not_dir")
    try:
        try:
            fd = _open(ws, rel, "read")
        except RecordTampered as error:
            if error.reason != "not_regular":
                raise
            try:
                names = _entries(ws, rel)
            except RecordTampered as folder_error:
                if folder_error.reason == "not_dir":
                    raise error from None
                raise
            return sum(_size(ws, (*rel, name)) for name in names)
        try:
            with _io():
                return os.fstat(fd).st_size
        finally:
            _close(fd)
    except RecordUnavailable as error:
        if error.reason != "missing":
            raise
        return 0


def _tree_size(ws, rel, skip=()):
    """Bytes of the files under record/<rel>/, for showing a size: one listing per folder and one lstat per
    file, no file is opened (ORCH-6427: opening hundreds of thousands took minutes). The same things as in
    `_size` count as changed outside orch. `skip`: entries of this folder that are not looked at."""
    if len(rel) >= _MAX_DEPTH:
        raise RecordTampered("not_dir")
    total, folders = 0, []
    try:
        with _walk(ws, rel) as directory:
            with _io(), os.scandir(directory.fd if _FD else directory.path) as entries:
                for entry in entries:
                    if entry.name in skip:
                        continue
                    _parts((entry.name,))
                    try:
                        # Windows: a listing entry has no link count, only a new lstat does
                        info = entry.stat(follow_symlinks=False) if _FD else os.lstat(entry.path)
                        if _reparse(info):
                            raise RecordTampered("reparse")
                        if stat.S_ISLNK(info.st_mode):
                            raise RecordTampered("link")
                        folder = stat.S_ISDIR(info.st_mode)
                        _check_info(info, want_dir=folder)
                    except FileNotFoundError:
                        continue  # gone while we looked
                    except RecordUnavailable as error:
                        if error.reason != "missing":
                            raise
                        continue
                    if folder:
                        folders.append(entry.name)
                    else:
                        total += info.st_size
    except RecordUnavailable as error:
        if error.reason != "missing":
            raise
        return 0
    return total + sum(_tree_size(ws, (*rel, name)) for name in folders)


def _written_before(ws, rel_dir, before):
    """Names in record/<rel_dir>/ last written before that time: one lstat each, no file is opened."""
    limit, found = before.timestamp(), []
    try:
        with _walk(ws, rel_dir) as directory:
            with _io(), os.scandir(directory.fd if _FD else directory.path) as entries:
                for entry in entries:
                    try:
                        if entry.stat(follow_symlinks=False).st_mtime < limit:
                            found.append(entry.name)
                    except FileNotFoundError:
                        continue  # gone while we looked
    except RecordUnavailable as error:
        if error.reason != "missing":
            raise
    return found


def _rmtree(ws, rel):
    # Preflight the entire tree before deleting anything; directory links refuse. Never used on pending/
    # (spool entries are flat files: see RecordWriter._reject).
    _size(ws, rel)
    try:
        names = _entries(ws, rel)
    except RecordUnavailable as error:
        if error.reason != "missing":
            raise
        return
    except RecordTampered as error:
        if error.reason != "not_dir":
            raise
        _unlink(ws, rel)
        return
    for name in names:
        _rmtree(ws, (*rel, name))
    with _walk(ws, rel[:-1]) as directory:
        os.rmdir(rel[-1] if _FD else directory.path / rel[-1], **({"dir_fd": directory.fd} if _FD else {}))


def _file_size(ws, rel):
    """The size of ONE regular file (flat: anything else, a folder included, is refused as not_regular and
    never walked). For spool entries."""
    fd = _open(ws, rel, "read")
    try:
        with _io():
            return os.fstat(fd).st_size
    finally:
        _close(fd)


def _flat_size(ws, name):
    """Bytes of the direct entries of record/<name>/ and of record/<name>/<run>/ (one level each), by lstat:
    a planted tree below is never walked. At most _SIZE_ENTRIES_MAX entries are counted (a flood is cheap)."""
    total = counted = 0
    try:
        for run in _entries(ws, (name,))[:_SIZE_ENTRIES_MAX]:
            counted += 1
            try:
                for n in _entries(ws, (name, run))[: max(0, _SIZE_ENTRIES_MAX - counted)]:
                    counted += 1
                    total += _one_size(ws, (name, run, n))
            except (RecordTampered, RecordUnavailable):
                continue  # not a folder of ours: not counted, not walked
            if counted >= _SIZE_ENTRIES_MAX:
                break
    except (RecordTampered, RecordUnavailable):
        return 0
    return total


_SIZE_ENTRIES_MAX = 10000


def _one_size(ws, rel):
    """The size of one entry by lstat, a folder or special file counted as 0."""
    with _walk(ws, rel[:-1]) as directory:
        kw = {"dir_fd": directory.fd} if _FD else {}
        info = os.stat(rel[-1] if _FD else directory.path / rel[-1], follow_symlinks=False, **kw)
    return info.st_size if stat.S_ISREG(info.st_mode) else 0


def _rename_aside(ws, rel, run, *, inside=False):
    """Move one entry (of any kind, a link is not followed) out of the spool, atomically, under a name orch
    makes: into quarantine/<run>/ (a folder only orch writes), or with `inside` within its own folder under a
    name the spool never matches (`.rejected_...`: the scan tells it, it is never counted or drained). No
    recursion, nothing is deleted."""
    _parts(rel)
    if inside:
        with _walk(ws, rel[:-1]) as source:
            kw = {"src_dir_fd": source.fd, "dst_dir_fd": source.fd} if _FD else {}
            src = rel[-1] if _FD else source.path / rel[-1]
            aside = ".rejected_" + uuid.uuid4().hex
            with _io():
                os.rename(src, aside if _FD else source.path / aside, **kw)
        return
    aside = "q_" + uuid.uuid4().hex
    with _walk(ws, ("quarantine", run), create=True) as target, _walk(ws, rel[:-1]) as source:
        kw = {"src_dir_fd": source.fd, "dst_dir_fd": target.fd} if _FD else {}
        src = rel[-1] if _FD else source.path / rel[-1]
        dst = aside if _FD else target.path / aside
        with _io():
            os.rename(src, dst, **kw)


def _rmdir_empty(ws, rel):
    """Remove the folder only if it is empty, in ONE step: rmdir itself fails on a folder that is not empty,
    so a file another writer created in between is never removed with it (no check-then-delete). True when
    it went; False when it is not empty or already gone."""
    _parts(rel)
    try:
        with _walk(ws, rel[:-1]) as directory:
            try:
                os.rmdir(
                    rel[-1] if _FD else directory.path / rel[-1], **({"dir_fd": directory.fd} if _FD else {})
                )
            except OSError as error:
                if error.errno in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT):
                    return False
                raise
            return True
    except RecordUnavailable as error:
        if error.reason != "missing":
            raise
        return False


def _try_lock(fd):
    with _io():
        try:
            if _FCNTL is not None:
                _FCNTL.flock(fd, _FCNTL.LOCK_EX | _FCNTL.LOCK_NB)
            elif _MSVCRT is not None:
                os.lseek(fd, 0, os.SEEK_SET)
                _MSVCRT.locking(fd, _MSVCRT.LK_NBLCK, 1)
            return True
        except OSError as error:
            if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                return False
            if error.errno in (errno.EOPNOTSUPP, errno.ENOTSUP, errno.ENOLCK):
                return None  # This lock uses mtime and identity instead.
            raise


def _lock_check(ws, rel, fd, *, fallback=False):
    with _io("lock"), _walk(ws, rel[:-1]) as directory:
        current = os.stat(
            rel[-1] if _FD else directory.path / rel[-1],
            follow_symlinks=False,
            **({"dir_fd": directory.fd} if _FD else {}),
        )
        before = os.fstat(fd)
        if (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino):
            raise RecordTampered("swapped")
        if fallback or (_FCNTL is None and _MSVCRT is None):
            _touch(fd)


def _touch(fd):
    """Set the open file's mtime to now (the fallback lock's mark that its writer lives). Windows has no utime
    on an fd: the time is set through the same handle (SetFileTime), never by the path, which could name
    another file."""
    if os.utime in os.supports_fd:
        os.utime(fd)
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes

    now = int(time.time() * 10_000_000) + 116_444_736_000_000_000  # 100 ns steps since 1601
    stamp = wintypes.FILETIME(now & 0xFFFFFFFF, now >> 32)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.SetFileTime.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    k32.SetFileTime.restype = wintypes.BOOL
    if not k32.SetFileTime(msvcrt.get_osfhandle(fd), None, None, ctypes.byref(stamp)):
        raise ctypes.WinError(ctypes.get_last_error())


def _release_lock(ws, rel, fd, *, _directory=None):
    try:
        before = os.fstat(fd)
        if os.name == "nt":
            # Windows handles lack FILE_SHARE_DELETE: capture identity, then close.
            _close(fd)
            fd = None
        walk = nullcontext(_directory) if _directory is not None else _walk(ws, rel[:-1])
        with _io("lock"), walk as directory:
            name = rel[-1] if _FD else directory.path / rel[-1]
            kw = {"dir_fd": directory.fd} if _FD else {}
            # Windows: a waiting writer that has the lock file open for a moment blocks the delete; try again
            for attempt in range(200 if os.name == "nt" else 1):
                try:
                    current = os.stat(name, follow_symlinks=False, **kw)
                    if (current.st_dev, current.st_ino) == (before.st_dev, before.st_ino):
                        os.unlink(name, **kw)
                except FileNotFoundError:
                    pass
                except PermissionError:
                    if attempt == 199 or os.name != "nt":
                        raise
                    time.sleep(0.01)
                    continue
                break
    finally:
        if fd is not None:
            _close(fd)


@contextmanager
def _lock(ws, run, wait=None):
    rel = ("runs", f"{run}.lock")
    deadline = time.monotonic() + (_LOCK_WAIT if wait is None else wait)
    while True:
        try:
            fd = _open(ws, rel, "create_excl", create_dirs=True)
        except RecordUnavailable as error:
            if os.name != "nt" or error.reason not in ("io", "missing"):
                raise
            # Windows answers "access denied" for a lock file another writer is deleting right now, or (the
            # pre-open lstat) shows it with no links left: either way it is gone in a moment, so try again
            if time.monotonic() >= deadline:
                raise RecordBusy("The record is busy.") from None
            time.sleep(0.005)
            continue
        if fd is not None:
            try:
                locked = _try_lock(fd)
                if locked is not False:
                    try:
                        _lock_check(ws, rel, fd, fallback=locked is None)
                    except RecordTampered as error:
                        if error.reason != "swapped":
                            raise
                    else:
                        yield lambda fd=fd, locked=locked: _lock_check(ws, rel, fd, fallback=locked is None)
                        return
            finally:
                _release_lock(ws, rel, fd)
        else:
            try:
                old = _open(ws, rel, "lock")
            except RecordUnavailable as error:
                if error.reason == "missing":
                    continue
                if os.name == "nt" and error.reason == "io":
                    # Windows answers "access denied" for a lock file another writer is deleting right now
                    if time.monotonic() >= deadline:
                        raise RecordBusy("The record is busy.") from None
                    time.sleep(0.005)
                    continue
                raise
            try:
                with _io():
                    stale = time.time() - os.fstat(old).st_mtime > 30
                # A live kernel lock wins over age. Keep it until unlink completes.
                if stale and _try_lock(old) is not False:
                    closing, old = old, None
                    _release_lock(ws, rel, closing)
            finally:
                if old is not None:
                    _close(old)
        if time.monotonic() >= deadline:
            raise RecordBusy("The record is busy.")
        time.sleep(0.005)


# Record logic: only calls the I/O core above.
def _json(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _hidden_line(hider, obj) -> bytes:
    """The compact JSON of `obj`, refused when a form of a hidden value is in the serialized text or in any
    decoded string or key (a reader json-decodes, so escaped bytes alone prove nothing)."""
    line = _json(obj)
    if hider.hide_text(line) != line or hider.leaks(obj):
        raise RecordInvalid("This record cannot be hidden safely.")
    return line.encode("utf-8")


def problem_message(reason):
    """The plain words for a read problem (one place for every screen)."""
    return _MESSAGES[reason]


def alert_content(workspace, run):
    """Leave one integrity alert for a run file whose content disagrees with what the writer guarantees."""
    return _alert(workspace, target="run", run=run, reason="content", seen_by="writer")


def _validate(event, *, detail=False):
    if not (_DETAIL_VALIDATOR if detail else _VALIDATOR).is_valid(event):
        raise RecordInvalid()


def _generic(obj):
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, list):
        return [_generic(x) for x in obj]
    if isinstance(obj, dict):
        return {redact(k): _generic(v) for k, v in obj.items()}
    return obj


def _key(event):
    via = event["via"]
    return (
        event["run"],
        event["id"],
        event["kind"],
        event["outcome"] is not None,
        "hl" if via in ("hook", "log") else via,
    )


def _provisional(event):
    """A hook's finished line that does not know how the call ended (`ok: null`; the hook entry writes every
    finished step this way unless it claims a failure, hook_outcome)."""
    return event["via"] == "hook" and event["outcome"] is not None and event["outcome"]["ok"] is None


def _agree(old, event):
    """The hook line `old` of a call says what the log line `event` of that call says: what was used, the
    text, the files, and (when both are finished and the hook's is not provisional) `ok` and `error`; a hook's
    fixed failure code (HOOK_ERRORS) is never the log's text, so against it only `ok` counts."""
    if any(old.get(k) != event.get(k) for k in ("used", "text")) or (old.get("files") or []) != (
        event.get("files") or []
    ):
        return False
    if old["outcome"] is None or event["outcome"] is None or _provisional(old):
        return True
    keys = ("ok",) if old["outcome"]["error"] in HOOK_ERRORS else ("ok", "error")
    return all(old["outcome"][k] == event["outcome"][k] for k in keys)


def _replaces(old, event):
    """`event` (a log line) replaces `old` (the hook line of the same key) in the reader's view."""
    return event["via"] == "log" and old["via"] == "hook" and _key(old) == _key(event) and _agree(old, event)


def _same_call(old, event):
    """Lines of one call (run, id, kind), started or finished."""
    return all(old[k] == event[k] for k in ("run", "id", "kind"))


def _decision(previous, event):
    """Keep `event`? Hook lines come from inside the agent's trust boundary, so for one key (started or
    finished alike) the log line wins: it replaces the hook line, and a hook line after any log line of that
    call (started or finished) is dropped. When a log line disagrees with any hook line of its call (a hook
    end against the log's started line too), both are kept and the log line carries `conflict: true` (the
    log line is the one to believe). Repeats of one origin keep the first."""
    matching = [old for old in previous if _key(old) == _key(event)]
    if any(old["via"] == event["via"] for old in matching):
        return False
    call = [old for old in previous if old["via"] in ("hook", "log") and _same_call(old, event)]
    if event["via"] == "hook" and any(old["via"] == "log" for old in call):
        return False  # the log already has this call
    if event["via"] == "log" and any(old["via"] == "hook" and not _agree(old, event) for old in call):
        event["conflict"] = True
    return True


def _shown(events):
    """The lines a reader keeps, in file order: `_decision` against the lines kept so far, a kept log line
    replacing the hook lines it `_replaces`. Indexed by key and by call (each holds a few lines: one per
    origin), so a long run is not rescanned for every line; the result is the one of that rescan."""
    events = list(events)  # read twice when the fallback runs: never a one-shot iterator
    try:
        return _shown_indexed(events)
    except TypeError:  # an unhashable key part: the plain rescan decides
        kept = []
        for event in events:
            if _decision(kept, event):
                kept = [old for old in kept if not _replaces(old, event)] + [event]
        return kept


def _shown_indexed(events):
    order = {}  # insertion number -> line, the kept lines in file order (a replacement goes to the end)
    by_key = {}  # _key -> [(number, line)] kept
    by_call = {}  # (run, id, kind) -> [(number, line)] kept hook and log lines
    for number, event in enumerate(events):
        key = _key(event)
        matching = by_key[key] if key in by_key else []
        if any(old["via"] == event["via"] for _, old in matching):
            continue
        call_id = (event["run"], event["id"], event["kind"])
        call = by_call[call_id] if call_id in by_call else []
        if event["via"] == "hook" and any(old["via"] == "log" for _, old in call):
            continue
        if event["via"] == "log" and any(old["via"] == "hook" and not _agree(old, event) for _, old in call):
            event["conflict"] = True
        gone = {n for n, old in matching if _replaces(old, event)}
        for n in gone:
            del order[n]
        order[number] = event
        by_key[key] = [*(entry for entry in matching if entry[0] not in gone), (number, event)]
        if event["via"] in ("hook", "log"):
            by_call[call_id] = [*(entry for entry in call if entry[0] not in gone), (number, event)]
        elif gone:
            by_call[call_id] = [entry for entry in call if entry[0] not in gone]
    return [order[n] for n in order]


def _dedupe(events, run):
    # copies: `_decision` marks `conflict` on the event it is given, and verified events are cached
    return sorted(_shown([dict(e) for e in events if e["run"] == run]), key=lambda e: e["seq"])


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key")
        out[k] = v
    return out


def detail_hash(data: bytes) -> str:
    """`detail_hash` of a line: 32 hex = first 16 bytes of sha256 of the detail file's exact bytes."""
    return hashlib.sha256(data).hexdigest()[:32]


def _shape_ok(event):
    """The cheap shape check of a stored line (the full schema check is the writer's, per line it writes: it
    is too slow for every line of every read). What the readers index into must be there and of its type."""
    try:
        if not all(key in event for key in _SCHEMA["$defs"]["event"]["required"]):
            return False
    except KeyError:
        return False
    strings = ("id", "run", "at", "ticket", "harness", "via", "kind", "text")
    return (
        all(isinstance(event[k], str) for k in strings)
        and (event["outcome"] is None or isinstance(event["outcome"], dict))
        and (event["used"] is None or isinstance(event["used"], dict))
    )


def _plain_lines(raw, run):
    """The lines of a run file as plain JSON, in file order. A line counts when it is a valid event of this
    run whose seq is above the one before it; any other line is skipped. An `auth` field that an older orch
    wrote is ignored and dropped from the event, never a reason to refuse a line. Returns (events, last seq,
    number of lines skipped)."""
    events, last, skipped = [], 0, 0
    for line in raw.splitlines():
        if not line:
            continue
        try:
            event = json.loads(line, object_pairs_hook=_no_dupes)
            if not isinstance(event, dict):
                skipped += 1
                continue
            event.pop("auth", None)
            seq = event.get("seq")
            if (
                event.get("run") != run
                or not isinstance(seq, int)
                or isinstance(seq, bool)
                or seq <= last
                or not _shape_ok(event)
            ):
                skipped += 1
                continue
        except (ValueError, TypeError, UnicodeError, RecursionError):
            skipped += 1
            continue
        events.append(event)
        last = seq
    return events, last, skipped


@dataclass
class _View:
    events: list
    changed: int = 0  # lines that are not valid lines of this run (cut off, edited, planted, replayed)
    last_seq: int = 0


def _verified(workspace, run, raw) -> _View:
    """The one read path of a run file: its plain lines (see _plain_lines). A file with lines but none that
    counts is refused as changed outside orch."""
    events, last, skipped = _plain_lines(raw, run)
    if not events and skipped:
        raise RecordTampered("content")
    return _View(events, skipped, last)


_DETAIL_MAX = 1024**2 + 4096  # the most a detail file orch writes can hold (the writer's cap and a margin)
_SPOOL_MAX_BYTES = 3 * 1024**2  # one line (8 KB), its detail (1 MB) and the escaping of both
_SPOOL_NAME = re.compile(r"[0-9]{20}_[0-9a-f]{32}\.json")
_SPOOL_LIST_MAX = 50000  # names checked per drain (by name, unread): a flood is told once and cut
_REJECT_BATCH = (
    50  # planted entries refused per drain: the rest on the next one (a flood cannot stall a write)
)
_ALERTED = set()


def _alert(ws, *, target, run, reason, seen_by):
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    alert = dict(
        v=1,
        schema="orch.record-alert/1",
        at=now,
        target=target,
        run=run,
        reason=reason,
        seen_by=seen_by,
        message=_MESSAGES["tampered"],
    )
    key = (str(ws), now[:10], target, run, reason)
    if key not in _ALERTED:
        _ALERTED.add(key)
        try:
            fd = _open(ws, ("alerts", now[:10] + ".jsonl"), "append", create_dirs=True)
            try:
                _write(fd, (_json(alert) + "\n").encode())
            finally:
                _close(fd)
        except (RecordTampered, RecordUnavailable):
            pass  # the returned alert still reaches the caller; never recurse
    return alert


LOST_REASONS = (
    "hider_off",
    "invalid",
    "too_large",
    "other_run",
    "job_activity",
    "collector_error",  # the wrapper's collector failed on a turn (the run goes on; `error` names the type)
    "hooks_off",  # the agent's folder settings switch the tool's hooks off (agent-writable)
    "hooks_missing",  # a turn's log shows tool calls but no hook line of them reached the record
)  # after the caller is proven to be in the run
UNPROVEN_REASONS = ("not_active", "other_run", "not_provable")  # before it is: never under a run id
_LOST_RUN_LINES = 50  # per run and day; the next one is a "trimmed" marker, then nothing
_LOST_FILE_BYTES = 1024**2  # per file; over it only a global "trimmed" marker is written


def _note(ws, name, run, reason, now, run_lines, error=None):
    now = datetime.now(UTC) if now is None else now
    stamp = now.isoformat().replace("+00:00", "Z")
    try:
        fd = _open(ws, ("alerts", f"{name}-{stamp[:10]}.jsonl"), "read_append", create_dirs=True)
        try:
            raw = _read_bytes(fd)
            rows = []
            for line in raw.splitlines():
                try:
                    rows.append(json.loads(line))
                except (ValueError, TypeError):
                    continue
            rows = [r for r in rows if isinstance(r, dict)]
            if len(raw) > _LOST_FILE_BYTES:
                if not any(r.get("run") is None and r.get("reason") == "trimmed" for r in rows):
                    write = dict(run=None, reason="trimmed")
                else:
                    return
            else:
                mine = [r for r in rows if r.get("run") == run]
                for old in mine[-200:]:
                    try:
                        if old["reason"] == reason and (
                            timedelta(0) <= now - datetime.fromisoformat(old["at"]) < timedelta(minutes=1)
                        ):
                            return
                    except (ValueError, KeyError, TypeError):
                        continue
                if run_lines and len(mine) >= run_lines:
                    if any(r.get("reason") == "trimmed" for r in mine):
                        return
                    write = dict(run=run, reason="trimmed")  # loud, never a silent stop (invariant I3)
                else:
                    write = dict(run=run, reason=reason, **({"error": error} if error else {}))
            note = dict(v=1, schema="orch.record-lost/1", at=stamp, **write)
            _write(fd, (_json(note) + "\n").encode())
        finally:
            _close(fd)
    except (RecordTampered, RecordUnavailable):
        pass  # a trace that cannot be stored is not worth failing the hook


def note_lost(ws, run, reason, *, now=None, error=None):
    """A hook entry of a PROVEN caller (live claim, inside its process tree) that could not be written leaves
    one short trace (orch.record-lost/1, no content): alerts/hook-lost-<day>.jsonl, at most one per run and
    reason per minute, at most 50 lines per run, then one "trimmed" line. `error`: an exception's type name
    (collector_error), kept only when it is a plain identifier; never its message. Never raises."""
    if reason in LOST_REASONS and isinstance(run, str) and re.fullmatch(_RUN, run):
        if not (isinstance(error, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", error)):
            error = None
        _note(ws, "hook-lost", run, reason, now, _LOST_RUN_LINES, error)


def lost_in(ws, day_from: str, day_to: str) -> dict:
    """ORCH-189: how many hook lines of proven runs were lost between two days (YYYY-MM-DD, both included), by
    reason, from alerts/hook-lost-<day>.jsonl. Insights shows it, so a record that counts nothing is
    never read as "nothing was used". `first` / `last`: the days with a lost line (ORCH-3487), only when any.
    {"lines": n, "reasons": {reason: n}, "errors": {type name: n}}; never raises."""
    lines, reasons, errors, first, last = 0, {}, {}, None, None
    try:
        start, end = datetime.fromisoformat(day_from), datetime.fromisoformat(day_to)
    except (TypeError, ValueError):
        return {"lines": 0, "reasons": {}, "errors": {}}
    if end - start > timedelta(days=400):
        start = end - timedelta(days=400)
    day = start
    while day <= end:
        try:
            fd = _open(ws, ("alerts", f"hook-lost-{str(day)[:10]}.jsonl"), "read")
        except (RecordTampered, RecordUnavailable):
            fd = None
        raw = b""
        if fd is not None:
            try:
                raw = _read_bytes(fd)
            except (RecordTampered, RecordUnavailable):
                raw = b""
            finally:
                _close(fd)
        for line in raw.splitlines():
            try:
                r = json.loads(line)
            except (ValueError, TypeError):
                continue
            reason = r.get("reason") if isinstance(r, dict) else None
            if not isinstance(reason, str) or reason == "trimmed" or reason not in LOST_REASONS:
                continue
            lines += 1
            first, last = first or str(day)[:10], str(day)[:10]
            reasons[reason] = 1 + (reasons[reason] if reason in reasons else 0)
            err = r.get("error")
            if isinstance(err, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", err):
                errors[err] = 1 + (errors[err] if err in errors else 0)
        day += timedelta(days=1)
    days = {"first": first, "last": last} if first else {}
    return {"lines": lines, "reasons": reasons, "errors": errors, **days}


def note_unattributed(ws, reason, *, now=None):
    """A hook entry whose caller could not be proven to be in the run: nothing under any run id (the claimed
    run is the caller's word), only the reason, in alerts/hook-lost-unattributed-<day>.jsonl, 1 per minute."""
    if reason in UNPROVEN_REASONS:
        _note(ws, "hook-lost-unattributed", None, reason, now, 0)


_JOB = r"j_[a-z0-9]{6,32}"
JOB_BYTES = 5 * 1024**2  # stored stream of one job (job-events.md caps)
JOB_RUN_BYTES = 50 * 1024**2  # all job streams of one run
JOB_REPLACE_BYTES = 64 * 1024  # a same-second progress line is replaced (file rewritten) only below this size


def _job_events(raw, run, job, valid):
    """The lines of one job stream. Strict: a line that is not a valid event of this job and run, in order,
    means the file was changed outside orch (tampered), never quietly skipped or trusted."""
    if raw and not raw.endswith(b"\n"):
        raise RecordUnavailable("torn")
    events = []
    for line in raw.splitlines():
        try:
            event = json.loads(line)
            ok = (event["run"], event["job"], event["seq"]) == (run, job, len(events) + 1) and valid(event)
        except (ValueError, RecursionError, KeyError, TypeError):
            ok = False
        if not ok:
            raise RecordTampered("content")
        events.append(event)
    return events


def read_job(workspace, run, job, *, valid, seen_by="reader") -> ReadResult[list[dict]]:
    """One job stream (jobs/<run>/<job>.jsonl), explicit status as read_run. `valid(event)` is the caller's
    schema check of a stored line."""
    _name(run, _RUN)
    _name(job, _JOB)
    try:
        fd = _open(workspace, ("jobs", run, job + ".jsonl"), "read")
        try:
            return ReadResult("ok", _job_events(_read_bytes(fd), run, job, valid))
        finally:
            _close(fd)
    except (RecordTampered, RecordUnavailable) as error:
        return _report(workspace, error, "folder", run, seen_by)


def list_jobs(workspace, run=None, *, seen_by="reader") -> ReadResult[list[tuple[str, str]]]:
    """(run, job) pairs that have a stream, for one run or for all runs."""
    try:
        runs = (
            [_name(run, _RUN)]
            if run
            else [n for n in _entries(workspace, ("jobs",)) if re.fullmatch(_RUN, n)]
        )
        found = []
        for name in sorted(runs):
            try:
                names = _entries(workspace, ("jobs", name))
            except RecordUnavailable as error:
                if error.reason == "missing":
                    continue
                raise
            found += [(name, n[:-6]) for n in sorted(names) if re.fullmatch(_JOB + r"\.jsonl", n)]
        return ReadResult("ok", found)
    except RecordUnavailable as error:
        if error.reason == "missing":
            return ReadResult("ok", [])
        return _report(workspace, error, "folder", run, seen_by)
    except RecordTampered as error:
        return _report(workspace, error, "folder", run, seen_by)


def _release_for_replace(fd):
    """(fd to keep, what _write_new compares the file at the name with). Windows cannot replace a file that is
    still open here: its identity is read once (same check) and the fd is closed, so the caller holds none."""
    if _FD:
        return fd, fd
    with _io():
        info = os.fstat(fd)
    _close(fd)
    return None, info


def append_job(workspace, run, job, decide, *, valid, hider, max_jobs=None):
    """Append one line to a job stream under the run's lock (one writer per job). `decide(events, size)` runs
    inside the lock on the strictly read stream and returns (line_dict | None, replace_last, result); the line
    is stored only after the caller's own checks passed (every string already hidden). A cut-off last line (a
    crash) is dropped under the lock. Caps are checked here, under the lock: the stream, the run's streams,
    and (at the first line) the number of jobs of the run. `hider` is required: the line passes the same
    fail-closed backstop as a run line (RecordInvalid when a form of a hidden value is still in it). Returns
    result."""
    _name(run, _RUN)
    _name(job, _JOB)
    try:
        hiding._check(hider)
    except (ValueError, TypeError):
        raise RecordOff(_OFF) from None
    rel = ("jobs", run, job + ".jsonl")
    try:
        with _lock(workspace, run) as check_lock:
            check_lock()
            fd = _open(workspace, rel, "read_append", create_dirs=True)
            stored, raw = False, None
            try:
                check_lock()
                raw = _read_bytes(fd)
                if raw and not raw.endswith(b"\n"):
                    raw = raw[: raw.rfind(b"\n") + 1]
                    fd, expected = _release_for_replace(fd)
                    _write_new(workspace, rel, raw, expected=expected)
                    old, fd = fd, _open(workspace, rel, "read_append")
                    if old is not None:
                        _close(old)
                    if _read_bytes(fd) != raw:  # the repaired file must be exactly what we wrote
                        raise RecordTampered("swapped")
                events = _job_events(raw, run, job, valid)
                if (
                    not events
                    and max_jobs is not None
                    and len(
                        [n for n in _entries(workspace, ("jobs", run)) if re.fullmatch(_JOB + r"\.jsonl", n)]
                    )
                    > max_jobs
                ):
                    raise RecordFull("This run has reached its limit of jobs.")
                event, replace_last, result = decide(events, len(raw))
                if event is None:
                    return result
                try:
                    data = _hidden_line(hider, event) + b"\n"
                except (ValueError, TypeError, RecursionError, UnicodeError):
                    raise RecordInvalid() from None
                if len(data) > 16384:
                    raise RecordInvalid("The job entry is too large.")
                if len(raw) + len(data) > JOB_BYTES or (
                    # the final `end` is always accepted (200 jobs x 16 KB at most)
                    event["type"] != "end" and _size(workspace, ("jobs", run)) + len(data) > JOB_RUN_BYTES
                ):
                    raise RecordFull("This job has reached its limit of entries.")
                check_lock()
                if replace_last and len(raw) <= JOB_REPLACE_BYTES:
                    rows = raw.splitlines(keepends=True)[:-1]
                    fd, expected = _release_for_replace(fd)
                    _write_new(workspace, rel, b"".join(rows) + data, expected=expected)
                else:
                    _write(fd, data)
                stored = True
                return result
            finally:
                # a refused first line leaves no empty file behind (Windows cannot delete an open file)
                if not stored and raw == b"" and fd is not None:
                    fd, expected = _release_for_replace(fd)
                    _unlink(workspace, rel, expected=expected)
                if fd is not None:
                    _close(fd)
    except RecordBusy:
        raise
    except (RecordTampered, RecordUnavailable) as error:
        _report(workspace, error, "folder", run, "writer")
        raise


def _report(ws, error, target, run, seen_by):
    return ReadResult.from_error(error, ws, getattr(error, "target", target), run, seen_by)


def _pending_count(workspace, run):
    try:
        with _io("folder"):
            return len([n for n in _entries(workspace, ("pending", run)) if _SPOOL_NAME.fullmatch(n)])
    except RecordUnavailable as error:
        if error.reason == "missing":
            return 0
        raise


def _pending_preflight(workspace, run):
    """Retention's look at pending/<run>/ before it deletes anything: a flat listing only, never a size or a
    walk of what is inside (a planted tree must not be able to stop it or exhaust it)."""
    return _pending_count(workspace, run)


def run_lines(workspace, run, *, lock_wait=None, drain=None, only=None) -> list[dict]:
    """The run's VERIFIED lines AS WRITTEN (no dedupe, no reader view), read under the run lock: for a
    writer-side caller that must see every line (a collector numbering its id-less lines `<run>:<n>` past
    every seq and every such id already used). Lines that are not genuine are not in it (A1); a changed or
    removed line leaves one integrity alert. `drain`: a writer's drain (RecordWriter.drain); the spooled
    lines of the run (pending/<run>/) are committed first, under the same lock, so their ids are seen too. No
    run file yet: []. A legacy run (made before orch checked it): [], its lines are not verified. `only` is
    kept for callers; every verified line is returned. Raises RecordBusy, RecordTampered (its alert is
    left) or RecordUnavailable."""
    _name(run, _RUN)
    try:
        with _lock(workspace, run, lock_wait) as check_lock:
            check_lock()
            if drain is not None:
                drain(run, check_lock=check_lock)
                check_lock()
            try:
                fd = _open(workspace, ("runs", run + ".jsonl"), "read")
            except RecordUnavailable as error:
                if error.reason == "missing":
                    return []
                raise
            try:
                _check_fd(fd)
                view = _verified(workspace, run, _read_bytes(fd))
            finally:
                _close(fd)
            if view.changed:
                alert_content(workspace, run)
            return [dict(e) for e in view.events]
    except (RecordTampered, RecordUnavailable) as error:
        _report(workspace, error, "run", run, "writer")
        raise


def read_run(workspace, run, *, seen_by="reader") -> RunRead:
    _name(run, _RUN)
    pending = 0
    try:
        pending = _pending_count(workspace, run)
        fd = _open(workspace, ("runs", run + ".jsonl"), "read")
        try:
            view = _verified(workspace, run, _read_bytes(fd))
        finally:
            _close(fd)
        pending = max(pending, _pending_count(workspace, run))
        reason = "content" if view.changed else ("pending" if pending else None)
        return ReadResult(
            "ok",
            _dedupe(view.events, run),
            changed=view.changed,
            pending=pending,
            reason=reason,
            message=_MESSAGES[reason] if reason else None,
        )
    except (RecordTampered, RecordUnavailable) as error:
        if isinstance(error, RecordUnavailable) and error.reason == "missing" and pending:
            return ReadResult("ok", [], reason="pending", message=_MESSAGES["pending"], pending=pending)
        return _report(workspace, error, "run", run, seen_by)


# A long-running reader's memory of run files it read (ORCH-634): (workspace, run) -> (identity of the file,
# lines that did not count, the tickets its lines name, {ticket: that ticket's shown lines}, the quick look at
# the run file and its pending folder when it was read, the pending writes then). Only tickets someone asked
# for keep their lines, so a reader that asks about a few tickets does not hold the whole record.
_RUN_SEEN: dict = {}
# Runs remembered per process; past it the oldest is forgotten (a fresh read is always right). It must hold
# every run a reader goes through: at 4,096 a workspace with 4,400 runs started over in every pass, so the
# Factory page read every run file again on each answer (17-22 s, not under 1 s; ORCH-3584). The record
# keeps 90 days.
_RUN_SEEN_MAX = 32768


def _remember(key, value) -> None:
    """Keep one run's answer in _RUN_SEEN; when full, the run remembered first makes room (never all)."""
    if key not in _RUN_SEEN:
        while len(_RUN_SEEN) >= _RUN_SEEN_MAX:
            _RUN_SEEN.pop(next(iter(_RUN_SEEN)))
    _RUN_SEEN[key] = value


def _identity(fd) -> tuple:
    """What changes whenever the file's bytes can have changed: device, inode, size, modification and change
    time (a write, a rename over it or a touch of the times moves the change time, which no caller sets)."""
    with _io():
        st = os.fstat(fd)
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _quick(workspace, run):
    """(identity of the run file, identity of its pending folder or None) from a plain look (_path_info: a
    link, a foreign owner or anything but a regular file is refused), or None when either cannot be looked at.
    Equal to what was verified before = the same bytes and the same pending writes (adding or removing a
    pending write moves the folder's times). Always None on Windows: there a plain look gives the creation
    time where the open file gives the change time, so no plain look can stand for the checked open."""
    if os.name == "nt":
        return None
    base = record_dir(workspace)
    try:
        with _io():
            st = _path_info(base / "runs" / f"{run}.jsonl")
    except (RecordTampered, RecordUnavailable):
        return None
    try:
        with _io():
            p = _path_info(base / "pending" / run, want_dir=True)
        pend = (p.st_dev, p.st_ino, p.st_mtime_ns, p.st_ctime_ns)
    except RecordUnavailable as error:
        if error.reason != "missing":
            return None
        pend = None
    except RecordTampered:
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns), pend


def _quick_dirs(workspace):
    """The folders a run file is reached through (.orch, record, runs, and pending when it exists), each
    looked at plainly (_path_info: a link, a foreign owner or anything but a folder is refused), as (device,
    inode) pairs; None when one is refused. A reader takes this once per query: a folder swapped for a link or
    another folder since a run was checked means no answer from memory (the checked open then refuses it as
    before)."""
    out = []
    path = Path(workspace)
    try:
        with _io():
            for part in (".orch", "record", "runs"):
                path = path / part
                info = _path_info(path, want_dir=True)
                out.append((info.st_dev, info.st_ino))
        pending = Path(workspace) / ".orch" / "record" / "pending"
        try:
            with _io():
                info = _path_info(pending, want_dir=True)
            out.append((info.st_dev, info.st_ino))
        except RecordUnavailable as error:
            if error.reason != "missing":
                return None
            out.append(None)
    except (RecordTampered, RecordUnavailable):
        return None
    return tuple(out)


def read_run_for(workspace, run, ticket, *, seen_by="reader", dirs=None) -> RunRead:
    """read_run, only the lines of `ticket`, for a reader that lives long and asks often (the dashboard, the
    Factory watcher; orch.reads). A run file is read on the same checked path as read_run; when it is the same
    file as last time (`_identity`) its lines are not parsed again, and when a plain look (`_quick`) shows the
    run file and its pending folder exactly as they were when they were last checked, the answer from then is
    used without opening anything. A run that cannot be read goes through read_run's own report, never memory.
    """
    _name(run, _RUN)
    key = (str(workspace), run)
    seen = _RUN_SEEN.get(key)
    look = _quick(workspace, run)
    dirs = _quick_dirs(workspace) if dirs is None else dirs
    quick = (look, dirs) if look is not None and dirs is not None else None
    if (
        seen is not None
        and quick is not None
        and seen[4] == quick
        and quick[0][0] == seen[0]
        and (ticket not in seen[2] or ticket in seen[3])
    ):
        changed, mine, pending = seen[1], seen[3].get(ticket, []), seen[5]
        return _for_result(mine, changed, pending)
    pending = 0
    try:
        pending = _pending_count(workspace, run)
        fd = _open(workspace, ("runs", run + ".jsonl"), "read")
        try:
            ident = _identity(fd)
            if seen is not None and seen[0] == ident and (ticket not in seen[2] or ticket in seen[3]):
                changed, mine, names, kept = seen[1], seen[3].get(ticket, []), seen[2], seen[3]
            else:
                view = _verified(workspace, run, _read_bytes(fd))
                shown = _dedupe(view.events, run)
                mine = [e for e in shown if e.get("ticket") == ticket]
                changed = view.changed
                names = frozenset(e.get("ticket") for e in shown if isinstance(e.get("ticket"), str))
                kept = dict(seen[3]) if seen is not None and seen[0] == ident else {}
                kept[ticket] = mine
            still = _identity(fd) == ident  # unchanged while it was read: safe to remember
        finally:
            _close(fd)
        after = _pending_count(workspace, run)
        steady = still and after == pending and quick is not None and quick[0][0] == ident
        pending = max(pending, after)
        if steady and (_quick(workspace, run), _quick_dirs(workspace)) == quick:
            _remember(key, (ident, changed, names, kept, quick, pending))
        elif still:
            _remember(key, (ident, changed, names, kept, None, pending))  # lines remembered, no quick answer
        return _for_result(mine, changed, pending)
    except (RecordTampered, RecordUnavailable) as error:
        _RUN_SEEN.pop(key, None)
        if isinstance(error, RecordUnavailable) and error.reason == "missing" and pending:
            return ReadResult("ok", [], reason="pending", message=_MESSAGES["pending"], pending=pending)
        return _report(workspace, error, "run", run, seen_by)


def _for_result(mine, changed, pending) -> RunRead:
    reason = "content" if changed else ("pending" if pending else None)
    return ReadResult(
        "ok",
        json.loads(json.dumps(mine)),  # a deep copy: nothing a caller changes reaches the memory
        changed=changed,
        pending=pending,
        reason=reason,
        message=_MESSAGES[reason] if reason else None,
    )


def _read_json(ws, rel):
    return _json_of(_read_file(ws, rel))


def _read_file(ws, rel, limit=None):
    """The file's bytes; with `limit`, a file larger than it is refused (RecordTampered "content") unread."""
    fd = _open(ws, rel, "read")
    try:
        if limit is None:
            return _read_bytes(fd)
        raw = _read_capped(fd, limit)
        if raw is None:
            raise RecordTampered("content")
        return raw
    finally:
        _close(fd)


def _json_of(raw):
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise RecordTampered("swapped") from None


def read_detail(workspace, run, file_id, *, line_id, ticket=None):
    """The detail file `file_id` of `run`, as presented by the VERIFIED line `line_id` that points at it. The
    hash that file must have is taken from that line here (inside its MAC), never from the caller; a run
    made before orch checked it (legacy) has none and is read as before. A sealed line with a detail pointer
    but no `detail_hash`, a file with other bytes, or no verified line of the run naming this file is
    refused as swapped ("Details changed outside orch."). The name must also be the one made from the
    payload's own (run, kind, id, ticket), and `ticket` the ticket of the line that points at the file."""
    _name(run, _RUN)
    _name(file_id, _FILE)
    try:
        view = read_run(workspace, run, seen_by="reader")
        if view.status != "ok":
            return view
        point = f"detail/{run}/{file_id}.json"
        lines = [e for e in view.value if e.get("id") == line_id and e.get("detail") == point]
        if not lines:
            raise RecordTampered("swapped", _MESSAGES["swapped_detail"])
        want = lines[-1].get("detail_hash")
        if not isinstance(want, str):
            raise RecordTampered("swapped", _MESSAGES["swapped_detail"])
        raw = _read_file(workspace, ("detail", run, file_id + ".json"), _DETAIL_MAX)
        if detail_hash(raw) != want:
            raise RecordTampered("swapped", _MESSAGES["swapped_detail"])
        value = _json_of(raw)
        if (
            not _DETAIL_VALIDATOR.is_valid(value)
            or value["run"] != run
            or detail_name(run, value["kind"], value["id"], value["ticket"]) != file_id
            or (ticket is not None and value["ticket"] != ticket)
        ):
            raise RecordTampered("swapped")
        return ReadResult("ok", value)
    except (RecordTampered, RecordUnavailable) as error:
        return _report(workspace, error, "detail", run, "reader")


def read_meta(workspace):
    try:
        value = _read_json(workspace, ("meta.json",))
        if not _META_VALIDATOR.is_valid(value):
            raise RecordTampered("swapped")
        return ReadResult("ok", value)
    except (RecordTampered, RecordUnavailable) as error:
        return _report(workspace, error, "meta", None, "reader")


def list_runs(workspace):
    """Every run that has a run file."""
    try:
        names = _entries(workspace, ("runs",))
    except (RecordTampered, RecordUnavailable) as error:
        return _report(workspace, error, "folder", None, "reader")
    return ReadResult("ok", sorted(n[:-6] for n in names if re.fullmatch(_RUN + r"\.jsonl", n)))


@dataclass(frozen=True)
class _Detail:
    created: bool = False
    reason: str | None = None
    alert: dict | None = None
    hash: str | None = None  # detail_hash of the bytes on disk (inside the line's MAC)


def _store_detail(ws, event, payload, previous):
    """Store the detail file of `event` and return the hash of the bytes that are on disk. An existing file
    at the name is kept only when a VERIFIED previous line of the run carries its hash (activity.md, Detail
    files): anything else is an orphan or planted and is replaced atomically."""
    rel = tuple(event["detail"].split("/"))
    exists = False
    try:
        try:
            current = _read_file(ws, rel)
            exists = True
        except RecordUnavailable as error:
            if error.reason != "missing":
                raise
        if exists:
            digest = detail_hash(current)
            same = [
                old
                for old in previous
                if old.get("detail") == event["detail"]
                and old.get("detail_hash") == digest
                # the detail name derives from these four
                and all(old.get(k) == event[k] for k in ("run", "kind", "id", "ticket"))
            ]
            finished = any(
                old.get("outcome") is not None and not (old.get("via") == "hook" and event["via"] == "log")
                for old in same
            )  # a log line writes its own detail over a hook line's (the log wins, Precedence and dedupe)
            if finished or (same and event["outcome"] is None):
                return _Detail(hash=digest)
        _write_new(ws, rel, payload)
        return _Detail(created=not exists, hash=detail_hash(payload))
    except (RecordTampered, RecordUnavailable) as error:
        result = _report(ws, error, "detail", event["run"], "writer")
        return _Detail(reason=error.reason, alert=result.alert)


class RecordWriter:
    def __init__(self, workspace: Path, *, hider: Hider):
        try:
            hiding._check(hider)
        except (ValueError, TypeError):
            raise RecordOff(_OFF) from None
        self.workspace, self.hider = Path(workspace), hider

    def _serialized(self, obj):
        return _hidden_line(self.hider, obj)

    def _prepare_detail(self, event, detail, hidden=0):
        if detail is None or not event.get("ticket"):
            return None  # an event with no ticket gets no detail file (not detail_lost: activity.md, I4)
        try:
            before = _json(detail).count("[hidden: ")
            payload = self.hider.hide_json(detail)
            wrapped = dict(
                v=1,
                id=event["id"],
                run=event["run"],
                kind=event["kind"],
                ticket=event["ticket"],
                input=payload["input"],
                output=payload["output"],
                truncated=False,
                hidden=hidden + max(0, _json(payload).count("[hidden: ") - before),
            )
            data = self._serialized(wrapped)
            if len(data) > 1024**2:
                event["detail_lost"] = True
                return None
            _validate(wrapped, detail=True)
            return data
        except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
            event["detail_lost"] = True
            return None

    def append(self, event, *, detail=None, lock_wait=None, admit=None, spool=True):
        """lock_wait: seconds to wait for the run lock before the write is spooled (default 30). admit: called
        under the run lock with the run's lines right before the line is written; it returns True to
        write or raises (a quota is checked and used atomically). spool=False: a busy lock raises
        RecordBusy."""
        try:
            return self._append(event, detail, lock_wait, admit=admit, spool=spool)
        except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
            raise RecordInvalid() from None

    def _append(self, event, detail, lock_wait=None, *, admit=None, spool=True):
        if not isinstance(event, dict):
            raise RecordInvalid()
        run = _name(event.get("run"), _RUN)
        event = dict(event, seq=1, v=1)
        default_id = event.get("id") is None
        eid = event.get("id") if not default_id else f"{run}:1"
        if not isinstance(eid, str):
            raise RecordInvalid()
        eid = self.hider.hide_text(eid)
        if not default_id:
            if event.get("via") == "hook" and re.fullmatch(r"(?:h_)?" + _RUN + r":.*", eid):
                eid = "x_" + hashlib.sha256(b"orch.id.hook/1\0" + eid.encode()).hexdigest()[:32]
            elif (
                not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", eid)
                or re.fullmatch(r"x_[0-9a-f]{32}", eid)
                or re.fullmatch(r"h_" + _RUN + r":.*", eid)  # the hook's own default namespace: never sent
            ):
                eid = _hash(eid)
        event["id"] = eid
        if not isinstance(event.get("text"), str) or re.search(r"[\x00-\x1f\x7f]", event["text"]):
            raise RecordInvalid()
        if event.get("detail") is not None:
            _name(event["detail"], rf"detail/{_RUN}/{_FILE}\.json")
        if detail is not None and event.get("kind") in ("key.use", "session.input"):
            raise RecordInvalid()
        event.pop("detail_lost", None)
        event.pop("conflict", None)
        event["detail"] = None
        # files (activity.md, Files): only on a step; a bad entry is dropped, never the line.
        files = event.pop("files", None)
        if event.get("kind") != "step" or type(files) is not list:
            files = None
        else:
            files = files[:MAX_INPUT]  # only the first 64 are looked at; the first 8 good ones are kept
        before = _json(event).count("[hidden: ")
        event = self.hider.hide_json(event)
        hidden = max(0, _json(event).count("[hidden: ") - before)
        if files is not None:
            # One shape check (record_files.file_ok, NFC included); a path that changes under the hider or the
            # plain-text cleaner is dropped, never stored hidden.
            good = [f for f in files if file_ok(f) and self.hider.hide_text(f) == f and redact(f) == f]
            event["files"] = _files_in_budget(good[:_MAX_FILES])
        event["text"] = self.hider.hide_cut(" ".join(redact(event["text"]).split()), 500)
        if isinstance(event.get("outcome"), dict) and isinstance(event["outcome"].get("error"), str):
            event["outcome"]["error"] = self.hider.hide_cut(
                " ".join(redact(event["outcome"]["error"]).split()), 300
            )
        if "data" in event:
            event["data"] = _generic(event["data"])
            if len(_json(event["data"]).encode()) > 7000:
                event["data"] = {"cut": True}
        _validate(event)
        payload = self._prepare_detail(event, detail, hidden)
        # Both possible line forms have passed the hider before taking the lock. The audit line is never
        # dropped for its optional parts (I4): a line that is too large loses `files`, then `data` (cut).
        for trim in (None, "files", "data"):
            if trim == "files":
                event.pop("files", None)
            elif trim == "data" and "data" in event:
                event["data"] = {"cut": True}
            prepared = dict(event, seq=10**20, conflict=True)
            if payload is not None:
                prepared["detail"] = (
                    f"detail/{run}/{detail_name(run, event['kind'], event['id'], event['ticket'])}.json"
                )
                prepared["detail_hash"] = "0" * 32
            try:
                self._line(prepared)
                self._line(dict(prepared, detail=None, detail_lost=True))
                break
            except RecordInvalid:
                if trim == "data":
                    raise
        self._serialized(dict(schema="orch.record/1", since=event["at"], keep_days=90, max_mb=2048))
        try:
            with _lock(self.workspace, run, lock_wait) as check_lock:
                check_lock()
                self._drain(run, check_lock=check_lock)
                check_lock()
                return self._commit(event, payload, default_id, check_lock=check_lock, admit=admit)
        except RecordBusy:
            if not spool:
                raise
            return self._spool(event, payload, default_id)
        except (RecordTampered, RecordUnavailable) as error:
            _report(self.workspace, error, "run", run, "writer")
            raise

    def _line(self, event):
        line = self._serialized(event) + b"\n"
        if len(line) > 8192:
            raise RecordInvalid("The record entry is too large.")
        return line

    def _commit(self, event, payload, default_id, *, check_lock=lambda: None, admit=None):
        """The only place a run line is written. Under the run lock: the next seq comes from the last line
        of the file, the line is written as plain JSON."""
        run = event["run"]
        fd = _open(self.workspace, ("runs", run + ".jsonl"), "read_append", create_dirs=True)
        try:
            check_lock()
            _check_fd(fd)
            raw = _read_bytes(fd)
            torn = bool(raw and not raw.endswith(b"\n"))
            view = _verified(self.workspace, run, raw)
            previous = view.events
            if admit is not None and admit([dict(e) for e in previous]) is not True:
                raise RecordRefused()
            seq = view.last_seq + 1
            event = dict(event, seq=seq)
            if default_id:
                # a hook's default id has its own namespace: <run>:<seq> belongs to the collectors, so a hook
                # line can never take the id of a collector line that is still to come (dedupe would drop it)
                event["id"] = f"{'h_' if event.get('via') == 'hook' else ''}{run}:{event['seq']}"
                if payload is not None:
                    wrapped = json.loads(payload)
                    wrapped["id"] = event["id"]
                    payload = _json(wrapped).encode()
            previous = [dict(e) for e in previous]
            if not _decision(previous, event):
                return None
            if payload is not None:
                event["detail"] = (
                    f"detail/{run}/{detail_name(run, event['kind'], event['id'], event['ticket'])}.json"
                )
            check_lock()
            meta = _open(self.workspace, ("meta.json",), "create_excl")
            if meta is not None:
                try:
                    _write(
                        meta,
                        _json(
                            dict(schema="orch.record/1", since=event["at"], keep_days=90, max_mb=2048)
                        ).encode(),
                    )
                finally:
                    _close(meta)
            else:
                # An existing meta file is never opened for write, but must be trusted.
                check = _open(self.workspace, ("meta.json",), "read")
                _close(check)
            stored = _Detail()
            if payload is not None:
                # the body and size checks first (with a stand-in hash), so no detail file is ever written
                # for a line that then fails them (no orphan)
                dry = dict(event, detail_hash="0" * 32)
                if not _BODY_VALIDATOR.is_valid(dry):
                    raise RecordInvalid()
                if len(_hidden_line(self.hider, dry)) + 1 > 8192:  # body and newline
                    raise RecordInvalid("The record entry is too large.")
                check_lock()
                stored = _store_detail(self.workspace, event, payload, previous)
                if stored.reason:
                    event.update(detail=None, detail_lost=True)
                else:
                    event["detail_hash"] = stored.hash
            if not _BODY_VALIDATOR.is_valid(event):
                raise RecordInvalid()
            line = _hidden_line(self.hider, event) + b"\n"
            if len(line) > 8192:
                raise RecordInvalid("The record entry is too large.")
            try:
                check_lock()
                _write(fd, (b"\n" if torn else b"") + line)
            except (RecordUnavailable, RecordTampered):
                if stored.created:
                    try:
                        _unlink(self.workspace, tuple(event["detail"].split("/")))
                    except (RecordTampered, RecordUnavailable) as cleanup:
                        if isinstance(cleanup, RecordTampered):
                            _report(self.workspace, cleanup, "detail", run, "writer")
                raise
            replaced = [old for old in previous if _replaces(old, event)]
            # a log line without a detail of its own (lost, or none) replaced hook lines: the hook's detail
            # file (the same name) goes when no line the reader keeps points to it, so the agent's payload
            # never stays behind without a line. The line is already written: a failure is only reported.
            name = detail_name(run, event["kind"], event["id"], event["ticket"])  # None: no ticket, no detail
            file = f"{name}.json"
            if (
                name is not None
                and event["detail"] is None
                and any(old.get("detail") == f"detail/{run}/{file}" for old in replaced)
                and not any(
                    old.get("detail") == f"detail/{run}/{file}"
                    and all(old.get(k) == event[k] for k in ("run", "kind", "id", "ticket"))
                    for old in _shown([*previous, event])
                )
            ):
                try:
                    _unlink(self.workspace, ("detail", run, file))
                except (RecordTampered, RecordUnavailable) as cleanup:
                    if isinstance(cleanup, RecordTampered):
                        _report(self.workspace, cleanup, "detail", run, "writer")
            # for the collector (not stored): the hook line of this call was there and said the same
            return dict(event, replaced_hook=True) if replaced else event
        finally:
            _close(fd)

    def _spool(self, event, payload, default_id):
        """A line the lock was too busy for: kept as a plain file in pending/<run>/, written to the run file
        only when drained under the lock (it has no seq yet)."""
        entry = dict(event=event, payload=payload.decode() if payload else None, default_id=default_id)
        start = time.time_ns()
        try:
            for step in range(6):  # a name taken (same time) is retried with the next nanoseconds
                name = f"{start + step:020d}_{uuid.uuid4().hex}.json"
                rel = ("pending", event["run"], name)
                fd = _open(self.workspace, rel, "create_excl", create_dirs=True)
                if fd is not None:
                    break
            if fd is None:
                raise RecordUnavailable("io")
            try:
                _write(fd, _json(entry).encode())
            finally:
                _close(fd)
        except (RecordTampered, RecordUnavailable) as error:
            _report(self.workspace, error, "folder", event["run"], "writer")
            raise  # the real cause (tampered / unavailable) stays visible to the caller
        result = dict(event, pending=True, seq=None)
        if default_id:
            result.pop("id", None)
        return result

    def drain(self, run, *, check_lock):
        """Commit the run's spooled lines (pending/<run>/) in order. Only for a caller that holds the run
        lock (record.run_lines(drain=...)); `check_lock` is that lock's check."""
        self._drain(run, check_lock=check_lock)

    def _drain(self, run, *, check_lock=lambda: None):
        try:
            names = _entries(self.workspace, ("pending", run))
        except RecordUnavailable as error:
            if error.reason == "missing":
                return
            raise
        if len(names) > _SPOOL_LIST_MAX:
            _alert(self.workspace, target="folder", run=run, reason="content", seen_by="writer")
        names = names[:_SPOOL_LIST_MAX]
        valid = sorted(n for n in names if _SPOOL_NAME.fullmatch(n))
        if len(valid) != len(names):
            # orch never names an entry so: left, alerted, not counted
            _alert(self.workspace, target="folder", run=run, reason="swapped", seen_by="writer")
        self._drain_valid(run, valid, check_lock)

    def _drain_valid(self, run, valid, check_lock):
        refused = 0

        def refuse(rel):
            """Refuse an entry that is not a valid spool entry (shape, size), up to the batch."""
            if refused >= _REJECT_BATCH:
                return 0
            _reject_entry(self.workspace, run, rel)
            return 1

        for name in valid:
            check_lock()
            rel = ("pending", run, name)
            try:
                # never more than a line and its detail: an oversized entry is refused unread (one fd)
                pending = _json_of(_read_file(self.workspace, rel, _SPOOL_MAX_BYTES))
            except (RecordTampered, RecordUnavailable) as error:
                _report(self.workspace, error, "folder", run, "writer")
                if isinstance(error, RecordTampered):
                    refused += refuse(rel)  # a link, a special file, a folder, not JSON
                continue
            try:
                event, payload, default_id = _spool_parts(pending, run)
                self._serialized(pending)
                self._line(event)
            except (KeyError, TypeError, ValueError, RecursionError, RecordInvalid):
                refused += refuse(rel)
                continue
            try:
                self._commit(event, payload, default_id, check_lock=check_lock)
            except (KeyError, TypeError, ValueError, UnicodeError, RecursionError, RecordInvalid):
                # one bad entry is skipped with a trace, never raised: every later write and every
                # run_lines(drain=...) of the run would fail with it. A lock or run-file problem still raises.
                refused += refuse(rel)
                continue
            try:
                with _io():
                    _unlink(self.workspace, rel)
            except (RecordTampered, RecordUnavailable) as error:
                # committed already; left behind it is deduped next time (or alerted), never raised
                _report(self.workspace, error, "folder", run, "writer")


def drain_spooled(workspace, drain, *, lock_wait=0.25, budget=2.0) -> dict:
    """ORCH-3657: commit the spooled lines (pending/<run>/) of every run whose lock is free now. A line is
    spooled when its run's lock was busy and is written only by the next write of the same run, so the last
    lines of a run that has ended waited for good and every reader counted the run as 'pending'. A reader or
    a sweep calls this first, with a writer's drain (RecordWriter.drain). A run whose lock is held (it still
    writes) is left to its own writer and named in `busy`. Entries that are not valid are refused with an
    alert (the writer's drain), so `written` counts every entry that left the spool: committed or refused.
    Never raises for one run's problem. `lock_wait` is short but not 0: a lock file a killed writer left
    behind (the usual way a run's last lines stay spooled) is taken over in the same wait, once found stale.
    `budget`: seconds all waits of one call may take together (planted folders behind held locks must not
    stall a read); a run past it is tried without waiting. Only runs that have a run file are drained: a
    spool folder of a run that never wrote a line stays 'pending' (planted folders never make a run).
    """
    out = dict(written=0, busy=[], failed=[])
    try:
        names = _entries(workspace, ("pending",))
        written = set(_entries(workspace, ("runs",)))
    except (RecordTampered, RecordUnavailable) as error:
        if not (isinstance(error, RecordUnavailable) and error.reason == "missing"):
            _report(workspace, error, "folder", None, "writer")
        return out
    deadline = time.monotonic() + budget
    for run in sorted(n for n in names if re.fullmatch(_RUN, n)):
        try:
            before = _pending_count(workspace, run)
            if not before or run + ".jsonl" not in written:
                continue
            wait = min(lock_wait, max(0.0, deadline - time.monotonic()))
            with _lock(workspace, run, wait) as check_lock:
                check_lock()
                drain(run, check_lock=check_lock)
                out["written"] += before - _pending_count(workspace, run)
        except RecordBusy:
            out["busy"].append(run)
        except (RecordTampered, RecordUnavailable) as error:
            _report(workspace, error, "folder", run, "writer")
            out["failed"].append(run)
    return out


def _spool_parts(pending, run):
    """(event, detail payload bytes or None, default_id) of a spool entry, or RecordInvalid."""
    event = pending["event"]
    _validate(event)
    if event["run"] != run:
        raise RecordInvalid()
    if not isinstance(pending["default_id"], bool):
        raise RecordInvalid()
    payload = pending["payload"]
    if payload is not None:
        wrapped = json.loads(payload)
        _validate(wrapped, detail=True)
        if any(wrapped[key] != event[key] for key in ("run", "kind", "id")):
            raise RecordInvalid()
        payload = payload.encode()
        if len(payload) > 1024**2:
            raise RecordInvalid()
    return event, payload, pending["default_id"]


def _reject_bad_spool(workspace, run, check_lock):
    """Under the run lock, with no writer: refuse the spool entries of a run that are not valid (not JSON,
    wrong shape, oversized, not a regular file), so a broken one can never keep a finished run from
    retention. Valid entries are left for a writer to commit. At most _REJECT_BATCH per call."""
    try:
        names = _entries(workspace, ("pending", run))
    except RecordUnavailable as error:
        if error.reason == "missing":
            return
        raise
    refused = 0
    for name in sorted(names):
        if refused >= _REJECT_BATCH:
            return
        check_lock()
        if not _SPOOL_NAME.fullmatch(name):
            continue  # never counted; a writer's drain tells it
        rel = ("pending", run, name)
        try:
            _spool_parts(_json_of(_read_file(workspace, rel, _SPOOL_MAX_BYTES)), run)  # oversized: unread
            bad = False
        except (RecordTampered, KeyError, TypeError, ValueError, RecursionError, RecordInvalid):
            bad = True
        except RecordUnavailable:
            continue
        if bad:
            refused += 1
            _reject_entry(workspace, run, rel)


def _reject_entry(workspace, run, rel):
    """A spool entry that is not valid: one alert, deleted by its exact path. Never committed, never left
    in place."""
    alert_content(workspace, run)
    # Spool entries are flat regular files. Anything else is never walked and never deleted recursively.
    # In order, until it is gone from its valid name: remove it by its exact name (a link is removed,
    # never followed); rename it into quarantine/<run>/; rename it inside the spool to a name the scan
    # alerts on and never counts or drains. It is never left under a valid spool name.
    try:
        with _io():
            _unlink(workspace, rel)
    except (RecordTampered, RecordUnavailable, RecursionError):
        try:
            _rename_aside(workspace, rel, run)
        except (RecordTampered, RecordUnavailable, RecursionError) as error:
            if not isinstance(error, RecursionError):
                _report(workspace, error, "folder", run, "writer")  # quarantine is not a clean folder
            try:
                _rename_aside(workspace, rel, run, inside=True)
            except (RecordTampered, RecordUnavailable, RecursionError) as again:
                if not isinstance(again, RecursionError):
                    _report(workspace, again, "folder", run, "writer")


def _files_in_budget(files: list[str]) -> list[str]:
    """Each entry at most 512 serialized bytes, all together at most 2048: trailing entries are dropped."""
    sizes = [len(_json(f).encode()) + 1 for f in files]
    keep = 0
    while keep < len(files) and sizes[keep] <= 512 and sum(sizes[: keep + 1]) <= 2048:
        keep += 1
    return files[:keep]


# The out-of-process hook entry's kinds: only kinds whose line can be provisional (the log's line of the call
# replaces it). A `denial` must say ok: false and `usage` carries numbers no log line checks, so both are the
# log's (and the core's) alone: from the agent's side of the trust boundary they would assert an outcome.
HOOK_KINDS = ("step", "helper.start", "helper.end")
# The only `error` a hook end may carry: a fixed code, never the tool's own text (that goes to the detail).
HOOK_ERRORS = ("tool_failed", "interrupted")


def hook_entry_filter(line: dict) -> dict | None:
    """What the hook entry takes: a hook kind only, `via` forced to hook, an outcome as hook_outcome says."""
    if not isinstance(line, dict) or line.get("kind") not in HOOK_KINDS:
        raise RecordRefused("This kind of record is not allowed here.")
    outcome = line.get("outcome")
    return dict(line, via="hook", **({"outcome": hook_outcome(outcome)} if isinstance(outcome, dict) else {}))


def hook_outcome(outcome: dict) -> dict:
    """The outcome the hook entry stores for a finished line, whatever the caller sent (activity.md,
    Precedence and dedupe): a claimed failure (`ok: false`) is kept with a fixed code (HOOK_ERRORS; any other
    error is `tool_failed`), since it only narrows trust; anything else is provisional (`ok: null`), so a hook
    line never says a call ended well. `ms` is always null (the agent's clock)."""
    if "ok" in outcome and outcome["ok"] is False:
        error = outcome["error"] if "error" in outcome else None
        return {"ok": False, "error": error if error in HOOK_ERRORS else "tool_failed", "ms": None}
    return {"ok": None, "error": None, "ms": None}


def plan_retention(runs: list[dict], now: str, keep_days: int = 90, max_mb: int = 2048) -> dict:
    plan: dict[str, list[str]] = dict(fold_first=[], delete_detail=[], delete_run=[])
    cutoff = datetime.fromisoformat(now) - timedelta(days=keep_days)
    ended = sorted((r for r in runs if r["ended"]), key=lambda r: datetime.fromisoformat(r["ended"]))
    # a run orch cannot check (legacy, unverified: `counted` false) is pruned only by age, and its size never
    # counts toward max_mb: planted big files must not push genuine runs out
    total = sum(r["detail_mb"] + r["file_mb"] for r in runs if r.get("counted", True))
    for run in ended:
        if datetime.fromisoformat(run["ended"]) < cutoff:
            plan["delete_detail"].append(run["run"])
            plan["delete_run"].append(run["run"])
            if run.get("counted", True):
                total -= run["detail_mb"] + run["file_mb"]
    for field, size in (("delete_detail", "detail_mb"), ("delete_run", "file_mb")):
        for run in ended:
            if total <= max_mb:
                break
            if run.get("counted", True) and run["run"] not in plan[field] and run[size] > 0:
                plan[field].append(run["run"])
                total -= run[size]
    plan["fold_first"] = plan["delete_run"].copy()
    return plan


def _detail_parts(workspace, run, seen_by):
    """(what is in detail/<run> that is safe to delete, its size in bytes). One entry that is not safe (a
    link, FIFO or hardlink, a name orch never writes, one that cannot be read: anything with file access can
    plant one) is reported and left out: it stays, never a veto of the run's other detail. The run's folder
    itself not being safe (a link, not a folder) raises; no folder has nothing."""
    try:
        names = _entries(workspace, ("detail", run))
    except RecordUnavailable as error:
        if error.reason != "missing":
            raise
        return [], 0
    found, total = [], 0
    for name in sorted(names):
        try:
            if not re.fullmatch(_PART, name):
                raise RecordInvalid()
            total += _size(workspace, ("detail", run, name))
        except RecordInvalid:
            _report(workspace, RecordTampered("swapped"), "folder", run, seen_by)
            continue
        except RecordTampered as error:
            _report(workspace, error, "folder", run, seen_by)
            continue
        except RecordUnavailable as error:
            if error.reason != "missing":  # cannot be read (e.g. a planted mode-000 file or folder): it stays
                _report(workspace, error, "folder", run, seen_by)
            continue
        found.append(("detail", run, name))
    return found, total


def delete_detail(workspace, runs, *, seen_by="cli"):
    """Retention: delete the detail of these runs. Every run's folder is checked first (nothing is deleted
    when one is a link or not a folder); in each, what is safe goes and what is not (a planted link, FIFO or
    hardlink) stays, reported (_detail_parts): a planted file never keeps the run's real detail past
    retention. The run's folder goes when rmdir finds it empty."""
    rels = [("detail", _name(run, _RUN)) for run in runs]
    try:
        for rel in rels:
            _detail_parts(workspace, rel[-1], seen_by)
        for rel in rels:
            for part in _detail_parts(workspace, rel[-1], seen_by)[0]:
                _rmtree(workspace, part)
            _rmdir_empty(workspace, rel)
    except (RecordTampered, RecordUnavailable) as error:
        _report(workspace, error, "folder", rel[-1], seen_by)
        raise


def _detail_file(run, file_id):
    return ("detail", _name(run, _RUN), _name(file_id, _FILE) + ".json")


@dataclass(frozen=True)
class DetailFiles:
    """What find_detail_files found, or what delete_detail_files deleted. `files`: (run, detail id) pairs
    (found: there and safe; deleted: gone). `unreadable`: runs whose detail FOLDER is not safe (a link, not a
    folder, cannot be read): every pair of them skipped. `kept`: pairs whose single FILE is not safe (a link,
    FIFO or hardlink at its name) or cannot be read: only that pair skipped, the safe files of its run are
    not. Not a tuple, so
    a caller that still unpacks an older answer fails loudly."""

    files: tuple = ()
    unreadable: tuple = ()
    kept: tuple = ()


def find_detail_files(workspace, items, *, seen_by="cli") -> ReadResult[DetailFiles]:
    """Of `items` ((run, detail id) pairs), the ones whose detail file is there, through the hardened walk:
    ReadResult of DetailFiles. Anything with file access can plant a line and a file there, so what is not
    safe is reported and skipped at its own level, never a veto of the others: a run whose detail folder is
    not safe skips that run (`unreadable`); a single file that is not safe or cannot be read skips only that
    pair (`kept`). Only the detail folder itself not being safe refuses."""
    found, unreadable, kept, runs = [], [], [], []
    try:
        try:
            _entries(workspace, ("detail",))
        except RecordUnavailable as error:
            if error.reason != "missing":
                raise
            return ReadResult("ok", DetailFiles())  # no detail at all: nothing to find
        for run, file_id in items:
            if run in unreadable:
                continue
            if run not in runs:
                try:
                    _entries(workspace, ("detail", run))  # the run's folder: a link or not a folder
                except RecordUnavailable as error:
                    if error.reason != "missing":
                        unreadable.append(run)
                        continue
                except RecordTampered as error:
                    _report(workspace, error, "folder", run, seen_by)
                    unreadable.append(run)
                    continue
                runs.append(run)
            try:
                fd = _open(workspace, _detail_file(run, file_id), "read")
            except RecordUnavailable as error:
                if error.reason != "missing":  # cannot be read (e.g. mode 000): only that pair is skipped
                    _report(workspace, error, "folder", run, seen_by)
                    kept.append((run, file_id))
                continue
            except RecordTampered as error:
                _report(workspace, error, "folder", run, seen_by)
                kept.append((run, file_id))
                continue
            _close(fd)
            found.append((run, file_id))
        return ReadResult("ok", DetailFiles(tuple(found), tuple(unreadable), tuple(kept)))
    except (RecordTampered, RecordUnavailable) as error:
        return _report(workspace, error, "folder", None, seen_by)


def ticket_detail_files(workspace, ticket, *, skip=(), seen_by="cli"):
    """ReadResult of ((run, detail id) pairs, runs whose detail folder cannot be read): every file in
    detail/<run>/ whose STORED payload belongs to `ticket` and whose name is the I4 name of its own stored
    (run, kind, id, ticket). So this ticket's own files are found also when no line points at them (orphans: a
    crash between the detail write and its line). A file of another ticket, a name orch never writes, or a
    file that is not valid is left alone, silently (it is not read as this ticket's: no alert). Runs in `skip`
    (their run file cannot be read) are not looked at; a run's detail folder that is not safe is skipped and
    returned as unreadable (no veto). The detail folder itself not being safe refuses."""
    found, unreadable = [], []
    try:
        try:
            runs = _entries(workspace, ("detail",))
        except RecordUnavailable as error:
            if error.reason != "missing":
                raise
            return ReadResult("ok", ([], []))
        for run in sorted(runs):
            if not re.fullmatch(_RUN, run) or run in skip:
                continue
            try:
                names = _entries(workspace, ("detail", run))
            except RecordUnavailable as error:
                if error.reason != "missing":
                    unreadable.append(run)
                continue
            except RecordTampered as error:
                _report(workspace, error, "folder", run, seen_by)
                unreadable.append(run)
                continue
            for name in sorted(names):
                if not re.fullmatch(_FILE + r"\.json", name):
                    continue  # a name orch never writes for a detail file (a writer's tmp_ file too)
                file_id = name[: -len(".json")]
                try:
                    value = _read_json(workspace, ("detail", run, name))
                except (RecordTampered, RecordUnavailable):
                    continue
                if (
                    _DETAIL_VALIDATOR.is_valid(value)
                    and value["run"] == run
                    and value["ticket"] == ticket
                    and detail_name(run, value["kind"], value["id"], ticket) == file_id
                ):
                    found.append((run, file_id))
        return ReadResult("ok", (found, unreadable))
    except (RecordTampered, RecordUnavailable) as error:
        return _report(workspace, error, "folder", None, seen_by)


def delete_detail_files(workspace, items, *, seen_by="cli") -> DetailFiles:
    """Delete exactly these detail files ((run, detail id) pairs), run by run UNDER THE RUN'S LOCK (the writer
    stores detail under it). Returns DetailFiles: `files` the pairs deleted by this call. A file can be
    swapped after find_detail_files, so the same levels apply here, never a veto of the others: a run whose
    detail folder (or lock) is not safe now is reported and skipped (`unreadable`); a single file that is not
    safe now (a link, FIFO, hardlink, one that cannot be read or unlinked) is reported and stays (`kept`), its
    safe siblings go. A run's detail folder goes only when rmdir finds it empty, so detail of other tickets in
    the same run (also one written in between) and a kept file stay. A file or run folder that is missing
    (retention pruned it since it was found) is already gone: not counted, never a failure. Raises only for
    the detail folder itself, a busy lock or an I/O error on a run's folder or lock."""
    found, unreadable, kept = [], [], []
    run = None
    try:
        _entries(workspace, ("detail",))  # the detail folder itself not safe: refuse with nothing deleted
        for run in dict.fromkeys(ref[0] for ref in items):
            try:
                with _lock(workspace, run) as check_lock:
                    check_lock()
                    _entries(workspace, ("detail", run))  # the run's folder: a link or not a folder skips it
                    for ref in items:
                        if ref[0] != run:
                            continue
                        check_lock()
                        try:
                            _size(workspace, _detail_file(*ref))  # missing: 0, already gone
                        except RecordTampered as error:
                            _report(workspace, error, "folder", run, seen_by)
                            kept.append(ref)
                            continue
                        except RecordUnavailable as error:
                            if error.reason != "missing":  # cannot be read now (e.g. mode 000): only it stays
                                _report(workspace, error, "folder", run, seen_by)
                                kept.append(ref)
                            continue
                        check_lock()
                        try:
                            gone = _unlink(workspace, _detail_file(*ref))  # missing: False, already gone
                        except RecordUnavailable as error:
                            _report(workspace, error, "folder", run, seen_by)
                            kept.append(ref)
                            continue
                        if gone:
                            found.append(ref)
                    check_lock()
                    _rmdir_empty(workspace, ("detail", run))
            except RecordUnavailable as error:
                if error.reason != "missing":
                    raise
            except RecordTampered as error:
                _report(workspace, error, "folder", run, seen_by)
                unreadable.append(run)
    except RecordUnavailable as error:
        if error.reason != "missing":  # missing: no detail at all (retention pruned it), nothing to delete
            _report(workspace, error, "folder", run, seen_by)
            raise
    except RecordTampered as error:
        _report(workspace, error, "folder", run, seen_by)
        raise
    return DetailFiles(tuple(found), tuple(unreadable), tuple(kept))


def record_sizes(workspace):
    """ReadResult of {"record": bytes, "detail": bytes} through the hardened walk (no record yet: zeros). A
    name orch never writes inside the record counts as changed outside orch."""
    try:
        # pending/ and quarantine/ hold what an agent can plant: only their direct entries are counted, flat
        # (one lstat each, nothing below them is walked)
        flat = ("pending", "quarantine")
        detail = _tree_size(workspace, ("detail",))  # by far the most files: looked at once
        total = detail + _tree_size(workspace, (), skip=(*flat, "detail"))
        for name in flat:
            total += _flat_size(workspace, name)
        return ReadResult("ok", dict(record=total, detail=detail))
    except RecordInvalid:
        return _report(workspace, RecordTampered("swapped"), "folder", None, "reader")
    except (RecordTampered, RecordUnavailable) as error:
        return _report(workspace, error, "folder", None, "reader")


def note_change(workspace, *, change, by, ticket, deleted):
    """One audit line for a person's change to the record (`orch.record-change/1`, e.g.
    record.delete_detail) in the unattributed daily file alerts/<day>.jsonl. Raises when it cannot be stored
    (the caller then changes nothing)."""
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    line = dict(
        v=1, schema="orch.record-change/1", at=now, change=change, by=by, ticket=ticket, deleted=deleted
    )
    if not _CHANGE_VALIDATOR.is_valid(line):
        raise RecordInvalid()
    fd = _open(workspace, ("alerts", now[:10] + ".jsonl"), "append", create_dirs=True)
    try:
        _write(fd, (_json(line) + "\n").encode())
    finally:
        _close(fd)
    return line


def _ended(events):
    states = [e for e in events if e["kind"] == "run.state"]
    last = states[-1] if states else None
    return last["at"] if last and last.get("data", {}).get("state") in ("done", "failed", "stopped") else None


def _ended_run(run, events, now):
    """When a run ended. The unattributed run of a day (`r_outside_<yyyymmdd>`, for uses outside any run) ends
    at the next 00:00Z, taken from its id and never from lines in the file (anything that can write the file
    could plant a run.state); it counts as ended only once that moment has passed."""
    m = re.fullmatch(r"r_outside_(\d{8})", run)
    if not m:
        return _ended(events)
    try:
        d = m[1]
        end = datetime.fromisoformat(f"{d[:4]}-{d[4:6]}-{d[6:]}T00:00:00+00:00") + timedelta(days=1)
        over = end <= datetime.fromisoformat(now)
    except (ValueError, TypeError):
        return None
    return f"{end:%Y-%m-%dT%H:%M:%SZ}" if over else None


def is_sealed(line) -> bool:
    """The ONE definition of "orch verified this line": it is a line of a run read through the verified view,
    not a line of a legacy run and not one made before protection. What retention, caps, counts and run state
    may believe (a hook line is sealed too: it is verified to be the hook entry's, see is_checked)."""
    return not line.get("before_protection")


def is_checked(line) -> bool:
    """The ONE definition of the computed `checked` marker (never stored): True only for a sealed, verified
    line that is not a hook line (a verified `via: hook` line is still the agent's word). Every screen,
    count and detail that shows or reads a trust marker uses this and nothing else."""
    return is_sealed(line) and line.get("via") != "hook"


def _own(events):
    """The lines orch checked (not those made before protection): the only ones retention may believe."""
    return [e for e in events if is_sealed(e)]


def _retention_end(workspace, run, read, now):
    """(when the run ended, whether its size counts toward max_mb), or None when retention must leave it
    (the run could not be read)."""
    if read.status == "ok":
        return _ended_run(run, _own(read.value), now), True
    return None


def _quiet_end(workspace, run, read, now, live):
    """_retention_end for the daily pass (ORCH-5937). A run whose end was not written (made before #6658, or
    its computer went off) counts as over at its last checked line, once that is a day old and no ticket
    claims the run (`live`)."""
    end = _retention_end(workspace, run, read, now)
    if end is None or end[0] or run in live:
        return end if run not in live else None
    try:
        at = max((e["at"] for e in _own(read.value)), key=datetime.fromisoformat)
        over = datetime.fromisoformat(at) + timedelta(days=1) <= datetime.fromisoformat(now)
    except (KeyError, TypeError, ValueError):  # no line orch checked, or a time that is none: it stays
        return end
    return (at, end[1]) if over else end


def _counted_mb(workspace, run, read, counted):
    """What of a run counts toward max_mb: only bytes a verified line vouches for (the run file's verified
    lines and the detail files its sealed lines point at, each at most _DETAIL_MAX). Anything else under
    detail/<run> or jobs/<run> can be planted: it is removed with the run, never counted (it must not push
    genuine runs out early)."""
    if not counted:
        return dict(detail_mb=0, file_mb=0)
    names = {
        e["detail"]
        for e in read.value
        if is_sealed(e) and isinstance(e.get("detail"), str) and e.get("detail_hash")
    }
    detail = 0
    for point in sorted(names):
        parts = point.split("/")
        if len(parts) != 3 or parts[:2] != ["detail", run] or not re.fullmatch(_PART, parts[2]):
            continue
        try:  # an inflated file counts no more than the most orch ever writes there
            detail += min(_file_size(workspace, tuple(parts)), _DETAIL_MAX)
        except RecordUnavailable as error:
            if error.reason != "missing":
                raise
    # the run file counts only its verified lines: junk appended to it is never counted
    lines = sum(len(_json(e)) + 1 for e in read.value if is_sealed(e))
    return dict(detail_mb=detail / 1024**2, file_mb=lines / 1024**2)


def _with_detail(workspace, runs):
    """Those of `runs` that have a detail folder: of any other there is no detail to take."""
    try:
        there = set(_entries(workspace, ("detail",)))
    except RecordUnavailable as error:
        if error.reason != "missing":
            raise
        return []
    return [run for run in runs if run in there]


def _run_bytes(workspace, run) -> int:
    """What goes with a run file: the file and its job streams."""
    return _size(workspace, ("runs", run + ".jsonl")) + _size(workspace, ("jobs", run))


def _detail_fits(workspace, max_mb) -> bool:
    """All of detail/ together is at most max_mb, by listing alone: then no run needs counting on its own
    (which opens every file). What counts toward max_mb is never more than what lies there. False when that
    cannot be told."""
    try:
        return _tree_size(workspace, ("detail",)) <= max_mb * 1024**2
    except (RecordInvalid, RecordTampered, RecordUnavailable):
        return False


def _last_at(events, now) -> str:
    """The time of the last line; `now` when it cannot be told (the run then counts as the newest)."""
    try:
        return max((e["at"] for e in events), key=datetime.fromisoformat)
    except (KeyError, TypeError, ValueError):
        return now


def _last_of(runs, held) -> set[str]:
    """The newest run of each ticket in `held`: the session that works on it, or waits for an answer."""
    newest: dict[str, str] = {}
    for run in sorted(runs, key=lambda r: datetime.fromisoformat(r["last"])):
        for ticket in run["tickets"] & held:
            newest[ticket] = run["run"]
    return {newest[ticket] for ticket in newest}


def apply_retention(
    workspace,
    now,
    keep_days,
    max_mb,
    fold: Callable[[str, list[dict]], Any],
    details_only: bool = False,
    live: frozenset[str] = frozenset(),
    held: frozenset[str] = frozenset(),
    dry_run: bool = False,
    rest: Callable[[], Any] = lambda: None,
    may_go: Callable[[str, ReadResult], bool] | None = None,
):
    """Apply retention; fold must be idempotent per run because skipped runs may retry. details_only: the
    detail folders go and the run files stay, but for those `may_go` (run, its read) says yes to: once such a
    run is over for keep_days it is folded and its run file goes too (#6658), by age alone, never for size. A
    run that went quiet counts as over (_quiet_end), never one in `live`. With details_only also: `held`,
    tickets that are worked on or wait (the newest run of each stays); `dry_run`, only say what would go;
    `rest`, called after every run, so a background pass can leave the computer room. Each run is done on its
    own: a pass that is stopped halfway has lost nothing, and the next one goes on with what is still
    there."""
    if dry_run and not details_only:
        raise ValueError("a dry run is for the details only")

    def end_of(run, read):
        if details_only:
            return _quiet_end(workspace, run, read, now, live)
        return _retention_end(workspace, run, read, now)

    result = dict(
        fold_first=[], delete_detail=[], delete_run=[], status="ok", reason=None, message=None, alert=None
    )
    if details_only:
        result.update(freed_mb=0.0, files=0, runs_mb=0.0)

    def folds(run, read):
        """This run's file may go too, once it is old enough (with details_only)."""
        return may_go is not None and may_go(run, read)

    def failed(read):
        if read.status == "ok":  # read, but changed outside orch: kept and reported
            reason = read.reason if read.reason in ("content", "removed", "old_key") else "content"
            read = ReadResult("tampered", reason=reason, message=_MESSAGES[reason])
        if result["status"] == "ok":
            result.update(status=read.status, reason=read.reason, message=read.message, alert=read.alert)

    listed = list_runs(workspace)
    if listed.status != "ok":
        failed(listed)
        return result
    names = listed.value
    if details_only:
        try:
            there = {run + ".jsonl" for run in _with_detail(workspace, names)}
            if may_go is not None:
                # worth a look only: how old a run is comes from its checked lines, never from this time
                before = datetime.fromisoformat(now) - timedelta(days=keep_days)
                there |= {*_written_before(workspace, ("runs",), before)}
            names = [run for run in names if run + ".jsonl" in there]
        except (RecordTampered, RecordUnavailable) as error:
            failed(_report(workspace, error, "folder", None, "retention"))
            return result
    fits = details_only and _detail_fits(workspace, max_mb)
    runs = []
    for run in names:
        rest()
        read = read_run(workspace, run, seen_by="retention")
        try:
            end = end_of(run, read)
        except (RecordTampered, RecordUnavailable) as error:
            failed(_report(workspace, error, "folder", run, "retention"))
            continue
        if run in live:
            continue
        if (
            end is None or read.changed - read.rejected > 0 or read.removed
        ):  # changed outside orch: never pruned, stays reported
            failed(read)
            continue
        if dry_run and read.pending:  # the pass itself leaves it too
            continue
        own = _own(read.value)
        try:
            runs.append(
                dict(
                    run=run,
                    ended=end[0],
                    counted=end[1],
                    tickets={e["ticket"] for e in own if e.get("ticket")},
                    last=_last_at(own, now),
                    folds=details_only and folds(run, read),
                    **(dict(detail_mb=0, file_mb=0) if fits else _counted_mb(workspace, run, read, end[1])),
                )
            )
        except (RecordTampered, RecordUnavailable) as error:
            failed(_report(workspace, error, "folder", run, "retention"))
    if (
        details_only
    ):  # the run files stay: counted, they alone could fill max_mb and take every detail with them
        stay = _last_of(runs, held)
        runs = [r | {"file_mb": 0} | ({"ended": None} if r["run"] in stay else {}) for r in runs]
    plan = plan_retention(runs, now, keep_days, max_mb)
    if details_only:
        # the runs over for keep_days (planned by age, never by size: file_mb is 0) that may go
        go = {r["run"] for r in runs if r["folds"]}
        plan["delete_run"] = [run for run in plan["delete_run"] if run in go]
        plan["fold_first"] = plan["delete_run"].copy()
    if dry_run:
        for run in plan["delete_detail"]:
            rest()
            try:
                parts, size = _detail_parts(workspace, run, "retention")
                if run in plan["delete_run"]:
                    result["runs_mb"] += _run_bytes(workspace, run) / 1024**2
                    result["delete_run"].append(run)
            except (RecordTampered, RecordUnavailable) as error:
                failed(_report(workspace, error, "folder", run, "retention"))
                continue
            if parts:
                result["delete_detail"].append(run)
                result["files"] += len(parts)
                result["freed_mb"] += size / 1024**2
        return result
    snapshots = {r["run"]: r["ended"] for r in runs}
    for run in dict.fromkeys(plan["fold_first"] + plan["delete_detail"]):
        rest()
        try:
            with _lock(workspace, run) as check_lock:
                _reject_bad_spool(workspace, run, check_lock)  # only entries orch made can block a run
                read = read_run(workspace, run, seen_by="retention")
                end = end_of(run, read)
                if end is None or read.changed - read.rejected > 0 or read.removed:
                    failed(read)
                    continue
                if read.pending:
                    failed(ReadResult("unavailable", reason="pending", message=_MESSAGES["pending"]))
                    continue
                ended_now = end[0]
                if not ended_now or ended_now != snapshots[run]:
                    continue
                # Check every deletion target before invoking the irreversible fold. In detail/<run> only the
                # run's folder can refuse; a planted file in it is skipped (delete_detail), never a veto.
                check_lock()
                parts, size = _detail_parts(workspace, run, "retention")
                if (
                    details_only and not parts and run not in plan["delete_run"]
                ):  # nothing of orch's own left in it (a pass stopped there)
                    check_lock()
                    _rmdir_empty(workspace, ("detail", run))
                    continue
                check_lock()
                _pending_preflight(workspace, run)
                for rel in (("jobs", run), ("runs", run + ".jsonl")):
                    check_lock()
                    _size(workspace, rel)
                check_lock()
                if _pending_count(workspace, run):
                    failed(ReadResult("unavailable", reason="pending", message=_MESSAGES["pending"]))
                    continue
                goes = run in plan["delete_run"] and (not details_only or folds(run, read))
                if goes or not details_only:
                    fold(run, _own(read.value or []))
                check_lock()
                if _pending_count(workspace, run):
                    failed(ReadResult("unavailable", reason="pending", message=_MESSAGES["pending"]))
                    continue
                if run in plan["delete_detail"]:
                    check_lock()
                    delete_detail(workspace, [run], seen_by="retention")
                    if parts or not details_only:
                        result["delete_detail"].append(run)
                    if details_only:
                        result["freed_mb"] += size / 1024**2
                        result["files"] += len(parts)
                if goes:
                    if details_only:
                        result["runs_mb"] += _run_bytes(workspace, run) / 1024**2
                    check_lock()
                    _rmtree(workspace, ("jobs", run))
                    check_lock()
                    _unlink(workspace, ("runs", run + ".jsonl"))
                    result["delete_run"].append(run)
                    result["fold_first"].append(run)
        except RecordBusy:
            continue
        except (RecordTampered, RecordUnavailable) as error:
            failed(_report(workspace, error, "folder", run, "retention"))
    return result


# Bundled contract: installed packages do not have the repository's contracts directory.
_SCHEMA = {
    "$schema": ("https://json-schema.org/draft/2020-12/schema"),
    "$id": ("https://orch.severin.io/contracts/activity.schema.json"),
    "title": ("orch activity event v1 (orch.activity/1, one line of .orch/record/runs/<run>.jsonl)"),
    "description": (
        "One thing an agent run did, the same "
        "for every agent tool. See activity.md. "
        "Written only by the core record writer, "
        "which hides exact key values first "
        "(fail closed). Readers skip unknown "
        "kinds and keep unknown fields. text and "
        "every string are plain text (shown with "
        "textContent)."
    ),
    "$ref": "#/$defs/event",
    "$defs": {
        "event": {
            "type": "object",
            "required": [
                "v",
                "id",
                "seq",
                "run",
                "session",
                "agent",
                "parent",
                "at",
                "ticket",
                "harness",
                "via",
                "kind",
                "text",
                "used",
                "outcome",
                "detail",
                "coverage",
            ],
            "properties": {
                "v": {"const": 1},
                "id": {
                    "$ref": "#/$defs/event_id",
                    "description": (
                        "The agent tool's own tool-call id when "
                        "the source has one, else '<run>:<seq>' "
                        "(activity.md, Ids)."
                    ),
                },
                "seq": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "Position in this run file, +1 per written line, set by the single writer."
                    ),
                },
                "run": {"$ref": "#/$defs/run"},
                "session": {
                    "oneOf": [
                        {"type": "null"},
                        {"type": "string", "minLength": 1, "maxLength": 128, "pattern": "^[A-Za-z0-9_.:-]+$"},
                    ],
                    "description": "The agent tool's session id, or null.",
                },
                "agent": {"$ref": "#/$defs/agent"},
                "parent": {
                    "oneOf": [{"type": "null"}, {"$ref": "#/$defs/agent"}],
                    "description": ("Who started this agent: null for main, else main or another helper."),
                },
                "at": {"$ref": "#/$defs/time"},
                "ticket": {"type": "string", "pattern": "^t_[a-z0-9]{6,16}$"},
                "harness": {
                    "type": "string",
                    "pattern": "^[a-z][a-z0-9-]{0,31}$",
                    "description": (
                        "Adapter name of the run "
                        "(agent-adapter.schema.json key or "
                        "[agents.<name>] entry); 'generic' for a "
                        "user entry; 'none' for a job run "
                        "without an agent."
                    ),
                },
                "via": {
                    "enum": ["hook", "log", "broker", "job", "core"],
                    "description": (
                        "Who wrote it: hook = the tool's own "
                        "hook (instant), log = a collector "
                        "reading the tool's log or stream, "
                        "broker = orch secret, job = orch job / "
                        "$ORCH_EVENTS, core = orch itself "
                        "(ticket changes, run state, take-over)."
                    ),
                },
                "kind": {"$ref": "#/$defs/kind"},
                "text": {
                    "type": "string",
                    "maxLength": 500,
                    "pattern": "^[^\\u0000-\\u001f\\u007f]*$",
                    "description": ("Short display line, one line, key values hidden."),
                },
                "used": {
                    "oneOf": [
                        {"type": "null"},
                        {
                            "type": "object",
                            "required": ["kind", "name", "action", "source", "version"],
                            "additionalProperties": False,
                            "properties": {
                                "kind": {
                                    "enum": ["skill", "tool", "mcp", "key", "helper"],
                                    "description": (
                                        "Shown as Skill, Tool, Connection, Key, "
                                        "Helper (wording: 'MCP' only under "
                                        "Details)."
                                    ),
                                },
                                "name": {"$ref": "#/$defs/name"},
                                "action": {
                                    "oneOf": [{"type": "null"}, {"$ref": "#/$defs/name"}],
                                    "description": (
                                        "Tool of a connection (read_file), key "
                                        "delivery (env, file, exec, get), or "
                                        "null."
                                    ),
                                },
                                "source": {
                                    "enum": ["harness", "admin", "workspace", "builtin", "marketplace"],
                                    "description": (
                                        "harness = the agent tool's own "
                                        "settings, admin = shared by the admin, "
                                        "workspace = this workspace, builtin = "
                                        "part of orch or of the agent tool, "
                                        "marketplace = an installed add-on."
                                    ),
                                },
                                "version": {
                                    "oneOf": [{"type": "null"}, {"$ref": "#/$defs/version"}],
                                    "description": (
                                        "Content hash of the skill or connection "
                                        "config at the time of use "
                                        "(inventory.md)."
                                    ),
                                },
                            },
                        },
                    ]
                },
                "outcome": {
                    "oneOf": [
                        {"type": "null"},
                        {
                            "type": "object",
                            "required": ["ok", "error", "ms"],
                            "additionalProperties": False,
                            "properties": {
                                "ok": {
                                    "type": ["boolean", "null"],
                                    "description": ("null = finished, result unknown to the source."),
                                },
                                "error": {
                                    "oneOf": [
                                        {"type": "null"},
                                        {
                                            "type": "string",
                                            "minLength": 1,
                                            "maxLength": 300,
                                            "pattern": "^[^\\u0000-\\u001f\\u007f]*$",
                                        },
                                    ]
                                },
                                "ms": {"oneOf": [{"type": "null"}, {"type": "integer", "minimum": 0}]},
                            },
                        },
                    ],
                    "description": (
                        "null = started, not finished yet. A "
                        "later line with the same id and kind "
                        "carries the outcome (activity.md, "
                        "Dedupe)."
                    ),
                },
                "detail": {
                    "oneOf": [
                        {"type": "null"},
                        {"type": "string", "pattern": ("^detail/r_[a-z0-9_]{6,32}/[0-9a-f]{32}\\.json$")},
                    ],
                    "description": (
                        "Full payload file, relative to .orch/record/; null = details not available."
                    ),
                },
                "coverage": {
                    "enum": ["full", "partial"],
                    "description": (
                        "full = the source saw everything of "
                        "this step; partial = something is "
                        "missing (no chat text, cut output, no "
                        "helper)."
                    ),
                },
                "data": {
                    "type": "object",
                    "description": ("Per-kind fields (activity.md, Kinds). Unknown fields are kept."),
                },
                "conflict": {
                    "type": "boolean",
                    "description": (
                        "The hook and log lines of one call "
                        "disagree; both are kept, this (log) "
                        "line is the one to believe."
                    ),
                },
                "detail_lost": {
                    "type": "boolean",
                    "description": (
                        "true = a full payload existed but could "
                        "not be stored (name collision with "
                        "another event's file, write problem, "
                        "too large); the line is kept with "
                        "detail null (activity.md, Detail files)."
                    ),
                },
                "files": {"$ref": "#/$defs/files"},
                "detail_hash": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{32}$",
                    "description": (
                        "First 16 bytes of sha256 of the detail "
                        "file's exact bytes, lowercase hex; "
                        "present iff detail is non-null "
                        "(activity.md, Authenticated record). "
                        "Inside the MAC."
                    ),
                },
                "auth": {
                    "$ref": "#/$defs/auth",
                    "description": (
                        "The record MAC suffix of a sealed line "
                        "(activity.md, Authenticated record). "
                        "The event body that is MACed never "
                        "contains it; use $defs/sealed_event to "
                        "require it."
                    ),
                },
            },
            "allOf": [
                {
                    "if": {"properties": {"detail": {"type": "null"}}, "required": ["detail"]},
                    "then": {"not": {"required": ["detail_hash"]}},
                },
                {
                    "if": {"properties": {"agent": {"const": "main"}}},
                    "then": {"properties": {"parent": {"type": "null"}}},
                    "else": {"properties": {"parent": {"$ref": "#/$defs/agent"}}},
                },
                {
                    "if": {"properties": {"kind": {"const": "step"}}},
                    "then": {
                        "properties": {
                            "via": {"enum": ["hook", "log"]},
                            "used": {
                                "type": "object",
                                "properties": {"kind": {"enum": ["skill", "tool", "mcp"]}},
                            },
                        }
                    },
                    "else": {"not": {"required": ["files"]}},
                },
                {
                    "if": {"properties": {"kind": {"enum": ["task.start", "task.done"]}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "core"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["check"],
                                        "properties": {
                                            "check": {"type": "string", "pattern": "^c[0-9]{1,4}$"}
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "ask"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "core"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["q"],
                                        "properties": {"q": {"type": "string", "pattern": "^q[0-9]{1,4}$"}},
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "denial"}}},
                    "then": {
                        "properties": {"outcome": {"type": "object", "properties": {"ok": {"const": False}}}}
                    },
                },
                {
                    "if": {"properties": {"kind": {"enum": ["helper.start", "helper.end"]}}},
                    "then": {
                        "properties": {
                            "agent": {"pattern": "^h_[0-9]{1,4}$"},
                            "used": {"type": "object", "properties": {"kind": {"const": "helper"}}},
                        }
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "run.state"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["state"],
                                        "properties": {
                                            "state": {
                                                "enum": [
                                                    "starting",
                                                    "working",
                                                    "waiting_you",
                                                    "idle",
                                                    "done",
                                                    "failed",
                                                    "stopped",
                                                ]
                                            }
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            }
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "usage"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "data": {
                                "anyOf": [
                                    {
                                        "anyOf": [{"required": ["used"]}, {"required": ["tokens_in"]}],
                                        "properties": {
                                            "used": {"type": "number", "minimum": 0, "maximum": 1},
                                            "window": {"type": "string", "maxLength": 32},
                                            "status": {"enum": ["ok", "warning", "limited"]},
                                            "tokens_in": {"type": "integer", "minimum": 0},
                                            "tokens_out": {"type": "integer", "minimum": 0},
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            }
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "key.use"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "broker"},
                            "detail": {"type": "null"},
                            "used": {
                                "type": "object",
                                "required": ["kind"],
                                "properties": {
                                    "kind": {"const": "key"},
                                    "action": {"enum": ["env", "file", "exec", "get"]},
                                    "source": {"enum": ["workspace", "admin"]},
                                },
                            },
                            "outcome": {"type": "object"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["profile", "command"],
                                        "additionalProperties": False,
                                        "properties": {
                                            "profile": {"$ref": "#/$defs/name"},
                                            "command": {
                                                "oneOf": [
                                                    {"type": "null"},
                                                    {"type": "string", "pattern": "^[A-Za-z0-9_.+-]{1,64}$"},
                                                ],
                                                "description": (
                                                    "Base name of the program the key was "
                                                    "handed to; never its arguments."
                                                ),
                                            },
                                            "skill": {"oneOf": [{"type": "null"}, {"$ref": "#/$defs/name"}]},
                                            "refused": {
                                                "enum": [
                                                    "not_in_profile",
                                                    "get_off",
                                                    "get_to_terminal",
                                                    "missing",
                                                    "too_short",
                                                    "switched_off",
                                                    "agent_command",
                                                    "other_ticket",
                                                    "get_agent",
                                                ]
                                            },
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "secret.change"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "broker"},
                            "detail": {"type": "null"},
                            "used": {"type": "null"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["action", "profile", "by"],
                                        "additionalProperties": False,
                                        "properties": {
                                            "action": {
                                                "enum": [
                                                    "profile.set",
                                                    "profile.remove",
                                                    "profile.get_enable",
                                                    "profile.get_disable",
                                                    "profile.agents_enable",
                                                    "profile.agents_disable",
                                                    "profile.ticket_add",
                                                    "profile.ticket_remove",
                                                ]
                                            },
                                            "profile": {"$ref": "#/$defs/name"},
                                            "by": {
                                                "type": "string",
                                                "pattern": "^(human:.+|reset)$",
                                                "maxLength": 64,
                                                "description": (
                                                    "human:<name> from the proof, or reset (no proof)."
                                                ),
                                            },
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "job"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "job"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["job", "type", "state"],
                                        "properties": {
                                            "job": {"type": "string", "pattern": "^j_[a-z0-9]{6,32}$"},
                                            "type": {
                                                "enum": [
                                                    "start",
                                                    "step",
                                                    "progress",
                                                    "artifact",
                                                    "metric",
                                                    "table",
                                                    "link",
                                                    "log",
                                                    "end",
                                                    "lost",
                                                ]
                                            },
                                            "state": {
                                                "enum": ["running", "ok", "failed", "cancelled", "lost"]
                                            },
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
                {
                    "if": {"properties": {"kind": {"const": "session.input"}}},
                    "then": {
                        "required": ["data"],
                        "properties": {
                            "via": {"const": "core"},
                            "used": {"type": "null"},
                            "detail": {"type": "null"},
                            "data": {
                                "anyOf": [
                                    {
                                        "required": ["by", "from", "since", "ended", "reason", "keys"],
                                        "additionalProperties": False,
                                        "properties": {
                                            "by": {
                                                "type": "string",
                                                "pattern": "^human:[^\\u0000-\\u001f]{1,58}$",
                                                "description": "Only a person can take over.",
                                            },
                                            "from": {"const": "local-page"},
                                            "since": {"$ref": "#/$defs/time"},
                                            "ended": {"$ref": "#/$defs/time"},
                                            "reason": {
                                                "enum": [
                                                    "released",
                                                    "idle",
                                                    "run-ended",
                                                    "switched-off",
                                                    "locked-by-admin",
                                                ]
                                            },
                                            "keys": {
                                                "type": "integer",
                                                "minimum": 0,
                                                "description": (
                                                    "How many key presses were sent. The "
                                                    "typed text is never stored."
                                                ),
                                            },
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["cut"],
                                        "additionalProperties": False,
                                        "properties": {"cut": {"const": True}},
                                    },
                                ]
                            },
                        },
                    },
                },
            ],
        },
        "auth": {
            "type": "object",
            "additionalProperties": False,
            "required": ["k", "p", "m"],
            "properties": {
                "k": {
                    "type": "string",
                    "pattern": "^[0-9a-f]{8}$",
                    "description": "Key id of the record subkey.",
                },
                "p": {
                    "type": "string",
                    "pattern": "^[A-Za-z0-9_-]{43}$",
                    "description": ("MAC of the previous line of the chain (the genesis MAC for the first)."),
                },
                "m": {
                    "type": "string",
                    "pattern": "^[A-Za-z0-9_-]{43}$",
                    "description": ("HMAC-SHA256 over the line's exact body bytes, run, seq and p."),
                },
            },
        },
        "event_body": {
            "allOf": [
                {"$ref": "#/$defs/event"},
                {"not": {"required": ["auth"]}},
                {
                    "if": {"properties": {"detail": {"type": "string"}}, "required": ["detail"]},
                    "then": {"required": ["detail_hash"]},
                },
            ],
            "description": (
                "What the writer validates and MACs: the "
                "event as it is written, without auth. "
                "detail_hash is required iff detail is "
                "non-null."
            ),
        },
        "sealed_event": {
            "allOf": [
                {"$ref": "#/$defs/event"},
                {"required": ["auth"]},
                {
                    "if": {"properties": {"detail": {"type": "string"}}, "required": ["detail"]},
                    "then": {"required": ["detail_hash"]},
                },
            ],
            "description": (
                "One line of runs/<run>.jsonl as stored "
                "once sealed. A reader checks the MAC "
                "before it trusts any field."
            ),
        },
        "time": {"type": "string", "format": "date-time", "pattern": "Z$"},
        "kind": {
            "enum": [
                "step",
                "task.start",
                "task.done",
                "ask",
                "denial",
                "helper.start",
                "helper.end",
                "run.state",
                "usage",
                "key.use",
                "secret.change",
                "job",
                "session.input",
            ]
        },
        "run": {"type": "string", "pattern": "^r_[a-z0-9_]{6,32}$"},
        "agent": {"type": "string", "pattern": "^(main|h_[0-9]{1,4})$"},
        "event_id": {"type": "string", "minLength": 1, "maxLength": 160, "pattern": "^[A-Za-z0-9_.:-]+$"},
        "name": {
            "type": "string",
            "minLength": 1,
            "maxLength": 128,
            "pattern": "^[^\\u0000-\\u001f\\u007f<>]+$",
        },
        "version": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
        "files": {
            "type": "array",
            "maxItems": 8,
            "items": {"$ref": "#/$defs/file_path"},
            "description": (
                "Only on kind step: the workspace files "
                "or folders the step named, display "
                "only, never used for access decisions "
                "(activity.md, Files)."
            ),
        },
        "file_path": {
            "type": "string",
            "minLength": 1,
            "maxLength": 260,
            "pattern": (
                "^(?![A-Za-z]:)(?![A-Za-z][A-Za-z0-9+.-]*"
                ":)(?![~$])(?!/)(?!(?:.*/)?\\.\\.(?:/|$))[^"
                "\\u0000-\\u001f\\u007f-\\u009f\\u00ad\\u0600-\\"
                "u0605\\u061c\\u06dd\\u070f\\u0890-\\u0891\\u08"
                "e2\\u180e\\u200b-\\u200f\\u2028-\\u202e\\u2060"
                "-\\u2064\\u2066-\\u206f\\ufeff\\ufff9-\\ufffb\\"
                "\\]+$"
            ),
            "description": (
                "Workspace-relative POSIX path: no "
                "leading /, no .. segment, no backslash, "
                "no start with ~ $ or a scheme or drive "
                "letter (file: C:), no Unicode control "
                "or format character (Cc Cf Zl Zp: bidi "
                "overrides, zero-width), NFC. The writer "
                "enforces the full rule "
                "(record_files.file_ok); this pattern "
                "lists the BMP characters."
            ),
        },
        "detail_file": {
            "type": "object",
            "required": ["v", "id", "run", "kind", "ticket", "input", "output", "truncated", "hidden"],
            "additionalProperties": False,
            "description": (
                "One file "
                ".orch/record/detail/<run>/<file "
                "name>.json: the full payload of one "
                "event, key values hidden. The file name "
                "is lowercase hex only (activity.md, "
                "Detail files); id, kind and ticket are "
                "stored here so a reader can verify the "
                "file belongs to the event."
            ),
            "properties": {
                "v": {"const": 1},
                "id": {"$ref": "#/$defs/event_id"},
                "run": {"$ref": "#/$defs/run"},
                "kind": {"$ref": "#/$defs/kind"},
                "ticket": {
                    "type": "string",
                    "pattern": "^t_[a-z0-9]{6,16}$",
                    "description": ("The ticket of the event; part of the file name (activity.md, I4)."),
                },
                "input": {"description": ("What went in (tool input, prompt, command), any JSON.")},
                "output": {"description": ("What came out (tool result, chat text), any JSON.")},
                "truncated": {"type": "boolean", "description": "true = cut at the 1 MB per-file cap."},
                "hidden": {
                    "type": "integer",
                    "minimum": 0,
                    "description": ("How many key values were hidden in this file."),
                },
                "checked": {
                    "type": "boolean",
                    "description": (
                        "Computed by the reader, never stored: false when the detail was made before orch "
                        "checked it (not checked, before protection)."
                    ),
                },
            },
        },
        "record_alert": {
            "type": "object",
            "additionalProperties": False,
            "required": ["v", "schema", "at", "target", "run", "reason", "seen_by", "message"],
            "properties": {
                "v": {"const": 1},
                "schema": {"const": "orch.record-alert/1"},
                "at": {"$ref": "#/$defs/time"},
                "target": {"enum": ["run", "detail", "meta", "lock", "folder", "alerts"]},
                "run": {"oneOf": [{"type": "null"}, {"$ref": "#/$defs/run"}]},
                "reason": {
                    "enum": [
                        "link",
                        "reparse",
                        "hardlink",
                        "foreign_owner",
                        "not_regular",
                        "not_dir",
                        "swapped",
                        "content",
                        "removed",
                        "unverified",
                        "old_key",
                    ]
                },
                "seen_by": {"enum": ["writer", "reader", "retention", "cli"]},
                "message": {
                    "const": (
                        "Some records of this run were changed "
                        "outside orch. To be safe, orch does not "
                        "show them. Nothing was deleted."
                    )
                },
            },
        },
        "record_change": {
            "type": "object",
            "additionalProperties": False,
            "description": (
                "One audit line in "
                "alerts/<YYYY-MM-DD>.jsonl for a "
                "person's proven change to the record "
                "(activity.md, Delete detail). No path, "
                "no record content."
            ),
            "required": ["v", "schema", "at", "change", "by", "ticket", "deleted"],
            "properties": {
                "v": {"const": 1},
                "schema": {"const": "orch.record-change/1"},
                "at": {"$ref": "#/$defs/time"},
                "change": {"enum": ["record.delete_detail"]},
                "by": {"type": "string", "pattern": "^human:[^\\u0000-\\u001f]{1,58}$"},
                "ticket": {"type": "string", "pattern": "^t_[a-z0-9]{6,16}$"},
                "deleted": {"type": "integer", "minimum": 0},
            },
        },
        "read_status": {
            "type": "object",
            "additionalProperties": False,
            "required": ["run", "status", "reason", "message"],
            "properties": {
                "pending": {"type": "integer", "minimum": 0},
                "changed": {"type": "integer", "minimum": 0},
                "removed": {"type": "integer", "minimum": 0},
                "run": {"oneOf": [{"type": "null"}, {"$ref": "#/$defs/run"}]},
                "status": {"enum": ["ok", "unavailable", "tampered"]},
                "reason": {
                    "enum": [
                        "missing",
                        "io",
                        "skipped",
                        "pending",
                        "link",
                        "reparse",
                        "hardlink",
                        "foreign_owner",
                        "not_regular",
                        "not_dir",
                        "swapped",
                        "content",
                        "removed",
                        "unverified",
                        "old_key",
                        "unchecked",
                    ]
                },
                "message": {"type": "string", "maxLength": 500},
            },
        },
        "record_meta": {
            "type": "object",
            "additionalProperties": False,
            "required": ["schema", "since", "keep_days", "max_mb"],
            "properties": {
                "schema": {"const": "orch.record/1"},
                "since": {"$ref": "#/$defs/time"},
                "keep_days": {"type": "integer", "minimum": 0},
                "max_mb": {"type": "integer", "minimum": 0},
            },
        },
    },
}

_VALIDATOR = Draft202012Validator(_SCHEMA, format_checker=FormatChecker())
_BODY_VALIDATOR = Draft202012Validator(
    {"$ref": "#/$defs/event_body", "$defs": _SCHEMA["$defs"]}, format_checker=FormatChecker()
)
_DETAIL_VALIDATOR = Draft202012Validator(
    {"$ref": "#/$defs/detail_file", "$defs": _SCHEMA["$defs"]}, format_checker=FormatChecker()
)
_META_VALIDATOR = Draft202012Validator(
    {"$ref": "#/$defs/record_meta", "$defs": _SCHEMA["$defs"]}, format_checker=FormatChecker()
)
_CHANGE_VALIDATOR = Draft202012Validator(
    {"$ref": "#/$defs/record_change", "$defs": _SCHEMA["$defs"]}, format_checker=FormatChecker()
)
