"""`orch record tail | query | counts | settings | delete-detail` (contracts/activity.md, counts.md).

Every view reads the record through these commands (add-ons never read the files). The views write nothing
(but `settings` may record a lowered retention value, and `counts` keeps its local memory, counts_memo) and
need no proof. `delete-detail` is a person's own decision (op `record.delete_detail`, invariant H1).
"""

import argparse
import base64
import binascii
import contextlib
import heapq
import io
import json
import os
import re
import sys
import time
import zlib
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orch import counts_days, counts_memo, inventory, record
from orch.errors import Refused

SUBCOMMANDS = ("tail", "query", "counts", "settings", "delete-detail", "hook")
_BUILT = ("tail", "query", "counts", "settings", "delete-detail", "hook")
_RUN = re.compile(r"^r_[a-z0-9_]{6,32}$")
_TICKET = re.compile(r"^t_[a-z0-9]{6,16}$")
_EVENT_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_KINDS = (
    "step",
    "task.start",
    "task.done",
    "ask",
    "denial",
    "helper.start",
    "helper.end",
    "run.state",
    "usage",
    "key.use",
    "job",
    "session.input",
)
_USED_KINDS = ("skill", "tool", "mcp", "key", "helper")
# ORCH-3487: a key use is written by orch itself (secretrun), whatever the agent tool; what else a run can
# report when it wrote no `run.state starting` line with `data.sees` (no writer sends it yet) is said by the
# collector that reads its tool's output (`SEES`, adapters.collector).
_ORCH_SEES = ("key",)


def tool_sees(root, harness, cache=None) -> tuple:
    """The kinds the collector of this run's agent tool reports (its `SEES`); () when orch cannot read the
    tool's output or does not know the tool."""
    cache = {} if cache is None else cache
    if harness not in cache:
        from orch import adapters

        try:
            module = (
                adapters.collector(harness, root) if root is not None and isinstance(harness, str) else None
            )
        except (Refused, ImportError, OSError, ValueError):
            module = None
        sees = getattr(module, "SEES", ()) if module else ()
        cache[harness] = tuple(k for k in sees if k in _USED_KINDS)
    return cache[harness]


_PREFIX = "rc1."
_MAX_CURSOR = 4096
POLL_SECONDS = 1.0
PING_SECONDS = 15.0


class RecordError(Refused):
    """A refusal with a contract error code (`{"error", "code"}`, exit 2)."""

    def __init__(self, message: str, code: str = "invalid"):
        super().__init__(message)
        self.code = code
        self.extra = {"code": code}


def add_parsers(sub, common) -> None:
    r = sub.add_parser("record", parents=[common], help=argparse.SUPPRESS).add_subparsers(dest="sub")
    t = r.add_parser("tail", parents=[common], help="the newest lines of the record")
    t.add_argument("--ticket")
    t.add_argument("--run")
    t.add_argument("--since")
    t.add_argument("--after")
    t.add_argument("--follow", action="store_true")
    q = r.add_parser("query", parents=[common], help="search the record")
    q.add_argument("--ticket")
    q.add_argument("--run")
    q.add_argument("--kind", action="append")
    q.add_argument("--from", dest="from_")
    q.add_argument("--to")
    q.add_argument("--limit")
    q.add_argument("--after")
    q.add_argument("--detail")
    h = r.add_parser("hook", parents=[common], help="take one event from a helper tool (tools call this)")
    h.add_argument("--strict", action="store_true")
    c = r.add_parser("counts", parents=[common], help="how often things happened")
    c.add_argument("--days")
    c.add_argument("--from", dest="from_")
    c.add_argument("--to")
    c.add_argument("--ticket")
    c.add_argument("--kind", action="append")
    r.add_parser("settings", parents=[common], help="how long the record is kept")
    d = r.add_parser("delete-detail", parents=[common], help="delete the details of one ticket")
    d.add_argument("ticket")
    for name in SUBCOMMANDS:
        if name not in _BUILT:
            r.add_parser(name, parents=[common], help=argparse.SUPPRESS).add_argument("rest", nargs="*")


def _run_hook(find_root, strict: bool, before_write=lambda: None, stream=None) -> int:
    """The hook's exit-0 wrapper: ANY failure (a SystemExit from argparse or sys.exit included) ends with one
    stderr line and exit 0; only --strict gives 2. Never re-raises."""
    try:
        from orch import record_hook

        record_hook.cli(find_root(), stream=stream, strict=strict, before_write=before_write)
        return 0
    except BaseException as e:  # noqa: BLE001 - a tool's hook: exit 2 would block the tool call
        note = str(e) if isinstance(e, Refused) and str(e) else "nothing was recorded."
    return _hook_end(note, strict)


def _hook_end(note: str, strict: bool) -> int:
    """One stderr line, nothing on stdout; 0, or 2 with --strict."""
    with contextlib.suppress(BaseException):  # not even a closed stderr may change the exit code
        sys.stderr.write(f"Refused: {note}\n" if strict else f"orch: {note}\n")
    return 2 if strict else 0


_TOOL = re.compile(r"[a-z][a-z0-9-]{0,31}")


def _with_tool(argv: list[str]) -> str | None:
    """The tool named by `--with <tool>` (an adapter name), or None."""
    if "--with" not in argv[:-1]:
        return None
    tool = argv[argv.index("--with") + 1]
    return tool if _TOOL.fullmatch(tool) else None


def _payload(limit: int) -> str:
    """The tool's hook payload, read once for the record and the tool's own hooks: one line (what the record
    takes); when that line is not a whole JSON object (a payload written over several lines) the rest too,
    read in a thread so a stdin that never closes cannot hang the hook."""
    text = sys.stdin.readline(limit)
    try:
        json.loads(text)
        return text
    except (ValueError, RecursionError):
        pass
    if len(text) >= limit:
        return text
    box: list[str] = []

    def rest():
        with contextlib.suppress(Exception):
            box.append(sys.stdin.read(limit - len(text)))

    import threading

    t = threading.Thread(target=rest, daemon=True)
    t.start()
    t.join(1.0)
    return text + (box[0] if box else "")


def _tool_event(tool: str, text: str):
    """(adapter data, parsed payload or None, event name or None) for `--with <tool>`."""
    from orch import adapters

    a = adapters.load(tool)
    names = (a.get("reminder") or {}).get("input") or {}
    try:
        data = json.loads(text) if text.strip() else None
    except (ValueError, RecursionError):
        data = None
    event = data.get(names.get("event", "hook_event_name")) if isinstance(data, dict) else None
    return a, data, event


