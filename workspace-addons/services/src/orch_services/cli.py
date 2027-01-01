"""orch services list|check|found|add|share|adopt|start|stop|restart|auto|remove|leave|log|act|view|status (contract: contracts/addons/services/README.md)."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from orch.plainargs import PlainParser

from . import afterupdate, drivers, onetime, service, store, watch
from .store import Refused

START_WAIT_TRIES = 12  # after start / restart: look up to 12 x 0.25 s before saying it did not stay running
START_WAIT_STEP = 0.25

MASK = "••••••"
ACT_VERBS = (
    "list",
    "start",
    "stop",
    "restart",
    "auto-on",
    "auto-off",
    "important-on",
    "important-off",
    "remove",
    "adopt",
)


def _root(start: str) -> Path:
    p = Path(start).absolute()
    for q in (p, *p.parents):
        if (q / ".orch").is_dir():
            return q
    raise Refused("No orch workspace here. Run orch init first, or go to your workspace folder.")


def _workspace_id(root: Path) -> str:
    """The core's random id of this workspace (.orch/.local-id); names the platform entries."""
    try:
        from orch import addons
    except ImportError:
        raise Refused("Could not read this workspace's id. Update orch and try again.") from None
    wid = addons.read_local_id(root)
    if not wid or not re.fullmatch(r"[A-Za-z0-9]{8,64}", wid):
        raise Refused("This workspace has no id yet. Turn the add-on on again: orch addon add services")
    return wid.lower()


def _key_from_files(root: Path, ref: str) -> str:
    """A ticket key (DM1-12, any case) to its id from the plain ticket files; anything else comes back as is."""
    want = ref.strip().upper()
    for p in sorted((root / ".orch" / "tickets").glob("t_*.json")):
        try:
            t = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(t, dict) and t.get("id") == p.stem and str(t.get("key", "")).upper() == want:
            return p.stem
    return ref


def _ticket_key(root: Path, ref: str | None) -> str | None:
    if not ref:
        return None
    tid = ref.strip()
    try:
        from orch import tickets

        tid = tickets.resolve(root, tid)
    except Exception as e:  # noqa: BLE001 - Refused from the core already says what to do
        if e.__class__.__name__ == "Refused":
            raise Refused(str(e)) from None
        tid = _key_from_files(root, tid)  # the core could not be asked: read the ticket files themselves
    f = root / ".orch" / "tickets" / f"{tid}.json"
    if not isinstance(tid, str) or not re.fullmatch(r"t_[a-z0-9]{6,16}", tid) or not f.is_file():
        raise Refused(f"Ticket {ref} doesn't exist. Run `orch ticket list` to see your tickets.")
    try:
        key = json.loads(f.read_text(encoding="utf-8")).get("key")
    except (OSError, ValueError):
        key = None
    return key if isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", key) else tid


def _program(root: Path, rec: dict, strict: bool = True) -> str:
    """Full path of the command's program: launchd and systemd do not search the person's PATH.
    Not strict (state, stop, remove): a program that is gone since must not keep a service from being removed."""
    prog = rec["command"][0]
    cwd = root / rec.get("cwd", ".")
    if os.sep in prog or "/" in prog:
        p = Path(prog) if Path(prog).is_absolute() else (cwd / prog)
        # absolute, but links kept: a virtual environment's python is a link, and the link is what keeps
        # the environment (its resolved target is the bare python without the add-ons)
        found = os.path.abspath(p) if p.is_file() and os.access(p, os.X_OK) else None
    else:
        found = shutil.which(prog)
    if not found and not strict:
        return prog
    if not found:
        raise Refused(f"Could not find the program {prog}. Give its full path after --, then try again.")
    return found


def _external_disk(path: Path) -> bool:
    """macOS: the folder lies on an external disk, where launchd cannot start a job (report r-1120-0610-services)."""
    try:
        from orch import macfolders

        return bool(macfolders.external_disk(path))
    except (ImportError, AttributeError):  # an older core: the job starts in the workspace as before
        return False


def _spec(root: Path, rec: dict, wid: str | None = None, strict: bool = True) -> drivers.Spec:
    wid = wid or _workspace_id(root)
    cwd = (root / rec.get("cwd", ".")).resolve()
    log = store.log_path(root, rec["id"], wid).absolute()
    env = {"PATH": os.environ.get("PATH") or "/usr/bin:/bin"}
    if rec.get("adopted") is None and _external_disk(cwd):
        # the job runs from a home folder and is told where the workspace is (owner 20 Nov: warn, never refuse)
        env["ORCH_WORKSPACE"] = str(root.resolve())
        env["ORCH_SERVICE_DIR"] = str(cwd)
        cwd = store.home_dir(wid)
    # an adopted service runs from its own entry: its command words are only shown, never looked up
    argv = [_program(root, rec, strict and rec.get("adopted") is None), *rec["command"][1:]]
    for s in (str(cwd), str(log), *argv):
        if "\n" in s or "\r" in s or "\x00" in s:
            raise Refused("A path or word of this service has a line break in it. Fix it and try again.")
    ext = _adopted(rec)
    return drivers.Spec(
        sid=rec["id"],
        name=rec["name"],
        workspace_id=wid,
        argv=argv,
        cwd=cwd,
        log=log,
        auto=bool(rec.get("auto")),
        env=env,
        closes_itself=rec.get("closes_itself") is True,
        external=ext["entry"] if ext else None,
        external_path=Path(ext["path"]) if ext and ext.get("path") else None,
    )


def _workspace_id_or_none(root: Path) -> str | None:
    try:
        return _workspace_id(root)
    except Refused:
        return None


def _shown_log(root: Path, log: Path) -> str:
    """A log path as a person writes it: relative to the workspace, or ~/... in the home folder."""
    try:
        return log.relative_to(root).as_posix()
    except ValueError:
        pass
    try:
        return "~/" + log.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(log)


def _adopted(rec: dict) -> dict | None:
    """The existing entry an adopted service points at, or None (orch made it)."""
    a = rec.get("adopted")
    if not isinstance(a, dict) or a.get("kind") not in ("launchd", "systemd"):
        return None
    if not isinstance(a.get("entry"), str) or not re.fullmatch(r"[A-Za-z0-9@._-]{1,200}", a["entry"]):
        return None
    if a.get("path") is not None and not (isinstance(a["path"], str) and a["path"].startswith("/")):
        return None
    return a


