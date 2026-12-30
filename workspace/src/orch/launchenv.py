"""What a restarted background service gets for its environment (`orch update`).

Nothing the service recorded is replayed: the record sits in a file that any process of this user can write,
so replaying it would let such a process choose what the restarted service runs with. The restart starts the
service with the CALLER's environment plus exactly three overrides that come from the system, not a record:

  HOME      the current user's home from the password database (a test or sandbox HOME must not decide
            where the agent login is looked for); except in a test install (ORCH_HOME_STRICT), where the
            caller's test HOME stays, so a restarted test dashboard never sees or writes the real home's files
  ORCH_HOME the orch folder in use now
  ORCH_ROOT the verified workspace folder (set by services._call)

The record holds only HOME and PATH as they were at start, and only as information: when it differs from what
the restart uses, one line says so. Anything else in that file is ignored, and names that change what code a
process loads (LD_*, PYTHON*, ...) are refused outright.

Every add-on start (also a restart) then loses what a terminal app put in: its variables and its PATH folders
(service_env below, ORCH-3317)."""

from __future__ import annotations

import os
import re
from pathlib import Path

INFO_NAMES = ("HOME", "PATH")  # all that is recorded, for the "started with a different HOME/PATH" line
DENY = re.compile(r"^(LD_|DYLD_|PYTHON|NODE_|GIT_|PERL5|RUBY)|^(BASH_ENV|ENV)$")
MAX = 4096


def denied(name: str) -> bool:
    """Variables that change what code a process loads: never set from a record."""
    return bool(DENY.match(name))


def capture(env: dict[str, str] | None = None) -> dict[str, str]:
    """The informational record of a start: HOME and PATH as the service got them."""
    src = os.environ if env is None else env
    return {
        k: v
        for k, v in src.items()
        if k in INFO_NAMES and isinstance(v, str) and len(v) <= MAX and "\0" not in v
    }


def clean(rec: object) -> dict[str, str]:
    """A recorded env read back from disk: only HOME and PATH as plain strings."""
    if not isinstance(rec, dict):
        return {}
    return {
        k: v
        for k, v in rec.items()
        if k in INFO_NAMES and isinstance(v, str) and len(v) <= MAX and "\0" not in v and not denied(k)
    }


def user_home() -> Path | None:
    """The current uid's home from the password database; None when it cannot be told (Windows, no entry)."""
    if os.name == "nt":
        return None
    try:
        import pwd

        home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, OSError):
        return None
    return home if home.is_absolute() and home.is_dir() else None


def strict() -> bool:
    """A test install: ORCH_HOME_STRICT (anything but empty or 0), the same test as orch.addons.home()."""
    return os.environ.get("ORCH_HOME_STRICT", "") not in ("", "0")


def overrides(orch_home: Path) -> tuple[dict[str, str], list[str]]:
    """(variables to set over the caller's environment, notes). HOME is left as the caller's in a test install
    (ORCH_HOME_STRICT) and when the system cannot tell the user's home (then a note says so)."""
    out, notes = {"ORCH_HOME": str(orch_home)}, []
    if strict():
        return out, notes
    home = user_home()
    if home is not None:
        out["HOME"] = str(home)
    elif os.name != "nt":
        notes.append("could not read this user's home folder; kept this terminal's HOME")
    return out, notes


def apply(base: dict[str, str], over: dict[str, str]) -> dict[str, str]:
    """The caller's environment with the overrides on top (nothing else changes)."""
    return {**base, **over}


def home_said(over: dict[str, str], used: dict[str, str]) -> str:
    """Which HOME a restart used, for the line a person reads: the path and where it came from."""
    where = "this user's home folder" if "HOME" in over else "this terminal's"
    return f"HOME {used.get('HOME', '(not set)')} ({where})"


TMUX_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")  # where a person's tmux sits on a Mac (Homebrew) or Linux
NO_PERSON_DIRS = "ORCH_NO_PERSON_DIRS"


def person_dirs(dirs: tuple[str, ...]) -> tuple[str, ...]:
    """The fixed folders outside PATH that orch also looks in for a person's programs (tmux, an agent tool,
    Homebrew): `dirs` as given, on every install. The one place a test run can empty them: with
    ORCH_NO_PERSON_DIRS set there are none, so "this computer has no tmux / no such tool" is true for a test
    whose PATH leaves them out, also on a developer's Mac where Homebrew has both (ORCH-3161). It can only
    take folders away, never name one."""
    return () if os.environ.get(NO_PERSON_DIRS) else tuple(dirs)


