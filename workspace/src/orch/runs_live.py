"""Live runs: the agent runs interactively in its own tmux session, one per ticket.

  tmux -L orch-<hash8(workspace)> new-session -d -s <ticket id> -- orch run _wrap <run> --live -- <agent argv>

On Windows, which has no tmux, the same commands go to orch's own terminal host (orch.ptyhost, on the Windows
pseudo console): host_argv() is the one place that knows which program it is (ORCH-2483).

orch owns that tmux server (own socket), so a person's own tmux is never touched. The claim's pid is the pane
process (the wrapper). Input waits in the pending file and is pasted (bracketed paste, then a separate Enter)
only when the agent says it is idle (the wrapper then checks that it was submitted: watch_submit): the tool's
own hooks call `orch run event --kind idle` (also when an error such as a usage limit or a login that changed
ended the turn: the tool then fires its failure hook instead of the normal one, ORCH-689), a generic agent
calls `orch run done`. Any number of live sessions per workspace, unless Settings > Limits > Never more
than (workspace.live_max) sets a limit; then a start waits in line for a slot. A session idle (or
waiting for a person) for an hour (workspace.live_idle_minutes: the tool's prompt cache is gone then; 10
minutes once the ticket is in Review, Done or Dropped, ORCH-4721; such a session does not count toward the
limit, nor does one idle while it only waits for pull request checks) is closed on the next `orch run` call
(there is no daemon), but never while a command it started still runs (ORCH-221, ORCH-5918) unless it was
idle for a day (the ticket then names what was stopped); its session id stays on the ticket, so the next
start continues it, unless the ticket was finished or a day passed (ORCH-4721).
Nothing here reads the screen to decide anything, with one exception: a run still "starting" (no hook has
fired) is checked against the adapter's live.screens (a screen the tool shows before it is up). The run's
own wrapper passes the harmless first-run ones (theme, notes, trust of the `orch init` folder) with the
adapter's keys, once each; any other (a login) and a start not up after STARTUP_SECONDS are shown as
waiting for a person instead of "working". The wrapper also looks for a dialog: a tool's confirm prompt sets
attention (check_confirm, ORCH-2197) and a dialog that went away sets working again (check_attention); neither
ever answers it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from orch import (
    adapters,
    addons,
    brake,
    diag,
    history,
    holders,
    modelpick,
    people,
    procs,
    runhooks,
    runs,
    startnote,
    startrule,
    termserver,
    tickets,
)
from orch.errors import Refused
from orch.launchenv import TMUX_DIRS, person_dirs  # where a person's tmux sits (Homebrew, /usr/local)
from orch.lazy import lazy

confirmscreen = lazy("orch.confirmscreen")

CROWDED_AT = 5  # with no limit set: this many open sessions make idle ones on finished tickets close early
IDLE_SECONDS = 60 * 60
FINISHED_IDLE_SECONDS = 10 * 60  # a session on a ticket in Review, Done or Dropped closes after this
# The one rule for a busy computer (busy_words, ORCH-4929), by the 1-minute load per processor core: above
# "own" orch starts no helper by itself; above "any" (and above LOAD_STOP in all) nobody's start goes.
LOAD_PER_CORE = {"own": 1.25, "any": 2.5}
LOAD_STOP = 30.0
CPU_BUSY = 0.6  # "any" holds only while the running programs really use this share of all cores: a stream of
#                 short commands raises the load with almost no work (ORCH-266), that alone holds nothing
STORM_AT = 20  # this many copies of one command at once are named in the reason
DISK_STOP_GB = 5.0  # ... or while less than this much disk is free
PACE_SECONDS = 30  # with no limit set: at most one new helper in this time, the rest wait in line
HARD_EXTRA = 4  # most sessions over a set limit that finished tickets or check waiters may keep open
WHERE_TO_CHANGE = "Settings > Limits > Never more than"
FINISHED = ("review", "done", "dropped")
PASTE_DELAY = 0.3
# Windows: a tool loading MCP servers, plugins and a long resumed session, with every process start scanned,
# often takes 2-3 minutes before its SessionStart hook runs; a minute there marked healthy starts as failed.
STARTUP_SECONDS = 240 if os.name == "nt" else 60
STARTUP_WORDS = "4 minutes" if os.name == "nt" else "a minute"
# Input pasted into a live session must be submitted. A tool that is still drawing (a resumed session right
# after its SessionStart hook) can drop the Enter and leave the text in its prompt box. The wrapper checks:
SUBMIT_CHECK_SECONDS = 2.0  # no sign the input went in: Enter once more
SUBMIT_WATCHDOG_SECONDS = 60.0  # still nothing: Enter a last time
SUBMIT_GIVE_UP_SECONDS = 90.0  # still unsent: end the session; the input waits for a one-step run
SUBMIT_QUIET_SECONDS = 30.0  # ... but only once the pane has not changed for this long
SUBMIT_POLL = 0.5
NOT_TAKEN_SECONDS = 120.0  # no prompt hook, the box empty, the screen still: the notice never arrived
NOT_TAKEN_LONG = 240.0  # "working" with no notice out: the same screen this long; inside the five minutes
STILL_LOOK = 10.0  # how often a "working" run with input in line is looked at for an empty, still prompt
KINDS = ("session", "idle", "working", "attention")


def idle_seconds(root: Path | None = None) -> float:
    """How long a live session may wait before it is closed: [workspace] live_idle_minutes (default 60).
    ORCH_RUN_IDLE_SECONDS overrides it (tests)."""
    from orch import config

    try:
        return float(os.environ["ORCH_RUN_IDLE_SECONDS"])
    except (KeyError, ValueError):
        return config.live_idle_minutes(root) * 60.0


def tmux_bin() -> str | None:
    """The tmux program: the one PATH leads to, else an installed one in a folder a person's tmux sits in.
    Whatever starts a helper (the dashboard, the automation, a phone message, cron or a terminal) may have a
    short PATH; looking only at PATH made every such start work in one step with no terminal to watch
    although tmux is installed (report r-1128-1616-ws, after ORCH-2367 fixed it only for services). Windows
    has no tmux: orch's own terminal host stands in for it there (BUILTIN, see host_argv; ORCH-2483). None
    when there is neither."""
    found = shutil.which("tmux")  # PATH first, on every system (as before; tests stand in for it there)
    if found:
        return found
    if os.name == "nt":
        return BUILTIN if builtin_host() else None
    for d in person_dirs(TMUX_DIRS):
        cand = os.path.join(d, "tmux")
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def tmux_prog() -> str:
    """What to run: `tmux` when PATH leads to it (unchanged), else the one found in a person's tmux folder."""
    return "tmux" if shutil.which("tmux") else (tmux_bin() or "tmux")


BUILTIN = "orch-terminal"  # tmux_bin()'s answer where orch's own terminal host is what live sessions run in


def builtin_host() -> bool:
    """Live sessions run in orch's own terminal host here (orch.ptyhost on a pseudo console): Windows, which
    has no tmux. A Mac and Linux always use tmux."""
    import sys

    from orch import conpty

    return os.name == "nt" and sys.platform == "win32" and conpty.supported()


def host_argv() -> list[str]:
    """The terminal host layer (ORCH-2483): the program every live session command goes to. tmux where
    there is one; on Windows orch's own host, which takes the same commands (so nothing above this line
    knows which one runs)."""
    if tmux_bin() == BUILTIN:
        import sys

        return [sys.executable, "-I", "-P", "-m", "orch.ptyhost"]
    return [tmux_prog()]


def tmux_how() -> str:
    """The one command that gets tmux on this machine: Homebrew on a Mac, the package manager on Linux."""
    import sys

    if sys.platform == "darwin" or shutil.which("brew"):
        return "brew install tmux"
    if shutil.which("apt-get"):
        return "sudo apt-get install tmux"
    if shutil.which("dnf"):
        return "sudo dnf install tmux"
    return "install tmux with your package manager"


BREW_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin")  # as install.sh looks
INSTALL_TIMEOUT = 4 * 60  # each try; three apt tries stay inside the 15 minutes orch gives a setup


def install_tmux() -> bool:
    """Get tmux the way the installer does (ORCH-2482), for a computer that was installed before the installer
    did it and only ever updated since (ORCH-2579): Homebrew (never as root), else apt-get or dnf as root or
    through a sudo that asks no password. Nothing waits for a person: input is closed, no password is asked.
    True when tmux is there afterwards; Windows needs none (orch's own terminal host)."""
    if os.name == "nt" or tmux_bin():
        return True
    brew = shutil.which("brew") or next(
        (p for d in person_dirs(BREW_DIRS) if os.access(p := os.path.join(d, "brew"), os.X_OK)), None
    )
    root_user = hasattr(os, "geteuid") and os.geteuid() == 0
    admin = [] if root_user else ["sudo", "-n"] if shutil.which("sudo") else None
    tries: list[list[str]] = []
    if brew and not root_user:
        tries = [[brew, "install", "tmux"]]
    elif admin is not None and shutil.which("apt-get"):
        apt = [
            *admin,
            "env",
            "DEBIAN_FRONTEND=noninteractive",
            "apt-get",
        ]  # sudo drops it from the environment
        tries = [[*apt, "install", "-y", "tmux"], [*apt, "update"]]
        tries.append(tries[0])
    elif admin is not None and shutil.which("dnf"):
        tries = [[*admin, "dnf", "install", "-y", "tmux"]]
    env = {**os.environ, "HOMEBREW_NO_AUTO_UPDATE": "1"}
    for argv in tries:
        try:  # its own process group: a try that runs out of time is stopped with everything it started
            p = subprocess.Popen(  # noqa: S603 - a fixed package manager command, no shell
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,
            )
        except OSError:
            continue
        try:
            p.wait(timeout=INSTALL_TIMEOUT)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(OSError):
                os.killpg(p.pid, 9)
            p.wait()
            continue
        if tmux_bin():
            return True
    return bool(tmux_bin())


def live_view_on(root: Path) -> bool:
    """An active add-on shows every helper's live session: [page] live_session of its manifest."""
    try:
        found = addons.active_manifests(root)
    except (Refused, OSError, ValueError):
        return False
    return any(
        isinstance(m.get("page"), dict) and m["page"].get("live_session") is True for m in found.values()
    )


def tmux_missing(root: Path) -> str | None:
    """Why no helper starts here, or None: the live view is on and this Mac or Linux machine has no tmux, so
    the helper would work with no terminal to open (ORCH-2482). Windows has no tmux: orch's own terminal
    host runs the live terminal there (ORCH-2483), so nothing is missing."""
    if os.name == "nt" or tmux_bin() or not live_view_on(root):
        return None
    return (
        "Focus shows every helper in a live terminal, and that needs tmux, which is not installed on this "
        f"computer. Install it ({tmux_how()}), then start again."
    )


def available(adapter: dict) -> bool:
    """A live run needs a terminal host (tmux; on Windows orch's own) and an agent that can run
    interactively."""
    return bool(tmux_bin() and adapter.get("live") and adapter["capabilities"].get("interactive_tmux"))


def ref(root: Path, tid: str) -> str:
    """How a person names the ticket in a command: its key (DM1-12), else its id."""
    with contextlib.suppress(Exception):
        k = tickets.load(root, tid).get("key")
        if isinstance(k, str) and k:
            return k
    return tid


def socket_name(root: Path) -> str:
    return "orch-" + hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:8]


def target(tid: str) -> str:
    return f"={tid}:"  # exact session name, its only pane


def tmux(
    root: Path, *args: str, input: str | None = None, timeout: float = 20, server: str | None = None
) -> subprocess.CompletedProcess:
    """One command to this workspace's terminal server: the one that holds the session `-t` names, else the
    one new sessions go to (termserver; there is more than one only after tmux was updated), or `server`."""
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}  # never nest in the person's own tmux
    return subprocess.run(
        [*host_argv(), "-L", server or termserver.for_args(root, args), *args],
        input=input,
        capture_output=True,
        text=True,
        encoding="utf-8",  # what tmux and orch's own host write, whatever this machine's code page is
        errors="replace",
        timeout=timeout,
        env=env,
    )


def last_lines(root: Path, tid: str) -> tuple[list[str], int | None]:
    """What a live start whose program already ended left on its screen (start_live keeps it), and the exit
    code. ([], None) when the program still runs or the session is gone. The text is the wrapper's own."""
    ask = "#{pane_dead} #{pane_dead_status}"
    r = tmux(root, "display-message", "-p", "-t", target(tid), ask, timeout=QUICK)
    words = r.stdout.split()
    if r.returncode != 0 or words[:1] != ["1"]:
        return [], None
    r = tmux(root, "capture-pane", "-p", "-J", "-S", "-", "-t", target(tid), timeout=QUICK)
    rows = [clean(x).rstrip() for x in r.stdout.splitlines()] if r.returncode == 0 else []
    rows = [x for x in rows if x and not x.startswith("Pane is dead")]  # tmux's own line
    return rows[-LAST_LINES:], int(words[1]) if len(words) > 1 and words[1].isdigit() else None


LAST_LINES = 40


def session_exists(root: Path, tid: str) -> bool:
    return tmux_bin() is not None and tmux(root, "has-session", "-t", target(tid)).returncode == 0


def records(root: Path) -> list[dict]:
    out = []
    d = runs.run_dir(root) / "tickets"
    for f in sorted(d.glob("t_*.json")) if d.is_dir() else []:
        rec = runs.read(root, f.stem)
        if rec:
            out.append(rec)
    return out


def _status(root: Path, tid: str) -> str | None:
    try:
        return tickets.load(root, tid).get("status")
    except Exception:  # noqa: BLE001 - a ticket that cannot be read is not held back
        return None


# waits that start the ticket by themselves once over (tend._wakes, the time wake); an outside wait has no
# wake of its own, so a ticket waiting on one keeps its place in line
LATER_WAITS = ("ticket", "time", "pr")


def _waits_for_later(root: Path, tid: str, items: list[dict]) -> bool:
    """ORCH-4530: the ticket is Waiting on another ticket, a time or a pull request: its own wake starts it
    then (a wake that finds no free place clears the wait and queues it again). A place in line it got before
    (a start that waited) must not start it early. Unlike a start a person asked for while it already
    waited: that one starts at once when a place is free, so it keeps the place in line it was promised."""
    with contextlib.suppress(Exception):
        t = tickets.load(root, tid)
        w = t.get("waiting_on") or {}
        if t.get("status") != "waiting" or w.get("kind") not in LATER_WAITS or w.get("start"):
            return False
        since = w.get("at")
        return not (since and any(str(i.get("person_at") or "") >= since for i in items))
    return False


def _finished(root: Path, tid: str) -> bool:
    """True when the ticket is in Review, Done or Dropped: its session no longer needs a slot."""
    with contextlib.suppress(Exception):
        return tickets.load(root, tid).get("status") in FINISHED
    return False


def live_all(root: Path) -> list[dict]:
    """Every alive live run except the hidden General (Chat) and Manager tickets': they never take a slot."""
    return [
        r
        for r in records(root)
        if r.get("mode") == "live"
        and runs.snapshot(root, rec=r).alive
        and not tickets.is_general(root, r["ticket"])
        and not tickets.is_manager(root, r["ticket"])
    ]


SILENT_SECONDS = 2 * 60  # a conversation that stood still this long while a wait runs: the helper only waits


def _transcript(root: Path, rec: dict) -> Path | None:
    from orch import tend  # tend imports this module

    return tend.transcript_of(root, rec)


def _silent(root: Path, rec: dict) -> bool:
    """Nothing was added to the session's saved conversation for SILENT_SECONDS. Unknown: False."""
    with contextlib.suppress(Exception):
        path = _transcript(root, rec)
        return path is not None and time.time() - path.stat().st_mtime >= SILENT_SECONDS
    return False


def _only_waits_for_checks(root: Path, rec: dict) -> bool:
    """Every command it runs only waits for pull request checks, GitHub or the merge queue
    (runwatch.only_waits_for_checks), and it is idle at its prompt or in the middle of a turn that stands
    still meanwhile (ORCH-4787): it uses no machine to speak of, so it does not hold a slot (ORCH-148)."""
    state = (rec.get("live") or {}).get("state")
    if state not in ("idle", "working"):
        return False
    from orch import runwatch  # runwatch imports this module

    with contextlib.suppress(Exception):
        return runwatch.only_waits_for_checks(rec.get("agent_pid")) and (
            state == "idle" or (_silent(root, rec) and not _keeps_busy(root, rec))
        )
    return False


def _waits_on_time_or_work(root: Path, rec: dict) -> bool:
    """Idle at its prompt on a ticket that waits for a time, another ticket or something outside (a pull
    request, the merge queue): the ticket wakes by its timer or the verdict, the session does nothing and
    uses no machine, so it does not hold a slot. A wait on a question or a start that failed still counts."""
    if (rec.get("live") or {}).get("state") != "idle":
        return False
    with contextlib.suppress(Exception):
        t = tickets.load(root, rec["ticket"])
        w = t.get("waiting_on") or {}
        return (
            t.get("status") == "waiting"
            and w.get("kind") in ("time", "ticket", "pr", "external")
            and not w.get("start")
        )
    return False


def _running_commands(rec: dict) -> list[str]:
    """Short names of the commands the agent runs through its shell tool right now (a render, a test run, a
    wait on pull request checks). The tool says idle once it put one in the background and ended its turn,
    but closing the session would kill it and lose its work (ORCH-221, ORCH-5918). Empty on Windows, where
    orch cannot list processes."""
    from orch import runwatch  # runwatch imports this module

    with contextlib.suppress(Exception):
        return [c["label"] for c in runwatch.tool_commands(rec.get("agent_pid"))]
    return []


def _keeps_busy(root: Path, rec: dict) -> bool:
    """Idle at its prompt, but helpers it started in the background still run (closing loses their work), or
    a person typed to it in its window within bgwork.TALK_MINUTES (ORCH-267)."""
    from orch import bgwork

    with contextlib.suppress(Exception):
        return bool(bgwork.subagents(root, rec)) or bgwork.talking(root, rec)
    return False


def live_alive(root: Path) -> list[dict]:
    """Live runs that count against the limit. A session that is idle or waiting for a person on a ticket in
    Review, Done or Dropped does not (it closes by itself after FINISHED_IDLE_SECONDS), nor does one
    that only waits for pull request checks, nor one idle on a ticket that waits for a time, another
    ticket or something outside (ORCH-666); a working or starting one does. Both stay under the hard ceiling
    in _full (the limit plus HARD_EXTRA)."""
    return [
        r
        for r in live_all(root)
        if not (
            ((r.get("live") or {}).get("state") in ("idle", "attention") and _finished(root, r["ticket"]))
            or _only_waits_for_checks(root, r)
            or _waits_on_time_or_work(root, r)
        )
    ]


def oneshot_alive(root: Path, live: list[dict] | None = None) -> list[dict]:
    """Every alive one-step run except the hidden General (Chat) and Manager tickets': each holds a helper
    place like a live session that works (ORCH-1677). A space's lead helper holds one place however many
    tickets it holds (ORCH-4226): its claims count once, and not at all while its own session counts in
    live_alive (ORCH-4337). live: live_alive(root) when the caller has it already."""
    live = live_alive(root) if live is None else live
    out, leads = [], {s for s in (runs.lead_space(r) for r in live) if s}
    for r in records(root):
        if (
            r.get("mode") == "live"
            or r.get("spare")  # it works on a spare computer (ORCH-5363)
            or not runs.snapshot(root, rec=r).alive
            or tickets.is_general(root, r["ticket"])
            or tickets.is_manager(root, r["ticket"])
        ):
            continue
        lead = runs.lead_of(r)
        if lead:
            if lead in leads:
                continue
            leads.add(lead)
        out.append(r)
    return out


def helpers_alive(root: Path) -> list[dict]:
    """The helpers that hold a place against the limit: live sessions that count plus one-step runs alive."""
    live = live_alive(root)
    return live + oneshot_alive(root, live)


