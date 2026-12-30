"""Update orch by itself (Settings > About & updates; off until a person turns it on).

The running dashboard calls tick() about once a minute (no daemon of its own). When the setting is on, it
asks the install source for a newer version (updateinfo: releases on main; a development build follows its
own branch) about once a day, and starts the same detached `orch update` the Update button runs, but
only at a quiet moment: no helper at work in any workspace of this machine, no update or service restart
under way and no click of a person still in progress. Not quiet: it looks again in a few minutes. Afterwards
(in the restarted dashboard) the outcome is kept as one note for Home: the new version and what changed, or
why it failed (orch then stays on the old version, and tries again some hours later).

A development build follows its branch closely (a demo kept on the newest develop): it looks every 15
minutes, and a commit whose update failed is not tried again; the next newer commit is, at the next look.
It waits for working helpers at most an hour (a demo's stand-in helpers never end); a person's click, a
running update and a service restart still hold it back.

A workspace whose helpers are always at work still gets its update (ORCH-2660), and no working helper is
ever stopped for it:
  - a helper session that sits idle at its prompt, or waits for a person, is not "at work": the pause
    between two pieces of work is the quiet moment (on Windows an open session still counts: its program
    holds orch's own files, and the reinstall would fail);
  - a release build that waited an hour for working helpers asks orch to start no new helper by itself
    for at most half an hour (runs_live.auto_hold reads start_hold): the ones at work finish, the update
    runs, the waiting starts go on. A person's own start is never held. Not quiet by then: the starts go
    on, and it tries the same again an hour later;
  - Home says so when orch is many changes behind or has waited long (note(): state "behind").

Another workspace may ask for an update over the relay (ORCH-3016, orch.updaterequest): a request the
person allowed (their Always for that workspace, or Update now on the card) is carried out here the same way,
also when the setting is off, and the sender gets the old and new version back. A helper never runs it.

Machine-wide, in the orch home: one install serves every workspace. Files: auto-update.json (the setting),
auto-update-state.json (next check, the update under way), auto-update-note.json (the note for Home)."""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

from orch.errors import Refused

CHECK_EVERY = 24 * 3600  # a release install looks at its source once a day (GitHub's limit, ORCH-3044)
BRANCH_CHECK_EVERY = 900  # a development build (a branch such as develop) looks every 15 minutes
BRANCH_MAX_WAIT = 3600  # a development build waits for working helpers at most an hour, then updates anyway
RETRY_BUSY = 300  # not a quiet moment: look again after five minutes
RETRY_NO_ANSWER = 3600  # a look that got no answer (offline, GitHub's limit): look again after an hour
RETRY_FAILED = 6 * 3600  # an update that failed: try again after six hours
QUIET_AFTER_CLICK = 120  # a person clicked in the dashboard less than two minutes ago: not quiet yet
NOTE_MAX_AGE = 14 * 86400  # an unread note is dropped after two weeks
HOLD_AFTER = 3600  # a release build waited this long for working helpers: no new helper starts by itself
HOLD_MAX = 1800  # ... for at most this long; then the starts go on and the wait begins again
HOLD_LOOK = 60  # while starts are held: look every minute, so they wait no longer than needed
HOLD_STALE = 300  # a hold nobody renewed (the dashboard went away) ends by itself after this
BEHIND_CHANGES = 20  # Home says so when this many changes wait to be installed
BEHIND_AFTER = 6 * 3600  # ... or when an update has waited this long


def _home() -> Path:
    from orch import addons

    return addons.home()


