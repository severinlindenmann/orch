"""The local check in the merge queue (ORCH-1124): group_check = github | shadow | local (localcheck.py)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time

import pytest
from orch import procs
from test_queue import FakeGit, FakeGitHub, _git, _make_prs, bare, make, states, url  # noqa: F401  (bare: a fixture)

from orch_pull_requests import cli, localcheck, required_checks, runner, settings, store
from orch_pull_requests.group import Git


@pytest.fixture(autouse=True)
def orch_repository(monkeypatch):
    import test_queue

    monkeypatch.setattr(test_queue, "REPO", localcheck.REPO)


REPO = "acme/app"


@pytest.fixture(autouse=True)
def quiet_computer(monkeypatch):
    """The side-by-side check is not started on a busy computer: the tests decide how busy this one is."""
    monkeypatch.setattr(procs, "_load_per_core", lambda: 0.1)


def _set(ws, **kv) -> None:
    lines = ["[pull_requests]"]
    for k, v in kv.items():
        lines.append(f"{k} = {json.dumps(v)}")
    (ws / ".orch" / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


class StatusHub(FakeGitHub):
    """FakeGitHub that also keeps the commit statuses the local check posts."""

    def __init__(self, prs, post_ok=True):
        super().__init__(prs)
        self.posted: list[tuple[str, str, str]] = []  # (sha, context, state)
        self.post_ok = post_ok

    def post_status(self, repo, sha, context, state, description):
        self.posted.append((sha, context, state))
        return self.post_ok


class BuiltGit(FakeGit):
    """FakeGit that remembers which pull requests the last group commit holds (the fake check looks at it)."""

    def build(self, base_sha, heads, titles=None):
        sha, inc, con = super().build(base_sha, heads)
        self.last = inc
        return sha, inc, con


def fake_check(r, git, red=(), broken=False, seen=None):
    def local_check(repo, sha, on, labels="", **how):
        nums = list(getattr(git, "last", []))
        if seen is not None:
            seen.append(nums)
        if broken:
            return localcheck.Result(localcheck.BROKEN, 1.0, "the check broke (OSError: boom)")
        bad = [n for n in nums if n in red]
        if bad:
            return localcheck.Result(
                localcheck.RED, 60.0, "the local check failed", [f"tests of #{n}" for n in bad]
            )
        return localcheck.Result(localcheck.GREEN, 120.0, "the local check passed in 120s")

    r.local_check = local_check


def _add(ws, *nums):
    for n in nums:
        store.add(ws, url(n), None, "agent:t", login="bot")


# -- the setting -----------------------------------------------------------------------------------------------
def test_group_check_setting_defaults_to_github(ws):
    assert settings.group_check(ws) == "github"
    for value, want in (("local", "local"), (" Shadow ", "shadow"), ("github", "github"), ("fast", "github")):
        _set(ws, group_check=value)
        assert settings.group_check(ws) == want
    _set(ws, group_check=True)
    assert settings.group_check(ws) == "github"


def test_check_command_setting(ws):
    assert settings.check_command(ws) == list(settings.DEFAULT_CHECK)
    _set(ws, check_command=["bash", "scripts/check.sh", "{base}"])
    assert settings.check_command(ws) == ["bash", "scripts/check.sh", "{base}"]
    _set(ws, check_command="bash check.sh")  # not a list: the default
    assert settings.check_command(ws) == list(settings.DEFAULT_CHECK)


# -- github (default): as before ----------------------------------------------------------------------------
def test_github_runs_no_local_check(ws):
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    r, calls = make(ws, gh, git)
    seen: list = []
    fake_check(r, git, seen=seen)
    r.run()
    assert seen == [] and gh.posted == [] and len(calls) == 1
    assert states(ws) == {1: "merged", 2: "merged"}
    assert localcheck.LOCAL_LINE not in gh.bodies[0]
    assert gh.marks == [("c" * 40, "Built by the orch merge queue")]


# -- local -------------------------------------------------------------------------------------------------------
def test_local_green_posts_the_required_checks_and_merges(ws):
    _set(ws, group_check="local")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    r, calls = make(ws, gh, git)
    fake_check(r, git)
    r.run()
    assert states(ws) == {1: "merged", 2: "merged"} and len(calls) == 1
    assert gh.posted == [("c" * 40, ctx, "success") for ctx in required_checks.REQUIRED]
    assert gh.marks == [("c" * 40, "Built and checked by the orch merge queue (local check)")]
    assert localcheck.LOCAL_LINE in gh.bodies[0]  # ci.yml and rules.yml skip this group
    row = localcheck.rows(ws)[-1]
    assert row["mode"] == "local" and row["local"] == "green" and row["merged_at"] >= row["built_at"]


def test_local_red_opens_no_group_and_splits_it(ws):
    _set(ws, group_check="local")
    _add(ws, 1, 2, 3)
    gh, git = StatusHub({1: {}, 2: {}, 3: {}}), BuiltGit()
    r, _ = make(ws, gh, git)
    seen: list = []
    fake_check(r, git, red=(2,), seen=seen)
    r.run()
    assert seen[0] == [1, 2, 3]
    assert states(ws)[1] == "merged" and states(ws)[3] == "merged" and states(ws)[2] == "out"
    assert ("c" * 40, required_checks.ROLLUP, "failure") in gh.posted
    assert all(2 not in members for members in gh.groups.values())  # the red group never got a pull request
    reds = [x for x in localcheck.rows(ws) if x["local"] == "red"]
    assert reds and reds[0]["failed"] == ["tests of #2"]
    assert len(git.pushed) == len(seen) and len(gh.deleted) >= 1  # red group branches are deleted again


def test_local_broken_check_falls_back_to_github(ws):
    _set(ws, group_check="local")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    lines: list[str] = []
    r, calls = make(ws, gh, git, log=lines.append)
    fake_check(r, git, broken=True)
    r.run()
    assert states(ws) == {1: "merged", 2: "merged"} and len(calls) == 1
    assert gh.posted == [] and localcheck.LOCAL_LINE not in gh.bodies[0]  # GitHub runs the group as before
    assert gh.marks == [("c" * 40, "Built by the orch merge queue")]
    assert any("this group is checked on GitHub" in x for x in lines)
    assert localcheck.rows(ws)[-1]["local"] == "broken"


def test_local_status_not_posted_opens_no_group_and_tries_again(ws):
    """Some statuses may stand on the commit: it never gets a pull request, nobody merges it; built again later."""
    _set(ws, group_check="local")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}, post_ok=False), BuiltGit()
    r, calls = make(ws, gh, git)
    fake_check(r, git)
    r.process(r.next_batch())
    assert calls == [] and gh.groups == {} and gh.marks == []
    rows = {x["number"]: x for x in store.read(ws)}
    assert {n: x["state"] for n, x in rows.items()} == {1: "waiting", 2: "waiting"}
    assert all(int(x.get("tries") or 0) == 0 for x in rows.values())
    assert "could not be posted" in rows[1]["why"]


def phone() -> dict:
    return {"files": ("mobile/App.swift",)}


def test_local_keeps_what_only_github_checks_in_groups_of_their_own(ws):
    """ORCH-1124, 25 Dec: 8 of 8 groups went to GitHub, each because of a phone or server change of some members."""
    _set(ws, group_check="local", overlap=False)
    localcheck.keep_pattern(ws, r"^(mobile/|relay/)")
    _add(ws, 1, 2, 3, 4)
    gh, git = StatusHub({1: phone(), 2: {}, 3: phone(), 4: {}}), BuiltGit()
    r, _ = make(ws, gh, git)
    seen: list = []
    fake_check(r, git, seen=seen)
    r.run()
    assert list(gh.groups.values()) == [[1, 3], [2, 4]]  # the first in line goes first, whatever its kind
    assert seen == [[2, 4]]  # the phone group never started the local check
    assert localcheck.LOCAL_LINE not in gh.bodies[0] and localcheck.LOCAL_LINE in gh.bodies[1]
    assert set(states(ws).values()) == {"merged"}
    s = localcheck.summary(ws)["local"]
    assert (s["groups"], s["merged"], s["github_only"], s["fell_back"]) == (1, 1, 1, 0)


@pytest.mark.parametrize("mode", ["github", "shadow"])
def test_kinds_share_a_group_when_github_decides(ws, mode):
    _set(ws, group_check=mode)
    localcheck.keep_pattern(ws, r"^mobile/")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: phone(), 2: {}}), BuiltGit()
    r, _ = make(ws, gh, git)
    fake_check(r, git)
    r.run()
    assert list(gh.groups.values()) == [[1, 2]]


def _handoff(r, git, files, seen):
    """A local check that sends a group to GitHub while it holds a pull request of `files`' owners."""

    def local_check(repo, sha, on, labels="", **how):
        nums = list(git.last)
        seen.append(nums)
        if 1 in nums:
            line = localcheck.GITHUB_ONLY + "the group runs the Windows parts"
            return localcheck.Result(localcheck.BROKEN, 5.0, line, github_files=files)
        return localcheck.Result(localcheck.GREEN, 120.0, "the local check passed in 120s")

    r.local_check = local_check


