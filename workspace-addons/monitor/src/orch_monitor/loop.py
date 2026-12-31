"""The check loop: a cheap program, never AI (R4.6). Every `every_s` seconds (default 10): one sample, the launch
records, every rule on every target, the actions inside the guard rails, the page's document. Folder sizes are
measured every 15 minutes with a time budget (never a walk of the whole disk). One loop per workspace (the
background process, service.py); `orch monitor tick` runs one look by hand (tests, a person checking).
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from . import act, api, catalogue, config, judge, lower, owned, remote, sample, spikes, store, targets, trycard

FOLDERS_EVERY_S = 900
HEARTBEAT_S = 30
EPISODES_MAX = 2000
STATE_LOCK_WAIT_S = 15.0  # a tick waits this long for a CLI press to save state.json
LOG_MAX = 1_000_000  # monitor.log is cut here (the older part kept once as monitor.log.1), ORCH-3808
SAME_ERROR_EVERY_S = 3600  # a look that fails the same way again is written once an hour, never every 10 s


class Memory:
    """What the loop keeps in memory between ticks (the rest is in state.json)."""

    def __init__(self):
        self.meter = sample.CpuMeter()
        self.last_rows: dict = {}
        self.folders: dict = {}
        self.folders_at = 0.0
        self.state_text = ""
        self.state_at = 0.0
        self.now_key = ""
        self.now_at = 0.0
        self.board = remote.Board()  # the other computers' looks (ORCH-3578)
        self.spike_at = 0.0  # the last spike record (spikes.py, ORCH-4025)


def _ended(root: Path, rule: dict, now: float) -> bool:
    ends = rule.get("ends", "never")
    if ends == "never" or rule.get("builtin"):
        return False
    if ends == "ticket_done":
        tid = rule.get("ticket")
        if not tid:
            return False
        try:
            from orch import tickets

            return tickets.load(root, tid).get("status") in ("done", "dropped")
        except Exception:  # noqa: BLE001 - a ticket that can not be read ends nothing
            return False
    # the day where this computer is: on the UTC calendar a rule lived into the next morning east of UTC and
    # was removed in the afternoon of its last day west of it
    return time.strftime("%Y-%m-%d", time.localtime(now)) > str(ends)[:10]


ADDON = "monitor"  # the name in orch-addon.toml: the core's start holds carry it (startask.hold)


def lift_waits(root: Path, st: dict) -> list[str]:
    """ORCH-4047: while a hold fires, helper starts wait and their tickets show Waiting (the core's start hold).
    Once no hold is left (it cleared, or its programs ended), those tickets go back to where they were, here,
    at once; the core asks again only holds older than 30 minutes. `lift_waits` in the state remembers that a
    hold was on, so a lift that failed is tried again on the next look. Returns the tickets lifted."""
    if st.get("holds"):
        st["lift_waits"] = True
        return []
    if not st.pop("lift_waits", None):
        return []
    done: list[str] = []
    try:
        from orch import startask

        for t, name, _since in startask.held(root, {ADDON}):
            if name == ADDON and startask.lift(root, t["id"], ADDON, "Monitor: the computer is fine again"):
                done.append(t.get("key") or t["id"])
    except Exception:  # noqa: BLE001 - tried again on the next look
        st["lift_waits"] = True
        return done
    if done:
        n = len(done)
        text = f"{n} ticket{'s' if n != 1 else ''} no longer wait{'s' if n == 1 else ''}: no hold is left"
        store.audit(root, {"do": "lifted", "tickets": done[:50], "text": text})
    return done


def measure_folders(root: Path, mem: Memory, now: float, force: bool = False) -> dict:
    if force or now - mem.folders_at >= FOLDERS_EVERY_S or not mem.folders:
        mem.folders = {e: {**catalogue.measure(e, root), "measured_at": now} for e in catalogue.ALL}
        mem.folders_at = now
    return mem.folders


def services_now(cfg: dict, smp: sample.Sample) -> dict:
    """{name: answers} of the services in the config; one that is unknown this look (None) is left out, not down."""
    ups = {s["name"]: targets.service_up(s, smp.procs if smp.procs_ok else None) for s in cfg["services"]}
    return {name: up for name, up in ups.items() if up is not None}


def recall_looks(root: Path, mem: Memory, now: float) -> None:
    """A loop that starts again goes on with the other computers' last looks: without them its first look took their
    alerts away as ended, and the same news came back minutes later as new."""
    mem.board.looks = remote.recent(root, now)


def tick(
    root: Path,
    mem: Memory | None = None,
    now: float | None = None,
    smp: sample.Sample | None = None,
    wait_remote: bool = False,
) -> dict:
    """One look. Returns the status document it saved. Other computers are looked at in the background (once a
    minute each); `wait_remote` waits for those looks (a look by hand: `orch monitor tick`)."""
    root = Path(root)
    # state.json is read at the start and saved at the end: a CLI press in between waits (ORCH-3825). A lock that
    # cannot be had in time never stalls the loop: the look goes on as before.
    with store.state_lock(root, wait=STATE_LOCK_WAIT_S):
        return _tick(root, mem, now, smp, wait_remote)


def _tick(root: Path, mem: Memory | None, now: float | None, smp: sample.Sample | None, wait_remote: bool) -> dict:
    mem = mem or Memory()
    smp = smp or sample.take(mem.meter)
    now = smp.t if now is None else now
    cfg, cfg_bad = config.read(root)
    st = store.state(root)

    runs_now = owned.live_runs(root)
    helper_pids = {p for r in runs_now for p in r["roots"]}
    helper_pids |= owned.ancestors(os.getpid(), smp.procs)  # never Monitor's own parents
    if smp.procs_ok:  # an unread program list keeps the launch records: the programs did not end
        st["owned"] = owned.update(st["owned"], runs_now, smp.procs, now)
    mem.spike_at = spikes.maybe_record(root, smp, st["owned"], now, mem.spike_at)

    folders = measure_folders(root, mem, now)
    services = services_now(cfg, smp)
    od = sample.orch_disk(root, smp.disks)
    computers, comp_bad = remote.load(root)
    if computers and not mem.board.looks:  # a loop that just started: what the last one saw
        mem.board.before = remote.saved(root)
        for look in mem.board.before.values():
            if now - (look.get("at") or 0) > remote.STALE_S:  # nobody looked for a while: "since" starts again
                look.pop("down_since", None)
    if mem.board.refresh(computers, now, wait=wait_remote):
        remote.save_looks(root, mem.board.looks)
    ctx = targets.Ctx(
        sample=smp,
        now=now,
        owned=st["owned"],
        helper_pids=helper_pids,
        helpers=len(runs_now),
        folders=folders,
        services=services,
        history=store.series(root, targets.TREND_WINDOW_S),
        orch_disk=od.id if od else None,
        computers=computers,
        looks=dict(mem.board.looks),
        copy_roots=owned.copy_roots(root),
    )

    all_rules, bad = store.all_rules(root)
    episodes = st.setdefault("episodes", {})
    seen_keys: set = set()
    for rule in all_rules:
        if _ended(root, rule, now):
            if store.remove_rule(root, rule["id"]):
                store.audit(
                    root, {"rule": rule["id"], "do": "ended", "why": rule.get("ends"), "title": rule.get("title")}
                )
                trycard.withdraw(root, st["rules"].get(rule["id"]))
            continue
        if rule["state"] == "off":
            continue
        if not smp.procs_ok and targets.needs_programs(rule):
            continue  # its programs are unknown this look: neither cleared nor fired (ORCH-3811)
        for tg in targets.build(rule, ctx):
            key = f"{rule['id']}|{tg['key']}"
            seen_keys.add(key)
            value, second = judge.readings(rule["when"], tg["values"])
            eased = tg.get("eases", {}).get(rule["when"]["metric"])
            event, ep = judge.step(rule, value, episodes.get(key), now, second, eased)
            act.handle(root, rule, tg, event, ep, st, ctx, now)
            episodes[key] = ep
    # targets that went away (a program group whose programs ended): their episode and alert end too. Not when
    # the program list could not be read: its targets are unknown this look, not gone
    states = {r["id"]: r["state"] for r in all_rules}
    for key in [k for k in episodes if k not in seen_keys and smp.procs_ok]:
        ep = episodes.pop(key)
        if ep.get("firing"):
            why = {None: "the rule was removed", "off": "the rule was turned off"}.get(
                states.get(key.split("|", 1)[0]), "its programs ended"
            )
            act.drop_proposal(st, st.get("alerts", {}).pop(key, None), root, why)
            st.get("holds", {}).pop(key, None)
    if len(episodes) > EPISODES_MAX:
        for k in sorted(episodes, key=lambda k: episodes[k].get("since") or 0)[:-EPISODES_MAX]:
            episodes.pop(k)
    lower.tend(root, st, store.all_rules(root)[0], smp)  # read again: a rule may have ended above
    trycard.tend(root, st, all_rules, now)  # a wider rule's try run asks the person once; their yes turns it on
    lift_waits(root, st)
    act.drop_proposals(root, st, now)  # a rule that stopped firing, or a suggestion older than 24 h
    for f in act.force_pending(st, now):
        store.audit(root, {"do": "force", "pid": f["pid"], "name": f["name"], "ok": f.get("forced")})

    st["checked_at"] = now
    if smp.errors:  # a system tool (df, ps ...) did not answer in time: the look goes on without its numbers
        st["last_error"] = {"at": now, "error": "; ".join(smp.errors)[:300]}
    st["problems"] = cfg_bad + comp_bad + [f"{b['file']}: {b['error']}" for b in bad]
    doc = api.status_doc(root, smp, ctx, st, live=True, folders=folders, services=services)
    # Few disk writes for an always-on loop: state.json when something changed (or a 30 s heartbeat for
    # before-start), now.json when what a person sees changed (or every 30 s for the numbers).
    calm = {k: v for k, v in st.items() if k not in ("checked_at", "episodes")}  # the live numbers alone do not count
    calm["episodes"] = {k: {x: y for x, y in e.items() if x != "value"} for k, e in st.get("episodes", {}).items()}
    calm["holds"] = {k: {x: y for x, y in h.items() if x != "seen"} for k, h in st.get("holds", {}).items()}
    text = json.dumps(calm, sort_keys=True, default=str)
    if text != mem.state_text or now - mem.state_at >= HEARTBEAT_S or now < mem.state_at:
        store.save_state(root, st)
        mem.state_text, mem.state_at = text, now
    key = json.dumps([doc["sentence"], doc["holding"], doc["alerts"]], sort_keys=True, default=str)
    if key != mem.now_key or now - mem.now_at >= HEARTBEAT_S or now < mem.now_at:
        store.save_now(root, doc)
        mem.now_key, mem.now_at = key, now
    store.add_sample(root, api.row(smp, ctx), mem.last_rows)
    return doc


TEST_LOOP_ENV = "ORCH_MONITOR_TEST_LOOP"  # "1": a test may run a real loop for a test folder (ORCH-4072)


def test_folder(root: Path) -> bool:
    """True for a workspace in a test's temp folder (pytest's pytest-of-<user>/pytest-<n>/...) or a loop started
    from inside a running test (pytest sets PYTEST_CURRENT_TEST and the start passes its environment on)."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    with contextlib.suppress(OSError, RuntimeError):
        root = Path(root).resolve()
    parts = Path(root).parts
    return any(a.startswith("pytest-of-") and re.fullmatch(r"pytest-\d+", b) for a, b in itertools.pairwise(parts))