def with_tmux(env: dict[str, str], dirs: tuple[str, ...] | None = None) -> dict[str, str]:
    """The environment of a background service, with the folder of an installed tmux at the END of PATH when
    PATH does not lead to one. A service started with a short PATH (at login, by an update that ran in the
    background) found no tmux although it is installed: every helper it started then worked in the background,
    with no screen to watch, and the page never said why (report r-1127-1221-t_7eoocm, ORCH-2367). The folder
    goes last, so it never changes which program any other name means. Nothing changes on Windows (no tmux),
    or when PATH already leads to tmux."""
    if os.name == "nt":
        return env
    parts = [p for p in (env.get("PATH") or "").split(os.pathsep) if p]

    def has(folder: str) -> bool:
        cand = os.path.join(folder, "tmux")
        return os.path.isfile(cand) and os.access(cand, os.X_OK)

    if any(has(p) for p in parts):
        return env
    for d in person_dirs(TMUX_DIRS) if dirs is None else dirs:
        if d not in parts and has(d):
            return {**env, "PATH": os.pathsep.join([*parts, d])}
    return env


def differs(recorded: object, used: dict[str, str]) -> list[str]:
    """Which of HOME/PATH the service was started with differ from what the restart uses."""
    rec = clean(recorded)
    return [k for k in INFO_NAMES if k in rec and used.get(k) != rec[k]]


# ---- an add-on never depends on the terminal that started it (report r-1206-1524-t_n7ktu3, ORCH-3317) ------
# `orch start` from a terminal app passed that terminal's whole environment to every add-on, and from there
# to every helper run. A terminal that puts its own wrappers first on PATH (cmux: a shim of the agent program
# that adds its own hooks and tools) then decided which agent program the helpers ran, and its variables
# marked the add-ons as its own. An add-on now starts without the terminal's variables and with a PATH
# without its folders. The person's own variables (an agent's settings folder, a proxy) stay: a helper keeps
# its login and settings.

# Variables a terminal app sets for the programs it runs: never passed on.
TERMINAL_VARS = re.compile(
    r"^(CMUX_|TERM_PROGRAM|TERM_SESSION_ID$|ITERM_|KITTY_|WEZTERM_|GHOSTTY_|ALACRITTY_|WARP_|"
    r"__CFBundleIdentifier$|COLORTERM$)"
)
# Terminal apps whose own folders (inside their app bundle on a Mac) never belong on a helper's PATH.
TERMINAL_APPS = frozenset(
    {
        "cmux",
        "ghostty",
        "iterm",
        "iterm2",
        "wezterm",
        "kitty",
        "alacritty",
        "warp",
        "terminal",
        "tabby",
        "hyper",
    }
)
_APP = re.compile(r"/([^/]+)\.app/Contents(/|$)")
# Folders orch adds at the end of a service's PATH (when they exist): where Homebrew, a system install and
# the system put programs.
SYSTEM_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
PERSON_SYSTEM_DIRS = ("/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin")


def terminal_dir(folder: str) -> bool:
    """A folder that belongs to a terminal app, not to the person: inside a terminal's app bundle
    (/Applications/cmux.app/Contents/..., also its ZDOTDIR shell setup there), or cmux's per-tab folder of
    program shims (cmux-cli-shims)."""
    f = folder.replace("\\", "/")
    m = _APP.search(f)
    if m and m.group(1).lower().replace(" ", "") in TERMINAL_APPS:
        return True
    return "cmux-cli-shims" in f.split("/")


def _terminal_var(name: str, value: str) -> bool:
    """A variable of the terminal: by name, or one folder of the terminal's own (ZDOTDIR into its app)."""
    if TERMINAL_VARS.match(name):
        return True
    return name != "PATH" and os.path.isabs(value) and os.pathsep not in value and terminal_dir(value)


def clean_path(path: str | None, extra: tuple[str, ...] = ()) -> str:
    """PATH without a terminal's folders and without folders that do not exist (in the caller's order), then
    `extra` and the usual system folders that exist and are not there yet."""
    out: list[str] = []
    for p in (path or "").split(os.pathsep):
        if p and os.path.isabs(p) and p not in out and not terminal_dir(p) and os.path.isdir(p):
            out.append(p)
    for p in (*extra, *person_dirs(PERSON_SYSTEM_DIRS), *SYSTEM_DIRS):
        if p and p not in out and os.path.isdir(p):
            out.append(p)
    return os.pathsep.join(out)


