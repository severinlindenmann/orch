"""The macOS engine of the helper sandbox (ORCH-4381, plan ORCH-4110): one Seatbelt profile around the whole
helper, and the network only through orch's proxy.

`wrap` puts `sandbox-exec -f <profile>` in front of the command. sandbox-exec becomes the command (same
process id), and everything the helper starts stays inside. The profile starts from "nothing" and opens:

- to read: the system's folders, tool folders like ~/.cargo/bin or ~/.nvm, the helper's own program and
  box.reads;
- to read and write: the workspace, the folder the helper works in with its git data, the ticket's own copy
  and test folders, and one private folder (home, settings and temporary files; from sandbox_env, else made
  here);
- the network: only orch's proxy (sandbox_proxy), which looks names up itself. With the network `open` also
  this computer's own servers: macOS cannot tell the ones a helper started for its tests from the person's,
  so for `list` and `off` both stay closed;
- system services: the account names, the folder for temporary files, messages between a helper's own
  programs. With the network `open` also the check of TLS names by macOS, which some programs need; it can
  fetch addresses itself, so it stays closed for `list` and `off`.

In the workspace and the ticket's copy what somebody else runs later stays closed for writing: git's hooks and
settings, the settings of agent tools and editors, .envrc, orch's own folder but for the tickets (_LATER,
_orch_rules). The workspace's secrets and the start files of other runs are closed for reading too.

macOS starts no program with the setuid mark inside a sandbox, and `ps` is one. orch and many tools need it,
so a stand-in that reads the same table (sandbox_ps) comes first in PATH; it shows no other process's
arguments.

Not limited: a program that talks to launchd itself may stop or start a background service the person already
has. It cannot add or change one."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
from pathlib import Path

from orch import agentsdata

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
NAME = "macos"  # box.state

_SYSTEM = (
    "/usr", "/bin", "/sbin", "/System", "/Library", "/opt", "/Applications", "/private/etc",
    "/private/var/select", "/private/var/db/timezone",
)  # fmt: skip
_SYSTEM_FILES = (
    "/", "/etc", "/tmp", "/var", "/private/var/db/xcode_select_link", "/dev", "/dev/random", "/dev/urandom",
    "/dev/autofs_nowait",
)  # fmt: skip
# tool folders in the person's home: read only, none holds a sign-in
_TOOLS = (
    ".local/bin", ".local/share/uv/python", ".local/share/uv/tools", ".local/share/pnpm", ".cargo/bin",
    ".rustup", ".nvm/versions", ".volta/bin", ".volta/tools", ".bun/bin", ".bun/install/global",
    ".npm-global", ".pyenv/shims", ".pyenv/versions", ".pyenv/libexec", ".pyenv/bin", ".rbenv/shims",
    ".rbenv/versions", ".fnm/node-versions", ".local/share/fnm", ".local/share/mise/installs", ".deno/bin",
    "go/bin", "go/pkg/mod", "Library/pnpm",
)  # fmt: skip
_DATA = ("/opt/homebrew/var", "/usr/local/var")  # Homebrew's: databases and logs of the person's services
_SERVICES = (
    "com.apple.system.opendirectoryd.libinfo", "com.apple.system.opendirectoryd.membership",
    "com.apple.bsd.dirhelper", "com.apple.system.notification_center",
)  # fmt: skip
_TRUST = ("com.apple.trustd", "com.apple.trustd.agent")
# programs that only ask something outside the sandbox to act
_NO_START = ("/bin/launchctl", "/usr/bin/osascript", "/usr/bin/open", "/usr/bin/shortcuts")
_LATER = (".cursor", ".vscode", ".envrc", ".mcp.json")  # anywhere in the workspace, and _agents "settings"
# orch's own folder is closed for writing but for what a helper's orch commands write: folders, then files of
# .orch/run. The rest is read by orch outside the sandbox: its
# settings, add-ons, the start files of runs, what goes out to other workspaces.
_RUN_OWN = ("tickets", "pending")  # .orch/run/<one of these>/<the run's own ticket>...
_RUN_CLOSED = ("env", "prompt", "hooks", "mcp")  # .orch/run/<one of these>-<run>: another run's are not read
_GIT_LATER = ("hooks", "config", "config.worktree", "commondir")  # in a project's git folder
_COPIES = ("orch-wt", ".orch-test")  # <home>/<one of these>/<ticket key>[-.]name
# letters a Mac's disk takes for a plain one, besides upper and lower case
_ALIKE = {"s": "\u017f", "k": "\u212a"}


# ------------------------------------------------------------------ paths and the profile's language


def _agents(key: str) -> list[str]:
    """What agents/sandbox_macos.json says about every agent program: "program", "settings" or "temp_env"."""
    doc = json.loads(agentsdata.agents_dir().joinpath("sandbox_macos.json").read_bytes())
    found = (a.get(key) or [] for a in doc["adapters"].values())
    return [v for f in found for v in ([f] if isinstance(f, str) else f)]


def _real(p: str | Path) -> str:
    """The path as macOS itself names it (links followed, letters as on the disk): the profile compares with
    that. What is not there yet keeps its name under the folder that is."""
    import fcntl

    path = os.path.realpath(p)
    rest: list[str] = []
    while not os.path.lexists(path):
        path, name = os.path.split(path)
        rest.insert(0, name)
    with contextlib.suppress(OSError, AttributeError):
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_EVTONLY", 0))
        try:
            got = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)
        finally:
            os.close(fd)
        path = os.fsdecode(got.split(b"\0", 1)[0]) or path
    return os.path.join(path, *rest)


def _q(p: str) -> str:
    if any(ord(c) < 32 for c in p):
        raise OSError(
            f"orch cannot limit a helper in a folder with a line break in its name ({p!r}). Rename it."
        )
    return '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _rx(text: str) -> str:
    """This text in a regular expression of the profile, which knows fewer escapes than Python's; a quote
    would end the expression, so any character may stand there."""
    return re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", text).replace('"', ".")


def _any_case(name: str) -> str:
    """A regular expression for this name in every spelling the disk takes for the same file."""
    out = []
    for c in name:
        forms = dict.fromkeys((c.lower(), c.upper(), _ALIKE.get(c.lower(), c)))
        plain = [_rx(f) for f in forms]
        out.append(plain[0] if len(plain) == 1 else "(" + "|".join(plain) + ")")
    return "".join(out)


def _named(names, tail: str = "(/|$)") -> str:
    return '(regex #"/(' + "|".join(_any_case(n) for n in names) + f'){tail}")'


def _sub(paths) -> str:
    return " ".join(f"(subpath {_q(p)})" for p in paths)


def _lit(paths) -> str:
    return " ".join(f"(literal {_q(p)})" for p in paths)


def _under(p: str, base: str) -> bool:
    return p == base or p.startswith(base.rstrip("/") + "/")


# ------------------------------------------------------------------ what belongs to this helper


def _read(p: str) -> str:
    """A one-line note of git. A helper may have written it: only a plain file, only its first bytes, never a
    link, a pipe or a line with odd characters."""
    with contextlib.suppress(OSError, ValueError):
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            text = os.read(fd, 4096).decode("utf-8").strip() if stat.S_ISREG(os.fstat(fd).st_mode) else ""
        finally:
            os.close(fd)
        return "" if any(ord(c) < 32 for c in text) else text
    return ""


def _git(folder: str, home: str) -> tuple[str | None, str | None]:
    """(the `.git` that serves this folder, the project's git folder with its history), or None for each.
    A helper of an earlier turn could have written such a file, so a separate copy counts only when the
    project's git folder names it too: git's own note `worktrees/<name>/gitdir` leads back to it."""
    at = folder
    while at not in ("/", home):
        dot = os.path.join(at, ".git")
        if os.path.islink(dot):
            return dot, None
        if os.path.isdir(dot):
            return dot, dot
        if os.path.isfile(dot):
            own = _real(os.path.join(at, _read(dot).removeprefix("gitdir:").strip()))
            back = _read(os.path.join(own, "gitdir"))
            common = os.path.dirname(os.path.dirname(own))
            proven = os.path.basename(os.path.dirname(own)) == "worktrees" and back and _real(back) == dot
            proven = proven and all(
                os.path.exists(os.path.join(common, n)) for n in ("HEAD", "objects", "refs")
            )
            return dot, common if proven and not _under(home, common) else None
        at = os.path.dirname(at)
    return None, None


def _closed_notes(common: str, dots: list[str]) -> tuple[list[str], list[str]]:
    """git's notes about the separate copies there are: (folders of other copies, the files of this helper's
    own copy that say where its project is, with the folders above them, which could be moved). All stay
    closed for writing; a new copy can still be made beside them."""
    top = os.path.join(common, "worktrees")
    folders, files = [], [top]
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(top)):
            d = os.path.join(top, name)
            if any(ord(c) < 32 for c in name):  # git makes no such name, and the profile cannot say it
                return [top], []
            back = _read(os.path.join(d, "gitdir"))
            if back and _real(back) in dots:
                files += [d, *(os.path.join(d, f) for f in ("commondir", "gitdir", "config.worktree"))]
            else:
                folders.append(d)
    return folders, files


def _only_mine(box, key: str) -> bool:
    """No other ticket has this key: the helper can write its own ticket, and so another one's key into it."""
    want = f'"{key.lower()}"'.encode()
    for p in Path(box.root, ".orch", "tickets").glob("t_*.json"):
        if p.stem == box.tid:
            continue
        with contextlib.suppress(OSError):
            for found in re.finditer(rb'"key":\s*("[^"]*")', p.read_bytes()):
                if found.group(1).lower() == want:
                    return False
    return True


