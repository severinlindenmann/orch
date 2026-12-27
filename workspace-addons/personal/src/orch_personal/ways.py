"""Ways in: the person's own small scripts that reach one source on this computer (Calendar app, Teams web,
Yogurt, a folder), run by Personal inside the workspace (owner, ORCH-649: no separate notebook app).

    .orch/addons/personal/ways/<slug>/way.toml
        name = "Teams"
        part = "messages"                      # which part it serves (shown next to it)
        selfcheck = ["./check.sh"]             # exit 0 works, exit 3 needs the person's permission, else stopped
        refresh_minutes = 15                   # Mail/Messages: how often the page looks (5 or more; 5 when missing)
        [actions]
        list = ["python3", "list.py"]          # values arrive as JSON on stdin; text comes back on stdout
    .orch/addons/personal/ways/<slug>/...      the script and the skill files it uses
    .orch/addons/personal/ways-data/<slug>/    what the script writes (ORCH_PERSONAL_WAY_DATA); never in its folder
    .orch/addons/personal/ways.json            per way in: on, fingerprint, status, checked, last worked, problem

Rules, checked here before a helper sees anything:
- A way in is off until the person turns it on; only the person turns it on or off. Turning on keeps a hash of
  its folder: any change afterwards stops it until the person turns it on again.
- Only the commands listed in way.toml run, never through a shell; a relative program stays inside its folder.
- Text only: UTF-8 without NUL, at most 64 KB, nothing that looks like a secret; 60 seconds at most.
A way in is the person's own program and runs as them: "text only" is what a helper gets, not a sandbox. The
folder hash makes "on" mean the scripts the person saw; it does not stop a program of the same user that
changes them between the check and the run (helpers can run programs anyway; R5 inside-workspace security).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import signal
import subprocess
import sys
import threading
import time
import tomllib
from pathlib import Path

from . import store
from .store import Refused

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
MAX_OUT = 65536
MAX_IN = 16384
ERR_KEEP = 4096  # stderr kept from a self-check: only its first line is used
REASON_MAX = 200
TIMEOUT = 60
CHECK_EVERY = 24 * 3600
NEEDS_PERMISSION = 3  # self-check exit code: the source asks the person to allow access (Calendar, a sign-in)
STATUS = ("off", "permission", "stopped", "works")
STATUS_WORDS = {
    "off": "Off",
    "permission": "Needs your permission",
    "stopped": "Stopped",
    "works": "Works",
}
SECRET_REFUSED = "The answer looks like it holds a password or key, so helpers do not get it."
# Mail and Messages ways in may only read and make drafts (owner: no send in any script). A way in for them that
# lists any other action cannot be turned on, and Personal never runs another action on it.
PART_ACTIONS = {
    "mail": frozenset({"accounts", "list", "find", "show", "draft"}),
    "messages": frozenset({"accounts", "list", "find", "show", "draft"}),
}
# How often the Personal page server looks at a Mail/Messages way in, and how long that look is kept (ORCH-4402).
REFRESH_MINUTES = (
    5  # when way.toml does not say; less is raised to this, so a way in is never asked more often
)
REFRESH_MAX = 24 * 60
FIX_AFTER = 2  # failed self-checks in a row before Personal makes a ticket to fix the way in
_LOCK = threading.Lock()


def folder(root: Path) -> Path:
    return store.base(root) / "ways"


def _clean(text: str, limit: int) -> str:
    text = "".join(c if c.isprintable() else " " for c in str(text))
    return " ".join(text.split())[:limit]


def _reason(root: Path, err: bytes, out: bytes) -> str:
    """The first line the program printed (first non-empty stderr line, else stdout) with secrets hidden, capped.
    Hidden with the core's redactor; when the scanner still finds something, the line is left out (R5.2)."""
    for raw in (err, out):
        first = next((x for x in raw.decode("utf-8", "replace").splitlines() if x.strip()), "")
        if first:
            break
    else:
        return ""
    first = _clean(first, 1000)
    if _secret(root, first):
        try:
            from orch import phone_view

            first = phone_view.redact(first)
        except ImportError:
            return ""
        if _secret(root, first.replace("[hidden]", "")):
            return ""
    return first[:REASON_MAX]


def _argv_ok(v) -> bool:
    return (
        isinstance(v, list)
        and 0 < len(v) <= 32
        and all(isinstance(x, str) and x and "\x00" not in x for x in v)
    )


