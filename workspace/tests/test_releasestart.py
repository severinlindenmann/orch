"""A lost connection while the release keeper starts a release's test runs (ORCH-6485). GitHub is played by
`Hub`: the reads are the simulated ones, `gh workflow run` is really called and makes (or does not make) a
run."""

import subprocess
from pathlib import Path

import pytest
from test_releasekeeper import DEV, KNOWN, MAIN, TB31, UN3, cfg

from orch import releasekeeper as rk
from orch import releasestart

BRANCH = TB31.split(":", 1)[1]
DIAL = 'Get "https://api.github.com/x": dial tcp 20.250.119.72:443: connect: operation timed out'
EOF_AFTER = "Post https://api.github.com/x: unexpected EOF"
BOTH = ["ci.yml", "e2e.yml"]


class Hub(rk.World):
    """`plan[workflow]` is what the next starts do, one word each: "lost" (no run), "made" (a run, but the
    answer is lost), "slow" (gh times out, no run), "no" (GitHub refuses); then every start works."""

    def __init__(self, tmp_path, plan=None):
        sim = {"heads": {"develop": DEV, "main": MAIN, "unreleased": UN3}, "last_release": 30, "runs": {}}
        sim["takes_id"] = True
        self.unnamed: set[str] = set()  # workflows whose start gh answers without a run address
        super().__init__(None, cfg(tmp_path), sim, known=KNOWN)
        self.plan = {k: list(v) for k, v in (plan or {}).items()}
        self.starts: list[str] = []
        self.cannot_look = False

    def act(self, what, fn=None):
        if what.startswith("dispatch:"):
            self.did.append(what)
            return fn()
        return super().act(what, fn)

    def runs(self, workflow, event, branch="develop"):
        if self.cannot_look and branch == BRANCH:
            raise rk.Refused(f"gh run list: {DIAL}")
        return super().runs(workflow, event, branch)

    def made(self, wf):
        return [r for r in self.sim["runs"].get(wf, []) if r["headBranch"] == BRANCH]

    def _run(self, argv, cwd=None, timeout=120):
        assert argv[1:3] == ["workflow", "run"], argv
        wf = argv[3]
        self.starts.append(wf)
        how = self.plan.get(wf, []).pop(0) if self.plan.get(wf) else "ok"
        if how == "lost":
            return subprocess.CompletedProcess(argv, 1, "", DIAL)
        if how == "slow":
            raise subprocess.TimeoutExpired(argv, timeout)
        if how == "no":
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 422: Workflow does not have a trigger")
        rid = 100 + len(self.starts)
        given = dict(a.split("=", 1) for a in argv if "=" in a)
        key = given.get(releasestart.ID_INPUT)
        self.sim["runs"].setdefault(wf, []).append(
            {
                "databaseId": rid,
                "displayTitle": f"run {releasestart.marker(key)}" if key else "run",
                "headSha": DEV,
                "headBranch": BRANCH,
                "event": "workflow_dispatch",
                "status": "in_progress",
                "conclusion": None,
                "createdAt": rk.now().isoformat(),
                "url": "https://github.com/x/y/actions/runs/1",
            }
        )
        if how == "made":
            return subprocess.CompletedProcess(argv, 1, "", EOF_AFTER)
        url = f"https://github.com/{self.cfg.repo}/actions/runs/{rid}\n"
        return subprocess.CompletedProcess(argv, 0, "" if wf in self.unnamed else url, "")


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch):
    monkeypatch.setattr(rk, "sleep", lambda s: None)


def one_of_each(w):
    assert [len(w.made(wf)) for wf in BOTH] == [1, 1]


@pytest.mark.parametrize("how", ["lost", "slow"])
def test_a_start_that_loses_the_connection_once_is_made_again_in_the_same_pass(tmp_path, how):
    w, st = Hub(tmp_path, {"e2e.yml": [how]}), {}
    rk.pass_once(w, st, "ORCH-79", None)
    one_of_each(w)
    assert w.starts == ["ci.yml", "e2e.yml", "e2e.yml"]
    assert st["release"]["runs"] == [101, 103] and "to_start" not in st["release"]
    assert f"drop-{TB31}" not in w.did


def test_a_run_that_was_made_although_no_answer_came_is_not_started_again(tmp_path):
    w, st = Hub(tmp_path, {"e2e.yml": ["made"]}), {}
    rk.pass_once(w, st, "ORCH-79", None)
    one_of_each(w)
    assert w.starts == BOTH and "to_start" not in st["release"]
    assert st["release"]["runs"] == [101, 102]  # the run found again is judged by its id too
    assert st["own_runs"] == [101]  # an unnamed run is never counted as the keeper's own (ORCH-5297)


