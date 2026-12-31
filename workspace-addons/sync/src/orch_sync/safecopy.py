"""The encrypted copy (ORCH-4876): once a day the tickets, their files and evidence, the
Spaces and the chats go, encrypted, to a folder the person picked (iCloud Drive, OneDrive, a USB disk).
Format and keys: contracts/crypto.md §5.

- The key is made here and kept in .orch/secrets/. The person writes it down as the recovery code; with that code
  and the folder a new computer gets everything back. Without it nobody reads the copy, orch included.
- A file is stored in parts under a name made from its content and the key, so a day only adds what changed.
- Works with the git copy (`orch sync set`) or without it. It never touches the git copy's files or its lock.
"""

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import stat
import tempfile
import time
import zlib
from datetime import UTC, datetime
from pathlib import Path

from orch import errors, history, net, procs, sandbox, startnote, statefile
from orch import home as orch_home

from . import paths, repo
from .incoming import _fold

SETTINGS = "run/sync/copy.json"  # {folder, since}: there = on
STATE = "run/sync/copy-state.json"  # last_ok, last_try, last_error, counts
INDEX = (
    "run/sync/copy-index.json"  # what each file looked like at the last copy, so unchanged ones are not read
)
LOCK = "run/sync/copy.lock"
ASKED = "run/sync/copy-asked"  # there = the person pressed Copy now; the next copy takes it away
# there = a restore did not end: what it has put in place (digests). Not in run/sync: a file there means "synced"
RESTORING = "run/copy-restoring.json"
# there = a restore went on without files the copy's folder did not have: {copy, day, files}, so that a second run
# brings only those (ORCH-6912)
MISSING = "run/copy-missing.json"
RESTORE_TMP = ".tmp-restore-"  # a restore's own folder in .orch, readable: never left behind
KEY = "sync-copy.json"  # in .orch/secrets/: {id, code, seen}
# own-lines: which history lines this computer's person wrote (orch.history), so they read the same after a restore
TOPS = ("tickets", "spaces", "evidence", "chat", "run/own-lines")
COUNTER = "ticket-counter.json"
LISTED = re.compile(r"tickets/t_[^/]*\.json")  # what orch.tickets.list_all reads: more than paths.TICKET
PART = 8 * 1024 * 1024  # a file is read and encrypted in parts of this size, never whole
ICLOUD = "Library/Mobile Documents/com~apple~CloudDocs"
_USER = os.environ.get("USER") or "-"
DISKS = ("/Volumes", f"/media/{_USER}", f"/run/media/{_USER}")  # where macOS and Linux show a plugged-in disk
KEEP = 14  # how many daily copies stay
NAMED = 50  # so many files left out are kept by name; the count has them all
EVERY = 24 * 3600
RETRY = 3600  # after a failed try
LATE = 3 * 24 * 3600  # no good copy for this long: a Needs row
MAGIC = b"OSC1"
SCHEMA = "orch.sync-copy/1"
OVERHEAD = len(MAGIC) + 12 + 16
DAY = re.compile(r"(\d{4}-\d{2}-\d{2})T\d{6}Z\.orchcopy")
PART_ID = re.compile(r"[0-9a-f]{64}")
CODE_BYTES = (
    20  # 160 random bits: 32 letters and digits, too many to guess, so no slow password step is needed
)
README = """This folder holds an encrypted copy of an orch workspace: tickets, their files and evidence, Spaces and chats.
Nobody can read it without the recovery code.

Get it back on a new computer: install orch, set up an empty workspace, turn on Backup, then run
  orch sync copy restore "<this folder>"
and type the recovery code. Settings, logins and keys are not in here: you set those again.
Do not rename or change the files in here.
"""


class NotThere(repo.Refused):
    """The copy can't go on here: its folder or its key is gone, or this workspace folder is a duplicate.
    `plain` says it for a page, where no command helps."""

    def __init__(self, text, plain):
        super().__init__(text)
        self.plain = plain


class KeyDamaged(repo.Refused):
    """The key's file is there, but what is in it is not a key (ORCH-5508). Trying again never helps: the way on is
    a new copy with a new key, which only a chosen folder starts (turn_on). `plain` says it for a page."""

    def __init__(self):
        way = "start a new copy with a new recovery code. The copies made so far still open with the code you wrote down."
        super().__init__(
            f"The key of the encrypted copy is damaged (.orch/secrets/{KEY}), so no new copy can be made. "
            f"Run orch sync copy on <folder> to {way}"
        )
        self.plain = f"The key of the encrypted copy is damaged, so no new copy can be made. Choose the folder again to {way}"


def _typed(folder):
    """The folder as it goes into a command: iCloud's own path has a space."""
    return f'"{folder}"' if os.name == "nt" else shlex.quote(str(folder))


def back_line(folder):
    """What a person runs in an empty folder of a new computer (ORCH-6912): one line, so nothing of it is taken as
    the answer to a question of the step before. `;` works in every shell orch is installed from. On Windows that is
    PowerShell, which reads a $ inside "...", so there the folder stands in '...'. None: a name no line can hold."""
    if not str(folder).isprintable():
        return None
    # PowerShell takes the curly quotes for a ' too
    windows = "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", str(folder)) + "'"
    typed = windows if os.name == "nt" else shlex.quote(str(folder))
    return f"orch init --no-starter; orch addon add sync; orch sync copy restore {typed}"


def _no_key(folder):
    """On, but .orch/secrets did not come along: the workspace folder was moved without it."""
    return NotThere(
        "The key of this encrypted copy is not on this computer, so nothing can be added to it. "
        f"Your recovery code still opens it. Start a new copy: orch sync copy on {_typed(folder)}",
        "The key of this encrypted copy is not on this computer, so nothing can be added to it. Your recovery "
        "code still opens it. Press Change and choose the folder again to start a new one.",
    )


def _duplicate(root):
    """The refusal for a duplicate of a workspace folder, else None. It carries the first one's key, so its days
    would go among the first one's: a restore would bring back the wrong tickets, and the right days fall out."""
    state, old = orch_home.binding_check(Path(root))
    if state != "copy":
        return None
    text = (
        f"This folder is a copy of {old}, so it makes no encrypted copy: it would mix with the one of {old}."
    )
    return NotThere(text, text)


