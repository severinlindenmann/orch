"""The page-by-page check (e2e/perf/page_times.py, ORCH-3584): a page over 3 s cold or 1 s warm fails it, a
read that answers 400 or more fails it in every mode, and in the merge queue a page fails only on a >30%
regression."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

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


def test_the_merge_queue_compares_with_the_slowest_of_develops_runs(tmp_path, monkeypatch):
    # ORCH-3673: one develop run from a fast machine (Personal warm 0.20 s) turned every queue group red
    pt = _page_times()
    files = []
    for i, ms in enumerate((200, 650, 400)):  # newest first
        f = tmp_path / f"develop-{i}.json"
        f.write_text(json.dumps({"dash": {"rows": [_row("Personal (warm)", ms)]}}), encoding="utf-8")
        files.append(str(f))
    now = {"rows": [_row("Personal (warm)", 700)]}
    seen = {}

    def measure(ws, orch, out):
        return now

    monkeypatch.setattr(pt, "measure", measure)
    monkeypatch.setattr(pt, "turn_on", lambda *a: None)
    monkeypatch.setattr(pt.baseline, "orch_python", lambda orch: "python3")
    monkeypatch.setattr(pt.check_limits, "summarize", lambda text: seen.setdefault("text", text))
    monkeypatch.setattr(pt.shutil, "which", lambda name: "/bin/orch")
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    (tmp_path / "pages5").mkdir()
    base = ["--tickets", "5", "--limits", str(PERF / "limits.json"), "--against", files[0]]
    assert pt.main([str(tmp_path), *base]) == 1  # against the newest run alone: +250%
    assert "Personal (warm): 0.70 s" in seen.pop("text")
    assert pt.main([str(tmp_path), *base, "--also", files[1], "--also", files[2]]) == 0  # against 0.65 s: +8%


def test_every_menu_addon_page_is_measured():
    pt = _page_times()
    assert {"factory", "files", "insights", "skills", "usage", "focus"} <= set(pt.PAGE_ADDONS)
    script = (PERF / "measure_dash.cjs").read_text(encoding="utf-8")
    for page in ("#docs", "#settings", "#chat", "#review", "#home"):
        assert f"'{page}'" in script
