"""Runs of a repeating ticket (a role) and what came of them (ORCH-827, ORCH-814).

Three local files next to runs.jsonl in .orch/addons/automation/ (gitignored like it):
- runs.jsonl      one line per finished or skipped run: {ticket, at, took, exit, run?, script?, skipped?, crashed?};
                  kept for RUN_DAYS days (trim_runs)
- outcomes.jsonl  the result a helper wrote for one run: {ticket, run, outcome, text, checked[], files[], cost?, at};
                  a second result for the same run replaces the first (newest line wins)
- findings.jsonl  one line per finding seen in a run: {role, run, title, match, ticket, at, files[]}

A run gets its number when it starts (`begin`, kept as state[ticket].current_run), so a result or a finding written
while it runs names that run and never a later one. Older lines without a number are numbered by their order.
The totals are one function (`totals`) used by the role ticket page and the Automation page alike.
Files: "opened" is a first open in the dashboard's file viewer (.orch/addons/dashboard/file-opens.json, written by
the dashboard); a run file older than the day that measuring started is unknown, never "unopened".
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import orchcli, runfiles, scripts
from .cron import fmt, parse
from .runner import _replace, append_run, file_lock, load_state, sdir, update_state

OUTCOMES = ("ok", "problems", "not-finished", "failed")
OUTCOME_WORDS = {
    "ok": "no problems found",
    "problems": "problems reported",
    "not-finished": "not finished",
    "failed": "failed",
    "skipped": "skipped, nothing changed",
    "running": "running now",
    "none": "finished, no result written",
    "stopped": "stopped early",
}
OUTCOME_TONE = {
    "ok": "ok",
    "problems": "ok",
    "not-finished": "warn",
    "failed": "bad",
    "skipped": "none",
    "running": "working",
    "none": "none",
    "stopped": "bad",
}
MAX_TEXT, MAX_LINES, MAX_FILES = 400, 12, 20
FILE_NAME = re.compile(r"[^/\\\x00]{1,240}")
OPENS = Path("addons") / "dashboard" / "file-opens.json"


def _lines(root: Path, name: str) -> list[dict]:
    try:
        raw = (sdir(root) / name).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in raw:
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


def _append(root: Path, name: str, line: dict) -> None:
    with runfiles.open_append(sdir(root) / name) as f:
        f.write(json.dumps(line) + "\n")


def _plain(text: object, n: int) -> str:
    s = re.sub(r"[\x00-\x1f\x7f  ]+", " ", str(text or "")).strip()
    return s[:n]


def run_lines(root: Path, tid: str) -> list[dict]:
    """The ticket's run lines, oldest first, each with its number ("run")."""
    return _numbered(
        [x for x in _lines(root, "runs.jsonl") if x.get("ticket") == tid and isinstance(x.get("at"), str)]
    )


def _numbered(mine: list[dict]) -> list[dict]:
    """One ticket's run lines, oldest first, each with its number."""
    mine.sort(key=lambda x: x["at"])
    used = 0
    for x in mine:
        n = x.get("run")
        if isinstance(n, int) and n > used:
            used = n
        else:
            used += 1
            x["run"] = used
    return mine


# ORCH-5040: a 5-minute repeat writes 288 lines a day and every run start reads the whole file. A repeat that runs
# rarely keeps its newest runs for longer, so a weekly or monthly one still has a run history.
RUN_DAYS = 30
RUNS_KEPT, KEPT_DAYS = 20, 365  # the newest runs of a ticket stay for up to a year


def trim_runs(root: Path, now: datetime) -> int:
    """Drop the old lines of runs.jsonl; how many went. The lines that stay keep the number they had, also those
    numbered only by their order. Older than RUN_DAYS goes, but a ticket's newest RUNS_KEPT stay KEPT_DAYS."""
    d = sdir(root)
    p = d / "runs.jsonl"
    month, year = now - timedelta(days=RUN_DAYS), now - timedelta(days=KEPT_DAYS)
    with file_lock(d / "state.lock") as got:
        if not got or p.is_symlink():
            return 0
        by: dict[str, list[dict]] = {}
        rows = _lines(root, "runs.jsonl")
        for x in rows:
            if isinstance(x.get("ticket"), str) and parse(x.get("at")):
                by.setdefault(x["ticket"], []).append(x)
        keep = set()
        for mine in by.values():
            newest = len(mine) - RUNS_KEPT
            for i, x in enumerate(_numbered(mine)):
                at = parse(x["at"])
                if at >= month or (i >= newest and at >= year):
                    keep.add(id(x))
        gone = len(rows) - len(keep)
        if not gone:
            return 0
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".runs-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(x) + "\n" for x in rows if id(x) in keep)
            _replace(tmp, p)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return gone


