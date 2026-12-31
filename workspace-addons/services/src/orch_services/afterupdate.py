"""Services after an orch update (ORCH-4727): what ran before runs again, and what runs orch's own code runs the new
code.

Run by the regular check, which every update starts again. In its first round it compares the installed orch code
with the code each service was last started or looked at with (`code` in the service's state file):
- a service that should run and does not (the update's reload or, on Windows, the replaced program folder ended it)
  is started; one that finished by itself without an error stays finished;
- a running one that is orch's own program (a shared folder, an `orch ...` command) is restarted: it still runs the
  old code. Any other program is not orch's and keeps running untouched.
A start or restart that did not work is tried again in the next rounds (`again` = tries left, `renew` = it still
runs the old code). A service the person stopped is
never started, nor one that was never set up on this computer (a copied, synced or cloned workspace), and an adopted
one ("Manage with orch") is the person's own entry and left alone.

The same after a restart of the computer (ORCH-6868, macOS and Linux): in the first round of a new start of the
computer (`boot` in the state file is another one) a service that ran before it is started once, also with "starts by
itself" off. One that was down before the restart stays down."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from . import store, watch
from .store import Refused

TRIES = 5  # rounds, one a minute
UP_WAIT = 5.0  # seconds a started service gets to show as running
WAS_UP = 600  # seconds before the last check: seen alive then, a service ran until the restart


def owe(root: Path, sid: str) -> None:
    """This service may have been left stopped by orch: the next rounds start it when it should run."""
    try:
        store.update_state(root, sid, again=TRIES)
    except (Refused, OSError):
        pass


def runs_orch(rec: dict) -> bool:
    """The service's program is orch's own: the `orch` command, or the Python orch is installed in."""
    prog = str(rec["command"][0])
    if Path(prog).name.lower() in ("orch", "orch.exe"):
        return True
    if not os.path.isabs(prog):
        return False
    here = os.path.normcase(os.path.abspath(sys.prefix)).rstrip("\\/") + os.sep
    return os.path.normcase(os.path.abspath(prog)).startswith(here)


def _up(drv, spec) -> bool:
    end = time.monotonic() + UP_WAIT
    while True:
        st = drv.status(spec)
        if st.running or st.starting:
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)


def _finished(drv, rec: dict, spec, st, w: dict) -> bool:
    return w.get("ended") is True or watch._ended_cleanly(
        drv, spec, st, watch._runs(drv, spec), w.get("runs")
    )


def _ran_until_restart(state: dict) -> bool:
    """The last checks before the restart saw it alive. A few minutes of slack: a check while the computer shuts
    down sees it stopped already. A service never checked, or checked by an older orch, ran unless it was down."""
    w = watch._watch(state)
    alive, checked = w.get("alive_at"), watch._stamp(w.get("checked_at"))
    if not isinstance(alive, (int, float)) or checked is None:
        return not w.get("down")
    return checked - alive <= WAS_UP


def _one(root: Path, drv, rec: dict, wid: str, code: str | None, boot: str | None) -> str | None:
    """`code`, `boot`: the installed code and this start of the computer in the first round of a check, None in
    the later ones."""
    from . import cli

    sid = rec["id"]
    state = store.read_state(root, sid)
    left = state.get("again")
    left = left if isinstance(left, int) and not isinstance(left, bool) and left > 0 else 0
    seen = state.get("code")
    updated = bool(code and seen and seen != code)
    renew = runs_orch(rec) and (updated or bool(left and state.get("renew") is True))
    was = state.get("boot")
    restarted = bool(boot and was and was != boot) and _ran_until_restart(state)
    known = {**({"code": code} if code else {}), **({"boot": boot} if boot else {})}
    if not updated and not left and not restarted:
        if any(state.get(k) != v for k, v in known.items()):
            store.update_state(root, sid, **known)  # from an orch that did not note it: known from now on
        return None
    restarted = restarted or (state.get("restarted") is True and not updated)
    what = "the computer restarted" if restarted else "the update"

    def settled() -> None:
        store.update_state(root, sid, again=None, renew=None, restarted=None, **known)

    if state.get("running") is not True:  # stopped by the person
        settled()
        return None
    cli._same_kind(drv, rec)
    spec = cli._spec(root, rec, wid, strict=False)
    if not drv.installed(spec):  # never set up on this computer: a copied workspace starts nothing by itself
        settled()
        return None
    st = drv.status(spec)
    up = st.running or st.starting
    if up and not renew:
        settled()
        return None
    if not up and (watch.missing_folder(root, rec) or _finished(drv, rec, spec, st, watch._watch(state))):
        settled()
        return None
    if not up and st.signed_out:  # ORCH-6669: nothing can start now; looked at again in a later round
        return None
    # noted before acting, so a check that ends half way goes on in the next round
    left = left or TRIES
    store.update_state(root, sid, again=left - 1, renew=up, restarted=restarted or None, **known)
    try:
        (drv.restart if up else drv.start)(spec)
        came = _up(drv, spec)
        why = "it did not stay up"
    except Refused as e:
        came, why = False, str(e)[:200]
    if not came:
        more = "orch tries again in a minute" if left > 1 else f"start it with: orch services start {sid}"
        return f"{rec['name']}: could not {'restart' if up else 'start'} it after {what} ({why}); {more}."
    store.mark(root, sid, True)
    watch.note_own_start(root, drv, spec)
    return f"{rec['name']}: {'restarted' if up else 'started again'} after {what}."


def run(root: Path, first: bool = False) -> list[str]:
    """One round. One line per service started, restarted or failing; never raises."""
    from . import cli

    try:
        recs, _bad = store.load_all(root)
        recs = [r for r in recs if r.get("adopted") is None]
        code = store.code_id() if first else None
        boot = store.boot_id() if first else None
        if not recs or not (code or boot or any(store.read_state(root, r["id"]).get("again") for r in recs)):
            return []
        drv, wid = cli._driver(), cli._workspace_id(root)
    except Exception:  # noqa: BLE001 - no service tool here right now: the check says so itself
        return []
    said = []
    for rec in recs:
        try:
            line = _one(root, drv, rec, wid, code, boot)
        except Exception as e:  # noqa: BLE001 - one service never stops the others
            line = f"{rec['name']}: could not look at it after an update or a restart ({str(e)[:200]})."
        if line:
            said.append(line)
    return said
