"""The release keeper (`orch github release`, ORCH-225; was the script release-keeper.py of ORCH-79): every
read and write of a pass simulated. The pass-level tests are the script's 52 tests, carried over."""

import io
import json
import os
import re
import shutil
import subprocess
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from orch import brake, secreview, tickets
from orch import releasedeploy as rd
from orch import releasekeeper as rk
from orch.errors import Refused

DEV, MAIN, OLD = "d" * 40, "m" * 40, "o" * 40
TB31 = "test-branch:release-test/31-dddddddd"  # release 31 on DEV: the runs are dispatched on it (ORCH-1475)
UN3 = [
    {"sha": f"{i}" * 40, "at": "2026-11-17T00:00:00+00:00", "subject": f"Merge pull request #{i} from x/y"}
    for i in range(1, 4)
]
WIN_FULL = "workspace / test (windows-latest)"
KNOWN = {WIN_FULL: "ORCH-32"}  # what the automation passes with --known-red


def cfg(tmp_path, **over):
    base = dict(
        keeper="ORCH-79",
        repo="severinlindenmann/orch",
        workflows="ci.yml:windows=true,e2e.yml",
        servers="relay,publish",
        clone=str(tmp_path / "clone"),
        run_dir=tmp_path,
    )
    return rk.Cfg(None, **{**base, **over})


def go(tmp_path, capsys=None, **sim):
    sim.setdefault("heads", {"develop": DEV, "main": MAIN, "unreleased": UN3})
    sim.setdefault("last_release", 30)
    st = json.loads(json.dumps(sim.pop("state", {})))
    hold = sim.pop("hold", None)
    w = rk.World(None, cfg(tmp_path), json.loads(json.dumps(sim)), known=KNOWN)
    lines = rk.pass_once(w, st, "ORCH-79", hold)
    return json.loads(json.dumps({"state": st, "did": w.did, "lines": lines}, default=str))


def run(
    sha, event, conclusion="success", status="completed", at="2026-11-17T01:00:00Z", rid=None, attempt=None
):
    r = {
        "headSha": sha,
        "event": event,
        "status": status,
        "conclusion": conclusion,
        "createdAt": at,
        "url": "https://github.com/x/y/actions/runs/1",
    }
    if rid is not None:
        r["databaseId"] = rid
    if attempt is not None:
        r["attempt"] = attempt
    return r


def job(name, conclusion="success", status="completed"):
    return {"name": name, "status": status, "conclusion": conclusion}


CI_JOBS = [
    job("workspace / test (ubuntu-latest)"),
    job("workspace / test (macos-latest)"),
    job("workspace / windows-standard-user"),
    job("mobile / test"),
]


def test_nothing_unreleased_does_nothing(tmp_path, capsys):
    out = go(tmp_path, capsys, heads={"develop": DEV, "main": MAIN, "unreleased": []})
    assert out["did"] == [] and out["state"].get("release") is None


def test_a_release_less_than_3_hours_ago_waits(tmp_path, capsys):
    out = go(tmp_path, capsys, last_release_at=rk.now().isoformat())
    assert out["did"] == [] and "next after 3 h" in out["lines"][0]


def test_an_urgent_pull_request_releases_at_once(tmp_path, capsys):
    out = go(tmp_path, capsys, last_release_at=rk.now().isoformat(), urgent=[2])
    assert out["did"] == [TB31, "dispatch:ci.yml", "dispatch:e2e.yml"] and "#2" in out["lines"][0]


def test_an_urgent_label_on_older_work_does_not_count(tmp_path, capsys):
    out = go(tmp_path, capsys, last_release_at=rk.now().isoformat(), urgent=[77])
    assert out["did"] == []


def test_a_blocked_try_does_not_move_the_pace(tmp_path, capsys):
    out = go(tmp_path, capsys, state={"last_cut_at": rk.now().isoformat()})
    assert out["did"] == [TB31, "dispatch:ci.yml", "dispatch:e2e.yml"]
    assert out["state"]["release"]["phase"] == "testing"


def test_a_started_try_does_not_write_the_pace(tmp_path, capsys):
    out = go(tmp_path, capsys)
    assert "last_cut_at" not in out["state"]


def test_the_pace_counts_from_the_last_merged_release(tmp_path, capsys):
    out = go(tmp_path, capsys, last_release_at=rk.now().isoformat())
    assert out["did"] == []


def test_enough_merged_starts_the_full_signal(tmp_path, capsys):
    out = go(tmp_path, capsys)
    assert out["did"] == [TB31, "dispatch:ci.yml", "dispatch:e2e.yml"]
    rel = out["state"]["release"]
    assert rel["phase"] == "testing" and rel["n"] == 31 and rel["sha"] == DEV


def test_green_nightly_on_the_head_cuts_at_once(tmp_path, capsys):
    out = go(tmp_path, capsys, runs={"ci.yml": [run(DEV, "schedule")], "e2e.yml": [run(DEV, "schedule")]})
    assert [d.split(":")[0] for d in out["did"]] == ["cut"]
    assert out["state"]["release"]["phase"] == "gate" and out["state"]["release"]["pr"] == 9031


def test_hold_stops_cutting(tmp_path, capsys):
    out = go(tmp_path, capsys, hold="security fix pending")
    assert out["did"] == [] and "on hold" in out["lines"][0]


def in_testing(**kw):
    return {
        "n": 31,
        "sha": DEV,
        "phase": "testing",
        "dispatched_at": "2026-11-17T00:30:00+00:00",
        "unreleased": UN3,
        **kw,
    }


def test_both_dispatched_runs_green_cut(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": in_testing()},
        runs={"ci.yml": [run(DEV, "workflow_dispatch")], "e2e.yml": [run(DEV, "workflow_dispatch")]},
    )
    assert [d.split(":")[0] for d in out["did"]] == ["cut"] and out["state"]["release"]["phase"] == "gate"


def at(monkeypatch, iso):
    """Pin the keeper's clock: in_testing() dispatches at 00:30, and after TEST_TIMEOUT_H (4 h) the keeper
    gives up on the runs, so a test of the testing phase read on the wall clock went red every day after
    04:30 (ORCH-216)."""
    monkeypatch.setattr(rk, "now", lambda: rk.datetime.fromisoformat(iso))


def test_a_run_from_before_the_dispatch_does_not_count(tmp_path, capsys, monkeypatch):
    at(monkeypatch, "2026-11-17T01:00:00+00:00")
    old = run(DEV, "workflow_dispatch", at="2026-11-16T10:00:00Z")
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs={"ci.yml": [old], "e2e.yml": [old]})
    assert out["did"] == [] and "ci none, e2e none" in out["lines"][0]


def test_runs_that_do_not_finish_in_4_hours_are_given_up(tmp_path, capsys, monkeypatch):
    at(monkeypatch, "2026-11-17T05:00:00+00:00")
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs={"ci.yml": [], "e2e.yml": []})
    assert "did not finish in 4 h" in out["lines"][0] and out["state"]["release"] is None


def red_twice(tmp_path, capsys, state, **kw):
    """The pass after the one more try (ORCH-6233): the candidate's red run is red again."""
    first = go(tmp_path, capsys, state=state, **kw)
    assert [d.split(":")[0] for d in first["did"]] == ["rerun"] * len(first["did"]) and first["did"]
    assert first["state"]["release"]["phase"] == "testing"
    return go(tmp_path, capsys, state=first["state"], **kw)


def test_a_red_test_run_runs_its_failed_jobs_once_more_before_a_ticket(tmp_path, capsys):
    runs = {
        "ci.yml": [run(DEV, "workflow_dispatch")],
        "e2e.yml": [run(DEV, "workflow_dispatch", "failure", rid=9)],
    }
    jobs = {"9": [{**job("e2e (2/2)", "failure"), "databaseId": 90}]}
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs=runs, jobs=jobs)
    assert out["did"] == ["rerun:9"] and out["state"]["release"]["second_try"] == ["e2e (2/2)"]
    assert "once more" in out["lines"][-1]
    green = {**runs, "e2e.yml": [run(DEV, "workflow_dispatch", rid=9)]}
    after = go(tmp_path, capsys, state=out["state"], runs=green)
    assert [d.split(":")[0] for d in after["did"]] == ["cut"]


def test_a_red_test_run_that_still_runs_is_waited_for_then_run_again(tmp_path, capsys, monkeypatch):
    at(monkeypatch, "2026-11-17T01:00:00+00:00")
    runs = {
        "ci.yml": [run(DEV, "workflow_dispatch", None, "in_progress", rid=5)],
        "e2e.yml": [run(DEV, "workflow_dispatch")],
    }
    jobs = {"5": [{**job("mobile / test", "failure"), "databaseId": 50}]}
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs=runs, jobs=jobs, running_runs=[5])
    assert out["did"] == [] and "when the whole run finished" in out["lines"][-1]
    done = go(tmp_path, capsys, state=out["state"], runs=runs, jobs=jobs)
    assert done["did"] == ["rerun:5"]


def test_a_red_test_run_that_is_red_again_opens_the_ticket(tmp_path, capsys):
    runs = {
        "ci.yml": [run(DEV, "workflow_dispatch")],
        "e2e.yml": [run(DEV, "workflow_dispatch", "failure", rid=9)],
    }
    jobs = {"9": [{**job("e2e (2/2)", "failure"), "databaseId": 90}]}
    out = red_twice(tmp_path, capsys, state={"release": in_testing()}, runs=runs, jobs=jobs)
    assert out["did"] == ["ticket:e2e run is red on develop (release 31 blocked)"]
    assert out["state"]["release"] is None and out["state"]["skip_sha"] == DEV


def test_a_refused_rerun_of_a_test_run_opens_the_ticket_at_once(tmp_path, capsys):
    runs = {
        "ci.yml": [run(DEV, "workflow_dispatch")],
        "e2e.yml": [run(DEV, "workflow_dispatch", "failure", rid=9)],
    }
    jobs = {"9": [{**job("e2e (2/2)", "failure"), "databaseId": 90}]}
    out = go(
        tmp_path, capsys, state={"release": in_testing()}, runs=runs, jobs=jobs, results={"rerun": False}
    )
    assert out["did"] == ["rerun:9", "ticket:e2e run is red on develop (release 31 blocked)"]
    assert out["state"]["release"] is None


def test_red_run_opens_one_top_ticket_and_skips_the_commit(tmp_path, capsys):
    runs = {"ci.yml": [run(DEV, "workflow_dispatch")], "e2e.yml": [run(DEV, "workflow_dispatch", "failure")]}
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs=runs)
    assert out["did"] == ["ticket:e2e run is red on develop (release 31 blocked)"]
    assert out["state"]["release"] is None and out["state"]["skip_sha"] == DEV
    again = go(tmp_path, capsys, state=out["state"], runs=runs)
    assert again["did"] == [] and "was red" in again["lines"][0]  # same head: no new dispatch, no ticket


def test_red_with_an_open_ticket_makes_no_second(tmp_path, capsys):
    runs = {"ci.yml": [run(DEV, "workflow_dispatch", "failure")], "e2e.yml": []}
    open_t = [{"id": "t_1", "key": "ORCH-200", "status": "open", "title": "Nightly ci run is red on develop"}]
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs=runs, tickets=open_t)
    assert not any(d.startswith("ticket:") for d in out["did"])
    assert any(d.startswith("note:") for d in out["did"])  # said once on the open ticket


ROLLUP_DONE = {"name": "gate", "status": "COMPLETED", "conclusion": "SUCCESS"}


def gate(**kw):
    return {"n": 31, "sha": DEV, "phase": "gate", "pr": 9031, "wt": "/x/release-31", "main_before": OLD, **kw}


def pr(state="OPEN", checks=None, body="- Fix A (#1)\n- Add B (#2)"):
    checks = (
        checks
        if checks is not None
        else [{"name": "t", "status": "COMPLETED", "conclusion": "SUCCESS"}, ROLLUP_DONE]
    )
    return {
        "9031": {
            "url": "https://github.com/x/y/pull/9031",
            "state": state,
            "statusCheckRollup": checks,
            "body": body,
        }
    }


def test_gate_pending_waits(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=[{"name": "t", "status": "IN_PROGRESS"}, ROLLUP_DONE]),
    )
    assert out["did"] == [] and "still running" in out["lines"][0]


def test_gate_green_asks_the_merge_card_and_tends(tmp_path, capsys):
    out = go(tmp_path, capsys, state={"release": gate()}, open_release={"number": 9031}, prs=pr())
    assert out["did"] == ["card:release 31", "tend-releases"]
    assert out["state"]["release"]["phase"] == "card"


def test_gate_red_opens_a_ticket(tmp_path, capsys):
    bad = [{"name": "macos", "status": "COMPLETED", "conclusion": "FAILURE"}, ROLLUP_DONE]
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=bad),
        heads={"develop": DEV, "main": MAIN, "unreleased": UN3},
    )
    assert out["did"] == ["ticket:Release 31 checks are red: macos"]


def test_gate_red_and_develop_moved_closes_and_recuts(tmp_path, capsys):
    bad = [{"name": "macos", "status": "COMPLETED", "conclusion": "FAILURE"}, ROLLUP_DONE]
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=bad),
        heads={"develop": "e" * 40, "main": MAIN, "unreleased": UN3},
    )
    assert out["did"] == ["close:release 31 PR 9031"] and out["state"]["release"] is None


RUN_URL = "https://github.com/o/r/actions/runs/{}/job/7"


def test_gate_red_runs_the_failed_jobs_once_more_before_a_ticket(tmp_path, capsys):
    """ORCH-1023: a flaky test each closed releases 35 and 36 in one night; red checks get one more try."""
    bad = [
        {
            "name": "macos 3/5",
            "status": "COMPLETED",
            "conclusion": "FAILURE",
            "detailsUrl": RUN_URL.format(11),
        },
        {
            "name": "macos 4/5",
            "status": "COMPLETED",
            "conclusion": "FAILURE",
            "detailsUrl": RUN_URL.format(11),
        },
        {"name": "linux", "status": "COMPLETED", "conclusion": "SUCCESS", "detailsUrl": RUN_URL.format(12)},
        ROLLUP_DONE,
    ]
    moved = {"develop": "e" * 40, "main": MAIN, "unreleased": UN3}
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=bad),
        heads=moved,
    )
    assert out["did"] == ["rerun:11"]  # not closed although develop moved: the run gets its one more try
    assert out["state"]["release"]["reran"]["runs"] == ["11"] and "once more" in out["lines"][-1]
    st, rel = out["state"], dict(open_release={"number": 9031}, heads=moved)
    wait = go(tmp_path, capsys, state=st, prs=pr(checks=bad), **rel)  # GitHub still shows the old failure
    assert wait["did"] == [] and "waits for the failed jobs" in wait["lines"][-1]
    later = "2999-01-01T00:00:00Z"  # the new try started after the rerun and is red again
    red_again = [dict(c, startedAt=later) if c.get("conclusion") == "FAILURE" else c for c in bad]
    again = go(tmp_path, capsys, state=wait["state"], prs=pr(checks=red_again), **rel)
    assert again["did"] == ["close:release 31 PR 9031"]  # red again: as before, no second rerun


def test_gate_rerun_that_never_reports_stops_waiting(tmp_path, capsys):
    bad = [{"name": "m", "status": "COMPLETED", "conclusion": "FAILURE", "detailsUrl": RUN_URL.format(5)}]
    st = {"release": dict(gate(), reran={"runs": ["5"], "at": "2000-01-01T00:00:00Z"})}
    heads = {"develop": DEV, "main": MAIN, "unreleased": UN3}
    out = go(
        tmp_path,
        capsys,
        state=st,
        open_release={"number": 9031},
        prs=pr(checks=bad + [ROLLUP_DONE]),
        heads=heads,
    )
    assert out["did"] == ["ticket:Release 31 checks are red: m"]  # waited longer than the test timeout


def test_gate_refused_rerun_goes_on_to_the_ticket(tmp_path, capsys, monkeypatch):
    def refuse(self, run_id):
        raise Refused("no write")

    monkeypatch.setattr(rk.World, "rerun_failed", refuse)
    bad = [{"name": "m", "status": "COMPLETED", "conclusion": "FAILURE", "detailsUrl": RUN_URL.format(5)}]
    heads = {"develop": DEV, "main": MAIN, "unreleased": UN3}
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=bad + [ROLLUP_DONE]),
        heads=heads,
    )
    assert out["did"] == ["ticket:Release 31 checks are red: m"] and out["state"]["release"]["reran"]
    assert any("could not run 5 again" in line for line in out["lines"])


def test_failed_runs_reads_the_newest_try_of_each_check():
    old = {
        "name": "a",
        "status": "COMPLETED",
        "conclusion": "FAILURE",
        "startedAt": "1",
        "detailsUrl": RUN_URL.format(1),
    }
    new = {
        "name": "a",
        "status": "COMPLETED",
        "conclusion": "SUCCESS",
        "startedAt": "2",
        "detailsUrl": RUN_URL.format(1),
    }
    status = {
        "context": "ext",
        "state": "FAILURE",
        "targetUrl": "https://ci.example/9",
    }  # no Actions run: none
    assert rk.failed_runs([old, new, status]) == []
    assert rk.failed_runs([old]) == ["1"]
    assert rk.failed_runs([old], ignore=frozenset({"a"})) == []


def test_merged_updates_notes_highlights_and_asks_deploy(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/src/main.rs"],
    )
    kinds = [d.split(":")[0] for d in out["did"]]
    assert kinds == ["update", "deploy-card", "note", "rmwt"]
    note = next(d for d in out["did"] if d.startswith("note:"))
    assert "Release 31 is on main and installed here" in note
    assert out["state"]["release"] is None and out["state"]["last_installed"] == 31
    dep = out["state"]["deploy"]
    assert {k: dep[k] for k in ("n", "what", "sha")} == {"n": 31, "what": "relay", "sha": DEV}
    assert dep["prep"]["relay"]["ready"] is False and "no green relay build" in dep["prep"]["relay"]["why"]


def test_deploy_go_opens_a_helper_ticket(tmp_path, capsys):
    t = {
        "questions": [
            {
                "text": "Release 31 changed the relay server. Deploy it to production now?",
                "answer": "Deploy now",
                "answered_by": "human:t",
            }
        ]
    }
    out = go(
        tmp_path,
        capsys,
        state={"deploy": {"n": 31, "what": "relay"}},
        heads={"develop": MAIN, "main": MAIN, "unreleased": []},
        ticket={"ORCH-79": t},
    )
    assert out["did"] == ["ticket:Deploy release 31 relay to production"] and out["state"]["deploy"] is None


# ---- ORCH-5156: a check's older failed try does not count once its newest try passed


def _check(name, conclusion, started, run_id):
    return {
        "name": name,
        "status": "COMPLETED",
        "conclusion": conclusion,
        "startedAt": started,
        "detailsUrl": RUN_URL.format(run_id),
    }


OLD_RED = _check("flaky", "FAILURE", "2026-11-17T01:00:00Z", 11)
NEW_GREEN = _check("flaky", "SUCCESS", "2026-11-17T02:00:00Z", 11)


def test_failed_checks_reads_the_newest_try_of_each_check():
    assert rk.checks_green([OLD_RED, NEW_GREEN, ROLLUP_DONE]) == "green"
    assert rk.failed_checks([OLD_RED, NEW_GREEN, ROLLUP_DONE]) == []
    assert rk.failed_checks([NEW_GREEN, OLD_RED, ROLLUP_DONE]) == []  # whatever the order
    still = _check("broken", "FAILURE", "2026-11-17T02:00:00Z", 12)
    assert rk.failed_checks([OLD_RED, NEW_GREEN, still]) == ["broken"]


def test_the_red_ticket_names_only_the_checks_that_are_still_red(tmp_path, capsys):
    """A flaky check went green on its second try, another one stayed red: the ticket (and the exception
    the keeper records for a linked fix) named both."""
    still = _check("broken", "FAILURE", "2026-11-17T02:00:00Z", 12)
    st = {"release": dict(gate(), reran={"runs": ["11", "12"], "at": "2000-01-01T00:00:00Z"})}
    out = go(
        tmp_path,
        capsys,
        state=st,
        open_release={"number": 9031},
        prs=pr(checks=[OLD_RED, NEW_GREEN, still, ROLLUP_DONE]),
        heads={"develop": DEV, "main": MAIN, "unreleased": UN3},
    )
    assert out["did"] == ["ticket:Release 31 checks are red: broken"]


def test_a_release_merged_after_a_green_second_try_has_no_proof_gap(tmp_path, capsys):
    """Merged while the keeper still watched its checks: "red checks with no recorded exception: flaky" was
    written on the role ticket although the check's newest try had passed."""
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release=None,
        prs=pr("MERGED", checks=[OLD_RED, NEW_GREEN, ROLLUP_DONE]),
    )
    assert not any("no recorded exception" in text for text in out["did"] + out["lines"]), out


def test_a_release_the_keeper_did_not_cut_is_only_watched(tmp_path, capsys):
    out = go(tmp_path, capsys, open_release={"number": 1095})
    assert out["did"] == [] and "watching only" in out["lines"][0]


@pytest.mark.parametrize(
    ("rollup", "want"),
    [
        ([], "pending"),
        ([{"name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"}], "green"),
        ([{"name": "a", "status": "COMPLETED", "conclusion": "SKIPPED"}], "pending"),
        (
            [
                {"name": "a", "status": "COMPLETED", "conclusion": "FAILURE", "startedAt": "1"},
                {"name": "a", "status": "COMPLETED", "conclusion": "SUCCESS", "startedAt": "2"},
            ],
            "green",
        ),  # re-run
        (
            [
                {"name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"name": "b", "status": "COMPLETED", "conclusion": "CANCELLED"},
            ],
            "red",
        ),
        (
            [
                {"context": "x", "state": "PENDING"},
                {"name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"},
            ],
            "pending",
        ),
        (  # ORCH-5068: a status GitHub still expects has not failed (not_reported reads it the same way)
            [
                {"context": "x", "state": "EXPECTED"},
                {"name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"},
            ],
            "pending",
        ),
        (  # ORCH-6645: only the short Windows set ran: yellow for good, the release does not wait for it
            [
                {
                    "context": "windows (winvm)",
                    "state": "PENDING",
                    "targetUrl": "https://github.com/x/y/blob/develop/docs/ci-checks.md#windows-not-fully-checked",
                },
                {"name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"},
            ],
            "green",
        ),
        (  # the same check while it still runs
            [
                {"context": "windows (winvm)", "state": "PENDING", "targetUrl": ""},
                {"name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"},
            ],
            "pending",
        ),
    ],
)
def test_checks_green(rollup, want):
    assert rk.checks_green(rollup) == want


def test_known_red_windows_full_suite_is_noted_not_a_blocker(tmp_path, capsys):
    runs = {
        "ci.yml": [run(DEV, "workflow_dispatch", "failure", rid=5)],
        "e2e.yml": [run(DEV, "workflow_dispatch")],
    }
    jobs = {"5": [*CI_JOBS, job(WIN_FULL, "failure"), job("gate", "failure")]}
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs=runs, jobs=jobs)
    assert [d.split(":")[0] for d in out["did"]] == ["cut"]
    assert out["state"]["release"]["known_red"] == [f"{WIN_FULL} (ORCH-32)"]


def test_known_red_still_running_is_not_waited_for(tmp_path, capsys):
    runs = {
        "ci.yml": [run(DEV, "workflow_dispatch", None, "in_progress", rid=5)],
        "e2e.yml": [run(DEV, "workflow_dispatch")],
    }
    jobs = {"5": [*CI_JOBS, job(WIN_FULL, None, "in_progress"), job("gate", None, "queued")]}
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs=runs, jobs=jobs)
    assert [d.split(":")[0] for d in out["did"]] == ["cut"]


def test_windows_standard_user_red_blocks(tmp_path, capsys):
    runs = {
        "ci.yml": [run(DEV, "workflow_dispatch", "failure", rid=5)],
        "e2e.yml": [run(DEV, "workflow_dispatch")],
    }
    jobs = {
        "5": [job("workspace / test (ubuntu-latest)"), job("workspace / windows-standard-user", "failure")]
    }
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs=runs, jobs=jobs)
    assert out["did"] == ["ticket:ci run is red on develop (release 31 blocked)"]


def test_known_red_counts_once_its_ticket_is_done(tmp_path, capsys):
    runs = {
        "ci.yml": [run(DEV, "workflow_dispatch", "failure", rid=5)],
        "e2e.yml": [run(DEV, "workflow_dispatch")],
    }
    jobs = {"5": [*CI_JOBS, job(WIN_FULL, "failure")]}
    done = [{"id": "t_32", "key": "ORCH-32", "status": "done", "title": "Windows full suite"}]
    out = go(tmp_path, capsys, state={"release": in_testing()}, runs=runs, jobs=jobs, tickets=done)
    assert out["did"] == ["ticket:ci run is red on develop (release 31 blocked)"]


