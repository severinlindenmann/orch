"""Keep the old orch until the new one is in place.

`uv tool install --reinstall` removes the old tool environment before it installs the new one; when the
install then fails (no internet, an executable in the way), uv also drops the half-built new one, and the
person had no orch at all. backup_tool copies the environment and its bin entries first; restore_tool puts
them back after any failure. Standalone on purpose (no orch imports, no __future__): the Windows finisher
carries this file's code.

A finished install is not yet a working one (ORCH-6576): starts() runs the installed orch and its add-ons in
an empty folder of its own, once before and once after the replace. What started before and does not start now
means the old orch comes back. An update cut off in the middle (power loss) leaves the copy with a state
file; put_back_unfinished() uses it on the next orch call.
"""

import json as _json
import os as _os
import re as _re
import shutil as _shutil
import subprocess as _subprocess
import tempfile as _tempfile
import time as _time
from concurrent.futures import ThreadPoolExecutor as _Pool

FETCH_WORDS = (
    "failed to fetch",
    "could not resolve",
    "dns error",
    "connection refused",
    "connection reset",
    "timed out",
    "network",
    "tls",
    "certificate",
    "error sending request",
    "no route to host",
    "connect error",
)
# Not "failed to download": uv starts every build or metadata error with "Failed to download and build",
# so it read as no internet (ORCH-871). A real network failure also names its cause (dns error, ...).
STILL_OLD = "orch is still the old version"
NO_START = "does not start on this computer"


def _copy_if_there(src, dst):
    # A running orch (the dashboard) writes into the tool folder while it is copied: Python saves compiled
    # files under a temporary name and renames them, so a file listed a moment ago can be gone (ORCH-2720).
    # A file that left is no part of the copy; any other error still stops the update.
    try:
        return _shutil.copy2(src, dst)
    except FileNotFoundError:
        if _os.path.lexists(src):
            raise
        return dst


def backup_tool(env, bins):
    # A copy of the tool environment and its bin entries, beside it; None when there is nothing to keep.
    env = str(env)
    if not _os.path.isdir(env):
        return None
    bak = env + ".orch-backup"
    kept = []
    state = {"env": env, "bak": bak, "bins": kept}
    discard_backup(state)
    try:
        _shutil.copytree(env, bak, symlinks=True, copy_function=_copy_if_there)
        _os.makedirs(bak + "-bin")
        for i, b in enumerate(bins or []):
            b = str(b)
            if _os.path.islink(b):
                kept.append([b, "link", _os.readlink(b)])
            elif _os.path.isfile(b):
                copy = _os.path.join(bak + "-bin", str(i))
                _shutil.copy2(b, copy)
                kept.append([b, "file", copy])
        if _os.name != "nt":  # orch_entry runs it when an update was cut off: orch's own files can be gone
            _shutil.copy2(__file__, _os.path.join(bak + "-bin", "keepold.py"))
        with open(_state_file(bak), "w", encoding="utf-8") as f:  # last: the copy is whole
            _json.dump(state, f)
    except (OSError, _shutil.Error):
        discard_backup(state)  # half a copy helps nobody, and on a full disk it takes the last space
        raise
    return state


def _state_file(bak):
    return _os.path.join(bak + "-bin", "state.json")


def still_at_work(state):
    # the update lives: its copy is not one a cut off update left behind
    try:
        _os.utime(_state_file(state["bak"]))
    except (OSError, TypeError):
        pass


def _drop(path):
    if _os.path.islink(path) or _os.path.isfile(path):
        _os.remove(path)
    elif _os.path.isdir(path):
        _shutil.rmtree(path)


def _aside(env):
    # Two renames instead of a slow delete: a power loss in between leaves whole folders. Where the folder can
    # not be renamed (Windows, something runs in it), it is deleted as before.
    failed = env + ".orch-failed"
    _shutil.rmtree(failed, ignore_errors=True)
    try:
        _os.rename(env, failed)
    except OSError:
        _drop(env)


def restore_tool(state, wait=0):
    # Put the old environment and bin entries back; retried for `wait` seconds (on Windows a process that
    # was started meanwhile holds the files for a moment). True when all is back; else the copy is kept.
    if not state:
        return False
    deadline = _time.time() + wait
    while True:
        ok = _restore_once(state)
        if ok or _time.time() >= deadline:
            break
        _time.sleep(0.5)
    if ok:
        discard_backup(state)
    return ok


