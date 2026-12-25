"""Factory's files only. Atomic replacement, no symlinks, and serialized writers."""

import errno
import hashlib
import json
import os
import re
import stat
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker


class Refused(Exception):
    def __init__(self, message, code="refused"):
        super().__init__(message)
        self.code = code


def clock():
    """Current time. FACTORY_NOW (ISO, for tests) can only move time FORWARD: a later clock only shortens
    autopilot grants, so an agent that sets it gains nothing."""
    now = datetime.now(UTC)
    fixed = os.environ.get("FACTORY_NOW")
    try:
        later = datetime.fromisoformat(fixed) if fixed else None
    except ValueError:
        later = None
    if later is not None and later.tzinfo is not None and later > now:
        return later
    return now


def now():
    return clock().isoformat().replace("+00:00", "Z")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def schema_of(definition):
    """The bundled schema for one definition (proposal | autopilot | change | stop), self-contained."""
    schema = json.loads(Path(__file__).with_name("proposal.schema.json").read_bytes())
    if definition not in ("proposal", "autopilot", "change", "stop"):
        raise Refused("Say which one: proposal, autopilot, change or stop.", "invalid")
    schema["$ref"] = "#/$defs/" + definition
    schema.pop("oneOf")
    return schema


def field_list(definition):
    """One short text: the required and the optional fields of a definition."""
    d = schema_of(definition)["$defs"][definition]
    need = list(d.get("required", []))
    more = [k for k in d.get("properties", {}) if k not in need]
    return f"Fields. required: {', '.join(need)}. optional: {', '.join(more) or 'none'}."


_JOURNALS_OK: set = set()  # digests of journal contents whose every line passed validate
_VALIDATORS: dict = {}  # definition -> (schema file bytes, validator): built once, not per value (E2E r12 #25)


def _validator(definition):
    raw = Path(__file__).with_name("proposal.schema.json").read_bytes()
    kept = _VALIDATORS.get(definition)
    if kept is not None and kept[0] == raw:
        return kept[1]
    schema = json.loads(raw)
    schema["$ref"] = "#/$defs/" + definition
    schema.pop("oneOf")
    made = Draft202012Validator(schema, format_checker=FormatChecker())
    _VALIDATORS[definition] = (raw, made)
    return made


def validate(value, definition):
    errors = list(_validator(definition).iter_errors(value))
    if errors:  # every problem at once (ORCH-267: one refusal per long line cost three rounds)
        lines = [_where(e) + _what(e) for e in sorted(errors, key=lambda e: list(map(str, e.path)))]
        head = "The Factory data does not match " + definition + ": "
        if len(lines) > 1:
            head += f"{len(lines)} problems, fix them all at once: "
        raise Refused(head + "; ".join(lines[:20]), "invalid")
    if definition == "proposal":
        for h in value.get("handovers") or []:
            for f in (h.get("sends") or {}).get("files") or []:
                if not handover_file_ok(f):
                    raise Refused(
                        "A hand-over file path may use only letters, digits, spaces, _ . / ( ) - "
                        "(relative, no dot folders, no '..', no extra spaces): rename the file or pick another.",
                        "invalid",
                    )


def _what(error):
    """The problem in plain words; a too-long text says its length and the real limit, not the whole text."""
    if error.validator == "maxLength" and isinstance(error.instance, str):
        return f"{len(error.instance)} characters, at most {error.validator_value}"
    if error.validator == "minLength" and isinstance(error.instance, str):
        return "empty"
    return error.message[:160]


def _where(error):
    """Where a schema problem is, in the file's own words: "tasks[2].title: "; nothing for the whole file."""
    out = ""
    for part in error.path:
        out += f"[{part}]" if isinstance(part, int) else ("." if out else "") + str(part)
    return out + ": " if out else ""


HANDOVER_FILE_CHARS = set(" _./()-")


def handover_file_ok(f):
    """Strict check of a hand-over file path, on top of the schema pattern (a JSON-schema `$` can match before a
    trailing newline). An allowlist: letters and digits (umlauts too, R1.6), space and _ . / ( ) -; relative; no empty,
    dot or '..' segment; no space at the start or end of the path or of a segment, no double space."""
    if not isinstance(f, str) or not f or len(f) > 120 or "\n" in f or f != f.strip():
        return False
    if not all(c.isalnum() or c in HANDOVER_FILE_CHARS for c in f):
        return False
    if f.startswith("/") or "  " in f or ".." in f:
        return False
    return all(seg and seg == seg.strip() and not seg.startswith(".") for seg in f.split("/"))