def test_gate_ignores_known_red_and_the_rollup(tmp_path, capsys):
    checks = [
        {"name": "workspace / test (ubuntu-latest)", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": WIN_FULL, "status": "COMPLETED", "conclusion": "FAILURE"},
        {"name": "gate", "status": "COMPLETED", "conclusion": "FAILURE"},
    ]
    out = go(
        tmp_path, capsys, state={"release": gate()}, open_release={"number": 9031}, prs=pr(checks=checks)
    )
    assert out["did"] == ["card:release 31", "tend-releases"]


def test_highlights_name_the_known_red_job(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card", known_red=[f"{WIN_FULL} (ORCH-32)"])},
        open_release=None,
        prs=pr("MERGED"),
    )
    note = next(d for d in out["did"] if d.startswith("note:"))
    assert "Release 31" in note


# A release pull request goes INTO main: main's required checks count, never develop's (manager, 17 Nov:
# develop's second required check, banned-words, is skipped on release/* into main by design and must not
# hold the release).
RELEASE_1113 = [
    {"name": "workspace / test (ubuntu-latest)", "status": "COMPLETED", "conclusion": "SUCCESS"},
    {"name": "mobile", "status": "COMPLETED", "conclusion": "SKIPPED"},
    {"name": "banned-words", "status": "COMPLETED", "conclusion": "SKIPPED"},
    ROLLUP_DONE,
]


def test_release_into_main_with_develops_second_check_skipped_is_green(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=RELEASE_1113),
        required={"develop": ["banned-words", "gate"], "main": []},
    )
    assert out["did"] == ["card:release 31", "tend-releases"]


def test_release_into_main_waits_for_the_rollup_when_main_has_no_rules(tmp_path, capsys):
    early = [c for c in RELEASE_1113 if c["name"] != "gate"]
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=early),
        required={"develop": ["banned-words", "gate"], "main": []},
    )
    assert out["did"] == [] and "not reported yet: gate" in out["lines"][0]


def test_release_into_main_uses_mains_own_rules_once_it_has_some(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=RELEASE_1113),
        required={"main": ["deploy-check"]},
    )
    assert out["did"] == [] and "not reported yet: deploy-check" in out["lines"][0]


def test_not_reported():
    queued = {"name": "gate", "status": "QUEUED"}
    assert rk.not_reported([queued], ["gate"]) == ["gate"]
    assert rk.not_reported([ROLLUP_DONE], ["gate"]) == []
    assert rk.not_reported([{"context": "x", "state": "PENDING"}], ["x"]) == ["x"]
    assert rk.not_reported([{"context": "x", "state": "SUCCESS"}], ["x"]) == []


# ORCH-216 (report r-1117-1032-ws): release 32's note read 'Merge pull request #1147 (#1147); ...' because
# the keeper took GitHub's merge subject; and it asked to deploy a relay the manager had deployed 25
# minutes before.
REAL = [
    {
        "sha": "a" * 40,
        "at": "2026-11-17T00:00:00+00:00",
        "subject": "Merge pull request #1155 from o/feat/copy-doc",
        "title": "Relay admin: Copy Doc for subscribers",
    },
    {
        "sha": "b" * 40,
        "at": "2026-11-17T00:00:00+00:00",
        "subject": "Merge pull request #1156 from o/fix/copy-doc-2",
        "title": "Copy Doc: second fix",
    },
    {
        "sha": "c" * 40,
        "at": "2026-11-17T00:00:00+00:00",
        "subject": "Merge pull request #1147 from o/fix/x",
        "title": "Fix the page height",
    },
    {
        "sha": "e" * 40,
        "at": "2026-11-17T00:00:00+00:00",
        "subject": "Merge pull request #1140 from o/fix/y",
        "title": "",
    },
]
TICKETS = [
    {
        "key": "ORCH-41",
        "title": "Copy Doc for webhook subscribers",
        "status": "done",
        "refs": [
            {"kind": "url", "url": "https://github.com/severinlindenmann/orch/pull/1155"},
            {"kind": "url", "url": "https://github.com/severinlindenmann/orch/pull/1156"},
        ],
    }
]


def test_highlights_name_tickets_and_pr_titles_never_merge_lines():
    own = {
        "sha": "f" * 40,
        "at": "",
        "subject": "Release 31: merge main (ours) - tree equals develop",
        "title": "",
    }
    got = rk.highlights(REAL + [own], TICKETS, "severinlindenmann/orch")
    assert got == [
        "ORCH-41 Copy Doc for webhook subscribers",
        "Fix the page height (#1147)",
        "pull request (#1140)",
    ]
    assert not any("Merge pull request" in x for x in got)


def test_release_body_lists_tickets_and_titles():
    body = rk.release_body(32, DEV, REAL, TICKETS, "severinlindenmann/orch", "ci and e2e")
    assert "- ORCH-41 Copy Doc for webhook subscribers (#1155)" in body
    assert "- Fix the page height (#1147)" in body and "Merge pull request" not in body


# #2112: release 120's highlights read "Merge queue: #2788, #2789" instead of what changed
GROUP = {
    "sha": "9" * 40,
    "at": "2026-11-17T00:00:00+00:00",
    "subject": "Merge pull request #2790 from severinlindenmann/orch-queue/develop-a1b2",
    "title": "Merge queue: #1155, #2789",
}


def test_highlights_list_a_queue_groups_members_not_the_group():
    titles = {2789: "Clock starts again after a split"}
    got = rk.highlights([GROUP, REAL[2]], TICKETS, "severinlindenmann/orch", titles)
    assert got == [
        "ORCH-41 Copy Doc for webhook subscribers",
        "Clock starts again after a split (#2789)",
        "Fix the page height (#1147)",
    ]
    body = rk.release_body(32, DEV, [GROUP], TICKETS, "severinlindenmann/orch", "ci", titles)
    assert "Merge queue" not in body and "#2790" not in body
    assert "- ORCH-41 Copy Doc for webhook subscribers (#1155)" in body
    assert "- Clock starts again after a split (#2789)" in body


def test_the_merged_note_reads_member_titles_only_for_members_no_ticket_names(tmp_path, monkeypatch):
    seen = notes(monkeypatch)
    out = go(
        tmp_path,
        state={"release": gate(phase="card", unreleased=[GROUP])},
        open_release=None,
        prs=pr("MERGED"),
        tickets=TICKETS,
        pr_titles={"2789": "Clock starts again after a split", "1155": "not this one"},
    )
    assert "\n- ORCH-41 Copy Doc" in seen[0] and "\n- Clock starts again after a split (#2789)" in seen[0]
    assert "Merge queue" not in seen[0] and out["state"]["last_installed"] == 31


def notes(monkeypatch):
    seen = []
    monkeypatch.setattr(
        rk.World, "note", lambda self, tid, text: self.did.append("note:") or seen.append(text)
    )
    return seen


def test_merged_note_has_one_line_per_ticket(tmp_path, capsys, monkeypatch):
    seen = notes(monkeypatch)
    go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card", unreleased=REAL)},
        open_release=None,
        prs=pr("MERGED"),
        tickets=TICKETS,
    )
    assert "Merge pull request" not in seen[0] and "\n- ORCH-41 Copy Doc" in seen[0]


def test_a_long_release_counts_what_does_not_fit():
    items = [f"ORCH-{i} " + "x" * 80 for i in range(40)]
    text = rk.highlight_block(items, 1000)
    assert len(text) <= 1000 and text.endswith("more (see the release)") and text.count("\n- ORCH-") >= 5


def test_relay_already_deployed_asks_no_card(tmp_path, capsys, monkeypatch):
    seen = notes(monkeypatch)
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card", unreleased=REAL)},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/web/portal.html"],
        deployed={"relay": {"sha": "5" * 40, "at": "2026-11-17T10:06:00+00:00", "by": "by hand"}},
        same_tree={"relay": ["5" * 40]},
    )
    assert [d.split(":")[0] for d in out["did"]] == ["update", "note", "rmwt"]
    assert "already runs this release" in seen[0] and "deploy card" not in seen[0]
    assert out["state"].get("deploy") is None


def test_an_older_deploy_still_asks_with_already_deployed_as_an_answer(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/src/main.rs"],
        deployed={"relay": {"sha": "4" * 40}},
        same_tree={"relay": []},
    )
    assert "deploy-card:relay" in out["did"]
    assert out["state"]["deploy"]["sha"] == DEV


def test_deploy_now_after_a_hand_deploy_opens_no_ticket(tmp_path, capsys):
    t = {
        "questions": [
            {
                "text": "Release 31 changed the relay server. Deploy it to production now?",
                "answer": "Deploy now",
                "answered_by": "human:t",
            }
        ]
    }
    out = go(
        tmp_path,
        capsys,
        state={"deploy": {"n": 31, "what": "relay", "sha": DEV}},
        heads={"develop": MAIN, "main": MAIN, "unreleased": []},
        ticket={"ORCH-79": t},
        deployed={"relay": {"sha": "5" * 40}},
        same_tree={"relay": ["5" * 40]},
    )
    assert not any(d.startswith("ticket:") for d in out["did"]) and out["state"]["deploy"] is None


def test_already_deployed_answer_writes_the_record(tmp_path, capsys):
    t = {
        "questions": [
            {
                "text": "Release 31 changed the relay and publish server. Deploy it to production now?",
                "answer": "Already deployed",
                "answered_by": "human:t",
            }
        ]
    }
    out = go(
        tmp_path,
        capsys,
        state={"deploy": {"n": 31, "what": "relay and publish", "sha": DEV}},
        heads={"develop": MAIN, "main": MAIN, "unreleased": []},
        ticket={"ORCH-79": t},
    )
    assert f"deployed:relay and publish {DEV[:8]}" in out["did"] and out["state"]["deploy"] is None


def test_deploy_ticket_says_how_to_write_down_the_deploy(tmp_path, capsys, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        rk.World,
        "new_ticket",
        lambda self, parent, title, note, dw, priority="high", over_limit=False: (
            seen.update(note=note) or "t_sim"
        ),
    )
    t = {
        "questions": [
            {
                "text": "Release 31 changed the relay server. Deploy it to production now?",
                "answer": "Deploy now",
                "answered_by": "human:t",
            }
        ]
    }
    go(
        tmp_path,
        capsys,
        state={"deploy": {"n": 31, "what": "relay", "sha": DEV}},
        heads={"develop": MAIN, "main": MAIN, "unreleased": []},
        ticket={"ORCH-79": t},
    )
    assert f"orch github release-deployed relay={DEV}" in seen["note"]


def test_deployed_cli_writes_the_record(proj, monkeypatch, run_cli):
    (proj / "clone" / ".git").mkdir(parents=True)
    assert run_cli("config", "set", "github.release_clone", str(proj / "clone"), "--by", "human:t")[0] == 0
    assert run_cli("config", "set", "github.release_servers", "relay,publish", "--by", "human:t")[0] == 0
    sha = "f" * 40
    monkeypatch.setattr(
        rk.World, "_git", lambda self, *a, **k: subprocess.CompletedProcess(a, 0, sha + "\n", "")
    )
    code, out, _ = run_cli("github", "release-deployed", "relay=58e00713", "--by", "human:t")
    assert code == 0 and "relay runs ffffffff" in out
    rec = json.loads((proj / ".orch" / "run" / "release-deployed.json").read_text())
    assert rec["relay"]["sha"] == sha and rec["relay"]["by"] == "human:t"
    assert run_cli("github", "release-deployed", "hub=58e00713")[0] == 2


def test_heads_reads_the_pr_title_from_the_merge_body(monkeypatch, tmp_path):
    w = rk.World(None, cfg(tmp_path))
    log_out = (
        "a" * 40 + "\x1f2026-11-17T00:00:00+00:00\x1fMerge pull request #1155 from o/b\x1fRelay admin: "
        "Copy Doc\n\nmore text\n\x1e\n" + "b" * 40 + "\x1f2026-11-17T00:00:00+00:00\x1fMerge pull request "
        "#1147 from o/c\x1f\x1e\n"
    )
    monkeypatch.setattr(
        w,
        "_run",
        lambda argv, **k: subprocess.CompletedProcess(argv, 0, log_out if "log" in argv else "s\n", ""),
    )
    monkeypatch.setattr(w, "green_develop", lambda: "s")  # the green commit; its runs are tested above
    rows = w.heads()["unreleased"]
    assert [r["title"] for r in rows] == ["Relay admin: Copy Doc", ""]


# ---- deploy preparation (ORCH-178): fetched and checked before the card; production only on the owner's go
BUILT = {"relay": {"databaseId": 777, "headSha": "b" * 40}}
FETCHED = {"relay": {"path": "/st/relay-r31/orch-relay", "sha256": "a" * 64, "linux": True, "commit": True}}


def test_deploy_card_comes_with_the_prepared_server(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/src/main.rs"],
        built=BUILT,
        fetched=FETCHED,
        prod_sha={"relay": "c" * 64},
        needs_person={"relay": ["new settings: ORCH_RELAY_X"]},
    )
    assert [d.split(":")[0] for d in out["did"]] == ["update", "fetch", "deploy-card", "note", "rmwt"]
    p = out["state"]["deploy"]["prep"]["relay"]
    assert (
        p["ready"] and p["run"] == 777 and p["sha256"] == "a" * 64 and p["prod"] == "c" * 64 and not p["live"]
    )
    assert rk.prep_line("relay", p) == "The relay server is fetched and checked (new settings: ORCH_RELAY_X)."


def test_production_already_runs_the_built_program_asks_no_card(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/src/main.rs"],
        built=BUILT,
        fetched=FETCHED,
        prod_sha={"relay": "a" * 64},
    )
    assert not any(d.startswith("deploy-card") for d in out["did"])
    assert f"deployed:relay {DEV[:8]}" in out["did"] and out["state"].get("deploy") is None


def test_a_build_not_for_linux_is_not_prepared(tmp_path, capsys):
    bad = {"relay": dict(FETCHED["relay"], linux=False)}
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/src/main.rs"],
        built=BUILT,
        fetched=bad,
    )
    p = out["state"]["deploy"]["prep"]["relay"]
    assert not p["ready"] and "not for Linux" in p["why"] and "deploy-card:relay" in out["did"]
    assert "not prepared" in rk.prep_line("relay", p)


def test_a_program_that_does_not_name_its_runs_commit_is_not_prepared(tmp_path, capsys):
    bad = {"relay": dict(FETCHED["relay"], commit=False)}
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/src/main.rs"],
        built=BUILT,
        fetched=bad,
    )
    p = out["state"]["deploy"]["prep"]["relay"]
    assert not p["ready"] and "does not name the commit of its run" in p["why"]
    assert "path" not in p and "not prepared" in rk.helper_steps({"relay": p})


# ORCH-5166: which ci run's program is the release's. A real git clone, GitHub's answers scripted.
def _commit(clone, files: dict, msg="c"):
    for name, text in files.items():
        f = clone / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", msg)
    return _git(clone, "rev-parse", "HEAD")


def build_world(tmp_path, runs):
    """A keeper on a real clone whose GitHub knows `runs`; every run has a green relay job and its program."""
    w = rk.World(None, cfg(tmp_path), None, known=KNOWN)

    def gh_json(args):
        if args[:2] == ["run", "list"]:
            want = {k: args[args.index(f"--{k}") + 1] for k in ("event", "branch") if f"--{k}" in args}
            return [
                r
                for r in runs
                if r["workflow"] == args[args.index("--workflow") + 1]
                and want.get("event", r["event"]) == r["event"]
                and want.get("branch", r["headBranch"]) == r["headBranch"]
            ]
        return {"artifacts": [{"name": "orch-relay-linux-x86_64", "expired": False}]}

    w._gh_json = gh_json
    job_of = {r["databaseId"]: "relay / test" if r["workflow"] == "ci.yml" else "relay" for r in runs}
    w.jobs = lambda run_id, strict=False: [{"name": job_of[run_id], "conclusion": "success"}]
    return w


def run_row(n, sha, branch="develop", event="push", workflow=None):
    """A push run is ci.yml's; a hand-started one is the build-only workflow's unless said otherwise."""
    return {
        "workflow": workflow or ("ci.yml" if event != "workflow_dispatch" else rk.PROGRAMS),
        "databaseId": n,
        "headSha": sha,
        "headBranch": branch,
        "event": event,
        "createdAt": f"2026-12-23T00:00:{n:02d}Z",
    }


@pytest.fixture
def clone(tmp_path):
    c = tmp_path / "clone"
    c.mkdir()
    _git(c, "init", "-q", "-b", "develop")
    _git(c, "config", "user.email", "t@example.com")
    _git(c, "config", "user.name", "t")
    _commit(c, {"relay/src/main.rs": "fn main() {}\n", "contracts/message.schema.json": "{}\n"})
    return c


def test_a_run_on_the_release_commit_or_one_before_with_the_same_program_files_is_taken(tmp_path, clone):
    before = _git(clone, "rev-parse", "HEAD")
    rel = _commit(clone, {"docs/x.md": "words\n"})  # nothing the relay program is built from
    w = build_world(tmp_path, [run_row(1, before)])
    assert w.built_run("relay", rel)["databaseId"] == 1
    own = run_row(2, rel, f"release-test/31-{rel[:8]}", "workflow_dispatch")
    w = build_world(tmp_path, [run_row(1, before), own])
    w.own_runs = [2]  # the keeper started run 2 itself
    assert w.built_run("relay", rel)["databaseId"] == 2


# ORCH-5297: "the keeper's own run" is the run id GitHub named at the keeper's start, never a branch name.
def test_a_hand_started_run_on_a_branch_named_like_the_keepers_is_not_the_releases_program(tmp_path, clone):
    rel = _git(clone, "rev-parse", "HEAD")
    theirs = run_row(7, rel, f"release-test/9999-{rel[:8]}", "workflow_dispatch")
    same_name = run_row(8, rel, f"release-test/31-{rel[:8]}", "workflow_dispatch")  # the keeper's very branch
    w = build_world(tmp_path, [theirs, same_name])
    w.own_runs = [5]  # what the keeper started itself: another run
    assert w.built_run("relay", rel) is None
    assert rk.prepare(w, "relay", 31, rel, rel)["why"] == "no green relay build of this tree yet"
    w.own_runs = [5, 8]
    assert w.built_run("relay", rel)["databaseId"] == 8
    # an older push run on develop still serves when the newest fitting run is somebody's hand start
    w = build_world(tmp_path, [run_row(1, rel), theirs])
    assert w.built_run("relay", rel)["databaseId"] == 1


def test_the_keepers_own_ci_test_run_is_never_the_releases_program(tmp_path, clone):
    """Its jobs restore caches kept per branch name, which whoever may push can fill first, and code from a
    cache can replace the program after it was built. Only the build-only run counts."""
    rel = _git(clone, "rev-parse", "HEAD")
    br = f"release-test/31-{rel[:8]}"
    tests = run_row(9, rel, br, "workflow_dispatch", "ci.yml")
    w = build_world(tmp_path, [tests])
    w.own_runs = [8, 9]  # the keeper started both itself
    assert w.built_run("relay", rel) is None
    w = build_world(tmp_path, [tests, run_row(8, rel, br, "workflow_dispatch")])
    w.own_runs = [8, 9]
    assert w.built_run("relay", rel)["databaseId"] == 8
    w.jobs = lambda run_id, strict=False: [{"name": "relay", "conclusion": "failure"}]
    assert w.built_run("relay", rel) is None


def test_the_keeper_starts_the_program_build_beside_the_tests(tmp_path, monkeypatch):
    at(monkeypatch, "2026-11-17T00:30:00+00:00")
    pick = {"develop": DEV, "green": G1, "main": MAIN, "unreleased": UN3}
    out = go(tmp_path, heads=pick, programs=True, results={"dispatch": 41})
    assert out["did"][1:] == ["dispatch:ci.yml", "dispatch:e2e.yml", f"dispatch:{rk.PROGRAMS}"]
    assert out["state"]["release"]["runs"] == [41, 41]  # the build is not judged with the tests
    assert out["state"]["own_runs"] == [41, 41, 41]

    class NoBuild(rk.World):  # GitHub refuses the build: the tests go on, and the pass says so
        def dispatch(self, workflow, extra, ref="develop"):
            if workflow == rk.PROGRAMS:
                raise rk.Refused("HTTP 500")
            return super().dispatch(workflow, extra, ref)

    st: dict = {}
    w = NoBuild(None, cfg(tmp_path), {"heads": pick, "last_release": 30, "programs": True}, known=KNOWN)
    lines = rk.pass_once(w, st, "ORCH-79", None)
    assert st["release"]["phase"] == "testing"
    assert any("server programs did not start: HTTP 500" in x for x in lines)


def test_the_program_build_starts_only_for_servers_and_when_the_commit_has_it(tmp_path, clone):
    before = _git(clone, "rev-parse", "HEAD")
    has = _commit(clone, {f".github/workflows/{rk.PROGRAMS}": "on: workflow_dispatch\n"})
    for servers, sha, want in (("relay", has, 1), ("relay", before, 0), ("", has, 0)):
        w = rk.World(None, cfg(tmp_path, servers=servers), None, known=KNOWN)
        started = []
        w.dispatch = lambda wf, extra, ref, started=started: started.append((wf, ref))
        assert w.start_programs(sha, "release-test/31-x") is None
        assert started == [(rk.PROGRAMS, "release-test/31-x")] * want


def test_own_run_ids_are_numbers_from_the_keepers_starts_only():
    rel = "a" * 40
    row = run_row(7, rel, f"release-test/31-{rel[:8]}", "workflow_dispatch")
    assert rk.release_build_run(row, rel, [7])
    for own in ((), None, [], [8], ["7"], [True]):
        assert not rk.release_build_run(row, rel, own), own
    assert not rk.release_build_run({**row, "databaseId": True}, rel, [1])
    assert not rk.release_build_run({**row, "databaseId": None}, rel, [None])


def test_the_started_run_is_read_from_what_gh_prints():
    repo = "severinlindenmann/orch"
    said = "Created workflow_dispatch event for ci.yml at release-test/31-dddddddd\n"
    assert rk.started_run(said + f"https://github.com/{repo}/actions/runs/20411223344\n", repo) == 20411223344
    assert rk.started_run(said, repo) is None  # an older gh names no run: nothing is the keeper's
    assert rk.started_run("https://github.com/someone/else/actions/runs/5\n", repo) is None
    assert rk.started_run(f"https://github.com/x-{repo}/actions/runs/5\n", repo) is None


def test_a_start_keeps_the_run_id_gh_named(tmp_path):
    w = rk.World(None, cfg(tmp_path), None, known=KNOWN)
    w.bot_ok = lambda: None
    said = iter(
        [
            "https://github.com/severinlindenmann/orch/actions/runs/41\n",
            "Created workflow_dispatch event\n",  # no run named
        ]
    )
    calls = []

    def gh(argv, **k):
        calls.append(argv[1:])
        return subprocess.CompletedProcess(argv, 0, next(said), "")

    w._run = gh
    assert w.dispatch("ci.yml", ["-f", "windows=true"], "release-test/31-dddddddd") == 41
    assert w.dispatch("e2e.yml", [], "release-test/31-dddddddd") is None
    assert w.own_runs == [41]
    assert calls[0][:3] == ["workflow", "run", "ci.yml"] and calls[0][-2:] == ["-f", "windows=true"]


def test_the_keepers_run_ids_stay_in_the_state_and_only_they_are_judged(tmp_path, monkeypatch):
    """The start writes the ids down; a later pass judges only those runs, and knows them when it looks for
    the release's program. A run somebody started by hand on the keeper's branch decides nothing."""
    at(monkeypatch, "2026-11-17T00:30:00+00:00")
    pick = {"develop": DEV, "green": G1, "main": MAIN, "unreleased": UN3}
    st: dict = {"own_runs": [3]}
    w = rk.World(None, cfg(tmp_path), {"heads": pick, "last_release": 30, "results": {"dispatch": 41}})
    rk.pass_once(w, st, "ORCH-79", None)
    assert st["release"]["runs"] == [41, 41] and st["own_runs"] == [3, 41, 41]
    br = st["release"]["test_branch"]
    at(monkeypatch, "2026-11-17T01:30:00+00:00")
    theirs = {**run(G1, "workflow_dispatch", at="2026-11-17T01:20:00Z", rid=99), "headBranch": br}
    out = go(tmp_path, heads=pick, state=st, runs={"ci.yml": [theirs], "e2e.yml": [theirs]})
    assert out["state"]["release"]["phase"] == "testing" and "cut" not in [
        d.split(":")[0] for d in out["did"]
    ]
    assert "ci none" in out["lines"][-1]
    assert out["state"]["own_runs"] == [3, 41, 41]
    ours = {**run(G1, "workflow_dispatch", at="2026-11-17T01:00:00Z", rid=41), "headBranch": br}
    out = go(tmp_path, heads=pick, state=st, runs={"ci.yml": [theirs, ours], "e2e.yml": [theirs, ours]})
    assert "cut" in [d.split(":")[0] for d in out["did"]]