class Missing(repo.Refused):
    """Files of the copy are not in its folder: gone for good, or a cloud drive still downloads them; orch can't tell.
    `names` says which. restore(rest=True) brings everything else."""

    def __init__(self, names, rest=True):
        self.names, self.rest = names, rest  # rest: is there anything else to bring back?
        super().__init__(f"{missing_line(names)} {WAIT}")


class Stopped(Exception):
    """The background process was asked to end; what is already in the folder is used by the next try."""


def _iso(ts):
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _read(root, relative, max_bytes=statefile.MAX_BYTES):
    try:
        return statefile.read_json(repo.safe(root, relative), max_bytes=max_bytes)
    except (OSError, ValueError):
        return {}


def _save(root, relative, value):
    repo.local_dir(root)
    statefile.write_json(repo.safe(root, relative), value, indent=None, fsync=True)


# ------------------------------------------------------------------ key and encryption


def _clean_code(text):
    """The code as typed: any case, with or without dashes and spaces; 0 and 1 are never in it, so they mean O, I."""
    code = re.sub(r"[\s-]", "", str(text)).upper().replace("0", "O").replace("1", "I")
    if not re.fullmatch(r"[A-Z2-7]{32}", code):
        raise repo.Refused("That is not a recovery code. It has 8 groups of 4 letters and digits.")
    return code


class Box:
    """Two keys from the recovery code: one encrypts, one names the parts."""

    def __init__(self, code):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.hashes import SHA256
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        raw = base64.b32decode(_clean_code(code))
        keys = HKDF(algorithm=SHA256(), length=64, salt=None, info=b"orch-sync-copy-v1").derive(raw)
        self._aes, self._names = AESGCM(keys[:32]), keys[32:]

    def name(self, data):
        return hmac.new(self._names, data, hashlib.sha256).hexdigest()

    def lock(self, data, label):
        nonce = os.urandom(12)
        return MAGIC + nonce + self._aes.encrypt(nonce, data, MAGIC + label.encode())

    def open(self, blob, label):
        """The plain bytes, or None: a wrong code, or a file that was changed, cut or swapped."""
        from cryptography.exceptions import InvalidTag

        if len(blob) < OVERHEAD or blob[:4] != MAGIC:
            return None
        try:
            return self._aes.decrypt(blob[4:16], blob[16:], MAGIC + label.encode())
        except InvalidTag:
            return None


def _key(root, create=False, renew=False):
    """The key, or None when there is none yet. renew: a damaged key's file is set aside under a new name (never
    deleted: it may still hold the old code) and a new key is made; only turn_on asks for that."""
    repo.safe(root, f"secrets/{KEY}")  # no link on the way
    p = net.secrets_dir(Path(root)) / KEY
    if p.exists():
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:  # held by another program right now (antivirus, a sync app): the key itself is fine
            raise repo.Refused(
                f"The key of the encrypted copy can't be read right now: .orch/secrets/{KEY}. Try again."
            ) from None
        except ValueError:
            text = ""
        try:
            rec = json.loads(text)
        except ValueError:
            rec = None
        if (
            isinstance(rec, dict)
            and isinstance(rec.get("code"), str)
            and re.fullmatch(r"[0-9a-f]{8}", str(rec.get("id")))
        ):
            return rec
        # never replaced by itself: the copies in the folder need the old code
        if not (create and renew):
            raise KeyDamaged
        procs.replace(
            p, p.with_name(f"sync-copy.damaged-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json")
        )
    if not create:
        return None
    raw = base64.b32encode(os.urandom(CODE_BYTES)).decode()
    rec = {
        "id": secrets.token_hex(4),
        "code": "-".join(raw[i : i + 4] for i in range(0, 32, 4)),
        "seen": False,
    }
    net.write_json(p, rec, private=True)
    return rec


def recovery_code(root, seen=True):
    """The code for the person's own eyes; remembers that it was shown (until then Needs reminds them). The page
    asks with seen=False and says it once the person pressed "I wrote it down" (written_down)."""
    rec = _key(root)
    if not rec and (s := settings(root)):
        raise _no_key(s["folder"])
    if not rec:
        raise repo.Refused("There is no encrypted copy yet. Turn it on: orch sync copy on <folder>")
    if seen and not rec.get("seen"):
        net.write_json(net.secrets_dir(Path(root)) / KEY, {**rec, "seen": True}, private=True)
    return rec["code"]


def written_down(root):
    recovery_code(root)
    return status(root)


# ------------------------------------------------------------------ places a person can pick


def _writable(p):
    try:
        return p.is_dir() and os.access(p, os.W_OK)
    except OSError:
        return False


def _inside(folder):
    """The folders in `folder`, by name; none when it is not there or may not be read."""
    try:
        return sorted(p for p in Path(folder).iterdir() if not p.name.startswith(".") and p.is_dir())
    except OSError:
        return []


def _cloud_name(name):
    """ "OneDrive-Personal" -> "OneDrive (Personal)", "GoogleDrive-me@x.ch" -> "Google Drive (me@x.ch)"."""
    kind, _, account = name.partition("-")
    kind = {"GoogleDrive": "Google Drive"}.get(kind, kind)
    return f"{kind} ({account})" if account else kind


def places():
    """[{name, folder, kind}]: cloud drives and disks found here that orch can write to. Looks at names only."""
    home, out = Path.home(), []

    def add(name, folder, kind):
        if _writable(folder) and all(o["folder"] != str(folder) for o in out):
            out.append({"name": name, "folder": str(folder), "kind": kind})

    add("iCloud Drive", home / ICLOUD, "cloud")
    for p in _inside(home / "Library/CloudStorage"):
        # Google Drive's own top folder takes no files; its "My Drive" (in the computer's language) does
        add(_cloud_name(p.name), p if _writable(p) else next(filter(_writable, _inside(p)), p), "cloud")
    if not any(o["name"].startswith("OneDrive") for o in out):
        for var in ("OneDriveCommercial", "OneDriveConsumer", "OneDrive"):  # Windows sets these
            if os.environ.get(var):
                add("OneDrive", Path(os.environ[var]), "cloud")
    if not any(o["name"].startswith("Dropbox") for o in out):
        add("Dropbox", home / "Dropbox", "cloud")
    for base in DISKS:
        for p in _inside(base):
            if not p.is_symlink() and p.is_mount():
                add(p.name, p, "disk")
    return out[:20]