def _restore_once(state):
    ok = True
    if _os.path.isdir(state["bak"]):
        try:
            if _os.path.lexists(state["env"]):
                _aside(state["env"])
            _os.rename(state["bak"], state["env"])
            _shutil.rmtree(state["env"] + ".orch-failed", ignore_errors=True)
        except OSError:
            ok = False
    elif not _os.path.isdir(state["env"]):
        ok = False
    for path, kind, what in state["bins"]:
        try:
            if _os.path.lexists(path):
                if kind == "link" and _os.path.islink(path) and _os.readlink(path) == what:
                    continue
                _drop(path)
            _os.makedirs(_os.path.dirname(path), exist_ok=True)
            if kind == "link":
                _os.symlink(what, path)
            else:
                _shutil.copy2(what, path)
        except OSError:
            ok = False
    return ok


LOCK_WORDS = ("access is denied", "os error 5)", "os error 32)", "used by another process", "already exists")


def locked_failure(detail):
    # uv failed because orch was started (and held its files) while it replaced them: worth one more try.
    t = (detail or "").lower()
    return any(w in t for w in LOCK_WORDS)


def discard_backup(state):
    if state:
        try:
            _os.remove(_state_file(state["bak"]))  # first: a half deleted copy is never put back
        except OSError:
            pass
        for old in (state["bak"], state["bak"] + "-bin"):
            if _os.path.lexists(old):
                _shutil.rmtree(old, ignore_errors=True)


UNFINISHED_AFTER = (
    600  # seconds: uv can still be at work although the orch that started it is gone (ORCH-4916)
)
UNFINISHED_FOR = 7 * 86400  # an older copy is no longer the version before


def put_back_unfinished(env):
    # An update was cut off (power loss, killed) and orch does not start: put the kept copy back. True: done.
    # Not on Windows: the orch that asks runs from the very folder that has to go.
    bak = str(env) + ".orch-backup"
    if _os.name == "nt":
        return False
    mine = _state_file(bak) + ".taken"
    try:
        # whoever took the copy over was cut off too (a second power loss): take it again
        if (
            not _os.path.exists(_state_file(bak))
            and _time.time() - _os.stat(mine).st_mtime >= UNFINISHED_AFTER
        ):
            _os.rename(mine, _state_file(bak))
        age = _time.time() - _os.stat(_state_file(bak)).st_mtime
        with open(_state_file(bak), encoding="utf-8") as f:
            state = _json.load(f)
        if not UNFINISHED_AFTER <= age <= UNFINISHED_FOR or not _os.path.isdir(bak):
            return False
        if [state["env"], state["bak"]] != [str(env), bak]:
            return False
        _os.rename(_state_file(bak), mine)  # two orch commands at once: only one of them moves the folders
        _os.utime(mine)  # from now: how long the one who took it has been at work
        if restore_tool(state):
            return True
        _os.rename(mine, _state_file(bak))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return False


# What every orch can do in an empty folder, old and new versions alike.
START_COMMANDS = (["--version"], ["--help"], ["ticket", "list", "--json"], ["addon", "list", "--json"])
START_TIMEOUT = 120  # a cold start with a virus scanner looking at every new file
SETTINGS = ("addons.json", "installed.json", "pinned.json")
_ADDON_NAME = _re.compile(r"[a-z_][a-z0-9_]{0,63}")
_LIST_ADDONS = (
    "from importlib.metadata import entry_points as e; print(*{x.value for x in e(group='orch.addons')})"
)
# the add-on's page server too: its command loads it only when it serves
_LOAD_SERVER = (
    "import importlib, importlib.util as u, sys; n = sys.argv[1] + '.server'\n"
    "if u.find_spec(n): importlib.import_module(n)"
)


