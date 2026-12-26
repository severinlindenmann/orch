"""Every dashboard page, page by page (ORCH-3584): seed a throwaway workspace, turn on every add-on with a page,
open each core and add-on page twice in a new browser (cold, then warm) and fail on a slow page or a failed read.

usage: python e2e/perf/page_times.py <base folder> [--tickets 2000] [--limits e2e/perf/limits.json]
         [--against <develop's out/page-times.json> [--also <an older develop run's page-times.json>]...]

Run it like check_limits.py: orch installed as a tool and on PATH, ORCH_HOME a throwaway folder with
ORCH_HOME_STRICT=1, PW_DIR the folder holding node_modules/playwright, <base> a throwaway folder.
Per page (measure_dash.cjs --addons ... --warm): the time until it shows its content on the first open (cold) and on
the second open right after (warm), and every read or add-on file that answered 400 or more.
- The owner's limits (limits.json: page_cold_seconds 3, page_warm_seconds 1) fail the run nightly and by hand.
- --against (the merge queue, R8.3): the limits are only shown; a page fails only when it is more than 30% AND
  more than 0.5 s slower than on develop (check_limits.regressions), or when it fails here and works on develop.
  develop is the slowest number of its newest runs (--against plus each --also, check_limits.slowest_of, ORCH-3933):
  the same page on develop took 0.28 s in one run and 1.03 s in another, and a group measured against develop's
  fastest run failed on +0.2..0.6 s pages while every page stayed far under the owner's limits.
- A read that answers 400 or more fails the run in both modes: that is a broken page, not a slow one (the Files
  page answered 502 and showed nothing).
Every page is read SAMPLES times (each a new browser and sign-in link, the dashboard started once) and the middle
time counts (check_limits.middle, as the limits job does); a miss gets MORE_ON_MISS more reads and the middle of all
of them counts (ORCH-4168). In the merge queue a page that still misses is measured a second time, AGAIN new reads on
their own, and counts only when it misses there too (ORCH-4786).
GitHub's machines differ up to 2x in speed, so each run measures its own (scripts/perf_calibrate.py, as the limits
job does) into out/calibration.json, and on a slower machine develop's times count that much more (ORCH-4836). A
develop run without that file is compared as it is. Writes <base>/out/page-times.json (and pages-<n>.json per read) and adds the table to
the GitHub job summary.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "scripts"))

import baseline  # noqa: E402
import check_limits  # noqa: E402
import perf_calibrate  # noqa: E402

# Every add-on with a page a person opens from the menu (a frame of its own or drawn by the dashboard). Left out:
# browse (needs a browser of its own), sync (needs a second place to sync with).
PAGE_ADDONS = (
    "factory", "files", "focus", "insights", "personal", "skills", "usage",
    "lessons", "pull-requests", "services", "automation",
)  # fmt: skip
# ORCH-3933: below this a page's difference against develop is runner noise (develop's own runs differ by up to 0.75 s
# on one page). A real regression of a page is larger; the owner's limits (3 s cold, 1 s warm) still decide nightly.
PAGE_FLOOR_SECONDS = 0.5
# ORCH-4168: one read of a page is not a number on GitHub's runners. On unchanged develop Tickets list (warm) took
# 0.33 to 1.30 s (median 0.73 s, 4 of 14 reads over the owner's 1 s), Factory (warm) 0.33 to 1.24 s. Nightly run
# 49188760322 and queue group run 49368131663 failed on one or two high reads of one page and passed on a rerun.
# The middle of three reads drops one high read; a miss gets two more and the middle of all five counts.
SAMPLES = 3
MORE_ON_MISS = 2
# ORCH-4786: some pages answer either fast or slow (Factory 0.8 to 2.6 s within one run), so with 45 rows one page was
# over in the middle of five by chance: queue group #5739 failed on Factory (1.74 s, develop 1.07 s), its rerun on
# Personal (1.86 s, develop 1.01 s) with Factory fine. A real slowdown is slow in both measurements.
AGAIN = 5


def turn_on(ws: Path, orch: str, names: tuple[str, ...]) -> None:
    for name in names:
        for _ in range(3):  # an add-on install right after another can meet "orch is still updating"
            baseline.sh([orch, "addon", "add", name, "--yes"], ws, timeout=900, check=False)
            listed = baseline.sh([orch, "addon", "list"], ws).stdout
            if any(line.split()[:2] == [name, "on"] for line in listed.splitlines()):
                break
            time.sleep(5)
        else:
            raise SystemExit(f"Could not turn on {name}.")


def finished_ticket(ws: Path) -> str:
    """The ticket "One ticket" opens (E2E r12 #25): a finished one, by its key, as a person opens it from a link. A
    finished ticket is not in the live state, so the page reads it alone (GET /api/ticket/<key>); its warm reload
    took 4.4 s while the cold one took 0.6 s. Without one: the first ticket by id."""
    files = sorted((ws / ".orch" / "tickets").glob("t_*.json"))
    for f in files:
        try:
            t = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(t, dict) and t.get("status") == "done" and isinstance(t.get("key"), str) and t["key"]:
            return t["key"]
    return files[0].stem


def measure(ws: Path, orch: str, out: Path, stop: bool = True) -> dict:
    """One run of every page, cold and warm, on a new browser with a new sign-in link. stop=False leaves the
    dashboard running for the next read: started again for each read, its First load took 1.2-2.0 s instead of
    0.7-0.9 s (develop's perf runs 49698744857, 49698737548, 49688731870), the time of a restart, not of the page."""
    r = baseline.sh([orch, "start", "--print-launch-url", "--no-open", "--json"], ws, timeout=300)
    launch = next(x["url"] for x in json.loads(r.stdout)["launch"] if x.get("addon") == "dashboard")
    tid = finished_ticket(ws)
    try:
        baseline.sh(["node", str(HERE / "measure_dash.cjs"), launch, tid, "--idle-seconds", "0",
                     "--timeout-ms", "60000", "--addons", ",".join(PAGE_ADDONS), "--warm", "--out", str(out)],
                    ws, timeout=1800)  # fmt: skip
    finally:
        if stop:
            baseline.sh([orch, "stop"], ws, check=False, timeout=120)
    return json.loads(out.read_text())


def limit_of(page: str, lim: dict) -> float:
    return lim["page_warm_seconds"] if page.endswith(" (warm)") else lim["page_cold_seconds"]


def check(lim: dict, dash: dict) -> tuple[list[str], list[str]]:
    """(table lines, every slow or broken page in plain words), against the owner's limits."""
    lines = ["| Page | Usable after | Limit | Failed reads |", "|---|---:|---:|---|"]
    bad = failed_reads(dash)
    for r in dash.get("rows", []):
        ms, limit = r.get("ms"), limit_of(r["page"], lim)
        shown = "fails" if r.get("err") or ms is None else f"{ms / 1000:.2f} s"
        reads = ", ".join(f"{p} {s}" for p, s in r.get("failed") or []) or "-"
        lines.append(f"| {r['page']} | {shown} | {limit:.1f} s | {reads} |")
        if r.get("err") or ms is None or ms > limit * 1000:
            why = f": {r['err']}" if r.get("err") else check_limits.slowest(r)
            bad.append(f"{r['page']} was usable after {shown} (limit {limit} s){why}")
    return lines, bad


def failed_reads(dash: dict) -> list[str]:
    return [
        f"{r['page']}: {p} answered {s}" for r in dash.get("rows", []) for p, s in (r.get("failed") or [])
    ]


def develop_here(out: Path, against: str | None, also: list[str]) -> dict | None:
    """develop's numbers for this machine (ORCH-4836): measure this machine into out/calibration.json (kept with the
    results, so develop's runs carry their speed), rewrite each develop file whose machine was faster, then take the
    slowest of them. None without --against."""
    here = out / perf_calibrate.NAME
    perf_calibrate.main(["measure", str(here)])
    if against is None:
        return None
    for f in (against, *also):
        perf_calibrate.main(["scale", f, str(here)])
    return check_limits._develop(against, also)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--tickets", type=int, default=2000)
    ap.add_argument("--limits", default=str(HERE / "limits.json"))
    ap.add_argument(
        "--against",
        default=None,
        help="develop's out/page-times.json: fail only on a >30%% and >0.5 s regression",
    )
    ap.add_argument("--also", action="append", default=[], help="the same file of an older develop run")
    a = ap.parse_args(argv)
    if os.environ.get("ORCH_HOME_STRICT") != "1":
        raise SystemExit("Run it in a throwaway home: ORCH_HOME=<throwaway folder>, ORCH_HOME_STRICT=1.")
    orch = shutil.which("orch")
    if not orch:
        raise SystemExit("No orch on PATH (install it as a tool in the throwaway home first).")
    lim = json.loads(Path(a.limits).read_text(encoding="utf-8"))
    py = baseline.orch_python(orch)
    base = Path(a.base).resolve()
    out = base / "out"
    out.mkdir(parents=True, exist_ok=True)
    develop = develop_here(out, a.against, a.also)  # first: the machine is still quiet
    ws = base / f"pages{a.tickets}"
    stand_in = baseline.seed(ws, a.tickets, orch, py) if not ws.exists() else None
    try:
        turn_on(ws, orch, ("dashboard", *PAGE_ADDONS))
        try:
            dash = sampled(
                lambda n: measure(ws, orch, out / f"pages-{n}.json", stop=False),
                (lambda d: check(lim, d)[1]) if a.against is None else (lambda d: _against(d, develop)),
            )
            if a.against is not None:
                dash = confirmed(
                    dash, lambda n: measure(ws, orch, out / f"pages-{n}.json", stop=False), develop
                )
        finally:
            baseline.sh([orch, "stop"], ws, check=False, timeout=120)  # once, after the last read
    finally:
        baseline.stand_in_end(stand_in)
    lines, over = check(lim, dash)
    text = f"### Every page, cold and warm ({a.tickets:,} tickets)\n\n" + "\n".join(lines) + "\n"
    (out / "page-times.json").write_text(json.dumps({"dash": dash, "too_slow": over}, indent=1) + "\n")
    if a.against is not None:
        bad = _against(dash, develop)
        text += f"\n{len(over)} over the owner's limit (shown only, R8.3).\n" if over else ""
        if develop is None:
            text += "\nNo develop numbers to compare with: only failed reads fail.\n"
    else:
        bad = over
    if bad:
        text += "\n**Slow or broken:**\n" + "\n".join(f"- {b}" for b in bad) + "\n"
    print(text)
    check_limits.summarize(text)
    if bad:
        return 1
    print("Every page is within its limit and every read answered.")
    return 0


def sampled(take, missed) -> dict:
    """The middle of SAMPLES reads per page (take(n) is read n); when `missed` finds a slow or broken page,
    MORE_ON_MISS more reads and the middle of all of them. A read that failed in any run stays failed: a broken
    page is not noise."""
    runs = [take(n) for n in range(1, SAMPLES + 1)]
    dash = _middle(runs)
    miss = missed(dash)
    if miss:
        print(
            f"{len(miss)} missed: reading every page {MORE_ON_MISS} more times, the middle of all counts.",
            flush=True,
        )
        runs += [take(n) for n in range(SAMPLES + 1, SAMPLES + MORE_ON_MISS + 1)]
        dash = _middle(runs)
    return dash


def confirmed(dash: dict, take, develop: dict | None) -> dict:
    """The merge queue's second look (ORCH-4786): when a page is still slower than develop, AGAIN new reads, judged
    on their own. A page that misses in both keeps its first number and fails; one that is fine the second time
    shows that number. A read that failed in either stays failed."""
    slow = _slower(dash, develop)
    if not slow:
        return dash
    print(f"{', '.join(sorted(slow))} still slower than develop: measuring again, only a second miss counts.",
          flush=True)  # fmt: skip
    first = SAMPLES + MORE_ON_MISS + 1
    second = _middle([take(n) for n in range(first, first + AGAIN)])
    both = slow & _slower(second, develop)
    new = {r["page"]: r for r in second.get("rows", [])}
    rows = []
    for r in dash.get("rows", []):
        o = new.get(r["page"])
        failed = [*(r.get("failed") or []), *((o or {}).get("failed") or [])]
        rows.append({**(o if o and r["page"] in slow - both else r), "failed": failed})
    return {**dash, "rows": rows}


def _slower(dash: dict, develop: dict | None) -> set[str]:
    """The pages slower than develop allows (or that fail here and work there); failed reads aside."""
    clean = [{**r, "failed": []} for r in dash.get("rows", [])]
    return {r["page"] for r in clean if _against({"rows": [r]}, develop)}


def _middle(runs: list[dict]) -> dict:
    got = check_limits.middle(runs)
    failed: dict[str, list] = {}
    for run in runs:
        for r in run.get("rows", []):
            failed.setdefault(r["page"], []).extend(r.get("failed") or [])
    return {**got, "rows": [{**r, "failed": failed.get(r["page"], [])} for r in got.get("rows", [])]}


def _against(dash: dict, develop: dict | None) -> list[str]:
    """The merge queue's verdict: failed reads, plus pages more than 30% and more than 0.5 s slower than develop
    (when it has numbers)."""
    bad = failed_reads(dash)
    if develop is not None:
        dev = {"commands": {}, "dash": develop.get("dash")}
        bad += check_limits.regressions({}, dash, dev, floor_seconds=PAGE_FLOOR_SECONDS)[1]
    return bad


if __name__ == "__main__":
    raise SystemExit(main())