def _same_kind(drv: drivers.Driver, rec: dict) -> None:
    a = rec.get("adopted")
    if a is not None and (_adopted(rec) is None or a.get("kind") != drv.name):
        raise Refused(
            f"{rec['name']} was found on another kind of computer. Forget it: orch services remove {rec['id']}"
        )


def _refuse_protected(drv: drivers.Driver, spec: drivers.Spec) -> None:
    """macOS: a launchd job cannot use Documents, Desktop, Downloads or iCloud Drive (it stops at once with
    "getcwd: Operation not permitted"); refuse before anything is written or started. An adopted job runs from its own
    entry and is left alone."""
    if drv.name != "launchd" or spec.external:
        return
    try:
        from orch import macfolders
    except ImportError:  # an older core: the start check still names the reason from the log
        return
    hit = macfolders.first_protected([spec.cwd, Path(spec.argv[0])])
    if not hit:
        return
    path, word = hit
    what = "This workspace is" if path == spec.cwd else f"The program {macfolders.shown(path)} is"
    raise Refused(
        f"{what} in {word}, and macOS does not let background jobs use that folder, so {spec.name} would stop at "
        "once. Move it to a folder such as ~/code (not Documents, Desktop, Downloads or iCloud Drive), then try again."
    )


def _driver() -> drivers.Driver:
    d = drivers.get()
    d.check()
    return d


def _row(root: Path, rec: dict, st: drivers.Status | None, off: bool = False) -> dict:
    running = bool(st and st.running)
    since = (st.since if st else None) or store.last_change(root, rec["id"]) or rec.get("created_at")
    row = {
        "id": rec["id"],
        "name": rec["name"],
        "state": "unknown" if st and st.unknown else "running" if running else "stopped",
        "since": since,
        "auto": bool(rec.get("auto")) and not off,
        "important": bool(rec.get("important")),
        "made_by": rec.get("made_by"),
        "port": rec.get("port"),
        "command": _masked_command(root, rec["command"]),
        "cwd": rec.get("cwd", "."),
        "depends": watch.depends_of(rec),
    }
    # Shared previews use the configured address, not the dashboard's possibly proxied host.
    if rec.get("share") and rec.get("port"):
        from . import share

        try:
            row["url"] = f"http://{share.settings(root)['name']}:{rec['port']}/"
        except Refused:
            pass
    if running and st and st.pid:
        row["pid"] = st.pid
    row.update(watch.row_extra(root, rec, st))
    if row["failing"]:
        row["state"] = "failing"
    return row


def _rows(root: Path) -> tuple[list[dict], int, str | None]:
    recs, bad = store.load_all(root)
    note, unasked = None, False
    try:
        drv = _driver()
        wid = _workspace_id(root)
    except Refused as e:
        drv, wid, note = None, None, str(e)
        unasked = isinstance(e, (drivers.Unavailable, drivers.NoAnswer))
    rows = []
    for r in recs:
        st, off = drivers.Status(running=False, unknown=True) if unasked else None, False
        if drv and wid:
            try:
                _same_kind(drv, r)
                spec = _spec(root, r, wid, strict=False)
                st = drv.status(spec)
                off = _switched_off(drv, r, spec)
            except drivers.NoAnswer:
                st = drivers.Status(running=False, unknown=True)
            except Refused:
                st = None
        rows.append(_row(root, r, st, off))
    return rows, bad, note


# ---------------------------------------------------------------- secrets


def _no_secret(root: Path, rec: dict) -> None:
    """A new service's name and command must not hold a secret (they are shown in list, log and the page)."""
    try:
        from orch import secretscan
    except ImportError:  # the core is always there (python -m under orch); never a silent pass
        raise Refused("Could not check the command for secrets. Update orch and try again.") from None
    hits = secretscan.find("\n".join([rec["name"], *rec["command"]]), root)
    unreadable = any(h.get("kind") == "keys-unreadable" for h in hits)
    if unreadable or (hits and all(h.get("kind") == "stored-key" for h in hits)):  # stored-key: an older core
        why = _stored_keys_unreadable(root)
        if why or unreadable:  # the comparison could not run: say why instead of blaming a harmless command
            why = why or "orch could not read them. Try again in a moment."
            raise Refused(f"Could not compare the command with this workspace's stored keys, because {why}")
    if hits:
        raise Refused(
            "The name or command holds a secret. Leave it out and read it inside the command with orch secret exec."
        )


def _stored_keys_unreadable(root: Path) -> str | None:
    """The core's own words when the stored keys cannot be read (then every check reports a stored key)."""
    try:
        from orch import keystore

        keystore.all_needles(root)
    except Exception as e:  # noqa: BLE001 - only to say why; the add stays refused either way
        return _plain_reason(e)
    return None


def _plain_reason(e: Exception) -> str:
    text = " ".join(str(e).split()).removeprefix("Refused: ")[:1000]
    return text if text else "orch could not read them. Try again in a moment."


def _masked_command(root: Path, argv: list[str]) -> list[str]:
    """The command words for output; a word with a secret (a record edited by hand) is shown as ••••••."""
    try:
        from orch import secretscan

        out = [MASK if "\n" in a or "\r" in a or secretscan.find(a, root) else a for a in argv]
        # a value split over several words: hide all but the program
        if any(secretscan.find(sep.join(out), root) for sep in ("\n", " ")):
            out = [out[0] if not secretscan.find(out[0], root) else MASK, *(MASK for _ in out[1:])]
    except Exception:  # noqa: BLE001 - never a pass: hide every word
        return [MASK for _ in argv]
    return out


# ---------------------------------------------------------------- log lines


# While masking, a hidden value is the core's own placeholder: the scan knows "password=[hidden]" is already
# hidden, but reads "password=••••••" as a new value and would hide the whole line (ORCH-933). The •••••• is
# put in only for display, after every scan.
HIDDEN = "[hidden]"


def _mask_line(line: str, root: Path) -> str:
    """The line with the secret value replaced by [hidden]; the whole line (MASK) when the value cannot be told
    apart."""
    from orch import phone_view, secretscan

    def clean(text: str) -> bool:
        try:
            return not secretscan.find(text, root)
        except Exception:  # noqa: BLE001 - never a pass
            return False

    out = line
    for _kind, rx in secretscan.PATTERNS:
        out = rx.sub(HIDDEN, out)
    # The scan's own line rules first: they know where a value ends (a quoted value with spaces, a cookie
    # header to the end of the line), so no part of it stays.
    out = phone_view._scrub_text(out)
    if clean(out):
        return out
    # key=value, key: value, --flag value: keep the name, hide what follows it (a quoted value as a whole)
    out = re.sub(
        r"(?i)([\w.-]*(?:[=:]\s*|\s+--?[\w-]+\s+))(\"[^\"]*\"?|'[^']*'?|\S+)",
        lambda m: m.group(1) + HIDDEN,
        out,
    )
    return out if clean(out) else MASK


