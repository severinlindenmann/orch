"""`orch sync`: local settings, one-shot sync, the background loop (start/stop/status/now) and the person's choices."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import secrets
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from orch import statefile
from orch.errors import Refused as CoreRefused
from orch.net import when as local_when
from orch.plainargs import PlainParser

from . import problems, repo, said
from .settings import DEFAULTS, minutes

ACT_VERBS = (
    "status",
    "check",
    "set",
    "now",
    "look-again",
    "use-public",
    "keep-mine",
    "keep-theirs",
    "include",
    "leave-out",
    "delete-them",
    "allow",
    "ignore",
    "leave-deleted",
    "restored",
    "undo-address",
    "keep-address",
    # the encrypted copy's card (safecopy.py); copy-code only through the dashboard's own route
    "copy-places",
    "copy-on",
    "copy-off",
    "copy-now",
    "copy-code",
    "copy-written",
)


def remote_allowed():
    """PR 4's sync step must call this on every run, before remote operations."""
    return os.environ.get("ORCH_SYNC_REMOTE_PREVIEW") == "1"


def read(root, name):
    p = repo.safe(root, f"run/sync/{name}.json")
    notes = []
    data = statefile.read_json(p, kind=None, notes=notes)  # utf-8 on every OS, a byte order mark is skipped
    if notes or not isinstance(data, dict):
        raise repo.Refused("Invalid local sync settings or state")
    return data


def safe_address(url):
    address = urlsplit(url)
    return urlunsplit(address._replace(netloc=address.netloc.rsplit("@", 1)[-1]))


def consent(settings):
    """What turning sync on means, in plain words: what, where, how often, and that it can be turned off."""
    if settings["mode"] == "local":
        where, often = (
            "on this computer only; nothing leaves it",
            "every 5 minutes at most, when something changed",
        )
    else:
        where = f"on this computer and at {safe_address(settings.get('remote') or '')}"
        often = f"every {minutes(settings)} minutes"
    return (
        "Sync keeps a copy of your tickets and their files in .orch. It never copies secrets or private files "
        f"(settings, chat, keys and passwords stay here). Where: {where}. How often: {often}. "
        "You can turn it off any time: orch sync set --mode off"
    )


def copy_line(c):
    """The encrypted copy in one line."""
    if not c["on"]:
        return "Encrypted copy: off. Turn it on: orch sync copy on <folder>"
    line = f"Encrypted copy: on, once a day, in {c['folder']}. Last copy: {local_when(c['last_ok']) if c['last_ok'] else 'none yet'}."
    if c["last_ok"]:
        line += f" {c['files']} files."
    if c["left_out"]:
        line += f" Left out: {c['left_out']} links or files named like a key{_first(c.get('left_out_names'), c['left_out'])}."
    if c.get("held"):  # a copy state written by an older orch has no such key
        it = "it" if c["held"] == 1 else "them"
        line += (
            f" Not copied this time: {c['held']} {'file' if c['held'] == 1 else 'files'} another program holds or orch may not read"
            f"{_first(c.get('held_names'), c['held'])}. Close {it}; the next copy takes {it}."
        )
    if c["last_error"]:
        line += f" Problem: {c['last_error']}"
    if not c["code_seen"] and not c["no_key"] and not c.get("key_damaged"):
        line += " Write down your recovery code, without it nobody can read the copy: orch sync copy code"
    return line


def _first(names, count):
    """ ": a, b and 3 more" of the names of `count` files; "" for none."""
    from .act import SAID, plain

    if not names:
        return ""  # a copy made before orch kept the names
    named = names[:SAID]
    return (
        ": "
        + ", ".join(map(plain, named))
        + (f" and {count - len(named)} more" if count > len(named) else "")
    )


def copy_soon(root):
    """The background loop looks now: True when it runs."""
    from . import loop, service

    service.set_idle(root, False)
    if service.running_pid(root) is None:
        return service.ensure_running(root) is not None
    loop.wake_up(root)
    return True


def copy_on(root, folder):
    """(status, does the background loop run and make the first copy?)"""
    from . import safecopy

    result = safecopy.turn_on(root, folder)
    safecopy.ask_now(root)  # also when the same folder was chosen again: a fresh copy, at once
    return result, copy_soon(root)


def copy_off(root):
    from . import loop, safecopy, service

    result = safecopy.turn_off(root)
    if (DEFAULTS | read(root, "settings"))["mode"] == "off":
        service.set_idle(root, True)
        if service.running_pid(root):
            loop.wake_up(root)  # nothing left to do: it ends
    return result


