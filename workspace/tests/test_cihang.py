"""A CI job that hangs past its time limit is cancelled and run once more by the release keeper (ORCH-3395).

Tested with the recorded job list of develop ci run 47788783405 (7 Dec, 'mobile / test' hung after GitHub lost
the runner) and the jobs block of its workflow files at that commit (tests/fixtures/cihang)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from orch import cihang
from orch import releasekeeper as rk

FIX = Path(__file__).parent / "fixtures" / "cihang"
REC = json.loads((FIX / "run-47788783405.json").read_text())
RID = str(REC["run"]["databaseId"])
FILES = {f".github/workflows/{p.name}": p.read_text() for p in FIX.glob("*.yml")}
DEV, MAIN = "d" * 40, "m" * 40


def at(hh_mm: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-07T{hh_mm}:00+00:00")


def limits():
    return cihang.job_limits(FILES.get, "ci.yml")


def test_limits_come_from_the_recorded_workflow_files():
    lim = limits()
    assert cihang.limit_of("mobile / test", lim) == 90  # ci.yml 'mobile' calls mobile.yml 'test'
    assert cihang.limit_of("runner-watch", lim) == 90
    assert cihang.limit_of("light", lim) == 30  # a comment after the number
    assert cihang.limit_of("addons / dashboard", lim) == 10
    assert cihang.limit_of("workspace / windows-standard-user", lim) == 15
    # an expression as the limit, a name made of expressions: GitHub's default, never an early cancel
    assert cihang.limit_of("workspace / test (macos-latest, 2/5)", lim) == cihang.DEFAULT_LIMIT_MIN
    assert cihang.limit_of("no such job", lim) == cihang.DEFAULT_LIMIT_MIN
    assert cihang.limit_of("Build and test", lim) == cihang.DEFAULT_LIMIT_MIN  # a step's name is no job


def test_a_matrix_job_and_a_longer_name_are_told_apart():
    text = "jobs:\n  t:\n    timeout-minutes: 7\n  t-long:\n    timeout-minutes: 40\n"
    lim = cihang.job_limits({".github/workflows/x.yml": text}.get, "x.yml")
    assert cihang.limit_of("t (ubuntu-latest, 1/3)", lim) == 7
    assert cihang.limit_of("t-long", lim) == 40


def test_an_expression_with_numbers_gives_its_largest():
    # a longer limit on this Mac's runner than on GitHub's machines (ORCH-3901): the hang waits for the longer
    expr = "${{ inputs.mac_jobs_runs_on == '\"ubuntu-24\"' && 15 || 25 }}"  # a number in a string is no limit
    text = f"jobs:\n  ct:\n    timeout-minutes: {expr}\n"
    lim = cihang.job_limits({".github/workflows/x.yml": text}.get, "x.yml")
    assert cihang.limit_of("ct (1/2)", lim) == 25
    text = "jobs:\n  ct:\n    timeout-minutes: ${{ inputs.os == 'ubuntu-90' && 12 || 20 }}\n"
    lim = cihang.job_limits({".github/workflows/x.yml": text}.get, "x.yml")
    assert cihang.limit_of("ct", lim) == 20


def test_an_unreadable_workflow_file_gives_the_default():
    assert cihang.job_limits(lambda p: None, "ci.yml") == []
    assert cihang.hung_jobs(REC["jobs"], [], at("11:10")) == []  # 110 min, under 360 + 15


def test_the_recorded_run_hangs_only_after_the_limit_and_the_grace():
    assert cihang.hung_jobs(REC["jobs"], limits(), at("10:59")) == []  # 99 min: within 90 + 15
    got = cihang.hung_jobs(REC["jobs"], limits(), at("11:10"))
    assert sorted(n for n, _, _ in got) == ["mobile / test", "runner-watch"]
    assert all(lim == 90 and ran > 105 for _, ran, lim in got)


def test_a_job_with_a_conclusion_never_hangs():
    jobs = [{**j, "conclusion": "success"} if j["name"] == "mobile / test" else j for j in REC["jobs"]]
    assert [n for n, _, _ in cihang.hung_jobs(jobs, limits(), at("11:10"))] == ["runner-watch"]


# ---- the keeper's pass


def cfg(tmp_path):
    return rk.Cfg(
        None,
        keeper="ORCH-79",
        repo="severinlindenmann/orch",
        workflows="ci.yml",
        servers="relay",
        clone=str(tmp_path / "clone"),
        run_dir=tmp_path,
    )


def the_run(**over):
    return {**REC["run"], **over}


def jobs_of(**over):
    """The recorded jobs; over: name -> fields to change."""
    return [{**j, **over.get(j["name"], {})} for j in REC["jobs"]]


def stopped_jobs():
    stop = {"status": "completed", "conclusion": "cancelled", "completedAt": "2026-12-07T11:16:00Z"}
    return jobs_of(**{"mobile / test": stop, "runner-watch": stop})


def keeper(tmp_path, monkeypatch, when, runs, jobs, state=None, **sim):
    monkeypatch.setattr(rk, "now", lambda: at(when))
    sim = {
        "heads": {"develop": DEV, "main": MAIN, "unreleased": []},
        "last_release": 30,
        "runs": {"ci.yml": runs},
        "jobs": {RID: jobs},
        "workflow_files": FILES,
        **sim,
    }
    st = json.loads(json.dumps(state or {}))
    w = rk.World(None, cfg(tmp_path), json.loads(json.dumps(sim)), known={})
    lines = rk.pass_once(w, st, "ORCH-79", None)
    return {"state": st, "did": w.did, "lines": lines}


def acts(out, *kinds):
    return [d for d in out["did"] if d.split(":")[0] in kinds]


def test_the_recorded_hang_is_cancelled_with_a_line_on_the_keeper_ticket(tmp_path, monkeypatch):
    early = keeper(tmp_path, monkeypatch, "10:59", [the_run()], REC["jobs"])
    assert not acts(early, "cancel", "rerun", "note") and "hung" not in str(early["state"].get("hung") or "")
    out = keeper(tmp_path, monkeypatch, "11:10", [the_run()], REC["jobs"])
    assert acts(out, "cancel") == [f"cancel:{RID}"] and not acts(out, "rerun")
    assert (
        len(acts(out, "note")) == 1
    )  # the line on the keeper's ticket (the log keeps its first 80 characters)
    line = next(x for x in out["lines"] if "cancelled" in x)
    assert "mobile / test ran 110 min (limit 90)" in line and RID in line
    rec = out["state"]["hung"][RID]
    assert rec["phase"] == "cancelled" and rec["attempt"] == 1 and "mobile / test" in rec["jobs"]


def test_after_the_cancel_its_failed_jobs_run_once_more(tmp_path, monkeypatch):
    first = keeper(tmp_path, monkeypatch, "11:10", [the_run()], REC["jobs"])
    # GitHub has not stopped it yet: no re-run, no second cancel
    wait = keeper(tmp_path, monkeypatch, "11:15", [the_run()], REC["jobs"], first["state"])
    assert not acts(wait, "cancel", "rerun", "force-cancel") and any(
        "waits for GitHub" in x for x in wait["lines"]
    )
    # stopped: the failed jobs once more, a line on the ticket, and no red-develop ticket or second re-run
    gone = the_run(status="completed", conclusion="cancelled")
    out = keeper(tmp_path, monkeypatch, "11:17", [gone], stopped_jobs(), wait["state"])
    assert acts(out, "rerun") == [f"rerun:{RID}"] and not acts(out, "ticket")
    assert len(acts(out, "note")) == 1 and any("run once more" in x for x in out["lines"])
    assert out["state"]["hung"][RID]["phase"] == "rerun"
    # the next pass still reads the old attempt (GitHub is slow to start the new one): no red to act on
    slow = keeper(tmp_path, monkeypatch, "11:20", [gone], stopped_jobs(), out["state"])
    assert not acts(slow, "rerun", "ticket", "cancel")


def test_a_cancel_github_does_not_carry_out_is_forced_once(tmp_path, monkeypatch):
    first = keeper(tmp_path, monkeypatch, "11:10", [the_run()], REC["jobs"])
    late = keeper(tmp_path, monkeypatch, "11:22", [the_run()], REC["jobs"], first["state"])
    assert acts(late, "force-cancel") == [f"force-cancel:{RID}"]
    later = keeper(tmp_path, monkeypatch, "11:40", [the_run()], REC["jobs"], late["state"])
    assert not acts(later, "force-cancel", "cancel", "rerun")


def test_a_second_hang_is_cancelled_and_not_run_again(tmp_path, monkeypatch):
    first = keeper(tmp_path, monkeypatch, "11:10", [the_run()], REC["jobs"])
    gone = the_run(status="completed", conclusion="cancelled")
    rerun = keeper(tmp_path, monkeypatch, "11:17", [gone], stopped_jobs(), first["state"])
    # attempt 2: mobile / test hangs again
    again = jobs_of(
        **{
            "mobile / test": {"startedAt": "2026-12-07T11:18:00Z"},
            "runner-watch": {"status": "completed", "conclusion": "success"},
        }
    )
    two = the_run(attempt=2)
    out = keeper(tmp_path, monkeypatch, "13:05", [two], again, rerun["state"])
    assert acts(out, "cancel") == [f"cancel:{RID}"] and not acts(out, "rerun")
    assert len(acts(out, "note")) == 1 and any(
        "hangs again" in x and "not run again" in x for x in out["lines"]
    )
    rec = out["state"]["hung"][RID]
    assert rec["phase"] == "cancelled" and rec["last"] is True and rec["attempt"] == 2
    # GitHub does not stop it either: force-cancelled once, still never run again
    late = keeper(tmp_path, monkeypatch, "13:20", [two], again, out["state"])
    assert acts(late, "force-cancel") == [f"force-cancel:{RID}"] and not acts(late, "rerun")
    out = late
    # it stopped red: the keeper's normal way (a red-develop ticket), no third attempt
    red = the_run(attempt=2, status="completed", conclusion="cancelled")
    red_jobs = jobs_of(
        **{
            "mobile / test": {"status": "completed", "conclusion": "cancelled"},
            "runner-watch": {"status": "completed", "conclusion": "success"},
        }
    )
    after = keeper(tmp_path, monkeypatch, "13:30", [red], red_jobs, out["state"])
    assert not acts(after, "rerun", "cancel") and acts(after, "ticket")
    assert after["state"]["hung"][RID]["phase"] == "stopped"


def test_someone_else_re_ran_it_first(tmp_path, monkeypatch):
    first = keeper(tmp_path, monkeypatch, "11:10", [the_run()], REC["jobs"])
    fresh = jobs_of(
        **{
            "mobile / test": {"startedAt": "2026-12-07T11:20:00Z"},
            "runner-watch": {"startedAt": "2026-12-07T11:20:00Z"},
        }
    )
    out = keeper(tmp_path, monkeypatch, "11:25", [the_run(attempt=2)], fresh, first["state"])
    assert not acts(out, "rerun", "cancel", "force-cancel") and out["state"]["hung"][RID]["phase"] == "rerun"


def test_a_hung_release_test_run_is_not_judged_red_while_it_runs_again(tmp_path, monkeypatch):
    rel = {
        "n": 31,
        "sha": DEV,
        "phase": "testing",
        "dispatched_at": "2026-12-07T09:19:00+00:00",
        "test_branch": "release-test/31-dddddddd",
        "unreleased": [],
    }
    tr = the_run(event="workflow_dispatch", headBranch="release-test/31-dddddddd", headSha=DEV)
    out = keeper(tmp_path, monkeypatch, "11:10", [tr], REC["jobs"], {"release": rel})
    assert acts(out, "cancel") == [f"cancel:{RID}"]
    gone = {**tr, "status": "completed", "conclusion": "cancelled"}
    nxt = keeper(tmp_path, monkeypatch, "11:17", [gone], stopped_jobs(), out["state"])
    assert acts(nxt, "rerun") == [f"rerun:{RID}"] and not acts(nxt, "ticket")
    assert nxt["state"]["release"] and nxt["state"]["release"]["phase"] == "testing"


@pytest.mark.parametrize("when", ["10:59", "11:10"])
def test_a_finished_run_is_never_touched(tmp_path, monkeypatch, when):
    done = the_run(status="completed", conclusion="success")
    out = keeper(tmp_path, monkeypatch, when, [done], stopped_jobs())
    assert not acts(out, "cancel", "force-cancel") and not out["state"].get("hung")


def test_overlapping_names_take_the_longest_limit():
    text = (
        "jobs:\n  a:\n    name: test (${{ matrix.os }})\n    timeout-minutes: 20\n"
        "  b:\n    name: test (linux)\n    timeout-minutes: 60\n"
    )
    lim = cihang.job_limits({".github/workflows/x.yml": text}.get, "x.yml")
    assert cihang.limit_of("test (linux)", lim) == 60 and cihang.limit_of("test (mac)", lim) == 20


def test_a_refused_cancel_records_nothing_and_is_tried_again(tmp_path, monkeypatch):
    def refused(self, run_id, force=False):
        self.did.append(f"{'force-cancel' if force else 'cancel'}:{run_id} failed")
        return False

    monkeypatch.setattr(rk.World, "cancel_run", refused)
    out = keeper(tmp_path, monkeypatch, "11:10", [the_run()], REC["jobs"])
    assert not out["state"].get("hung") and not acts(out, "note")
    assert any("refused the cancel" in x for x in out["lines"])


def test_a_refused_force_cancel_is_tried_again(tmp_path, monkeypatch):
    first = keeper(tmp_path, monkeypatch, "11:10", [the_run()], REC["jobs"])
    real = rk.World.cancel_run
    monkeypatch.setattr(rk.World, "cancel_run", lambda self, rid, force=False: False)
    late = keeper(tmp_path, monkeypatch, "11:22", [the_run()], REC["jobs"], first["state"])
    assert not late["state"]["hung"][RID].get("forced")
    monkeypatch.setattr(rk.World, "cancel_run", real)
    again = keeper(tmp_path, monkeypatch, "11:30", [the_run()], REC["jobs"], late["state"])
    assert acts(again, "force-cancel") == [f"force-cancel:{RID}"]
