"""Linux: the sandbox of a helper process, with bubblewrap (ORCH-4382, plan ORCH-4110, contract sandboxrun).

`wrap` turns the helper's command into `bwrap ... <this file> ... <command>`. Inside, the helper has process,
network, IPC and host-name spaces of its own and sees only:

    read        the system's program folders, orch and its Python, the person's tool chains, the project a
                ticket's copy came from
    read+write  the folder it works in, the ticket store, a private temporary folder and a private home
    closed      everything else, by not being there: the rest of the home folder, what of a .orch has no
                name in sandboxrun.STORE_READ, other runs, /run with every socket (session bus, ssh agent,
                systemd), cron's folder

What orch, git, an editor or the shell runs or trusts outside later stays read only inside the writable
folders (LOCKED, STORE_OPEN, _git). A name that does not exist yet is held by an empty folder while helpers
run there (_Held) and goes with the last of them.

The network: no device but its own loopback. This file, started inside as a program (_inside), listens there
and passes every connection to orch's proxy (sandbox_proxy) through one Unix socket.

Where the system does not let bubblewrap work, `wrap` refuses in one sentence with what to do (`why_not`).

Known limits: .orch/run/tickets and .orch/run/pending (a ticket's run and its waiting messages) are open for
every ticket, not only the run's own; a helper's own ticket is changed by orch's commands only; a session
bound to a ticket while it runs can attach no file to it until its next start; a workspace somebody makes
inside this one while a helper runs is closed from the next start on; a file that is replaced outside while
a helper runs (.git/config) loses its read-only mount for that run; SIGTERM ends the helper at once, without
its two seconds; a git project the helper makes has the settings it gave: orch's own git calls ignore those
(safegit), a person's do not; the names in LOCKED are closed at the top of a project and of the folder the
helper works in, not in a folder further down (macOS closes them everywhere)."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

NAME = "linux"  # box.state[NAME]
SYSTEM_BINS = "/usr/bin:/bin:/usr/local/bin:/run/current-system/sw/bin"
SYSTEM = (
    "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc", "/opt", "/nix/store",
)  # fmt: skip
SPACES = ("--unshare-user", "--unshare-pid", "--unshare-net", "--unshare-ipc", "--unshare-uts")
DOOR = "/run/orch/net.sock"
PORT = 3128  # of the way out, on the sandbox's own loopback
# Tool chains below the home folder: programs only, no sign-ins.
TOOLS = (
    ".local/share/uv/python", ".local/share/uv/tools", ".nvm/versions",
    ".volta/bin", ".volta/tools", ".rustup", ".cargo/bin", ".pyenv", ".bun/bin", ".deno/bin", "go/bin",
    ".local/share/fnm", ".local/share/pnpm", ".local/share/mise/installs", ".asdf/installs",
    ".sdkman/candidates", ".npm-global",
)  # fmt: skip
# Names that point out of the sandbox: nothing is there, so nothing should look.
DROP = (
    "SSH_AUTH_SOCK", "SSH_AGENT_PID", "GPG_AGENT_INFO", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR",
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY",
)  # fmt: skip
LOCKED = (
    ".cursor",
    ".envrc",
    ".mcp.json",
    ".vscode",
)  # in the folder the helper works in, with the agent tools' own (_locked)
# Of .orch; everything else in it is read only, and of .orch/run nothing else is there: other runs' start
# files (env-, prompt-, hooks-, mcp-) lie beside it. The tickets are read only too (ORCH-6769): a mount opens
# a folder, not one file, so orch outside saves the run's own ticket (sandbox_door) and only the folder of
# its files is open.
STORE_OPEN = ("diag", "run/tickets", "run/pending", "run/locks")


# ------------------------------------------------------------------ can this system do it?

_ok: set[str] = set()  # programs that worked once in this process

_PROFILE = "/usr/share/apparmor/extra-profiles/bwrap-userns-restrict"


def _sysctl(name: str) -> str:
    with contextlib.suppress(OSError):
        return Path("/proc/sys", name).read_text(encoding="ascii").strip()
    return ""


def why_not(said: str = "") -> str:
    """One sentence for the person: why bubblewrap cannot work here, and the exact next step."""
    first = "No helper started: the sandbox is on, but this Linux does not let orch limit it. "
    again = " Then start the ticket again."
    if _sysctl("kernel/unprivileged_userns_clone") == "0":
        return (
            f"{first}Someone with admin rights allows it once: "
            "echo kernel.unprivileged_userns_clone=1 | sudo tee /etc/sysctl.d/60-orch-sandbox.conf "
            f"&& sudo sysctl --system.{again}"
        )
    if _sysctl("user/max_user_namespaces") == "0":
        return (
            f"{first}Someone with admin rights allows it once: "
            "echo user.max_user_namespaces=15000 | sudo tee /etc/sysctl.d/60-orch-sandbox.conf "
            f"&& sudo sysctl --system.{again}"
        )
    if _sysctl("kernel/apparmor_restrict_unprivileged_userns") == "1":
        # Ubuntu 23.10 and later: only programs with a profile may; the profile for bwrap ships with Ubuntu
        get = "" if os.path.exists(_PROFILE) else "sudo apt install apparmor-profiles && "
        return (
            f"{first}Ubuntu allows it only for programs it knows. Someone with admin rights adds its own "
            f"profile for bubblewrap once: {get}sudo cp {_PROFILE} /etc/apparmor.d/ && "
            f"sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict.{again}"
        )
    why = f" ({said[:160]})" if said else ""
    return (
        f"{first}bubblewrap could not make its closed space{why}. Inside a container this is often switched "
        "off: run orch outside of it, or a person turns the sandbox off: orch config set sandbox.mode off"
    )


def program() -> str:
    """bubblewrap's path once it really worked on this system; OSError with the next step when not."""
    exe = shutil.which("bwrap", path=SYSTEM_BINS)  # never from the helper's PATH
    if exe is None:
        raise OSError(
            "No helper started: the sandbox is on, but the program that limits helpers on Linux is missing. "
            "Someone with admin rights installs it (Ubuntu, Debian: sudo apt install bubblewrap; Fedora: "
            "sudo dnf install bubblewrap). Then start the ticket again."
        )
    if exe in _ok:
        return exe
    argv = [exe, *SPACES, "--die-with-parent", "--ro-bind", "/", "/", "--proc", "/proc", "--dev", "/dev"]
    argv += ["--tmpfs", "/tmp", "--perms", "0000", "--dir", "/tmp/x", "--remount-ro", "/tmp"]
    argv += ["--", "/bin/sh", "-c", ":"]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise OSError(why_not(type(e).__name__)) from None
    if r.returncode:
        said = " ".join((r.stderr or "").split())
        if "nknown option" in said:
            raise OSError(
                "No helper started: the sandbox is on, but this computer's bubblewrap is too old (orch needs "
                "0.5 or newer). Update the system's bubblewrap package, then start the ticket again."
            )
        raise OSError(why_not(said))
    _ok.add(exe)
    return exe


