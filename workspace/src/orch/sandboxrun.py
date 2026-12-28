"""One sandboxed helper process (ORCH-4379, plan ORCH-4110): the one place where a start is limited.

`box_for` is asked before every process of a helper run (each turn of a one-step run, a live session). Off:
None, and the start goes on exactly as without this module. Else a Box: it mints the run's token (runtoken),
and `wrap` turns the command and the environment into the limited ones, in this order:

    1. sandbox_env.clean(box, argv, env)     -> (argv, env)   clean start (ORCH-4380)
    2. the token's file is named in the environment
    3. <engine module>.wrap(box, argv, env)  -> (argv, env)   sandbox_macos (ORCH-4381), sandbox_linux (4382)

A module that is not there yet is skipped; an engine is used for real runs only once ENGINES says `limits`.
`end` calls each module's `end(box)`, last one first. A module that cannot do its part raises OSError with one
plain sentence: then nothing is started and the ticket says why. It never lets the helper start without it."""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import json
import os
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

from orch import runtoken, sandbox

SEEN_MAX = 5000  # folders one start looks into for projects further down
_NO_PROJECTS = (".git", ".orch", "node_modules", ".venv", "venv", "__pycache__")

_OPEN: list[Box] = []  # of this process: ended by end_all whatever happened


def _module(name: str):
    return importlib.import_module(f"orch.{name}") if importlib.util.find_spec(f"orch.{name}") else None


def engine_module(platform: str | None = None):
    """This system's engine, once its file exists; None until then."""
    name = sandbox.engine(platform).get("module")
    return _module(name) if name else None


@dataclass
class Box:
    root: Path  # the workspace
    work: Path  # where the helper works: the workspace, or the ticket's own copy
    run: str
    tid: str
    agent: str
    limits: dict  # {"mode", "network", "hosts"}: fixed for this process
    home: Path  # the person's home folder (the escape tests give a fake one)
    reads: tuple[Path, ...] = ()  # besides system folders, what orch itself needs to read inside
    engine: object | None = None  # the module that limits, None: nothing does yet
    clean: object | None = None
    token: Path | None = None  # the token's file
    record: dict = field(default_factory=dict)  # runtoken's record
    copies: Path | None = None  # the ticket's folder for copies of single projects (worktrees.group_for)
    looks: tuple[Path, ...] = ()  # folders a person allowed this ticket to look into (sandbox_allow)
    state: dict = field(default_factory=dict)  # what a module keeps between wrap and end, under its own name

    def wrap(self, argv: list[str], env: dict) -> tuple[list[str], dict]:
        argv, env = list(argv), dict(env)
        if self.clean is not None:
            argv, env = self.clean.clean(self, argv, env)
        if self.token is not None:
            env[runtoken.TOKEN_ENV] = str(self.token)
        if self.engine is not None:
            argv, env = self.engine.wrap(self, argv, env)
        return argv, env

    def started(self, pid: int) -> None:
        with contextlib.suppress(OSError):  # the token alone still says which run it is
            runtoken.started(self.record, pid)

    def end(self) -> None:
        for m in (self.engine, self.clean):
            if m is not None:
                with contextlib.suppress(Exception):
                    m.end(self)
        if self.copies is not None:
            from orch import sandbox_copies

            with contextlib.suppress(Exception):
                sandbox_copies.mend_notes(self.root)
        with contextlib.suppress(Exception):
            say_saved_keys(self.root, self.tid)
        if self.record:
            runtoken.end(self.record)
        if self in _OPEN:
            _OPEN.remove(self)


def projects(root: Path) -> list[Path]:
    """The git projects one folder down in a workspace that is none itself: a helper works in them too. One
    that cannot be looked into starts nothing: a helper could have closed it to keep it off this list."""
    own = root / ".git"  # an empty folder only holds the name while a helper works here (sandbox_linux)
    if os.path.lexists(own) and not (own.is_dir() and not any(own.iterdir())):
        return []
    out = []
    for p in sorted(root.iterdir()):
        if p.name.startswith(".") or p.is_symlink():
            continue
        try:
            if stat.S_ISDIR((p / ".git").lstat().st_mode):
                out.append(p)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as e:
            raise OSError(
                f"No helper started: orch cannot look into {p} ({e.strerror}). Open it for your account "
                f"(chmod u+rwx), then start the ticket again."
            ) from None
    return out