def test_a_connection_lost_for_the_whole_pass_keeps_the_release_and_the_next_one_starts_the_rest(tmp_path):
    w, st = Hub(tmp_path, {"e2e.yml": ["lost"] * 4}), {}
    lines = rk.pass_once(w, st, "ORCH-79", None)
    assert st["release"]["to_start"] == ["e2e.yml", rk.PROGRAMS] and "kept half started" in lines[-1]
    assert w.starts == ["ci.yml"] + ["e2e.yml"] * 4 and f"drop-{TB31}" not in w.did

    lines = rk.pass_once(w, st, "ORCH-79", None)
    one_of_each(w)
    assert w.starts[5:] == ["e2e.yml"] and "to_start" not in st["release"]
    assert st["release"]["runs"] == [101, 106] and "ci pending, e2e pending" in lines[-1]

    rk.pass_once(w, st, "ORCH-79", None)
    one_of_each(w)
    assert len(w.starts) == 6


def test_when_github_cannot_be_asked_for_the_run_none_is_started_blind(tmp_path):
    w, st = Hub(tmp_path, {"ci.yml": ["made"]}), {}
    w.cannot_look = True
    rk.pass_once(w, st, "ORCH-79", None)
    assert w.starts == ["ci.yml"] and st["release"]["to_start"] == BOTH + [rk.PROGRAMS]
    w.cannot_look = False
    rk.pass_once(w, st, "ORCH-79", None)
    one_of_each(w)
    assert w.starts == BOTH


def test_the_test_runs_are_pinned_while_the_program_build_stays_unanswered(tmp_path):
    w, st = Hub(tmp_path, {rk.PROGRAMS: ["lost"] * 8}), {}
    w.cfg.servers, w.sim["programs"] = ["relay"], True
    rk.pass_once(w, st, "ORCH-79", None)
    assert st["release"]["to_start"] == [rk.PROGRAMS] and st["release"]["runs"] == [101, 102]
    newer = {**w.made("e2e.yml")[0], "databaseId": 999, "status": "completed", "conclusion": "failure"}
    w.sim["runs"]["e2e.yml"].append({**newer, "createdAt": "2999-01-01T00:00:00+00:00"})
    lines = rk.pass_once(w, st, "ORCH-79", None)
    assert st["release"]["runs"] == [101, 102] and "ci pending, e2e pending" in lines[-1]


def test_a_run_somebody_else_started_later_is_not_taken_for_the_lost_one(tmp_path):
    w, st = Hub(tmp_path, {"e2e.yml": ["made"]}), {}
    listed = w.runs

    def with_a_later_one(workflow, event, branch="develop"):
        rows = listed(workflow, event, branch)
        later = [{**r, "databaseId": 999, "createdAt": "2999-01-01T00:00:00+00:00"} for r in rows]
        return later + rows

    w.runs = with_a_later_one
    rk.pass_once(w, st, "ORCH-79", None)
    assert st["release"]["runs"] == [101, 102]


@pytest.mark.parametrize("plan", [{"e2e.yml": ["no"]}, {"e2e.yml": ["lost", "no"]}])
def test_a_refusal_drops_the_release_as_before(tmp_path, plan):
    w, st = Hub(tmp_path, plan), {}
    with pytest.raises(rk.Refused, match="HTTP 422"):
        rk.pass_once(w, st, "ORCH-79", None)
    assert not st.get("release") and f"drop-{TB31}" in w.did
    assert w.starts.count("e2e.yml") == len(plan["e2e.yml"])


def test_a_bot_check_with_no_answer_is_not_a_refusal(tmp_path):
    w = rk.World(None, cfg(tmp_path, bot="orch-bot"), {}, known=KNOWN)
    w._gh_read = lambda args, timeout=120: subprocess.CompletedProcess(args, 1, "", DIAL)
    with pytest.raises(rk.NoAnswer):
        w.bot_ok()


def by_hand(w, wf, rid=999, at=None, title="run"):
    """A manual run somebody else started on the test branch, same commit."""
    row = {"databaseId": rid, "headSha": DEV, "headBranch": BRANCH, "event": "workflow_dispatch"}
    row |= {"status": "completed", "conclusion": "success", "createdAt": at or rk.now().isoformat()}
    w.sim["runs"].setdefault(wf, []).append(row | {"displayTitle": title})