def test_a_handoff_sets_its_cause_apart_and_checks_the_others_here(ws):
    """The Windows parts depend on the lines, not the path: only the check finds them. The others go on at once."""
    _set(ws, group_check="local", overlap=False)
    _add(ws, 1, 2, 3)
    gh, git = StatusHub({1: {"files": ("src/runs.py",)}, 2: {}, 3: {}}), BuiltGit()
    r, _ = make(ws, gh, git)
    seen: list = []
    _handoff(r, git, ["src/runs.py"], seen)
    r.run()
    assert seen == [[1, 2, 3], [2, 3]]  # number 1 is known now: its own group starts no local check
    assert [r["mode"] for r in localcheck.rows(ws)] == ["apart", "local", "local"]
    assert list(gh.groups.values()) == [[2, 3], [1]]
    assert localcheck.LOCAL_LINE in gh.bodies[0] and localcheck.LOCAL_LINE not in gh.bodies[1]
    assert set(states(ws).values()) == {"merged"}


def test_the_next_group_on_top_of_a_running_one_is_of_one_kind_too(ws):
    _set(ws, group_check="local")
    localcheck.keep_pattern(ws, "^mobile/")
    _add(ws, 1, 2, 3)
    gh = StatusHub({1: {}, 2: phone(), 3: {}})
    r, _ = make(ws, gh, BuiltGit())
    lead = runner.Lead(localcheck.REPO, "develop", url(500), "f" * 40, threading.Event())
    assert [e["number"] for e in r.next_batch(follow=lead)] == [1, 3]
    assert [e["number"] for e in r.next_batch(follow=lead)] == [2]


