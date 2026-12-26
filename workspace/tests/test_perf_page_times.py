"""The page-by-page check (e2e/perf/page_times.py, ORCH-3584): a page over 3 s cold or 1 s warm fails it, a
read that answers 400 or more fails it in every mode, and in the merge queue a page fails only on a >30%
regression."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PERF = Path(__file__).resolve().parents[2] / "e2e" / "perf"


def _page_times():
    sys.path.insert(0, str(PERF))  # it imports baseline.py and check_limits.py from its own folder
    try:
        spec = importlib.util.spec_from_file_location("perf_page_times", PERF / "page_times.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(PERF))
    return mod


def _limits() -> dict:
    return json.loads((PERF / "limits.json").read_text(encoding="utf-8"))


def _row(page, ms, failed=(), err=None):
    return {"page": page, "ms": ms, "err": err, "failed": [list(f) for f in failed], "reads": []}


def test_the_owners_page_limits_are_three_seconds_cold_and_one_warm():
    lim = _limits()
    assert lim["page_cold_seconds"] == 3.0 and lim["page_warm_seconds"] == 1.0


def test_slow_and_broken_pages_fail_against_the_limits():
    pt, lim = _page_times(), _limits()
    ok = {"rows": [_row("Files", 2900), _row("Files (warm)", 900)]}
    assert pt.check(lim, ok)[1] == []
    slow = {
        "rows": [_row("Insights", 3100), _row("Insights (warm)", 1100), _row("Docs", None, err="Timeout")]
    }
    bad = pt.check(lim, slow)[1]
    assert len(bad) == 3 and "Insights was usable after 3.10 s (limit 3.0 s)" in bad[0]
    assert "(limit 1.0 s)" in bad[1] and "Timeout" in bad[2]
    broken = {"rows": [_row("Files", 400, failed=[("/addon/files/api/tickets", 502)])]}
    assert pt.check(lim, broken)[1] == ["Files: /addon/files/api/tickets answered 502"]


def test_the_merge_queue_fails_on_failed_reads_and_regressions_only():
    pt = _page_times()
    develop = {"commands": {}, "dash": {"rows": [_row("Factory", 1000), _row("Insights", 1000)]}}
    now = {"rows": [_row("Factory", 4000), _row("Insights", 1100), _row("Usage", 9000)]}
    bad = pt._against(now, develop)
    assert len(bad) == 1 and bad[0].startswith("Factory: 4.00 s")  # Usage is new: shown, never failed
    assert pt._against(now, None) == []  # no develop numbers: only failed reads fail
    now["rows"].append(_row("Files", 300, failed=[("/addon/files/api/tickets", 502)]))
    assert pt._against(now, None) == ["Files: /addon/files/api/tickets answered 502"]


def test_every_menu_addon_page_is_measured():
    pt = _page_times()
    assert {"factory", "files", "insights", "skills", "usage", "focus"} <= set(pt.PAGE_ADDONS)
    script = (PERF / "measure_dash.cjs").read_text(encoding="utf-8")
    for page in ("#docs", "#settings", "#chat", "#review", "#home"):
        assert f"'{page}'" in script


# ORCH-3933: develop's three newest perf runs before the queue groups #4703/#4704 (48728942928, 48675313750,
# 48541690282) for the pages that failed there, and what the groups measured after the second measurement.
_DEVELOP_RUNS = (
    {"Tickets list": 396, "Tickets board": 300, "Search": 173, "Review (warm)": 155, "One ticket (warm)": 516,
     "Chat": 276, "Live": 191, "Documentation": 306, "Documentation (warm)": 189, "Insights (warm)": 726,
     "Files": 305},
    {"Tickets list": 1295, "Tickets board": 554, "Search": 563, "Review (warm)": 170,
     "One ticket (warm)": 371, "Chat": 515, "Live": 256, "Documentation": 279, "Documentation (warm)": 607,
     "Insights (warm)": 933, "Files": 578},
    {"Tickets list": 403, "Tickets board": 609, "Search": 415, "Review (warm)": 443, "One ticket (warm)": 301,
     "Chat": 351, "Live": 167, "Documentation": 582, "Documentation (warm)": 307, "Insights (warm)": 761,
     "Files": 287},
)  # fmt: skip
_GROUPS = (
    {"Tickets list": 690, "Tickets board": 580, "Review (warm)": 360, "Live": 400, "Files": 550},  # #4704
    {"Review (warm)": 390, "Chat": 690, "Documentation": 660, "Documentation (warm)": 560},  # #4703
    {"Search": 480, "One ticket (warm)": 770, "Chat": 910, "Documentation": 800, "Documentation (warm)": 580,
     "Insights (warm)": 950},  # the group before them
)  # fmt: skip


def _develop_files(tmp_path):
    paths = []
    for i, run in enumerate(_DEVELOP_RUNS):
        p = tmp_path / f"develop-{i}.json"
        p.write_text(json.dumps({"dash": {"rows": [_row(k, v) for k, v in run.items()]}}), encoding="utf-8")
        paths.append(str(p))
    return paths


def test_a_page_that_is_not_there_is_no_fast_page():
    """The Live row opened '#live', no page of the dashboard: it timed "Page not found" every night."""
    root = Path(__file__).resolve().parents[2]
    script = (root / "e2e" / "perf" / "measure_dash.cjs").read_text(encoding="utf-8")
    app = (root / "workspace-addons/dashboard/src/orch_dashboard/web/app.js").read_text(encoding="utf-8")
    assert "'#live'" not in script
    assert "'data-key':'not-found'" in app and '[data-key="not-found"]' in script  # the page's own mark


def test_the_blocked_queue_groups_pass_against_develops_three_newest_runs(tmp_path):
    pt = _page_times()
    first, *also = _develop_files(tmp_path)
    develop = pt.check_limits._develop(first, also)
    for group in _GROUPS:
        now = {"rows": [_row(k, v) for k, v in group.items()]}
        assert pt._against(now, develop) == []
        # the old check (develop's newest run alone, 0.2 s floor) failed every one of these groups
        assert pt.check_limits.regressions({}, now, pt.check_limits._develop(first))[1] != []


def test_a_page_fails_only_when_both_30_percent_and_half_a_second_slower():
    pt = _page_times()
    develop = {"dash": {"rows": [_row("Chat", 300), _row("Factory", 1000), _row("Files", 2000)]}}
    now = {"rows": [_row("Chat", 790), _row("Factory", 1600), _row("Files", 2550)]}
    bad = pt._against(now, develop)
    # Chat +163% but +0.49 s: noise. Factory +60% and +0.6 s: fails. Files +0.55 s but +27.5%: within 30%.
    assert len(bad) == 1 and bad[0].startswith("Factory: 1.60 s")
    assert pt._against({"rows": [_row("Chat", None, err="Timeout")]}, develop) == [
        "Chat fails here but works on develop (0.30 s)"
    ]
    # a failed read stays blocking whatever the times
    broken = {"rows": [_row("Chat", 200, failed=[("/api/chat", 500)])]}
    assert pt._against(broken, develop) == ["Chat: /api/chat answered 500"]


def test_the_queue_job_compares_with_develops_three_newest_runs():
    wf = (PERF.parents[1] / ".github" / "workflows" / "perf.yml").read_text(encoding="utf-8")
    pages = wf[wf.index("\n  pages:") :]
    assert "-n page-times" in pages and '[ "$n" -ge 3 ] && break' in pages
    assert 'also+=(--also "$f")' in pages


def test_one_ticket_is_a_finished_ticket_opened_by_its_key(tmp_path):
    # E2E r12 #25: the slow warm reload was a finished ticket opened by its key; the nightly opens such a one
    pt = _page_times()
    d = tmp_path / ".orch" / "tickets"
    d.mkdir(parents=True)
    (d / "t_aaaaaa.json").write_text(json.dumps({"id": "t_aaaaaa", "key": "PF-1", "status": "active"}))
    (d / "t_bbbbbb.json").write_text("not json")
    (d / "t_cccccc.json").write_text(json.dumps({"id": "t_cccccc", "key": "PF-3", "status": "done"}))
    assert pt.finished_ticket(tmp_path) == "PF-3"
    (d / "t_cccccc.json").write_text(json.dumps({"id": "t_cccccc", "key": "PF-3", "status": "review"}))
    assert pt.finished_ticket(tmp_path) == "t_aaaaaa"
    pages = (PERF / "measure_dash.cjs").read_text(encoding="utf-8")
    assert "['One ticket', '#ticket/' + ticketId]" in pages and "['Factory', '#addon/factory']" in pages
    assert "factory" in pt.PAGE_ADDONS


def _reads(*runs):
    """take(n) for sampled(): read n is runs[n - 1], each {page: ms}; every call is recorded."""
    taken = []

    def take(n):
        taken.append(n)
        return {"rows": [_row(k, v) for k, v in runs[n - 1].items()]}

    return take, taken


def test_one_high_read_no_longer_fails_the_owners_limit():
    # ORCH-4168: nightly run 49188760322 failed on Tickets list (warm) 1.07 s and One ticket (warm) 1.08 s
    # and passed on its rerun (0.97 s, 0.99 s); develop's other reads of these pages are 0.33-0.95 s.
    pt, lim = _page_times(), _limits()
    take, taken = _reads(
        {"Tickets list (warm)": 1071, "One ticket (warm)": 1079},
        {"Tickets list (warm)": 726, "One ticket (warm)": 494},
        {"Tickets list (warm)": 974, "One ticket (warm)": 986},
    )
    dash = pt.sampled(take, lambda d: pt.check(lim, d)[1])
    assert taken == [1, 2, 3] and pt.check(lim, dash)[1] == []
    assert {r["page"]: r["ms"] for r in dash["rows"]} == {
        "Tickets list (warm)": 974,
        "One ticket (warm)": 986,
    }


def test_a_miss_reads_twice_more_and_the_middle_of_five_counts():
    # ORCH-4168: queue group run 49368131663 failed on two high reads of Factory (warm), 1.27 s and 1.69 s,
    # against develop's 0.56 s; develop's reads of that page have a median of 0.53 s.
    pt = _page_times()
    develop = {"dash": {"rows": [_row("Factory (warm)", 560)]}}
    take, taken = _reads(*({"Factory (warm)": ms} for ms in (1273, 1692, 520, 516, 530)))
    dash = pt.sampled(take, lambda d: pt._against(d, develop))
    assert taken == [1, 2, 3, 4, 5] and dash["rows"][0]["ms"] == 530 and pt._against(dash, develop) == []
    # a page that is slow in most reads still fails
    take, _ = _reads(*({"Factory (warm)": ms} for ms in (1273, 1692, 520, 1400, 516)))
    bad = pt._against(pt.sampled(take, lambda d: pt._against(d, develop)), develop)
    assert len(bad) == 1 and bad[0].startswith("Factory (warm): 1.27 s")


def test_a_failed_read_in_any_sample_stays_failed():
    pt, lim = _page_times(), _limits()
    runs = [{"rows": [_row("Files", 300)]} for _ in range(5)]
    runs[1]["rows"][0]["failed"] = [["/addon/files/api/tickets", 502]]
    dash = pt.sampled(lambda n: runs[n - 1], lambda d: pt.check(lim, d)[1])
    assert pt.check(lim, dash)[1] == ["Files: /addon/files/api/tickets answered 502"]


def test_the_reads_share_one_running_dashboard():
    # ORCH-4168: a dashboard started again for each read made First load 1.2-2.0 s instead of 0.7-0.9 s,
    # and the queue group run 49706217199 failed on it (1.44 s against develop's 0.88 s).
    src = (PERF / "page_times.py").read_text(encoding="utf-8")
    assert 'measure(ws, orch, out / f"pages-{n}.json", stop=False)' in src
    # once after the last read, and in measure() when asked
    assert src.count('baseline.sh([orch, "stop"]') == 2


# ORCH-4786: the single reads of queue group #5739 (run 51050391308), red on Factory and, run again, on
# Personal; develop's slowest middle of its three newest runs was 1.07 s and 1.01 s.
_DEV_5739 = {"dash": {"rows": [_row("Factory", 1069), _row("Personal", 1012)]}}
_FIRST = {"Factory": (833, 2139, 1740, 1108, 2143), "Personal": (898, 1161, 1407, 769, 1506)}
_SECOND = {"Factory": (912, 2574, 911, 2333, 1120), "Personal": (771, 1817, 2159, 1860, 2262)}


def _both(pt, first, second):
    runs = [{k: v[i] for k, v in part.items()} for part in (first, second) for i in range(5)]
    take, taken = _reads(*runs)
    dash = pt.sampled(take, lambda d: pt._against(d, _DEV_5739))
    return pt.confirmed(dash, take, _DEV_5739), taken


def test_a_page_slow_in_one_measurement_only_does_not_turn_the_group_red():
    pt = _page_times()
    dash, taken = _both(pt, _FIRST, _SECOND)
    assert taken == list(range(1, 11))
    assert pt._against(dash, _DEV_5739) == []  # Factory first, Personal second: neither was slow twice
    assert {r["page"]: r["ms"] for r in dash["rows"]}["Factory"] == 1120


def test_a_page_slow_in_both_measurements_still_fails():
    pt = _page_times()
    slow = {**_SECOND, "Factory": (1700, 2574, 911, 2333, 1690)}
    dash, _ = _both(pt, _FIRST, slow)
    bad = pt._against(dash, _DEV_5739)
    assert len(bad) == 1 and bad[0].startswith("Factory: 1.74 s")


def test_the_second_measurement_runs_only_after_a_miss_and_keeps_failed_reads():
    pt = _page_times()
    fine = {"rows": [_row("Factory", 900)]}
    assert pt.confirmed(fine, lambda n: 1 / 0, _DEV_5739) is fine
    broken = {"rows": [_row("Factory", 900, failed=[("/addon/factory/api", 502)])]}
    dash = pt.confirmed({"rows": [_row("Factory", 1740)]}, lambda n: broken, _DEV_5739)
    assert pt._against(dash, _DEV_5739)[0] == "Factory: /addon/factory/api answered 502"


# ORCH-4836: GitHub's machines differ up to 2x in speed; on the same commit the red machine was up to 1.54x
# slower.
def _develop_run(tmp_path, name, seconds, rows):
    d = tmp_path / name
    d.mkdir()
    (d / "page-times.json").write_text(json.dumps({"dash": {"rows": [_row(k, v) for k, v in rows.items()]}}))
    if seconds is not None:
        (d / "calibration.json").write_text(json.dumps({"work": 1, "seconds": seconds}))
    return str(d / "page-times.json")


def test_a_slower_machine_stays_green_and_a_really_slower_page_still_fails(tmp_path, monkeypatch):
    pt = _page_times()
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(pt.perf_calibrate, "measure", lambda: 3.0)
    newest = _develop_run(tmp_path, "newest", 2.0, {"Factory": 1200, "Files": 2000})
    older = _develop_run(tmp_path, "older", 2.0, {"Factory": 1000, "Files": 1800})
    develop = pt.develop_here(tmp_path / "out", newest, [older])
    assert json.loads((tmp_path / "out" / "calibration.json").read_text())["seconds"] == 3.0
    assert pt._against({"rows": [_row("Factory", 1800), _row("Files", 3000)]}, develop) == []  # both 1.5x
    # 2x, on top of the machine
    bad = pt._against({"rows": [_row("Factory", 3600), _row("Files", 3000)]}, develop)
    assert len(bad) == 1 and bad[0].startswith("Factory: 3.60 s")


def test_a_develop_run_without_its_machines_speed_is_compared_as_it_is(tmp_path, monkeypatch):
    pt = _page_times()
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(pt.perf_calibrate, "measure", lambda: 3.0)
    old = _develop_run(tmp_path, "old", None, {"Factory": 1200})
    develop = pt.develop_here(tmp_path / "out", old, [])
    assert pt._against({"rows": [_row("Factory", 1800)]}, develop)[0].startswith("Factory: 1.80 s")
    # the nightly has nothing to compare with and still keeps its machine's speed for the queue
    assert pt.develop_here(tmp_path / "nightly", None, []) is None
    assert (tmp_path / "nightly" / "calibration.json").is_file()


def _quiet(per_second: list[float | None]) -> dict:
    """quiet() for a dashboard that uses these processor seconds (the last one stays)."""
    js = (
        "const {quiet} = require(process.argv[1]), use = JSON.parse(process.argv[2]); let i = 0, sum = 0;"
        "const used = () => { const u = use[Math.min(i, use.length - 1)]; if (u === null) return null;"
        " sum += i ? u : 0; i++; return sum; };"
        "quiet(used, async () => {}).then(r => console.log(JSON.stringify(r)));"
    )
    r = subprocess.run(
        ["node", "-e", js, str(PERF / "quiet.cjs"), json.dumps(per_second)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(r.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="no node here")
def test_the_idle_minute_starts_when_no_build_runs():
    """ORCH-4942: a build still running when the minute began was measured as idle time."""
    assert _quiet([0, 0.05]) == {"waited": 5, "calm": True}  # at rest already
    assert _quiet([0, *[1.0] * 9, 0.05]) == {"waited": 14, "calm": True}  # 9 s of a build, then 5 s of rest
    assert _quiet([0, 0.05, 0.05, 1.0, 0.05]) == {"waited": 8, "calm": True}  # a build that starts meanwhile
    assert _quiet([0, 0.9]) == {"waited": 60, "calm": False}  # never at rest: measured anyway
    assert _quiet([None]) == {"waited": 0, "calm": None}  # Windows: no reading, as before