def test_the_state_keeps_only_the_newest_own_run_ids(tmp_path):
    st = {"own_runs": list(range(1, 200)) + ["x", True]}
    w = rk.World(
        None, cfg(tmp_path), {"heads": {"develop": DEV, "main": MAIN, "unreleased": []}}, known=KNOWN
    )
    rk.pass_once(w, st, "ORCH-79", None)
    assert st["own_runs"] == list(range(200 - rk.OWN_RUNS_KEPT, 200))


def test_a_run_started_by_hand_on_a_side_branch_is_never_the_releases_program(tmp_path, clone):
    rel = _git(clone, "rev-parse", "HEAD")
    _git(clone, "checkout", "-q", "-b", "side")
    side = _commit(clone, {"docs/x.md": "relay/ untouched\n"})
    rows = [
        run_row(1, side, "side", "workflow_dispatch"),
        run_row(2, rel, "side", "workflow_dispatch"),  # even on the release commit: not the keeper's run
        run_row(3, side, f"release-test/31-{rel[:8]}", "workflow_dispatch"),  # the name alone is not enough
        run_row(4, side, "develop", "push"),  # says develop, but the commit is not before the release
        run_row(5, rel, "develop", "pull_request"),
    ]
    w = build_world(tmp_path, rows)
    assert w.built_run("relay", rel) is None
    assert rk.prepare(w, "relay", 31, rel, rel)["why"] == "no green relay build of this tree yet"


@pytest.mark.parametrize(
    "changed",
    ["contracts/message.schema.json", "workspace/src/orch_ui/static/widgets.css", ".github/workflows/ci.yml"]
    + [".github/actions/setup-uv/action.yml"],
)
def test_a_run_with_another_file_the_program_is_built_from_is_not_taken(tmp_path, clone, changed):
    before = _git(clone, "rev-parse", "HEAD")
    rel = _commit(clone, {changed: "changed\n"})  # relay/ itself is the same in both
    w = build_world(tmp_path, [run_row(1, before)])
    assert w.built_run("relay", rel) is None
    assert rk.prepare(w, "relay", 31, rel, rel)["why"] == "no green relay build of this tree yet"


def test_the_fetched_program_must_name_its_runs_commit(tmp_path):
    w = rk.World(None, cfg(tmp_path), None, known=KNOWN)
    elf = b"\x7fELF\x02\x01\x01" + b"\0" * 11 + b"\x3e\x00" + b"\0" * 8 + b"orch-relay\0abcd1234\0"

    def gh(argv, **k):
        dest = Path(argv[argv.index("-D") + 1])
        (dest / "orch-relay").write_bytes(elf)
        return subprocess.CompletedProcess(argv, 0, "", "")

    w._run = gh
    assert w.fetch_built("relay", 7, tmp_path / "st", "abcd1234" + "0" * 32)["commit"] is True
    other = w.fetch_built("relay", 7, tmp_path / "st", "e" * 40)
    assert other["linux"] and other["commit"] is False
    assert w.fetch_built("relay", 7, tmp_path / "st")["commit"] is False  # no commit to compare with


@pytest.mark.parametrize(
    "changed",
    ["contracts/message.schema.json", "workspace/src/orch_ui/static/widgets.css", "relay/src/main.rs"],
)
def test_production_runs_the_release_only_when_every_file_the_program_holds_is_the_same(
    tmp_path, clone, changed
):
    """ORCH-5182: relay/ alone being the same was taken as "already deployed"."""
    on = _git(clone, "rev-parse", "HEAD")
    w = build_world(tmp_path, [])
    w.deployed = lambda: {"relay": {"sha": on}}
    words = _commit(clone, {"docs/x.md": "words\n"})
    assert w.running("relay", words) == {"sha": on}
    rel = _commit(clone, {changed: "changed\n"})
    assert w.running("relay", rel) is None
    assert w.changed(on, rel, rk.holds("relay")) == [changed]


@pytest.mark.parametrize(
    "changed, card",
    [
        ("contracts/look.json", "deploy-card:publish and relay"),
        ("contracts/message.schema.json", "deploy-card:relay"),
        ("contracts/local-files.md", None),
        ("contracts/addons/files/README.md", None),
        ("workspace/src/orch_ui/static/screenview.js", None),
        ("workspace/src/orch_ui/static/DESIGN.md", None),
        ("workspace/src/orch_ui/static/widgets.css", "deploy-card:relay"),
        (".github/workflows/ci.yml", None),
        ("docs/x.md", None),
    ],
)
def test_a_changed_file_the_server_holds_asks_for_a_deploy(tmp_path, capsys, changed, card):
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=[changed],
    )
    assert next((d for d in out["did"] if d.startswith("deploy-card")), None) == card


def test_every_file_a_server_program_holds_is_compared():
    """include_str!/include_bytes! of a file outside the server's folder: exactly those are in BUILT_FROM."""
    repo = Path(__file__).resolve().parents[2]
    for part in ("relay", "publish"):
        src = repo / part / "src"
        if not src.is_dir():
            pytest.skip("not the monorepo")
        held = set()
        for f in src.rglob("*.rs"):
            for m in re.finditer(
                r'include_(?:str|bytes)!\(\s*"((?:\.\./)+[^"]+)"', f.read_text(encoding="utf-8")
            ):
                held.add((f.parent / m[1]).resolve().relative_to(repo).as_posix())
        outside = {h for h in held if not h.startswith(f"{part}/")}
        listed = set(rk.BUILT_FROM[part])
        assert outside - listed == set(), f"{part}: add these to releasekeeper.BUILT_FROM"
        assert listed - outside == set(), f"{part}: the program holds these no longer, or they are folders"


def test_deploy_card_says_when_production_could_not_be_read(tmp_path, capsys):
    """ORCH-1026: after the server move the deploy host was silently wrong (production read as unknown)."""
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/src/main.rs"],
        built=BUILT,
        fetched=FETCHED,
        prod_sha={},
    )
    p = out["state"]["deploy"]["prep"]["relay"]
    assert p["ready"] and p["prod"] is None
    line = rk.prep_line("relay", p)
    assert line.startswith("The relay server is fetched and checked (")
    assert "Production's relay program could not be read over ssh" in line and "release_deploy_host" in line


# #2060: after the server move the deploy card asked to deploy to a host that no longer ran the service
IDLE = {"develop": MAIN, "main": MAIN, "unreleased": []}


def test_no_deploy_card_while_the_deploy_host_is_wrong_and_one_once_it_answers(tmp_path, capsys):
    wrong = "the deploy host old.example does not answer over ssh: check github.release_deploy_host"
    out = go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/src/main.rs"],
        built=BUILT,
        fetched=FETCHED,
        prod_sha={},
        host_problem=wrong,
    )
    assert [d.split(":")[0] for d in out["did"]] == ["update", "fetch", "note", "rmwt"]
    assert out["state"]["deploy"]["host"] == wrong and f"no deploy card: {wrong}" in out["lines"][-1]
    still = go(
        tmp_path, capsys, state={"deploy": out["state"]["deploy"]}, heads=dict(IDLE), host_problem=wrong
    )
    assert still["did"] == [] and f"deploy: release 31 has no deploy card yet: {wrong}" in still["lines"]
    dep = still["state"]["deploy"]
    ok = go(tmp_path, capsys, state={"deploy": dep}, heads=dict(IDLE), prod_sha={"relay": "c" * 64})
    assert ok["did"] == ["deploy-card:relay"] and "host" not in ok["state"]["deploy"]
    assert ok["state"]["deploy"]["prep"]["relay"]["prod"] == "c" * 64  # read again from the right host


def test_host_problem_names_a_stopped_service(tmp_path, monkeypatch):
    key = tmp_path / "k"
    key.write_text("x")
    w = rk.World(None, cfg(tmp_path, deploy_host="root@new", deploy_key=str(key)))
    seen = []

    def fake(argv, **k):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 3, "active\ninactive\n", "")

    monkeypatch.setattr(rk.subprocess, "run", fake)
    got = w.host_problem(["relay", "publish"])
    assert seen[0][-1] == "systemctl is-active orch-relay orch-publish"
    assert got.startswith("the deploy host root@new does not run the service (orch-publish is inactive)")
    monkeypatch.setattr(
        rk.subprocess, "run", lambda argv, **k: subprocess.CompletedProcess(argv, 255, "", "")
    )
    assert "does not answer over ssh" in w.host_problem(["relay"])
    assert rk.World(None, cfg(tmp_path)).host_problem(["relay"]) is None  # no deploy host set: not checked


def test_deploy_go_hands_the_helper_the_prepared_program(tmp_path, capsys, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        rk.World,
        "new_ticket",
        lambda self, parent, title, note, dw, priority="high", over_limit=False: (
            seen.update(note=note) or "t_sim"
        ),
    )
    t = {
        "questions": [
            {
                "text": "Release 31 changed the relay server. Deploy it to production now? x",
                "answer": "Deploy now",
                "answered_by": "human:t",
            }
        ]
    }
    prep = {
        "relay": {
            "ready": True,
            "run": 777,
            "path": "/st/relay-r31/orch-relay",
            "sha256": "a" * 64,
            "prod": "c" * 64,
            "needs": ["data changes: 0004_reach.sql"],
        }
    }
    go(
        tmp_path,
        capsys,
        state={"deploy": {"n": 31, "what": "relay", "sha": DEV, "prep": prep}},
        heads={"develop": MAIN, "main": MAIN, "unreleased": []},
        ticket={"ORCH-79": t},
    )
    assert "/st/relay-r31/orch-relay" in seen["note"] and "a" * 64 in seen["note"]
    assert (
        "Look at: data changes: 0004_reach.sql" in seen["note"]
        and f"orch github release-deployed relay={DEV}" in seen["note"]
    )


def test_old_stages_are_dropped_newest_two_kept(tmp_path, monkeypatch):
    stage = tmp_path / "release-staged"
    for n in (29, 30, 31, 9):
        (stage / f"relay-r{n}").mkdir(parents=True)
    (stage / "publish-r1").mkdir()
    rk.World(None, cfg(tmp_path)).drop_old_stages("relay")
    assert sorted(d.name for d in stage.iterdir()) == ["publish-r1", "relay-r30", "relay-r31"]


# ---- built into orch (ORCH-225): settings, off, paused, state, hold, CLI


@pytest.fixture
def run_cli(run):
    return run


def test_off_until_role_repo_and_clone_are_set(proj, run_cli, new_ticket):
    assert rk.run(proj)["off"] is True
    code, out, _ = run_cli("github", "release")
    assert code == 0 and "off here" in out and "github.release_keeper" in out
    tid = new_ticket("Release keeper role")
    assert run_cli("config", "set", "github.release_keeper", tid, "--by", "human:t")[0] == 0
    assert run_cli("config", "set", "github.release_repo", "acme/app", "--by", "human:t")[0] == 0
    assert rk.run(proj)["missing"] == ["github.release_clone"]
    assert run_cli("config", "set", "github.release_repo", "not a repo", "--by", "human:t")[0] == 2
    assert run_cli("config", "set", "github.release_keeper", "ORCH-999", "--by", "human:t")[0] == 2
    assert run_cli("config", "set", "github.release_clone", str(proj), "--by", "human:t")[0] == 2  # no .git
    assert (
        run_cli(
            "config", "set", "github.release_workflows", "ci.yml:windows=true,e2e.yml", "--by", "human:t"
        )[0]
        == 0
    )
    assert run_cli("config", "set", "github.release_workflows", "ci.yml;rm", "--by", "human:t")[0] == 2
    assert (
        run_cli("config", "set", "github.release_deploy_host", "ubuntu@10.0.0.1", "--by", "human:t")[0] == 0
    )
    code, out, _ = run_cli("config", "get", "github.release_workflows")
    assert code == 0 and "ci.yml:windows=true,e2e.yml" in out
    assert run_cli("config", "set", "github.release_repo", "off", "--by", "human:t")[0] == 0
    assert rk.get(proj, "github.release_repo") is None


def test_workflows_setting_becomes_dispatch_flags():
    assert rk.workflows("ci.yml:windows=true,e2e.yml") == [
        ("ci.yml", ["-f", "windows=true"]),
        ("e2e.yml", []),
    ]
    assert rk.workflows(None) == [("ci.yml", [])]


@pytest.fixture
def on(proj, run_cli, new_ticket):
    (proj / "clone" / ".git").mkdir(parents=True)
    tid = new_ticket("Release keeper role")
    for k, v in (("keeper", tid), ("repo", "acme/app"), ("clone", str(proj / "clone"))):
        assert run_cli("config", "set", f"github.release_{k}", v, "--by", "human:t")[0] == 0
    return tid


def sim_world(proj, **sim):
    sim.setdefault("heads", {"develop": DEV, "main": MAIN, "unreleased": UN3})
    sim.setdefault("last_release", 30)
    return rk.World(proj, rk.Cfg(proj), sim, known=KNOWN)


def test_a_pass_keeps_its_state_in_the_run_folder(proj, on):
    res = rk.run(proj, world=sim_world(proj))
    assert res["did"] == [TB31, "dispatch:ci.yml"] and "started ci on" in res["lines"][0]
    st = json.loads((proj / ".orch" / "run" / "release-keeper.json").read_text())
    assert st["release"]["phase"] == "testing" and st["release"]["n"] == 31
    again = rk.run(proj, world=sim_world(proj))  # the next pass reads it: testing, nothing new dispatched
    assert again["did"] == [] and "ci none" in again["lines"][0]


def test_dry_run_writes_no_state(proj, on):
    rk.run(proj, dry_run=True, world=sim_world(proj))
    assert not (proj / ".orch" / "run" / "release-keeper.json").exists()


def test_paused_automation_does_nothing(proj, on, monkeypatch):
    monkeypatch.setattr(brake, "paused", lambda root: {"by": "human:t"})
    assert rk.run(proj, world=sim_world(proj))["paused"] is True


def test_hold_from_the_command_line_stops_cutting(proj, on, run_cli):
    code, out, _ = run_cli("github", "release-hold", "security fix pending", "--by", "human:t")
    assert code == 0 and "security fix pending" in out
    res = rk.run(proj, world=sim_world(proj))
    assert res["did"] == [] and res["lines"] == ["on hold: security fix pending"]
    assert run_cli("github", "release-hold", "off", "--by", "human:t")[0] == 0
    assert rk.run(proj, world=sim_world(proj))["did"] == [TB31, "dispatch:ci.yml"]


def test_a_red_run_opens_a_real_top_ticket_under_the_role(proj, on, monkeypatch):
    from orch import runs

    started = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: started.append(kw.get("priority")))
    rk.set_hold(proj, "off")
    t0 = rk.now().replace(microsecond=0)
    st = {
        "release": {
            "n": 31,
            "sha": DEV,
            "phase": "testing",
            "dispatched_at": t0.isoformat(),
            "unreleased": UN3,
        }
    }
    (proj / ".orch" / "run").mkdir(parents=True, exist_ok=True)
    (proj / ".orch" / "run" / "release-keeper.json").write_text(json.dumps(st))
    w = sim_world(proj, runs={"ci.yml": [run(DEV, "workflow_dispatch", "failure", at=t0.isoformat())]})
    w.act = lambda what, fn=None: (w.did.append(what), fn() if fn else None)[1]  # writes for real
    res = rk.run(proj, world=w)
    made = [t for t in tickets.list_all(proj) if t["title"].startswith("ci run is red on develop")]
    assert len(made) == 1 and made[0]["parent"] == on and started == ["high"], res


def test_known_red_needs_job_and_ticket():
    assert rk.parse_known(["workspace / test (windows-latest)=ORCH-32"]) == KNOWN
    with pytest.raises(Refused):
        rk.parse_known(["no ticket"])


def test_the_bot_check_refuses_a_write_as_someone_else(tmp_path, monkeypatch):
    w = rk.World(None, cfg(tmp_path, bot="acme-bot"))
    monkeypatch.setattr(w, "_run", lambda argv, **k: subprocess.CompletedProcess(argv, 0, "the-owner\n", ""))
    with pytest.raises(Refused, match="does not act as the bot"):
        w.bot_ok()


def test_a_missing_bot_login_file_refuses(tmp_path):
    w = rk.World(None, cfg(tmp_path, env=str(tmp_path / "nope.inc")))
    with pytest.raises(Refused, match="bot login file is missing"):
        w._run(["true"])


def test_linux_x86_64_check():
    elf = b"\x7fELF\x02" + b"\0" * 13 + (0x3E).to_bytes(2, "little")
    assert rk.is_linux_x86_64(elf[:20]) and not rk.is_linux_x86_64(b"\xcf\xfa\xed\xfe" + b"\0" * 16)


def test_needs_lines_name_new_settings_data_and_service_files():
    diff = '+++ b/relay/src/x.rs\n+let a = env("ORCH_RELAY_NEW");\n-let b = env("ORCH_RELAY_OLD");\n'
    names = ["relay/migrations/0004_reach.sql", "relay/deploy/orch-relay.service", "relay/src/x.rs"]
    assert rk.needs_lines("relay", names, diff) == [
        "new settings: ORCH_RELAY_NEW",
        "data changes: 0004_reach.sql",
        "service files: orch-relay.service",
    ]


def test_only_the_asked_question_answered_by_a_person_counts():
    q = {"id": "q7", "text": "Release 31 changed the relay server. Deploy?", "answer": "Deploy now"}
    t = {"questions": [{**q, "answered_by": "agent:claude"}]}
    assert rk.deploy_answer(t, 31, "q7") is None  # an agent's answer never leads to production
    t = {"questions": [{**q, "id": "q8", "answered_by": "human:t"}]}
    assert rk.deploy_answer(t, 31, "q7") is None  # a look-alike question is not the card
    t = {"questions": [{**q, "answered_by": "human:t"}]}
    assert rk.deploy_answer(t, 31, "q7") == "Deploy now"


def test_an_agents_deploy_now_opens_no_ticket(tmp_path):
    t = {
        "questions": [
            {
                "text": "Release 31 changed the relay server. Deploy it to production now?",
                "answer": "Deploy now",
                "answered_by": "agent:codex",
            }
        ]
    }
    out = go(
        tmp_path,
        state={"deploy": {"n": 31, "what": "relay", "sha": DEV}},
        heads={"develop": MAIN, "main": MAIN, "unreleased": []},
        ticket={"ORCH-79": t},
    )
    assert out["did"] == [] and out["state"]["deploy"]["n"] == 31