# ------------------------------------------------------------------ private folders


def _base() -> Path:
    """This user's own folder for sandboxes; short, because a Unix socket lies in it."""
    for top in (tempfile.gettempdir(), "/tmp"):
        d = Path(top, f"orch-bwrap-{os.getuid()}")  # orch-box-* is sandbox_env's, which clears those
        if len(str(d)) <= 60:
            break
    with contextlib.suppress(FileExistsError):
        d.mkdir(mode=0o700)
    st = os.lstat(d)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise OSError(f"{d} is not a folder only you can open. Delete it, then start the ticket again.")
    return d


def _remove(d: Path) -> None:
    """A private folder of a sandbox that ended; tools leave folders in it that nobody may write."""

    def again(_fn, p, _e):
        with contextlib.suppress(OSError):
            os.chmod(os.path.dirname(p), 0o700)
            if not os.path.islink(p) and os.path.isdir(p):
                os.chmod(p, 0o700)
                shutil.rmtree(p, ignore_errors=True)
            else:
                os.unlink(p)

    if sys.version_info >= (3, 12):
        shutil.rmtree(d, onexc=again)
    else:
        shutil.rmtree(d, onerror=again)


def _sweep(base: Path) -> None:
    """Folders whose wrapper was killed: its helper ended with it (--die-with-parent)."""
    from orch.services import pid_alive

    for d in base.glob("b[0-9]*-*"):
        pid = d.name[1:].partition("-")[0]
        if pid.isdigit() and not pid_alive(int(pid)):
            _remove(d)


class _Held:
    """Names in one folder that must stay free while helpers work there: each is taken by an empty folder (git
    does not see one) or the file given. Everyone who uses them shares a lock; the last one takes them away,
    or the next one after a kill. They must not go earlier: that would open the name for the others."""

    def __init__(self, base: Path, folder: Path):
        import fcntl
        import hashlib

        self.folder, self._fcntl = folder, fcntl
        name = hashlib.sha256(str(folder).encode()).hexdigest()[:24]
        self.f = open(base / f"held-{name}", "a+", encoding="utf-8")  # noqa: SIM115  held until end()
        self._clean_up()
        fcntl.flock(self.f, fcntl.LOCK_SH)

    def _list(self) -> list[str]:
        self.f.seek(0)
        return [json.loads(x) for x in self.f.read().splitlines() if x]

    def _clean_up(self) -> None:
        with contextlib.suppress(BlockingIOError):
            self._fcntl.flock(self.f, self._fcntl.LOCK_EX | self._fcntl.LOCK_NB)
            for name in reversed(self._list()):  # what lies in a held folder first
                p = self.folder / name
                with contextlib.suppress(OSError):
                    if p.is_dir() and not p.is_symlink():
                        p.rmdir()  # only an empty one
                    elif p.is_file() and p.read_text(encoding="utf-8") in ("", ".\n"):
                        p.unlink()
            self.f.truncate(0)

    def take(self, name: str, text: str | None = None) -> Path:
        p = self.folder / name
        self.f.seek(0, os.SEEK_END)
        self.f.write(json.dumps(name) + "\n")  # noted first: a kill in between leaves nothing unknown
        self.f.flush()
        with contextlib.suppress(FileExistsError):
            if text is None:
                p.mkdir()
            else:
                with open(p, "x", encoding="utf-8") as f:
                    f.write(text)
        return p

    def part(self, folder: Path) -> _Part:
        return _Part(self, folder)

    def end(self) -> None:
        if not self.f.closed:
            self._clean_up()
            self.f.close()


# ------------------------------------------------------------------ what the helper sees