def factory_ext(ticket):
    """The ticket's ext.factory as a dict; {} when the ticket, its ext or ext.factory is null or not an object
    (ORCH-3796: one such ticket failed the whole watcher pass and the page)."""
    ext = ticket.get("ext") if isinstance(ticket, dict) else None
    x = ext.get("factory") if isinstance(ext, dict) else None
    return x if isinstance(x, dict) else {}


def no_links(path, below=None):
    """Refuse a link at `path` or in a folder above it. `below` (the workspace folder): only the parts under it are
    checked; the folders above a workspace are the person's own (macOS: /tmp and /var are links themselves). A
    path that is not under `below` is checked all the way up, as without it."""
    parts = (path, *path.parents)
    if below is not None and below in path.parents:
        parts = parts[: parts.index(below)]
    for part in parts:
        if part.is_symlink():
            raise Refused("Factory cannot use symbolic links.", "not_allowed")


NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)  # Windows has none: no_links() checks every part first (R1.6)
BINARY = getattr(os, "O_BINARY", 0)  # Windows: no newline translation
# openat (a folder opened without following links, then each step relative to it) exists on POSIX only. On Windows
# (ORCH-3787) every part of the path is checked with no_links() and the plain path is opened.
OPENAT = hasattr(os, "O_DIRECTORY") and bool(NOFOLLOW) and os.open in os.supports_dir_fd


def read_bytes(path):
    """A file the caller names with --file: the file itself must not be a link; a linked folder above it is fine
    (macOS: /tmp/draft.md lies under a link)."""
    if path.is_symlink():
        raise Refused("Factory cannot use symbolic links.", "not_allowed")
    fd = os.open(path, os.O_RDONLY | NOFOLLOW | BINARY)
    with os.fdopen(fd, "rb") as stream:
        return stream.read()


def _lock(stream):
    """Wait for the one writer lock on an open file; it ends when the file is closed (both systems)."""
    if os.name == "nt":
        import msvcrt

        while True:  # LK_LOCK gives up after 10 tries of a second; a Factory writer waits in line
            try:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
                return
            except OSError as error:
                if error.errno not in (errno.EDEADLK, errno.EACCES):
                    raise
    import fcntl

    fcntl.flock(stream, fcntl.LOCK_EX)


def _replace(src, dst):
    """os.replace; on Windows a reader holding the target open makes it fail for a moment: try again briefly."""
    for attempt in range(50):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 49:
                raise
            time.sleep(0.02)