def starts(py, home, beat=lambda: None):
    # {"orch": {command: why not}, "addons": {module: why not}}, "" = it starts. It runs in a folder of its
    # own with a copy of orch's settings, so a new version can write or convert nothing of the person's (its
    # database, settings, tickets) before it has shown that it starts. `beat` runs before each command: a slow
    # computer must not look like an update that died.
    _os.makedirs(str(home), exist_ok=True)
    base = _tempfile.mkdtemp(prefix="start-check-", dir=str(home))
    try:
        own, at = _os.path.join(base, "home"), _os.path.join(base, "at")
        _os.mkdir(own, 0o700)
        _os.mkdir(at)
        for name in SETTINGS:
            if _os.path.isfile(_os.path.join(str(home), name)):
                _shutil.copy2(_os.path.join(str(home), name), own)
        env = {k: v for k, v in _os.environ.items() if not k.startswith("PYTHON")}
        env.update(ORCH_HOME=own, ORCH_HOME_STRICT="1", NO_COLOR="1")

        def run(argv):
            beat()
            try:
                r = _subprocess.run(
                    [str(py), *argv],
                    cwd=at,
                    env=env,
                    stdin=_subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=START_TIMEOUT,
                    creationflags=0x08000000 if _os.name == "nt" else 0,  # no console window
                )
            except _subprocess.TimeoutExpired:
                return f"no answer within {START_TIMEOUT} s", ""
            except OSError as e:
                return str(e) or "it can not be run", ""
            if r.returncode == 0:
                return "", r.stdout
            return (r.stderr or r.stdout).strip()[-1500:] or f"exit code {r.returncode}", ""

        def twice(argv):  # a busy computer can miss once
            return run(argv)[0] and run(argv)[0]

        mods = sorted(m for m in run(["-I", "-c", _LIST_ADDONS])[1].split() if _ADDON_NAME.fullmatch(m))
        with _Pool(4) as pool:
            core = pool.map(lambda c: twice(["-I", "-P", "-m", "orch", *c]), START_COMMANDS)
            helps = pool.map(lambda m: twice(["-P", "-m", m, "--help"]), mods)
            servers = pool.map(lambda m: twice(["-P", "-c", _LOAD_SERVER, m]), mods)
            return {
                "orch": {" ".join(c): why for c, why in zip(START_COMMANDS, core, strict=True)},
                "addons": {m: a or b for m, a, b in zip(mods, helps, servers, strict=True)},
            }
    finally:
        _shutil.rmtree(base, ignore_errors=True)


def start_problem(before, after):
    # (words for the person, detail for the log) when something that started before does not start now, else
    # None. What did not start before the update is no reason to go back: then no update could ever repair it.
    for kind in ("orch", "addons"):
        for name, why in after[kind].items():
            if why and before[kind].get(name) == "":
                what = "orch" if kind == "orch" else name.removeprefix("orch_").replace("_", "-")
                return f"The new version of {what} {NO_START}", why
    return None


def no_start_reason(words, restored):
    # The plain words after start_problem: at most 120 characters, the page shows no more.
    if not restored:
        return words + " and the old one could not be put back. Run the orch install script again."
    return words + " - " + STILL_OLD + "."


FULL_WORDS = (
    "no space left",
    "disk is full",
    "os error 28)",
    "os error 112)",
    "not enough space",
    "disk quota",
)


def full_disk(detail):
    return any(w in (detail or "").lower() for w in FULL_WORDS)


def fetch_failure(detail):
    # Did uv fail to reach the source? Whole words only, so "tls" does not match inside another word.
    t = (detail or "").lower()
    return any(_re.search(r"(?<![a-z])" + _re.escape(w) + r"(?![a-z])", t) for w in FETCH_WORDS)


def plain_reason(detail, restored):
    # The plain words the page and the terminal show for a failed reinstall.
    t = (detail or "").lower()
    if not restored:
        return "The update failed and orch could not be put back. Run the orch install script again."
    if full_disk(t):
        return "The disk is full - " + STILL_OLD + ". Free some space, then update again."
    if "uv is not installed" in t:
        return (
            "orch cannot find uv - "
            + STILL_OLD
            + ". Open a new terminal or run the orch install script again."
        )
    if fetch_failure(t):
        return "No internet connection to GitHub - " + STILL_OLD + ". Try again later."
    if "already exists" in t:
        return "Another program named orch is in the way - " + STILL_OLD + ". Try again later."
    if "took too long" in t:
        return "The update took too long - " + STILL_OLD + ". Try again later."
    return "The reinstall failed - " + STILL_OLD + ". Try again later."
