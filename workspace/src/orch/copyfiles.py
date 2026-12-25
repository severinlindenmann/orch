"""ORCH-4726: all files of a ticket are in one place, its files folder (.orch/tickets/<id>/artifacts/).

A helper often works in a copy of the project and writes `.orch/tickets/<id>/artifacts/report.html` by its
relative path: the file lands in the copy, never shows on the ticket and goes away with the copy. `gather`
brings such files into the ticket's own folder. Nothing moves: the file in the copy stays, so a helper that
goes on writing it is never disturbed, and its next version replaces the one gathered before. A file somebody
else changed on the ticket is never overwritten: the copy's version is kept beside it as "name-2".

Looked at: this ticket's own copy (made by orch) and the folder orch was called in, upwards (helpers make
their own worktrees too). Links, dot files and files over 25 MB stay where they are, and so does what git
tracks there (it comes back with git). A failure never stops the step that called this: the next call tries
again.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from pathlib import Path

from orch.errors import Refused

MAX_FILES = 500  # files brought in one call; the next call goes on with the rest
MAX_BYTES = 200 * 1024 * 1024  # the same for their size together
MAX_UP = 12  # folders looked at from the current one upwards


def _folders(root: Path, tid: str) -> list[tuple[Path, bool]]:
    """[(folder that holds .orch/tickets/<tid>/artifacts, made by orch)], never the workspace itself."""
    from orch import tickets, worktrees

    found: list[tuple[Path, bool]] = []
    own = tickets._own_copy(root, tid)  # noqa: SLF001 - the one lookup of a ticket's own copy
    if own is not None:
        found.append((own, True))
        for e in (worktrees.registry(root).get(tid) or {}).get("paths") or []:
            if e.get("sub") and "project" not in e:  # the workspace is a sub-folder of its git project
                found.append((own / e["sub"], True))
    with contextlib.suppress(OSError):
        here = Path.cwd().resolve()
        found += [(d, False) for d in (here, *here.parents)[:MAX_UP]]
    real = Path(os.path.realpath(root)) / ".orch"
    out: list[tuple[Path, bool]] = []
    for base, ours in found:
        orch, art = base / ".orch", base / ".orch" / "tickets" / tid / "artifacts"
        with contextlib.suppress(OSError):
            if not art.is_dir() or (real.exists() and os.path.samefile(orch, real)):
                continue
            if not any(os.path.samefile(base, b) for b, _ in out):
                out.append((base, ours))
    return out


def _tracked(base: Path, tid: str) -> set[str] | None:
    """Files git tracks in the folder of a worktree a helper made; None when git could not say."""
    from orch import worktrees

    head = f".orch/tickets/{tid}/artifacts"
    rc, _, _ = worktrees._git(["rev-parse", "--git-dir"], base, read_only=True, filters=False)  # noqa: SLF001
    if rc != 0:  # no git project here: nothing is tracked; one that git cannot read: not known
        return None if any((d / ".git").exists() for d in (base, *base.parents)) else set()
    rc, text, _ = worktrees._git(  # noqa: SLF001
        ["--literal-pathspecs", "ls-files", "-z", "--", head],
        base,
        strip=False,
        read_only=True,
        filters=False,
    )
    if rc != 0:
        return None
    return {n.split(f"{head}/", 1)[-1] for n in text.split("\0") if n}


def _state_path(root: Path, tid: str) -> Path:
    return root / ".orch" / "run" / "gathered" / f"{tid}.json"


def _state(root: Path, tid: str) -> dict:
    try:
        doc = json.loads(_state_path(root, tid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in doc.items() if isinstance(v, dict)} if isinstance(doc, dict) else {}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _new_files(base: Path, tid: str, ours: bool, state: dict) -> list[tuple[str, list[int]]]:
    """[(name, stamp)] of the files that are new or changed since they were gathered last. Nothing is read."""
    from orch import tickets

    d = base / ".orch" / "tickets" / tid / "artifacts"
    names = []
    for folder, dirs, files in os.walk(d):  # links to folders are not followed
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for f in sorted(files):
            p = Path(folder) / f
            if f.startswith(".") or p.is_symlink():
                continue
            st = p.stat()
            name, stamp = p.relative_to(d).as_posix(), [st.st_size, st.st_mtime_ns]
            if (state.get(name) or {}).get("stamp") != stamp and 0 < st.st_size <= tickets.MAX_PROOF_BYTES:
                names.append((name, stamp))
    if not names:
        return []
    skip = set() if ours else _tracked(base, tid)
    return [] if skip is None else [x for x in names if x[0] not in skip]


def _read(base: Path, tid: str, name: str) -> bytes | None:
    from orch import safefile, tickets

    head = [".orch", "tickets", tid, "artifacts"]
    with contextlib.suppress(safefile.TooLarge):
        return safefile._read_parts(base, head, name.split("/"), tickets.MAX_PROOF_BYTES)  # noqa: SLF001
    return None


def _put(root: Path, tid: str, name: str, data: bytes, last: dict) -> str:
    """Write `data` in the ticket's folder and return the name it got there. The ticket lock is held."""
    from orch import tickets

    *sub, leaf = name.split("/")
    d = tickets._artifacts_dir_raw(root, tid, tuple(sub))  # noqa: SLF001 - refuses links on the way
    stem, dot, ext = leaf.rpartition(".")
    first = str(last.get("name") or name).rsplit("/", 1)[-1]
    names = [first, *(f"{stem}-{n}.{ext}" if dot and stem else f"{leaf}-{n}" for n in range(2, 100))]
    for n in names:
        dest = d / n
        if not os.path.lexists(dest):
            break
        if dest.is_symlink() or not dest.is_file():
            continue
        there = _sha(dest.read_bytes())
        if there == _sha(data):
            return "/".join((*sub, n))
        if n == first and there == last.get("sha"):
            break  # still the version gathered before: the newer one replaces it
    else:
        raise Refused("Too many files with that name on this ticket.")
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".gather-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return "/".join((*sub, n))


def gather(root: Path, tid: str) -> list[str]:
    """Bring the files a helper left in a copy into the ticket's files folder. Returns their names there.
    Never raises; takes the ticket lock only when there is something to bring, so call it outside of it."""
    got: list[str] = []
    try:
        from orch import runs, tickets

        tickets.ticket_path(root, tid)  # the id has the shape of a ticket id
        for base, ours in _folders(root, tid):
            fresh = _new_files(base, tid, ours, _state(root, tid))
            if not fresh:
                continue
            with tickets._locked(root, tid):  # noqa: SLF001
                state, size, count = _state(root, tid), 0, 0
                try:
                    for name, stamp in fresh:  # one file in memory at a time
                        if count >= MAX_FILES or size >= MAX_BYTES:
                            break
                        data = _read(base, tid, name)
                        if not data:
                            continue
                        count, size = count + 1, size + len(data)
                        last, sha = state.get(name) or {}, _sha(data)
                        if (
                            last.get("sha") == sha
                        ):  # the same words again: also when a person deleted the file
                            state[name] = {**last, "stamp": stamp}
                            continue
                        with contextlib.suppress(OSError, Refused):
                            kept = _put(root, tid, name, data, last)
                            state[name] = {"sha": sha, "stamp": stamp, "name": kept}
                            got.append(kept)
                finally:
                    p = _state_path(root, tid)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    runs._atomic(p, json.dumps(state, ensure_ascii=False) + "\n")  # noqa: SLF001
    except Exception:  # noqa: BLE001 - the step that called this goes on; the files are still in the copy
        pass
    return got