def _copy(root, args):
    """`orch sync copy ...`: (result for --json, the line a person reads)."""
    import getpass

    from . import safecopy
    from .act import plain

    if args.what == "on":
        result, running = copy_on(root, args.folder)
        first = (
            "The first copy is made in the background."
            if running
            else "Nothing runs in the background here. Make the first copy: orch sync copy now"
        )
        return result, f"{first}\n{copy_line(result)}"
    if args.what == "off":
        return copy_off(root), "The encrypted copy is off. What was copied stays in its folder."
    if args.what == "now":
        result = safecopy.run(root)
        return result, copy_line(result)
    if args.what == "code":
        from orch import tickets

        if tickets.agent_tool():
            raise repo.Refused(
                "The recovery code is for the person only. Ask them to open Settings, Backup and press Show code."
            )
        if not sys.stdout.isatty():  # never into a log, a chat or a file
            raise repo.Refused(
                "The recovery code is only shown in a terminal. Run it there yourself: orch sync copy code"
            )
        code = safecopy.recovery_code(root)
        text = f"{code}\nWrite it down or put it in your password manager, not on this computer only."
        return {"code": code}, text
    if args.what == "restore":
        if sys.stdin.isatty():
            code = getpass.getpass("Recovery code: ")
        else:
            code = sys.stdin.readline()
        with _ends_cleanly():
            try:
                r = safecopy.restore(root, args.folder, code, args.day)
            except safecopy.Missing as e:
                if not e.rest or not _restore_the_rest(e.names):
                    raise
                r = safecopy.restore(root, args.folder, code, args.day, rest=True)
        text = f"Restored {_n(r['tickets'], 'ticket')}, {_n(r['files'], 'file')} in all, as of {local_when(r['made_at'])}."
        if r["missing"]:
            back = "the file is" if len(r["missing"]) == 1 else "the files are"
            text += f" Missing{_first(r['missing'], len(r['missing']))}. Run it again when {back} back."
        if r["kept"]:
            one = len(r["kept"]) == 1
            text += f" {_n(len(r['kept']), 'file')} {'was' if one else 'were'} already here and {'stays as it is' if one else 'stay as they are'}."
        if r["failed"]:
            text += f" Damaged or not possible here{_first(r['failed'], len(r['failed']))}."
        if r["no_notes"]:
            text += (
                " This copy does not say which answers orch refused. Read the restored answers before you turn the "
                "helper sandbox on: a helper may have written one."
            )
        if r.get("again"):  # the files an earlier restore went on without
            return r, f"{text}\nSee them: orch ticket list"
        for old, new in r["renamed"]:
            text += f" {plain(old)} is here as {plain(new)}: this computer reads its name as that of another file."
        if r["starter_removed"]:
            text += " The unused starter task made way for them."
        return r, f"{text}\n{set_again(root, r)}\nSee them: orch ticket list"
    result = safecopy.status(root)
    return result, copy_line(result)


def _restore_the_rest(names):
    """Names what is missing and asks. The question goes to stderr, so --json stays clean; no answer means no."""
    from . import safecopy

    print(
        f"{safecopy.missing_line(names)}\nRestore everything else now? [y/N] ",
        end="",
        file=sys.stderr,
        flush=True,
    )
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def _n(count, one):
    return f"{count} {one}{'' if count == 1 else 's'}"


@contextlib.contextmanager
def _ends_cleanly():
    """A terminal that is closed, or a polite end (kill), takes the restore's readable folder away as Ctrl+C does."""
    import signal
    import threading

    def end(*_):
        raise SystemExit(1)

    names = ("SIGTERM", "SIGHUP") if threading.current_thread() is threading.main_thread() else ()
    # one that is ignored (nohup) stays ignored
    names = [
        n for n in names if hasattr(signal, n) and signal.getsignal(getattr(signal, n)) != signal.SIG_IGN
    ]
    old = {n: signal.signal(getattr(signal, n), end) for n in names}
    try:
        yield
    finally:
        for n, was in old.items():
            signal.signal(getattr(signal, n), was)


def set_again(root, r):
    """What a restore can't bring back, said after it (ORCH-5202)."""
    from orch import config

    lines = [
        "Set again on this computer (the copy does not hold them):",
        "- settings: your AI tool, the workspace name, the add-ons and their choices",
    ]
    if r["code"] and r["code"] != config.workspace_code(root):
        lines.append(
            f"- the ticket code, so new tickets go on as {r['code']}: orch config set workspace.code {r['code']}"
        )
    lines += [
        "- logins and keys",
        "- the encrypted copy: orch sync copy on <folder>. It gets a new recovery code, write that one down.",
        "Your private notes are not in the copy either.",
    ]
    if r["synced"]:
        lines.append(
            'History: this workspace was synced before. Lines orch can\'t prove are your own stay "not verified here".'
        )
    return "\n".join(lines)


