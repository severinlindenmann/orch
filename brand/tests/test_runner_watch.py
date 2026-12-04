"""The runner watch (ORCH-1932 follow-up): jobs that wait for offline runners fall back to GitHub's machines."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import runner_watch as rw

EDGE = ["self-hosted", "Linux", "ARM64", "orch-edge"]
MAC = ["self-hosted", "macOS", "ARM64", "orch-mac"]


def runner(name, labels, status="online", busy=False):
    return {"name": name, "status": status, "busy": busy, "labels": [{"name": x} for x in labels]}


def job(name, labels, status="queued"):
    return {"name": name, "status": status, "labels": labels}


def test_only_queued_self_hosted_jobs_count():
    jobs = [job("a", EDGE), job("b", ["ubuntu-latest"]), job("c", EDGE, "in_progress"), job("runner-watch", EDGE)]
    assert [j["name"] for j in rw.waiting_self_hosted(jobs, "runner-watch")] == ["a"]


def test_a_busy_runner_still_counts_as_there():
    assert rw.stuck([job("a", EDGE)], [runner("e1", EDGE, busy=True)]) == []


def test_an_offline_runner_or_another_label_does_not():
    runners = [runner("e1", EDGE, "offline"), runner("m", MAC)]
    assert [j["name"] for j in rw.stuck([job("a", EDGE), job("b", MAC)], runners)] == ["a"]


def test_falls_back_only_after_ten_minutes_in_a_row():
    w = rw.Watch(grace=600)
    off = [runner("e1", EDGE, "offline")]
    jobs = [job("contracts / validate", EDGE)]
    assert w.step(0, jobs, off) == []
    assert w.step(599, jobs, off) == []
    assert [j["name"] for j in w.step(600, jobs, off)] == ["contracts / validate"]


def test_one_online_answer_starts_the_count_again():
    w = rw.Watch(grace=600)
    jobs = [job("a", EDGE)]
    w.step(0, jobs, [runner("e1", EDGE, "offline")])
    w.step(300, jobs, [runner("e1", EDGE)])  # the API flips back to online for one read
    assert w.step(700, jobs, [runner("e1", EDGE, "offline")]) == []
    assert w.step(1300, jobs, [runner("e1", EDGE, "offline")]) != []


def test_no_waiting_job_never_falls_back():
    w = rw.Watch(grace=0)
    assert w.step(10_000, [job("a", EDGE, "completed")], []) == []


def test_done_when_every_other_job_finished():
    jobs = [job("a", EDGE, "completed"), job("runner-watch", ["ubuntu-latest"], "in_progress")]
    assert rw.others_done(jobs, "runner-watch")
    assert not rw.others_done([*jobs, job("b", EDGE)], "runner-watch")


def _wf(name):
    return (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")


def _job(text, name):
    """The text of one top-level job in a workflow (plain text: brand's CI job has no YAML library)."""
    start = text.index(f"\n  {name}:\n")
    rest = text[start + 1 :]
    nxt = re.search(r"\n  [a-z][\w-]*:\n", rest[1:])
    return rest if nxt is None else rest[: nxt.start() + 1]


def test_ci_wires_the_watch_without_downstream_dependencies():
    ci = _wf("ci.yml")
    watch = _job(ci, "runner-watch")
    assert "runs-on: ubuntu-latest" in watch  # never on the runners it watches
    # No other job depends on the watch; its own timeout still affects the run conclusion.
    for name in re.findall(r"^  ([a-z][\w-]*):$", ci, re.MULTILINE):
        if name != "runner-watch":
            assert "runner-watch" not in _job(ci, name)
    # the script comes from the base branch, never from the pull request, next to the runner-list secret
    assert "ref: ${{ github.event_name == 'pull_request' && github.base_ref || github.sha }}" in watch
    assert "name: runner-fallback" in watch and "gh run cancel" in watch
    # the watch starts the fallback itself, before its cancel ends this job (ORCH-2730)
    start = watch.index("gh workflow run runner-fallback.yml")
    assert start < watch.index("gh run cancel")
    assert '-f run_id="${{ github.run_id }}"' in watch
    assert "default_branch" in watch  # the fallback's code comes from the base branch, never from the run


def test_fallback_starts_only_when_the_watch_asks_and_reruns_only_runs_it_cancelled():
    wf = _wf("runner-fallback.yml")
    on = wf.split("\non:", 1)[1].split("\npermissions:", 1)[0]
    # never per finished ci run: that took a GitHub machine for every cancelled run (ORCH-2730)
    assert "workflow_run" not in on and "workflow_dispatch:" in on and "run_id:" in on
    body = wf.split("jobs:", 1)[1]
    assert "${{ inputs.run_id }}" not in body.split("run: |", 1)[1]  # the input reaches the shell as env only
    assert "RUN_ID: ${{ inputs.run_id }}" in body and "*[!0-9]*" in body
    assert '"$conclusion" != cancelled' in body and '"$attempt" -ge 3' in body and '"$name" != ci' in body
    assert "name=runner-fallback" in body and "gh run rerun" in body and "--failed" not in body
    assert "checkout" not in body


@pytest.fixture
def main_env(monkeypatch, tmp_path):
    monkeypatch.setenv("REPO", "test/repo")
    monkeypatch.setenv("RUN_ID", "123")
    monkeypatch.setenv("STATUS_TOKEN", "test-status")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setattr(rw, "MARK", tmp_path / "fallback" / "why.txt")
    now = [0.0]
    monkeypatch.setattr(rw.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(rw.time, "time", lambda: now[0])

    def advance(seconds):
        now[0] += seconds

    monkeypatch.setattr(rw.time, "sleep", advance)
    return now, tmp_path


@pytest.mark.parametrize("api_errors", [False, True])
def test_main_stops_before_job_timeout_without_cancelling_busy_jobs(main_env, monkeypatch, capsys, api_errors):
    now, tmp_path = main_env

    def fetch_jobs(*args):
        if api_errors:
            raise OSError("unavailable")
        return [job("contracts / validate", EDGE)]

    monkeypatch.setattr(rw, "fetch_jobs", fetch_jobs)
    monkeypatch.setattr(rw, "fetch_runners", lambda *args: [runner("edge", EDGE, busy=True)])
    assert rw.main() == 0
    assert now[0] == rw.MAX_WATCH
    assert "observation window ended" in capsys.readouterr().out
    assert not rw.MARK.exists()
    assert not (tmp_path / "output").exists()


def test_main_exits_when_other_jobs_complete(main_env, monkeypatch, capsys):
    now, tmp_path = main_env
    monkeypatch.setattr(rw, "fetch_jobs", lambda *args: [job("test", EDGE, "completed")])
    assert rw.main() == 0
    assert now[0] == 0
    assert "every job of the run finished" in capsys.readouterr().out
    assert not rw.MARK.exists()
    assert not (tmp_path / "output").exists()


def test_main_still_requests_fallback_after_offline_grace(main_env, monkeypatch):
    now, tmp_path = main_env
    monkeypatch.setattr(rw, "fetch_jobs", lambda *args: [job("contracts / validate", EDGE)])
    monkeypatch.setattr(rw, "fetch_runners", lambda *args: [runner("edge", EDGE, "offline")])
    assert rw.main() == 0
    assert now[0] == rw.GRACE
    assert "contracts / validate" in rw.MARK.read_text()
    assert (tmp_path / "output").read_text() == "fallback=true\n"


def test_observation_window_leaves_time_before_workflow_timeout():
    watch = _job(_wf("ci.yml"), "runner-watch")
    timeout = int(re.search(r"timeout-minutes: (\d+)", watch).group(1)) * 60
    assert rw.MAX_WATCH + 10 * 60 <= timeout