def leash(root: Path) -> Callable[[], bool] | None:
    """A loop for a test folder ends when the test that started it is gone (ORCH-4072, 13 Dec: 53 loops of temp
    workspaces ran up to 12 h after their tests and drove the load to 500 on 12 cores). Its stop check: the
    parent changed (the test process ended, the loop was handed to launchd) or the folder was deleted.
    None for a real workspace: its loop runs until `orch monitor stop`."""
    if not test_folder(root):
        return None
    parent = os.getppid()
    folder = Path(root)
    return lambda: os.getppid() != parent or not folder.is_dir()


def code_stamp() -> str:
    """The installed code of this add-on (its files' times and sizes). A loop started before an update still runs
    the old code: on 13 Dec the loop of 10 Dec had no spike recorder (installed 12 Dec), and `orch monitor spikes`
    said "No load spike yet" at load 500. The loop starts itself again when the stamp changes."""
    here = Path(__file__).resolve().parent
    parts = []
    for f in sorted(here.glob("*.py")):
        with contextlib.suppress(OSError):
            st = f.stat()
            parts.append(f"{f.name}:{st.st_mtime_ns}:{st.st_size}")
    return "|".join(parts)


def code_imports() -> bool:
    """The add-on's code as it is on disk now imports in a fresh Python (a half-copied or broken update is never
    started: the old loop goes on)."""
    import subprocess
    import sys

    try:
        r = subprocess.run(
            [sys.executable, "-c", "import orch_monitor.cli, orch_monitor.loop"],
            capture_output=True,
            timeout=60,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


CODE_EVERY_S = 60  # how often the loop compares its code stamp


class Updated(Exception):
    """The add-on's code changed under the running loop: the process starts itself again (same pid, new code)."""


def run_forever(root: Path, stop=None) -> None:
    """The background loop. Each look is guarded: one that fails is logged and the next one runs (no restart loop
    of its own: the process is started only by `orch monitor start` / `orch start`, ORCH-2372). Raises Updated
    when the add-on's code changed under it (the caller starts the new code)."""
    mem = Memory()
    updated = False
    with contextlib.suppress(Exception):  # a damaged remote.json: the first looks come in a minute
        recall_looks(root, mem, time.time())
    try:
        _forever(root, mem, stop)
    except Updated:  # the same process goes on with the new code: what is low stays low
        updated = True
        raise
    finally:
        if not updated:
            with contextlib.suppress(Exception), store.state_lock(root):
                lower.lift_all(root, sample.take(), "Monitor stopped")
        store.drop_alive(root)
        mem.board.close()


def _cap_log(root: Path, out, limit: int = LOG_MAX) -> bool:
    """Keep monitor.log (the loop's stdout and stderr, opened for appending) under `limit`: past it, its text moves
    to monitor.log.1 (one older copy) and the log starts empty. Only when `out` is that very file. True when cut."""
    import shutil

    from . import service

    try:
        out.flush()
        st = os.fstat(out.fileno())
        if st.st_size <= limit:
            return False
        log = service._dir(root) / "monitor.log"
        if log.is_symlink() or not os.path.samestat(st, log.stat()):
            return False
        old = log.with_name("monitor.log.1")
        try:
            if old.is_symlink():
                old.unlink()
            shutil.copyfile(log, old)
        except OSError:  # a full disk: no older copy, but the log is still cut
            pass
        os.ftruncate(out.fileno(), 0)  # O_APPEND: the next line lands at the new end
        return True
    except (OSError, ValueError, AttributeError):
        return False


class ErrorLog:
    """Writes a failed look: the whole traceback when it is new, then for the same error one short line an hour."""

    def __init__(self, root: Path, out=None, limit: int = LOG_MAX):
        self.root, self.out, self.limit = root, out, limit
        self.last, self.repeats, self.said_at = "", 0, 0.0

    def cap(self) -> bool:
        import sys

        return _cap_log(self.root, self.out or sys.stderr, self.limit)

    def failed(self, now: float | None = None) -> None:
        import sys
        import traceback

        out = self.out or sys.stderr
        now = time.monotonic() if now is None else now
        text = traceback.format_exc()
        if self.cap():
            self.last = ""  # the log was cut: write the whole traceback again
        if text != self.last:
            self.last, self.repeats, self.said_at = text, 0, now
            out.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "a look failed:\n" + text)
        else:
            self.repeats += 1
            if now - self.said_at < SAME_ERROR_EVERY_S:
                return
            self.said_at = now
            out.write(time.strftime("%Y-%m-%d %H:%M:%S ") + f"the same error again ({self.repeats} looks)\n")
        out.flush()