def status_line(s):
    """How Backup stands, in words, and the next step on a second line."""
    step = said.after("", "orch sync needs" if s.get("paused") else "orch sync now")
    copy = f" {copy_line(s['copy'])}" if (s.get("copy") or {}).get("on") else ""
    if s["mode"] == "off":
        return "Sync is off." + copy + step
    if not s["running"]:
        run = "not running (orch sync start)"
    elif s.get("next_run"):
        run = f"running, next {local_when(s['next_run'])}"
    else:
        run = "running, first pass now"  # next_run is written once a pass ends
    return (
        f"Sync: {s['mode']}, every {s['interval']} minutes, {run}. Last synced: {local_when(s['last_ok']) if s['last_ok'] else 'never'}. "
        f"Paused: {'yes' if s['paused'] else 'no'}."
        + (
            f" Problem: {problems.status_line(s['last_error']) or error_words(s['last_error']) or s['last_error']}"
            if s["last_error"]
            else ""
        )
        + (
            f" {address_change_text(s['address_change'])} Undo: orch sync address undo. Keep: orch sync address keep."
            if s.get("address_change")
            else ""
        )
        + (f" {s['not_synced']}" if s.get("not_synced") else "")
        + copy
    ) + step


def needs_text(rows):
    """What `orch sync needs` says to a person: one line per choice, with the command that answers it."""
    if not rows:
        return "Nothing waits for you in Backup."
    return "\n".join(f"{r['title']}: {r['text']}\n  {r['cli']}" for r in rows)


def save_settings(root, settings):
    target = repo.safe(root, "run/sync/settings.json")
    # Windows: a reader holding the file open is waited out
    statefile.write_json(target, settings, indent=None, fsync=True)


ADDRESS = "run/sync/address.json"  # the address the person chose (set / use-public), written by apply_set
# seconds `orch sync now` waits for the running loop's pass before it says "in the background"
NOW_WAIT = 120.0
NOW_POLL = 0.2
ADDRESS_CHANGE = "run/sync/address-change.json"  # #941: a remote address change the person has not seen yet
UNCONFIRMED = (
    "Backup found an address you did not choose and did not use it. Choose where to back up in Settings."
)


class Unconfirmed(repo.RemoteRefused):
    """settings.json names a remote the person never chose (no address record for it): no network."""

    def __init__(self):
        super().__init__(UNCONFIRMED)


def _address_record(address):
    return {"sha256": hashlib.sha256(address.encode()).hexdigest()}


def approve_address(root, address):
    """Record exactly the address the person's choice applies. Only apply_set calls it."""
    from .step import encoded, write

    write(root, ADDRESS, encoded(_address_record(address)))


def revoke_address(root):
    """The person left remote: remove the address record (sync stops using the address)."""
    try:
        repo.safe(root, ADDRESS).unlink(missing_ok=True)
    except (OSError, repo.Refused):  # a planted folder or link
        raise repo.Refused(
            "orch could not remove the sync address record. Sync is stopped; ask the owner to clear it."
        ) from None


def address_confirmed(root, address):
    """True only when `address` is exactly the one the address record names. A missing or unreadable record
    confirms nothing. An old record with mac or counter fields loads as before (those fields are ignored)."""
    if not isinstance(address, str) or not address:
        return False
    try:
        data = statefile.read_json(repo.safe(root, ADDRESS), None, kind=None)
    except (ValueError, OSError):
        return False
    return isinstance(data, dict) and data.get("sha256") == _address_record(address)["sha256"]


def confirmed_remote(root, settings):
    """The remote of remote mode, only when the person confirmed exactly it (address_confirmed); else refused before
    any network call. Every remote-mode path (step, pause choices) asks this first."""
    url = settings.get("remote")
    if not url:
        raise repo.Refused("A remote address is required")
    if not address_confirmed(root, url):
        raise Unconfirmed()
    return url


def address_change(root):
    """{old, new, by, at} of a remote address change that waits for the person's Undo or Keep, else None."""
    try:
        data = statefile.read_json(repo.safe(root, ADDRESS_CHANGE), None, kind=None)
    except (ValueError, OSError, repo.Refused):
        return None
    if not isinstance(data, dict) or not all(
        isinstance(data.get(k), str) and data[k] for k in ("old", "new")
    ):
        return None
    return {
        "old": data["old"],
        "new": data["new"],
        "by": str(data.get("by") or ""),
        "at": str(data.get("at") or ""),
    }


def address_change_text(change):
    """The plain line for a change ({old, new} as safe addresses or full ones)."""
    return f"Backup now sends to {safe_address(change['new'])} (was {safe_address(change['old'])})."


def _drop_address_change(root):
    with contextlib.suppress(OSError, repo.Refused):
        repo.safe(root, ADDRESS_CHANGE).unlink(missing_ok=True)