def test_one_only_github_can_check_is_never_merged_on_its_own_checks_alone(ws):
    _set(ws, group_check="local")
    localcheck.keep_pattern(ws, "^mobile/")
    _add(ws, 1)
    gh = StatusHub({1: {**phone(), "fresh": True}})  # develop changed none of its files: else merged directly
    r, _ = make(ws, gh, BuiltGit())
    r.run()
    assert list(gh.groups.values()) == [[1]] and gh.direct == [] and states(ws) == {1: "merged"}


def test_a_new_commit_is_asked_again(ws):
    r, _ = make(ws, StatusHub({1: {}}), BuiltGit())
    _set(ws, group_check="local")
    row = {"repo": localcheck.REPO, "github_head": "a"}
    assert r.github_only(row, {"headRefOid": "a"}, None)
    assert not r.github_only(row, {"headRefOid": "b", "files": [{"path": "x.py"}]}, None)


@pytest.mark.parametrize("files", [[], ["src/app.py"], ["not/of/anyone.py"]])
def test_a_handoff_that_names_nobody_or_everybody_sends_the_whole_group(ws, files):
    _set(ws, group_check="local")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()  # both change src/app.py
    r, _ = make(ws, gh, git)
    seen: list = []
    _handoff(r, git, files, seen)
    r.run()
    assert seen == [[1, 2]] and list(gh.groups.values()) == [[1, 2]]
    assert localcheck.LOCAL_LINE not in gh.bodies[0]


def test_the_kept_paths_survive_a_bad_or_empty_pattern(ws):
    assert localcheck.github_paths(ws) is None
    localcheck.keep_pattern(ws, "^mobile/")
    for bad in ("", "("):
        localcheck.keep_pattern(ws, bad)
        assert localcheck.github_paths(ws).pattern == "^mobile/"
    f = localcheck._pattern_file(ws)
    os.utime(f, (time.time() - localcheck.PATTERN_SECS - 60,) * 2)
    assert (
        localcheck.github_paths(ws) is None
    )  # too old: asked again, so one that matches too much never stays
    localcheck.keep_pattern(ws, "^mobile/")
    assert localcheck.github_paths(ws).pattern == "^mobile/"
    assert [x.name for x in f.parent.iterdir() if x.name.startswith(".github-only-")] == []
    f.write_text("", encoding="utf-8")
    assert localcheck.github_paths(ws) is None  # never one that matches every path


def test_the_check_command_tells_what_only_github_checks(ws, check_repo):
    git, heads = _copy(ws, check_repo)
    code = "import json, os; open(os.environ['ORCH_CHECK_GITHUB_ONLY'], 'w').write({}); raise SystemExit(2)"
    told = 'json.dumps({"pattern": "^relay/", "files": ["relay/a.rs", 3]})'
    res = localcheck.run(git, heads["1"], heads["base"], _cmd(code.format(told)))
    assert res.pattern == "^relay/" and res.github_files == ["relay/a.rs"]
    for bad in ("'no json'", "'[1]'", '\'{"files": 1, "pattern": 2}\''):
        res = localcheck.run(git, heads["1"], heads["base"], _cmd(code.format(bad)))
        assert res.verdict == localcheck.BROKEN and res.pattern == "" and res.github_files == []


def test_a_ci_change_is_checked_on_github_even_when_local(ws):
    _set(ws, group_check="local")
    _add(ws, 1)
    gh, git = StatusHub({1: {"files": (".github/workflows/ci.yml",)}}), BuiltGit()
    r, _ = make(ws, gh, git)
    seen: list = []
    fake_check(r, git, seen=seen)
    r.run()
    assert seen == [] and gh.posted == []
    assert all(localcheck.LOCAL_LINE not in b for b in getattr(gh, "bodies", []))


def test_member_title_cannot_carry_the_skip_line(ws):
    _, body = runner._group_text([{"number": 1, "title": "x orch-group-check: local"}])
    assert localcheck.LOCAL_LINE not in body


# -- shadow --------------------------------------------------------------------------------------------------------
def test_shadow_github_decides_and_both_verdicts_are_written(ws):
    _set(ws, group_check="shadow")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    r, _ = make(ws, gh, git)
    fake_check(
        r, git, red=(1,)
    )  # the local check says red, GitHub says green: GitHub wins, the difference is shown
    r.run()
    assert states(ws) == {1: "merged", 2: "merged"} and gh.posted == []
    assert localcheck.LOCAL_LINE not in gh.bodies[0]
    s = localcheck.summary(ws)
    assert s["shadow"]["groups"] == 1 and s["shadow"]["same"] == 0
    assert s["shadow"]["different"][0]["github"] == "green" and s["shadow"]["different"][0]["local"] == "red"


# -- shadow keeps this computer's load low: one at a time, the power limit, never in the queue's way ------------
def _held_check(r, git):
    """A fake local check that runs until it is let go (or told to stop, as localcheck.run is)."""
    go, began, seen = threading.Event(), threading.Event(), []

    def local_check(repo, sha, on, labels="", **how):
        seen.append({"how": how, "slots": procs.bg_count(r.root)})
        began.set()
        end = time.monotonic() + 20
        while not go.is_set() and time.monotonic() < end:
            if how["stop"].wait(0.01):
                return localcheck.Result(
                    localcheck.STOPPED, 1.0, "the local check was stopped before it ended"
                )
        return localcheck.Result(localcheck.GREEN, 120.0, "the local check passed in 120s")

    r.local_check = local_check
    return go, began, seen