class Store:
    openat = OPENAT

    def __init__(self, root):
        self.root = Path(root).absolute()
        self.base = self.root / ".orch" / "addons" / "factory"

    def path(self, relative):
        p = Path(relative)
        if p.is_absolute() or ".." in p.parts or not p.parts:
            raise Refused("The Factory file path is not valid.", "invalid")
        result = self.base / p
        no_links(result, self.root)
        return result

    # Below the store folder every step is opened relative to the folder before it, without following links (openat):
    # a link swapped in between a check and the open can not redirect a read or a write (#681).
    def _dir_fd(self, parts, create=False):
        if create:
            self.base.mkdir(parents=True, exist_ok=True)
        no_links(self.base, self.root)  # the workspace's own folders above the store: checked once
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(self.base, flags)
        try:
            for part in parts:
                if create:
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                nxt = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = nxt
        except OSError as error:
            os.close(fd)
            if error.errno in (errno.ELOOP, errno.ENOTDIR):  # a link (or a file) where a folder must be
                raise Refused("Factory cannot use symbolic links.", "not_allowed") from None
            raise
        return fd

    def read(self, relative):
        if not self.openat:
            return self._read_plain(relative)
        parts = self.path(relative).relative_to(self.base).parts
        dfd = self._dir_fd(parts[:-1])
        try:
            try:  # O_NONBLOCK: a FIFO planted here must not hang Factory (it is refused below as not regular)
                fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
            except OSError as error:
                if error.errno == errno.ELOOP:
                    raise Refused("Factory cannot use symbolic links.", "not_allowed") from None
                raise
        finally:
            os.close(dfd)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise Refused("A Factory file is not a regular file.", "not_allowed")
            os.set_blocking(stream.fileno(), True)
            return stream.read()

    def write(self, relative, data, *, frozen=False):
        if not self.openat:
            return self._write_plain(relative, data, frozen=frozen)
        parts = self.path(relative).relative_to(self.base).parts
        dfd = self._dir_fd(parts[:-1], create=True)
        name = ".new-" + uuid4().hex
        try:
            if frozen:
                try:
                    if self.read(relative) == data:
                        return
                    raise Refused("This Factory version is already frozen.", "conflict")
                except FileNotFoundError:
                    pass
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, parts[-1], src_dir_fd=dfd, dst_dir_fd=dfd)
            os.fsync(dfd)  # the rename itself is durable too
        finally:
            try:
                os.unlink(name, dir_fd=dfd)
            except FileNotFoundError:
                pass
            os.close(dfd)

    # Windows (no openat): the plain path, every part checked for links right before the open.
    def _read_plain(self, relative):
        path = self.path(relative)
        fd = os.open(path, os.O_RDONLY | NOFOLLOW | BINARY)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise Refused("A Factory file is not a regular file.", "not_allowed")
            return stream.read()

    def _write_plain(self, relative, data, *, frozen=False):
        path = self.path(relative)
        if frozen:
            try:
                if self._read_plain(relative) == data:
                    return
                raise Refused("This Factory version is already frozen.", "conflict")
            except FileNotFoundError:
                pass
        path.parent.mkdir(parents=True, exist_ok=True)
        no_links(path, self.root)
        tmp = path.with_name(".new-" + uuid4().hex)
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW | BINARY, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            _replace(tmp, path)
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass

    @contextmanager
    def locked(self):
        lock = self.path(".lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        no_links(lock, self.root)
        with os.fdopen(os.open(lock, os.O_CREAT | os.O_RDWR | NOFOLLOW | BINARY, 0o600), "r+b") as stream:
            _lock(stream)
            for folder in ("drafts", "proposals", "changes", "stops"):
                self.path(folder).mkdir(exist_ok=True)
            yield

    def next_version(self, folder, order, prefix, suffix):
        if not re.fullmatch(r"t_[a-z0-9]{6,16}", order):
            raise Refused("The order id is not valid.", "invalid")
        path = self.path(f"{folder}/{order}")
        versions = []
        if path.exists():
            for p in path.iterdir():
                no_links(p, self.root)
                match = re.fullmatch(rf"{prefix}([1-9][0-9]*)\.{suffix}", p.name)
                if match:
                    versions.append(int(match[1]))
        return max(versions, default=0) + 1

    def journal_read(self):
        try:
            data = self.read("journal.jsonl")
        except FileNotFoundError:
            return []
        if data and not data.endswith(b"\n"):
            raise Refused("The Factory journal has an incomplete line.", "invalid")
        try:
            rows = [json.loads(line) for line in data.splitlines()]
            # E2E r12 #25: the same journal is read several times per page answer; its lines are checked once per
            # content (the rows themselves are parsed fresh every time, so no caller shares them)
            mark = hashlib.sha256(
                Path(__file__).with_name("proposal.schema.json").read_bytes() + b"\0" + data
            ).digest()
            if mark not in _JOURNALS_OK:
                for row in rows:
                    validate(row, "journal_line")
                if len(_JOURNALS_OK) > 64:
                    _JOURNALS_OK.clear()
                _JOURNALS_OK.add(mark)
            return rows
        except (ValueError, UnicodeError):
            raise Refused("The Factory journal cannot be read.", "invalid") from None

    def journal_append(self, line):
        """Caller holds locked(); preserve all previous lines byte for byte."""
        row = {"id": "e_" + uuid4().hex[:20], "at": now(), **line}
        validate(row, "journal_line")
        self.journal_read()
        try:
            previous = self.read("journal.jsonl")
        except FileNotFoundError:
            previous = b""
        self.write("journal.jsonl", previous + json.dumps(row).encode() + b"\n")
        return row
