"""The nightly check of what orch's own processes cost (e2e/perf/own_load.py, ORCH-5741, R8.3): more than
30% above develop fails it, noise and a missing yardstick do not, and a night that failed never becomes the
yardstick."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

PERF = Path(__file__).resolve().parents[2] / "e2e" / "perf"
DEVELOP = {"work_cpu": 30.0, "work_mb": 1000, "rest_cpu": 6.0, "rest_mb": 900, "failed": False}


def _own_load():
    pytest.importorskip(
        "resource", reason="the nightly measure runs on Linux; Windows has no resource module"
    )
    sys.path.insert(0, str(PERF))
    try:
        spec = importlib.util.spec_from_file_location("perf_own_load", PERF / "own_load.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(PERF))
    return mod


def _targets() -> dict:
    return json.loads((PERF / "limits.json").read_text(encoding="utf-8"))["own_load"]


def test_the_targets_are_half_a_core_two_gigabytes_and_a_tenth_of_a_core_at_rest():
    assert _targets() == {"work_cpu": 50, "work_mb": 2048, "open_cpu": 15, "rest_cpu": 10}


def test_a_third_more_processor_or_memory_than_develop_fails():
    ol = _own_load()
    now = {**DEVELOP, "work_cpu": 42.0, "rest_mb": 1300}
    lines, bad = ol.compare(now, [DEVELOP], _targets())
    assert bad == [
        "Under work: share of one processor: 42 %, develop 30 %",
        "At rest, Home open: memory: 1300 MB, develop 900 MB",
    ]
    assert "| Under work: share of one processor | 42 % | 30 % | 50 % |" in lines


def test_a_little_more_and_noise_pass():
    ol = _own_load()
    now = {"work_cpu": 38.0, "work_mb": 1290, "rest_cpu": 7.9, "rest_mb": 950}
    assert ol.compare(now, [DEVELOP], _targets())[1] == []


def test_an_untouched_page_clearly_over_15_percent_fails_whatever_develop_has():
    """ORCH-6800: a page that sat open while helpers wrote used 35-50% of a core, and no check saw it."""
    ol = _own_load()
    over = {**DEVELOP, "open_cpu": 18.4}
    what = "Helpers write, Home open and untouched: the dashboard's share of one processor"
    says = f"{what}: 18.4 %, limit 15 %"
    assert ol.compare(over, [], _targets())[1] == [says]
    assert ol.compare(over, [{**DEVELOP, "open_cpu": 18.4}], _targets())[1] == [says]
    assert ol.compare({**DEVELOP, "open_cpu": 16.5}, [], _targets())[1] == []  # single runs differ so much
    # develop's older runs lack the row
    lines, bad = ol.compare({**DEVELOP, "open_cpu": 14.9}, [DEVELOP], _targets())
    assert bad == []
    assert any(line.endswith("| 14.9 % | - | 15 % |") for line in lines)


def test_a_reader_that_ends_does_not_make_the_dashboards_share_smaller():
    """ORCH-6800: the shares of a real run at 10,000 tickets. The reader's seconds moved to orch.resident,
    which started it: without that row the sum said 15.6% where it was 30.5%."""
    each = {"orch_dashboard": 25.8, "orch.resident": 14.9, "orch_automation": 3.8, "orch.readworker": -10.2}
    assert _own_load().dashboards(each) == 30.5


def test_the_open_stretch_begins_when_the_dashboard_counts_the_page_as_untouched():
    ol = _own_load()
    src = PERF.parents[1] / "workspace-addons" / "dashboard" / "src" / "orch_dashboard" / "state_cache.py"
    after = re.search(r"^IDLE_AFTER = ([\d.]+)", src.read_text(encoding="utf-8"), re.M)
    assert float(after[1]) < ol.UNTOUCHED


def test_a_failed_night_is_no_yardstick_and_no_numbers_pass():
    ol = _own_load()
    now = {**DEVELOP, "work_cpu": 90.0}
    slow_night = {**now, "failed": True}
    assert len(ol.compare(now, [slow_night, DEVELOP], _targets())[1]) == 1
    assert ol.compare(now, [slow_night], _targets())[1] == []
    assert ol.compare(now, [], _targets())[1] == []


def test_a_child_that_ended_counts_once():
    """Its seconds move into its parent's number: 5 s of the child were seen before, 6 s in total."""
    ol = _own_load()
    before = {1: (10.0, 50, "loop"), 2: (5.0, 20, "child")}
    now = {1: (16.5, 50, "loop"), 3: (0.4, 20, "child")}
    got = ol.used(before, now)
    assert (
        round(sum(got.values()), 6) == 1.9
    )  # 0.5 s of the loop, the child's last 1 s, the new child's 0.4 s


def test_the_nightly_runs_it_and_the_merge_queue_does_not():
    wf = (PERF.parents[1] / ".github" / "workflows" / "perf.yml").read_text(encoding="utf-8")
    job = wf[wf.index("\n  own-load:") : wf.index("\n  pages:")]
    assert "if: ${{ !inputs.against_develop }}" in job
    assert "python3 e2e/perf/own_load.py" in job and "--against" in job and ".failed == false" in job


def test_every_perf_job_installs_chromium_with_the_shared_step():
    # ORCH-6695: a bare `--with-deps` stops at one unreachable Microsoft package list
    # (the shared step sets that list aside)
    wf = (PERF.parents[1] / ".github" / "workflows" / "perf.yml").read_text(encoding="utf-8")
    assert wf.count("uses: ./.github/actions/playwright-chromium") == 3
    assert "--with-deps" not in wf
