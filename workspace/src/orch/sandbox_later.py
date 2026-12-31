"""What a person's programs run later out of folders a sandboxed helper may write (ORCH-6575): the one place
that says which these are, for both engines (sandbox_macos, sandbox_linux). It only looks."""

from __future__ import annotations

import contextlib
import os
import sys
import unicodedata
from pathlib import Path

GIT_OPEN = ("objects", "refs", "logs")  # of a git folder: what every commit writes
_ASK = r"^(core\.hookspath|include\.path|includeif\..*\.path)$"


def named_in_settings(
    g: Path,
    top: Path,
    work: Path,
    also: tuple[Path, ...] = (),
    never: tuple[Path, ...] = (),
    own: Path | None = None,
) -> list[tuple[Path, str]]:
    """The project's own hooks folder (core.hooksPath) and further settings files (include.path), when git's
    settings name one inside `work` or the git folder `g`: (that folder, the first name below it), since a
    deeper one could be given away with the folder above it. `top` is the project's folder, `own` the git
    folder of a further working copy.
    `also`: further folders the helper may write, and the projects in them, which cannot be moved; a place in
    one is closed the same way. `never`: folders of helpers' own copies and tests, where nothing a person runs
    may be named."""
    found: dict[tuple[Path, str], None] = {}
    for key, value, file in _settings(g, own or g, work):
        path = (top if key == "core.hookspath" else file.parent) / value
        # the place, every link on the way to it and where they lead
        for p in dict.fromkeys((Path(os.path.normpath(path)), *_links(path), _real(path))):
            inside = _below(p, g)
            if inside is None:
                if place := _elsewhere(p, work, also, never, key):
                    found[place] = None
            elif inside and _same(inside[0]) not in GIT_OPEN:
                found[(g, inside[0])] = None
            else:
                raise _refused(key, p)
    return list(found)


def led_to(folder: Path, hooks: bool = True) -> list[Path]:
    """Where the links in a closed folder lead, with every further link on the way: git runs the script behind
    a linked hook. Without `hooks`: a folder of an agent tool or editor, whose texts (.md) and linked folders
    run nothing."""
    folder, out = _real(folder), []
    try:
        links = sorted(e.name for e in os.scandir(folder) if e.is_symlink())
    except OSError:
        return []
    for name in links:
        p = folder / name
        if hooks or not (name.lower().endswith(".md") or p.is_dir()):
            out += [*_links(p)[1:], _real(p)]  # the link itself is closed with its folder
    return list(dict.fromkeys(out))


def hook_folders(g: Path, top: Path, work: Path, own: Path | None = None) -> list[Path]:
    """git's own hooks folder and those its settings name; for husky's `_` also the folder it takes its
    scripts from."""
    out = [g / "hooks"]
    for key, value, _ in _settings(g, own or g, work):
        if key == "core.hookspath":
            p = _real(top / value)
            out += [p, *([p.parent] if p.name == "_" else [])]
    return list(dict.fromkeys(out))


def refuse_above(p: Path, known) -> None:
    """A closed link leads to p: refused when that is a folder the helper works in, or lies above one."""
    if any(_below(Path(f), p) is not None for f in known):
        raise OSError(
            f"No helper started: a linked git hook or tool setting leads to {p}, a folder the helper must be "
            "able to change. Put the real file there, then start the ticket again."
        )


def _settings(g: Path, own: Path, work: Path) -> list[tuple[str, str, Path]]:
    """(name, place, the file it stands in) from every settings file git may read there: the computer's, the
    person's, the project's, and all they include, whatever the condition (it can be another branch
    tomorrow). Read file by file, never by asking git about the project: a helper can damage a git folder,
    and git then sees no project and names nothing."""
    from orch import safegit

    if not g.is_dir() or not any(g.iterdir()) or not safegit.git_on_path():
        return []  # only a held name, or no git: nobody follows them here
    todo: list[Path | None] = [
        None,
        *dict.fromkeys(d / n for d in (g, own) for n in ("config", "config.worktree")),
    ]
    out, seen = [], set()
    while todo:
        file = todo.pop()
        if file in seen or (file is not None and not file.is_file()):
            continue
        seen.add(file)
        if len(seen) > 200:
            raise OSError(f"No helper started: git's settings of {g} include more than 200 files.")
        rc, text, err = safegit.settings(_ASK, file, work)
        if rc not in (0, 1):  # 1: none
            raise OSError(
                f"No helper started: git cannot read the settings in {file or 'your home folder'} "
                f"({err.strip()[:160]}). Put that right, then start the ticket again."
            )
        words = text.split("\0")
        for origin, entry in zip(words[::2], words[1::2], strict=False):
            key, _, value = entry.partition("\n")
            kind, _, name = origin.partition(":")
            if not value or (file is None and kind != "file"):
                continue
            at = file or Path(name)
            value = os.path.expanduser(value.removeprefix(":(optional)"))
            out.append((key, value, at))
            if key != "core.hookspath":
                todo.append(at.parent / value)
    return out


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


def _links(p: Path) -> list[Path]:
    from orch import sandbox_macos

    return [] if os.name == "nt" else [Path(x) for x in sandbox_macos._links(str(p))]


def git_folders(d: Path) -> tuple[Path, ...]:
    """For a folder whose .git is a file: the git folder with the settings and hooks, and the one the file
    names when that is another (a further working copy). Empty when nothing is there. The folder need not be
    whole: a helper could have damaged it."""
    try:
        word, _, where = (d / ".git").read_text(encoding="utf-8").strip().partition(": ")
        own = _real(d / where)
        if word != "gitdir" or not where or not own.is_dir():
            return ()
        common = own
        with contextlib.suppress(FileNotFoundError):
            common = _real(own / (own / "commondir").read_text(encoding="utf-8").strip())
    except PermissionError as e:
        raise OSError(
            f"No helper started: orch cannot read {e.filename}. Open it for your account (chmod u+rwx), "
            "then start the ticket again."
        ) from None
    except (OSError, ValueError):
        return ()
    return tuple(dict.fromkeys((common if common.is_dir() else own, own)))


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
    known = (work, *also)
    linked = {f for f in also if (f / ".git").is_file()}
    # a submodule itself lies in the folder around it
    bases = [b for b in known if (n := _below(p, b)) or (n is not None and b not in linked)]
    base = max(bases, key=lambda b: len(b.parts), default=None)
    if base is None:
        if any(_below(p, n) is not None for n in never):
            raise _refused(key, p)
        return None
    names = _below(p, base)
    way = [*map(_same, names)]
    while len(names) > 1 and any(_below(f, base / names[0]) is not None for f in known):
        base, names = base / names[0], names[1:]  # a folder above a project: it cannot be moved either
    if not names or ".orch" in way[: len(way) - len(names) + 1]:
        raise _refused(key, p)
    place = base / names[0]
    # hooks that are a submodule, or have one in them, are closed with it; a project or an open folder is not
    if any(_below(f, place) is not None and f not in linked for f in known):
        raise _refused(key, p)
    if base != work and (place / ".git").is_dir():
        raise _refused(key, p)
    return base, names[0]