def refresh_minutes(v) -> int:
    """way.toml's refresh_minutes as whole minutes: 5 when missing or not a number, under 5 raised to 5, at most a
    day."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or math.isnan(v):
        return REFRESH_MINUTES
    return int(min(max(v, REFRESH_MINUTES), REFRESH_MAX))


def found(root: Path) -> dict[str, dict]:
    """{slug: {name, part, actions, selfcheck, refresh_minutes, dir}} for every valid ways/<slug>/way.toml."""
    _refresh_templates(root)
    out: dict[str, dict] = {}
    d = folder(root)
    for w in sorted(d.iterdir()) if d.is_dir() and not d.is_symlink() else []:
        if not w.is_dir() or w.is_symlink() or not SLUG.fullmatch(w.name):
            continue
        try:
            cfg = tomllib.loads((w / "way.toml").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        acts = cfg.get("actions") if isinstance(cfg.get("actions"), dict) else {}
        sc = cfg.get("selfcheck")
        part = str(cfg.get("part") or "")
        out[w.name] = {
            "name": _clean(cfg.get("name") or w.name, 80) or w.name,
            "part": part if part in store.PARTS or part in store.SOON else "",
            "actions": {a: v for a, v in acts.items() if SLUG.fullmatch(a) and _argv_ok(v)},
            "selfcheck": sc if _argv_ok(sc) else None,
            "refresh_minutes": refresh_minutes(cfg.get("refresh_minutes")),
            "dir": w,
        }
    return out


CHANGED = "It changed since you turned it on. Turn it on again if you made the change."
MAX_FILES = 500


# Files the computer itself leaves in a folder a person only looked at (Finder, Windows Explorer), by name and
# by how such a file starts. They are no script and no change the person made, so they are not part of the hash;
# a file that only has the name (text a script could run or load) is hashed like any other.
OS_FILES = {".ds_store": b"\x00\x00\x00\x01Bud1", "thumbs.db": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"}


def _os_file(f: Path) -> bool:
    start = OS_FILES.get(f.name.lower())
    if start is None:
        return False
    with f.open("rb") as stream:
        return stream.read(len(start)) == start


def fingerprint(where: Path, os_files: bool = False) -> str | None:
    """One hash over every file in the way's folder (names and contents). Turning a way in on stores it; any change
    afterwards (way.toml, a script, a skill file) stops the way in until the person turns it on again, so "on" always
    means the scripts the person saw. None (cannot be turned on): a link inside the folder (its target could change
    unseen), more than MAX_FILES files, or a file that cannot be read. The computer's own files (OS_FILES) are
    left out; os_files=True counts them too (the hash as it was kept before they were left out)."""
    if where.is_symlink() or not where.is_dir():
        return None
    h, n = hashlib.sha256(), 0
    try:
        for f in sorted(where.rglob("*")):
            if f.is_symlink():
                return None
            if not f.is_file() or (not os_files and _os_file(f)):
                continue
            n += 1
            if n > MAX_FILES:
                return None
            h.update(f.relative_to(where).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    except OSError:
        return None
    return h.hexdigest()


def _changed(s: dict, where: Path | None) -> bool:
    if not s.get("on"):
        return False
    fp = fingerprint(where) if where is not None else None
    if fp is None or s.get("fingerprint") == fp:
        return fp is None
    # turned on by an older orch while such a file was there: that hash counted it, and nothing changed since
    return s.get("fingerprint") != fingerprint(where, os_files=True)


# --- saved state ---------------------------------------------------------------------------------------------
def _state_file(root: Path) -> Path:
    return store.base(root) / "ways.json"


def saved(root: Path) -> dict[str, dict]:
    raw = store._read_json(_state_file(root), {})
    return {k: v for k, v in raw.items() if SLUG.fullmatch(k) and isinstance(v, dict)}


@contextlib.contextmanager
def _file_lock(root: Path, name: str = "ways.lock", lock: threading.Lock | None = None):
    """ways.json is written by the CLI and the page server: one writer at a time across processes and threads.
    Meetings uses the same with its own file and lock."""
    with store.file_lock(store.base(root) / name, lock or _LOCK):
        yield


def _update(root: Path, slug: str, **fields) -> dict:
    with _file_lock(root):
        data = saved(root)
        row = {**data.get(slug, {}), **fields}
        data[slug] = row
        store._atomic_write(_state_file(root), json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        return row


def status(root: Path) -> list[dict]:
    """One row per way in: name, part, status (off / permission / stopped / works), checked, last worked."""
    ways = found(root)
    st = saved(root)
    for (
        slug,
        s,
    ) in st.items():  # turned on, but its way.toml no longer reads: still shown, so it can be turned off
        if s.get("on") and slug not in ways:
            ways[slug] = {
                "name": slug,
                "part": "",
                "actions": {},
                "selfcheck": None,
                "refresh_minutes": REFRESH_MINUTES,
                "dir": None,
            }
    rows = []
    for slug, w in sorted(ways.items()):
        s = st.get(slug, {})
        on = bool(s.get("on"))
        state = s.get("status") if on and s.get("status") in STATUS else ("stopped" if on else "off")
        changed = _changed(s, w["dir"])
        if changed:
            state = "permission"
        rows.append(
            {
                "way": slug,
                "name": w["name"],
                "part": w["part"],
                "on": on,
                "status": state,
                "words": STATUS_WORDS[state],
                "checked": s.get("checked") if on else None,
                "last_worked": s.get("last_worked"),
                "problem": CHANGED
                if changed
                else s.get("problem")
                if on and state in ("permission", "stopped")
                else None,
                "reason": s.get("reason") if on and state == "stopped" and not changed else None,
                "changed": changed,
                "actions": sorted(w["actions"]),
                "refresh_minutes": w.get("refresh_minutes", REFRESH_MINUTES),
                "fix_ticket": s.get("fix_ticket") if on and state == "stopped" else None,
            }
        )
    return rows


def _not_allowed(w: dict) -> list[str]:
    allowed = PART_ACTIONS.get(w["part"])
    return [] if allowed is None else sorted(a for a in w["actions"] if a not in allowed)


def _get(root: Path, slug: str) -> dict:
    w = found(root).get(slug)
    if not w:
        raise Refused(f"There is no way in called {slug}. See them: orch personal ways")
    return w


# --- the person turns a way in on and off --------------------------------------------------------------------
def turn(root: Path, slug: str, on: bool) -> dict:
    if not on:  # always possible, even when its way.toml no longer reads
        if slug not in saved(root) and slug not in found(root):
            raise Refused(f"There is no way in called {slug}. See them: orch personal ways")
        _update(root, slug, on=False, fingerprint=None)
        return next(
            (r for r in status(root) if r["way"] == slug),
            {
                "way": slug,
                "name": slug,
                "on": False,
                "status": "off",
                "words": STATUS_WORDS["off"],
                "changed": False,
                "problem": None,
                "last_worked": None,
                "actions": [],
            },
        )
    w = _get(root, slug)
    extra = _not_allowed(w)
    if extra:
        raise Refused(
            f"{w['name']} cannot be turned on: a way in for {store.PARTS[w['part']]['label']} may only read and "
            f"make drafts, and it lists {', '.join(extra)}. "
            f"Allowed: {', '.join(sorted(PART_ACTIONS[w['part']]))}. Remove the others from its way.toml."
        )
    fp = fingerprint(w["dir"])
    if fp is None:
        raise Refused(
            f"{w['name']} cannot be turned on: its folder holds a link or more than {MAX_FILES} files. "
            "Keep only its own files there; what it writes goes to its data folder."
        )
    _update(root, slug, on=True, fingerprint=fp)
    return check(root, slug)


# --- running -------------------------------------------------------------------------------------------------
_WINDOWS = os.name == "nt"


def _resolve(argv: list[str], where: Path) -> list[str]:
    """A relative program (./x or x/y) must stay inside the way's folder; a bare word is a program on PATH; a full
    path is the person's own choice in way.toml. Windows has no `python3` (the name is only the Store's
    placeholder, which runs nothing), so there the bare word means the Python orch itself runs on: the shipped
    ways in and the example in this file's header all start with it."""
    first = argv[0]
    if _WINDOWS and first.lower() in ("python3", "python3.exe"):
        return [sys.executable, *argv[1:]]
    if Path(first).is_absolute():
        return list(argv)
    if "/" in first or "\\" in first:
        p = (where / first).resolve()
        if not p.is_relative_to(where.resolve()) or not p.is_file():
            raise Refused("The way in names a program outside its folder.")
        first = str(p)
    return [first, *argv[1:]]


