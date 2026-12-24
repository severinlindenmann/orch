"""orch work-check: one plain line when files changed and no ticket covers them. Pure reading, never blocks.

Changed = a file in the work folder newer than the last ticket event of this workspace. Active = an open
ticket with a live run or claim (an orch-started run, or a hand-started agent that claimed one).

Safety (the folder may be a repo someone else prepared):
- git only LISTS files (`ls-files`, `rev-parse`). It never compares or filters content, so no clean/smudge
  filter, textconv or diff driver of the repo can run (`git status` and `git diff` stat-compare and then
  compare content, which runs those filters). Fixed argv lists, no shell, GIT_* removed, hooks/fsmonitor/
  untracked cache off: all of it is orch.safegit.run_bytes, the one git runner.
- orch decides "changed" itself from lstat (mtime), never follows a link and never reads a file.
- Any error, a timeout or a cap (too many files, too slow) means silence.

Once per change set (hook mode only): a marker file `.orch/run/work-check/<hash of the change set>` is created
exclusively; whoever creates it prints, a second fire (the same hook in two settings files, or the next turn)
finds it and stays quiet.

`--hook <tool>` speaks that tool's hook protocol, all of it data in agents/reminder.json
(`reminder_hooks` events, `reminder.output` template, `reminder.skip` names): the event comes on
stdin as JSON, the line goes out as the template says, the exit code is always 0 (exit 2 would block
the person's prompt), a watchdog (started in __main__ before the heavy imports, and again here) ends
the process after HARD_TIMEOUT seconds.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import sys
import threading
import time
from pathlib import Path

LINE = (
    'orch: files changed last turn and no ticket is open: record it with orch ticket new "<title>" '
    "or orch run claim <id>."
)
TIMEOUT = 3.0  # seconds for the whole scan
HARD_TIMEOUT = 4.0  # the hook process ends here whatever it is doing
MAX_FILES = 20000
MAX_LIST = 16 * 1024 * 1024
# each tool's own setup names (its settings folder, skill links, local instruction file) come from its
# `reminder.skip` data
SKIP_DIRS = (".orch", ".git", "node_modules", ".venv", "__pycache__", "dist", "build")
SKIP_FILES = ("AGENTS.orch.md",)
KEEP_MARKERS = 20
_NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


class _Stop(Exception):
    """A cap or the deadline: the answer is silence."""


def _tool_skips() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(folders, files) every built-in tool's data asks to leave out of the scan, plus the fixed ones."""
    from orch import adapters

    dirs, files = list(SKIP_DIRS), list(SKIP_FILES)
    for n in adapters.builtin_names():
        for name in (adapters.load(n).get("reminder") or {}).get("skip") or []:
            (dirs if not name.endswith(".md") else files).append(name)
    return tuple(dict.fromkeys(dirs)), tuple(dict.fromkeys(files))


