"""A CI job that hangs past its time limit (ORCH-3395).

7 Dec: develop ci run 47788783405 kept 'mobile / test' in progress long past its timeout-minutes 90
(GitHub lost the runner), and the release waited until the manager cancelled and re-ran it by hand.
The release keeper now does that itself, once per run, in every pass:

  1. a run it watches (the after-merge runs on develop, the release's test runs) has a job in progress
     longer than that job's timeout-minutes + HANG_GRACE_MIN: the run is cancelled, with a line on the
     keeper's role ticket;
  2. once GitHub says the run has stopped, its failed (and cancelled) jobs run once more: a new attempt of
     the same run, with a line on the role ticket. GitHub has not stopped it FORCE_AFTER_MIN after the
     cancel: the run is force-cancelled once;
  3. the new attempt hangs again: it is cancelled and NOT run again; the red run then takes the keeper's
     normal way (a red-develop ticket, a blocked release), with a line on the role ticket.

GitHub's job list gives no time limit, so it is read from the workflow files at the run's commit: a job's
`timeout-minutes`, through reusable workflows (`uses: ./.github/workflows/x.yml`, shown as
"caller / job"), with GitHub's default of 360 minutes where none is set or it cannot be read. The reader
only knows the shape GitHub workflow files have (a `jobs:` block of named jobs); anything it cannot read
counts as the default, so it never cancels early.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime

HANG_GRACE_MIN = 15  # past its own limit + this: the job hangs (the owner's rule, 7 Dec)
DEFAULT_LIMIT_MIN = 360  # GitHub's own timeout-minutes when a job sets none
FORCE_AFTER_MIN = 10  # a cancel GitHub has not carried out after this: force-cancel once
HOLD_MIN = 10  # a run re-run this recently can still read as cancelled: the keeper does not judge it red yet
KEEP_DAYS = 2  # records of handled runs kept this long
WORKFLOWS = ".github/workflows/"

_KEY = re.compile(r"^([A-Za-z0-9_-]+):\s*(?:#.*)?$")
_PROP = re.compile(r"^(name|timeout-minutes|uses):\s*(.*?)\s*$")
_EXPR = re.compile(r"\$\{\{.*?\}\}")


def _value(v: str) -> str:
    v = re.sub(r"\s+#.*$", "", v).strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
        v = v[1:-1]
    return v


def parse_jobs(text: str) -> dict[str, dict]:
    """{job key: {"name", "timeout", "uses"}} of one workflow file's `jobs:` block. timeout is None when
    the job sets none or an expression without a number; an expression with numbers (`... && 15 || 25`, a
    longer limit on this Mac's runner, ORCH-3901) gives its largest, so a job is never called hung early."""
    out: dict[str, dict] = {}
    lines = text.splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if re.match(r"^jobs:\s*(?:#.*)?$", ln))
    except StopIteration:
        return out
    job_ind = prop_ind = None
    cur: dict | None = None
    for ln in lines[start + 1 :]:
        body = ln.strip()
        if not body or body.startswith("#"):
            continue
        ind = len(ln) - len(ln.lstrip(" "))
        if job_ind is None:
            job_ind = ind
        if ind < job_ind:
            break  # the next top-level key
        if ind == job_ind:
            m = _KEY.match(body)
            cur = None
            if m:
                cur = out.setdefault(m[1], {"name": None, "timeout": None, "uses": None})
                prop_ind = None
            continue
        if cur is None:
            continue
        if prop_ind is None:
            prop_ind = ind
        if ind != prop_ind:
            continue
        m = _PROP.match(body)
        if not m:
            continue
        v = _value(m[2])
        if m[1] == "name":
            cur["name"] = v or None
        elif m[1] == "uses":
            cur["uses"] = v or None
        elif v.isdigit():
            cur["timeout"] = int(v)
        elif "${{" in v and (nums := re.findall(r"(?<![\w.-])\d+(?![\w.-])", re.sub(r"'[^']*'", "", v))):
            cur["timeout"] = max(int(n) for n in nums)
    return out


def _pattern(display: str) -> re.Pattern:
    """The job names GitHub shows for `display`: an expression part matches anything, and a matrix job without
    one in its name gets " (<values>)" after it."""
    body = ".*".join(re.escape(p) for p in _EXPR.split(display))
    return re.compile(rf"^{body}(?: \(.*\))?$")