def _data_dir(where: Path) -> Path:
    """Where a way in keeps what it writes (a cache, a login state): ways-data/<slug>, outside the folder that
    is fingerprinted."""
    d = where.parent.parent / "ways-data" / where.name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _env(where: Path) -> dict:
    names = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "USER")
    names += (
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PATHEXT",
        "COMSPEC",
    )  # Windows
    keep = {k: os.environ[k] for k in names if k in os.environ}
    keep.setdefault("PATH", "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin")
    # A way in answers in UTF-8 (_text reads it so). A Python program on Windows writes to a pipe in the computer's
    # own code page unless told otherwise: "Zürich" then came back as "not text", and a letter outside that code
    # page stopped the program. PYTHONUTF8 makes every Python way in read and write UTF-8; other programs ignore it.
    return {
        **keep,
        "PYTHONUTF8": "1",
        "ORCH_PERSONAL_WAY": str(where),
        "ORCH_PERSONAL_WAY_DATA": str(_data_dir(where)),
    }


def _group_kw() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _kill_tree(p: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, check=False)
        return
    with contextlib.suppress(OSError, ProcessLookupError):
        os.killpg(p.pid, signal.SIGKILL)


def run_command(
    argv: list[str], where: Path, stdin: dict, timeout: float | None = None, err: bytearray | None = None
) -> tuple[int, bytes]:
    """Run one listed command (no shell), values as JSON on stdin. Returns (exit code, stdout up to MAX_OUT + 1
    bytes). Over time or over size the whole process group is stopped (exit code -1 / -2). `err`, when given,
    collects the first ERR_KEEP bytes of stderr (the self-check's reason)."""
    timeout = TIMEOUT if timeout is None else timeout
    p = subprocess.Popen(
        _resolve(argv, where),
        cwd=where,
        env=_env(where),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **_group_kw(),
    )
    buf, over = bytearray(), threading.Event()

    def read_out():
        while chunk := p.stdout.read1(8192):  # read1: what has arrived, not a full 8 KB
            if len(buf) <= MAX_OUT:
                buf.extend(chunk[: MAX_OUT + 1 - len(buf)])
            if len(buf) > MAX_OUT:
                over.set()
                _kill_tree(p)
                return

    def drain_err():
        while chunk := p.stderr.read1(8192):
            if err is not None and len(err) < ERR_KEEP:
                err.extend(chunk[: ERR_KEEP - len(err)])

    def feed():  # own thread: a command that never reads its input cannot hold up the time limit
        with contextlib.suppress(BrokenPipeError, OSError, ValueError):
            p.stdin.write(json.dumps(stdin).encode("utf-8"))
            p.stdin.close()

    threads = [threading.Thread(target=f, daemon=True) for f in (read_out, drain_err, feed)]
    for t in threads:
        t.start()
    try:
        code = p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        p.wait()
        return -1, bytes(buf)
    threads[0].join(2)
    _kill_tree(p)  # children left behind by the command (on Windows only the tree still attached to it)
    threads[0].join(2)  # with them gone the pipe closes: read what was still on its way
    threads[1].join(2)  # and the rest of stderr
    return (-2 if over.is_set() else code), bytes(buf)