def _now_iso():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _note_address_change(root, old, new, args):
    """#941: remote mode moved from `old` to `new`. A change that waits keeps its first old address (A to B to C
    says C, was A); going back to that address clears it. Recorded in the history with who changed it."""
    from orch import tickets

    from . import history
    from .step import encoded, write

    waiting = address_change(root)
    first = waiting["old"] if waiting else old
    by = tickets.acting_by(args)
    now = _now_iso()
    history.note(
        root, now, f"{by} changed where sync sends to: {safe_address(new)} (was {safe_address(old)})"
    )
    if new == first:
        _drop_address_change(root)
        return
    write(root, ADDRESS_CHANGE, encoded({"old": first, "new": new, "by": by, "at": now}))


def answer_address_change(root, settings, undo, args):
    """The person's Undo (sync sends to the old address again) or Keep (the new address stays) of a change."""
    from orch import tickets

    from . import history

    change = address_change(root)
    if not change:
        raise repo.Refused("No sync address change waits for you. See where sync sends to: orch sync status")
    by = tickets.acting_by(args)
    if undo:
        if settings.get("mode") != "remote":
            _drop_address_change(root)
            raise repo.Refused("Sync is not set to an address any more, so there is nothing to undo.")
        # the old address was the person's own choice before (a public one included): choosing it again
        apply_set(root, settings, "remote", change["old"], args=args, public=True, undo=True)
        history.note(
            root, _now_iso(), f"{by} undid the address change: sync sends to {safe_address(change['old'])}"
        )
        return {
            "remote": safe_address(change["old"]),
            "text": f"Sync sends to {safe_address(change['old'])} again.",
        }
    _drop_address_change(root)
    history.note(root, _now_iso(), f"{by} kept the new sync address {safe_address(change['new'])}")
    return {
        "remote": safe_address(change["new"]),
        "text": f"Sync keeps sending to {safe_address(change['new'])}.",
    }


class PublicAddress(repo.Refused):
    """A public address on a plain choice: never used then (the person's use-public choice is a separate one)."""

    def __init__(self, address):
        super().__init__(
            "This sync address is public. Anyone can read your tickets. Choose it in the dashboard "
            "(Settings, Add-ons, Backup), or add --public"
        )
        self.address = address


def _remote_gate(root, address, args, public):
    """Every path that sets a remote passes here: the address's visibility is probed every time (a cached answer
    is agent-writable, M1) and a public address is only ever used on the person's use-public choice. Returns the
    probed visibility."""

    from .visibility import remote_visibility

    visibility = remote_visibility(address)
    if visibility == "public" and not public:
        raise PublicAddress(address)
    return visibility


def apply_set(
    root,
    settings,
    mode=None,
    remote=None,
    interval=None,
    kind="private",
    *,
    args=None,
    public=False,
    undo=False,
):
    """`orch sync set` (also `orch sync act set` and `use-public`): check, save and wake the loop. Returns
    (settings, notice): the notice is the visibility line for a remote address seen for the first time, else None.
    Choosing or changing the remote address (`remote`, or turning remote on with the stored one) records that
    address (_remote_gate); `public` = the caller is the person's use-public choice."""
    # #941: a change of the address in remote mode waits for the person's Undo or Keep (sync keeps working
    # meanwhile); `undo` = that Undo.
    if mode is None and interval is None:
        raise repo.Refused("Say what to change: --mode off|local|remote or --interval 5|15|60")
    if interval is not None and interval not in (5, 15, 60):
        raise repo.Refused("Sync can run every 5, 15 or 60 minutes")
    mode = mode or settings["mode"]
    if mode == "local" and interval is not None:
        raise repo.Refused("Local sync runs every 5 minutes at most. --interval is only for remote sync")
    if kind != "private":
        raise repo.Refused("Team sync is not available yet")
    if (mode == "remote" or remote is not None) and not remote_allowed():
        raise repo.Refused("Remote sync is preview-only")
    if remote:
        repo.validate_url(remote)
    if mode == "off" and remote:
        raise repo.Refused("Set a remote in local or remote mode")
    if mode == "remote" and not (remote or settings.get("remote")):
        raise repo.Refused("A remote address is required")
    previous = (
        settings.get("remote")
        if settings["mode"] == "remote" and address_confirmed(root, settings.get("remote"))
        else None
    )
    # turning remote on uses the stored address: that is choosing it too (settings.json is agent-writable)
    chosen = remote or (settings.get("remote") if mode == "remote" and settings["mode"] != "remote" else None)
    visibility = None
    if chosen:
        visibility = _remote_gate(root, chosen, args, public)
    if mode != "off":
        repo.ensure(root)
    notice = None
    if remote:
        repo.set_remote(root, remote)
        settings["remote"] = remote
        safe_url = safe_address(remote)
        notices = read(root, "visibility")  # only words the notice once; never decides anything (M1)
        if safe_url not in notices:
            notices[safe_url] = visibility
            from .step import encoded, write

            write(root, "run/sync/visibility.json", encoded(notices))
            notice = (
                "Anyone can read this repository"
                if visibility == "public"
                else "Make sure this repository is private"
            )
    if chosen:
        approve_address(root, chosen)  # the address this choice applies (checked at every use)
        if undo:
            _drop_address_change(root)
        elif remote and previous and remote != previous and mode == "remote":
            _note_address_change(root, previous, remote, args)
    if mode in ("off", "local"):
        _drop_address_change(root)  # no address in use: nothing left to undo
    if not chosen and mode in ("off", "local"):
        # leaving remote removes the address record: planting mode=remote in settings.json later can't bring the
        # old address back; turning remote on again is a new choice
        settings.pop(
            "remote", None
        )  # off or local: no stored address that could look unconfirmed later (N-3)
        save_settings(
            root, {**settings, "mode": mode}
        )  # stop using the address first, then remove the record
        revoke_address(root)
    settings.update(mode=mode, kind=kind, interval=interval or settings["interval"])
    save_settings(root, settings)
    from . import loop, safecopy, service

    service.set_idle(root, mode == "off" and not safecopy.is_on(root))
    if service.running_pid(root):
        loop.wake_up(root)  # the loop reads the new settings now (and ends when set to off)
    elif mode != "off":
        service.ensure_running(root)  # turned on: it runs now, not only after the next `orch start`
    return settings, notice


