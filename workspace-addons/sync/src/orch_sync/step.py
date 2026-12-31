"""One conservative sync transaction. Only repo.git executes git; live writes are gated."""

import contextlib
import json
import os
import shutil
import stat
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from orch import macheld, procs, syncgate, tickets
from orch.errors import Refused as CoreRefused

from . import cli, hiding, history, incoming, merge, paths, pause, records, removals, repo, scan, stagecache
from . import problems as storage

MB = 1_000_000
MAC_HELD = "kept on this computer: files from your Mac never leave it"


class Busy(repo.Refused):
    """A writer moved a file during this step: retry next tick (Fable A14: never a substring test)."""


# (path, device, inode, size, mtime, ctime) -> SHA-256: a file is read for the Mac hold only when it changed.
# ctime cannot be set back from user space, so a rewrite in place with its old mtime still misses the cache;
# a file changed in the last 2 s is never cached (git's racy-clean rule).
_DIGESTS: dict = {}
_DIGESTS_MAX = 20_000


def _digest(p, info):
    key = (str(p), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    got = _DIGESTS.get(key)
    if got is None:
        got = macheld.digest(p.read_bytes())
        if time.time_ns() - max(info.st_mtime_ns, info.st_ctime_ns) > 2_000_000_000:
            if len(_DIGESTS) >= _DIGESTS_MAX:
                _DIGESTS.clear()
            _DIGESTS[key] = got
    return got


def unstageable(root, path):
    """True when stage keeps this live file out of the commit (so apply must never wait for it)."""
    try:
        p = repo.safe(root, path)
        info = p.lstat()
    except repo.Refused:
        return True
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 25 * MB:
        return True
    if paths.TICKET.fullmatch(path) or path == "ticket-counter.json":
        try:
            data = p.read_bytes()
            if incoming.strict_load(data).get("general") is True:
                return True
            if paths.TICKET.fullmatch(path) and info.st_size > MB:
                return True
            document(path, data)
        except (ValueError, RecursionError, OSError):
            return True
    if paths.ARTIFACT.fullmatch(path):
        owner = "/".join(path.split("/")[:2]) + ".json"
        # a file from This Mac stays here as it is (mac.md §2.1): stage never takes it, so apply never waits for it
        return unstageable(root, owner) or not repo.safe(root, owner).exists() or macheld.file_held(root, p)
    return False


def encoded(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False) + "\n").encode()


STATE = "run/sync/state.json"


