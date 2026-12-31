"""`orch sync act <verb> [--value V] -- <target>`: what the dashboard's Sync card and Needs rows do, through the
dashboard's ONE generic add-on op (`orch <addon> act <verb> -- <target>`).

The address and the choice come from the person's click in the local dashboard. The verbs run plain, as
`resolve`, `approve` and `deleted` do. Reading verbs (status, check) change nothing.
"""

import tempfile
import unicodedata
from pathlib import Path

from . import cli, history, paths, problems, repo

# Needs rows that are part of a pause: Sync now never clears them (the card says "Still paused: N things need you").
PAUSE_KINDS = ("sync:paused", "sync:secret", "sync:key-clash", "sync:case", "sync:history")
WHY = {
    "File exceeds 25 MB": "too big, stays on this computer",
    "busy": "in use, sync tries again",
    "the local file cannot be synced; it was kept as it is": "stays on this computer",
    paths.ODD_NAME: "its name has a character sync can't send (like : or ?): rename it to sync it",
    paths.LONG_NAME: "its name is too long to sync: give it a shorter one",
    paths.KEPT_NAME: "named like a key, password or lock file, stays on this computer",
    paths.NO_TICKET: "its ticket is no longer here, so it stays on this computer",
    paths.SAME_NAME: "another file has the same name except for capital letters or accents: rename it to sync it",
}
LISTED = 50  # so many files a page lists by name; the rest is a number
SAID = 5  # so many the command line names
SECRET_WHY = "may contain a password or access key"
PUBLIC = "pending-public"  # run/sync/pending-public.json: a public address waiting for the person's choice
NO_ADDRESS = "Sync can't use this address: https or ssh, without a password"
# what a page never shows as such: decided by Unicode category, not by a list that has gaps: control (Cc), format
# (Cf: bidi, zero-width, soft hyphen, tag characters), private use, surrogate, unassigned, line and paragraph
# separators; plus the Hangul fillers (blank letters) and every variation selector (they change nothing visible).
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp"})
_BLANK_LETTERS = frozenset("\u115f\u1160\u3164\uffa0")
_VARIATION_SELECTORS = ((0x180B, 0x180D), (0x180F, 0x180F), (0xFE00, 0xFE0F), (0xE0100, 0xE01EF))


def hidden_char(c):
    """True for a character a page must never show as such (it is shown as U+FFFD)."""
    cp = ord(c)
    return (
        unicodedata.category(c) in _HIDDEN_CATEGORIES
        or c in _BLANK_LETTERS
        or any(lo <= cp <= hi for lo, hi in _VARIATION_SELECTORS)
    )


def _visible(value):
    """`value` as one line, whitespace collapsed, every hidden character replaced by U+FFFD."""
    return "".join("\ufffd" if hidden_char(c) else c for c in " ".join(str(value).split()))


