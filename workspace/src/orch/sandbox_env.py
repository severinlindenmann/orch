"""Clean start of a helper in the sandbox (ORCH-4380, step 3 of plan ORCH-4110). Loaded only while the sandbox
is not off (sandboxrun).

`clean` gives one helper process a private folder of its own (HOME, the agent tool's settings folder and the
temporary folder all lie in it) and an environment built from an allow list (agents/clean_start.json); `end`
removes the folder. What goes in:

- the person's own instructions, skills and plain settings of the tool, copied; nothing is ever copied back;
- the sign-in of the subscription WITHOUT the part that renews it. The helper can work with it until it ends,
  not renew it, so several helpers never use up each other's sign-in or the person's. While the helper works a
  thread of the wrapper hands on a renewed one, and when nobody renewed it in time has the tool itself do it,
  outside, with a fixed question (`_renew`);
- the conversation it goes on with. New lines of its own conversations are carried to the person's settings
  folder while it works (`_Mirror`), where every reader of orch finds them. Only those files go out;
- git and gh signed in with the key GITHUB_KEY of the workspace's key store, a token a person made for this
  workspace's repositories only. Never the person's own GitHub sign-in: without that key there is none.

The helper owns the folder while it runs, so nothing here follows a link in it: the wrapper keeps the folder
it made open and works from there."""

from __future__ import annotations

import contextlib
import copy
import functools
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from orch import launchenv
from orch.errors import Refused

NAME = "env"  # box.state["env"]: {"folder", "reads", ...}
PREFIX = "orch-box-"
GITHUB_KEY = "github-sandbox"
NARROW = ("github_pat_", "ghs_")  # the kinds GitHub can hold to chosen repositories
GITHUB_API = "https://api.github.com"
SEED_MAX = 50 * 1024 * 1024  # of a person's instructions and skills, per start
OUT_MAX = 512 * 1024 * 1024  # of conversation one helper process may add to the person's folder
OUT_FILES = 5000
LOOK_MAX = 16 * 1024 * 1024  # carried over in one look, so `end` never waits long for one
LOOK = 2.0  # seconds between two looks at the conversation
SIGNIN_LOOK = 20.0
RENEW_BEFORE = 240  # seconds before its end the sign-in is renewed (the tool renews in its last 5 minutes)
RENEW_PAUSE = 300  # at most one try in this time, for all helpers together
RENEW_TIMEOUT = 90
_SECRET_FILE = re.compile(
    r"^(\.env.*|.*\.(pem|key|p8|p12|pfx)|id_(rsa|dsa|ecdsa|ed25519).*|\.netrc|\.git)$", re.I
)
_SESSION = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")
_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}\Z")
_REPO = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\Z")
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)


@functools.cache
def _data() -> dict:
    from orch import agentsdata

    return json.loads((agentsdata.agents_dir() / "clean_start.json").read_bytes())


# ------------------------------------------------------------------ the environment


def allowed(env: dict, tool: dict) -> dict:
    """`env` cut down to the allow list, and what orch handed to this one helper (launchenv.HANDED: the key it
    was started on)."""
    d = _data()
    names = {*d["env"], *tool.get("env", ()), *(n for n in env.get(launchenv.HANDED, "").split(",") if n)}
    fold = str.upper if os.name == "nt" else str  # Windows: names ignore case, os.environ gives capitals
    names, prefixes = {fold(n) for n in names}, tuple(fold(p) for p in d["env_prefix"])
    out = {k: v for k, v in env.items() if fold(k) in names or fold(k).startswith(prefixes)}
    for k in d["proxy_env"]:  # a proxy with a password in its address is a sign-in
        if k in env and "@" not in env[k]:
            out[k] = env[k]
    return out


# ------------------------------------------------------------------ files in the private folder


