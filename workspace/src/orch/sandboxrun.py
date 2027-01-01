"""One sandboxed helper process (ORCH-4379, plan ORCH-4110): the one place where a start is limited.

`box_for` is asked before every process of a helper run (each turn of a one-step run, a live session). Off:
None, and the start goes on exactly as without this module. Else a Box: it mints the run's token (runtoken),
and `wrap` turns the command and the environment into the limited ones, in this order:

    1. sandbox_env.clean(box, argv, env)     -> (argv, env)   clean start (ORCH-4380)
    2. the token's file is named in the environment
    3. <engine module>.wrap(box, argv, env)  -> (argv, env)   sandbox_macos (ORCH-4381), sandbox_linux (4382)

A module that is not there yet is skipped; an engine is used for real runs only once ENGINES says `limits`.
`end` calls each module's `end(box)`, last one first. A module that cannot do its part raises OSError with one
plain sentence: then nothing is started and the ticket says why. It never lets the helper start without it.

The rule of both engines (ORCH-6575): what a helper may read is NAMED, never "all but the closed places". A
closed place inside an open folder leaks through every call that takes the folder above it (a clone, a move,
a mount) and with every new file nobody thought to close. Where a closed place must lie in an open folder,
nothing above it may be cloned or moved, and a search for such places that cannot finish starts no helper."""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import json
import os
import stat
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from orch import runtoken, sandbox

SEEN_MAX = 200_000  # folders one start looks into for projects and workspaces further down
# What a helper may read of a workspace's .orch, by name: tickets, settings and what its orch commands need.
# The rest is not (secrets, recorded conversations, people, messages, add-ons' own data), and neither is what
# orch or an add-on puts there one day. Of .orch/run each engine names the run's own part.
STORE_READ = (
    "tickets", "diag", "inbox", "harness", "checks", "own-addons", ".gitignore", ".local-id", "addons.json",
    "ask-when.md", "proof.md", "config.toml", "workspace.toml", "workspace-rules.md", "ticket-counter.json",
    "skills-off.json", "skills-removed.json", "local/person-names.json", "local/keys-note",
)  # fmt: skip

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
    key: str = ""  # the ticket's number as noted outside the helper's reach (runtoken.ticket_key)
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


def _look(root: Path, skip=(".orch",), depth: int | None = None):
    """(folder, the names of the folders in it or None when nobody can look into it), the nearest first. Never
    a part of the answer: a helper could make many folders to keep one off the list."""
    todo, seen = deque([(root, 0)]), 0
    while todo:
        d, deep = todo.popleft()
        seen += 1
        if seen > SEEN_MAX:
            raise OSError(
                f"No helper started: {root} holds more than {SEEN_MAX} folders, too many to check for other "
                "projects and workspaces. Move some out of it, then start the ticket again."
            )
        try:
            inside = sorted(e.name for e in os.scandir(d) if e.is_dir(follow_symlinks=False))
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            yield d, None
            continue
        yield d, inside
        if depth is None or deep < depth:
            todo += [(d / n, deep + 1) for n in inside if n not in skip]


def git_places(root: Path) -> dict[str, list[Path]]:
    """Where git works below this folder, however far down, by what a helper cannot take away: `found`: a .git
    folder lies in it (but for those projects() names); `linked`: its .git is a file (submodules, further
    working copies, projects that keep their git folder elsewhere); `homes`: git folders with another name
    (bare ones too), known by their settings file, which stays closed, whatever else lies in them; `turned`:
    its .git is a link, which cannot be kept closed by itself; `shut`: nobody can look into it."""
    known = set(projects(root))
    out: dict[str, list[Path]] = {"found": [], "linked": [], "homes": [], "turned": [], "shut": []}
    for d, inside in _look(root, (".git", ".orch")):
        if inside is None:
            out["shut"].append(d)
        if inside is None or d == root:
            continue
        if home := git_home(d):  # first: a helper could put a .git into it
            out["homes"].append(d)
        if ".git" in inside:
            held = home and not any((d / ".git").iterdir())  # only the name, while a helper works here
            out["found"] += [d] if d not in known and not held else []
            continue
        with contextlib.suppress(FileNotFoundError, NotADirectoryError, PermissionError):
            mode = (d / ".git").lstat().st_mode
            if stat.S_ISLNK(mode):
                out["turned"].append(d)
            elif stat.S_ISREG(mode):
                out["linked"].append(d)
    return out


