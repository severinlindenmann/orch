"""Keep the old orch until the new one is in place.

`uv tool install --reinstall` removes the old tool environment before it installs the new one; when the
install then fails (no internet, an executable in the way), uv also drops the half-built new one, and the
person had no orch at all. backup_tool copies the environment and its bin entries first; restore_tool puts
them back after any failure. Standalone on purpose (no orch imports, no __future__): the Windows finisher
carries this file's code.
"""

import os as _os
import re as _re
import shutil as _shutil
import time as _time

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
    for old in (bak, bak + "-bin"):
        if _os.path.lexists(old):
            _shutil.rmtree(old, ignore_errors=True)
    _shutil.copytree(env, bak, symlinks=True, copy_function=_copy_if_there)
    _os.makedirs(bak + "-bin")
    kept = []
    for i, b in enumerate(bins or []):
        b = str(b)
        if _os.path.islink(b):
            kept.append([b, "link", _os.readlink(b)])
        elif _os.path.isfile(b):
            copy = _os.path.join(bak + "-bin", str(i))
            _shutil.copy2(b, copy)
            kept.append([b, "file", copy])
    return {"env": env, "bak": bak, "bins": kept}


def _drop(path):
    if _os.path.islink(path) or _os.path.isfile(path):
        _os.remove(path)
    elif _os.path.isdir(path):
        _shutil.rmtree(path)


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
                _drop(state["env"])
            _os.rename(state["bak"], state["env"])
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
        for old in (state["bak"], state["bak"] + "-bin"):
            if _os.path.lexists(old):
                _shutil.rmtree(old, ignore_errors=True)


def fetch_failure(detail):
    # Did uv fail to reach the source? Whole words only, so "tls" does not match inside another word.
    t = (detail or "").lower()
    return any(_re.search(r"(?<![a-z])" + _re.escape(w) + r"(?![a-z])", t) for w in FETCH_WORDS)


def plain_reason(detail, restored):
    # The plain words the page and the terminal show for a failed reinstall.
    t = (detail or "").lower()
    if not restored:
        return "The update failed and orch could not be put back. Run the orch install script again."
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