def test_a_helper_cannot_point_the_keeper_elsewhere(proj, run_cli, monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    code, _, err = run_cli("config", "set", "github.release_env", "/tmp/x.sh")
    assert code == 2 and "Only a person" in err
    assert run_cli("config", "set", "github.release_env", "off")[0] == 0


def test_a_known_red_job_covers_its_parts():
    # CI splits a test job into parts (ORCH-315): the known-red entry for the whole job covers every part
    known = {"workspace / test (windows-latest)": "ORCH-32"}
    assert (
        rk.known_name("workspace / test (windows-latest, 3/6)", known) == "workspace / test (windows-latest)"
    )
    assert rk.known_name("workspace / test (windows-latest)", known) == "workspace / test (windows-latest)"
    assert rk.known_name("workspace / test (macos-latest, 1/5)", known) is None
    assert rk.known_name("workspace / test (windows-latest-arm, 1/2)", known) is None
    assert rk.known_name("workspace / test (windows-latest, arm64)", known) is None  # another axis, no part
    # ORCH-2399: the full e2e runs in parts, and "e2e" covers each of them (its only matrix axis is the part)
    assert rk.known_name("e2e (1/2)", {"e2e": "ORCH-2139"}) == "e2e"
    assert rk.known_name("e2e (ubuntu-latest)", {"e2e": "ORCH-2139"}) is None
    assert rk.known_name("e2e-smoke (1/2)", {"e2e": "ORCH-2139"}) is None
    red = {"name": "workspace / test (windows-latest, 2/6)", "status": "COMPLETED", "conclusion": "FAILURE"}
    green = {"name": "workspace / test (ubuntu-latest, 1/2)", "status": "COMPLETED", "conclusion": "SUCCESS"}
    assert rk.checks_green([red, green], frozenset(known)) == "green"
    assert rk.failed_checks([red, green], frozenset(known)) == []
    assert rk.checks_green([red, green]) == "red"


# ---- ORCH-314: develop's push runs are never cancelled; releases are cut only from the last green commit
G1, G2 = "a" * 40, "b" * 40


def world(tmp_path, **sim):
    sim.setdefault("heads", {"develop": DEV, "main": MAIN, "unreleased": UN3})
    return rk.World(None, cfg(tmp_path), json.loads(json.dumps(sim)), known=KNOWN)


def test_green_develop_skips_a_newer_red_or_running_commit(tmp_path):
    runs = [
        run(DEV, "push", status="in_progress", conclusion=None, at="2026-11-17T03:00:00Z", rid=3),
        run(G2, "push", conclusion="failure", at="2026-11-17T02:00:00Z", rid=2),
        run(G1, "push", at="2026-11-17T01:00:00Z", rid=1),
    ]
    jobs = {
        "3": [job("workspace / test (macos-latest)", None, "in_progress")],
        "2": [job("workspace / test (macos-latest)", "failure")],
        "1": CI_JOBS,
    }
    assert world(tmp_path, runs={"ci.yml": runs}, jobs=jobs).green_develop() == G1


def test_green_develop_is_none_when_nothing_finished_green(tmp_path):
    runs = [run(G1, "push", conclusion="cancelled", rid=1)]
    assert (
        world(
            tmp_path, runs={"ci.yml": runs}, jobs={"1": [job("mobile / test", "cancelled")]}
        ).green_develop()
        is None
    )


def _replaced(*names):
    return [{**job(n, "cancelled"), "steps": []} for n in names]


def _two_pushes(tmp_path, older, newer=None):
    """The push run of G1 with the jobs `older`, and after it one of G2."""
    runs = [run(G1, "push", conclusion="cancelled", at="2026-11-17T01:00:00Z", rid=1)]
    jobs = {"1": older}
    if newer is not None:
        runs.insert(0, run(G2, "push", at="2026-11-17T02:00:00Z", rid=2))
        jobs["2"] = newer
    return world(tmp_path, runs={"ci.yml": runs}, jobs=jobs)


@pytest.mark.parametrize(
    "names", [("mobile / build",), ("mobile",), ("mobile / test (1/2)", "mobile / test (2/2)")]
)
def test_a_replaced_phone_suite_is_neither_red_nor_green(tmp_path, names):
    older = [job("brand"), job("gate"), *_replaced(*names)]
    w = _two_pushes(tmp_path, older, newer=[job("brand")])
    assert rk.run_state(w, "ci.yml", G1, None, ("push",), {})[0] == "none"
    # green_develop takes the newer commit; with that one red, never the untested older one
    assert w.green_develop() == G2
    assert _two_pushes(tmp_path, older, newer=[job("brand", "failure")]).green_develop() is None


@pytest.mark.parametrize(
    "older",
    [
        [job("brand", "failure"), *_replaced("mobile / build")],  # something else is red
        [{**job("mobile / test (1/2)", "cancelled"), "steps": [{"name": "Set up job"}]}],  # it had started
        [job("mobile / test (1/2)", "failure"), *_replaced("mobile / test (2/2)")],
        [job("mobile / test", "cancelled")],  # no step list: not known
        _replaced("relay / test"),  # only the phone suite is ever replaced
    ],
)
def test_any_other_cancelled_or_failed_job_stays_red(tmp_path, older):
    w = _two_pushes(tmp_path, older, newer=[job("brand")])
    assert rk.run_state(w, "ci.yml", G1, None, ("push",), {})[0] == "red"


def test_the_newest_push_replaced_by_a_late_older_one_is_not_red_either(tmp_path):
    w = _two_pushes(tmp_path, _replaced("mobile / build"))
    assert rk.run_state(w, "ci.yml", G1, None, ("push",), {})[0] == "none"


def test_a_hand_started_run_is_never_taken_for_replaced(tmp_path):
    runs = [run(G1, "workflow_dispatch", conclusion="cancelled", rid=1)]
    w = world(tmp_path, runs={"ci.yml": runs}, jobs={"1": _replaced("mobile / build")})
    assert rk.run_state(w, "ci.yml", G1, None, ("workflow_dispatch",), {})[0] == "red"


def test_a_replaced_phone_suite_runs_nothing_again_and_opens_no_ticket(tmp_path):
    # the newest finished push run is the replaced one: G1's phone suite still runs, DEV's waits behind it
    runs = [
        run(DEV, "push", status="in_progress", conclusion=None, at="2026-11-17T03:00:00Z", rid=3),
        run(G2, "push", conclusion="cancelled", at="2026-11-17T02:00:00Z", rid=2),
        run(G1, "push", at="2026-11-17T01:00:00Z", rid=1),
    ]
    jobs = {
        "3": [job("mobile / build", None, "queued")],
        "2": [job("brand"), *_replaced("mobile / build")],
        "1": CI_JOBS,
    }
    st: dict = {}
    w = world(tmp_path, runs={"ci.yml": runs}, jobs=jobs)
    assert rk.develop_red(w, st, "ORCH-79") == [] and w.did == []


def test_green_develop_ignores_known_red_and_the_rollup(tmp_path):
    runs = [run(G1, "push", conclusion="failure", rid=1)]
    jobs = {"1": [job(WIN_FULL, "failure"), job("gate", "failure"), job("mobile / test")]}
    assert world(tmp_path, runs={"ci.yml": runs}, jobs=jobs).green_develop() == G1


def test_nothing_is_cut_while_no_develop_commit_is_green(tmp_path):
    out = go(tmp_path, heads={"develop": DEV, "green": None, "main": MAIN, "unreleased": []})
    assert out["did"] == [] and "no develop commit is fully green" in out["lines"][0]


def test_a_release_is_cut_from_the_green_commit_not_the_head(tmp_path):
    heads = {"develop": DEV, "green": G1, "main": MAIN, "unreleased": UN3}
    out = go(tmp_path, heads=heads, runs={"ci.yml": [run(G1, "schedule")], "e2e.yml": [run(G1, "schedule")]})
    assert out["state"]["release"]["sha"] == G1 and out["state"]["release"]["phase"] == "gate"
    assert not any(r["sha"] == DEV for r in [out["state"]["release"]])


def test_the_full_signal_is_started_on_the_green_commit(tmp_path):
    """#1508 (ORCH-1475): the runs are dispatched on a branch at the green commit, never on develop's head."""
    st: dict = {}
    w = world(tmp_path, heads={"develop": DEV, "green": G1, "main": MAIN, "unreleased": UN3}, last_release=30)
    rk.pass_once(w, st, "ORCH-79", None)
    br = "release-test/31-" + G1[:8]
    assert st["release"]["sha"] == G1 and st["release"]["phase"] == "testing"
    assert st["release"]["test_branch"] == br and w.did[0] == f"test-branch:{br}"
    assert w.dispatched == [("ci.yml", br), ("e2e.yml", br)]  # not ("ci.yml", "develop")


def test_a_release_goes_through_when_develop_moved_on_after_the_pick(tmp_path, monkeypatch):
    """Release 42 on 22 Nov: picked the green commit, develop moved on, the keeper waited 4 h for runs on the
    pick that were never started. Now the dispatched runs are on the pick's test branch: they are found, the
    release is cut from the pick, a run on develop's newer head does not count, and the test branch goes."""
    at(monkeypatch, "2026-11-17T00:30:00+00:00")
    pick = {"develop": DEV, "green": G1, "main": MAIN, "unreleased": UN3}
    first = go(tmp_path, heads=pick)
    br = first["state"]["release"]["test_branch"]
    assert br == "release-test/31-" + G1[:8]
    at(monkeypatch, "2026-11-17T01:30:00+00:00")
    moved = {"develop": OLD, "green": G2, "main": MAIN, "unreleased": UN3}  # develop moved twice since
    on_pick = {**run(G1, "workflow_dispatch"), "headBranch": br}
    # someone else's run on develop's newer head
    on_head = {**run(OLD, "workflow_dispatch", "failure"), "headBranch": "develop"}
    out = go(
        tmp_path,
        heads=moved,
        state=first["state"],
        runs={"ci.yml": [on_head, on_pick], "e2e.yml": [on_head, on_pick]},
    )
    assert [d.split(":")[0] for d in out["did"]] == ["drop-test-branch", "cut"]
    assert out["did"][0] == f"drop-test-branch:{br}"
    rel = out["state"]["release"]
    assert rel["phase"] == "gate" and rel["sha"] == G1 and "test_branch" not in rel


def test_a_run_on_the_pick_but_on_develop_does_not_count(tmp_path, monkeypatch):
    """Only the runs on the release's own test branch are the ones it started."""
    at(monkeypatch, "2026-11-17T01:00:00+00:00")
    rel = in_testing(sha=G1, test_branch="release-test/31-" + G1[:8])
    other = {**run(G1, "workflow_dispatch"), "headBranch": "develop"}
    out = go(tmp_path, state={"release": rel}, runs={"ci.yml": [other], "e2e.yml": [other]})
    assert out["did"] == [] and "ci none, e2e none" in out["lines"][0]


def test_red_and_timed_out_tests_drop_the_test_branch(tmp_path, monkeypatch):
    br = "release-test/31-" + DEV[:8]
    at(monkeypatch, "2026-11-17T01:00:00+00:00")
    red_run = {**run(DEV, "workflow_dispatch", "failure"), "headBranch": br}
    out = go(
        tmp_path, state={"release": in_testing(test_branch=br)}, runs={"ci.yml": [red_run], "e2e.yml": []}
    )
    assert f"drop-test-branch:{br}" in out["did"] and out["state"]["release"] is None
    at(monkeypatch, "2026-11-17T05:00:00+00:00")
    out = go(tmp_path, state={"release": in_testing(test_branch=br)})
    assert out["did"] == [f"drop-test-branch:{br}"] and "did not finish" in out["lines"][0]


def test_the_test_branch_is_pushed_at_the_pick_and_the_runs_go_there(tmp_path):
    """The real commands: a plain push of the pick to a new branch (never a force push), then
    `gh workflow run --ref <that branch>`, and the run list read on that branch."""
    w = rk.World(None, cfg(tmp_path), None, known=KNOWN)
    w.bot_ok = lambda: None
    calls = []
    w._run = lambda argv, **k: calls.append(argv) or subprocess.CompletedProcess(argv, 0, "[]", "")
    br = w.test_branch(42, G1)
    w.dispatch("ci.yml", ["-f", "windows=true"], br)
    w.runs("ci.yml", "workflow_dispatch", br)
    w.drop_test_branch(br)
    assert br == "release-test/42-" + G1[:8]
    push, disp, lst, drop = calls
    assert push[-3:] == ["-q", "origin", f"{G1}:refs/heads/{br}"] and not any(a.startswith("+") for a in push)
    assert disp[disp.index("--ref") + 1] == br and disp[-2:] == ["-f", "windows=true"]
    assert lst[lst.index("--branch") + 1] == br
    assert drop[-3:] == ["origin", "--delete", br]
    w.drop_test_branch("develop")  # never anything but a test branch
    assert len(calls) == 4


def test_a_test_branch_that_cannot_be_pushed_starts_nothing(tmp_path):
    w = world(tmp_path, heads={"develop": DEV, "green": G1, "main": MAIN, "unreleased": UN3}, last_release=30)

    def refuse(n, sha):
        raise rk.Refused("push refused")

    w.test_branch = refuse
    st: dict = {}
    lines = rk.pass_once(w, st, "ORCH-79", None)
    assert w.dispatched == [] and st.get("release") is None and "could not make the test branch" in lines[-1]


def test_a_refused_dispatch_drops_the_test_branch(tmp_path):
    """Codex review: a branch pushed for a dispatch that then failed belongs to no release; it is deleted."""
    w = world(tmp_path, heads={"develop": DEV, "green": G1, "main": MAIN, "unreleased": UN3}, last_release=30)

    def refuse(wf, extra, ref="develop"):
        raise rk.Refused("dispatch e2e.yml: HTTP 500")

    w.dispatch = refuse
    st: dict = {}
    with pytest.raises(rk.Refused):
        rk.pass_once(w, st, "ORCH-79", None)
    br = "release-test/31-" + G1[:8]
    assert w.did == [f"test-branch:{br}", f"drop-test-branch:{br}"] and st.get("release") is None


def test_a_test_branch_that_could_not_be_deleted_is_tried_again(tmp_path, monkeypatch):
    br = "release-test/31-" + DEV[:8]
    at(monkeypatch, "2026-11-17T05:00:00+00:00")  # the 4 h timeout ends testing
    w = world(tmp_path, last_release=30)
    real_act = w.act

    def act(what, fn=None):
        if what.startswith("drop-test-branch:"):
            w.did.append(what)
            raise rk.Refused("network down")
        return real_act(what, fn)

    w.act = act
    st = {"release": in_testing(test_branch=br)}
    rk.pass_once(w, st, "ORCH-79", None)
    assert st["test_branches_left"] == [br]
    w2 = world(tmp_path, last_release=30, last_release_at=rk.now().isoformat())  # works again; nothing to cut
    rk.pass_once(w2, st, "ORCH-79", None)
    assert w2.did[0] == f"drop-test-branch:{br}" and "test_branches_left" not in st


def test_ci_never_cancels_a_develop_push_run():
    import re
    from pathlib import Path

    ci = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text()
    cancel = re.search(r"cancel-in-progress: (.+)", ci).group(1)
    group = re.search(r"group: (ci-.+)", ci).group(1)
    assert "github.ref != 'refs/heads/develop'" in cancel  # develop pushes are never cancelled ...
    assert "format('develop-{0}', github.sha)" in group  # ... and never replaced by a newer pending run


# macOS and Windows run only on develop, not in the merge queue (ORCH-315): a red develop run opens the
# red-develop ticket by itself, once per commit.
def test_red_develop_push_run_opens_the_red_develop_ticket_once(tmp_path, capsys):
    runs = {"ci.yml": [run(DEV, "push", "failure", rid=7, attempt=2)], "e2e.yml": []}
    jobs = {
        "7": [
            job("workspace / test (macos-latest, 2/5)", "failure"),
            job("workspace / test (ubuntu-latest, 1/2)"),
        ]
    }
    out = go(tmp_path, capsys, runs=runs, jobs=jobs)
    assert "ticket:ci run is red on develop (dddddddd)" in out["did"]
    assert out["state"]["develop_red_sha"] == DEV
    again = go(tmp_path, capsys, state=out["state"], runs=runs, jobs=jobs)
    assert not any(d.startswith("ticket:") for d in again["did"])


# ORCH-6591: queue groups leave the short macOS check to develop, so a red one there must be seen and must
# hold the release, and a commit whose Mac check still waits for a machine is no release candidate yet.
def test_a_red_mac_smoke_on_develop_opens_the_ticket_and_stops_the_release(tmp_path, capsys):
    mac = "cli-smoke / smoke (macos-15)"
    runs = {"ci.yml": [run(DEV, "push", "failure", rid=7, attempt=2)], "e2e.yml": []}
    red = {"7": [*CI_JOBS, job(mac, "failure"), job("gate", "failure")]}
    assert "ticket:ci run is red on develop (dddddddd)" in go(tmp_path, capsys, runs=runs, jobs=red)["did"]
    assert world(tmp_path, runs=runs, jobs=red).green_develop() is None
    waits = {"7": [*CI_JOBS, job(mac, None, "queued")]}
    assert world(tmp_path, runs=runs, jobs=waits).green_develop() is None
    passed = {"7": [*CI_JOBS, job(mac)]}
    assert world(tmp_path, runs=runs, jobs=passed).green_develop() == DEV


def test_red_develop_with_an_open_ticket_makes_no_second(tmp_path, capsys):
    runs = {"ci.yml": [run(DEV, "schedule", "failure")], "e2e.yml": []}
    open_t = [
        {
            "id": "t_1",
            "key": "ORCH-393",
            "status": "open",
            "title": "ci run is red on develop (release 34 blocked)",
        }
    ]
    out = go(tmp_path, capsys, runs=runs, tickets=open_t)
    assert not any(d.startswith("ticket:") for d in out["did"])


def test_a_running_newer_develop_run_is_skipped_and_green_opens_nothing(tmp_path, capsys):
    newer = run("n" * 40, "push", "", status="in_progress", at="2026-11-17T02:00:00Z")
    runs = {"ci.yml": [newer, run(DEV, "push")], "e2e.yml": []}
    out = go(tmp_path, capsys, runs=runs)
    assert not any(d.startswith("ticket:") for d in out["did"])
    assert "develop_red_sha" not in out["state"]


def test_known_red_windows_on_develop_opens_nothing(tmp_path, capsys):
    runs = {"ci.yml": [run(DEV, "push", "failure", rid=8)], "e2e.yml": []}
    jobs = {
        "8": [
            job("workspace / test (windows-latest, 3/10)", "failure"),
            job("workspace / test (macos-latest, 1/5)"),
        ]
    }
    out = go(tmp_path, capsys, runs=runs, jobs=jobs)
    assert not any(d.startswith("ticket:") for d in out["did"])


def test_the_limit_setting_is_set_by_a_person_only(proj, run_cli):
    key = "github.security_reviews_per_day"
    assert run_cli("config", "set", key, "30", "--by", "agent:claude")[0] == 2
    assert run_cli("config", "set", key, "lots", "--by", "human:t")[0] == 2
    assert run_cli("config", "set", key, "30", "--by", "human:t")[0] == 0
    assert rk.Cfg(proj).security_limit == "30" and rk.secreview.limit(rk.Cfg(proj).security_limit) == 30
    code, out, _ = run_cli("config", "get", key)
    assert code == 0 and "30" in out


# ---- release proof (ORCH-456): a red check needs a named, recorded exception; every release runs its walks

WALKS = "install=release-walk,services,clickthrough"
MAC = "workspace / test (macos-latest)"
EXC = {MAC: {"ticket": "ORCH-454", "until": "2099-01-01", "why": "tmux missing on the runner"}}


def go_walks(tmp_path, walks=WALKS, **sim):
    sim.setdefault("heads", {"develop": DEV, "main": MAIN, "unreleased": UN3})
    sim.setdefault("last_release", 30)
    st = json.loads(json.dumps(sim.pop("state", {})))
    w = rk.World(None, cfg(tmp_path, walks=walks), json.loads(json.dumps(sim)), known=KNOWN)
    lines = rk.pass_once(w, st, "ORCH-79", None)
    return json.loads(json.dumps({"state": st, "did": w.did, "lines": lines}, default=str))


def red_mac():
    return [
        {"name": "workspace / test (ubuntu-latest)", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"name": MAC, "status": "COMPLETED", "conclusion": "FAILURE"},
        {"name": "gate", "status": "COMPLETED", "conclusion": "FAILURE"},
    ]


def test_a_red_check_with_a_recorded_exception_gets_the_card_and_is_named(tmp_path, capsys):
    out = go(
        tmp_path,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=red_mac()),
        exceptions=EXC,
    )
    assert out["did"] == ["card:release 31", "tend-releases"]
    assert out["state"]["release"]["known_red"] == [f"{MAC} (ORCH-454, until 2099-01-01)"]


def test_a_red_check_without_an_exception_gets_no_card_and_says_how_to_record_one(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        rk.World,
        "new_ticket",
        lambda self, parent, title, note, dw, priority="high", over_limit=False: (
            seen.update(title=title, note=note) or "t_sim"
        ),
    )
    out = go(tmp_path, state={"release": gate()}, open_release={"number": 9031}, prs=pr(checks=red_mac()))
    assert "card:release 31" not in out["did"]
    assert seen["title"].startswith("Release 31 checks are red") and "release-exception" in seen["note"]


def test_an_expired_exception_no_longer_lets_the_check_through(tmp_path):
    old = {MAC: {**EXC[MAC], "until": "2020-01-01"}}
    out = go(
        tmp_path,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=red_mac()),
        exceptions=old,
    )
    assert out["did"] == [f"ticket:Release 31 checks are red: {MAC}"]


def test_a_known_red_flag_wins_over_an_ended_exception_for_the_same_job(tmp_path):
    """ORCH-2399 (release 52): `mobile / test` had an exception that ended on 25 Nov; the --known-red flag for
    the same job lost against it, so the pass judged ci red, reset the release and set skip_sha."""
    old = {MAC: {**EXC[MAC], "until": "2020-01-01"}}
    w = rk.World(None, cfg(tmp_path), {"exceptions": old, "known_red": {MAC: "ORCH-900"}}, known=KNOWN)
    assert w.known_red() == {MAC: "ORCH-900"}
    done = [
        {"id": "t_454", "key": "ORCH-454", "status": "done"}
    ]  # the exception's ticket is done, the flag's not
    w = rk.World(
        None, cfg(tmp_path), {"exceptions": EXC, "known_red": {MAC: "ORCH-900"}, "tickets": done}, known=KNOWN
    )
    assert w.known_red() == {MAC: "ORCH-900"}
    # an exception that still holds keeps its place (it says until when); with no flag an ended one is gone
    w = rk.World(None, cfg(tmp_path), {"exceptions": EXC, "known_red": {MAC: "ORCH-900"}}, known=KNOWN)
    assert w.known_red() == {MAC: "ORCH-454, until 2099-01-01"}
    w = rk.World(None, cfg(tmp_path), {"exceptions": old, "known_red": {}}, known=KNOWN)
    assert w.known_red() == {}
    out = go(
        tmp_path,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=red_mac()),
        exceptions=old,
        known_red={MAC: "ORCH-900"},
    )
    assert out["did"] == ["card:release 31", "tend-releases"]
    assert out["state"]["release"]["known_red"] == [f"{MAC} (ORCH-900)"]


def test_an_exception_ends_when_its_ticket_is_done(tmp_path):
    done = [{"id": "t_454", "key": "ORCH-454", "status": "done", "title": "tmux on macOS runners"}]
    out = go(
        tmp_path,
        state={"release": gate()},
        open_release={"number": 9031},
        prs=pr(checks=red_mac()),
        exceptions=EXC,
        tickets=done,
    )
    assert out["did"] == [f"ticket:Release 31 checks are red: {MAC}"]


def test_a_cut_release_starts_every_walk_and_waits_for_them(tmp_path):
    out = go_walks(
        tmp_path,
        state={"release": gate(url="https://github.com/x/y/pull/9031")},
        open_release={"number": 9031},
        prs=pr(),
    )
    assert out["did"] == [
        "ticket:Release 31: install walk",
        "ticket:Release 31: services walk",
        "ticket:Release 31: clickthrough walk",
    ]
    assert set(out["state"]["release"]["walks"]) == {"install", "services", "clickthrough"}
    assert "waits for the walks" in out["lines"][-1] and out["state"]["release"]["phase"] == "gate"
    again = go_walks(tmp_path, state=out["state"], open_release={"number": 9031}, prs=pr())
    assert again["did"] == []  # no second ticket per walk


def started(at="2026-11-18T10:00:00+00:00"):
    return {
        k: {"ticket": f"ORCH-{i}", "at": at} for i, k in enumerate(("install", "services", "clickthrough"), 1)
    }


def result(verdict="pass", commit=DEV[:12], line="walked it"):
    return {
        "verdict": verdict,
        "line": line,
        "commit": commit,
        "at": "2026-11-18T11:00:00+00:00",
        "by": "agent:x",
    }


def test_every_walk_passed_puts_the_card(tmp_path):
    res = {"31": {k: result() for k in ("install", "services", "clickthrough")}}
    out = go_walks(
        tmp_path,
        state={"release": gate(walks=started())},
        open_release={"number": 9031},
        prs=pr(),
        walk_results=res,
    )
    assert out["did"] == ["card:release 31", "tend-releases"]


def test_one_walk_missing_still_waits(tmp_path):
    res = {"31": {k: result() for k in ("install", "services")}}
    out = go_walks(
        tmp_path,
        state={"release": gate(walks=started())},
        open_release={"number": 9031},
        prs=pr(),
        walk_results=res,
    )
    assert out["did"] == [] and "clickthrough (ORCH-3)" in out["lines"][-1]


def test_a_result_from_an_earlier_cut_does_not_count(tmp_path):
    res = {"31": {k: result(commit="e" * 12) for k in ("install", "services", "clickthrough")}}
    out = go_walks(
        tmp_path,
        state={"release": gate(walks=started())},
        open_release={"number": 9031},
        prs=pr(),
        walk_results=res,
    )
    assert out["did"] == [] and "waits for the walks" in out["lines"][-1]


def test_a_failed_walk_opens_one_red_ticket(tmp_path):
    res = {"31": {"install": result("fail", line="Factory refuses every order"), "services": result()}}
    out = go_walks(
        tmp_path,
        state={"release": gate(walks=started())},
        open_release={"number": 9031},
        prs=pr(),
        walk_results=res,
    )
    assert out["did"] == ["ticket:Release 31 walks failed: install (ORCH-1): Factory refuses every order"]


def test_a_walk_ticket_finished_without_a_result_says_how_to_record_it(tmp_path):
    rows = [{"id": "t_3", "key": "ORCH-3", "status": "done", "title": "Release 31: clickthrough walk"}]
    res = {"31": {k: result() for k in ("install", "services")}}
    out = go_walks(
        tmp_path,
        state={"release": gate(walks=started())},
        open_release={"number": 9031},
        prs=pr(),
        walk_results=res,
        tickets=rows,
    )
    assert (
        "finished without a result" in out["lines"][-1] and "release-walk 31 clickthrough" in out["lines"][-1]
    )


# #2722: a dropped release's walk tickets stayed open and were asked for more work hours later
DROPS = ["drop-walk:install ORCH-1", "drop-walk:services ORCH-2", "drop-walk:clickthrough ORCH-3"]


def test_a_recut_release_ends_its_walk_tickets(tmp_path):
    bad = [{"name": "macos", "status": "COMPLETED", "conclusion": "FAILURE"}, ROLLUP_DONE]
    out = go_walks(
        tmp_path,
        state={"release": gate(walks=started())},
        open_release={"number": 9031},
        prs=pr(checks=bad),
        heads={"develop": "e" * 40, "main": MAIN, "unreleased": UN3},
    )
    assert out["did"] == ["close:release 31 PR 9031", *DROPS] and out["state"]["release"] is None


def test_a_release_closed_by_someone_ends_its_walk_tickets(tmp_path):
    out = go_walks(tmp_path, state={"release": gate(walks=started())}, open_release=None, prs=pr("CLOSED"))
    assert [d for d in out["did"] if d.startswith("drop-walk")] == DROPS
    assert "release 31: the install walk (ORCH-1) ended with the release" in out["lines"]


def test_dropping_a_walk_leaves_a_finished_walk_ticket_alone(tmp_path, monkeypatch):
    from orch import tickets

    done = {"ORCH-1": "done", "ORCH-2": "working"}
    calls = []
    monkeypatch.setattr(tickets, "resolve", lambda root, ref: ref)
    monkeypatch.setattr(tickets, "load", lambda root, ref: {"status": done[ref]})
    monkeypatch.setattr(tickets, "log", lambda root, ref, text, by: calls.append(("log", ref)))
    monkeypatch.setattr(tickets, "set_status", lambda root, ref, s, by: calls.append((s, ref)))
    w = rk.World(tmp_path, cfg(tmp_path))
    walks = {"install": {"ticket": "ORCH-1"}, "services": {"ticket": "ORCH-2"}, "x": {"ticket": "not opened"}}
    rk.drop_walks(w, {"n": 31, "walks": walks}, "its pull request was closed")
    assert calls == [("log", "ORCH-2"), ("dropped", "ORCH-2")]


def test_a_release_merged_red_before_its_card_is_noted_as_without_proof(tmp_path):
    out = go_walks(
        tmp_path,
        state={"release": gate(walks=started())},
        open_release=None,
        prs=pr("MERGED", checks=red_mac()),
    )
    note = next(d for d in out["did"] if d.startswith("note:"))
    assert "reached main without" in note
    assert (
        "WITHOUT PROOF" in out["lines"][-1]
        and MAC in out["lines"][-1]
        and "walks without a pass" in out["lines"][-1]
    )


def test_a_release_merged_from_its_card_has_no_proof_line(tmp_path):
    out = go_walks(
        tmp_path, state={"release": gate(phase="card", walks=started())}, open_release=None, prs=pr("MERGED")
    )
    assert "WITHOUT PROOF" not in out["lines"][-1]


def test_exception_command_is_a_persons_and_dated(proj, run_cli, new_ticket, monkeypatch):
    tid = new_ticket("macOS runners lack tmux")
    code, out, _ = run_cli("github", "release-exception")
    assert code == 0 and "No exception recorded" in out
    args = ("github", "release-exception", MAC, "--ticket", tid, "--until", "2099-01-01")
    assert run_cli(*args, "--by", "agent:claude")[0] == 2
    assert run_cli("github", "release-exception", MAC, "--ticket", tid, "--by", "human:t")[0] == 2  # no date
    assert (
        run_cli(
            "github", "release-exception", MAC, "--ticket", tid, "--until", "2020-01-01", "--by", "human:t"
        )[0]
        == 2
    )
    code, out, _ = run_cli(*args, "--why", "tmux missing", "--by", "human:t")
    assert code == 0 and "until 2099-01-01" in out
    saved = json.loads((proj / ".orch" / "run" / "release-exceptions.json").read_text())
    assert saved[MAC]["until"] == "2099-01-01" and saved[MAC]["by"] == "human:t"
    code, out, _ = run_cli("github", "release-exception")
    assert MAC in out and "tmux missing" in out
    assert run_cli("github", "release-exception", MAC, "--ticket", "off", "--by", "human:t")[0] == 0
    assert rk.list_exceptions(proj) == {}