def crashed(t: dict | None, at: str | None) -> bool:
    """The newest helper run that ended since `at` ended with an error (core's run record on the ticket, ORCH-5458).
    A minute early counts: Start now notes its time just after core started the run."""
    since = parse(at)
    ended = [
        r
        for r in (t or {}).get("runs") or []
        if isinstance(r, dict) and r.get("ended") and since and (start := parse(r.get("started")))
        and start >= since - timedelta(minutes=1)
    ]  # fmt: skip
    return bool(ended) and ended[-1].get("failed") is True


def begin(root: Path, tid: str, at: str | None = None, limit: int | None = None) -> int:
    """A run starts now: give it the next number and remember it as the ticket's current run, with the time limit
    that holds for it (a change counts from the next run)."""
    st = load_state(root).get(tid) or {}
    done = run_lines(root, tid)
    prev = st.get("current_run") or {}
    if (
        isinstance(prev.get("run"), int)
        and isinstance(prev.get("at"), str)
        and all(x["run"] != prev["run"] for x in done)
    ):
        # a run nobody watched to its end (Run now on a helper): keep it in the list before the next one starts
        bad = crashed(orchcli.ticket(root, tid), prev["at"])
        line = {"ticket": tid, "at": prev["at"], "took": None, "exit": 1 if bad else 0, "run": prev["run"]}
        append_run(root, {**line, **({"crashed": True} if bad else {})})
        done.append({"run": prev["run"]})
    n = max([x["run"] for x in done] + [int(st.get("run_count") or 0)]) + 1
    cur = {"run": n, "at": at or fmt(datetime.now(UTC)), **({"limit": limit} if limit else {})}
    update_state(root, tid, run_count=n, current_run=cur, lined_run=None)
    return n


def wait_in_line(root: Path, tid: str, n: int, limit: int | None = None) -> None:
    """Core put the start of run `n` in line and starts it by itself later: keep its number and time limit."""
    update_state(root, tid, lined_run={"run": n, "limit": limit})


def begin_lined(root: Path, tid: str, at: str | None = None, run: int | None = None) -> None:
    """The run that waited in line works now. With `run`: only when the helper names that run."""
    lined = (load_state(root).get(tid) or {}).get("lined_run") or {}
    if lined.get("run") and (run is None or run == lined["run"]):
        begin(root, tid, at, lined.get("limit"))


def current(root: Path, tid: str) -> int | None:
    """The run going on now; when its start was not stored (ORCH-3555), the newest run there is, else None."""
    st = load_state(root).get(tid) or {}
    cur = st.get("current_run") or {}
    if isinstance(cur.get("run"), int):
        return cur["run"]
    n = max([x["run"] for x in run_lines(root, tid)] + [int(st.get("run_count") or 0)])
    return n if n >= 1 else None


def named(root: Path, tid: str, run: int | None) -> int | None:
    """The run a helper's result or finding is for: the one it names, else the run going on. A number above the
    run that is stored as going on has not begun, and means that run too: a start that found the ticket busy
    hands the helper already at work the next run's number ("This is run 5" while run 4 runs), and that run
    never begins with this helper. With no stored start (ORCH-3555) the named number stands."""
    if run is None:
        return current(root, tid)
    begin_lined(root, tid, run=run)  # its result came before the loop saw it start
    going = ((load_state(root).get(tid) or {}).get("current_run") or {}).get("run")
    return going if isinstance(going, int) and run > going else run


def number_for(root: Path, tid: str, at: str) -> int | None:
    """The number the run that started at `at` got (None: it was started before runs had numbers)."""
    cur = (load_state(root).get(tid) or {}).get("current_run") or {}
    return cur.get("run") if cur.get("at") == at and isinstance(cur.get("run"), int) else None


def unfinished(root: Path, tid: str) -> bool:
    """The ticket's current run has no line yet: it was not seen to end (it may still be going on)."""
    cur = (load_state(root).get(tid) or {}).get("current_run") or {}
    return isinstance(cur.get("run"), int) and all(x["run"] != cur["run"] for x in run_lines(root, tid))