WHY_ERROR = {
    "secret": "may contain a password or access key",
    "path": "has a name or folder that is never synced",
    "cannot-check": "could not be checked for passwords or keys",
}


def error_words(error):
    """ "Not synced: <path>: <code>" (step.validate_tree) as a sentence that names the file; None for other
    errors. The state keeps the path and code: the dashboard reads them."""
    m = re.fullmatch(r"Not synced: (.+): (secret|path|cannot-check)", str(error))
    return f"{Path(m[1]).name} {WHY_ERROR[m[2]]}." if m else None


def now_text(root, settings, result):
    """`orch sync now` for a person: one plain sentence for how the pass ended, then the next step."""
    from .pause import verified_pause

    error = result.get("last_error")
    if result.get("woken"):
        return "Sync runs now in the background.\nNext: orch sync status"
    if words := error_words(error):
        step_next = "orch needs" if verified_pause(root, result) else "orch sync status"
        return f"Not synced: {words}\nNext: {step_next}"
    if error:
        said = (problems.status_line(error) or error).removeprefix("Not synced: ")
        return f"Not synced: {said}\nNext: orch sync status"
    if verified_pause(root, result):
        return "Not synced: sync is paused and needs you.\nNext: orch needs"
    if settings["mode"] == "off":
        return "Sync is off here: nothing was synced.\nNext: orch sync set --mode local"
    from .act import not_synced_text

    kept = not_synced_text(root, result)
    return "Synced." + (f" {kept}" if kept else "") + "\nNext: orch sync status"


def status_result(root, settings):
    """`orch sync status --json`: the settings with the loop's and the last step's facts."""
    from . import loop, safecopy, service
    from .pause import verified_pause

    state = read(root, "state")
    info = service.read(root, loop.INFO)
    pid = service.running_pid(root)
    return {
        "state": state,
        **settings,
        "interval": loop.minutes(settings),
        "running": bool(pid),
        "pid": pid,  # the verified loop: the update restarts a service only when its own status names it (ORCH-5340)
        "remote_allowed": remote_allowed(),
        **{k: state.get(k) for k in ("last_ok", "ahead", "behind")},
        "last_try": info.get("last_try"),
        "last_error": info.get("last_error") or state.get("last_error"),
        "paused": verified_pause(root, state) is not None,
        "next_run": info.get("next_run") if pid else None,
        "copy": safecopy.status(root),
        "address_change": (
            {**change, "old": safe_address(change["old"]), "new": safe_address(change["new"])}
            if (change := address_change(root))
            else None
        ),
    }


CHANGED_SINCE = "This ticket was changed after the last backup, so it stays. Look at it, make a backup now, then choose again."


def _take_away(root, ticket, rows):
    """Leave deleted (ORCH-6751): the backup put the ticket back, so its file goes again here, with the files of it
    that are as the last backup has them. A file only this computer has (new, or changed since) is never lost: it
    stays, and step.stage leaves it out of the copy. The caller holds the ticket's lock."""
    import hashlib

    from . import step

    folder, own = f"tickets/{ticket}/", f"tickets/{ticket}.json"
    live = repo.safe(root, own)
    if live.is_file() and (data := live.read_bytes()) != step.blob(root, rows[own]):
        # words the backup only has as [hidden] (hiding.py): this computer's own copy is kept, as a choice keeps it
        step.write(root, f"run/sync/mine/{own}-{hashlib.sha256(data).hexdigest()}", data)
    live.unlink(missing_ok=True)
    for path, entry in rows.items():
        if path.startswith(folder):
            try:
                p = repo.safe(root, path)
            except repo.Refused:  # a link by now: it stays, as links do
                continue
            if p.is_file() and not repo.is_link(p) and p.read_bytes() == step.blob(root, entry):
                p.unlink()
    for name in ("artifacts", ""):  # only empty folders
        with contextlib.suppress(OSError):
            repo.safe(root, folder + name).rmdir()