def write(root, relative, data):
    p = repo.safe(root, relative)
    repo.make_folder(root, p.parent)
    try:
        mode = stat.S_IMODE(p.stat().st_mode)
    except FileNotFoundError:
        mode = 0o600 if relative.startswith("run/") else 0o644
    # Fable A12: a never-synced ".tmp-" name, removed on every failure, with the file's own mode.
    fd, name = tempfile.mkstemp(dir=p.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(name, mode)
        syncgate.replace(name, p)
    finally:
        Path(name).unlink(missing_ok=True)


def oid(root, ref):
    r = repo.git(root, "rev-parse", "--verify", ref, allowed_codes=(0, 128))
    return r.stdout.decode().strip() if r.returncode == 0 else None


def entries(root, ref):
    return {p: (mode, obj) for mode, kind, obj, p in incoming.tree(root, ref)} if ref else {}


def beyond_renames(conflicts, merged, ours, theirs):
    """The conflict paths a person must see, without the ones that only exist because git looked for renames
    (ORCH-2321). git before 2.48 ignores merge.renames=false in `merge-tree --write-tree` (Debian 13 ships
    2.47): both sides renaming one file is then reported as three paths with one side each, although the
    merged tree is already what a merge without renames gives. Such a path is dropped only when the tree
    proves it: the old name is gone, a new name holds exactly its own side's file. Anything else stays."""
    left = []
    for path, stages in conflicts.items():
        if len(stages) == 1:
            ((side, _),) = stages.items()
            if merged.get(path) == {1: None, 2: ours.get(path), 3: theirs.get(path)}[side]:
                continue
        left.append(path)
    return left


def blob(root, entry):
    return repo.git(root, "cat-file", "blob", entry[1]).stdout if entry else None


def put(root, index, path, data):
    obj = repo.git(root, "hash-object", "-w", "--stdin", input=data).stdout.decode().strip()
    repo.git(root, "update-index", "--add", "--cacheinfo", f"100644,{obj},{path}", index=index)


COUNTER_BYTES = 4096
COUNTER_JUMP = 100_000  # a peer's ticket numbers may run at most this far ahead of this machine's


def counter_ok(doc):
    """The core writes {"last": n}; anything else small and plain-int only (Fable A9)."""
    return len(doc) <= 16 and all(
        isinstance(k, str) and len(k) <= 32 and type(v) is int and 0 <= v <= merge.MAX_COUNTER + 1
        for k, v in doc.items()
    )


def top_number(root, ref):
    """The highest ticket number a tree uses: its counter, every key and every old key."""
    rows = entries(root, ref)
    numbers = [0]
    if "ticket-counter.json" in rows:
        last = document("ticket-counter.json", blob(root, rows["ticket-counter.json"])).get("last", 0)
        numbers.append(last if type(last) is int else 0)
    for path, entry in rows.items():
        if paths.TICKET.fullmatch(path):
            doc = document(path, blob(root, entry))
            numbers.extend(merge._key_n(k) for k in [doc.get("key"), *merge.old_keys_of(doc)])
    return max(numbers)


def document(path, data):
    if path == "ticket-counter.json" and len(data) > COUNTER_BYTES:
        raise pause.Pause(f"Document has a problem: {path}", [path])
    try:
        doc = incoming.strict_load(data)
    except (ValueError, RecursionError):
        raise pause.Pause(f"Document has a problem: {path}", [path]) from None
    if path == "ticket-counter.json" and not counter_ok(doc):
        raise pause.Pause(f"Document has a problem: {path}", [path])
    if paths.TICKET.fullmatch(path):
        if not isinstance(doc.get("ext", {}), dict) or len(doc.get("ext", {})) > 64:  # Fable B4: capped
            raise pause.Pause(f"Ticket has a problem: {path}", [path])
        checks = [("ticket", doc)] + [
            (f"addons/{name}/ext", value)
            for name, value in doc.get("ext", {}).items()
            if name in ("automation", "focus", "sync")
        ]
        for name, value in checks:
            schema = Path(__file__).parent / "schemas" / f"{name}.schema.json"
            if not schema.exists():  # the wheel includes these authoritative contracts
                schema = Path(__file__).resolve().parents[4] / "contracts" / f"{name}.schema.json"
            validator = Draft202012Validator(
                json.loads(schema.read_text(encoding="utf-8")), format_checker=FormatChecker()
            )
            if not validator.is_valid(value) or doc.get("id") != Path(path).stem:
                raise pause.Pause(f"Ticket has a problem: {path}", [path])
    return doc


_CLEAN = {}  # {(path, blob id): True} for blobs whose full bytes the scan found nothing in (pure, per process)
_CLEAN_MAX = 50_000
BATCH_BYTES = 64 * MB  # one `cat-file --batch` reads at most about this much


def sizes(root, oids):
    """{blob id: size} with one `cat-file --batch-check` (was one `cat-file -s` per blob)."""
    oids = list(dict.fromkeys(oids))
    if not oids:
        return {}
    out = repo.git(root, "cat-file", "--batch-check", input="".join(o + "\n" for o in oids).encode()).stdout
    found = {}
    for line in out.decode().splitlines():
        parts = line.split()
        if len(parts) != 3 or parts[1] != "blob":
            raise repo.Refused("Tree contains a refused path or file mode")
        found[parts[0]] = int(parts[2])
    if set(found) != set(oids):
        raise repo.Refused("Tree contains a refused path or file mode")
    return found


def blobs(root, oids, size_of):
    """Yield (blob id, bytes) for `oids`, a few `cat-file --batch` calls of at most BATCH_BYTES each."""
    chunk, used = [], 0
    for o in list(dict.fromkeys(oids)) + [None]:
        if o is not None and (not chunk or used + size_of[o] <= BATCH_BYTES):
            chunk.append(o)
            used += size_of[o]
            continue
        if chunk:
            out = repo.git(
                root, "cat-file", "--batch", input="".join(c + "\n" for c in chunk).encode()
            ).stdout
            at = 0
            for c in chunk:
                end = out.index(b"\n", at)
                header = out[at:end].split()
                if len(header) != 3 or header[0].decode() != c or int(header[2]) != size_of[c]:
                    raise repo.Refused("Tree contains a refused path or file mode")
                at = end + 1 + size_of[c]
                yield c, out[end + 1 : at]
                at += 1  # the newline after each object
        chunk, used = ([o], size_of[o]) if o is not None else ([], 0)


def _findings(root, path, oid_, data):
    """pause.findings, with a blob the scan finds nothing at all in remembered: no later choice can change that. Such
    a blob is read once, not twice (ORCH-6751: that was half of a pass)."""
    if scan.scan_blob(path, data):
        return pause.findings(root, path, data)
    if len(_CLEAN) >= _CLEAN_MAX:
        _CLEAN.clear()
    _CLEAN[(path, oid_)] = True
    return []


def validate_tree(root, tree):
    seen, total, folders = {}, 0, {}
    rows = entries(root, tree)
    if len(rows) > 5000:
        raise repo.Refused("Too many files")
    for path, entry in rows.items():
        if not paths.allowed(path) or entry[0] != "100644":
            raise repo.Refused("Tree contains a refused path or file mode")
        for i in range(1, len(path.split("/")) + 1):
            prefix = "/".join(path.split("/")[:i])
            if seen.setdefault(incoming._fold(prefix), prefix) != prefix:  # as the other computer checks it
                raise repo.Refused("Case-fold collision")
    size_of = sizes(root, [e[1] for e in rows.values()])
    for path, entry in rows.items():
        size = size_of[entry[1]]
        if size > (MB if paths.TICKET.fullmatch(path) else 25 * MB):
            raise repo.Refused(f"File exceeds sync limit: {path}")
        total += size
        if paths.ARTIFACT.fullmatch(path):
            folder = "/".join(path.split("/")[:3])
            count, used = folders.get(folder, (0, 0))
            folders[folder] = count + 1, used + size
    # every byte of every blob is scanned, once per (path, blob) for each process; documents every time
    is_doc = lambda p: bool(paths.TICKET.fullmatch(p)) or p == "ticket-counter.json"
    wanted = [p for p, e in rows.items() if is_doc(p) or (p, e[1]) not in _CLEAN]
    by_oid = {}
    for p in wanted:
        by_oid.setdefault(rows[p][1], []).append(p)
    docs = {}
    for oid_, data in blobs(root, by_oid, size_of):
        for path in by_oid[oid_]:
            if (path, oid_) not in _CLEAN and (findings := _findings(root, path, oid_, data)):
                raise pause.Pause(f"Not synced: {path}: {findings[0].code}", [path])
            if is_doc(path):
                docs[path] = document(path, data)
                if docs[path].get("general") is True:
                    raise repo.Refused("General ticket stays local")
    for path in rows:
        if paths.ARTIFACT.fullmatch(path):
            owner = "/".join(path.split("/")[:2]) + ".json"
            if owner not in rows:
                raise repo.Refused(f"File has no ticket: {path}")
            if docs[owner].get("general") is True:
                raise repo.Refused("General ticket stays local")
    if total > repo.LARGEST_TREE or any(n > 200 or size > 200 * MB for n, size in folders.values()):
        raise repo.Refused("Too much to sync")


_CORE_CLEAN = {}  # {(path, blob id): True}: the core's check found nothing in it (per process, as _CLEAN)
NAMED = 20  # this many files of one pass are named in its pause; the next pass names the next ones


def check_unsent(root, tree, url, state):
    """ORCH-5832: what this pass would send and the remote does not have yet also goes through the core's own check.
    Pauses with every file it finds something in. What is there already is not asked about again: it has left, so a
    workspace that syncs since before this check goes on."""
    same = state.get("remote_url") == url  # another address has nothing of this yet
    sent = entries(root, oid(root, "refs/remotes/origin/orch-state")) if same else {}
    there = {e[1] for e in sent.values()}
    todo = {}
    for path, e in entries(root, tree).items():
        if e[1] not in there and (path, e[1]) not in _CORE_CLEAN:
            todo.setdefault(e[1], []).append(path)
    found = []
    for oid_, data in blobs(root, todo, sizes(root, todo)):
        for path in todo[oid_]:
            if not scan.core_finds(path, data):  # nothing at all: also true for another address
                if len(_CORE_CLEAN) >= _CLEAN_MAX:
                    _CORE_CLEAN.clear()
                _CORE_CLEAN[(path, oid_)] = True
            elif (
                path not in sent
                or not paths.TICKET.fullmatch(path)
                or scan.core_finds(path, data, blob(root, sent[path]))
            ):
                found.append(path)
    if found:
        found = sorted(found)[:NAMED]
        raise pause.Pause(f"Not synced: {found[0]}: secret", found)


def gone(old, new, root=None):
    """The files of tickets that go from `old` to `new`."""
    out = [p for p in old.keys() - new.keys() if paths.ARTIFACT.fullmatch(p)]
    if root is not None:
        # Fable A7 (incoming only): an artifact cut to less than half its size counts as removed too.
        size = lambda e: int(repo.git(root, "cat-file", "-s", e[1]).stdout)
        out += [
            p
            for p in old.keys() & new.keys()
            if paths.ARTIFACT.fullmatch(p) and old[p] != new[p] and size(new[p]) * 2 < size(old[p])
        ]
    return out


def deletions(old, new, root=None, *, allowed=frozenset(), before=()):
    """Pause when many files of tickets go. `allowed`: "path:blob" of removals a person allowed (pause.deletable):
    they count for nothing here. `before`: what other computers removed in the last day (removals.recent)."""
    went = gone(old, new, root)
    if allowed:  # ORCH-3836: a person's Delete them covers exactly the copy it names
        went = [p for p in went if f"{p}:{old[p][1]}" not in allowed]
    if removals.many(went, old, before, incoming=root is not None):
        raise pause.Pause(removals.words(len(went), len({*before} - {*went})), went)


STAT_CACHE = "run/sync/stage.index"  # the last pass's staging index: git's own lstat cache, never synced


def _read_tree_cached(root, head, index):
    """The staging index at `head`, keeping the stat info of the last pass for paths whose content still
    matches (`read-tree -m`): `update-index` then hashes only files that changed. Any problem with the cache:
    a plain read-tree, as before."""
    cache = repo.safe(root, STAT_CACHE)
    if head and cache.is_file() and not repo.is_link(cache):
        try:
            shutil.copy2(cache, index)  # keeps its time: git's racy-clean check stays exact
            repo.git(root, "read-tree", "-m", head, index=index)
            return
        except (ValueError, OSError):
            Path(index).unlink(missing_ok=True)
    repo.git(root, "read-tree", head or "--empty", index=index)


def _save_stat_cache(root, index):
    try:
        target = repo.safe(root, STAT_CACHE)
        repo.make_folder(root, target.parent)
        part = target.with_name(target.name + ".part")
        shutil.copy2(index, part)
        os.replace(part, target)
    except (ValueError, OSError):
        pass  # only a cache: the next pass hashes every file again


def _add_all(root, index, paths_to_add):
    """One `update-index --add` for every checked path (was one `git add` each): files whose stat info still
    matches the cached index are not read again."""
    if paths_to_add:
        repo.git(
            root,
            "update-index",
            "--add",
            "-z",
            "--stdin",
            input=b"".join(os.fsencode(p) + b"\0" for p in paths_to_add),
            index=index,
        )


def one_name_each(root, names, old):
    """(names, left): two of a ticket's files whose names other systems read as one (Plan and plan, ü as one and as two
    characters) cannot both be saved. The one saved before stays, else the first; `left` holds the others. On a disk
    that itself reads them as one (macOS, Windows) it is one file in a new spelling: it goes on under the saved one."""
    spelled = {}
    files = {p: _folds(p) for p in names if paths.ARTIFACT.fullmatch(p) and paths.allowed(p)}
    for prefixes in files.values():
        for fold, prefix in prefixes:
            spelled.setdefault(fold, set()).add(prefix)
    if all(len(s) == 1 for s in spelled.values()):
        return names, set()
    names, left, taken = set(names), set(), {}
    for path in sorted(files, key=lambda p: (p not in old, p)):
        here = _file_id(root, path)
        if here is None and path in old:
            continue  # gone: its place is free
        if all(taken.get(fold, prefix) == prefix for fold, prefix in files[path]):
            taken.update(files[path])
            continue
        fold, prefix = next((f, p) for f, p in reversed(files[path]) if f in taken)
        same = taken[fold] + path[len(prefix) :]
        names.discard(path)
        if here is not None and here == _file_id(root, same):
            names.add(same)
            taken.update(_folds(same))
        else:
            left.add(path)
    return names, left


def _folds(path):
    """[(what other systems compare, as written)] of every folder of a path and the path itself."""
    parts = path.split("/")
    return [(incoming._fold(p), p) for p in ("/".join(parts[:i]) for i in range(1, len(parts) + 1))]


def _file_id(root, path):
    try:
        info = repo.safe(root, path).lstat()
    except (repo.Refused, OSError):
        return None
    return info.st_dev, info.st_ino


def _hold_unchecked(root, index, old, theirs):
    """ORCH-6567: a new or changed file that cannot be checked for passwords waits by itself: it keeps the version
    of the last copy (or none), everything else goes on. Returns the waiting paths. A file with a found password,
    and one the other computer changed too (`theirs`), stays in: validate_tree pauses the pass as before."""
    rows = entries(root, repo.git(root, "write-tree", index=index).stdout.decode().strip())
    by_oid = {}
    for path, entry in rows.items():
        new = old.get(path) != entry and (path, entry[1]) not in _CLEAN
        if new and paths.ARTIFACT.fullmatch(path) and path not in theirs:
            by_oid.setdefault(entry[1], []).append(path)
    held = []
    for oid_, data in blobs(root, by_oid, sizes(root, by_oid)):
        for path in by_oid[oid_]:
            found = _findings(root, path, oid_, data)
            if found and all(f.code == "cannot-check" for f in found):
                held.append(path)
    for path in held:
        if path in old:
            mode, obj = old[path]
            repo.git(root, "update-index", "--add", "--cacheinfo", f"{mode},{obj},{path}", index=index)
        else:
            repo.git(root, "update-index", "--force-remove", "--", path, index=index)
    return sorted(held)


def stage(root, head, index, state, now, theirs=frozenset()):
    old = entries(root, head)
    repo.git(root, "read-tree", head or "--empty")
    _read_tree_cached(root, head, index)
    to_add, shown = [], {}
    names = set(old)
    names.update(path for path, _ in repo.files_below(root, "tickets"))
    names.add("ticket-counter.json")
    names, doubles = one_name_each(root, names, old)
    generals, preserved = set(), set()
    left = cli.read(root, "left-out")  # Leave it out (pause.leave_out): checked per path against its bytes
    unreadable_told = False
    mac_held = macheld.hashes(root)  # files from This Mac (None: the list cannot be read, hold them all)
    spent = set()  # allowed ticket deletions used in this pass (ORCH-3833)
    for path in sorted(names | doubles):
        if any(path.startswith(f"tickets/{tid}/") for tid in spent):  # left deleted: its files go with it
            if path in old:
                repo.git(root, "update-index", "--force-remove", "--", path, index=index)
            try:
                here = repo.safe(root, path).exists()
            except repo.Refused:  # a link: it stays, as links do, and never stops the backup
                here = True
            if here:  # only here, or changed since the last backup: never lost
                state["skipped"].append(f"{paths.shown(path)}: {paths.NO_TICKET}")
            continue
        if any(path.startswith(f"tickets/{tid}/") for tid in preserved):
            continue  # The index already contains HEAD's artifacts.
        general = any(path.startswith(f"tickets/{tid}/") for tid in generals)
        why = None
        if path not in old and not general:
            why = paths.SAME_NAME if path in doubles else paths.left_here(path)
            if (
                path.startswith("tickets/")
                and "/".join(path.split("/")[:2]).removesuffix(".json") + ".json" not in names
            ):
                # a file left behind by a ticket: alone it would stop the whole backup (validate_tree)
                why = paths.NO_TICKET if paths.allowed(path) else None
        if why or general or path in doubles or not paths.allowed(path):
            if path in old:
                repo.git(root, "update-index", "--force-remove", "--", path, index=index)
            elif why:  # never silent: the file would else be missing in the backup unseen
                state["skipped"].append(f"{paths.shown(path)}: {why}")
            continue
        tid = path.split("/")[1].removesuffix(".json") if path.startswith("tickets/") else "key"
        with tickets.sync_apply(root, tid):
            try:
                try:
                    p = repo.safe(root, path)
                except repo.Refused:
                    raise ValueError("Link stays local") from None
                info = p.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Not a regular single-link file")
                if info.st_size > 25 * MB:
                    raise ValueError("File exceeds 25 MB")
                if paths.TICKET.fullmatch(path) or path == "ticket-counter.json":
                    try:
                        data = p.read_bytes()
                        doc = incoming.strict_load(data)
                        if doc.get("general") is not True:
                            if paths.TICKET.fullmatch(path) and info.st_size > MB:
                                raise ValueError("Ticket exceeds 1 MB")
                            doc = document(path, data)
                    except (ValueError, RecursionError):
                        raise ValueError("Ticket has a problem") from None
                    if doc.get("general") is True:
                        (preserved if path in old else generals).add(Path(path).stem)
                        continue
                if path in left and pause.left_out(root, path, p.read_bytes()):
                    continue  # a person left exactly these bytes out: they stay here (the index keeps HEAD's)
                if paths.ARTIFACT.fullmatch(path) and (
                    mac_held is None or (mac_held and _digest(p, info) in mac_held)
                ):
                    # mac.md §2.1: a file from This Mac stays on this computer (security review ORCH-4659 L1);
                    # while orch cannot read that list, no ticket file goes out (fail closed)
                    if mac_held is None and not unreadable_told:
                        unreadable_told = True
                        state["skipped"].append(macheld.UNREADABLE_TEXT)
                    elif mac_held and path not in old:
                        state["skipped"].append(f"{path}: {MAC_HELD}")
                    continue
                if paths.TICKET.fullmatch(path):  # ORCH-4774: a password in its chat or questions stays here
                    copy = hiding.view(root, path, data, blob(root, old.get(path)))
                    if copy != data:
                        shown[path] = copy
                        continue
                to_add.append(path)
            except FileNotFoundError:
                if paths.TICKET.fullmatch(path):
                    (preserved if path in old else generals).add(Path(path).stem)
                    if path not in old:
                        state["skipped"].append(f"Ticket {Path(path).stem} has a problem and was not synced")
                if path in old:
                    if paths.TICKET.fullmatch(path):
                        # Only the person's record lets a missing ticket go (a deletion is pushed to every
                        # machine); it is used once, then removed. Without it the file is restored as usual.
                        # bound to the very copy the person left deleted (its blob in HEAD)
                        allowed = cli.read(root, "allow-delete").get(Path(path).stem)
                        target = f"{Path(path).stem}:{old[path][1]}"
                        if records.ok(root, "delete", target, allowed):
                            spent.add(Path(path).stem)  # the record goes only once the step went through
                            repo.git(root, "update-index", "--force-remove", "--", path, index=index)
                            continue
                        write(root, path, blob(root, old[path]))
                        state["notices"].append(f"Restored a missing ticket file: {path}")
                        state.setdefault("deleted", {})[Path(path).stem] = (
                            datetime.now(UTC).isoformat().replace("+00:00", "Z")
                        )
                    else:
                        repo.git(root, "update-index", "--force-remove", "--", path, index=index)
            except (ValueError, OSError) as e:
                if paths.TICKET.fullmatch(path):
                    (preserved if path in old else generals).add(Path(path).stem)
                    state["skipped"].append(f"Ticket {Path(path).stem} has a problem and was not synced: {e}")
                elif isinstance(e, repo.Refused):
                    raise
                else:
                    state["skipped"].append(f"{path}: {e}")
    _add_all(root, index, to_add)
    for path, copy in shown.items():
        put(root, index, path, copy)
    state["waiting"] = _hold_unchecked(root, index, old, theirs)
    # Purge only excluded folders whose ticket JSON was never tracked in HEAD.
    excluded = {
        p
        for p in names
        if any(p == f"tickets/{tid}.json" or p.startswith(f"tickets/{tid}/") for tid in generals)
    }
    for path in sorted(excluded & old.keys()):
        repo.git(root, "update-index", "--force-remove", "--", path, index=index)
        repo.git(root, "update-index", "--force-remove", "--", path)
    tree = repo.git(root, "write-tree", index=index).stdout.decode().strip()
    rows = entries(root, tree)
    # A person's rename (orch sync resolve --rename-local) is not a removal; the record goes once committed.
    # Only an entry whose new file holds exactly the old bytes counts as moved (nothing is lost); every other
    # entry is a removal, so the deletion gate still sees it.
    renamed = cli.read(root, "renamed")
    moved = {
        p
        for p, new in renamed.items()
        if isinstance(new, str)
        and p in old
        and p not in rows
        and new in rows
        and new not in old
        and rows[new][1] == old[p][1]
    }
    if any(p not in old for p in renamed):
        write(root, "run/sync/renamed.json", encoded({p: n for p, n in renamed.items() if p in old}))
    deletions(
        {p: e for p, e in old.items() if p not in excluded and p not in moved},
        rows,
        allowed=pause.deletable(root, prune=old)
        | {
            f"{p}:{e[1]}" for p, e in old.items() if p.split("/")[0] == "tickets" and p.split("/")[1] in spent
        },
    )
    validate_tree(root, tree)  # every byte, including unchanged staged blobs
    held = {Path(p).stem for p in entries(root, tree) if paths.TICKET.fullmatch(p)}
    renumber(root, index, now, held=held, live=True)
    if spent:  # every check passed: the person's deletion records are used up
        allowed_deletes = cli.read(root, "allow-delete")
        for tid in spent:
            allowed_deletes.pop(tid, None)
        write(root, "run/sync/allow-delete.json", encoded(allowed_deletes))
    tree = repo.git(root, "write-tree", index=index).stdout.decode().strip()
    _save_stat_cache(root, index)
    return tree


def commit(root, tree, parents, now):
    args = [v for parent in parents if parent for v in ("-p", parent)]
    return (
        repo.git(
            root,
            "-c",
            "user.name=orch",
            "-c",
            "user.email=orch@localhost",
            "commit-tree",
            tree,
            *args,
            input=f"orch sync {now}\n".encode(),
            commit_date=now,
        )
        .stdout.decode()
        .strip()
    )


def sendable(root, head, remote, now):
    """The commit to push (ORCH-4774): `head`, or, when an unpushed commit still shows a password from a chat or
    a question (its key was saved later, or an older orch committed it), one new commit on the remote's with the
    same files and that password hidden. The older commits then stay on this computer."""
    known = {(p, e[1]) for p, e in entries(root, remote).items()}
    todo, unsent = {}, [head] + (["--not", remote] if remote else [])
    for rev in repo.git(root, "rev-list", *unsent).stdout.decode().split():
        todo.update({(p, e[1]): None for p, e in entries(root, rev).items() if paths.TICKET.fullmatch(p)})
    by_oid = {}
    for p, o in todo.keys() - known:
        by_oid.setdefault(o, []).append(p)
    if all(
        hiding.view(root, p, data) == data
        for o, data in blobs(root, by_oid, sizes(root, by_oid))
        for p in by_oid[o]
    ):
        return head
    with syncgate.hold(root), tempfile.TemporaryDirectory(dir=repo.local_dir(root)) as folder:
        index = Path(folder) / "index"
        repo.git(root, "read-tree", head, index=index)
        for p, e in entries(root, head).items():
            if (p, e[1]) in todo and (p, e[1]) not in known:
                put(root, index, p, hiding.view(root, p, blob(root, e)))
        tree = repo.git(root, "write-tree", index=index).stdout.decode().strip()
        validate_tree(root, tree)
        new = commit(root, tree, [remote], now)
        repo.git(root, "update-ref", "refs/heads/orch-state", new, head)
        repo.git(root, "read-tree", new)
    return new


def held_ticket(root, path, doc, local, remote):
    from .approval import filter_ticket

    return filter_ticket(root, path, doc, local, remote)


FUTURE_SKEW = 86_400  # seconds a peer's clock may run ahead


def merge_document(root, path, base, local, remote, now):
    # Direction matters: only remote-only history attribution is demoted.
    stamp, current = merge._utc((remote or {}).get("updated_at")), merge._utc(now)
    if stamp is not None and current is not None and stamp > current + FUTURE_SKEW:
        # Fable A15: a far-future updated_at would win every conflict for good. A person looks first.
        raise pause.Pause(f"A synced ticket is dated in the future: {path}", [path])
    try:
        doc = merge.merge_ticket(
            base or None,
            remote,
            local or {"id": remote["id"]},
            now=now,
        )
    except Exception:  # noqa: BLE001 - an invalid merge always keeps both versions
        raise pause.Pause(f"Ticket cannot be merged: {path}", [path]) from None
    if doc is None:
        raise pause.Pause(f"Ticket cannot be merged: {path}", [path])
    return held_ticket(root, path, doc, local, remote)


def counters_of(root, local_rows, remote_rows):
    return [
        document("ticket-counter.json", blob(root, rows["ticket-counter.json"])).get("last", 0)
        if "ticket-counter.json" in rows
        else 0
        for rows in (local_rows, remote_rows)
    ]


def reach_gate(root, counters, keys, decisions):
    """Fable A9: numbers only ever go up, so a far jump would be permanent. A person checks it first. The counter
    file's jump is settled by a person's choice of the counter; the incoming TICKET numbers are checked on their
    own: only a counter this person chose (theirs, or a key choice) raises what counts as within reach here, so
    "keep mine" never lets far tickets in. ONE gate for a normal merge and for take-remote. `counters` = [local,
    incoming] counter, `keys` = [local, incoming] ticket numbers (key and old keys)."""
    reach = max([counters[0], *keys[0]])
    counter_choice = decisions.get("ticket-counter.json")
    if counter_choice and counter_choice.get("keep") in ("theirs", "key"):
        chosen = document(
            "ticket-counter.json", pause.selected(root, "ticket-counter.json", counter_choice)
        ).get("last", 0)
        reach = max(reach, chosen if type(chosen) is int else 0)
    if counter_choice and type(counter_choice.get("covers")) is int:
        # A person's counter choice on a jump covers the incoming numbers they reviewed.
        reach = max(reach, counter_choice["covers"])
    if (counters[1] > max([counters[0], *keys[0]]) + COUNTER_JUMP and not counter_choice) or max(
        keys[1], default=0
    ) > reach + COUNTER_JUMP:
        raise pause.Pause(pause.JUMP, ["ticket-counter.json"])


def _whole_tickets(root, index, ours, theirs, allowed, merges, now):
    """A ticket one computer left deleted (its files went with it) and the other goes on with stays whole: git takes
    each file by itself and would bring the ticket without its files, or a new file without its ticket (ORCH-6751).
    ours, theirs: what each computer really has. A file its own computer removed stays removed."""

    def now_there():
        return entries(root, repo.git(root, "write-tree", index=index).stdout.decode().strip())

    rows = now_there()
    owner = lambda path: "/".join(path.split("/")[:2]) + ".json"
    for path in sorted({owner(p) for p in rows if paths.ARTIFACT.fullmatch(p)} - rows.keys()):
        if path in theirs:
            doc = document(path, blob(root, theirs[path]))
            merges[path] = {"base": {}, "local": {}, "remote": doc, "now": now}
            data = merge_document(root, path, {}, {}, doc, now)
            put(root, index, path, blob(root, theirs[path]) if data == doc else encoded(data))
        elif path in ours:
            put(root, index, path, blob(root, ours[path]))
    rows = now_there()
    for has, lacks in ((ours, theirs), (theirs, ours)):
        for path, (mode, obj) in has.items():
            ticket = owner(path)
            if (
                paths.ARTIFACT.fullmatch(path)
                and path not in rows
                and ticket in rows
                and ticket in has
                and ticket not in lacks
                and f"{path}:{obj}" not in allowed
            ):
                repo.git(root, "update-index", "--add", "--cacheinfo", f"{mode},{obj},{path}", index=index)


def merged_tree(root, head, remote, index, now, first=False):
    checked_remote = pause.checked_tree(root, remote, index)
    ancestor = repo.git(root, "merge-base", head, remote, allowed_codes=(0, 1)).stdout.decode().strip()
    base_rows = entries(root, ancestor or None)
    local_rows, remote_rows = entries(root, head), entries(root, checked_remote)
    decisions = pause.choices(root, remote)
    known = {}
    changed_keys = set()
    counters = counters_of(root, local_rows, remote_rows)
    keys = [[], []]  # the ticket numbers each side uses (key and old keys)
    for path in sorted(base_rows.keys() | local_rows.keys() | remote_rows.keys()):
        if not paths.TICKET.fullmatch(path):
            continue
        local = (
            document(path, blob(root, local_rows.get(path) or base_rows.get(path)))
            if path in local_rows or path in base_rows
            else {}
        )
        incoming_doc = document(path, blob(root, remote_rows[path])) if path in remote_rows else {}
        for side, d in enumerate((local, incoming_doc)):
            keys[side].extend(merge._key_n(k) for k in [d.get("key"), *merge.old_keys_of(d)])
        doc = local or incoming_doc
        if doc.get("key"):
            known.setdefault(doc["key"], []).append({"id": doc["id"], "title": doc["title"]})
        if local and incoming_doc and local.get("key") != incoming_doc.get("key") and path not in decisions:
            clash_key = local.get("key") or incoming_doc.get("key")
            if clash_key not in known:
                known[clash_key] = [{"id": local["id"], "title": local["title"]}]
            changed_keys.add(clash_key)
    reach_gate(root, counters, keys, decisions)
    if changed_keys:
        clashes = {key: known[key] for key in sorted(changed_keys)}
        raise pause.Pause(
            "Ticket numbers need a person's choice",
            [f"tickets/{t['id']}.json" for group in clashes.values() for t in group],
            key_clashes=clashes,
        )
    both_changed = [
        p
        for p in local_rows.keys() | remote_rows.keys()
        if paths.ARTIFACT.fullmatch(p)
        and p not in decisions
        and local_rows.get(p) != remote_rows.get(p)
        and local_rows.get(p) != base_rows.get(p)
        and remote_rows.get(p) != base_rows.get(p)
    ]
    if both_changed:
        raise pause.Pause("Conflicting result needs a person", sorted(both_changed))
    bases = repo.git(root, "merge-base", "--all", head, checked_remote, allowed_codes=(0, 1)).stdout.split()
    chosen_all = bool(decisions) and set(entries(root, remote)) <= set(decisions)
    if len(bases) > 1 or (not bases and not first and not chosen_all):
        # Fable A5: several merge bases make git build a virtual base by a text merge of JSON. None at all (a
        # remote that started a new history; not this machine's first join, and not a rewritten history whose
        # every file a person chose) has no base to judge changes by. A file-less pause with its own Needs row:
        # take-remote, or it clears by itself when the remote changes.
        raise pause.Pause("The two histories cannot be combined automatically", [], kind=pause.HISTORY)
    result = repo.git(
        root,
        # Fable A5: paths are stable here; rename detection would move a local file into another folder.
        "-c",
        "merge.renames=false",
        "-c",
        "merge.directoryRenames=false",
        "merge-tree",
        "--write-tree",
        "--no-messages",
        "-z",
        "--allow-unrelated-histories",
        head,
        checked_remote,
        allowed_codes=(0, 1),
    )
    fields = result.stdout.split(b"\0")
    tree = fields[0].decode()
    conflicts = {}
    for field in fields[1:]:
        if not field:
            continue
        meta, path = field.split(b"\t", 1)
        mode, obj, stage_no = meta.decode().split()
        conflicts.setdefault(path.decode(), {})[int(stage_no)] = (mode, obj)
    decisions = pause.choices(root, remote)
    unresolved = [
        p
        for p in conflicts
        if not paths.TICKET.fullmatch(p) and p != "ticket-counter.json" and p not in decisions
    ]
    if unresolved:
        unresolved = beyond_renames(
            {p: conflicts[p] for p in unresolved},
            entries(root, tree),
            entries(root, head),
            entries(root, checked_remote),
        )
    if unresolved:
        raise pause.Pause("Conflicting result needs a person", unresolved)
    repo.git(root, "read-tree", tree, index=index)
    base_result = repo.git(root, "merge-base", head, remote, allowed_codes=(0, 1))
    base = entries(root, base_result.stdout.decode().strip() or None)
    ours, theirs = entries(root, head), entries(root, checked_remote)
    merged_rows = entries(root, tree)
    for path in ours:
        if paths.TICKET.fullmatch(path) and path not in merged_rows:
            put(root, index, path, blob(root, ours[path]))  # Fable A5: a ticket never disappears in a merge
    merges = {}
    for path in sorted(theirs):
        if not (paths.TICKET.fullmatch(path) or path == "ticket-counter.json"):
            continue
        if theirs[path] == base.get(path) or theirs[path] == ours.get(path):
            continue
        versions = conflicts.get(path, {1: base.get(path), 2: ours.get(path), 3: theirs[path]})
        b, a, t = [incoming.strict_load(blob(root, versions.get(n)) or b"{}") for n in (1, 2, 3)]
        if path not in ours:
            b = a = {}  # left deleted here and changed there: it comes back as the other computer has it
        if path == "ticket-counter.json":
            doc = merge.merge_counter(b, a, t)
        else:
            # Speculative tree only: apply repeats this merge under the ticket lock.
            doc = merge_document(root, path, b, a, t, now)
            merges[path] = {"base": b, "local": a, "remote": t, "now": now}
        data = encoded(doc)
        # Preserve the selected side's bytes, including its JSON formatting.
        for version, value in ((3, t), (2, a)):
            if doc == value:
                data = blob(root, versions.get(version))
                break
        document(path, data)
        put(root, index, path, data)
    for path in decisions:
        if decisions[path].get("incoming") and paths.TICKET.fullmatch(path):
            continue  # Incoming key choices must retain the verified normal merge.
        if decisions[path].get("keep") == pause.LOCAL_NAME:
            continue  # the checked remote tree already leaves the other computer's case variant out
        data = pause.selected(root, path, decisions[path])
        if paths.TICKET.fullmatch(path):
            # Fable A3: a person's choice is the remote side of a normal merge against this machine's copy,
            # so the verifiers, history demotion and held ext apply; apply replays exactly these inputs. What
            # only this machine decides (key, Done, ext.sync) comes from its own copy, exactly as resolve does.
            original = document(path, data)
            mine = document(path, blob(root, ours[path])) if path in ours else {}
            chosen = original
            if decisions[path].get("keep") in ("mine", "theirs"):
                chosen = pause.local_decisions(original, mine)
            doc = merge_document(root, path, mine, mine, chosen, now)
            merges[path] = {"base": mine, "local": mine, "remote": chosen, "now": now}
            data = data if doc == original else encoded(doc)
            document(path, data)
        put(root, index, path, data)
    if base:  # without a common past nobody deleted anything
        _whole_tickets(root, index, ours, entries(root, remote), pause.deletable(root), merges, now)
    renumber(root, index, now, merges, held={Path(p).stem for p in ours if paths.TICKET.fullmatch(p)})
    tree = repo.git(root, "write-tree", index=index).stdout.decode().strip()
    validate_tree(root, tree)
    deletions(
        ours,
        entries(root, tree),
        root,
        allowed=pause.deletable(root),
        before=removals.recent(root, now, ours),
    )
    return tree, merges


def taken_tree(root, head, remote, index, now):
    """take-remote (a HISTORY pause: no usable merge base). The SAME merge authority as a normal merge, with this
    machine's HEAD as the base: every ticket the other computer has is merge_document(head, head, theirs with
    this machine's own decisions: key, Done, ext.sync), so the receiving core's verifiers decide every Won't do
    and verdict, remote-only history is demoted, held add-on values stay held; the counter only goes up; the
    reach gate, key renumbering (this machine's ids keep their keys), the tree checks and the deletion gate run
    as for a merge. Files only this machine has stay; nothing is removed. Returns (tree, merges): the tree is
    exactly what apply writes (apply replays `merges` under the locks)."""
    local_rows, remote_rows = entries(root, head), entries(root, remote)
    keys = [[], []]
    for side, rows in enumerate((local_rows, remote_rows)):
        for path in sorted(rows):
            if paths.TICKET.fullmatch(path):
                d = document(path, blob(root, rows[path]))
                keys[side].extend(merge._key_n(k) for k in [d.get("key"), *merge.old_keys_of(d)])
    reach_gate(root, counters_of(root, local_rows, remote_rows), keys, {})
    repo.git(root, "read-tree", head or "--empty", index=index)
    merges = {}
    for path in sorted(remote_rows):
        if not paths.allowed(path) or remote_rows[path] == local_rows.get(path):
            continue
        data = blob(root, remote_rows[path])
        if paths.TICKET.fullmatch(path):
            theirs = document(path, data)
            mine = document(path, blob(root, local_rows[path])) if path in local_rows else {}
            chosen = pause.local_decisions(theirs, mine) if mine else theirs
            doc = merge_document(root, path, mine, mine, chosen, now)
            merges[path] = {"base": mine, "local": mine, "remote": chosen, "now": now}
            data = data if doc == theirs else encoded(doc)
            document(path, data)
        elif path == "ticket-counter.json":
            mine = document(path, blob(root, local_rows[path])) if path in local_rows else {}
            data = encoded(merge.merge_counter({}, mine, document(path, data)))
            document(path, data)
        put(root, index, path, data)
    renumber(root, index, now, merges, held={Path(p).stem for p in local_rows if paths.TICKET.fullmatch(p)})
    tree = repo.git(root, "write-tree", index=index).stdout.decode().strip()
    validate_tree(root, tree)
    deletions(local_rows, entries(root, tree), root, allowed=pause.deletable(root))
    return tree, merges


def renumber(root, index, now, merges=None, *, held, live=False):
    tree = repo.git(root, "write-tree", index=index).stdout.decode().strip()
    rows = entries(root, tree)
    docs = {Path(p).stem: document(p, blob(root, e)) for p, e in rows.items() if paths.TICKET.fullmatch(p)}
    counter = incoming.strict_load(blob(root, rows.get("ticket-counter.json")) or b"{}")
    previous_counter = counter
    result = merge.renumber_key_clashes(docs, counter, now, held=held)
    if result is None:
        groups = {}
        for tid, doc in sorted(docs.items()):
            if doc.get("key"):
                groups.setdefault(doc["key"], []).append({"id": tid, "title": doc["title"]})
        clashes = {key: group for key, group in sorted(groups.items()) if len(group) > 1}
        if clashes:
            raise pause.Pause(
                "Ticket numbers need a person's choice",
                [f"tickets/{t['id']}.json" for group in clashes.values() for t in group],
                key_clashes=clashes,
            )
        raise pause.Pause("Ticket keys could not be combined", [f"tickets/{tid}.json" for tid in docs])
    changed, counter = result
    for tid, doc in changed.items():
        path = f"tickets/{tid}.json"
        if live:
            with tickets.sync_apply(root, tid):
                live, committed = repo.safe(root, path).read_bytes(), blob(root, rows[path])
                if hiding.view(root, path, live, committed) != committed:
                    raise Busy(f"{path}: busy")
                write(root, path, hiding.restore(root, path, encoded(doc), live))
        else:
            merges[path] = {"selected": doc, "now": now}
        put(root, index, path, encoded(doc))
    if changed or counter.get("last", 0) > previous_counter.get("last", 0):
        put(root, index, "ticket-counter.json", encoded(counter))
        if live:
            with tickets.sync_apply(root, "key"):
                write(root, "ticket-counter.json", encoded(counter))


def _note_arrived(root, path, current, data):
    """ORCH-5833: the cards this file brings were not asked on this computer; the core keeps which ones."""
    try:
        from orch import arrived
    except ImportError:  # an older orch: its cards have no such line
        return
    with contextlib.suppress(ValueError, RecursionError):
        arrived.note(
            root,
            path.split("/")[1].removesuffix(".json"),
            json.loads(current) if current else None,
            json.loads(data),
        )


def _note_synced(root, current, data, remote):
    """With the helper sandbox on, orch goes by its own note: a Done from another computer and a question that got a
    new number are noted before the file has them (startnote.synced). A lock that is busy: the next pass tries again.
    """
    from orch import startnote

    if not hasattr(startnote, "synced"):  # an older orch
        return
    try:
        startnote.synced(root, json.loads(current) if current else None, json.loads(data), remote)
    except (repo.CoreRefused, OSError):
        if not startnote.unreadable(root):  # a damaged note: nothing counts until a person looks
            raise Busy("the sandbox's note: busy") from None


def apply(root, old, new, state, merges=None):
    before, after = entries(root, old), entries(root, new)
    changed = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
    # Check the whole transaction before writing any path, including on recovery.
    for path in changed:
        if paths.TICKET.fullmatch(path) and path not in (merges or {}):
            raise Busy(f"{path}: busy")
    tids = {path.split("/")[1].removesuffix(".json") for path in changed if path.startswith("tickets/")}
    with contextlib.ExitStack() as locks:
        # Fable A2: hold every lock and check every path before the first write, so a refusal never leaves
        # half a transaction behind that the next stage would commit as local edits.
        for tid in [*sorted(tids), *(["key"] if "ticket-counter.json" in changed else [])]:
            locks.enter_context(tickets.sync_apply(root, tid))
        plan = []
        for path in changed:
            p = repo.safe(root, path)
            previous, data = blob(root, before.get(path)), blob(root, after.get(path))
            current = p.read_bytes() if p.is_file() and not repo.is_link(p) else None
            regular = not p.exists() or (stat.S_ISREG(p.lstat().st_mode) and p.stat().st_nlink == 1)
            seen = current  # what sync may show of it: its own words are compared as they were committed
            if regular and current not in (None, previous, data) and paths.TICKET.fullmatch(path):
                seen = next(
                    (v for v in (previous, data) if v and hiding.view(root, path, current, v) == v), current
                )
            if not regular or seen not in (previous, data):
                if unstageable(root, path):
                    # A local file stage keeps out (General, broken, too big, a link): it stays as it is and
                    # the merged version stays committed, so nothing is lost and nothing else waits for it.
                    state["skipped"].append(f"{path}: the local file cannot be synced; it was kept as it is")
                    # A Needs row too (needs.py), until the path applies again (_settle_unapplied).
                    unapplied = state.setdefault("unapplied", {})
                    unapplied.setdefault(path, datetime.now(UTC).isoformat().replace("+00:00", "Z"))
                    continue
                state["skipped"].append(f"{path}: busy")
                raise Busy(f"{path}: busy")
            if path in (merges or {}):
                inputs = merges[path]
                # On recovery an already-applied file uses the original local input.
                local = (
                    incoming.strict_load(previous or b"{}") if seen == previous else inputs.get("local", {})
                )
                if "selected" in inputs:
                    checked = merge_document(
                        root, path, {}, inputs["selected"], inputs["selected"], inputs["now"]
                    )
                else:
                    checked = merge_document(
                        root, path, inputs["base"], local, inputs["remote"], inputs["now"]
                    )
                if checked != incoming.strict_load(data):
                    raise Busy(f"{path}: busy")
            if seen == data:
                continue  # an interrupted apply already replaced this path
            if data is not None and current not in (None, previous) and paths.TICKET.fullmatch(path):
                data = hiding.restore(root, path, data, current)
            plan.append((path, p, current, data))
        for path, _, current, data in plan:
            if data is not None and paths.TICKET.fullmatch(path):
                _note_synced(root, current, data, (merges or {}).get(path, {}).get("remote"))
        for path, p, current, data in plan:
            if (p.read_bytes() if p.is_file() else None) != current:
                raise Busy(f"{path}: busy")  # a plain file writer slipped in since the check
            if data is not None and paths.TICKET.fullmatch(path):
                _note_arrived(root, path, current, data)
            try:
                if data is None:
                    p.unlink(missing_ok=True)
                else:
                    write(root, path, data)
            except PermissionError:
                raise Busy(f"{path}: busy") from None
    repo.git(root, "update-ref", "refs/heads/orch-state", new, old)
    repo.git(root, "read-tree", new)
    repo.git(root, "update-index", "--refresh", allowed_codes=(0, 1))


# Another pass runs: not a problem of this one. The words the core (orch.syncgate) refuses with, before this
# add-on's own lock does (ORCH-6542); a test holds the core's lock and compares.
BUSY = "orch is already syncing. Try again in a moment."


@contextlib.contextmanager
def step_lock(root):
    p = repo.safe(root, "run/sync/step.lock")
    with syncgate.hold(root, "step-lock"):
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if not _lock_stale(p):
                raise repo.Refused(BUSY) from None
            p.unlink(missing_ok=True)
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(procs.own_token())
    from .approval import manifest_cache

    token, hider = manifest_cache.set({}), hiding.hider_cache.set({})
    try:
        yield
    finally:
        manifest_cache.reset(token)
        hiding.hider_cache.reset(hider)
        p.unlink(missing_ok=True)


LOCK_EMPTY_AFTER = 10  # seconds: a holder writes its token right after creating the file


def _lock_stale(p):
    """True when the step lock's holder is verifiably gone, or the file holds no readable holder (a kill between
    creating it and writing the token) and is older than a holder needs to write one."""
    try:
        text = p.read_text(encoding="utf-8")
        age = time.time() - p.stat().st_mtime
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    parts = text.split()
    if not parts or not parts[0].isdigit():
        return age > LOCK_EMPTY_AFTER
    return procs.owner_dead(text)


KEPT_HISTORY = "refs/orch-sync/before-remote/"  # this machine's history before its first join of an address


def _first_root(root, head, tree, now):
    """The first join of an address starts a new history (the address never gets this machine's older commits).
    The older history stays reachable under KEPT_HISTORY, not only in the reflog; a pass that failed before its
    push left HEAD at such a start already, and the next pass reuses it instead of starting yet another one."""
    if head:
        parents = repo.git(root, "rev-list", "--parents", "-n", "1", head).stdout.split()
        if len(parents) == 1 and oid(root, head + "^{tree}") == tree:
            return head
        repo.git(root, "update-ref", KEPT_HISTORY + head, head)
    return commit(root, tree, [], now)


def _remote_moved(root, paused, remote_allowed):
    """A pause with no file to choose (a history pause, or remote files orch does not accept) clears by itself
    once the remote is no longer the commit it was about."""
    try:
        settings = cli.DEFAULTS | cli.read(root, "settings")
        if settings["mode"] != "remote" or not remote_allowed or not settings.get("remote"):
            return False
        repo.set_remote(root, cli.confirmed_remote(root, settings))
        repo.fetch(root)
        return oid(root, "refs/remotes/origin/orch-state") != paused.get("remote_sha")
    except Exception:  # noqa: BLE001 - offline or refused: the pause stays
        return False


def _run(root, reason, now, remote_allowed):
    try:
        previous, unreadable = cli.read(root, "state"), False
    except (ValueError, RecursionError):
        # ORCH-3832: a state file that cannot be read (bad bytes, broken JSON) must not stop every pass for good:
        # start from an empty state; this pass writes a good one again. A pause is found again by looking.
        previous, unreadable = {}, True
    paused = pause.verified_pause(root, previous)  # a planted or edited pause is none: look again
    previous = {**previous, "paused": paused}
    forced = pause.take_look_again(root)  # ORCH-3868: a person's Look again checks everything again
    looked = paused if forced else None
    if paused and not forced:
        # ORCH-3830: a pause with no file to choose has no answer here; a remote change is its way out
        nothing_to_choose = paused.get("kind") == pause.HISTORY or not paused["files"]
        if not (nothing_to_choose and _remote_moved(root, paused, remote_allowed)):
            return previous
    if paused:
        previous = {**previous, "paused": None}  # Look again, or the remote changed: look again
    state = previous | {"last_error": None, "skipped": [], "notices": [], "reason": reason}
    if unreadable:
        state["notices"].append("The sync state file could not be read; sync started it again")
    remote = started = seen = None
    try:
        repo.local_dir(root)
        settings = cli.DEFAULTS | cli.read(root, "settings")
        if settings["kind"] != "private":
            raise repo.Refused("Team sync is not available yet")
        if settings["mode"] == "off":
            return state
        network = settings["mode"] == "remote"
        if network and not remote_allowed:
            raise repo.Refused("Remote sync is preview-only")
        if network:
            cli.confirmed_remote(
                root, settings
            )  # settings.json is agent-writable: only the address a person chose
        seen = stagecache.look(root)
        idle = None if forced or unreadable else _idle(root, seen, previous, settings, network)
        if idle:  # ORCH-3868: nothing changed since the last clean pass: no git at all
            state.update(last_ok=now, skipped=list(previous.get("skipped") or []))
            write(root, "run/sync/state.json", encoded(state))
            history.record(root, now, idle, idle, None)
            return state
        repo.ensure(root)
        repo.recover(root)
        started = oid(root, "HEAD")  # for the history line: what this pass changed
        for attempt in range(2):
            head, remote, offline = oid(root, "HEAD"), None, False
            theirs = set()  # what the other computer changed since the common copy
            url = settings.get("remote")
            if network:
                if not url:
                    raise repo.Refused("A remote address is required")
                repo.set_remote(root, url)
                try:
                    repo.fetch(root)
                except repo.RemoteRefused:
                    raise  # a refused remote is reported as it is, never as offline
                except repo.Refused as e:
                    # ORCH-3834: the kind (offline, auth, not-found, timeout ...) is reported after the local merge
                    offline = getattr(e, "kind", None) or storage.OFFLINE
                if not offline:
                    remote = oid(root, "refs/remotes/origin/orch-state")
                    last = state.get("remote_sha") if state.get("remote_url") == url else None
                    if (
                        last
                        and not pause.choices(root, remote)
                        and (
                            not remote
                            or repo.git(
                                root, "merge-base", "--is-ancestor", last, remote, allowed_codes=(0, 1)
                            ).returncode
                        )
                    ):
                        if not remote or not entries(root, remote):
                            # emptied or made again: no file to choose; the way out is sending this copy
                            raise pause.Pause(pause.EMPTY_REMOTE, [], kind=pause.HISTORY)
                        raise pause.Pause("The remote history was rewritten", sorted(entries(root, remote)))
                    if remote:
                        common = (
                            repo.git(root, "merge-base", head, remote, allowed_codes=(0, 1)) if head else None
                        )
                        base = (common.stdout.decode().strip() or None) if common else None
                        before, after = entries(root, base), entries(root, remote)
                        theirs = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
                        checked_ref = remote
                        if pause.choices(root, remote):
                            with tempfile.TemporaryDirectory(dir=repo.local_dir(root)) as folder:
                                checked_ref = pause.checked_tree(root, remote, Path(folder) / "index")
                        result = incoming.check(
                            root,
                            checked_ref,
                            base=base,
                            local=head,
                            gone=_renamed_away(root),
                            deletable=pause.deletable(root),
                            before=removals.recent(root, now, entries(root, head)),
                        )
                        problems = [
                            p
                            for p in result.problems
                            if p.code != "held-ext"
                            and not (
                                p.code == "cannot-check"
                                and not pause.findings(
                                    root, p.path, blob(root, entries(root, checked_ref)[p.path])
                                )
                            )
                        ]
                        if problems:
                            files = [p.path for p in problems if p.path]
                            if any(p.code == "needs-confirm" for p in problems):
                                files.extend(p for p in entries(root, base) if p not in entries(root, remote))
                            raise pause.Pause(
                                problems[0].message, files, case_names=_case_names(root, head, problems)
                            )
                        for path, chosen in pause.choices(root, remote).items():
                            if chosen.get("keep") == pause.LOCAL_NAME:
                                state["notices"].append(
                                    f"Kept your file name {Path(str(chosen.get('local'))).name}; the other "
                                    f"computer's {Path(path).name} is not applied."
                                )
                        if not result.commit:
                            raise repo.Refused("Incoming state has no checked commit")
                        if checked_ref == remote:
                            remote = result.commit
                        validate_tree(root, result.commit)
            scratch_root = repo.safe(root, "run/tmp-sync")
            repo.make_folder(root, scratch_root)
            with tempfile.TemporaryDirectory(dir=scratch_root) as scratch:
                index = Path(scratch) / "index"
                with syncgate.hold(root):
                    pending = cli.read(root, "pending")
                    if pending and not offline:
                        if (
                            pending["old"] == head
                            and pending.get("url") == url
                            and pending.get("remote") == remote
                        ):
                            validate_tree(root, pending["new"])
                            if "merges" not in pending:
                                raise Busy("Pending merge needs a fresh check: busy")
                            apply(root, head, pending["new"], state, pending["merges"])
                            _count_removed(root, now, head, pending["new"])
                            head = pending["new"]
                        repo.safe(root, "run/sync/pending.json").unlink()
                    tree = stage(root, head, index, state, now, theirs)
                    if network:
                        check_unsent(root, tree, url, state)
                    if not head or tree != oid(root, head + "^{tree}"):
                        new = commit(root, tree, [head], now)
                        repo.git(root, "update-ref", "refs/heads/orch-state", new, head or "0" * 40)
                        head = new
                    repo.git(root, "read-tree", head)
                if network and not offline:
                    first = state.get("remote_url") != url
                    parent = _first_root(root, head, tree, now) if first else head
                    merges = {}
                    new = parent
                    if (
                        remote
                        and repo.git(
                            root, "merge-base", "--is-ancestor", remote, parent, allowed_codes=(0, 1)
                        ).returncode
                    ):
                        tree, merges = merged_tree(root, parent, remote, index, now, first=first)
                        can_forward = (
                            first
                            or not repo.git(
                                root, "merge-base", "--is-ancestor", parent, remote, allowed_codes=(0, 1)
                            ).returncode
                        )
                        if can_forward and tree == oid(root, remote + "^{tree}"):
                            new = remote
                        else:
                            new = commit(root, tree, [parent, remote], now)
                    if new != head:
                        write(
                            root,
                            "run/sync/pending.json",
                            encoded(
                                {
                                    "old": head,
                                    "new": new,
                                    "url": url,
                                    "remote": remote,
                                    "merges": merges,
                                }
                            ),
                        )
                        with syncgate.hold(root):
                            apply(root, head, new, state, merges)
                            _count_removed(root, now, head, new)
                        repo.safe(root, "run/sync/pending.json").unlink()
                        head = new
                if not network:
                    break
                if offline:
                    raise repo.Refused(offline)
                if head == remote:
                    state.update(remote_sha=head, remote_url=url)
                    break
                # A push transfers history, not just the current tree. Validate every
                # outgoing tree, scanning full blob bytes (including unchanged blobs).
                head = sendable(root, head, remote, now)
                revisions = [head] + (["--not", remote] if remote else [])
                for outgoing in repo.git(root, "rev-list", *revisions).stdout.decode().splitlines():
                    validate_tree(root, outgoing)
                try:
                    pushed = repo.push(root, head, remote)
                except repo.RemoteRefused:
                    raise
                except repo.Refused as e:
                    raise repo.Refused(getattr(e, "kind", None) or storage.OFFLINE) from None
                if pushed:
                    state.update(remote_sha=head, remote_url=url)
                    break
                if attempt:  # rejected twice: someone keeps pushing first; next tick
                    raise repo.Refused(storage.OFFLINE)
        state["last_ok"] = now
        if cli.read(root, "delete-files"):  # a whole pass went through: a person's Delete them is used up
            write(root, "run/sync/delete-files.json", encoded({}))
    except (ValueError, OSError, CoreRefused) as e:
        state["last_error"] = str(e)
        if isinstance(e, pause.Pause):
            pause.capture(root, state, e, remote, now)
            pause.kept_since(state, looked)
        if isinstance(e, Busy):
            repo.safe(root, "run/sync/pending.json").unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001 - Fable A4/B14: hostile data must never crash every tick unseen
        state["last_error"] = f"Sync stopped: {type(e).__name__}"
    head, remote = oid(root, "HEAD") if repo.safe(root, ".git").is_dir() else None, None
    if head:
        remote = oid(root, "refs/remotes/origin/orch-state")
    _settle_unapplied(root, state, head)
    counts = (
        repo.git(root, "rev-list", "--left-right", "--count", f"{head}...{remote}").stdout.split()
        if head and remote
        else [int(repo.git(root, "rev-list", "--count", head).stdout) if head else 0, 0]
    )
    state.update(ahead=int(counts[0]), behind=int(counts[1]))
    write(root, "run/sync/state.json", encoded(state))
    history.record(root, now, started, head, state["last_error"])
    try:
        clean = state["last_error"] is None and not state.get("unapplied") and head
        blobs = {p: e[1] for p, e in entries(root, head).items()} if clean else None
    except Exception:  # noqa: BLE001 - only the cache: the next pass is a full one
        blobs = None
    if blobs is not None:
        stagecache.save(root, seen, head, blobs)
        _full[str(root)] = time.monotonic()
    else:
        stagecache.forget(root)
    return state


FULL_EVERY = (
    3600.0  # seconds: an idle shortcut never stands in for a full pass (every check) longer than this
)
_full = {}  # {workspace: monotonic time of this process's last full pass}: in memory, like the stage cache


def _idle(root, seen, previous, settings, network):
    """ORCH-3868: the commit of the last clean pass when this pass has nothing to do: every file it would stage,
    every control file and the state repository are as that pass left them, and (remote) the remote still points
    at that commit (one probe, no fetch). None = do the full pass, which also reports any problem."""
    if previous.get("last_error") or previous.get("unapplied") or not previous.get("last_ok"):
        return None
    # only a process that did a full pass itself within FULL_EVERY (the loop): a one-off `orch sync now` always does
    # the full pass, and even a change that kept every file time hides for an hour at most
    last = _full.get(str(root))
    if last is None or time.monotonic() - last > FULL_EVERY:
        return None
    head = stagecache.unchanged(root, seen)
    if not head:
        return None
    if network:
        if previous.get("remote_url") != settings.get("remote") or previous.get("remote_sha") != head:
            return None
        try:
            if repo.remote_tip(root) != head:
                return None
        except (ValueError, OSError):
            return None
    return head


def _count_removed(root, now, head, new):
    """ORCH-5834: what this pass took away here counts for a day."""
    removals.note(root, now, entries(root, head), entries(root, new), pause.deletable(root))


def _case_names(root, head, problems):
    """{incoming path: this machine's path} for each incoming name that differs from a local one only in case."""
    mine = {incoming._fold(p): p for p in entries(root, head)} if head else {}
    out = {}
    for p in problems:
        if p.message == pause.CASE_PROBLEM and mine.get(incoming._fold(p.path)) not in (None, p.path):
            out[p.path] = mine[incoming._fold(p.path)]
    return out or None


def _renamed_away(root):
    """Local files a person renamed (orch sync resolve --rename-local) that are gone from this disk: the next
    stage commits the rename before the merge, so they clash with no incoming name."""
    return {
        p for p in cli.read(root, "renamed") if paths.allowed(p) and not os.path.lexists(repo.safe(root, p))
    }


def _settle_unapplied(root, state, head):
    """Drop the paths that apply again: the live file now holds the committed version, e.g. after the local
    file became syncable and was committed. Never raises."""
    pending = state.get("unapplied")
    if not isinstance(pending, dict) or not pending:
        state.pop("unapplied", None)
        return
    try:
        rows = entries(root, head)
    except (ValueError, OSError):
        return
    for path in list(pending):
        try:
            p = repo.safe(root, path)
            live = p.read_bytes() if p.is_file() and not repo.is_link(p) else None
            data = blob(root, rows.get(path))
            if live == data or (live and data and hiding.view(root, path, live, data) == data):
                pending.pop(path)
        except (ValueError, OSError):
            continue
    if not pending:
        state.pop("unapplied", None)


def run_once(root, reason, *, now=None):
    remote_allowed = cli.remote_allowed()
    root = Path(root)
    now = now or datetime.now(UTC).isoformat().replace("+00:00", "Z")
    try:
        repo.local_dir(root)
        with step_lock(root):
            return _run(root, reason, now, remote_allowed)
    except (ValueError, OSError, CoreRefused) as e:
        # A competing step owns state.json too; do not overwrite its result.
        return {"last_error": str(e), "skipped": [], "reason": reason}
    except Exception as e:  # noqa: BLE001 - fail closed with a visible error, never a traceback loop
        return {"last_error": f"Sync stopped: {type(e).__name__}", "skipped": [], "reason": reason}
