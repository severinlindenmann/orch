"""The ONE reader for a file inside a ticket's folder (.orch/tickets/<id>/<folder>/<name>) or a space's files.

Used wherever a file a person or an agent could have tampered with is read and shown or sent (the phone view
of proof files, the dashboard's Artifacts tab). The rules are enforced here and nowhere else:

- the path has exactly that shape: a ticket id, a folder in FOLDERS, a name of plain parts (no `..`, no drive,
  no `:`, no backslash, no NUL);
- the folders are opened one by one from the workspace with dir_fd, each with O_NOFOLLOW|O_DIRECTORY, so a
  folder swapped for a link while we look is refused, never followed (Windows: every part is checked for
  links, the real path is contained, the file is re-checked after open);
- the file is opened O_NOFOLLOW|O_NONBLOCK (a FIFO never hangs the reader), must be a regular file with
  exactly one name (a hard link to .orch/secrets/... is refused), and is read from that handle up to
  `max_bytes`.
"""

from __future__ import annotations

import contextlib
import os
import re
import stat
from pathlib import Path, PureWindowsPath

FOLDERS = ("artifacts", "evidence", "files")
_ID_RE = re.compile(r"^t_[a-z0-9]{6,16}$")
_DIR_FD = True  # tests turn it off to run the Windows path on POSIX


class TooLarge(Exception):
    """The file is bigger than the cap."""


def _parts(name) -> list[str] | None:
    if not isinstance(name, str) or not name or len(name) > 240:
        return None
    if ":" in name or "\\" in name or "\0" in name or name.startswith("/"):
        return None
    parts = name.split("/")
    for p in parts:
        if p in ("", ".", "..") or PureWindowsPath(p).drive or PureWindowsPath(p).anchor:
            return None
    return parts


def read_ticket_file(root: Path, tid: str, folder: str, name, max_bytes: int) -> bytes | None:
    """The bytes of .orch/tickets/<tid>/<folder>/<name>, or None when the rules above refuse it.
    Raises TooLarge when it is a fine file over `max_bytes`."""
    parts = _parts(name)
    if parts is None or folder not in FOLDERS or not isinstance(tid, str) or not _ID_RE.fullmatch(tid):
        return None
    head = [".orch", "tickets", tid, folder]
    return _read_parts(root, head, parts, max_bytes)


def read_space_file(root: Path, sid: str, name, max_bytes: int) -> bytes | None:
    """The bytes of .orch/spaces/<sid>/files/<name> (a to-do's file), by the same rules. The caller checked
    `sid` and `name` (spaces._file)."""
    parts = _parts(name)
    if parts is None or len(parts) != 1 or _parts(sid) != [sid]:
        return None
    return _read_parts(root, [".orch", "spaces", sid, "files"], parts, max_bytes)


def open_file_ref(root: Path, path: str, max_bytes: int) -> bytes | None:
    """Read a project file without following symlinks or exposing orch/git state."""
    parts = _parts(path)
    if parts is None or any(p.rstrip(". ").lower() in (".orch", ".git") for p in parts):
        return None
    return _read_parts(root, [], parts, max_bytes)


def file_ref_ok(root: Path, path) -> bool:
    """The add/show-time twin of open_file_ref's rules: every part plain, none named .orch or .git, no part a
    link, and the real path not inside the workspace's .orch folder. Nothing is opened or read."""
    parts = _parts(path)
    if parts is None or any(p.rstrip(". ").lower() in (".orch", ".git") for p in parts):
        return False
    if not (_DIR_FD and os.open in os.supports_dir_fd and hasattr(os, "O_DIRECTORY")) and any(
        "~" in p for p in parts
    ):
        return False  # Windows: a short 8.3 name (ORCH~1) could be .orch, as in _read_parts
    cur = Path(os.path.realpath(root))
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            return False
    return not _inside_orch(root, cur)