class _View:
    """The folders of the sandbox: deeper ones lie over the ones above, the last word on one path wins."""

    def __init__(self, home: Path):
        self.home = Path(os.path.realpath(home))
        self.at: dict[str, tuple[str, str]] = {}  # place -> (kind, source)
        self.links: dict[str, str] = {}
        self.shut: set[str] = set()  # stays read only with all below it, whatever opens it later

    def real(self, p: Path | str) -> Path:
        """Where p really is; the links on the way are made inside too."""
        todo, at = list(reversed(Path(os.path.abspath(p)).parts[1:])), Path("/")
        for _ in range(400):
            if not todo:
                return at
            part = todo.pop()
            if part == "..":
                at = at.parent
                continue
            step = at / part
            try:
                to = os.readlink(step)
            except OSError:
                at = step
                continue
            self.links[str(step)] = to
            if to.startswith("/"):
                at = Path("/")
            todo += [x for x in reversed(Path(to).parts) if x != "/"]
        raise OSError(f"{p} is a link that leads nowhere. Put that right, then start the ticket again.")

    def _put(self, kind: str, p: Path, source: Path | None) -> None:
        if self.home.is_relative_to(p):
            raise OSError(
                f"No helper started: the sandbox would have to open {p}, and your home folder lies in it. "
                "Move the workspace into a folder of its own, then start the ticket again."
            )
        self.at[str(p)] = (kind, str(source or p))

    def read(self, p: Path | str) -> None:
        r = self.real(p)
        if r.exists() and str(r) not in self.at:
            self._put("--ro-bind", r, None)

    def write(self, p: Path | str, source: Path | None = None) -> Path:
        r = self.real(p)
        self._put("--bind", r, source)
        return r

    def lock(self, p: Path) -> None:
        """Read only, whatever is around it. A link cannot be held: its name could be given to another."""
        if p.is_symlink():
            raise OSError(
                f"No helper started: {p} is a link, and the sandbox cannot keep a link closed. Put the real "
                "file or folder there, then start the ticket again."
            )
        self._put("--ro-bind", p, None)

    def _closed(self, p: Path) -> bool:
        return any(str(d) in self.shut for d in (p, *p.parents))

    def is_open(self, p: Path) -> bool:
        """The helper can write there by now, and what it sees is what really lies there."""
        near = next((self.at[str(d)] + (str(d),) for d in (p, *p.parents) if str(d) in self.at), None)
        return near is not None and near[0] == "--bind" and near[1] == near[2] and not self._closed(p)

    def pin(self, p: Path, top: Path) -> None:
        """p, and each folder above it in top, a mount of its own: none can be renamed. Opens nothing."""
        for d in (*reversed(p.parents), p):
            if d != top and d.is_relative_to(top) and str(d) not in self.at and self.is_open(d):
                self.write(d)

    def args(self) -> list[str]:
        out: list[str] = []
        for p, (kind, source) in sorted(self.at.items(), key=lambda x: (x[0].count("/"), x[0])):
            if self._closed(Path(p)):
                kind = "--ro-bind"
            out += [kind, source, p]
        return out

    def at_home(self) -> list[str]:
        """Places that show what really lies there (not the private home or orch home)."""
        return [p for p, (_, source) in self.at.items() if p == source]

    def link_args(self) -> list[str]:
        """The links nothing that is opened brings along."""
        out: list[str] = []
        known = (*self.at_home(), *SYSTEM)
        for p, to in sorted(self.links.items(), key=lambda x: (x[0].count("/"), x[0])):
            if not any(Path(p).is_relative_to(d) for d in known):
                out += ["--symlink", to, p]
        return out


class _Part:
    """A folder further down in a held one, with its names in the same list: one open file for all of them."""

    def __init__(self, held: _Held, folder: Path):
        self.folder, self._held = folder, held

    def take(self, name: str, text: str | None = None) -> Path:
        return self._held.take(str((self.folder / name).relative_to(self._held.folder)), text)


def _has_git(d: Path) -> bool:
    """A project's folder; not one where another helper's sandbox only holds the name (_hold_all)."""
    g = d / ".git"
    return os.path.lexists(g) and not (g.is_dir() and not g.is_symlink() and not any(g.iterdir()))


def _git_top(work: Path, home: Path) -> Path | None:
    """The folder with the .git the helper's git uses; never the home folder or one above it."""
    for d in (work, *work.parents):
        if home.is_relative_to(d):
            return None
        if _has_git(d):
            return d
    return None


def _hold(view: _View, held: _Held, name: str, text: str | None = None) -> None:
    """The name stays as it is: read only when it is there, else taken."""
    p = held.folder / name
    view.lock(p if os.path.lexists(p) else held.take(name, text))
    view.shut.add(str(p))


def _git_folder(
    view: _View, g: Path, st: dict, base: Path, own: Path | None = None, held=None
) -> _Held | _Part:
    """What git runs or follows, in a git folder that is open for writing: its hooks and settings, and the
    file that names another folder for them. The git folders of submodules (`modules`) as a whole: a helper
    changes a submodule's files, a person commits them there. git's notes about separate copies: all of them,
    but with `own` (the note of the ticket's own copy, there or not yet) only the ones there are of others."""
    st["gits"].add(g)
    if held is None:
        st["held"].append(held := _Held(base, g))
    _hold(view, held, "hooks")
    _hold(view, held, "commondir", ".\n")
    _hold(view, held, "config.worktree", "")
    _hold(view, held, "modules")
    _hold(view, held, "config", "")
    notes = g / "worktrees"
    if own is None or notes.is_symlink():
        if os.path.lexists(notes):
            view.lock(notes)
        return held
    notes.mkdir(exist_ok=True)
    view.write(notes)  # a mount of its own: it cannot be renamed
    for note in sorted(notes.iterdir()):
        if note != own:
            view.lock(note)
    return held


def _projects(box, view: _View, work: Path, st: dict, base: Path) -> None:
    """A workspace of several projects: what git and an editor run later stays closed in each, the ticket's
    folder for copies of them is open (orch copy make). A project, its copy and git's notes about that are
    mounts of their own: a folder above a closed file could be renamed otherwise."""
    from orch.sandboxrun import projects

    copies = view.write(box.copies) if box.copies else None
    # in hidden folders and further down: closed the same way, orch makes no copies of them
    places = st["places"][work]
    for p in projects(work):
        _project(view, p, st, base, copies / p.name if copies else None)
    for p in sorted([*places["found"], *places["shut"]]):
        if not view.is_open(p):
            continue  # closed as a whole already
        view.pin(p.parent, work)
        if p in places["shut"]:  # a helper could have closed it to keep it off this list
            view.lock(p)
        else:
            _project(view, p, st, base, None)