def _shown_is_safe(shown: str, root: Path) -> bool:
    """The line as shown (dots in place of [hidden]) once more through the scan: only a password-like value
    may hit (the dots after a label read as one); a token shape or a stored key value must not appear."""
    from orch import secretscan

    try:
        return all(h["kind"] == "secret-value" for h in secretscan.find(shown, root))
    except Exception:  # noqa: BLE001 - never a pass
        return False


def tail_masked(root: Path, path: Path, lines: int) -> list[str]:
    _scanner()
    if not path.is_file():
        return []
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - 256 * 1024))
        raw = f.read().decode("utf-8", errors="replace")
    got = raw.replace("\r\n", "\n").split("\n")
    if size > 256 * 1024:
        got = got[1:]  # the first line may be cut
    if got and got[-1] == "":
        got = got[:-1]
    return mask_lines(root, got[-(lines + onetime.CONTEXT) :])[
        -lines:
    ]  # context: a code alone after `Your code:`


def _scanner():
    try:
        from orch import secretscan
    except ImportError:  # the core is always there (python -m under orch); never a silent pass
        raise Refused("Could not check the log for secrets. Update orch and try again.") from None
    return secretscan


def mask_lines(root: Path, got: list[str]) -> list[str]:
    """Each line through the core secret scan; a hit shows ••••••."""
    secretscan = _scanner()
    got = [re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", ln) for ln in got]
    text = "\n".join(got)
    try:
        found = secretscan.find(text, root)
    except Exception:  # noqa: BLE001 - never a pass: hide everything
        return [MASK for _ in got]
    hits = {h["line"] for h in found}
    # A stored key value is hidden with its whole line: masking a part inside it (its own "password=x") could
    # cut it so the rest no longer matches and stays shown.
    whole = {h["line"] for h in found if h["kind"] in ("stored-key", "keys-unreadable")}
    out = [
        (MASK if (i + 1) in whole else _mask_line(ln, root)) if (i + 1) in hits else ln
        for i, ln in enumerate(got)
    ]
    try:
        if secretscan.find("\n".join(out), root):  # e.g. a stored value split over lines: hide everything
            return [MASK for _ in out]
    except Exception:  # noqa: BLE001 - never a pass
        return [MASK for _ in out]
    shown = [ln.replace(HIDDEN, MASK) if (i + 1) in hits else ln for i, ln in enumerate(out)]
    safe = [ln if (i + 1) not in hits or _shown_is_safe(ln, root) else MASK for i, ln in enumerate(shown)]
    # one-time sign-in codes and links the core scan lets pass on purpose (ORCH-4160, e2e r12 finding 17)
    return onetime.hide_lines(safe)


# ---------------------------------------------------------------- commands


def _emit(args, data: dict, text: str) -> int:
    print(json.dumps(data, ensure_ascii=False) if args.json else text)
    return 0


def _file_trouble(e: OSError) -> str:
    """One plain sentence for a file orch could not read or change."""
    from orch.errors import disk_full

    if full := disk_full(e):  # the core's sentence: no other program is in the way
        return str(full)
    what = f" {Path(str(e.filename)).name}" if e.filename else ""
    why = e.strerror or type(e).__name__
    return (
        f"orch could not read or change the file{what} ({why}). Close any program that has it open, check that"
        " you may change it, then try again."
    )


def _fail(args, msg: str) -> int:
    if args.json:
        print(json.dumps({"error": msg}, ensure_ascii=False))
    else:
        print(f"Refused: {msg}", file=sys.stderr)
    return 2


def _list_text(rows: list[dict], bad: int, note: str | None) -> str:
    lines = []
    for r in rows:
        bits = [r["state"].capitalize()]
        if r.get("health") and r["state"] not in ("stopped", "unknown"):
            bits.append(r["health"]["text"])
        if r["auto"]:
            bits.append("starts by itself")
        if r.get("port"):
            bits.append(f"port {r['port']}")
        lines.append(f"{r['id']}  {r['name']}  ({', '.join(bits)})")
    if not lines:
        lines.append("No services yet.")
    if bad:
        lines.append(f"{bad} file(s) in .orch/addons/services/services could not be read and are skipped.")
    if note:
        lines.append(note)
    lines.append('Next: orch services add "<name>" --id <id> -- <command>  (or start / stop / log <id>)')
    return "\n".join(lines)


def _switched_off(drv: drivers.Driver, rec: dict, spec: drivers.Spec) -> bool:
    """An adopted job switched off outside orch (launchctl disable) does not start by itself (ORCH-1003).
    orch's own entries follow the record: auto on/off enables or disables the label itself."""
    return rec.get("adopted") is not None and bool(rec.get("auto")) and drv.switched_off(spec)


def _state(root: Path, drv: drivers.Driver, rec: dict, wid: str) -> dict:
    spec = _spec(root, rec, wid, strict=False)
    return _row(root, rec, drv.status(spec), _switched_off(drv, rec, spec))


SETTLE_QUIET = (
    10.0  # seconds a job that is not even launching gets before it counts as stopped (uv run builds first)
)
SETTLE_LAUNCH = 90.0  # seconds a job the platform is still launching gets (slow start under load)


SETTLE_HOLD = 2.0  # seconds the same process must stay up before a start counts as running (ORCH-1634)


def _settle(drv, spec, runs0: int | None = None) -> str:
    """After a start: "running" once the same process stayed up SETTLE_HOLD seconds; "starting" when the platform
    is still launching it after SETTLE_LAUNCH; else "stopped": it never came, or it came up and went away, or the
    platform started it again (a job that exits at once under KeepAlive or Restart=, ORCH-1634)."""
    t0 = time.monotonic()
    up: tuple[int | None, float] | None = None  # (pid, when) of the process first seen up
    while True:
        st = drv.status(spec)
        now = time.monotonic()
        runs = watch._runs(drv, spec)
        if isinstance(runs, int) and runs - (runs0 or 0) >= 2:
            return "stopped"
        if st.running:
            if up is None:
                up = (st.pid, now)
            elif st.pid != up[0]:
                return "stopped"
            if now - up[1] >= SETTLE_HOLD:
                return "running"
        elif up is not None:
            return "stopped"
        elif now - t0 >= (SETTLE_LAUNCH if st.starting else SETTLE_QUIET):
            return "starting" if st.starting else "stopped"
        time.sleep(0.5)


def _why_stopped(root: Path, drv, spec, since: float) -> str:
    """After a start that did not stay running: the last line the job wrote since then (secrets hidden), and the
    folder hint when macOS refused it ("getcwd: Operation not permitted"). Empty when the log says nothing new."""
    log = store.read_log_path(root, spec.sid, spec.workspace_id)  # a job loaded before the move: the old log
    try:
        if log.stat().st_mtime < since - 1:
            return ""
        lines = [ln for ln in tail_masked(root, log, 20) if ln.strip()]
    except (OSError, Refused):
        return ""
    if not lines:
        return ""
    last = lines[-1].strip()[:200]
    out = f" Its log ends with: {last}{'' if last.endswith(('.', '!', '?')) else '.'}"
    if drv.name == "launchd" and any("Operation not permitted" in ln for ln in lines):
        out += (
            " macOS did not let it use its folder: move the workspace or the program out of Documents, Desktop, "
            "Downloads and iCloud Drive (for example to ~/code), and keep the program off an external disk."
        )
    if drv.name == "launchd" and any("no route to host" in ln.lower() for ln in lines):
        out += (
            " macOS keeps background services off this computer's local network: use the private network address, "
            "or allow it in System Settings, Privacy & Security, Local Network."
        )
    return out


def _sign_in_note(drv, spec, rec: dict) -> str | None:
    """After a start that did not run because nobody is signed in at the computer (Windows, ORCH-6669)."""
    if not drv.status(spec).signed_out:
        return None
    then = (
        "It starts when you sign in there."
        if rec.get("auto")
        else f"Sign in there, then start it: orch services start {rec['id']}"
    )
    return f"{rec['name']} is not running: {watch.SIGN_IN_WHY}. {then}"


def _no_log_why(root: Path, drv, spec, since: float) -> str:
    """launchd ended the job with 78 before it ran and wrote no log: it could not open the log or the folder."""
    try:
        st = store.read_log_path(root, spec.sid, spec.workspace_id).stat()
        written = (
            st.st_mtime >= since - 1 and st.st_size > 0
        )  # launchd may create the log and still fail (78)
    except OSError:
        written = False
    last = getattr(drv, "last_exit", None)
    if written or drv.name != "launchd" or last is None or last(spec) != 78:
        return ""
    return (
        " macOS did not let it open its log or its folder, so it never ran. Keep the program off an external disk "
        "and out of Documents, Desktop, Downloads and iCloud Drive."
    )


def _external_note(drv, spec) -> str | None:
    """services add on an external disk: what changes for the job (owner 20 Nov: warn, never refuse)."""
    if drv.name != "launchd" or "ORCH_WORKSPACE" not in spec.env:
        return None
    note = (
        "This workspace is on an external disk, and macOS does not let background services use it. So "
        f"{spec.name} runs from your home folder: paths in its command count from there, and ORCH_WORKSPACE holds "
        "the workspace folder. macOS may also keep it off this computer's local network (use the private network "
        "address)."
    )
    if _external_disk(Path(spec.argv[0])):
        note += f" Its program {spec.argv[0]} is on the external disk too and may be blocked: keep it on this Mac."
    return note


def _share_port_note(root: Path, rec: dict) -> str | None:
    """services add: the command names a port of the range folders are shared on, but the service was given no
    --port, so orch does not know the port is in use (ORCH-5305: a share then lost its port to such a service)."""
    if rec.get("port") is not None:
        return None
    from . import share

    try:
        ports = set(share.settings(root)["ports"])
    except Refused:  # sharing is not set up here: no range to compare with
        return None
    named = {int(n) for a in rec["command"] for n in re.findall(r"(?<![\w.])\d{4,5}(?![\w.])", a)}
    hit = sorted(named & ports)
    if not hit:
        return None
    return (
        f"Its command names port {hit[0]}, one of the ports orch shares folders on (share_ports), but it was added "
        f"without --port, so orch cannot see that it uses the port. Add it again with --port {hit[0]}: "
        f"orch services remove {rec['id']}, then the same orch services add with --port {hit[0]}."
    )


def _person_only_at_login() -> None:
    """ORCH-5172: a job that starts at login runs outside any helper run, and orch pause does not stop it."""
    from orch import tickets

    if tickets.agent_tool() or os.environ.get("ORCH_RUN"):
        raise Refused(
            "Only a person makes a service start at login. Add it without --auto, or ask them on your "
            "ticket with orch ask."
        )


def _own(root: Path, rec: dict) -> bool:
    """A service the helper's own ticket made. An adopted job is the person's own, whoever took it over."""
    made_by, tid = rec.get("made_by"), os.environ.get("ORCH_TICKET")
    if rec.get("adopted") is not None or not tid or not isinstance(made_by, dict):
        return False
    try:
        return made_by.get("ticket") == _ticket_key(root, tid)
    except Refused:
        return False


def _may_end(root: Path, what: str, by: str | None = None) -> None:
    """ORCH-6228: ending what is not the helper's own goes through the core's helper-shell guard (a person, a test
    workspace, or no helper and no remote sign-in: allowed). Manifest `checks_own_stop`: the core asks nothing."""
    try:
        from orch import service_guard
    except ImportError:
        raise Refused("Could not check who may stop services. Update orch and try again.") from None
    try:
        service_guard.require_change(root, by)
    except Exception as e:
        if e.__class__.__name__ != "Refused":
            raise
        raise Refused(
            f"While helpers or remote sign-in are active, a helper may stop, restart or remove only the services "
            f"of its own ticket, and {what}. Use orch ask to ask the person to do it from their own terminal "
            "or a card."
        ) from None


def cmd_add(args, root: Path) -> int:
    if args.auto:
        _person_only_at_login()
    sid = store.check_id(args.id)
    if store.exists(root, sid):
        raise Refused(f"There is already a service {sid}. Pick another id, or remove it first.")
    rec: dict = {
        "schema": store.SCHEMA,
        "id": sid,
        "name": store.clean_name(args.name),
        "command": store.clean_command(args.command),
        "cwd": store.clean_cwd(root, args.cwd),
        "auto": bool(args.auto),
        "created_at": store.now(),
    }
    if args.closes_itself:
        rec["closes_itself"] = True
    port = store.check_port(args.port)
    if port is not None:
        rec["port"] = port
    if args.ticket:
        rec["made_by"] = {"ticket": _ticket_key(root, args.ticket)}
    elif args.addon:
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,31}", args.addon):
            raise Refused(f"'{args.addon}' is not an add-on name. Use the name orch addon list shows.")
        rec["made_by"] = {"addon": args.addon}
    _no_secret(root, rec)
    drv = _driver()
    wid = _workspace_id(root)
    spec = _spec(root, rec, wid)
    _refuse_protected(drv, spec)
    store.create(root, rec)  # refused when a second add of the same id got there first
    try:
        old_log = store.set_aside_old_log(root, sid, wid)  # a re-used id starts with an empty log (ORCH-1131)
        spec.log.parent.mkdir(parents=True, exist_ok=True)
        drv.install(spec)
    except (Refused, OSError):  # nothing half-added stays: the id is free for the next try
        store.delete(root, sid)
        raise
    store.mark(root, sid, False)
    started = time.time()
    verdict = None
    if args.start:
        runs0 = watch._runs(drv, spec)
        drv.start(spec)
        store.mark(root, sid, True)
        watch.note_own_start(root, drv, spec)
        verdict = _settle(drv, spec, runs0)
    row = _state(root, drv, rec, wid)
    if row["state"] == "running" and verdict in (None, "running"):
        nxt = f"Added {rec['name']}; it is running."
    elif verdict == "starting":
        nxt = f"Added {rec['name']}; it was started and is still starting. Check later: orch services list"
    elif args.start and (waits := _sign_in_note(drv, spec, rec)):
        nxt = f"Added {rec['name']}. {waits}"
    elif args.start:
        nxt = (
            f"Added {rec['name']} and started it, but it did not stay running."
            f"{_why_stopped(root, drv, spec, started) or _no_log_why(root, drv, spec, started)}"
            f" Read its log: orch services log {sid}"
        )
    else:
        nxt = f"Added {rec['name']}. Start it: orch services start {sid}"
    if old_log is not None:
        nxt += f"\nIt starts with an empty log; the log of the earlier service {sid} was moved to {_shown_log(root, old_log)}."
    note = " ".join(x for x in (_external_note(drv, spec), _share_port_note(root, rec)) if x) or None
    return _emit_kept(args, drv, {"service": row, "next": nxt}, nxt, note)


