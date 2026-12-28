"""What a person's programs run later out of folders a sandboxed helper may write (ORCH-6575): the one place
that says which these are, for both engines (sandbox_macos, sandbox_linux). It only looks."""

from __future__ import annotations

import os
import sys
import unicodedata
from pathlib import Path

GIT_OPEN = ("objects", "refs", "logs")  # of a git folder: what every commit writes
_ASK = r"^(core\.hookspath|include\.path|includeif\..*\.path)$"


def named_in_settings(
    g: Path, top: Path, work: Path, also: tuple[Path, ...] = (), never: tuple[Path, ...] = ()
) -> list[tuple[Path, str]]:
    """The project's own hooks folder (core.hooksPath) and further settings files (include.path), when git's
    settings name one inside `work` or the git folder `g`: (that folder, the first name below it), since a
    deeper one could be given away with the folder above it. `top` is the project's folder.
    `also`: further folders the helper may write, and the projects in them, which cannot be moved; a place in
    one is closed the same way. `never`: folders of helpers' own copies and tests, where nothing a person runs
    may be named."""
    from orch import safegit

    if not (g / "HEAD").is_file() or not safegit.git_on_path():
        return []  # no project to git, or no git: nobody follows them here
    # in every settings file git would read, and which one it stands in: an include counts from there
    argv = ["config", "--null", "--show-origin", "--get-regexp", _ASK]
    rc, out, err = safegit.run(argv, top, 15, read_only=True, strip=False, root=work)
    if rc not in (0, 1):  # 1: none
        raise OSError(
            f"No helper started: git cannot read the settings of {top} ({err.strip()[:160]}). "
            "Put that right, then start the ticket again."
        )
    found: dict[tuple[Path, str], None] = {}
    words = out.split("\0")
    for origin, entry in zip(words[::2], words[1::2], strict=False):
        key, _, value = entry.partition("\n")
        if not value:
            continue
        kind, _, file = origin.partition(":")
        start = top if key == "core.hookspath" else (top / file).parent if kind == "file" else g
        path = start / os.path.expanduser(value)
        for p in dict.fromkeys((Path(os.path.normpath(path)), _real(path))):  # and where links lead to
            inside = _below(p, g)
            if inside is None:
                if place := _elsewhere(p, work, also, never, key):
                    found[place] = None
            elif inside and _same(inside[0]) not in GIT_OPEN:
                found[(g, inside[0])] = None
            else:
                raise _refused(key, p)
    return list(found)


def _refused(key: str, p: Path) -> OSError:
    return OSError(
        f"No helper started: git's setting {key} names {p}, a folder the helper must be able to change. "
        "Point it at a folder of its own, then start the ticket again."
    )


def _real(p: Path) -> Path:
    if sys.platform == "darwin":
        from orch import sandbox_macos

        return Path(sandbox_macos._real(p))
    return Path(os.path.realpath(p))


def _same(name: str) -> str:
    """A name as the disk compares it: a Mac's takes upper and lower case, and both forms of an accent, for
    one."""
    if sys.platform != "darwin":
        return name
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())


def _below(p: Path, folder: Path) -> tuple[str, ...] | None:
    """The names from the folder down to p; None when p does not lie in it."""
    n = len(folder.parts)
    return p.parts[n:] if [*map(_same, p.parts[:n])] == [*map(_same, folder.parts)] else None


def _elsewhere(p: Path, work: Path, also, never, key: str) -> tuple[Path, str] | None:
    """(folder, first name) to close for a place in `work` or another folder the helper may write. Refused
    where closing it would close a whole project or folder the helper works with, or orch's own folder, whose
    private parts are hidden by what lies over it."""
    base = max(
        (b for b in (work, *also) if _below(p, b) is not None), key=lambda b: len(b.parts), default=None
    )
    if base is None:
        if any(_below(p, n) is not None for n in never):
            raise _refused(key, p)
        return None
    names = _below(p, base)
    if not names or _same(names[0]) == ".orch":
        raise _refused(key, p)
    held = base / names[0]
    if base != work and (
        os.path.lexists(held / ".git") or any(_below(f, held) is not None for f in (work, *also))
    ):
        raise _refused(key, p)
    return base, names[0]