def _linked(view: _View, top: Path, st: dict, base: Path) -> None:
    """In `top`, a folder that is open for writing: git folders with a name of their own, submodules and
    further working copies."""
    from orch import sandbox_later

    places = st["places"][top]
    for p in places["turned"]:  # the link itself cannot be held
        if view.is_open(p):
            view.pin(p.parent, top)
            view.lock(p)
            view.shut.add(str(p))
    git = {p: sandbox_later.git_folders(p) for p in places["linked"]}
    if not git and not places["homes"]:
        return
    st["held"].append(held := _Held(base, top))
    # the shared folders first: what is a note in one of them is closed with it
    homes = [*places["homes"], *(g[0] for g in git.values() if g), *(g[-1] for g in git.values() if g)]
    for g in dict.fromkeys(homes):
        if g in st["gits"] or not view.is_open(g):
            continue
        # it can lie in another open folder than the one that names it
        tops = [t for t in st["places"] if g != t and g.is_relative_to(t)]
        near = max(tops, key=lambda t: len(t.parts), default=None)
        if near is None or _orchs(g, near):
            view.lock(g)
            view.shut.add(str(g))
            continue
        view.pin(g, near)
        if near == top:
            part = held.part(g)
        else:
            st["held"].append(part := _Held(base, g))
        _git_folder(view, g, st, base, held=part)
        _hold(view, part, ".git")  # git would take that for the project
        _named_in_settings(view, st, base, g, g, g, part, part)
    for p in sorted(git):
        if not view.is_open(p):
            continue
        view.pin(p, top)
        view.lock(p / ".git")
        view.shut.add(str(p / ".git"))
        names = held.part(p)
        if git[p]:
            g, in_g = git[p][0], None
            if g.is_relative_to(top):
                in_g = held.part(g)
            elif view.is_open(g):
                st["held"].append(in_g := _Held(base, g))
            _named_in_settings(view, st, base, g, p, p, names, in_g, git[p][-1])
        _hold_all(view, names, st, base)


def _led_to(view: _View, st: dict, base: Path, p: Path) -> None:
    """The place a closed link leads to: only that file is closed, the folders above it cannot be moved. One
    that is not there yet is held by its first missing name."""
    from orch import sandbox_later

    if not view.is_open(p):
        return
    sandbox_later.refuse_above(p, st["also"])
    top = next(d for d in p.parents if str(d) in view.at)
    there = p
    while not os.path.lexists(there.parent):
        there = there.parent
    view.pin(there.parent, top)
    if not os.path.lexists(there):
        st["held"].append(held := _Held(base, there.parent))
        held.take(there.name, "" if there == p else None)
    view.lock(there)
    view.shut.add(str(there))


def _orchs(p: Path, top: Path) -> bool:
    """Is p in an orch folder below top?"""
    return ".orch" in p.parts[len(top.parts) :]


def _project(view: _View, p: Path, st: dict, base: Path, copy: Path | None) -> None:
    """One project of the workspace, and `copy`, where the ticket's copy of it is or may come."""
    view.write(p)
    st["held"].append(names := _Held(base, p))
    g, own = p / ".git", p / ".git" / "worktrees" / "-"  # "-": there is no copy yet
    view.write(g)
    if copy is not None and os.path.lexists(copy):
        if copy.is_symlink() or not copy.is_dir():
            view.lock(copy)
            raise OSError(
                f"No helper started: {copy} is not a folder. Remove it, then start the ticket again."
            )
        view.write(copy)
        own, common = _copys_notes(view, copy / ".git", copy)
        if common != g:
            raise OSError(f"No helper started: {copy} is no copy of {p.name}. Remove it, then start again.")
    held = _git_folder(view, g, st, base, own)
    if own.name != "-":
        _own_notes(view, own, st, base)
        st["held"].append(there := _Held(base, copy))  # a copy made in this run: from the next start on
        _named_in_settings(view, st, base, g, copy, copy, there, held)
        _hold_all(view, there, st, base)
    _named_in_settings(view, st, base, g, p, p, names, held)
    _hold_all(view, names, st, base)


def _named_in_settings(
    view: _View, st: dict, tmp_base: Path, g: Path, top: Path, work: Path, held: _Held, git: _Held | None,
    own: Path | None = None,
) -> None:  # fmt: skip
    """What git's settings name in an open folder (sandbox_later) stays closed. `git`: the names held in the
    git folder, None when that is only to read."""
    from orch import sandbox_later

    for folder in sandbox_later.hook_folders(g, top, work, own):
        st["led"] += sandbox_later.led_to(folder)
    for base, name in sandbox_later.named_in_settings(g, top, work, st["also"], st["never"], own):
        if base == g and git is None:
            continue
        if base not in (work, g):  # in another folder the helper may write
            st["held"].append(other := _Held(tmp_base, base))
        held_in = held if base == work else git if base == g else other
        if view.is_open(base / name):
            _hold(view, held_in, name)
        else:  # closed or hidden: closing it here would show it. One that is opened later: see _wrap
            st["named"].append((held_in, name))


def _git(view: _View, work: Path, st: dict, base: Path, names: _Held) -> None:
    """The project the folder belongs to: a workspace's own git folder, or the one a ticket's copy uses."""
    top = _git_top(work, view.home)
    if top is None:
        return
    g = top / ".git"
    if g.is_symlink():
        view.lock(g)  # says why it cannot be
    view.read(top)  # a workspace below the project's top folder: the rest of the project is only to read
    if top != work and os.path.lexists(top / ".orch"):  # of a workspace up there
        view.lock(top / ".orch")  # says why a link cannot be
        _named_only(view, top / ".orch", st["tmp"])
    if g.is_dir():
        view.write(g)
        own_names = _git_folder(view, g, st, base)
        _named_in_settings(view, st, base, g, top, work, names, own_names)
        return
    from orch import sandbox_later

    own, common = _copys_notes(view, g, top)
    view.read(common)
    _named_in_settings(view, st, base, common, top, work, names, None)
    for name in sandbox_later.GIT_OPEN:
        if (common / name).is_symlink():
            view.lock(common / name)
        if (common / name).is_dir():
            view.write(common / name)
    _own_notes(view, own, st, base)


