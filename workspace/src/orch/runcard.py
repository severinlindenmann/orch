"""The "run this" card (ORCH-848). Owner, 19 Nov: "for future stuff that I have to do can we have a button
run it now".

A helper asks the person to run one command (`orch ask <id> "<question>" --run "<command>"`). The card shows
the exact command with Copy and Run it now; one click runs it for the signed-in person in the workspace
folder, shows what it printed and answers the card "I ran it" with that as proof. A failure leaves the card
open with the error.

Safety (plan challenged on 19 Nov, see the ticket's run-card-plan.md):
- Only a person runs it: the dashboard's signed-in page session hands the one `orch review run` call a
  one-time person grant (ownerpick.person_granted, as for Renew and drafts), or a paired phone through the
  relay. Never a helper, a script, `orch review answer`, the Reviewer, its second look, routine answers, the
  Auto Reviewer or Away mode: `review.decide` and `tickets.answer` refuse a yes on a run card for everyone
  else, so "I ran it" is only ever written here.
- The command shown is the command run: the whole spec (argv, resolved program, folder, class, policy
  version) is in the card, the card is in the question digest, and the click carries the digest it showed.
  The spec is parsed again at run time from the command text and must come out the same.
- orch commands are not a blank cheque: only the operations in CONFIG_OPS / _orch_op run, and orch writes
  what they change and how to undo them. An add-on that is on may offer its own commands the same way, word
  for word in its manifest ([[run_card]], with its words; ORCH-1749). Any other `orch ...` never runs by a
  click (ORCH-4903, owner picked A on 22 Dec): it is a card of class "copy" that only Run in terminal starts,
  after the person's Enter there; Run once, the phone and helpers are refused. It runs this orch, by its own
  path, without a helper's variables, and may not name who runs it (--by). A browser that may not open the
  card's window types it into the plain terminal instead (ORCH-3197), also without Enter.
- Other commands (with one more confirm): one program, no shell, no interpreter with inline code, no sudo or
  env prefix, resolved to an absolute path in the system folders (never inside the workspace or a temp
  folder), a small fixed environment. The click must say `confirmed`.
- Sign-in commands (ORCH-865) never run here: Run it now opens the Focus plain terminal with the sign-in
  program started in a window of its own, directly (no shell, no typed line: `orch review signin` starts
  the resolved program on that terminal and waits for it). The card is answered only when that program
  ended with exit code 0 AND its login check, run after it, is green; an already-green check before the
  click answers nothing. Offered only when the sign-in has a login check and tmux runs here; otherwise the
  card shows Copy. Typing into the terminal stays the person's own switch (the card shows it when it is off).
- The phone runs only orch's own operations.
- Output: at most OUT_MAX bytes read, lines that look like a secret hidden, kept on this computer.
- Every attempt is logged (ticket history and .orch/logs/card-runs.jsonl).

This stops helpers, scripts and the Reviewer from running a command or answering in the person's place
through orch. It does not stop a program that attacks this computer as the same user (no OS boundary here).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import ntpath
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import agentsdata, history, procs, startnote, userbus
from orch.errors import Refused

POLICY = 1  # bump when the rules below change: a card made under older rules is refused at run time
COMMAND_MAX = 300
TIMEOUT = 120  # seconds
OUT_MAX = 64 * 1024  # bytes of output read; the rest is dropped
SECRET_WORD_MIN = 4  # a shorter part of a command is found in too many lines
TAIL_LINES = 20  # lines of output shown on the card and given to the helper
SAFE_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
# a sign-in program may also live where its own installer puts it (the helper tools' installers)
LOGIN_DIRS = (*SAFE_DIRS, "~/.local/bin", "~/.npm-global/bin")
SIGNIN_START = 5 * 60  # seconds the terminal has to start the sign-in after the click
SIGNIN_TIMEOUT = 15 * 60  # seconds a sign-in may take before it is stopped
SIGNIN_VIA = "terminal"
CARDRUN_TIMEOUT = 30 * 60  # seconds a command run in the card's terminal window may take (ORCH-3600)
CARDRUN_ENTER = 15 * 60  # seconds the window waits for the person's Enter before it closes without running
CARDRUN_ENV = "ORCH_CARDRUN"  # the window's one-time code (never passed on to the command)
CARDRUN_SAVE_MAX = 256 * 1024  # bytes of the command's output kept as evidence on the ticket
OK_LABEL = "I ran it"
# the card's other answer: orch's own words, one of these (never a helper's, which could look like "I ran it")
NO_LABELS = ("Not now", "Leave it off for now", "Leave it as it is", "Skip it", "Do it later")
PHONE_RUN = (
    True  # Run it now from a paired phone, orch's own operations only (the phone shows the card: ORCH-860)
)
UNCHECKED = "orch did not check this command. Read it before you run it in your terminal."

PERSON_REFUSAL = (
    "Only the signed-in person runs this: click Run it now on the card in the dashboard. "
    "No helper, script, Reviewer or Away mode runs it or answers I ran it."
)
OK_REFUSAL = "This card is answered by running it: click Run it now on the card. Only that answers I ran it."
CHANGED = "The card changed after you saw it. Look at it again, then run it."

_CONTROL = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩﻿]")
_SHELL = set(";|&<>`$\\")
# The only non-orch commands a card runs (with the person's confirm): exact shapes, plain names, no flags.
# Every other command still gets a card, with Copy only: the person runs it in their own terminal.
# letters, digits and dashes, an @version at most: no tap (owner/name), no local file (x.rb, x.json)
_PKG = re.compile(r"^[a-z0-9][a-z0-9+_-]{0,60}(@[0-9][0-9.]{0,15})?$")
OTHER_OPS: dict[tuple[str, ...], int] = {
    ("brew", "install"): 1,
    ("brew", "uninstall"): 1,
    ("brew", "upgrade"): 1,
}
NAMES_MAX = 5  # plain names after the shape; the number is the fewest it needs


RUN_CARD_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}|--[a-z][a-z0-9-]{0,30}")
RUN_CARD_SLOT = re.compile(
    r"\{([a-z][a-z0-9_]{0,15})(?::([A-Za-z0-9][A-Za-z0-9_.-]{0,31}(?:\|[A-Za-z0-9][A-Za-z0-9_.-]{0,31}){0,11}))?\}"
)


def manifest_problem(m: dict, text_ok) -> str | None:
    """Why the [[run_card]] of a manifest is not valid, or None; `text_ok` is the manifest's text rule.
    Its rows are the exact `orch <name> ...` commands a run card may run for the person: `args` words are
    literal or a slot, {name} (one value) or {name:a|b} (one of these); `changes` (the add-on's words, may
    name a slot) and optional `undo` (words after orch <name>)."""
    rc = m.get("run_card", [])
    if not isinstance(rc, list) or len(rc) > 8:
        return "run_card has at most 8 entries"
    bad = "a [[run_card]] entry needs args (the command after orch <name>), changes and optionally undo"
    for row in rc:
        if not isinstance(row, dict) or set(row) - {"args", "changes", "undo"}:
            return bad
        args, undo = row.get("args"), row.get("undo", [])
        if (
            not isinstance(args, list)
            or not 1 <= len(args) <= 8
            or not isinstance(undo, list)
            or len(undo) > 8
        ):
            return bad
        slots = set()
        for a in args:
            if not isinstance(a, str):
                return bad
            if (s := RUN_CARD_SLOT.fullmatch(a)) and s.group(1) not in slots:
                slots.add(s.group(1))
            elif not RUN_CARD_WORD.fullmatch(a):
                return bad
        for a in undo:
            if not isinstance(a, str) or not (
                RUN_CARD_WORD.fullmatch(a) or ((s := RUN_CARD_SLOT.fullmatch(a)) and s.group(1) in slots
                                               and not s.group(2))
            ):  # fmt: skip
                return "a [[run_card]] undo uses plain words and the slots its args name"
        if not text_ok(row.get("changes"), 120) or any(
            n not in slots for n in re.findall(r"\{([^}]*)\}", row["changes"])
        ):
            return "a [[run_card]] changes is one plain sentence that names only its own slots"
    m["run_card"] = rc
    return None


def _other_op(argv: list[str]) -> bool:
    """True when the command is one of OTHER_OPS followed by plain names only (no flags, no paths)."""
    for shape, least in OTHER_OPS.items():
        names = argv[len(shape) :]
        if tuple(argv[: len(shape)]) == shape and least <= len(names) <= NAMES_MAX:
            return all(_PKG.fullmatch(n) for n in names)
    return False


# Sign-in commands a card may type into the Focus terminal. Helper tools' own ones come from the built-in
# adapter data (agents/login.json "card"), never from a workspace override.
LOGINS = (
    ("gh", "auth", "login"), ("gh", "auth", "refresh"), ("az", "login"), ("gcloud", "auth", "login"),
    ("databricks", "auth", "login"), ("orch", "logins", "renew"), ("npm", "login"), ("docker", "login"),
    *(
        (a["detect"]["binary"], *argv)
        for a in agentsdata.load()["adapters"].values()
        if (a.get("detect") or {}).get("binary")
        for argv in (a.get("login") or {}).get("card", ())
    ),
)  # fmt: skip

_ONOFF = ("on", "off")
# orch's own words for each setting a card may change: (what "on" does, what "off" does). Only these run.
CONFIG_OPS: dict[str, dict] = {
    "workflow.reviewer": {"values": _ONOFF, "on": "The Reviewer accepts small finished work for you",
                          "off": "The Reviewer leaves all finished work for you"},
    "workflow.reviewer_answers": {"values": _ONOFF,
                                  "on": "The Reviewer answers small routine questions for you",
                                  "off": "Routine questions wait for you"},
    "workflow.reviewer_look": {"values": _ONOFF,
                               "on": "The Reviewer gives bigger finished work a second look",
                               "off": "Bigger finished work waits for you without a second look"},
    "workflow.auto_reviewer": {"values": _ONOFF, "on": "New tickets start with “I review the result” off",
                               "off": "New tickets start with “I review the result” on"},
    "workflow.dispatcher": {"values": _ONOFF,  # ORCH-2964: an answer on the dashboard or phone turns it on
                            "on": "orch starts To do tickets by itself, as many helpers as the weekly budget "
                                  "and the computer allow",
                            "off": "To do tickets start only when someone starts them"},
    "workflow.watchdog": {"values": _ONOFF,
                          "on": "When something orch depends on fails, one ticket opens and a helper "
                                "starts on it",
                          "off": "A failure opens no ticket by itself"},
    "workflow.release_merge": {"values": _ONOFF,
                               "on": "Releases with every check green merge without your click",
                               "off": "Releases wait for your Merge click"},
    "github.release_walks": {"pattern": re.compile(r"^[a-z][a-z0-9-]{0,30}(=[a-z][a-z0-9-]{0,40})?"
                                                   r"(,[a-z][a-z0-9-]{0,30}(=[a-z][a-z0-9-]{0,40})?){0,7}$"),
                             "set": "Every release runs these walks before its Merge card: {value}"},
}  # fmt: skip


def _refuse(msg: str):
    raise Refused(msg)


SLOT_MAX = 200  # characters of one {slot} value of an add-on's card command (a folder path)


COMMAND_WORDS = 10  # an orch command a card takes is shorter: how far command_in looks into a question


FOLDER_SLOT = "folder"  # a free slot with this name is a folder: the card shows its full path (ORCH-1911)


def _folder(root: Path, value: str) -> str:
    """The full path a {folder} slot value resolves to when the add-on runs in the workspace folder, or
    Refused for a hidden folder in the home folder or the workspace's own .orch folder."""
    path = Path(os.path.expanduser(value))
    if not path.is_absolute():
        path = Path(root) / path
    path = Path(os.path.realpath(path))
    home = Path(os.path.realpath(Path.home()))
    dot = Path(os.path.realpath(Path(root) / ".orch"))
    fold = [p.casefold() for p in path.parts]
    if fold[: len(dot.parts)] == [p.casefold() for p in dot.parts]:
        _refuse(
            f"A card cannot choose {path}: it holds the workspace's own files. "
            "Choose a folder of your own, then ask the helper to make the card again."
        )
    if _inside(path, home) and any(p.startswith(".") for p in path.relative_to(home).parts):
        _refuse(
            f"A card cannot choose {path}: it is a hidden folder in your home folder. "
            "Choose a visible folder, or run the command in your own terminal."
        )
    return str(path)