def example():
    """How a whole path looks on this computer, for the field where the person types one."""
    return str(Path.home() / "Documents" / "Copies")


def place_name(folder):
    """The folder as a person knows it: "iCloud Drive", "iCloud Drive, Backup", else its path."""
    chosen = Path(folder)
    for o in places():
        base = Path(o["folder"]).resolve()
        name = f"Disk “{o['name']}”" if o["kind"] == "disk" else o["name"]
        if chosen == base:
            return name
        if base in chosen.parents:
            return f"{name}, {chosen.relative_to(base).as_posix()}"
    return str(folder)


# ------------------------------------------------------------------ settings


def settings(root):
    s = _read(root, SETTINGS)
    return s if isinstance(s.get("folder"), str) and s["folder"] else None


def is_on(root):
    return settings(root) is not None


def _target(root, folder, rec):
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(root).resolve().name).strip("-.")[:40] or "workspace"
    # an existing folder of this key is used again, also after the workspace was renamed
    found = sorted(p for p in Path(folder).glob(f"orch-copy-*-{rec['id']}") if p.is_dir())
    return found[0] if found else Path(folder) / f"orch-copy-{name}-{rec['id']}"


def turn_on(root, folder, now=None):
    root = Path(root)
    chosen = Path(folder).expanduser()
    if not chosen.is_absolute():
        raise repo.Refused("Give the whole path of the folder, for example ~/Documents/Backup")
    if not chosen.is_dir():
        raise repo.Refused(f"This folder does not exist: {chosen}. Make it first, then try again.")
    chosen = chosen.resolve()
    here = root.resolve()
    if chosen == here or here in chosen.parents:
        raise repo.Refused(
            "Pick a folder outside this workspace, so the copy survives when the workspace is lost."
        )
    if twin := _duplicate(root):
        raise twin
    try:
        rec, renewed = _key(root, create=True), False
    except KeyDamaged:
        # the person chose a folder: the way on from a damaged key. Its file stays beside the new one.
        rec, renewed = _key(root, create=True, renew=True), True
    target = _target(root, chosen, rec)
    fresh = not target.is_dir()
    try:
        target.mkdir(exist_ok=True)
        _put(target / "README.txt", README.encode())
    except OSError as e:
        raise repo.Refused(f"orch can't write in {chosen} ({e.strerror}). Pick another folder.") from None
    old = settings(root)
    if fresh or renewed or not old or old["folder"] != str(chosen):
        _save(
            root,
            SETTINGS,
            {"folder": str(chosen), "since": _iso(now or time.time()), "place": place_name(chosen)},
        )
        _save(root, STATE, {})  # a new copy (a new place, a new key): its first day is due now
    return status(root)


def turn_off(root):
    """Stops the daily copy. The folder and the key stay, so what was copied can still be read."""
    repo.safe(root, SETTINGS).unlink(missing_ok=True)
    repo.safe(root, ASKED).unlink(missing_ok=True)
    return status(root)


def ask_now(root):
    """Copy now, by the background loop: a copy can take longer than a click may wait."""
    if not is_on(root):
        raise repo.Refused("The encrypted copy is off. Turn it on first.")
    repo.local_dir(root)
    repo.safe(root, ASKED).touch()


def asked(root):
    return repo.safe(root, ASKED).is_file()