def _emit_kept(args, drv, data: dict, text: str, note: str | None = None) -> int:
    """Linux: services keep running after logout (owner 17 Nov, ORCH-328); macOS: a workspace on an external disk.
    The line it says, if any."""
    keep = getattr(drv, "keep_running", None)
    line = " ".join(x for x in (keep() if keep else None, note) if x) or None
    if line:
        data["note"] = line
        text = f"{text}\n{line}"
    return _emit(args, data, text)


def cmd_simple(args, root: Path, verb: str, sid: str) -> int:
    if verb == "adopt":
        return cmd_adopt(args, root, sid)
    rec = store.get(root, sid)
    if verb in ("stop", "restart", "remove") and not _own(root, rec):
        _may_end(root, f"{rec['name']} is not one of them", getattr(args, "by", None))
    if verb == "auto-on":
        _person_only_at_login()
    if verb in ("important-on", "important-off"):  # only the record changes: no driver, the job keeps running
        want = verb == "important-on"
        if bool(rec.get("important")) != want:
            rec["important"] = want
            store.save(root, rec)
        nxt = (
            f"{rec['name']} is marked important: Stop asks once before it stops."
            if want
            else f"{rec['name']} is no longer marked important: Stop stops it right away."
        )
        try:  # the state is only shown: without a working service tool the change is still made and said
            row = _state(root, _driver(), rec, _workspace_id(root))
        except Refused:
            row = _row(root, rec, None)
        return _emit(args, {"service": row, "next": nxt}, nxt)
    if verb == "remove" and rec.get("adopted") is not None:  # orch did not make its entry: only forget it
        watch.drop_question(root, rec)
        store.delete(root, rec["id"])
        nxt = f"{rec['name']} is no longer managed by orch; the job itself is left as it is on this computer."
        return _emit(args, {"removed": rec["id"], "forgotten": True, "next": nxt}, nxt)
    drv = _driver()
    _same_kind(drv, rec)
    wid = _workspace_id(root)
    if verb in ("auto-on", "auto-off"):
        want = verb == "auto-on"
        if bool(rec.get("auto")) != want:
            rec["auto"] = want
            drv.set_auto(_spec(root, rec, wid))
            store.save(root, rec)
        else:
            drv.set_auto(_spec(root, rec, wid))  # make the entry match the record (cheap, idempotent)
        nxt = (
            f"{rec['name']} starts by itself after this computer restarts."
            if want
            else f"{rec['name']} no longer starts at every sign-in. After a crash, or when this computer restarts while it"
            " runs, it still starts again; stop it to keep it off."
        )
        return _emit(args, {"service": _state(root, drv, rec, wid), "next": nxt}, nxt)
    if verb == "remove":
        spec = _spec(root, rec, wid, strict=False)
        drv.uninstall(spec)
        watch.drop_question(root, rec)
        try:
            store.delete(root, sid)
        except OSError as e:  # the job is gone, its record is not: say so instead of a silent half-remove
            raise Refused(
                f"Stopped and removed the job of {rec['name']}, but orch could not delete its record"
                f" .orch/addons/services/services/{sid}.json ({e.strerror or type(e).__name__}). Delete that file,"
                " then it no longer shows in orch services list."
            ) from None
        # the log stays; a new service with this id moves it aside when it is added (ORCH-1131)
        nxt = f"Removed {rec['name']}. Its log stays in {_shown_log(root, store.read_log_path(root, sid, wid))}."
        return _emit(args, {"removed": sid, "next": nxt}, nxt)
    spec = _spec(root, rec, wid, strict=verb != "stop")
    was_stopped = verb == "stop" and _state(root, drv, rec, wid)["state"] == "stopped"
    if verb != "stop":
        _refuse_protected(drv, spec)
    started = time.time()
    runs0 = watch._runs(drv, spec) if verb != "stop" else None
    getattr(drv, verb)(spec)
    store.mark(root, sid, verb != "stop")
    verdict = None
    if verb != "stop":
        watch.note_own_start(root, drv, spec)
        verdict = _settle(drv, spec, runs0)
    row = _state(root, drv, rec, wid)
    for _ in range(
        START_WAIT_TRIES if verdict == "running" else 0
    ):  # a job can take a moment to show as alive
        if row["state"] == "running":
            break
        time.sleep(START_WAIT_STEP)
        row = _state(root, drv, rec, wid)
    words = {"start": "Started", "stop": "Stopped", "restart": "Restarted"}[verb]
    nxt = f"{rec['name']} is already stopped." if was_stopped else f"{words} {rec['name']}."
    if verdict == "starting":
        nxt = f"{rec['name']} is still starting. Check later: orch services list"
    elif verdict is not None and (verdict == "stopped" or row["state"] != "running"):
        nxt = _sign_in_note(drv, spec, rec) or (
            f"{rec['name']} did not stay running."
            f"{_why_stopped(root, drv, spec, started) or _no_log_why(root, drv, spec, started)}"
            f" Read its log: orch services log {sid}"
        )
    return _emit(args, {"service": row, "next": nxt}, nxt)