def _secret(root: Path, text: str) -> bool:
    try:
        from orch import secretscan
    except ImportError:
        return True  # cannot check: give nothing
    return bool(secretscan.find(text, root))


def _text(root: Path, code: int, raw: bytes, name: str, secrets: bool = True) -> str:
    """Text only, size, secrets: a refusal is one plain sentence."""
    if code == -1:
        raise Refused(f"{name} took longer than {TIMEOUT} seconds and was stopped.")
    if code == -2 or len(raw) > MAX_OUT:
        raise Refused(f"{name} gave more than 64 KB of text; helpers got none of it.")
    if code != 0:
        raise Refused(f"{name} did not work (it ended with code {code}).")
    try:
        text = raw.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        text = "\x00"
    if "\x00" in text:
        raise Refused(f"{name} gave something that is not text; helpers get text only.")
    if secrets and _secret(root, text):
        raise Refused(SECRET_REFUSED)
    return text


def ask(root: Path, slug: str, action: str, values: dict | None = None, secrets: bool = True) -> dict:
    """A helper asks a way in that is on: one listed action, text back. secrets=False only for a part that checks
    each item itself before a helper sees it (Mail and Messages: one mail with a key must not hide the mailbox)."""
    w = _get(root, slug)
    if not saved(root).get(slug, {}).get("on"):
        raise Refused(f"{w['name']} is off. Only the person turns it on: orch personal ways on {slug}")
    if _changed(saved(root).get(slug, {}), w["dir"]):
        raise Refused(f"{w['name']}: {CHANGED} Only the person does that: orch personal ways on {slug}")
    allowed = PART_ACTIONS.get(w["part"])
    if _not_allowed(w) or (allowed is not None and action not in allowed):
        raise Refused(
            f"{w['name']} may only read and make drafts; Personal runs nothing else on it. "
            f"Allowed: {', '.join(sorted(allowed or ()))}."
        )
    argv = w["actions"].get(action)
    if not argv:
        listed = ", ".join(sorted(w["actions"])) or "none"
        raise Refused(f"{w['name']} has no action {action}. It has: {listed}.")
    values = values or {}
    if not isinstance(values, dict) or len(json.dumps(values)) > MAX_IN:
        raise Refused("The values must be one JSON object of at most 16 KB.")
    try:
        code, raw = run_command(argv, w["dir"], {"action": action, "values": values})
    except OSError:
        code, raw = 127, b""
    try:
        text = _text(root, code, raw, w["name"], secrets)
    except Refused as e:
        # A failed or timed-out script means the way in stopped; a rule refusal (too big, not text, a secret)
        # means the source answered and the way in itself still works.
        if code not in (0, -2):
            before = saved(root).get(
                slug, {}
            )  # a stopped way in keeps its first reason (the self-check's line)
            keep = before.get("status") == "stopped" and before.get("problem")
            _update(
                root,
                slug,
                status="stopped",
                problem=keep or str(e),
                reason=before.get("reason") if keep else None,
                checked=store.now(),
            )
        raise
    # fails=0: the fix ticket is for self-checks that failed in a row, and this answer came in between
    _update(root, slug, status="works", problem=None, reason=None, last_worked=store.now(), fails=0)
    return {"way": slug, "name": w["name"], "action": action, "text": text}