def parts_inside(path: Path, *folders: Path) -> tuple[Path, tuple[str, ...]] | None:
    """The first of `folders` that `path` leads through and the parts below it, None when it leads through
    none. Followed one link at a time, so a link from outside into the workspace counts; a folder is known by
    what it is on the disk, not by its spelling (other letters on a Mac)."""
    at, *todo = Path(os.path.abspath(path)).parts
    for _ in range(1000):
        for folder in folders if todo else ():
            with contextlib.suppress(OSError):
                if os.path.samefile(at, folder):
                    return folder, tuple(todo)
        if not todo:
            return None
        step = os.path.join(at, todo.pop(0))
        if os.path.islink(step):
            step, *more = Path(os.path.abspath(os.path.join(at, os.readlink(step)))).parts
            todo = [*more, *todo]
        at = step
    return None  # links in a circle: nothing opens it


def helpers_place(path: Path, root: Path) -> tuple[Path, tuple[str, ...]] | None:
    """With the helper sandbox on: the folder limited helpers write in that `path` leads through (this
    workspace, its tickets' copies of projects, or their test folders ~/.orch-test/<ticket>-... and
    ~/orch-wt/<ticket>-...) and the parts below it. A helper may have put a link there
    to a file that is closed to it, so such a file is read without following any. Else None."""
    from orch import sandbox, worktrees

    if not sandbox.any_on(root):
        return None
    copies = worktrees.copies_dir(root)
    own = [Path.home() / d for d in (".orch-test", "orch-wt")]  # as sandbox_macos opens them (_COPIES)
    return parts_inside(path, Path(root), *([copies] if copies else []), *own)


def read_unlinked(folder: Path, parts: tuple[str, ...], max_bytes: int) -> bytes | None:
    """A file a person named, `parts` below `folder`: no link is followed. Any name goes, orch's own folders
    too (a ticket's evidence); what may leave is the caller's check."""
    return _read_parts(folder, list(parts[:-1]), [parts[-1]], max_bytes)


def _inside_orch(root: Path, p: Path) -> bool:
    orch = Path(os.path.realpath(root)) / ".orch"
    real = Path(os.path.realpath(p))
    return real == orch or orch in real.parents


def _read_parts(root: Path, head: list[str], parts: list[str], max_bytes: int) -> bytes | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    dir_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0)
    fds: list[int] = []
    try:
        if _DIR_FD and os.open in os.supports_dir_fd and hasattr(os, "O_DIRECTORY"):
            fds.append(os.open(os.path.realpath(root), os.O_RDONLY | os.O_DIRECTORY))
            for part in [*head, *parts[:-1]]:
                fds.append(os.open(part, dir_flags, dir_fd=fds[-1]))
            fd = os.open(parts[-1], flags, dir_fd=fds[-1])
        else:  # Windows: no dir_fd. Check every part for links, contain the real path, re-check after open
            if any("~" in p for p in [*head, *parts]):
                return None
            base = Path(os.path.realpath(root))
            cur = base
            for part in [*head, *parts]:
                cur = cur / part
                if cur.is_symlink():
                    return None
            real = Path(os.path.realpath(cur))
            allowed = base.joinpath(*head)
            if allowed not in real.parents or (base / ".orch" / "secrets") in (real, *real.parents):
                return None
            if not head and any(base / p in (real, *real.parents) for p in (".orch", ".git")):
                return None
            before = os.lstat(real)
            if not stat.S_ISREG(before.st_mode):
                return None
            fd = os.open(real, flags)
            try:
                st = os.fstat(fd)
            except OSError:
                os.close(fd)
                raise
            if (st.st_dev, st.st_ino) != (before.st_dev, before.st_ino):
                os.close(fd)
                return None
    except OSError:
        return None
    finally:
        for d in fds:
            os.close(d)
    try:
        st = os.fstat(fd)
    except OSError:
        os.close(fd)
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:  # a folder, a FIFO, a device, a hard link: refused
        os.close(fd)
        return None
    with os.fdopen(fd, "rb") as f:
        if st.st_size > max_bytes:
            raise TooLarge
        data = f.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise TooLarge
    return data