def _copies_there(box, shops: list[str], home: str) -> list[str]:
    """The ticket's copies of these projects, those there are. An earlier helper could have put a link or
    another project in their place: nothing is opened then."""
    if box.copies is None:
        return []
    if os.path.islink(box.copies):
        raise OSError(f"No helper started: {box.copies} is a link. Remove it, then start the ticket again.")
    out = []
    for shop in shops:
        p = os.path.join(_real(box.copies), os.path.basename(shop))
        if not os.path.lexists(p):
            continue
        dot = os.path.join(p, ".git")
        plain = os.path.isdir(p) and not os.path.islink(p) and os.path.isfile(dot) and not os.path.islink(dot)
        if not plain or _git(p, home)[1] != os.path.join(shop, ".git"):
            raise OSError(
                f"No helper started: {p} is no copy of {os.path.basename(shop)}. Remove it, then start again."
            )
        out.append(p)
    return out


def _own_copies(box, home: str) -> list[str]:
    """Expressions for the ticket's own folders outside the workspace, whether they exist yet or not."""
    from orch import tickets

    out = [f"^{_rx(_real(box.copies))}(/|$)"] if box.copies else []
    try:
        key = str(tickets.load(box.root, box.tid).get("key") or "")
    except Exception:  # noqa: BLE001  no such ticket (the escape tests): no folders of its own
        return out
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9]*-[0-9]+", key) and _only_mine(box, key):
        for d in _COPIES:
            out.append(f"^{_rx(_real(os.path.join(home, d)))}/{_any_case(key)}([-.][^/]*)?(/|$)")
    return out