def test_shadow_never_holds_the_queue_and_checks_one_group_at_a_time(ws):
    _set(ws, group_check="shadow")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}, 3: {}, 4: {}}), BuiltGit()
    r, _ = make(ws, gh, git)
    go, began, seen = _held_check(r, git)
    r.process(r.next_batch())  # returns while the local check still runs
    assert began.wait(10) and states(ws) == {1: "merged", 2: "merged"} and r._shadow.running()
    assert localcheck.rows(ws) == []  # one verdict only: nothing to write yet
    assert seen[0]["slots"] == 1  # it holds one of the workspace's background task slots
    assert seen[0]["how"]["wait"] is False and seen[0]["how"]["low"] is True
    _add(ws, 3, 4)
    r.process(r.next_batch())  # the next group: no second check, no line
    assert states(ws)[3] == states(ws)[4] == "merged" and len(seen) == 1
    (row,) = localcheck.rows(ws)
    assert row["local"] == "skipped" and row["line"] == "another local check was running"
    assert row["github"] == "green" and row["url"]
    go.set()
    r._shadow.t.join(10)
    first = localcheck.rows(ws)[1]  # written by the check when it ended: GitHub's verdict was kept for it
    assert (first["local"], first["github"]) == ("green", "green") and procs.bg_count(ws) == 0
    s = localcheck.summary(ws)["shadow"]
    assert s["groups"] == 1 and s["same"] == 1 and s["both"]["green/green"] == 1
    assert s["not_compared"]["skipped"] == 1
    assert s["not_compared"]["skipped_why"] == {"another local check was running": 1}


def test_shadow_runner_stays_for_the_last_check_when_nothing_waits(ws):
    _set(ws, group_check="shadow")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    r, _ = make(ws, gh, git)
    go, _began, _seen = _held_check(r, git)
    looks, sleep = [], r.sleep
    r.sleep = lambda secs: (looks.append(secs), go.set(), sleep(secs))  # the first look lets the check end
    r.run()
    assert runner.SHADOW_LOOK_SECS in looks and not r._shadow.running()
    assert localcheck.summary(ws)["shadow"]["same"] == 1


def test_shadow_is_skipped_on_a_busy_computer(ws, monkeypatch):
    _set(ws, group_check="shadow")
    monkeypatch.setattr(procs, "_load_per_core", lambda: 3.0)  # over [workspace] background_load (1.5)
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    logs: list[str] = []
    r, _ = make(ws, gh, git, log=logs.append)
    seen: list = []
    fake_check(r, git, seen=seen)
    r.run()
    assert seen == [] and states(ws) == {1: "merged", 2: "merged"}
    (row,) = localcheck.rows(ws)
    assert row["local"] == "skipped" and "busy" in row["line"] and row["github"] == "green"
    assert any("No side-by-side local check" in x for x in logs)
    assert localcheck.summary(ws)["shadow"]["groups"] == 0


def test_shadow_is_skipped_when_the_background_task_slots_are_used_up(ws, monkeypatch):
    _set(ws, group_check="shadow")
    monkeypatch.setattr(runner, "_slot", lambda root: None)
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    r, _ = make(ws, gh, git)
    seen: list = []
    fake_check(r, git, seen=seen)
    r.run()
    assert seen == [] and states(ws) == {1: "merged", 2: "merged"}
    assert localcheck.rows(ws)[0]["line"] == "this workspace's background tasks were all in use"


def test_shadow_check_is_stopped_when_the_runner_ends(ws):
    _set(ws, group_check="shadow")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    r, _ = make(ws, gh, git)
    _go, began, _seen = _held_check(r, git)
    r.process(r.next_batch())
    assert began.wait(10) and r._shadow.running()
    r._shadow.end(runner.RUNNER_ENDS)
    assert not r._shadow.running() and procs.bg_count(ws) == 0
    (row,) = localcheck.rows(ws)
    assert (row["local"], row["github"]) == ("stopped", "green")
    assert localcheck.summary(ws)["shadow"]["not_compared"]["stopped"] == 1


def test_shadow_check_is_stopped_when_its_group_gets_no_github_run(ws):
    _set(ws, group_check="shadow")
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    gh.create_pr = lambda *a, **k: None  # GitHub did not open the group pull request
    r, _ = make(ws, gh, git)
    _held_check(r, git)
    r.process(r.next_batch())
    assert not r._shadow.running()
    (row,) = localcheck.rows(ws)
    assert (row["local"], row["github"]) == ("stopped", "unknown")
    assert row["github_line"] == "the group got no verdict of GitHub"


def test_run_does_not_wait_behind_a_running_check_when_told_not_to():
    with localcheck._ONE:
        assert localcheck.running()
        res = localcheck.run(None, "a" * 40, "b" * 40, ["true"], wait=False)
    assert res.verdict == localcheck.SKIPPED and not localcheck.running()