def copying(root):
    """A copy is being made right now (its lock has a living owner)."""
    p = repo.safe(root, LOCK)
    try:
        return p.is_file() and not procs.owner_dead(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def status(root):
    s, state = settings(root), _read(root, STATE)
    damaged = False
    try:
        rec, error, problem = _key(root), None, None
    except (repo.Refused, OSError) as e:
        rec, error, problem, damaged = None, str(e), getattr(e, "plain", None), isinstance(e, KeyDamaged)
    no_key = bool(s) and rec is None and error is None
    if no_key:
        gone = _no_key(s["folder"])
        error, problem = str(gone), gone.plain
    return {
        "on": bool(s),
        "folder": s["folder"] if s else None,
        "since": s.get("since") if s else None,
        **{
            k: state.get(k)
            for k in (
                "last_ok",
                "last_try",
                "files",
                "bytes",
                "left_out",
                "left_out_names",
                "held",
                "held_names",
            )
        },
        "last_error": error or state.get("last_error"),
        # the same without a command
        "problem": problem or error or state.get("problem") or state.get("last_error"),
        "no_key": no_key,
        "code_seen": bool(rec and rec.get("seen")),
        "key_damaged": damaged,  # no code to write down and nothing to try again: a new copy is the way on
    }


def late(root, now=None):
    """On, and no good copy for LATE seconds."""
    s = status(root)
    return s["on"] and (now or time.time()) - (_ts(s["last_ok"]) or _ts(s["since"])) > LATE


def due(root, now=None):
    if not is_on(root):
        return False
    if asked(root):
        return True
    now, state = now or time.time(), _read(root, STATE)
    ok, tried = _ts(state.get("last_ok")), _ts(state.get("last_try"))
    # a time in the future (the clock was set back) never holds the copy up
    return not (0 <= now - ok < EVERY or (state.get("last_error") and 0 <= now - tried < RETRY))


# ------------------------------------------------------------------ making a copy


def _put(path, data):
    """A whole file or none: written next to the target, then renamed."""
    path.parent.mkdir(exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        procs.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _never(name):
    """A file or folder named like a key (.env, *.pem, ...) or git's own: Backup never copies these."""
    return bool(paths.SECRET.fullmatch(name)) or name.lower() == ".git"


def _key_copy(name):
    """The lock or temp file of a file named like a key (server.pem.tmp): never copied either."""
    low = name.lower()
    return low.endswith((".lock", ".tmp")) and _never(name.rpartition(".")[0])


def _local_only(rel):
    """Locks and temp files. Among a ticket's files only orch's own: a person's yarn.lock or draft.tmp is saved."""
    low = rel.rpartition("/")[2].lower()
    ending = low.endswith((".lock", ".tmp")) and not paths.ARTIFACT_FOLDER.fullmatch(rel)
    return ending or low.startswith((".lock-", ".tmp-"))


def _files(root, left_out):
    """(relative path, path) of everything the copy holds. Links are never followed."""
    base = repo.wide(repo.safe(root, ""), always=True)
    counter = base / COUNTER
    if counter.is_file() and not repo.is_link(counter):
        yield COUNTER, counter

    def failed(e):
        raise e  # a folder that can't be read is a failed copy, never a silently smaller one

    for top in TOPS:
        start = base / top
        if not start.is_dir() or repo.is_link(start):
            continue
        for folder, dirs, names in os.walk(start, onerror=failed):
            here = Path(folder)
            skipped = [d for d in dirs if _never(d) or repo.is_link(here / d)]
            left_out.extend((here / d).relative_to(base).as_posix() for d in skipped)
            dirs[:] = sorted(set(dirs) - set(skipped))
            for name in sorted(names):
                p = here / name
                if _local_only(p.relative_to(base).as_posix()):
                    continue
                if _never(name) or _key_copy(name) or repo.is_link(p):
                    left_out.append(p.relative_to(base).as_posix())
                    continue
                yield p.relative_to(base).as_posix(), p


def _have(target):
    """{part: size} of the parts in the folder. The size tells a cut-off file from a whole one."""
    out = {}
    with contextlib.suppress(FileNotFoundError):
        for sub in os.scandir(target / "parts"):
            if sub.is_dir(follow_symlinks=False):
                for e in os.scandir(sub.path):
                    if PART_ID.fullmatch(e.name):
                        out[e.name] = e.stat(follow_symlinks=False).st_size
    return out


def _part(target, name):
    return target / "parts" / name[:2] / name


def _whole(size, ids, have):
    """Are all parts of a file of `size` bytes there, each in its full length?"""
    lengths = [min(PART, size - i) for i in range(0, size, PART)]
    return len(lengths) == len(ids) and all(
        have.get(i) == n + OVERHEAD for i, n in zip(ids, lengths, strict=True)
    )


def _send(box, target, path, have, seen=None):
    """Encrypt what the folder does not have yet of one file: (mark for the index, size, parts), None if gone.
    seen: a list that gets the bytes as they were copied."""
    try:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0)
        )
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode):
            return None
        ids, size = [], 0
        while True:
            try:
                data = f.read(PART)
            except PermissionError as e:  # Windows: a locked range; said without a file name
                raise PermissionError(e.errno, e.strerror, str(path)) from e
            if not data:
                break
            if seen is not None:
                seen.append(data)
            name = box.name(data)
            if have.get(name) != len(data) + OVERHEAD:
                _put(_part(target, name), box.lock(data, name))
                have[name] = len(data) + OVERHEAD
            ids.append(name)
            size += len(data)
    return _mark(info), size, ids


def _mark(info):
    return [info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino]


def _days(target):
    """The daily copies, oldest first (a cloud drive's "name 2" double is not one)."""
    try:
        return sorted(p for p in (target / "days").iterdir() if DAY.fullmatch(p.name))
    except FileNotFoundError:
        return []


def _open_day(box, path):
    plain = box.open(path.read_bytes(), path.name)
    if plain is None:
        return None
    doc = json.loads(zlib.decompress(plain))
    return doc if doc.get("schema") == SCHEMA else None


def _tidy(box, target, have):
    """Keep the newest KEEP days and drop the parts no kept day needs. Any day that can't be read: drop no part."""
    days = _days(target)
    if len(days) <= KEEP:
        return
    used = set()
    for day in days[-KEEP:]:
        doc = _open_day(box, day)
        if doc is None:
            return
        used.update(i for _, _, ids in doc["files"] for i in ids)
    for day in days[:-KEEP]:
        day.unlink(missing_ok=True)
    for name in have.keys() - used:
        _part(target, name).unlink(missing_ok=True)


NO_NOTES = (
    "The copy was made, but orch's own notes in its home folder cannot be read. The copy does not say which "
    "answers orch refused."
)