def deleted(root, ticket, keep, args):
    """A missing ticket notice: OK (keep it restored) or leave it deleted (another computer asks there first)."""
    from orch import syncgate, tickets

    from . import hiding
    from .step import blob, encoded, entries, step_lock, write

    with step_lock(root), syncgate.hold(root):
        state = read(root, "state")
        # OK on the grouped card: every listed notice at once (only OK, never the signed leave-deleted)
        group = ticket.split(",") if keep and "," in ticket else [ticket]
        if any(t not in state.get("deleted", {}) for t in group):
            raise repo.Refused("No missing ticket notice")
        if not keep:
            from . import records

            path = f"tickets/{ticket}.json"
            # bound to the synced copy the person leaves deleted: a changed ticket needs them again
            rows = entries(root, "HEAD")
            old = rows.get(path)
            if not old:
                raise repo.Refused("This ticket has no synced copy to leave deleted")
            with tickets.sync_apply(root, ticket):
                live, copy = repo.safe(root, path), blob(root, old)
                if live.is_file() and hiding.view(root, path, live.read_bytes(), copy) != copy:
                    raise repo.Refused(CHANGED_SINCE)
                allowed = read(root, "allow-delete")
                allowed[ticket] = records.make(
                    root, "delete", f"{ticket}:{old[1]}", {"ticket": ticket, "blob": old[1]}
                )
                write(root, "run/sync/allow-delete.json", encoded(allowed))
                _take_away(root, ticket, rows)
        for t in group:
            state["deleted"].pop(t)
        from .pause import verified_pause

        state["paused"] = verified_pause(root, state)  # a planted pause is not written back
        write(root, "run/sync/state.json", encoded(state))
    return {"acknowledged": ticket}


def _run_loop(root):
    """`orch sync run`: the loop in the foreground; `start` runs it in the background. One loop per folder: it holds
    the loop lock for its whole life, and a second loop ends at once. Every end leaves one line (loop.log)."""
    import signal
    import threading
    import traceback

    from . import loop, service

    held = service.announce(root)  # the lock, then pid + start time in .orch/run/sync/
    if held is None:
        print("sync: another sync loop already runs for this folder; this one ends.", flush=True)
        return 0
    lp, code, why = loop.Loop(root), 0, "interrupted"
    if threading.current_thread() is threading.main_thread():
        # finish the current pass, then end. Only a flag here: Event.set() inside a signal handler can block on the
        # lock its own thread holds in wake.wait(); sleep() polls stop_asked() every POLL seconds.
        signal.signal(signal.SIGTERM, lambda *_: setattr(lp, "stopping", True))
    try:
        why = lp.run_forever()
    except KeyboardInterrupt:
        pass
    except Exception:  # noqa: BLE001 - logged with its traceback, never silent
        traceback.print_exc(file=sys.stdout)
        code, why = 2, "an error (traceback above)"
    finally:
        service.forget(root, held)
        print(f"sync: the loop ended: {why}", flush=True)
    return code


def _hand(e: Exception, parser: argparse.ArgumentParser, argv: list[str] | None) -> None:
    """The core counts this refusal with its words and its command (#6821)."""
    with contextlib.suppress(Exception):
        from orch import refusals

        refusals.hand(e, parser, argv)