def _copys_notes(view: _View, g: Path, top: Path) -> tuple[Path, Path]:
    """A ticket's copy: its .git is a file that names the copy's own folder in the project's git folder. Both,
    once each names the other; the file is closed."""
    view.lock(g)
    try:
        word, _, where = g.read_text(encoding="utf-8").strip().partition(": ")
        own = view.real(top / where)
        common = view.real(own / (own / "commondir").read_text(encoding="utf-8").strip())
        back = Path((own / "gitdir").read_text(encoding="utf-8").strip())  # git writes both ways
        good = word == "gitdir" and own.parent == common / "worktrees" and (common / "HEAD").is_file()
        good = good and os.path.realpath(own / back) == str(g)
    except (OSError, UnicodeDecodeError):
        good = False
    if not good:
        raise OSError(
            f"No helper started: {g} does not name the git folder of a copy orch knows. Make the copy again, "
            "then start the ticket again."
        )
    return own, common


def _own_notes(view: _View, own: Path, st: dict, base: Path) -> None:
    """git's notes about the ticket's own copy: open, but for what says where the copy belongs."""
    view.write(own)
    view.lock(own / "commondir")
    view.lock(own / "gitdir")
    st["held"].append(held := _Held(base, own))
    _hold(view, held, "config.worktree", "")
    _hold(view, held, "modules")


def _locked() -> list[str]:
    """LOCKED and the folders agent tools keep their settings and hooks in."""
    from orch import adapters

    return sorted({*LOCKED, *(n for n in adapters.AGENT_CONTROL_NAMES if n.startswith("."))})


def _hold_all(view: _View, held: _Held, st: dict, base: Path) -> None:
    """Every locked name in the folder that is open for writing."""
    from orch import sandbox_later

    free = (
        [] if _has_git(held.folder) else [".git", "HEAD"]
    )  # HEAD: git takes such a folder for a project too
    p = held.folder / ".github"  # an agent tool's hooks lie in it; the rest is work
    if p.is_symlink():
        view.lock(p)  # says why it cannot be: opening it would open where it leads
    if not p.exists():
        held.take(".github")  # else the helper could make it with hooks in it
    if p.is_dir():
        view.write(p)  # a mount of its own: it cannot be renamed
        _hold(view, held, ".github/hooks")
    else:
        view.lock(p)
    for name in (*_locked(), *free):
        _hold(view, held, name)
    for name in (*_locked(), ".github"):
        for folder in (held.folder / name, held.folder / name / "hooks"):
            st["led"] += sandbox_later.led_to(folder, hooks=False)


def _store(box, view: _View, root: Path, tmp: Path) -> None:
    """The ticket store: read only but for what orch's commands write for a ticket; the secrets hidden."""
    d = root / ".orch"
    if not os.path.lexists(d):
        return
    view.lock(d)
    for name, mode in (("run", 0o755), ("secrets", 0o700)):
        if not os.path.lexists(d / name):
            (d / name).mkdir(mode=mode)
        view.lock(d / name)  # refuses a link
        del view.at[str(d / name)]
    for name in ("tickets", *STORE_OPEN):
        with contextlib.suppress(FileExistsError):
            (d / name).mkdir()
    shown = _named_only(view, d, tmp)
    (shown / "secrets").mkdir()
    (shown / "run").mkdir()
    view.at[str(d / "run")] = ("--bind", str(tmp / "run"))
    for kind in ("hooks", "mcp"):  # this run's own, for the helper tool's start
        with contextlib.suppress(FileNotFoundError):
            shutil.copyfile(d / "run" / f"{kind}-{box.run}.json", tmp / "run" / f"{kind}-{box.run}.json")
    if (d / "tickets").is_symlink():
        view.lock(d / "tickets")  # says why it cannot be
    for name in STORE_OPEN:
        if (d / name).is_symlink():
            view.lock(d / name)
        view.write(d / name)
    _own_files(box, view, root)


def _own_files(box, view: _View, root: Path) -> None:
    """The folder of the files of the run's ticket (and of the one its session is bound to): open."""
    from orch import runtoken, tickets

    for tid in runtoken.own_tickets(root, {**box.record, "ticket": box.tid}):
        if not tickets.ID_RE.fullmatch(tid) or not (tickets.tickets_dir(root) / f"{tid}.json").is_file():
            continue
        folder = tickets.tickets_dir(root) / tid
        if folder.is_symlink():
            view.lock(folder)  # says why it cannot be: opening it would open where it leads
        with contextlib.suppress(FileExistsError):
            folder.mkdir()
        view.write(folder)


def _named_only(view: _View, store: Path, tmp: Path) -> Path:
    """In place of this .orch: a folder that holds only what sandboxrun.STORE_READ names, read only."""
    from orch.sandboxrun import STORE_READ

    shown = Path(tempfile.mkdtemp(prefix="store-", dir=tmp))
    view.at[str(store)] = ("--ro-bind", str(shown))
    for name in STORE_READ:
        p, at = store / name, shown / name
        if p.is_symlink() or not p.exists() or p.parent.is_symlink():
            continue
        at.parent.mkdir(exist_ok=True)
        at.mkdir() if p.is_dir() else at.touch()  # a mount needs something to lie on
        view.at[str(p)] = ("--ro-bind", str(p))
    return shown