def _put(folder: int | Path, name: str, data: bytes, mode: int = 0o600) -> None:
    """Write a file whole, never through a link: `folder` is the open folder (Windows: its path)."""
    tmp = f".{name}.{os.getpid()}.new"
    at = {} if isinstance(folder, Path) else {"dir_fd": folder}
    base = folder if isinstance(folder, Path) else Path()
    with contextlib.suppress(OSError):
        os.unlink(base / tmp, **at)
    fd = os.open(base / tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, mode, **at)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    if at:
        os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
    else:
        os.replace(base / tmp, base / name)


def _open_dir(path: Path | str, at: int | None = None) -> int:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | _NOFOLLOW
    return os.open(path, flags, **({} if at is None else {"dir_fd": at}))


def _json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _seed(src: Path, dest: Path, names: list[str]) -> list[str]:
    """Copy the person's instructions and skills, without files that hold keys; what did not fit is named."""
    room, left_out = SEED_MAX, []

    def one(a: str, b: str) -> str:
        nonlocal room
        size = os.stat(a).st_size
        if size > room:
            left_out.append(a)
            return b
        room -= size
        return shutil.copy2(a, b)

    def fits(top: Path, p: Path) -> bool:
        """Not a file that holds keys, and a link only inside its own skill. A whole skill may be
        a link to where the person keeps it: a folder with a SKILL.md, or a text file."""
        if _SECRET_FILE.match(p.name) or p.name in ("node_modules", ".trash"):
            return False
        if not p.is_symlink():
            return True
        real, part = p.resolve(), top / p.relative_to(top).parts[0]
        if _SECRET_FILE.match(real.name):
            return False
        if p == part:
            return real.suffix == ".md" if real.is_file() else (real / "SKILL.md").is_file()
        return real.is_relative_to(part.resolve())

    def skip(top: Path, folder: str, found: list[str]) -> list[str]:
        out = [n for n in found if not fits(top, Path(folder, n))]
        left_out.extend(os.path.join(folder, n) for n in out)
        return out

    for n in names:
        a = src / n
        try:
            if a.is_dir():
                shutil.copytree(
                    a, dest / n, ignore=functools.partial(skip, a), copy_function=one, dirs_exist_ok=True
                )
            elif a.is_file():
                one(str(a), str(dest / n))
        except (OSError, shutil.Error):  # a dead link, a file the person cannot read: the rest is there
            left_out.append(str(a))
    return left_out


def _settings(tool: dict, src: Path, dest: Path) -> None:
    s = tool.get("settings")
    have = _json(src / s["file"]) if s else {}
    out = {k: copy.deepcopy(have[k]) for k in s["keys"] if k in have} if s else {}
    if "env" in out:
        values = out["env"] if isinstance(out["env"], dict) else {}
        out["env"] = {k: v for k, v in values.items() if k in tool.get("env", ())}
    if out:  # a hook that names the settings folder finds its copy
        text = json.dumps(out).replace(json.dumps(str(src) + "/")[1:-1], json.dumps(str(dest) + "/")[1:-1])
        _put(dest, s["file"], text.encode())


def _state(tool: dict, src: Path, dest: Path, folders: list[Path]) -> None:
    s = tool.get("state")
    if not s:
        return
    have = _json(src / s["file"])
    out: dict = {k: have[k] for k in s["keys"] if k in have}
    known = have.get("projects") if isinstance(have.get("projects"), dict) else {}
    for f in folders:
        row = known.get(str(f))
        if isinstance(row, dict):
            out.setdefault("projects", {})[str(f)] = {k: row[k] for k in s["folder_keys"] if k in row}
    _put(dest, s["file"], json.dumps(out).encode())


# ------------------------------------------------------------------ the sign-in


def _keychain(service: str, home: Path) -> dict:
    """The tool's own entry in the person's keychain on a Mac, read here, outside the sandbox."""
    if sys.platform != "darwin":
        return {}
    try:
        r = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", service, "-w"],
            capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL,
            env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        )  # fmt: skip
        d = json.loads(r.stdout) if r.returncode == 0 else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return d if isinstance(d, dict) else {}