def main(argv=None):
    ap = PlainParser(prog="orch sync")
    ap.add_argument("--dir", default=os.environ.get("ORCH_ROOT", "."))
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("set", "status", "now", "look-again", "start", "stop", "needs", "run", "view"):
        p = sub.add_parser(name, help=said.HELP[name], description=said.HELP[name])
        p.add_argument("--json", action="store_true")
        if name == "set":
            p.add_argument("--mode", choices=("off", "local", "remote"))
            p.add_argument("--remote")
            p.add_argument("--interval", type=int, help="minutes between remote syncs: 5, 15 or 60")
            p.add_argument("--kind", choices=("private", "team"), default="private")
            p.add_argument("--public", action="store_true")
            p.add_argument("--by")
    p = sub.add_parser("resolve", help=said.HELP["resolve"], description=said.HELP["resolve"])
    p.add_argument("path")
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--keep", choices=("mine", "theirs"))
    # many files removed: yes, remove them on every computer (ORCH-3836)
    choice.add_argument("--delete", action="store_true")
    # a name that differs from this machine's only in case: keep my file name, or rename my file
    choice.add_argument("--keep-local-name", action="store_true")
    choice.add_argument("--rename-local", metavar="NEW_NAME")
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("keep-key", help=said.HELP["keep-key"], description=said.HELP["keep-key"])
    p.add_argument("key")
    p.add_argument("ticket")
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser(
        "take-remote", help=said.HELP["take-remote"], description=said.HELP["take-remote"]
    )  # a history pause: the other computer's history becomes the base
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser(
        "send-mine", help=said.HELP["send-mine"], description=said.HELP["send-mine"]
    )  # the other copy was emptied or made again: send this one
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("approve", help=said.HELP["approve"], description=said.HELP["approve"])
    p.add_argument("ticket")
    p.add_argument("addon")
    p.add_argument("--value", help="the code of the change, as orch sync needs shows it")
    p.add_argument("--ignore", action="store_true")
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser(
        "address", help=said.HELP["address"], description=said.HELP["address"]
    )  # the person's answer to a remote address change (#941)
    p.add_argument("answer", choices=("undo", "keep"))
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("deleted", help=said.HELP["deleted"], description=said.HELP["deleted"])
    p.add_argument("ticket")
    p.add_argument("--keep", action="store_true")
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("copy", help="an encrypted copy once a day, in a folder you choose")
    what = p.add_subparsers(dest="what", required=True)
    for name, words in (
        ("on", "keep an encrypted copy in this folder, once a day"),
        ("off", "stop it; what was copied stays"),
        ("now", "make a copy now"),
        ("status", "where it is and when it last worked"),
        ("code", "show your recovery code, to write down"),
        ("restore", "bring a copy back into an empty workspace"),
    ):
        w = what.add_parser(name, help=words)
        if name in ("on", "restore"):
            w.add_argument("folder")
        if name == "restore":
            w.add_argument("--day", metavar="YYYY-MM-DD", help="the copy of this day, not the newest")
        w.add_argument("--by")
        w.add_argument("--json", action="store_true")
    # what the dashboard's Sync card and Needs rows do: `orch sync act <verb> [--value V] -- <target>` (act.py)
    p = sub.add_parser("act", help=said.HELP["act"], description=said.HELP["act"])
    p.add_argument("verb", choices=ACT_VERBS)
    p.add_argument("target")
    p.add_argument("--value")
    p.add_argument("--by")
    p.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        start = Path(args.dir).absolute()
        root = next((p for p in (start, *start.parents) if (p / ".orch").exists()), None)
        if root is None:
            raise repo.Refused("No orch workspace here")
        settings = DEFAULTS | read(root, "settings")
        if args.cmd == "run":
            return _run_loop(root)
        if args.cmd == "act":
            from .act import act

            result = act(root, settings, args)
            print(json.dumps(result) if args.json else result.get("text") or str(result))
            return 0
        if args.cmd == "copy":
            result, text = _copy(root, args)
            print(json.dumps(result) if args.json else text)
            return 2 if result.get("failed") else 0
        if args.cmd == "set":
            asked = args.mode
            settings, notice = apply_set(
                root,
                settings,
                args.mode,
                args.remote,
                args.interval,
                args.kind,
                args=args,
                public=args.public,
            )
            if notice:
                print(notice, file=sys.stderr)
            result = settings
            if asked in ("local", "remote"):
                text = consent(settings)
                if args.json:
                    result = {**settings, "consent": text}
                else:
                    print(text, file=sys.stderr)
        elif args.cmd == "now":
            import time

            from . import loop, service
            from .step import BUSY, run_once

            if service.running_pid(root):
                # #876: the running loop does the pass; wait for that pass to end, so what is printed (and
                # what `orch sync status` says next) is the state after it, not the state before it.
                token = secrets.token_hex(8)
                loop.wake_up(root, token)
                end = time.monotonic() + NOW_WAIT
                while time.monotonic() < end and service.running_pid(root):
                    info = service.read(root, loop.INFO)
                    if loop.answered(info, token):
                        result = read(root, "state")
                        if info.get("last_error"):  # the pass itself failed (the loop's own catch-all)
                            result["last_error"] = info["last_error"]
                        elif info.get("busy"):  # another pass was running: this one did nothing (ORCH-6542)
                            result["last_error"] = BUSY
                        print(json.dumps(result) if args.json else now_text(root, settings, result))
                        return 2 if result.get("last_error") else 0
                    time.sleep(NOW_POLL)
                if service.running_pid(root):
                    result = {"woken": True}
                    print(json.dumps(result) if args.json else now_text(root, settings, result))
                    return 0
            loop.note(root, last_try=loop.iso(time.time()))
            result = run_once(root, "manual")
            # status shows the loop's own error first: an old one must not outlive this pass. Its own error is in
            # state.json now, or (a pass that could not save its state) noted here
            loop.note(root, last_error=loop.unsaved_error(root, result))
            print(json.dumps(result) if args.json else now_text(root, settings, result))
            return 2 if result.get("last_error") else 0
        elif args.cmd == "look-again":  # ORCH-3868: drop a pause (or a fixed storage problem) and check again
            from .act import look_again

            result = look_again(root, settings)
            print(json.dumps(result) if args.json else result["text"])
            return 0
        elif args.cmd == "address":
            result = answer_address_change(root, settings, args.answer == "undo", args)
            if not args.json:
                print(result["text"])
                return 0
        elif args.cmd == "status":
            result = status_result(root, settings)
            if not args.json:
                from .act import not_synced_text

                print(status_line({**result, "not_synced": not_synced_text(root, result["state"])}))
                return 0
        elif args.cmd == "resolve":
            from .pause import resolve, resolve_case

            if args.keep:
                result = resolve(root, args.path, args.keep, args)
            elif args.delete:
                from .pause import delete_them

                result = delete_them(root, args.path, args)
            else:
                result = resolve_case(root, args.path, args, rename=args.rename_local)
        elif args.cmd == "keep-key":
            from .pause import keep_key

            result = keep_key(root, args.key, args.ticket, args)
        elif args.cmd == "take-remote":
            from .pause import take_remote

            result = take_remote(root, args)
        elif args.cmd == "send-mine":
            from .pause import send_mine

            result = send_mine(root, args)
        elif args.cmd == "approve":
            from .approval import approve

            result = approve(root, args.ticket, args.addon, args, args.value)
        elif args.cmd == "needs":
            from .needs import rows

            result = rows(root)
            if not args.json:
                print(needs_text(result) if result else said.after(needs_text(result), "orch sync status"))
                return 0
        elif args.cmd == "view":
            from .view import build

            if args.json:
                print(json.dumps(build(root, settings)))
            else:
                print(status_line(status_result(root, settings)))
            return 0
        elif args.cmd == "deleted":
            result = deleted(root, args.ticket, args.keep, args)
        elif args.cmd == "start":
            from . import orchcli, safecopy, service

            if settings["mode"] == "off" and not safecopy.is_on(
                root
            ):  # a normal state (orch start starts every add-on): quiet, not an error
                service.set_idle(root, True)
                result = {"running": False, "off": True, "message": "Sync is off here: nothing to start."}
            elif (active := orchcli.is_active(root)) is None:
                raise repo.Refused(
                    "Could not check whether the sync add-on is on here (orch did not answer). "
                    "Try again: orch sync start"
                )
            elif not active:
                raise repo.Refused(
                    "The sync add-on is not on here. A person turns it on: orch addon add sync"
                )
            else:
                service.set_idle(root, False)
                result = {"running": True, "pid": service.start(root)}
        elif args.cmd == "stop":
            from . import service

            res = service.stop(root)
            result = {"stopped": res == "stopped"}
            if res == "still running":
                result["note"] = "Sync is finishing its current round and stops right after it."
            if res == "not verified":
                result["note"] = (
                    "A file in .orch/run/sync/ names a process that is not the sync loop; nothing was stopped."
                )
        if args.cmd == "set" and not args.json:
            message = (
                "Sync is off"
                if settings["mode"] == "off"
                else (
                    f"Sync: {settings['mode']}, every {minutes(settings)} minutes"
                    + (
                        f", to {safe_address(settings.get('remote') or '')}"
                        if settings["mode"] == "remote"
                        else ""
                    )
                )
            )
            print(
                said.after(
                    message, "orch sync status" if settings["mode"] != "off" else "orch sync set --mode local"
                )
            )
        elif args.json:
            print(json.dumps(result))
        elif args.cmd in ("start", "stop"):
            print(said.started(result) if args.cmd == "start" else said.stopped(result))
        elif args.cmd == "approve":
            print(said.approved(result))
        elif args.cmd == "deleted":
            print(said.deleted(args.keep))
        elif args.cmd == "resolve" or args.cmd in ("keep-key", "take-remote", "send-mine"):
            print("Your choice is saved. " + now_text(root, settings, result))
        return 0
    except Exception as e:  # noqa: BLE001 - Fable B14: fail closed on any error, including hostile data shapes
        message = (
            str(e)
            if isinstance(e, (ValueError, OSError, CoreRefused))
            else f"Sync stopped: {type(e).__name__}"
        )
        if isinstance(e, (ValueError, CoreRefused)):  # a refusal, not a fault or a file trouble
            _hand(e, ap, argv)
        print(
            json.dumps({"error": message})
            if args.json
            else f"Refused: {message}{said.more(message, args.cmd)}",
            file=sys.stdout if args.json else sys.stderr,
        )
        return 2