def skipped(root: Path, tid: str, at: str) -> None:
    """The quick check found nothing changed at a planned time: one run line that cost nothing."""
    n = begin(root, tid, at)
    append_run(root, {"ticket": tid, "at": at, "took": 0, "exit": 0, "run": n, "skipped": True})


def _files(files: list[str] | None) -> list[str]:
    out = []
    for f in files or []:
        name = Path(str(f)).name
        if FILE_NAME.fullmatch(name) and name not in out:
            out.append(name)
    return out[:MAX_FILES]


def result(
    root: Path,
    tid: str,
    text: str,
    outcome: str,
    checked: list[str] | None = None,
    files: list[str] | None = None,
    cost: float | None = None,
    run: int | None = None,
) -> dict:
    if outcome not in OUTCOMES:
        raise ValueError("The outcome is one of: " + ", ".join(OUTCOMES) + ".")
    n = named(root, tid, run)
    if not isinstance(n, int) or n < 1:
        raise ValueError("This ticket has no run yet. Say which one with --run.")
    text = _plain(text, MAX_TEXT)
    if not text:
        raise ValueError("Say in one line what the run found.")
    if cost is not None and not (0 <= cost < 10000):
        raise ValueError("The cost is a number of dollars between 0 and 10000.")
    line = {
        "ticket": tid,
        "run": n,
        "outcome": outcome,
        "text": text,
        "checked": [c for c in (_plain(c, 200) for c in (checked or [])) if c][:MAX_LINES],
        "files": _files(files),
        "at": fmt(datetime.now(UTC)),
    }
    if cost is not None:
        line["cost"] = round(float(cost), 2)
    _append(root, "outcomes.jsonl", line)
    return line


def match_name(title: str) -> str:
    """Two findings with the same match name are the same finding: lower case, letters and digits only, in any
    script (a title in Japanese or Russian has a name too, and "Größe" is not "Grüße")."""
    text = unicodedata.normalize("NFC", str(title)).lower()
    return " ".join(re.findall(r"[^\W_]+", text))[:120]


def finding_ticket(
    findings: list[dict], tickets: dict, role: str, match: str
) -> tuple[str | None, str | None]:
    """(open ticket to reuse, done ticket it follows) for a finding of `role` with this match name."""
    reuse = earlier = None
    for f in findings:
        if f.get("role") != role or f.get("match") != match:
            continue
        t = tickets.get(f.get("ticket"))
        if not t:
            continue
        if t.get("status") in ("done", "dropped"):
            earlier = t["id"]
        else:
            reuse = t["id"]
    return reuse, earlier


def finding_line(
    root: Path, role: str, run: int, title: str, ticket: str, match: str, files: list[str] | None = None
) -> dict:
    line = {
        "role": role,
        "run": run,
        "title": _plain(title, 200),
        "match": match,
        "ticket": ticket,
        "files": _files(files),
        "at": fmt(datetime.now(UTC)),
    }
    _append(root, "findings.jsonl", line)
    return line


def findings_of(root: Path, role: str | None = None) -> list[dict]:
    return [f for f in _lines(root, "findings.jsonl") if role is None or f.get("role") == role]


OPENS_MAX = 4 * 1024 * 1024  # the dashboard keeps at most 500 tickets in it; a bigger file is not read


def _opens(root: Path) -> dict:
    """The dashboard's record of opened files; {} when missing, a link, too big or no JSON object. Not
    runfiles.read_json: that reads 4096 bytes (pid files), and this record outgrows it after some sixty files."""
    p = root / ".orch" / OPENS
    try:
        if p.is_symlink() or not p.is_file() or p.stat().st_size > OPENS_MAX:
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _file_state(root: Path, tid: str, name: str, opens: dict) -> str:
    """opened / unopened / unknown for one run file of a ticket."""
    since = parse(opens.get("since"))
    if (opens.get("files") or {}).get(tid, {}).get(name):
        return "opened"
    if not since:
        return "unknown"
    for kind in ("artifacts", "evidence"):
        p = root / ".orch" / "tickets" / tid / kind / name
        try:
            made = datetime.fromtimestamp(p.stat().st_mtime, UTC)
        except OSError:
            continue
        return "unopened" if made >= since else "unknown"
    return "unknown"