def _copy(root, now, stop):
    s, rec = settings(root), _key(root)
    if not s:
        raise repo.Refused("The encrypted copy is off. Turn it on: orch sync copy on <folder>")
    folder = Path(s["folder"])
    if not rec:
        raise _no_key(folder)
    if twin := _duplicate(root):
        raise twin
    target = _target(root, folder, rec)
    # never made again by itself: a disk that is not plugged in leaves an empty folder where the copy was
    if not target.is_dir():
        raise NotThere(
            f"The copy's folder is not there: {target}. Is the disk or cloud drive connected? "
            f"To start again there: orch sync copy on {_typed(folder)}",
            "The copy is no longer in its folder. Press Change and choose the folder again to start a new one."
            if folder.is_dir()
            else "The folder is not there. Connect the disk or the cloud drive, then try again.",
        )
    for part in ("parts", "days"):
        (target / part).mkdir(exist_ok=True)
    box, have = Box(rec["code"]), _have(target)
    index = _read(root, INDEX, max_bytes=256 * 1024 * 1024)
    known = index["files"] if index.get("id") == rec["id"] and isinstance(index.get("files"), dict) else {}
    files, marks, left_out, held = [], {}, [], []
    # what orch refused or holds for the person, noted outside this folder, told of the very bytes that are copied
    rows, notes, unread = [], {}, False
    try:
        noting = startnote.any_notes(root)
    except errors.Refused:
        noting, unread = False, True
    for rel, path in _files(root, left_out):
        if stop():
            raise Stopped
        try:
            mark = _mark(path.lstat())
        except FileNotFoundError:
            continue  # removed while we look
        old = known.get(rel)
        seen = [] if noting and LISTED.fullmatch(rel) else None
        if seen is None and old and old[0] == mark and _whole(mark[0], old[1], have):
            size, ids = mark[0], old[1]
        else:
            try:
                sent = _send(box, target, path, have, seen)
            except PermissionError as e:
                # Windows: a program may hold its lock or temp file closed to every reader. Name it and go on
                if e.filename is None or str(e.filename) != str(path):
                    raise
                if rel.lower().endswith((".lock", ".tmp")):
                    left_out.append(rel)
                    continue
                # ORCH-6783: one file another program holds shut never stops the copy. It waits for the
                # next one; meanwhile the version copied before stays in this day's copy
                held.append(rel)
                if not (old and _whole(old[0][0], old[1], have)):
                    continue
                sent = old[0], old[0][0], old[1]
                if seen is not None:  # its notes are told of the version that stays, not of what was read now
                    seen[:] = [box.open(_part(target, i).read_bytes(), i) for i in old[1]]
            if not sent:
                continue
            mark, size, ids = sent
        if seen is not None:
            try:
                row, notes[path.stem] = startnote.for_copy(root, path.stem, b"".join(seen))
                rows += [row] if row else []
            except errors.Refused:
                unread = True
            except Exception:  # noqa: BLE001 - a helper made it so odd that orch can't say what it refused in it
                left_out.append(rel)
                continue
        files.append([rel, size, ids])
        marks[rel] = [mark, ids]
    try:
        notes = None if unread else startnote.merges_for_copy(root, rows if noting else None, notes)
    except errors.Refused:
        notes = None  # said by run and by a restore; the tickets are copied all the same
    doc = {
        "schema": SCHEMA,
        "made_at": _iso(now),
        "workspace": Path(root).resolve().name,
        "synced": history.sync_enabled(Path(root)),
        "files": files,
        "notes": notes,
    }
    name = datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H%M%SZ") + ".orchcopy"
    _put(
        target / "days" / name, box.lock(zlib.compress(json.dumps(doc).encode()), name)
    )  # last: now it counts
    _save(root, INDEX, {"id": rec["id"], "files": marks})
    _tidy(box, target, have)
    return {
        "files": len(files),
        "bytes": sum(f[1] for f in files),
        "last_error": NO_NOTES if notes is None else None,
        "left_out": len(left_out),
        "left_out_names": [paths.shown(Path(rel).name) for rel in left_out[:NAMED]],
        "held": len(held),
        "held_names": [paths.shown(Path(rel).name) for rel in held[:NAMED]],
    }


def run(root, now=None, stop=lambda: False):
    """One copy now. The result, good or bad, is kept for `orch sync copy status`."""
    now = now or time.time()
    repo.local_dir(root)
    busy = "The encrypted copy is already being made."
    with statefile.locked(repo.safe(root, LOCK), wait=0.5, busy=busy, error=repo.Refused):
        _sweep_restores(repo.safe(root, ""))
        before, was_asked = _read(root, STATE), asked(root)
        repo.safe(root, ASKED).unlink(missing_ok=True)
        try:
            result = _copy(root, now, stop)
        except Stopped:
            if was_asked:
                repo.safe(root, ASKED).touch()  # the next start makes it
            raise
        except Exception as e:
            why = {"last_error": _why(e, root), "problem": getattr(e, "plain", None)}
            _save(root, STATE, {**before, "last_try": _iso(now), **why})
            if isinstance(e, OSError):  # said in the same plain words in a terminal
                raise repo.Refused(why["last_error"]) from e
            raise
        _save(root, STATE, {**result, "last_ok": _iso(now), "last_try": _iso(now)})
    return status(root)


WAIT = "Nothing was changed. If a cloud drive is still downloading, let it finish, then try again."


def missing_line(names):
    """ "1 file of this copy is missing: Offer.pdf (WS-41)." """
    from .cli import _first

    n = len(names)
    return f"{n} file{' of this copy is' if n == 1 else 's of this copy are'} missing{_first(names, n)}."


def _in_workspace(root, filename):
    base = repo.safe(root, "")
    return bool({base, repo.wide(base, always=True)} & {*Path(filename).parents})


def _why(e, root):
    if isinstance(e, repo.Refused):
        return str(e)
    if isinstance(e, PermissionError) and e.filename and _in_workspace(root, e.filename):
        from .act import plain

        name = plain(Path(e.filename).name)  # a file name may hold control characters
        return f"orch is not allowed to read a file of this workspace: {name}. Allow it, then try again."
    if isinstance(e, PermissionError):
        return "orch is not allowed to use the copy's folder. Allow it in the computer's privacy settings, or pick another folder."
    if isinstance(e, OSError):
        return f"The encrypted copy could not be written ({e.strerror}). Check that the disk is connected and has room."
    return f"The encrypted copy stopped: {type(e).__name__}"


# ------------------------------------------------------------------ getting it back


def _find(folder):
    """The copy's own folder: the given one, or the only one inside it."""
    given = Path(folder).expanduser()
    if (given / "days").is_dir():
        return given
    found = sorted(p for p in given.glob("orch-copy-*") if (p / "days").is_dir()) if given.is_dir() else []
    if len(found) == 1:
        return found[0]
    if found:
        raise repo.Refused(
            "There are several copies here. Give the one you want: " + ", ".join(p.name for p in found)
        )
    raise repo.Refused(f"There is no encrypted copy in {given}. A cloud drive may still be downloading it.")


def _good_path(rel):
    """Only a place the copy itself uses, inside .orch, on every OS."""
    if rel == COUNTER:
        return True
    parts = rel.split("/")
    return (
        any(rel.startswith(f"{top}/") for top in TOPS)
        and all(p not in ("", ".", "..") and "\0" not in p and not _never(p) for p in parts)
        and not (
            os.name == "nt"
            and any(re.search(r'[\\:*?"<>|]|[. ]$', p) or paths.RESERVED.fullmatch(p) for p in parts)
        )
    )


def _fetch(box, target, size, ids, out):
    """Write one file from its parts; False when a part is damaged."""
    done = 0
    fd = os.open(
        out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
    )  # private, as chats are
    with os.fdopen(fd, "wb") as f:
        for name in ids:
            data = box.open(_part(target, name).read_bytes(), name)
            if data is None:
                return False
            f.write(data)
            done += len(data)
    return done == size


WRONG_CODE = "The recovery code does not fit this copy, or the copy is damaged. Nothing was changed."
NOT_EMPTY = (
    "This workspace already has tickets. Restore into a new, empty one: make a new folder, run "
    "orch init --no-starter there, turn on Backup, then restore."
)