def _others_stores(view: _View, root: Path, writable, only_read, tmp: Path) -> None:
    """Workspaces inside these folders: read only, and of each only what is named. The folders above one are
    mounts of their own: moved away, the next start would not find it by its name. A folder orch cannot look
    into is empty inside: a helper could have closed it to hide one."""
    from orch.sandboxrun import plain_store, stores

    own = [p / ".orch" for p in (root, *writable)]
    for top in dict.fromkeys((root, *writable, *only_read)):
        found, dark = stores(top)
        for d in (*(p for p in found if p not in own), *dark):
            above = [p for p in reversed(d.parents) if p != top and p.is_relative_to(top)]
            shut = any(view.at.get(str(p), ("",))[0] == "--ro-bind" for p in above)  # closed as a whole
            if d in dark:
                view.at[str(d)] = ("--ro-bind", str(tmp / "empty"))
            else:
                _named_only(view, d, tmp)
            for p in above if top in writable and not shut else ():
                if str(p) not in view.at:
                    view.write(p)
    for d in (w / ".orch" for w in writable if w != root):  # a copy's own: files for the ticket lie in it
        plain_store(d)
        if d.is_dir():
            view.write(d)
            for name in ("secrets", "run"):
                if (d / name).is_dir():
                    view.at[str(d / name)] = ("--ro-bind", str(tmp / "empty"))


def _tools(view: _View, argv: list[str], env: dict, open_: tuple[Path, ...]) -> None:
    """The person's tool chains, the program folders on PATH, and the helper tool itself. Not those in the
    workspace: they come with it, and a name there may be a helper's own link to somewhere else."""

    def ours(p: Path | str) -> bool:
        return any(
            Path(x).is_relative_to(o) for x in (os.path.abspath(p), os.path.realpath(p)) for o in open_
        )

    for t in TOOLS:
        view.read(view.home / t)
    for d in dict.fromkeys(env.get("PATH", "").split(os.pathsep)):
        if not os.path.isabs(d) or not os.path.isdir(d):
            continue
        r = Path(os.path.realpath(d))
        if r.is_relative_to(view.home) and r != view.home and not ours(d):
            view.read(d)
    exe = shutil.which(argv[0], path=env.get("PATH")) if argv else None
    if exe is None or ours(exe):
        return  # not there: said by the start inside, as without the sandbox
    r = view.real(exe)
    if "node_modules" in r.parts:  # a script with its packages beside it
        r = Path(*r.parts[: r.parts.index("node_modules") + 1])
    if not any(r.is_relative_to(d) for d in (*view.at_home(), *SYSTEM)):
        view.read(r)


def _orch_home(box, view: _View, tmp: Path) -> None:
    """A private orch home with copies of the three files of this run. Copies, because orch replaces the real
    ones during the run, and because the helper's process has another number inside."""
    home = box.token.parent.parent if box.token is not None else box.home / ".orch-tool"
    mine = tmp / "orch"
    (mine / "sandbox-runs").mkdir(parents=True)
    with contextlib.suppress(FileNotFoundError):
        text = (home / "sandbox.json").read_text(encoding="utf-8")
        with contextlib.suppress(ValueError, AttributeError):
            from orch import config

            k = config._perm_key(box.root)
            only = {x: v for x, v in json.loads(text).items() if x == k}  # not the other workspaces'
            text = json.dumps(only)
        (mine / "sandbox.json").write_text(text, encoding="utf-8")
    if box.token is not None:
        rec = {k: v for k, v in box.record.items() if not k.startswith(("pid", "agent_pid"))}
        # bubblewrap's first process is 1 and the helper 2; in a container all descend from 1
        rec["agent_pid"] = box.state.get(NAME, {}).get("first", 2)
        runs = mine / "sandbox-runs"
        (runs / f"{box.run}.json").write_text(json.dumps(rec), encoding="utf-8")
        shutil.copyfile(box.token, runs / box.token.name)
        os.chmod(runs / box.token.name, 0o600)
        bound = Path(box.record["bound"])  # the real folder: a person may bind a session that runs
        (runs / bound.name).mkdir()
    at = view.write(home, mine)
    for name in ("sandbox.json", "sandbox-runs"):
        if (mine / name).exists():
            view.at[str(at / name)] = ("--ro-bind", str(mine / name))
    if box.token is not None:
        view.at[str(at / "sandbox-runs" / bound.name)] = ("--ro-bind", str(bound))


# ------------------------------------------------------------------ the engine (contract: sandboxrun)


def wrap(box, argv: list[str], env: dict) -> tuple[list[str], dict]:
    exe = program()
    return wrapped(box, argv, env, lambda plan: _bwrap(exe, plan, argv))


def wrapped(box, argv: list[str], env: dict, build, first: int = 2) -> tuple[list[str], dict]:
    """build(plan) on a fresh plan of this box; nothing stays behind when either fails. For both Linux
    engines (sandbox_kiri). first: the process number inside that everything of the helper descends from."""
    end(box)  # a box is wrapped once; nothing of an earlier try stays
    box.state[NAME] = {"held": [], "first": first}
    try:
        return build(_plan(box, argv, env))
    except BaseException:
        end(box)
        raise


@dataclass
class _Plan:
    """What a helper sees and how it gets out, whichever program closes it in."""

    view: _View
    tmp: Path  # this sandbox's private folder
    root: Path
    work: Path
    env: dict  # the helper's
    door: Path  # the socket of orch's proxy, DOOR inside
    ways: dict  # for _inside