def _file_kind(root: Path, tid: str, name: str) -> str:
    """The ticket folder a run file is in (the page opens it from there): artifacts unless only evidence has it."""
    base = root / ".orch" / "tickets" / tid
    return (
        "evidence"
        if not (base / "artifacts" / name).exists() and (base / "evidence" / name).exists()
        else "artifacts"
    )


def _script_name(t: dict) -> str | None:
    """The one script this repeat runs instead of a helper (ext.automation.script), or None."""
    name = ((t.get("ext") or {}).get("automation") or {}).get("script")
    return name if isinstance(name, str) and scripts.NAME_RE.match(name) else None


def _script_output(root: Path, tid: str, name: str, line: dict) -> str | None:
    """The file that holds what a failed script run printed (scripts._attach_log keeps it with the ticket's files
    as <name>-output.txt, a later one as "<name>-output (2).txt"): the one written when this run ended."""
    start = parse(line.get("at"))
    took = line.get("took") if isinstance(line.get("took"), int) else 0
    if not start:
        return None
    own = re.compile(re.escape(name) + r"-output(?: \(\d+\))?\.txt")
    try:
        found = [
            p for p in (root / ".orch" / "tickets" / tid / "artifacts").iterdir() if own.fullmatch(p.name)
        ]
    except OSError:
        return None
    best = None
    for p in found:
        try:
            late = p.stat().st_mtime - start.timestamp() - took
        except OSError:
            continue
        if -2 <= late <= 120 and (best is None or late < best[0]):
            best = (late, p.name)
    return best[1] if best else None


def runs(root: Path, t: dict, running: bool = False) -> list[dict]:
    """Every run of a role, newest first: number, when, how long, outcome (words and tone), what it checked, its
    files with their open state, its findings, cost when one was recorded."""
    tid = t["id"]
    lines = run_lines(root, tid)
    outcomes: dict[int, dict] = {}
    for o in _lines(root, "outcomes.jsonl"):
        if o.get("ticket") == tid and isinstance(o.get("run"), int):
            outcomes[o["run"]] = o
    found: dict[int, list[dict]] = {}
    for f in findings_of(root, tid):
        if isinstance(f.get("run"), int):
            found.setdefault(f["run"], []).append(f)
    opens = _opens(root)
    script = _script_name(t)
    out = []
    for x in lines:
        n = x["run"]
        o = outcomes.get(n)
        if x.get("skipped"):
            kind = "skipped"
        elif o:
            kind = o["outcome"]
        else:
            kind = "none" if x.get("exit") == 0 else "stopped"
        files = list((o or {}).get("files") or [])
        words, text = OUTCOME_WORDS[kind], (o or {}).get("text") or ""
        name = x.get("script") or script
        if name and not o and not x.get("skipped"):
            # a script's run, no helper: say what the script did and lead to what it printed (ORCH-5369)
            code = x.get("exit")
            if code == 0:
                words, text = "finished", f"The script {name} ran and ended without an error."
            else:
                kind, words = "failed", "the script failed"
                printed = _script_output(root, tid, name, x)
                files += [printed] if printed and printed not in files else []
                text = (
                    f"The script {name} was stopped at its time limit."
                    if code == scripts.TIMED_OUT
                    else f"The script {name} failed (exit code {code})."
                ) + (" Open what it printed to see why." if printed else "")
        for f in found.get(n, []):
            files += [name for name in f.get("files") or [] if name not in files]
        out.append(
            {
                "run": n,
                "at": x["at"],
                "took": x.get("took") if isinstance(x.get("took"), int) else None,
                "outcome": kind,
                "words": words,
                "tone": OUTCOME_TONE[kind],
                "text": text,
                "checked": (o or {}).get("checked") or [],
                "cost": 0 if kind == "skipped" else (o or {}).get("cost"),
                "files": [
                    {
                        "name": name,
                        "state": _file_state(root, tid, name, opens),
                        "kind": _file_kind(root, tid, name),
                    }
                    for name in files
                ],
                "findings": [{"title": f.get("title"), "ticket": f.get("ticket")} for f in found.get(n, [])],
                **({"script": x["script"]} if x.get("script") else {}),
            }
        )
    cur = (load_state(root).get(tid) or {}).get("current_run") or {}
    if isinstance(cur.get("run"), int) and not any(r["run"] == cur["run"] for r in out):
        o = outcomes.get(cur["run"])
        ended = "stopped" if crashed(t, cur.get("at")) else "none"
        kind = "running" if running else o["outcome"] if o else ended
        out.append(
            {
                "run": cur["run"],
                "at": cur.get("at"),
                "took": None,
                "outcome": kind,
                "words": OUTCOME_WORDS[kind],
                "tone": OUTCOME_TONE[kind],
                "text": (o or {}).get("text") or "",
                "checked": (o or {}).get("checked") or [],
                "cost": (o or {}).get("cost"),
                "files": [
                    {
                        "name": n2,
                        "state": _file_state(root, tid, n2, opens),
                        "kind": _file_kind(root, tid, n2),
                    }
                    for n2 in dict.fromkeys(
                        [
                            *((o or {}).get("files") or []),
                            *(x for f in found.get(cur["run"], []) for x in f.get("files") or []),
                        ]
                    )
                ],
                "findings": [
                    {"title": f.get("title"), "ticket": f.get("ticket")} for f in found.get(cur["run"], [])
                ],
            }
        )
    return list(reversed(out))


