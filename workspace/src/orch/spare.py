"""One whole helper session on a spare computer, its commits back here (ORCH-5363; owner decision ORCH-4747).

A helper session fills this computer's memory. A spare computer (a Linux or macOS machine the person reaches
with `ssh <name>` and no password prompt) can take it: the files of the last commit go there, the helper's
command runs there, and what it commits comes back as commits in this folder. Push, pull request and the
ticket stay here: a spare computer needs no orch, no GitHub login and no ticket store.

    python -m orch.spare add <name> <ssh host> [--sessions N]    a spare computer (N at once, default 2)
    python -m orch.spare remove <name>
    python -m orch.spare list                                    each computer: room now, or why not
    python -m orch.spare run [--name <job>] [--env VAR]... -- <command...>   < prompt

The limits, checked by a program before anything is sent (no AI call):
- here: nothing uncommitted in this folder (the session starts from the last commit); at least HOME_MIN_MEM_GB
  of memory free here (each session keeps two small programs running here); no usage-limit stop noted for
  the workspace's usual account (orch.limitstop);
- there: fewer live sessions than the computer's own number (counted on the spare computer itself, under one
  lock there, so two starts at the same moment, also from two workspaces, never share the last place); load
  per core at most LOAD_PER_CORE; at least MIN_DISK_GB of disk and MIN_MEM_GB of memory free. The computer
  with the most room takes it. None with room: refused, with each computer's reason; nothing runs here
  instead.

What travels: the tracked files (never `.orch/`, never git history), the prompt on the session's input and the
values of the variables named with `--env` (a key the caller got from `orch secret run`). Prompt and values go
over the connection's input only: never a command line, never a file on the spare computer (the helper's own
command may make a short-lived one there, see `spare` in agents/base.json). When the session has ended, the
values are gone from what orch still runs there.

A value passed with `--env` is treated as a key. It is hidden in the session's output, and work that comes
back holding it (plain, base64, hex or web-encoded) is thrown away, not applied. This catches accidents only:
the session can read its own variables and send them anywhere from the spare computer.

What comes back: the session's output as it runs and its exit code; its commits, one for one, made again here
with the same text, author and date (work it left uncommitted comes as one last commit); the files it wrote
to `.spare-out/` (never committed; kept in this folder's git folder under `orch-spare/<job>/`). What comes
back is data: file names are checked (nothing outside this folder, nothing in `.git` or `.orch`) and no
program in it is run. The job folder on the spare computer is removed once everything is here; when
something did not fit, it stays and the message names it.

The list is `<orch folder>/spare-computers.json` (per person and computer, readable and fixable by hand).
The helper is any command (R1.5). This replaces the bridge scripts of the sprint (R4.6).
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from orch import safegit, statefile, term
from orch.errors import Refused

SCHEMA = "orch.spare/1"
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,99}$")  # never a leading dash: never an ssh option
JOB_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")
MAX_COMPUTERS = 20
SESSIONS_DEFAULT = 2
SESSIONS_MOST = 20
LOAD_PER_CORE = 1.25  # the dispatcher's own number for "no new helper" (dispatcher.LOAD_PER_CORE)
MIN_DISK_GB = 5.0  # as for a helper started here (runs_live.DISK_STOP_GB)
MIN_MEM_GB = 2.0  # on the spare computer; unknown (macOS) does not hold a start
HOME_MIN_MEM_GB = 1.0  # here; unknown (Windows) does not hold a start
MAX_HOURS = 12.0  # then the session is stopped and what it did so far comes back
CONNECT_S = 10
SHORT_S = 60  # a look, a place, a clean-up
COPY_S = 1800  # the files there, the results back
STOP_WAIT_S = 120
DRAIN_S = 5  # for the last output lines; a program left running may hold the line open for ever
KEEP_DAYS = 3  # a job folder whose work did not come home is kept this long there
BACK_MAX = 1024**3  # what one session may send back
ENV_MOST = 8
OUT = ".spare-out"
RC_HOLD = 75  # nothing was started: no room, a limit, a wrong call
RC_BACK = 71  # the session ran, but not all of its work is here
RC_KEY = 72  # what came back held a passed value: nothing of it is here
HIDDEN = "[hidden]"
NEEDLE_MIN = 12  # shorter values are words, not keys: hiding them would mangle ordinary text

_popen = subprocess.Popen  # tests replace nothing here: they put their own `ssh` first on the PATH

# ---------------------------------------------------------------- what runs on the spare computer (POSIX sh)

# A computer kept for another job says so with this file; then it takes no session (contracts/reach.md §1).
_BASE = (
    'm="${ORCH_MACHINE_DIR:-/var/tmp}"\n'  # the mark of another account counts too: its home may be private
    # a mark is a folder of the account it names: nobody makes one for somebody else
    'mark() { [ -d "$1" ] && [ ! -L "$1" ] && [ "$(ls -ldn "$1" | awk \'{print $3}\')" = "${1##*.}" ]; }\n'
    'kept() { [ -e "$HOME/.orch-no-spare" ] && return 0\n'
    '  for f in "$m"/orch-no-spare.*; do mark "$f" && return 0; done; return 1; }\n'
    'no() { echo "it is kept for another job and shares no computing power" >&2; exit 3; }\n'
    "kept && no\n"
    'b="$HOME/orch-spare"; mkdir -p "$b" || exit 3\n'
)
_LIVE = (
    'live() { p=$(cat "$1/.live" 2>/dev/null); case "$p" in ""|*[!0-9]*) p=0;; esac\n'
    '  [ "$p" -gt 1 ] && kill -0 "$p" 2>/dev/null && return 0\n'
    '  [ -n "$(find "$1/.live" -mmin -35 2>/dev/null)" ]; }\n'  # longer than the copy (COPY_S)
    'count() { n=0; for d in "$b"/*/; do [ -f "$d.live" ] && live "${d%/}" && n=$((n+1)); done; echo $n; }\n'
)
LOOK = (
    "export LC_ALL=C\n" + _BASE + _LIVE + 'echo "cores=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)"\n'
    "echo \"load=$(uptime | sed -n 's/.*load averages\\{0,1\\}: *\\([0-9.]*\\).*/\\1/p')\"\n"
    'echo "disk_kb=$(df -kP "$b" | awk \'NR==2{print $4}\')"\n'
    "echo \"mem_kb=$(awk '/^MemAvailable:/{print $2}' /proc/meminfo 2>/dev/null)\"\n"
    'echo "sessions=$(count)"\n'
)
# $1 job, $2 the computer's number of sessions, $3 KEEP_DAYS.
# One lock for count-and-take; one left behind ends by itself.
PLACE = (
    _BASE + _LIVE + 'i=0; until mkdir "$b/.lock" 2>/dev/null; do i=$((i+1))\n'
    '  [ $i -eq 20 ] && rmdir "$b/.lock" 2>/dev/null; [ $i -gt 25 ] && exit 4; sleep 1; done\n'
    "trap 'rmdir \"$b/.lock\" 2>/dev/null' EXIT\n"
    # a kept or cut-off job folder goes after KEEP_DAYS: a spare computer's disk is small
    'for d in $(find "$b" -mindepth 1 -maxdepth 1 -type d -mtime +"$3" -name "*-????????"); do\n'
    '  live "$d" || rm -rf "$d"; done\n'
    '[ "$(count)" -ge "$2" ] && { echo full; exit 0; }\n'
    # for the whole machine: network reach does not turn on beside this, whatever account asks
    'k="$m/orch-spare.$(id -u)"; new=; mkdir "$k" 2>/dev/null && new=1\n'
    'mark "$k" && touch -c "$k" || { echo "$k cannot be made, so no session starts there" >&2; exit 3; }\n'
    # again, now that the other job sees the mark: it may have been turned on since the first look
    'if kept; then [ -n "$new" ] && rmdir "$k"; no; fi\n'
    'mkdir "$b/$1" && echo 0 > "$b/$1/.live" && echo ok\n'
)
FILES = 'j="$HOME/orch-spare/$1"; mkdir "$j/tree" && tar -xf - -C "$j/tree"\n'
# $1 job, $2 how many NAME=value lines come first on the input; the rest of the input is the session's.
SESSION = (
    "export COPYFILE_DISABLE=1\n"  # macOS tar would add a `._name` file beside each one
    'j="$HOME/orch-spare/$1"; n=$2; k=; shift 2\n'
    'while [ "$n" -gt 0 ]; do IFS= read -r l || exit 70; export "$l"; n=$((n-1))\n'
    '  case "$l" in GIT_AUTHOR_*) ;; *) k="$k ${l%%=*}";; esac; done\n'
    'cd "$j/tree" || exit 70\n'
    'export GIT_AUTHOR_NAME="${GIT_AUTHOR_NAME:-orch}"\n'
    'export GIT_AUTHOR_EMAIL="${GIT_AUTHOR_EMAIL:-orch@localhost}"\n'
    'export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"\n'
    f"git init -q . && mkdir -p {OUT} && echo {OUT}/ >> .git/info/exclude && git add -A -f . &&\n"
    '  git commit -q --allow-empty -m "spare: where the session started" ||\n'
    '  { echo "spare: could not prepare the copy on the spare computer" >&2; exit 70; }\n'
    'base=$(git rev-parse HEAD); echo $$ > "$j/.live"\n'
    'if setsid -w true 2>/dev/null; then setsid -w sh -c \'echo $$ > "$0"; exec "$@"\' "$j/.group" "$@"\n'
    'else "$@"; fi\n'
    "rc=$?\n"
    # git runs below, and with it the git hooks the session left: they get none of the passed values
    '[ -z "$k" ] || unset $k\n'
    # programs the session left running could still write into the folder: stop this session's only
    '[ -f "$j/.group" ] && kill -- -"$(cat "$j/.group")" 2>/dev/null\n'
    'if [ -n "$(git status --porcelain)" ]; then\n'
    '  git add -A && git commit -qm "spare: work the session left uncommitted" ||\n'
    '    echo "spare: the work the session left uncommitted could not be committed" >&2\n'
    "fi\n"
    'h="$j/home"; mkdir -p "$h"; head=$(git rev-parse HEAD); prev=$base; i=0\n'
    'if git merge-base --is-ancestor "$base" "$head"; then\n'
    '  list=$(git rev-list --reverse --first-parent "$base..$head")\n'
    "else list=$head; fi\n"
    "for c in $list; do\n"
    '  i=$((i+1)); d="$h/$(printf %04d $i)"; mkdir "$d" && git checkout -q --detach "$c" || exit 72\n'
    '  git log -1 --format=%B "$c" > "$d/msg"; git log -1 --format="%an <%ae>%n%aI" "$c" > "$d/author"\n'
    '  git diff --no-renames --name-only -z --diff-filter=D "$prev" "$c" > "$d/deleted"\n'
    '  git diff --no-renames --name-only -z --diff-filter=d "$prev" "$c" > "$d/changed"\n'
    '  tar --null -T "$d/changed" -cf "$d/files.tar" || exit 72\n'
    "  prev=$c\n"
    "done\n"
    'echo $rc > "$h/rc"; rm -f "$j/.live"; exit $rc\n'
)
BACK = (
    'export COPYFILE_DISABLE=1; cd "$HOME/orch-spare/$1" && '
    f"mkdir -p home tree/{OUT} && tar -cf - home -C tree {OUT}\n"
)
STOP = (
    'j="$HOME/orch-spare/$1"; [ -f "$j/.group" ] && kill -- -"$(cat "$j/.group")" 2>/dev/null && exit 0\n'
    'p=$(cat "$j/.live" 2>/dev/null); [ "${p:-0}" -gt 1 ] && pkill -P "$p"; exit 0\n'
)
CLEAN = 'rm -rf "$HOME/orch-spare/$1"\n'


def say(text: str) -> None:
    print(f"spare: {text}", file=sys.stderr, flush=True)


def ssh_argv(host: str, script: str, *words: str) -> list[str]:
    """ssh through the person's own configuration: known computers only, never a password prompt. The script
    and its words are one quoted command line for the shell there; nothing secret is ever among them."""
    exe = shutil.which("ssh") or "ssh"
    remote = " ".join(shlex.quote(w) for w in ("sh", "-c", script, "spare", *words))
    return [
        exe,
        "-o", "BatchMode=yes",
        "-o", f"ConnectTimeout={CONNECT_S}",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "ServerAliveInterval=30",
        "-o", "LogLevel=ERROR",
        "-o", "ForwardAgent=no",  # whatever the person's file says: the session must not use their logins
        "-o", "ForwardX11=no",
        "-o", "ClearAllForwardings=yes",
        "-T",
        "--",
        host,
        remote,
    ]  # fmt: skip


def _ssh(host: str, script: str, *words: str, timeout: float = SHORT_S, stdin=None) -> tuple[int, str, str]:
    """(exit code, output, error text) of one short call; 255 = the computer was not reached."""
    try:
        p = _popen(
            ssh_argv(host, script, *words),
            stdin=stdin if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError as e:
        return 255, "", f"ssh could not start ({e.strerror or e})"
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        return 255, "", f"no answer in {int(timeout)} seconds"
    return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace").strip()[-300:]


# ------------------------------------------------------------------ the list of spare computers


def path() -> Path:
    from orch import addons

    return addons.home() / "spare-computers.json"


def clean_entry(raw: object) -> dict:
    """A clean entry, or ValueError in plain words (R8.4)."""
    if not isinstance(raw, dict):
        raise ValueError("A spare computer is a JSON object with a name and its ssh host.")  # noqa: TRY004
    name, host, n = raw.get("name"), raw.get("ssh"), raw.get("sessions", SESSIONS_DEFAULT)
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ValueError("Name the computer with lowercase letters, digits and dashes.")
    if not isinstance(host, str) or not HOST_RE.match(host):
        raise ValueError(
            "Give the host as in your ssh configuration (letters, digits, dots, dashes), "
            f"the one `ssh <host>` reaches without a password prompt: {name}."
        )
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= SESSIONS_MOST:
        raise ValueError(f"sessions is a whole number from 1 to {SESSIONS_MOST}: {name}.")
    return {"name": name, "ssh": host, "sessions": n}


def load() -> tuple[list[dict], list[str]]:
    """(the computers, problems in plain words). A broken entry is skipped, never a crash."""
    notes: list[str] = []
    data = statefile.read_json(path(), {}, notes=notes)
    out, seen = [], set()
    for raw in data.get("computers", []) if isinstance(data.get("computers"), list) else []:
        try:
            c = clean_entry(raw)
        except ValueError as e:
            notes.append(f"{path().name}: {e}")
            continue
        if c["name"] not in seen:
            seen.add(c["name"])
            out.append(c)
    return out[:MAX_COMPUTERS], notes


def _save(computers: list[dict]) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    statefile.write_json(p, {"schema": SCHEMA, "computers": computers})


def add(raw: dict) -> dict:
    c = clean_entry(raw)
    have, _ = load()
    if any(x["name"] == c["name"] for x in have):  # ORCH-6918: never over the address of another one
        raise ValueError(f"{c['name']} is on the list already. Pick another name or remove it first.")
    if len(have) >= MAX_COMPUTERS:
        raise ValueError(f"At most {MAX_COMPUTERS} spare computers. Remove one first.")
    _save([*have, c])
    return c


def remove(name: str) -> bool:
    have, _ = load()
    rest = [x for x in have if x["name"] != name]
    if len(rest) != len(have):
        _save(rest)
    return len(rest) != len(have)


# ------------------------------------------------------------------ room: the limits


def _number(v: str | None) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


def reach_help(host: str, rc: int, err: str) -> str | None:
    """What a person can look at when ssh did not get through (its own words for why, always English)."""
    low = err.lower()
    if rc != 255 or "ssh could not start" in low:
        return None  # it was reached, or no computer was asked: the reason itself says what to do
    if "could not resolve" in low:
        return f"No computer is known by the address {host}. Look for a typing mistake in it."
    if "has changed" in low:  # never "say yes" here: it can be another computer
        return "It is not the computer ssh knew by this address. Find out why before you use it."
    if "host key" in low:
        return f"ssh does not know it yet. Type ssh {host} in a terminal where orch runs and say yes."
    if "permission denied" in low or "authentication fail" in low:
        return f"It is on, but asks for a password. Set up an ssh key, so that ssh {host} asks nothing."
    return "Check that it is on and awake, in the same network, and that remote login (ssh) is on there."


def answers(host: str) -> bool:
    """ssh gets through to this address now. Nothing is written there."""
    return _ssh(host, "exit 0")[0] == 0


def look(c: dict) -> dict:
    """What the computer says about itself now: {"ok": True, cores, load, disk_gb, mem_gb, sessions}, or
    {"ok": False, "why": plain words, "help": what to look at or None}."""
    rc, out, err = _ssh(c["ssh"], LOOK)
    if rc != 0:
        why = f"not reached ({err or f'ssh ended with code {rc}'})"
        return {"ok": False, "why": why, "help": reach_help(c["ssh"], rc, err)}
    got = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    vals = {k: _number(got.get(k)) for k in ("cores", "load", "disk_kb", "mem_kb", "sessions")}
    if vals["load"] is None or vals["disk_kb"] is None or vals["sessions"] is None:
        return {"ok": False, "why": "its answer could not be read (load, disk or sessions missing)"}
    return {
        "ok": True,
        "cores": max(1, int(vals["cores"] or 1)),
        "load": vals["load"],
        "disk_gb": vals["disk_kb"] / 1024**2,
        "mem_gb": None if vals["mem_kb"] is None else vals["mem_kb"] / 1024**2,
        "sessions": int(vals["sessions"]),
    }


def no_room(c: dict, seen: dict) -> str | None:
    """Why this computer takes no session now, or None."""
    if not seen.get("ok"):
        return seen.get("why") or "not reached"
    if seen["sessions"] >= c["sessions"]:
        return f"{seen['sessions']} of {c['sessions']} sessions run there"
    if seen["load"] > LOAD_PER_CORE * seen["cores"]:
        return f"busy (load {seen['load']:g} on {seen['cores']} cores)"
    if seen["disk_gb"] < MIN_DISK_GB:
        return f"only {seen['disk_gb']:.1f} GB of disk free (needs {MIN_DISK_GB:g})"
    if seen["mem_gb"] is not None and seen["mem_gb"] < MIN_MEM_GB:
        return f"only {seen['mem_gb']:.1f} GB of memory free (needs {MIN_MEM_GB:g})"
    return None


def pick(computers: list[dict], job: str) -> tuple[dict | None, list[str]]:
    """(the computer that now holds a place for `job`, each other computer's reason). The emptiest first; the
    place is taken on the computer itself, so a full one that filled up since the look is passed over."""
    rows, why = [], []
    for c in computers:
        seen = look(c)
        no = no_room(c, seen)
        if no:
            why.append(f"{c['name']}: {no}")
        else:
            rows.append((seen["sessions"] / c["sessions"], seen["load"] / seen["cores"], c))
    for _, _, c in sorted(rows, key=lambda r: r[:2]):
        rc, out, err = _ssh(c["ssh"], PLACE, job, str(c["sessions"]), str(KEEP_DAYS))
        if rc == 0 and out.strip() == "ok":
            return c, why
        why.append(
            f"{c['name']}: "
            + (
                "its sessions filled up just now"
                if out.strip() == "full"
                else f"no place taken ({err or rc})"
            )
        )
    return None, why


def home_mem_gb() -> float | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii", errors="replace").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024**2
    except (OSError, ValueError, IndexError):
        pass
    if sys.platform == "darwin":  # total bytes, then the percent the system calls available
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            out = subprocess.run(
                ["/usr/sbin/sysctl", "-n", "hw.memsize", "kern.memorystatus_level"],
                stdin=subprocess.DEVNULL, capture_output=True, encoding="ascii", timeout=10,
            ).stdout.split()  # fmt: skip
            total, percent = out
            return int(total) / 1024**3 * int(percent) / 100
    return None


def held_here(top: Path, account_checked: bool = False) -> str | None:
    """Why no session starts from here now, or None: this computer's memory, the account's usage limit
    (account_checked: the session runs on an account of its own, which the caller looked at)."""
    mem = home_mem_gb()
    if mem is not None and mem < HOME_MIN_MEM_GB:
        return (
            f"this computer has only {mem:.1f} GB of memory free (needs {HOME_MIN_MEM_GB:g}). "
            "Close a program or wait for a helper to end, then start it again."
        )
    if account_checked:
        return None
    root = os.environ.get("ORCH_ROOT") or ""
    ws = Path(root) if root and Path(root, ".orch").is_dir() else top if (top / ".orch").is_dir() else None
    if ws is not None:
        from orch import limitstop

        try:
            words = limitstop.held_words(ws)
        except (Refused, OSError, ValueError):
            words = None
        if words:
            return f"{words}. Start it again after that."
    return None


# ------------------------------------------------------------------ this folder: what goes, what comes back


def _git(args: list[str], top: Path, **kw) -> tuple[int, str, str]:
    return safegit.run(args, top, **kw)


def _top(cwd: Path) -> Path:
    rc, out, _ = _git(["rev-parse", "--show-toplevel"], cwd, read_only=True, filters=False)
    if rc != 0 or not out:
        raise Refused("This folder is not a git working tree. Run it from the project folder.")
    return Path(out)


def _safe_rel(name: str) -> PurePosixPath:
    """A path inside this folder that orch may write, or ValueError: never absolute, never upwards, never
    git's own folder (also under its Windows short name) and never the ticket store."""
    p = PurePosixPath(name)
    parts = [x for x in p.parts if x != "."]
    low = [x.casefold().rstrip(". ") for x in parts]
    if (
        not parts
        or p.is_absolute()
        or "\\" in name
        or ":" in parts[0]
        or ".." in parts
        or any(x in (".git", "git~1") for x in low)
        or low[0] == ".orch"
    ):
        raise ValueError(name)
    return PurePosixPath(*parts)


def pack(top: Path, to) -> int:
    """The tracked files of this folder as a tar into `to` (never `.orch/`); how many."""
    rc, out, err = _git(["ls-files", "-z"], top, read_only=True, filters=False, strip=False)
    if rc != 0:
        raise Refused(f"The files of this folder could not be listed ({err.strip()[-200:]}).")
    n = 0
    with tarfile.open(fileobj=to, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel in sorted(x for x in out.split("\0") if x):
            if rel.split("/", 1)[0] == ".orch" or not os.path.lexists(top / rel):
                continue
            tar.add(top / rel, arcname=rel, recursive=False)
            n += 1
    return n


def _plain_tar(file: Path) -> tarfile.TarFile:
    """Never a compressed one: the size limit and the look for passed keys read the bytes as they came."""
    return tarfile.open(file, mode="r:")


def _extract(tar: tarfile.TarFile, dest: Path) -> list[str]:
    """Every member written below `dest`; the names. Regular files, folders and links that stay inside only
    (tarfile's data filter), and our own name check on top."""
    if not hasattr(tarfile, "data_filter"):
        raise Refused("This Python is too old to unpack what came back safely. Update it (3.11.4 or newer).")
    names = []
    for m in tar:
        rel = _safe_rel(m.name)
        if not (m.isfile() or m.isdir() or m.issym()) or m.issparse():
            raise ValueError(m.name)
        at = dest / rel
        if any(p.is_symlink() for p in at.parents if p != dest and dest in p.parents):
            raise ValueError(m.name)  # never write through a link, wherever it points
        if at.is_symlink() or (at.is_dir() and not m.isdir()) or (m.issym() and at.exists()):
            if at.is_dir() and not at.is_symlink():  # a folder became a file or a link
                shutil.rmtree(at)
            else:  # a link is replaced, never followed
                at.unlink()
        tar.extract(m, dest, filter="data")
        if not m.isdir():
            names.append(str(rel))
    return names


def _literal(name: str) -> str:
    """The name as git's path argument: a file called `*` from the session means that file only."""
    return f":(literal){name}"


def _chunks(items: list[str], n: int = 200):
    for i in range(0, len(items), n):
        yield items[i : i + n]


def replay(top: Path, back: Path) -> int:
    """Make the session's commits again in this folder, in order; how many. Raises ValueError or Refused at
    the first one that does not fit (the ones before it stay)."""
    done = 0
    commits = sorted(p for p in back.iterdir() if p.is_dir())
    for d in commits:  # every name of every commit first: a bad one means nothing at all is written
        with _plain_tar(d / "files.tar") as tar:
            for m in tar:
                _safe_rel(m.name)
        for x in (d / "deleted").read_text(encoding="utf-8").split("\0"):
            if x:
                _safe_rel(x)
    for d in commits:
        gone = [str(_safe_rel(x)) for x in (d / "deleted").read_text(encoding="utf-8").split("\0") if x]
        for part in _chunks(gone):
            rc, _, err = _git(["rm", "-q", "-r", "--ignore-unmatch", "--", *map(_literal, part)], top)
            if rc != 0:
                raise Refused(f"git rm did not work here ({err.strip()[-200:]})")
        with _plain_tar(d / "files.tar") as tar:
            names = _extract(tar, top)
        for part in _chunks(names):
            rc, _, err = _git(["add", "-f", "--", *map(_literal, part)], top)
            if rc != 0:
                raise Refused(f"git add did not work here ({err.strip()[-200:]})")
        who = (d / "author").read_text(encoding="utf-8").splitlines()
        args = ["commit", "-q", "--allow-empty", "--no-verify", "-F", "-"]
        if len(who) == 2 and "\n" not in who[0] and not who[0].startswith("-"):
            args += [f"--author={who[0]}", f"--date={who[1]}"]
        msg = (d / "msg").read_bytes() or b"spare: a commit without text\n"
        rc, _, err = _git(args, top, data=msg)
        if rc != 0:  # no git identity on this computer: orch's own
            rc, _, err = _git(args, top, data=msg, identity=True)
        if rc != 0:
            raise Refused(f"git commit did not work here ({err.strip()[-200:]})")
        done += 1
    return done


class Leaked(Refused):
    """What came back holds a value that was passed to the session."""


def _needles(values: list[str]) -> list[bytes]:
    """Each value as it could show by accident: itself, base64, hex, web-encoded."""
    out: set[bytes] = set()
    for v in values:
        if len(v) < NEEDLE_MIN:
            continue
        raw = v.encode()
        out |= {
            raw,
            base64.b64encode(raw).rstrip(b"="),
            raw.hex().encode(),
            urllib.parse.quote(v, safe="").encode(),
        }
    return sorted(out, key=len, reverse=True)


def _holds(file: Path, needles: list[bytes]) -> bool:
    if not needles:
        return False
    keep, tail = len(needles[0]) - 1, b""
    with file.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            data = tail + chunk
            if any(n in data for n in needles):
                return True
            tail = data[-keep:]
    return False


def _relay(read, out, needles: list[bytes]) -> None:
    """The session's output to `out` with every needle hidden, also one split between two reads. No value has
    a line break, so everything up to the last one is safe to pass on."""
    held = b""
    while True:
        chunk = read(65536)
        held += chunk
        for n in needles:
            held = held.replace(n, HIDDEN.encode())
        cut = max(held.rfind(b"\n"), held.rfind(b"\r")) + 1
        if not chunk:
            cut = len(held)
        elif len(held) - cut > 65536:  # one endless line: keep only what could be the start of a value
            cut = len(held) - len(needles[0]) + 1
        if cut:
            with contextlib.suppress(OSError, ValueError):
                out.write(held[:cut])
                out.flush()
            held = held[cut:]
        if not chunk:
            return


def fetch(
    c: dict, job: str, top: Path, work: Path, needles: list[bytes] | None = None
) -> tuple[int, Path | None]:
    """Bring the session's results here: (commits made again, the folder with its `.spare-out` files or
    None). Raises Refused / ValueError when they are not all here."""
    raw = work / "back.tar"
    try:
        p = _popen(ssh_argv(c["ssh"], BACK, job), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    except OSError as e:
        raise Refused(f"ssh could not start ({e.strerror or e})") from None
    size, end = 0, time.monotonic() + COPY_S
    with raw.open("wb") as f:
        while chunk := p.stdout.read(1024 * 1024):
            size += len(chunk)
            if size > BACK_MAX or time.monotonic() > end:
                p.kill()
                p.wait()
                raise Refused(f"the session sent back more than {BACK_MAX // 1024**3} GB or took too long")
            f.write(chunk)
    if p.wait() != 0:
        raise Refused(f"the results could not be read from the spare computer (code {p.returncode})")
    # the answer is plain tar (also the ones inside it): messages, names and files are all in these bytes
    if _holds(raw, needles or []):
        raise Leaked("what came back holds a key that was passed to the session")
    got = work / "back"
    got.mkdir()
    with _plain_tar(raw) as tar:
        _extract(tar, got)
    n = replay(top, got / "home") if (got / "home").is_dir() else 0
    out = got / OUT
    if not out.is_dir() or not any(out.rglob("*")):
        return n, None
    _, gitdir, _ = _git(["rev-parse", "--absolute-git-dir"], top, read_only=True, filters=False)
    keep = Path(gitdir) / "orch-spare" / job
    shutil.rmtree(keep, ignore_errors=True)
    keep.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(out, keep, symlinks=True)
    return n, keep


def _stdin_bytes() -> bytes:
    try:
        return b"" if sys.stdin is None or term.is_terminal(sys.stdin) else sys.stdin.buffer.read()
    except (OSError, ValueError):
        return b""


def run(
    cwd: Path,
    command: list[str],
    prompt: bytes,
    env_names: list[str],
    name: str | None,
    got: dict | None = None,
    secrets_in: dict[str, str] | None = None,
    began: Callable[[], None] | None = None,
) -> int:
    """The session's exit code. `got["out"]` gets the folder with its `.spare-out` files, when it left any,
    and `got["began"]` is True once a computer took it (`began` is called then), `got["kept"]` when not
    all of its work arrived. secrets_in: variables handed
    over by value (a sign-in from the key store, on an account the caller checked); this program's own
    environment never holds them."""
    top = _top(cwd)
    own = name or (re.sub(r"[^A-Za-z0-9._-]+", "-", top.name).strip("-.")[:39] or "job")
    job = f"{own}-{secrets.token_hex(4)}"
    if not JOB_RE.match(job):
        raise Refused(
            "Name the job with letters, digits, dots and dashes, at most 39 characters: --name <job>."
        )
    lines, values = [], []
    given = {**{var: os.environ.get(var) for var in env_names}, **(secrets_in or {})}
    for var, value in given.items():
        if not ENV_RE.match(var) or len(given) > ENV_MOST:
            raise Refused(f"--env takes a variable's name, at most {ENV_MOST} of them.")
        if not value or "\n" in value or "\r" in value:
            raise Refused(f"--env {var}: it is not set here (or has several lines). Set it, or leave it out.")
        lines.append(f"{var}={value}")
        values.append(value)
    rc, dirty, err = _git(["status", "--porcelain"], top)
    if rc != 0:
        raise Refused(f"git status did not work here ({err.strip()[-200:]}).")
    if dirty:
        raise Refused(
            "This folder has changes that are not committed. Commit them first: "
            "the session starts from your last commit."
        )
    held = held_here(top, account_checked=bool(secrets_in))
    if held:
        raise Refused(f"Not started: {held}")
    computers, notes = load()
    for n in notes:
        say(n)
    if not computers:
        raise Refused("No spare computer is set up. Add one: python -m orch.spare add <name> <ssh host>")
    c, why = pick(computers, job)
    if c is None:
        raise Refused("No spare computer has room now (" + "; ".join(why) + "). Start it again later.")
    for key in ("user.name", "user.email"):  # the commits there carry this computer's name, when it has one
        _, v, _ = _git(["config", "--get", key], top, read_only=True)
        if v and "\n" not in v:
            lines.append(f"GIT_AUTHOR_{key[5:].upper()}={v}")
    _, before, _ = _git(["rev-parse", "HEAD"], top, read_only=True, filters=False)
    where = f"{c['name']} (~/orch-spare/{job})"
    kept = False
    with tempfile.TemporaryDirectory(prefix="orch-spare-") as tmp:
        work = Path(tmp)
        try:
            with (work / "files.tar").open("w+b") as f:
                count = pack(top, f)
                f.seek(0)
                rc, _, err = _ssh(c["ssh"], FILES, job, timeout=COPY_S, stdin=f)
            if rc != 0:
                raise Refused(f"The files did not reach {c['name']} ({err or rc}). Start it again.")  # noqa: TRY301
            say(f"{count} files are on {c['name']}; the session starts there now")
            if got is not None:
                got["began"] = True
            if began:
                with contextlib.suppress(OSError):
                    began()
            rc = _session(
                c,
                job,
                command,
                ("\n".join(lines) + "\n" if lines else "").encode() + prompt,
                len(lines),
                _needles(values),
            )
            try:
                made, out = fetch(c, job, top, work, _needles(values))
                if got is not None:
                    got["out"] = out
            except Leaked as e:
                say(f"{e}. All of the session's work was thrown away, also on {c['name']}.")
                say("Next: Replace that key, then start the job again.")
                return RC_KEY
            except (Refused, ValueError, OSError, tarfile.TarError) as e:
                kept = True
                if got is not None:
                    got["kept"] = True
                what = f"a file name that may not be written here: {e}" if type(e) is ValueError else str(e)
                say(
                    f"not all of the session's work is here: {what}. It is kept on "
                    f"{where} for {KEEP_DAYS} days."
                )
                say(f"Next: look at it there (ssh {c['ssh']}), then remove that folder.")
                return rc or RC_BACK
        finally:
            if not kept:
                _ssh(c["ssh"], CLEAN, job)
    if made:
        say(f"{made} commit(s) came back from {c['name']}.")
        say(
            f"Next: look at them (git log -p {before[:12]}..) before you run or push anything: "
            "scripts and CI files among them would run with your logins."
        )
    else:
        say(f"the session ended with code {rc} and made no commits.")
    if out:
        say(f"the files it left in {OUT}/ are in {out}")
    return rc


def _session(c: dict, job: str, command: list[str], feed: bytes, n_env: int, needles: list[bytes]) -> int:
    """The session itself: its output goes straight to ours; its exit code. Stopped at MAX_HOURS or when this
    program is interrupted; what it did until then still comes back."""
    try:
        pipe = subprocess.PIPE if needles else None
        p = _popen(
            ssh_argv(c["ssh"], SESSION, job, str(n_env), *command),
            stdin=subprocess.PIPE,
            stdout=pipe,
            stderr=pipe,
        )
    except OSError as e:
        say(f"ssh could not start ({e.strerror or e})")
        return 255
    relays = []
    if needles:
        sys.stdout.flush()
        for src, out in ((p.stdout, sys.stdout), (p.stderr, sys.stderr)):
            t = threading.Thread(
                target=_relay, args=(src.read1, getattr(out, "buffer", out), needles), daemon=True
            )
            t.start()
            relays.append(t)

    def send() -> None:  # beside the wait: a command that does not read must not hold the time limit
        with contextlib.suppress(OSError):
            p.stdin.write(feed)
        with contextlib.suppress(OSError):
            p.stdin.close()

    threading.Thread(target=send, daemon=True).start()

    def rest() -> None:
        end = time.monotonic() + DRAIN_S
        for t in relays:  # the last lines, before we say anything ourselves
            t.join(max(0.0, end - time.monotonic()))

    try:
        rc = p.wait(timeout=MAX_HOURS * 3600)
        rest()
        return rc
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as e:
        late = isinstance(e, subprocess.TimeoutExpired)
        say(f"stopping the session on {c['name']}" + (f": it ran for {MAX_HOURS:g} hours" if late else ""))
        _ssh(c["ssh"], STOP, job)
        try:
            p.wait(timeout=STOP_WAIT_S)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        rest()
        return 124 if late else 130


def stop_on_term() -> None:
    """`orch run stop` ends this program with SIGTERM: the session on the spare computer must end with it."""

    def ended(*_) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # once: the stop itself is not cut off
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, ended)


# ------------------------------------------------------------------ the command line


def room_line(c: dict, seen: dict | None = None) -> tuple[bool, str]:
    """(it takes a session now, what it says about itself or why it takes none), asked over ssh now, or from
    `seen`, the look() just taken."""
    seen = look(c) if seen is None else seen
    no = no_room(c, seen)
    if not seen.get("ok"):
        return False, str(no)
    mem = "" if seen["mem_gb"] is None else f", {seen['mem_gb']:.0f} GB memory free"
    facts = (
        f"{seen['sessions']} of {c['sessions']} sessions, load {seen['load']:g} on {seen['cores']} "
        f"cores, {seen['disk_gb']:.0f} GB disk free{mem}"
    )
    return not no, f"no room: {no} · {facts}" if no else facts


def _list() -> int:
    computers, notes = load()
    for n in notes:
        say(n)
    if not computers:
        print("No spare computer is set up.\nNext: python -m orch.spare add <name> <ssh host>")
        return 0
    for c in computers:
        free, line = room_line(c)
        print(f"{c['name']} ({c['ssh']}): " + ("has room · " if free else "") + line)
    print("Next: python -m orch.spare run -- <command...> < prompt")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m orch.spare", description="A helper session on a spare computer."
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="add a spare computer")
    a.add_argument("name")
    a.add_argument("ssh", help="the host as `ssh <host>` reaches it without a password prompt")
    a.add_argument("--sessions", type=int, default=SESSIONS_DEFAULT, help="sessions at once there")
    sub.add_parser("remove", help="take a spare computer off the list").add_argument("name")
    u = sub.add_parser(
        "use", help="which sign-in this workspace's helpers get there (a person, at a terminal)"
    )
    u.add_argument("key", nargs="?", help="its name in this workspace's key store")
    u.add_argument("account", nargs="?", help="its label in Usage; its limit is checked before each start")
    u.add_argument("--project", help="which project, in a workspace of several")
    u.add_argument("--base", help="the branch the work starts from and goes into")
    u.add_argument("--off", action="store_true", help="send nothing by itself; the choice is kept")
    u.add_argument("--on", action="store_true", help="send again with the sign-in chosen before")
    sub.add_parser("list", help="each spare computer and its room now")
    r = sub.add_parser("run", help="run a helper's command there, from this folder's last commit")
    r.add_argument("--name", help="the job's name (default: this folder's name)")
    r.add_argument("--env", action="append", default=[], metavar="VAR", help="a variable the session gets")
    r.add_argument("command", nargs=argparse.REMAINDER, help="-- <command...>")
    args = ap.parse_args(argv)
    stop_on_term()
    try:
        if args.cmd == "use":
            from orch import cli, spare_auto

            root = cli._find_root()
            choice = {k: getattr(args, k) for k in ("key", "account", "project", "base")}
            if args.on and not args.off:
                spare_auto.switch_on(root)
            else:
                spare_auto.choose(root, None if args.off else choice)
            print("Off: orch sends nothing by itself." if args.off else "Saved.")
            print("Next: python -m orch.spare list")
            return 0
        if args.cmd == "add":
            from orch import cli, msgtrust

            # the keys go there: a person, at a terminal or through the dashboard's signed-in page
            msgtrust.require_person("add a spare computer", cli._find_root())
            c = add({"name": args.name, "ssh": args.ssh, "sessions": args.sessions})
            print(f"Added {c['name']} ({c['ssh']}, {c['sessions']} sessions at once).")
            print("Next: python -m orch.spare list")
            return 0
        if args.cmd == "remove":
            print(
                f"Removed {args.name}." if remove(args.name) else f"There is no spare computer {args.name}."
            )
            print("Next: python -m orch.spare list")
            return 0
        if args.cmd == "list":
            return _list()
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            raise Refused("Give the helper's command after --: python -m orch.spare run -- <command...>")
        return run(Path.cwd(), command, _stdin_bytes(), args.env, args.name)
    except (Refused, ValueError) as e:
        say(str(e))
        return RC_HOLD


if __name__ == "__main__":
    sys.exit(main())
