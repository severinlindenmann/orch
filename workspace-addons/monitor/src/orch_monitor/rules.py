"""Rules: what to watch, when it counts, what then, who to tell (`orch.monitor.rule/1`, contracts/addons/monitor).

One model for every target (owner q8/q13): a rule watches a computer, a disk, a folder group, a program group or a
service, names one of that target's numbers and a threshold that must hold `for` a while (with a clear level, so
it does not flap, and an optional trend), and does one thing: tell, suggest, hold new helper starts, stop
programs or clean a catalogue entry.

Built-in rules ship in code (people switch them on/off or change their numbers; the change is a file under
.orch/addons/monitor/builtin.json). Rules a helper or a person adds are one plain JSON file each under
.orch/addons/monitor/rules/ (R1.3: readable and fixable by hand). A broken file is skipped with plain words, never
a crash, and never acts.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from copy import deepcopy

SCHEMA = "orch.monitor.rule/1"
STATES = ("trying", "on", "off")
DOS = ("tell", "suggest", "hold_starts", "lower", "stop", "clean")
ACTS = ("lower", "stop", "clean")  # change something: a try run first, unless it is a helper's rule for its own run
PROGRAM_ACTS = ("lower", "stop")
OFFERS = ("stop", "lower")  # what the button of a suggestion about programs does
LIVE_AT_ONCE = ("tell", "suggest", "hold_starts")  # reversible: live at once; stop/clean start as a try run
PICKS = ("all", "oldest", "newest", "biggest")
ID_RE = re.compile(r"^(?:r_[a-z0-9]{6,16}|b-[a-z0-9-]{2,40})$")
TID_RE = re.compile(r"^t_[a-z0-9]{6,16}$")
REPEATS_MAX = 2  # repeats (* + {n,m}) in one program pattern: each one more multiplies the work on a long line


def slow_pattern(p: str) -> bool:
    """A program pattern that can take very long on one command line (ORCH-3995): a repeat inside a repeat
    ((a+)+, ((a*))*), a choice or an optional part inside a repeat ((a|aa)+, (a?)+), a back reference, or more
    than REPEATS_MAX repeats. Read from the tree Python's own parser builds (flags such as (?x) included), so
    the check sees what the matcher runs."""
    from re import _constants as c
    from re import _parser

    try:
        tree = _parser.parse(p)
    except (re.error, RecursionError):
        return True
    repeat_ops = {c.MAX_REPEAT, c.MIN_REPEAT} | ({c.POSSESSIVE_REPEAT} if hasattr(c, "POSSESSIVE_REPEAT") else set())
    count = 0

    def slow(items, in_repeat: bool) -> bool:
        nonlocal count
        for op, av in items:
            if op in (c.GROUPREF, c.GROUPREF_EXISTS):
                return True
            if op in repeat_ops:
                _lo, hi, sub = av
                if in_repeat:
                    return True
                if hi != 1:  # an optional part (?) alone is cheap; any other repeat counts
                    count += 1
                    if count > REPEATS_MAX:
                        return True
                if slow(sub, hi != 1):
                    return True
            elif op == c.BRANCH:
                if in_repeat or any(slow(b, in_repeat) for b in av[1]):
                    return True
            elif op == c.SUBPATTERN:
                if slow(av[-1], in_repeat):
                    return True
            elif op in (c.ASSERT, c.ASSERT_NOT):
                if slow(av[1], in_repeat):
                    return True
            elif op == getattr(c, "ATOMIC_GROUP", None) and slow(av, in_repeat):
                return True
        return False

    return slow(tree, False)


NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
DURATION_RE = re.compile(r"^(\d{1,5})(s|m|h|d)$")
PER_HOUR_DEFAULT = 3
PER_HOUR_MAX = 3  # the guard rail: never more than 3 actions an hour per rule (owner list, concept §4)

# What each kind of target can be measured by. A rule naming another number is refused with these words.
METRICS = {
    "computer": {
        "cpu_pct": "processor busy, percent",
        "memory_pct": "memory pressure, percent (memory that is not available)",
        "load_per_core": "load per processor core",
        "helpers": "helpers running",
        "swap_gb": "swap in use, GB",
        "file_events_gb": "memory of the macOS service that notes file changes, GB (this computer, a Mac)",
        "down": "1 when the computer does not answer (other computers)",
    },
    "disk": {
        "free_gb": "free space, GB",
        "free_pct": "free space, percent",
        "days_to_full": "days until full at the last 6 hours' pace",
    },
    "folders": {"size_gb": "size, GB", "count": "folders that can go", "can_go_gb": "size of what can go, GB"},
    "programs": {
        "count": "programs running",
        "memory_gb": "their memory, GB",
        "cpu_pct": "their processor use, percent of one core",
        "oldest_min": "minutes the oldest one runs",
        "leftover": "programs a finished helper run left behind",
    },
    "service": {"down": "1 when the service does not answer"},
}
# Which actions make sense on which kind of target (concept §11.1 table).
ALLOWED_DO = {
    "computer": ("tell", "suggest", "hold_starts"),
    "disk": ("tell", "suggest", "hold_starts"),
    "folders": ("tell", "suggest", "clean"),
    "programs": ("tell", "suggest", "lower", "stop"),
    "service": ("tell", "suggest"),
}


# Other computers (ORCH-3578) are read only in step 3: their rules warn and suggest, on their computer and disks.
REMOTE_KINDS = ("computer", "disk")
REMOTE_DO = ("tell", "suggest")


def _real_day(text: str) -> bool:
    """A day that exists, written YYYY-MM-DD at the start (31 Feb or month 13 is none: a rule with such an end
    date ended on some other day, or not that year)."""
    from datetime import date

    if not re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return False
    try:
        date.fromisoformat(text[:10])
    except ValueError:
        return False
    return True


class RuleError(ValueError):
    """A rule that cannot be used; the text is plain words that say what to fix (R8.4)."""


def seconds(text: str | float | None, default: int = 0) -> int:
    if text is None or text == "":
        return default
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        if not math.isfinite(text) or text < 0:
            raise RuleError(f"'{text}' is not a duration. Write it like 30s, 10m, 2h or 1d.")
        return int(text)
    m = DURATION_RE.match(str(text).strip())
    if not m:
        raise RuleError(f"'{text}' is not a duration. Write it like 30s, 10m, 2h or 1d.")
    n, unit = int(m.group(1)), m.group(2)
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]


def kind_of(watch: dict) -> str:
    for k in ("computer", "disk", "folders", "programs", "service"):
        if k in watch:
            return k
    raise RuleError(
        "Say what the rule watches: computer, disk, folders, programs or service "
        '(e.g. {"programs": "Simulator"} or {"disk": "orch"}).'
    )


def new_id() -> str:
    return "r_" + secrets.token_hex(4)


def content_hash(rule: dict) -> str:
    """A hash of what the rule does (watch, when, then, scope). A person's yes stores it; any later edit of these
    parts no longer matches, so the rule goes back to trying (concept §10, cheap guard)."""
    part = {k: rule.get(k) for k in ("watch", "when", "then", "computer", "wide")}
    return hashlib.sha256(json.dumps(part, sort_keys=True).encode()).hexdigest()[:16]


def validate(raw: object) -> dict:
    """A clean copy of a rule, or RuleError with plain words. Unknown keys are kept (older peers ignore them).
    A value of the wrong kind that the checks below miss (a list where a word belongs, ...) is a RuleError too, never
    a crash: one bad rule file must not stop every look (ORCH-3808)."""
    try:
        return _validate(raw)
    except RuleError:
        raise
    except (TypeError, ValueError, AttributeError, KeyError, OverflowError, RecursionError) as e:
        raise RuleError("A value in this rule has the wrong kind (a list, number or word in the wrong place).") from e


def _threshold(when: dict, kind: str) -> None:
    """One number of the target with one threshold and an optional clear level (`when`, and `when.and`)."""
    metric = when.get("metric")
    if not isinstance(metric, str) or metric not in METRICS[kind]:
        names = ", ".join(METRICS[kind])
        raise RuleError(f"A {kind} rule measures one of: {names}.")
    has_over, has_under = "over" in when, "under" in when
    if has_over == has_under:
        raise RuleError('Give exactly one threshold: "over" or "under".')
    limit = when["over"] if has_over else when["under"]
    if not isinstance(limit, (int, float)) or isinstance(limit, bool) or not math.isfinite(limit) or limit < 0:
        raise RuleError("The threshold is a number of zero or more.")
    if "clear" in when:
        c = when["clear"]
        if not isinstance(c, (int, float)) or isinstance(c, bool) or not math.isfinite(c):
            raise RuleError("The clear level is a number.")
        if (has_over and c > limit) or (has_under and c < limit):
            raise RuleError("The clear level lies on the safe side of the threshold (under 'over', above 'under').")


def _validate(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise RuleError("A rule is a JSON object.")
    r = deepcopy(raw)
    if r.get("schema", SCHEMA) != SCHEMA:
        raise RuleError(f"This rule has schema {r.get('schema')!r}; Monitor reads {SCHEMA}.")
    r["schema"] = SCHEMA
    rid = r.get("id")
    if not isinstance(rid, str) or not ID_RE.match(rid):
        raise RuleError("The rule needs an id like r_ab12cd34.")
    title = r.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 80 or re.search(r"[<>\x00-\x1f]", title):
        raise RuleError("Give the rule a short plain title (at most 80 characters).")
    r["title"] = title.strip()
    r["computer"] = r.get("computer") or "this"
    comp = r["computer"]
    if comp != "this" and (not isinstance(comp, str) or not (comp == "others" or NAME_RE.match(comp))):
        raise RuleError('"computer" is "this", "others" (every computer you added) or the name of one.')
    watch = r.get("watch")
    if not isinstance(watch, dict):
        raise RuleError('Say what the rule watches in "watch".')
    kind = kind_of(watch)
    target = watch[kind]
    if kind == "programs":
        if not isinstance(target, str) or not target.strip() or len(target) > 200:
            raise RuleError("Give the programs as a name or pattern, e.g. Simulator|simctl.")
        try:
            re.compile(target)
        except re.error as e:
            raise RuleError(f"The program pattern '{target}' is not valid: {e}.") from e
        if slow_pattern(target):
            # ORCH-3995: it runs on every program's command line each tick; (a+)+ could stall the loop
            raise RuleError(
                f"The program pattern '{target}' could be slow (a repeat inside a repeat, a back reference or more "
                f"than {REPEATS_MAX} repeats); use plain names, e.g. node|python."
            )
        sb = watch.get("started_by", "orch")
        if sb not in ("orch", "anyone"):
            raise RuleError('started_by is "orch" (programs helpers started) or "anyone".')
        watch["started_by"] = sb
        if watch.get("ticket") is not None and not TID_RE.match(str(watch["ticket"])):
            raise RuleError("The ticket of a program rule is a ticket id like t_ab12cd.")
    elif kind == "computer":
        if target != "this":
            raise RuleError('Watch the computer as {"computer": "this"}; say which one in the rule\'s "computer".')
    elif kind == "disk":
        if not isinstance(target, str) or not re.match(r"^(orch|main|external|\*|[a-z0-9-]{1,48})$", target):
            raise RuleError('Name the disk: "orch" (the one orch is on), "main", "external", "*" or a disk id.')
    elif kind in ("folders", "service") and (not isinstance(target, str) or not NAME_RE.match(target)):
        raise RuleError(f"Name the {kind} with lowercase letters and dashes.")
    when = r.get("when")
    if not isinstance(when, dict):
        raise RuleError('Say when the rule counts in "when", e.g. {"metric": "count", "over": 2, "for": "10m"}.')
    _threshold(when, kind)
    when["for"] = seconds(when.get("for"), 0)
    if when["for"] > 7 * 86400:
        raise RuleError("A rule waits at most 7 days (for).")
    also = when.get("and")
    if also is not None:
        if not isinstance(also, dict):
            raise RuleError(
                '"and" is a second number that must be past its threshold too, e.g. {"metric": "cpu_pct", "over": 70}.'
            )
        if set(also) & {"for", "trend", "and"}:
            raise RuleError(
                '"and" takes a metric, one threshold and a clear level; "for" and "trend" belong to the rule.'
            )
        _threshold(also, kind)
        if also["metric"] == when["metric"]:
            raise RuleError('"and" names another number than the rule itself.')
    if when.get("trend") not in (None, "rising", "falling"):
        raise RuleError('trend is "rising" or "falling".')
    then = r.get("then")
    if not isinstance(then, dict) or then.get("do") not in DOS:
        raise RuleError("Say what happens in then.do: tell, suggest, hold_starts, lower, stop or clean.")
    do = then["do"]
    if do not in ALLOWED_DO[kind]:
        raise RuleError(f"A {kind} rule can: {', '.join(ALLOWED_DO[kind])}.")
    if "offer" in then and (do != "suggest" or then["offer"] not in OFFERS or kind not in ("programs", "computer")):
        raise RuleError('offer goes with then.do suggest on programs or the computer, and is "stop" or "lower".')
    if kind == "computer" and then.get("offer") == "stop":
        raise RuleError(
            "A rule on the whole computer can offer to lower the busiest helper programs, not to stop them."
        )
    if then.get("pick", "all") not in PICKS:
        raise RuleError("pick is all, oldest, newest or biggest.")
    then["pick"] = then.get("pick", "all")
    if do == "lower" and (then["pick"] != "all" or then.get("keep")):
        raise RuleError("A lower rule takes every matching program; pick and keep go with stop.")
    keep = then.get("keep", 0)
    if not isinstance(keep, int) or isinstance(keep, bool) or not 0 <= keep <= 1000:
        raise RuleError("keep is a whole number of programs to leave running.")
    if do == "clean":
        from . import catalogue

        entry = then.get("entry") or (target if kind == "folders" else None)
        if not isinstance(entry, str) or entry not in catalogue.ENTRIES:
            raise RuleError(
                f"clean takes one of Monitor's known entries ({', '.join(catalogue.ENTRIES)}), never a path."
            )
        then["entry"] = entry
    if comp != "this":
        if kind not in REMOTE_KINDS:
            raise RuleError("On other computers a rule watches the computer or its disks.")
        if then.get("offer") == "lower":
            raise RuleError("Monitor can slow down only programs on this computer.")
        if do not in REMOTE_DO:
            raise RuleError(
                "On other computers rules warn and suggest for now (then.do tell or suggest); "
                "stopping or cleaning there comes later."
            )
    if do == "hold_starts" and str(r.get("made_by", "")).startswith("agent:") and not rid.startswith("b-"):
        raise RuleError("Only built-in rules hold new helper starts; a helper's rule can tell or suggest.")
    tell = r.get("tell", "starter" if kind == "programs" else "home")
    if tell not in ("starter", "home") and not TID_RE.match(str(tell)):
        raise RuleError('tell is "starter" (the ticket whose helper started it), "home" or a ticket id.')
    r["tell"] = tell
    lim = r.get("limits") or {}
    if not isinstance(lim, dict):
        raise RuleError('limits is an object, e.g. {"per_hour": 2}.')
    per = lim.get("per_hour", PER_HOUR_DEFAULT)
    if not isinstance(per, int) or isinstance(per, bool) or not 1 <= per <= PER_HOUR_MAX:
        raise RuleError(f"A rule acts at most {PER_HOUR_MAX} times an hour (limits.per_hour 1 to {PER_HOUR_MAX}).")
    r["limits"] = {**lim, "per_hour": per}
    state = r.get("state")
    if state is None:
        state = "on" if do in LIVE_AT_ONCE else "trying"
    if state not in STATES:
        raise RuleError("state is trying, on or off.")
    r["state"] = state
    if r.get("ticket") is not None and not TID_RE.match(str(r["ticket"])):
        raise RuleError("ticket is the id of the ticket the rule belongs to (t_...).")
    ends = r.get("ends", "ticket_done" if r.get("ticket") else "never")
    if ends not in ("ticket_done", "never") and not _real_day(str(ends)):
        raise RuleError('ends is "ticket_done", "never" or a date (YYYY-MM-DD).')
    r["ends"] = ends
    r["wide"] = bool(r.get("wide", False))
    if r["wide"] and kind == "programs" and watch.get("started_by") != "anyone":
        watch["started_by"] = "anyone"
    if kind == "programs" and watch.get("started_by") == "anyone" and do in PROGRAM_ACTS and not r["wide"]:
        raise RuleError(
            f"A {do} rule touches only programs helpers started. To let one rule {do} any matching program, "
            "a person allows it wider: orch monitor rule wide <id>."
        )
    return r


# ---------------------------------------------------------------- built-in rules (owner q2/q4 defaults)


def _b(rid, title, watch, when, then, tell="home", state=None, note="", computer="this"):
    r = {
        "schema": SCHEMA,
        "id": rid,
        "title": title,
        "computer": computer,
        "watch": watch,
        "when": when,
        "then": then,
        "tell": tell,
        "made_by": "orch",
        "builtin": True,
        "note": note,
    }
    if state:
        r["state"] = state
    return r


BUILTIN = [
    _b(
        "b-memory-busy",
        "Memory short: new helpers wait",
        {"computer": "this"},
        {"metric": "memory_pct", "over": 90, "for": "5m", "clear": 80},
        {"do": "hold_starts"},
        note="Memory pressure, not 'used': cache counts as free.",
    ),
    _b(
        "b-load-busy",
        "Processor overloaded: new helpers wait",
        {"computer": "this"},
        # ORCH-4787: clear at 0.8, not 0.5: ten helpers at normal work keep the load near 0.6, so the hold stayed
        # on long after the overload; the 5 minutes over 1.0 before it fires again keep it from flapping
        {
            "metric": "load_per_core",
            "over": 1.0,
            "for": "5m",
            "clear": 0.8,
            "and": {"metric": "cpu_pct", "over": 70, "clear": 50},
        },
        {"do": "hold_starts"},
        note="Load per core and a processor that is really busy: many short programs push the load up while half the "
        "processor is idle (ORCH-4861). Windows has no load, so it never fires there.",
    ),
    _b(
        "b-disk-reserve",
        "Disk nearly full: new helpers wait",
        {"disk": "orch"},
        {"metric": "free_gb", "under": 10, "for": "1m", "clear": 12},
        {"do": "hold_starts"},
        note="An absolute reserve on the disk orch is on.",
    ),
    _b(
        "b-disk-low",
        "Disk getting full",
        {"disk": "orch"},
        {"metric": "free_gb", "under": 20, "for": "5m", "clear": 25},
        {"do": "suggest"},
    ),
    _b(
        "b-disk-full-soon",
        "Disk full within 2 days",
        {"disk": "orch"},
        {"metric": "days_to_full", "under": 2, "for": "30m", "clear": 3},
        {"do": "suggest"},
    ),
    _b(
        "b-leftover-programs",
        "Stop programs a finished helper left behind",
        {"programs": ".", "started_by": "orch"},
        {"metric": "leftover", "over": 0, "for": "10m"},
        {"do": "stop", "pick": "all", "keep": 0},
        tell="starter",
        state="on",
        note="Owner 12 Dec (ORCH-4025): stop them gently and log it. Programs of a finished run, and programs "
        "that run from a deleted helper copy or test folder.",
    ),
    _b(
        "b-test-homes",
        "Clean finished test folders",
        {"folders": "test-homes"},
        {"metric": "count", "over": 0, "for": "0s"},
        {"do": "clean", "entry": "test-homes"},
        state="on",
        note="Self-cleaning on: only test folders of finished runs (owner q4).",
    ),
    _b(
        "b-pytest-temp",
        "Clean old test temp folders",
        {"folders": "pytest-temp"},
        {"metric": "count", "over": 0, "for": "0s"},
        {"do": "clean", "entry": "pytest-temp"},
        state="on",
        note="Self-cleaning on: temp only (owner q4).",
    ),
    _b(
        "b-vm-run-logs",
        "Clean old Windows test run folders",
        {"folders": "vm-run-logs"},
        {"metric": "count", "over": 0, "for": "0s"},
        {"do": "clean", "entry": "vm-run-logs"},
        state="on",
    ),
    _b(
        "b-uv-cache",
        "Prune the uv cache",
        {"folders": "uv-cache"},
        {"metric": "size_gb", "over": 5, "for": "1h"},
        {"do": "clean", "entry": "uv-cache"},
        state="trying",
        note="A try run until a person turns it on (caches are not temp).",
    ),
    _b(
        "b-npm-cache",
        "Tidy the npm cache",
        {"folders": "npm-cache"},
        {"metric": "size_gb", "over": 3, "for": "1h"},
        {"do": "clean", "entry": "npm-cache"},
        state="trying",
    ),
    _b(
        "b-simulators",
        "Remove Simulator devices that no longer work",
        {"folders": "simulators-unavailable"},
        {"metric": "count", "over": 0, "for": "1h"},
        {"do": "clean", "entry": "simulators-unavailable"},
        state="trying",
    ),
    _b(
        "b-simulator-systems",
        "Remove Simulator systems nobody uses",
        {"folders": "simulator-systems"},
        {"metric": "count", "over": 0, "for": "1h"},
        {"do": "clean", "entry": "simulator-systems"},
        state="trying",
    ),
    _b(
        "b-xcode-build-data",
        "Clean old Xcode build data",
        {"folders": "xcode-build-data"},
        {"metric": "count", "over": 0, "for": "1h"},
        {"do": "clean", "entry": "xcode-build-data"},
        state="trying",
    ),
    _b(
        "b-helper-worktrees",
        "Helper copies of finished runs take space",
        {"folders": "helper-worktrees"},
        {"metric": "size_gb", "over": 20, "for": "1h"},
        {"do": "suggest"},
    ),
    _b(
        "b-orch-folders",
        "orch's own folder is big",
        {"folders": "orch-folders"},
        {"metric": "size_gb", "over": 10, "for": "1h"},
        {"do": "tell"},
    ),
    _b(
        "b-heavy-programs",
        "Many heavy programs from helpers",
        {"programs": "Simulator|xcodebuild|pytest|node|chrome|Chromium", "started_by": "orch"},
        {"metric": "count", "over": 12, "for": "10m"},
        {"do": "suggest"},
        tell="starter",
    ),
    _b(
        "b-load-lower",
        "Processor overloaded: slow down the busiest helper programs",
        {"computer": "this"},
        {"metric": "load_per_core", "over": 1.5, "for": "5m", "clear": 1.0},
        {"do": "suggest", "offer": "lower"},
        note="Offers to give the busiest ticket's programs less processor; nothing is stopped (ORCH-6863).",
    ),
    # ORCH-6815: on 31 Dec fseventsd held 7.4 of 16 GB after 5.5 days, normal is under 20 MB. Only a restart (or the
    # person's password) ends it, so Monitor tells and offers nothing.
    _b(
        "b-file-events",
        "A macOS service uses too much memory",
        {"computer": "this"},
        {"metric": "file_events_gb", "over": 1, "for": "10m", "clear": 0.5},
        {"do": "tell"},
        note="fseventsd, the macOS service that notes file changes. Other systems have none, so it never fires there.",
    ),
    # Other computers (ORCH-3578, owner q13): the same numbers there; they warn only (production too).
    _b(
        "b-others-down",
        "A computer does not answer",
        {"computer": "this"},
        {"metric": "down", "over": 0, "for": "3m"},
        {"do": "tell"},
        computer="others",
        note="While it does not answer, its other alerts are quiet.",
    ),
    _b(
        "b-others-memory",
        "Memory short on another computer",
        {"computer": "this"},
        {"metric": "memory_pct", "over": 90, "for": "5m", "clear": 80},
        {"do": "tell"},
        computer="others",
    ),
    _b(
        "b-others-load",
        "Processor overloaded on another computer",
        {"computer": "this"},
        {"metric": "load_per_core", "over": 1.0, "for": "5m", "clear": 0.5},
        {"do": "tell"},
        computer="others",
    ),
    _b(
        "b-others-disk",
        "Disk getting full on another computer",
        {"disk": "*"},
        {"metric": "free_pct", "under": 10, "for": "5m", "clear": 12},
        {"do": "tell"},
        computer="others",
    ),
    _b(
        "b-others-disk-soon",
        "Disk full within 2 days on another computer",
        {"disk": "*"},
        {"metric": "days_to_full", "under": 2, "for": "30m", "clear": 3},
        {"do": "tell"},
        computer="others",
    ),
]
BUILTIN_IDS = {r["id"] for r in BUILTIN}
OVERRIDABLE = ("state", "when", "then", "limits", "tell")


def builtins(overrides: dict | None = None, bad: list | None = None) -> list[dict]:
    """The built-in rules with a person's changes (on/off, numbers) applied; a bad change is ignored (and, when
    `bad` is given, listed there as {file, error}), so one wrong value never stops the built-ins."""
    out = []
    for b in BUILTIN:
        r = deepcopy(b)
        ov = (overrides or {}).get(r["id"])
        if isinstance(ov, dict):
            cand = deepcopy(r)
            for k in OVERRIDABLE:
                if k in ov:
                    base = cand.get(k)
                    cand[k] = {**base, **ov[k]} if isinstance(ov[k], dict) and isinstance(base, dict) else ov[k]
            try:
                r = validate(cand)
            except Exception as e:  # noqa: BLE001 - any wrong type in a person's change: keep the default
                if bad is not None:
                    why = str(e) if isinstance(e, RuleError) else "a value has the wrong type"
                    bad.append({"file": f"builtin.json ({r['id']})", "error": f"{why} The default is used."})
                r = validate(r)
        else:
            r = validate(r)
        r["builtin"] = True
        out.append(r)
    return out


# ---------------------------------------------------------------- CLI shorthand

_WHEN_RE = re.compile(
    r"^\s*([a-z_]+)\s*(>|<)\s*([0-9.]+)\s*(?:for\s+(\d+[smhd]))?\s*(?:clear\s+([0-9.]+))?\s*(rising|falling)?\s*$"
)


def parse_watch(text: str) -> dict:
    """`programs:Simulator|simctl`, `disk:orch`, `computer`, `folders:test-homes`, `service:shop`."""
    kind, _, value = text.partition(":")
    kind = kind.strip()
    if kind == "computer":
        return {"computer": "this"}
    if kind not in ("disk", "folders", "programs", "service") or not value.strip():
        raise RuleError(
            "Write --watch as kind:name, e.g. programs:Simulator, disk:orch, folders:test-homes or computer."
        )
    value = value.strip()
    if kind == "folders":
        from . import catalogue

        if value not in catalogue.ALL:
            raise RuleError(f"Monitor does not know the folders '{value}'. It knows: {', '.join(catalogue.ALL)}.")
    return {kind: value}


def parse_when(text: str) -> dict:
    """`count>2 for 10m`, `free_gb<20 for 5m clear 25`, `memory_pct>90 for 5m rising`."""
    m = _WHEN_RE.match(text or "")
    if not m:
        raise RuleError('Write --when like "count>2 for 10m" or "free_gb<20 for 5m clear 25".')
    metric, op, num, dur, clear, trend = m.groups()
    try:  # the pattern lets "1.2.3" and "." through: the sentence, never a traceback
        out: dict = {"metric": metric, "over" if op == ">" else "under": float(num) if "." in num else int(num)}
        if clear:
            out["clear"] = float(clear) if "." in clear else int(clear)
    except ValueError:
        raise RuleError('Write --when like "count>2 for 10m" or "free_gb<20 for 5m clear 25".') from None
    if dur:
        out["for"] = dur
    if trend:
        out["trend"] = trend
    return out


def describe(rule: dict) -> str:
    """One plain line: 'programs Simulator: count over 2 for 10m -> stop (oldest, keep 2)'."""
    w, n, t = rule["watch"], rule["when"], rule["then"]
    kind = kind_of(w)
    comp = rule.get("computer", "this")
    where = {"this": "this computer", "others": "every other computer"}.get(comp, comp)
    what = where if kind == "computer" else f"{kind} {w[kind]}" + ("" if comp == "this" else f" on {where}")
    count = " and ".join(
        f"{x['metric']} over {x['over']}" if "over" in x else f"{x['metric']} under {x['under']}"
        for x in (n, n.get("and"))
        if x
    )
    dur = f" for {_dur(n['for'])}" if n.get("for") else ""
    extra = []
    if t["do"] == "stop":
        extra.append(t.get("pick", "all"))
        if t.get("keep"):
            extra.append(f"keep {t['keep']}")
    if t["do"] == "clean":
        extra.append(t["entry"])
    if t.get("offer") == "lower":
        extra.append("offers to slow them down")
    tail = f" ({', '.join(extra)})" if extra else ""
    return f"{what}: {count}{dur} -> {t['do']}{tail}"


def _dur(s: int) -> str:
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n and s % n == 0:
            return f"{s // n}{unit}"
    return f"{s}s"