def cmd_leave(args, root: Path) -> int:
    """`orch uninstall` (manifest `leave = true`): stop and remove every entry this add-on put in the computer's
    service tool for this workspace, so nothing of orch keeps running or starts again at the next sign-in, and the
    orch tool folder can be removed (ORCH-3664: a running keeper held it on Windows). The logs stay. Adopted jobs were
    not made by orch: they are left as they are. Any service that cannot be removed: exit 2 with the one next step."""
    _may_end(root, "this would remove every service")
    recs, bad = store.load_all(root)
    if getattr(args, "look", False):  # `orch addon remove services` asks what stays; nothing is changed
        left = [r["name"] for r in recs if r.get("adopted") is None]
        nxt = (
            f"Still on this computer: {', '.join(left)}."
            if left
            else "No services are left on this computer."
        )
        return _emit(args, {"left": left, "next": nxt}, nxt)
    if bad:
        raise Refused(
            f"{bad} service file(s) in {store.records_dir(root)} cannot be read, so orch cannot remove their"
            " services. Delete the files that orch services list does not show from that folder, then run orch"
            " uninstall again."
        )
    own = [r for r in recs if r.get("adopted") is None]
    removed: list[str] = []
    failed: list[tuple[dict, str]] = []
    if own:
        drv = _driver()
        wid = _workspace_id(root)
        for rec in own:
            try:
                _same_kind(drv, rec)
                drv.uninstall(_spec(root, rec, wid, strict=False))
                store.delete(root, rec["id"])
            except (Refused, OSError, subprocess.SubprocessError) as e:
                failed.append((rec, _plain_reason(e)))
                continue
            removed.append(rec["name"])
    if failed:
        rec, why = failed[0]
        raise Refused(
            f"Could not remove the service {rec['name']}: {why} Remove it with: orch services remove {rec['id']}"
            ", then run orch uninstall again."
        )
    nxt = (
        f"Stopped and removed {len(removed)} service(s): {', '.join(removed)}."
        if removed
        else "No services to remove."
    )
    return _emit(args, {"removed": removed, "next": nxt}, nxt)