@pytest.mark.parametrize("title", ["run", "run [keeper 0000]"])
def test_a_run_started_by_hand_is_not_taken_for_a_start_that_never_arrived(tmp_path, title):
    w, st = Hub(tmp_path, {"e2e.yml": ["lost"]}), {}
    listed = w._run

    def someone_else_first(argv, cwd=None, timeout=120):
        if argv[3] == "e2e.yml" and w.starts.count("e2e.yml") == 0:
            by_hand(w, "e2e.yml", title=title)
        return listed(argv, cwd, timeout)

    w._run = someone_else_first
    rk.pass_once(w, st, "ORCH-79", None)
    assert w.starts == ["ci.yml", "e2e.yml", "e2e.yml"]
    assert st["release"]["runs"] == [101, 103]  # the hand-started 999 decides nothing


def test_a_workflow_without_the_id_input_is_started_again_after_a_lost_answer(tmp_path):
    w, st = Hub(tmp_path, {"e2e.yml": ["made"]}), {}
    w.sim["takes_id"] = False
    rk.pass_once(w, st, "ORCH-79", None)
    assert w.starts == ["ci.yml", "e2e.yml", "e2e.yml"] and st["release"]["runs"] == [101, 103]


def test_a_run_gh_did_not_name_is_judged_by_its_one_time_id(tmp_path):
    w, st = Hub(tmp_path), {}
    w.unnamed = set(BOTH)
    rk.pass_once(w, st, "ORCH-79", None)
    assert "runs" not in st["release"] and st["release"]["keys"]["ci.yml"] != st["release"]["keys"]["e2e.yml"]
    by_hand(w, "e2e.yml", at="2999-01-01T00:00:00+00:00")  # newer, green, without the id
    copy = w.made("e2e.yml")[0]["displayTitle"]
    by_hand(w, "e2e.yml", rid=998, at="2999-01-02T00:00:00+00:00", title=copy)  # newer, the id copied
    lines = rk.pass_once(w, st, "ORCH-79", None)
    assert "ci pending, e2e pending" in lines[-1]


@pytest.mark.parametrize("wf", ["ci.yml", "e2e.yml", rk.PROGRAMS])
def test_the_release_workflows_show_the_one_time_id_in_their_run_name(wf):
    text = (Path(__file__).parents[2] / ".github/workflows" / wf).read_text(encoding="utf-8")
    assert releasestart.DECLARES_ID.search(text)
    name = next(x for x in text.splitlines() if x.startswith("run-name:"))
    assert f"format(' {releasestart.marker('{0}')}', inputs.{releasestart.ID_INPUT})" in name
    # the id can never write "(nightly)" or "(catch-up)" into the name, which other readers trust
    assert "inputs.keeper_id && !contains(inputs.keeper_id, '(') && format(" in name


def test_a_run_named_by_id_stays_pinned_when_another_one_was_not_named(tmp_path):
    w, st = Hub(tmp_path), {}
    w.sim["takes_id"], w.unnamed = False, {"e2e.yml"}
    rk.pass_once(w, st, "ORCH-79", None)
    by_hand(w, "ci.yml", at="2999-01-01T00:00:00+00:00")
    lines = rk.pass_once(w, st, "ORCH-79", None)
    assert "ci pending, e2e pending" in lines[-1]


def test_a_run_found_by_its_one_time_id_is_pinned_so_a_copy_never_replaces_it(tmp_path):
    w, st = Hub(tmp_path), {}
    w.unnamed = set(BOTH)
    rk.pass_once(w, st, "ORCH-79", None)
    rk.pass_once(w, st, "ORCH-79", None)
    assert st["release"]["named"] == {"ci.yml": 101, "e2e.yml": 102}
    copy = w.made("e2e.yml")[0]["displayTitle"]
    w.sim["runs"]["e2e.yml"].clear()  # the real run was deleted
    by_hand(w, "e2e.yml", at="2999-01-01T00:00:00+00:00", title=copy)
    assert "e2e none" in rk.pass_once(w, st, "ORCH-79", None)[-1]


def test_a_full_list_of_manual_runs_is_refused_never_judged(tmp_path):
    w = rk.World(None, cfg(tmp_path), None, known=KNOWN)
    asked = []
    w._runs = lambda wf, event, branch, limit=10: asked.append(limit) or [{}] * n
    n = releasestart.HAND_RUNS_MAX - 1
    assert len(releasestart.by_hand(w, "e2e.yml", BRANCH)) == n and asked == [releasestart.HAND_RUNS_MAX]
    n = releasestart.HAND_RUNS_MAX
    with pytest.raises(rk.Refused, match="too many manual runs"):
        releasestart.by_hand(w, "e2e.yml", BRANCH)