class _Signin:
    """The person's sign-in of one tool: where it lies, and what of it a helper gets."""

    def __init__(self, spec: dict, src: Path, usual: bool, home: Path, renew: list[str] | None, env: dict):
        self.spec, self.src, self.usual, self.home = spec, src, usual, home
        self.renew_argv = renew
        self.renew_env = {k: v for k, v in env.items() if not k.startswith("ORCH_")}

    def _parts(self) -> list[dict]:
        """Every copy the tool keeps (a file; on a Mac the keychain, under a name of its own for a settings
        folder that is not the usual one)."""
        service = self.spec.get("keychain")
        found = [_json(self.src / self.spec["file"])]
        if service:
            tail = "" if self.usual else "-" + hashlib.sha256(str(self.src).encode()).hexdigest()[:8]
            found.append(_keychain(service + tail, self.home))
        parts = [d.get(self.spec["at"]) for d in found]
        return [p for p in parts if isinstance(p, dict) and p.get(self.spec["keep"][0])]

    def left(self, part: dict) -> float:
        """Seconds until it ends; one without an end lasts."""
        ends = part.get(self.spec["ends_ms"])
        return ends / 1000 - time.time() if isinstance(ends, (int, float)) and ends else float("inf")

    def read(self) -> dict | None:
        """The one that lasts longest, without the part that renews it."""
        best = max(self._parts(), key=self.left, default=None)
        return None if best is None else {k: best[k] for k in self.spec["keep"] if k in best}

    def fresh(self) -> dict | None:
        """read(), renewed first when it is about to end; None when there is none that works."""
        now = self.read()
        if now is not None and self.left(now) < RENEW_BEFORE:
            self._renew()
            now = self.read()
        return now if now is not None and self.left(now) > 0 else None

    def _renew(self) -> None:
        """The tool renews its own sign-in when it is used: one fixed question without tools, outside the
        sandbox, never with anything from a helper. One at a time on this computer, with a pause between."""
        from orch import addons, procs

        if not self.renew_argv:
            return
        mark = addons.home() / f"sandbox-signin-{hashlib.sha256(str(self.src).encode()).hexdigest()[:12]}"
        with procs.file_lock(mark, wait=RENEW_TIMEOUT) as alone:
            now = self.read()
            if not alone or now is None or self.left(now) >= RENEW_BEFORE:
                return  # another helper's wrapper did it meanwhile
            last = mark.with_name(mark.name + ".tried")
            with contextlib.suppress(OSError):
                if time.time() - last.stat().st_mtime < RENEW_PAUSE:
                    return
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                last.touch()
                subprocess.run(
                    self.renew_argv, env=self.renew_env, cwd=self.home, timeout=RENEW_TIMEOUT,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )  # fmt: skip


# ------------------------------------------------------------------ the conversation