def cmd_log(args, root: Path) -> int:
    rec = store.get(root, args.id)
    n = args.lines
    if not 1 <= n <= 1000:
        raise Refused("Give a number of lines from 1 to 1000.")
    lines = _log_lines(root, rec, n)
    if args.json:
        print(json.dumps({"id": rec["id"], "lines": lines}, ensure_ascii=False))
        return 0
    print("\n".join(lines) if lines else no_log_text(rec, _is_failing(root, rec)))
    return 0


def _is_failing(root: Path, rec: dict) -> bool:
    """Whether the list shows this service as Failing now; False when that cannot be read (the log still answers)."""
    try:
        return _state(root, _driver(), rec, _workspace_id(root))["state"] == "failing"
    except (Refused, OSError):
        return False


def no_log_text(rec: dict, failing: bool = False, page: bool = False) -> str:
    """What to say when there is nothing to show, for `orch services log` and the Services page (one text,
    ORCH-5664). An adopted job whose own log orch cannot find keeps none here. A failing service with an empty
    log gives no reason: say so and the next step (ORCH-2525), on the page its Restart button."""
    a = _adopted(rec)
    if a and not _has_own_log(a):
        return "orch keeps no log for this job."
    if failing and not a:
        step = "Try Restart." if page else f"Try: orch services restart {rec['id']}"
        return f"{rec['name']} is not running and wrote no log, so no reason is known. {step}"
    return f"{rec['name']} has not written anything yet."


def _has_own_log(a: dict) -> bool:
    if a["kind"] == "launchd":
        from .found import launchd_log

        return bool(a.get("path")) and launchd_log(Path(a["path"])) is not None
    return shutil.which("journalctl") is not None


def _log_lines(root: Path, rec: dict, n: int) -> list[str]:
    a = _adopted(rec)
    if rec.get("adopted") is None:
        return tail_masked(root, store.read_log_path(root, rec["id"], _workspace_id_or_none(root)), n)
    if a and a["kind"] == "launchd" and a.get("path"):
        from .found import launchd_log

        log = launchd_log(Path(a["path"]))
        return tail_masked(root, log, n) if log else []
    if a and a["kind"] == "systemd":
        tool = shutil.which("journalctl")
        if not tool:
            return []
        k = n + onetime.CONTEXT
        cp = drivers.run_tool([tool, "--user", "-u", a["entry"], "-n", str(k), "-o", "cat", "--no-pager"])
        return mask_lines(root, cp.stdout.splitlines()[-k:])[-n:] if cp.returncode == 0 else []
    return []


# ---------------------------------------------------------------- found and adopt


def _found_text(items: list[dict], others: int = 0) -> str:
    extra = (
        f"{others} other program{'s' if others != 1 else ''} run{'' if others != 1 else 's'} here."
        if others
        else ""
    )
    if not items:
        base = "Nothing found: orch sees no other background jobs of your account on this computer."
        return f"{base} {extra}" if extra else base
    lines = []
    for it in items:
        bits = ["Running" if it["running"] else "Stopped"]
        if it["auto"]:
            bits.append("starts by itself")
        lines.append(f"{it['id']}  {it['name']}  ({', '.join(bits)}) - {it['what']}")
    lines.append("Next: orch services adopt <id> to manage one with orch (nothing changes until then)")
    if extra:
        lines.append(extra)
    return "\n".join(lines)


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return s or "found"