def _say(line) -> None:
    if line:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def _tool_guard(tool: str, text: str) -> None:
    """`--with <tool>`, before the record write: the tool's guard (protected machines) answers first, so a
    slow record write can never let a refused command through. Never raises."""
    try:
        from orch import protected

        a, data, event = _tool_event(tool, text)
        if event in (a.get("guard_hooks") or {}):
            _say(protected.hook_answer(data))
    except BaseException:  # noqa: BLE001 - a tool's hook never blocks the call
        pass


def _tool_notice(tool: str, text: str) -> None:
    """`--with <tool>`, after the record write: the waiting-input notice after a tool step. Never raises."""
    try:
        from orch import workcheck

        a, _, event = _tool_event(tool, text)
        steps = a.get("step_hooks") or {}
        if event in steps or (event is None and steps):
            _say(workcheck.step_answer(tool, text))
    except BaseException:  # noqa: BLE001 - a tool's hook never blocks the call
        pass


def hook_main(argv: list[str], watchdog=None) -> int:
    """`orch record [flags] hook [anything]` (orch.is_record_hook), called from cli.main before the parser,
    the chat guard and the notices: a tool's hook runs before every tool call and exit 2 would block it.
    Flags (--json, --by, unknown ones) are not understood here and are ignored; the root comes from ORCH_ROOT
    or the working folder. Never raises; nothing of its own on stdout: 0 (2 only with --strict) and at most
    one stderr line. `--with <tool>`: the payload is read once; before a call the tool's guard answers
    first (_tool_guard), then the record write; after a call the step notice follows it (_tool_notice). Their
    one JSON line is the only stdout."""
    strict = "--strict" in argv
    tool = _with_tool(argv)
    timer = None
    try:
        from orch import workcheck

        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        timer = workcheck.start_watchdog()  # a hung hook ends quietly (exit 0) after the hard timeout
        if watchdog is not None:
            watchdog.cancel()
        from orch import cli

        if tool is None:
            # the timer is cancelled before the first write: os._exit never lands in the middle of one
            return _run_hook(cli._find_root, strict, before_write=timer.cancel)
        from orch import record_hook

        text = _payload(record_hook.MAX_LINE + 1)  # read once: the record and the tool's hooks share it
        _tool_guard(tool, text)  # first: the refusal never waits for the record
        code = _run_hook(cli._find_root, strict, before_write=timer.cancel, stream=io.StringIO(text))
        timer.cancel()
        timer = workcheck.start_watchdog()  # the notice ends quietly too if it hangs
        _tool_notice(tool, text)
        return code
    except BaseException:  # noqa: BLE001 - _run_hook never raises; this is anything around it
        return _hook_end("nothing was recorded.", strict)
    finally:
        if timer is not None:
            timer.cancel()


def dispatch(args, root: Path) -> bool:
    if args.cmd != "record":
        return False
    if not args.sub:
        raise Refused("`orch record` needs a subcommand. Subcommands: " + ", ".join(SUBCOMMANDS) + ".")
    if args.sub == "hook":  # one event line on stdin from a live session's tool hook; never blocks the agent
        # reached only by a form hook_main does not take (a global flag before `record`): same exit-0 rule
        from orch import workcheck

        timer = workcheck.start_watchdog()
        try:
            if _run_hook(lambda: root, args.strict, before_write=timer.cancel):
                raise Refused("Nothing was recorded.")
        finally:
            timer.cancel()
        return True
    if args.sub not in _BUILT:
        raise Refused(f"`orch record {args.sub}` is not built yet.")
    from orch import record_words

    def out(got: dict, words) -> None:  # words for a person, the contract's shape with --json (ORCH-6599)
        _emit(got) if args.json else print(words(got))

    try:
        if args.sub == "tail":
            _tail_cli(args, root)
        elif args.sub == "query":
            out(query(root, args), record_words.query)
        elif args.sub == "settings":
            out(settings(root), record_words.settings)
        elif args.sub == "delete-detail":
            out(delete_detail(root, args), record_words.deleted)
        else:
            out(counts(root, args), record_words.counts)
    except record.RecordRefused as e:
        _show_alert(e.alert)
        raise RecordError(str(e), e.code) from None
    return True