def _git(root: Path, args: list[str], deadline: float) -> tuple[int, bytes] | None:
    """(rc, stdout) of a read-only listing through safegit; None = no usable git (the folder is walked
    instead). A timeout stops the scan. safegit is imported here: the hook only needs it in a git folder."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise _Stop
    try:
        from orch import safegit

        rc, out, _ = safegit.run_bytes(args, root, left, max_bytes=MAX_LIST, read_only=True, filters=False)
    except Exception:  # noqa: BLE001 - the hook never fails: no safegit means "no git", the folder is walked
        return None
    if rc in (124, 123):  # timeout, or a listing over MAX_LIST (safegit.TOO_LONG)
        raise _Stop
    if rc in (125, 126, 127):
        return None  # no trusted git (or refused): the folder is walked instead
    return rc, out


def _exclude() -> list[str]:
    return [f":(exclude,glob)**/{d}/**" for d in _tool_skips()[0] if d != ".git"]


def _git_names(root: Path, deadline: float) -> list[str] | None:
    """Tracked and untracked-not-ignored paths, as git lists them; None = not a git folder (or no git)."""
    r = _git(root, ["rev-parse", "--is-inside-work-tree"], deadline)
    if r is None or r[0] != 0:
        return None
    out: list[str] = []
    for extra in ([], ["--others", "--exclude-standard"]):
        r = _git(root, ["ls-files", "-z", *extra, "--", ".", *_exclude()], deadline)
        if r is None or r[0] != 0:
            raise _Stop
        out += [os.fsdecode(n) for n in r[1].split(b"\0") if n]
    return list(dict.fromkeys(out))


def _walk_names(root: Path, deadline: float) -> list[str]:
    """No git: every regular file below root, skipping the skipped folders; links are never followed."""
    skip_dirs = _tool_skips()[0]
    out: list[str] = []
    stack = [""]
    while stack:
        if time.monotonic() > deadline:
            raise _Stop
        rel = stack.pop()
        try:
            with os.scandir(root / rel if rel else root) as it:
                for e in it:
                    path = f"{rel}/{e.name}" if rel else e.name
                    if e.is_symlink():
                        continue
                    if e.is_dir(follow_symlinks=False):
                        if e.name not in skip_dirs:
                            stack.append(path)
                    else:
                        out.append(path)
                        if len(out) > MAX_FILES:
                            raise _Stop
        except OSError:
            continue
    return out


def last_event(root: Path) -> float | None:
    """Time (epoch seconds) of the newest ticket event of this workspace; else when orch was set up here.

    From the ticket index (ORCH-4802: this runs before every message to a helper, and reading and parsing
    every ticket took over a second at 3,000). A file the index has no row or no time for is read here."""
    from orch import ticketindex

    best = 0.0
    with ticketindex.reuse():
        unknown = ticketindex.without_row(root)
        for r in ticketindex.rows(root, include_hidden=True):
            at = r.get("event_at", "")  # a row without it says nothing (another orch version wrote the index)
            if at is None or isinstance(at, int | float):
                best = max(best, at or 0.0)
            else:
                unknown.append(f"{r['id']}.json")
        for name in unknown:
            best = max(best, _file_event(root, name) or 0.0)
    if best:
        return best
    try:
        return (root / ".orch" / ".gitignore").stat().st_mtime
    except OSError:
        return None


def _file_event(root: Path, name: str) -> float | None:
    """The newest event of a ticket file without an index row, when tickets.list_all would still list it."""
    from orch import ticketindex, tickets

    try:
        t = json.loads(tickets.read_text(tickets.tickets_dir(root) / name))
        if not isinstance(t, dict) or f"{t.get('id')}.json" != name:
            return None
        if tickets._newer_format(t) or tickets.shape_problem(t):
            return None
        return ticketindex.event_at(tickets.fill_missing(t))
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        return None


def changed_files(root: Path, since: float) -> list[tuple[str, int, int]] | None:
    """(path, size, mtime_ns) of the files newer than `since`, sorted; None = cannot tell (silent)."""
    deadline = time.monotonic() + TIMEOUT
    skip_dirs, skip_files = _tool_skips()
    try:
        names = _git_names(root, deadline)
        if names is None:
            names = _walk_names(root, deadline)
        if len(names) > MAX_FILES:
            return None
        out = []
        for n, rel in enumerate(names):
            if rel in skip_files or rel.split("/", 1)[0] in skip_dirs:
                continue
            if n % 256 == 0 and time.monotonic() > deadline:
                return None
            try:
                st = os.lstat(root / rel)
            except OSError:
                continue  # deleted since listed
            if stat.S_ISREG(st.st_mode) and st.st_mtime > since:
                out.append((rel, st.st_size, st.st_mtime_ns))
        return sorted(out)
    except _Stop:
        return None


def covered(root: Path) -> bool:
    """True when an open ticket has an active run or claim (nobody is left out of the record)."""
    from orch import runs, tickets

    for t in tickets.list_all(root):
        if t.get("status") not in tickets.OPEN_STATUSES:
            continue
        try:
            rec = runs.read(root, t["id"])
            if rec and runs.state(rec) in ("alive", "maybe-stale"):
                return True
        except Exception:
            continue
    return False


def own_ticket_open(root: Path) -> bool:
    """The environment of an orch-started run (ORCH_RUN + ORCH_TICKET) names a ticket that is open."""
    from orch import tickets

    if not os.environ.get("ORCH_RUN"):
        return False
    try:
        t = tickets.load(root, os.environ.get("ORCH_TICKET", ""))
    except Exception:
        return False
    return t.get("status") in tickets.OPEN_STATUSES


def check(root: Path) -> dict:
    """{"remind": bool, "files": n, "sig": hash|None, "line": str}. Never raises."""
    quiet = {"remind": False, "files": 0, "sig": None, "line": ""}
    try:
        if not (root / ".orch").is_dir() or (root / ".orch").is_symlink():
            return quiet
        since = last_event(root)
        if since is None:
            return quiet
        files = changed_files(root, since)
        if not files:
            return quiet
        if covered(root):
            return {**quiet, "files": len(files)}
        sig = hashlib.sha256(json.dumps(files).encode()).hexdigest()
        return {"remind": True, "files": len(files), "sig": sig, "line": LINE}
    except Exception:
        return quiet


def first_time(root: Path, sig: str) -> bool:
    """True for exactly one caller per change set (exclusive create of its marker). Error = False (silent)."""
    try:
        d = root / ".orch" / "run" / "work-check"
        for x in (root / ".orch", root / ".orch" / "run", d):
            if x.is_symlink() or (hasattr(x, "is_junction") and x.is_junction()):
                return False
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(d / sig[:32], os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
        os.close(fd)
    except OSError:
        return False
    with contextlib.suppress(OSError):  # keep the newest few markers only
        old = sorted(d.iterdir(), key=lambda p: p.stat().st_mtime)[:-KEEP_MARKERS]
        for p in old:
            if p.is_file() and not p.is_symlink():
                p.unlink()
    return True


def _read_event(
    events: tuple[str, ...],
    root_hint: list,
    names: dict | None = None,
    text: str | None = None,
    payload: list | None = None,
) -> str | None:
    """The hook's stdin JSON: returns the event name (None = not one of `events`), adds its cwd to root_hint.
    Reads in a thread: a stdin that never closes must not hang the hook. `text`: the payload already read (one
    process for all hooks of a tool step, ORCH-634). `payload`: gets the parsed JSON object, if any."""
    box: list[str] = [] if text is None else [text[:65536]]

    def read():
        with contextlib.suppress(Exception):
            box.append(sys.stdin.read(65536))

    if text is None:
        t = threading.Thread(target=read, daemon=True)
        t.start()
        t.join(1.0)
    names = names or {}
    event = names.get("default_event") or events[-1]  # nothing readable: the usual one
    try:
        data = json.loads(box[0]) if box and box[0].strip() else None
    except (ValueError, RecursionError):
        data = None
    if data is None and box and box[0].strip():  # cut off at 64 KB (a big tool result): find the event name
        key = re.escape(names.get("event", "hook_event_name"))
        m = re.search(rf'"{key}"\s*:\s*"([A-Za-z]{{1,40}})"', box[0])
        if m:
            event = m.group(1)
    if isinstance(data, dict):
        if payload is not None:
            payload.append(data)
        ev = data.get(names.get("event", "hook_event_name"))
        if isinstance(ev, str):
            event = ev
        cwd = data.get(names.get("cwd", "cwd"))
        if isinstance(cwd, str) and os.path.isabs(cwd) and os.path.isdir(cwd):
            root_hint.append(cwd)
    return event if event in events else None


def find_root(start: Path) -> Path:
    """The workspace of `start`: its own `.orch`, else the nearest one upwards, but only below a boundary we
    can see (a `.git` folder or the home folder) and owned by us: a `.orch` in a shared ancestor (/tmp,
    a drive root) is nobody's. No boundary found on the way up: only `start` itself counts."""
    home = Path.home()
    chain = []
    for p in (start, *start.parents):
        chain.append(p)
        if p == home or (p / ".git").exists():
            break
    else:
        chain = [start]

    def ours(o: Path) -> bool:
        try:
            if not o.is_dir() or o.is_symlink() or (hasattr(o, "is_junction") and o.is_junction()):
                return False
            return not hasattr(os, "getuid") or o.stat().st_uid == os.getuid()
        except OSError:
            return False

    for p in chain:
        if ours(p / ".orch"):
            return p
    return start