def check(root: Path, slug: str) -> dict:
    """Run one way in's self-check now (Try again, or the daily look) and save what came out."""
    w = _get(root, slug)
    s = saved(root).get(slug, {})
    if not s.get("on") or _changed(s, w["dir"]):  # a changed way in runs nothing until it is turned on again
        return next(r for r in status(root) if r["way"] == slug)
    fields: dict = {"checked": store.now()}
    if not w["selfcheck"]:
        fields.update(status="works", problem=None, reason=None, last_worked=fields["checked"])
    else:
        err = bytearray()
        try:
            code, raw = run_command(w["selfcheck"], w["dir"], {"action": "selfcheck", "values": {}}, err=err)
        except (Refused, OSError) as e:
            code, raw = 127, str(e).encode()
        if code == 0:
            fields.update(status="works", problem=None, reason=None, last_worked=fields["checked"])
        else:
            first = _reason(root, bytes(err), raw)
            fields["reason"] = first or None
            if code == NEEDS_PERMISSION:
                fields.update(status="permission", problem=first or "It asks you to allow access once.")
            else:
                why = "took too long" if code == -1 else "its self-check failed"
                fields.update(status="stopped", problem=first or f"The way in stopped working: {why}.")
    fields["fails"] = int(s.get("fails") or 0) + 1 if fields["status"] == "stopped" else 0
    _update(root, slug, **fields)
    _fix_ticket(root, slug, w["name"], s, fields)
    return next(r for r in status(root) if r["way"] == slug)