def _read(name: str, strict: bool = False) -> dict:
    """A missing or broken file is empty. strict (a read the tick writes back): a file that is there but
    cannot be read right now raises its OSError, so a live attempt or failed_sha is never forgotten
    (ORCH-3981)."""
    try:
        d = json.loads((_home() / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except OSError:
        if strict:
            raise
        return {}
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _write(name: str, data: dict | None) -> None:
    p = _home() / name
    if data is None:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps(data).encode("utf-8"))
        from orch import procs

        procs.replace(tmp, p)  # waits out a reader holding it on Windows
    finally:
        tmp.unlink(missing_ok=True)


# ------------------------------------------------------------------ the setting


def enabled() -> bool:
    return _read("auto-update.json").get("on") is True


def set_enabled(on: bool, by: str = "human:owner") -> bool:
    """Turn it on or off. Only a person turns it on (it installs code by itself); an agent may turn it off."""
    if on and by.startswith("agent:"):
        raise Refused("Only a person can turn on automatic updates (Settings > About & updates).")
    _write("auto-update.json", {"on": bool(on), "by": by[:80], "at": int(time.time())})
    if on:  # look soon after it was turned on, not in an hour (unreadable now: the next look as planned)
        try:
            st = _read("auto-update-state.json", strict=True)
            st["next"] = 0
            _write("auto-update-state.json", st)
        except OSError:
            pass
    return bool(on)


def _every() -> float:
    """Seconds between two looks: a development build follows its branch every 15 minutes."""
    return BRANCH_CHECK_EVERY if _ref() != "main" else CHECK_EVERY


# ------------------------------------------------------------------ a quiet moment


def _at_work(rec: dict) -> bool:
    """This claim is a helper working right now. A live session stays open between two pieces of work: idle
    at its prompt or waiting for a person it does nothing an update could disturb, and it uses the new
    version from its next start. Windows: its program holds orch's own files, so there it still counts."""
    from orch import runs

    if not rec.get("run") or not runs.snapshot(None, rec=rec).alive:
        return False
    if os.name == "nt" or rec.get("mode") != "live":
        return True
    live = rec.get("live")
    return not (isinstance(live, dict) and live.get("state") in ("idle", "attention"))


def _helpers_at_work(roots) -> int:
    """Helpers working right now in these workspaces (see _at_work)."""
    from orch import runs

    n = 0
    for root in roots:
        folder = runs.run_dir(Path(root)) / "tickets"
        try:
            files = sorted(folder.glob("t_*.json"))
        except OSError:
            continue
        for f in files:
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(rec, dict) and _at_work(rec):
                n += 1
    return n


def _update_under_way() -> bool:
    """An `orch update` (or its Windows finisher) is running: its snapshot is fresh, or the finisher works."""
    from orch import addons, winfinish

    home = _home()
    try:
        snap = json.loads((home / "update-before.json").read_text(encoding="utf-8"))
        if time.time() - float(snap.get("time")) < addons.SNAPSHOT_MAX_AGE:
            return True
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    try:
        return bool(winfinish.pending(home) or winfinish.updating(home))
    except Exception:  # noqa: BLE001 - unknown is not quiet
        return True


def _addon_job_live() -> bool:
    """`orch addon add --job` (the dashboard's Add) is at work: it reinstalls and restarts orch itself."""
    from orch import addonjob

    try:
        return addonjob.live()
    except Exception:  # noqa: BLE001 - unknown is not quiet
        return True


def _services_busy() -> bool:
    """Another orch process is starting, stopping or restarting services right now (it holds the lock)."""
    from orch import services

    try:
        with services.locked(timeout=0.5):
            return False
    except Exception:  # noqa: BLE001 - timed out: someone holds it
        return True


def busy_reason(
    root: Path, last_click: float | None = None, clicking: bool = False, helpers: bool = True
) -> str | None:
    """Why now is not a quiet moment (plain words for the log), or None. `last_click` (time.time()) and
    `clicking` come from the dashboard: a person's click still under way, or one a moment ago."""
    from orch import addons

    if clicking or (last_click and time.time() - last_click < QUIET_AFTER_CLICK):
        return "a person is using the dashboard"
    try:
        roots = addons._registered_workspaces(root)
    except Exception:  # noqa: BLE001
        roots = {Path(root).resolve()}
    n = _helpers_at_work(roots) if helpers else 0
    if n:
        return f"{n} helper{'s are' if n > 1 else ' is'} working"
    if _update_under_way():
        return "an update is already running"
    if _addon_job_live():
        return "add-ons are being added"
    if _services_busy():
        return "orch is restarting its services"
    return None


# ------------------------------------------------------------------ the note for Home


def note(now: float | None = None) -> dict | None:
    """The note Home shows after an automatic update (or while one waits and orch is far behind), or None."""
    now = time.time() if now is None else now
    d = _read("auto-update-note.json")
    if d.get("state") not in ("updated", "failed") or not isinstance(d.get("at"), (int, float)):
        return _behind_note(now)
    if now - d["at"] > NOTE_MAX_AGE or not _note_still_true(d):
        _write("auto-update-note.json", None)
        return _behind_note(now)
    from orch.services import _printable

    out = {
        "state": d["state"],
        "at": int(d["at"]),
        "from": _printable(str(d.get("from") or ""))[:60],
        "to": _printable(str(d.get("to") or ""))[:60],
        "changes": [_printable(str(c), 400) for c in (d.get("changes") or [])[:6] if isinstance(c, str)],
    }
    if d["state"] == "failed":
        out["reason"] = _printable(str(d.get("reason") or ""))[:160]
    return out


def _behind_note(now: float | None = None) -> dict | None:
    """Home's line while an update waits: orch is many changes behind, or has waited long (ORCH-2660). Kept
    by tick() in the state file; gone once the update runs, orch is current, the setting is off or a person
    updated by hand (the installed commit is then another one)."""
    b = _read("auto-update-state.json").get("behind")
    if not isinstance(b, dict) or not isinstance(b.get("since"), (int, float)) or not enabled():
        return None
    now = time.time() if now is None else now
    n = (
        b.get("changes")
        if isinstance(b.get("changes"), int) and not isinstance(b.get("changes"), bool)
        else 0
    )
    if n < BEHIND_CHANGES and now - b["since"] < BEHIND_AFTER:
        return None
    from orch import updateinfo
    from orch.services import _printable

    try:
        have = updateinfo.installed()["sha"]
    except Exception:  # noqa: BLE001 - unknown: keep the line
        have = None
    if have and b.get("from_sha") and have != b["from_sha"]:
        return None
    return {
        "state": "behind",
        "at": int(b["since"]),
        "to": _printable(str(b.get("to") or ""))[:60],
        "behind": max(0, min(n, 9999)),
        "why": _printable(str(b.get("why") or ""))[:120],
    }


def _keep_behind(st: dict, info: dict, now: float, why: str | None) -> None:
    """Remember what waits (for _behind_note): since when, how many changes, and why it has not run."""
    have, newest = info.get("installed") or {}, info.get("newest") or {}
    old = st.get("behind") if isinstance(st.get("behind"), dict) else {}
    same = old.get("from_sha") == have.get("sha") and isinstance(old.get("since"), (int, float))
    n = info.get("behind")
    st["behind"] = {
        "since": old["since"] if same else now,
        "from_sha": have.get("sha"),
        "to": newest.get("label"),
        "changes": n if isinstance(n, int) else len(info.get("changes") or []),
        "why": why,
    }


def start_hold(now: float | None = None) -> str | None:
    """Why orch starts no new helper by itself right now, or None: an update has waited an hour for the
    helpers at work, so they finish first and the update runs (tick renews this while it lasts, at most
    HOLD_MAX; a hold nobody renewed ends by itself). For runs_live.auto_hold; a person's start never waits."""
    until = _read("auto-update-state.json").get("hold_until")
    now = time.time() if now is None else now
    if not isinstance(until, (int, float)) or not now < until <= now + HOLD_STALE:
        return None
    if not enabled() and not _asked():
        return None
    return "orch updates itself as soon as the helpers at work have finished"


SHA_IN_LABEL = re.compile(r"\b([0-9a-f]{7,40})$")
RELEASE_LABEL = re.compile(r"^orch (\d+)$")


def _version_of(sha, label) -> tuple[str | None, int | None]:
    """(sha, release) a note names: its own fields, else read from its label
    ("orch develop 5d59166f", "orch 34")."""
    label = str(label or "")
    if not isinstance(sha, str) or not sha:
        hit = SHA_IN_LABEL.search(label)
        sha = hit[1] if hit else None
    hit = RELEASE_LABEL.match(label)
    return sha, int(hit[1]) if hit else None


def _note_still_true(d: dict) -> bool:
    """A note speaks about the version installed now: an update by hand since then (orch update, a reinstall)
    makes "updated to X" or "still on Y" stale (report r-1118-0907: Home said 5d59166f while 2e0491eb ran)."""
    from orch import updateinfo

    try:
        have = updateinfo.installed()
    except Exception:  # noqa: BLE001 - unknown: keep the note
        return True
    if d.get("state") == "updated":
        sha, rel = _version_of(d.get("to_sha"), d.get("to"))
    else:
        sha, rel = _version_of(d.get("from_sha"), d.get("from"))
    if sha and have["sha"]:
        return have["sha"].startswith(sha) or sha.startswith(have["sha"])
    if rel and have["release"]:
        return rel == have["release"]
    return True


def dismiss_note() -> None:
    _write("auto-update-note.json", None)


def _fail_reason(root: Path) -> str:
    try:
        from orch import pagelaunch, pagesession

        log = pagelaunch.key_dir(root, create=False) / "update.log"
        return pagesession._short_reason(log.read_text(encoding="utf-8", errors="replace")[-4000:])
    except Exception:  # noqa: BLE001
        return "it did not finish"


def _settle(root: Path, st: dict, now: float) -> str:
    """The update this tick started earlier has ended (or still runs): keep its outcome as the note."""
    from orch import addons, pagelaunch, services, updateinfo, winfinish

    a = st.get("attempt") or {}
    pid, at = a.get("pid"), a.get("at")
    at = at if isinstance(at, (int, float)) else 0
    if isinstance(pid, int) and services.pid_alive(pid) and now - at < pagelaunch.UPDATE_TIMEOUT + 120:
        return "updating"
    if _update_under_way() and now - at < pagelaunch.UPDATE_TIMEOUT + 120:
        return "updating"  # Windows: the finisher renames the tool environment after the runner exited
    have = updateinfo.installed()
    # another commit than before, or the one it went for when it ran to finish an update; and it recorded it
    ok = bool(have["sha"]) and (have["sha"] != a.get("from_sha") or have["sha"] == a.get("to_sha"))
    ok = ok and not updateinfo.unfinished()
    # GitHub did not tell the new commit: the install still ran after this attempt began (ORCH-3308)
    ok = ok or (not have["sha"] and bool(at) and updateinfo.installed_since(at))
    to = updateinfo.label(have["release"], have["sha"], a.get("ref") or "main") if ok else None
    to_sha = have["sha"]
    if ok and not have["sha"]:  # the commit is looked up later: name the one this update went for
        to, to_sha = a.get("to"), addons._sha_or_none(a.get("to_sha"))
    if ok:
        _write(
            "auto-update-note.json",
            {
                "state": "updated",
                "at": int(now),
                "from": a.get("from"),
                "to": to,
                "to_sha": to_sha,
                "changes": a.get("changes"),
            },
        )
        st.update(next=now + _every())
        st.pop("failed_sha", None)
    else:
        _write(
            "auto-update-note.json",
            {
                "state": "failed",
                "at": int(now),
                "from": a.get("from"),
                "from_sha": a.get("from_sha"),
                "to": a.get("to"),
                "reason": _fail_reason(Path(a.get("root") or root)),
            },
        )
        if (a.get("ref") or "main") != "main":  # a branch: skip this commit, take the next newer one
            st.update(next=now + BRANCH_CHECK_EVERY, failed_sha=a.get("to_sha"))
        elif winfinish.NO_START in _read("auto-update-note.json").get("reason", ""):
            st.update(next=now + _every(), failed_sha=a.get("to_sha"))  # it will not start next time either
        else:
            st.update(next=now + RETRY_FAILED)
    if a.get("requests"):  # asked by another workspace (ORCH-3016): it gets the outcome
        from orch import updaterequest

        reason = None if ok else _read("auto-update-note.json").get("reason")
        text = updaterequest.result_text(ok, a.get("from"), to, reason, since=at)
        updaterequest.finish(a["requests"], text, "updated" if ok else "failed")
    st.pop("attempt", None)
    st.pop("behind", None)  # the next look says again what waits
    updateinfo.forget()
    return "updated" if ok else "failed"


# ------------------------------------------------------------------ the tick


def tick(
    root: Path, start, last_click: float | None = None, clicking: bool = False, now: float | None = None
) -> str:
    """One look (the dashboard calls it about once a minute). `start()` runs the detached `orch update` and
    returns its pid. Returns what happened: off | updating | updated | failed | later | current | unknown |
    waiting: <why> | started | error."""
    try:
        return _tick(root, start, last_click, clicking, now)
    except OSError:  # ORCH-3981: its state can't be read or written right now (a Windows lock): next look
        return "waiting: orch could not use its update state just now"


def _tick(root: Path, start, last_click: float | None, clicking: bool, now: float | None) -> str:
    from orch import services, updateinfo

    now = time.time() if now is None else now
    st = _read("auto-update-state.json", strict=True)
    if st.get(
        "attempt"
    ):  # an update this tick started: its outcome, even if the setting was turned off since
        out = _settle(root, st, now)
        if out != "updating":
            _write("auto-update-state.json", st)
        return out
    reqs = [r["id"] for r in _requests(now)]  # allowed update requests of other workspaces (ORCH-3016)
    if not enabled() and not reqs:
        return "off"
    nxt = st.get("req_next") if reqs else st.get("next")
    if isinstance(nxt, (int, float)) and now < nxt:
        return "later"
    info = updateinfo.info(use_cache=False)  # only what this look read: a failed look has no newest
    newest, available = info.get("newest"), info.get("update_available")
    # None = nothing is recorded about the installed commit, so nobody knows whether it is the newest. A
    # request the person allowed is carried out then (the update records the commit); the automatic update
    # alone waits, as before (ORCH-5608).
    if not newest or not (available is True or (available is None and reqs)):
        current = bool(newest) and available is False
        if reqs and current:  # nothing to install: the senders hear so
            from orch import updaterequest

            label = (info.get("installed") or {}).get("label") or newest.get("label")
            updaterequest.finish(reqs, f"Already up to date: {label}. Nothing to update.", "current")
        st["req_next"] = now + RETRY_BUSY  # no answer: the request stays open and is tried again
        st["next"] = now + (_every() if newest else min(_every(), RETRY_NO_ANSWER))
        st.pop("hold_until", None)
        if newest:  # an answer. A look that got no answer (offline) keeps the wait it counted
            st.pop("busy_since", None)
            st.pop("behind", None)
        _write("auto-update-state.json", st)
        return "current" if current else "unknown"
    if not reqs and st.get("failed_sha") and info["newest"].get("sha") == st["failed_sha"]:
        st["next"] = now + _every()  # this commit failed before: wait for a newer one
        st.pop("hold_until", None)
        _write("auto-update-state.json", st)
        return "later"
    why = busy_reason(root, last_click, clicking)
    held = False
    if why and why.endswith(" working"):
        since = st.get("busy_since")
        since = since if isinstance(since, (int, float)) else now
        st["busy_since"] = since
        if _ref() != "main":
            if now - since >= BRANCH_MAX_WAIT:  # a development build: helpers held it back long enough
                why = busy_reason(root, last_click, clicking, helpers=False)
        elif now - since >= HOLD_AFTER + HOLD_MAX:  # they did not finish in time: starts go on, wait again
            st["busy_since"] = now
        elif now - since >= HOLD_AFTER:  # a release build: the helpers at work finish, no new one starts
            held = True
    if held:
        st["hold_until"] = now + HOLD_LOOK + 120
    else:
        st.pop("hold_until", None)
    if why:
        st["next"] = st["req_next"] = now + (HOLD_LOOK if held else RETRY_BUSY)
        _keep_behind(st, info, now, why)
        _write("auto-update-state.json", st)
        return f"waiting: {why}"
    st.pop("busy_since", None)
    try:
        with services.locked(timeout=1):  # one dashboard of this machine starts it, never two
            st = _read("auto-update-state.json", strict=True)
            if st.get("attempt"):
                return "updating"
            for k in ("busy_since", "hold_until", "behind", "req_next"):
                st.pop(k, None)
            have, newest = info["installed"], info["newest"]
            st["attempt"] = {
                "at": int(now),
                "root": str(Path(root).resolve()),
                "from": have.get("label"),
                "from_sha": have.get("sha"),
                "to": newest.get("label"),
                "to_sha": newest.get("sha"),
                "ref": _ref(),
                "changes": list(info.get("changes") or [])[:6],
            }
            if reqs:
                st["attempt"]["requests"] = reqs
            _write("auto-update-state.json", st)
            try:
                st["attempt"]["pid"] = int(start())
            except Exception:  # noqa: BLE001 - not started: a plain note, try again later
                st.pop("attempt", None)
                st["next"] = now + RETRY_FAILED
                _write("auto-update-state.json", st)
                _write(
                    "auto-update-note.json",
                    {
                        "state": "failed",
                        "at": int(now),
                        "from": have.get("label"),
                        "from_sha": have.get("sha"),
                        "to": newest.get("label"),
                        "reason": "the update could not be started",
                    },
                )
                if reqs:
                    from orch import updaterequest

                    text = updaterequest.result_text(
                        False, have.get("label"), None, "the update could not be started"
                    )
                    updaterequest.finish(reqs, text, "failed")
                return "failed"
            _write("auto-update-state.json", st)
    except Exception:  # noqa: BLE001 - the lock timed out: not quiet
        st = _read("auto-update-state.json", strict=True)  # unreadable: never saved over
        st["next"] = now + RETRY_BUSY
        _write("auto-update-state.json", st)
        return "waiting: orch is restarting its services"
    return "started"


def _asked() -> bool:
    try:
        from orch import updaterequest

        return updaterequest.waiting()
    except Exception:  # noqa: BLE001
        return False


def _requests(now: float) -> list[dict]:
    """Update requests of other workspaces that may run now (orch.updaterequest); never breaks the look."""
    try:
        from orch import updaterequest

        return updaterequest.wanted(now)
    except Exception:  # noqa: BLE001
        return []


def _ref() -> str:
    try:
        from orch import addons

        return addons.ref()
    except Exception:  # noqa: BLE001
        return "main"


def status() -> dict:
    """For Settings and `orch config get update.auto`: on/off, the source it follows, the next look."""
    st = _read("auto-update-state.json")
    ref = _ref()
    return {
        "on": enabled(),
        "ref": ref[:100],
        "branch": ref != "main",  # a development build follows its own branch
        "updating": bool(st.get("attempt")),
    }