def _links(p: str) -> list[str]:
    """Every link on the way to p, folders included (uv links to its Python): macOS reads each."""
    todo, at, out = os.path.abspath(p).split("/")[:0:-1], "/", []
    while todo and len(out) < 32:  # as many links as macOS itself follows
        step = os.path.normpath(os.path.join(at, todo.pop()))
        if not os.path.islink(step):
            at = step
            continue
        out.append(os.path.join(_real(at), os.path.basename(step)))
        to = os.readlink(step)
        at = "/" if to.startswith("/") else at
        todo += [x for x in reversed(to.split("/")) if x]
    return out


def _program(argv0: str, env: dict, home: str) -> list[str]:
    """The helper's own program: every link that leads to it, the file, and what it comes in when that is an
    app or a node package."""
    found = shutil.which(argv0, path=env.get("PATH"))
    if not found:
        raise OSError(f"orch cannot find the program {argv0}. Next: orch doctor")
    out = _links(found)
    real = _real(found)
    out.append(real)
    app, inside, _ = real.partition(".app/Contents/")
    if inside:
        out.append(app + ".app")
    before, inside, _ = real.rpartition("/node_modules/")
    if inside:
        out.append(before + "/node_modules")
    return [p for p in dict.fromkeys(out) if not _under(home, p)]