class _Mirror:
    """New lines of the helper's own conversations, from its folder to the person's. Only for the folders it
    works in, only files named by a conversation's id; an existing conversation it did not start with is
    never touched."""

    def __init__(self, cfg: int | Path, src: Path, sub: str, folders: list[str], suffix: str):
        self.cfg, self.src, self.sub, self.folders, self.suffix = cfg, src, sub, folders, suffix
        self.done: dict[tuple[str, ...], tuple[int, int]] = {}  # file: (its number, how much is out)
        self.mine: set[tuple[str, str]] = set()  # (folder, id): conversations this helper may write
        self.room, self.now = OUT_MAX, 0  # bytes still allowed: in all, in this look

    def bring(self, dest: Path, argv: list[str]) -> None:
        """The conversation this start goes on with (its id stands in the command)."""
        for folder in self.folders:
            for sid in {a for a in argv if _SESSION.match(a)}:
                a, b = self.src / self.sub / folder, dest / self.sub / folder
                if not (a / (sid + self.suffix)).is_file():
                    continue
                b.mkdir(parents=True, exist_ok=True, mode=0o700)
                shutil.copy2(a / (sid + self.suffix), b / (sid + self.suffix))
                if (a / sid).is_dir():
                    shutil.copytree(a / sid, b / sid, dirs_exist_ok=True)
                self.mine.add((folder, sid))
                for f in [b / (sid + self.suffix), *(b / sid).rglob("*")]:
                    if f.is_file():
                        s = f.stat()
                        self.done[(folder, *f.relative_to(b).parts)] = (s.st_ino, s.st_size)

    def look(self, limit: int = LOOK_MAX) -> None:
        self.now = limit
        if isinstance(self.cfg, Path):  # Windows: no way to open a folder without following a link in it
            return
        for folder in self.folders:
            with contextlib.suppress(OSError):
                top = _open_dir(self.sub, self.cfg)
                try:
                    d = _open_dir(folder, top)
                finally:
                    os.close(top)
                try:
                    self._folder(d, folder)
                finally:
                    os.close(d)

    def _folder(self, d: int, folder: str) -> None:
        for n in os.listdir(d):
            sid = n.removesuffix(self.suffix)
            if not _SESSION.match(sid):
                continue
            if (folder, sid) not in self.mine:
                there = self.src / self.sub / folder / sid
                if os.path.lexists(there) or os.path.lexists(str(there) + self.suffix):
                    continue
                self.mine.add((folder, sid))
            if n == sid:
                with contextlib.suppress(OSError):
                    self._tree(d, n, (folder,), 0)
            else:
                self._file(d, n, (folder, n))

    def _tree(self, at: int, name: str, parts: tuple[str, ...], depth: int) -> None:
        d = _open_dir(name, at)
        try:
            for n in os.listdir(d):
                if not _PART.match(n):
                    continue
                if stat.S_ISDIR(os.stat(n, dir_fd=d, follow_symlinks=False).st_mode):
                    if depth < 3:
                        self._tree(d, n, (*parts, name), depth + 1)
                else:
                    self._file(d, n, (*parts, name, n))
        finally:
            os.close(d)

    def _file(self, d: int, name: str, key: tuple[str, ...]) -> None:
        with contextlib.suppress(OSError):
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | _NOFOLLOW, dir_fd=d)
            with os.fdopen(fd, "rb") as f:
                s = os.fstat(fd)
                if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:  # not a file of this folder alone
                    return
                ino, out = self.done.get(key, (s.st_ino, 0))
                if s.st_ino != ino or s.st_size < out:
                    out = 0  # written anew: carried over whole
                elif s.st_size == out and key in self.done:
                    return
                if key not in self.done and len(self.done) >= OUT_FILES:
                    return
                dest = self.src.joinpath(self.sub, *key)
                dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                # the first time it must be a new file, so nothing that is there is ever cut short
                how = os.O_APPEND if out else os.O_TRUNC if key in self.done else os.O_EXCL
                with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | _NOFOLLOW | how, 0o600), "wb") as g:
                    f.seek(out)
                    self.done[key] = (s.st_ino, out)
                    while out < s.st_size and (n := min(1 << 20, s.st_size - out, self.room, self.now)) > 0:
                        data = f.read(n)
                        if not data:
                            break
                        g.write(data)
                        g.flush()
                        out += len(data)
                        self.room -= len(data)
                        self.now -= len(data)
                        self.done[key] = (s.st_ino, out)


# ------------------------------------------------------------------ GitHub


def repositories(root: Path) -> list[str]:
    """owner/name of every GitHub repository this workspace works in: its projects' own remotes. Never
    asked of the ticket's copy, which the helper may write."""
    from orch import safegit

    tops = [d for d in (root, *_children(root)) if (d / ".git").exists()]
    out = []
    for d in tops:
        with contextlib.suppress(Exception):
            _, text = safegit.run(["config", "--get-regexp", r"^remote\..*\.url$"], d)[:2]
            for line in text.splitlines():
                m = re.search(r"github\.com[:/]+(?:22/)?([^/\s]+/[^/\s]+?)(?:\.git)?/?\s*$", line)
                if m and _REPO.match(m[1]):
                    out.append(m[1])
    return sorted(set(out))