def without_terminal(env: dict[str, str]) -> dict[str, str]:
    """`env` without a terminal app's variables and without its PATH folders; all else stays as it is. For a
    helper run a person starts from a terminal, and for every add-on of a test install."""
    out = {k: v for k, v in env.items() if not _terminal_var(k, v)}
    if "PATH" in env:
        out["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep) if p and not terminal_dir(p))
    return out


HANDED = "ORCH_HANDED_ENV"  # names only, never a value
MCP_PREFIX = "ORCH_MCP_"  # mcpdoor.KEY_ENV (the key of a run's MCP door), and the tokens an older orch handed


def mark_handed(env: dict[str, str], names) -> dict[str, str]:
    """`env` with the names of the sign-in values orch put into it for this one helper (a key, a gateway's
    address and token) written down in HANDED, so a start made from inside that helper can leave them
    behind (without_handed, ORCH-5165)."""
    old = [n for n in env.get(HANDED, "").split(",") if n]
    new = list(dict.fromkeys([*old, *(n for n in names if n)]))
    return {**env, HANDED: ",".join(new)} if new else dict(env)


def without_handed(env: dict[str, str]) -> dict[str, str]:
    """`env` without what orch handed to the helper this start comes from: every name in HANDED, the key
    of its MCP door, and HANDED itself. A new helper gets its own from its own start, or none. A person's
    own shell has no HANDED, so their own sign-in settings stay (R1.4)."""
    fold = str.upper if os.name == "nt" else str  # Windows: names are one whatever their case
    gone = {fold(n) for n in env.get(HANDED, "").split(",") if n} | {HANDED}
    return {k: v for k, v in env.items() if fold(k) not in gone and not fold(k).startswith(MCP_PREFIX)}


def own_dirs(orch_bin: str) -> tuple[str, ...]:
    """Folders a helper needs on PATH whatever started the add-on: orch's own, the person's ~/.local/bin and
    their npm folders."""
    out = []
    if orch_bin and os.path.isabs(orch_bin):
        out.append(os.path.dirname(orch_bin))
    if home := user_home():
        out += [str(home / ".local" / "bin"), *map(str, npm_dirs(home))]
    return tuple(out)


def npm_dirs(home: Path) -> tuple[Path, ...]:
    """Where `npm install -g` puts programs when it was set to a folder in the person's home (no admin
    rights): the folder npm itself is set to (NPM_CONFIG_PREFIX, else `prefix` in ~/.npmrc), then the usual
    ones. A folder of the shell's setup only (~/.local/npm/bin) is not on a service's PATH (ORCH-4460)."""
    out = []
    prefix = os.environ.get("NPM_CONFIG_PREFIX") or os.environ.get("npm_config_prefix") or ""
    if not prefix:
        try:
            text = (home / ".npmrc").read_text(encoding="utf-8", errors="replace")[:65536]
        except OSError:
            text = ""
        for line in text.splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "prefix":
                prefix = value.strip().strip("\"'")
    for name in ("${HOME}", "$HOME", "~"):
        if prefix == name or prefix.startswith(name + "/"):
            prefix = str(home) + prefix[len(name) :]
    if prefix and os.path.isabs(prefix):
        out.append(Path(prefix) / "bin")
    out += [home / ".npm-global" / "bin", home / ".local" / "npm" / "bin", home / ".npm-packages" / "bin"]
    return tuple(dict.fromkeys(out))


def service_env(env: dict[str, str], extra: tuple[str, ...] = ()) -> dict[str, str]:
    """The environment an add-on starts with, whatever terminal ran the command: without the terminal's
    variables and with a clean PATH (its folders out; `extra` and the system folders in). A test install
    (ORCH_HOME_STRICT) only loses the terminal's variables and folders: its PATH is the test's own. Windows
    keeps the terminal's (no terminal is known to do this there).
    On every system it also loses the names and handed keys of the helper that ran the command (an update from
    a ticket): with them orch takes its own background program for that helper (ORCH-5363)."""
    from orch import adapters  # it imports this module

    env = adapters.human_environ(without_handed(env))
    if os.name == "nt":
        return dict(env)
    out = without_terminal(env)
    if not strict():
        out["PATH"] = clean_path(env.get("PATH"), extra)
    return out