def test_walk_command_records_only_a_named_walk(proj, run_cli):
    assert (
        run_cli("config", "set", "github.release_walks", "install=release-walk;rm", "--by", "human:t")[0] == 2
    )
    assert run_cli("config", "set", "github.release_walks", WALKS, "--by", "human:t")[0] == 0
    assert run_cli("config", "set", "github.release_walks", WALKS, "--by", "agent:claude")[0] == 2
    assert run_cli("github", "release-walk", "31", "nope", "pass", "x", "--commit", DEV[:12])[0] == 2
    assert run_cli("github", "release-walk", "31", "services", "pass", "x", "--commit", "nope")[0] == 2
    code, out, _ = run_cli(
        "github",
        "release-walk",
        "31",
        "services",
        "fail",
        "watcher left",
        "--commit",
        DEV[:12],
        "--by",
        "agent:x",
    )
    assert code == 0 and "FAILED" in out
    saved = json.loads((proj / ".orch" / "run" / "release-walks.json").read_text())
    assert saved["31"]["services"]["verdict"] == "fail" and saved["31"]["services"]["commit"] == DEV[:12]
    assert rk.walks(WALKS) == [("install", "release-walk"), ("services", None), ("clickthrough", None)]


def test_with_a_walk_script_the_cut_opens_the_walks_and_runs_one_script(tmp_path):
    """ORCH-3321: no helper per walk; the keeper runs the walk script for one walk at a time."""
    st = {"release": gate(url="https://github.com/x/y/pull/9031")}
    sim = {"heads": {"develop": DEV, "main": MAIN, "unreleased": UN3}, "last_release": 30}
    w = rk.World(
        None,
        cfg(tmp_path, walks=WALKS, walk_call="/bin/walk {out}"),
        {**sim, "open_release": {"number": 9031}, "prs": pr()},
        known=KNOWN,
    )
    lines = rk.pass_once(w, st, "ORCH-79", None)
    walks = st["release"]["walks"]
    assert [d for d in w.did if d.startswith("walk-call")] == ["walk-call:install t_sim"]
    assert [walks[k]["call"] for k in ("install", "services", "clickthrough")] == [
        "started",
        "waiting",
        "waiting",
    ]
    assert any("runs as a script" in ln for ln in lines) and "waits for the walks" in lines[-1]


def test_walks_start_at_the_cut_with_the_commit_in_the_note(tmp_path, monkeypatch):
    notes = []
    monkeypatch.setattr(
        rk.World,
        "new_ticket",
        lambda self, parent, title, note, dw, priority="high", over_limit=False, **kw: (
            notes.append((title, note, kw)) or "t_sim"
        ),
    )
    out = go_walks(
        tmp_path,
        state={"release": in_testing()},
        runs={"ci.yml": [run(DEV, "workflow_dispatch")], "e2e.yml": [run(DEV, "workflow_dispatch")]},
    )
    assert out["state"]["release"]["phase"] == "gate" and len(out["state"]["release"]["walks"]) == 3
    assert [t for t, _, _ in notes] == [
        f"Release 31: {k} walk" for k in ("install", "services", "clickthrough")
    ]
    assert f"--commit {DEV[:12]}" in notes[0][1] and "Use the skill release-walk." in notes[0][1]
    # ORCH-3320: a walk is orch's own routine ticket (Sonnet first); without a walk script its helper starts
    assert all(kw == {"start": True, "small": True} for _, _, kw in notes)


# ---- a refused cut: the line it stopped at, one card, nothing left behind (ORCH-1000)


def _cut_git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def real_clone(tmp_path, monkeypatch):
    for k, v in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_NOSYSTEM": "1",
    }.items():
        monkeypatch.setenv(k, v)
    origin, clone = tmp_path / "origin.git", tmp_path / "clone"
    _cut_git("init", "-q", "--bare", "-b", "main", str(origin))
    _cut_git("clone", "-q", str(origin), str(clone))
    (clone / "a.txt").write_text("a\n")
    _cut_git("add", "a.txt", cwd=clone)
    _cut_git("commit", "-q", "-m", "first", cwd=clone)
    _cut_git("push", "-q", "origin", "HEAD:main", cwd=clone)
    (clone / "a.txt").write_text("b\n")
    _cut_git("commit", "-q", "-am", "work", cwd=clone)
    _cut_git("push", "-q", "origin", "HEAD:develop", cwd=clone)
    _cut_git("fetch", "-q", "origin", cwd=clone)
    sha = _cut_git("rev-parse", "origin/develop", cwd=clone)
    c = cfg(tmp_path, clone=str(clone), worktrees=str(tmp_path / "wts"), repo="o/r")
    w = rk.World(None, c)
    monkeypatch.setattr(rk.World, "bot_ok", lambda self: None)
    return w, clone, sha, tmp_path / "wts" / "release-35"


def test_a_cut_stopped_by_the_secret_check_names_the_line_masked_and_leaves_nothing(real_clone):
    w, clone, sha, wt = real_clone
    body = (
        "Release 35\n\nWhat goes to main:\n- ORCH-447 a test count before pass: is no password label (#1481)"
    )
    with pytest.raises(Refused) as e:
        w.cut(35, sha, body)
    msg = str(e.value)
    assert msg.startswith("line 4 of the release text looks like it holds a password or secret value: ")
    assert "ORCH-447" in msg and "is no password" not in msg  # the value is hidden, the ticket shows
    assert w.secret_hit["line"] == 4
    assert not wt.exists()
    assert _cut_git("branch", "--list", "release/*", cwd=clone) == ""
    assert "release/" not in _cut_git("ls-remote", "--heads", "origin", cwd=clone)
    with pytest.raises(Refused) as again:  # the next pass shows the same real cause, not "exists already"
        w.cut(35, sha, body)
    assert "exists already" not in str(again.value) and "line 4" in str(again.value)


def test_a_cut_refused_after_its_push_removes_the_pushed_branch_too(real_clone, monkeypatch):
    w, clone, sha, wt = real_clone
    real_run = rk.World._run

    def fake(self, argv, cwd=None, timeout=120):
        if argv[:3] == [self.gh, "pr", "create"]:
            return subprocess.CompletedProcess(argv, 1, "", "GraphQL: no")
        return real_run(self, argv, cwd=cwd, timeout=timeout)

    monkeypatch.setattr(rk.World, "_run", fake)
    with pytest.raises(Refused, match="pr create"):
        w.cut(35, sha, "Release 35\n- plain work (#1)")
    assert not wt.exists()
    assert _cut_git("branch", "--list", "release/*", cwd=clone) == ""
    assert "release/" not in _cut_git("ls-remote", "--heads", "origin", cwd=clone)


def test_a_leftover_folder_is_not_removed_by_the_cut(real_clone):
    w, clone, sha, wt = real_clone
    wt.mkdir(parents=True)
    (wt / "keep.txt").write_text("someone's\n")
    with pytest.raises(Refused, match="exists already"):
        w.cut(35, sha, "Release 35")
    assert (wt / "keep.txt").exists()


def _leftover(clone, sha, wt, br="release/part35-0101"):
    _cut_git("worktree", "add", "-q", str(wt), "-b", br, sha, cwd=clone)  # a cut stopped before its undo
    return br


def _no_pr(monkeypatch):
    real_run = rk.World._run

    def fake(self, argv, cwd=None, timeout=120):
        if argv[:3] == [self.gh, "pr", "create"]:
            return subprocess.CompletedProcess(argv, 1, "", "GraphQL: no")
        return real_run(self, argv, cwd=cwd, timeout=timeout)

    monkeypatch.setattr(rk.World, "_run", fake)


def test_a_clean_worktree_an_earlier_cut_left_behind_is_removed_and_the_cut_goes_on(real_clone, monkeypatch):
    # #1998: an interrupted pass left release-35 behind and every later cut stopped at "exists already"
    w, clone, sha, wt = real_clone
    old = _leftover(clone, sha, wt)
    _no_pr(monkeypatch)
    with pytest.raises(Refused, match="pr create"):  # it got as far as the pull request: past the folder
        w.cut(35, sha, "Release 35\n- plain work (#1)")
    assert old not in _cut_git("branch", "--list", "release/*", cwd=clone)


@pytest.mark.parametrize("why", ["changed", "pushed", "other"])
def test_a_leftover_worktree_with_work_on_github_or_of_another_release_stays(real_clone, why):
    w, clone, sha, wt = real_clone
    br = _leftover(clone, sha, wt, "release/part34-0101" if why == "other" else "release/part35-0101")
    if why == "changed":
        (wt / "note.txt").write_text("a person's work\n")
    if why == "pushed":
        _cut_git("push", "-q", "origin", f"{br}:{br}", cwd=wt)
    with pytest.raises(Refused, match="exists already"):
        w.cut(35, sha, "Release 35")
    assert wt.exists() and br in _cut_git("branch", "--list", "release/*", cwd=clone)


def _half_made(clone, sha, wt, br="release/part35-0101"):
    """What a stopped `git worktree add` leaves: locked "initializing", no index, only some files."""
    _leftover(clone, sha, wt, br)
    admin = clone / ".git" / "worktrees" / wt.name
    (admin / "locked").write_text("initializing")
    (admin / "index").unlink()
    (admin / "index.lock").write_text("")
    return br


@pytest.mark.parametrize("state", ["whole", "missing", "cut off", "no folder"])
def test_a_half_made_locked_worktree_does_not_stop_the_next_cut(real_clone, monkeypatch, state):
    w, clone, sha, wt = real_clone
    old = _half_made(clone, sha, wt)
    if state == "missing":
        (wt / "a.txt").unlink()
    if state == "cut off":
        (wt / "a.txt").write_text("")
    if state == "no folder":
        shutil.rmtree(wt)
    _no_pr(monkeypatch)
    with pytest.raises(Refused, match="pr create"):  # past the folder
        w.cut(35, sha, "Release 35\n- plain work (#1)")
    assert not wt.exists()
    assert old not in _cut_git("branch", "--list", "release/*", cwd=clone)


@pytest.mark.parametrize("why", ["new file", "changed file", "own commit", "other lock"])
def test_a_locked_worktree_with_a_persons_work_or_another_lock_stays(real_clone, why):
    w, clone, sha, wt = real_clone
    br = _leftover(clone, sha, wt)
    if why == "own commit":
        (wt / "a.txt").write_text("mine\n")
        _cut_git("commit", "-q", "-am", "mine", cwd=wt)
    reason = "keep" if why == "other lock" else "initializing"
    _cut_git("worktree", "lock", "--reason", reason, str(wt), cwd=clone)
    if why == "new file":
        (wt / "note.txt").write_text("a person's work\n")
    if why == "changed file":
        (wt / "a.txt").write_text("a person's work\n")
    with pytest.raises(Refused, match="exists already"):
        w.cut(35, sha, "Release 35")
    assert wt.exists() and br in _cut_git("branch", "--list", "release/*", cwd=clone)


def test_a_worktree_add_that_runs_out_of_time_leaves_nothing_behind(real_clone, monkeypatch):
    w, clone, sha, wt = real_clone
    real_run = rk.World._run

    def fake(self, argv, cwd=None, timeout=120):
        if "add" in argv and "worktree" in argv:
            assert timeout == rk.releaseworktree.WORKTREE_ADD_SECS
            br = argv[argv.index("-b") + 1]
            _half_made(clone, sha, wt, br)
            raise subprocess.TimeoutExpired(argv, timeout)
        return real_run(self, argv, cwd=cwd, timeout=timeout)

    monkeypatch.setattr(rk.World, "_run", fake)
    with pytest.raises(subprocess.TimeoutExpired):
        w.cut(35, sha, "Release 35")
    assert not wt.exists() and _cut_git("branch", "--list", "release/*", cwd=clone) == ""


def test_a_revert_whose_worktree_add_runs_out_of_time_leaves_nothing_behind(real_clone, monkeypatch):
    w, clone, sha, wt = real_clone
    revert_wt = wt.parent / "revert-7"
    real_run = rk.World._run

    def fake(self, argv, cwd=None, timeout=120):
        if "add" in argv and "worktree" in argv:
            _half_made(clone, sha, revert_wt, argv[argv.index("-b") + 1])
            raise subprocess.TimeoutExpired(argv, timeout)
        return real_run(self, argv, cwd=cwd, timeout=timeout)

    monkeypatch.setattr(rk.World, "_run", fake)
    monkeypatch.setattr(rk.mergequeue, "Queue", lambda root: SimpleNamespace(provider=True))
    monkeypatch.setattr(rk.World, "secret_free", lambda self, text: True)
    monkeypatch.setattr(rk.World, "act", lambda self, what, go: go())
    with pytest.raises(subprocess.TimeoutExpired):
        w.revert(7, sha, "Revert #7", "body", "ORCH-1")
    assert not revert_wt.exists() and _cut_git("branch", "--list", "revert/*", cwd=clone) == ""


@pytest.mark.skipif(os.name == "nt", reason="a POSIX shell filter")
def test_a_stopped_worktree_add_stops_its_checkout_too(real_clone, monkeypatch, tmp_path):
    # the real thing: git's checkout is a child of `worktree add` and must not go on after the limit
    w, clone, _sha, wt = real_clone
    late = tmp_path / "late"
    (clone / ".gitattributes").write_text("a.txt filter=slow\n")
    _cut_git("add", ".gitattributes", cwd=clone)
    _cut_git("commit", "-q", "-m", "slow", cwd=clone)
    sha = _cut_git("rev-parse", "HEAD", cwd=clone)
    _cut_git("config", "filter.slow.smudge", f"sleep 4; touch '{late}'; cat", cwd=clone)
    monkeypatch.setattr(rk.releaseworktree, "WORKTREE_ADD_SECS", 2)
    with pytest.raises(subprocess.TimeoutExpired):
        w.cut(35, sha, "Release 35")
    time.sleep(4)
    assert not late.exists() and not wt.exists()
    assert _cut_git("branch", "--list", "release/*", cwd=clone) == ""


def test_the_same_cut_failure_twice_opens_one_top_ticket(tmp_path, monkeypatch):
    w = rk.World(None, cfg(tmp_path))
    opened, rows = [], []

    def cut(self, n, sha, body):
        raise Refused("something blocks the cut")

    def new(self, parent, title, note, done_when, **k):
        opened.append((parent, title))
        rows.append({"id": "t_red", "key": "ORCH-90", "title": title, "status": "working", "note": note})
        return "ORCH-90"

    monkeypatch.setattr(rk.World, "cut", cut)
    monkeypatch.setattr(rk.World, "tickets", lambda self: rows)
    monkeypatch.setattr(rk.World, "new_ticket", new)
    monkeypatch.setattr(rk.World, "note", lambda self, ref, text: None)
    st = {"release": {"n": 35, "sha": DEV, "unreleased": [], "phase": "cut"}}
    first = rk.cut_now(w, st, {"main": MAIN}, "ORCH-79")
    assert opened == [] and len(first) == 1  # one failure may be a blip: only the run log
    again = rk.cut_now(w, st, {"main": MAIN}, "ORCH-79")
    assert opened == [("ORCH-79", "Release 35 is not cut: something blocks the cut")]
    assert again[-1] == "red: opened top ticket ORCH-90 (Release 35 is not cut: something blocks the cut)"
    third = rk.cut_now(w, st, {"main": MAIN}, "ORCH-79")
    assert len(opened) == 1 and third[-1] == "red, ticket ORCH-90 is open"


def test_a_secret_stop_puts_one_card_per_line_on_the_role_ticket(tmp_path, monkeypatch):
    w = rk.World(None, cfg(tmp_path))
    asked = []
    hit = {
        "line": 4,
        "kind": "secret-value",
        "words": "a password or secret value",
        "shown": "- ORCH-447 x [hidden]",
    }

    def cut(self, n, sha, body):
        self.secret_hit = dict(hit)
        raise Refused("line 4 of the release text looks like it holds a password or secret value: x")

    monkeypatch.setattr(rk.World, "cut", cut)
    monkeypatch.setattr(rk.World, "tickets", lambda self: [])
    monkeypatch.setattr(
        rk.World, "ask", lambda self, args: asked.append(args) or subprocess.CompletedProcess(args, 0, "", "")
    )
    st = {"release": {"n": 35, "sha": DEV, "unreleased": [], "phase": "cut"}}
    first = rk.cut_now(w, st, {"main": MAIN}, "ORCH-79")
    again = rk.cut_now(w, st, {"main": MAIN}, "ORCH-79")
    assert len(asked) == 1 and asked[0][0] == "ORCH-79"
    assert "line 4" in asked[0][1] and "- ORCH-447 x [hidden]" in " ".join(asked[0][2:])
    assert "card on the role ticket" in first[-1] and len(again) == 1
    st["release"]["secret_card"] = None
    rk.cut_now(w, st, {"main": MAIN}, None)  # no role (a dry look): no card
    assert len(asked) == 1


def test_a_line_that_also_holds_a_stored_key_shows_no_text(monkeypatch):
    from orch import secretscan

    monkeypatch.setattr(
        secretscan,
        "find",
        lambda text, root=None: [{"kind": "secret-value", "line": 2}, {"kind": "stored-key", "line": 2}],
    )
    got = rk.secret_lines("Release 35\n- pass: hunter2hunter2", None)
    assert [g["shown"] for g in got] == ["(not shown)", "(not shown)"]


def test_a_branch_already_on_github_is_never_deleted_by_a_refused_cut(real_clone, monkeypatch):
    w, clone, sha, wt = real_clone
    br = f"release/part35-{rk.now().astimezone().strftime('%m%d')}"
    _cut_git("push", "-q", "origin", f"{sha}:refs/heads/{br}", cwd=clone)
    with pytest.raises(Refused, match="on GitHub already"):
        w.cut(35, sha, "Release 35\n- plain work (#1)")
    assert br in _cut_git("ls-remote", "--heads", "origin", cwd=clone)
    assert not wt.exists() and _cut_git("branch", "--list", "release/*", cwd=clone) == ""


def test_a_worktree_git_made_before_failing_is_removed(real_clone):
    w, clone, sha, wt = real_clone
    hook = clone / ".git" / "hooks" / "post-checkout"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(Refused, match="git worktree"):
        w.cut(35, sha, "Release 35")
    assert not wt.exists() and _cut_git("branch", "--list", "release/*", cwd=clone) == ""


def test_a_local_branch_that_was_there_before_is_kept(real_clone):
    w, clone, sha, wt = real_clone
    br = f"release/part35-{rk.now().astimezone().strftime('%m%d')}"
    _cut_git("branch", br, sha, cwd=clone)
    with pytest.raises(Refused, match="git worktree"):
        w.cut(35, sha, "Release 35")
    assert br in _cut_git("branch", "--list", "release/*", cwd=clone)


def test_a_fix_cut_stopped_by_the_secret_check_names_the_line_and_leaves_nothing(real_clone):
    w, clone, _sha, _wt = real_clone
    _cut_git("checkout", "-q", "-b", "feat", "origin/main", cwd=clone)
    (clone / "f.txt").write_text("fix\n")
    _cut_git("add", "f.txt", cwd=clone)
    _cut_git("commit", "-q", "-m", "fix", cwd=clone)
    head = _cut_git("rev-parse", "HEAD", cwd=clone)
    _cut_git("checkout", "-q", "-B", "dev", "origin/develop", cwd=clone)
    _cut_git("merge", "-q", "--no-ff", "-m", "merge fix", "feat", cwd=clone)
    merged = _cut_git("rev-parse", "HEAD", cwd=clone)
    fix = {"number": 1481, "sha": merged, "head": head, "title": "fix"}
    body = "Release 35.1\n\n- ORCH-447 a test count before pass: is no password label (#1481)"
    with pytest.raises(Refused) as e:
        w.cut_fix(35, 1, fix, body)
    assert str(e.value).startswith("line 3 of the release text looks like it holds ")
    assert w.secret_hit["line"] == 3
    assert not (w.cfg.worktrees / "release-35.1").exists()
    assert _cut_git("branch", "--list", "release/*", cwd=clone) == ""
    assert "release/" not in _cut_git("ls-remote", "--heads", "origin", cwd=clone)


def _red_ticket(refs, status="active", key="ORCH-900"):
    return {
        "id": "t_red",
        "key": key,
        "title": f"Release 31 checks are red: {MAC}",
        "status": status,
        "refs": refs,
    }


FIX = "https://github.com/severinlindenmann/orch/pull/1454"
MINE = {"ticket": "ORCH-900", "checks": [MAC]}  # what the keeper put on its own red ticket


def test_the_keeper_remembers_which_checks_it_put_on_its_red_ticket(tmp_path):
    out = go(tmp_path, state={"release": gate()}, open_release={"number": 9031}, prs=pr(checks=red_mac()))
    assert out["did"] == [f"ticket:Release 31 checks are red: {MAC}"]
    assert out["state"]["release"]["red_checks"] == {"ticket": "t_sim", "checks": [MAC]}


def test_a_fix_pull_request_on_the_red_ticket_records_the_exception_and_the_card_follows(tmp_path):
    """Owner 20 Nov (ORCH-178, from ORCH-431): the keeper's red ticket links a fix pull request -> the keeper
    records the named exception itself (that ticket, two days), and the next pass puts the Merge card that
    names it."""
    t = _red_ticket([{"url": FIX}])
    out = go(tmp_path, state={"release": gate(red_checks=MINE)}, open_release={"number": 9031},
             prs=pr(checks=red_mac()), tickets=[t])  # fmt: skip
    until = (rk.now().date() + rk.timedelta(days=2)).isoformat()
    assert out["did"][0] == f"exception:{MAC}"
    assert out["did"][1].startswith(f"note:Release keeper: recorded a named exception until {until}")
    assert "card:release 31" not in out["did"] and "links the fix" in out["lines"][-1]
    assert out["state"]["release"]["phase"] == "gate"
    w = rk.World(None, cfg(tmp_path), {"tickets": [t], "exceptions": {}}, known=KNOWN)
    rk.fix_exceptions(w, gate(red_checks=MINE), [MAC])
    exc = w.sim["exceptions"][MAC]
    assert exc["ticket"] == "ORCH-900" and exc["by"] == rk.BY and FIX in exc["why"] and exc["until"] == until
    again = go(tmp_path, state=out["state"], open_release={"number": 9031}, prs=pr(checks=red_mac()),
               tickets=[t], exceptions=w.sim["exceptions"])  # fmt: skip
    assert "card:release 31" in again["did"]


@pytest.mark.parametrize(
    ("t", "mine"),
    [
        (_red_ticket([]), MINE),  # no fix linked yet
        (_red_ticket([{"url": "https://github.com/x/y/pull/9031"}]), MINE),  # only the release itself
        (_red_ticket([{"url": "https://github.com/other/repo/pull/5"}]), MINE),  # another repository
        (
            _red_ticket([{"url": FIX}]),
            {"ticket": "ORCH-900", "checks": ["lint"]},
        ),  # the keeper put another check
        (_red_ticket([{"url": FIX}], status="done"), MINE),  # closed: no open fix ticket
        (_red_ticket([{"url": FIX}], key="ORCH-901"), MINE),  # a look-alike ticket the keeper did not open
        (_red_ticket([{"url": FIX}]), None),  # no record of the keeper's: a title alone never counts
    ],
)
def test_no_exception_without_the_keepers_open_red_ticket_naming_the_check_and_a_fix(tmp_path, t, mine):
    rel = gate(red_checks=mine) if mine else gate()
    out = go(tmp_path, state={"release": rel}, open_release={"number": 9031}, prs=pr(checks=red_mac()),
             tickets=[t], heads={"develop": DEV, "main": MAIN, "unreleased": UN3, "green": DEV})  # fmt: skip
    assert not any(d.startswith("exception:") for d in out["did"]) and "card:release 31" not in out["did"]


def test_the_keeper_writes_its_exception_to_the_same_file_a_person_uses(tmp_path):
    c = cfg(tmp_path)
    w = rk.World(None, c, None, known=KNOWN)
    w.record_exception(MAC, {"ticket": "ORCH-900", "until": "2099-01-01", "by": rk.BY})
    assert json.loads(c.exceptions_path.read_text())[MAC]["ticket"] == "ORCH-900"


def test_the_keepers_exception_is_never_renewed_for_the_same_ticket(tmp_path):
    t = _red_ticket([{"url": FIX}])
    ended = {
        MAC: {"ticket": "ORCH-900", "until": "2020-01-01", "by": rk.BY, "why": f"fix pull request {FIX}"}
    }
    out = go(tmp_path, state={"release": gate(red_checks=MINE)}, open_release={"number": 9031},
             prs=pr(checks=red_mac()), tickets=[t], exceptions=ended)  # fmt: skip
    assert not any(d.startswith("exception:") for d in out["did"]) and "card:release 31" not in out["did"]