def _free_id(root: Path, want: str | None, name: str) -> str:
    if want:
        sid = store.check_id(want)
        if store.exists(root, sid):
            raise Refused(f"There is already a service {sid}. Pick another id with --id.")
        return sid
    base = _slug(name)
    for i in range(1, 100):
        sid = base if i == 1 else f"{base[:36]}-{i}"
        if not store.exists(root, sid):
            return sid
    raise Refused("Could not pick an id for it. Give one with --id.")


def cmd_adopt(args, root: Path, fid: str) -> int:
    """Manage with orch: a record that points at the existing entry. The entry itself is not touched."""
    from . import found

    if isinstance(fid, str) and fid.startswith("process:"):
        it = found.get(root, fid)
        cmd = " ".join(it["command"])
        raise Refused(
            f"{it['name']} is a program without a service entry, so orch cannot take it over as it is: to keep it "
            f'running with orch, stop it yourself, then add it: orch services add "{it["name"]}" --id <id> -- {cmd}'
        )
    it = found.get(root, fid)
    drv = _driver()
    how = it["how"]
    if how.get("kind") != drv.name:
        raise Refused(f"{it['name']} cannot be managed on this computer. Run orch services found again.")
    name = store.clean_name(getattr(args, "name", None) or it["name"])
    _no_secret(
        root, {"name": name, "command": []}
    )  # the name shows in list, questions and the page, as with add
    sid = _free_id(root, getattr(args, "id", None), name)
    try:
        command = store.clean_command(it["command"])
    except Refused:
        command = [it["name"]]
    entry = how["label"] if how["kind"] == "launchd" else how["unit"]
    made_by: dict = {"found": True}
    if getattr(args, "ticket", None):
        made_by["ticket"] = _ticket_key(root, args.ticket)
    rec = {
        "schema": store.SCHEMA,
        "id": sid,
        "name": name,
        "command": command,
        "cwd": ".",
        "auto": bool(it["auto"]),
        "created_at": store.now(),
        "made_by": made_by,
        "adopted": {"kind": how["kind"], "entry": entry, "path": how.get("path")},
    }
    wid = _workspace_id(root)
    store.create(root, rec)
    row = _state(root, drv, rec, wid)
    nxt = f"{name} is now managed by orch (id {sid}); it was not moved, changed or restarted."
    return _emit_kept(args, drv, {"service": row, "next": nxt}, nxt)


def check_pass(root: Path) -> tuple[list[dict], list[str], int]:
    """One pass over every service: health, failing, the one question and acting on its answer (no loop).
    The caller holds the check lock (service.check_pass)."""
    recs, bad = store.load_all(root)
    drv = _driver()
    wid = _workspace_id(root)
    out, said = [], []
    for rec in recs:
        if (
            os.name != "nt" and _adopted(rec) is None
        ):  # Windows: the keeper rotates before each start (ORCH-3871)
            store.rotate_logs(root, rec["id"], wid)
        try:
            _same_kind(drv, rec)
            res = watch.check_one(root, drv, rec, _spec(root, rec, wid, strict=False))
        except Refused as e:
            res = {"id": rec["id"], "name": rec["name"], "error": str(e)}
            said.append(f"{rec['name']}: {e}")
        else:
            if res.get("did"):
                said.append(res["did"])
            elif res["failing"]:
                said.append(f"{rec['name']} keeps stopping; the question is open.")
            elif res.get("unhealthy"):
                said.append(f"{rec['name']}: {res['health']['text']}.")
        out.append(res)
    if not recs:
        said.append("No services yet.")
    elif not said:
        said.append(f"Checked {len(recs)} service(s); all as expected.")
    return out, said, bad


def cmd_check(args, root: Path) -> int:
    with service.check_pass(root, wait=service.CHECK_WAIT):
        out, said, bad = check_pass(root)
    data: dict = {"checked": out, "unreadable": bad}
    return _emit(args, data, "\n".join(said))


def cmd_checker(args, root: Path) -> int:
    """start | stop | status without a service id: the regular check (run by orch start and turning Services on)."""
    if args.cmd == "start":
        pid = service.start(root)
        text = f"The regular check runs: every {service.EVERY_SECS} seconds (pid {pid})."
        return _emit(args, {"running": True, "pid": pid}, text)
    if args.cmd == "stop":
        _may_end(root, "the regular check belongs to no ticket")
        stopped = service.stop(root)
        text = "The regular check stopped." if stopped else "The regular check was not running."
        keep = _still_running(root)
        if keep:  # the computer's service tool keeps them; only orch's watching ends (ORCH-935)
            what, them = ("1 service keeps", "it") if keep == 1 else (f"{keep} services keep", "them")
            text += f"\n{what} running on this computer; orch does not watch {them} while the check is off."
        return _emit(args, {"stopped": stopped, "still_running": keep}, text)
    pid = service.running_pid(root)
    if pid:
        return _emit(args, {"running": True, "pid": pid}, f"The regular check runs (pid {pid}).")
    text = "The regular check is off. Start it: orch start (or orch services start)"
    _emit(args, {"running": False}, text)
    return 1


def _still_running(root: Path) -> int:
    """How many of this workspace's services run now (or are being started again): stopping the regular check
    leaves them running. 0 when that cannot be told."""
    recs, _bad = store.load_all(root)
    if not recs:
        return 0
    try:
        drv, wid = _driver(), _workspace_id(root)
    except (Refused, OSError):
        return 0
    n = 0
    for r in recs:
        try:
            st = drv.status(_spec(root, r, wid, strict=False))
        except (Refused, OSError):
            continue
        n += bool(st.running or st.starting)
    return n


def refresh_pass(root: Path) -> list[str]:
    """Once when the regular check starts (orch start, an update's restart): entries an older orch wrote are
    brought up to date by the driver (ORCH-3615: a launchd job of ProcessType Background ran at priority 4).
    Adopted jobs are the person's own and left alone. One line per job changed or failing; never raises."""
    try:
        drv = _driver()
        if not callable(getattr(drv, "refresh", None)):
            return []
        recs, _bad = store.load_all(root)
        wid = _workspace_id(root)
    except Exception:  # noqa: BLE001 - no service tool here, or no record: nothing to bring up to date
        return []
    said = []
    for rec in recs:
        if _adopted(rec) is not None:
            continue
        try:
            _same_kind(drv, rec)
            spec = _spec(root, rec, wid, strict=False)
            if drv.refresh(spec):
                with contextlib.suppress(Exception):
                    watch.note_own_start(root, drv, spec)  # a reload is no stop of its own
                said.append(f"{rec['name']}: now runs at normal priority (its entry was from an older orch).")
        except Exception as e:  # noqa: BLE001 - one job never stops the others
            afterupdate.owe(root, rec["id"])  # it may be stopped now: the next rounds start it (ORCH-4727)
            said.append(f"{rec['name']}: could not bring its entry up to date ({str(e)[:200]}).")
    return said