def _children(d: Path) -> list[Path]:
    with contextlib.suppress(OSError):
        return [p for p in sorted(d.iterdir()) if p.is_dir() and not p.name.startswith(".")][:100]
    return []


def _reach(token: str) -> set[str] | None:
    """The repositories GitHub says the token opens: of an app's token all, of a person's the private ones (of
    the public ones GitHub does not say which it may write). None: GitHub did not answer."""
    import urllib.error
    import urllib.request

    app = token.startswith("ghs_")
    path = "/installation/repositories?" if app else "/user/repos?visibility=private&"
    out: set[str] = set()
    for page in range(1, 11):
        ask = urllib.request.Request(f"{GITHUB_API}{path}per_page=100&page={page}")
        ask.add_unredirected_header("Authorization", f"Bearer {token}")
        ask.add_header("Accept", "application/vnd.github+json")
        try:
            with urllib.request.urlopen(ask, timeout=10) as r:
                d = json.loads(r.read(16 * 1024 * 1024))
            rows = d["repositories"] if app else d
            out |= {str(x["full_name"]).lower() for x in rows}
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if len(rows) < 100:
            break
    return out


_checked: dict[str, set[str]] = {}  # a token's hash: its reach, asked once per wrapper


def _github_token(root: Path) -> tuple[str | None, list[str]]:
    """(the narrowed token a person stored for this workspace, the repositories it is for). One that opens
    repositories of other work is refused: the start says so. (None, []): there is none, or GitHub could not
    be asked what it opens."""
    from orch import keystore

    try:
        # a key of this workspace only, which a person stored here; never one that came over the relay
        rows = [k for k in keystore.list_keys(root) if k["name"] == GITHUB_KEY]
        rows = [k for k in rows if k.get("state") == "active" and k.get("source") == "workspace"]
        if not rows:
            return None, []
        value = keystore.get_value(root, GITHUB_KEY)
    except Refused:  # keys that cannot be read here: no sign-in, the helper is told when it asks for one
        return None, []
    value = value.strip() if isinstance(value, str) else ""
    narrow = "Make a fine-grained token on GitHub for this workspace's repositories only and store it as"
    if not value.startswith(NARROW) or not re.fullmatch(r"[A-Za-z0-9_.-]{20,1000}", value):
        raise OSError(f"The key {GITHUB_KEY} is not a fine-grained GitHub token. {narrow} {GITHUB_KEY}.")
    mark = hashlib.sha256(value.encode()).hexdigest()
    reach = _checked.get(mark)
    if reach is None:
        reach = _reach(value)
        if reach is None:
            return None, []
        _checked[mark] = reach
    repos = _pinned(root, f"{mark} {rows[0].get('added_at')}")
    if more := sorted(reach - set(repos)):
        raise OSError(
            f"The GitHub token {GITHUB_KEY} also opens {more[0]}, which this workspace does not work in. "
            f"{narrow} {GITHUB_KEY}."
        )
    return value, repos