def test_dry_run_text_says_would_not_did():
    # ORCH-911: a dry run listed "did: security-review:#6" although it wrote nothing
    res = {"off": False, "paused": False, "lines": ["one line"], "did": ["security-review:#6"]}
    dry = rk.text(res, dry_run=True)
    assert "would: security-review:#6" in dry and "did:" not in dry
    assert "did: security-review:#6" in rk.text(res)


def test_refused_ticket_is_listed_as_failed(tmp_path, monkeypatch):
    # ORCH-911 review: a ticket the keeper could not open must not count as opened for the Next line
    def refuse(*a, **k):
        raise Refused("no such parent")

    monkeypatch.setattr(tickets, "resolve", refuse)
    w = rk.World.__new__(rk.World)
    w.root, w.sim, w.dry, w.did = tmp_path, None, False, []
    assert w.new_ticket("ORCH-1", "Develop is red", "n", "d").startswith("not opened")
    assert w.did == ["ticket:Develop is red failed"]


def test_a_done_role_ticket_is_opened_again_so_its_cards_are_not_refused(proj, on):
    tickets.set_status(proj, tickets.resolve(proj, on), "done", tickets.SYSTEM)
    res = rk.run(proj, world=sim_world(proj))
    assert "opened it again" in res["lines"][0]
    assert tickets.load(proj, tickets.resolve(proj, on))["status"] == "open"
    assert rk.run(proj, world=sim_world(proj))["lines"][0] != res["lines"][0]  # only once


def test_a_dry_run_leaves_a_done_role_ticket_alone(proj, on):
    tickets.set_status(proj, tickets.resolve(proj, on), "done", tickets.SYSTEM)
    rk.run(proj, dry_run=True, world=sim_world(proj))
    assert tickets.load(proj, tickets.resolve(proj, on))["status"] == "done"


# ORCH-1127: the Windows checks on our own Windows VM report as the commit status 'windows (winvm)'.
def test_red_winvm_status_on_develop_opens_the_red_develop_ticket_once(tmp_path, capsys):
    winvm = [["p" * 40, "pending"], [DEV, "failure"], ["o" * 40, "success"]]
    out = go(tmp_path, capsys, winvm=winvm)
    assert "ticket:windows (winvm) is red on develop (dddddddd)" in out["did"]
    assert out["state"]["winvm_red_sha"] == DEV
    again = go(tmp_path, capsys, state=out["state"], winvm=winvm)
    assert not any(d.startswith("ticket:") for d in again["did"])


def test_green_newest_winvm_status_opens_nothing(tmp_path, capsys):
    out = go(tmp_path, capsys, winvm=[[DEV, "success"], ["o" * 40, "failure"]])
    assert not any(d.startswith("ticket:windows") for d in out["did"])
    assert "winvm_red_sha" not in out["state"]


# ---- ORCH-1128: a red after-merge run: one more try, the fix ticket, the revert rule, the full set
RED_JOBS = {
    "7": [job("workspace / test (macos-latest, 2/5)", "failure"), job("workspace / test (ubuntu-latest)")]
}
GREEN_JOBS = {"6": CI_JOBS}
RED_T = [{"id": "t_red", "key": "ORCH-500", "status": "open", "title": "ci run is red on develop (dddddddd)"}]


def red_runs(attempt=1):
    return {
        "ci.yml": [
            run(DEV, "push", "failure", at="2026-11-17T02:00:00Z", rid=7, attempt=attempt),
            run(G1, "push", at="2026-11-17T01:00:00Z", rid=6),
        ],
        "e2e.yml": [],
    }


def tickets_of(out):
    return [d for d in out["did"] if d.startswith("ticket:")]


def test_a_red_after_merge_run_is_run_once_more_before_a_ticket(tmp_path, capsys):
    jobs = {**RED_JOBS, **GREEN_JOBS}
    out = go(tmp_path, capsys, runs=red_runs(), jobs=jobs)
    assert "rerun:7" in out["did"] and not tickets_of(out)
    assert out["state"]["after_merge"]["ci.yml"]["rerun"] == 7
    again = go(tmp_path, capsys, state=out["state"], runs=red_runs(), jobs=jobs)  # GitHub not started it yet
    assert not any(d.startswith(("rerun:", "ticket:")) for d in again["did"])
    assert "waits for its failed jobs" in again["lines"][0]
    red2 = go(tmp_path, capsys, state=again["state"], runs=red_runs(attempt=2), jobs=jobs)  # red once more
    assert tickets_of(red2) == ["ticket:ci run is red on develop (dddddddd)"]
    assert not any(d.startswith("rerun:") for d in red2["did"])
    rec = red2["state"]["after_merge"]["ci.yml"]
    assert rec["ticket"] == "t_sim" and rec["first_red"] == DEV and rec["opened_at"] and "rerun" not in rec


def test_green_after_the_one_more_try_opens_nothing(tmp_path, capsys):
    out = go(tmp_path, capsys, runs=red_runs(), jobs={**RED_JOBS, **GREEN_JOBS})
    ok = go(tmp_path, capsys, state=out["state"], runs=red_runs(attempt=2), jobs={"7": CI_JOBS, **GREEN_JOBS})
    assert not tickets_of(ok) and "ci.yml" not in ok["state"]["after_merge"]


def test_a_refused_rerun_opens_the_ticket_at_once(tmp_path, capsys):
    out = go(tmp_path, capsys, runs=red_runs(), jobs={**RED_JOBS, **GREEN_JOBS}, results={"rerun": False})
    assert "rerun:7" in out["did"] and tickets_of(out) == ["ticket:ci run is red on develop (dddddddd)"]


def test_a_closed_ticket_while_develop_is_still_red_starts_a_fresh_round(tmp_path, capsys):
    rec = {"red_sha": G2, "first_red": G2, "ticket": "ORCH-500", "opened_at": "2026-11-17T00:00:00+00:00"}
    out = go(
        tmp_path,
        capsys,
        state={"after_merge": {"ci.yml": rec}},
        runs=red_runs(),
        jobs={**RED_JOBS, **GREEN_JOBS},
        ticket={"ORCH-500": {"status": "done"}},
    )
    assert "rerun:7" in out["did"] and not any(d.startswith("revert:") for d in out["did"])


def test_develop_already_known_red_gets_no_reruns(tmp_path, capsys):
    out = go(tmp_path, capsys, runs=red_runs(), jobs={**RED_JOBS, **GREEN_JOBS}, tickets=RED_T)
    assert not any(d.startswith(("rerun:", "ticket:")) for d in out["did"])
    assert out["state"]["after_merge"]["ci.yml"]["ticket"] == "ORCH-500"


def revert_go(tmp_path, capsys, hours_ago=3.0, queue=(), members=None, tests=(), **over):
    opened = (rk.now() - timedelta(hours=hours_ago)).isoformat()
    rec = {"red_sha": DEV, "first_red": DEV, "rid": 7, "ticket": "ORCH-500", "opened_at": opened}
    members = members if members is not None else [{"pr": 41, "sha": "c" * 40, "files": ["workspace/x.py"]}]
    sim = dict(
        state={"after_merge": {"ci.yml": rec}},
        runs=red_runs(attempt=2),
        jobs={**RED_JOBS, **GREEN_JOBS},
        tickets=RED_T,
        ticket={"ORCH-500": {"id": "t_red", "key": "ORCH-500", "status": "open"}},
        queue=list(queue),
        merged_between=members,
        failed_tests={"7": list(tests)},
    )
    sim.update(over)
    return go(tmp_path, capsys, **sim)


def test_no_fix_in_the_queue_after_two_hours_opens_a_revert_pull_request(tmp_path, capsys):
    out = revert_go(tmp_path, capsys)
    assert "revert:#41" in out["did"] and not tickets_of(out)
    assert any("opened revert pull request" in x and "#41" in x for x in out["lines"])
    assert out["state"]["after_merge"]["ci.yml"]["revert"].endswith("/pull/8041")
    again = revert_go(tmp_path, capsys, state=out["state"])  # once per red streak, never a second
    assert not any(d.startswith("revert:") for d in again["did"])


def test_no_revert_before_two_hours(tmp_path, capsys):
    assert not any(d.startswith("revert:") for d in revert_go(tmp_path, capsys, hours_ago=1.5)["did"])


def test_keeper_reads_only_the_active_queue_and_distinguishes_empty(proj, queue_manifest, monkeypatch):
    from orch import addons

    w = rk.World(proj, cfg(proj))
    path = proj / ".orch/addons/pull-requests/queue.json"
    path.parent.mkdir(parents=True)
    fix = {"url": "https://github.com/o/r/pull/7", "state": "running", "ticket": "t_red"}
    path.write_text(json.dumps({"entries": [fix]}))
    assert w.queue_entries() is None  # disabled, even though it left a queue behind
    monkeypatch.setattr(addons, "active", lambda root: {queue_manifest["name"]: {}})
    assert w.queue_entries() == [fix]
    path.write_text('{"entries":[]}')
    assert w.queue_entries() == []
    path.write_text("{")
    assert w.queue_entries() is None
    path.unlink()
    assert w.queue_entries() is None


def test_keeper_revert_uses_the_providers_priority_command(proj, queue_on, monkeypatch):
    w = rk.World(proj, cfg(proj, worktrees=str(proj / "worktrees")))
    url = "https://github.com/o/r/pull/8"
    queue_on["merge_queue"]["add"] = ["admit"]
    ok = subprocess.CompletedProcess([], 0, url, "")
    monkeypatch.setattr(w, "_run", lambda *a, **kw: ok)
    monkeypatch.setattr(w, "bot_ok", lambda: None)
    monkeypatch.setattr(w, "secret_free", lambda body: True)
    commands = []
    monkeypatch.setattr(w, "orch", lambda argv: commands.append(argv) or ok)
    assert w.revert(7, DEV, "Undo #7", "fix", "ORCH-500") == url
    assert commands == [[queue_on["name"], "admit", url, "--ticket", "ORCH-500", "--first"]]


def test_no_revert_while_a_fix_of_the_ticket_is_in_the_queue(tmp_path, capsys):
    for state in ("waiting", "running", "merged"):
        q = [{"url": "https://github.com/x/y/pull/9", "ticket": "t_red", "state": state}]
        assert not any(d.startswith("revert:") for d in revert_go(tmp_path, capsys, queue=q)["did"]), state
    gone = [{"url": "https://github.com/x/y/pull/9", "ticket": "t_red", "state": "out"}]  # left the queue
    assert "revert:#41" in revert_go(tmp_path, capsys, queue=gone)["did"]


def test_no_revert_when_the_setting_says_never(tmp_path, capsys, monkeypatch):
    real = rk.Cfg.__init__
    monkeypatch.setattr(
        rk.Cfg, "__init__", lambda self, root=None, **o: real(self, root, revert_hours="never", **o)
    )
    assert not any(d.startswith("revert:") for d in revert_go(tmp_path, capsys)["did"])


def test_no_revert_without_one_clear_suspect(tmp_path, capsys):
    two = [{"pr": 41, "sha": "c" * 40, "files": ["a/b.py"]}, {"pr": 42, "sha": "e" * 40, "files": ["c/d.py"]}]
    out = revert_go(tmp_path, capsys, members=two)
    assert not any(d.startswith("revert:") for d in out["did"])
    assert any(d.startswith("note:Release keeper: no fix in the merge queue") for d in out["did"])
    assert any("not one clear suspect among #41, #42" in x for x in out["lines"])


def test_the_failed_test_names_the_suspect_among_several(tmp_path, capsys):
    two = [
        {"pr": 41, "sha": "c" * 40, "files": ["workspace/src/orch/relay.py"]},
        {"pr": 42, "sha": "e" * 40, "files": ["workspace/src/orch/sessions.py"]},
    ]
    out = revert_go(tmp_path, capsys, members=two, tests=["test_sessions.py"])
    assert "revert:#42" in out["did"]


def test_suspect_rules():
    a = {"pr": 1, "files": ["workspace/tests/test_sessions.py"]}
    b = {"pr": 2, "files": ["workspace/src/orch/sessions.py"]}
    c = {"pr": 3, "files": ["relay/src/main.rs"]}
    assert rk.suspect([c], []) is c  # the only merge since green
    assert rk.suspect([a, b, c], ["test_sessions.py"]) is a  # it changed the failed test itself
    assert rk.suspect([b, c], ["test_sessions.py"]) is b  # words: sessions
    assert rk.suspect([b, c], []) is None and rk.suspect([], ["x.py"]) is None
    assert rk.suspect([b, {"pr": 4, "files": ["x/sessions.py"]}], ["test_sessions.py"]) is None  # a tie


def test_only_the_repositorys_own_queue_branch_is_a_group_merge():
    repo = "acme/app"
    assert rk.queue_merge("Merge pull request #10 from acme/orch-queue/develop-1-ab", repo)
    assert not rk.queue_merge("Merge pull request #10 from evil/orch-queue/develop-1", repo)  # a fork
    assert not rk.queue_merge("Merge pull request #10 from acme/feat/orch-queue/x", repo)
    assert not rk.queue_merge("Merge pull request #10 from acme/orch-queue/x extra", repo)


def test_failed_test_files_reads_pytest_and_node_lines():
    log = (
        "workspace / test\tRun tests\t2026-11-21T01:00:00Z FAILED tests/test_sessions.py::test_x - assert\n"
        "addons\tnode\t2026-11-21T01:00:00Z not ok 3 - m-relay-chat.cjs\n"
        "ok 4 - passing.cjs\n"
    )
    assert rk.failed_test_files(log) == ["test_sessions.py", "m-relay-chat.cjs"]


def test_a_commit_is_green_only_when_the_full_after_merge_set_is(tmp_path):
    runs = {
        "ci.yml": [run(G2, "push", at="2026-11-17T02:00:00Z", rid=2), run(G1, "push", rid=1)],
        "after.yml": [run(G2, "push", "failure", at="2026-11-17T02:00:00Z", rid=12), run(G1, "push", rid=11)],
    }
    jobs = {"1": CI_JOBS, "2": CI_JOBS, "11": CI_JOBS, "12": [job("dashboard-clickthroughs", "failure")]}
    w = rk.World(
        None, cfg(tmp_path, after_merge="ci.yml,after.yml"), {"runs": runs, "jobs": jobs}, known=KNOWN
    )
    assert w.green_develop() == G1  # G2: ci green but the after-merge clicks red
    del runs["after.yml"][1]  # G1 has no after-merge run at all: not a candidate either
    w = rk.World(
        None, cfg(tmp_path, after_merge="ci.yml,after.yml"), {"runs": runs, "jobs": jobs}, known=KNOWN
    )
    assert w.green_develop() is None
    assert rk.World(None, cfg(tmp_path), {"runs": runs, "jobs": jobs}, known=KNOWN).green_develop() == G2


def test_a_red_second_after_merge_workflow_gets_its_own_ticket(tmp_path, capsys):
    runs = {
        "ci.yml": [run(DEV, "push", rid=6)],
        "after.yml": [run(DEV, "push", "failure", rid=12, attempt=2)],
    }
    jobs = {"6": CI_JOBS, "12": [job("dashboard-clickthroughs", "failure")]}
    sim = {
        "heads": {"develop": DEV, "main": MAIN, "unreleased": UN3},
        "last_release": 30,
        "runs": runs,
        "jobs": jobs,
    }
    w = rk.World(None, cfg(tmp_path, after_merge="ci.yml,after.yml"), sim, known=KNOWN)
    st: dict = {}
    rk.develop_red(w, st, "ORCH-79")
    assert [d for d in w.did if d.startswith("ticket:")] == ["ticket:after run is red on develop (dddddddd)"]


def test_after_merge_and_revert_settings_are_checked(proj):
    assert (
        rk.set_setting(proj, "github.release_after_merge", " ci.yml , after-merge.yml ")
        == "ci.yml,after-merge.yml"
    )
    assert rk.Cfg(proj).after_merge == ["ci.yml", "after-merge.yml"]
    with pytest.raises(Refused):
        rk.set_setting(proj, "github.release_after_merge", "ci.yml:windows=true")
    assert rk.Cfg(proj).revert_hours == 2
    assert rk.set_setting(proj, "github.release_revert_hours", "Never") == "never"
    assert rk.Cfg(proj).revert_hours is None
    assert rk.set_setting(proj, "github.release_revert_hours", "1.5") == "1.5"
    assert rk.Cfg(proj).revert_hours == 1.5
    for bad in ("0", "abc", "100"):
        with pytest.raises(Refused):
            rk.set_setting(proj, "github.release_revert_hours", bad)


def _git(cwd, *a):
    return subprocess.run(
        ["git", "-C", str(cwd), *a], check=True, capture_output=True, text=True
    ).stdout.strip()