def _fill(node, event: str, line: str):
    if isinstance(node, str):
        return node.replace("{event}", event).replace("{line}", line)
    if isinstance(node, dict):
        return {k: _fill(v, event, line) for k, v in node.items()}
    if isinstance(node, list):
        return [_fill(v, event, line) for v in node]
    return node


def start_watchdog() -> threading.Timer:
    timer = threading.Timer(HARD_TIMEOUT, lambda: os._exit(0))
    timer.daemon = True
    timer.start()
    return timer


def input_notice(environ) -> str | None:
    """#1268: a one-step run learns at its next tool step that a person's input waits for it. Only for the
    run named by ORCH_RUN/ORCH_TICKET in the workspace ORCH_ROOT, only while that run holds the ticket in
    oneshot mode (a live session gets the notice typed at its prompt), once per set of waiting items. The
    line is the fixed notice (runs_live.notice_line): no person's words go into the agent's context."""
    run, tid, base = environ.get("ORCH_RUN"), environ.get("ORCH_TICKET"), environ.get("ORCH_ROOT")
    if not (run and tid and base) or not os.path.isabs(base):
        return None
    try:
        from orch import runs, runs_live

        if not runs_live._TID.fullmatch(tid):
            return None
        root = Path(base)
        rec = runs.read(root, tid)
        if not rec or rec.get("run") != run or (rec.get("mode") or "oneshot") != "oneshot":
            return None
        items = runs_live.oneshot_waiting(root, tid)
        if not items:
            return None
        ids = ",".join(sorted(str(i.get("id")) for i in items))
        sig = hashlib.sha256(f"input|{run}|{ids}".encode()).hexdigest()
        return runs_live.notice_line(tid, False) if first_time(root, sig) else None
    except Exception:  # noqa: BLE001 - a hook never gets in the agent's way
        return None