def _plan(box, argv: list[str], env: dict) -> _Plan:
    from orch import sandbox_proxy

    st = box.state[NAME]
    clean = box.state.get("env") or {}  # what the clean start (sandbox_env) prepared
    base = _base()
    _sweep(base)
    tmp = st["tmp"] = Path(tempfile.mkdtemp(prefix=f"b{os.getpid()}-", dir=base))
    for name in ("home", "tmp", "run", "empty"):
        (tmp / name).mkdir(mode=0o700)

    view = _View(box.home)
    root, work = view.real(box.root), view.real(box.work)
    view.at[str(view.home)] = ("--bind", str(tmp / "home"))
    view.real(box.home)
    _tools(view, argv, env, (work, root))
    _orch_home(box, view, tmp)
    own = box.token.parent.parent if box.token is not None else None
    for p in box.reads:
        if own is None or not Path(p).is_relative_to(own):  # those of the orch home are in the private one
            view.read(p)
    for p in (*(clean.get("reads") or ()), *box.looks):
        view.read(p)
    view.read(os.path.realpath(sys.executable))
    view.real(sys.executable)
    if work == root:
        view.write(box.root)
    else:
        view.read(box.root)
        view.write(box.work)
    st["held"].append(names := _Held(base, work))
    # where this helper may write, and where helpers' copies and tests lie: what git's settings name there
    from orch import sandbox_later
    from orch.sandboxrun import git_places, projects

    st["gits"], st["named"], st["led"] = set(), [], []
    shops = projects(work) if work == root else []
    group = view.real(box.copies) if box.copies else None
    there = [d for p in shops if group and (d := group / p.name).is_dir() and not d.is_symlink()]
    st["places"] = places = {top: git_places(top) for top in (work, *there)}
    if work != root:  # a copy: what a helper made in it for its tests stays its own
        places[work]["found"], places[work]["shut"] = [], []
    links = [p for v in places.values() for p in v["linked"]]
    homes = [g for p in links for g in sandbox_later.git_folders(p)] + places[work]["homes"]
    also = [work, *([group] if group else []), *there, *shops, *places[work]["found"], *links]
    also += [
        g
        for g in homes
        if ".git" not in g.parts and any(g != t and g.is_relative_to(t) and not _orchs(g, t) for t in places)
    ]
    st["also"] = tuple(dict.fromkeys(also))
    st["never"] = tuple(
        Path(f(view.home / d)) for d in ("orch-wt", ".orch-test") for f in (str, os.path.realpath)
    )
    _git(view, work, st, base, names)
    _store(box, view, root, tmp)
    _hold_all(view, names, st, base)
    if work == root:
        _projects(box, view, work, st, base)
    for top in places:
        _linked(view, top, st, base)
    for held, name in st["named"]:
        if view.is_open(held.folder / name):
            _hold(view, held, name)
    for p in dict.fromkeys(st["led"]):
        _led_to(view, st, base, p)
    looks = [view.real(p) for p in box.looks]
    copies = view.real(box.copies) if box.copies else None
    made = [p for p in copies.iterdir() if p.is_dir() and not p.is_symlink()] if copies else []
    top = _git_top(work, view.home)  # all of that project is there to read, so workspaces beside this one too
    _others_stores(view, root, (work, *made), (*([top] if top else []), *looks), tmp)
    if folder := clean.get("folder"):
        view.write(folder)

    r = sandbox_proxy.rules(box.agent, box.limits, env, box.root, box.run)
    st["door"] = sandbox_proxy.start(r, tmp / "n", box)
    port = next(p for p in range(PORT, PORT + 400) if p not in r.local_ports())
    env = {k: v for k, v in env.items() if k not in DROP}
    env.update(sandbox_proxy.environ(port))
    if not folder or not str(env.get("TMPDIR", "")).startswith(str(folder)):
        env["TMPDIR"] = "/tmp"
    if (view.home / ".rustup").is_dir():
        env.setdefault("RUSTUP_HOME", str(view.home / ".rustup"))

    ways = {"port": port, "local": r.local_names()}
    return _Plan(view=view, tmp=tmp, root=root, work=work, env=env, door=tmp / "n", ways=ways)


def _bwrap(exe: str, plan: _Plan, argv: list[str]) -> tuple[list[str], dict]:
    view, tmp = plan.view, plan.tmp
    out = [exe, *SPACES, "--unshare-cgroup-try", "--die-with-parent", "--cap-drop", "ALL"]
    for p in SYSTEM:
        if os.path.islink(p):
            out += ["--symlink", os.readlink(p), p]
        elif os.path.isdir(p):
            out += ["--ro-bind", p, p]
    out += ["--proc", "/proc", "--dev", "/dev"]
    out += ["--bind", str(tmp / "tmp"), "/tmp", "--symlink", "/tmp", "/var/tmp"]
    out += ["--perms", "0000", "--dir", "/var/spool/cron"]
    out += ["--ro-bind", str(plan.door), DOOR]
    out += [*view.args(), *view.link_args()]
    if len(out) > 8900:  # bubblewrap itself takes 9000
        raise OSError(
            f"No helper started: {plan.root} holds more git projects, submodules and working copies than the "
            "sandbox can keep apart. Remove some, or start the ticket in a smaller folder."
        )
    out += ["--remount-ro", "/", "--chdir", str(plan.work), "--"]
    return out + inside_argv(plan.ways, argv), plan.env


def inside_argv(ways: dict, argv: list[str]) -> list[str]:
    """This file as the first program in the sandbox."""
    exe, me = os.path.realpath(sys.executable), str(Path(__file__).resolve())
    return [exe, "-I", "-S", me, json.dumps(ways), *argv]


def end(box) -> None:
    st = box.state.pop(NAME, None) or {}
    if "door" in st:
        st["door"].close()
    for h in st.get("held", ()):
        with contextlib.suppress(OSError, ValueError):
            h.end()
    if "tmp" in st:
        _remove(st["tmp"])


# ------------------------------------------------------------------ inside (this file as a program, no orch)