def _own_tickets(box) -> list[str]:
    """The run's ticket, and the one a person bound a session without a ticket to."""
    from orch import sessions

    also = sessions.bound(box.root, box.tid)
    return [box.tid, *([also["id"]] if also else [])]


def _orch_rules(root: str, run: str, tids: list[str]) -> list[str]:
    """What of the workspace's .orch is open, the last word on it."""
    orch = os.path.join(root, ".orch")
    base = _rx(orch) + "/" + _any_case("run")
    # the ticket's file, its folder, lock and temporary neighbours
    own = f"([.](lock-|tmp-)?)?({'|'.join(_rx(t) for t in tids)})([^a-z0-9].*)?"
    mine = [
        f"^{_rx(orch)}/tickets/{own}$",
        f"^{_rx(orch)}/diag/",
        f"^{base}/locks/[^/]+$",  # what `orch lock` writes; the folder itself is made by wrap
        f"^{base}/({'|'.join(_RUN_OWN)})(/{own})?$",
    ]
    named = f"/{_any_case('.orch')}/"
    return [
        f"(deny file-write* file-link (subpath {_q(orch)}))",
        "(allow file-write* file-link " + " ".join(f'(regex #"{m}")' for m in mine) + ")",
        f"(deny file-read* file-write* file-link (require-all (subpath {_q(root)}) (require-any "
        f'(regex #"{named}{_any_case("secrets")}(/|$)")'
        f' (regex #"{named}{_any_case("run")}/({"|".join(_any_case(n) for n in _RUN_CLOSED)})-"))))',
        "(allow file-read* "
        + _lit(f"{orch}/run/{n}-{who}.json" for n in ("hooks", "mcp") for who in (run, *tids))
        + ")",
    ]


# ------------------------------------------------------------------ the profile