def _displays(read: Callable[[str], str | None], workflow: str, depth: int) -> list[tuple[str, int]]:
    text = read(WORKFLOWS + workflow)
    if not text:
        return []
    out: list[tuple[str, int]] = []
    for key, j in parse_jobs(text).items():
        display = j["name"] or key
        uses = j["uses"] or ""
        if uses.startswith("./" + WORKFLOWS) and depth > 0:  # a reusable workflow: "caller / job"
            out += [
                (f"{display} / {d}", m) for d, m in _displays(read, uses[len("./" + WORKFLOWS) :], depth - 1)
            ]
        else:
            out.append((display, j["timeout"] or DEFAULT_LIMIT_MIN))
    return out


def job_limits(read: Callable[[str], str | None], workflow: str) -> list[tuple[re.Pattern, int]]:
    """(job name pattern, minutes) for every job of `workflow` (a file name in .github/workflows) and of the
    reusable workflows it calls (3 levels deep). `read(path)` gives a file's text or None."""
    return [(_pattern(d), m) for d, m in _displays(read, workflow, 3)]


def limit_of(name: str, limits: list[tuple[re.Pattern, int]]) -> int:
    """The time limit in minutes of the job GitHub shows as `name`: the longest of every pattern it matches
    (names can repeat or overlap through expressions; never an early cancel), the default when none does."""
    return max((mins for pat, mins in limits if pat.match(name)), default=DEFAULT_LIMIT_MIN)


