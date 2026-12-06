"""Catch-up for scheduled runs GitHub dropped (#2657, scripts/ci_catch_up.py)."""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("ci_catch_up", ROOT / "scripts" / "ci_catch_up.py")
cu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cu)

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
EV = ("schedule", "workflow_dispatch")


def run(at, event="schedule", concl="success", branch="develop"):
    return {"created_at": at, "event": event, "conclusion": concl, "head_branch": branch}


def test_on_time_run_starts_nothing():
    assert cu.overdue([run("2026-11-24T11:00:00Z")], EV, 2, NOW)[0] is False


def test_dropped_slots_start_a_run():
    assert cu.overdue([run("2026-11-24T09:17:00Z")], EV, 2, NOW)[0] is True
    assert cu.overdue([], EV, 2, NOW)[0] is True


def test_cancelled_push_and_other_branch_runs_do_not_count():
    runs = [
        run("2026-11-24T11:30:00Z", concl="cancelled"),
        run("2026-11-24T11:30:00Z", event="push"),
        run("2026-11-24T11:30:00Z", branch="feat/x"),
        run("2026-11-23T08:00:00Z"),
    ]
    assert cu.overdue(runs, EV, 26, NOW)[0] is True  # only the 28 h old nightly counts


def test_a_run_still_going_counts():
    assert cu.overdue([run("2026-11-24T10:00:00Z", concl=None)], EV, 26, NOW)[0] is False


def test_github_not_answering_never_fails(monkeypatch, capsys):
    monkeypatch.setattr(cu, "runs_of", lambda repo, wf: None)
    assert cu.main(["--repo", "o/r"], now=NOW) == 0
    assert "did not answer" in capsys.readouterr().out


def test_dispatches_with_the_catch_up_input(monkeypatch):
    calls = []
    monkeypatch.setattr(cu, "runs_of", lambda repo, wf: [])
    monkeypatch.setattr(cu, "gh", lambda *a: calls.append(a) or type("R", (), {"returncode": 0, "stderr": ""})())
    cu.main(["--repo", "o/r"], now=NOW)
    assert ("workflow", "run", "e2e.yml", "--repo", "o/r", "--ref", "develop", "-f", "catch_up=true") in calls
    assert ("workflow", "run", "perf.yml", "--repo", "o/r", "--ref", "develop", "-f", "catch_up=true") in calls
    assert ("workflow", "run", "w2w-phone.yml", "--repo", "o/r", "--ref", "develop", "-f", "catch_up=true") in calls
    assert ("workflow", "run", "live-check.yml", "--repo", "o/r", "--ref", "develop") in calls


def test_wired_into_ci_and_e2e():
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "scripts/ci_catch_up.py" in ci and "actions: write" in ci
    for wf in ("e2e", "perf", "w2w-phone"):
        text = (ROOT / f".github/workflows/{wf}.yml").read_text(encoding="utf-8")
        assert "catch_up:" in text and f"'{wf} (catch-up)'" in text


def test_perf_nightly_has_no_cron_and_orch_starts_it():
    """ORCH-3137: GitHub fired perf's 02:41 UTC cron at 11:10 on 5 Dec; an orch repeat starts it as "perf (nightly)"."""
    wf = (ROOT / ".github/workflows/perf.yml").read_text(encoding="utf-8")
    on = wf.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "schedule:" not in on and "cron:" not in on
    assert "\n      nightly:\n" in on and "\n      catch_up:\n" in on
    assert (
        "run-name: ${{ inputs.nightly && 'perf (nightly)' || inputs.catch_up && 'perf (catch-up)' || github.workflow }}"
        in wf
    )