def stop_notice(environ, payload: dict | None, names: dict | None = None) -> str | None:
    """ORCH-1760: at the end of a turn of the run named by ORCH_RUN/ORCH_TICKET in ORCH_ROOT, the nudge line
    when the last reply asks the person something and the ticket has no open question, or (ORCH-4721) when
    tasks are open and nothing is asked or waited for; else None. Once per
    turn: a turn the hook already sent back (`stop_hook_active`) ends as it is, and the same reply never
    gets a second nudge. Only the questions the helper itself wrote go back to it."""
    run, tid, base = environ.get("ORCH_RUN"), environ.get("ORCH_TICKET"), environ.get("ORCH_ROOT")
    if not (run and tid and base) or not os.path.isabs(base) or not isinstance(payload, dict):
        return None
    names = names or {}
    try:
        from orch import askcheck, runs, runs_live

        if not runs_live._TID.fullmatch(tid) or payload.get(names.get("again", "stop_hook_active")) is True:
            return None
        root = Path(base)
        rec = runs.read(root, tid)
        if not rec or rec.get("run") != run:
            return None
        text = payload.get(names.get("reply", "last_assistant_message"))
        if not isinstance(text, str) or not text.strip():
            text = askcheck.last_reply_from_transcript(
                payload.get(names.get("transcript", "transcript_path"))
            )
        found = askcheck.nudge(root, tid, text)
        if not found:
            return _tasks_notice(root, tid, run, rec)
        sig = hashlib.sha256(f"stop|{run}|{text}".encode("utf-8", "replace")).hexdigest()
        if not first_time(root, sig):
            return None
        with contextlib.suppress(Exception):  # a live run works on: never idle, nothing typed into it
            runs_live.hold_for_nudge(root, tid, run)
        return askcheck.line(*found)
    except Exception:  # noqa: BLE001 - a hook never gets in the agent's way
        return None