def _forever(root: Path, mem: Memory, stop) -> None:
    errors = ErrorLog(root)
    leashed = leash(root)
    stamp, stamp_at = code_stamp(), time.monotonic()
    seen = stamp
    while not (stop and stop()):
        if leashed and leashed():
            print("the test that started this loop is gone: ending (ORCH-4072)", flush=True)
            return
        t0 = time.monotonic()
        # Windows has no exec in place: there the next start runs the new code
        if os.name != "nt" and t0 - stamp_at >= CODE_EVERY_S:
            stamp_at = t0
            now_stamp = code_stamp()
            if now_stamp != stamp:
                # the same new stamp twice in a row (an install is finished) and the new code imports
                if now_stamp == seen and code_imports():
                    raise Updated()
                seen = now_stamp
        try:
            tick(root, mem)
        except Exception as e:  # noqa: BLE001 - one bad look never ends the loop
            with contextlib.suppress(OSError):  # a full disk refuses the log line as well
                errors.failed()
            with contextlib.suppress(Exception):  # `orch monitor doctor` shows it
                st = store.state(root)
                st["last_error"] = {"at": time.time(), "error": f"{type(e).__name__}: {e}"[:300]}
                store.save_state(root, st)
        else:
            errors.cap()  # other output (a warning, a child's line) never grows the log without limit either
        cfg, _ = config.read(root)
        end = time.monotonic() + max(1.0, cfg["every_s"] - (time.monotonic() - t0))
        while leashed and time.monotonic() < end - 1:  # a test's loop ends within a second of its test
            if leashed():
                break
            time.sleep(1.0)
        else:
            time.sleep(max(0.0, end - time.monotonic()))