def test_merged_between_names_queue_group_members_and_plain_merges(tmp_path):
    repo = tmp_path / "clone"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "develop")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "base.txt").write_text("0\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    good = _git(repo, "rev-parse", "HEAD")

    def branch(name, path):
        _git(repo, "checkout", "-q", "-b", name, good)
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(name + "\n")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", name)

    branch("pr1", "a/one.py")
    branch("pr2", "b/two.py")
    _git(repo, "checkout", "-q", "-b", "orch-queue/develop-1", good)  # a queue group of #1 and #2
    _git(repo, "merge", "-q", "--no-ff", "pr1", "-m", "Merge queue: take in #1")
    _git(repo, "merge", "-q", "--no-ff", "pr2", "-m", "Merge queue: take in #2")
    _git(repo, "checkout", "-q", "develop")
    _git(
        repo,
        "merge",
        "-q",
        "--no-ff",
        "orch-queue/develop-1",
        "-m",
        "Merge pull request #10 from severinlindenmann/orch-queue/develop-1",
    )
    branch("pr3", "c/three.py")
    (repo / "c/four.py").write_text("x\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "Merge queue: take in #1")  # a look-alike line in a plain pull request
    _git(repo, "checkout", "-q", "develop")
    _git(repo, "merge", "-q", "--no-ff", "pr3", "-m", "Merge pull request #3 from x/pr3")
    bad = _git(repo, "rev-parse", "HEAD")
    w = rk.World(None, cfg(tmp_path))
    got = w.merged_between(good, bad)
    assert [(m["pr"], m["files"]) for m in got] == [
        (3, ["c/four.py", "c/three.py"]),
        (2, ["b/two.py"]),
        (1, ["a/one.py"]),
    ]
    two = next(m for m in got if m["pr"] == 2)
    _git(repo, "revert", "--no-edit", "-m", "1", two["sha"])  # the sha reverts exactly that member
    assert not (repo / "b/two.py").exists() and (repo / "a/one.py").exists()
    assert w.merged_between(bad, good) is None  # not before: no guessing


def test_the_red_develop_ticket_is_one_the_merge_queue_puts_first(proj, on, monkeypatch):
    from orch import runs

    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: None)
    w = sim_world(proj, runs=red_runs(attempt=2), jobs={**RED_JOBS, **GREEN_JOBS})
    w.act = lambda what, fn=None: (w.did.append(what), fn() if fn else None)[1]  # writes for real
    st: dict = {}
    rk.develop_red(w, st, on)
    made = [t for t in tickets.list_all(proj) if t["title"].startswith("ci run is red on develop")]
    assert len(made) == 1 and made[0]["parent"] == on and "green" in made[0]["done_when"]
    assert st["after_merge"]["ci.yml"]["ticket"] == made[0]["key"]
    pr_runner = pytest.importorskip("orch_pull_requests.runner")  # the merge queue's own rule (fix first)
    assert pr_runner._release_fix(proj, made[0]["id"])


def test_a_merged_fix_that_left_develop_red_does_not_hold_the_revert(tmp_path, capsys):
    # the red run (02:00) started after the fix merged (01:30): the fix did not fix it
    q = [
        {
            "url": "https://github.com/x/y/pull/9",
            "ticket": "t_red",
            "state": "merged",
            "ended": "2026-11-17T01:30:00Z",
        }
    ]
    assert "revert:#41" in revert_go(tmp_path, capsys, queue=q)["did"]
    q[0]["ended"] = "2026-11-17T02:30:00Z"  # merged after the red run: its own run decides first
    assert not any(d.startswith("revert:") for d in revert_go(tmp_path, capsys, queue=q)["did"])


def test_a_refused_red_ticket_is_tried_again_next_pass(tmp_path, capsys):
    jobs = {**RED_JOBS, **GREEN_JOBS}
    out = go(tmp_path, capsys, runs=red_runs(attempt=2), jobs=jobs, results={"ticket": "not opened (busy)"})
    assert tickets_of(out) and "ci.yml" not in out["state"]["after_merge"]
    again = go(tmp_path, capsys, state=out["state"], runs=red_runs(attempt=2), jobs=jobs)
    assert tickets_of(again) and again["state"]["after_merge"]["ci.yml"]["ticket"] == "t_sim"


# ---- a job that only hit its time limit runs once more (ORCH-1050)

WIN12 = "workspace / test (macos-latest, 3/5)"  # windows parts are known red in KNOWN


def _timeout_jobs(conclusion="cancelled"):
    return {
        "77": [
            {**job(WIN12, conclusion), "databaseId": 501},
            {**job("workspace / test (ubuntu-latest, 1/2)"), "databaseId": 502},
        ]
    }


def _red_ci_runs():
    return {
        "ci.yml": [run(DEV, "workflow_dispatch", "cancelled", rid=77)],
        "e2e.yml": [run(DEV, "workflow_dispatch")],
    }


def test_a_run_red_only_by_a_time_limit_runs_again_once(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": in_testing()},
        runs=_red_ci_runs(),
        jobs=_timeout_jobs(),
        time_limit=[501],
        passed_log=[501],
    )
    assert out["did"] == ["rerun:77"]
    assert out["state"]["release"]["phase"] == "testing" and out["state"]["release"]["retried"] == ["77"]
    assert "time limit" in out["lines"][-1]
    assert out["state"]["release"]["second_try"] == [WIN12]
    again = go(
        tmp_path,
        capsys,
        state=out["state"],
        runs=_red_ci_runs(),
        jobs=_timeout_jobs(),
        time_limit=[501],
        passed_log=[501],
    )
    assert again["did"] == ["ticket:ci run is red on develop (release 31 blocked)"]  # the second time is real


def test_a_time_limit_with_a_failed_test_is_a_red_with_one_more_try(tmp_path, capsys):
    out = red_twice(
        tmp_path,
        capsys,
        state={"release": in_testing()},
        runs=_red_ci_runs(),
        jobs=_timeout_jobs(),
        time_limit=[501],
        passed_log=[],
    )
    assert out["did"] == ["ticket:ci run is red on develop (release 31 blocked)"]


def test_a_time_limit_next_to_a_real_red_is_a_red_with_one_more_try(tmp_path, capsys):
    jobs = {
        "77": [
            {**job(WIN12, "cancelled"), "databaseId": 501},
            {**job("mobile / test", "failure"), "databaseId": 503},
        ]
    }
    out = go(
        tmp_path,
        capsys,
        state={"release": in_testing()},
        runs=_red_ci_runs(),
        jobs=jobs,
        time_limit=[501],
        passed_log=[501],
    )
    assert out["did"] == ["rerun:77"] and "time limit" not in out["lines"][-1]


@pytest.mark.parametrize(
    "log,passed",
    [
        ("2026-11-20T08:50:00Z 438 passed, 62 skipped in 876.38s (0:14:36)\n", True),
        (
            "2026-11-20T08:50:00Z FAILED tests/test_x.py::test_y - assert 1\n1 failed, 3 passed in 9.1s\n",
            False,
        ),
        ("2026-11-20T08:50:00Z 3 passed, 2 errors in 3.0s\n", False),
        (
            "2026-11-20T08:50:00Z ....F....\n",
            False,
        ),  # stopped before the closing line: -q shows a failure as F
        ("", False),
    ],
)
def test_all_passed_needs_the_closing_line_without_a_failure(tmp_path, monkeypatch, log, passed):
    w = rk.World(None, cfg(tmp_path))
    monkeypatch.setattr(w, "_run", lambda argv, **k: subprocess.CompletedProcess(argv, 0, log, ""))
    assert w.all_passed(601) is passed


def test_hit_time_limit_reads_github_s_annotation(tmp_path, monkeypatch):
    w = rk.World(None, cfg(tmp_path))
    msg = "The job running on runner GitHub Actions 12 has exceeded the maximum execution time of 15 minutes."
    monkeypatch.setattr(w, "_gh_json", lambda args: [{"message": msg}])
    assert w.hit_time_limit(601) is True
    monkeypatch.setattr(w, "_gh_json", lambda args: [{"message": "Process completed with exit code 1."}])
    assert w.hit_time_limit(601) is False


def test_open_prs_reads_every_open_pull_request_not_just_the_newest_60(tmp_path):
    # #1881: the pre-merge security check must see pull request number 85 of 106
    prs = [{"number": n} for n in range(106, 0, -1)]

    def fake_run(argv, cwd=None, timeout=120):
        limit = int(argv[argv.index("--limit") + 1])
        return subprocess.CompletedProcess(argv, 0, json.dumps(prs[:limit]), "")

    w = rk.World(None, cfg(tmp_path))
    w._run = fake_run
    assert len(w.open_prs()) == 106


def test_open_prs_gives_each_renamed_file_its_old_path(tmp_path):
    # ORCH-5490: gh's list names only the new path; the security check needs the one the file came from
    prs = [
        {"number": 5, "files": [{"path": "attic/auth.rs", "changeType": "RENAMED"},
                                {"path": "docs/a.md", "changeType": "MODIFIED"}]},
        {"number": 6, "files": [{"path": "docs/a.md", "changeType": "MODIFIED"}]},
        {"number": 7, "isDraft": True, "files": [{"path": "x.rs", "changeType": "RENAMED"}]},
        {"number": 8, "files": [{"path": "y.rs", "changeType": "RENAMED"}]},
    ]  # fmt: skip
    asked = []

    def fake_run(argv, cwd=None, timeout=120):
        if "list" in argv:
            return subprocess.CompletedProcess(argv, 0, json.dumps(prs), "")
        asked.append(argv[argv.index("--paginate") + 1])
        if "/pulls/8/" in asked[-1]:
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 502")
        return subprocess.CompletedProcess(argv, 0, '["attic/auth.rs","relay/src/auth.rs"]\nnot json\n', "")

    w = rk.World(None, cfg(tmp_path))
    w._run = fake_run
    got = {p["number"]: p["files"] for p in w.open_prs()}
    assert got[5][0]["previousPath"] == "relay/src/auth.rs" and "previousPath" not in got[5][1]
    # asked only for a pull request with a renamed file that is not a draft
    assert [a.split("/pulls/")[1].split("/")[0] for a in asked] == ["5", "8"]
    pats = secreview.patterns(None)
    assert secreview.open_hits({"files": got[5]}, pats) == ["relay/src/auth.rs"]
    assert secreview.open_hits({"files": got[8]}, pats)  # GitHub did not answer: counted as matched


# ---- ORCH-2363: quarantined checks (quarantine.yml) never count; a red nightly run opens a later ticket
def test_a_red_quarantine_run_opens_one_later_ticket_that_is_not_started(tmp_path, capsys):
    runs = {
        "quarantine.yml": [
            run(DEV, "schedule", "failure", rid=91),
            run(OLD, "schedule", at="2026-11-16T01:00:00Z"),
        ]
    }
    out = go(tmp_path, capsys, runs=runs)
    assert f"ticket:{rk.QUARANTINE_WORDS}" in out["did"]
    assert "(later)" in rk.QUARANTINE_WORDS
    assert out["state"]["quarantine_red_run"] == "91"
    assert any("opened later ticket" in x for x in out["lines"])
    again = go(tmp_path, capsys, state=out["state"], runs=runs)  # the same run: nothing new
    assert not any(
        d.startswith(f"ticket:{rk.QUARANTINE_WORDS}") or d.startswith("note:") for d in again["did"]
    )


def test_a_new_red_quarantine_run_notes_the_open_later_ticket(tmp_path, capsys):
    runs = {"quarantine.yml": [run(DEV, "schedule", "failure", rid=92)]}
    open_t = [{"id": "t_q", "key": "ORCH-900", "status": "open", "title": rk.QUARANTINE_WORDS}]
    out = go(tmp_path, capsys, runs=runs, tickets=open_t, state={"quarantine_red_run": "91"})
    assert not any(d.startswith(f"ticket:{rk.QUARANTINE_WORDS}") for d in out["did"])
    assert any(d.startswith("note:Release keeper: still red. The nightly quarantine run") for d in out["did"])


def test_a_green_or_running_quarantine_run_opens_nothing(tmp_path, capsys):
    for r in (
        run(DEV, "schedule", "success", rid=93),
        run(DEV, "schedule", None, status="in_progress", rid=94),
    ):
        out = go(tmp_path, capsys, runs={"quarantine.yml": [r]})
        assert not any(rk.QUARANTINE_WORDS in d for d in out["did"])


def test_quarantine_checks_never_count_for_a_release_pull_request():
    red_q = {
        "workflowName": "quarantine",
        "name": "clickthroughs",
        "status": "COMPLETED",
        "conclusion": "FAILURE",
    }
    ok = {"workflowName": "ci", "name": "gate", "status": "COMPLETED", "conclusion": "SUCCESS"}
    assert rk.checks_green([ok, red_q]) == "green"
    assert rk.failed_checks([ok, red_q]) == []
    assert rk.failed_runs([ok, {**red_q, "detailsUrl": "https://x/actions/runs/5/job/1"}]) == []
    assert rk.checks_green([ok, {**red_q, "workflowName": "ci"}]) == "red"


def test_a_ticket_opened_without_start_never_starts_a_run(tmp_path, monkeypatch):
    proj = tmp_path / "p"
    (proj / ".orch").mkdir(parents=True)
    w = rk.World.__new__(rk.World)
    w.root, w.sim, w.dry, w.did = proj, None, False, []
    started = []
    monkeypatch.setattr(rk.tickets, "resolve", lambda root, ref: "t_role")
    monkeypatch.setattr(rk.tickets, "create", lambda *a, **k: {"id": "t_new", "key": "ORCH-901"})
    monkeypatch.setattr(rk.runs, "start", lambda *a, **k: started.append(a))
    assert w.new_ticket("ORCH-1", rk.QUARANTINE_WORDS, "n", "d", start=False) == "ORCH-901"
    assert started == []


# ---- ORCH-3132: an orch repeat starts the ci and quarantine nightlies as manual runs named "(nightly)"
def nightly(sha, title, conclusion="success", rid=None):
    return {**run(sha, "workflow_dispatch", conclusion, rid=rid), "displayTitle": title}


def test_an_orch_nightly_counts_as_the_scheduled_one(tmp_path, capsys):
    runs = {"ci.yml": [nightly(DEV, "ci (nightly)")], "e2e.yml": [nightly(DEV, "e2e (nightly)")]}
    out = go(tmp_path, capsys, runs=runs)
    assert [d.split(":")[0] for d in out["did"]] == ["cut"]


def test_a_red_orch_quarantine_nightly_opens_the_later_ticket(tmp_path, capsys):
    out = go(
        tmp_path, capsys, runs={"quarantine.yml": [nightly(DEV, "quarantine (nightly)", "failure", rid=93)]}
    )
    assert f"ticket:{rk.QUARANTINE_WORDS}" in out["did"] and out["state"]["quarantine_red_run"] == "93"


# ---- ORCH-6325: the nightly known-flaws run (held package versions) opens a ticket with a helper
def test_a_red_known_flaws_nightly_opens_one_ticket(tmp_path, capsys):
    runs = {"known-flaws.yml": [nightly(DEV, "known-flaws (nightly)", "failure", rid=95)]}
    out = go(tmp_path, capsys, runs=runs)
    assert f"ticket:{rk.FLAWS_WORDS}" in out["did"] and out["state"]["flaws_red_run"] == "95"
    again = go(tmp_path, capsys, state=out["state"], runs=runs)
    assert not any(rk.FLAWS_WORDS in d or d.startswith("note:") for d in again["did"])


def test_a_new_red_known_flaws_run_notes_the_open_ticket(tmp_path, capsys):
    runs = {"known-flaws.yml": [nightly(DEV, "known-flaws (nightly)", "failure", rid=96)]}
    open_t = [{"id": "t_f", "key": "ORCH-902", "status": "active", "title": rk.FLAWS_WORDS}]
    out = go(tmp_path, capsys, runs=runs, tickets=open_t, state={"flaws_red_run": "95"})
    assert not any(d.startswith(f"ticket:{rk.FLAWS_WORDS}") for d in out["did"])
    assert any(d.startswith("note:Release keeper: still red. The known-flaws check") for d in out["did"])


def test_a_green_known_flaws_run_opens_nothing_and_its_checks_never_count(tmp_path, capsys):
    out = go(tmp_path, capsys, runs={"known-flaws.yml": [nightly(DEV, "known-flaws (nightly)", rid=97)]})
    assert not any(rk.FLAWS_WORDS in d for d in out["did"])
    red = {"workflowName": "known-flaws", "name": "check", "status": "COMPLETED", "conclusion": "FAILURE"}
    ok = {"workflowName": "ci", "name": "gate", "status": "COMPLETED", "conclusion": "SUCCESS"}
    assert rk.checks_green([ok, red]) == "green" and rk.failed_checks([ok, red]) == []


def test_world_runs_reads_an_orch_nightly_as_schedule_and_never_as_manual(tmp_path, monkeypatch):
    rows = {
        "schedule": [run(OLD, "schedule")],
        "workflow_dispatch": [
            nightly(DEV, "ci (nightly)"),
            {**run(DEV, "workflow_dispatch"), "displayTitle": "ci"},
        ],
    }
    w = rk.World(None, cfg(tmp_path))
    monkeypatch.setattr(w, "_gh_json", lambda args: rows[args[args.index("--event") + 1]])
    sched = w.runs("ci.yml", "schedule")
    assert [(r["headSha"], r["event"]) for r in sched] == [(OLD, "schedule"), (DEV, "schedule")]
    manual = w.runs("ci.yml", "workflow_dispatch")
    assert [r.get("displayTitle") for r in manual] == ["ci"]


def test_missing_deploy_card_is_retried_and_its_id_kept(tmp_path, monkeypatch):
    w = rk.World(None, cfg(tmp_path), {})
    monkeypatch.setattr(w, "ticket", lambda role: {"questions": []})
    calls = []

    def act(what, fn=None):
        calls.append(what)
        return subprocess.CompletedProcess([], 0, stdout='{"id":"q9"}')

    monkeypatch.setattr(w, "act", act)
    dep = {"n": 61, "what": "relay", "sha": DEV}
    assert "card asked" in rk.deploy_answered(w, {}, "ORCH-79", dep)[0]
    assert dep["qid"] == "q9" and dep["ask_attempts"] == 1
    rk.deploy_answered(w, {}, "ORCH-79", dep)
    assert calls == ["deploy-card:relay"]


def test_existing_deploy_card_is_recovered_without_asking_twice(tmp_path, monkeypatch):
    w = rk.World(None, cfg(tmp_path), {})
    monkeypatch.setattr(
        w,
        "ticket",
        lambda role: {
            "questions": [
                {
                    "id": "q8",
                    "text": "Release 61 changed the relay server. Deploy it to production now?",
                    "answer": None,
                }
            ]
        },
    )
    dep = {"n": 61, "what": "relay", "sha": DEV}
    rk.deploy_answered(w, {}, "ORCH-79", dep)
    assert dep["qid"] == "q8" and w.did == []


def test_failed_deploy_card_waits_before_the_next_try(tmp_path):
    w = rk.World(None, cfg(tmp_path), {})
    dep = {"n": 61, "what": "relay", "sha": DEV}
    for _ in range(5):
        rk.deploy_answered(w, {}, "ORCH-79", dep)
    assert dep["ask_attempts"] == 1 and len(w.did) == 1  # one try a pass at most, then the wait


# ---- ORCH-4076: the deploy card of release 80 and later was refused (49 words) and the keeper gave up
def refused(text="Refused: A question is one short sentence (at most 40 words; this one has 49)."):
    return subprocess.CompletedProcess([], 2, stdout="", stderr=text + "\n")


def real_world(tmp_path, monkeypatch, answers):
    """A World that really asks (no sim, not dry): each ask takes the next answer from `answers`."""
    w = rk.World(None, cfg(tmp_path))
    asked = []
    monkeypatch.setattr(w, "ask", lambda args: asked.append(args) or answers.pop(0))
    monkeypatch.setattr(w, "ticket", lambda role: {"questions": []})
    monkeypatch.setattr(w, "running", lambda part, sha: None)
    return w, asked


R82 = {
    "publish": {
        "ready": True,
        "needs": [
            "new settings: ORCH_PUBLISH_, ORCH_PUBLISH_S3_, ORCH_PUBLISH_S3_APPS, ORCH_PUBLISH_S3_BUCKET, "
            "ORCH_PUBLISH_S3_CA_FILE, ORCH_PUBLISH_S3_ENDPOINT"
        ],
        "path": "/x/publish-r82/orch-publish",
        "sha256": "2" * 64,
        "prod": "b" * 64,
    },
    "relay": {
        "ready": False,
        "why": 'fetch failed: gh run list --repo: Get "https://api.github.com/repos/o/r/actions/workflows/'
        'ci.yml": dial tcp 20.250.',
    },
}


def test_the_release_82_deploy_card_is_one_short_question_with_the_servers_as_facts():
    from orch import cardkinds, tickets

    args = rk.deploy_card_args("ORCH-79", {"n": 82, "what": "publish and relay", "prep": R82})
    q = args[1]
    assert q == "Release 82 changed the publish and relay server. Deploy it to production now?"
    assert len(q.split()) <= cardkinds.QUESTION_WORDS_MAX
    facts = [args[i + 1] for i, a in enumerate(args) if a == "--fact"]
    assert 2 <= len(facts) <= tickets.FACTS_MAX and all(len(f) <= tickets.BECAUSE_MAX for f in facts)
    assert any("ORCH_PUBLISH_S3_ENDPOINT" in f for f in facts) and any("relay server" in f for f in facts)
    # the answer is still found by the question's first words
    assert (
        rk.deploy_answer(
            {"questions": [{"id": "q1", "text": q, "answer": "Later", "answered_by": "human:o"}]}, 82
        )
        == "Later"
    )


def test_the_deploy_and_secret_cards_are_saved_by_orch_ask_itself(proj, run):
    """The keeper's words through the real `orch ask`: the release 82 card was refused at 49 words."""
    code, out, _ = run("ticket", "new", "Release keeper", "--json", "--by", "agent:x")
    tid = json.loads(out)["id"]
    args = rk.deploy_card_args(tid, {"n": 82, "what": "publish and relay", "prep": R82})
    code, out, err = run("ask", *args, "--by", "agent:release-keeper")
    assert code == 0, err
    assert rk._asked_id(subprocess.CompletedProcess([], code, out, err))
    hit = {"line": 4, "words": "a password or secret value", "shown": "- ORCH-447 x [hidden]"}
    w = rk.World(None, cfg(proj))
    got = []
    w.ask = lambda a: got.append(a) or subprocess.CompletedProcess(a, 0, "", "")
    rk.secret_card(w, {"n": 35}, tid, hit)
    code, _, err = run("ask", *got[0], "--json", "--by", "agent:release-keeper")
    assert code == 0, err


def test_fact_lines_cut_long_lines_between_words_and_keep_at_most_four():
    long = " ".join(["word"] * 120)  # 599 characters
    out = rk.fact_lines([long, long])
    assert len(out) == rk.FACTS_MAX and all(len(f) <= rk.FACT_MAX for f in out)
    assert out[-1].endswith("...") and not any(f.startswith(" ") or f.endswith(" w") for f in out)
    assert rk.fact_lines(["", "  a   b "]) == ["a b"]


def test_a_refused_deploy_card_falls_back_to_the_card_without_facts(tmp_path, monkeypatch):
    w, asked = real_world(
        tmp_path,
        monkeypatch,
        [refused("Refused: A --fact is one line"), subprocess.CompletedProcess([], 0, '{"id":"q4"}', "")],
    )
    dep = {"n": 82, "what": "publish and relay", "sha": DEV, "prep": R82}
    assert rk.deploy_answered(w, {}, "ORCH-79", dep) == ["deploy: deploy card asked"]
    assert dep["qid"] == "q4" and "ask_error" not in dep and "ask_next" not in dep
    assert "--fact" in asked[0] and "--fact" not in asked[1]


def test_a_deploy_card_not_saved_keeps_the_reason_and_is_retried_after_growing_waits(tmp_path, monkeypatch):
    w, asked = real_world(tmp_path, monkeypatch, [refused() for _ in range(10)])
    dep = {"n": 80, "what": "publish and relay", "sha": DEV, "prep": R82}
    out = rk.deploy_answered(w, {}, "ORCH-79", dep)
    assert "at most 40 words" in dep["ask_error"] and "Refused:" not in dep["ask_error"]
    assert "it will be retried" in out[0] and len(asked) == 2  # the card, then the card without facts
    assert "next try" in rk.deploy_answered(w, {}, "ORCH-79", dep)[0] and len(asked) == 2
    waits = []
    for _ in range(4):  # the wait is over: the next pass tries again; never given up after three
        dep["ask_next"] = (rk.now() - rk.timedelta(seconds=1)).isoformat()
        before = rk.now()
        rk.deploy_answered(w, {}, "ORCH-79", dep)
        waits.append(round((rk.ts(dep["ask_next"]) - before).total_seconds() / 60))
    assert dep["ask_attempts"] == 5 and len(asked) == 10
    assert waits == [60, 240, 240, 240]


def test_a_deploy_done_by_hand_while_the_card_was_not_saved_ends_the_wait(tmp_path, monkeypatch):
    w, asked = real_world(tmp_path, monkeypatch, [])
    monkeypatch.setattr(w, "running", lambda part, sha: {"at": "2026-12-14T06:37:00+00:00"})
    st = {"deploy": {"n": 82, "what": "publish and relay", "sha": DEV, "ask_attempts": 3, "ask_error": "x"}}
    out = rk.deploy_answered(w, st, "ORCH-79", st["deploy"])
    assert st["deploy"] is None and asked == [] and "already runs release 82" in out[0]


# ORCH-3322: at most one walk set a day; a later cut that day relies on the day's set
OLDCUT = "a" * 40


def day_set(day=None, n=31, sha=OLDCUT):
    return {"day": day or rk.today(), "n": n, "sha": sha, "walks": started(at=rk.now().isoformat())}


def test_the_first_cut_of_the_day_starts_its_walks_and_is_the_days_set(tmp_path):
    out = go_walks(tmp_path, state={"release": gate()}, open_release={"number": 9031}, prs=pr())
    assert len([d for d in out["did"] if d.startswith("ticket:")]) == 3
    wd = out["state"]["walk_day"]
    assert (wd["day"], wd["n"], wd["sha"]) == (rk.today(), 31, DEV) and set(wd["walks"]) == {
        "install",
        "services",
        "clickthrough",
    }


def test_a_second_cut_the_same_day_gets_no_walks_and_waits_for_the_days_set(tmp_path):
    st = {"release": gate(n=32), "walk_day": day_set()}
    out = go_walks(tmp_path, state=st, open_release={"number": 9031}, prs=pr())
    assert not [d for d in out["did"] if d.startswith("ticket:")]
    rel = out["state"]["release"]
    assert rel.get("walks") is None and rel["walks_from"]["n"] == 31
    assert any("relies on today's walk set, the walks of release 31" in ln for ln in out["lines"])
    assert "waits for the walks" in out["lines"][-1] and "of release 31" in out["lines"][-1]


def test_the_merge_card_names_the_walked_release_it_relies_on(tmp_path):
    res = {"31": {k: result(commit=OLDCUT[:12]) for k in ("install", "services", "clickthrough")}}
    st = {"release": gate(n=32), "walk_day": day_set()}
    w = rk.World(
        None,
        cfg(tmp_path, walks=WALKS),
        {
            "heads": {"develop": DEV, "main": MAIN, "unreleased": UN3},
            "last_release": 31,
            "open_release": {"number": 9031},
            "prs": pr(),
            "walk_results": res,
        },
        known=KNOWN,
    )
    rk.pass_once(w, st, "ORCH-79", None)
    assert "card:release 32" in w.did and not [d for d in w.did if d.startswith("ticket:")]
    ask = w.asked[0]
    assert ask[1] == "Merge release 32 into main?"  # one short question; the proof is on the card (ORCH-4076)
    proof = " ".join(ask[i + 1] for i, a in enumerate(ask) if a == "--fact")
    assert proof.startswith("No walks of its own")
    assert f"release 31 (commit {OLDCUT[:12]})" in proof and "install (ORCH-1)" in proof


def test_a_recut_of_the_days_walked_release_relies_on_its_first_cut(tmp_path):
    """The same number cut again from a newer develop: the walks of the first cut count, by their commit."""
    res = {"31": {k: result(commit=OLDCUT[:12]) for k in ("install", "services", "clickthrough")}}
    out = go_walks(
        tmp_path,
        state={"release": gate(), "walk_day": day_set()},
        open_release={"number": 9031},
        prs=pr(),
        walk_results=res,
    )
    assert out["did"] == ["card:release 31", "tend-releases"]


def test_a_failed_day_set_holds_the_second_cut_without_a_red_ticket(tmp_path):
    res = {"31": {"install": result("fail", commit=OLDCUT[:12], line="Factory refuses every order")}}
    out = go_walks(
        tmp_path,
        state={"release": gate(n=32), "walk_day": day_set()},
        open_release={"number": 9031},
        prs=pr(),
        walk_results=res,
    )
    assert out["did"] == []
    assert "walks itself on the next day" in out["lines"][-1] and "Factory refuses" in out["lines"][-1]


def test_on_the_next_day_a_release_whose_set_did_not_pass_walks_itself(tmp_path):
    res = {"31": {"install": result("fail", commit=OLDCUT[:12])}}
    old = day_set(day="2020-01-01")
    out = go_walks(
        tmp_path,
        state={"release": gate(n=32, walks_from=old), "walk_day": old},
        open_release={"number": 9031},
        prs=pr(),
        walk_results=res,
    )
    assert out["did"] == [f"ticket:Release 32: {k} walk" for k in ("install", "services", "clickthrough")]
    rel = out["state"]["release"]
    assert "walks_from" not in rel and out["state"]["walk_day"]["n"] == 32
    assert any("did not pass on 2020-01-01" in ln for ln in out["lines"])


def test_a_set_that_passed_is_relied_on_after_its_day_too(tmp_path):
    res = {"31": {k: result(commit=OLDCUT[:12]) for k in ("install", "services", "clickthrough")}}
    old = day_set(day="2020-01-01")
    out = go_walks(
        tmp_path,
        state={"release": gate(n=32, walks_from=old), "walk_day": old},
        open_release={"number": 9031},
        prs=pr(),
        walk_results=res,
    )
    assert out["did"] == ["card:release 32", "tend-releases"]


def test_dropping_the_days_walked_release_keeps_its_walks_going(tmp_path):
    bad = [{"name": "macos", "status": "COMPLETED", "conclusion": "FAILURE"}, ROLLUP_DONE]
    walks = started(at=rk.now().isoformat())
    out = go_walks(
        tmp_path,
        state={"release": gate(walks=walks)},
        open_release={"number": 9031},
        prs=pr(checks=bad),
        heads={"develop": "e" * 40, "main": MAIN, "unreleased": UN3},
    )
    assert out["did"][0] == "close:release 31 PR 9031" and not [d for d in out["did"] if "drop-walk" in d]
    assert len([d for d in out["did"] if d.startswith("note:")]) == 3
    assert out["state"]["release"] is None and out["state"]["walk_day"]["sha"] == DEV
    assert all("release 31 is dropped" in d for d in out["did"] if d.startswith("note:"))


def test_a_fix_release_never_touches_the_days_set(tmp_path):
    st = {"walk_day": day_set()}
    w = rk.World(None, cfg(tmp_path, walks=WALKS), {}, known=KNOWN)
    assert rk.start_walks(w, {"n": "31.1", "fix": 7, "sha": DEV}, st) == []
    assert set(st) == {"walk_day"} and st["walk_day"]["n"] == 31


def test_a_release_closed_before_the_day_set_was_kept_still_keeps_todays_walks(tmp_path):
    """State from before ORCH-3322 (walks, no walk_day) closed by someone: today's walks go on."""
    walks = started(at=rk.now().isoformat())
    out = go_walks(tmp_path, state={"release": gate(walks=walks)}, open_release=None, prs=pr("CLOSED"))
    assert not [d for d in out["did"] if d.startswith("drop-walk")]
    assert out["state"]["walk_day"]["n"] == 31 and out["state"]["release"] is None


# ---- ORCH-3381: release 70 (7 Dec) waited 4 h on "ci pending" although both test runs were green

REL70 = Path(__file__).parent / "fixtures" / "releasekeeper" / "release-70-2026-12-07.json"
SHA70 = "54e57592e62335b7bfac3525f41e0678d7e78b2e"


def release_70():
    """The run and job lists GitHub gave for release-test/70-54e57592 (recorded): ci's 'route' job still says
    in_progress, with conclusion success, in a run that completed success."""
    rec = json.loads(REL70.read_text(encoding="utf-8"))
    rel = {
        "n": 70,
        "sha": SHA70,
        "phase": "testing",
        "dispatched_at": "2026-12-07T11:01:00+00:00",
        "test_branch": "release-test/70-54e57592",
        "unreleased": UN3,
    }
    return rec, rel


def test_release_70_recorded_runs_still_show_the_stale_job():
    rec, _ = release_70()
    stale = [j for j in rec["jobs"]["47805917327"] if j["status"] != "completed"]
    assert stale == [{"name": "route", "status": "in_progress", "conclusion": "success"}]


def test_release_70_green_test_runs_are_cut_at_once(tmp_path, capsys, monkeypatch):
    at(monkeypatch, "2026-12-07T11:20:00+00:00")  # the first pass after both runs ended
    rec, rel = release_70()
    out = go(
        tmp_path,
        capsys,
        heads={"develop": SHA70, "main": MAIN, "unreleased": UN3},
        state={"release": rel},
        runs=rec["runs"],
        jobs=rec["jobs"],
    )
    assert "pending" not in " ".join(out["lines"])
    assert [d.split(":")[0] for d in out["did"]] == ["drop-test-branch", "cut"], out
    assert out["state"]["release"]["phase"] == "gate"


def test_a_job_still_running_without_a_conclusion_keeps_the_run_pending(tmp_path, capsys, monkeypatch):
    at(monkeypatch, "2026-12-07T11:20:00+00:00")
    rec, rel = release_70()
    for j in rec["jobs"]["47805917327"]:
        if j["name"] == "route":
            j["conclusion"] = ""
    out = go(tmp_path, capsys, state={"release": rel}, runs=rec["runs"], jobs=rec["jobs"])
    assert out["did"] == [] and "ci pending, e2e green on 54e57592" in out["lines"][0]


def test_a_stale_failed_job_still_makes_the_run_red():
    w = rk.World(
        None,
        cfg(Path("/nonexistent")),
        {
            "runs": {"ci.yml": [run(DEV, "workflow_dispatch", rid=7)]},
            "jobs": {"7": [job("mobile / test", "failure", "in_progress")]},
        },
        known=KNOWN,
    )
    assert rk.run_state(w, "ci.yml", DEV, None, ("workflow_dispatch",), KNOWN)[0] == "red"


def test_a_github_timeout_on_the_test_runs_is_said_never_pending(tmp_path, capsys, monkeypatch):
    at(monkeypatch, "2026-12-07T11:20:00+00:00")
    rec, rel = release_70()
    out = go(
        tmp_path,
        capsys,
        state={"release": rel},
        runs=rec["runs"],
        jobs=rec["jobs"],
        jobs_fail={"47805917327": "GitHub did not answer in 120 s for the jobs of run 47805917327"},
    )
    line = out["lines"][0]
    assert "did not answer in 120 s" in line and "pending" not in line, line
    assert out["did"] == [] and out["state"]["release"]["phase"] == "testing"
    assert out["state"]["release"]["test_branch"] == "release-test/70-54e57592"  # kept, not dropped


def test_a_gh_timeout_reading_jobs_becomes_a_timeout_message(tmp_path, monkeypatch):
    w = rk.World(None, cfg(tmp_path), None, known=KNOWN)

    def slow(args):
        raise subprocess.TimeoutExpired(args, 120)

    monkeypatch.setattr(w, "_gh_json", slow)
    assert w.jobs(5) is None  # the tolerant readers keep their old answer
    with pytest.raises(Refused, match="GitHub did not answer in 120 s for the jobs of run 5"):
        w.jobs(5, strict=True)


# ---- orch Companion release offer (ORCH-3397)

COMP = dict(
    state={"release": None},
    open_release=None,
    companion_tag="companion-v0.3.0",
    changed=["companion/mac/menu.swift", "relay/src/main.rs"],
    merged_between=[
        {"pr": 3996, "sha": "a" * 40, "files": ["companion/mac/menu.swift"]},
        {"pr": 4001, "sha": "b" * 40, "files": ["workspace/src/orch/cli.py"]},
    ],
    pr_titles={"3996": "orch Companion: slimmer menu"},
)


def merged_release(tmp_path, **sim):
    return go(
        tmp_path, None, **{**COMP, "state": {"release": gate(phase="card")}, "prs": pr("MERGED"), **sim}
    )


def test_companion_changes_open_one_release_ticket_with_the_change_list(tmp_path, monkeypatch):
    seen = {}
    real = rk.World.new_ticket

    def spy(self, parent, title, note, done_when, **kw):
        seen.update(parent=parent, title=title, note=note, done_when=done_when, **kw)
        return real(self, parent, title, note, done_when, **kw)

    monkeypatch.setattr(rk.World, "new_ticket", spy)
    out = merged_release(tmp_path)
    assert "ticket:Companion 0.3.1 release" in out["did"]
    assert seen["title"] == "Companion 0.3.1 release" and seen["parent"] == "ORCH-79"
    assert "#3996 orch Companion: slimmer menu" in seen["note"] and "#4001" not in seen["note"]
    assert "COMPANION_VERSION=0.3.1" in seen["note"] and "companion-v0.3.0" in seen["note"]
    assert seen["start"] is False  # signing is the owner's step: no helper starts by itself
    assert "companion-v0.3.1" in seen["done_when"]
    note = next(d for d in out["did"] if d.startswith("note:"))
    assert note.startswith("note:Release 31 is on main")
    assert "companion changes since companion-v0.3.0: ticket" in out["lines"][0]


def test_no_companion_change_opens_no_companion_ticket(tmp_path):
    out = merged_release(tmp_path, changed=["relay/src/main.rs"])
    assert not [d for d in out["did"] if "Companion" in d]
    assert "companion" not in out["lines"][0].lower()


def test_no_companion_tag_yet_opens_nothing(tmp_path):
    out = merged_release(tmp_path, companion_tag=None)
    assert not [d for d in out["did"] if "Companion" in d]


def test_an_open_companion_release_ticket_gets_a_note_not_a_second_ticket(tmp_path):
    open_one = {"id": "t_c1", "key": "ORCH-900", "title": "Companion 0.3.1 release", "status": "ready"}
    out = merged_release(tmp_path, tickets=[open_one])
    assert not [d for d in out["did"] if d.startswith("ticket:")]
    assert any(
        d.startswith("note:Release 31 brought Companion changes since companion-v0.3.0:\n- #3996")
        for d in out["did"]
    )
    assert "added to the open ORCH-900" in out["lines"][0]


def test_a_finished_companion_release_ticket_does_not_stop_the_next_one(tmp_path):
    old = {"id": "t_c0", "key": "ORCH-800", "title": "Companion 0.3.0 release", "status": "done"}
    out = merged_release(tmp_path, tickets=[old])
    assert "ticket:Companion 0.3.1 release" in out["did"]


def test_a_tag_off_develop_lists_the_commit_subjects(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        rk.World, "new_ticket", lambda self, p, t, note, d, **kw: seen.setdefault("note", note)
    )
    merged_release(tmp_path, merged_between=None, companion_log=["Companion: fix the record button"])
    assert "- Companion: fix the record button" in seen["note"]


def test_the_newest_companion_tag_is_picked_by_version_not_by_name():
    tags = ["companion-v0.9.0", "companion-v0.10.0", "companion-v0.2.1", "companion-vx"]
    assert (
        max([t for t in tags if rk.COMPANION_TAG.match(t)], key=rk.companion_version) == "companion-v0.10.0"
    )


def test_no_named_pull_request_falls_back_to_the_commit_subjects(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        rk.World, "new_ticket", lambda self, p, t, note, d, **kw: seen.setdefault("note", note)
    )
    merged_release(tmp_path, merged_between=[], companion_log=["Companion: menu text"])
    assert "- Companion: menu text" in seen["note"]


# ---- ORCH-5447: a dry run never calls a release "failed", and a refused Merge card is said
def dry_pass(tmp_path, monkeypatch, **sim):
    """One dry pass on the sim's reads, with the cut itself going the real dry way (nothing is run)."""

    def real_cut(name):
        orig = getattr(rk.World, name)

        def cut(self, *a):
            was, self.sim = self.sim, None
            try:
                return orig(self, *a)
            finally:
                self.sim = was

        monkeypatch.setattr(rk.World, name, cut)

    real_cut("cut")
    real_cut("cut_fix")
    sim.setdefault("heads", {"develop": DEV, "main": MAIN, "unreleased": UN3})
    sim.setdefault("last_release", 30)
    w = rk.World(None, cfg(tmp_path), sim, dry=True, known=KNOWN)
    return rk.pass_once(w, {}, "ORCH-79", None), w.did


def test_a_dry_run_says_the_release_would_be_cut(tmp_path, monkeypatch):
    green = {"ci.yml": [run(DEV, "schedule")], "e2e.yml": [run(DEV, "schedule")]}
    lines, did = dry_pass(tmp_path, monkeypatch, runs=green)
    assert f"release 31: would be cut from {DEV[:8]}" in lines
    assert not any("fail" in x for x in lines)
    assert did == [f"cut:release 31 from {DEV[:8]}"]


def test_a_real_cut_that_gave_nothing_still_says_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(rk.World, "cut", lambda *a: None)
    green = {"ci.yml": [run(DEV, "schedule")], "e2e.yml": [run(DEV, "schedule")]}
    assert "release 31: cut failed (see the log)" in go(tmp_path, runs=green)["lines"]


def refused_card(tmp_path, state, error="Refused: This ticket is closed."):
    return go(
        tmp_path,
        state=state,
        open_release={"number": 9031},
        prs=pr(),
        ask={"returncode": 2, "stdout": "", "stderr": error},
    )


def test_a_refused_merge_card_is_kept_and_written_on_the_release_ticket_once(tmp_path):
    one = refused_card(tmp_path, {"release": gate()})
    rel = one["state"]["release"]
    assert rel["phase"] == "gate" and rel["card_error"] == "This ticket is closed."
    assert rel["card_at"] and rel["url"].endswith("/9031")
    assert any("the Merge card was refused" in x for x in one["lines"])
    assert [d for d in one["did"] if d.startswith("note:Release 31 is green")]
    two = refused_card(tmp_path, one["state"])
    assert not [d for d in two["did"] if d.startswith("note:")]
    assert two["state"]["release"]["card_at"] == rel["card_at"]


def test_a_saved_merge_card_forgets_the_refusal(tmp_path):
    state = {"release": gate(card_error="x", card_at="2026-12-24T00:00:00+00:00")}
    out = go(tmp_path, state=state, open_release={"number": 9031}, prs=pr())
    rel = out["state"]["release"]
    assert rel["phase"] == "card" and "card_error" not in rel and "card_at" not in rel


def test_a_refusal_is_forgotten_once_the_checks_run_again(tmp_path):
    state = {"release": gate(card_error="x", card_at="2026-12-24T00:00:00+00:00")}
    busy = [{"name": "t", "status": "IN_PROGRESS"}, ROLLUP_DONE]
    out = go(tmp_path, state=state, open_release={"number": 9031}, prs=pr(checks=busy))
    assert "card_error" not in out["state"]["release"]


def test_a_status_github_still_expects_is_not_a_failed_check():
    """ORCH-5068: an expected status counted as red: the release's failed jobs were run again and a fix
    ticket opened for a check that had not reported yet."""
    rollup = [
        {"context": "x", "state": "EXPECTED", "targetUrl": "https://github.com/o/r/actions/runs/7"},
        {"name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"},
    ]
    assert rk.failed_checks(rollup) == []
    assert rk.failed_runs(rollup) == []


def test_the_release_note_names_what_needed_a_second_try(tmp_path, capsys, monkeypatch):
    notes = []
    monkeypatch.setattr(rk.World, "note", lambda self, ref, text: notes.append(text))
    go(
        tmp_path,
        capsys,
        state={"release": gate(phase="card", second_try=["e2e (2/2)", "mobile / test"])},
        open_release=None,
        prs=pr("MERGED"),
    )
    assert "\nGreen only on the second try: e2e (2/2), mobile / test." in notes[-1]


# ---- ORCH-6436: a run that was only cancelled is not red
def _off_jobs(*extra):
    return {
        "77": [
            {**job("mobile / test (1/2)", "cancelled"), "databaseId": 601},
            {**job("workspace / test (ubuntu-latest, 1/2)"), "databaseId": 602},
            job("gate", "failure"),
            *extra,
        ]
    }


def test_a_cancelled_release_run_drops_the_release_and_opens_no_ticket(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": in_testing()},
        runs=_red_ci_runs(),
        jobs=_off_jobs(),
        called_off=[601],
    )
    assert not any(d.startswith(("ticket:", "rerun:")) for d in out["did"])
    assert out["state"]["release"] is None and not out["state"].get("skip_sha")
    assert out["state"]["cancelled_sha"] == DEV
    assert "cancelled, not red" in out["lines"][-1]


def test_the_same_commit_cancelled_twice_waits_for_develop_to_move(tmp_path, capsys):
    out = go(
        tmp_path,
        capsys,
        state={"release": in_testing(), "cancelled_sha": DEV},
        runs=_red_ci_runs(),
        jobs=_off_jobs(),
        called_off=[601],
    )
    assert out["state"]["skip_sha"] == DEV
    assert not any(d.startswith("ticket:") for d in out["did"])


@pytest.mark.parametrize(
    "extra, off",
    [
        ([{**job("brand", "failure"), "databaseId": 603}], [601, 603]),  # something really failed
        ([{**job(WIN12, "cancelled"), "databaseId": 604}], [601]),  # no cancel note: a time limit
        (
            [{**job("brand", "cancelled"), "databaseId": 605, "steps": [{"conclusion": "failure"}]}],
            [601, 605],
        ),
    ],
)
def test_a_cancel_next_to_anything_else_stays_red(tmp_path, extra, off):
    w = world(tmp_path, runs=_red_ci_runs(), jobs=_off_jobs(*extra), called_off=off)
    assert rk.run_state(w, "ci.yml", DEV, None, ("workflow_dispatch",), {})[0] == "red"


def test_a_cancel_still_ending_other_jobs_is_pending(tmp_path):
    w = world(
        tmp_path,
        runs=_red_ci_runs(),
        jobs=_off_jobs(job("brand", None, "in_progress")),
        called_off=[601],
    )
    assert rk.run_state(w, "ci.yml", DEV, None, ("workflow_dispatch",), {})[0] == "pending"


def test_a_cancelled_develop_push_opens_no_ticket(tmp_path):
    runs = {"ci.yml": [run(G1, "push", conclusion="cancelled", rid=77)]}
    w = world(tmp_path, runs=runs, jobs=_off_jobs(), called_off=[601])
    assert rk.develop_red(w, {}, "ORCH-79") == [] and w.did == []


@pytest.mark.parametrize(
    "rec, real",
    [
        (None, False),
        ({"phase": "cancelled"}, False),
        ({"phase": "cancelled", "last": True}, True),
        ({"phase": "stopped"}, True),
        ({"phase": "gave-up"}, True),
    ],
)
def test_only_a_hang_the_keeper_gave_up_on_is_a_real_red(rec, real):
    assert rk.cihang.gave_up({"hung": {"7": rec} if rec else {}}, 7) is real


def test_a_failed_job_is_red_without_any_cancel_note_being_read(tmp_path, monkeypatch):
    jobs = _off_jobs({**job("brand", "failure"), "databaseId": 603})
    w = world(tmp_path, runs=_red_ci_runs(), jobs=jobs)
    monkeypatch.setattr(rk.cicancel, "called_off", lambda w, job_id: None)
    assert rk.run_state(w, "ci.yml", DEV, None, ("workflow_dispatch",), {})[0] == "red"


# ---- ORCH-6977 (#5758): another workspace installs the server releases; the keeper holds no server key
LIVE = "7" * 40  # what the health pages name
HEALTH = "relay=https://relay.example.com/health,publish=https://publish.example.com/health"


def handed(tmp_path, st, pages=HEALTH, **sim):
    """One pass with github.release_deploy_by set."""
    sim.setdefault("heads", dict(IDLE))
    sim.setdefault("last_release", 30)
    st = json.loads(json.dumps(st))
    w = rk.World(
        None, cfg(tmp_path, deploy_by="Operations", server_health=pages), json.loads(json.dumps(sim))
    )
    lines = rk.pass_once(w, st, "ORCH-79", None)
    return json.loads(json.dumps({"state": st, "did": w.did, "lines": lines}, default=str))


def install_release(tmp_path, **sim):
    return handed(
        tmp_path,
        {"release": gate(phase="card")},
        open_release=None,
        prs=pr("MERGED"),
        changed=["relay/src/main.rs"],
        built=BUILT,
        fetched=FETCHED,
        **sim,
    )


def dep_asked_card(**kw):
    return {"n": 31, "what": "relay", "sha": DEV, "qid": "q7", "by": "Operations", "prep": {}, **kw}


def answered(word):
    q = {"id": "q7", "text": "Release 31 changed the relay server.", "answer": word, "answered_by": "human:o"}
    return {"ORCH-79": {"id": "t1", "questions": [q]}}


def test_without_a_server_key_the_card_asks_to_hand_the_install_over(tmp_path):
    out = install_release(tmp_path, host_problem="the deploy key is not there", health={"relay": LIVE})
    dep = out["state"]["deploy"]
    assert "deploy-card:relay" in out["did"] and dep["by"] == "Operations" and "host" not in dep
    args = rk.deploy_card_args("ORCH-79", dep)
    q = "Release 31 changed the relay server. Shall I ask the Operations workspace to install it?"
    assert args[1] == q
    assert [args[i + 1] for i, a in enumerate(args) if a == "--option"] == [
        "Ask Operations now",
        "Already deployed",
        "Later",
    ]
    assert not any("ssh" in a for a in args)


@pytest.mark.parametrize("sim", [{"same_tree": {"relay": [LIVE]}}, {"older": {LIVE: [DEV]}}])
def test_no_card_when_the_health_page_names_this_release_or_a_newer_one(tmp_path, sim):
    out = install_release(tmp_path, health={"relay": LIVE}, **sim)
    assert not out["state"].get("deploy") and not any(d.startswith("deploy-card") for d in out["did"])
    assert f"deployed:relay {LIVE[:8]}" in out["did"]


def test_the_card_says_when_a_server_version_could_not_be_read(tmp_path):
    dep = install_release(tmp_path)["state"]["deploy"]
    line = rk.prep_line("relay", dep["prep"]["relay"])
    assert "could not be read from its health page" in line and "ssh" not in line


def test_the_owners_yes_sends_one_request_and_waits_for_the_server(tmp_path):
    st = {"deploy": dep_asked_card()}
    out = handed(tmp_path, st, ticket=answered("Ask Operations now"))
    assert [d for d in out["did"] if d.startswith("send:")] == ["send:Operations release 31"]
    assert out["state"]["deploy"]["asked"]
    again = handed(tmp_path, out["state"], ticket=answered("Ask Operations now"))
    assert again["did"] == [] and any("does not run release 31 yet" in x for x in again["lines"])
    done = handed(tmp_path, out["state"], health={"relay": DEV})
    assert done["state"]["deploy"] is None and f"deployed:relay {DEV[:8]}" in done["did"]


def test_without_a_health_page_the_sent_request_ends_the_wait(tmp_path):
    out = handed(tmp_path, {"deploy": dep_asked_card()}, pages=None, ticket=answered("Ask Operations now"))
    assert out["state"]["deploy"] is None and "send:Operations release 31" in out["did"]


def test_a_request_that_could_not_be_sent_is_tried_again_later(tmp_path):
    failed = {"returncode": 2, "stdout": "", "stderr": "Refused: Operations has not allowed this"}
    w = rk.World(None, cfg(tmp_path, deploy_by="Operations"))
    sent = []
    w.orch = lambda a: sent.append(a) or subprocess.CompletedProcess(a, **failed)
    w.ticket = lambda role: answered("Ask Operations now")["ORCH-79"]
    w.running = lambda part, sha: None
    st = {"deploy": dep_asked_card()}
    out = rk.deploy_answered(w, st, "ORCH-79", st["deploy"])
    assert "not sent to Operations" in out[0] and "asked" not in st["deploy"]
    assert st["deploy"]["send_error"] == "Operations has not allowed this"
    assert "next try" in rk.deploy_answered(w, st, "ORCH-79", st["deploy"])[0] and len(sent) == 1
    assert sent[0][:3] == ["relay", "send", "Operations"]
    assert sent[0][sent[0].index("--ticket") + 1] == "ORCH-79"


def test_no_request_when_the_server_got_the_release_before_the_yes_was_read(tmp_path):
    st = {"deploy": dep_asked_card()}
    out = handed(tmp_path, st, ticket=answered("Ask Operations now"), health={"relay": DEV})
    assert out["state"]["deploy"] is None and not any(d.startswith("send:") for d in out["did"])


def test_a_deploy_that_waited_for_a_key_is_asked_or_closed(tmp_path):
    st = {"deploy": {"n": 31, "what": "relay", "sha": DEV, "prep": {}, "host": "the deploy key is not there"}}
    card = handed(tmp_path, st, health={"relay": LIVE})
    assert card["did"] == ["deploy-card:relay"] and card["state"]["deploy"]["by"] == "Operations"
    gone = handed(tmp_path, st, health={"relay": DEV})
    assert gone["state"]["deploy"] is None and not any(d.startswith("deploy-card") for d in gone["did"])


def test_the_request_names_what_to_install_and_passes_the_secret_check(tmp_path):
    dep = dep_asked_card(
        what="publish and relay",
        sha="6c0e4adbf751ae61c2594e7a3902515e31b0810c",
        prep={
            "relay": {
                "ready": True,
                "run": 53037825351,
                "sha256": "ac9044d4f7a6de3b77a16d7a86908defc355cbfaf935bb146a5faef1ca7eff5d",
                "commit": "6c0e4adbf751ae61c2594e7a3902515e31b0810c",
                "needs": ["data changes: schema.txt", "service files: INSTALL.md"],
            },
            "publish": {"ready": False, "why": "fetch failed"},
        },
    )
    text, summary = rk.releasehandover.message(dep, "ORCH-79", "o/r", rk.releasehandover.health_urls(HEALTH))
    for part in ("ORCH-79", "53037825351", "ac9044d4", "schema.txt", "answers: ok 6c0e4adb", "publish: no"):
        assert part in text
    assert len(summary) <= 200
    assert rk.World(None, cfg(tmp_path)).secret_free(text)


def test_the_health_page_is_read_and_only_a_known_commit_counts(tmp_path, monkeypatch):
    repo = tmp_path / "clone"
    (repo / "relay").mkdir(parents=True)

    def git(*a):
        env = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        r = subprocess.run(["git", "-C", str(repo), *env, *a], capture_output=True, text=True, check=True)
        return r.stdout.strip()

    def commit(text):
        (repo / "relay" / "main.rs").write_text(text)
        git("add", "-A")
        git("commit", "-qm", text)
        return git("rev-parse", "HEAD")

    git("init", "-q")
    old, new = commit("one"), commit("two")
    says = {}

    def urlopen(url, timeout):
        if says.get("now") is None:
            raise OSError("no answer")
        return io.BytesIO(says["now"].encode())

    monkeypatch.setattr(rk.releasehandover.urllib.request, "urlopen", urlopen)

    def running(release):
        w = rk.World(None, cfg(tmp_path, deploy_by="Operations", server_health=HEALTH))
        return w.running("relay", release)

    says["now"] = f"ok {new[:8]}\n"
    assert running(new)["sha"] == new and running(old)["sha"] == new  # this release, or a newer one
    says["now"] = f"ok {old[:8]}"
    assert running(new) is None
    for unknown in ("ok 0123abcd", "ok", "<html>ok</html>", None):
        says["now"] = unknown
        assert running(new) is None  # no record either: the person is asked


@pytest.mark.parametrize(
    "key,value",
    [
        ("github.release_deploy_by", "two words"),
        ("github.release_server_health", "relay=http://relay.example.com/health"),
        ("github.release_server_health", "https://relay.example.com/health"),
    ],
)
def test_the_handover_settings_refuse_what_they_cannot_use(proj, key, value):
    with pytest.raises(rk.Refused):
        rk.set_setting(proj, key, value)


def open_card(tmp_path, **sim):
    q = {"id": "q7", "text": "Release 31 changed the relay server. Deploy it to production now?"}
    return go(
        tmp_path,
        state={"deploy": {"n": 31, "what": "relay", "sha": DEV, "qid": "q7"}},
        heads={"develop": MAIN, "main": MAIN, "unreleased": []},
        ticket={"ORCH-79": {"questions": [q]}},
        **sim,
    )


def test_an_open_card_is_taken_back_once_the_server_runs_the_release(tmp_path):
    out = open_card(tmp_path, deployed={"relay": {"sha": "5" * 40}}, same_tree={"relay": ["5" * 40]})
    assert "take-back:q7" in out["did"] and out["state"]["deploy"] is None


def test_an_open_card_stays_while_the_server_runs_an_older_program(tmp_path):
    out = open_card(tmp_path, deployed={"relay": {"sha": "4" * 40}}, same_tree={"relay": []})
    assert "take-back:q7" not in out["did"] and out["state"]["deploy"]["qid"] == "q7"


def test_a_card_for_another_installer_says_nothing_about_the_server_key():
    dep = {"n": 31, "what": "relay", "by": "Management", "prep": {"relay": {"ready": True, "prod": None}}}
    assert "ssh" not in " ".join(rd.deploy_card_args("ORCH-79", dep))