def test_a_call_is_stopped_early_and_runs_with_a_lower_priority(tmp_path):
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    start = time.monotonic()
    code, why, _ = localcheck._call(
        [sys.executable, "-c", "import time; time.sleep(60)"], tmp_path, dict(os.environ), 60, stop, low=True
    )
    assert code is None and why == "was stopped" and time.monotonic() - start < 20
    # getpriority, not os.nice(0): on macOS that call is refused at the lowest priority, where this test is when
    # it runs inside a side-by-side check (which is at a lower priority already): group 4036 was red here for it
    read = "import os; print(os.getpriority(os.PRIO_PROCESS, 0) if hasattr(os, 'getpriority') else 'n/a')"
    code, out, _ = localcheck._call([sys.executable, "-c", read], tmp_path, dict(os.environ), 60, low=True)
    assert code == 0
    if os.name != "nt" and shutil.which("nice"):
        assert int(out) >= localcheck.NICE


def test_local_checks_report_counts_what_was_not_compared_and_takes_hours(ws, capsys, monkeypatch):
    old = time.time() - 30 * 3600
    localcheck.record(
        ws, mode="shadow", url=url(500), sha="a" * 40, local="green", github="red", secs=60, at=old
    )
    localcheck.record(ws, mode="shadow", url=url(501), sha="b" * 40, local="red", github="red", secs=240)
    localcheck.record(ws, mode="shadow", url=url(502), sha="c" * 40, local="skipped", github="green",
                      line="this computer was busy (load per processor core over 1.5)")  # fmt: skip
    localcheck.record(ws, mode="shadow", url=url(503), sha="d" * 40, local="broken", github="green")
    localcheck.record(ws, mode="shadow", url=url(504), sha="e" * 40, local="green", github="unknown")
    s = localcheck.summary(ws)["shadow"]
    assert s["groups"] == 2 and s["same"] == 1 and s["both"]["red/green"] == 1 and s["both"]["red/red"] == 1
    assert s["not_compared"] == {
        "skipped": 1,
        "skipped_why": {"this computer was busy (load per processor core over 1.5)": 1},
        "stopped": 0,
        "broken": 1,
        "github_only": 0,
        "no_github_verdict": 1,
    }
    monkeypatch.setattr(cli, "_root", lambda start=None: ws)
    assert cli.main(["queue", "local-checks", "--hours", "24"]) == 0
    out = capsys.readouterr().out
    assert "1 group(s) with both verdicts, 1 the same" in out and "both red 1" in out
    assert (
        "not compared: 1 not started, 0 stopped early, 1 where the local check broke, 0 GitHub only, 1 without"
        in out
    )
    assert "not started 1 time(s): this computer was busy" in out


def test_a_difference_names_what_github_failed(ws, capsys, monkeypatch):
    """ORCH-1120: a group GitHub failed and the local check passed shows GitHub's failed checks in its line."""
    said = (
        "Checks of "
        + url(500)
        + ": NOT green: light FAILURE, workspace / test (windows-latest, 14/20) FAILURE"
    )
    localcheck.record(ws, mode="shadow", url=url(500), sha="a" * 40, local="green", github="red", secs=60,
                      line="the local check passed in 60s", github_line=said)  # fmt: skip
    localcheck.record(ws, mode="shadow", url=url(501), sha="b" * 40, local="green", github="red", secs=60,
                      github_line="NOT green: " + "x" * 400)  # fmt: skip
    localcheck.record(ws, mode="shadow", url=url(502), sha="c" * 40, local="red", github="green", secs=60,
                      line="the local check failed in 60s: e2e smoke", github_line="Merged on green checks")  # fmt: skip
    localcheck.record(ws, mode="shadow", url=url(503), sha="d" * 40, local="green", github="red", secs=60)
    monkeypatch.setattr(cli, "_root", lambda start=None: ws)
    assert cli.main(["queue", "local-checks"]) == 0
    rows = [x for x in capsys.readouterr().out.splitlines() if x.startswith("  different: ")]
    assert rows[0].endswith(
        "(the local check passed in 60s); GitHub: light FAILURE, workspace / test (windows-latest, 14/20) FAILURE"
    )
    assert rows[1].endswith("; GitHub: " + "x" * localcheck.GITHUB_SAID + " ...")
    assert rows[2].endswith("(the local check failed in 60s: e2e smoke)")  # GitHub was green: nothing to name
    assert rows[3].endswith("local green ()")  # an old row without GitHub's line
    assert localcheck.summary(ws)["shadow"]["different"][0]["github_line"] == said