def profile(
    box, *, private: str, tools: str, port: int, local_ports=(), program=(), tty: str | None = None
) -> str:
    home, root, work = _real(box.home), _real(box.root), _real(box.work)
    if _under(home, root) or _under(home, work):
        raise OSError(
            "orch cannot limit a helper in a workspace that is the whole home folder. Move the workspace "
            "into a folder of its own, or: orch config set sandbox.mode off"
        )
    from orch.sandboxrun import projects

    shops = [_real(p) for p in projects(Path(root))]
    mine = _copies_there(box, shops, home)
    gits = [_git(p, home) for p in dict.fromkeys((root, work, *shops, *mine))]
    commons = [c for _, c in gits if c]
    write = list(dict.fromkeys([root, work, *commons, private]))
    ours = [p for p in write if p != private]
    copies = " ".join(f'(regex #"{r}")' for r in _own_copies(box, home))
    reads = [
        *program,
        *_links(sys.executable),
        *(_real(p) for p in (*box.reads, *box.looks, tools)),
    ]  # a link and its end
    reads += [
        _real(os.path.join(home, t))
        for t in (*_TOOLS, *_agents("program"))
        if os.path.exists(os.path.join(home, t))
    ]
    # a tool folder that is a link to the whole home or above it opens nothing
    reads = [p for p in dict.fromkeys(reads) if not _under(home, p)]
    up = " ".join(
        f"(path-ancestors {_q(p)})"
        for p in dict.fromkeys(
            [
                *write,
                *reads,
                *(f"{home}/{d}/x" for d in _COPIES),
                *([_real(box.copies)] if box.copies else []),
            ]
        )
    )
    dots = [dot for dot, _ in gits if dot]
    notes = [_closed_notes(c, dots) for c in dict.fromkeys(commons)]
    agent_later = (*_LATER, *_agents("settings"))
    later = f"/({_any_case('modules')}/.*/)?(" + "|".join(_any_case(n) for n in _GIT_LATER) + ")(/|$)"
    git_later = f'(regex #"/{_any_case(".git")}{later}")'
    by_path = " ".join(f'(regex #"^{_rx(c)}{later}")' for c in dict.fromkeys(commons))  # one not named .git
    is_open = box.limits.get("network") == "open"
    ports = ("*",) if is_open else dict.fromkeys(int(p) for p in (port, *local_ports))
    net = " ".join(f'(remote ip "localhost:{p}")' for p in ports)
    services = _SERVICES + (_TRUST if is_open else ())
    out = [
        "(version 1)",
        "(deny default)",
        '(import "dyld-support.sb")',
        "(allow process-exec process-fork)",
        f"(deny process-exec {_lit(_NO_START)})",
        "(allow signal (target same-sandbox))",
        # another process's arguments and variables: both rules are needed, either one alone lets them through
        "(deny process-info*)",
        "(allow process-info* (target same-sandbox))",
        '(allow sysctl-read (require-not (sysctl-name-prefix "kern.procargs")))',
        '(allow system-info (info-type "vfs.disk-space"))',
        "(allow ipc-posix-sem)",
        '(allow ipc-posix-shm-read* (ipc-posix-name "apple.shm.notification_center"))',
        '(allow ipc-posix-shm* (ipc-posix-name-regex #"^/?(psm_|mp-|pym-)"))',
        "(allow mach-lookup " + " ".join(f"(global-name {_q(s)})" for s in services) + ")",
        # reading
        f"(allow file-read* {_sub(_SYSTEM)} {_lit(_SYSTEM_FILES)})",
        f"(deny file-read* {_sub(_DATA)})",
        '(allow file-read* (regex #"^/private/var/folders/[^/]+/[^/]+/T/xcrun_db"))',
        f"(allow file-read-metadata {up})",
        f"(allow file-read* {_sub(reads)})",
        # orch looks its run up by listing this folder: the names, never another run's file
        *([f"(allow file-read-data {_lit([_real(box.token.parent)])})"] if box.token else []),
        '(deny file-read* (literal "/bin/ps"))',  # orch then takes the stand-in from PATH (procs.PS)
        # devices, and terminals the helper opens itself
        '(allow file-read* file-write-data (literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty")'
        ' (literal "/dev/ptmx") (literal "/dev/dtracehelper") (subpath "/dev/fd"))',
        '(allow file-ioctl (literal "/dev/tty") (literal "/dev/ptmx") (literal "/dev/dtracehelper"))',
        "(allow pseudo-tty)",
        '(allow file-read* file-write* file-ioctl (require-all (regex #"^/dev/ttys[0-9]+$")'
        ' (extension "com.apple.sandbox.pty")))',
        # reading and writing
        f"(allow file-read* file-write* file-link {_sub(write)} {copies})",
        # closed again
        f"(deny file-write* file-link (require-all (require-any {_sub(ours)} {copies}) {git_later}))",
        f"(deny file-write* file-link (require-all (require-any {_sub(ours)}) {_named(['.git'], '$')}))",
        *(
            [
                f"(deny file-write* file-link (require-all (require-any {copies}) {_named(['.git'], '$')}"
                " (require-any (vnode-type DIRECTORY) (vnode-type SYMLINK))))"
            ]
            if copies
            else []
        ),
        # a copy made in this run is closed from the next start on: git must still write its files now
        f"(deny file-write* file-link (require-all (require-any {_sub(dict.fromkeys((root, work, *mine)))})"
        f" {_named(agent_later)}))",
        f"(deny file-write* file-link {_lit(dict.fromkeys((*ours, *shops, *mine)))} {by_path})",
        # the folder of the copies itself stays: a link there would open where it leads at the next start
        *([f"(deny file-write* file-link (literal {_q(_real(box.copies))}))"] if box.copies else []),
        *_orch_rules(root, box.run, _own_tickets(box)),
        # the network: the proxy, and servers of the helper's own
        f"(allow network-outbound {net})",
        '(allow network-bind network-inbound (local ip "localhost:*"))',
        f"(allow network-bind network-inbound network-outbound (subpath {_q(private)}))",
    ]
    if tty:
        out.append(f"(allow file-read* file-write* file-ioctl (literal {_q(tty)}))")
    for folders, files in notes:  # after everything that opens
        if folders or files:
            out.append(f"(deny file-write* file-link {_sub(folders)} {_lit(files)})")
    if dots:
        out.append(f"(deny file-write* file-link {_lit(dots)})")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ the interface of sandboxrun