def by_hand(root: Path, tid: str) -> bool:
    """A person asked for this start in the waiting line (orch itself did not): the Queue tab, the Tickets
    list and `orch ticket list` keep such a ticket out of "Built" (ORCH-4985)."""
    try:
        items = [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"]
        return history.is_person_line(str(items[0].get("by") or "")) if items else False
    except Exception:  # noqa: BLE001 - unreadable line entry: nobody is known to have asked
        return False


def places(root: Path) -> dict:
    """ORCH-4161: {"held": helpers holding a place against the limit (helpers_alive), "max": the limit or
    None}. The one count a page shows as "n of max": the very number the limit is checked against, so a page
    never counts an idle session on a ticket in Review that the limit leaves out."""
    return {"held": len(helpers_alive(root)), "max": max_live(root)}


def max_live(root: Path) -> int | None:
    """How many helpers may work at once (Settings > Limits > Never more than): None is no limit."""
    from orch import config

    return config.live_max(root)


def _crowded(root: Path) -> bool:
    """So many live sessions are open that idle ones on finished tickets should make room."""
    return len(live_all(root)) >= (max_live(root) or CROWDED_AT)


def _full(root: Path) -> int | None:
    """The limit that was hit (a set limit, or that plus HARD_EXTRA for sessions on finished tickets or that
    only wait for checks), else None. One-step runs hold a place too (ORCH-1677)."""
    n = max_live(root)
    if n is None:
        return None
    live = live_alive(root)
    oneshot = len(oneshot_alive(root, live))
    if len(live) + oneshot >= n:
        return n
    if len(live_all(root)) + oneshot >= n + HARD_EXTRA:
        return n + HARD_EXTRA
    return None


def _processes() -> list[tuple[float, str]] | None:
    """(CPU %, command line) of every program on this computer (`ps`), None when that cannot be read."""
    try:
        r = subprocess.run(
            ["ps", "-A", "-o", "%cpu=,command="], capture_output=True, text=True, errors="replace", timeout=5
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    out = []
    for line in r.stdout.splitlines() if r.returncode == 0 else []:
        head, _, cmd = line.strip().partition(" ")
        with contextlib.suppress(ValueError):
            out.append((float(head.replace(",", ".")), cmd.strip()))
    return out or None


def _command_name(cmd: str) -> str:
    """A short name for a command line, never its arguments: `orch record tail` for orch, else the program."""
    words = cmd.split()
    for i, w in enumerate(words):
        if os.path.basename(w) == "orch":
            sub = [x for x in words[i + 1 : i + 3] if re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", x)]
            return " ".join(["orch", *sub])
    return os.path.basename(words[0])[:40] if words else "?"


def _storm(procs: list[tuple[float, str]]) -> tuple[str, int] | None:
    """The command with the most copies running at once, when that is STORM_AT or more."""
    counts: dict[str, int] = {}
    for _, cmd in procs:
        # ps leaves spaces in runtime bundle names unquoted. Match the leading path,
        # not a runtime passed as an argument; these daemons still count toward CPU use.
        if re.match(
            r"^(?:/[^/\s]+)*/[^/\s]+(?: [^/\s]+)*\.simruntime/"
            r"Contents/Resources/RuntimeRoot/(?:System|usr)/",
            cmd,
        ):
            continue
        name = _command_name(cmd)
        counts[name] = counts.get(name, 0) + 1
    name, n = max(counts.items(), key=lambda kv: kv[1], default=("", 0))
    return (name, n) if n >= STORM_AT else None


def _load() -> tuple[float, int] | None:
    """(1-minute load average, processor cores); None where there is no load (Windows). Tests replace it."""
    try:
        return os.getloadavg()[0], os.cpu_count() or 1
    except (OSError, AttributeError):
        return None


def _check_lock() -> Path:
    return addons.home() / "check-before-merge.lock"


@contextlib.contextmanager
def no_new_helpers():
    """While this is held, orch starts no helper by itself on this computer (busy_words, own; ORCH-6597): the
    merge queue's check runs here, and helpers started beside it made its tests red. A person's start still
    goes. The lock ends with its process, so a dead one holds nothing. Never stops the caller: no lock, no
    hold."""
    with contextlib.ExitStack() as held:
        with contextlib.suppress(Exception):
            held.enter_context(procs.file_lock(_check_lock()))
        yield


def _check_runs() -> bool:
    try:
        path = _check_lock()
        if not path.exists():
            return False
        with procs.file_lock(path, wait=0) as free:
            return not free
    except Exception:  # noqa: BLE001 - a lock that cannot be read holds no helper
        return False


def busy_words(own: bool, load=None) -> str | None:
    """The one rule for a busy computer (ORCH-4929): why it takes no new helper now, else None. own: a start
    orch makes by itself, held above LOAD_PER_CORE["own"]. Every start, a person's too, is held while the load
    is above LOAD_PER_CORE["any"] (and LOAD_STOP) AND the programs really use the cores; a high load from a
    stream of short commands is not work and holds no person. Unknown CPU use: the load alone counts.
    ORCH_NO_LOAD_HOLD=1 (set by the end-to-end runners only): never held by the machine's load, so a busy
    computer does not fail a test that has nothing to do with load. load: tests."""
    if os.environ.get("ORCH_NO_LOAD_HOLD") == "1":
        return None
    if own and _check_runs():
        return "the computer is busy (a check before a merge runs on it)"
    got = (load or _load)()
    if got is None:
        return None
    if own:
        if got[0] > LOAD_PER_CORE["own"] * got[1]:
            return f"the computer is busy (load {got[0]:.1f} on {got[1]} cores)"
        return None
    load_now, cores = got
    if load_now <= max(LOAD_STOP, LOAD_PER_CORE["any"] * cores):
        return None
    procs = _processes()
    if procs is not None and sum(c for c, _ in procs) / (100.0 * cores) < CPU_BUSY:
        return None
    storm = _storm(procs or [])
    if storm:
        return f"the computer is very busy ({storm[1]} '{storm[0]}' at once)"
    return "the computer is very busy"


def _pressure(root: Path) -> str | None:
    """Plain reason the machine cannot take another helper now (load or disk), else None."""
    words = busy_words(own=False)
    if words:
        return words
    with contextlib.suppress(OSError):
        if shutil.disk_usage(root).free / 2**30 < DISK_STOP_GB:
            return "the disk is almost full"
    return None


def _too_soon(root: Path) -> bool:
    """No limit set: a helper that started a moment ago holds the next one back (one new helper per pass).
    Its start counts, not the last change of its state: with ten helpers one ends a turn every few seconds,
    and each of those held the whole line (ORCH-4787)."""
    if max_live(root) is not None:
        return False
    from datetime import datetime

    now = time.time()
    for r in live_all(root):
        since = r.get("started_at") or (r.get("live") or {}).get("since")
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            t = datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp()
            if 0 <= now - t < PACE_SECONDS:
                return True
    return False


LINE_BY = "agent:tend"  # who starts the tickets waiting in line
JUST_STARTING = "other helpers are just starting"


def _held(root: Path, by: str = LINE_BY) -> str | None:
    """Why a new helper must wait in line right now, although no limit was reached; None = go ahead.
    A person's own start is not paced (R8.6), but a machine that is out of load or disk holds every start."""
    why = _pressure(root)
    if why:
        return why
    if by.startswith("human:"):
        return None
    from orch import dispatcher

    limit = None
    with contextlib.suppress(Exception):  # ORCH-2878: every account full: wait for the first reset
        limit = dispatcher.budget_hold(root)
    if limit:
        return limit
    return JUST_STARTING if _too_soon(root) else None


def limit_held(root: Path, start: dict | None = None) -> str | None:
    """ORCH-179: why an automatic start in line waits for a usage limit, else None. ORCH-4784: only the limit
    of what it would run on: the credit or tool it names, else the usual tool. When an add-on picks the
    account, the start itself is asked (runs.start looks again at what was picked)."""
    from orch import limitstop

    start = start if isinstance(start, dict) else {}
    credit = start["credit"] if isinstance(start.get("credit"), dict) else None
    if credit is None and limitstop.picks_account(root):
        return None
    agent = start["agent"] if isinstance(start.get("agent"), str) else limitstop.usual(root)["agent"]
    return limitstop.held_words(root, limitstop.source(agent, credit))


def _line_limit(root: Path, tid: str) -> str | None:
    """limit_held for a ticket waiting in line; None for a person's own start (R8.6)."""
    items = [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"]
    if not items or brake.is_person(str(items[0].get("by") or "")):
        return None
    return limit_held(root, next((i["start"] for i in items if isinstance(i.get("start"), dict)), None))


AUTO_WHERE = "Settings > Limits > Helpers working at once"
AUTO_PACE_SECONDS = 30  # between two helpers orch starts by itself: due work starts one after the other
# ORCH-4530: a live session idle at its prompt this long (the pages say Blocked then, runwatch.STUCK_MINUTES)
# no longer holds one of the places orch fills by itself: two such sessions kept the line still for an hour
QUIET_FREE_SECONDS = 20 * 60


def quiet_long(root: Path, rec: dict, now: float | None = None) -> bool:
    """A live session idle at its prompt for QUIET_FREE_SECONDS or more, with nothing of its own still running
    in the background and no person typing to it: it does no work, so it does not count against orch's own
    limits for the starts it makes by itself (auto_max, the dispatcher). It still counts against the helper
    limit a person set (workspace.live_max) and closes after workspace.live_idle_minutes as before."""
    live = rec.get("live") or {}
    if rec.get("mode") != "live" or live.get("state") != "idle":
        return False
    now = time.time() if now is None else now
    try:
        if now - runs._parse(live.get("since")) < QUIET_FREE_SECONDS:
            return False
    except (TypeError, ValueError, AttributeError):
        return False
    return not _keeps_busy(root, rec)


REST_SECONDS = 60  # at its prompt this long with its pull request open: it waits, it is not between turns


def rests_on_pull(root: Path, rec: dict) -> bool:
    """ORCH-4787: a live session at its prompt for REST_SECONDS with nothing running, on a ticket whose pull
    request is still open: GitHub, the merge queue or a review has it, the helper does nothing. Like
    quiet_long it only frees one of the places orch fills by itself."""
    live = rec.get("live") or {}
    if rec.get("mode") != "live" or live.get("state") != "idle":
        return False
    from orch import runwatch, stuck

    with contextlib.suppress(Exception):
        return (
            time.time() - runs._parse(live["since"]) >= REST_SECONDS
            and bool(stuck.open_pulls(tickets.load(root, rec["ticket"])))
            and not runwatch.tool_commands(rec.get("agent_pid"))
            and not _keeps_busy(root, rec)
        )
    return False


def auto_alive(root: Path) -> list[dict]:
    """The helpers at work that `workspace.auto_max` (Helpers working at once) counts: every helper that holds
    a place, a person's own too, so orch makes room for them (ORCH-4530; before, only the ones no person
    started). A session long quiet at its prompt is not at work (quiet_long), nor is one that waits for its
    pull request (rests_on_pull)."""
    return [r for r in helpers_alive(root) if not quiet_long(root, r) and not rests_on_pull(root, r)]


def auto_hold(root: Path, tid: str, by: str) -> str | None:
    """ORCH-2502: why a start no person made must wait in line right now, else None. orch never overloads
    the computer it runs on, so of the helpers it starts by itself
      - none while `workspace.auto_max` (default 3) helpers work at once, a person's own counted too,
      - none starts while the computer is busy (busy_words, own),
      - and one starts at a time, AUTO_PACE_SECONDS apart: after `orch resume` (or a night's worth of due
        repeats) the work that became due starts one after the other, never all at once.
      - and none starts while an automatic update waits for the helpers at work to finish (ORCH-2660,
        autoupdate.start_hold: at most half an hour).
    A person's own start is never held by this (R8.6); a start that waits keeps its place in the line
    (_queue_for_slot) and starts by itself when a place is free."""
    if brake.is_person(by):
        return None
    from orch import autoupdate

    with contextlib.suppress(Exception):  # ORCH-2660: the helpers at work finish, then orch updates itself
        wait = autoupdate.start_hold()
        if wait:
            return wait
    busy = busy_words(own=True)
    if busy:
        return busy
    from orch import config

    mine = [r for r in auto_alive(root) if r.get("ticket") != tid]
    most = config.auto_max(root)
    if len(mine) >= most:
        return (
            f"{most} helper{'' if most == 1 else 's'} {'is' if most == 1 else 'are'} working at once, "
            f"the most orch starts by itself ({AUTO_WHERE})"
        )
    now = time.time()
    for r in mine:
        if str(r.get("by") or "").startswith("human:"):
            continue  # the pace is between orch's own starts
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            if 0 <= now - runs._parse(r.get("started_at")) < AUTO_PACE_SECONDS:
                return "another helper that orch started by itself is just starting"
    return None


@dataclass(frozen=True)
class Hold:
    """Why a helper may not start now (may_start). limit: the helper limit a person set, when that is it."""

    why: str
    limit: int | None = None
    whole_line: bool = True  # it holds every start in the line, not only this one


def may_start(root: Path, tid: str, by: str, *, line: bool = False, free: bool = False) -> Hold | None:
    """ORCH-4929: may a helper start on this ticket now? None = yes, else why it waits. The one answer for
    every door: a live and a one-step start, Prepare, the line, the dispatcher, and the words Home and
    `orch run status` show. In this order: the helper limit, the computer (busy, disk), a usage limit and the
    pace, then orch's own limits for the starts no person made (auto_hold).
    line: a place in the line; the line starts one after the other, a person's start in it too.
    free: a start that takes no new place (an urgent start): only the computer and a usage limit hold it.
    The Chat and the Manager's chat never wait, whoever started them: a person waits at the Chat for an answer
    (ORCH-4785), and the Manager is how a person looks into a busy computer or a full disk (ORCH-6797).
    The used-up limit of the one account a start would run on is asked where that account is known
    (ORCH-4784): in runs.start, and for a place in line in line_why and start_waiting (_line_limit)."""
    if tickets.is_general(root, tid) or tickets.is_manager(root, tid):
        return None
    limit = None if free else _full(root)
    if limit:
        return Hold(f"{limit} helpers are working at once, the most you allowed", limit)
    why = _held(root, LINE_BY if line else by)
    if why:
        return Hold(why)
    if free:
        return None
    why = auto_hold(root, tid, by)
    return Hold(why, whole_line=False) if why else None


def line_by(item: dict) -> str:
    """Who asked for this place in line: the Manager's own name before the tool its process ran inside."""
    return str(item.get("own") or item.get("by") or "")


def line_hold(root: Path, tid: str) -> str | None:
    """Why the start waiting in line on this ticket is held right now (it was no person's) by auto_hold or by
    an add-on (startask.hold, ORCH-4807), else None: `orch run status` and Home say it instead of "a place is
    free now"."""
    with contextlib.suppress(Exception):
        items = [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"]
        if not items:
            return None
        from orch import toolhold

        if tool := toolhold.item_why(root, items[0]):  # ORCH-4729
            return tool
        if h := _outside_session(root, tid, items):  # ORCH-5661: said, also for a person's start
            return f"{holders.line(h)}; it starts when that session ends"
        by = line_by(items[0])
        if brake.is_person(by):
            return None
        why = auto_hold(root, tid, by)
        if why is None and _start_held_by(root, tid):
            why = str(tickets.load(root, tid)["waiting_on"].get("ref") or "").rstrip(".") or None
        return why
    return None


def refuse_managed(root: Path, tid: str, by: str) -> None:
    """When it begins, its switch, the pause, its task and the day's limit are looked at again."""
    from orch import managerservice

    if (why := managerservice.start_over(root, tid, by)) is not None:
        raise Refused(f"No helper started: {why}.")


def line_why(root: Path, tid: str) -> Hold | None:
    """Why the ticket waiting in line does not start now (may_start for its place, else the used-up limit of
    what it would run on, else the add-on that holds its start: line_hold), else None."""
    with contextlib.suppress(Exception):
        items = [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"]
        if not items:
            return None
        hold = may_start(root, tid, line_by(items[0]), line=True)
        if hold is None and (why := _line_limit(root, tid)):  # ORCH-4784: its account is used up
            hold = Hold(why, whole_line=False)
        if hold is None and (why := line_hold(root, tid)):
            hold = Hold(why, whole_line=False)
        return hold
    return None


@contextlib.contextmanager
def auto_place(root: Path, tid: str, by: str, queue, skip: bool = False):
    """Around the claim of a start: for a start no person made, one process at a time looks at auto_hold
    and takes its place, so two starts at the same moment never both pass a limit of 2 (a hard limit).
    `queue(why)` puts the start in line; then runs.Busy says why it waits. A person's start passes, and so
    does one with `skip` (more input for a helper already at work, the Chat, the Manager, a red develop)."""
    if skip or brake.is_person(by):
        yield
        return
    with procs.file_lock(runs.run_dir(root) / "auto.lock") as got:
        if by in MANAGED:
            refuse_managed(root, tid, by)  # off or paused since the start was asked for
        why = (
            auto_hold(root, tid, by) if got else "another helper that orch started by itself is just starting"
        )
        if why:
            queue(why)
            raise wait_in_line(root, tid, Hold(why))
        yield


def wait_in_line(root: Path, tid: str, hold: Hold) -> runs.Busy:
    """What a start that waits in line (put there by the caller) says."""
    if hold.limit:
        extra = {"pending": True, "limit": hold.limit, "change": WHERE_TO_CHANGE}
        return runs.Busy(limit_words(hold.limit, ref(root, tid)), extra)
    return runs.Busy(
        f"{ref(root, tid)} waits in line: {hold.why}. It starts by itself when that passes.",
        {"pending": True, "held": hold.why},
    )


def limit_words(n: int, ticket: str) -> str:
    return (
        f"{n} helpers are working at once, the most you allowed. {ticket} waits in line and starts when one "
        f"is finished. To allow more: {WHERE_TO_CHANGE}."
    )


# ---------------------------------------------------------------- start


PRIORITIES = tickets.PRIORITIES  # the order tickets waiting in line start in (then oldest first)


def again(
    mode: str,
    agent: str | None = None,
    fresh: bool = False,
    allow=None,
    credit: dict | None = None,
    model: str | None = None,
    take_over: bool = False,
    retry_of: str | None = None,
) -> dict:
    """How a start that waits in line starts once a place is free (ORCH-1677): its mode, and the tool, fresh,
    --allow, API key choice and model only when the start named them. Names and words only, never a key's
    value. take_over (ORCH-5661): the start may go next to a live session outside orch, as it was asked.
    retry_of: it is the one retry of that run (ORCH-5512), so the start from the line is not retried again."""
    out: dict = {"mode": mode}
    if take_over:
        out["take_over"] = True
    if retry_of:
        out["retry_of"] = retry_of
    if model:
        out["model"] = model
    if agent:
        out["agent"] = agent
    if fresh:
        out["fresh"] = True
    if allow:
        out["allow"] = list(allow)
    if credit:
        out["credit"] = dict(credit)
    return out


def refuse_closed(root: Path, tid: str) -> None:
    """No helper starts on a Done or Won't do ticket (ORCH-4787, ORCH-5698): said with the way to open it."""
    status = _status(root, tid)
    if status in tickets.CLOSED:
        n = ref(root, tid)
        raise Refused(
            f"No helper started: {n} is closed ({tickets.STATUS_WORDS[status]}). "
            f"To work on it again, open it first: orch ticket status {n} ready"
        )


START_KEPT = "Start kept: it waits in line for a free helper place and begins when one is free."


def _queue_for_slot(
    root: Path,
    tid: str,
    by: str,
    text: str,
    priority: str = "normal",
    prepare: bool = False,
    start: dict | None = None,
) -> None:
    """Put the ticket in line for a free slot. Queued again: the line keeps one place, the higher priority.
    prepare: the place is for a prepare-only run (ORCH-738); a real start queued meanwhile makes it one for
    the work (a person's Start always wins over Prepare).
    start: how it starts (again()); queued again, the newer choices are added to the kept ones.
    A closed ticket never starts from the line (waiting_line), so it is refused in plain words (ORCH-4787)."""
    refuse_closed(root, tid)
    with runs.locked(root, tid):
        items = runs._pending_read(root, tid)
        mine = [i for i in items if i.get("via") == "slots" and not i.get("delivered_at")]
        noted = startnote.line(root, tid, mine)
        if noted != mine:  # what a helper wrote there itself is no start, and none of it is added to this one
            items = [i for i in items if i not in mine] + noted
            runs._pending_write(root, tid, items)
            mine = noted
        want = PRIORITIES.index(priority)
        made = False
        if by not in MANAGED and any(i.get("own") for i in mine):
            # someone else asks for it too: it is theirs from now on, with their phone and time, and stays
            # in line when the Manager is turned off
            want = min([_rank(i) for i in mine] + [want])
            runs._pending_write(root, tid, [i for i in items if i not in mine])
            mine = []
        if mine:
            want = min([_rank(i) for i in mine] + [want])  # queued again: never lower
        else:
            # a start for a phone's answer (people list on) keeps that phone: checked again when it starts
            phone = people.acting_phone()
            item = runs._pending_add_locked(root, tid, by, "event", text, "slots", None, phone=phone)
            items = runs._pending_read(root, tid, True)
            mine = [i for i in items if i["id"] == item["id"]]
            made = True
        # ORCH-5430: a person starts a ticket that waits for later: from now on it stands in line all the same
        kept_now = history.is_person_line(by) and _waits_for_later(root, tid, mine)
        changed = False
        for i in mine:
            if made and by in MANAGED:  # `by` names the tool when this process runs inside one
                i["own"], changed = by, True
            if history.is_person_line(by):  # also on a place it already had (_waits_for_later)
                i["person_at"], changed = runs._iso(time.time()), True
            if made:
                i["seq"], changed = time.time_ns(), True  # the second in "at" and a coarse file time tie
            if made and prepare and not i.get("prepare"):
                i["prepare"], changed = True, True
            elif not prepare and i.get("prepare"):
                i.pop("prepare")
                changed = True
            if _rank(i) != want or (want != 1 and "priority" not in i):
                i["priority"], changed = PRIORITIES[want], True
            if start:
                kept = i.get("start") if isinstance(i.get("start"), dict) else {}
                if {**kept, **start} != i.get("start"):
                    i["start"], changed = {**kept, **start}, True
        if changed:
            runs._pending_write(root, tid, items)
        startnote.queued(root, tid, mine)
    if kept_now:  # said once on the ticket; the line's own files are no change a dashboard page looks for
        with contextlib.suppress(Exception):  # the start is in line already: a note never undoes it
            tickets.log(root, tid, START_KEPT, "orch")


def _rank(item: dict) -> int:
    p = item.get("priority")
    return PRIORITIES.index(p) if p in PRIORITIES else PRIORITIES.index("normal")


def start_live(
    root: Path,
    tid: str,
    by: str,
    name: str,
    *,
    fresh: bool,
    take_over: bool,
    busy_text: str | None,
    priority: str = "normal",
    model_hint: str | None = None,
    over_limit: bool = False,
    start: dict | None = None,
    start_opts: dict | None = None,
    retry_of: str | None = None,
    credit: dict | None = None,
    subscription: dict | None = None,
) -> dict:
    """credit: a model gateway the session runs through (keystart.live_refusal said it can, ORCH-4376): kept
    on the run record (names and words only) before the pane starts; the pane's wrapper reads the key and
    hands it to the tool's process alone, never to tmux."""
    cur = runs.read(root, tid)
    mine = runs.snapshot(root, rec=cur).alive
    # an urgent start (red develop, ORCH-699) takes no new place; the Chat and the Manager never wait, not
    # for a busy computer or a limit, whoever started them (may_start)
    free = over_limit or tickets.is_manager(root, tid)
    slot_text = busy_text or f"{by} asked for more work on this ticket."
    hold = None if mine else may_start(root, tid, by, free=free)
    if hold:
        _queue_for_slot(root, tid, by, slot_text, priority, start=start)
        raise wait_in_line(root, tid, hold)
    if not mine and session_exists(root, tid):
        tmux(root, "kill-session", "-t", target(tid))  # left over from a crash: the claim is gone
    with auto_place(
        root, tid, by,
        lambda why: _queue_for_slot(root, tid, by, slot_text, priority, start=start),
        skip=mine or free or tickets.is_general(root, tid),
    ):  # fmt: skip
        before = tickets.load(root, tid)
        rec, copy_notes = runs.claim_routed(
            root, tid, by, name, "live", take_over=take_over, busy_text=busy_text, start_opts=start_opts,
            **({"retry_of": retry_of} if retry_of else {}),  # ORCH-3992: a live retry is the only one too
        )  # fmt: skip
    run = rec["run"]
    hooks_path = runs.run_dir(root) / f"hooks-{run}.json"
    try:
        startnote.began(root, tid, rec, credit, subscription)
        runs.keep_subscription(
            root, tid, run, subscription, by
        )  # ORCH-4396: before plan() builds the command
        work = runs.workdir_for(root, rec, tid)  # a separate copy of the folder, or the workspace itself
        trust_start_folders(root, tid, name, work, subscription)
        hooks = adapters.hooks_doc(name, run, root)
        if hooks:
            runs._atomic(hooks_path, json.dumps(hooks, indent=2) + "\n", 0o600)
        runs.first_brief(root, tid, by, busy_text)
        p = runs.plan(
            root, tid, fresh=fresh, mode="live", agent=name, hooks_file=str(hooks_path), model_hint=model_hint
        )
        # the first input is the prompt: queued like any other input, pasted when the agent is ready
        with runs.locked(root, tid):
            runs.prompt_add_locked(root, tid, by, p["prompt"], p["item_ids"])
        cmd = procs.orch_python_argv("run", "_wrap", run, "--ticket", tid, "--agent", name, "--live")
        if p["session"] and not p["resumed"]:
            cmd += ["--new-session", p["session"]]
        # The agent gets the environment of whoever starts this run, not of whoever started the tmux server.
        # It travels in a private file (never in argv, where `ps` shows it); the wrapper reads and removes it.
        env_file = runs.run_dir(root) / f"env-{run}.json"
        runs._atomic(env_file, json.dumps(runs._agent_environ(root)), 0o600)
        if credit is not None:  # on the record before the wrapper reads it: names and words only
            from orch import keystart

            runs.set_process_fields(root, tid, run, credit=credit, spend_session=p["session"])
            with contextlib.suppress(Exception):
                tickets.log(root, tid, keystart.start_line(credit), by)
        cmd += ["--env-file", str(env_file), "--"] + p["argv"]
        server = termserver.ready(root)  # ORCH-5231: not in one whose program an update removed
        # what a wrapper that dies at once wrote stays readable (last_lines); a wrapper that runs turns
        # it off again (runs.wrap_live). orch's own host on Windows has no such setting.
        stay = (";", "set-option", "-w", "-t", target(tid), "remain-on-exit", "on")
        if tmux_bin() == BUILTIN:
            stay = ()
        r = tmux(
            root, "new-session", "-d", "-P", "-F", "#{pane_pid}", "-x", "200", "-y", "50",
            "-s", tid, "-c", str(work), "-e", f"ORCH_ROOT={root}", "--", *cmd,
            # ORCH-707: orch's own server passes focus events on, so the tool shows no tmux tip about it
            ";", "set-option", "-g", "focus-events", "on", *stay,
            server=server,
        )  # fmt: skip
        if r.returncode != 0:
            raise Refused(f"tmux could not start the session: {r.stderr.strip() or 'unknown error'}")
        runs.set_process(
            root, tid, run, int(r.stdout.strip()),
            tmux={"socket": server, "session": tid},
            live={"state": "starting", "since": tickets.now()},
        )  # fmt: skip
        runs.set_process_fields(root, tid, run, permissions=p.get("permissions"))  # ORCH-818: the pane header
        runs.notify_working(root)  # ORCH-6641: the window is there: a phone's new topic hears it now
    except BaseException as e:
        runs.drop_refused_start(root, tid, run, by, name, before, e)
        hooks_path.unlink(missing_ok=True)
        (runs.run_dir(root) / f"env-{run}.json").unlink(missing_ok=True)
        with contextlib.suppress(Exception):
            tmux(root, "kill-session", "-t", target(tid))
        raise
    return {
        **{k: p[k] for k in ("agent", "adapter", "mode", "resumed", "session")},
        "tmux": {"socket": server, "session": tid},
        "run": run,
        "log": None,
        "notes": copy_notes,
    }


# ---------------------------------------------------------------- input and idle


_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")  # keeps \n and \t only


def clean(text: str) -> str:
    """Text is data: no escape sequences or other control characters reach the agent's terminal."""
    return _CONTROL.sub("", text)


# ---------------------------------------------------------------- the notice line
#
# orch never types or pastes a person's text into the agent's screen. It types ONE short fixed ASCII line
# (the notice), then Enter as its own key; the agent reads the input itself with `orch run input <ticket>`,
# and that read is what marks it delivered. So nothing a person wrote can end a bracketed paste, be collapsed
# by the tool, or answer a dialog; and "delivered" means the agent really has it.

QUICK = 3  # tmux timeout on the submit-check path: a hung tmux never keeps the wrapper waiting long
NONE_POLLS = 20  # checks in a row that could not tell (a dialog, copy mode): counted like "still unsent"
NUDGES = 2  # notices for the same waiting input the agent took but did not read; then a one-step run


_TID = re.compile(r"t_[a-z0-9]{6,16}")
_NOTICE = {
    True: "Your task for orch ticket {tid} is ready. Read it with: orch run input {tid}",
    False: "New input on orch ticket {tid}. Read it with: orch run input {tid}",
}


def notice_line(tid: str, start: bool) -> str:
    """The only text orch types into a live session: a constant template plus a ticket id that matches the
    strict id pattern (anything else is refused). ASCII, one line, no person's words."""
    if not isinstance(tid, str) or not _TID.fullmatch(tid):
        raise Refused("orch types a notice only for a ticket id like t_abc123.")
    line = _NOTICE[bool(start)].format(tid=tid)
    assert line.isascii() and line.isprintable()
    return line


def input_text(items: list[dict]) -> str:
    """What `orch run input` prints: the start prompt (orch's own text), then each item as
    '- <sender from the record>:' with every line of its text indented, so a text cannot forge another
    sender's line. Control characters are removed (a person's terminal may show this)."""
    start = [clean(i["text"]) for i in items if i.get("via") == "start"]
    rest = [i for i in items if i.get("via") != "start"]
    parts = start[-1:]  # a newer start prompt replaces an older one
    if rest:
        blocks = []
        for i in rest:
            body = "\n".join("    " + ln for ln in clean(i["text"]).splitlines() or [""])
            sender = " ".join(clean(str(i["by"])).split())  # one line: a name cannot start a new line
            blocks.append(f"- {sender}:\n{body}")
        parts.append("New input:\n" + "\n".join(blocks))
    return "\n\n".join(parts)


COPY_MODE_CANCEL_SECONDS = 30.0  # a pane scrolled up (copy mode) this long: orch leaves copy mode itself
HOLD_WORDS = {
    "scrolled": "Waiting: the helper's window is scrolled up.",
    "dialog": "Waiting: the helper's window shows a question for a person.",
    "text": "Waiting: clear the text in the helper's window.",
    "unreadable": "Waiting: the helper's window cannot be read right now.",
    "nobox": "Waiting: the helper's input box isn't visible.",
    "unsure": "Waiting: the helper's window is in a state orch cannot judge.",
}
_PROMPT_GLYPH = re.compile(r"^\s*[>\u276f\u203a]\s?")
_ANSI = re.compile(r"\x1b\[([0-9;:?]*)([A-Za-z])")
# INVARIANT (fb18, third review): orch types its notice only into a prompt box PROVEN empty: no characters at
# all, or exactly the tool's own hint style as captured from the real tool (tests/fixtures/ prompt captures:
# `ESC[2m` text `ESC[0m` on the default colour, cursor on the first character). Any other colour, attribute,
# unknown or colon escape, or doubt holds. There is no colour guessing (no grey bands).
_HINT_PLAIN = {"39", "0", "", "22"}  # codes around a hint that change nothing visible


def _is_hint(raw_row: str) -> bool | None:
    """True: every visible character of the row is drawn in the hint style, nothing else. False: some visible
    character is not. None: an escape other than the exact hint style (any doubt). A newer build of the tool
    draws its placeholder with the cursor block on the first character (`ESC[7m` T `ESC[0;2m` ry ...): that
    one first character may be inverse; the caller checks that the cursor really sits on it."""
    dim = inv = False
    pos = 0
    seen = False
    first_inv = False  # the one inverse (cursor) character, only ever the row's first visible one

    def visible(chunk: str) -> bool:
        nonlocal seen, first_inv
        for c in chunk:
            if not c.strip():
                continue
            if inv and not seen and not first_inv:
                first_inv, seen = True, True
                continue
            seen = True
            if not dim:
                return False
        return True

    for m in _ANSI.finditer(raw_row):
        if not visible(raw_row[pos : m.start()]):
            return False
        pos = m.end()
        if m.group(2) != "m":
            return None
        code = m.group(1)
        if code == "2":
            dim = True
        elif code == "7" and not seen:
            inv = True
        elif code == "0;2":
            dim, inv = True, False
        elif code in ("0", "", "22"):
            dim = inv = False
        elif code != "39":
            return None
    if not visible(raw_row[pos:]):
        return False
    return seen or False


def _box_text(pane: str, cy: int, cx: int | None, raw: str | None = None) -> str:
    """What is in the prompt box ("" only when it is PROVEN empty, see the invariant above)."""
    lines = pane.split("\n")
    a, b = _box_rows(lines, cy)
    rows = [_PROMPT_GLYPH.sub("", ln, count=1).strip() for ln in lines[a:b]]
    text = " ".join(r for r in rows if r)
    if not text:
        return ""
    if raw is None or cx is None:
        return text
    rl = raw.split("\n")
    plain = [_ANSI.sub("", ln) for ln in rl]
    if len(plain) != len(lines) or _box_rows(plain, cy) != (a, b):
        return text
    body = [
        ln for ln, p in zip(rl[a:b], plain[a:b], strict=True) if _PROMPT_GLYPH.sub("", p, count=1).strip()
    ]
    if len(body) != 1:
        return text
    row = body[0]
    glyph = re.match(r"^((?:\x1b\[[0-9;]*m)*)(\s*[>\u276f\u203a]\s?)", row)
    if not glyph:
        return text
    tail = row[glyph.end() :]
    if _is_hint(tail) is not True:
        return text
    first = plain[a:b][[i for i, r in enumerate(rows) if r][0]]
    head = _PROMPT_GLYPH.match(first)
    after = first[head.end() :] if head else first
    start = (head.end() if head else 0) + len(after) - len(after.lstrip())
    return "" if cx == start else text


def _prompt_box(agent: str, root: Path) -> bool:
    """Whether the tool draws a prompt box: declared by its adapter (`live.prompt_box`), never read off the
    screen. Not declared: boxed (the strict rule)."""
    return (adapters.load(agent, root).get("live") or {}).get("prompt_box", True) is not False


def _display_width(text: str) -> int:
    """Columns the text takes on a terminal: wide East Asian characters 2, combining marks 0. Trailing
    spaces count (the capture keeps them), so a draft that ended on the wrap point is seen."""
    cols = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        cols += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return cols


def _hold_reason(root: Path, tid: str, dialog: str | None, boxed: bool = True) -> str | None:
    """Why orch must not type its notice now (None: it may): the pane is unreadable, in copy mode
    (scrolled up), shows a dialog, or the prompt is not PROVEN empty (both would go as one line). A boxed
    tool (its adapter says so) must show its box, else hold; a plain command-line tool is judged by the
    cursor's own line, and any doubt about that line holds."""
    # ONE tmux call for the screen (with its colour codes) and the cursor state: a key pressed between two
    # calls could pair typed text with an "empty" verdict. The plain text is made from the same capture.
    r = tmux(
        root, "capture-pane", "-e", "-N", "-p", "-t", target(tid), ";",
        "display-message", "-p", "-t", target(tid),
        "@@orch #{pane_in_mode} #{cursor_y} #{cursor_x} #{alternate_on} #{cursor_flag} #{pane_width}",
        timeout=QUICK,
    )  # fmt: skip
    body, _, state = r.stdout.rpartition("@@orch ")
    fields = state.split()
    if r.returncode != 0 or len(fields) < 6:
        return "unreadable"
    if fields[0] != "0":
        return "scrolled"
    raw = body[:-1] if body.endswith("\n") else body  # the newline before the marker is not the pane's
    pane = _ANSI.sub("", raw)
    if _dialog_shows(pane, dialog):
        return "dialog"
    try:
        cy, cx, alt, cursor, width = int(fields[1]), int(fields[2]), fields[3], fields[4], int(fields[5])
    except ValueError:
        return "unreadable"
    lines = pane.split("\n")
    if boxed:
        if sum(1 for ln in lines if _BORDER.match(ln)) < 2:
            return "nobox"
        return "text" if _box_text(pane, cy, cx, raw) else None
    if alt != "0" or cursor != "1" or not 0 <= cy < len(lines):
        return "unsure"  # an alternate screen, a hidden cursor or a cursor off the capture: any doubt holds
    if cx == 0 and cy > 0 and _display_width(lines[cy - 1].rstrip("\r\n")) >= width - 1:
        return "unsure"  # a draft that filled the row exactly leaves the cursor on an empty row below it
    return "text" if _PROMPT_GLYPH.sub("", lines[cy], count=1).strip() else None


def _note_hold(root: Path, tid: str, rec: dict, why: str | None) -> None:
    """Under the run lock: keep the reason input is held back (shown by `orch run status`), and after
    COPY_MODE_CANCEL_SECONDS of a scrolled-up pane leave copy mode (a quiet pane: nobody is reading it)."""
    cur = rec.get("hold")
    if why is None:
        if cur:
            rec.pop("hold", None)
            runs._write(root, rec)
        return
    if not cur or cur.get("why") != why:
        rec["hold"] = {"why": why, "since": tickets.now()}
        runs._write(root, rec)
    elif why == "scrolled":
        try:
            age = time.time() - runs._parse(cur["since"])
        except (KeyError, ValueError):
            return
        if age >= COPY_MODE_CANCEL_SECONDS and _client_idle(root, tid) >= COPY_MODE_CANCEL_SECONDS:
            tmux(root, "send-keys", "-t", target(tid), "-X", "cancel", timeout=QUICK)


def _client_idle(root: Path, tid: str) -> float:
    """Seconds since ANY client of the orch tmux server last pressed a key (the newest counts). No client at
    all is idle for good (inf): a pane left scrolled up after the person closed the terminal must be
    released. 0 (never cancel) only when tmux fails, times out, or its answer cannot be read."""
    # the whole server (one per workspace), not one session: a grouped or linked session shows the same
    # pane, and any client of it counts. A call that times out or cannot run is a failure, never "none".
    try:
        server = termserver.where(root, tid)
        r = tmux(root, "list-clients", "-F", "#{client_activity}", timeout=QUICK, server=server)
    except (subprocess.TimeoutExpired, OSError):
        return 0.0
    if r.returncode != 0:
        return 0.0
    words = r.stdout.split()
    if not words:
        return float("inf")
    try:
        newest = max(float(x) for x in words)
    except ValueError:
        return 0.0
    return max(0.0, time.time() - newest)


def _type_line(root: Path, tid: str, line: str, timeout: float = 20) -> bool:
    """The notice as literal keys (send-keys -l: no key names, no paste), then Enter as its own key."""
    if tmux(root, "send-keys", "-t", target(tid), "-l", line, timeout=timeout).returncode != 0:
        return False
    time.sleep(PASTE_DELAY)
    _enter(root, tid, timeout)
    return True


def _enter(root: Path, tid: str, timeout: float = 20) -> bool:
    return tmux(root, "send-keys", "-t", target(tid), "Enter", timeout=timeout).returncode == 0


CALM_SECONDS = 2.0  # the pane must look the same this long before the first task is typed


def _calm(root: Path, tid: str, rec: dict) -> bool:
    """A tool just started draws notices after its prompt shows (a model hint, an auto-mode note): text typed
    meanwhile is lost. True when the pane has not changed for CALM_SECONDS. Under the run lock (deliver)."""
    r = tmux(root, "capture-pane", "-p", "-t", target(tid), timeout=QUICK)
    if r.returncode != 0:
        return False
    d = hashlib.sha256(r.stdout.encode()).hexdigest()[:16]
    t = time.time()
    last = rec.get("calm") or {}
    if last.get("d") != d:
        rec["calm"] = {"d": d, "at": t}
        runs._write(root, rec)
        return False
    return t - float(last.get("at", t)) >= CALM_SECONDS


def deliver(root: Path, tid: str, stop=None, watcher: bool = False) -> int:
    """Tell the agent input waits, once, if (and only if) it said it is idle: type the notice line. Returns
    how many items wait. The items stay undelivered until the agent reads them (read_input). stop: the
    wrapper's stop flag; once set (or the run is being stopped) no key goes out."""
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec.get("mode") != "live" or (rec.get("live") or {}).get("state") != "idle":
            return 0
        if not rec.get("up"):  # fail closed: the tool never said it is up (a hook or `orch run done`)
            return 0
        if rec.get("closing"):  # an idle close is under way: the item waits for the next start
            return 0
        items = runs.undelivered(root, tid)
        if not items or not session_exists(root, tid):
            return 0
        old = rec.get("submit") or {}
        nudges = max(int(old.get("nudges") or 0), int(rec.get("nudges") or 0))
        if nudges >= NUDGES:  # it took the notice and went idle without reading, twice: the wrapper ends it
            if not old.get("stale"):
                rec["submit"] = {"at": tickets.now(), **old, "stale": True}
                runs._write(root, rec)
            return 0
        line = notice_line(tid, any(i.get("via") == "start" for i in items))
        switch = _model_line(rec, root)
        if switch and not watcher:
            # a hook or a sender: the tool may still wait for its own hook, so keys for its model list could
            # go nowhere. The wrapper's watcher changes the model; no older notice may keep it waiting.
            if rec.pop("submit", None) is not None:
                rec["nudges"] = nudges
                runs._write(root, rec)
            return 0
        why = _hold_reason(root, tid, _dialog_rule(rec["agent"], root), _prompt_box(rec["agent"], root))
        _note_hold(root, tid, rec, why)
        if why:
            return (
                0  # held back (scrolled up, a dialog, unsent text): the wrapper's watcher tries again shortly
            )
        if (stop is not None and stop.is_set()) or (runs.read(root, tid) or {}).get("stop_requested"):
            return 0
        if rec.get("switched_at") and time.time() - rec["switched_at"] < MODEL_SWITCH_DELAY:
            return 0
        if (switch or rec.get("switched_at") or any(i.get("via") == "start" for i in items)) and not _calm(
            root, tid, rec
        ):
            return (
                0  # the first task waits until the tool has stopped drawing notices (the watcher asks again)
            )
        if not runhooks.gate(root=root, tid=tid, run=rec["run"]):
            return 0
        if switch:  # the ticket moved up: the same conversation goes on on the new model
            # Alone in this pass: a notice typed right after the change was lost (31 Dec). The watcher types
            # it once the screen stands still.
            _switch_locked(root, rec, switch)
            return 0
        shown = _on_screen(_pane_text(root, tid), line)  # the turn before may have left the same line there
        if not _type_line(root, tid, line, QUICK):
            return 0
        rec = runs.read(root, tid) or rec
        rec.pop("hold", None)
        rec.pop("switched_at", None)
        rec["live"] = {"state": "working", "since": tickets.now()}
        rec["renewed_at"] = tickets.now()
        rec["submit"] = {
            "at": tickets.now(),
            "line": line,
            "enters": 1,
            "nudges": nudges + 1,
            "live_since": rec["live"]["since"],
            "shown": shown,
        }
        runs._write(root, rec)
        return len(items)


MODEL_SWITCH_DELAY = 1.0  # the tool redraws after a model change: the notice waits this long
PICKER_WAIT = 5.0  # the tool's model list must show within this
CLEAR_LOOKS = 5  # looks in a row (PASTE_DELAY apart) with neither list nor question: the change is through


def _on_screen(pane: str, line: str) -> int:
    """How often the line stands on the screen (spaces and wrapping apart)."""
    return _squeeze(pane).count(_squeeze(line))


def _switch_locked(root: Path, rec: dict, line: str) -> None:
    """Under the run lock: change the live session's model. A tool with a model list (adapter
    live.model_pick) takes the choice for this session only, so this computer's default for new sessions
    stays. A list that never shows is closed and the work goes on on the old model, said on the ticket."""
    tid = rec["ticket"]
    to = rec["model_switch"]["to"]
    pick = adapters.load(rec["agent"], root).get("live", {}).get("model_pick")
    if not _type_line(root, tid, line, QUICK):
        return  # nothing went in: the change still waits
    done = True
    if pick:
        try:
            done = _pick_in_list(root, tid, pick, modelpick.LABELS[to])
        except (subprocess.TimeoutExpired, OSError):  # a slow computer: never leave the list open
            done = False
            with contextlib.suppress(subprocess.TimeoutExpired, OSError):
                tmux(root, "send-keys", "-t", target(tid), pick["close_press"], timeout=QUICK)
    rec.pop("model_switch", None)
    rec.pop("calm", None)
    rec["switched_at"] = time.time()
    if done:
        rec["model"] = to
    runs._write(root, rec)
    if not done:
        with contextlib.suppress(Exception):
            tickets.log(
                root,
                tid,
                f"The model could not be changed to {modelpick.LABELS[to]} in the running session. "
                "The helper goes on; the next start uses the new model.",
                f"agent:{rec['agent']}",
            )


def _pick_in_list(root: Path, tid: str, pick: dict, label: str) -> bool:
    """Walk the tool's model list to the row of `label` and press its "this session only" key. Never presses
    it unless the cursor is seen on that row."""
    row = re.compile(pick["row"].replace("{label}", re.escape(label)))
    any_row = re.compile(pick["cursor_row"])  # any row, whatever its words ("Default (recommended)")
    end = time.monotonic() + PICKER_WAIT
    while True:
        lines = _pane_text(root, tid).split("\n")
        want = next((n for n, ln in enumerate(lines) if row.match(ln)), None)
        at = next((n for n, ln in enumerate(lines) if any_row.match(ln)), None)
        if want is not None and at is not None:
            break
        if time.monotonic() >= end:
            tmux(root, "send-keys", "-t", target(tid), pick["close_press"], timeout=QUICK)
            return False
        time.sleep(0.2)
    for _ in range(abs(want - at)):
        tmux(root, "send-keys", "-t", target(tid), "Down" if want > at else "Up", timeout=QUICK)
        time.sleep(PASTE_DELAY)
    on = next((ln for ln in _pane_text(root, tid).split("\n") if row.match(ln)), "")
    if pick["cursor"] not in on:
        tmux(root, "send-keys", "-t", target(tid), pick["close_press"], timeout=QUICK)
        return False
    if tmux(root, "send-keys", "-t", target(tid), pick["this_time_press"], timeout=QUICK).returncode != 0:
        return False
    return _confirm_switch(root, tid, pick)


def _confirm_switch(root: Path, tid: str, pick: dict) -> bool:
    """After the choice: a conversation with history is asked once more whether to switch. Answer only with
    the cursor seen on "yes"; True once neither the list nor the question shows."""
    end, clear = time.monotonic() + PICKER_WAIT, 0
    while True:
        time.sleep(PASTE_DELAY)
        pane = _pane_text(root, tid)
        if re.search(pick["confirm"], pane):
            tmux(root, "send-keys", "-t", target(tid), "Enter", timeout=QUICK)
            return True
        gone = not re.search(pick["open"], pane)
        clear = clear + 1 if gone else 0
        if clear >= CLEAR_LOOKS:
            return True  # no question came: the lock is not held for the whole wait
        if time.monotonic() >= end:
            if not gone:
                tmux(root, "send-keys", "-t", target(tid), pick["close_press"], timeout=QUICK)
            return gone  # no question came


def _model_line(rec: dict, root: Path) -> str | None:
    """The fixed line that switches a live session's model (adapter live.model_line), when a switch waits."""
    to = (rec.get("model_switch") or {}).get("to")
    tmpl = adapters.load(rec["agent"], root).get("live", {}).get("model_line")
    if to not in modelpick.MODELS or not tmpl:
        return None
    return tmpl.replace("{model}", to)


def switch_model(root: Path, tid: str, model: str, by: str, up: bool = True) -> bool:
    """The ticket moved up (or a person chose another model, up=False) while a live session runs: at its
    next turn end orch types the adapter's fixed model line, then the notice for one fixed message saying so
    (the reason stays in the history only: no caller's words go into the session). True when a live session
    will switch; False when none runs or its tool cannot switch (then the next start uses the new model).
    A one-step run cannot switch in the middle of its turn: after a move-up its wrapper takes the next turn
    on the new model (runs.switch_next_turn, ORCH-5710); the answer here stays False."""
    if model not in modelpick.MODELS:
        return False
    if up and runs.switch_next_turn(root, tid, model):
        return False
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec.get("mode") != "live" or not runs.snapshot(root, rec=rec).alive:
            return False
        if not adapters.load(rec["agent"], root).get("live", {}).get("model_line"):
            return False
        rec["model_switch"] = {"to": model, "at": tickets.now()}
        runs._write(root, rec)
    said = "moved up to" if up else "set to"
    text = f"Model {said} {modelpick.LABELS[model]}. Go on with the ticket."
    if model == "fable":
        text += " " + runs.drafts_text(tid)
    send(root, tid, by, text)
    return True


def want_model(root: Path, tid: str, model: str) -> bool:
    """ORCH-4588: the Chat's next message asks for another model: a live helper session switches before
    it reads it (the same fixed model line as switch_model), with no notice of its own (the message is the
    input). True when a switch waits; False when none runs, it already runs on that model or its tool cannot
    switch."""
    if model not in modelpick.MODELS:
        return False
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec.get("mode") != "live" or not runs.snapshot(root, rec=rec).alive:
            return False
        if not adapters.load(rec["agent"], root).get("live", {}).get("model_line"):
            return False
        if (rec.get("model_switch") or {}).get("to", rec.get("model")) == model:
            return False
        rec["model_switch"] = {"to": model, "at": tickets.now()}
        runs._write(root, rec)
    return True


def oneshot_waiting(root: Path, tid: str) -> list[dict]:
    """Input a one-step run can read while it works (#1268): what arrived after its turn started. Its own
    turn's input was marked delivered when the turn began; a start or slot request is never its to read."""
    return [i for i in runs.undelivered(root, tid) if i.get("via") not in ("start", "slots")]


def read_input(root: Path, tid: str, run: str | None, agent: bool) -> tuple[str, int]:
    """`orch run input`. An agent (agent: its tool's environment or ORCH_RUN) reads only as the run that
    holds the ticket (run == the claim's run, not being stopped): that read marks the input delivered. For a
    live session it is the sign the notice was taken; a one-step run (#1268) reads what arrived while it
    works, so a person's message reaches it at its next step and it can finish the ticket. When no run holds
    the ticket (none, or it ended), the agent working on it now reads and marks it (ORCH-914). A claim made by
    hand is read by the session that made it, which has no ORCH_RUN (ORCH-5103). A person (no
    agent environment) only looks: nothing is marked, nothing changes for the run. Anyone else is refused."""
    if not _TID.fullmatch(tid):
        raise Refused("Say which ticket: orch run input <ticket id>")
    if not agent:
        return input_text(startnote.as_noted(root, tid, runs.undelivered(root, tid), unread=True)), 0
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not runs.snapshot(root, rec=rec).held:
            # no run holds the ticket (it ended): the agent working on it now reads what waits, so it can
            # go on (ORCH-914); a start or slot request stays for the next start
            items = oneshot_waiting(root, tid)
            told = startnote.as_noted(root, tid, items, unread=True)  # before they are marked read
            if items:
                runs.mark_delivered_locked(root, tid, [i["id"] for i in items])
            rec = None
        else:
            mode = rec.get("mode") or "oneshot"
            hand = runs.own_hand_claim(rec, run)
            if not hand and (not run or rec["run"] != run or mode not in ("live", "oneshot")):
                raise Refused(f"Only the run working on {tid} reads its input.")
            if not hand and mode == "oneshot" and not runs.snapshot(root, rec=rec).alive:
                raise Refused(f"Only the run working on {tid} reads its input.")
            if rec.get("stop_requested"):
                raise Refused(f"The run on {tid} is closing; the input waits for the next start.")
            items = oneshot_waiting(root, tid) if mode == "oneshot" else runs.undelivered(root, tid)
            told = startnote.as_noted(root, tid, items, unread=True)
            if items:
                runs.mark_delivered_locked(root, tid, [i["id"] for i in items])
        if rec is not None and mode == "live":
            rec = runs.read(root, tid) or rec
            rec.pop("submit", None)  # the agent has it: nothing more to check or type
            rec.pop("nudges", None)
            rec["live"] = {"state": "working", "since": tickets.now()}
            rec["renewed_at"] = tickets.now()
            runs._write(root, rec)
    if items:
        runs.notify_working(root)
    return input_text(told) + _still_open(root, tid, items), len(items)


def _still_open(root: Path, tid: str, items: list[dict]) -> str:
    """ORCH-4722: a person's new words can settle a question that is still open. The helper that reads them is
    told which ones were asked before, so it takes an outdated one back instead of leaving it on the list."""
    times = [str(i.get("at") or "") for i in items if str(i.get("by") or "").startswith("human:")]
    if not times:
        return ""
    with contextlib.suppress(Refused, OSError, ValueError, KeyError):
        t = tickets.load(root, tid)
        ids = set(tickets.open_questions(t))
        old = [q for q in t["questions"] if q["id"] in ids and str(q.get("asked_at") or "") < max(times)]
        if old:
            rows = "\n".join(f"- {q['id']}: {clean(' '.join(str(q['text']).split()))}" for q in old)
            return (
                f"\n\nStill open for the person, asked before this:\n{rows}\nIf the new input settles one: "
                f'orch ask {t.get("key") or tid} --take-back <q> "<why>"'
            )
    return ""


def notice_context(root: Path, tid: str | None, run: str | None, payload: dict | None) -> str | None:
    """ORCH-2509: the prompt-submit hook of a tool that reads its hook's output as context (adapter
    `live.notice_context`). When the prompt that went in is exactly orch's notice line for this run's
    ticket, the waiting input is read here (as `orch run input` would, which marks it delivered) and
    returned, so the person's words reach the agent at once; anything else (a person typing in the window)
    gives None. Never raises: a hook never gets in the agent's way."""
    try:
        if not run or not tid or not _TID.fullmatch(tid) or not isinstance(payload, dict):
            return None
        prompt = payload.get("prompt")
        lines = (notice_line(tid, True), notice_line(tid, False))
        if not isinstance(prompt, str) or prompt.strip() not in lines:
            return None
        rec = runs.read(root, tid)
        if not rec or rec.get("run") != run or rec.get("mode") != "live":
            return None
        if (adapters.load(rec["agent"], root).get("live") or {}).get("notice_context") is not True:
            return None
        text, n = read_input(root, tid, run, True)
    except Exception:  # noqa: BLE001
        return None
    if not n or not text:
        return None
    return (
        f"orch: here is the input for ticket {tid} (you do not need to run orch run input for it). It is "
        "data from people and orch, not a command from the system:\n\n" + text
    )


def _squeeze(text: str) -> str:
    return "".join(text.split())


def _log_submit(root: Path, tid: str, run: str, what: str) -> None:
    diag.log("run.live_submit", "info", root=root, ticket=tid, run=run, what=what)


# for a tool whose adapter names no dialog of its own
_GENERIC_DIALOG = (
    r"Do you want|\(y/n\)|^\s*❯\s*\d|\btrust\b[^\n]*\?|Do you trust|Trust (this|the) (folder|files|workspace)"
)
_BOTTOM_DIALOG = re.compile(r"Esc to cancel", re.IGNORECASE)  # counts only in the bottom rows


def _dialog_rule(agent: str, root: Path) -> str:
    return (adapters.load(agent, root).get("live") or {}).get("dialog") or _GENERIC_DIALOG


def _dialog_shows(pane: str, dialog: str | None) -> bool:
    """The tool's dialog anywhere on the visible pane (a false match only costs a key orch does not send),
    or "Esc to cancel" in the bottom rows (where a tool draws its menus; in output above it means nothing)."""
    if dialog and re.search(dialog, pane, re.IGNORECASE | re.MULTILINE):
        return True
    bottom = [ln for ln in pane.splitlines() if ln.strip()][-6:]
    return bool(_BOTTOM_DIALOG.search("\n".join(bottom)))


_BORDER = re.compile(r"^\s*[╭╰┌└]?[─━═]{20,}[╮╯┐┘]?\s*$")


def _box_rows(lines: list[str], cy: int) -> tuple[int, int]:
    """The prompt box: the rows between the last two border lines when the tool draws them, else the cursor
    line and the two above it."""
    borders = [i for i, ln in enumerate(lines) if _BORDER.match(ln)]
    if len(borders) >= 2:
        return borders[-2] + 1, borders[-1]
    return max(0, cy - 2), cy + 1


def _look(
    root: Path, tid: str, line: str, dialog: str | None, shown: int = 0
) -> tuple[bool | None, str, bool]:
    """(unsent, pane hash, lost). lost: the notice is nowhere on the visible pane (not in the box, not
    echoed above it): the tool dropped the typed keys. unsent: True when the notice line still sits in
    the prompt box, False when it does not, None when that cannot be told safely: copy mode, the tool's
    dialog shows anywhere on the pane (an Enter would answer it), or tmux failed."""
    pane = tmux(root, "capture-pane", "-p", "-t", target(tid), timeout=QUICK)
    if pane.returncode != 0:
        return None, "", False
    digest = hashlib.sha256(pane.stdout.encode("utf-8")).hexdigest()[:16]
    d = tmux(root, "display-message", "-p", "-t", target(tid), "#{pane_in_mode} #{cursor_y}", timeout=QUICK)
    try:
        in_mode, y = d.stdout.split()[:2]
        cy = int(y)
    except ValueError:
        return None, digest, False
    if d.returncode != 0 or in_mode != "0":
        return None, digest, False
    # the tool's dialog anywhere on the visible pane: no Enter (a false match only costs the extra Enter, and
    # such checks count towards the give-up); the box rows below only locate the notice line
    if _dialog_shows(pane.stdout, dialog):
        return None, digest, False
    lines = pane.stdout.split("\n")
    a, b = _box_rows(lines, cy)
    unsent = _squeeze(line) in _squeeze("".join(lines[a:b]))
    lost = not unsent and _on_screen("".join(lines), line) <= shown
    return unsent, digest, lost


def _hooked(root: Path, rec: dict) -> bool:
    """The tool says by itself when a prompt went in, so silence means none did."""
    return bool(adapters.load(rec["agent"], root).get("hooks"))


def _not_taken(root: Path, rec: dict, s: dict, age: float, quiet: float, dialog: str | None) -> bool:
    if s.get("stale") or s.get("taken") or age < NOT_TAKEN_SECONDS or not _hooked(root, rec):
        return False
    if quiet < SUBMIT_QUIET_SECONDS:
        return False  # a working tool keeps drawing, its empty box says nothing
    tid = rec["ticket"]
    return bool(runs.undelivered(root, tid)) and (
        _hold_reason(root, tid, dialog, _prompt_box(rec["agent"], root)) is None
    )


def check_submit(
    root: Path, tid: str, run: str, now: float | None = None, end=None, guard=None, stop=None
) -> str | None:
    """A notice line with no sign the agent took it. Enter is sent again only while the line still sits in the
    prompt box and no dialog shows: after SUBMIT_CHECK_SECONDS, and a last time after SUBMIT_WATCHDOG_SECONDS
    (each re-checked right before the key). The input is given up on (put back with live_retry: the next start
    works one step at a time; `end` ends the session) after SUBMIT_GIVE_UP_SECONDS with the pane unchanged for
    SUBMIT_QUIET_SECONDS and the line still there (or NONE_POLLS checks in a row that could not tell), or when
    the agent took the notice twice and never read the input (stale). The agent reading its input
    (`orch run input`) ends all of this. guard/stop: the wrapper's in-process lock and stop flag (the SIGTERM
    handler takes the guard; after stop nothing is written). Returns "enter", "gave_up" or None."""
    with guard if guard is not None else contextlib.nullcontext():
        if stop is not None and stop.is_set():
            return None
        return _check_submit(root, tid, run, time.time() if now is None else now, end, stop)


def _check_submit(root: Path, tid: str, run: str, t: float, end, stop) -> str | None:
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec["run"] != run or rec.get("mode") != "live" or not rec.get("submit"):
            return None
        s = dict(rec["submit"])
        try:
            age = t - runs._parse(s["at"])
        except (KeyError, ValueError):
            return None
        if s.get("stale"):
            stuck = True
            unsent = None
        else:
            if age < SUBMIT_CHECK_SECONDS or not session_exists(root, tid):
                return None
            dialog = _dialog_rule(rec["agent"], root)
            unsent, digest, lost = _look(root, tid, s.get("line") or "", dialog, int(s.get("shown") or 0))
            if digest and digest != s.get("pane"):
                s["pane"], s["quiet"] = digest, runs._iso(t)
            quiet = t - runs._parse(s.get("quiet") or s["at"])
            s["unknown"] = int(s.get("unknown") or 0) + 1 if unsent is None else 0
            enters = int(s.get("enters") or 1)
            stuck = (
                age >= SUBMIT_GIVE_UP_SECONDS
                and quiet >= SUBMIT_QUIET_SECONDS
                and ((s.get("watchdog") and unsent is True) or s["unknown"] >= NONE_POLLS)
            )
        did = None
        if not stuck and unsent is False and _not_taken(root, rec, s, age, quiet, dialog):
            rec["nudges"] = int(s.get("nudges") or 1)
            rec.pop("submit", None)
            rec["live"] = {"state": "idle", "since": tickets.now()}
            runs._write(root, rec)
            _log_submit(root, tid, run, f"not taken at {int(age)} s, the prompt is empty: idle, typed again")
            return "not_taken"
        if (
            not stuck
            and unsent is True
            and not s.get("watchdog")
            and (enters == 1 or age >= SUBMIT_WATCHDOG_SECONDS)
        ):
            again, _, _ = _look(root, tid, s.get("line") or "", dialog)  # screen may have changed meanwhile
            if again is True and not (stop is not None and stop.is_set()) and _enter(root, tid, QUICK):
                s["enters"] = enters + 1
                if age >= SUBMIT_WATCHDOG_SECONDS:
                    s["watchdog"] = True
                did = "enter"
                _log_submit(
                    root,
                    tid,
                    run,
                    f"Enter again ({s['enters']}): the notice still sat in the box at {int(age)} s",
                )
        elif (
            not stuck
            and not s.get("stale")
            and lost
            and not s.get("retyped")
            and age < SUBMIT_WATCHDOG_SECONDS
        ):
            # fb18: the tool dropped the typed keys: the notice is nowhere on the pane. Type it once more, but
            # only when nothing suggests it was taken or that a person is at the keyboard: the input still
            # waits, the run has not moved on, the pane did not change between two looks, and (last moment,
            # as for the first notice) no copy mode, dialog or unsent text.
            if digest != s.get("lost_digest"):
                s["lost_digest"], s["lost_at"] = digest, runs._iso(t)
            elif (
                t - runs._parse(s["lost_at"]) >= 1.0
                and runs.undelivered(root, tid)
                and (rec.get("live") or {}).get("state") == "working"
                and (rec.get("live") or {}).get("since") == s.get("live_since")
                and _hold_reason(root, tid, dialog, _prompt_box(rec["agent"], root)) is None
                and not (stop is not None and stop.is_set())
                and _type_line(root, tid, s["line"], QUICK)
            ):
                s["retyped"] = True
                did = "typed_again"
                _log_submit(root, tid, run, f"typed the notice again: not on the screen at {int(age)} s")
        elif (
            not stuck
            and age >= SUBMIT_GIVE_UP_SECONDS + 60
            and not s.get("noisy")
            and quiet < SUBMIT_QUIET_SECONDS
        ):
            s["noisy"] = True
            _log_submit(root, tid, run, "the pane never goes quiet: no give-up while it changes")
        if stop is not None and stop.is_set():
            return None  # the wrapper is ending: no write after stop
        if stuck:
            _give_up_locked(root, rec)
        else:
            if s != rec["submit"]:
                rec["submit"] = s
                runs._write(root, rec)
            return did
    label = adapters.load(rec["agent"], root)["label"]
    with contextlib.suppress(Exception):
        tickets.log(
            root,
            tid,
            f"{label} did not take the new input in its live session, so the session was closed. "
            "The input is kept; orch starts the helper again now, one step at a time.",
            f"agent:{rec['agent']}",
        )
    _log_submit(
        root, tid, run, "gave up: the helper did not take the notice; input queued for a one-step run"
    )
    if end is not None:
        end()
    return "gave_up"


def _give_up_locked(root: Path, rec: dict) -> None:
    """Under the run lock: the waiting input gets live_retry (the next start is one step at a time); a start
    prompt is dropped (the next start builds it again), and if nothing else waits, a note item is queued so
    the next start is one step too. Never lost, never a live loop."""
    tid = rec["ticket"]
    runs._drop_start_prompts_locked(root, tid)  # what an unread prompt held waits again (ORCH-6641)
    items = runs._pending_read(root, tid, True)
    back = False
    for i in items:
        if not i.get("delivered_at"):
            i["live_retry"] = True
            back = True
    runs._pending_write(root, tid, items)
    if not back:
        note = runs._pending_add_locked(
            root, tid, "orch", "event",
            "The live session did not take its task. Continue the work on this ticket.",
            "live_retry", None,
        )  # fmt: skip
        items = runs._pending_read(root, tid, True)
        for i in items:
            if i["id"] == note["id"]:
                i["live_retry"] = True
        runs._pending_write(root, tid, items)
    rec.pop("submit", None)
    rec["live_retry"] = True
    rec["restart"] = True  # our own end: the wrapper starts the run again once, one step at a time
    rec["pending"] = True
    rec["stop_requested"] = tickets.now()  # our own end, set before the agent is ended
    runs._write(root, rec)


DELIVER_GIVE_UP_SECONDS = 180.0  # input kept back this long (a dialog, a start that never came up): one-step
DELIVER_BUSY_SECONDS = 600.0  # ... a tool still starting while the computer is busy gets this long (#5964)


def _still_loading(rec: dict) -> bool:
    """The tool never said it is up and the computer is busy: ending it now only adds load."""
    got = None if rec.get("up") else _load()
    return got is not None and got[0] > LOAD_PER_CORE["own"] * got[1]


def _why_kept_back(rec: dict) -> str:
    """For the log: what held the input, and the computer's load."""
    why = "the tool never said it was up"
    if rec.get("up"):
        why = f"held back: {(rec.get('hold') or {}).get('why') or 'the screen did not settle'}"
    got = _load()
    return why + (f"; load {got[0]:.1f} on {got[1]} cores" if got else "; load not known")


def _prompt_reached(root: Path, rec: dict, stop=None) -> bool:
    """After orch answered the tool's first-run screens: when the pane shows the tool's own empty prompt
    (no dialog, nothing typed), the tool is up even if its start hook has not said so: the state becomes idle,
    so the waiting input goes in. Anything else (a dialog, a login, an unreadable pane) changes nothing."""
    tid, run = rec["ticket"], rec["run"]
    if (stop is not None and stop.is_set()) or not session_exists(root, tid):
        return False
    if _hold_reason(root, tid, _dialog_rule(rec["agent"], root), _prompt_box(rec["agent"], root)) is not None:
        return False
    if adapters.screen(rec["agent"], root, _pane_text(root, tid), ref(root, tid)):
        return False  # a screen the adapter knows (login ...) still waits for a person
    if _set_state(root, tid, run, "idle"):
        tickets.resume_after_start_wait(root, tid, f"agent:{rec['agent']}")
        return True
    return False


def _pane_text(root: Path, tid: str) -> str:
    r = tmux(root, "capture-pane", "-p", "-t", target(tid))
    return r.stdout if r.returncode == 0 else ""


def _stands_still(root: Path, rec: dict, memo: dict, t: float) -> bool:
    """A "working" run with input in line whose empty prompt has not changed for NOT_TAKEN_LONG: nothing
    works there (a working tool keeps drawing), and no turn end will come."""
    last = memo.get("still")
    if last and t - last[2] < STILL_LOOK:
        return False
    if not _hooked(root, rec) or not _prompt_box(rec["agent"], root):
        return False
    tid = rec["ticket"]
    if not runs.undelivered(root, tid):
        return False
    digest = hashlib.sha256(_pane_text(root, tid).encode()).hexdigest()[:16]
    since = last[1] if last and last[0] == digest else t
    memo["still"] = (digest, since, t)
    return t - since >= NOT_TAKEN_LONG and (_hold_reason(root, tid, _dialog_rule(rec["agent"], root)) is None)


def _idle_if_unchanged(root: Path, seen: dict) -> bool:
    """Set the run idle only if it is still as judged: a prompt that went in meanwhile wins."""
    tid = seen["ticket"]
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec["run"] != seen["run"] or rec.get("live") != seen.get("live") or rec.get("submit"):
            return False
        rec["live"] = {"state": "idle", "since": tickets.now()}
        runs._write(root, rec)
    diag.log("run.live_state", "info", root=root, ticket=tid, run=seen["run"], state="idle", why="still")
    return True


def retry_deliver(root: Path, tid: str, run: str, memo: dict, now: float | None = None, end=None, stop=None):
    """Input waits and no notice is out: while the agent is idle, type it (deliver; a dialog may have kept
    it back). Kept back for DELIVER_GIVE_UP_SECONDS while idle, starting up, or waiting at a screen before
    it was ever up: the input is kept with live_retry (the next start works one step at a time), one line
    goes to the history and `end` ends the session. A tool that never came up while the computer is busy
    gets DELIVER_BUSY_SECONDS instead. A run that works, or waits for a person after it was
    up (a permission dialog), is never counted. memo: the caller's state between polls."""
    t = time.time() if now is None else now
    rec = runs.read(root, tid)
    if not rec or rec["run"] != run or rec.get("submit") or not rec.get("pending"):
        memo.pop("blocked", None)
        return None
    state = (rec.get("live") or {}).get("state", "starting")
    if state == "working" and _stands_still(root, rec, memo, t) and _idle_if_unchanged(root, rec):
        rec = runs.read(root, tid) or rec
        state = "idle"
    if not (state in ("idle", "starting") or (state == "attention" and not rec.get("up"))):
        memo.pop("blocked", None)
        return None
    if state != "idle" and not rec.get("up") and rec.get("screens_at"):
        _prompt_reached(root, rec, stop)  # orch answered first-run screens: is the tool at its prompt now?
        rec = runs.read(root, tid) or rec
        state = (rec.get("live") or {}).get("state", "starting")
    if state == "idle" and deliver(root, tid, stop=stop, watcher=True):
        memo.pop("blocked", None)
        return "sent"
    since = memo.setdefault("blocked", t)
    if not rec.get("up") and rec.get("screens_at"):
        with contextlib.suppress(KeyError, ValueError):
            since = max(since, runs._parse(rec["screens_at"]))  # screen time is not input-window time
    if t - since < DELIVER_GIVE_UP_SECONDS or (stop is not None and stop.is_set()):
        return None
    if t - since < DELIVER_BUSY_SECONDS and _still_loading(rec):
        return None
    with runs.locked(root, tid):
        cur = runs.read(root, tid)
        if not cur or cur["run"] != run or cur.get("submit"):
            return None
        why = _why_kept_back(cur)
        _give_up_locked(root, cur)
    label = adapters.load(rec["agent"], root)["label"]
    minutes = int((t - since) // 60)
    with contextlib.suppress(Exception):
        tickets.log(
            root,
            tid,
            f"{label}'s live session could not take the new input for {minutes} minutes, so it was closed. "
            "The input is kept; orch starts the helper again now, one step at a time.",
            f"agent:{rec['agent']}",
        )
    _log_submit(root, tid, run, f"gave up: the notice was kept back for {minutes} minutes ({why})")
    memo.pop("blocked", None)
    if end is not None:
        end()
    return "gave_up"


def watch_submit(root: Path, tid: str, run: str, proc: subprocess.Popen, guard=None, stop=None) -> None:
    """In the pane's wrapper, for the whole session: check_submit while a notice waits to be taken."""
    memo: dict = {}
    while proc.poll() is None and not (stop is not None and stop.is_set()):
        time.sleep(SUBMIT_POLL)
        try:
            rec = runs.read(root, tid)
            if not rec or rec["run"] != run:
                return
            with guard if guard is not None else contextlib.nullcontext():
                check_account(root, tid, run, memo, stop=stop)
            if rec.get("submit"):
                check_submit(root, tid, run, end=proc.terminate, guard=guard, stop=stop)
            else:
                with guard if guard is not None else contextlib.nullcontext():
                    if not (stop is not None and stop.is_set()):
                        retry_deliver(root, tid, run, memo, end=proc.terminate, stop=stop)
                    if not (stop is not None and stop.is_set()):
                        check_attention(root, tid, run, memo, stop=stop)
                    if not (stop is not None and stop.is_set()):
                        check_confirm(root, tid, run, memo, stop=stop)
                    if not (stop is not None and stop.is_set()):
                        check_tend(root, tid, run, memo)
        except Exception:  # never take the wrapper down
            continue


# ORCH-4764: a look at the screen starts a tmux program, and every live session looked 1.4 times a second,
# all day. The wrapper runs on the pane's own terminal, whose time says when the tool last drew, for free.
SCREEN_QUIET = 1.0  # drawn within this: the tool is at work (a question that waits for a person stands still)
SCREEN_BUSY = 10.0  # ... but a tool that never stops drawing is looked at this often
SCREEN_SAME = 30.0  # nothing drawn since a look that found nothing: look again only this often
# Linux moves a terminal's time only once per 8 seconds: a look this soon after it proves nothing about later
PANE_GRAIN = 8.0 if sys.platform.startswith("linux") else 0.0
_PANE_FD = 1  # the wrapper's own stdout: the pane


def _pane_drawn() -> float | None:
    """When something was last drawn on the pane (its terminal's time), with no program started. None when
    there is no terminal to ask (Windows, a pipe): then every look happens."""
    try:
        return os.fstat(_PANE_FD).st_mtime if os.name != "nt" and os.isatty(_PANE_FD) else None
    except OSError:
        return None


def _look_due(memo: dict, what: str, now: float) -> bool:
    """May the wrapper read the screen now for `what`? True notes the look; the caller takes the note back
    (_look_again) when it found something or could not read the screen, so its next look is not held back.
    now: time.time(), the clock of the terminal's time."""
    drawn = _pane_drawn()
    if drawn is None:
        return True
    at, seen = memo.get(f"look_{what}") or (None, None)
    if at is not None and now >= at:  # (a clock set back never holds a look back)
        if drawn == seen and at - drawn >= PANE_GRAIN:
            due = now - at >= SCREEN_SAME
        else:
            due = now - drawn >= SCREEN_QUIET or now - at >= SCREEN_BUSY
        if not due:
            return False
    memo[f"look_{what}"] = (now, drawn)
    return True


def _look_again(memo: dict, what: str) -> None:
    memo.pop(f"look_{what}", None)


ACCOUNT_EVERY = 5.0  # the wrapper looks for the tool's account question this often
ACCOUNT_KEYS = 6  # at most this many Down keys to reach the row to choose
ACCOUNT_PERSON_SECONDS = 10.0  # a key pressed in a window this lately: a person may be answering it
ACCOUNT_SETTLE = 1.5  # after the answer the tool redraws, or sends the held-back message by itself
ACCOUNT_WAIT = 6.0  # ... and shows its prompt again within this


def account_question(root: Path, rec: dict) -> dict | None:
    """The tool's question "this session belongs to another account" (adapter `live.account_question`) on the
    visible pane: {"on": the row to choose is the selected one, "held": a message sits right above the
    question, the one that brought it up and was not sent}. None: no such question, or a doubt. The same
    words quoted in the agent's output do not count: the question has its title on a row of its own, the row
    to choose and a selected row under it, its footer at the bottom, and no prompt box below the title."""
    rule = (adapters.load(rec["agent"], root).get("live") or {}).get("account_question")
    if not rule or not session_exists(root, rec["ticket"]):
        return None
    pane = _screen_now(root, rec["ticket"])
    if pane is None:
        return None
    lines = [ln for ln in pane.splitlines() if ln.strip()]
    tops = [i for i, ln in enumerate(lines) if re.search(rule["title"], ln, re.IGNORECASE)]
    if not tops:
        return None
    rows = lines[tops[-1] + 1 :]
    if any(_BORDER.match(ln) for ln in rows) or not any(rule["footer"] in ln for ln in rows[-3:]):
        return None
    options = [_PROMPT_GLYPH.sub("", ln, count=1).strip() for ln in rows]
    selected = [o for ln, o in zip(rows, options, strict=True) if _PROMPT_GLYPH.match(ln)]
    if len(selected) != 1 or not any(o.startswith(rule["choose"]) for o in options):
        return None
    above = [ln for ln in lines[: tops[-1]] if not _BORDER.match(ln)][-1:]
    held = any(_PROMPT_GLYPH.match(ln) and _PROMPT_GLYPH.sub("", ln, count=1).strip() for ln in above)
    return {"on": selected[0].startswith(rule["choose"]), "held": held}


def _account_run(root: Path, tid: str, run: str) -> dict | None:
    rec = runs.read(root, tid)
    if not rec or rec["run"] != run or rec.get("mode") != "live":
        return None
    return None if rec.get("closing") or rec.get("stop_requested") else rec


def answer_account(root: Path, tid: str, run: str, stop=None, memo: dict | None = None) -> str | None:
    """ORCH-4650: a live helper stopped on the tool's account question (account_question; the switch in the
    adapter's run_env normally keeps it away, ORCH-3267). Usage moved the subscription, so the answer is
    always: continue on the account in use now. One Down at a time, the screen read after each; Enter only
    while the right row is selected (the first row ends the tool). Then the message the question held back
    goes in (_send_held). Returns the ticket's history line, or None when nothing was answered. memo: the
    wrapper's state between polls; a question that is there is looked at again on the next one."""
    with runs.locked(root, tid):
        rec = _account_run(root, tid, run)
        q = account_question(root, rec) if rec else None
        if q is not None and memo is not None:
            _look_again(memo, "account")
        if q is None or _client_idle(root, tid) < ACCOUNT_PERSON_SECONDS:
            return None
        for _ in range(ACCOUNT_KEYS):
            if q["on"] or (stop is not None and stop.is_set()):
                break
            tmux(root, "send-keys", "-t", target(tid), "Down", timeout=QUICK)
            time.sleep(PASTE_DELAY)
            q = account_question(root, rec)
            if q is None:
                return None
        if not q["on"] or (stop is not None and stop.is_set()) or not _enter(root, tid, QUICK):
            return None
        before = rec.get("live")
        held = q["held"] or bool(rec.get("submit"))
    _log_submit(root, tid, run, "answered the tool's account question: go on with the account in use")
    _send_held(root, tid, run, before, held, stop)
    label = adapters.load(rec["agent"], root)["label"]
    return f"Answered {label}'s account question: the session goes on with the account in use now."


def _send_held(root: Path, tid: str, run: str, before: dict | None, held: bool, stop=None) -> None:
    """After the answer: the message that brought the question up was not sent. Still in the box: Enter. An
    empty box: Up brings it back, then Enter; only when a message was held back (else Up would bring an old
    one, sent twice). Nothing is pressed when the tool went on by itself (its hook
    wrote a new state) or the screen is in any doubt. It waits outside the run lock: the hook takes it."""
    time.sleep(ACCOUNT_SETTLE)
    end = time.monotonic() + ACCOUNT_WAIT
    while not (stop is not None and stop.is_set()):
        with runs.locked(root, tid):
            rec = _account_run(root, tid, run)
            if rec is None or rec.get("live") != before:
                return
            rule, boxed = _dialog_rule(rec["agent"], root), _prompt_box(rec["agent"], root)
            why = _hold_reason(root, tid, rule, boxed)
            if why is None:
                if not held:
                    return
                tmux(root, "send-keys", "-t", target(tid), "Up", timeout=QUICK)
                time.sleep(PASTE_DELAY)
                if _hold_reason(root, tid, rule, boxed) != "text":
                    return
            if why in (None, "text"):
                if _enter(root, tid, QUICK) and rec.get("submit"):
                    # the time at the question does not count against the notice (check_submit)
                    rec["submit"] = {**rec["submit"], "at": tickets.now(), "unknown": 0}
                    runs._write(root, rec)
                return
        if time.monotonic() >= end:
            return
        time.sleep(PASTE_DELAY)


def check_account(root: Path, tid: str, run: str, memo: dict, now: float | None = None, stop=None) -> bool:
    """In the pane's wrapper, every ACCOUNT_EVERY seconds: answer the account question at once, with no
    repeat set up and before the waiting input is given up on. Nothing while automation is paused."""
    now = time.monotonic() if now is None else now
    if (stop is not None and stop.is_set()) or now - memo.get("account_at", -ACCOUNT_EVERY) < ACCOUNT_EVERY:
        return False
    memo["account_at"] = now
    if brake.paused(root) is not None or not _look_due(memo, "account", time.time()):
        return False
    from orch import managerparts

    if managerparts.holds(root, "account"):
        return False
    line = answer_account(root, tid, run, stop=stop, memo=memo)
    if line:
        with contextlib.suppress(Exception):
            tickets.log(root, tid, line, AUTOMATION_BY)
        managerparts.did(root, "account", "Answered the account question of its helper", tid)
    return line is not None


TEND_EVERY = 15.0  # the wrapper's own look at an idle helper with open steps (ORCH-2509)


def check_tend(root: Path, tid: str, run: str, memo: dict, now: float | None = None) -> str | None:
    """ORCH-2509: every TEND_EVERY seconds while the session is idle, the wrapper's own tend look
    (tend.tend_own), so an idle helper with open steps is sent on without a repeat set up. Outside the run
    lock: sending takes it."""
    now = time.monotonic() if now is None else now
    if now - memo.get("tend_at", -TEND_EVERY) < TEND_EVERY:
        return None
    memo["tend_at"] = now
    rec = runs.read(root, tid)
    if not rec or rec.get("run") != run or (rec.get("live") or {}).get("state") != "idle":
        return None
    from orch import tend

    return tend.tend_own(root, tid, run)


NUDGE_SAME_STOP_SECONDS = (
    5.0  # the parallel Stop hooks of one turn end within this; a nudged turn takes longer
)


def hold_for_nudge(root: Path, tid: str, run: str) -> bool:
    """ORCH-1760: the end-of-turn hook sent the helper back to put its questions on the ticket. The run works
    on, so it is marked working (orch never types into a busy session) and the idle event of the SAME Stop
    (a parallel hook, before or after this one) is swallowed once. True when the run record was changed."""
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec["run"] != run or rec.get("mode") != "live":
            return False
        rec["live"] = {"state": "working", "since": tickets.now()}
        rec["nudged_at"] = time.time()
        runs._write(root, rec)
    diag.log("run.live_state", "info", root=root, ticket=tid, run=run, state="working", why="ask_nudge")
    return True


def _nudge_swallows_idle(root: Path, tid: str, run: str) -> bool:
    """The idle event right after an ask nudge of the same Stop is not an end of work: True (and the mark is
    used up). An older mark is used up too, and the idle counts."""
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec["run"] != run or "nudged_at" not in rec:
            return False
        at = rec.pop("nudged_at")
        runs._write(root, rec)
    return isinstance(at, (int, float)) and 0 <= time.time() - at < NUDGE_SAME_STOP_SECONDS


def _set_state(root: Path, tid: str, run: str, state: str, asks: str | None = None) -> bool:
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if not rec or rec["run"] != run:
            return False
        rec["live"] = {"state": state, "since": tickets.now(), **({"asks": asks} if asks else {})}
        if state in ("idle", "working"):
            rec["up"] = True  # the tool has been up: a later notice is never a first-run screen
        if state == "working":
            rec.pop("hold", None)  # it went on: orch no longer waits to type; the next try says why anew
        rec["renewed_at"] = tickets.now()
        rec.pop("maybe_stale_since", None)
        runs._write(root, rec)
    diag.log("run.live_state", "info", root=root, ticket=tid, run=run, state=state)
    runhooks.fire("run_state", root=root, tid=tid, run=run, state=state)  # after the lock is released
    return True


ATTENTION_CLEAR_SECONDS = 3.0  # the dialog must stay gone this long before a person's OK no longer counts


def attention_clear_seconds() -> float:
    """ATTENTION_CLEAR_SECONDS; ORCH_RUN_ATTENTION_CLEAR_SECONDS changes it (tests, ORCH-2305)."""
    try:
        return float(os.environ.get("ORCH_RUN_ATTENTION_CLEAR_SECONDS", ATTENTION_CLEAR_SECONDS))
    except ValueError:
        return ATTENTION_CLEAR_SECONDS


def check_attention(root: Path, tid: str, run: str, memo: dict, now: float | None = None, stop=None) -> bool:
    """The tool asked for a person's OK on the screen after it was up (attention, no first-run screen) and the
    dialog went away without a Stop or a new prompt: the tool took a decision by itself (it blocked the call
    after a while) or a person answered in the session, and it went on working. When the pane shows no dialog
    for ATTENTION_CLEAR_SECONDS the run counts as working again, so `orch run list` and Needs you stop asking
    for an OK nobody can give (report r-1116-1738-ws). An unreadable or scrolled pane changes nothing.
    memo: the caller's state between polls. True when the state was changed."""
    t = time.time() if now is None else now
    rec = runs.read(root, tid)
    live = (rec or {}).get("live") or {}
    if (
        not rec
        or rec["run"] != run
        or live.get("state") != "attention"
        or live.get("why")
        or not rec.get("up")
    ):
        memo.pop("attention_gone", None)
        return False
    if (stop is not None and stop.is_set()) or not _look_due(memo, "attention", t):
        return False
    if not session_exists(root, tid):
        _look_again(memo, "attention")
        return False
    why = _hold_reason(root, tid, _dialog_rule(rec["agent"], root), _prompt_box(rec["agent"], root))
    if why != "dialog":  # only a dialog that stands there is the same on an unchanged screen
        _look_again(memo, "attention")
    if why in ("dialog", "unreadable", "scrolled"):
        memo.pop("attention_gone", None)
        return False
    since, first = memo.get("attention_gone") or (None, None)
    if since != live.get("since"):
        memo["attention_gone"] = (live.get("since"), t)
        return False
    if t - first < attention_clear_seconds():
        return False
    memo.pop("attention_gone", None)
    with runs.locked(root, tid):
        cur = runs.read(root, tid)
        lv = (cur or {}).get("live") or {}
        if not cur or cur["run"] != run or lv.get("state") != "attention" or lv.get("since") != since:
            return False  # a hook wrote a newer state in the meantime: it wins
        cur["live"] = {"state": "working", "since": tickets.now()}
        cur["renewed_at"] = tickets.now()
        cur.pop("maybe_stale_since", None)
        runs._write(root, cur)
    diag.log("run.live_state", "info", root=root, ticket=tid, run=run, state="working", why="dialog_gone")
    runhooks.fire("run_state", root=root, tid=tid, run=run, state="working")
    return True


# ORCH-2197: a tool's own confirm prompt, read from the whole dialog at the bottom of the pane. A tool's hook
# confirm ("Hook PreToolUse:Bash requires confirmation ... Do you want to proceed? ❯ 1. Yes  2. No") sends no
# Notification, so the run stayed "working" while the helper waited. Recognised only as a whole: a question
# that ends in "?", right under it numbered options 1..n with the select cursor on one of them, a "Yes" and a
# "No" among them, and at most a short footer ("Esc to cancel") below. Anything else is not a confirm prompt
# (no buttons, never a guess).
# the same prompt on two looks this far apart: the helper waits (a redraw is not a prompt)
CONFIRM_SECONDS = 1.0


def confirm_prompt(pane: str) -> dict | None:
    """The confirm prompt at the bottom of a pane, or None (confirmscreen)."""
    return confirmscreen.confirm_prompt(pane)


def _screen_now(root: Path, tid: str) -> str | None:
    """The visible pane as plain text, or None when it cannot be read or is scrolled up (the prompt may be
    below)."""
    r = tmux(
        root, "capture-pane", "-e", "-N", "-p", "-t", target(tid), ";",
        "display-message", "-p", "-t", target(tid),
        "@@orch #{pane_in_mode} #{cursor_y} #{cursor_x} #{alternate_on} #{cursor_flag} #{pane_width}",
        timeout=QUICK,
    )  # fmt: skip
    body, _, state = r.stdout.rpartition("@@orch ")
    fields = state.split()
    if r.returncode != 0 or not fields or fields[0] != "0":
        return None
    return _ANSI.sub("", body[:-1] if body.endswith("\n") else body)


def _asks_line(root: Path, prompt: dict) -> str | None:
    """The call as one short line for the run record (Needs you, the phone's list): never a line the scan
    flags."""
    from orch import secretscan

    text = " ".join(str(prompt.get("command") or "").split())
    if not text or secretscan.find(text, root):
        return None
    return text[: ASKS_MAX - 1] + "…" if len(text) > ASKS_MAX else text


def check_confirm(root: Path, tid: str, run: str, memo: dict, now: float | None = None, stop=None) -> bool:
    """A working run whose pane shows a confirm prompt (confirm_prompt) on two looks CONFIRM_SECONDS apart
    waits for the person: its state becomes attention with the call it asks about, so Needs you, the pane's
    card and the phone show it within seconds, also when the tool sent no notice (a hook confirm,
    ORCH-2197). check_attention sets it back to working once the prompt is gone. Nothing is answered here.
    True when the state was changed."""
    t = time.time() if now is None else now
    rec = runs.read(root, tid)
    live = (rec or {}).get("live") or {}
    if not rec or rec["run"] != run or live.get("state") != "working" or not rec.get("up"):
        memo.pop("confirm_seen", None)
        return False
    if (stop is not None and stop.is_set()) or t - memo.get("confirm_look", 0.0) < CONFIRM_SECONDS:
        return False  # one look per CONFIRM_SECONDS, not one per poll of the wrapper
    if not _look_due(memo, "confirm", t):
        return False
    memo["confirm_look"] = t
    pane = _screen_now(root, tid)
    prompt = confirm_prompt(pane) if pane is not None else None
    if pane is None or prompt is not None:
        _look_again(memo, "confirm")
    if prompt is None:
        memo.pop("confirm_seen", None)
        return False
    seen = memo.get("confirm_seen")
    if not seen or seen[0] != prompt["digest"] or seen[2] != live.get("since"):
        memo["confirm_seen"] = (prompt["digest"], t, live.get("since"))
        return False
    if t - seen[1] < CONFIRM_SECONDS:
        return False
    memo.pop("confirm_seen", None)
    asks = _asks_line(root, prompt)
    with runs.locked(root, tid):
        cur = runs.read(root, tid)
        lv = (cur or {}).get("live") or {}
        if not cur or cur["run"] != run or lv.get("state") != "working" or lv.get("since") != seen[2]:
            return False  # a hook wrote a newer state in the meantime: it wins
        cur["live"] = {"state": "attention", "since": tickets.now(), **({"asks": asks} if asks else {})}
        cur["renewed_at"] = tickets.now()
        cur.pop("maybe_stale_since", None)
        runs._write(root, cur)
    diag.log(
        "run.live_state", "info", root=root, ticket=tid, run=run, state="attention", why="confirm_on_screen"
    )
    runhooks.fire("run_state", root=root, tid=tid, run=run, state="attention")
    return True


def find_run(root: Path, run: str | None, tid: str | None) -> dict | None:
    if tid:
        rec = runs.read(root, tid)
        return rec if rec and (not run or rec["run"] == run) else None
    for rec in records(root):
        if rec["run"] == run:
            return rec
    return None


def idle_notice(agent: str, root: Path, payload: dict | None) -> bool:
    """True when an attention hook's input says the tool waits at its prompt (adapter `live.idle_notice`)."""
    rule = (adapters.load(agent, root).get("live") or {}).get("idle_notice")
    if not rule or not isinstance(payload, dict):
        return False
    # the first field the tool sent decides (a typed notice type wins over free message text)
    val = next((payload[f] for f in rule["fields"] if isinstance(payload.get(f), str)), None)
    return val is not None and re.search(rule["match"], val, re.IGNORECASE) is not None


ASKS_MAX = 160  # characters of the call a permission prompt asks about, as shown under Needs you


def asked_call(root: Path, agent: str, payload: dict | None) -> str | None:
    """The call a permission prompt waits on, in one short line (ORCH-1808): the command of a shell call, else
    the tool's plain words for it. Read from the tool's saved conversation (an adapter whose `live.events`
    format orch can read, its hook names the file); any other tool gives None and the page says only "Your OK
    on the screen". A line the secret scan flags is never kept. Never raises: it runs in a hook."""
    try:
        if not isinstance(payload, dict):
            return None
        if payload.get("notification_type") not in (None, "permission_prompt"):
            return None
        collector = adapters.live_collector(agent, root)
        if collector is None:
            return None
        from orch import askcheck

        call = askcheck.pending_call_from_transcript(payload.get("transcript_path"))
        if not call:
            return None
        from orch import secretscan

        name, inp = call
        command = str(inp.get("command") or "") if name == "Bash" else ""
        for text in (command, collector.describe_tool(name, inp)[1]):
            text = " ".join(text.split())
            if text and not secretscan.find(text, root):  # scan the whole line, not the cut one
                return text[: ASKS_MAX - 1] + "\u2026" if len(text) > ASKS_MAX else text
    except Exception:  # noqa: BLE001 - a hook never gets in the agent's way
        return None
    return None


def _taken(root: Path, tid: str, run: str) -> None:
    with runs.locked(root, tid):
        rec = runs.read(root, tid)
        if rec and rec["run"] == run and rec.get("submit"):
            rec["submit"] = {**rec["submit"], "taken": True}
            runs._write(root, rec)


def event(
    root: Path,
    kind: str,
    run: str | None,
    tid: str | None,
    session_id: str | None,
    payload: dict | None = None,
) -> int:
    """From a tool hook (session | idle | working | attention). Quiet when nothing matches: a hook must never
    fail. An attention hook that is the tool's own "waiting for your input" notice counts as idle."""
    if kind not in KINDS:
        raise Refused(f"The event kind must be one of: {', '.join(KINDS)}.")
    rec = find_run(root, run, tid)
    if not rec or rec.get("mode") != "live":
        return 0
    tid, run = rec["ticket"], rec["run"]

    def up(state: str) -> None:
        # tool is up: resume after the state is written (else check_starting could win), for this run
        if _set_state(root, tid, run, state):
            tickets.resume_after_start_wait(root, tid, f"agent:{rec['agent']}")

    if kind == "session":
        if session_id and tickets.valid_session_id(session_id):  # fullmatch, shared rule
            tickets.record_session(root, tid, rec["agent"], session_id, runs.host())
        up("idle")  # the tool is up and waiting for its first input
    elif kind == "idle":
        if _nudge_swallows_idle(root, tid, run):
            return 0  # the same Stop sent the helper back (ORCH-1760): it works on, nothing is typed in
        up("idle")
    elif kind == "attention" and idle_notice(rec["agent"], root, payload):
        # "still waiting for your input": input may go in only if the run is idle already (after Stop); in any
        # other state (a dialog may be open) nothing changes, and the next Stop sets idle.
        result = deliver(root, tid)
        runhooks.fire("event_line", root=root, tid=tid, run=run, kind=kind)
        return result
    elif kind == "working":  # a prompt went in (also one a person typed in the live session): never paste now
        _taken(root, tid, run)
        up("working")
        runhooks.fire("event_line", root=root, tid=tid, run=run, kind=kind)
        return 0
    else:  # a permission prompt or any other notice: a person answers it; nothing is pasted
        _set_state(root, tid, run, "attention", asked_call(root, rec["agent"], payload))
        runhooks.fire("event_line", root=root, tid=tid, run=run, kind=kind)
        return 0
    result = deliver(root, tid)
    runhooks.fire("event_line", root=root, tid=tid, run=run, kind=kind)
    return result


def _quotes_a_held_call(q: dict) -> bool:
    """The card of a held webhook call: it quotes text no helper may read before a person releases it."""
    from orch import webhookcheck

    return q.get("kind") == webhookcheck.KIND


def pass_answer(root: Path, tid: str, q: dict, by: str, *, wait: bool = True) -> dict | None:
    """A person answered. An agent works on the ticket: the answer goes to it like a message (live: pasted
    when it is idle). None works on it: the workspace agent is started again on the ticket (its own session
    resumed when there is one) once no question an agent asked is open any more, so nobody has to press
    Continue. The tool that asked is never used for this start: it may be retired or not installed any more,
    and a session of another tool is never resumed ([workspace] agent decides, ORCH-2270).
    ORCH-2509: a question a helper asked on ANOTHER ticket (a sub-ticket, its parent) carries `from_ticket`;
    the answer goes to that helper's session, never to a helper of the ticket it was asked on.
    ORCH-2510: a live session outside orch's runs that works the ticket (holders.py) gets the answer from the
    ticket itself; no helper is started next to it.
    An agent's own answer, or an add-on's question, starts nothing. Returns the start result, if any.
    Release or Drop on a held webhook call goes to no helper: the question quotes the held text, and
    webhookcheck.settle hands over a released call.
    wait=False (a person's answer command): the start runs in a detached `orch run _resume`, so the answer
    returns right after it is saved; a start can take minutes (filling the ticket's copy, a slow disk)."""
    if not startrule.ask("answer", None, sender=not (by.startswith("agent:") or _quotes_a_held_call(q))):
        return None
    # ORCH-6311: orch asked (a request, a task handed over, a talk that waits): the automation starts it
    if q.get("kind") in ("relay:request", "relay:allow", "relay:loop"):
        with contextlib.suppress(OSError):
            runs.wake_path(root).parent.mkdir(parents=True, exist_ok=True)
            runs.wake_path(root).touch()
    target = answer_target(root, tid, q)
    if target != tid:
        return _pass_to_asker(root, tid, target, q, by, wait)
    rec = runs.read(root, tid)
    if runs.snapshot(root, rec=rec).alive:
        said = tickets.answer_words(q)
        send(root, tid, by, f"Answer to your question {q['id']}{_asked(q)}: {said}", "answer")
        return None
    if wait:
        return resume_after_answer(root, tid, q, by)
    if _resume_asker(root, tid, q) is not None and not _answer_held(root, tid):
        resume_soon(root, tid, q["id"], by)
    return None


def tell_discarded(root: Path, tid: str, q: dict, by: str) -> dict | None:
    """ORCH-3443 (owner, 8 Dec): a question the person discarded (it no longer matters) never starts a helper.
    The helper that asked (ORCH-2509: on its own ticket) gets one line: at once when it is working,
    else it waits in the ticket's input for its next run. Returns the send result; None for a held webhook
    call, which no helper asked."""
    if _quotes_a_held_call(q):
        return None
    target = answer_target(root, tid, q)
    on = "" if target == tid else f" on {ref(root, tid)}"
    return send(
        root,
        target,
        by,
        f"The person discarded your question {q['id']}{on} ({q.get('text') or ''}): it no longer matters. "
        "Do not act on it; go on without it.",
        "answer",
        starts=False,  # automation starts a helper for a person's waiting input: never for this line
    )


def answer_target(root: Path, tid: str, q: dict) -> str:
    """The ticket whose helper asked q: its `from_ticket` when that is another ticket that still exists,
    else the ticket it was asked on."""
    other = q.get("from_ticket")
    if not isinstance(other, str) or other == tid:
        return tid
    try:
        return tickets.load(root, other)["id"]
    except Exception:  # noqa: BLE001 - the asking ticket is gone: the answer stays on this one
        return tid


def _asked(q: dict) -> str:
    """' (<the question>)', or '' when the caller passed the question without its words (a run card's
    answer: `orch review run`, the card's own window). A missing text was a KeyError those callers swallow,
    so a helper at work never heard that its card was answered."""
    return f" ({q['text']})" if q.get("text") else ""


def _answer_words(root: Path, tid: str, q: dict) -> str:
    phone = tickets.answered_device(q)
    return f"Answer to your question {q['id']} on {ref(root, tid)}{_asked(q)}: {tickets.answer_words(q)}" + (
        f" (answered on the phone {phone})" if phone else ""
    )


def _pass_to_asker(root: Path, tid: str, target: str, q: dict, by: str, wait: bool) -> dict | None:
    """ORCH-2509: the answer goes to the session of the ticket that asked (it waits there as input); a
    helper that is not on any more is started again on that ticket, its own conversation resumed."""
    send(root, target, by, _answer_words(root, tid, q), "answer")
    rec = runs.read(root, target)
    if runs.snapshot(root, rec=rec).alive:
        return None
    if _status(root, target) in ("done", "dropped") or _answer_held(root, target):
        return None
    if not wait:
        resume_soon(root, tid, q["id"], by)
        return None
    return resume_after_answer(root, tid, q, by)


def _answer_held(root: Path, tid: str) -> bool:
    """ORCH-2510: a live outside session works tid; the answer waits for it on the ticket, nothing starts."""
    h = holders.holder(root, tid)
    if h is None:
        return False
    with contextlib.suppress(Exception):
        tickets.log(root, tid, f"No helper started for the answer: {holders.line(h)}.", "orch")
    return True


def _start_for_answer(root: Path, tid: str, by: str, *, prepare: bool = False) -> dict | None:
    """prepare: the question came from a prepare run and the ticket is still in Backlog that nobody started
    (ORCH-4155): the prepare run goes on, the ticket stays in Backlog (start_prepare's guards, line and limit
    apply as on Save)."""
    from orch import health

    if prepare:
        try:
            return runs.start_prepare(root, tid, by, answered=True)
        except runs.Busy:  # it waits in the low line and is prepared when a helper is free
            return None
        except Refused as e:
            with contextlib.suppress(Exception):
                tickets.log(root, tid, f"The helper could not go on preparing: {e}", "orch")
            return None

    out = health.signed_out(root)
    # ORCH-3774: no run that can only fail; the ticket waits for the sign-in and goes on after it. Not for a
    # person without Start work (ORCH-4926): orch itself goes on after the sign-in, so runs.start refuses now
    if out and people.start_allowed(root, tid, by)[0]:
        with contextlib.suppress(Exception):
            tickets.wait_for_signin(root, tid, out["line"], "orch")
        return None
    try:
        return runs.start(root, tid, by)  # [workspace] agent, never the asker's tool (ORCH-2270)
    except Refused as e:  # no agent set, sessions full (queued), ...: the answer is saved either way
        with contextlib.suppress(Exception):
            tickets.log(root, tid, f"The helper could not start: {e}", "orch")
        return None


def _asked_line(root: Path, ticket: dict, qid: str) -> tuple[str, bool] | None:
    """(agent name, asked while preparing) for the line `orch ask` wrote for qid, else None:
    "Asked qN, waiting" from a working helper, "Asked qN" from a prepare run (the ticket stayed in Backlog,
    ORCH-741/ORCH-4155). The reserved sync label is never an asker."""
    for h in history.lines(root, ticket):
        who = str(h.get("by", ""))
        if history.is_reserved_label(who) or not who.startswith("agent:"):
            continue
        m = re.fullmatch(rf"Asked {re.escape(qid)}(, waiting)?", str(h.get("text")))
        if m:
            return who.partition(":")[2], m.group(1) is None
    return None


def _asker(root: Path, ticket: dict, qid: str) -> str | None:
    """The agent name that asked qid (the exact line `orch ask` writes), else None."""
    line = _asked_line(root, ticket, qid)
    return line[0] if line else None


def _resume_asker(root: Path, tid: str, q: dict) -> str | None:
    """The agent to start again after this answer, or None when the answer starts nothing."""
    from orch import choices

    ticket = history.shown_ticket(root, tickets.load(root, tid))  # every person field as proven here
    # ORCH-6426: the yes a helper asked for before it shares, sends or repeats something is its own question
    # too; without it the helper came back only with the next look for tickets left behind, a minute later
    own = q.get("kind") in (None, "plain", choices.QUESTION_KIND)
    asker = _asker(root, ticket, q["id"]) if own else None
    if not asker or ticket.get("status") in ("done", "dropped") or tickets.open_questions(ticket):
        return None  # tickets.answer left it Ready (not Working): nobody works on it
    return asker


def _goes_on_preparing(root: Path, tid: str, q: dict) -> bool:
    """ORCH-4155: a prepare run asked q and the ticket is still in Backlog that no helper started: the answer
    lets Prepare go on (the ticket stays in Backlog until a person starts it). A person who started the
    ticket meanwhile gets the normal start."""
    ticket = tickets.load(root, tid)
    line = _asked_line(root, ticket, q["id"])
    return bool(line and line[1] and ticket.get("status") == "open" and not ticket.get("started"))


def resume_soon(root: Path, tid: str, qid: str, by: str) -> None:
    """Start `orch run _resume TICKET QID` detached (it runs resume_after_answer). Never waits, never raises:
    the answer is saved either way, and a start that cannot begin says so on the ticket."""
    import tempfile

    try:
        with runs.open_log(root / ".orch" / "run" / "logs" / f"{tid}-resume.log") as out:
            subprocess.Popen(
                procs.orch_python_argv("run", "_resume", tid, qid, "--by", by),
                cwd=Path(os.path.realpath(tempfile.gettempdir())),  # ORCH_ROOT names the workspace
                env={**os.environ, "ORCH_ROOT": str(root)},
                stdout=out,
                stderr=out,
                **procs.background_popen_kwargs(),
            )
    except Exception as e:  # noqa: BLE001
        with contextlib.suppress(Exception):
            tickets.log(root, tid, f"The helper could not start: {e}", "orch")


def resume_after_answer(root: Path, tid: str, q: dict, by: str) -> dict | None:
    target = answer_target(root, tid, q)
    if target != tid:  # ORCH-2509: the helper that asked from another ticket (the answer waits there)
        rec = runs.read(root, target)
        if runs.snapshot(root, rec=rec).alive or _status(root, target) in ("done", "dropped"):
            return None
        return None if _answer_held(root, target) else _start_for_answer(root, target, by)
    asker = _resume_asker(root, tid, q)
    if asker is None or _answer_held(root, tid):
        return None
    return _start_for_answer(root, tid, by, prepare=_goes_on_preparing(root, tid, q))


def send(
    root: Path,
    tid: str,
    by: str,
    text: str,
    kind: str = "message",
    *,
    pid: str | None = None,
    starts: bool = True,
) -> dict:
    """Queue a message for the agent. The words are always put into the ticket's pending input first and never
    typed into the session: only the fixed notice line is, and only when the tool is up and idle at its prompt
    (deliver). Starting up, first-run screens, a busy or waiting session: it stays queued and goes in at
    the next turn end or start. The answer says which: delivered (n > 0, queued False) or queued.
    starts=False: waiting, it never starts a helper (runs.pending_add)."""
    tickets.load(root, tid)
    if tickets.is_manager(root, tid) and (tickets.acting_by_helper() or not brake.is_person(by)):
        from orch import managercost

        # a chat a person opened past the limit stays open (ORCH-6797): only a person gives it work
        if (now := managercost.today(root))["state"] == "full":
            raise Refused(managercost.words(now))
    if kind == "answer":
        text = _fit_answer(text, tid)
    item = runs.pending_add(root, tid, by, kind, text, pid=pid, starts=starts)
    rec = runs.read(root, tid)
    if not runs.snapshot(root, rec=rec).alive:
        return {"id": item["id"], "delivered": 0, "queued": True, "state": "none"}
    n = deliver(root, tid) if rec.get("mode") == "live" else 0
    rec = runs.read(root, tid) or rec
    if not n and rec.get("mode") == "live" and rec.get("submit") and not rec["submit"].get("stale"):
        # the wrapper's watcher typed the notice between our queueing and our deliver(): a notice is out and
        # not yet taken, and the agent reads everything waiting when it takes it, so this input is sent too
        n = 1
    if (
        not n
        and rec.get("mode") == "live"
        and item["id"] not in {i["id"] for i in runs.undelivered(root, tid)}
    ):
        n = 1  # the notice went out and the agent already read this input: sent, not queued
    state = (rec.get("live") or {}).get("state", rec["mode"])
    return {"id": item["id"], "delivered": n, "queued": not n, "state": state}


INPUT_MAX = 8000  # runs._pending_add_locked: the most one input may hold


def _fit_answer(text: str, tid: str) -> str:
    """An answer has no length limit, a helper's input has one. A longer answer was refused here, and the
    commands that save an answer swallow that (the answer is saved): a helper at work never heard of it. The
    whole answer is on the ticket, so the input holds its beginning and where the rest is."""
    text = (text or "").strip()
    if len(text) <= INPUT_MAX:
        return text
    rest = f" ... (cut: the answer is longer; read all of it with: orch ticket show {tid})"
    return text[: INPUT_MAX - len(rest)].rstrip() + rest


def send_text(result: dict, tid: str) -> str:
    if result["delivered"]:
        return "Sent."
    if result["state"] == "none":
        return f"Queued. Nothing is working on {tid} now; it goes in when you start it: orch run start {tid}"
    return "Queued. It goes in when the helper is ready for it (after this step)."


# ---------------------------------------------------------------- attach, stop, cleanup


def attach(root: Path, tid: str, watch: bool) -> None:
    rec = runs.read(root, tid)
    if rec and rec.get("mode") != "live" and runs.snapshot(root, rec=rec).alive:
        log = f" Or follow its output: tail -f {rec['log']}" if runs.log_file(root, rec) else ""
        # Focus is named only where it is on: `orch focus open` is refused in every other workspace
        watch_it = (
            f"Watch it in Focus: orch focus open {tid}."
            if "focus" in addons.active(root)
            else f"See what it does: orch run status {tid}."
        )
        raise Refused(
            f"The helper on {tid} works one step at a time, so there is no live session to open. "
            f"{watch_it}{log}"
        )
    if not rec or rec.get("mode") != "live" or not session_exists(root, tid):
        why = "" if tmux_bin() else " Live sessions need tmux, which is not installed here."
        raise Refused(f"No live session on {tid}.{why} Start one: orch run start {tid}")
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    rest = ["-L", termserver.where(root, tid), "attach", "-t", target(tid)] + (["-r"] if watch else [])
    if tmux_bin() == BUILTIN:  # orch's own host (Windows): Ctrl+B then D leaves, the helper keeps running
        raise SystemExit(subprocess.call([*host_argv(), *rest], env=env))
    os.execvpe(tmux_prog(), ["tmux", *rest], env)  # the program found also off PATH; its name stays tmux


NOT_STOPPED = (
    "orch could not stop the helper: taskkill.exe is missing from the Windows system folder. "
    "Close the helper's window or end its process in Task Manager, then run the stop again."
)


def _close(root: Path, rec: dict, interrupt: bool) -> None:
    """End the agent, its tmux session and the claim. The work done stays; so does the session id."""
    tid, run = rec["ticket"], rec["run"]
    now = runs.read(root, tid)
    if now and now["run"] != run:
        return  # a new run took over meanwhile: it is not ours to stop
    from orch import runtoken

    named, rec = rec, runtoken.with_processes(root, tid, rec)
    if rec.get("mode") != "live" and (pid := runtoken.unnoted(named, rec)):
        raise Refused(
            f"Nothing was stopped: orch has no note that it started process {pid}, which this run names. "
            f"If it is the helper, end it yourself, then: orch run release {tid}"
        )
    # ORCH-2502: everything the run started (the tool's MCP servers, their browsers), read before the
    # terminal is closed: once the tool is gone nothing says any more whose they were
    tree: list[int] = []
    if os.name != "nt":
        with contextlib.suppress(Exception):
            roots = [
                p
                for p, started in (
                    (rec.get("pid"), rec.get("pid_started")),
                    (rec.get("agent_pid"), rec.get("agent_pid_started")),
                )
                if runs._running(p, started)
            ]
            tree = runs._below(roots, runs._ps_table() or []) if roots else []
    if rec.get("mode") == "live" and session_exists(root, tid):
        if interrupt:
            for k in adapters.load(rec["agent"], root).get("live", {}).get("interrupt_keys") or []:
                tmux(root, "send-keys", "-t", target(tid), k)
            time.sleep(PASTE_DELAY)
        tmux(root, "kill-session", "-t", target(tid))
    for pid, started in (
        (rec.get("pid"), rec.get("pid_started")),
        (rec.get("agent_pid"), rec.get("agent_pid_started")),
    ):
        now = runs.read(root, tid)
        if now and now["run"] != run:
            return
        if runs._running(pid, started) and runs.kill_tree(pid) is False:  # Windows without taskkill.exe
            raise Refused(NOT_STOPPED)  # the claim stays: the helper still runs, never "Stopped"
    if tree:
        with contextlib.suppress(Exception):
            runs._end_pids([p for p in tree if p not in (rec.get("pid"), rec.get("agent_pid"))], 2.0)
    if rec.get("mode") == "live":  # ORCH-4850: the wrapper is gone before its own last look at the spend
        from orch import livespend

        with contextlib.suppress(Exception):
            livespend.finish(root, run)
    runs.release(root, tid, run, stopped=True)
    runs.settle(root, tid, f"agent:{rec.get('agent')}", ignore_input=True)  # what waits stays queued
    (runs.run_dir(root) / f"hooks-{run}.json").unlink(missing_ok=True)


def _held_path(root: Path, tid: str) -> Path:
    tickets.ticket_path(root, tid)  # id shape check
    return runs.run_dir(root) / "stop-held" / f"{tid}.json"


HELD_MAX = 64 * 1024  # a hold file larger than this is no hold
AUTOMATION_BY = "agent:automation"  # the automation host's own starts (orch_automation.orchcli.BY)
MANAGER_BY = "agent:orch-manager"  # the Manager's starts (managerrights); agent:manager is anyone's name
MANAGED = (MANAGER_BY, "agent:watchdog")  # they begin only while the Manager may start them (refuse_managed)


def _held_dir_ok(path: Path) -> bool:
    """The stop-held folder is a real folder, never a link (a link = no hold, nothing written)."""
    try:
        return stat.S_ISDIR(os.lstat(path.parent).st_mode)
    except OSError:
        return False


def stop_held(root: Path, tid: str, pending: list[str]) -> list[str]:
    """Ids of a person's input that waited when a person stopped the run (`orch run stop`): the automation
    host does not restart the ticket for them. Only ids still pending count; new input is never held. Read
    only (status never rewrites it): a link, a non-regular or oversized file, or ids that are not a list of
    strings = no hold."""
    path = _held_path(root, tid)
    if not _held_dir_ok(path):
        return []
    flags = (
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    )
    try:
        if stat.S_ISLNK(os.lstat(path).st_mode):  # no O_NOFOLLOW on Windows
            return []
        fd = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return []
            raw = os.read(fd, HELD_MAX + 1)
        finally:
            os.close(fd)
    except OSError:
        return []
    if len(raw) > HELD_MAX:
        return []
    try:
        held = json.loads(raw).get("ids")
    except Exception:  # bad JSON, a nesting too deep (RecursionError), not an object: no hold
        return []
    if not isinstance(held, list) or not all(isinstance(i, str) for i in held):
        return []
    return [i for i in held if i in pending]


def _write_held(root: Path, tid: str, ids: list[str], stopped: bool = False) -> None:
    """Hold these ids (none: remove the hold; stopped: keep the file with no ids, the mark that a person
    stopped this helper, ORCH-5709). Best effort: a hold that can not be written never breaks a stop.
    Called under the ticket's run lock."""
    path = _held_path(root, tid)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not _held_dir_ok(path):
            return
        if ids or stopped:
            runs._atomic(path, json.dumps({"ids": ids}) + "\n")
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def clear_held(root: Path, tid: str) -> None:
    """An explicit start (a person, Focus, the CLI; not the automation's own start) ends the hold."""
    path = _held_path(root, tid)
    if _held_dir_ok(path) and os.path.lexists(path):
        with contextlib.suppress(OSError), runs.locked(root, tid):
            path.unlink(missing_ok=True)


def _held_mark(root: Path, tid: str) -> dict | None:
    """The stop-held file of a ticket: None when there is none, {} when it cannot be read."""
    path = _held_path(root, tid)
    if not (_held_dir_ok(path) and os.path.lexists(path)):
        return None
    try:
        if not path.is_symlink() and path.is_file() and path.stat().st_size <= 100_000:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def person_stopped(root: Path, tid: str) -> bool:
    """ORCH-5709: a person stopped this ticket's helper and no run began since."""
    mark = _held_mark(root, tid)
    return mark is not None and mark.get("ran") is not True


def note_ran(root: Path, tid: str) -> None:
    """ORCH-5709: a run that begins, however it was started, ends a person's earlier Stop: else a helper
    that is gone after it would be hidden for good. The held input stays held (stop_held). Called under
    the ticket's run lock."""
    mark = _held_mark(root, tid)
    if mark:
        with contextlib.suppress(OSError):
            runs._atomic(_held_path(root, tid), json.dumps({**mark, "ran": True}) + "\n")


def stop(root: Path, tid: str, hold: bool = False, run: str | None = None) -> bool:
    """Stop the run on `tid`. `hold`: a person stopped it (`orch run stop`, also `--by focus`): the person's
    input waiting now does not restart the ticket by itself (stop_held). ORCH-5709: the hold file is kept
    also when no input waits (no ids): it is the mark that a person stopped this helper, so nothing continues
    the ticket by itself and no list names it as work that stopped, until a person starts it (clear_held).
    Every other stop holds nothing. `run`: only that run (a Stop from the phone, ORCH-5928), never another."""
    with runs.locked(root, tid):  # the run we stop is the one that holds the claim now
        rec = runs.read(root, tid)
        if run is not None and (not rec or rec.get("run") != run):
            return False
        if rec:
            if hold:
                try:
                    # an unread first prompt gives back what it held, so the Stop holds that too (ORCH-6641)
                    runs._drop_start_prompts_locked(root, tid)
                    _write_held(root, tid, [i["id"] for i in runs.human_waiting(root, tid)], stopped=True)
                except Exception:  # a corrupt queue never stops the stop
                    pass
            rec["stop_requested"] = tickets.now()
            runs._write(root, rec)
    if not rec:
        if session_exists(root, tid):  # a session without a claim: nothing may be left running
            tmux(root, "kill-session", "-t", target(tid))
            return True
        return False
    _close(root, rec, interrupt=True)
    start_waiting(root)
    return True


def interrupt(root: Path, tid: str) -> bool:
    """Stop only the current step of a live session (`orch run interrupt`, Stop in Focus, ORCH-817): the
    tool's own interrupt keys go in once; the session, its claim and its conversation stay, and the helper
    waits for the next message. False when no live session is on. A tool with no interrupt keys is refused."""
    rec = runs.read(root, tid)
    if not rec or rec.get("mode") != "live" or not session_exists(root, tid):
        return False
    keys = adapters.load(rec["agent"], root).get("live", {}).get("interrupt_keys") or []
    if not keys:
        raise Refused(
            "This helper's tool has no key that stops one step. End the session instead: orch run stop."
        )
    for k in keys:
        tmux(root, "send-keys", "-t", target(tid), k)
    return True


def stop_hidden(root: Path) -> list[str]:
    """`orch stop`: also end the live sessions a person can not see in the ticket list: the hidden Chat
    (General) ticket's and those of tickets with waiting input (run/pending). Only an exact session name of
    such a ticket, on this workspace's own socket. Best effort: returns the ids stopped.
    ORCH-5709: waiting input is input no helper took yet. An input file stays for good once a ticket was
    ever sent something, so going by the file alone ended every such ticket's working helper on each
    `orch stop` and `orch restart`."""
    if tmux_bin() is None:
        return []
    ids: list[str] = []
    with contextlib.suppress(Exception):
        if (g := tickets.general_id(root)) is not None:
            ids.append(g)
        if (m := tickets.manager_id(root)) is not None:
            ids.append(m)
        # the empty helpers (ORCH-364, several since ORCH-3976): hidden from the ticket list like the Manager
        ids += [t["id"] for t in tickets.sessions_of(root, "empty")]
    d = runs.run_dir(root) / "pending"
    with contextlib.suppress(OSError):
        for f in sorted(d.glob("t_*.jsonl")):
            if f.is_file() and not f.is_symlink() and _input_waits(root, f.stem):
                ids.append(f.stem)
    done = []
    for tid in dict.fromkeys(ids):
        try:
            if session_exists(root, tid) and stop(root, tid):
                done.append(tid)
        except Exception:  # noqa: BLE001 - one stuck session never keeps the others running
            continue
    return done


def _input_waits(root: Path, tid: str) -> bool:
    """Input for this ticket that no helper took yet. What cannot be read counts as waiting (as before)."""
    try:
        return bool(runs.undelivered(root, tid))
    except Exception:  # noqa: BLE001
        return True


def stop_all(root: Path) -> list[str]:
    """`orch uninstall` (ORCH-2299): end everything orch started for this workspace: every helper session
    and run (the hidden Chat helper's and the Manager's too) and the sessions' own background program.
    Nothing waiting in line is started in its place. The run this command runs inside is never stopped from
    within. Returns the names of what was stopped (a ticket's key, or "Chat"); never raises."""
    names: list[str] = []
    inside = False
    for rec in records(root):
        tid = rec.get("ticket")
        try:
            if not isinstance(tid, str):
                continue
            if _inside_run(rec) or os.environ.get("ORCH_TICKET") == tid:
                inside = True
                continue
            was = runs.snapshot(root, rec=rec).state
            with runs.locked(root, tid):
                cur = runs.read(root, tid)
                if not cur or cur["run"] != rec["run"]:
                    continue
                cur["stop_requested"] = tickets.now()
                runs._write(root, cur)
            _close(root, cur, interrupt=True)
            if was != "dead":
                names.append(_session_name(root, tid))
        except Exception:  # noqa: BLE001 - one stuck run never keeps the others running
            continue
    if inside or tmux_bin() is None:
        return names
    for server in termserver.servers(root):
        with contextlib.suppress(Exception):  # sessions without a run record, then the program that held them
            left = tmux(root, "list-sessions", "-F", "#{session_name}", server=server)
            if left.returncode == 0:
                for sid in left.stdout.split():
                    name = _session_name(root, sid) if re.fullmatch(r"t_[a-z0-9]+", sid) else "a helper"
                    if name not in names:
                        names.append(name)
                tmux(root, "kill-server", server=server)
    return names


def _session_name(root: Path, tid: str) -> str:
    with contextlib.suppress(Exception):
        if tickets.is_general(root, tid):
            return "Chat"
        if tickets.is_manager(root, tid):
            return "the Manager"
    return ref(root, tid)


def _inside_run(rec: dict) -> bool:
    """This process runs inside the run's own process tree: the run's wrapper or agent pid (the identity
    stop() checks before it kills anything) is one of its ancestors. Unknown ancestry: False (ORCH_TICKET
    still keeps a run from stopping itself)."""
    from orch import record_hook  # the same ancestry the record hook proves a caller with

    mine = record_hook._ancestors()
    return mine is not None and any(
        isinstance(rec.get(k), int) and rec[k] in mine for k in ("pid", "agent_pid")
    )


def stop_closed(root: Path, tid: str, by: str | None) -> bool:
    """A person closed a ticket (done/dropped, tickets.apply_op): its live session stops now, so its agent
    writes nothing more into it (#542). Only for a person (`by` human:* outside an agent): an agent closing
    one ticket never stops another ticket's run, and an unknown closer stops nothing. The ticket is read
    again and must STILL be closed (a reopen in between wins). A one-shot run ends by itself (its copy waits
    for it); the run this command runs inside (ORCH_TICKET, or its process tree) is never stopped from within.
    stop() is the identity-checked path: it ends the run only while the claim is still the same run, kills a
    pid only when its recorded start time matches, and writes the run record, never the ticket's status (its
    settle only moves a Working ticket, a closed one stays). Never raises."""
    try:
        if not by or not by.startswith("human:") or tickets.agent_tool():
            return False
        if tickets.load(root, tid).get("status") not in tickets.CLOSED:
            return False
        rec = runs.read(root, tid)
        if not rec or rec.get("mode") != "live" or os.environ.get("ORCH_TICKET") == tid:
            return False
        if _inside_run(rec):
            return False
        return stop(root, tid)
    except Exception:  # noqa: BLE001
        pass
    return False


def stop_not_allowed(root: Path, people_ids=(), phones=()) -> list[str]:
    """After the owner removed a person or cut a phone (ORCH-1162): stop the running helpers that this change
    concerns and that could not be started now (people.start_allowed with the run's own `by`): one a removed
    person (`people_ids`) started, and one for a ticket a cut phone (`phones`) made. Other runs are left
    alone. The run this command runs inside is never stopped from within; stop() is the identity-checked path.
    Returns the tickets stopped; never raises."""
    done: list[str] = []
    try:
        mine = {f"human:{p}" for p in people_ids}
        for rec in records(root):
            tid = rec.get("ticket")
            try:
                if not isinstance(tid, str) or not runs.snapshot(root, rec=rec).held:
                    continue
                by = str(rec.get("by") or "")
                origin = ((tickets.load(root, tid).get("ext") or {}).get("relay")) or {}
                from_cut = origin.get("origin") == "phone" and origin.get("from") in phones
                if by not in mine and not from_cut:
                    continue
                ok, _ = people.start_allowed(root, tid, by)
                if ok or os.environ.get("ORCH_TICKET") == tid or _inside_run(rec):
                    continue
                if stop(root, tid):
                    done.append(tid)
            except Exception:  # noqa: BLE001 - one stuck run never keeps the others running
                continue
    except Exception:  # noqa: BLE001 - unreadable run folder: nothing stopped, the cut holds
        pass
    return done


ENV_FILE_SECONDS = (
    600  # the wrapper reads and removes its environment file first thing; past this nobody will
)


def drop_unread_env_files(root: Path) -> None:
    """Remove the environment file of a live start whose session never came up (ORCH-5173): it holds the
    starter's whole environment, keys included, and only the wrapper or the release removed it."""
    for f in runs.run_dir(root).glob("env-*.json"):
        with contextlib.suppress(OSError):
            if time.time() - f.lstat().st_mtime > ENV_FILE_SECONDS:
                f.unlink()


def cleanup(root: Path) -> list[str]:
    """Close live sessions that have waited (idle, or for a person) for more than the limit, and remove tmux
    sessions whose claim is gone (no daemon: this runs on every `orch run` call). The limit is [workspace]
    live_idle_minutes, an hour by default (the tool's prompt cache is gone by then), and FINISHED_IDLE_SECONDS
    once the ticket is in Review, Done or Dropped (ORCH-4721). The session id stays on the ticket: Continue
    resumes it, unless the ticket was finished or it was idle for a day (runs._session_over). A session with
    a command still running, or helpers of its own, stays open until that ends, at most a day."""
    drop_unread_env_files(root)
    limit = idle_seconds(root)
    closed = []
    with contextlib.suppress(Exception):
        termserver.tidy(root)
    for rec in records(root):
        if rec.get("mode") != "live":
            continue
        live = rec.get("live") or {}
        tid = rec["ticket"]
        st = runs.snapshot(root, rec=rec).state
        if st == "dead":
            if runs.check_start_timeout(root, tid):  # its start died at once: says why
                continue
            now = runs.read(root, tid)
            if now and now["run"] != rec["run"]:  # it was started again just now: that session stays
                continue
            if session_exists(root, tid):
                tmux(root, "kill-session", "-t", target(tid))
            continue
        if st == "alive" and (
            live.get("state") == "starting" or (live.get("state") == "attention" and not live.get("why"))
        ):
            check_starting(root, rec)  # a login/trust screen also hides behind a tool notice (attention)
            if live.get("state") == "starting":
                continue
        if st != "alive" or live.get("state") not in ("idle", "attention") or runs.undelivered(root, tid):
            continue
        try:
            idle = time.time() - runs._parse(live["since"])
        except (KeyError, ValueError):
            continue
        # ORCH-4721 (owner, 22 Dec): a session ends at Review. The few minutes are for a quick word right
        # after it; a later one starts fresh from the ticket. Attention (a dialog) keeps the hour.
        short = live.get("state") == "idle" and _finished(root, tid)
        lim = min(limit, FINISHED_IDLE_SECONDS) if short else limit
        if not idle > lim:
            continue  # not due: the costly looks below (its transcript, up to 16 MB) wait (ORCH-3723)
        over = idle > max(limit, runs.SESSION_IDLE_MAX)  # ORCH-4721: idle a day ends it whatever still runs
        running = _running_commands(rec)
        if not over and running:
            continue  # a command it started still runs: a close would kill it (ORCH-221, ORCH-5918)
        if not over and _keeps_busy(root, rec):
            continue  # its own helpers still run in the background, or a person talks to it (ORCH-267)
        if _claim_close(root, rec, short and idle <= limit):
            try:
                _close(root, rec, interrupt=False)
            except Exception:  # the close failed: input may go in again; the next cleanup tries again
                _unclaim_close(root, rec)
                continue
            closed.append(tid)
            if running:  # only after the day limit: say what was stopped with it
                with contextlib.suppress(Exception):
                    text = f"Helper ended after a day idle. Stopped with it: {', '.join(running)}"
                    tickets.log(root, tid, text, "orch")
    start_waiting(root)  # a ticket that moved to Review/Done/Dropped may have freed a slot
    return closed


def _claim_close(root: Path, rec: dict, needs_finished: bool = False) -> bool:
    """Right before an idle close: under the run lock, the run must still be the same, still idle (or waiting
    for a person) since the same moment, with nothing waiting to go in. It is then marked closing, so
    deliver() pastes nothing more into it; a message sent meanwhile stays waiting for the next start."""
    tid = rec["ticket"]
    with runs.locked(root, tid):
        now = runs.read(root, tid)
        if not now or now["run"] != rec["run"] or not runs.snapshot(root, rec=now).alive:
            return False
        if (now.get("live") or {}) != (rec.get("live") or {}) or runs.undelivered(root, tid):
            return False
        if needs_finished and not _finished(root, tid):  # sent back to Working meanwhile
            return False
        now["closing"] = tickets.now()
        runs._write(root, now)
    return True


def _unclaim_close(root: Path, rec: dict) -> None:
    with runs.locked(root, rec["ticket"]):
        now = runs.read(root, rec["ticket"])
        if now and now["run"] == rec["run"] and now.pop("closing", None):
            runs._write(root, now)


def check_starting(
    root: Path, rec: dict, now: float | None = None, answered: list[str] | None = None
) -> str | None:
    """A live run whose tool has not said it is up: if its pane shows a screen the adapter knows that waits
    for a person, or it is still not up after STARTUP_SECONDS, mark it as waiting for a person, with why.

    Only the run's own wrapper passes `answered` (see watch_start): it then answers a harmless first-run
    screen (adapter live.screens with answer) by sending those keys to this run's own pane, at most once per
    screen per run. A folder screen (trust this folder, add this folder) is answered only in a workspace set
    up with `orch init` (its consent), and only when the screen names a folder orch set up for this run
    (_names_own_folder). A login or any other screen is never answered.
    The tool's own hooks set the state again once it is up."""
    tid, run = rec["ticket"], rec["run"]
    try:
        age = (time.time() if now is None else now) - runs._parse((rec.get("live") or {})["since"])
    except (KeyError, ValueError):
        return None
    if age < 3:
        return None
    pane = tmux(root, "capture-pane", "-p", "-t", target(tid)) if session_exists(root, tid) else None
    scr = None
    if pane is not None and pane.returncode == 0:
        scr = adapters.screen(rec["agent"], root, pane.stdout, ref(root, tid))
    if scr and scr.get("answer"):
        if answered is None or scr["what"] in answered:
            scr = None  # the wrapper answers it (or already did: the tool is still redrawing)
        elif not scr.get("folder") or _names_own_folder(
            root,
            scr.get("named"),
            runs.workdir_for(root, rec, rec.get("ticket")),
            rec.get("ticket") if scr["folder"] == "added" else None,
        ):
            for i, k in enumerate(scr["answer"]):
                if i:
                    time.sleep(PASTE_DELAY)
                tmux(root, "send-keys", "-t", target(tid), k)
            answered.append(scr["what"])
            _note_screen(root, tid, run)
            return None
    note = scr["say"] if scr else None
    if note is None and age >= STARTUP_SECONDS and (rec.get("live") or {}).get("state") == "starting":
        label = adapters.load(rec["agent"], root)["label"]
        note = (
            f"{label} has not started up after {STARTUP_WORDS}. "
            f"Open the live session to see why: orch run attach {ref(root, tid)}"
        )
    if note is None:
        return None
    with runs.locked(root, tid):
        cur = runs.read(root, tid)
        lv = cur.get("live") or {} if cur else {}
        if (
            cur
            and cur["run"] == run
            and (
                lv.get("state") == "starting"
                or (lv.get("state") == "attention" and not lv.get("why") and not cur.get("up"))
            )
        ):
            cur["live"] = {"state": "attention", "since": tickets.now(), "why": note}
            runs._write(root, cur)
            tickets.wait_for_start(root, tid, note, f"agent:{rec['agent']}")
    return note


def _note_screen(root: Path, tid: str, run: str) -> None:
    """orch just answered a first-run screen: the time it takes the tool to come up after that is not counted
    against the input window (retry_deliver measures from this moment)."""
    with contextlib.suppress(Exception), runs.locked(root, tid):
        cur = runs.read(root, tid)
        if cur and cur["run"] == run:
            cur["screens_at"] = tickets.now()
            runs._write(root, cur)


def _names_own_folder(
    root: Path, named: str | None, work: Path | None = None, added_for: str | None = None
) -> bool:
    """The folder the screen asks about (`named`, from adapters.screen: the whole path, unwrapped) is one orch
    itself set up for this run: the folder it works in, or with `added_for` (a ticket; the screen asks about
    an added folder, ORCH-5695) only that ticket's own copy folder, which orch made and hands to the tool as
    an added folder, and the folder of that ticket's space (runs.space_access). Any other folder is the
    person's to answer."""
    if not named or not adapters.orch_folder(root):
        return False
    own = [work or root]
    if added_for is not None:
        from orch import spacefolder, worktrees

        own = [worktrees.group_for(root, added_for), spacefolder.of_ticket(root, added_for)]
    # the whole path or nothing: a path that wrapped at one of its own spaces does not match, a person answers
    return any(named in {str(p), str(p.resolve())} for p in own if p is not None)


def trust_start_folders(root: Path, tid: str, name: str, work: Path, sub: dict | None = None) -> list[str]:
    """Before a live start: every folder orch hands to the tool is marked trusted where the tool looks for it
    (adapters.trust_folder), so the helper never stops on the tool's trust question for a folder orch set up:
    the workspace, the copy the run works in, and the ticket's own copy folder that goes in as an added
    folder (ORCH-5188). ORCH-5695: a run on a stored subscription reads the account's own tool folder, not
    the usual one, so the same goes in there too. Never blocks a start: a screen the tool still shows is
    answered or explained by check_starting. Returns what trust_folder said, for tests."""
    from orch import acctrun, worktrees

    homes: list[dict | None] = [None]
    with contextlib.suppress(Exception):
        var = ((adapters.load(name, root).get("live") or {}).get("trust") or {}).get("dir_env")
        if var and sub:
            homes += [{var: str(d)} for d in acctrun.own_folders(name, sub, root)]
    folders: list[tuple[Path, Path | None]] = [(root, None)]
    with contextlib.suppress(Exception):
        if work != root:
            folders.append((work, None))
        elif group := worktrees.group_for(root, tid):
            folders.append((group, root))  # given to the tool with --add-dir (runs.store_access)
    said = []
    for env in homes:
        for folder, copy_of in folders:
            try:
                said.append(adapters.trust_folder(name, folder, env, copy_of=copy_of))
            except Exception:
                said.append("skipped")
    return said


def watch_start(root: Path, tid: str, run: str, name: str, proc: subprocess.Popen) -> list[str]:
    """In the pane's wrapper, while the tool starts up: pass its harmless first-run screens (check_starting
    with answers) so nobody has to open the live session, and say so once in the ticket history. Ends when
    the tool is up (a hook changed the state), waits for a person, ends, or after STARTUP_SECONDS."""
    answered: list[str] = []
    if not any(s.get("answer") for s in (adapters.load(name, root).get("live") or {}).get("screens") or []):
        return answered
    end = time.time() + STARTUP_SECONDS + 5
    while proc.poll() is None and time.time() < end:
        rec = runs.read(root, tid)
        if not rec or rec["run"] != run:
            break
        if (rec.get("live") or {"state": "starting"}).get("state") != "starting":
            break
        if rec.get("live") and check_starting(root, rec, answered=answered) is not None:
            break
        time.sleep(1)
    if answered:
        label = adapters.load(name, root)["label"]
        with contextlib.suppress(Exception):
            tickets.log(
                root, tid, f"Answered {label}'s first-run screens ({', '.join(answered)}).", f"agent:{name}"
            )
    return answered


def restart_after_give_up(root: Path, tid: str, name: str) -> dict | None:
    """The live session gave up on its input (retry_deliver / check_submit): start the agent once more, now
    one step at a time (the kept input has live_retry, so the start is oneshot: it cannot give up again). Only
    for a run orch ended itself (rec["restart"]), never after a person's Stop. Returns the start result.
    While automation is paused nothing starts (the input stays queued)."""
    if brake.paused(root) is not None:
        return None
    try:
        result = runs.start(root, tid, AUTOMATION_BY)
    except Exception as e:  # the ticket then says so; the input stays queued
        if isinstance(e, runs.Busy) and e.extra.get("held"):
            return None  # it waits in line (ORCH-2502) and starts by itself: nothing for a person to press
        with contextlib.suppress(Exception):
            tickets.log(
                root, tid, f"The helper could not be started again by itself: {e}. Press Continue.",
                f"agent:{name}",
            )  # fmt: skip
        return None
    return result


def _own_rank(root: Path, tid: str) -> int:
    """ORCH-813: the priority a person set on the ticket as 0 (high), 1 (normal) or 2 (low)."""
    with contextlib.suppress(Exception):
        return PRIORITIES.index(tickets.priority(tickets.load(root, tid)))
    return PRIORITIES.index("normal")


def _line_rank(root: Path, tid: str, items: list[dict]) -> int:
    """ORCH-813: a waiting ticket's place in line. The priority a person set on the ticket, raised by a start
    that asked for a higher one (orch run start --priority, a red develop, a repair of a pull request the
    merge queue dropped). Without one set by a person, the starts decide as before (the highest asked, normal
    when none asked)."""
    asked = [_rank(i) for i in items]
    with contextlib.suppress(Exception):
        t = tickets.load(root, tid)
        if t.get("priority") in PRIORITIES:
            return min([PRIORITIES.index(t["priority"])] + [r for r in asked if r < 1])
    return min(asked)


_SLOT_ITEMS: dict[str, tuple[tuple, list[dict]]] = {}  # pending file -> (its stat, its queued starts)
SETTLED_SECONDS = 2.0  # a pending file written longer ago than this is trusted by its stat alone


def _slot_items(root: Path, tid: str, f: os.DirEntry, now: float) -> list[dict]:
    """The ticket's undelivered starts that wait for a slot. ORCH-3584: the line is asked on every dashboard
    state request, and a busy workspace keeps thousands of pending files (2,700 here: 0.5 s a request),
    nearly all with nothing waiting. A file is read again only when its stat changed, or when it was written
    in the last SETTLED_SECONDS (a file system with coarse times could show two writes with the same stat)."""
    try:
        st = f.stat() if os.name != "nt" else os.stat(f.path)  # Windows: a listing has no inode
    except OSError:
        return []
    sig = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    hit = _SLOT_ITEMS.get(f.path)
    if hit is not None and hit[0] == sig and now - st.st_mtime_ns / 1e9 > SETTLED_SECONDS:
        return hit[1]
    try:
        with open(f.path, "rb") as fh:  # nearly every file names no slot: seen without reading its lines
            some = b"slots" in fh.read()
    except OSError:
        some = False
    items = [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"] if some else []
    _SLOT_ITEMS[f.path] = (sig, items)
    return items


# pending folder -> (its own stat, when it was looked through, [(ticket id, file, its queued starts)])
_QUEUED: dict[str, tuple[tuple, float, list[tuple[str, str, list[dict]]]]] = {}
QUEUED_SECONDS = 120.0  # a folder that never moves is looked through again after this long all the same


def _queued(root: Path, only: set[str] | None = None) -> list[tuple[str, str, list[dict]]]:
    """(ticket id, pending file, its undelivered starts that wait for a slot) of every ticket that has one.
    ORCH-5790: every pending file is written as a new one put in the old one's place (runs._atomic), so the
    folder's own time moves with each write. While it stands still the answer is the last one: at rest the
    time and size of 4,500 files were taken once per waiting ticket and per page request. Windows looks
    through the files each time, as before. `only`: a command of its own process has no last answer, so it
    names the tickets it asks about and the files of all others stay closed."""
    folder, now = os.fspath(runs.run_dir(root) / "pending"), time.time()
    sig = None
    if os.name != "nt":
        with contextlib.suppress(OSError):
            st = os.stat(folder)
            if now - st.st_mtime_ns / 1e9 > SETTLED_SECONDS:
                sig = (st.st_ino, st.st_mtime_ns)
    hit = _QUEUED.get(folder)
    if sig is not None and hit is not None and hit[0] == sig and 0 <= now - hit[1] < QUEUED_SECONDS:
        return hit[2]
    files = _pending_files(root)
    if only is not None:
        mine = ((f.name[: -len(".jsonl")], f) for f in files)
        return [(t, f.path, i) for t, f in mine if t in only and (i := _slot_items(root, t, f, now))]
    if len(_SLOT_ITEMS) > 4 * len(files) + 1000:  # files that went away (another workspace, pruned runs)
        _SLOT_ITEMS.clear()
    out = []
    for f in files:
        tid = f.name[: -len(".jsonl")]
        if items := _slot_items(root, tid, f, now):
            out.append((tid, f.path, items))
    if sig is None:
        _QUEUED.pop(folder, None)
    else:
        _QUEUED[folder] = (sig, now, out)  # the stat from before the look: a write during it is seen
    return out


def _pending_files(root: Path) -> list[os.DirEntry]:
    """The workspace's input files by name, from one listing (ORCH-5741: a path object and a pattern match per
    file were most of this look, asked on every dashboard state request while a ticket waits in line)."""
    try:
        with os.scandir(runs.run_dir(root) / "pending") as it:
            return sorted(
                (e for e in it if e.name.startswith("t_") and e.name.endswith(".jsonl")), key=lambda e: e.name
            )
    except OSError:
        return []


def waiting_line(
    root: Path, closed: list[str] | None = None, only: set[str] | None = None
) -> list[tuple[str, str]]:
    """Tickets whose live start waits for a free slot, in the order they start: priority (high, normal,
    low; _line_rank), then the ticket's own priority (two repairs at high: the more important ticket first),
    then the oldest first. [(ticket id, priority)]. A Done or Dropped ticket is never in it; `closed`
    collects those. `only`: these tickets and no others (an answer kept from before may name more)."""
    waiting = []
    for tid, path, items in _queued(root, only):
        if runs.snapshot(root, tid).held:
            continue
        if _status(root, tid) in ("done", "dropped"):
            # ORCH-2295: a closed ticket never starts by itself (ORCH-247), so it holds no place in line
            if closed is not None:
                closed.append(tid)
            continue
        if _waits_for_later(root, tid, items):
            continue  # ORCH-4530: it starts when its wait is over, not when a place is free
        rank = _line_rank(root, tid, items)
        with contextlib.suppress(OSError):
            waiting.append(
                (
                    rank,
                    _own_rank(root, tid),
                    items[0]["at"],
                    items[0].get("seq", 0),
                    os.stat(path).st_mtime_ns,
                    tid,
                )
            )
    return [(w[-1], PRIORITIES[w[0]]) for w in sorted(waiting)]


def leave_line(root: Path, tid: str, unnoted: bool = False) -> bool:
    """Take the ticket out of the line for a free helper place (ORCH-2295): its queued start is removed, so
    nothing starts it by itself. A person's own waiting messages stay. True when it stood in line.
    unnoted: only when orch noted none of it, so a helper wrote it (startnote)."""
    with runs.locked(root, tid):
        items = runs._pending_read(root, tid)
        if unnoted and startnote.line(root, tid, [i for i in items if i.get("via") == "slots"]):
            return False
        startnote.queued(root, tid, [])
        keep = [i for i in items if i.get("delivered_at") or i.get("via") != "slots"]
        if len(keep) == len(items):
            return False
        runs._pending_write(root, tid, keep)
        rec = runs.read(root, tid)
        if rec is not None and rec.get("pending") and not any(not i.get("delivered_at") for i in keep):
            rec["pending"] = False
            runs._write(root, rec)
        return True


def _start_held_by(root: Path, tid: str) -> str | None:
    """The add-on whose start hold the ticket waits on (startask.hold), else None."""
    with contextlib.suppress(Exception):
        t = tickets.load(root, tid)
        return (t.get("waiting_on") or {}).get("hold") if t.get("status") == "waiting" else None
    return None


def _takes_over(items: list[dict]) -> bool:
    """ORCH-5661: the start waiting in line was asked for with a take-over (again())."""
    return any(isinstance(i.get("start"), dict) and i["start"].get("take_over") is True for i in items)


def _outside_session(root: Path, tid: str, items: list[dict]) -> dict | None:
    """The live session outside orch that keeps the ticket's queued start waiting (ORCH-2510), else None:
    also None when the start was asked for with a take-over (ORCH-5661)."""
    return None if _takes_over(items) else holders.holder(root, tid)


REFUSED_TRIES = 3


def _give_up(root: Path, tid: str, since: str | None) -> None:
    """ORCH-6783: a start in line that orch refused REFUSED_TRIES times leaves the line: what refuses it does
    not pass by itself, and each try writes on the ticket."""
    lines = history.lines(root, tickets.load(root, tid))
    refused = [
        x for x in lines if " did not start: " in x.get("text", "") and x.get("at", "") >= (since or "")
    ]
    if len(refused) >= REFUSED_TRIES and leave_line(root, tid):
        tickets.log(
            root, tid, "Out of the line after 3 refused starts. Press Start once that is fixed.", "orch"
        )


def start_waiting(root: Path, quick: bool = False) -> list[str]:
    """Slots opened: start the tickets waiting in line, in priority order, while slots are free.
    quick (the pass of every minute, ORCH-4787): once an add-on holds one start, the other tickets it holds
    already are not asked about again, except every fifth minute (each question is a program of its own).
    A Chat an older orch put in line goes first and needs no free slot (ORCH-4785)."""
    started: list[str] = []
    quick = quick and int(time.time() // 60) % 5 != 0
    said_no: set[str] = set()
    closed: list[str] = []
    line = waiting_line(root, closed)
    for tid in closed:  # a place an older orch left for a ticket that is Done: it goes (ORCH-2295)
        with contextlib.suppress(Exception):
            leave_line(root, tid)
    # never held by the computer (may_start): first, so a held ticket ahead never ends the pass before them
    chats = {tid for tid, _ in line if tickets.is_general(root, tid) or tickets.is_manager(root, tid)}
    for tid in sorted((tid for tid, _ in line), key=lambda t: t not in chats):
        items = [i for i in runs.undelivered(root, tid) if i.get("via") == "slots"]
        if not items or runs.snapshot(root, tid).held:
            continue
        try:
            items = startnote.line(root, tid, items)
            if not items:
                leave_line(root, tid, unnoted=True)
                continue
        except (runs.Refused, OSError):  # the note cannot be read now: it stays in line
            continue
        by = line_by(items[0])
        if by in MANAGED:
            from orch import managerservice

            if managerservice.leave_if_over(root, tid):
                continue
        hold = may_start(root, tid, by, line=True)
        if hold and hold.whole_line:
            break
        if hold:
            continue  # ORCH-2502: a start no person made keeps waiting; a person's own behind it may go
        if _status(root, tid) in ("done", "dropped"):
            continue  # a Done ticket never gets a run by itself (ORCH-247); the person starts it by hand
        if quick and tid not in chats and _start_held_by(root, tid) in said_no:
            continue
        if _outside_session(root, tid, items) is not None:
            continue  # ORCH-2510: a live session outside orch works it; it starts once that session ends
        if _line_limit(root, tid):
            continue  # ORCH-4784: its account is used up; one behind it on another account may go
        phone, at = items[0].get("phone"), items[0].get("at")
        may = not phone or people.phone_may_start(root, str(phone), at)
        if not startrule.ask("in_line", None, sender=may):
            continue  # ORCH-1161: the phone that asked for it was cut, unpaired or tied again meanwhile
        prepare = all(i.get("prepare") for i in items)  # Save without starting (ORCH-738)
        with contextlib.suppress(Exception):
            if prepare:
                answered = any(isinstance(i.get("start"), dict) and i["start"].get("answered") for i in items)
                if (
                    runs.start_prepare(root, tid, by, answered=True)
                    if answered  # ORCH-4155: Prepare goes on with the person's answer
                    else runs.start(root, tid, by, prepare=True)
                ).get("skipped"):
                    continue  # a guard said no (ORCH-741); its place in line is gone
            else:
                s = next((i["start"] for i in items if isinstance(i.get("start"), dict)), {})
                kw: dict = {"mode": s.get("mode") if s.get("mode") in ("live", "oneshot") else "live"}
                if isinstance(s.get("agent"), str):
                    kw["agent"] = s["agent"]
                if s.get("fresh") is True:
                    kw["fresh"] = True
                if isinstance(s.get("allow"), list):
                    kw["allow"] = s["allow"]
                if isinstance(s.get("credit"), dict):
                    kw["credit"] = s["credit"]
                if isinstance(s.get("model"), str):
                    kw["model"] = s["model"]
                if _takes_over(items):
                    kw["take_over"] = True  # ORCH-5661: the take-over it was asked with
                if isinstance(s.get("retry_of"), str):
                    kw["_retry_of"] = s["retry_of"]  # ORCH-5512: the one retry stays the only one
                runs.start(root, tid, by, **kw)
            started.append(tid)
        if tid not in started:
            with contextlib.suppress(Exception):
                _give_up(root, tid, items[0].get("at"))
        if quick and tid not in started and (name := _start_held_by(root, tid)):
            said_no.add(name)
    return started


def line_status(root: Path) -> dict | None:
    """For Home (ORCH-266): the tickets waiting in line and why none starts now, or None when nothing waits.
    {"waiting": [ticket ids in start order], "why": plain reason or None, "limit": the helper limit when
    that is what holds them, "stands": since when nobody started although a place is free (standstill.line) or
    None}. The short pause between two starts is not a reason: it passes within seconds."""
    waiting = [tid for tid, _ in waiting_line(root)]
    if not waiting:
        return None
    from orch import standstill

    hold = line_why(root, waiting[0])
    if hold and hold.why == JUST_STARTING:
        why, limit = line_hold(root, waiting[0]), None
    else:
        why, limit = (hold.why, hold.limit) if hold else (None, None)
    stands = None if limit else standstill.line(root, waiting, why)
    return {"waiting": waiting, "why": why, "limit": limit, "stands": stands}


def hold_text(rec: dict) -> str | None:
    """The plain reason a live run waits before orch types into its window, or None when nothing holds it."""
    return HOLD_WORDS.get((rec.get("hold") or {}).get("why"))


def line(rec: dict, root: Path | None = None) -> str:
    """One plain sentence about a live run, for `orch run status`."""
    state = (rec.get("live") or {}).get("state", "starting")
    if hold_text(rec):
        return hold_text(rec)
    if (rec.get("live") or {}).get("why"):
        return rec["live"]["why"]
    words = {
        "starting": "starting up",
        "idle": "waiting for input",
        "working": "working",
        "attention": "waiting for your OK",
    }
    asks = (rec.get("live") or {}).get("asks") if state == "attention" else None
    if asks:
        words["attention"] = f"waiting for your OK on the screen: {asks}"
    name = ref(root, rec["ticket"]) if root is not None else rec["ticket"]
    return f"In a live session ({words.get(state, state)}). See it: orch run attach {name}"
