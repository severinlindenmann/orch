"""The macOS engine of the helper sandbox (ORCH-4381, plan ORCH-4110): one Seatbelt profile around the whole
helper, and the network only through orch's proxy.

`wrap` puts `sandbox-exec -f <profile>` in front of the command. sandbox-exec becomes the command (same
process id), and everything the helper starts stays inside. The profile starts from "nothing" and opens:

- to read: the system's folders, tool folders like ~/.cargo/bin or ~/.nvm, the helper's own program,
  box.reads, and the workspace when the helper works in a copy of it;
- to read and write: the folder the helper works in with its git data, the ticket's own copy
  and test folders, and one private folder (home, settings and temporary files; from sandbox_env, else made
  here);
- the network: only orch's proxy (sandbox_proxy), which looks names up itself. With the network `open` also
  this computer's own servers: macOS cannot tell the ones a helper started for its tests from the person's,
  so for `list` and `off` both stay closed;
- system services: the account names, the folder for temporary files, messages between a helper's own
  programs. With the network `open` also the check of TLS names by macOS, which some programs need; it can
  fetch addresses itself, so it stays closed for `list` and `off`.

In the workspace and the ticket's copy what somebody else runs later stays closed for writing: git's hooks and
settings, the folders those name (sandbox_later) or a link in their place leads to, the settings of agent
tools and editors, .envrc, .github/hooks, orch's own folder but for the tickets (_LATER, _closed,
_orch_rules). Of a .orch only what sandboxrun.STORE_READ names is read, of .orch/run only this run's part.

macOS compares a rule with the path a call names, never with what lies below it. So no folder is cloned (one
call, and all of it has new names), single files are; and what holds another workspace's .orch is not moved.

macOS starts no program with the setuid mark inside a sandbox, and `ps` is one. orch and many tools need it,
so a stand-in that reads the same table (sandbox_ps) comes first in PATH; it shows no other process's
arguments.

When the helper's process ends, every program that carries its profile is ended, also one that left its
process group and tree (sandbox_procs).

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
import unicodedata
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
# and settings of those services, which can hold passwords; open of them is what tools need to start
_BREW_ETC = "^(/opt/homebrew|/usr/local)/etc"
_BREW_OPEN = (
    "(ca-cert[^/]*(/.*)?|openssl(@[0-9.]+)?/(openssl[.]cnf|cert[.]pem|certs(/.*)?)|fonts(/.*)?"
    "|gnutls/cert[.]pem|(pkcs11|rustup)(/.*)?|gitconfig|gitattributes)"
)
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
_RUN_CLOSED = ("env", "prompt", "hooks", "mcp")  # .orch/run/<one of these>-<run>: nothing of them is seen
_RUN_READ = (*_RUN_OWN, "locks")  # all of .orch/run a helper reads, with its run's own hooks- and mcp- file
# in a project's git folder; `modules` are the git folders of submodules: a helper changes a submodule's
# files, a person commits them there
_GIT_LATER = ("hooks", "config", "config.worktree", "commondir", "modules")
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


def _spelled(p: str) -> str:
    """An expression for this place and all below it, its last name in every spelling of the disk (which takes
    an accent as one letter or as two)."""
    top, name = os.path.split(p)
    out = []
    for c in unicodedata.normalize("NFC", name):
        forms = [unicodedata.normalize(f, x) for x in (c, c.lower(), c.upper()) for f in ("NFC", "NFD")]
        out.append(_any_case(c) if ord(c) < 128 else "(" + "|".join(dict.fromkeys(map(_rx, forms))) + ")")
    return f"^{_rx(top)}/{''.join(out)}(/|$)"


def _closed(
    tops: list[str], bases: list[str], home: str, also: list[str] = (), led: list[Path] | None = None
) -> list[str]:
    """Places in these project folders, by name, that stay closed besides the names _LATER: what git's
    settings name, and where a link leads that stands at a closed name. Each by its first folder below the
    folder a helper may write (`bases`): a deeper one could be given away with the folder above it. `led` is
    filled with the places links in the closed folders lead to."""
    from orch import sandbox_later

    out: list[str] = []
    for top in tops:
        dot, common = _git(top, home)
        if dot and os.path.islink(dot):
            raise OSError(
                f"No helper started: {dot} is a link, and the sandbox cannot keep a link closed. Put the "
                "real folder there, then start the ticket again."
            )
        git = sandbox_later.git_folders(Path(top)) if dot == os.path.join(top, ".git") else ()
        if git:
            common = common or str(git[0])  # a submodule, or a git folder with a name of its own
            out += [os.path.join(g, n) for g in git for n in _GIT_LATER]
        names = [os.path.join(top, n) for n in (*_LATER, *_agents("settings"), ".github", ".github/hooks")]
        led = [] if led is None else led
        for name in (*_LATER, *_agents("settings"), ".github"):
            for folder in (Path(top, name), Path(top, name, "hooks")):
                led += sandbox_later.led_to(folder, hooks=False)
        if common:
            place = Path(os.path.dirname(dot))
            for folder in sandbox_later.hook_folders(
                Path(common), place, Path(top), git[-1] if git else None
            ):
                led += sandbox_later.led_to(folder)
            out += [
                os.path.join(base, name)
                for base, name in sandbox_later.named_in_settings(
                    Path(common),
                    Path(os.path.dirname(dot)),
                    Path(top),
                    tuple(Path(p) for p in also),
                    tuple(Path(f(os.path.join(home, d))) for d in _COPIES for f in (str, _real)),
                    git[-1] if git else None,
                )
            ]
            names += [os.path.join(common, n) for n in _GIT_LATER]
        if not os.path.lexists(os.path.join(top, ".git")):
            out.append(os.path.join(top, "HEAD"))  # git takes such a folder for a project too
        for link in filter(os.path.islink, names):
            for p in (*_links(link), _real(link)):
                base = max((b for b in bases if _under(p, b) or _under(b, p)), key=len, default=None)
                if base is None:
                    continue  # out of the helper's reach
                if _under(base, p):
                    raise OSError(
                        f"No helper started: {link} is a link to {p}, a folder the helper must be able to "
                        "change. Put the real file or folder there, then start the ticket again."
                    )
                out.append(os.path.join(base, os.path.relpath(p, base).split("/")[0]))
    return list(dict.fromkeys(out))


def _closed_notes(common: str, dots: list[str]) -> tuple[list[str], list[str], list[str]]:
    """git's notes about the separate copies there are: (folders of other copies, the files of this helper's
    own copy that say where its project is, with the folders above them, which could be moved, and the folder
    of that note). All but the last stay closed for writing; a new copy can still be made beside them."""
    top = os.path.join(common, "worktrees")
    folders, files, own = [], [top], []
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(top)):
            d = os.path.join(top, name)
            if any(ord(c) < 32 for c in name):  # git makes no such name, and the profile cannot say it
                return [top], [], []
            back = _read(os.path.join(d, "gitdir"))
            if back and _real(back) in dots:
                own.append(d)
                files += [d, *(os.path.join(d, f) for f in ("commondir", "gitdir", "config.worktree"))]
            else:
                folders.append(d)
    return folders, files, own


def _only_mine(box, key: str) -> bool:
    """No other ticket has this key by now: two computers can give the same one, and orch then changes one."""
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


def _made_before(own: list[str], home: str, projects: list[str]) -> list[str]:
    """The ticket's copies of these projects a helper of an earlier turn made itself, as far as git's own note
    still proves them: closed like the ones orch made. One of a project elsewhere opens nothing of that."""
    gits = {c for p in projects if (c := _git(p, home)[1])}
    out = []
    with contextlib.suppress(OSError):
        for e in sorted(os.scandir(os.path.join(home, _COPIES[0])), key=lambda e: e.name):
            p = _real(e.path)
            plain = e.is_dir(follow_symlinks=False) and os.path.isfile(os.path.join(p, ".git"))
            if plain and any(re.match(x, p) for x in own) and _git(p, home)[1] in gits:
                out.append(p)
    return out


def _own_copies(box, home: str) -> list[str]:
    """Expressions for the ticket's own folders outside the workspace, whether they exist yet or not."""
    out = [f"^{_rx(_real(box.copies))}(/|$)"] if box.copies else []
    if box.key and _only_mine(box, box.key):
        for d in _COPIES:
            out.append(f"^{_rx(_real(os.path.join(home, d)))}/{_any_case(box.key)}([-.][^/]*)?(/|$)")
    return out


