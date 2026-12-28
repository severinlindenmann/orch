"""What a person's programs run later out of folders a sandboxed helper may write (ORCH-6575): the one place
that says which these are, for both engines (sandbox_macos, sandbox_linux). It only looks."""

from __future__ import annotations

import os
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
    one is closed the same way. `never`: folders of
    helpers' own copies and tests, where nothing a person runs may be named."""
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
        real = Path(os.path.realpath(path))  # where links lead to
        for p in dict.fromkeys((Path(os.path.normpath(path)), real)):
            inside = p.relative_to(g).parts if p.is_relative_to(g) else None
            if inside is None and p != work and p.is_relative_to(work):
                found[(work, p.relative_to(work).parts[0])] = None
            elif inside and inside[0] not in GIT_OPEN:
                found[(g, inside[0])] = None
            elif inside is not None or p == work:
                raise _refused(key, p)
            elif other := _elsewhere(p, work, also, never, key):
                found[other] = None
    return list(found)


def _refused(key: str, p: Path) -> OSError:
    return OSError(
        f"No helper started: git's setting {key} names {p}, a folder the helper must be able to change. "
        "Point it at a folder of its own, then start the ticket again."
    )


def _elsewhere(p: Path, work: Path, also, never, key: str) -> tuple[Path, str] | None:
    """(folder, first name) to close for a place outside `work` that the helper may write all the same.
    Refused where closing it would close a whole project or folder the helper works with."""
    base = max((b for b in also if p.is_relative_to(b)), key=lambda b: len(b.parts), default=None)
    if base is None:
        if any(p.is_relative_to(n) for n in never):
            raise _refused(key, p)
        return None
    if p == base:
        raise _refused(key, p)
    name = p.relative_to(base).parts[0]
    held = base / name
    if os.path.lexists(held / ".git") or any(f.is_relative_to(held) for f in (work, *also) if f != base):
        raise _refused(key, p)
    return base, name
