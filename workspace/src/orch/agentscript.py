"""The files of the workspace folder an allowed agent command runs (ORCH-6495): the person's yes covers what
they hold, so a changed script is asked about again, like a changed command.

Which words of a command name such a file is read from the text alone (never from what is on the disk now),
so the same entry always gets the same kind of key: a file that is not there yet counts too. A command that
names none (`mytool --print`, `~/bin/agent.sh`) has no digest and its yes is the one it always was: an update
of orch asks nobody again. Only the named files count, not what they load themselves."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import secrets
from pathlib import Path

SUFFIXES = (
    *(".sh", ".bash", ".zsh", ".fish", ".py", ".pyz", ".js", ".mjs", ".cjs", ".ts", ".mts", ".rb", ".pl"),
    *(".php", ".lua", ".ps1", ".bat", ".cmd", ".exe", ".jar"),
)

# a path that ends so is data (a log, a settings file), not a program: it may change without a question
DATA = frozenset(
    ".log .txt .md .json .jsonl .toml .yaml .yml .ini .cfg .conf .csv .tsv .env .xml .html .pdf .png".split()
)
# what these get may be a script by any name, also a bare one: `bash run`, `python3.12 -u tool`
_SHELL = re.compile(
    r"(sh|bash|zsh|dash|ksh|fish|pythonw?[\d.]*|py|node|deno|bun|ruby|perl|php|lua|pwsh|powershell)(\.exe)?"
)
_SPLITS = re.compile(r"[\s;&|()<>`{}]")
_MODULE = re.compile(r"-[A-Za-z]*m(.*)")  # python -m tool, -um tool, -mtool
FOLDER_FILES = ("__main__.py", "package.json", "index.js", "index.mjs", "index.cjs")  # run for a folder
TRIED = (".js", ".cjs", ".mjs", ".json", ".node", ".exe", ".cmd", ".bat")  # tried for a name without them


def _is_path(word: str) -> bool:
    return "/" in word or (os.name == "nt" and "\\" in word)


def _inside(path: str, top: str) -> bool:
    return os.path.normcase(path).startswith(os.path.normcase(top) + os.sep)


def _words(command: str) -> list[str]:
    from orch import adapters

    try:
        return adapters.split_command(command)
    except ValueError:  # an open quote: such a command does not start
        return command.split()


def _runs(command: str) -> list[str]:
    """The words of the command that may name a file it runs, rather one too many: every word or option value
    that ends like a script, every path that is not plain data, every word a shell or an interpreter gets, and
    the module of `python -m`. A command inside a word (`sh -c "..."`) is looked at the same way. A `cd` on
    the way is not followed."""
    out: list[str] = []
    # first: the next plain word is the program, or what a shell gets; module: the one after `python -m`
    shell, first, module = False, True, False
    for word in _words(command):
        word = word.replace("{prompt}", " ").strip()
        if _SPLITS.search(word):  # a command line of its own, or a path with a space in it
            out += [word] if _is_path(word) else []
            out += _runs(_SPLITS.sub(" ", word))
            continue
        option = word.startswith("-")
        part = word.partition("=")[2] if option else word
        end = os.path.splitext(part)[1].lower()
        attached = _MODULE.fullmatch(word) if shell else None
        if attached and not attached[1]:
            module = True
            continue
        if module or attached:
            path = (attached[1] if attached else part).replace(".", "/")
            out += [f"{path}.py", f"{path}/__init__.py", path]
            module = False
        elif part and (
            end in SUFFIXES
            or ((_is_path(part) or (shell and not option)) and (end not in DATA or (first and not option)))
        ):
            out.append(part)
        starts = bool(_SHELL.fullmatch(re.split(r"[\\/]", word)[-1].lower()))
        shell = shell or starts
        first = starts or (first and option)
    return out


def named(root: Path, command: str, relative: bool = False) -> list[str]:
    """The files inside `root` the command runs, as paths from there. relative: only the ones it names from
    the folder it is started in (in a ticket's own copy these are the copy's)."""
    top = os.path.normpath(root)
    out: list[str] = []
    for word in _runs(command):
        word = os.path.expanduser(word)
        if relative and os.path.isabs(word):
            continue
        full = os.path.normpath(os.path.join(top, word))
        real = os.path.join(os.path.realpath(os.path.dirname(full)), os.path.basename(full))
        here = next((p for p in (full, real) if _inside(p, top)), None)  # real: /tmp is a link on a Mac
        # cut, not relpath: that asks Windows, which drops a dot at the end of a name
        if here and (rel := here[len(top) :].lstrip(os.sep)) not in out:
            out.append(rel)
    return out


@functools.lru_cache(maxsize=64)
def _hash(path: str, _stamp: tuple) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _content(path: str) -> str:
    """What stands at this path now, with what runs in its place when the name is only a part of a file's."""
    beside = [[x, _one(path + x)] for x in TRIED if os.path.isfile(path + x)]
    if not os.path.isdir(path):
        return _one(path) + (_sum(beside) if beside else "")
    return "folder " + _sum([beside, [[n, _one(os.path.join(path, n))] for n in FOLDER_FILES]])


def _sum(doc: list) -> str:
    return hashlib.sha256(json.dumps(doc).encode("utf-8")).hexdigest()


def _one(path: str) -> str:
    try:
        st = os.stat(path)
        return _hash(path, (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
    except FileNotFoundError:
        return "missing"
    except OSError:
        return f"unreadable {secrets.token_hex(8)}"  # never the same twice: nobody could look at it


def _files(top: Path, entry: dict, relative: bool = False) -> list[str]:
    commands = [entry[k] for k in ("command", "interactive") if entry.get(k)]
    return sorted({f for c in commands for f in named(top, c, relative)})


def digest(root: Path, entry: dict, folder: Path | None = None) -> str | None:
    """One value for the content of every folder file the entry's commands run; None when they run none.
    folder: a copy of the workspace the command is started in."""
    top = root.resolve()
    if not (files := _files(top, entry)):
        return None
    doc = [[f, _content(os.path.join(folder or top, f))] for f in files]
    return _sum(doc)


def same(root: Path, folder: Path, entry: dict) -> bool:
    """The files the command runs hold the same in this copy of the workspace; one the copy lacks runs
    nothing."""
    top = root.resolve()
    for f in _files(top, entry, relative=True):
        there = _content(os.path.join(folder, f))
        if there not in ("missing", _content(os.path.join(top, f))):
            return False
    return True