def _links(p: str) -> list[str]:
    """Every link on the way to p, folders included (uv links to its Python): macOS reads each."""
    # not abspath: that takes "link/.." away, and the link with it
    todo, at, out = [x for x in reversed(os.path.join(os.getcwd(), p).split("/")) if x], "/", []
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


def _orch_rules(root: str, run: str, tids: list[str], tops: list[str], others: list[str]) -> list[str]:
    """What of the workspace's .orch is open, the last word on it; `others`: those of workspaces further down
    in the folders `tops`, only to read."""
    from orch.history import OWN_LINES, SYNC_RUN, _enabled_paths
    from orch.sandboxrun import STORE_READ

    orch, own_lines = os.path.join(root, ".orch"), os.path.join(root, *OWN_LINES)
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
    kept = "|".join(_any_case(n) for n in _RUN_READ)
    names = "|".join(_rx(n) for n in STORE_READ)
    unnamed = [
        f'(require-all (regex #"^{_rx(d)}/.") (require-not (regex #"^{_rx(d)}/({which})(/|$)")))'
        for d, which in ((orch, f"{names}|run"), *((o, names) for o in others))
    ]
    return [
        f"(deny file-write* file-link (subpath {_q(orch)}))",
        "(allow file-write* file-link " + " ".join(f'(regex #"{m}")' for m in mine) + ")",
        *([f"(deny file-write* file-link {_sub(others)})"] if others else []),
        f"(deny file-read-data {' '.join(unnamed)})",
        # one that came while the helper works: its name stays, so the next rule goes on holding
        f"(deny file-write-unlink (require-all (require-any {_sub(tops)})"
        f' (regex #"{named[:-1]}(/{_any_case("run")})?$")))',
        f"(deny file-read* file-write* file-link (require-all (require-any {_sub(tops)}) (require-any "
        f'(regex #"{named}{_any_case("secrets")}(/|$)")'
        f' (regex #"{named}{_any_case("run")}/({"|".join(_any_case(n) for n in _RUN_CLOSED)})-"))))',
        # the rest of .orch/run: that a file is there may be seen, what it says not
        f'(deny file-read-data (require-all (regex #"^{base}/.")'
        f' (require-not (regex #"^{base}/({kept})(/|$)"))))',
        "(allow file-read* file-read-data "  # both: a rule about the one is stronger than one about the other
        + _lit(f"{orch}/run/{n}-{who}.json" for n in ("hooks", "mcp") for who in (run, *tids))
        # ORCH-6683: whose words its own ticket holds (history: checksums only), and the names in sync's
        # folder, which say whether sync was ever used. Closed, orch in here takes the person's answer for
        # a stranger's.
        + " "
        + _lit([os.path.join(root, *SYNC_RUN), own_lines, *(f"{own_lines}/{t}.json" for t in tids)])
        # and the record in the orch home that sync was used here: after a restore nothing else says so,
        # and a refused look reads as "never used"
        + " "
        + _lit(_real(p) for p in _enabled_paths(Path(root)))
        + ")",
    ]