def test_gates_command(ws, capsys, monkeypatch):
    _set(ws, group_check="shadow")
    localcheck.record(ws, mode="shadow", url=url(500), sha="a" * 40, local="green", github="green", secs=240)
    localcheck.record(
        ws, mode="local", url=url(501), sha="b" * 40, local="green", secs=200, built_at=0, merged_at=300
    )
    monkeypatch.setattr(cli, "_root", lambda start=None: ws)
    assert cli.main(["queue", "local-checks", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["group_check"] == "shadow" and got["shadow"]["same"] == 1
    assert got["local"]["minutes_to_merged_middle"] == 5.0
    assert cli.main(["queue", "local-checks"]) == 0
    assert "1 the same" in capsys.readouterr().out


# -- the check itself, with real git ---------------------------------------------------------------------------
WORDS = "import pathlib, sys; sys.exit(1 if pathlib.Path('bad.txt').exists() else 0)\n"


@pytest.fixture
def check_repo(tmp_path):
    """A repository with its own banned-words check; pull request 1 is clean, 2 adds a banned file."""
    if shutil.which("git") is None:
        pytest.skip("no git")
    work = tmp_path / "work"
    (work / "scripts").mkdir(parents=True)
    _git(work, "init", "-q")
    (work / "scripts" / "check_banned_words.py").write_text(WORDS, encoding="utf-8")
    (work / "a.txt").write_text("a\n", encoding="utf-8")
    _git(work, "add", ".")
    _git(work, "commit", "-q", "-m", "base")
    base = _git(work, "rev-parse", "HEAD")
    for n, name in ((1, "b.txt"), (2, "bad.txt"), (3, "c.txt"), (4, "scripts/check_banned_words.py")):
        _git(work, "checkout", "-q", "-B", f"pr{n}", base)
        (work / name).write_text("b\n", encoding="utf-8")
        _git(work, "add", name)
        _git(work, "commit", "-q", "-m", f"pr {n}")
    _git(work, "checkout", "-q", "develop")
    return _make_prs(work)


def _cmd(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def _copy(ws, repo_url):
    git = Git(store.folder(ws), REPO, url=str(repo_url))
    return git, git.fetch("develop", [1, 2, 4])


def test_check_runs_in_a_clean_copy_with_a_throwaway_home(ws, check_repo):
    git, heads = _copy(ws, check_repo)
    code = (
        "import os, pathlib, sys;"
        "assert pathlib.Path('b.txt').read_text() == 'b\\n';"
        "assert os.environ['ORCH_HOME'].startswith(os.environ['HOME']) and os.environ['ORCH_HOME_STRICT'] == '1';"
        # the suites' real-home guard watches the throwaway home, which sits under <real home>/.orch-test (ORCH-1180)
        "assert os.environ['ORCH_TEST_GUARD_ONLY'] == os.environ['HOME'];"
        "assert pathlib.Path(os.environ['HOME']).parent.parent.name == '.orch-test';"
        "assert sys.argv[1] == os.environ['ORCH_CHECK_BASE']"
    )
    res = localcheck.run(git, heads["1"], heads["base"], [*_cmd(code), "{base}"])
    assert res.verdict == localcheck.GREEN, res.line
    assert git.run("worktree", "list", "--porcelain").stdout.count("worktree ") == 1  # the copy is gone


def test_each_check_has_its_own_temp_folder_and_it_is_gone_at_the_end(ws, check_repo, tmp_path, monkeypatch):
    """ORCH-6619: every test run of this computer shared one pytest folder in the system's temp folder."""
    git, heads = _copy(ws, check_repo)
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    seen = tmp_path / "seen"
    code = (
        "import os, pathlib, tempfile;"
        "t = pathlib.Path(tempfile.gettempdir());"
        "assert t.name.startswith('orch-check-') and not list(t.iterdir());"
        "assert not any(p.startswith('.') for p in t.resolve().parts), t;"  # services share nothing from a dot folder
        "assert {os.environ[k] for k in ('TMPDIR', 'TMP', 'TEMP')} == {str(t)};"
        "(t / 'left').write_text('x');"
        f"f = open({str(seen)!r}, 'a'); print(t, file=f); f.close()"
    )
    for _ in range(2):
        res = localcheck.run(git, heads["1"], heads["base"], _cmd(code))
        assert res.verdict == localcheck.GREEN, res.out
    first, second = seen.read_text().splitlines()
    assert first != second and not os.path.exists(first) and not os.path.exists(second)


def test_a_green_check_logs_how_long_its_steps_took(ws, check_repo, monkeypatch):
    git, heads = _copy(ws, check_repo)
    code = "print('step times: rule tests 90 s, ruff 9 s'); print('local check: PASS (2 steps, 99 s)')"
    monkeypatch.setattr(settings, "check_command", lambda root: _cmd(code))
    r, _ = make(ws, StatusHub({1: {}}), BuiltGit())
    lines: list[str] = []
    monkeypatch.setattr(r, "make_git", lambda repo: git)
    monkeypatch.setattr(r, "log", lines.append)
    res = r.local_check(REPO, heads["1"], heads["base"])
    assert res.verdict == localcheck.GREEN
    assert lines[-1] == f"Local check on {heads['1'][:12]}: step times: rule tests 90 s, ruff 9 s"
    assert localcheck.step_times("no such line") == ""


def test_banned_words_run_on_their_own_before_the_check(ws, check_repo):
    git, heads = _copy(ws, check_repo)
    res = localcheck.run(git, heads["2"], heads["base"], _cmd("raise SystemExit(0)"))
    assert res.verdict == localcheck.RED and res.failed == ["banned-words"]


def test_a_group_that_changes_the_check_itself_goes_to_github(ws, check_repo):
    git, heads = _copy(ws, check_repo)
    res = localcheck.run(git, heads["4"], heads["base"], _cmd("pass"))
    assert res.verdict == localcheck.BROKEN and "changes the check itself" in res.line


def test_a_repository_without_the_banned_words_check_goes_to_github(ws, bare):  # noqa: F811
    git = Git(store.folder(ws), REPO, url=str(bare))
    heads = git.fetch("develop", [1])
    res = localcheck.run(git, heads["1"], heads["base"], _cmd("pass"))
    assert res.verdict == localcheck.BROKEN and "check_banned_words" in res.line


def test_check_red_broken_and_missing(ws, check_repo):
    git, heads = _copy(ws, check_repo)
    red = "import os, pathlib; pathlib.Path(os.environ['ORCH_CHECK_FAILED']).write_text('ruff\\nworkspace tests\\n'); raise SystemExit(1)"
    res = localcheck.run(git, heads["1"], heads["base"], _cmd(red))
    assert res.verdict == localcheck.RED and res.failed == ["ruff", "workspace tests"]
    assert (
        localcheck.run(git, heads["1"], heads["base"], _cmd("raise SystemExit(3)")).verdict
        == localcheck.BROKEN
    )
    assert localcheck.run(git, heads["1"], heads["base"], ["/no/such/command"]).verdict == localcheck.BROKEN
    assert (
        localcheck.run(git, "0" * 40, heads["base"], _cmd("pass")).verdict == localcheck.BROKEN
    )  # no such commit
    assert git.run("worktree", "list", "--porcelain").stdout.count("worktree ") == 1


def test_a_check_that_runs_too_long_is_stopped_with_everything_it_started(ws, check_repo, tmp_path):
    git, heads = _copy(ws, check_repo)
    pidfile = tmp_path / "child.pid"
    code = (
        "import subprocess, sys, time;"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        f"open({str(pidfile)!r}, 'w').write(str(c.pid)); time.sleep(60)"
    )
    slow = localcheck.run(git, heads["1"], heads["base"], _cmd(code), timeout=3)
    assert slow.verdict == localcheck.BROKEN and "did not finish" in slow.line
    pid = int(pidfile.read_text())
    for _ in range(50):  # the child is gone (or a zombie being reaped by init)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        out = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
        ).stdout
        assert out.strip().startswith("Z") or not out.strip(), out


@pytest.fixture
def no_stored_keys(monkeypatch):
    """The test home guard refuses the key store here; a workspace without stored keys is what is tested."""
    from orch import phone_results

    class NoKeys:
        def hide_text(self, text):
            return text

    monkeypatch.setattr(phone_results, "value_hider", lambda root: NoKeys())


def test_a_red_check_keeps_its_output_and_only_the_newest_files(ws, check_repo, monkeypatch, no_stored_keys):
    git, heads = _copy(ws, check_repo)
    red = "print('W9 FAIL the smoke waited too long'); raise SystemExit(1)"
    res = localcheck.run(git, heads["1"], heads["base"], _cmd(red))
    assert res.verdict == localcheck.RED and "W9 FAIL the smoke waited too long" in res.out
    green = localcheck.run(git, heads["1"], heads["base"], _cmd("print('all fine')"))
    assert green.verdict == localcheck.GREEN and green.out == ""  # a green check keeps nothing
    saved = localcheck.save_output(ws, "a" * 40, res.out)
    assert saved == store.folder(ws) / "local-checks" / ("a" * 12 + ".log")
    assert "W9 FAIL" in saved.read_text(encoding="utf-8")
    monkeypatch.setattr(localcheck, "OUTPUT_KEEP", 2)
    for i, c in enumerate("bc"):  # older ones: the a file is the oldest
        old = localcheck.save_output(ws, c * 40, "x")
        os.utime(old, (time.time() - 100 + i, time.time() - 100 + i))
    os.utime(saved, (time.time() - 200, time.time() - 200))
    localcheck.save_output(ws, "d" * 40, "x")
    left = sorted(f.name for f in (store.folder(ws) / "local-checks").glob("*.log"))
    assert left == ["c" * 12 + ".log", "d" * 12 + ".log"]


def test_the_runner_saves_a_red_local_check_output(ws, monkeypatch, no_stored_keys):
    logs: list[str] = []
    r = runner.Runner(ws, FakeGitHub({}), lambda repo: FakeGit(), log=logs.append)
    monkeypatch.setattr(
        localcheck,
        "run",
        lambda *a, **k: localcheck.Result(localcheck.RED, 1.0, "failed", ["e2e smoke"], "W3 FAIL"),
    )
    res = r.local_check(REPO, "e" * 40, "f" * 40)
    assert res.verdict == localcheck.RED
    assert (store.folder(ws) / "local-checks" / ("e" * 12 + ".log")).read_text(encoding="utf-8") == "W3 FAIL"
    assert any(x.startswith("Its output: ") for x in logs)


def test_a_github_only_handoff_saves_no_output_so_red_ones_stay(ws, monkeypatch, no_stored_keys):
    """Most groups only go to GitHub; each of those saved its one line before and pushed the outputs of red runs
    out of the newest OUTPUT_KEEP within hours (ORCH-1124, 15 Dec)."""
    logs: list[str] = []
    r = runner.Runner(ws, FakeGitHub({}), lambda repo: FakeGit(), log=logs.append)
    handoff = localcheck.GITHUB_ONLY + "the group changes relay/src/main.rs"
    monkeypatch.setattr(
        localcheck,
        "run",
        lambda *a, **k: localcheck.Result(
            localcheck.BROKEN, 1.0, handoff, [], "local check: GitHub only: ..."
        ),
    )
    res = r.local_check(REPO, "e" * 40, "f" * 40)
    assert res.verdict == localcheck.BROKEN
    assert not (store.folder(ws) / "local-checks" / ("e" * 12 + ".log")).exists()
    assert not any(x.startswith("Its output: ") for x in logs)
    assert localcheck._github_only({"local": localcheck.BROKEN, "line": handoff})
    broken = "the check ended with exit code 2: Traceback"
    assert not localcheck.github_only(
        localcheck.BROKEN, broken
    )  # any other broken run still keeps its output
    monkeypatch.setattr(
        localcheck, "run", lambda *a, **k: localcheck.Result(localcheck.BROKEN, 1.0, broken, [], "Traceback")
    )
    r.local_check(REPO, "d" * 40, "f" * 40)
    assert (store.folder(ws) / "local-checks" / ("d" * 12 + ".log")).read_text(
        encoding="utf-8"
    ) == "Traceback"


def test_a_saved_output_hides_lines_that_look_like_a_secret(ws, no_stored_keys):
    key = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    saved = localcheck.save_output(ws, "9" * 40, f"W3 FAIL\ntoken={key}\nthe end")
    text = saved.read_text(encoding="utf-8")
    assert key not in text and "(line hidden: it looks like a secret)" in text
    assert text.startswith("W3 FAIL") and text.endswith("the end")


def test_an_output_that_cannot_be_scanned_for_secrets_is_not_kept(ws, monkeypatch):
    from orch import phone_results

    monkeypatch.setattr(phone_results, "value_hider", lambda root: None)
    saved = localcheck.save_output(ws, "8" * 40, "W3 FAIL")
    assert "not kept" in saved.read_text(encoding="utf-8") and "W3" not in saved.read_text(encoding="utf-8")


@pytest.mark.parametrize("mode", ["shadow", "local"])
@pytest.mark.parametrize("repo", ["severinlindenmann/orch-dev-kit", "acme/app"])
def test_other_repositories_use_github_without_starting_local_checks(ws, monkeypatch, mode, repo):
    import test_queue

    monkeypatch.setattr(test_queue, "REPO", repo)
    _set(ws, group_check=mode)
    _add(ws, 1, 2)
    gh, git = StatusHub({1: {}, 2: {}}), BuiltGit()
    r, calls = make(ws, gh, git)
    seen = []
    fake_check(r, git, seen=seen)
    r.run()
    assert seen == [] and gh.posted == [] and len(calls) == 1
    assert states(ws) == {1: "merged", 2: "merged"}
    assert localcheck.rows(ws) == []
    assert localcheck.LOCAL_LINE not in gh.bodies[0]


@pytest.mark.parametrize("mode", ["shadow", "local"])
def test_intentional_github_handoff_is_counted_separately(ws, check_repo, monkeypatch, mode):
    git, heads = _copy(ws, check_repo)
    res = localcheck.run(
        git,
        heads["1"],
        heads["base"],
        _cmd("print('local check: GitHub only: the group changes contracts/'); raise SystemExit(2)"),
    )
    assert res.verdict == localcheck.BROKEN  # fallback behaviour stays the same
    _set(ws, group_check=mode)
    _add(ws, 1, 2)
    gh, queue_git = StatusHub({1: {}, 2: {}}), BuiltGit()
    r, calls = make(ws, gh, queue_git)
    monkeypatch.setattr(r, "local_check", lambda *a, **kw: res)
    r.run()
    assert states(ws) == {1: "merged", 2: "merged"} and len(calls) == 1
    assert gh.posted == [] and localcheck.LOCAL_LINE not in gh.bodies[0]
    # Old records use this same line; plain exit 2 and timeouts remain broken.
    for line in ("the check ended with exit code 2: error", "the check did not finish in time"):
        localcheck.record(ws, mode=mode, local="broken", line=line)
    summary = localcheck.summary(ws)
    counts = summary["shadow"]["not_compared"] if mode == "shadow" else summary["local"]
    assert counts["github_only"] == 1
    assert counts["broken" if mode == "shadow" else "fell_back"] == 2
    assert "1 GitHub only" in localcheck.text(summary)
    assert summary["shadow"]["groups"] == summary["local"]["groups"] == 0


def test_the_check_starts_with_this_python_and_keeps_the_windows_env(tmp_path, monkeypatch):
    """ORCH-3824 (R1.6): no python3 by name, and SYSTEMROOT / PATHEXT reach the check (Windows)."""
    monkeypatch.setenv("SYSTEMROOT", "C:\\Windows")
    monkeypatch.setenv("PATHEXT", ".EXE;.CMD")
    calls = []

    class Git:
        def worktree_add(self, copy, sha):
            (copy / "scripts").mkdir(parents=True)
            (copy / localcheck.WORDS_SCRIPT).write_text("")

        def worktree_remove(self, copy):
            pass

    def fake_call(args, cwd, env, timeout, stop=None, low=False):
        calls.append((args, env))
        return 0, "", ""

    monkeypatch.setattr(localcheck, "_call", fake_call)
    res = localcheck._run(Git(), "a" * 40, "a" * 40, ["check"], 60, time.monotonic())
    assert res.verdict == localcheck.GREEN
    assert calls[0][0][0] == sys.executable
    assert all(e["SYSTEMROOT"] == "C:\\Windows" and e["PATHEXT"] == ".EXE;.CMD" for _, e in calls)