# with it on, orch goes by its own notes: what a copy brings has none, so its cards would take no answer for good.
# Turning it on takes in what stands in the files, also an answer a helper wrote there, so the person reads them first
SANDBOX_ON = (
    "The helper sandbox is on here. Turn it off ({}) and restore. Then read the "
    "restored answers, a helper may have written one, and turn on again what you turned off: from then on they count, "
    "except those orch refused before. "
    "Nothing was changed."
)


def _tickets_here(base):
    return sorted(base.glob("tickets/t_*.json"))


STARTER = ("starter",)
CHAT_LIST = "chat/chats.json"  # orch.chatlist: the chats' names, no words


def _empty_folder(base, ticket):
    return not any(p.is_file() or repo.is_link(p) for p in (base / "tickets" / ticket.stem).rglob("*"))


def _chat_words(base, known=()):
    """Someone wrote in the Chat here (a day of its record has a message). `known`: days an unfinished restore put
    here, with nothing added since."""
    for p in sorted(base.glob("chat/*.json")):
        if f"chat/{p.name}" in known:
            continue
        try:
            if repo.is_link(p) or statefile.read_json(p).get("messages"):
                return True
        except (OSError, ValueError, AttributeError):
            return True  # not readable as an empty day: it counts as the person's
    return False


def _slot(t):
    """Which hidden ticket this is (the Chat, the Manager, plain terminal 2, ...): a workspace has one of each.
    None for a ticket in the list."""
    from orch import tickets

    kind = tickets.hidden_kind(t)
    if kind is None:
        return None
    if kind == tickets.SPACE_LEAD:
        return kind, str(t.get("space"))
    return kind, tickets.session_number(t) if kind in tickets.SESSION_KINDS else 1


def _unused(base, path, known=()):
    """What this ticket is when nobody used it: STARTER for the starter task `orch init` added, its slot for a
    hidden ticket orch made when a terminal, the Chat or the Manager was opened (ORCH-5415). None: it is
    someone's and stays."""
    from orch import init

    if repo.is_link(path):
        return None
    try:
        t = statefile.read_json(path)
        history = t.get("history") or []
        lines = [str(h.get("text", "")) for h in history]
        said = any(h.get("chat_message") for h in history)
        steps = [c.get("text") for c in t.get("checklist") or []]
        done = any(c.get("done") or c.get("evidence") or c.get("state") for c in t.get("checklist") or [])
        slot = _slot(t)
    except (OSError, ValueError, AttributeError, TypeError):
        return None  # not readable: it stays
    if t.get("questions") or t.get("refs") or not _empty_folder(base, path):
        return None
    if slot:
        # a hidden ticket holds a conversation, never work: it is the person's once it has words in it
        mine = steps or said or (slot[0] == "general" and _chat_words(base, known))
        return None if mine else slot
    untouched = (
        t.get("title") == init.STARTER_TITLE
        and t.get("note") == init.STARTER_NOTE
        and t.get("status") == "open"
        and steps == list(init.STARTER_STEPS)
        and not done
        and all(x == "Created" or x.startswith("Added check ") for x in lines)
    )
    return STARTER if untouched else None


def _unused_here(base, before=(), known=()):
    """{ticket file: what it is} when every ticket here is one nobody used ({} in an empty workspace): at most
    the starter task, and hidden tickets without words. None: a ticket here is someone's. The tickets a restore
    that did not end put here (`before`) do not count: they came from the copy, and one changed since is kept."""
    out = {p: _unused(base, p, known) for p in _tickets_here(base) if f"tickets/{p.name}" not in before}
    if None in out.values() or list(out.values()).count(STARTER) > 1:
        return None
    return out


def _slots(ready):
    """The hidden tickets the copy brings, by slot."""
    out = set()
    for rel, tmp in ready:
        if paths.TICKET.fullmatch(rel):
            try:
                out.add(_slot(statefile.read_json(tmp)))
            except (OSError, ValueError, AttributeError, TypeError):
                pass
    return out - {None}


def _remove(root, ticket):
    ticket.unlink()
    repo.safe(root, f"run/own-lines/{ticket.stem}.json").unlink(missing_ok=True)
    shutil.rmtree(ticket.with_suffix(""), ignore_errors=True)  # only empty folders: _unused checked


def _old_code(root, moved):
    """The ticket code most restored tickets use (ABC of ABC-7), or None. It is printed inside a command the person
    may copy, so only a real ticket code counts."""
    from orch import config

    codes = []
    for rel in moved:
        if paths.TICKET.fullmatch(rel):
            t = _read(root, rel)
            key = str(t.get("key") or "") if isinstance(t, dict) else ""
            code, dash, number = key.rpartition("-")
            if dash and number.isdecimal() and config.CODE_RE.fullmatch(code):
                codes.append(code)
    return max(sorted(set(codes)), key=codes.count) if codes else None


def _digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _sweep_restores(base):
    """The folders of restores that were ended in the middle: the whole copy, readable. The caller holds LOCK, so
    no restore is using one."""
    for old in base.glob(RESTORE_TMP + "*"):
        if old.is_dir() and not repo.is_link(old):
            shutil.rmtree(old, ignore_errors=True)


def _unfinished(root):
    """{file: its digests}: what a restore that was ended in the middle may have put in place here ({}: none)."""
    files = _read(root, RESTORING, max_bytes=256 * 1024 * 1024).get("files")
    if not isinstance(files, dict):
        return {}
    return {
        rel: [d for d in digests if isinstance(d, str)]
        for rel, digests in files.items()
        if isinstance(rel, str) and _good_path(rel) and isinstance(digests, list)
    }


def _as_restored(root, before):
    """The files of `before` that are here just as that restore put them: nobody's work is in them."""
    out = set()
    for rel, digests in before.items():
        try:
            p = repo.safe(root, rel)
            if not repo.is_link(p) and p.is_file() and _digest(p) in digests:
                out.add(rel)
        except (OSError, repo.Refused):
            continue
    return out