# ------------------------------------------------------------------ the profile


def profile(
    box, *, private: str, tools: str, port: int, local_ports=(), program=(), tty: str | None = None,
    hold=lambda folder, inside: None,
) -> str:  # fmt: skip
    """`hold` is given a folder and the folders in it in which the name .github must be taken while the helper
    works."""
    home, root, work = _real(box.home), _real(box.root), _real(box.work)
    if _under(home, root) or _under(home, work):
        raise OSError(
            "orch cannot limit a helper in a workspace that is the whole home folder. Move the workspace "
            "into a folder of its own, or: orch config set sandbox.mode off"
        )
    from orch import runtoken, sandbox_later
    from orch.sandboxrun import git_places, plain_store, projects, stores

    plain_store(Path(root, ".orch"))
    shops = [_real(p) for p in projects(Path(root))]
    own = _own_copies(box, home)
    here = {k: [str(p) for p in v] for k, v in git_places(Path(work)).items()}
    deep, shut = (here["found"], here["shut"]) if work == root else ([], [])
    before = _made_before(own, home, [root, work, *shops, *deep])
    mine = list(dict.fromkeys([*_copies_there(box, shops, home), *before]))
    gits = [_git(p, home) for p in dict.fromkeys((root, work, *shops, *mine, *deep))]
    commons = list(dict.fromkeys(c for _, c in gits if c))
    dots = [dot for dot, _ in gits if dot]
    notes = [_closed_notes(c, dots) for c in commons]
    if work == root:
        write = [root, *commons]
    else:  # a copy: the workspace is only to look into, and of its git folder a commit writes this much
        used = {_git(p, home)[1] for p in (work, *mine)}
        write = [work, *(os.path.join(c, n) for c in commons if c in used for n in sandbox_later.GIT_OPEN)]
        write += [d for _, _, theirs in notes for d in theirs]
    write = list(dict.fromkeys([*write, private]))
    ours = list(dict.fromkeys([root, work, *commons]))
    # a helper could make .github with hooks in it, and macOS cannot tell that from an empty one
    tops = list(dict.fromkeys((root, work, *shops, *mine, *deep)))
    open_tops = list(dict.fromkeys((work, *mine)))
    there = [git_places(Path(t)) for t in mine if t != work]
    links = [*here["linked"], *(str(p) for x in there for p in x["linked"])]
    turned = [*here["turned"], *(str(p) for x in there for p in x["turned"])]
    tops = list(dict.fromkeys((*tops, *links)))
    # git folders with a name of their own, but for those handled above
    named = [str(g) for p in links for g in sandbox_later.git_folders(Path(p))]
    homes = [
        g for g in dict.fromkeys((*here["homes"], *named))
        if any(g != t and _under(g, t) and "/.orch/" not in g[len(t) :] + "/" for t in open_tops)
        and not any(_under(g, c) for c in commons)
    ]  # fmt: skip
    # where this helper may write, and the projects there
    also = [
        work,
        *([_real(box.copies)] if box.copies else []),
        *mine,
        *(shops if work == root else []),
        *deep,
        *links,
        *homes,
    ]
    led: list[Path] = []
    closed = _closed(tops, [*ours, *mine, *shops, *deep, *links], home, also, led)
    closed += [os.path.join(p, ".git") for p in links]
    closed += [os.path.join(g, n) for g in homes for n in (*_GIT_LATER, "worktrees", ".git")]
    closed += turned  # their .git is a link
    never = tuple(Path(f(os.path.join(home, d))) for d in _COPIES for f in (str, _real))
    for g in map(Path, homes):
        closed += [
            str(d / n) for d, n in sandbox_later.named_in_settings(g, g, g, tuple(map(Path, also)), never)
        ]
    for g in map(Path, homes):
        led += [p for d in sandbox_later.hook_folders(g, g, g) for p in sandbox_later.led_to(d)]
    # only the file itself, the rest of its folder is work
    scripts = [str(p) for p in dict.fromkeys(led) if any(_under(str(p), w) for w in write)]
    for p in scripts:
        sandbox_later.refuse_above(Path(p), also)
    closed += scripts
    fixed = [*ours, *shops, *mine, *(os.path.join(p, ".github") for p in tops)]
    for p in deep:  # nor a folder above one: its name could be given to another
        while p != root:
            fixed.append(p)
            p = os.path.dirname(p)
    for p in (*links, *homes, *named, *turned, *scripts):  # nor their git folders, and the folders above
        while any(p != t and _under(p, t) for t in (*open_tops, *write)):
            fixed.append(p)
            p = os.path.dirname(p)
    places = list(dict.fromkeys([root, work, *mine, *(_real(p) for p in box.looks)]))
    seen = [stores(Path(p)) for p in places]
    others = [str(p) for found, _ in seen for p in found if str(p) != os.path.join(root, ".orch")]
    dark = list(dict.fromkeys(str(p) for _, hidden in seen for p in hidden))
    for p in (*others, *dark):  # nor a folder above: moved away, the closed places in it have other names
        while p not in places and (p := os.path.dirname(p)) not in places:
            fixed.append(p)
    for p in tops:
        if p not in links and any(_under(p, w) for w in write):
            hold(p, [x for x in links if _under(x, p)] if p in open_tops else [])
    copies = " ".join(f'(regex #"{r}")' for r in own)
    reads = [
        *program,
        *_links(sys.executable),
        *([] if work == root else [root, *commons]),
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
    agent_later = (*_LATER, *_agents("settings"))
    later = f"/({_any_case('modules')}/.*/)?(" + "|".join(_any_case(n) for n in _GIT_LATER) + ")(/|$)"
    git_later = f'(regex #"/{_any_case(".git")}{later}")'
    in_notes = f"/worktrees/[^/]+/{_any_case('modules')}(/|$)"
    by_path = " ".join(f'(regex #"^{_rx(c)}{x}")' for c in commons for x in (later, in_notes))
    by_path += "".join(f' (regex #"{_spelled(p)}")' for p in (*closed, *(f"{p}/.github/hooks" for p in tops)))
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
        f'(deny file-read-data (regex #"{_BREW_ETC}/."))',
        f'(allow file-read* file-read-data (regex #"{_BREW_ETC}/{_BREW_OPEN}$"))',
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
        f"(deny file-write* file-link {_lit(dict.fromkeys(fixed))} {_sub(shut)} {by_path})",
        # the folder of the copies itself stays: a link there would open where it leads at the next start
        *([f"(deny file-write* file-link (literal {_q(_real(box.copies))}))"] if box.copies else []),
        *_orch_rules(
            root, box.run, runtoken.own_tickets(box.root, {**box.record, "ticket": box.tid}), places, others
        ),
        # the network: the proxy, and servers of the helper's own
        f"(allow network-outbound {net})",
        '(allow network-bind network-inbound (local ip "localhost:*"))',
        f"(allow network-bind network-inbound network-outbound (subpath {_q(private)}))",
    ]
    if tty:
        out.append(f"(allow file-read* file-write* file-ioctl (literal {_q(tty)}))")
    for folders, files, _ in notes:  # after everything that opens
        if folders or files:
            out.append(f"(deny file-write* file-link {_sub(folders)} {_lit(files)})")
    if dots:
        out.append(f"(deny file-write* file-link {_lit(dots)})")
    if dark:  # orch could not look into these, so nobody inside does
        out.append(f"(deny file-read* file-read-data file-write* file-link {_sub(dark)})")
    out.append("(deny file-clone (vnode-type DIRECTORY))")  # the last word: whatever it holds came along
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
    from orch import sandbox_linux, sandbox_proxy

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
    held = mine["held"] = []

    def hold(top: str, inside: list[str]) -> None:
        # until the last helper there ends
        held.append(names := sandbox_linux._Held(sandbox_linux._base(), Path(top)))
        for d in (top, *inside):
            if not os.path.lexists(os.path.join(d, ".github")):
                names.take(os.path.relpath(os.path.join(d, ".github"), top))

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
        from orch import sandbox_procs

        mine["mark"] = sandbox_procs.mark(Path(box.root), box.tid, box.run)
        text = profile(
            box, private=private, tools=str(tools), port=door.port, local_ports=rules.local_ports(),
            program=program, tty=_tty(), hold=hold,
        )  # fmt: skip
        file = folder / "profile.sb"
        file.write_text(text + sandbox_procs.rules(mine["mark"]), encoding="utf-8")
    except BaseException:
        end(box)
        raise
    return [SANDBOX_EXEC, "-f", str(file), "--", *argv], env


def end(box) -> None:
    mine = box.state.pop(NAME, None)
    if not mine:
        return
    if mine.get("mark") is not None:  # first: what the helper left behind, also in a session of its own
        from orch import sandbox_procs

        with contextlib.suppress(OSError):
            sandbox_procs.end(mine["mark"])
    if mine.get("door") is not None:
        with contextlib.suppress(Exception):
            mine["door"].close()
    for names in mine.get("held", ()):
        with contextlib.suppress(OSError, ValueError):
            names.end()
    if mine.get("folder"):
        shutil.rmtree(mine["folder"], ignore_errors=True)