def plain(value, limit=200):
    """Text from a peer, a file or the agent as one clipped plain line: whitespace collapsed, every control, bidi
    or zero-width character shown as U+FFFD (never hidden), at most `limit` characters."""
    text = _visible(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _paused_needs(root):
    from .needs import rows

    return sum(r["kind"] in PAUSE_KINDS for r in rows(root))


def _syncing(root):
    """True while a sync step holds its lock (a live owner)."""
    from orch import procs

    p = repo.safe(root, "run/sync/step.lock")
    try:
        return p.is_file() and not procs.owner_dead(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False


def _not_synced(root, state):
    """[{name, why}]: the files that wait for a person, what the last step kept here (state.skipped) and the files
    a person left out."""
    from .pause import left_out_names, verified_pause, waiting

    why = cli.WHY_ERROR["cannot-check"]
    if not verified_pause(root, state):  # paused: nothing is saved, so "everything else" would not be true
        why = f"waits for you on Home: it {why}. Everything else is saved"
    out = [{"name": Path(p).name[:120], "why": why} for p in waiting(root, state)]
    for line in state.get("skipped") if isinstance(state.get("skipped"), list) else []:
        if not isinstance(line, str):
            continue
        # a known reason first: a name may hold ": " itself (macOS and Linux allow it)
        known = next((r for r in WHY if line.endswith(": " + r)), None)
        if known:
            path, sep, reason = line[: -len(known) - 2], ": ", known
        else:
            path, sep, reason = line.partition(": ")
        if sep and "/" in path:
            out.append({"name": Path(path).name[:120], "why": WHY.get(reason, "stays on this computer")})
        else:
            out.append({"name": line[:120], "why": ""})
    out += [{"name": Path(p).name[:120], "why": _left_why(root, p)} for p in left_out_names(root)]
    return out


def not_synced_text(root, state):
    """What the last pass kept here, for the command line: the first five by name, each with its reason."""
    kept = _not_synced(root, state)
    if not kept:
        return ""
    named = "; ".join(plain(f["name"]) + (f" ({f['why']})" if f["why"] else "") for f in kept[:SAID])
    more = f"; and {len(kept) - SAID} more" if len(kept) > SAID else ""
    return f"Not synced, {len(kept)} file{'' if len(kept) == 1 else 's'}: {named}{more}."


def _left_why(root, path):
    """Why a file a person left out was asked about: it could not be checked, or it may hold a password."""
    entry = cli.read(root, "left-out").get(path)
    unread = isinstance(entry, dict) and entry.get("why") == "cannot-check"
    return cli.WHY_ERROR["cannot-check"] if unread else SECRET_WHY


def pending_public(root):
    """The public address that waits for the person's choice ({remote, interval}), read once. A record of any
    other shape counts as absent everywhere (status, use-public, Sync now). An old record with a mac field
    loads as before (the field is ignored)."""
    try:
        data = cli.read(root, PUBLIC)
    except (ValueError, OSError, RecursionError):
        return None
    body = {k: v for k, v in data.items() if k != "mac"}
    if set(body) != {"remote", "interval"} or not isinstance(body["remote"], str):
        return None
    return body


def _write_public(root, remote, minutes):
    from .step import encoded, write

    write(root, f"run/sync/{PUBLIC}.json", encoded({"remote": remote, "interval": minutes}))


def _forget_public(root):
    repo.safe(root, f"run/sync/{PUBLIC}.json").unlink(missing_ok=True)


def status(root, settings):
    """The status line and facts of the Sync card (status --json plus what the card shows)."""
    result = cli.status_result(root, settings)
    state = result["state"]
    shown = (
        "off"
        if settings["mode"] == "off"
        else "syncing"
        if _syncing(root)
        else "paused"
        if result["paused"]
        # ORCH-3868: "offline" (waiting fixes it) or "problem" (sign-in, address, a rule: the person acts), from
        # the one list
        else problems.shown(result["last_error"])
        if problems.of(result["last_error"])
        else "synced"
        if result["last_ok"]
        else "never"
    )
    public = pending_public(root)
    kept = _not_synced(root, state)
    # an address the person never confirmed (settings.json is agent-writable) is never shown as theirs (no pre-fill)
    confirmed = bool(settings.get("remote")) and cli.address_confirmed(root, settings["remote"])
    return {
        "mode": settings["mode"],
        "remote": cli.safe_address(settings["remote"]) if confirmed else None,
        "confirmed": confirmed,
        "unconfirmed": settings["mode"] == "remote" and bool(settings.get("remote")) and not confirmed,
        "interval": result["interval"],
        "shown": shown,
        "last_ok": result["last_ok"],
        "last_try": result["last_try"],
        "last_error": result["last_error"],
        # only while the status shows it: a pause, a running sync or off keeps its own line
        "problem": problems.status_line(result["last_error"]) if shown in ("offline", "problem") else None,
        "paused_needs": _paused_needs(root) if result["paused"] else 0,
        "not_synced": kept[:LISTED],
        "not_synced_more": max(0, len(kept) - LISTED),
        "public": cli.safe_address(public["remote"]) if public else None,
        "remote_allowed": result["remote_allowed"],
        "running": result["running"],
        "next_run": result["next_run"],
        "folder": Path(root).name[:80],
        "folder_path": str(Path(root).resolve() / ".orch"),
        "counts": _counts(root),
        "history": history.read(root),
        "copy": copy_card(root),
    }


def _counts(root):
    """{tickets, files, bytes} of what the last sync keeps (the committed tree); zeros before the first one."""
    out = {"tickets": 0, "files": 0, "bytes": 0}
    try:
        raw = repo.git(root, "ls-tree", "-r", "-l", "-z", "HEAD", allowed_codes=(0, 128)).stdout
    except (repo.Refused, OSError, ValueError):
        return out
    for row in raw.split(b"\0"):
        meta, _, name = row.partition(b"\t")
        parts = meta.split()
        if len(parts) < 4 or not parts[3].isdigit():
            continue
        path = name.decode("utf-8", "replace")
        if paths.TICKET.fullmatch(path):
            out["tickets"] += 1
        elif paths.ARTIFACT.fullmatch(path):
            out["files"] += 1
        else:
            continue
        out["bytes"] += int(parts[3])
    return out


def check(root, address):
    """Can this address be reached? Read-only: sync's own transport rules (https and ssh; a local folder on a test
    install), an empty scratch repository for the call, no login sent to an address that was only typed (repo.git:
    no prompt, no credential helper, ssh in batch mode). The reason is a fixed line, never the address."""
    try:
        repo.validate_url(address)
    except repo.Refused:
        return {"ok": False, "reason": NO_ADDRESS}
    try:
        with tempfile.TemporaryDirectory(dir=repo.local_dir(root)) as folder:
            scratch = Path(folder)
            (scratch / ".orch").mkdir()
            repo.git(scratch, "init", "-q", "--template=")
            repo.git(scratch, "ls-remote", "--heads", address, timeout=20)
        return {"ok": True}
    except (repo.Refused, OSError):
        return {"ok": False, "reason": "No answer from this address"}


def _interval(value):
    try:
        minutes = int(value) if value not in (None, "") else 15
    except (TypeError, ValueError):
        raise repo.Refused("Sync can run every 5, 15 or 60 minutes") from None
    if minutes not in (5, 15, 60):
        raise repo.Refused("Sync can run every 5, 15 or 60 minutes")
    return minutes


def _same_address(root, settings, target):
    """Remote sync to exactly this address already, as the person confirmed it: a click that only changes how often
    chooses no address. An address settings.json names without that record is chosen again."""
    return (
        settings["mode"] == "remote"
        and target == settings.get("remote")
        and cli.address_confirmed(root, target)
    )


def set_where(root, settings, target, value, args):
    """Off, On this computer only, or an address (Also on another computer or server) every 5, 15 or 60 minutes.
    An address is the person's choice (recorded in cli.apply_set). A public address is not used yet: it waits
    for the person's second choice (use-public) or Keep on this computer."""
    if target in ("off", "local"):
        settings, _ = cli.apply_set(root, settings, target)
        _forget_public(root)
        return {"mode": settings["mode"], "text": "Saved."}
    minutes = _interval(value)
    if not cli.remote_allowed():
        raise repo.Refused("Remote sync is preview-only")
    repo.validate_url(target)
    if _same_address(root, settings, target):  # only how often
        settings, _ = cli.apply_set(root, settings, interval=minutes)
        return {
            "mode": settings["mode"],
            "remote": cli.safe_address(target),
            "interval": minutes,
            "text": "Saved.",
        }
    try:
        settings, _ = cli.apply_set(root, settings, "remote", target, minutes, args=args)
    except cli.PublicAddress:
        # visibility probed just now (never a cached answer); that it is public waits for their own choice
        _write_public(root, target, minutes)
        return {
            "mode": settings["mode"],
            "public": cli.safe_address(target),
            "text": "This sync address is public. Anyone can read your tickets.",
        }
    _forget_public(root)
    return {
        "mode": settings["mode"],
        "remote": cli.safe_address(target),
        "interval": minutes,
        "text": "Saved.",
    }


def use_public(root, settings, args):
    """The person's choice to sync to the public address anyway. The record is read ONCE, under the step lock."""
    from .step import step_lock

    with step_lock(root):
        pending = pending_public(root)
        if pending is None:
            raise repo.Refused("No public address waits for a choice")
        remote = pending["remote"]
        settings, _ = cli.apply_set(
            root, settings, "remote", remote, _interval(pending["interval"]), args=args, public=True
        )
        _forget_public(root)
    return {
        "mode": settings["mode"],
        "remote": cli.safe_address(remote),
        "text": "Using the public location.",
    }


def now(root, settings):
    """Sync now. It never clears a pause or a public address that waits: it says what still needs the person."""
    import time

    from . import loop, service
    from .pause import verified_pause

    if verified_pause(root, cli.read(root, "state")):
        return _still_paused(root)
    if pending_public(root):
        return {"choose_first": True, "text": "Not synced: choose a location above first"}
    if settings["mode"] == "off":
        raise repo.Refused("Sync is off here")
    if service.running_pid(root):
        loop.wake_up(root)
        return {"woken": True, "text": "Syncing…"}
    from .step import run_once

    loop.note(root, last_try=loop.iso(time.time()))
    result = run_once(root, "manual")
    loop.note(root, last_error=loop.unsaved_error(root, result))
    if verified_pause(root, result):  # this pass ended in a pause: nothing was synced
        return _still_paused(root)
    error = result.get("last_error")
    text = "Synced."
    if error:  # the pass stopped (a secret in a file, the storage): never "Synced."
        line = problems.status_line(error)
        text = error if not line and error.startswith("Not synced") else f"Not synced: {line or error}"
    return {"last_error": error, "last_ok": result.get("last_ok"), "text": text}


def _still_paused(root):
    n = max(_paused_needs(root), 1)
    return {
        "still_paused": n,
        "text": f"Still paused: {n} thing{'s' if n > 1 else ''} need{'' if n > 1 else 's'} you",
    }


def look_again(root, settings):
    """ORCH-3868: a Needs row's Look again (a pause, or a storage problem the person fixed): one pass that checks
    everything again. A pause whose cause is still there comes back as it was; nothing is decided for the person."""
    import time

    from . import loop, pause, service

    if settings["mode"] == "off":
        raise repo.Refused("Sync is off here")
    pause.ask_look_again(root)
    if service.running_pid(root):
        loop.wake_up(root)
        return {"woken": True, "text": "Looking again…"}
    from .step import run_once

    loop.note(root, last_try=loop.iso(time.time()))
    result = run_once(root, "look-again")
    paused = bool(pause.verified_pause(root, result))
    error = result.get("last_error")
    if paused or problems.shown(error) == "problem":
        text = "Still needs you."
    elif error:
        # offline, slow, another pass running, a git failure: nothing for the person, but not clear either
        problem = problems.of(error)
        text = f"Looked again, not synced: {problem.status if problem else error}"
    else:
        text = "Looked again: all clear."
    return {"paused": paused, "last_error": error, "text": text}


def _pair(target):
    """`<ticket>:<add-on>:<code of the line shown>` of a held add-on change. A page from before the code sends none:
    its click counts for nothing (ORCH-6688)."""
    tid, sep, rest = str(target).partition(":")
    addon, _, shown = rest.partition(":")
    if not sep:
        raise repo.Refused("Say the ticket, the add-on and the code of the change: <ticket>:<add-on>:<code>")
    return tid, addon, shown


def copy_card(root):
    """The encrypted copy as its card shows it (part of status)."""
    from . import safecopy, service

    c = safecopy.status(root)
    # waiting for its first copy counts as copying only while something runs that will make it
    waits = c["on"] and safecopy.due(root) and service.running_pid(root) is not None
    c["shown"] = (
        "off"
        if not c["on"]
        else "copying"
        if safecopy.copying(root) or waits
        else "problem"
        if c["last_error"]
        else "copied"
        if c["last_ok"]
        else "never"
    )
    # its name was kept when it was chosen: looking at every disk on each status read could hang on a dead one
    c["place"] = ((safecopy.settings(root) or {}).get("place") or c["folder"]) if c["on"] else None
    c["back"] = safecopy.back_line(c["folder"]) if c["on"] else None
    return c


PEOPLE = frozenset({"copy-on", "copy-off", "copy-code", "copy-written"})  # as in orch-addon.toml


def person_only(verb, by):
    """The manifest's who = "people", checked again on the parsed command: core looks at the word right after `act`,
    so an option in front of the verb would pass it by."""
    from orch import tickets

    if tickets.agent_tool() or not tickets.current_actor(by).startswith("human:"):
        raise repo.Refused(f"Only a person runs sync {verb}. Ask the user to do it on the dashboard page.")


def copy_act(root, verb, target, by=None):
    """The buttons of the encrypted copy's card. Only `copy-code` answers with the code: the manifest lets only a
    person run it, and the dashboard asks for it through a route that keeps no answer (contracts/crypto.md §5)."""
    from . import safecopy

    if verb in PEOPLE:
        person_only(verb, by)
    if verb == "copy-places":
        return {"places": safecopy.places(), "example": safecopy.example()}
    if verb == "copy-code":
        return {"value": safecopy.recovery_code(root, seen=False)}
    if verb == "copy-on":
        _, running = cli.copy_on(root, target)
        if not running:
            return {"copy": copy_card(root), "text": "On, but Backup is not running. Turn Backup off and on."}
        return {"copy": copy_card(root), "text": "The encrypted copy is on."}
    if verb == "copy-off":
        cli.copy_off(root)
        return {
            "copy": copy_card(root),
            "text": "The encrypted copy is off. What was copied stays in its folder.",
        }
    if verb == "copy-now":
        safecopy.ask_now(root)
        if not cli.copy_soon(root):
            raise repo.Refused("Backup is not running. Turn Backup off and on, then try again.")
        return {"copy": copy_card(root), "text": "Copying…"}
    if verb == "copy-written":
        safecopy.written_down(root)
        return {"copy": copy_card(root), "text": "Good. Keep it safe."}
    raise repo.Refused("That action is not available")


CHANGED_AGAIN = "The other computer changed it again. Look at it and choose again."


def act(root, settings, args):
    verb, target = args.verb, args.target
    if verb.startswith("copy-"):
        return copy_act(root, verb, target, args.by)
    if verb in ("keep-mine", "keep-theirs", "include", "leave-out", "delete-them"):
        from .needs import file_of

        target = file_of(root, target)
    if verb == "status":
        return status(root, settings)
    if verb == "check":
        return check(root, target)
    if verb == "set":
        return set_where(root, settings, target, args.value, args)
    if verb == "now":
        return now(root, settings)
    if verb == "look-again":
        return look_again(root, settings)
    if verb == "use-public":
        return use_public(root, settings, args)
    if verb in ("keep-mine", "keep-theirs"):
        from .pause import resolve

        result = resolve(root, target, verb.removeprefix("keep-"), args)
        if result.get("review_again"):  # nothing was kept: chosen on a copy that is no longer current
            return {"paused": bool(result.get("paused")), "text": CHANGED_AGAIN}
        return {
            "paused": bool(result.get("paused")),
            "text": "Kept your version." if verb == "keep-mine" else "Kept the other version.",
        }
    if verb in ("include", "leave-out"):
        from .pause import answer_waiting, verified_pause, waiting

        state = cli.read(root, "state")
        asked = target.startswith("waiting:") or target in waiting(root, state)
        if asked and not verified_pause(root, state):
            files, result = answer_waiting(root, target, verb == "include")
            done = "Included." if verb == "include" else "Left out. It stays on this computer."
            if verb == "leave-out" and len(files) > 1:
                done = "Left out. They stay on this computer."
            return {"paused": bool(result.get("paused")), "text": done}
    if verb == "include":
        from .pause import resolve, unchecked

        if not unchecked(root, target):  # a password case or a two-sided change has its own choices
            raise repo.Refused("This file is not waiting for a choice")
        result = resolve(root, target, "mine", args)
        if result.get("review_again"):  # nothing was kept: chosen on a copy that is no longer current
            return {"paused": bool(result.get("paused")), "text": CHANGED_AGAIN}
        return {"paused": bool(result.get("paused")), "text": "Included."}
    if verb == "leave-out":
        from .pause import leave_out

        result = leave_out(root, target, args)
        return {"paused": bool(result.get("paused")), "text": "Left out. It stays on this computer."}
    if verb == "delete-them":
        from .pause import delete_them

        result = delete_them(root, target, args)
        return {"paused": bool(result.get("paused")), "text": "Deleted."}
    if verb in ("allow", "ignore"):
        from .approval import approve

        tid, addon, shown = _pair(target)
        args.ignore = verb == "ignore"
        return {
            **approve(root, tid, addon, args, shown),
            "text": "Allowed." if verb == "allow" else "Ignored.",
        }
    if verb in ("undo-address", "keep-address"):
        return cli.answer_address_change(root, settings, verb == "undo-address", args)
    if verb in ("leave-deleted", "restored"):
        return {**cli.deleted(root, target, verb == "restored", args), "text": "Done."}
    raise repo.Refused("That action is not available")