def _ticket_open(root: Path, tid) -> bool:
    if not isinstance(tid, str) or not re.fullmatch(r"t_[a-z0-9]{6,16}", tid):
        return False
    try:
        t = json.loads((root / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(t, dict) and t.get("status") not in ("done", "dropped", "closed")


def _fix_ticket(root: Path, slug: str, name: str, before: dict, now: dict) -> None:
    """The way in stopped: after FIX_AFTER failed self-checks in a row, one ticket to fix it (never a second one
    while it is open); when it works again, a line on that ticket. Only the problem line, never mail or chat text.
    A ticket that cannot be made now is tried at the next failed check."""
    from . import api  # api imports this module

    tid = before.get("fix_ticket")
    try:
        if now["status"] == "stopped" and now["fails"] >= FIX_AFTER and not _ticket_open(root, tid):
            note = (
                f"Personal: the self-check of the way in {name} ({slug}) failed {now['fails']} times in a row, "
                f"last at {now['checked']}. {now.get('problem') or ''} "
                f"After the fix: orch personal ways check {slug}"
            )
            tid = api._new_ticket(root, f"Fix the {name} way in", note.strip(), "", "agent:personal")
            _update(root, slug, fix_ticket=tid)
        elif (
            now["status"] == "works"
            and int(before.get("fails") or 0) >= FIX_AFTER
            and _ticket_open(root, tid)
        ):
            api._run_orch(
                root,
                [
                    *api._orch_cmd(),
                    "ticket",
                    "summary",
                    tid,
                    f"The way in {name} works again ({now['checked']}).",
                    "--by",
                    "agent:personal",
                ],
                "",
            )
    except Refused:
        pass


def _template_files(name: str) -> dict[str, bytes]:
    from importlib import resources

    if not SLUG.fullmatch(name or ""):
        raise Refused(f"Personal has no ready way in called {name}.")
    src = resources.files("orch_personal").joinpath("way_templates", name)
    if not src.is_dir():
        raise Refused(f"Personal has no ready way in called {name}.")
    return {
        f.name: f.read_bytes()
        for f in src.iterdir()
        if f.is_file() and not f.name.startswith(".") and f.name != "__pycache__"
    }


_REFRESHED: set[str] = set()


def reset_template_refresh() -> None:
    """Forget which workspaces were refreshed in this process (tests; the next found() refreshes again)."""
    _REFRESHED.clear()


def _refresh_templates(root: Path) -> None:
    """Refresh recognized, unchanged shipped copies. An edited or unknown folder always wins.

    Once per process and workspace: found() runs on every status, ask and live look, and a refresh reads every
    shipped template and fingerprints every installed copy (ORCH-3823). A new Personal process refreshes again.

    Historical hashes were taken from this repository's shipped Companion/Outlook templates (ORCH-3125).
    New copies keep their template hash in ways.json, outside the person's program folder.
    """
    from importlib import resources

    if not folder(root).is_dir() or folder(root).is_symlink():
        return
    key = str(root)
    if key in _REFRESHED:
        return
    _REFRESHED.add(key)
    package = resources.files("orch_personal")
    known = json.loads(package.joinpath("way_template_hashes.json").read_text(encoding="utf-8"))
    for template in package.joinpath("way_templates").iterdir():
        if template.is_dir() and SLUG.fullmatch(template.name):
            _install_template(root, template.name, known.get(template.name, []), create=False)


def _install_template(root: Path, name: str, known: list[str], *, create: bool) -> None:
    files = _template_files(name)
    dest = folder(root) / name
    with _file_lock(root):
        data = saved(root)
        row = data.get(name, {})
        before = fingerprint(dest)
        kept = {before, fingerprint(dest, os_files=True)}  # the second: as an older orch kept it at "on"
        if dest.exists() or dest.is_symlink():
            if before is None or before not in [row.get("template_fingerprint"), *known]:
                # Bootstrap an untracked copy only if it equals the current shipped files byte for byte.
                h = hashlib.sha256()
                for fname, body in sorted(files.items()):
                    h.update(fname.encode() + b"\0" + body + b"\0")
                if before != h.hexdigest():
                    return
        elif not create:
            return
        dest.mkdir(parents=True, exist_ok=True)
        for fname, body in files.items():
            target = dest / fname
            if not target.exists() or target.read_bytes() != body:
                store._atomic_write(target, body.decode("utf-8"))
                if fname.endswith((".py", ".sh")):
                    target.chmod(0o755)
        # The entire folder matched a shipped version: only obsolete shipped files can remain.
        for f in dest.iterdir():
            if f.is_file() and f.name not in files and not _os_file(f):
                f.unlink()
        after = fingerprint(dest)
        updated = {**row, "template_fingerprint": after}
        if before is not None and row.get("fingerprint") in kept:
            updated["fingerprint"] = after
        if updated != row:
            data[name] = updated
            store._atomic_write(_state_file(root), json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def add_template(root: Path, name: str) -> dict:
    """Install or refresh a shipped way in; preserve own edits and whether the person turned it on."""
    _install_template(root, name, [], create=True)
    return next((r for r in status(root) if r["way"] == name), {"way": name})


def check_due(root: Path, every: float = CHECK_EVERY) -> list[str]:
    """The daily self-check: every way in that is on and was not checked in the last day."""
    current = found(root)
    st, done = saved(root), []
    limit = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - every))
    for slug in current:
        s = st.get(slug, {})
        if s.get("on") and str(s.get("checked") or "") < limit:
            check(root, slug)
            done.append(slug)
    return done


def daily(root: Path, stop: threading.Event, every: float = 3600) -> threading.Thread:
    """Look once an hour (in the Personal page server) for ways in whose daily check is due."""

    def loop():
        while not stop.is_set():
            with contextlib.suppress(Exception):  # a broken way.toml must not end the page server
                check_due(root)
            stop.wait(every)

    t = threading.Thread(target=loop, name="personal-ways-daily", daemon=True)
    t.start()
    return t