def _addon_row(root: Path | None, name: str, args: list[str]) -> tuple[dict, dict] | None:
    """The [[run_card]] entry of an active add-on that `orch <name> <args>` is word for word, and its slot
    values (a {folder} slot as its full path); None when there is none, Refused when the only fitting entry
    has a folder a card may not choose. Only the add-on's manifest says which of its commands a card runs."""
    if root is None:
        return None
    try:
        from orch import addons

        rows = (addons.active_manifests(root).get(name) or {}).get("run_card") or []
    except Exception:  # noqa: BLE001  no manifest readable: no add-on command on a card
        return None
    refused: Refused | None = None
    for row in rows:
        shape = row.get("args") or []
        if len(shape) != len(args):
            continue
        slots: dict[str, str] = {}
        for want, got in zip(shape, args, strict=True):
            m = re.fullmatch(r"\{([a-z][a-z0-9_]*)(?::([^}]*))?\}", want)
            if m is None:
                if want != got:
                    break
            elif m.group(2) is not None:
                if got not in m.group(2).split("|"):
                    break
                slots[m.group(1)] = got
            elif got and len(got) <= SLOT_MAX and not got.startswith("-"):
                if m.group(1) == FOLDER_SLOT:
                    try:
                        got = _folder(root, got)
                    except Refused as e:
                        refused = refused or e
                        break
                slots[m.group(1)] = got
            else:
                break
        else:
            return row, slots
    if refused is not None:
        raise refused
    return None


def is_orch(argv) -> bool:
    """The command is orch itself."""
    return isinstance(argv, list) and bool(argv) and argv[0] == "orch"