def _checker_round(root: Path) -> None:
    _out, said, _bad = check_pass(root)
    for line in said:
        if not line.startswith(("Checked ", "No services yet.")):
            print(f"{store.now()} {line}", flush=True)


def run(args) -> int:
    root = _root(args.dir)
    cmd = args.cmd
    if cmd == "list" or (cmd == "act" and args.verb == "list" and args.target == ["services"]):
        rows, bad, note = _rows(root)
        data = {"services": rows, "unreadable": bad}
        if note:
            data["note"] = note
        return _emit(args, data, _list_text(rows, bad, note))
    if cmd == "add":
        return cmd_add(args, root)
    if cmd == "share":
        from .share import cmd_share

        return cmd_share(args, root)
    if cmd == "check":
        return cmd_check(args, root)
    if cmd == "found":
        from . import found

        items = found.scan(root)
        note = found.note()
        if note:
            return _emit(args, {"found": items, "note": note}, note)
        n = found.others(root)
        return _emit(args, {"found": items, **({"others": n} if n else {})}, _found_text(items, n))
    if cmd == "adopt":
        return cmd_adopt(args, root, args.found_id)
    if cmd in ("start", "stop") and args.id is None:
        return cmd_checker(args, root)
    if cmd == "status":
        return cmd_checker(args, root)
    if cmd == "watch":
        fresh = [True]  # the first round of this checker also brings old entries up to date (ORCH-3615)

        def one_round() -> None:
            if fresh:
                fresh.clear()
                for line in [*refresh_pass(root), *afterupdate.run(root, first=True)]:
                    print(f"{store.now()} {line}", flush=True)
            else:
                for line in afterupdate.run(root):
                    print(f"{store.now()} {line}", flush=True)
            _checker_round(root)

        return service.watch(root, one_round, log=lambda m: print(m, flush=True))
    if cmd in ("start", "stop", "restart", "remove"):
        return cmd_simple(args, root, cmd, args.id)
    if cmd == "auto":
        return cmd_simple(args, root, f"auto-{args.value}", args.id)
    if cmd == "important":
        return cmd_simple(args, root, f"important-{args.value}", args.id)
    if cmd == "act":
        if len(args.target) != 1:
            raise Refused("Say which service: orch services act <verb> -- <id>")
        return cmd_simple(args, root, args.verb, args.target[0])
    if cmd == "leave":
        return cmd_leave(args, root)
    if cmd == "log":
        return cmd_log(args, root)
    if cmd == "needs":  # W-054 A: Home hears of a failing service only when work depends on it
        from . import needs

        rs = needs.rows(_rows(root)[0])
        return _emit(
            args, rs, "\n".join(f"{r['title']}: {r['text']}" for r in rs) or "Nothing needs you here."
        )
    if cmd == "view":
        from .view import build

        try:  # read-only; a computer that cannot list its jobs simply shows no Found group
            from . import found

            found_items = found.scan(root)
        except (OSError, ValueError, Refused, subprocess.SubprocessError):
            found_items = []
        print(json.dumps(build(root, _rows(root), found_items), ensure_ascii=False))
        return 0
    raise Refused(f"Unknown command {cmd}.")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: list[str] = []
    if "--" in argv:  # everything after -- is the service's command (add) or the target (act), word by word
        i = argv.index("--")
        argv, command = argv[:i], argv[i + 1 :]
    ap = PlainParser(prog="orch services")
    ap.add_argument("--dir", default=os.environ.get("ORCH_ROOT", "."))
    sub = ap.add_subparsers(dest="cmd", required=True)

    def p(name, **kw):
        s = sub.add_parser(name, **kw)
        s.add_argument("--json", action="store_true")
        return s

    p("list")
    p("check")
    p("found")
    s = p("adopt")
    s.add_argument("found_id")
    s.add_argument("--name")
    s.add_argument("--id")
    s.add_argument("--ticket")
    s = p("add")
    s.add_argument("name")
    s.add_argument("--id", required=True)
    s.add_argument("--port", type=int)
    s.add_argument("--ticket")
    s.add_argument("--addon")
    s.add_argument("--cwd")
    s.add_argument("--auto", action="store_true")
    s.add_argument("--start", action="store_true")
    s.add_argument("--closes-itself", action="store_true")
    s = p("share")
    s.add_argument("folder")
    s.add_argument("--ticket", required=True)
    s.add_argument("--port", type=int)
    s.add_argument("--id")
    for verb in ("start", "stop"):  # without an id: the regular check (orch start runs these)
        p(verb).add_argument("id", nargs="?")
    for verb in ("restart", "remove"):
        p(verb).add_argument("id")
    p("status")
    sub.add_parser("watch")  # no help text: argparse then leaves it out of the list
    for name in ("auto", "important"):
        s = p(name)
        s.add_argument("id")
        s.add_argument("value", choices=("on", "off"))
    s = p("log")
    s.add_argument("id")
    s.add_argument("--lines", type=int, default=20)
    s = p("act")
    s.add_argument("verb", choices=ACT_VERBS)
    s.add_argument("--by")
    p("view")
    p("needs")
    p("leave").add_argument("--look", action="store_true")
    want_json = "--json" in argv
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        if want_json and e.code:
            print(json.dumps({"error": "That command is not complete. See: orch services --help"}))
            return 2
        raise
    args.json = bool(getattr(args, "json", False)) or want_json
    args.command = command
    args.target = command
    if args.cmd not in ("add", "act") and command:
        return _fail(args, "Nothing goes after -- for this command. Leave it out and try again.")
    try:
        return run(args)
    except Refused as e:
        with contextlib.suppress(Exception):  # the core counts it with its words and its command (#6821)
            from orch import refusals

            refusals.hand(e, ap, argv)
        return _fail(args, str(e))
    except BrokenPipeError:  # the reader went away (orch ... | head): as before
        raise
    except OSError as e:  # a file held by another program, or one orch may not change (R8.4)
        return _fail(args, _file_trouble(e))