def _emit(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


# --- cursors ---
def _pack(value, *, compress: bool = False) -> str:
    raw = json.dumps(value, separators=(",", ":"), sort_keys=True).encode()
    if compress:
        raw = zlib.compress(raw, 9)
    cursor = _PREFIX + base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    if len(cursor) > _MAX_CURSOR:
        raise RecordError(
            "The record is too big to follow from one position. Start again without a cursor.", "too_large"
        )
    return cursor


def _unpack(text, *, compress: bool = False) -> dict:
    bad = RecordError("That position in the record is not valid.")
    if not isinstance(text, str) or not text.startswith(_PREFIX) or len(text) > _MAX_CURSOR:
        raise bad
    body = text[len(_PREFIX) :]
    if not re.fullmatch(r"[A-Za-z0-9_-]*", body):
        raise bad
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        if compress:  # a bounded inflate: a small cursor never becomes a large buffer
            inflater = zlib.decompressobj()
            raw = inflater.decompress(raw, 1 << 20)
            if inflater.unconsumed_tail or not inflater.eof:
                raise bad
        value = json.loads(raw)
    except (binascii.Error, ValueError, UnicodeError, zlib.error, RecursionError):
        raise bad from None
    if not isinstance(value, dict):
        raise bad
    return value


def _positions(value, bad) -> dict[str, int]:
    if not isinstance(value, dict):
        raise bad
    for run, seq in value.items():  # every run id is checked before it can become a file path
        if not _RUN.fullmatch(run) or isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            raise bad
    return value


def encode_cursor(positions: dict[str, int]) -> str:
    """A page cursor of query: one `{run: seq}` entry (the last item returned)."""
    return _pack(positions)


def decode_cursor(text: str) -> dict[str, int]:
    return _positions(_unpack(text), RecordError("That position in the record is not valid."))


_TERMINAL = ("done", "failed", "stopped")


def _run_info(events: list[dict]) -> tuple[int, str]:
    """(last seq, last time) of one run."""
    return events[-1]["seq"], events[-1]["at"]


class TailCursor:
    """Where a tail stands: the last seq sent of every run (`{run: seq}`, compressed). Nothing else, so a
    run can never be skipped quietly. When that gets too big for a cursor, the runs whose events were all
    sent (oldest last event first) are left out with a loud marker (`trimmed`); they are not repeated
    while this stream lives, and a reconnect may send them again (duplicates are chosen over losses)."""

    def __init__(self, seqs=None):
        self.seqs = dict(seqs or {})
        self.trimmed: dict[str, int] = {}

    @classmethod
    def decode(cls, text: str) -> "TailCursor":
        value = _unpack(text, compress=True)
        if set(value) != {"r"}:
            raise RecordError("That position in the record is not valid.")
        return cls(_positions(value["r"], RecordError("That position in the record is not valid.")))

    def encode(self) -> str:
        return _pack({"r": self.seqs}, compress=True)

    def is_new(self, event: dict) -> bool:
        floor = self.trimmed.get(event["run"], self.seqs.get(event["run"], 0))
        return event["seq"] > floor

    def advance(self, event: dict, info: dict) -> list[str]:
        """Record a sent event; returns the runs trimmed to make the cursor fit (none: too_large)."""
        self.seqs[event["run"]] = event["seq"]
        self.trimmed.pop(event["run"], None)
        out = []
        while True:
            try:
                self.encode()
                return out
            except RecordError:
                old = sorted(
                    (info[r][1], r)
                    for r in self.seqs
                    if r != event["run"] and r in info and info[r][0] == self.seqs[r]
                )
                if not old:
                    raise
                name = old[0][1]
                self.trimmed[name] = self.seqs.pop(name)
                out.append(name)


# --- selection ---
def _check_filters(ticket, run) -> None:
    if ticket is not None and not _TICKET.fullmatch(ticket):
        raise RecordError("That ticket is not valid.")
    if run is not None and not _RUN.fullmatch(run):
        raise RecordError("That run is not valid.")


_RECOVERED = "The records of this run can be read again."
_MISSING = "There are no records for this run."
_REWOUND = "The records of this run were rewritten. Its steps are sent again from the start."
_TRIMMED = "Too many runs to follow from one position. This run may be sent again after a reconnect."


def _show_alert(alert) -> None:
    """An integrity alert reaches the person even when it could not be stored (activity.md, Integrity)."""
    if alert:
        print(json.dumps(alert, ensure_ascii=False, separators=(",", ":")), file=sys.stderr)


class _Problem(dict):
    """One thing a person must be told about a read; `alert` is shown with it, never on its own."""

    alert = None
    legacy = False


def _known(root: Path) -> list[str]:
    result = record.list_runs(root)
    _show_alert(result.alert)
    if result.status == "unavailable" and result.reason == "missing":
        return []  # nothing has been recorded yet
    try:
        return result.unwrap()
    except record.RecordRefused as e:
        e.alert = None  # shown above
        raise


def _fail(result) -> RecordError:
    if result.status == "unavailable" and result.reason == "missing":
        return RecordError(result.message, "not_found")
    try:
        result.unwrap()
    except record.RecordRefused as e:
        return RecordError(str(e), e.code)
    raise AssertionError("an ok result has no error")


def _problems(run: str, result) -> list[dict]:
    """What a person must be told about one read: it failed, lines were skipped, writes are pending."""
    if result.status != "ok":
        found = [_Problem(run=run, status=result.status, reason=result.reason, message=result.message)]
        found[0].alert = result.alert
        return found
    out = []
    # one problem for each thing that is wrong, so that one never hides another: lines changed outside orch,
    # lines that are gone, lines made before orch checked them
    for reason, changed, removed in (
        ("content", result.changed, 0),
        ("removed", 0, result.removed),
        ("unchecked", 0, 0),
    ):
        if not (changed or removed or (reason == "unchecked" and (result.unchecked or result.legacy))):
            continue
        found = _Problem(
            run=run,
            status="ok",
            reason=reason,
            message=record.problem_message(reason),
            changed=changed,
            removed=removed,
        )
        found.legacy = reason == "unchecked" and result.legacy  # decided once, by the read status
        out.append(found)
    if result.pending:
        out.append(
            _Problem(run=run, status="ok", reason="pending", message=record.problem_message("pending"))
        )
    return out


def _events(
    root: Path, runs: list[str], ticket, *, explicit: bool = False, tell: bool = True, cached: bool = False
):
    """(events per run, problems). An explicit run that cannot be read is an error, never empty.
    `tell=False` leaves the alerts to the caller (a followed stream tells each one once). `cached`: a reader
    that lives long (orch.reads) does not parse a run file again that did not change (record.read_run_for);
    only for one ticket's lines."""
    out, problems = {}, []
    dirs = record._quick_dirs(root) if cached and ticket is not None else None  # once per query
    for run in runs:
        if cached and ticket is not None:
            result = record.read_run_for(root, run, ticket, dirs=dirs)
        else:
            result = record.read_run(root, run)
        if result.status != "ok":
            if explicit:
                _show_alert(result.alert)
                raise _fail(result)
            out[run] = []
        else:
            # `checked` is computed, never stored: a hook line is the agent's word, and every line of a run
            # made before orch checked it is unchecked too
            out[run] = [
                {**e, "checked": record.is_checked(e)}
                for e in result.value
                if ticket is None or e.get("ticket") == ticket
            ]
        found = _problems(run, result)
        if tell:
            for problem in found:
                _show_alert(problem.alert)
        problems += found
    return out, problems


def _time(text: str, what: str) -> datetime:
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        raise RecordError(f"--{what} must be a time like 2026-11-16T09:00:00Z.") from None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _when(event: dict) -> datetime:
    return _time(event["at"], "at")


_LOOK_MANY = 200  # from this many runs on, events_since looks at their times side by side
_LOOK_WORKERS = 8


def events_since(root: Path, since: datetime) -> list[dict]:
    """Every event of every run written since `since` (orch.feed, ORCH-4231), read on the checked path. Only
    run files (or their pending writes) changed since then are opened: a plain look at their times picks them,
    so a record of thousands of runs costs a few file looks. A run that cannot be read is left out here; `orch
    record query` tells about it."""
    base = record.record_dir(root)
    edge = since.timestamp() - 60  # a line's time is set before its write lands
    try:
        pending = set(os.listdir(base / "pending"))  # one look, not one per run (ORCH-4755)
    except OSError:
        pending = set()
    runs_dir, pending_dir = os.fspath(base / "runs"), os.fspath(base / "pending")

    def new(run: str) -> bool:
        paths = [os.path.join(runs_dir, f"{run}.jsonl")]
        if run in pending:
            paths.append(os.path.join(pending_dir, run))
        for path in paths:
            try:
                if os.lstat(path).st_mtime >= edge:
                    return True
            except OSError:
                continue
        return False

    known = _known(root)
    if len(known) < _LOOK_MANY:
        picked = [run for run in known if new(run)]
    else:
        # file times that left the computer's memory wait for the disk: 6,000 one after another took 14 s
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=_LOOK_WORKERS) as pool:
            picked = [run for run, yes in zip(known, pool.map(new, known), strict=True) if yes]
    by_run, _ = _events(root, picked, None, tell=False)
    return [e for events in by_run.values() for e in events]