def totals(root: Path, t: dict, tickets: dict, run_list: list[dict] | None = None) -> dict:
    """The one count both pages show: runs by outcome, findings (sightings and distinct), the tickets they became
    (fixed = done, dropped, open; each ticket once), run files opened / unopened / unknown."""
    rl = run_list if run_list is not None else runs(root, t)
    by: dict[str, int] = {}
    for r in rl:
        by[r["outcome"]] = by.get(r["outcome"], 0) + 1
    fl = findings_of(root, t["id"])
    distinct = {f.get("match") or match_name(f.get("title") or "") for f in fl}
    tix = {f.get("ticket") for f in fl if f.get("ticket")}
    fixed = sum(1 for x in tix if (tickets.get(x) or {}).get("status") == "done")
    dropped = sum(1 for x in tix if (tickets.get(x) or {}).get("status") == "dropped")
    gone = sum(1 for x in tix if x not in tickets)
    files = {"opened": 0, "unopened": 0, "unknown": 0}
    seen = set()
    for r in rl:
        for f in r["files"]:
            if f["name"] not in seen:
                seen.add(f["name"])
                files[f["state"]] += 1
    cost = [r["cost"] for r in rl if isinstance(r.get("cost"), (int, float))]
    scripts = sorted({r["script"] for r in rl if r.get("script")})
    return {
        "runs": len(rl),
        "by_outcome": by,
        "scripts": {s: sum(1 for r in rl if r.get("script") == s) for s in scripts},
        "findings": len(fl),
        "distinct_findings": len(distinct),
        "tickets": len(tix),
        "fixed": fixed,
        "dropped": dropped,
        "open": len(tix) - fixed - dropped - gone,
        "files": files,
        "files_measured": bool(_opens(root).get("since")),
        "cost": round(sum(cost), 2) if any(c for c in cost) else None,
    }


def next_number(root: Path, tid: str) -> int:
    """The number the next run will get (begin gives it once the start worked)."""
    st = load_state(root).get(tid) or {}
    return max([x["run"] for x in run_lines(root, tid)] + [int(st.get("run_count") or 0)]) + 1


def prompt(tid: str, n: int) -> str:
    """The lines a role's helper reads at the start of run n: how to write its result and its findings."""
    return (
        f' This is run {n}. First read the newest history lines that start with "For the next run:" (the'
        " person's notes). When you finish, write its result once:"
        f' orch automation result {tid} "<what it found, one line>" --run {n}'
        " --outcome ok|problems|not-finished|failed"
        ' (add --checked "<line>" per thing checked and --file <name> per file it made).'
        f' Every problem it found: orch automation finding {tid} "<short title>" --run {n}'
        " (it makes or reuses the ticket)."
    )


def over_limit(root: Path, tid: str, now: datetime) -> int | None:
    """The limit in minutes when the ticket's current run started with one and has gone on longer, else None."""
    cur = (load_state(root).get(tid) or {}).get("current_run") or {}
    limit, at = cur.get("limit"), parse(cur.get("at"))
    if not isinstance(limit, int) or not at or cur.get("stopped"):
        return None
    if any(x["run"] == cur.get("run") for x in run_lines(root, tid)):
        return None  # that run was seen to end: its limit says nothing about a later run of the ticket
    return limit if (now - at).total_seconds() > limit * 60 else None


def mark_stopped(root: Path, tid: str) -> None:
    cur = dict((load_state(root).get(tid) or {}).get("current_run") or {})
    cur["stopped"] = True
    update_state(root, tid, current_run=cur)