def git_home(d: Path) -> bytes:
    """The settings of a git folder with a name of its own; empty when this is none."""
    with contextlib.suppress(OSError):
        if stat.S_ISREG((d / "config").lstat().st_mode):
            text = (d / "config").read_bytes()[:65536].lower()
            return text if b"repositoryformatversion" in text else b""
    return b""


def stores(top: Path) -> tuple[list[Path], list[Path]]:
    """(the .orch folders of other workspaces in this folder, however far down and whatever they lie in; the
    folders that cannot be looked into: a helper could have closed one to hide a workspace there)."""
    out, shut = [], []
    for d, inside in _look(top):
        if shut and any(p in shut for p in d.parents):
            continue
        try:
            os.lstat(f"{d}/.")  # one may be listed and still not be entered
        except PermissionError:
            inside = None
        if inside is None:
            shut.append(d)
        elif d != top:
            plain_store(d / ".orch")
            out += [d / ".orch"] if ".orch" in inside else []
    return out, shut


def plain_store(store: Path) -> None:
    """Refused when a workspace's .orch, or a closed folder in it, is a link: where it leads has another name,
    and that one would be open."""
    for p in (store, store / "secrets", store / "run"):
        if p.is_symlink():
            raise OSError(
                f"No helper started: {p} is a link, and the sandbox cannot keep a link closed. Put the real "
                "folder there, then start the ticket again."
            )


def own_reads() -> tuple[Path, ...]:
    """Where this orch and its Python lie: a helper calls orch inside its sandbox."""
    import orch

    found = (Path(orch.__file__).resolve().parent.parent, Path(sys.prefix), Path(sys.base_prefix))
    return tuple(dict.fromkeys(p.resolve() for p in found))


def _engine_of(root: Path):
    """The module that limits a run of this workspace: it may have chosen Kiri containers (Linux servers)."""
    if sys.platform.startswith("linux") and sandbox.chosen(root) == "kiri":
        return _module(sandbox.KIRI["module"])
    return engine_module()


def box_for(root: Path, run: str, tid: str, agent: str, work: Path) -> Box | None:
    """The box of the helper process about to start; None while the sandbox is off. Refused when it is
    `required` and this computer cannot limit helpers."""
    limits = sandbox.effective(root, tid)
    if limits["mode"] == "off":
        return None
    sandbox.check_start(root, tid)
    from orch import sandbox_procs

    with contextlib.suppress(OSError):  # of a run whose orch process was killed
        sandbox_procs.sweep()
    limits = {k: limits[k] for k in ("mode", "network", "hosts")}
    from orch import addons, sandbox_allow, worktrees

    on = sandbox.engine()["limits"]
    d = addons.home()
    mine = (d / "sandbox.json", d / "sandbox-runs" / f"{run}.json", runtoken.token_path(run))
    key = runtoken.ticket_key(root, tid)
    record = runtoken.mint(root, run, tid, agent, limits)
    box = Box(
        root=Path(root), work=Path(work), run=run, tid=tid, agent=agent, limits=limits, home=Path.home(),
        copies=worktrees.group_for(Path(root), tid) if on else None,
        engine=_engine_of(root) if on else None, clean=_module("sandbox_env"),
        reads=(*own_reads(), *mine, Path(record["bound"])),
        looks=tuple(sandbox_allow.folders(root, tid)) if on else (),
        token=runtoken.token_path(run), record=record, key=key,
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