def _pinned(root: Path, key: str) -> list[str]:
    """The workspace's repositories as they were at the first start on this key, kept in the orch home: a
    helper may add a project or a remote to the workspace, never a repository to its sign-in. Storing the key
    again, which only a person does, takes the list anew."""
    from orch import addons, config

    p = addons.home() / "sandbox-github.json"
    with config._writing(p.with_name(".sandbox-github.lock"), p):
        try:
            doc = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            mine = doc.get(config._perm_key(root), {"key": None})
            ok = mine["key"] is None or all(isinstance(x, str) for x in mine["repos"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            ok = False
        if not ok:  # never read as a first start, which would take the list anew
            raise OSError(f"{p} cannot be read. Delete it, then store the key {GITHUB_KEY} again.")
        if mine["key"] != key:
            mine = {"key": key, "repos": [x.lower() for x in repositories(root)]}
            config._write_private(p, {**doc, config._perm_key(root): mine})
        return mine["repos"]


NO_GITHUB = (
    "No GitHub sign-in in this sandbox for that address. A person can add one: a fine-grained token for this "
    f"workspace's repositories, stored with: orch secret add {GITHUB_KEY} --type token. "
    "If it is there: store it again after a new project came in, or try later when GitHub cannot be reached."
)

_HELPER = """#!/bin/sh
# git asks here for a sign-in: only for the repositories of this workspace
[ "$1" = get ] || exit 0
protocol= host= path=
while IFS='=' read -r k v && [ -n "$k" ]; do
  case "$k" in protocol) protocol=$v ;; host) host=$v ;; path) path=$v ;; esac
done
path=${path%/}; path=${path%.git/info/lfs}; path=${path%.git}
path=$(printf %s "$path" | tr "[:upper:]" "[:lower:]")
if [ "$protocol" = https ] && [ "$host" = github.com ] && [ -s "$(dirname "$0")/token" ]; then
  while read -r repo; do
    if [ "$repo" = "$path" ]; then
      echo "username=x-access-token"
      echo "password=$(cat "$(dirname "$0")/token")"
      exit 0
    fi
  done < "$(dirname "$0")/repositories"
fi
echo "NOTE" >&2
echo "quit=true"
"""


def _github(box, folder: Path, env: dict) -> None:
    """git and gh of the helper: its own settings (the person's name and address, nothing else), a sign-in
    that knows this workspace's repositories only, and never a question on the terminal."""
    from orch import safegit

    token, repos = _github_token(box.root)
    d = folder / "github"
    d.mkdir(mode=0o700)
    _put(d, "repositories", "".join(f"{r}\n" for r in repos).encode())
    _put(d, "signin", _HELPER.replace("NOTE", NO_GITHUB).encode(), 0o700)
    if token:
        _put(d, "token", token.encode())
        gh = folder / ".config" / "gh"
        gh.mkdir(parents=True, mode=0o700)
        user = "x-access-token"
        _put(gh, "config.yml", b'version: "1"\ngit_protocol: https\nprompt: disabled\n')
        hosts = "github.com:\n    git_protocol: https\n    users:\n"
        hosts += f"        {user}:\n            oauth_token: {token}\n"
        _put(gh, "hosts.yml", (hosts + f"    oauth_token: {token}\n    user: {user}\n").encode())
    env["GH_CONFIG_DIR"] = str(folder / ".config" / "gh")
    lines = []
    for key in ("user.name", "user.email"):
        with contextlib.suppress(Exception):
            # as the person's own git answers in this folder, so a commit carries the usual name
            rc, out = safegit.run(["config", "--get", key], box.root)[:2]
            if rc == 0 and out.strip():
                lines.append((key, out.strip()))
    text = "".join(f"[user]\n\t{k.split('.')[1]} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in lines)
    _put(folder, ".gitconfig", (text + "[init]\n\tdefaultBranch = main\n").encode())
    env["GIT_CONFIG_GLOBAL"] = str(folder / ".gitconfig")
    env["GIT_TERMINAL_PROMPT"] = "0"
    # said in the environment, so it wins over the system's and the project's own settings
    said = [
        ("credential.helper", ""),
        ("credential.helper", f'!sh "{(d / "signin").as_posix()}"'),
        ("credential.useHttpPath", "true"),
        ("url.https://github.com/.insteadOf", "git@github.com:"),
        ("url.https://github.com/.insteadOf", "ssh://git@github.com/"),
    ]
    env["GIT_CONFIG_COUNT"] = str(len(said))
    for i, (k, v) in enumerate(said):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = k, v


# ------------------------------------------------------------------ clean and end


def _tool(box) -> tuple[dict, dict]:
    """(the loaded adapter, its part of clean_start.json)."""
    from orch import adapters

    try:
        a = adapters.load(box.agent, box.root)
    except Refused as e:
        raise OSError(str(e)) from None
    return a, _data()["adapters"].get(a["adapter"], {})


def _account(a: dict, argv: list[str]) -> tuple[list[str], str | None]:
    """A start on a stored subscription (acctrun): the tool's own command without the account switcher, which
    would bring its own settings folder, and the account's number."""
    from orch import adapters

    r = a.get("account_runner") or {}
    n = len(r.get("run") or ())
    if not r or Path(argv[0]).stem != r.get("binary") or len(argv) <= n:
        return argv, None
    slot = argv[1 + r["run"].index("{slot}")]
    if argv[1 : 1 + n] != [x.replace("{slot}", slot) for x in r["run"]]:
        return argv, None
    binary = a["detect"]["binary"]
    return [adapters.find_binary(binary) or binary, *argv[1 + n :]], slot


def _source(a: dict, tool: dict, box, env: dict, slot: str | None) -> tuple[Path, bool]:
    """(the person's settings folder of the tool for this start, is it the usual one)."""
    if slot is not None:
        from orch import acctrun

        own = acctrun._profile_folders(a["account_runner"], slot)
        if not own:
            raise OSError(
                f"orch found no sign-in for the chosen {a['label']} account. Start one helper on it with the "
                "sandbox off once, or sign in to it again."
            )
        return max(own, key=lambda d: d.stat().st_mtime), False
    named = env.get(tool["home_env"])
    return (Path(named), False) if named else (box.home / tool["home"], True)


def _sweep() -> None:
    """Folders a killed wrapper left behind (each names its wrapper)."""
    from orch import services

    for d in Path(tempfile.gettempdir()).glob(PREFIX + "*"):
        with contextlib.suppress(OSError, ValueError):
            pid = int(d.name[len(PREFIX) :].split("-")[0])
            s = d.lstat()
            if stat.S_ISDIR(s.st_mode) and not services.pid_alive(pid):
                if not hasattr(os, "getuid") or s.st_uid == os.getuid():
                    shutil.rmtree(d, ignore_errors=True)


def clean(box, argv: list[str], env: dict) -> tuple[list[str], dict]:
    end(box)  # a box is wrapped once; never two folders for one
    a, tool = _tool(box)
    on_key = any(n for n in env.get(launchenv.HANDED, "").split(",") if n)
    if not tool and a["adapter"] != "generic" and not on_key:
        raise OSError(
            f"orch cannot pass the sign-in of {a['label']} into the sandbox yet. Start the ticket with "
            "another helper or on an API key, or ask a person to switch the sandbox off."
        )
    _sweep()
    folder = Path(tempfile.mkdtemp(prefix=f"{PREFIX}{os.getpid()}-")).resolve()
    st = box.state[NAME] = {
        "folder": str(folder),
        "reads": [],
        "stop": threading.Event(),
        "lock": threading.Lock(),
    }
    try:
        return _fill(box, st, folder, a, tool, argv, env, on_key)
    except BaseException as e:
        end(box)
        if isinstance(e, Refused):
            raise OSError(str(e)) from None
        raise


def _fill(box, st: dict, folder: Path, a: dict, tool: dict, argv, env: dict, on_key: bool):
    from orch import addons

    out = allowed(env, tool)
    (folder / "tmp").mkdir(mode=0o700)
    out.update({k: str(folder / "tmp") for k in ("TMPDIR", "TMP", "TEMP")})
    out["HOME"] = str(folder)
    if os.name == "nt":
        out.update(
            USERPROFILE=str(folder), APPDATA=str(folder / "AppData"), LOCALAPPDATA=str(folder / "AppData")
        )
    out["ORCH_HOME"] = str(addons.home())  # HOME is another one now, orch's own folder is not
    for name, place in (("UV_PYTHON_INSTALL_DIR", ".local/share/uv/python"), ("RUSTUP_HOME", ".rustup")):
        if (box.home / place).is_dir():  # programs, not settings: read where they are
            out[name] = str(box.home / place)
            st["reads"].append(out[name])
    _github(box, folder, out)
    if tool:
        argv, slot = _account(a, argv)
        src, usual = _source(a, tool, box, env, slot)
        cfg = folder / tool["home"]
        cfg.mkdir(mode=0o700)
        out[tool["home_env"]] = str(cfg)
        out.update(tool.get("set") or {})
        st["left_out"] = _seed(src, cfg, tool.get("seed") or [])
        _settings(tool, src, cfg)
        folders = list(dict.fromkeys(p.resolve() for p in (box.work, box.root)))
        # the usual folder keeps this file beside it, any other one inside
        _state(tool, box.home if usual else src, cfg, folders)
        st["cfg"] = cfg if os.name == "nt" else _open_dir(cfg)
        t = (a.get("session") or {}).get("transcript") or {}
        if len(t.get("path") or ()) == 3:
            names = [re.sub(r"[^A-Za-z0-9]", "-", str(f)) for f in folders]
            mirror = _Mirror(st["cfg"], src, t["path"][0], names, t["path"][2].replace("{session}", ""))
            mirror.bring(cfg, argv)
            st["mirror"] = mirror
        if not on_key:
            _sign_in(box, st, a, tool, src, usual, env, out, slot)
        t = threading.Thread(target=_keep, args=(st,), daemon=True, name="orch-sandbox-env")
        t.start()
    return argv, out


def _sign_in(box, st: dict, a: dict, tool: dict, src: Path, usual: bool, env: dict, out: dict, slot) -> None:
    from orch import acctrun, adapters

    spec = tool["signin"]
    given = {k: env[k] for k in spec["env"] if env.get(k)} if slot is None else {}
    if given:  # a server's own long-lived sign-in: it cannot be renewed, only used
        out.update(given)
        return
    renew = adapters.answer_argv(box.agent, "Answer with OK.", box.root)
    argv = renew[0] if renew else None
    if argv and slot is not None:
        r = acctrun.runner(box.agent, box.root)
        argv = [r["program"], *acctrun._fill(r["run"], int(slot)), *argv[1:]] if r else None
    signin = _Signin(spec, src, usual, box.home, argv, env)
    part = signin.fresh()
    keys = {k: env[k] for k in spec["key_env"] if env.get(k)}
    if part is None and slot is None and keys:  # no subscription: the tool works on the person's own key
        out.update(keys)
        return
    if part is None:
        raise OSError(f"{a['label']} is not signed in on this computer, or its sign-in ran out. "
                      "Sign in to it again, then start the ticket again.")  # fmt: skip
    _put(st["cfg"], spec["file"], json.dumps({spec["at"]: part}).encode())
    st["signin"], st["part"] = signin, part


def _keep(st: dict) -> None:
    """While the helper works: its conversation out, a renewed sign-in in. Ends with `end` or the wrapper."""
    due = time.monotonic() + SIGNIN_LOOK
    while not st["stop"].wait(LOOK):
        with contextlib.suppress(Exception), st["lock"]:
            if st.get("mirror") and not st["stop"].is_set():
                st["mirror"].look()
        if st.get("signin") and time.monotonic() >= due:
            with contextlib.suppress(Exception):
                pass_on(st)
            due = time.monotonic() + SIGNIN_LOOK


def pass_on(st: dict) -> None:
    signin = st["signin"]
    part = signin.fresh()
    with st["lock"]:  # after `end` the folder is gone and its handle closed
        if part is not None and part != st["part"] and not st["stop"].is_set():
            _put(st["cfg"], signin.spec["file"], json.dumps({signin.spec["at"]: part}).encode())
            st["part"] = part


def end(box) -> None:
    st = box.state.pop(NAME, None)
    if st is None:
        return
    with st["lock"]:  # a renewal under way goes on without it and writes nothing more
        st["stop"].set()
        with contextlib.suppress(Exception):
            if st.get("mirror"):
                st["mirror"].look(OUT_MAX)  # the last lines
        if isinstance(st.get("cfg"), int):
            with contextlib.suppress(OSError):
                os.close(st["cfg"])
    shutil.rmtree(st["folder"], ignore_errors=True)