def _tty() -> str | None:
    """The terminal of a live session: the wrapper's own, which the helper keeps."""
    for fd in (0, 1, 2):
        with contextlib.suppress(OSError):
            return os.ttyname(fd)
    return None


def _write_ps(folder: Path) -> None:
    code = Path(__file__).resolve().with_name("sandbox_ps.py")
    p = folder / "ps"
    p.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -I -S {shlex.quote(str(code))} "$@"\n',
        encoding="utf-8",
    )
    p.chmod(0o755)


def _git_choices(env: dict, private: str, tools: Path) -> dict:
    """git reads no settings file it may not open, and does not write into the project's settings when it
    makes a branch."""
    out = dict(env)
    if "GIT_CONFIG_GLOBAL" not in out and not _under(_real(out.get("HOME") or "/"), private):
        (tools / "gitconfig").write_text("", encoding="utf-8")
        out["GIT_CONFIG_GLOBAL"] = str(tools / "gitconfig")
    n = out.get("GIT_CONFIG_COUNT", "0")
    n = int(n) if n.isdigit() else 0
    out[f"GIT_CONFIG_KEY_{n}"], out[f"GIT_CONFIG_VALUE_{n}"] = "branch.autoSetupMerge", "false"
    out["GIT_CONFIG_COUNT"] = str(n + 1)
    return out


def wrap(box, argv: list[str], env: dict) -> tuple[list[str], dict]:
    from orch import sandbox_proxy

    if not os.access(SANDBOX_EXEC, os.X_OK):
        raise OSError("orch cannot limit helpers here: this macOS has no sandbox-exec. Next: orch doctor")
    end(box)  # a box is wrapped once; a second time starts over
    mine = box.state[NAME] = {}
    if (Path(box.root) / ".orch").is_dir():  # `orch lock` writes in it; inside, the folder itself is closed
        (Path(box.root) / ".orch" / "run" / "locks").mkdir(parents=True, exist_ok=True)
    if box.copies:  # git notes a copy there; inside, the folder itself is closed
        from orch.sandboxrun import projects

        for p in projects(Path(box.root)):
            (p / ".git" / "worktrees").mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="orch-limits-"))  # outside the helper's reach but for `tools`
    mine["folder"] = str(folder)
    try:
        tools = folder / "tools"
        tools.mkdir()
        _write_ps(tools)
        private = (box.state.get("env") or {}).get("folder")
        if not private:
            private = str(folder / "private")
            os.mkdir(private, 0o700)
            env = {**env, "TMPDIR": private}
        private = _real(private)
        program = _program(argv[0], env, _real(box.home))
        program += [_real(p) for p in (box.state.get("env") or {}).get("reads", ())]
        rules = sandbox_proxy.rules(box.agent, box.limits, env, box.root, run=box.run)
        door = mine["door"] = sandbox_proxy.start(rules, box=box)
        env = _git_choices({**env, **sandbox_proxy.environ(door.port)}, private, tools)
        env["PATH"] = os.pathsep.join(p for p in (str(tools), env.get("PATH")) if p)
        temp = env.get("TMPDIR") or private  # /tmp is closed; these go there whatever TMPDIR says
        env.setdefault("TMPPREFIX", os.path.join(temp, "zsh"))
        for name in _agents("temp_env"):
            env.setdefault(name, temp)
        text = profile(
            box, private=private, tools=str(tools), port=door.port, local_ports=rules.local_ports(),
            program=program, tty=_tty(),
        )  # fmt: skip
        file = folder / "profile.sb"
        file.write_text(text, encoding="utf-8")
    except BaseException:
        end(box)
        raise
    return [SANDBOX_EXEC, "-f", str(file), "--", *argv], env


def end(box) -> None:
    mine = box.state.pop(NAME, None)
    if not mine:
        return
    if mine.get("door") is not None:
        with contextlib.suppress(Exception):
            mine["door"].close()
    if mine.get("folder"):
        shutil.rmtree(mine["folder"], ignore_errors=True)
