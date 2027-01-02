"""Health check, failing and the one question (`orch services check`).

One pass, no loop and no sleep: the add-on's regular check (service.py, started by `orch start`) runs it every minute.
Per service the pass
- checks its health: the process is alive (driver state) and, with a `port`, the port answers on 127.0.0.1 and the
  program listening there is the service's own process or one it started (another program on the port is no answer);
- counts failures in the last 10 minutes: a failed check, or a start the computer's service tool did by itself
  (launchd `runs`, systemd `NRestarts`); 3 of them = failing;
- raises ONE question (`orch ask`) on the ticket that made the service (or a ticket the add-on keeps for it), never a
  second one while it is open, and takes it back after 10 healthy minutes;
- counts nothing and asks nothing in the first 10 minutes after the computer started (ORCH-6868): programs come up
  one after another then, and one that needs another one fails a few times first;
- acts once on the answer: Restart or Stop; Look into it changes nothing and only notes it on the ticket.

The numbers live in `.orch/addons/services/state/<id>.json` under `watch` (atomic write). Questions and state files
carry the service's name, counts and the record's own `depends` lines only, never log text.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from . import drivers, store
from .store import Refused


def _orch_cmd() -> list[str]:
    """How orch is started: this Python's own orch where the launcher must not be (orch.exe on Windows, or no orch
    on the PATH; orch.procs.orch_cmd, ORCH-2138), else `$ORCH_BIN` / `orch` as before."""
    try:
        from orch import procs
    except ImportError:  # no orch in this Python (the add-on's own test env)
        return [os.environ.get("ORCH_BIN") or "orch"]
    return procs.orch_cmd()


WINDOW = 600  # seconds: failures counted in the last 10 minutes; healthy this long takes the question back
LIMIT = 3  # failures in the window that make a service failing
MANY = 5  # this many failures in the window: restarting again is not the answer, a person should look into it
PORT_TIMEOUT = 0.5
OWNER_TIMEOUT = 3  # seconds lsof / ps get to say who listens on the port
START_GRACE = (
    90  # seconds after a start or restart through orch in which a silent port is "Starting", not a failure
)
OPTIONS = ("Restart", "Stop", "Look into it")
BY = "agent:services"
QUESTION_KIND = "services:health"
MAX_EVENTS = 20
WAS_UP = 600  # seconds before the last check: seen alive then, a service ran until the computer restarted
STALE = 300  # seconds: the regular check runs every minute; a last check older than this is out of date
RECOVERED_SHOWN = 3600  # seconds the page says a failing service runs fine again
AFFECTED_CHARS = 100  # the affected work in one alert sentence, so the count and the suggestion still fit
ASK_PAUSE = (
    3600  # seconds: after orch refused a question (a closed ticket, ...) it is not asked again before this
)
CLOSED = ("done", "dropped")  # ticket states the core refuses a question on (closed_ticket)


def clock() -> float:
    """Seconds since the epoch (tests replace it; no sleeping)."""
    return time.time()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- health


def port_answers(port: int) -> bool:
    """A TCP connect to 127.0.0.1:<port> within half a second."""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=PORT_TIMEOUT):
            return True
    except (OSError, ValueError):
        return False


# addresses lsof prints for a listener that takes a connect to 127.0.0.1 (the health probe's address)
LOOPBACK_V4 = ("127.0.0.1", "*", "0.0.0.0", "[::]", "[::ffff:127.0.0.1]")
IPV6_FORMS = ("[::]", "[::ffff:127.0.0.1]")


def _lsof() -> str:
    """lsof by full path: macOS keeps it in /usr/sbin, which a job's or helper's PATH often leaves out."""
    for p in ("/usr/sbin/lsof", "/usr/bin/lsof", "/sbin/lsof", "/bin/lsof"):
        if os.access(p, os.X_OK):
            return p
    return shutil.which("lsof") or "lsof"


def listeners(port: int) -> set[int] | None:
    """The process ids listening on TCP 127.0.0.1:<port> or on every address (lsof), or None when this computer
    cannot say (Windows, no lsof). A listener on ::1 or another address only does not take the probe's connect."""
    if sys.platform == "win32":
        return None
    try:
        cp = subprocess.run(
            [_lsof(), "-nP", "-Fpnt", f"-iTCP:{int(port)}", "-sTCP:LISTEN"],
            capture_output=True,
            text=True,
            timeout=OWNER_TIMEOUT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if cp.returncode not in (0, 1):
        return None
    return parse_lsof(cp.stdout, int(port))


def _tier(host: str, family: str | None) -> int | None:
    """Which listener the computer gives a connect to 127.0.0.1: 0 an exact 127.0.0.1 one, else 1 an IPv4 one on
    every address, else 2 an IPv6 one on every address (it takes IPv4 too unless it is IPv6-only). lsof shows
    both wildcards as `*`; its type line (IPv4 / IPv6) tells them apart. None: it does not take the connect."""
    if host not in LOOPBACK_V4:
        return None
    if host == "127.0.0.1":
        return 0
    if host in IPV6_FORMS or family == "IPv6":
        return 2
    return 1


def parse_lsof(text: str, port: int) -> set[int]:
    """`lsof -Fpnt` lines (p<pid>, then t<type> and n<address>:<port> per socket) -> the pids that take a connect
    to 127.0.0.1:<port>: only those of the most exact kind of listener, so a service listening on IPv6 only does
    not count as answering while another program holds 127.0.0.1 (ORCH-1189 review)."""
    best: dict[int, set[int]] = {}
    pid, family = None, None
    for line in text.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid, family = int(line[1:]), None
        elif line.startswith("f"):
            family = None
        elif line.startswith("t"):
            family = line[1:]
        elif line.startswith("n") and pid is not None:
            host, _, num = line[1:].rpartition(":")
            tier = _tier(host, family) if num == str(port) else None
            if tier is not None:
                best.setdefault(tier, set()).add(pid)
    return best[min(best)] if best else set()


def parents() -> dict[int, int] | None:
    """Every process's parent id (ps), or None when it cannot be read."""
    try:
        cp = subprocess.run(
            ["ps", "-axo", "pid=,ppid="],
            capture_output=True,
            text=True,
            timeout=OWNER_TIMEOUT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if cp.returncode != 0:
        return None
    out: dict[int, int] = {}
    for line in cp.stdout.splitlines():
        bits = line.split()
        if len(bits) == 2 and bits[0].isdigit() and bits[1].isdigit():
            out[int(bits[0])] = int(bits[1])
    return out


def owns_port(pid: int | None, port: int) -> bool | None:
    """True when the service's process (or one it started, e.g. uv run -> python) listens on the port, False when
    only other programs do, None when this computer cannot tell (then the port answering is taken as before)."""
    if not pid:
        return None
    found = listeners(port)
    if found is None:
        return None
    if pid in found:
        return True
    if not found:  # it answers, but no process of this account listens: someone else's program
        return False
    tree = parents()
    if tree is None:
        return None
    for p in found:
        for _ in range(64):  # walk up to the root; a loop in the table cannot hang
            p = tree.get(p, 0)
            if p == pid:
                return True
            if p <= 1:
                break
    return False


def program_name(pid: int) -> str | None:
    """The program of a process as ps names it (its file name only), or None when it cannot be read."""
    try:
        cp = subprocess.run(
            ["ps", "-o", "comm=", "-p", str(int(pid))],
            capture_output=True,
            text=True,
            timeout=OWNER_TIMEOUT,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    line = cp.stdout.strip().splitlines()[0].strip() if cp.returncode == 0 and cp.stdout.strip() else ""
    name = " ".join(line.replace("\\", "/").rsplit("/", 1)[-1].replace("<", "‹").replace(">", "›").split())
    return name[:60] or None


def port_holder(port: int) -> dict | None:
    """The program that listens on the port now: {"pid", "name"} (both None when it belongs to another account
    and cannot be read), or None when nothing answers there or this computer cannot say (Windows, no lsof).
    Asked only for a service that does not hold its own port (ORCH-5305)."""
    if not port_answers(port):
        return None
    found = listeners(port)
    if found is None:
        return None
    if not found:
        return {"pid": None, "name": None}
    pid = min(found)
    return {"pid": pid, "name": program_name(pid)}


def _ancestors(pid: int, tree: dict[int, int]) -> set[int]:
    out = {pid}
    for _ in range(64):  # walk up to the root; a loop in the table cannot hang
        pid = tree.get(pid, 0)
        if pid <= 1:
            break
        out.add(pid)
    return out


def holder_service(root: Path, drv, rec: dict, pid: int | None) -> str | None:
    """The other service of this workspace whose process (or one it started) is `pid`, as "<name> (<id>)"."""
    if not pid:
        return None
    from . import cli  # the shared helpers of the service commands (cli imports this module)

    tree = parents() or {}
    chain = _ancestors(pid, tree)
    try:
        wid = cli._workspace_id(root)
    except Refused:
        return None
    recs, _ = store.load_all(root)
    for r in recs:
        if r.get("id") == rec["id"]:
            continue
        try:
            st = drv.status(cli._spec(root, r, wid, strict=False))
        except Refused:
            continue
        if st and st.running and st.pid in chain:
            return f"{r['name']} ({r['id']})"
    return None


def taken_text(holder: dict, what: str = "its port") -> str:
    """One sentence part: who holds the service's port."""
    port = f"{what} {holder.get('port')}"
    if holder.get("service"):
        return f"The service {holder['service']} holds {port}"
    who = (
        f"{holder['name']}, process {holder['pid']}" if holder.get("name") else f"process {holder.get('pid')}"
    )
    return f"Another program holds {port}" + (f" ({who})" if holder.get("pid") else "")


def _held(rec: dict, w: dict) -> dict | None:
    """The holder the last check found, while the service still has that port."""
    t = w.get("holder")
    return t if isinstance(t, dict) and t.get("port") == rec.get("port") and rec.get("port") else None


def _taken_health(h: dict, holder: dict) -> dict:
    return {"ok": False, "how": h["how"], "taken": holder, "text": taken_text(holder)}


def just_started(root: Path, sid: str) -> bool:
    """True within START_GRACE seconds of the last start or restart through orch."""
    since = store.last_change(root, sid)
    try:
        t = datetime.strptime(since, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp() if since else None
    except ValueError:
        t = None
    return t is not None and 0 <= clock() - t < START_GRACE


ENDED_TEXT = "Ended by itself without an error"
NOT_LOADED_TEXT = "Not loaded on this computer, so nothing starts it again"
SIGN_IN_WHY = "Windows runs a service only while you are signed in at this computer"
SIGN_IN_TEXT = f"Waiting for sign-in: {SIGN_IN_WHY}"
MISSED_TEXT = "Not started: nobody was signed in then, and it does not start by itself"


def _stat(path: Path) -> os.stat_result:
    """os.stat, on its own so a test can deny it for this check only (not for pytest itself)."""
    return os.stat(path)


def missing_folder(root: Path, rec: dict) -> str | None:
    """The service's own folder or the folder it shares, when it is gone (a removed working copy): such a job can
    never run, and launchd starts it again and again. Only a folder that is really not there counts; one the
    computer does not let orch look at (macOS privacy) is not called missing. Adopted jobs are the person's own."""
    if rec.get("adopted") is not None:
        return None
    dirs = [root / str(rec.get("cwd") or ".")]
    share = rec.get("share")
    if isinstance(share, dict) and isinstance(share.get("dir"), str) and share["dir"]:
        dirs.append(Path(share["dir"]))
    for d in dirs:
        try:
            _stat(d)
        except (FileNotFoundError, NotADirectoryError):
            return str(d)
        except (OSError, ValueError):  # PermissionError and the like: cannot tell, so not missing
            continue
    return None


def down_reason(root: Path, rec: dict, st: drivers.Status | None, held: object = None) -> dict | None:
    """Why a service that should run is down for good and will not come back by itself: {"why", "text"}, else
    None. A job that is not loaded, or whose folder is gone, is shown once as stopped with the reason, never
    counted as failing once per pass (ORCH-3659). `held`: orch stopped it because its folder was gone and nothing
    started it since; "sign_in": it could not start because nobody was signed in. systemd and Windows never say `loaded`, so without this the job counted as failing once its
    folder was back."""
    if st is None or st.running or st.unknown:
        return None
    gone = missing_folder(root, rec)
    if gone:
        return {"why": "folder", "text": f"Its folder {gone} is missing"}
    if st.signed_out:  # ORCH-6669: it waits for the person, so it is not failing and nothing is asked
        return {"why": "sign_in", "text": SIGN_IN_TEXT}
    if (st.loaded is False or held) and not st.starting:
        return {"why": "not_loaded", "text": MISSED_TEXT if held == "sign_in" else NOT_LOADED_TEXT}
    return None


UNKNOWN_TEXT = "Not checked: this computer's service manager did not answer"

ASK = object()  # health(owner=ASK): look up who listens on the port now (lsof, ps)


def _owner_seen(rec: dict, st: drivers.Status | None, w: dict, stale: bool) -> object:
    """The last check's answer to "does the service own its port" while it still fits (same process, same port,
    checked recently), so a page poll does not run lsof and ps for every service again (ORCH-3853); else ASK."""
    o = w.get("owner")
    if stale or not isinstance(o, dict) or not (st and st.running and st.pid):
        return ASK
    if o.get("pid") != st.pid or o.get("port") != rec.get("port") or o.get("own") not in (True, False, None):
        return ASK
    return o["own"]


def health(
    rec: dict,
    st: drivers.Status | None,
    wanted: bool = True,
    starting: bool = False,
    ended: bool = False,
    down: dict | None = None,
    owner: object = ASK,
    seen: dict | None = None,
) -> dict:
    """{"ok", "how", "text"} in plain words (the mockup's health line). `starting`: just started through orch.
    `ended`: it ran once and ended cleanly (exit 0) and the computer did not start it again: not a failure.
    `owner`: who listens on the port as the last check found it (owns_port's answer); ASK = look now. `seen` gets
    the answer under "own" when it was looked up now."""
    port = rec.get("port")
    how = "answers on its address" if port else "process alive"
    alive = bool(st and st.running)
    if st and st.unknown:
        return {"ok": False, "unknown": True, "how": how, "text": UNKNOWN_TEXT}
    if not wanted and not alive:
        return {"ok": False, "how": how, "text": "Stopped, so not checked"}
    if down and not alive:
        return {"ok": False, "down": down["why"], "how": how, "text": down["text"]}
    if not alive and ended:
        return {"ok": False, "ended": True, "how": how, "text": ENDED_TEXT}
    if not alive:
        return {"ok": False, "how": how, "text": "Not alive"}
    if port and not port_answers(port):
        if starting:
            return {"ok": False, "starting": True, "how": how, "text": "Starting…"}
        return {"ok": False, "how": how, "text": "Alive, but does not answer on its address"}
    if owner is ASK and port:
        owner = owns_port(st.pid, port)
        if seen is not None:
            seen["own"] = owner
    if port and owner is False:
        return {"ok": False, "how": how, "text": "Alive, but another program answers on its address"}
    return {"ok": True, "how": how, "text": "Answers on its address" if port else "Process alive"}


# ---------------------------------------------------------------- state


def read_state(root: Path, sid: str) -> dict:
    return store.read_state(root, sid)


def wanted_running(root: Path, sid: str, st: drivers.Status | None) -> bool:
    """What the person last asked for through orch; without a record, what the computer says now."""
    v = read_state(root, sid).get("running")
    return v if isinstance(v, bool) else bool(st and st.running)


def _watch(state: dict) -> dict:
    w = state.get("watch")
    w = dict(w) if isinstance(w, dict) else {}
    ev = w.get("events")
    w["events"] = [float(x) for x in ev if isinstance(x, (int, float))] if isinstance(ev, list) else []
    q = w.get("question")
    w["question"] = q if isinstance(q, dict) and isinstance(q.get("id"), str) else None
    w["failing"] = w.get("failing") is True
    return w


# what a check pass decides itself, never a start through orch
PASS_KEYS = ("checked_at", "question", "ask_refused", "owner", "holder", "boot", "alive_at")


def _gen(state: dict) -> int:
    g = state.get("gen")
    return g if isinstance(g, int) and not isinstance(g, bool) else 0


def _save_watch(root: Path, sid: str, w: dict, base: dict | None = None) -> None:
    """Write `w` as the service's watch numbers. `base` is a check pass's {"gen": n}: when a start, stop or restart
    through orch (store.mark, note_own_start) came in since the pass read the file, the numbers that start wrote win
    (its restart baseline, its cleared count) and only the pass's own keys are taken; `w` then holds the merged
    numbers, so the rest of the pass decides on them (ORCH-3846)."""
    merged: dict = {}

    def change(d: dict) -> None:
        if base is None or _gen(d) == base["gen"]:
            d["watch"] = dict(w)
            return
        kept = _watch(d)
        kept.update({k: w.get(k) for k in PASS_KEYS})
        d["watch"] = kept
        merged.update(kept)
        base["gen"] = _gen(d)

    store.change_state(root, sid, change)
    if merged:
        w.clear()
        w.update(_watch({"watch": merged}))


def depends_of(rec: dict) -> list[str]:
    """The work known to rely on a service: the record's own `depends` lines (written by hand or by the ticket's
    helper), never guessed from its name, command or ticket. Plain text, at most 6 lines of 80 characters."""
    raw = rec.get("depends")
    if not isinstance(raw, list):
        return []
    out = []
    for d in raw:
        if isinstance(d, str):
            t = " ".join(d.replace("<", "‹").replace(">", "›").split())
            if t:
                out.append(t if len(t) <= 80 else t[:79] + "…")
    return out[:6]


def affected_text(depends: list[str]) -> str:
    """One sentence naming the affected work; "" when none is listed."""
    if not depends:
        return ""
    t = ", ".join(depends)
    return f"Affected: {t if len(t) <= AFFECTED_CHARS else t[: AFFECTED_CHARS - 1] + '…'}."


def _stamp(stamp: object) -> float | None:
    try:
        return datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def _stamp_age(stamp: object) -> float | None:
    t = _stamp(stamp)
    return None if t is None else clock() - t


def ran_until_last_check(w: dict) -> bool:
    """The last checks saw it alive. A few minutes of slack: a check while the computer shuts down sees it stopped
    already. A service never checked, or checked by an older orch, ran unless it was down."""
    alive, checked = w.get("alive_at"), _stamp(w.get("checked_at"))
    if not isinstance(alive, (int, float)) or checked is None:
        return not w.get("down")
    return checked - alive <= WAS_UP


def _just_booted(w: dict, now: float) -> bool:
    """The first WINDOW after the computer started. For a service watched before the restart it runs from the first
    check after it: the person may sign in, and orch start, long after the computer did. What was counted before
    the restart is over; only a question that is still open stays until the service runs fine again."""
    boot = store.boot_id()
    if boot is None:
        return False
    seen = w.get("boot") if isinstance(w.get("boot"), dict) else {}
    if seen.get("id") != boot:
        known = bool(seen.get("id"))
        w["boot"] = {"id": boot, "at": now if known else store.boot_time() or 0}
        if known:
            w["boot"]["ran"] = ran_until_last_check(w)  # for afterupdate.py, should it look only after this
            w.update(events=[], healthy_since=None)
            w["failing"] = bool(w["failing"] and w["question"] and w["question"].get("open"))
    at = w["boot"].get("at")
    return isinstance(at, (int, float)) and 0 <= now - at < WINDOW


def row_extra(root: Path, rec: dict, st: drivers.Status | None) -> dict:
    """What `list --json` adds to a row: health, failing, the open question, when it was last checked (stale when
    that is out of date) and `recovered` while a failing service runs fine again (read-only, no orch calls)."""
    state = read_state(root, rec["id"])
    w = _watch(state)
    wanted = state.get("running") if isinstance(state.get("running"), bool) else bool(st and st.running)
    down = down_reason(root, rec, st, w.get("held")) if wanted else None
    age = _stamp_age(w.get("checked_at")) if w.get("checked_at") else None
    stale = age is not None and age > STALE
    owner = _owner_seen(rec, st, w, stale or age is None)
    h = health(rec, st, wanted, just_started(root, rec["id"]), w.get("ended") is True, down, owner)
    taken = (
        _held(rec, w)
        if wanted
        and not down
        and not stale
        and not h["ok"]
        and not h.get("starting")
        and not h.get("unknown")
        else None
    )
    if taken:
        h = _taken_health(h, taken)
    failing = w["failing"] and wanted and not down and not (st and st.unknown)
    n = len([t for t in w["events"] if t > clock() - WINDOW]) if failing and not stale else 0
    if n and not h["ok"]:
        h["text"] += f": it failed {_times(n)} in the last 10 minutes"
    out: dict = {
        "health": h,
        "failing": failing,
        "question": None,
        "checked_at": w.get("checked_at"),
        "stale": stale,
        "recovered": None,
    }
    q = w["question"]
    if failing and q and q.get("open"):
        suggested = q.get("suggested") if q.get("suggested") in OPTIONS else "Restart"
        if taken:  # a restart cannot get the port back
            suggested = "Look into it"
        if stale:
            count = "It was failing at the last check and orch has not checked it since."
        elif n:
            count = f"It failed {_times(n)} in the last 10 minutes."
        else:
            count = ""
        held = f"{taken_text(taken)}, so Restart cannot help." if taken else ""
        text = " ".join(
            x for x in (affected_text(depends_of(rec)), count, held, f"Suggested: {suggested}.") if x
        )
        out["question"] = {
            "ticket": q.get("ticket"),
            "id": q["id"],
            "title": _title(shown_name(root, rec)),
            "text": text,
            "suggested": suggested,
        }
    back = w.get("recovered")
    back_age = _stamp_age(back.get("at")) if isinstance(back, dict) and back.get("at") else None
    if (
        not failing
        and wanted
        and not stale
        and h["ok"]
        and back_age is not None
        and back_age <= RECOVERED_SHOWN
    ):
        out["recovered"] = {"since": back.get("since") or back["at"]}
    return out


def _times(n: int) -> str:
    return "once" if n == 1 else ("twice" if n == 2 else f"{n} times")


def _title(name: str) -> str:
    return f"{name} keeps stopping"


def shown_name(root: Path, rec: dict) -> str:
    """The service's name in its question; with its id when another service has the same name, so each one gets
    its own question and an answer acts on that one only (ORCH-1683)."""
    recs, _ = store.load_all(root)
    twin = any(r.get("name") == rec["name"] and r.get("id") != rec["id"] for r in recs)
    return f"{rec['name']} ({rec['id']})" if twin else rec["name"]


def question_text(
    name: str, n: int, depends: list[str] | None = None, taken: dict | None = None, share: bool = False
) -> str:
    held = ""
    if taken:  # ORCH-5305: say who holds the port; a restart can never work then
        held = f" {taken_text(taken)}, so Restart cannot help."
        if share:
            held += " Sharing the folder again moves it to a free port (orch services share)."
    affected = affected_text(depends or [])
    return (
        f"{_title(name)}: it failed {_times(n)} in the last 10 minutes.{held}"
        f"{f' {affected}' if affected else ''} Restart, Stop or Look into it?"
    )


# ---------------------------------------------------------------- the core, through its public CLI only


def orch(root: Path, *args: str, write: bool = False):
    """`orch <args> --json` (`$ORCH_BIN`, else `orch`); the answer as JSON, Refused with the core's sentence."""
    import json

    cmd = [*_orch_cmd(), *args, "--json"] + (["--by", BY] if write else [])
    try:
        cp = subprocess.run(
            cmd,
            cwd=root,
            env=dict(os.environ, ORCH_ROOT=str(root)),
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise Refused("orch could not be reached. Try again in a moment.") from None
    try:
        value = json.loads(cp.stdout)
    except ValueError:
        raise Refused("orch did not give a readable answer. Try again in a moment.") from None
    if cp.returncode:
        msg = value.get("error") if isinstance(value, dict) else None
        raise Refused(msg or "orch refused the request.")
    return value


def _own_ticket(root: Path, name: str) -> str:
    """The ticket the add-on keeps for a service no ticket made: found by its title, else made."""
    title = f"Services: {name} keeps stopping"
    listing = orch(root, "ticket", "list", "--all")
    rows = listing.get("tickets", []) if isinstance(listing, dict) else listing
    for t in rows if isinstance(rows, list) else []:
        if (
            isinstance(t, dict)
            and t.get("title") == title
            and isinstance(t.get("id"), str)
            and t.get("status") not in CLOSED  # a closed one refuses every question: a new one is made
        ):
            return t["id"]
    t = orch(root, "ticket", "new", title, write=True)
    t = t.get("ticket", t) if isinstance(t, dict) else {}
    if not isinstance(t.get("id"), str):
        raise Refused("orch did not say which ticket it made. Try again in a moment.")
    return t["id"]


def _is_open(root: Path, ticket: str) -> bool:
    """False when the ticket is closed (done or dropped: the core refuses a question there) or gone."""
    try:
        t = orch(root, "ticket", "show", ticket)
    except Refused:
        return False
    t = t.get("ticket", t) if isinstance(t, dict) else {}
    return isinstance(t, dict) and t.get("status") not in CLOSED


def _ticket_for(root: Path, rec: dict) -> str:
    """The ticket that made the service while it is open, else the ticket the add-on keeps for it (ORCH-3659:
    asking on a closed ticket is refused, and it was asked again every minute)."""
    mb = rec.get("made_by")
    if (
        isinstance(mb, dict)
        and isinstance(mb.get("ticket"), str)
        and mb["ticket"]
        and _is_open(root, mb["ticket"])
    ):
        return mb["ticket"]
    return _own_ticket(root, rec["name"])


def _stored_ticket(root: Path, ref: str) -> dict:
    """The ticket as stored, read in this process: every check looks at each open question, and a program start
    for that every minute is too much (ORCH-7069)."""
    from orch import errors, tickets

    try:
        return tickets.load(root, tickets.resolve(root, ref))  # a ticket is kept by id or short key
    except errors.Refused as e:  # the core's own class: this add-on's handlers catch theirs
        raise Refused(str(e)) from None
    except (OSError, ValueError):
        raise Refused("orch could not read the ticket. Try again in a moment.") from None


def _question(root: Path, ticket: str, qid: str) -> tuple[dict | None, bool]:
    """(the question, whether its ticket is closed)."""
    t = _stored_ticket(root, ticket)
    closed = t.get("status") in CLOSED
    from orch import history

    noted = history.acted_json(root, t)
    if noted is not t:  # ORCH-6679: an answer a limited helper wrote restarts nothing: as if still open
        real = [
            q if n is q else {**q, "answer": None}
            for q, n in zip(t["questions"], noted["questions"], strict=True)
        ]
        t = {**t, "questions": real}
    for q in t.get("questions") or []:
        if isinstance(q, dict) and q.get("id") == qid:
            return q, closed
    return None, closed


def _ticket_gone(root: Path, ticket: str) -> bool:
    """True only when orch lists its tickets and this one is not among them (a busy orch says nothing)."""
    try:
        listing = orch(root, "ticket", "list", "--all")
    except Refused:
        return False
    rows = listing.get("tickets") if isinstance(listing, dict) else listing
    return isinstance(rows, list) and not any(
        isinstance(t, dict) and ticket in (t.get("id"), t.get("key")) for t in rows
    )


def _open_asked(root: Path, ticket: str, shown: str) -> str | None:
    """The id of an open question this add-on asked on the ticket about this service, else None. A pass that
    stopped between asking and saving the id (killed, sleep) left it there; its count differs from today's, so
    the core's "same open question" check would not catch a second one (#1401)."""
    t = orch(root, "ticket", "show", ticket)
    t = t.get("ticket", t) if isinstance(t, dict) else {}
    head = f"{_title(shown)}: "
    for q in t.get("questions") or []:
        if (
            isinstance(q, dict)
            and isinstance(q.get("id"), str)
            and q.get("kind") == QUESTION_KIND
            and q.get("answer") is None
            and not q.get("taken_back")
            and str(q.get("text") or "").startswith(head)
        ):
            return q["id"]
    return None


# ---------------------------------------------------------------- one pass


def _act_on_answer(root: Path, drv, rec: dict, spec, w: dict, base: dict | None = None) -> str | None:
    """Read the open question; act once on its answer. Returns what happened (plain words) or None."""
    q = w["question"]
    if not q or not q.get("open"):
        return None
    try:
        got, closed = _question(root, q["ticket"], q["id"])
    except Refused:
        if not _ticket_gone(root, q["ticket"]):
            raise
        # ORCH-5043: its ticket was deleted; refused there on every pass, the service was never looked at again.
        # While it still fails, this pass asks on another ticket.
        w.update(question=None, ask_refused=None)
        _save_watch(root, rec["id"], w, base)
        return None
    if got is None or got.get("taken_back"):
        q["open"] = False  # gone or taken back by someone: nothing to act on, no new question this time
        _save_watch(root, rec["id"], w, base)
        return None
    answer = got.get("answer")
    if answer is None:
        if not closed:
            return None
        # ORCH-4727: nobody looks at a closed ticket. Take the question back there; while the service still
        # fails, this pass asks it on an open ticket.
        _take_back(root, w, "This ticket is closed, so orch asks on an open one.")
        w.update(question=None, ask_refused=None)
        _save_watch(root, rec["id"], w, base)
        return None
    q["open"] = False
    q["answer"] = str(answer)[:40]
    _save_watch(root, rec["id"], w, base)  # written before acting: an answer is acted on once, never twice
    word = str(answer).strip().lower()
    if word in ("restart", "stop"):
        try:
            getattr(drv, word)(spec)
        except (
            Refused,
            OSError,
        ) as e:  # the answer is used up: say why on the ticket and ask again on the next
            # pass. OSError: the computer's own error (an entry that can not be written) is no different
            w["question"] = None
            _save_watch(root, rec["id"], w, base)
            try:  # the tool's own words stay in this output, not on the ticket
                orch(
                    root,
                    "log",
                    q["ticket"],
                    f"{shown_name(root, rec)}: could not {word} it. orch asks again.",
                    write=True,
                )
            except Refused:
                pass
            return f"Could not {word} {rec['name']} ({e}); orch asks again (answer on {q['ticket']})."
    if word == "restart":
        gen = store.mark(root, rec["id"], True)
        if (
            base is not None and gen == base["gen"] + 1
        ):  # only the pass's own change: its numbers are not stale
            base["gen"] = gen
        _rebase(drv, spec, w)
        w.update(failing=False, events=[], healthy_since=None, question=None)
        _save_watch(root, rec["id"], w, base)
        return f"Restarted {rec['name']} (answer on {q['ticket']})."
    if word == "stop":
        gen = store.mark(root, rec["id"], False)
        if (
            base is not None and gen == base["gen"] + 1
        ):  # only the pass's own change: its numbers are not stale
            base["gen"] = gen
        w.update(failing=False, events=[], healthy_since=None, question=None)
        _save_watch(root, rec["id"], w, base)
        return f"Stopped {rec['name']} (answer on {q['ticket']})."
    said = "Look into it" if word == "look into it" else f'"{" ".join(str(answer).split())[:200]}"'
    orch(
        root,
        "log",
        q["ticket"],
        f"{shown_name(root, rec)}: the answer was {said}, so orch left it as it is.",
        write=True,
    )
    return f"Left {rec['name']} as it is for you to look into (answer on {q['ticket']})."


def _runs(drv, spec) -> int | None:
    f = getattr(drv, "runs", None)
    if f is None:
        return None
    try:
        n = f(spec)
    except Refused:
        return None
    return n if isinstance(n, int) and n >= 0 else None


def _ended_cleanly(drv, spec, st, runs: int | None, last: object) -> bool:
    """The job is not alive because it finished: its last exit code is 0 and the computer has not started it
    again since the last look (a job that ends at once with exit 0 is done, not failing: issue 3362). False
    when the platform cannot say how it ended."""
    if st is None or st.running or st.starting:
        return False
    if isinstance(runs, int) and isinstance(last, int) and runs > last:
        return False
    f = getattr(drv, "last_exit", None)
    if f is None:
        return False
    try:
        return f(spec) == 0
    except Refused:
        return False


def _rebase(drv, spec, w: dict) -> None:
    """A start through orch is not a failure: count the computer's own restarts from here."""
    w["runs"] = _runs(drv, spec)


def note_own_start(root: Path, drv, spec) -> None:
    """Called after start / restart through orch. Counted in `gen`, so a check pass running meanwhile keeps this
    baseline instead of its old one (ORCH-3846)."""
    runs = _runs(drv, spec)  # asked before the lock: the service tool may be slow

    # noted here too: the person may sign in before the next check (ORCH-6669)
    missed = drv.name == "windows" and not spec.auto and drv.status(spec).signed_out

    def change(d: dict) -> None:
        w = _watch(d)
        w["runs"] = runs
        w.pop("held", None)  # started again: from here a stop of its own counts
        if missed:
            w["held"] = "sign_in"
        d["watch"] = w
        store.bump(d)

    store.change_state(root, spec.sid, change)


def check_one(root: Path, drv, rec: dict, spec) -> dict:
    """One service: health, counting, the question and its answer. Returns the row extras plus `did`."""
    sid = rec["id"]
    now = clock()
    state = read_state(root, sid)
    w = _watch(state)
    base = {"gen": _gen(state)}  # a start, stop or restart through orch after this read wins over this copy
    booted = _just_booted(w, now)  # first: it looks at the last check before a restart
    w["checked_at"] = _iso(now)  # the page tells a fresh check from data that is out of date
    did = _act_on_answer(root, drv, rec, spec, w, base)

    st = drv.status(spec)
    if st.unknown:  # nothing is known: change no count, no question, no record
        return {
            "id": sid,
            "name": rec["name"],
            "health": health(rec, st),
            "failing": w["failing"],
            "did": did,
        }
    wanted = wanted_running(root, sid, st)
    runs = _runs(drv, spec)
    ended = wanted and _ended_cleanly(drv, spec, st, runs, w.get("runs"))
    w["ended"] = ended  # the list says the same as this check (row_extra)
    down = down_reason(root, rec, st, w.get("held")) if wanted else None
    seen: dict = {}
    h = health(rec, st, wanted, just_started(root, sid), ended, down, ASK, seen)
    w.pop("owner", None)
    if "own" in seen and st and st.pid:  # the page reuses this answer until the next check
        w["owner"] = {"pid": st.pid, "port": rec.get("port"), "own": seen["own"]}
    w.pop("holder", None)
    alive = bool(st and st.running)
    if alive:
        w["alive_at"] = now  # after a restart of the computer: it ran until then (afterupdate.py)
    if rec.get("port") and wanted and not down and not ended and (seen.get("own") is False or not alive):
        # ORCH-5305: its port is another program's (it cannot start, or the other one answers): name it
        held = port_holder(rec["port"])
        if held:
            held.update(port=rec["port"], service=holder_service(root, drv, rec, held["pid"]))
            w["holder"] = held  # the page shows this until the next check
            h = _taken_health(h, held)
    if not wanted:  # stopped by the person: nothing to watch; an open question is no longer needed
        if w["question"] and w["question"].get("open"):
            _take_back(root, w, f"{rec['name']} was stopped.")
        w.update(
            failing=False, events=[], healthy_since=None, question=None, recovered=None, ask_refused=None
        )
        w.pop("down", None)
        w.pop("held", None)
        w["runs"] = _runs(drv, spec)
        _save_watch(root, sid, w, base)
        return {"id": sid, "name": rec["name"], "health": h, "failing": False, "did": did}
    if down:  # down for good: shown once with the reason, never counted as a failure on every pass
        if w["question"] and w["question"].get("open"):
            _take_back(root, w, f"{rec['name']}: {h['text'][:1].lower()}{h['text'][1:]}.")
        first = w.get("down") != h["text"]  # stopped and said once per reason, not on every pass
        stopped = True
        if first and down["why"] == "folder" and st is not None and st.loaded is not False:
            try:  # launchd would start it again and again: take it off the computer's list, the record stays
                drv.stop(spec)
                w["held"] = True  # until it runs again or is started through orch
                did = did or f"Stopped {rec['name']}: {h['text'][:1].lower()}{h['text'][1:]}."
            except Refused as e:  # not kept as said: the next pass tries to stop it again
                stopped = False
                did = did or f"Could not stop {rec['name']} ({e})."
        elif first:
            did = did or f"{rec['name']}: {h['text']}."
        w.update(
            failing=False, events=[], healthy_since=None, question=None, recovered=None, ask_refused=None
        )
        w["down"] = h["text"] if stopped else None
        if down["why"] == "sign_in" and not rec.get("auto"):
            w["held"] = "sign_in"  # nothing starts it at sign-in: then it is stopped, not failing
        w["runs"] = _runs(drv, spec)
        _save_watch(root, sid, w, base)
        return {"id": sid, "name": rec["name"], "health": h, "failing": False, "did": did, "unhealthy": False}
    w.pop("down", None)
    w.pop("held", None)

    events = [t for t in w["events"] if t > now - WINDOW]
    new = 0
    last = w.get("runs")
    if isinstance(runs, int) and isinstance(last, int) and runs > last:
        new = min(runs - last, MAX_EVENTS)  # the computer started it again by itself
    if not h["ok"] and not h.get("starting") and not ended:  # a clean end is not a failure
        new = max(new, 1)  # one stop seen twice (not alive now, and started again) is still one failure
    w["runs"] = runs
    w["events"] = (events + [now] * (0 if booted else new))[-MAX_EVENTS:]

    if not new and h["ok"]:  # healthy = alive, answering and not started again; Starting… is not healthy yet
        w["healthy_since"] = w.get("healthy_since") or now
    else:
        w["healthy_since"] = None
    if len(w["events"]) >= LIMIT:
        w["failing"] = True
        w["recovered"] = None
    if w["failing"] and w.get("healthy_since") and now - w["healthy_since"] >= WINDOW:
        if w["question"] and w["question"].get("open"):
            _take_back(root, w, f"{rec['name']} runs fine again for 10 minutes.")
        w["recovered"] = {"at": _iso(now), "since": _iso(w["healthy_since"])}
        w.update(failing=False, events=[], question=None, ask_refused=None)
        did = did or f"{rec['name']} runs fine again."

    _save_watch(root, sid, w, base)  # the counts are kept even when asking is refused below
    q, held = w["question"], _held(rec, w)
    if w["failing"] and held and q and q.get("open") and q.get("suggested") == "Restart":
        # asked before the other program took the port: Restart cannot help now, so ask again
        _take_back(root, w, f"{rec['name']}: {taken_text(held)}, so Restart cannot help.")
        w["question"] = None
    if w["failing"] and w["question"] is None and not booted and not _ask_paused(w, now):
        try:
            asked = _ask(root, rec, w, now)
            did = did or asked
        except Refused as e:  # not asked again on every pass: the next try is ASK_PAUSE later
            w["ask_refused"] = {"at": now, "why": str(e)[:200]}
            did = did or f"Could not ask about {rec['name']} ({e}); orch tries again in an hour."
    _save_watch(root, sid, w, base)
    return {
        "id": sid,
        "name": rec["name"],
        "health": h,
        "failing": w["failing"],
        "did": did,
        # `check` says it even before it counts as failing (never "all as expected"); a clean end is expected
        "unhealthy": not h["ok"] and not ended,
    }


def _ask_paused(w: dict, now: float) -> bool:
    r = w.get("ask_refused")
    at = r.get("at") if isinstance(r, dict) else None
    return isinstance(at, (int, float)) and 0 <= now - at < ASK_PAUSE


def _ask(root: Path, rec: dict, w: dict, now: float) -> str:
    """Raise the one question on an open ticket and keep its id in `w`. Refused when orch refuses it."""
    ticket = _ticket_for(root, rec)
    n = len([t for t in w["events"] if t > now - WINDOW])
    shown = shown_name(root, rec)
    taken = _held(rec, w)
    suggested = "Look into it" if n >= MANY or taken else "Restart"
    qid = _open_asked(root, ticket, shown)  # asked before, but that pass ended before it saved the id
    if qid is None:
        q = orch(
            root,
            "ask",
            ticket,
            question_text(shown, max(n, LIMIT), depends_of(rec), taken, isinstance(rec.get("share"), dict)),
            *(x for o in OPTIONS for x in ("--option", o)),
            "--recommend",
            suggested,
            "--kind",
            QUESTION_KIND,  # an add-on's own question: Services picks up the answer, no helper is started
            write=True,
        )
        q = q.get("question", q) if isinstance(q, dict) else {}
        if not isinstance(q.get("id"), str):
            raise Refused("orch did not say which question it asked. Try again in a moment.")
        qid = q["id"]
    w["question"] = {
        "ticket": ticket,
        "id": qid,
        "open": True,
        "asked_at": _iso(now),
        "suggested": suggested,
    }
    w["ask_refused"] = None
    return f"Asked about {rec['name']} on {ticket}."


def drop_question(root: Path, rec: dict) -> None:
    """The service is being removed: its open question goes with it. The check looks only at services that still
    exist, so nobody would take it back later (ORCH-5049). Call it before the record is deleted."""
    w = _watch(read_state(root, rec["id"]))
    if w["question"] and w["question"].get("open"):
        _take_back(root, w, f"{rec['name']} was removed.")


def _take_back(root: Path, w: dict, why: str) -> None:
    q = w["question"]
    try:
        orch(root, "ask", q["ticket"], why, "--take-back", q["id"], write=True)
    except Refused:
        pass  # answered or taken back meanwhile: the episode is over either way, nothing is acted on
    q["open"] = False