def _names(box, target, doc, gone):
    """The missing files as a person knows them: the file's name and its ticket's number. The number stands in the
    ticket's own file of the copy; that one may be missing itself."""
    there = {rel: ids for rel, _, ids in doc["files"]}
    keys = {}

    def key(tid):
        if tid not in keys:
            keys[tid], rel = "", f"tickets/{tid}.json"
            if rel in there and rel not in gone:
                with contextlib.suppress(OSError, ValueError, AttributeError, TypeError):
                    parts = (box.open(_part(target, i).read_bytes(), i) for i in there[rel])
                    keys[tid] = str(json.loads(b"".join(parts)).get("key") or "")
        return keys[tid]

    out = []
    for rel in gone:
        top, _, rest = rel.partition("/")
        name = rel.rpartition("/")[2]
        if paths.TICKET.fullmatch(rel):
            out.append(f"a ticket ({name})")
        elif top == "tickets" and "/" in rest and (k := key(rest.partition("/")[0])):
            out.append(f"{name} ({k})")
        else:
            out.append(name)
    return out


def _still_missing(root):
    """What an earlier restore went on without: {copy, day, files: [path, ...]}, or None."""
    rec = _read(root, MISSING, max_bytes=256 * 1024 * 1024)
    files = rec.get("files")
    if not isinstance(rec.get("copy"), str) or not isinstance(rec.get("day"), str) or not files:
        return None
    if not isinstance(files, list) or not all(isinstance(f, str) and _good_path(f) for f in files):
        return None
    return rec


def _bring_missing(root, folder, code, day, rec):
    """The second run after a restore without some files: only those that are in the copy's folder by now. Nothing
    that is here is touched. None: this is another copy, or another day, than the one that was restored."""
    base, target = repo.safe(root, ""), _find(folder)
    if target.name != rec["copy"] or (day is not None and not rec["day"].startswith(day + "T")):
        return None
    path = target / "days" / rec["day"]
    if not DAY.fullmatch(rec["day"]) or not path.is_file():
        return None
    if sandbox.any_on(root):
        raise repo.Refused(SANDBOX_ON.format(", then ".join(sandbox.off_commands(root))))
    box = Box(code)
    doc = _open_day(box, path)
    if doc is None:
        raise repo.Refused(WRONG_CODE)
    have, wanted = _have(target), set(rec["files"])
    listed = [f for f in doc["files"] if f[0] in wanted]
    gone = [rel for rel, size, ids in listed if not _whole(size, ids, have)]
    if len(gone) == len(listed):
        raise Missing(_names(box, target, doc, gone), rest=False)
    failed, kept, moved = [], [], []
    stage = Path(tempfile.mkdtemp(dir=base, prefix=RESTORE_TMP))
    try:
        ready = []
        for n, (rel, size, ids) in enumerate(listed):
            if rel in gone:
                continue
            tmp = stage / str(n)
            try:
                good = _fetch(box, target, size, ids, tmp)
            except OSError:
                good = False
            ready.append((rel, tmp)) if good else failed.append(rel)
        # a ticket last, as in a restore: it never shows up before its files
        ready.sort(key=lambda r: bool(paths.TICKET.fullmatch(r[0])))
        coming = {rel for rel, _ in ready} | set(gone) | set(failed)
        # what orch refused in a ticket that comes only now: told before it is here, as in a restore. Only of these
        # tickets: the notes of the others may be newer here
        answers = (doc.get("notes") or {}).get("answers") or {}
        new = [rel for rel, _ in ready if paths.TICKET.fullmatch(rel) and not repo.safe(root, rel).exists()]
        tids = {Path(rel).stem for rel in new}
        _tell_notes(root, {"answers": {t: a for t, a in answers.items() if t in tids}})
        for rel, tmp in ready:
            try:
                place = repo.safe(root, rel)
                if place.exists():
                    # the same: a second run that was ended in the middle put it here
                    if _digest(place) != _digest(tmp):
                        kept.append(rel)
                    continue
                ticket = "/".join(rel.split("/")[:2]) + ".json"
                of_ticket = ticket != rel and paths.TICKET.fullmatch(ticket) and ticket not in coming
                if of_ticket and not repo.safe(root, ticket).exists():
                    continue  # the person deleted this ticket since: its file stays away too
                if paths.TICKET.fullmatch(rel) and not _room_for(root, tmp):
                    kept.append(rel)
                    continue
                place.parent.mkdir(parents=True, exist_ok=True)
                procs.replace(tmp, place)
                moved.append(rel)
            except (OSError, repo.Refused):
                failed.append(rel)
        _note_missing(root, rec["copy"], rec["day"], [*gone, *failed])
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {
        "made_at": doc["made_at"],
        "files": len(moved),
        "tickets": sum(bool(paths.TICKET.fullmatch(r)) for r in moved),
        "failed": failed,
        "kept": kept,
        "missing": _names(box, target, doc, gone),
        "no_notes": "notes" in doc and doc["notes"] is None,
        "again": True,
    }


def _tell_notes(root, notes):
    try:
        startnote.from_copy(root, notes)
    except (errors.Refused, OSError) as e:
        raise repo.Refused(
            f"orch can't write down what the copy says it refused: {e} Nothing was restored."
        ) from None


def _room_for(root, tmp):
    """False: the ticket is a hidden one (the Chat, the Manager) and this workspace uses its own by now. One that
    nobody used makes way, as in a restore."""
    slot, base = _slot(statefile.read_json(tmp)), repo.safe(root, "")
    if slot is None:
        return True
    for other in _tickets_here(base):
        try:
            same = _slot(statefile.read_json(other)) == slot
        except (OSError, ValueError, AttributeError, TypeError):
            continue
        if same:
            if _unused(base, other) != slot:
                return False
            _remove(root, other)
    return True


def _note_missing(root, copy, day, files):
    if files:
        _save(root, MISSING, {"copy": copy, "day": day, "files": files})
    else:
        repo.safe(root, MISSING).unlink(missing_ok=True)