# --- tail ---
def tail_lines(
    root: Path,
    *,
    ticket=None,
    run=None,
    since: str | None = None,
    follow: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], str] | None = None,
) -> Iterator[dict]:
    _check_filters(ticket, run)
    now = now or (lambda: datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    cursor = TailCursor.decode(since) if since is not None else TailCursor()
    known = set(_known(root))
    if run is not None and run not in known:
        raise RecordError("That run does not exist.", "not_found")
    last_ping = clock()
    told: dict[str, tuple] = {}  # per run: the marks sent last (A -> B -> A is sent again)
    missing = (("unavailable", "missing"),)

    def marker(name, status, reason, message):
        return {
            "type": "unavailable",
            "cursor": cursor.encode(),
            "run": name,
            "status": status,
            "reason": reason,
            "message": message,
        }

    # Every poll re-reads the runs it follows (simple and safe; fine up to a few hundred runs).
    while True:
        sent = False
        runs = [run] if run else _known(root)
        listed = set(runs)
        for name in sorted(
            (set(told) | set(cursor.seqs)) - listed
        ):  # vanished (pruned): told once, as missing
            cursor.seqs.pop(name, None)
            cursor.trimmed.pop(name, None)
            if told.get(name) != missing:
                told[name] = missing
                yield marker(name, "unavailable", "missing", _MISSING)
                sent = True
        by_run, problems = _events(root, runs, ticket, explicit=run is not None, tell=False)
        bad = {p["run"] for p in problems if p["status"] != "ok"}
        for name, events in sorted(by_run.items()):  # a run file shorter than the cursor: resend it, loudly
            floor = cursor.trimmed.get(name, cursor.seqs.get(name, 0))
            if name not in bad and floor > (events[-1]["seq"] if events else 0):
                cursor.seqs[name] = 0
                cursor.trimmed.pop(name, None)
                yield marker(name, "ok", "rewound", _REWOUND)
                sent = True
        info = {r: _run_info(ev) for r, ev in by_run.items() if ev}
        now_marks: dict[str, list] = {r: [] for r in told if r in listed}
        for problem in problems:
            now_marks.setdefault(problem["run"], []).append(problem)
        for name, found in now_marks.items():
            marks = tuple(
                sorted((p["status"], p["reason"], p.get("changed", 0), p.get("removed", 0)) for p in found)
            )
            if marks == told.get(name, ()):
                continue
            told[name] = marks
            for problem in found:
                _show_alert(problem.alert)
                yield {"type": "unavailable", "cursor": cursor.encode(), **problem}
            if not found:  # it was read again just now
                yield marker(name, "ok", "recovered", _RECOVERED)
            sent = True
        streams = [[e for e in events if cursor.is_new(e)] for _, events in sorted(by_run.items())]
        for event in heapq.merge(*streams, key=lambda e: (e["at"], e["run"])):
            for name in cursor.advance(event, info):
                yield marker(name, "ok", "trimmed", _TRIMMED)
            sent = True
            yield {"type": "event", "cursor": cursor.encode(), "event": event}
        if not follow:
            return
        if sent:
            last_ping = clock()
        elif clock() - last_ping >= PING_SECONDS:
            last_ping = clock()
            yield {"type": "ping", "cursor": cursor.encode(), "at": now()}
        sleep(POLL_SECONDS)


def _tail_cli(args, root: Path) -> None:
    if args.since is not None and args.after is not None:
        raise RecordError("Use --since or --after, not both.")
    stream = tail_lines(
        root,
        ticket=args.ticket,
        run=args.run,
        since=args.since if args.since is not None else args.after,
        follow=args.follow,
    )
    from orch import record_words

    started = said = False
    try:
        for line in (
            stream
        ):  # a bad argument fails before the first line (plain error); later errors are stream lines
            started = True
            if args.json:
                _emit(line)
            elif words := record_words.stream_line(line):
                said = True
                print(words, flush=True)
        if not args.json:
            print("Next: orch record query" if said else "Nothing is recorded yet.\nNext: orch run list")
    except (RecordError, record.RecordRefused) as e:
        _show_alert(e.alert if isinstance(e, record.RecordRefused) else None)
        code = e.code
        if not started:
            raise RecordError(str(e), code) from None
        if not args.json:
            raise RecordError(str(e), code) from None
        _emit({"type": "error", "error": str(e), "code": code})
        raise SystemExit(2) from None
    except (KeyboardInterrupt, BrokenPipeError):
        return


# --- query ---
def _limit(text) -> int:
    if text is None:
        return 100
    try:
        n = int(text)
    except ValueError:
        raise RecordError("--limit must be a whole number.") from None
    if not 1 <= n <= 500:
        raise RecordError("--limit must be between 1 and 500.")
    return n


def _kinds(values, allowed: tuple[str, ...]) -> set[str] | None:
    if not values:
        return None
    bad = [k for k in values if k not in allowed]
    if bad:
        raise RecordError("That kind is not known: " + ", ".join(bad) + ".")
    return set(values)


def query(root: Path, args, *, cached: bool = False) -> dict:
    _check_filters(args.ticket, args.run)
    if args.detail is not None:
        return _detail(root, args)
    limit = _limit(args.limit)
    kinds = _kinds(args.kind, _KINDS)
    lo = _time(args.from_, "from") if args.from_ else None
    hi = _time(args.to, "to") if args.to else None
    after = None
    if args.after is not None:
        pos = decode_cursor(args.after)
        if len(pos) != 1:
            raise RecordError("That page position is not valid.")
        after = next(iter(pos.items()))
    by_run, problems = _events(
        root,
        [args.run] if args.run else _known(root),
        args.ticket,
        explicit=args.run is not None,
        cached=cached,
    )
    rows = [e for events in by_run.values() for e in events]
    rows = [
        e
        for e in rows
        if (kinds is None or e["kind"] in kinds)
        and (lo is None or _when(e) >= lo)
        and (hi is None or _when(e) <= hi)
    ]
    rows.sort(key=lambda e: (_when(e), e["run"], e["seq"]), reverse=True)  # newest first
    start = 0
    if after is not None:
        index = next((i for i, e in enumerate(rows) if (e["run"], e["seq"]) == after), None)
        if index is None:
            raise RecordError("That page position is gone. Start again.", "gone")
        start = index + 1
    page = rows[start : start + limit]
    more = start + limit < len(rows)
    return {
        "items": page,
        "next": encode_cursor({page[-1]["run"]: page[-1]["seq"]}) if more else None,
        "unavailable": problems,
    }


def _detail(root: Path, args) -> dict:
    if args.run is None:
        raise RecordError("--detail needs --run.")
    if not _EVENT_ID.fullmatch(args.detail):
        raise RecordError("That detail is not valid.")
    result = record.read_run(root, args.run)
    _show_alert(result.alert)
    if result.status != "ok":
        raise _fail(result)
    pointers = [
        e for e in result.value if e["id"] == args.detail and e.get("detail")
    ]  # the line knows its detail file; the name is never rebuilt here
    unavailable = RecordError("The details of this step are not available.", "not_found")
    if not pointers:
        raise unavailable
    line = pointers[-1]
    file_id = line["detail"].rsplit("/", 1)[-1].removesuffix(".json")
    # the file must belong to the line's own ticket (I4): a line of ticket B naming A's file is refused
    detail = record.read_detail(root, args.run, file_id, line_id=line["id"], ticket=line.get("ticket"))
    _show_alert(detail.alert)
    if detail.status != "ok":
        raise _fail(detail)
    # ALWAYS compared (a line with no ticket is None, never equal to a stored t_...): the file must be the one
    # this event points to, of the line's own ticket and id
    stored = (detail.value.get("ticket"), detail.value.get("id"))
    if stored != (line.get("ticket"), line["id"]) or line["id"] != args.detail:
        raise RecordError(str(record.RecordTampered("swapped")), "tampered")
    # computed in this one place, never stored: a detail of a line made before orch checked it is not checked
    # (the line's own marker too: a detail written by the hook entry is the agent's word)
    own = record.is_checked(line) and detail.reason != "unchecked"
    return {**detail.value, "checked": own}


# --- settings (read only) ---
_MB = 1024**2


def settings(root: Path) -> dict:
    """The Insights settings in effect (config.py: share_* with the person's record, retention the lower of
    the file and the record) and how big the record is, read through the hardened helpers. A record that
    cannot be read gives the sizes as null plus the `status`/`reason`/`message` marker of the other reads."""
    from orch import config

    out = {
        "keep_days": config.record_keep_days(root),
        "max_mb": config.record_max_mb(root),
        "share_counts": config.insights_share_counts(root),
        "share_names": config.insights_share_names(root),
        "record_mb": None,
        "detail_mb": None,
        "runs": None,
    }
    for read in (sizes := record.record_sizes(root), runs := record.list_runs(root)):
        _show_alert(read.alert)
        if read.status != "ok" and not (read.status == "unavailable" and read.reason == "missing"):
            return {**out, "status": read.status, "reason": read.reason, "message": read.message}
    return {
        **out,
        "record_mb": -(-sizes.value["record"] // _MB),  # rounded up: a record that holds anything is >= 1 MB
        "detail_mb": -(-sizes.value["detail"] // _MB),
        "runs": len(runs.value or []),
    }


# --- delete-detail (a person only) ---
DELETE_PERSON_ONLY = (
    "Only a person deletes the stored detail of a ticket, on the dashboard or in their own terminal. "
    "Ask the owner on your ticket with orch ask."
)


def delete_detail(root: Path, args) -> dict:
    """Delete the detail of one ticket: the detail files its own lines point at whose name is this ticket's
    own (I4), and its own files no line points at (orphans, found by their stored ticket/kind/id); a person's
    own decision, op `record.delete_detail`, target the ticket id, invariant H1. `deleted` = the runs that
    lost detail in this call, `kept` = files its lines point at that are not its own name (left, reported),
    `unreadable` = runs that could not be read (their run file, or their detail folder a link or not a folder:
    skipped, never a veto; their detail stays), `skipped` = single files that are not safe (a link, FIFO or
    hardlink at the name: only that file stays, its run's other files go); both said plainly on stderr. Lines,
    counts and the detail of other tickets stay. Order: who is no person by the proof (a
    terminal outside a helper run, or the page's one-time grant) is refused before anything else
    (needs_person); a ticket that does not exist is not_found (a deleted ticket's detail goes with retention:
    accepted); the detail folder itself not being safe refuses with nothing deleted; the audit line
    (`deleted`: the runs that are going to lose detail) is written BEFORE anything is deleted (it cannot be
    written: not_available, nothing deleted)."""
    from orch import ownerpick, tickets

    who = tickets.acting_by(args)
    if not ownerpick.person_here(root, who):  # a name in --by alone is no proof: what goes does not come back
        raise RecordError(DELETE_PERSON_ONLY, "needs_person")
    try:
        tid = tickets.resolve(root, args.ticket)
    except Refused:
        tid = None
    if not isinstance(tid, str) or not _TICKET.fullmatch(tid) or not tickets.ticket_path(root, tid).is_file():
        raise RecordError("That ticket does not exist.", "not_found")
    mine: dict[tuple[str, str], None] = {}
    pointed: dict[tuple[str, str], None] = {}
    unreadable: dict[str, None] = {}
    for run in _known(root):
        result = record.read_run(root, run, seen_by="cli")
        _show_alert(result.alert)
        if result.status == "unavailable" and result.reason == "missing":
            continue  # pruned since it was listed: nothing of it to delete
        if result.status != "ok":
            unreadable.setdefault(run)  # skipped and reported (no veto): its detail is not deleted
            continue
        for e in result.value:
            ref = _detail_ref(run, e.get("detail"))
            if ref is None or e.get("ticket") != tid:
                continue  # lines of other tickets never veto: by I4 their files have other names
            pointed.setdefault(ref)
            if ref[1] == record.detail_name(run, e["kind"], e["id"], tid):
                mine.setdefault(ref)
    # Exactly the files this ticket's own lines point at AND whose name is this ticket's own (I4). A line of
    # this ticket naming any other file (planted or changed) is not followed: it stays, counted in `kept`.
    kept = sum(1 for ref in pointed if ref not in mine)
    found = record.find_detail_files(root, list(mine))
    _show_alert(found.alert)
    if found.status != "ok":
        raise _fail(found)  # only the detail folder itself not being safe refuses
    for run in found.value.unreadable:
        unreadable.setdefault(run)  # the run's detail folder is a link or not a folder: the run is skipped
    skipped = dict.fromkeys(found.value.kept)  # one planted link or special file: only that file is skipped
    # This ticket's own files no line points at (orphans: the detail is written before its line): found by
    # their stored ticket, id and kind, which must give the file's own name (I4).
    orphans = record.ticket_detail_files(root, tid, skip=tuple(unreadable))
    _show_alert(orphans.alert)
    if orphans.status != "ok":
        raise _fail(orphans)
    own_files, unreadable_folders = orphans.value
    for run in unreadable_folders:
        unreadable.setdefault(run)
    items = list(
        dict.fromkeys(
            ref for ref in [*found.value.files, *own_files] if ref[0] not in unreadable and ref not in skipped
        )
    )
    try:
        # What is going to go (the runs): written BEFORE anything is deleted; the answer says what went.
        record.note_change(
            root, change="record.delete_detail", by=who, ticket=tid, deleted=len({run for run, _ in items})
        )
    except (OSError, record.RecordInvalid):
        raise RecordError(DELETE_NOT_SAVED, "not_available") from None
    try:
        done = record.delete_detail_files(root, items)
    except (OSError, record.RecordInvalid, record.RecordBusy):
        # The audit line above names what was going to go; what is left can be deleted with a new proof.
        raise RecordError(DELETE_PARTLY, "not_available") from None
    # A file or run swapped for a link or special file after it was found: skipped the same way (no veto).
    for run in done.unreadable:
        unreadable.setdefault(run)
    skipped.update(dict.fromkeys(done.kept))
    if unreadable:
        print(delete_unreadable_text(len(unreadable)), file=sys.stderr)
    if skipped:
        print(delete_skipped_text(len(skipped)), file=sys.stderr)
    return {
        "deleted": len({run for run, _ in done.files}),
        "ticket": tid,
        "kept": kept,
        "unreadable": len(unreadable),
        "skipped": len(skipped),
    }


def prune(root: Path, fold, now: str | None = None) -> dict:
    """Apply retention (record.apply_retention) with the EFFECTIVE values: config.record_keep_days /
    record_max_mb, the lower of the file and the person's record, never a file value alone. A lowered value
    deletes nothing when it is set; it takes effect here, at the next pruning."""
    from orch import config

    when = now or _today().strftime("%Y-%m-%dT%H:%M:%SZ")
    drain_spooled(root)  # ORCH-3657: a finished run's waiting lines must not keep it from retention
    return record.apply_retention(root, when, config.record_keep_days(root), config.record_max_mb(root), fold)


def prune_details(root: Path, now: str, live: frozenset[str] = frozenset(), **how) -> dict:
    """The daily retention, with the effective settings (ORCH-5937): the detail folders, and the run files
    of old runs that nothing here reads any more, each folded into counts/<day>.json first (#6658,
    counts_days.py), so the counts stay the same. `how`: held, dry_run and rest of record.apply_retention."""
    from orch import config

    if not how.get("dry_run"):
        drain_spooled(root)
    return record.apply_retention(
        root,
        now,
        config.record_keep_days(root),
        config.record_max_mb(root),
        lambda run, events: counts_days.fold(root, run_model(run, events, root=root), events[0]["at"]),
        details_only=True,
        live=live,
        may_go=counts_days.may_go(root, lambda run, read: not _problems(run, read)),
        **how,
    )


DELETE_NOT_SAVED = "The deletion could not be noted in the record, so nothing was deleted. Try again later."
DELETE_PARTLY = "Some details could not be deleted. Try again later."


def delete_unreadable_text(n: int) -> str:
    """The plain words for `unreadable` (a page shows the same sentence)."""
    if n == 1:
        return "1 run could not be read; its detail was not deleted."
    return f"{n} runs could not be read; their detail was not deleted."


def delete_skipped_text(n: int) -> str:
    """The plain words for `skipped` (a page shows the same sentence)."""
    if n == 1:
        return "1 detail file was changed outside orch; it was not deleted."
    return f"{n} detail files were changed outside orch; they were not deleted."


_DETAIL_REF = re.compile(r"^detail/(r_[a-z0-9_]{6,32})/([0-9a-f]{32})\.json$")


def _detail_ref(run: str, value) -> tuple[str, str] | None:
    """(run, detail id) of an event's `detail` path when it is one orch writes for this run, else None."""
    m = _DETAIL_REF.fullmatch(value) if isinstance(value, str) else None
    return (run, m[2]) if m and m[1] == run else None


def drain_spooled(root: Path) -> dict | None:
    """ORCH-3657: write the waiting (spooled) lines of every run that is not writing now, before a read or a
    sweep, so a run that ended is never counted as 'pending' for good. None when it could not run (recording
    is off, the record refused): the lines stay and the run stays 'pending'."""
    from orch import record_hook

    try:
        return record.drain_spooled(root, record_hook.record_writer(root).drain)
    except (record.RecordRefused, OSError):  # best effort: the read after it still says 'pending' honestly
        return None


# --- counts ---
def _today() -> datetime:
    return datetime.now(UTC)


def _window(args) -> tuple[str, str]:
    if args.days is not None and (args.from_ or args.to):
        raise RecordError("Use --days, or --from with --to.")
    if bool(args.from_) != bool(args.to):
        raise RecordError("Use --days, or --from with --to.")
    if args.from_:
        for text, name in ((args.from_, "from"), (args.to, "to")):
            if not _DAY.fullmatch(text):
                raise RecordError(f"--{name} must be a day like 2026-11-16.")
            try:
                datetime.strptime(text, "%Y-%m-%d")
            except ValueError:
                raise RecordError(f"--{name} must be a day like 2026-11-16.") from None
        if args.from_ > args.to:
            raise RecordError("--from must not be after --to.")
        return args.from_, args.to
    try:
        days = int(args.days) if args.days is not None else 30
    except ValueError:
        raise RecordError("--days must be a whole number.") from None
    if not 1 <= days <= 3650:
        raise RecordError("--days must be between 1 and 3650.")
    end = _today()
    return (end - timedelta(days=days - 1)).strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")


def run_model(run: str, events: list[dict], *, root=None, problem: bool = False, sees_of=None) -> dict:
    """One run as counts.md sees it: ticket, day started, what its agent tool can report, uses. `complete` is
    false when the run had lines changed, removed or unchecked (activity.md, Authenticated record)."""
    return _model_of(run, run_summary(events), root=root, problem=problem, sees_of=sees_of)


def _model_of(run: str, summary: dict, *, root=None, problem: bool = False, sees_of=None) -> dict:
    """run_model from a run's summary: what its agent tool reports is asked now (it depends on this computer,
    so it is never kept in the counts memory)."""
    items = counts_memo.uses(summary)  # a copy: callers change uses, the memory keeps its own
    sees = summary["sees"]
    if sees is None:  # no capability list was written: what its agent tool reports, and what it used
        harness = summary["harness"]
        reports = sees_of(harness) if sees_of else tool_sees(root, harness)
        known = reports + _ORCH_SEES if harness else ()
        sees = sorted(set(known) | {i["kind"] for i in items})
    return {
        "run": run,
        "complete": not problem,
        "ticket": summary["ticket"],
        "day": summary["day"],
        "sees": list(sees),
        "partial": summary["partial"],
        "uses": items,
    }


def run_summary(events: list[dict]) -> dict:
    """What counts needs of one run, from its lines alone (ORCH-3589: the part the counts memory keeps)."""
    uses: dict[tuple, dict] = {}
    sees = None
    partial = False
    for e in events:
        if e["kind"] == "run.state" and (e.get("data") or {}).get("state") == "starting":
            value = (e.get("data") or {}).get("sees")
            if isinstance(value, list):
                sees = [k for k in value if k in _USED_KINDS]
        partial = partial or e.get("coverage") == "partial"
        used = e.get("used")
        if not used or e["kind"] not in ("step", "denial", "key.use", "helper.start"):
            continue
        key = (e["kind"], e["id"])
        finished = e.get("outcome") is not None
        if key in uses:
            old_via, via = uses[key]["event"].get("via"), e.get("via")
            if old_via == "log" and via == "hook":
                continue  # hook and log lines of one call kept with `conflict`: believe the log line
            # a log line replaces the hook's, finished or not: a hook end (provisional, the agent's word)
            # never hides the log's started line of that call
            if not (old_via == "hook" and via == "log") and uses[key]["finished"] and not finished:
                continue
        uses[key] = {"event": e, "finished": finished}
    items = []
    for u in uses.values():
        e = u["event"]
        outcome = e.get("outcome") or {}
        if e["kind"] == "denial" or (e["kind"] == "key.use" and (e.get("data") or {}).get("refused")):
            result = "refused"
        elif outcome.get("ok") is True and record.is_checked(e):
            result = "ok"  # only a line orch checked can say a call went well
        elif outcome.get("ok") is False:
            result = "failed"
        else:
            result = "unknown"
        items.append({**e["used"], "result": result, "at": e["at"]})
    first = events[0]["at"] if events else None
    return {
        "ticket": events[0].get("ticket") if events else None,
        "first": first,
        "day": first[:10] if first else None,
        "sees": sees,
        "harness": next((e.get("harness") for e in events if e.get("harness")), None),
        "partial": partial,
        "uses": items,
    }


def count_items(runs: list[dict], inventory: list[dict] = ()) -> list[dict]:
    """The reference counting of counts.md (validate.py cnt_items) plus first/last seen and versions."""

    def zero() -> dict:
        return {
            "uses": 0,
            "ok": 0,
            "failed": 0,
            "refused": 0,
            "unknown": 0,
            "runs": set(),
            "ver": {},
            "at": [],
        }

    items: dict[tuple, dict] = {}
    for inv in inventory:
        items.setdefault((inv["kind"], inv["name"], inv["source"], inv.get("action")), zero())
    for r in runs:
        for u in r["uses"]:
            it = items.setdefault((u["kind"], u["name"], u["source"], u.get("action")), zero())
            it["uses"] += 1
            it["runs"].add(r["run"])
            it[u["result"]] += 1
            it["at"].append(u["at"])
            if u.get("version"):
                v = it["ver"].setdefault(
                    u["version"], {"uses": 0, "ok": 0, "failed": 0, "first_seen": u["at"]}
                )
                v["uses"] += 1
                v["ok"] += u["result"] == "ok"
                v["failed"] += u["result"] == "failed"
                v["first_seen"] = min(v["first_seen"], u["at"])
    out = []
    for (kind, name, source, action), it in sorted(
        items.items(), key=lambda kv: tuple(x or "" for x in kv[0])
    ):
        of = sum(1 for r in runs if kind in r["sees"])
        used = len(it["runs"])
        seen = "yes" if it["uses"] else ("not_seen" if of else "unknown")
        out.append(
            {
                "kind": kind,
                "name": name,
                "source": source,
                "action": action,
                "runs": {"used": used, "of": max(of, used), "unseen": len(runs) - max(of, used)},
                "uses": it["uses"],
                "ok": it["ok"],
                "failed": it["failed"],
                "refused": it["refused"],
                "unknown": it["unknown"],
                "seen": seen,
                "first_seen": min(it["at"]) if it["at"] else None,
                "last_seen": max(it["at"]) if it["at"] else None,
                "versions": [
                    {"version": ver, **v}
                    for ver, v in sorted(it["ver"].items(), key=lambda kv: kv[1]["first_seen"])
                ][:20],
            }
        )
    return out


def _since(root: Path, models: list[dict]) -> tuple[str | None, list[dict]]:
    meta = record.read_meta(root)
    _show_alert(meta.alert)
    if meta.status == "ok":
        value = (meta.value or {}).get("since")
        if isinstance(value, str):
            return value, []
    firsts = [m["first"] for m in models if m.get("first")]
    problem = [] if meta.status == "ok" or meta.reason == "missing" else _problems(None, meta)
    return (min(firsts) if firsts else None), problem


_INV_KINDS = {"skills": "skill", "connections": "mcp", "keys": "key"}  # inventory list -> record kind


def _unused(inv: dict, runs: list[dict], kinds) -> list[dict]:
    """Inventory items no run in the window used, so counts.md lists them as not_seen / unknown (ORCH-416).
    One per kind and name: the record and the inventory may name a different source for the same thing."""
    used = {(u["kind"], u["name"]) for r in runs for u in r["uses"]}
    out, seen = [], set()
    for tab, kind in _INV_KINDS.items():
        if kinds is not None and kind not in kinds:
            continue
        for item in inv[tab]:
            key = (kind, item["name"])
            if item.get("shadowed") or key in used or key in seen:
                continue
            seen.add(key)
            out.append({"kind": kind, "name": item["name"], "source": item["source"], "action": None})
    return out


def _runs_started(root: Path, day_from: str, day_to: str) -> int:
    """Helper runs orch itself started in the window (ORCH-966), whether or not the helper wrote record lines:
    a custom helper may write none, and Insights then says "not measured" instead of "no runs"."""
    from orch import runs_live

    try:
        recs = runs_live.records(root)
    except Exception:  # noqa: BLE001 - an unreadable run folder is "unknown", never a false count
        return 0
    return sum(day_from <= str(r.get("started_at") or "")[:10] <= day_to for r in recs)


def _skill_sources(runs: list[dict], inv: dict) -> None:
    """ORCH-3487: the agent tool names every skill it loads as its own ("harness"), also one of this workspace
    linked into its folder; a use counts for the skill the inventory shows (the one not shadowed), so a used
    workspace skill is not listed as unused next to a "harness" twin."""
    shown = {s["name"]: s["source"] for s in inv.get("skills") or [] if not s.get("shadowed")}
    for m in runs:
        for u in m["uses"]:
            if u["kind"] == "skill" and u["source"] == "harness" and u["name"] in shown:
                u["source"] = shown[u["name"]]


def _per_day(runs: list[dict], day_from: str, day_to: str) -> list[dict]:
    """ORCH-3487: runs per UTC day of the window, every day listed (0 included), for the Insights chart."""
    per: dict[str, int] = {}
    for m in runs:
        per[m["day"]] = per.get(m["day"], 0) + 1
    out, day, end = [], datetime.fromisoformat(day_from), datetime.fromisoformat(day_to)
    while day <= end and len(out) < 3650:
        key = day.strftime("%Y-%m-%d")
        out.append({"day": key, "runs": per.get(key, 0)})
        day += timedelta(days=1)
    return out


# --- the counts memory (ORCH-3589): what it keeps and when, in counts_memo.py ---
def _summaries(root: Path, runs: list[str], ticket):
    """(summary per counted run, problems): what _events and run_summary give, the summary of a run whose file
    is as it was when it was last read clean taken from the counts memory (see above)."""
    use_memo = ticket is None and os.name != "nt"
    dirs = record._quick_dirs(root) if use_memo and counts_memo.stamp() else None
    kept = counts_memo.load(root, dirs) if dirs is not None else {}
    keep: dict = {}
    out: dict = {}
    problems: list = []
    for run in runs:
        look = record._quick(root, run) if dirs is not None else None
        ident = list(look[0]) if look is not None and look[1] is None else None  # no pending writes
        entry = kept.get(run)
        if ident is not None and counts_memo.entry_ok(entry) and entry["id"] == ident:
            keep[run] = entry
            if entry["s"] is not None:
                out[run] = entry["s"]
            continue
        settled = ident is not None and counts_memo.settled(ident)  # before the read (a same-tick write)
        by_run, found = _events(root, [run], ticket)
        problems += found
        if any(p.legacy for p in found):  # a run made before orch checked it is never counted
            continue
        # nor its lines from before protection
        events = [e for e in by_run.get(run, []) if record.is_sealed(e)]
        summary = run_summary(events) if events else None
        if summary is not None:
            out[run] = summary
        kept_form = counts_memo.pack(summary)
        if (
            ident is not None
            and kept_form is not False
            and not found
            and settled
            and record._quick(root, run) == look
            and record._quick_dirs(root) == dirs
        ):
            keep[run] = {"id": ident, "s": kept_form}
    if dirs is not None and keep != kept:
        counts_memo.save(root, dirs, keep)
    return out, problems


def counts(root: Path, args) -> dict:
    from orch import config

    _check_filters(args.ticket, None)
    kinds = _kinds(args.kind, _USED_KINDS)
    day_from, day_to = _window(args)
    models = []
    drain_spooled(root)
    seen: dict = {}  # what each agent tool's collector reports, asked once per tool
    known = _known(root)
    summaries, unavailable = _summaries(root, known, args.ticket)
    flagged = {p["run"] for p in unavailable}
    for run, summary in summaries.items():
        if not day_from <= summary["day"] <= day_to:  # outside the window: only its first line (_since)
            models.append({"first": summary["first"], "day": summary["day"]})
            continue
        model = _model_of(
            run, summary, root=root, problem=run in flagged, sees_of=lambda h: tool_sees(root, h, seen)
        )
        model["first"] = summary["first"]
        models.append(model)
    folded, day_problems = counts_days.read(root, day_from, day_to, known, args.ticket)
    models += folded
    unavailable += [p for r in day_problems for p in _problems(None, r)]
    since, meta_problem = _since(root, models)
    unavailable += meta_problem
    runs = [m for m in models if day_from <= m["day"] <= day_to]
    if kinds is not None:
        for m in runs:
            m["sees"] = [k for k in m["sees"] if k in kinds]
            m["uses"] = [u for u in m["uses"] if u["kind"] in kinds]
    stamp = _today().strftime("%Y-%m-%dT%H:%M:%SZ")
    inv = inventory.document(root, stamp)
    _skill_sources(runs, inv)
    return {
        "schema": "orch.counts/1",
        "started": _runs_started(root, day_from, day_to),
        "generated_at": stamp,
        "since": since,
        "from": day_from,
        "to": day_to,
        "runs": len(runs),
        "tickets": len({m["ticket"] for m in runs}),
        "coverage": {"full": sum(not m["partial"] for m in runs), "partial": sum(m["partial"] for m in runs)},
        "days": _per_day(runs, day_from, day_to),
        "items": count_items(runs, _unused(inv, runs, kinds)),
        "inventory": inv,
        "sharing": {
            "counts": config.share_counts_state(root),
            "names": config.insights_share_names(root),  # the EFFECTIVE share_names (file AND the record)
            "last_sent": None,
            "queued": 0,
        },
        "unavailable": unavailable,
        "complete": not unavailable,
        "lost": record.lost_in(root, day_from, day_to),
    }
