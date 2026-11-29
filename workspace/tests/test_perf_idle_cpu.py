"""The perf check's idle processor rows (e2e/perf/check_limits.py, ORCH-2507): an idle dashboard that uses
more of a processor than the owner's limit fails the check, with Home open and with no page open."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

PERF = Path(__file__).resolve().parents[2] / "e2e" / "perf"


def _check_limits():
    sys.path.insert(0, str(PERF))  # it imports baseline.py and seed.py from its own folder
    try:
        spec = importlib.util.spec_from_file_location("perf_check_limits", PERF / "check_limits.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(PERF))
    return mod


def _limits() -> dict:
    return json.loads((PERF / "limits.json").read_text(encoding="utf-8"))


def _dash(**cpu) -> dict:
    return {"rows": [{"page": "Idle Home 60 s", "ms": None, "enc": 1024, **cpu}]}


def _cmds(lim: dict) -> dict:
    return dict.fromkeys(lim["command_seconds"], 0.1)


def test_the_owners_limits_are_five_and_fifteen_percent():
    assert _limits()["idle_cpu_percent"] == {"no_page": 5, "one_page": 15}


def test_a_quiet_dashboard_passes_and_shows_both_rows():
    mod, lim = _check_limits(), _limits()
    lines, bad = mod.check(lim, _cmds(lim), _dash(cpuPct=6.4, cpuNoPagePct=0.3))
    assert bad == []
    text = "\n".join(lines)
    assert "| Idle dashboard, Home open: share of one processor | 6.4% | 15% |" in text
    assert "| Idle dashboard, no page open: share of one processor | 0.3% | 5% |" in text


def test_a_busy_idle_dashboard_fails_with_the_number_and_the_limit():
    mod, lim = _check_limits(), _limits()
    _lines, bad = mod.check(lim, _cmds(lim), _dash(cpuPct=98.0, cpuNoPagePct=7.5))
    assert bad == [
        "The idle dashboard (Home open) used 98.0% of one processor (limit 15%)",
        "The idle dashboard (no page open) used 7.5% of one processor (limit 5%)",
    ]


def test_a_run_that_could_not_measure_the_processor_is_not_failed_for_it():
    mod, lim = _check_limits(), _limits()
    lines, bad = mod.check(lim, _cmds(lim), _dash(cpuPct=None))
    assert bad == []
    assert "processor" not in "\n".join(lines)


def test_the_second_measurement_keeps_the_lower_share():
    mod = _check_limits()
    first, second = _dash(cpuPct=40.0, cpuNoPagePct=1.0), _dash(cpuPct=5.0, cpuNoPagePct=2.0)
    _cmds2, dash = mod.better({}, first, {}, second)
    row = dash["rows"][0]
    assert (row["cpuPct"], row["cpuNoPagePct"]) == (5.0, 1.0)