def _tasks_notice(root: Path, tid: str, run: str, rec: dict) -> str | None:
    """ORCH-4721: the line that sends a helper on when it ends its turn with open tasks and asked nothing.
    Not while a command or a helper of its own still runs (it is waiting on purpose), a person talks to it
    in its window, or automation is paused. Once per run and state of the tasks: a helper that stops again
    with nothing done is the watcher's (tend)."""
    from orch import askcheck, bgwork, brake, runs_live, runwatch, tickets

    line = askcheck.open_tasks_line(root, tid)
    if not line or brake.paused(root) is not None:
        return None
    if (rec.get("mode") or "oneshot") == "oneshot" and rec.get("model_switch"):
        return None  # ORCH-5710: moved up in this turn: it ends, the wrapper's next turn is on the new model
    if (
        bgwork.subagents(root, rec)
        or bgwork.talking(root, rec)
        or runwatch.tool_commands(rec.get("agent_pid"))
    ):
        return None
    steps = [
        (c.get("id"), bool(c.get("done")), len(c.get("evidence") or []))
        for c in tickets.load(root, tid).get("checklist") or []
    ]
    sig = hashlib.sha256(f"tasks|{run}|{steps}".encode("utf-8", "replace")).hexdigest()
    if not first_time(root, sig):
        return None
    with contextlib.suppress(Exception):  # a live run works on, as with a question left in the reply
        runs_live.hold_for_nudge(root, tid, run)
    return line


def step_answer(tool: str, text: str) -> str | None:
    """After a tool step, for one already-read tool payload: the waiting-input notice as the tool's one JSON
    line, or None (the same answer `orch work-check --hook <tool>` gives at a step hook). Never raises."""
    try:
        from orch import adapters

        if not _NAME.match(tool):
            return None
        a = adapters.load(tool)
        data, steps = a.get("reminder"), tuple(a.get("step_hooks") or ())
        if not data or not data.get("output") or not steps:
            return None
        event = _read_event(steps, [], data.get("input"), text=text)
        if event is None:
            return None
        line = input_notice(os.environ)
        return json.dumps(_fill(data["output"], event, line)) if line else None
    except BaseException:  # noqa: BLE001 - a hook never gets in the agent's way
        return None


def hook_main(argv: list[str] | None = None, watchdog: threading.Timer | None = None) -> int:
    """`orch work-check --hook <tool>`: always exit 0; stdout is empty or the tool's one JSON object."""
    timer = start_watchdog()
    if watchdog is not None:
        watchdog.cancel()  # the one from __main__ is replaced by this one
    try:
        argv = sys.argv[1:] if argv is None else argv
        tool = argv[argv.index("--hook") + 1] if "--hook" in argv[:-1] else ""
        from orch import adapters

        data = adapters.load(tool).get("reminder") if _NAME.match(tool) else None
        hooks = adapters.load(tool).get("reminder_hooks") if data else None
        if not hooks or not data.get("output"):
            return 0
        steps = tuple(adapters.load(tool).get("step_hooks") or ())
        stops = tuple(adapters.load(tool).get("stop_hooks") or ())
        hint: list[str] = []
        payload: list = []
        event = _read_event(tuple(hooks) + steps + stops, hint, data.get("input"), payload=payload)
        if event is not None and event in stops:  # end of a turn: only the ask nudge (ORCH-1760)
            line = stop_notice(os.environ, payload[0] if payload else None, data.get("stop_input"))
            if line and data.get("stop_output"):
                sys.stdout.write(json.dumps(_fill(data["stop_output"], event, line)) + "\n")
                sys.stdout.flush()
            return 0
        if event is not None and event in steps:
            line = input_notice(
                os.environ
            )  # after a tool step: only the waiting-input notice, never work-check
            if line:
                sys.stdout.write(json.dumps(_fill(data["output"], event, line)) + "\n")
                sys.stdout.flush()
            return 0
        root = find_root(Path(hint[0] if hint else os.getcwd()))
        if event is None or own_ticket_open(root):
            return 0
        res = check(root)
        if res["remind"] and first_time(root, res["sig"]):
            sys.stdout.write(json.dumps(_fill(data["output"], event, res["line"])) + "\n")
            sys.stdout.flush()
    except BaseException:
        pass
    finally:
        timer.cancel()
    return 0


def run(root: Path, as_json: bool) -> None:
    """`orch work-check [--json]`: the line when there is something to say, else nothing (JSON: always).
    Once a week also the old facts in the rules of this workspace (orch.workrules)."""
    from orch import workrules

    res = check(root)
    if as_json:
        print(json.dumps({"remind": res["remind"], "files": res["files"], "line": res["line"] or None}))
        return
    if res["remind"]:
        print(res["line"])
    old = workrules.weekly(root)  # ORCH-4724: once a week, the workspace's rules nobody checked for 4 weeks
    if old:
        print(old)
