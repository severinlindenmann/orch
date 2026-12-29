"""A peer's add-on value is used here only after a person allows it: content addressed, never inferred from ticket text."""

import contextvars
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from orch import addons, statefile, syncgate, tickets

from . import cli, records, repo

manifest_cache = contextvars.ContextVar("sync_manifests", default=None)
MAX_EXT = 64  # add-on blocks per ticket (Fable B4)


def manifests():
    cached = manifest_cache.get()
    if cached is None:
        return addons.discover()
    if "value" not in cached:
        cached["value"] = addons.discover()
    return cached["value"]


def canonical(value):
    """The exact bytes digest() hashes."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


MAX_HELD = 512  # held add-on changes in all tickets together (Opus hard3 #5): more pauses sync
_TID = re.compile(r"t_[a-z0-9]{6,16}")


def _block_ok(root, tid, data):
    """A held block (an old one may still carry a mac field: ignored) for exactly ticket `tid`."""
    return isinstance(data, dict) and data.get("ticket") == tid and isinstance(data.get("addon"), str)


LOCAL_EXT = "run/sync/local-ext.json"
LOCAL_EXT_SCHEMA = "orch.sync-local-ext/1"
LOCAL_EXT_BYTES = 16 * 1024 * 1024


def local_ext(root):
    """(this machine's own add-on value digests per ticket, True) from the record this add-on wrote; ({}, False)
    when it is missing or unreadable. The automation add-on reads the same record and refuses every add-on value
    of a ticket while it is not there. Old records with mac or counter fields load as before (fields ignored)."""
    p = repo.safe(root, LOCAL_EXT)
    data = statefile.read_json(p, None, kind=None, max_bytes=LOCAL_EXT_BYTES)
    if not isinstance(data, dict) or data.get("schema") != LOCAL_EXT_SCHEMA:
        return {}, False
    known = data.get("tickets")
    if not isinstance(known, dict):
        return {}, False
    return known, True


def write_local_ext(root, known):
    """Write the record of this machine's own add-on values."""
    from .step import encoded, write

    write(root, LOCAL_EXT, encoded({"schema": LOCAL_EXT_SCHEMA, "tickets": known}))
    return True


def start_local_ext(root):
    """Only when sync is first turned on here (core adopted this machine's tickets): an empty record, unless
    one is already there."""
    if not os.path.lexists(repo.safe(root, LOCAL_EXT)):
        write_local_ext(root, {})


def held(root, tid=None):
    """The held add-on changes: of one ticket (its files only, never a scan of every block), or of all. An
    unreadable or misshapen file is no held change (it is removed: it can only be stale)."""
    folder = repo.safe(root, "run/sync/held")
    if not folder.exists():
        return []
    if tid is not None and not _TID.fullmatch(str(tid)):
        return []
    out = []
    for p in sorted(folder.glob(f"{tid}-*.json" if tid else "t_*.json")):
        owner = p.name.split("-", 1)[0]
        data = statefile.read_json(p, None, kind=None, max_bytes=1024 * 1024)
        if _block_ok(root, owner, data):
            out.append((p, {k: v for k, v in data.items() if k != "mac"}))
        else:
            p.unlink(missing_ok=True)
    return out


def _held_count(root):
    folder = repo.safe(root, "run/sync/held")
    return sum(1 for _ in folder.glob("t_*.json")) if folder.exists() else 0


def filter_ticket(root, path, doc, local, remote):
    from .step import encoded, write

    tid = Path(path).stem
    ignored = cli.read(root, "ignored").get(tid, {})
    ignored = ignored if isinstance(ignored, dict) else {}
    installed = manifests()
    old, new = local.get("ext", {}), remote.get("ext", {})
    known, known_ok = local_ext(root)
    # Record provenance BEFORE publishing any incoming ticket. A crash can only refuse more work. A missing or
    # broken record is never started again here: automation refuses every add-on value while it is broken.
    if known_ok and tid not in known:
        known[tid] = {name: digest(value) for name, value in old.items()}
        write_local_ext(root, known)
    ext = dict(doc.get("ext", {}))
    names = set(old) | set(new)
    if len(names) > MAX_EXT:
        from .pause import Pause

        raise Pause(f"Ticket has too many add-on blocks: {path}", [path])
    current = held(root, tid)  # read once for this ticket
    # a name with a waiting candidate is looked at too: when neither side has it any more, the candidate goes
    for name in sorted(names | {b["addon"] for _, b in current}):
        if name == "sync" or installed.get(name, {}).get("ticket_ext_inert") is True:
            continue
        candidates = [(p, b) for p, b in current if b.get("addon") == name]
        if old.get(name) == new.get(name):
            for p, _ in candidates:  # #540: the peer went back to this machine's value: nothing waits now
                p.unlink(missing_ok=True)
            continue
        value = new.get(name)
        block = {"ticket": tid, "addon": name, "value": value, "hash": digest(value)}
        since = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        # One current candidate per ticket/add-on; an older candidate is gone.
        for p, previous in candidates:
            if previous.get("hash") == block["hash"]:
                since = previous.get("since", since)
            p.unlink(missing_ok=True)
        block["since"] = since
        # A peer's value never enters this machine's ticket without a person (approve writes it); the choice
        # is never replayed by a merge (B12/#540). The ignored row needs its record.
        if not records.ok(root, "ignore", f"{tid}:{name}:{block['hash']}", ignored.get(name)):
            if _held_count(root) >= MAX_HELD:
                from .pause import Pause

                raise Pause("Too many synced add-on changes wait for a person", [path])
            write(root, f"run/sync/held/{tid}-{digest(block)}.json", encoded(block))
        if name in old:
            ext[name] = old[name]
        else:
            ext.pop(name, None)
    if ext or "ext" in local:
        doc["ext"] = ext
    else:
        doc.pop("ext", None)
    if "sessions" in local:
        doc["sessions"] = local["sessions"]
    else:
        doc.pop("sessions", None)
    return doc


def _record(root, tid, addon, value, by):
    """ORCH-6687: with the helper sandbox on, a field an add-on starts work on counts only when orch recorded who set
    it. The caller proved that a person allows this value; called before it is in the file."""
    from orch import startnote

    if isinstance(value, dict):
        startnote.field_set(root, tid, addon, value, by)
        for name in startnote.recorded_fields(root):
            owner, _, key = name.partition(".")
            if owner == addon and key not in value:
                startnote.field_gone(root, tid, addon, key)
    else:
        startnote.field_gone(root, tid, addon)


def _exactly(root, tid, block, shown, args):
    """ORCH-6688: a choice counts only for the change its line named (`shown`, the code of that line)."""
    from . import heldline

    line, code = heldline.look(root, tid, block, manifests())
    if shown == code:
        return
    if getattr(args, "cmd", None) != "approve":  # a click: the page shows the new line itself
        raise repo.Refused(heldline.CHANGED)
    why = "This changed since you saw it. Nothing was used or ignored." if shown else "Look at it first."
    step = heldline.command(tid, block["addon"], code, getattr(args, "ignore", False))
    raise repo.Refused(f"{why}\n{line}\nNext, for exactly this: {step}")


def approve(root, tid, addon, args, shown=None):
    from orch import ownerpick

    from .step import document, encoded, step_lock, write

    # the page's one-time proof or a terminal outside a helper; a name in --by alone is none. Used up, needed or not
    person = ownerpick.person_here(root, getattr(args, "by", None))
    if not _TID.fullmatch(str(tid)):
        raise repo.Refused("No single held change for this ticket and add-on")
    with step_lock(root), syncgate.hold(root), tickets.sync_apply(root, tid):
        candidates = [(p, b) for p, b in held(root, tid) if b["addon"] == addon]
        if len(candidates) != 1:
            raise repo.Refused("No single held change for this ticket and add-on")
        p, block = candidates[0]
        _exactly(root, tid, block, shown, args)
        hashed = digest(block["value"])
        # Fable B12: Ignore and Allow are different decisions.
        kind = "ignore" if getattr(args, "ignore", False) else "allow"
        entry = records.make(
            root, kind, f"{tid}:{addon}:{hashed}", {"ticket": tid, "addon": addon, "hash": hashed}
        )
        if kind == "ignore":
            ignored = cli.read(root, "ignored")
            if not isinstance(ignored.get(tid), dict):
                ignored[tid] = {}
            ignored[tid][addon] = entry
            write(root, "run/sync/ignored.json", encoded(ignored))
            p.unlink()
            return {"ignored": addon, "ticket": tid}
        path = f"tickets/{tid}.json"
        doc = document(path, repo.safe(root, path).read_bytes())
        ext = doc.setdefault("ext", {})
        if block["value"] is None:
            ext.pop(addon, None)
        else:
            ext[addon] = block["value"]
        document(path, encoded(doc))
        if person:
            _record(root, tid, addon, block["value"], tickets.acting_by(args))
        # #540: the choice is used once, here (the value is written into this machine's ticket now).
        store = cli.read(root, "approved")
        if not isinstance(store.get(tid), dict):
            store[tid] = {}
        store[tid][addon] = entry
        write(root, "run/sync/approved.json", encoded(store))
        known, known_ok = local_ext(root)  # this machine's own value now (the automation add-on reads it)
        if known_ok and isinstance(known.get(tid), dict):
            if (
                block["value"] is None
            ):  # a removal: no own value any more (absent, as for a ticket without it)
                known[tid].pop(addon, None)
            else:
                known[tid][addon] = hashed
            write_local_ext(root, known)
        write(root, path, encoded(doc))
        p.unlink()
    return {"approved": addon, "ticket": tid}