def deeper(root: Path, skip) -> tuple[list[Path], list[Path]]:
    """(the git projects in hidden folders and further down, which projects() leaves out; the folders on the
    way that cannot be looked into). Not in folders named in `skip`; four folders down and SEEN_MAX folders at
    most, since every start looks."""
    known, found, shut = set(projects(root)), [], []
    todo, seen = [(root, 0)], 0
    while todo and seen < SEEN_MAX:
        d, depth = todo.pop(0)
        seen += 1
        try:
            inside = sorted(e.name for e in os.scandir(d) if e.is_dir(follow_symlinks=False))
        except FileNotFoundError:
            continue
        except OSError:
            shut.append(d)
            continue
        if ".git" in inside and d != root and d not in known:
            found.append(d)
        if depth < 4:
            todo += [(d / n, depth + 1) for n in inside if n not in skip and n not in _NO_PROJECTS]
    return found, shut


def stores(root: Path, skip) -> list[Path]:
    """The .orch folders of other workspaces below this one, as far down as deeper() looks."""
    out, todo, seen = [], [(root, 0)], 0
    while todo and seen < SEEN_MAX:
        d, depth = todo.pop(0)
        seen += 1
        try:
            inside = sorted(e.name for e in os.scandir(d) if e.is_dir(follow_symlinks=False))
        except OSError:  # deeper() deals with those
            continue
        if ".orch" in inside and d != root:
            out.append(d / ".orch")
        if depth < 4:
            todo += [(d / n, depth + 1) for n in inside if n not in skip and n not in _NO_PROJECTS]
    return out


def own_reads() -> tuple[Path, ...]:
    """Where this orch and its Python lie: a helper calls orch inside its sandbox."""
    import orch

    found = (Path(orch.__file__).resolve().parent.parent, Path(sys.prefix), Path(sys.base_prefix))
    return tuple(dict.fromkeys(p.resolve() for p in found))


def box_for(root: Path, run: str, tid: str, agent: str, work: Path) -> Box | None:
    """The box of the helper process about to start; None while the sandbox is off. Refused when it is
    `required` and this computer cannot limit helpers."""
    limits = sandbox.effective(root, tid)
    if limits["mode"] == "off":
        return None
    sandbox.check_start(root, tid)
    limits = {k: limits[k] for k in ("mode", "network", "hosts")}
    from orch import addons, sandbox_allow, worktrees

    on = sandbox.engine()["limits"]
    d = addons.home()
    mine = (d / "sandbox.json", d / "sandbox-runs" / f"{run}.json", runtoken.token_path(run))
    record = runtoken.mint(root, run, tid, agent, limits)
    box = Box(
        root=Path(root), work=Path(work), run=run, tid=tid, agent=agent, limits=limits, home=Path.home(),
        copies=worktrees.group_for(Path(root), tid) if on else None,
        engine=engine_module() if on else None, clean=_module("sandbox_env"),
        reads=(*own_reads(), *mine, Path(record["bound"])),
        looks=tuple(sandbox_allow.folders(root, tid)) if on else (),
        token=runtoken.token_path(run), record=record,
    )  # fmt: skip
    _OPEN.append(box)
    if on and box.engine is None:
        box.end()
        raise OSError("orch's sandbox for this system is missing from this install. Next: orch update")
    return box


def say_saved_keys(root: Path, tid: str) -> None:
    """A helper in the sandbox does not see the key store, so its orch commands could not compare what they
    wrote with the saved keys. Once it ended, orch outside does, and the ticket names each key found."""
    from orch import hider, keystore, tickets

    ticket = tickets.load(root, tid)
    names = [n for n, v in keystore.all_needles(root).items() if hider.Hider({n: v}).leaks(ticket)]
    line = f"This ticket shows a saved key: {', '.join(names)}. Take it out of the text and replace the key."
    if names and line not in json.dumps(ticket, ensure_ascii=False):  # said once
        tickets.log(root, tid, line, "orch")


def end_all() -> None:
    for box in list(_OPEN):
        box.end()