def _ts(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def hung_jobs(
    jobs: list[dict], limits: list[tuple[re.Pattern, int]], at: datetime
) -> list[tuple[str, int, int]]:
    """(name, minutes running, limit) of every job still in progress past its limit + HANG_GRACE_MIN. A
    job with a conclusion has ended, whatever its status says (releasekeeper.job_done)."""
    out = []
    for j in jobs or []:
        if j.get("status") != "in_progress" or j.get("conclusion"):
            continue
        started = _ts(j.get("startedAt"))
        if started is None:
            continue
        ran = int((at - started).total_seconds() // 60)
        lim = limit_of(j.get("name") or "", limits)
        if ran > lim + HANG_GRACE_MIN:
            out.append((j.get("name") or "?", ran, lim))
    return out


def holds(st: dict, run_id) -> bool:
    """The keeper cancelled this run for a hang and has not re-run it yet, or re-ran it a moment ago:
    GitHub can still show it cancelled, which is not a red to act on."""
    rec = (st.get("hung") or {}).get(str(run_id))
    if not rec:
        return False
    if rec.get("phase") == "cancelled":
        return not rec.get("last")  # a second hang is a real red
    at = _ts(rec.get("rerun_at"))
    return rec.get("phase") == "rerun" and at is not None and (_now() - at).total_seconds() < HOLD_MIN * 60


def gave_up(st: dict, run_id) -> bool:
    """The run hung again after its one more try, or GitHub refused that try: its cancel is a real red."""
    rec = (st.get("hung") or {}).get(str(run_id)) or {}
    return bool(rec.get("last")) or rec.get("phase") in ("stopped", "gave-up")


def _now() -> datetime:
    from orch.releasekeeper import now

    return now()


def _what(names: list[tuple[str, int, int]]) -> str:
    return ", ".join(f"{n} ran {ran} min (limit {lim})" for n, ran, lim in names)


def watched_runs(w, st: dict) -> list[tuple[str, dict]]:
    """(workflow, run) of every unfinished run the keeper waits on: the after-merge runs on develop and the
    current release's test runs."""
    seen: set[str] = set()
    out: list[tuple[str, dict]] = []

    def add(wf: str, rows):
        for r in rows or []:
            rid = str(r.get("databaseId") or "")
            if rid and rid not in seen:
                seen.add(rid)
                out.append((wf, r))

    for wf in w.cfg.after_merge:
        for e in ("push", "schedule"):
            add(wf, [r for r in w.runs(wf, e) if r.get("event") == e])
    rel = st.get("release") or {}
    if rel.get("phase") == "testing" and rel.get("test_branch"):
        for wf, _ in w.cfg.workflows:
            add(wf, w.runs(wf, "workflow_dispatch", rel["test_branch"]))
    for rid in st.get("hung") or {}:  # a run being handled stays watched when it fell off the lists
        if rid not in seen and (st["hung"][rid].get("phase") == "cancelled"):
            r = w.run_info(rid)
            if r:
                seen.add(rid)
                out.append((st["hung"][rid].get("workflow") or "?", r))
    return out


def tend(w, st: dict, role: str) -> list[str]:
    """One pass over the watched runs (see the module text). Returns the keeper's lines; notes go on
    `role`."""
    at = _now()
    mem: dict = st.setdefault("hung", {})
    for rid in [k for k, v in mem.items() if (at - (_ts(v.get("at")) or at)).days >= KEEP_DAYS]:
        mem.pop(rid)
    out: list[str] = []
    cache: dict[tuple[str, str], list] = {}
    for wf, r in watched_runs(w, st):
        rid = str(r["databaseId"])
        rec = mem.get(rid)
        attempt = int(r.get("attempt") or 1)
        done = r.get("status") == "completed"
        url = r.get("url") or f"run {rid}"
        name = wf.rsplit(".", 1)[0]
        if rec and rec.get("phase") == "cancelled":
            # someone (or the keeper's red check) re-ran it already
            if attempt > int(rec.get("attempt") or 1):
                rec.update(phase="rerun", rerun_at=at.isoformat(timespec="seconds"))
                continue
            if done and rec.get("last"):  # the second hang has stopped: no third attempt
                rec["phase"] = "stopped"
                continue
            if done:
                if w.rerun_once(rid):
                    rec.update(phase="rerun", rerun_at=at.isoformat(timespec="seconds"))
                    line = f"{name} run {url}: stopped after the cancel; its failed jobs run once more"
                else:
                    rec["phase"] = "gave-up"
                    line = f"{name} run {url}: stopped after the cancel, but GitHub refused to run it again"
                w.note(role, line)
                out.append(line)
                continue
            asked = _ts(rec.get("cancel_at")) or at
            if not rec.get("forced") and (at - asked).total_seconds() > FORCE_AFTER_MIN * 60:
                if w.cancel_run(rid, force=True):
                    rec["forced"] = True
                    out.append(
                        f"{name} run {url}: still running {FORCE_AFTER_MIN} min after the cancel; "
                        "force-cancelled"
                    )
                else:
                    out.append(f"{name} run {url}: GitHub refused the force-cancel; again next pass")
            else:
                out.append(f"{name} run {url}: cancelled for a hang; waits for GitHub to stop it")
            continue
        if done or (rec and rec.get("phase") in ("stopped", "gave-up")):
            continue
        created = _ts(r.get("createdAt"))
        if created is not None and (at - created).total_seconds() < (HANG_GRACE_MIN + 1) * 60:
            continue  # too young for any job to be past a limit + the grace
        jobs = w.jobs(rid) or []
        sha = r.get("headSha") or ""
        if (wf, sha) not in cache:
            cache[(wf, sha)] = job_limits(lambda p, s=sha: w.workflow_file(s, p), wf)
        hung = hung_jobs(jobs, cache[(wf, sha)], at)
        if not hung:
            continue
        if not w.cancel_run(rid):
            out.append(f"{name} run {url}: {_what(hung)}; GitHub refused the cancel, again next pass")
            continue
        stamp = at.isoformat(timespec="seconds")
        if rec and rec.get("phase") == "rerun":  # its one more try hangs too: stop it, no third attempt
            # watched (and force-cancelled) like the first cancel, but never run again
            rec.update(phase="cancelled", last=True, attempt=attempt, cancel_at=stamp, forced=False)
            line = (
                f"{name} run {url}: hangs again after its one more try ({_what(hung)}): cancelled and "
                "not run again; the red run goes the normal way"
            )
        else:
            mem[rid] = {
                "workflow": wf,
                "phase": "cancelled",
                "attempt": attempt,
                "at": stamp,
                "cancel_at": stamp,
                "jobs": [n for n, _, _ in hung],
            }
            line = (
                f"{name} run {url}: {_what(hung)}, past the limit + {HANG_GRACE_MIN} min: cancelled; its "
                "failed jobs run once more when GitHub has stopped it"
            )
        w.note(role, line)
        out.append(line)
    return out