def _no_typing_into_the_terminal() -> None:
    """The helper shares the person's terminal in a live session: refuse the two requests (TIOCSTI, TIOCLINUX)
    that put keys into it as if the person had typed them. By their number, on every processor."""
    import ctypes
    import struct

    low = 28 if sys.byteorder == "big" else 24
    ins = [
        (0x20, 0, 0, low),  # the second argument
        (0x15, 1, 0, 0x5412),
        (0x15, 0, 7, 0x541C),
        (0x20, 0, 0, 0),  # the system call, without the x32 mark
        (0x54, 0, 0, 0xBFFFFFFF),
        (0x15, 3, 0, 514),
        (0x15, 2, 0, 16),
        (0x15, 1, 0, 29),
        (0x15, 0, 1, 54),
        (0x06, 0, 0, 0x00050001),  # refused: not allowed
        (0x06, 0, 0, 0x7FFF0000),
    ]
    code = ctypes.create_string_buffer(b"".join(struct.pack("=HBBI", *i) for i in ins))

    class Prog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    prog = Prog(len(ins), ctypes.addressof(code))
    libc = ctypes.CDLL(None, use_errno=True)
    a = ctypes.c_ulong
    if libc.prctl(38, a(1), a(0), a(0), a(0)) or libc.prctl(22, a(2), ctypes.byref(prog), a(0), a(0)):
        raise OSError(ctypes.get_errno(), "the terminal could not be protected")


def _pump(a, b) -> None:
    import socket

    try:
        while data := a.recv(65536):
            b.sendall(data)
        b.shutdown(socket.SHUT_WR)
    except OSError:
        for s in (a, b):
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)


def _pass_on(c, ask: bytes) -> None:
    """One connection of the helper, to orch's proxy outside; ask: a port of this computer that is allowed."""
    import socket
    import threading

    with c, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as up:
        try:
            up.connect(DOOR)
            if ask:
                up.sendall(ask)
                head = b""
                while not head.endswith(b"\r\n\r\n"):  # byte by byte: what follows is the server's
                    if not (more := up.recv(1)) or len(head) > 4096:
                        return
                    head += more
                if b" 200 " not in head.split(b"\r\n")[0]:
                    return
        except OSError:
            return
        back = threading.Thread(target=_pump, args=(up, c), daemon=True)
        back.start()
        _pump(c, up)
        back.join()


def _way_out(servers: list) -> None:
    """The process that passes connections on, for as long as the sandbox lives."""
    import selectors
    import threading

    keep = [s.fileno() for s, _ in servers]
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    top = 2
    for fd in sorted(keep):
        os.closerange(top + 1, fd)
        top = fd
    os.closerange(top + 1, 65536)
    sel = selectors.DefaultSelector()
    for s, ask in servers:
        sel.register(s, selectors.EVENT_READ, ask)
    while True:
        for key, _ in sel.select():
            with contextlib.suppress(OSError, RuntimeError):
                c, _ = key.fileobj.accept()
                threading.Thread(target=_pass_on, args=(c, key.data), daemon=True).start()


def _not_to_be_touched() -> None:
    """The first process of a container runs as the same user as the helper, which could stop or change it as
    a debugger does. Not from now on; the helper itself is an ordinary program again once it starts."""
    import ctypes

    if ctypes.CDLL(None, use_errno=True).prctl(4, ctypes.c_ulong(0), 0, 0, 0):
        raise OSError(ctypes.get_errno(), "the first process could not be protected")


def _from_host(path: str) -> tuple:
    """What orch outside sends before the helper starts (sandbox_kiri): its environment and the values it
    handed over through a descriptor. The connection stays: once it ends, the sandbox ends."""
    import socket

    line = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    line.connect(path)
    head = b""
    while not head.endswith(b"\n"):
        if not (more := line.recv(65536)):
            raise OSError("orch outside went away")
        head += more
    said = json.loads(head)
    env = said["env"]
    for name, value in said["handed"].items():
        r, w = os.pipe()
        os.write(w, value.encode())  # one short line: it fits the pipe
        os.close(w)
        os.set_inheritable(r, True)
        env[name] = str(r)
    return line, env


def _stay(line, child: int) -> int:
    """The first process of a container: it passes a stop on to the helper, and everything in the sandbox
    ends with the helper, or once orch outside is gone."""
    import select
    import signal

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda n, _f: os.kill(child, n))
    while True:
        with contextlib.suppress(ChildProcessError):
            while (ended := os.waitpid(-1, os.WNOHANG))[0]:  # also what was left to the first process
                if ended[0] == child:
                    code = os.waitstatus_to_exitcode(ended[1])
                    return code if code >= 0 else 128 - code
        if select.select([line], [], [], 0.1)[0]:
            try:
                gone = not line.recv(4096)
            except OSError:
                gone = True
            if gone:
                return 137  # leaving ends every process here: the first one of its process space


def _inside(ways: dict, argv: list[str]) -> int:
    import socket

    line, env = None, None
    try:
        servers = [(socket.create_server(("127.0.0.1", ways["port"]), backlog=64), b"")]
        for p, name in ways["local"].items():
            ask = f"CONNECT {name}:{p} HTTP/1.1\r\n\r\n".encode()
            servers.append((socket.create_server(("127.0.0.1", int(p)), backlog=64), ask))
        if ways.get("host"):
            _not_to_be_touched()
            line, env = _from_host(ways["host"])
        _no_typing_into_the_terminal()
        if os.fork() == 0:
            try:
                os.setsid()
                _way_out(servers)
            finally:
                os._exit(1)
    except Exception as e:  # noqa: BLE001  never go on without a limit
        print(f"No helper started: the sandbox could not be set up ({e}).", file=sys.stderr)
        return 126
    child = os.fork() if line is not None else 0  # in a container this process stays, as its first one
    if child:
        return _stay(line, child)
    try:
        os.execvpe(argv[0], argv, env if env is not None else os.environ)
    except OSError as e:
        print(f"The helper could not be started: {argv[0]}: {e.strerror}", file=sys.stderr)
        if line is not None:
            os._exit(127)  # the helper's own process: it never goes on as a second copy of this one
        return 127


if __name__ == "__main__":
    raise SystemExit(_inside(json.loads(sys.argv[1]), sys.argv[2:]))