def restore(root, folder, code, day=None, rest=False):
    """Bring a copy back into a workspace that has no tickets. The unused starter task of `orch init` and hidden
    tickets without words (a terminal, the Chat or the Manager was opened) do not count: they make way for the
    copy's own, so there is one Chat and one Manager after it. Everything is read and checked in a folder of its
    own first; only then the files move to their places. A restore that was ended in the middle can be done again
    (ORCH-6751): what it had put in place does not count either.
    Files that are not in the copy's folder: Missing names them; `rest` brings everything else, and the same command
    later brings what is back by then (ORCH-6912)."""
    root = Path(root)
    repo.make_folder(root, repo.safe(root, LOCK).parent)
    busy = "The encrypted copy is in use right now. Try again in a moment."
    try:
        with statefile.locked(repo.safe(root, LOCK), wait=0.5, busy=busy, error=repo.Refused):
            _sweep_restores(repo.safe(root, ""))
            rec = None if _unfinished(root) else _still_missing(root)
            if rec and (done := _bring_missing(root, folder, code, day, rec)):
                return done
            return _restore(root, folder, code, day, rest)
    finally:  # an empty folder here would make the workspace read as synced (history.sync_run_used)
        with contextlib.suppress(OSError):
            repo.safe(root, LOCK).parent.rmdir()


def _restore(root, folder, code, day, rest):
    base = repo.safe(root, "")
    before = _unfinished(root)
    chats = {rel: digests for rel, digests in before.items() if rel.startswith("chat/")}
    if _unused_here(base, before, _as_restored(root, chats)) is None:
        raise repo.Refused(NOT_EMPTY)
    if sandbox.any_on(root):
        raise repo.Refused(SANDBOX_ON.format(", then ".join(sandbox.off_commands(root))))
    box, target = Box(code), _find(folder)
    days = [d for d in _days(target) if day is None or d.name.startswith(day + "T")]
    if not days:
        raise repo.Refused(
            f"There is no copy of {day} here." if day else f"There is no finished copy in {target}."
        )
    doc = _open_day(box, days[-1])
    if doc is None:
        raise repo.Refused(WRONG_CODE)
    have = _have(target)
    gone = [rel for rel, size, ids in doc["files"] if not _whole(size, ids, have)]
    missing = _names(box, target, doc, gone)
    if gone and (not rest or len(gone) == len(doc["files"])):
        raise Missing(missing, rest=len(gone) < len(doc["files"]))
    failed, kept, moved, renamed = [], [], [], []
    taken = set()  # the names this restore used, as other systems compare them
    stage = Path(tempfile.mkdtemp(dir=base, prefix=RESTORE_TMP))
    try:
        ready, absent = [], set(gone)
        for n, (rel, size, ids) in enumerate(doc["files"]):
            if rel in absent:
                continue
            try:
                good = _good_path(rel) and _fetch(box, target, size, ids, stage / str(n))
            except OSError:
                good = False
            if good:
                ready.append((rel, stage / str(n)))
            else:
                failed.append(rel)
        # the tickets themselves last: a ticket never shows up before its files
        ready.sort(key=lambda r: (r[0] == COUNTER, bool(paths.TICKET.fullmatch(r[0]))))
        unused = _unused_here(base, before, _as_restored(root, chats))
        if unused is None:
            raise repo.Refused("A ticket was made or changed here meanwhile. " + NOT_EMPTY)
        # before any ticket is here: what orch refused where the copy was made never counts for a moment
        _tell_notes(root, doc.get("notes"))
        placed = {rel: list(digests) for rel, digests in before.items()}
        for rel, tmp in ready:
            placed[rel] = list(dict.fromkeys([*placed.get(rel, []), _digest(tmp)]))
        _save(
            root, RESTORING, {"files": placed}
        )  # before the first file moves: from here on it can be done again
        same, bad = _as_restored(root, before), {*failed, *gone}
        for rel in same:  # what the unfinished one left makes way for this one
            ticket = "/".join(rel.split("/")[:2]) + ".json"
            # but not a file this copy can't give again, nor one of a ticket somebody worked on since: that one stays
            if rel in bad or (rel != ticket and ticket not in same and repo.safe(root, ticket).exists()):
                continue
            repo.safe(root, rel).unlink(missing_ok=True)
        synced = doc.get("synced") is not False
        if synced:
            # before any restored ticket is here: another computer's lines never turn into this person's own
            history.enable_sync(root, adopt=False)
        # only when the copy brings tickets to take its place (its counter and its key would clash with theirs)
        brings = any(paths.TICKET.fullmatch(rel) for rel, _ in ready)
        slots = _slots(ready)
        starter_removed = False
        for ticket, what in unused.items():
            if what == STARTER and brings:
                starter_removed = True
            elif what not in slots:
                continue  # the copy has none of this kind: this computer's own stays
            _remove(root, ticket)
        # a Chat nobody wrote in: its list (no chats in it) makes way for the copy's, which names the chats
        replaced = (COUNTER,) if _chat_words(base) else (COUNTER, CHAT_LIST)
        for rel, tmp in ready:
            try:
                place = repo.safe(root, rel)
                if rel not in replaced and place.exists():
                    if _fold(rel) not in taken:
                        kept.append(rel)
                        continue
                    # two files of the copy, one name on this disk (Plan and plan from Linux): both come back
                    n = 2
                    while place.exists():
                        place = repo.safe(root, paths.beside(rel, f" ({n})"))
                        n += 1
                    renamed.append([rel, place.name])
                    placed[place.relative_to(base).as_posix()] = placed[rel]
                    _save(root, RESTORING, {"files": placed})
                place.parent.mkdir(parents=True, exist_ok=True)
                procs.replace(tmp, place)
                moved.append(rel)
                taken.add(_fold(rel.rpartition("/")[0] + "/" + place.name))
            except (OSError, repo.Refused):
                failed.append(rel)
        _note_missing(root, target.name, days[-1].name, [rel for rel in gone if _good_path(rel)])
        repo.safe(root, RESTORING).unlink(
            missing_ok=True
        )  # it ended: from now on these are the person's files
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return {
        "made_at": doc["made_at"],
        "files": len(moved),
        "tickets": sum(bool(paths.TICKET.fullmatch(r)) for r in moved),
        "failed": failed,
        "kept": kept,
        "missing": missing,
        "renamed": renamed,
        "synced": synced,
        "no_notes": "notes" in doc and doc["notes"] is None,
        "starter_removed": starter_removed,
        "code": _old_code(root, moved),
    }