# Programs that start another program named in their arguments (with runonce.WRAPPERS): orch behind one of
# them is still orch, so it gets no card with Run once (ORCH-4903).
_LAUNCHERS = (
    "uv", "uvx", "sudo", "doas", "su", "runuser", "pkexec", "runas", "caffeinate", "arch", "script",
    "setsid", "stdbuf", "ionice", "taskset", "taskpolicy", "flock", "watch", "parallel", "sandbox-exec",
    "xcrun", "launchctl", "busybox", "genv", "gnice", "gnohup", "gstdbuf", "gtimeout", "chroot", "poetry",
    "pipx", "pipenv", "pdm",
)  # fmt: skip
# of those, the ones that take a whole command line as one argument
_TAKES_LINE = ("env", "genv", "su", "runuser", "script", "flock", "watch", "parallel")
_SHELLS = ("sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "powershell", "pwsh")
_CODE_FLAG = re.compile(r"-[a-z]*c|-command|/[ck]", re.I)  # the code follows as an argument
_PYTHON = re.compile(r"python[\d.]*w?|pypy[\d.]*|py")
_MODULE_FLAG = re.compile(r"-[bBdEiIOPqsSuvx]*m(.*)")
_FIND_RUNS = ("-exec", "-execdir", "-ok", "-okdir")


def _name(word: str) -> str:
    """The program a word names: no folder, no .exe, no case (macOS and Windows find ORCH too)."""
    return word.rsplit("/", 1)[-1].casefold().removesuffix(".exe")


def _line_runs_orch(line: str) -> bool:
    """True when a command line handed to a shell (or env -S) starts orch."""
    try:
        words = shlex.split(line)
    except ValueError:
        words = line.split()
    while words and (words[0] in ("!", "{") or re.match(r"[A-Za-z_]\w*=", words[0])):
        words = words[1:]
    return bool(words) and runs_orch([words[0].lstrip("("), *words[1:]])


def runs_orch(argv: list[str]) -> bool:
    """True when the argument list is orch or starts it through another program: a launcher (sudo, env,
    find -exec), a shell's code or python. A workspace script that calls orch is not looked into."""
    from orch import runonce

    if not argv:
        return False
    prog, rest = _name(argv[0]), argv[1:]
    if prog == "orch":
        return True
    if prog == "find":
        start = next((i for i, a in enumerate(rest) if a in _FIND_RUNS), len(rest))
        rest = rest[start:]
    elif prog in _SHELLS:
        flag = next((i for i, a in enumerate(rest) if _CODE_FLAG.fullmatch(a)), None)
        if flag is None:  # a script file: only orch's own counts
            return _name(next((a for a in rest if not a.startswith("-")), "")) == "orch"
        return any(_line_runs_orch(a) for a in rest[flag + 1 :])
    elif _PYTHON.fullmatch(prog):
        words = iter(rest)
        for a in words:
            if m := _MODULE_FLAG.fullmatch(a):
                return (m.group(1) or next(words, "")).split(".")[0] == "orch"
            if a in ("-W", "-X"):
                next(words, None)
            elif re.fullmatch(r"-[bBdEiIOPqsSuv]*c.*", a):
                return False  # code on the line is not read; the person sees it whole
            elif not a.startswith("-"):
                return _name(a) == "orch"
        return False
    elif prog not in (*runonce.WRAPPERS, *_LAUNCHERS):
        return False
    for i, a in enumerate(rest):
        name = _name(a)
        if name == "orch":
            return True
        nested = name in (*_SHELLS, *_TAKES_LINE, "find") or _PYTHON.fullmatch(name)
        if nested and runs_orch(rest[i:]):
            return True
        if prog in _TAKES_LINE and " " in a and _line_runs_orch(re.sub(r"^(-S|--split-string=)", "", a)):
            return True
    return False


def _orch_op(argv: list[str], root: Path | None = None) -> dict | None:
    """The typed operation an `orch ...` command is; None for any other orch command (it runs only in the
    card's terminal, after the person's Enter: ORCH-4903). Exact shapes only: no extra flags. Refused for a
    known operation with a value it does not take, and for a command that names who runs it."""
    rest = argv[1:]
    if len(rest) == 4 and rest[:2] == ["config", "set"] and rest[2] in CONFIG_OPS:
        key, value = rest[2], rest[3]
        rule = CONFIG_OPS[key]
        if "values" in rule and value not in rule["values"]:
            _refuse(f"{key} takes {' or '.join(rule['values'])}.")
        if "pattern" in rule and not rule["pattern"].fullmatch(value):
            _refuse(f"{key} does not take that value.")
        op = {"verb": "config.set", "key": key, "value": value}
        if "pattern" in rule:  # the value it had when asked: the undo is built from it, never typed
            op["before"] = None
        return op
    if rest == ["logins", "status"]:
        return {"verb": "logins.status"}
    if rest and _addon_row(root, rest[0], rest[1:]):
        return {"verb": "addon", "addon": rest[0], "args": rest[1:]}
    if not rest:
        _refuse("Give the whole orch command, e.g. orch config get workspace.agent.")
    if any(a.split("=", 1)[0] in ("--b", "--by") for a in rest):  # --b: argparse takes a short form too
        _refuse("Leave --by out: orch notes the person who runs it by itself.")
    return None


def command_in(root: Path, text: str) -> str | None:
    """The orch command a run card runs by a click, at the start of `text` (more words may follow it), or
    None. Only a typed operation counts: when _orch_op names none for a command, it is not one."""
    words = text.split()[:COMMAND_WORDS]
    for n in range(len(words), 1, -1):
        for tail in (".,;:!?)", ".,;:!?)\"'"):  # the sentence's own marks; a quote may be the command's
            command = " ".join(words[:n]).rstrip(tail)
            if "'" in command or any(c in _SHELL for c in command):
                continue
            with contextlib.suppress(Refused, ValueError):
                if _orch_op(shlex.split(command), root):
                    return command
    return None


def op_words(root: Path | None, op: dict) -> tuple[str, str | None]:
    """(what it changes, how to undo it) in orch's own words for a typed operation (an add-on's command: in
    the words of its manifest)."""
    if op["verb"] == "config.set":
        rule = CONFIG_OPS[op["key"]]
        if "values" in rule:
            other = "off" if op["value"] == "on" else "on"
            return rule[op["value"]], f"orch config set {op['key']} {other}"
        before = op.get("before")
        ok = isinstance(before, str) and rule["pattern"].fullmatch(before)
        return rule["set"].format(value=op["value"]), f"orch config set {op['key']} {before}" if ok else None
    if op["verb"] == "addon":
        found = _addon_row(root, op["addon"], op["args"])
        if found is None:
            _refuse("That add-on command cannot run from a card any more. Ask the helper to make it again.")
        row, slots = found

        def fill(text: str) -> str:
            return re.sub(r"\{([a-z][a-z0-9_]*)\}", lambda m: slots.get(m.group(1), m.group(0)), text)

        undo = row.get("undo") or []
        return fill(row["changes"]), (shlex.join(["orch", op["addon"], *map(fill, undo)]) if undo else None)
    return "Shows which logins work; nothing changes", None


def _current(root: Path, key: str) -> str | None:
    """The setting's value now, as `orch config get` says it (None when it cannot be read)."""
    with contextlib.suppress(Exception):
        r = subprocess.run(
            [*_orch_argv(), "config", "get", key, "--json"],
            cwd=root, env=_env(root), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
        )  # fmt: skip
        if r.returncode == 0:
            v = json.loads(r.stdout)
            v = v.get(key) if isinstance(v, dict) else v
            if isinstance(v, bool):
                return "on" if v else "off"
            if isinstance(v, str | int):
                return str(v)
    return None


def _win_under(entry: str, bases: list[str]) -> bool:
    """True when the Windows folder `entry` is one of `bases` or below one (case and slashes do not count)."""
    e = ntpath.normcase(ntpath.normpath(entry))
    for b in bases:
        b = ntpath.normcase(ntpath.normpath(b))
        if e == b or e.startswith(b.rstrip("\\") + "\\"):
            return True
    return False


def win_dirs(env, login: bool = False) -> tuple[str, ...]:
    """Windows' system folders for a card's program (ORCH-2984): Windows' own folders, and the folders on PATH
    below Program Files (an installer put them there; a normal user cannot change them). A sign-in program may
    also live where a tool installs itself for one user: PATH folders below AppData\\Local\\Programs, npm's
    folder and ~\\.local\\bin."""
    sysroot = env.get("SystemRoot") or env.get("SYSTEMROOT") or "C:\\Windows"
    out = [
        ntpath.join(sysroot, "System32"),
        sysroot,
        ntpath.join(sysroot, "System32", "WindowsPowerShell", "v1.0"),
    ]
    path = [
        p.strip().strip('"') for p in str(env.get("PATH") or env.get("Path") or "").split(";") if p.strip()
    ]
    keys = ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")
    programs = [env[k] for k in keys if env.get(k)]
    out += [p for p in path if _win_under(p, programs)]
    if login:
        local, roaming, home = env.get("LOCALAPPDATA"), env.get("APPDATA"), env.get("USERPROFILE")
        mine = [ntpath.join(local, "Programs")] if local else []
        out += [p for p in path if _win_under(p, mine)]
        out += [ntpath.join(roaming, "npm")] if roaming else []
        out += [ntpath.join(home, ".local", "bin")] if home else []
    return tuple(dict.fromkeys(out))


def safe_dirs(login: bool = False) -> tuple[str, ...]:
    """The folders a card's program is found in on this computer."""
    if os.name == "nt":
        return win_dirs(os.environ, login)
    return LOGIN_DIRS if login else SAFE_DIRS


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _resolve(root: Path, prog: str, dirs: tuple[str, ...] | None = None) -> str:
    """The absolute program a non-orch command runs, from the system folders only; Refused otherwise."""
    dirs = safe_dirs() if dirs is None else dirs
    if "/" in prog or (os.name == "nt" and "\\" in prog):
        cand = Path(prog)
        if not cand.is_absolute():
            _refuse("Give the program by name or by its full path, not a path inside a folder.")
        found = str(cand) if cand.is_file() and os.access(cand, os.X_OK) else None
    else:
        found = shutil.which(prog, path=os.pathsep.join(os.path.expanduser(d) for d in dirs))
    if not found:
        _refuse(f"{prog} is not installed in the system folders of this computer.")
    real = Path(os.path.realpath(found))
    bad = [root.resolve(), Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()]
    bad.append(Path("/private/tmp"))
    home = Path.home()
    bad += [home / ".orch-tool", home / ".orch-test", home / "orch-wt"]
    if any(_inside(real, b) for b in bad):
        _refuse(f"{prog} lives in a work or temp folder; a card runs only installed programs.")
    return str(real)


def _login(argv: list[str]) -> bool:
    """A sign-in orch knows, word for word. Extra arguments (a host, a registry, a tenant) make it a command
    orch did not check: it gets the copy-only card with that warning, never orch's own "Sign in again"."""
    return tuple(argv) in LOGINS


def parse(root: Path, command, changes=None, undo=None, *, login: bool = False) -> dict:
    """The card's spec for one command, or Refused with one plain line why."""
    if not isinstance(command, str) or not command.strip():
        _refuse("Give the one command to run.")
    command = command.strip()
    if len(command) > COMMAND_MAX:
        _refuse(f"A command on a card is at most {COMMAND_MAX} characters.")
    if _CONTROL.search(command):
        _refuse("The command has a hidden or control character.")
    if any(c in _SHELL for c in command):
        _refuse("One command only, no shell operators (; | & < > $ ` or backslash).")
    try:
        argv = shlex.split(command, posix=True)
    except ValueError:
        _refuse("The command's quotes do not close.")
    if not argv:
        _refuse("Give the one command to run.")
    prog = argv[0]
    if "=" in prog:
        _refuse("No settings before the command (like NAME=value cmd).")
    base = prog.rsplit("/", 1)[-1]
    spec: dict = {"v": POLICY, "command": command, "argv": argv, "cwd": str(root.resolve())}
    if login and not _login(argv):
        _refuse("--login is for a sign-in command such as gh auth login.")
    if _login(argv):  # orch's own words, never the helper's
        _line(changes, "changes"), _line(undo, "undo")
        spec.update({"class": "login", "exe": None, "changes": "Sign in again"})
        return spec
    if base.casefold() in ("orch", "orch.exe") and prog != "orch":
        _refuse("Run orch by its name: orch ...")
    if prog != "orch" and runs_orch(argv):
        _refuse("Run orch by its name: orch ...")  # not env orch ...: it would get Run once
    op = _orch_op(argv, root) if base == "orch" else None
    if op is not None:
        if "before" in op:
            op["before"] = _current(root, op["key"])
        words, undo_words = op_words(root, op)
        spec.update({"class": "orch", "exe": None, "op": op, "changes": words})
        if undo_words:
            spec["undo"] = undo_words
        return spec
    if not _other_op(argv):  # Copy, Run once (not for orch), Run in terminal: the person reads and runs it
        # the helper's own words (draft A, ORCH-3600: Changes and Undo lines); the card says orch did not
        # check this command (UNCHECKED), so they are the helper's word, never orch's
        spec.update({"class": "copy", "exe": None})
        for k, v in (("changes", _line(changes, "changes")), ("undo", _line(undo, "undo"))):
            if v:
                spec[k] = v
        return spec
    _line(changes, "changes"), _line(undo, "undo")  # orch writes the words for an allowed shape
    words, undo_words = other_words(argv)
    spec.update({"class": "other", "exe": _resolve(root, prog), "changes": words})
    if undo_words:
        spec["undo"] = undo_words
    return spec


def other_words(argv: list[str]) -> tuple[str, str | None]:
    """orch's own words for an allowed non-orch shape: what it changes and how to undo it."""
    if tuple(argv[:2]) == ("brew", "install"):
        names = argv[2:]
        return f"Installs {', '.join(names)} with Homebrew", "brew uninstall " + " ".join(names)
    if tuple(argv[:2]) == ("brew", "uninstall"):
        names = argv[2:]
        return f"Removes {', '.join(names)} (installed with Homebrew)", "brew install " + " ".join(names)
    if tuple(argv[:2]) == ("brew", "upgrade"):
        return f"Updates {', '.join(argv[2:])} to the newest version with Homebrew", None
    return "Runs " + " ".join(argv), None  # a shape a test adds (runcard.OTHER_OPS)


def _line(v, what: str) -> str | None:
    if v is None:
        return None
    if not isinstance(v, str) or _CONTROL.search(v):
        _refuse(f"--{what} is one plain line.")
    v = v.strip()
    if len(v) > 200:
        _refuse(f"--{what} is at most 200 characters.")
    return v or None


def check_spec(root: Path | None, spec) -> dict:
    """A stored spec, parsed again from its command text: it must come out exactly the same (policy, argv,
    program, folder, class, operation). Refused otherwise (an older card or a hand-edited ticket)."""
    if not isinstance(spec, dict) or spec.get("v") != POLICY or root is None:
        _refuse("This card was made under older rules. Ask the helper to make it again.")
    again = parse(root, spec.get("command"), spec.get("changes"), spec.get("undo"),
                  login=spec.get("class") == "login")  # fmt: skip
    op, op2 = spec.get("op"), again.get("op")
    if isinstance(op, dict) and isinstance(op2, dict) and "before" in op2:
        op2 = {**op2, "before": op.get("before")}  # the value it had when asked; checked through the words
        again = {**again, "op": op2}
        again["changes"], undo = op_words(root, op2)
        again.pop("undo", None)
        if undo:
            again["undo"] = undo
    keys = ("v", "command", "argv", "cwd", "class", "exe", "op", "changes", "undo")  # what runs and is shown
    if any(again.get(k) != spec.get(k) for k in keys) or set(spec) - {*keys}:
        _refuse("This card does not match its command any more. Ask the helper to make it again.")
    return spec


# ------------------------------------------------------------------ running


def _orch_argv() -> list[str]:
    """This orch, by absolute path (never the PATH a helper may have changed)."""
    return procs.orch_python_argv()  # -I -P: no orch.py of the workspace folder, no PYTHON* settings


def _env(root: Path) -> dict:
    """A small fixed environment: no helper marks, no loader or config overrides from the dashboard's env."""
    home = str(Path.home())
    env = {
        "PATH": os.pathsep.join(safe_dirs()),
        "HOME": home,
        "USER": os.environ.get("USER") or Path(home).name,
        "LOGNAME": os.environ.get("LOGNAME") or os.environ.get("USER") or Path(home).name,
        "LANG": os.environ.get("LANG") or "en_US.UTF-8",
        "ORCH_ROOT": str(root),
        "NO_COLOR": "1",
        "HOMEBREW_FORBID_PACKAGES_FROM_PATHS": "1",  # brew never loads a formula from a file path
        "TERM": "dumb",
    }
    for k in ("ORCH_HOME", "ORCH_HOME_STRICT", "TMPDIR"):  # where this orch keeps its own files
        if os.environ.get(k):
            env[k] = os.environ[k]
    env.update(userbus.user_bus_env())  # Linux: `systemctl --user` needs it (orch services on a card)
    return env


def _exec(argv: list[str], root: Path, timeout: float) -> tuple[int | None, str, float]:
    """Run without a shell, stdin closed, in its own process group (POSIX) or group (Windows). A reader thread
    keeps at most OUT_MAX bytes. Returns (exit code or None on a timeout, output, seconds)."""
    import threading

    t0 = time.monotonic()
    extra = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    p = subprocess.Popen(
        argv, cwd=root, env=_env(root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, **extra,
    )  # fmt: skip
    buf = bytearray()

    def read():
        with contextlib.suppress(OSError, ValueError):
            for chunk in iter(lambda: p.stdout.read(8192), b""):
                if len(buf) < OUT_MAX:
                    buf.extend(chunk[: OUT_MAX - len(buf)])

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    code = None
    try:
        code = p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        code = None
    finally:
        if code is None:
            _kill(p)
        reader.join(timeout=5)
        with contextlib.suppress(OSError):
            p.stdout.close()
    return code, bytes(buf).decode("utf-8", "replace"), time.monotonic() - t0


def _kill(p) -> None:
    """Stop the command and what it started (its process group on POSIX)."""
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        if os.name == "nt":
            p.kill()
        else:
            os.killpg(p.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        p.wait(timeout=5)


# a one-time sign-in link orch prints for the person (orch login --setup, --print-launch-url): helpers can
# read what is kept of a command's output, and must never sign in as the person (ORCH-4903)
_SIGNIN_LINK = re.compile(r"#(?:launch|setup|invite|reset)=[A-Za-z0-9_-]{8,}")


def masked(root: Path, text: str) -> str:
    """Lines that look like a secret or hold a sign-in link are hidden (secretscan); fail closed: on an error
    all of it is hidden."""
    from orch import secretscan

    text = text.replace("\r\n", "\n").replace("\r", "\n")  # one line numbering for the scan and the mask
    lines = text.split("\n")
    try:
        found = secretscan.find(text, root)
    except Exception:  # noqa: BLE001
        found = [{"kind": "keys-unreadable", "line": 1}]
    if any(f["kind"] == "keys-unreadable" for f in found):  # not compared with the saved keys: none shows
        return "(what it printed is hidden: orch could not check it for secrets)"
    bad = {f["line"] for f in found} | {i for i, ln in enumerate(lines, 1) if _SIGNIN_LINK.search(ln)}
    return "\n".join("(hidden: looks like a secret)" if i + 1 in bad else ln for i, ln in enumerate(lines))


def masked_output(root: Path, spec: dict, text: str) -> str:
    """What the card's command printed, `masked`. A command that holds a password may print it again without
    its name (`No entry for x`), where it looks like nothing: every line with a word of it is hidden."""
    text = masked(root, text)
    if masked(root, spec["command"]) == spec["command"]:
        return text
    parts = {p for w in spec["argv"][1:] for p in (w, *re.split(r"[=:@\s]+", w))}
    parts = {p for p in parts if len(p) >= SECRET_WORD_MIN and not p.startswith("-")}
    return "\n".join(
        "(hidden: repeats a word of the command)" if any(p in ln for p in parts) else ln
        for ln in text.split("\n")
    )


def _tail(text: str, n: int = TAIL_LINES) -> str:
    return "\n".join(text.rstrip("\n").splitlines()[-n:])


def _log(root: Path, row: dict) -> None:
    line = " ".join(row.get("argv") or [])
    if line and (hidden := masked(root, line)) != line:
        row = {**row, "argv": [hidden]}  # ORCH-4718: a card may hold a password, a log never does (R5.2)
    with contextlib.suppress(OSError):
        d = root / ".orch" / "logs"
        d.mkdir(parents=True, exist_ok=True)
        with (d / "card-runs.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


class _Lock:
    def __init__(self, root: Path, tid: str, qid: str):
        self.path = root / ".orch" / "tickets" / tid / f".run-{qid}.lock"

    def __enter__(self):
        with contextlib.suppress(OSError):
            if time.time() - self.path.stat().st_mtime > TIMEOUT + 60:  # left by a crash
                self.path.unlink()
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise Refused("It is running already. Wait for it to finish.") from None
        os.close(fd)
        return self

    def __exit__(self, *a):
        with contextlib.suppress(OSError):
            self.path.unlink()


def card_of(q) -> dict | None:
    card = q.get("card") if isinstance(q, dict) else None
    return card if isinstance(card, dict) and card.get("kind") == "run" else None


def phone_ok(q) -> bool:
    """The phone shows Run it now only for orch's own operations."""
    card = card_of(q)
    spec = card.get("run") if card else None
    return PHONE_RUN and isinstance(spec, dict) and spec.get("class") == "orch"


def run(
    root: Path,
    tid: str,
    qid: str,
    digest: str | None,
    *,
    by: str,
    person: bool,
    via: str = "cli",
    confirmed: bool = False,
    timeout: float = TIMEOUT,
    terminal: bool = False,
    starting=None,
    finished=None,
) -> dict:
    """Run a run card's command for the person and answer it. Returns {ok, exit, output, answered, ...}.
    A failure (exit not 0, a timeout, a setting that did not change) saves the attempt on the ticket and
    returns ok False; the card stays open. One run per card at a time: the lock covers the checks, the run
    and the answer (review.decide refuses another answer while it is held)."""
    from orch import tickets

    # starting(): right before the command (it raising means nothing ran); finished(attempt): right after it.
    attempt = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "by": by, "via": via, "ticket": tid,
               "question": qid}  # fmt: skip
    tickets.load(root, tid)  # a plain ticket id before the lock file is named after it
    with _Lock(root, tid, qid):
        try:
            spec = _checked(root, tid, qid, digest, by=by, person=person, via=via, confirmed=confirmed,
                            terminal=terminal)  # fmt: skip
        except Refused as e:
            _log(root, {**attempt, "refused": str(e)})
            raise
        attempt.update(digest=digest, argv=spec["argv"], cls=spec["class"])
        if spec["class"] == "login" and not terminal:
            return _start_signin(root, tid, qid, digest, spec, attempt)
        if terminal:  # checked above (ORCH-3600)
            return _start_signin(root, tid, qid, digest, spec, attempt, kind="cardrun")
        argv = [*_orch_argv(), *spec["argv"][1:], "--by", by] if spec["class"] == "orch" else [
            spec["exe"], *spec["argv"][1:]]  # fmt: skip
        if spec["class"] == "orch" and spec["op"]["verb"] == "config.set":
            attempt["was"] = _current(
                root, spec["op"]["key"]
            )  # ORCH-7039: Undo only puts back what really was
        if starting:
            starting()
        code, out, secs = _exec(argv, Path(spec["cwd"]), timeout)
        out = masked_output(root, spec, out)
        ok, reason = code == 0, None
        if code is None:
            reason = "timeout"
        elif code != 0:
            reason = "exit"
        elif spec["class"] == "orch" and spec["op"]["verb"] == "config.set":
            if _current(root, spec["op"]["key"]) != spec["op"]["value"]:
                ok, reason = False, "unchanged"
        why = error_words(reason, code, spec)
        tail = _tail(out)
        attempt.update(exit=code, secs=round(secs, 1), ok=ok, output=tail, reason=reason)
        if finished:
            finished(attempt)
        _log(root, attempt)
        with contextlib.suppress(Refused, OSError):
            tickets.note_history(root, tid, by, f"Ran the card's command ({'ok' if ok else 'failed'}): "
                                 f"{spec['command']}", via)  # fmt: skip
        if not ok:
            _save_attempt(root, tid, qid, attempt, why)
            return {"ok": False, "exit": code, "output": tail, "error": why, "answered": False}
        record_ran(root, tid, qid, digest, attempt, by, via)
    return {"ok": True, "exit": code, "output": tail, "answered": True}


def record_ran(root: Path, tid: str, qid: str, digest: str, attempt: dict, by: str, via: str) -> None:
    """Answer a card whose command ran and worked. Never runs anything."""
    from orch import tickets

    d = {
        "action": "approve", "picked": None, "allows": OK_LABEL, "changes": [], "words": {"text": ""},
        "pins": [], "replaces": None, "replaced_by": None, "summary": OK_LABEL,
        "ran": {"at": attempt["at"], "exit": attempt["exit"], "secs": attempt["secs"],
                "output": attempt["output"], "digest": digest,
                **({"was": attempt["was"]} if attempt.get("was") is not None else {})},
    }  # fmt: skip
    tickets.answer(root, tid, qid, OK_LABEL, by, via, expected_question_digest=digest, decision=d,
                   person=True, ran=True)  # fmt: skip
    _save_attempt(root, tid, qid, attempt, None)


def _undo_of(root: Path | None, q, *, ran_only: bool = True) -> dict | None:
    """The setting a card's click changes and the command that puts it back, or None when orch cannot take it
    back: only a setting orch itself set from this card, once. {argv, op, words, was}. ran_only=False: before
    the click, what its Undo would do."""
    card = card_of(q)
    spec = card.get("run") if card else None
    d = q.get("decision") if card else None
    ran = d.get("ran") if isinstance(d, dict) else None if ran_only else {}
    if (
        root is None
        or not isinstance(spec, dict)
        or spec.get("class") != "orch"
        or (spec.get("op") or {}).get("verb") != "config.set"
        or not spec.get("undo")
        or not isinstance(ran, dict)
        or ran.get("said")
        or ran.get("undone")
    ):
        return None
    with contextlib.suppress(Refused, ValueError):
        back = parse(root, spec["undo"])
        if (
            back["class"] == "orch"
            and back["op"]["verb"] == "config.set"
            and back["op"]["key"] == spec["op"]["key"]
            and (not ran_only or ran.get("was") == back["op"]["value"])
        ):
            return {
                "argv": back["argv"],
                "op": back["op"],
                "words": back["changes"],
                "was": spec["op"]["value"],
            }
    return None


def undo_words(root: Path | None, q, *, ran_only: bool = True) -> str | None:
    """What Undo on a run card does, in orch's words; None when there is no Undo (ORCH-7039), also when the
    setting was changed again since."""
    back = _undo_of(root, q, ran_only=ran_only)
    if back and ran_only and _current_seen(root, back["op"]["key"]) != back["was"]:
        return None
    return back["words"] if back else None


_SEEN: dict[tuple, str | None] = {}


def _current_seen(root: Path, key: str) -> str | None:
    """_current for a page that asks every few seconds: read again only after the settings file changed."""
    try:
        at = (root / ".orch" / "config.toml").stat().st_mtime_ns
    except OSError:
        at = 0
    k = (str(root), key, at)
    if k not in _SEEN:
        if len(_SEEN) > 200:
            _SEEN.clear()
        _SEEN[k] = _current(root, key)
    return _SEEN[k]


def undo_run(
    root: Path, tid: str, qid: str, digest: str | None, *, by: str, person: bool, via: str = "cli"
) -> dict:
    """Take back the setting a card's Run it now changed (ORCH-7039): the person's own click, once, and only
    while the setting still has the value that click gave it. Returns {ok, said | error}."""
    from orch import tickets

    tickets.load(root, tid)  # a plain ticket id before the lock file is named after it
    with _Lock(root, tid, qid):
        q = next((x for x in tickets.load(root, tid).get("questions") or [] if x.get("id") == qid), None)
        if not person or not by.startswith("human:"):
            _refuse(PERSON_REFUSAL)
        if q is None or digest is None or tickets.question_digest(q) != digest:
            _refuse(CHANGED)
        if ((q.get("decision") or {}).get("ran") or {}).get("undone"):
            _refuse("This was taken back already.")
        back = _undo_of(root, q)
        if back is None:
            _refuse("This cannot be taken back here.")
        if _current(root, back["op"]["key"]) != back["was"]:
            _refuse("The setting was changed again since. Look at it in Settings.")
        code, out, _ = _exec([*_orch_argv(), *back["argv"][1:], "--by", by], root.resolve(), TIMEOUT)
        ok = code == 0 and _current(root, back["op"]["key"]) == back["op"]["value"]
        at = datetime.now(UTC).isoformat(timespec="seconds")
        _log(root, {"at": at, "by": by, "via": via, "ticket": tid, "question": qid, "undo": back["argv"],
                    "exit": code, "ok": ok})  # fmt: skip
        if not ok:
            return {
                "ok": False,
                "error": "It was not taken back: " + (_tail(masked(root, out), 3) or "no answer") + ".",
            }
        said = f"Taken back: {back['words']}"

        def op(t):
            x = next(x for x in t["questions"] if x["id"] == qid)
            x["decision"]["ran"]["undone"] = {"at": tickets.now(), "by": by, "words": back["words"]}
            tickets.add_history(t, by, f"{said} ({qid})", via)

        tickets.apply_op(root, tid, op, by=by)
    return {"ok": True, "said": said}


def _checked(
    root: Path,
    tid: str,
    qid: str,
    digest,
    *,
    by: str,
    person: bool,
    via: str,
    confirmed: bool,
    terminal: bool = False,
) -> dict:
    """Every check before a run, read fresh under the lock. Returns the card's spec, or Refused."""
    from orch import tickets

    t = tickets.load(root, tid)
    q = next((x for x in t.get("questions") or [] if x.get("id") == qid), None)
    if q is None:
        _refuse(f"Ticket {tickets.called(t)} has no question {qid}.")
    tickets.refuse_if_taken_back(q)
    card = card_of(q)
    if card is None:
        _refuse("That card has no command to run.")
    if q.get("answer") is not None:
        _refuse(f"{qid} is answered already.")
    if not person or not by.startswith("human:"):
        _refuse(PERSON_REFUSAL)
    if digest is None or tickets.question_digest(q) != digest:
        _refuse(CHANGED)
    startnote.question_here(root, t["id"], q)  # ORCH-6680: before the command runs
    spec = check_spec(root, card.get("run"))
    if via == "phone" and not (PHONE_RUN and spec["class"] == "orch"):
        _refuse("The phone runs only orch's own commands. Run this one at your computer.")
    if spec["class"] == "login" and not terminal and (why := signin_blocked(root, spec)):
        _refuse(why)
    if spec["class"] == "copy" and not terminal:
        _refuse("This command runs in your own terminal: copy it and run it there.")
    if terminal and not own_terminal(root, spec):
        _refuse("Run in terminal is for a command orch did not check. Use Run it now.")
    if terminal and (why := cardrun_blocked(root)):
        _refuse(why)
    if spec["class"] == "other" and not confirmed:
        _refuse("This is not an orch command: confirm it first (it runs exactly as shown).")
    return spec


def running(root: Path, tid: str, qid: str) -> bool:
    """A Run it now of this card is under way (review.decide refuses another answer meanwhile)."""
    p = _Lock(root, tid, qid).path
    with contextlib.suppress(OSError):
        if time.time() - p.stat().st_mtime <= TIMEOUT + 60:
            return True
    from orch import runonce, tickets

    with contextlib.suppress(Exception):  # its command runs in its own terminal (ORCH-7015)
        now, _ = live_now(root, tickets.load(root, tid), qid)
        if now and now["state"] == "running":
            return True
    with contextlib.suppress(Exception):  # a Run once of this card (ORCH-3274) answers it when it ends
        return runonce.card_running(root, tid, qid)
    return False


def error_words(reason: str | None, code, spec: dict | None = None) -> str | None:
    """The card's error line, always built by orch from the reason code (never stored text)."""
    if reason == "timeout":
        return "It took longer than 2 minutes and was stopped. It may have run partly."
    if (
        reason == "exit" and isinstance(code, int) and code < 0
    ):  # stopped by a signal (Ctrl+C in the terminal)
        return "It was stopped before it finished. Nothing was marked as done."
    if reason == "exit":
        n = code if isinstance(code, int) else "?"
        return f"It ended with exit code {n}. Nothing was marked as done."
    if reason == "stopped":
        return "You stopped it before it finished. It may have run partly."
    if reason == "interrupted":
        return (
            "Its terminal closed before it finished, so the result is unknown. Check before you run it again."
        )
    if reason == "said":
        return "You said it did not work. The helper was told."
    if reason == "refused":
        return "The sign-in did not start in the terminal. Click Run it now again."
    if reason == "check":
        return "The sign-in ended, but its login check is not green. Nothing was marked as done."
    if reason == "cardrun-timeout":
        return "It took longer than 30 minutes and was stopped. It may have run partly."
    if reason == "signin-timeout":
        return "The sign-in took longer than 15 minutes and was stopped. Nothing was marked as done."
    if reason == "unchanged":
        key = ((spec or {}).get("op") or {}).get("key") or "the setting"
        return f"It ran, but {key} did not change. Nothing was marked as done."
    return None


def _save_attempt(root: Path, tid: str, qid: str, attempt: dict, why: str | None) -> None:
    """The last try per card, on the ticket beside the question (not in it: the card's digest stays what was
    shown) and outside the add-on data a helper may write with `orch ext set`. The error line is rebuilt from
    the reason code when it is shown."""
    from orch import tickets

    row = {k: attempt.get(k) for k in ("at", "by", "exit", "secs", "ok", "output", "reason")}

    def op(t):
        runs = t.get("run_attempts") if isinstance(t.get("run_attempts"), dict) else {}
        runs[qid] = row
        t["run_attempts"] = runs

    with contextlib.suppress(Refused, OSError, ValueError):
        tickets.apply_op(root, tid, op, by=attempt["by"])


# ------------------------------------------------------------------ sign-in in the Focus terminal (ORCH-865)


def login_check(root: Path, argv: list[str]) -> dict | None:
    """The login check of a sign-in command: the check that names it as its sign-in, else the check whose own
    command runs the same program (gh auth login -> the GitHub check, a helper tool's login -> its own check).
    None: orch cannot tell whether this sign-in worked, so the card keeps Copy only."""
    from orch import health

    if not argv or argv[0] == "orch":  # orch's own renew has its own Renew button
        return None
    try:
        found = [r for r in health.recipes(root) if r.get("kind", "login") == "login" and not r.get("script")]
    except Exception:  # noqa: BLE001  no checks readable: no terminal sign-in
        return None
    command = " ".join(argv)
    for r in found:
        if r.get("sign_in") == command:
            return r
    prog = Path(argv[0]).name
    return next((r for r in found if (r.get("command") or [None])[0] == prog), None)


def _tmux_here() -> bool:
    """A sign-in card can open its window in the Focus terminal. Not on Windows yet: the program is found
    there (ORCH-2984), but orch's terminal host has no second window for a sign-in, so Windows keeps Copy."""
    from orch import runs_live

    return os.name != "nt" and runs_live.tmux_bin() is not None


def signin_blocked(root: Path | None, spec: dict) -> str | None:
    """Why Run it now cannot open the terminal for this sign-in (one plain line), None when it can."""
    copy = "copy it and run it in your terminal."
    if root is None or spec.get("class") != "login":
        return "This is not a sign-in."
    if not _tmux_here():
        if os.name == "nt":
            return "On Windows a card cannot start a sign-in in the Focus terminal yet: " + copy
        return "No Focus terminal for a sign-in, because tmux is not installed: " + copy
    if login_check(root, spec["argv"]) is None:
        return "orch has no login check for this sign-in, so it cannot tell when it worked: " + copy
    return None  # typing in the terminal stays the person's own switch: the card offers it (ORCH-865)


def terminal_ok(root: Path | None, q) -> bool:
    """The card's Run it now opens the Focus terminal (a sign-in orch can check, on a computer that can), or
    its Run in terminal opens the card's own window there (a command orch did not check, ORCH-3600)."""
    card = card_of(q)
    spec = card.get("run") if card else None
    if not isinstance(spec, dict) or spec.get("class") not in ("login", "copy"):
        return False
    with contextlib.suppress(Exception):
        if spec["class"] == "copy":
            return cardrun_blocked(root) is None
        return signin_blocked(root, spec) is None
    return False


def own_terminal(root: Path | None, spec: dict) -> bool:
    """This command runs in the card's own terminal with Run in terminal: one orch did not check, or a sign-in
    orch has no login check for (ORCH-7015: it was typed into the plain terminal and the card never knew)."""
    if spec["class"] == "login":
        return login_check(root, spec["argv"]) is None
    return spec["class"] == "copy"


def run_here(root: Path | None, q) -> bool:
    """The card's Run in terminal opens a terminal of its own on this computer."""
    spec = (card_of(q) or {}).get("run")
    if not isinstance(spec, dict) or root is None or cardrun_blocked(root) is not None:
        return False
    with contextlib.suppress(Exception):
        return own_terminal(root, spec)
    return False


def _hash(nonce: str) -> str:
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


def _age(at) -> float:
    try:
        return time.time() - datetime.fromisoformat(str(at)).timestamp()
    except (TypeError, ValueError):
        return float("inf")


def login_now(t: dict, qid: str) -> dict | None:
    """The card's sign-in under way: {at, state, terminal} while the terminal starts it or it runs."""
    rows = t.get("run_attempts") if isinstance(t.get("run_attempts"), dict) else {}
    row = rows.get(qid) if isinstance(rows.get(qid), dict) else None
    if not row or row.get("state") not in ("starting", "waiting", "running"):
        return None
    limit = {"starting": SIGNIN_START, "waiting": CARDRUN_ENTER + 60}.get(
        row["state"], max(SIGNIN_TIMEOUT, CARDRUN_TIMEOUT) + 60
    )
    if _age(row.get("at" if row["state"] == "starting" else "started")) > limit:
        return None
    return {"at": row.get("at"), "state": row["state"], "terminal": row.get("terminal"),
            **({"use": row["use"]} if row.get("use") else {}),
            **({"started": row["started"]} if row.get("started") else {})}  # fmt: skip


def live_now(root: Path | None, t: dict, qid: str) -> tuple[dict | None, str | None]:
    """(the card's run under way, None), or (None, how it was cut off) when its row still says so but its
    terminal is gone (closed, or this computer restarted, ORCH-7015): "interrupted" when the command had
    started (nobody knows how it ended), "left" when it was still waiting for Enter (nothing ran)."""
    now = login_now(t, qid)
    if now is None or root is None or now["state"] == "starting" and _age(now["at"]) < 10:
        return now, None
    from orch import sessions

    try:
        if now.get("use"):  # its number may have another command by now
            there = sessions.command_terminal(Path(root), now["terminal"], now["use"])
        else:
            there = not now["terminal"] or sessions.shell_on(Path(root), now["terminal"])
    except Exception:  # noqa: BLE001 - the terminal host did not answer: as the ticket says
        there = True
    return (now, None) if there else (None, "interrupted" if now["state"] == "running" else "left")


class _Ended(BaseException):
    """The card's terminal is being ended (Stop, or the person closed it) while this runner works in it."""


@contextlib.contextmanager
def _told_to_end():
    """Inside: a hang-up or a request to stop raises _Ended once, so the command is stopped and the card says
    so (without it this runner would just be gone and the card would keep saying Running)."""
    names = [n for n in ("SIGHUP", "SIGTERM") if hasattr(signal, n) and os.name != "nt"]

    def end(*_):
        for n in names:
            signal.signal(getattr(signal, n), signal.SIG_IGN)
        raise _Ended

    prev = {n: signal.signal(getattr(signal, n), end) for n in names}
    try:
        yield
    finally:
        for n, was in prev.items():
            signal.signal(getattr(signal, n), was)


def _quiet(say):
    """say, for a terminal that may be gone already."""

    def quiet(text: str) -> None:
        with contextlib.suppress(OSError, ValueError):
            say(text)

    return quiet


def _still_open(root: Path, tid: str, qid: str) -> bool:
    """The card still waits for its answer (not answered elsewhere, not taken back)."""
    from orch import tickets

    try:
        q = next((x for x in tickets.load(root, tid).get("questions") or [] if x.get("id") == qid), None)
        if q is None or q.get("answer") is not None:
            return False
        tickets.refuse_if_taken_back(q)
    except Refused:
        return False
    except Exception:  # noqa: BLE001 - not read this time: asked again in a moment
        return True
    return True


def stop_run(root: Path, tid: str, qid: str, *, by: str, person: bool, wait: float = 3.0) -> dict:
    """Stop (or Cancel before Enter) on the card, ORCH-7015: Ctrl+C into the card's own terminal; a command
    that goes on after a few seconds is ended with its terminal. Never any other terminal."""
    from orch import runs_live, sessions, tickets

    if not person or not history.is_person_line(by):
        _refuse(PERSON_REFUSAL)
    with _Lock(root, tid, qid):  # never in the middle of a start
        now, _ = live_now(root, tickets.load(root, tid), qid)
        if now is None:
            return {"ok": True, "stopped": False}
        term, use = now.get("terminal"), now.get("use")
        if not sessions.command_terminal(root, term, use):
            _refuse("It runs in the plain terminal. Stop it there with Ctrl+C.")
        runs_live.tmux(root, "send-keys", "-t", runs_live.target(term), "C-c")
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if login_now(tickets.load(root, tid), qid) is None:
            return {"ok": True, "stopped": True}
        time.sleep(0.1)
    sessions.end_command(root, term, use, kill=True)

    def op(t):  # its runner was not up yet, so it never said so itself: nothing ran
        row = (t.get("run_attempts") or {}).get(qid) or {}
        if row.get("use") == use and row.get("state") in ("starting", "waiting"):
            row.update(state=None, reason="left")

    tickets.apply_op(root, tid, op, by=by)
    return {"ok": True, "stopped": True}


SAID_OK = "The person says it worked; orch did not see how it ended."
SAID_NO = "The person says the command did not work (orch did not see it run)."


def said(root: Path, tid: str, qid: str, digest: str | None, *, by: str, person: bool, worked: bool,
         via: str = "cli") -> dict:  # fmt: skip
    """The person says how the card's command went (ORCH-7015, owner's pick of 1 Jan 2027): for one orch did
    not see end, or that worked although it ended with an error. worked: the card is answered "I ran it",
    marked as the person's word; else it stays open, says so, and the helper hears it. Only the signed-in
    person."""
    from orch import runs_live, tickets

    with _Lock(root, tid, qid):
        t = tickets.load(root, tid)
        q = next((x for x in t.get("questions") or [] if x.get("id") == qid), None)
        if q is None or card_of(q) is None:
            _refuse("That card has no command to run.")
        tickets.refuse_if_taken_back(q)
        if q.get("answer") is not None:
            _refuse(f"{qid} is answered already.")
        if not person or not history.is_person_line(by):
            _refuse(PERSON_REFUSAL)
        if digest is None or tickets.question_digest(q) != digest:
            _refuse(CHANGED)
        if live_now(root, t, qid)[0]:
            _refuse("It is running now. Stop it first.")
        at = datetime.now(UTC).isoformat(timespec="seconds")
        _log(root, {"at": at, "by": by, "via": via, "ticket": tid, "question": qid, "said": worked})
        if not worked:
            row = {
                "at": at,
                "by": by,
                "ok": False,
                "exit": None,
                "output": "",
                "reason": "said",
                "state": None,
            }
            _set_row(root, tid, qid, row, by)
            with contextlib.suppress(Refused, OSError):
                tickets.note_history(root, tid, by, "Said the card's command did not work", via)
        else:
            d = {
                "action": "approve", "picked": None, "allows": OK_LABEL, "changes": [],
                "words": {"text": SAID_OK}, "pins": [], "replaces": None, "replaced_by": None,
                "summary": OK_LABEL, "ran": {"at": at, "exit": None, "said": True, "digest": digest},
            }  # fmt: skip
            tickets.answer(root, tid, qid, OK_LABEL, by, via, expected_question_digest=digest, decision=d,
                           person=True, ran=True)  # fmt: skip
    if not worked:
        cmd = (card_of(q).get("run") or {}).get("command") or ""
        with contextlib.suppress(Exception):  # no helper now: it reads it on the ticket at its next start
            runs_live.send(root, tid, by, f"{SAID_NO} The card stays open: {cmd}", "event")
    return {"ok": True, "answered": worked}


def _claims(root: Path) -> Path:
    from orch import home as orch_home

    d = orch_home.key_dir(Path(root)) / "runcard" / "signin"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _put_claim(root: Path, nonce: str, doc: dict) -> None:
    """Keep the click's claim (0600, named by the code's hash) in the guarded orch home; old ones go."""
    d = _claims(root)
    for f in d.iterdir():
        with contextlib.suppress(OSError):
            if time.time() - f.stat().st_mtime > SIGNIN_START:
                f.unlink()
    fd = os.open(d / f"{_hash(nonce)}.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(doc, f)


def _take_claim(root: Path, nonce: str) -> dict | None:
    """The click's claim for this code, used up (fresh or not); None when there is none or it is late."""
    if not isinstance(nonce, str) or not 20 <= len(nonce) <= 100:
        return None
    try:
        f = _claims(root) / f"{_hash(nonce)}.json"
        fresh = time.time() - f.stat().st_mtime <= SIGNIN_START
        doc = json.loads(f.read_text(encoding="utf-8"))
        f.unlink()
    except (OSError, ValueError, Refused):
        return None
    return doc if fresh and isinstance(doc, dict) else None


def _set_row(root: Path, tid: str, qid: str, row: dict | None, by: str, *, expect=None) -> None:
    """Write (or with None remove) the card's last-try row; expect(old row) may refuse in the same write."""
    from orch import tickets

    def op(t):
        runs = t.get("run_attempts") if isinstance(t.get("run_attempts"), dict) else {}
        if expect is not None:
            expect(runs.get(qid) if isinstance(runs.get(qid), dict) else None)
        if row is None:
            runs.pop(qid, None)
        else:
            runs[qid] = row
        t["run_attempts"] = runs

    tickets.apply_op(root, tid, op, by=by)


def _start_signin(
    root: Path, tid: str, qid: str, digest: str, spec: dict, attempt: dict, kind: str = "login"
) -> dict:
    """Open a terminal of its own (ORCH-7015) that runs `orch review signin` (a sign-in) or `orch review
    termrun` (a command orch did not check, kind "cardrun", ORCH-3600), no shell. It gets a one-time code in
    its environment; the ticket keeps only its hash, so only that window answers the card."""
    from orch import sessions, tickets

    by = attempt["by"]
    cardrun = kind == "cardrun"
    if live_now(root, tickets.load(root, tid), qid)[
        0
    ]:  # under the card's lock: one window per card at a time
        _refuse("It runs in the terminal already. Finish it there." if cardrun
                else "The sign-in runs in the terminal already. Finish it there.")  # fmt: skip
    if cardrun:
        check, exe = None, cardrun_exe(spec)
    else:
        check, exe = login_check(root, spec["argv"]), _login_exe(root, spec["argv"][0])
    nonce, use = secrets.token_urlsafe(24), secrets.token_hex(8)
    term = sessions.reserve_command(root, by, tid, use)
    # the proof of the click lives in the guarded orch home (never the ticket file a helper may write);
    # the ticket only says what the card shows
    claim = {"ticket": tid, "question": qid, "by": by, "digest": digest, "exe": exe,
             "real": cardrun_real(exe) if cardrun else None,
             "check": check["name"] if check else None, "kind": kind}  # fmt: skip
    row = {"at": attempt["at"], "by": by, "ok": None, "state": "starting", "terminal": term, "use": use}
    try:
        _put_claim(root, nonce, {**claim, "terminal": term, "use": use, "at": attempt["at"]})
        _set_row(root, tid, qid, row, by)
    except BaseException:
        _take_claim(root, nonce)
        sessions.end_command(root, term, use)
        raise
    env = ["-e", f"{CARDRUN_ENV if cardrun else 'ORCH_SIGNIN'}={nonce}", "-e", f"ORCH_ROOT={root}"]
    for k in ("ORCH_HOME", "ORCH_HOME_STRICT"):  # the same orch home as this orch
        if os.environ.get(k):
            env += ["-e", f"{k}={os.environ[k]}"]
    window = sessions.CARDRUN_WINDOW if cardrun else sessions.SIGNIN_WINDOW
    argv = [*_orch_argv(), "review", "termrun" if cardrun else "signin", tid, qid]
    started = sessions.start_command(root, term, window, spec["cwd"], env, argv)
    what = "the command" if cardrun else "the sign-in"
    if started is None:
        _take_claim(root, nonce)
        sessions.end_command(root, term, use, kill=True)
        with contextlib.suppress(Refused, OSError, ValueError):
            _set_row(root, tid, qid, None, by)
        _log(root, {**attempt, "refused": f"the terminal did not start {what}"})
        _refuse(f"The terminal could not start {what}. Copy the command and run it in your own terminal.")
    _log(root, {**attempt, "terminal": term, "check": claim["check"], "started": True})
    with contextlib.suppress(Refused, OSError):
        line = (
            "Opened the card's command in the terminal"
            if cardrun
            else "Started the card's sign-in in the terminal"
        )
        tickets.note_history(root, tid, by, f"{line}: {spec['command']}", attempt.get("via"))
    return {
        "ok": True,
        "exit": None,
        "output": "",
        "answered": False,
        "in_terminal": True,
        "terminal": term,
    }


def _login_exe(root: Path, prog: str) -> str:
    """The sign-in program by absolute path. Outside the system folders (a tool's own installer folder) it
    must belong to this user or root and neither it nor its folder may be writable by others."""
    exe = _resolve(root, prog, safe_dirs(login=True))
    if os.name == "nt" or any(_inside(Path(exe), Path(d)) for d in SAFE_DIRS):
        return exe
    for path in (Path(exe), Path(exe).parent):
        st = path.stat()
        if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o022:
            _refuse(f"{prog} can be changed by others on this computer; run it in your own terminal.")
    return exe


def _login_env(root: Path) -> dict:
    """The sign-in's environment: the small fixed one, a real terminal, the sign-in program's own folders."""
    env = _env(root)
    env.pop("NO_COLOR", None)
    env["PATH"] = os.pathsep.join(os.path.expanduser(d) for d in safe_dirs(login=True))
    env["TERM"] = os.environ.get("TERM") if os.environ.get("TERM", "dumb") != "dumb" else "xterm-256color"
    return env


def _stop_terminal_group(p) -> None:
    """A sign-in that took too long: stop it and what it started on this terminal (the window's process
    group; this runner lets the signal pass so it can still say how it went)."""
    if os.name != "nt":
        prev = signal.signal(signal.SIGTERM, lambda *_: None)
        try:
            with contextlib.suppress(OSError):
                os.killpg(os.getpgrp(), signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):
                p.wait(timeout=5)
        finally:
            signal.signal(signal.SIGTERM, prev)
    with contextlib.suppress(OSError):
        p.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        p.wait(timeout=5)


def _green(root: Path, name: str, exe: str | None = None) -> bool:
    """Run the login check now (and keep its result for the Logins page): True when it works. exe: the program
    that just signed in; its folder comes first on PATH, so the check asks that same program."""
    from orch import health

    if exe:
        os.environ["PATH"] = os.pathsep.join([str(Path(exe).parent), os.environ.get("PATH", "")])
    doc = health.check(root, only=name)
    row = next((x for x in doc.get("items") or [] if isinstance(x, dict) and x.get("name") == name), None)
    return bool(row) and row.get("state") in ("works", "soon")


def signin(root: Path, tid: str, qid: str, nonce: str | None, *, say=print,
           timeout: float = SIGNIN_TIMEOUT) -> int:  # fmt: skip
    """`orch review signin` in the terminal window Run it now opened: start the sign-in program on this
    terminal, wait for it, run its login check and answer the card "I ran it" for the person who clicked,
    only when the program ended with 0 and the check is green. Returns the exit code for the window
    (0 = answered)."""
    from orch import sessions

    term: list[tuple] = []
    try:
        return _signin(root, tid, qid, nonce, term, say=_quiet(say), timeout=timeout)
    finally:
        for x, use in term:
            sessions.end_command(root, x, use)


def _signin(root, tid, qid, nonce, term, *, say, timeout) -> int:
    from orch import runs_live, tickets

    started = datetime.now(UTC).isoformat(timespec="seconds")
    if not nonce:
        _refuse(PERSON_REFUSAL)
    tickets.load(root, tid)  # a plain ticket id
    # the code works once, only for the click that made it (this card), and only soon after it
    taken = _take_claim(root, nonce)
    if (
        not taken
        or taken.get("ticket") != tid
        or taken.get("question") != qid
        or taken.get("kind", "login") != "login"
    ):
        _refuse(PERSON_REFUSAL)
    term.append((str(taken.get("terminal") or ""), taken.get("use")))
    by = str(taken.get("by") or "")
    if not history.is_person_line(by):  # the claim orch wrote at the click: who clicked
        _refuse(PERSON_REFUSAL)
    row = {"at": taken.get("at"), "by": by, "ok": None, "state": "running", "terminal": taken.get("terminal"),
           "use": taken.get("use"), "started": started}  # fmt: skip
    _set_row(root, tid, qid, row, by)
    attempt = {"at": started, "by": by, "via": SIGNIN_VIA, "ticket": tid, "question": qid}

    def end(reason: str | None, code, secs: float, words: str) -> int:
        ok = reason is None
        done = {k: taken.get(k) for k in ("at", "by", "terminal", "check")}
        done.update(ok=ok, exit=code, secs=round(secs, 1), output=words, reason=reason, state=None)
        with contextlib.suppress(Refused, OSError, ValueError):
            _set_row(root, tid, qid, done, by)
        _log(root, {**attempt, "exit": code, "secs": round(secs, 1), "ok": ok, "reason": reason})
        return 0 if ok else 1

    try:
        q = next((x for x in tickets.load(root, tid).get("questions") or [] if x.get("id") == qid), None)
        if q is None or q.get("answer") is not None or card_of(q) is None:
            _refuse(f"{qid} is answered already or has no sign-in.")
        if tickets.question_digest(q) != taken.get("digest"):
            _refuse(CHANGED)
        spec = check_spec(root, card_of(q).get("run"))
        if spec["class"] != "login":
            _refuse("That card is not a sign-in.")
        exe = _login_exe(root, spec["argv"][0])
        if exe != taken.get("exe"):
            _refuse("The sign-in program changed since you clicked. Click Run it now again.")
    except Refused as e:
        say(f"orch: {e}")
        end("refused", None, 0.0, str(e))
        raise
    say(f"orch: starting the sign-in: {spec['command']}")
    say(f"orch: in {spec['cwd']}. The card answers itself once you are signed in.\n")
    t0 = time.monotonic()
    prev = (
        signal.signal(signal.SIGINT, lambda *_: None) if os.name != "nt" else None
    )  # Ctrl+C is the program's
    try:
        p = subprocess.Popen([exe, *spec["argv"][1:]], cwd=spec["cwd"], env=_login_env(root))  # this terminal
        try:
            with _told_to_end():
                code = p.wait(timeout=timeout)
        except _Ended:
            _stop_terminal_group(p)
            return end("stopped", None, time.monotonic() - t0, "")
        except subprocess.TimeoutExpired:
            code = None
            _stop_terminal_group(p)
    except OSError as e:
        say(f"\norch: the sign-in program did not start: {e.strerror or e}")
        return end("exit", None, time.monotonic() - t0, "The sign-in program did not start.")
    finally:
        if prev is not None:
            signal.signal(signal.SIGINT, prev)
    secs = time.monotonic() - t0
    if code is None:
        say("\norch: " + error_words("signin-timeout", None))
        rc = end("signin-timeout", None, secs, "")
    elif code != 0:
        say("\norch: " + error_words("exit", code))
        rc = end("exit", code, secs, "")
    elif not _green(root, taken["check"], exe):
        say("\norch: " + error_words("check", 0))
        rc = end("check", 0, secs, "")
    else:
        words = f"Signed in; the {taken['check']} login check is green."
        d = {
            "action": "approve", "picked": None, "allows": OK_LABEL, "changes": [], "words": {"text": ""},
            "pins": [], "replaces": None, "replaced_by": None, "summary": OK_LABEL,
            "ran": {"at": started, "exit": 0, "secs": round(secs, 1), "output": words,
                    "digest": taken.get("digest"), "check": taken["check"]},
        }  # fmt: skip
        try:
            tickets.answer(root, tid, qid, OK_LABEL, by, SIGNIN_VIA,
                           expected_question_digest=taken.get("digest"),
                           decision=d, person=True, ran=True)  # fmt: skip
        except Refused as e:
            say(f"\norch: signed in, but the card could not be answered: {e}")
            return end("refused", 0, secs, str(e))
        rc = end(None, 0, secs, words)
        with contextlib.suppress(Refused, OSError):
            tickets.note_history(root, tid, by, f"Signed in from the card in the terminal: {spec['command']}",
                                 SIGNIN_VIA)  # fmt: skip
        with contextlib.suppress(Refused, KeyError, StopIteration, OSError):
            q = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid)
            runs_live.pass_answer(root, tid, q, by)  # the stored question: it names who asked (ORCH-5659)
        say("\norch: " + words + " The card is answered.")
    return rc


# ------------------------------------------------------------------ the card's terminal (ORCH-3600)
# Owner picked draft A (ORCH-3255 / ORCH-3455, 9 Dec): a card with a command orch did not check shows a
# terminal on the page with the command typed, in the workspace folder. The person's click (the one-time
# person grant and the card's digest, as Run it now) opens a window of the plain terminal that runs `orch
# review termrun` (no shell): it shows the command and waits for the person's Enter there, then runs
# exactly the card's argument list on this terminal (a real terminal, so a password prompt works). Exit 0
# answers the card "I ran it" with the last lines and keeps what it printed (secret-looking lines hidden,
# never what the person typed) as a file on the ticket; anything else leaves the card open with the output.
# The phone, a helper, a script or the Reviewer never start it.

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]")


def cardrun_blocked(root: Path | None) -> str | None:
    """Why a card's command cannot open in the page's terminal here (one plain line), None when it can."""
    if root is None:
        return "No workspace."
    if os.name == "nt":
        return (
            "On Windows a card cannot run a command in the terminal yet: copy it and run it in your terminal."
        )
    if not _tmux_here():
        return "No terminal on this page, because tmux is not installed: copy it and run it in your terminal."
    return None


def cardrun_exe(spec: dict) -> str:
    """The program the card's command starts, by absolute path: a path is taken in the card's folder, a name
    is looked up in the system and tool folders (never the PATH a helper may have changed). A shortcut stays a
    shortcut (ORCH-6976: a tool's own python started by what it points to loses its packages); it and where
    it leads (cardrun_real) are bound at the click and checked again in the window. orch itself is always this
    orch (cardrun_argv), never one found in a folder."""
    from orch import runonce

    if is_orch(spec["argv"]):
        return procs.SELF
    prog = str(spec["argv"][0])
    if "/" in prog:
        cand = Path(os.path.expanduser(prog))
        if not cand.is_absolute():
            cand = Path(spec["cwd"]) / cand
        found = str(cand) if cand.is_file() and os.access(cand, os.X_OK) else None
    else:
        found = shutil.which(prog, path=os.pathsep.join(runonce._path_dirs()))  # noqa: SLF001
    if not found:
        _refuse(f"{prog} was not found on this computer. Copy the command and run it in your own terminal.")
    return found if os.path.isabs(found) else os.path.abspath(found)


def cardrun_real(exe: str) -> str:
    """The file a card's program leads to: a shortcut pointed elsewhere after the click does not run."""
    return os.path.realpath(exe)


def cardrun_argv(spec: dict, exe: str) -> list[str]:
    """What the card's window starts: the program bound at the click, or this orch for an orch command."""
    return [*(_orch_argv() if is_orch(spec["argv"]) else [exe]), *spec["argv"][1:]]


def plain_output(text: str) -> str:
    """What a terminal program printed, as plain text: colours and terminal codes out, a line redrawn with a
    carriage return kept as it ended."""
    text = _ANSI.sub("", text).replace("\r\n", "\n")
    text = "\n".join(line.rsplit("\r", 1)[-1] for line in text.split("\n"))
    return "".join(c for c in text if c in "\n\t" or c >= " ")


def _cardrun_env(root: Path) -> dict:
    """The command's environment: orch's small fixed one with the tool folders on PATH, a real terminal."""
    from orch import runonce

    env = runonce.job_env(root)
    env.pop("NO_COLOR", None)
    env["TERM"] = os.environ.get("TERM") if os.environ.get("TERM", "dumb") != "dumb" else "xterm-256color"
    return env


def _pty_run(argv: list[str], cwd: str, env: dict, timeout: float) -> tuple[int | None, bytes]:
    """Run argv on a new pseudo terminal joined to this one: what it prints shows here and is kept (at most
    CARDRUN_SAVE_MAX bytes, the rest still read), the keys typed here go to it (never kept). It gets its own
    session; at the timeout its process group is stopped. Returns (exit code, or a negative signal number,
    or None on a timeout; the bytes it printed)."""
    import fcntl
    import pty
    import select
    import struct
    import termios
    import tty

    pid, fd = pty.fork()
    if pid == 0:  # the child: its own session on the new terminal
        try:
            os.chdir(cwd)
            os.execve(argv[0], argv, env)
        finally:
            os._exit(127)
    buf = bytearray()
    tty_in = os.isatty(0)
    old = termios.tcgetattr(0) if tty_in else None

    def fit(
        *_,
    ):  # this window's size to the command's terminal, now and after every change (the page sizes it)
        with contextlib.suppress(OSError):
            if tty_in:
                fcntl.ioctl(
                    fd,
                    termios.TIOCSWINSZ,
                    fcntl.ioctl(0, termios.TIOCGWINSZ, struct.pack("HHHH", 0, 0, 0, 0)),
                )

    fit()
    winch = signal.signal(signal.SIGWINCH, fit) if hasattr(signal, "SIGWINCH") else None
    end = time.monotonic() + timeout
    code: int | None = None
    reaped = False

    def stop() -> None:  # posix-only: _pty_run runs only where cardrun_blocked let it (no Windows)
        nonlocal reaped
        with contextlib.suppress(OSError):
            os.killpg(pid, signal.SIGTERM)
        for _ in range(20):
            with contextlib.suppress(ChildProcessError):
                if os.waitpid(pid, os.WNOHANG)[0]:
                    reaped = True
                    return
            time.sleep(0.1)
        with contextlib.suppress(OSError):
            os.killpg(pid, signal.SIGKILL)
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)
        reaped = True

    open_out = True
    typed = bytearray()  # keys sent and not yet seen echoed: never kept in the saved output
    try:
        if tty_in:
            tty.setraw(0)  # every key (Ctrl+C too) goes to the command's terminal
        while True:
            if time.monotonic() > end:
                stop()
                return None, bytes(buf)
            if not open_out:  # its terminal closed: wait for its end, still within the time it has
                with contextlib.suppress(ChildProcessError):
                    done, status = os.waitpid(pid, os.WNOHANG)
                    if done:
                        reaped = True
                        code = os.waitstatus_to_exitcode(status)
                        break
                time.sleep(0.1)
                continue
            try:
                ready, _, _ = select.select([fd, 0] if tty_in else [fd], [], [], 0.2)
            except InterruptedError:  # a size change
                continue
            if fd in ready:
                try:
                    data = os.read(fd, 8192)
                except OSError:
                    data = b""
                if not data:
                    open_out = False
                    continue
                with contextlib.suppress(OSError):  # the terminal is gone: its hang-up ends this in a moment
                    os.write(1, data)
                keep = _unecho(data, typed)
                if len(buf) < CARDRUN_SAVE_MAX:
                    buf.extend(keep[: CARDRUN_SAVE_MAX - len(buf)])
            if 0 in ready:
                with contextlib.suppress(OSError):
                    data = os.read(0, 1024)
                    if data:
                        os.write(fd, data)
                        typed.extend(data.replace(b"\r", b"\r\n"))  # what the terminal echoes back
                        del typed[:-4096]
    finally:
        if not reaped:  # left early (an error, this runner stopped): the command does not run on alone
            stop()
        if winch is not None:
            signal.signal(signal.SIGWINCH, winch)
        if old is not None:
            # Stop closed this terminal: Linux refuses (no OSError), and the card must still hear the end
            with contextlib.suppress(termios.error):
                termios.tcsetattr(0, termios.TCSAFLUSH, old)
        with contextlib.suppress(OSError):
            os.close(fd)
    return code, bytes(buf)


def _unecho(data: bytes, typed: bytearray) -> bytes:
    """The output without the echo of what the person typed: when the output goes on with exactly the keys
    sent (the terminal echoes them), that part is left out of what is kept; the screen still shows it. Output
    that is not the echo (echo off, a password prompt) forgets the keys, so nothing else is cut."""
    n = 0
    while n < min(len(data), len(typed)) and data[n] == typed[n]:
        n += 1
    if n:
        del typed[:n]
        return data[n:]
    typed.clear()
    return data


def _enter(ask) -> bool:
    """Show the command and wait for the person's Enter on this terminal. True: run it."""
    import termios

    with contextlib.suppress(OSError, termios.error):
        if os.isatty(0):
            termios.tcflush(0, termios.TCIFLUSH)  # keys typed before the prompt never start it
    try:
        line = ask()
    except (EOFError, KeyboardInterrupt):
        return False
    return line is not None and line.strip() == ""


def enter_prompt(head: str, command: str, still=None):
    """The window's prompt (ORCH-3600, also the chat's Run here, ORCH-4307): the folder line and the command,
    drawn again after every size change (the page sizes this window to its box, a phone too); waits for the
    person's line at most CARDRUN_ENTER seconds, and only while still() says so (asked every 2 seconds).
    Returns the ask callable _enter wants."""

    def ask():
        import select

        def show(*_):
            clear = "\x1b[H\x1b[2J\x1b[3J"  # the screen and what scrolled off: one copy of the lines
            sys.stdout.write(clear + head.replace("\n", "\r\n") + f"\r\n$ {command} ")
            sys.stdout.flush()

        prev = signal.signal(signal.SIGWINCH, show) if hasattr(signal, "SIGWINCH") else None
        try:
            show()
            end = time.monotonic() + CARDRUN_ENTER
            while True:  # select wakes on a size change too (EINTR); then it waits on
                left = end - time.monotonic()
                if left <= 0 or (still is not None and not still()):
                    raise EOFError  # nobody pressed Enter, or the card is gone: nothing ran
                with contextlib.suppress(InterruptedError):
                    if select.select([sys.stdin], [], [], min(left, 2) if still else left)[0]:
                        return sys.stdin.readline() or None
        finally:
            if prev is not None:
                signal.signal(signal.SIGWINCH, prev)

    return ask


def termrun(root: Path, tid: str, qid: str, nonce: str | None, *, say=print, ask=None,
            timeout: float = CARDRUN_TIMEOUT, run_argv=None) -> int:  # fmt: skip
    """`orch review termrun` in the window the card's Run in terminal opened (ORCH-3600): check the click's
    claim and the card again, show the command, wait for Enter, run it here and answer the card "I ran it" for
    the person who clicked when it ended with exit 0. Returns the exit code for the window (0 = answered)."""
    from orch import sessions

    term: list[tuple] = []
    try:
        return _termrun(
            root, tid, qid, nonce, term, say=_quiet(say), ask=ask, timeout=timeout, run_argv=run_argv
        )
    finally:
        for x, use in term:
            sessions.end_command(root, x, use)


def _termrun(root, tid, qid, nonce, term, *, say, ask, timeout, run_argv) -> int:
    from orch import runs_live, tickets

    opened = datetime.now(UTC).isoformat(timespec="seconds")
    if not nonce:
        _refuse(PERSON_REFUSAL)
    tickets.load(root, tid)  # a plain ticket id
    taken = _take_claim(root, nonce)
    if (
        not taken
        or taken.get("ticket") != tid
        or taken.get("question") != qid
        or taken.get("kind") != "cardrun"
    ):
        _refuse(PERSON_REFUSAL)
    term.append((str(taken.get("terminal") or ""), taken.get("use")))
    by = str(taken.get("by") or "")
    if not history.is_person_line(by):
        _refuse(PERSON_REFUSAL)
    base = {"at": taken.get("at"), "by": by, "ok": None, "terminal": taken.get("terminal"),
            "use": taken.get("use"), "started": opened}  # fmt: skip
    attempt = {"at": opened, "by": by, "via": SIGNIN_VIA, "ticket": tid, "question": qid, "cls": "copy"}

    def card() -> dict:
        q = next((x for x in tickets.load(root, tid).get("questions") or [] if x.get("id") == qid), None)
        if q is None or q.get("answer") is not None or card_of(q) is None:
            _refuse(f"{qid} is answered already or has no command.")
        if tickets.question_digest(q) != taken.get("digest"):
            _refuse(CHANGED)
        spec = check_spec(root, card_of(q).get("run"))
        if not own_terminal(root, spec):
            _refuse("That card's command is not one to run in the terminal.")
        exe = cardrun_exe(spec)
        if exe != taken.get("exe") or cardrun_real(exe) != taken.get("real"):
            _refuse("The program changed since you clicked. Click Run in terminal again.")
        return spec

    def end(reason: str | None, code, secs: float, tail: str) -> int:
        ok = reason is None
        done = {**base, "ok": ok, "exit": code, "secs": round(secs, 1), "output": tail, "reason": reason,
                "state": None}  # fmt: skip
        with contextlib.suppress(Refused, OSError, ValueError):
            _set_row(root, tid, qid, done, by)
        _log(root, {**attempt, "exit": code, "secs": round(secs, 1), "ok": ok, "reason": reason})
        return 0 if ok else 1

    try:
        spec = card()
    except Refused as e:
        say(f"orch: {e}")
        end("refused", None, 0.0, str(e))
        raise
    _set_row(root, tid, qid, {**base, "state": "waiting"}, by)
    head = f"orch: {spec['cwd']}\norch: press Enter to run it, or Ctrl+C to leave it.\n"
    if ask is None:
        ask = enter_prompt(head, spec["command"], lambda: _still_open(root, tid, qid))
    else:
        say(head)
    try:
        with _told_to_end():
            go = _enter(ask)
    except _Ended:
        go = False
    if not go:
        with contextlib.suppress(Refused, OSError, ValueError):
            # nothing ran: the card is as it was and says so
            _set_row(root, tid, qid, {**base, "state": None, "reason": "left"}, by)
        _log(root, {**attempt, "reason": "left", "ok": None})
        say("\norch: not run. The card stays open.")
        return 1
    try:
        spec = card()  # the card again right before it runs (it may have changed or been answered meanwhile)
    except Refused as e:
        say(f"orch: {e}")
        return end("refused", None, 0.0, str(e))
    exe = taken["exe"]
    base["started"] = datetime.now(UTC).isoformat(timespec="seconds")  # its time counts from here on
    _set_row(root, tid, qid, {**base, "state": "running"}, by)
    with contextlib.suppress(Refused, OSError):
        tickets.note_history(root, tid, by, f"Started the card's command in the terminal: {spec['command']}",
                             SIGNIN_VIA)  # fmt: skip
    t0 = time.monotonic()
    try:
        with _told_to_end():
            code, raw = (run_argv or _pty_run)(
                cardrun_argv(spec, exe), spec["cwd"], _cardrun_env(root), timeout
            )
    except _Ended:
        return end("stopped", None, time.monotonic() - t0, "")
    except OSError as e:
        say(f"\norch: it did not start: {e.strerror or e}")
        return end("exit", None, time.monotonic() - t0, "")
    secs = time.monotonic() - t0
    text = masked_output(root, spec, plain_output(raw.decode("utf-8", "replace")))
    tail = _tail(text)
    if code is None:
        say("\norch: " + error_words("cardrun-timeout", None))
        rc = end("cardrun-timeout", None, secs, tail)
    elif code != 0:
        why = "stopped" if code in (-signal.SIGINT, -signal.SIGTERM, 128 + signal.SIGINT) else "exit"
        rc = end(why, code, secs, tail)
        say("\norch: " + error_words(why, code))
    else:
        saved = None
        with contextlib.suppress(Refused, OSError, ValueError):
            head = f"$ {spec['command']}\n# in {spec['cwd']}, exit 0, {round(secs, 1)} s, run by {by}\n\n"
            # ORCH-4804: the command may hold a password (ORCH-4718), a file of the ticket never does (R5.2)
            data = masked(root, head + text).encode("utf-8")
            saved = tickets.attach(root, tid, f"card-run-{qid}.txt", data, by).get("name")
        d = {
            "action": "approve", "picked": None, "allows": OK_LABEL, "changes": [], "words": {"text": ""},
            "pins": [], "replaces": None, "replaced_by": None, "summary": OK_LABEL,
            "ran": {"at": opened, "exit": 0, "secs": round(secs, 1), "output": tail,
                    "digest": taken.get("digest"), **({"file": saved} if saved else {})},
        }  # fmt: skip
        try:
            tickets.answer(root, tid, qid, OK_LABEL, by, SIGNIN_VIA,
                           expected_question_digest=taken.get("digest"), decision=d, person=True,
                           ran=True)  # fmt: skip
        except Refused as e:
            say(f"\norch: it ran, but the card could not be answered: {e}")
            return end("refused", 0, secs, tail)
        rc = end(None, 0, secs, tail)
        with contextlib.suppress(Refused, KeyError, StopIteration, OSError):
            q = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid)
            runs_live.pass_answer(root, tid, q, by)  # the stored question: it names who asked (ORCH-5659)
        say("\norch: it ended well. The card is answered; what it printed is saved on the ticket.")
    return rc
