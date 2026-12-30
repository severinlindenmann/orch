"""`orch workspace move-here`: after a person moved a workspace folder, its saved keys and the per-folder
records in the orch home still name the old path (ORCH-853). This re-binds the key folder (home.move_here: a
copy is refused) and moves the old path's entries: the FOLDER_KEYED files (keyed by a hash of the real
path), ports.json ("<path>\\t<add-on>"), consent.json and running.json (a "workspace" field).

Only a person, at a terminal, outside any helper run: a helper that could re-bind a key folder could point a
forged workspace id at another workspace's keys (N17).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from orch.errors import Refused

NOT_A_PERSON = (
    "Only you can do this, a helper can't. Run orch workspace move-here yourself in a terminal in the moved "
    "folder."
)


# Every file in the orch home that keeps one entry per workspace folder under config._perm_key (ORCH-5144):
# a move takes the entry along and `orch uninstall` drops it. A new file keyed that way goes in here.
FOLDER_KEYED = (
    "permissions.json",
    "copies.json",
    "look-set-by.json",
    "profile-set-by.json",
    "shared-pages.json",
    "link-previews.json",
    "session-modes.json",
    "people.json",
    "spare-signin.json",
    "manager.json",
    "manager-spend.json",
    "sandbox.json",
    "sandbox-allow.json",
    "sandbox-keys.json",
    "helper-starts.json",
    "helper-answers.json",
    "helper-merges.json",
)


def _hash_key(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:32]  # = config._perm_key of that real path


_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def _is_windows_path(p: str) -> bool:
    return bool(_DRIVE.match(p)) or p.startswith("\\\\")


def _win_plain(p: str) -> str:
    """A Windows path with backslashes and without its long-path prefix: \\\\?\\C:\\x is C:\\x and
    \\\\?\\UNC\\srv\\x is \\\\srv\\x."""
    p = p.replace("/", "\\")
    if p[:8].upper() == "\\\\?\\UNC\\":
        return "\\\\" + p[8:]
    if p.startswith("\\\\?\\"):
        return p[4:]
    return p


def _forms(path: str) -> list[str]:
    """The spellings of one folder that may key a record (ORCH-3981): on Windows a record may hold c:\\ where
    the binding says C:\\, or the \\\\?\\ long-path form of the same folder."""
    if not _is_windows_path(path):
        return [path]
    plain = _win_plain(path)
    out = [path, plain]
    if _DRIVE.match(plain):
        for d in (plain[0].upper(), plain[0].lower()):
            out += [d + plain[1:], "\\\\?\\" + d + plain[1:]]
    elif plain.startswith("\\\\"):
        out.append("\\\\?\\UNC\\" + plain[2:])
    return list(dict.fromkeys(out))


def _same(a: str, b: str) -> bool:
    """One folder: exact, or (Windows paths, which ignore case) the same after the long-path prefix."""
    if a == b:
        return True
    if not (_is_windows_path(a) and _is_windows_path(b)):
        return False
    return _win_plain(a).casefold() == _win_plain(b).casefold()


MOVED, NONE, FAILED = "moved", "none", "failed"


def _rewrite(f: Path, change) -> str:
    """Apply `change(doc) -> bool` to the JSON in `f` and replace it atomically, keeping the file's rights.
    MOVED; NONE (no file, nothing of the old path in it, or not JSON: every reader takes such a file as
    empty, and no retry would mend it); FAILED (a link, an unreadable file, a write error, or a file that
    kept changing): then it is untouched and the move stops before the keys."""
    if not os.path.lexists(f):
        return NONE
    if f.is_symlink() or not f.is_file():
        return FAILED
    for _ in range(3):
        try:
            raw = f.read_bytes()
        except OSError:
            return FAILED
        try:
            doc = json.loads(raw)
        except ValueError:
            return NONE
        if not change(doc):
            return NONE
        tmp = f.with_name(f".{f.name}.orch-move-{os.getpid()}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, f.stat().st_mode & 0o777)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
                json.dump(doc, out, indent=2, ensure_ascii=False)
                out.write("\n")
            if f.read_bytes() != raw:
                continue
            os.replace(tmp, f)
            return MOVED
        except OSError:
            return FAILED
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
    return FAILED


def _rename_key(old_keys: list[str], new_key: str):
    def change(doc) -> bool:
        if not isinstance(doc, dict):
            return False
        found = [doc.pop(k) for k in old_keys if k != new_key and k in doc]
        if not found:
            return False  # nothing to move
        # the new folder's own entry wins; the old path keeps none either way (the next workspace made
        # there must not start with this one's permissions)
        doc.setdefault(new_key, found[0])
        return True

    return change


def _rename_prefix(old: str, new: str):
    def change(doc) -> bool:
        if not isinstance(doc, dict):
            return False
        moved = False
        for k in [k for k in doc if isinstance(k, str) and "\t" in k and _same(k.split("\t", 1)[0], old)]:
            doc.setdefault(new + "\t" + k.split("\t", 1)[1], doc.pop(k))  # the new folder's own entry wins
            moved = True
        return moved

    return change


def _rename_field(old: str, new: str, wid: str | None = None):
    def change(doc) -> bool:
        if not isinstance(doc, list):
            return False
        moved = False
        for e in doc:
            if (
                isinstance(e, dict)
                and isinstance(e.get("workspace"), str)
                and _same(e["workspace"], old)
                and (wid is None or e.get("workspace_id") == wid)
            ):
                e["workspace"] = new
                moved = True
        return moved

    return change


def move_records(home: Path, old: str, new: str, wid: str) -> tuple[list[str], list[str]]:
    """Move the old path's entries in the orch home to the new path: (files changed, files that failed).
    Safe to run again: what already moved has nothing of the old path left."""
    done, failed = [], []
    by_key = _rename_key([_hash_key(f) for f in _forms(old)], _hash_key(new))
    for name, change in (
        *((name, by_key) for name in FOLDER_KEYED),
        ("ports.json", _rename_prefix(old, new)),
        ("consent.json", _rename_field(old, new, wid)),
    ):
        got = _rewrite(home / name, change)
        (done if got == MOVED else failed if got == FAILED else []).append(name)
    return done, failed


def move_running(home: Path, old: str, new: str) -> bool:
    """running.json is only a hint for restarts (written under the services lock): best effort, after the
    keys moved. False when it could not be updated (then services started in the old folder restart once)."""
    from orch import services

    try:
        with services.locked(timeout=30):
            return _rewrite(home / "running.json", _rename_field(old, new)) != FAILED
    except Refused:
        return False


def is_person(by: str | None) -> bool:
    """A person at a terminal, not inside a helper run (the same marks checkfiles and tickets use)."""
    import sys

    from orch import renew, term, tickets

    if (
        (by or "").startswith("agent:")
        or tickets.agent_tool()
        or any(os.environ.get(k) for k in renew.RUN_MARKS)
    ):
        return False
    return term.is_terminal(sys.stdin) and term.is_terminal(sys.stdout)


def move_here(root: Path, *, by: str | None = None, ask=input) -> dict:
    """The whole command: person check, the question with both folders, then (under the folders lock, once
    the core checked again what the person was asked) the records and the re-bind. A record that cannot be
    moved stops it before the keys, so running it again finishes the job."""
    from orch import addons
    from orch import home as orch_home

    if not is_person(by):
        raise Refused(NOT_A_PERSON)
    new = os.path.realpath(root)
    state, old = orch_home.binding_check(root)
    if state == "here":
        return {"moved": False, "old": new, "new": new, "files": []}
    if state == "none":
        raise Refused("No saved keys belong to this folder, so there is nothing to move.")
    if state == "copy":
        raise Refused(orch_home.COPY_OF.format(old=old))
    wid = addons.read_local_id(root)
    if state != "moved" or old is None or wid is None:
        orch_home.key_dir(root, create=False)  # says what is wrong in its own words
        raise Refused(orch_home.TRY_AGAIN)
    try:
        answer = ask(f"Move this workspace's saved keys and settings from {old} to {new}? [y/N] ")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        raise Refused("Nothing was moved.")
    home = addons.home()
    files: list[str] = []

    def records() -> None:  # under the folders lock, after the core checked what the person confirmed
        done, failed = move_records(home, old, new, wid)
        if failed:
            raise Refused(
                f"orch could not update {', '.join(failed)} in your orch folder, so the saved keys were not "
                "moved. Close other orch windows and run it again."
            )
        files.extend(done)

    res = orch_home.move_here(root, expect_id=wid, expect_old=old, before_bind=records)
    out = {"moved": res["moved"], "old": res["old"], "new": res["new"], "files": [*files]}
    if res["moved"]:
        out["files"].insert(0, "binding.json")
        if not move_running(home, old, new):
            out["not_moved"] = ["running.json"]
    return out
