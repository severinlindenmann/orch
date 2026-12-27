"""One ticket per red run (ORCH-6343): the release keeper and the Development expert look, in the same place,
for an open ticket about the same failure before either opens one, whoever made it and whatever it is called
now. On 27 Dec one red e2e run gave three tickets and one red clock test two."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from orch import config, redrun, runs, tickets
from orch import devexpert as de
from orch import releasekeeper as rk

REPO = "acme/app"
(ROLLUP,) = rk.ROLLUP_JOBS
SHA = "4" * 40
URL = f"https://github.com/{REPO}/actions/runs/"
RELEASE, NIGHTLY, CLOCK = 52049448701, 52049886466, 52055855036
SCENARIOS = ("A-MKT2", "P5", "MAC1")
NODE = "tests/test_msgtrust.py::test_an_unlisted_forgery_is_refused - IndexError: list index out of range"
T = datetime(2026, 12, 27, 5, 0, tzinfo=UTC)


def e2e_log(*names):
    at = "e2e (1/2)\tUNKNOWN STEP\t2026-12-27T03:43:46.6853174Z "
    lines = [f"{n:<5} FAIL the row says None" for n in names]
    lines += ["MSG-F PASS offline: waits", "SUMMARY local: 5 pass, 1 fail, 0 skip"]
    return "\n".join(at + x for x in lines)


class Actions:
    """GitHub's runs as `gh run view` tells them; counts what was read."""

    def __init__(self):
        self.runs, self.read = {}, []

    def add(self, rid, wf, jobs, log="", branch="develop", sha=SHA, event="workflow_dispatch"):
        jobs = [{"name": n, "status": "completed", "conclusion": "failure"} for n in jobs]
        jobs.append({"name": "fine", "status": "completed", "conclusion": "success"})
        view = {"workflowName": wf, "headBranch": branch, "headSha": sha, "event": event, "jobs": jobs}
        self.runs[str(rid)] = (view, log)

    def __call__(self, args):
        self.read.append(args[2])
        view, log = self.runs.get(args[2], (None, None))
        if view is None:
            return SimpleNamespace(returncode=1, stdout="", stderr="not found")
        out = log if "--log-failed" in args else json.dumps(view)
        return SimpleNamespace(returncode=0 if out is not None else 1, stdout=out or "", stderr="")


@pytest.fixture
def actions():
    gh = Actions()
    gh.add(RELEASE, "e2e", ["e2e (1/2)", "e2e (2/2)"], e2e_log(*SCENARIOS), "release-test/108-44444444")
    gh.add(NIGHTLY, "e2e", ["e2e (2/2)", "e2e (1/2)"], e2e_log(*reversed(SCENARIOS)))
    gh.add(CLOCK, "ci", ["clock / at 23:59:40 UTC", ROLLUP], f"clock\tx\t2026Z FAILED {NODE}", event="push")
    return gh


@pytest.fixture
def started(monkeypatch):
    calls = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **kw: calls.append(tid) or {})
    return calls


@pytest.fixture
def role(new_ticket):
    return new_ticket("Role ticket")


def expert(proj, role, actions, *found, st=None):
    """One pass of the Development expert's red runs: (kind, workflow, run)."""
    jobs = {
        r: [j["name"] for j in actions.runs[str(r)][0]["jobs"] if j["name"] != "fine"] for _, _, r in found
    }
    red = [
        {"key": f"{k}-{wf}", "kind": k, "workflow": wf, "run": r, "url": f"{URL}{r}", "at": "x",
         "jobs": jobs[r]}
        for k, wf, r in found
    ]  # fmt: skip
    st = {"branch": "develop"} if st is None else st
    return de.handle_red(proj, role, red, st, False, T, gh=SimpleNamespace(repo=REPO, read=actions))


def keeper(proj, role, actions, rid, wf, st=None):
    """The release keeper's red ticket for one run, written for real."""
    w = rk.World(proj, rk.Cfg(proj), {"gh": actions}, known={})
    w.cfg.repo = REPO
    w.tickets = lambda: [{k: t.get(k) for k in rk.TICKET_FIELDS} for t in tickets.list_all(proj)]
    w.act = lambda what, fn=None: (w.did.append(what), fn() if fn else None)[1]
    r = {"databaseId": rid, "url": f"{URL}{rid}"}
    words = f"{wf} run is red on develop"
    return rk.red(
        w, {} if st is None else st, role, f"{words} (release 108 blocked)", words,
        f"The full {wf} run failed: {URL}{rid}.", f"The next {wf} run on develop is green", run_=r,
    )  # fmt: skip


def opened(proj):
    return [t for t in tickets.list_all(proj) if (t["history"][0]["by"]) in (de.BY, rk.BY)]


def links(proj, tid):
    return [r.get("url") for r in tickets.load(proj, tid)["refs"]]


# ---------------------------------------------------------------- the two real cases of 27 Dec


def test_a_persons_ticket_that_names_the_run_takes_both_roles(proj, role, actions, started):
    tid = tickets.create(
        proj, "Release 108: six end-to-end scenarios are red", "agent:claude",
        fields={"note": f"Run {RELEASE} on 4fe315f1b2. Blocks the cut of release 108."},
    )["id"]  # fmt: skip
    keeper(proj, role, actions, RELEASE, "e2e")
    done = expert(proj, role, actions, ("nightly", "e2e", NIGHTLY))
    assert opened(proj) == [] and started == []
    assert f"{URL}{RELEASE}" in links(proj, tid) and f"{URL}{NIGHTLY}" in links(proj, tid)
    assert "opened" not in done[0]


@pytest.mark.parametrize("first", ["keeper", "expert"])
def test_whichever_role_sees_it_first_the_other_opens_nothing(proj, role, actions, started, first):
    def by_keeper():
        keeper(proj, role, actions, CLOCK, "ci")

    def by_expert():
        expert(proj, role, actions, ("branch", "ci", CLOCK))

    for n, step in enumerate((by_keeper, by_expert) if first == "keeper" else (by_expert, by_keeper)):
        step()
        (t,) = opened(proj)
        if n == 0:  # its helper gives it a better name
            tickets.edit(proj, t["id"], "One relay test fails near midnight", "agent:x")
    assert len(started) == 1 and f"{URL}{CLOCK}" in links(proj, t["id"])


def test_the_expert_says_a_later_run_on_the_ticket_it_joined(proj, role, actions, started):
    tid = tickets.create(proj, "Scenarios are red", "agent:x", fields={"note": f"{URL}{RELEASE}"})["id"]
    st = {"branch": "develop"}
    expert(proj, role, actions, ("nightly", "e2e", NIGHTLY), st=st)
    assert st["red"]["nightly-e2e"]["ticket"] == tickets.load(proj, tid)["key"]
    actions.add(NIGHTLY + 1, "e2e", ["e2e (1/2)"], e2e_log("P5"))
    expert(proj, role, actions, ("nightly", "e2e", NIGHTLY + 1), st=st)
    assert opened(proj) == []
    assert any(f"run {NIGHTLY + 1}" in h["text"] for h in tickets.load(proj, tid)["history"])


# ---------------------------------------------------------------- a different fault keeps its own ticket


@pytest.mark.parametrize(
    "wf,jobs,log,kw",
    [
        ("e2e", ["e2e (1/2)"], e2e_log("P5", "W-9"), {}),  # one more scenario is red
        ("e2e", ["e2e (1/2)", "phone"], e2e_log("P5"), {}),  # one more job is red
        ("ci", ["e2e (1/2)"], e2e_log("P5"), {}),  # another workflow
        ("e2e", ["e2e (1/2)"], "no test named", {"sha": "6" * 40}),  # not known which tests
        ("e2e", ["e2e (1/2)", "e2e (2/2)"], e2e_log("P5"), {"sha": "6" * 40}),  # a job without a test's name
        ("e2e", ["e2e (1/2)"], None, {}),  # the log is not there
        ("e2e", [ROLLUP], "", {}),  # only the roll-up job: nothing to compare
    ],
)
def test_a_really_different_failure_gets_its_own_ticket(proj, role, actions, started, wf, jobs, log, kw):
    tickets.create(proj, "Scenarios are red", "agent:x", fields={"note": f"{URL}{RELEASE}"})
    actions.add(77, wf, jobs, log, **kw)
    expert(proj, role, actions, ("nightly", wf, 77))
    assert len(opened(proj)) == 1


@pytest.mark.parametrize("kw", [{"branch": "copilot/x"}, {"event": "pull_request"}])
def test_a_ticket_with_the_red_run_of_its_own_branch_is_not_about_develop(proj, role, actions, started, kw):
    actions.add(88, "e2e", ["e2e (1/2)", "e2e (2/2)"], e2e_log(*SCENARIOS), **{"sha": "5" * 40, **kw})
    tickets.create(proj, "A feature", "agent:x", fields={"note": f"red here too: {URL}88"})
    expert(proj, role, actions, ("nightly", "e2e", NIGHTLY))
    assert len(opened(proj)) == 1


@pytest.mark.parametrize("status", ["done", "dropped"])
def test_a_closed_ticket_does_not_swallow_a_fault_that_comes_back(proj, role, actions, started, status):
    tid = tickets.create(proj, "Scenarios are red", "agent:x", fields={"note": f"{URL}{RELEASE}"})["id"]
    tickets.set_status(proj, tid, status, "human:t")
    keeper(proj, role, actions, NIGHTLY, "e2e")
    assert len(opened(proj)) == 1


@pytest.mark.parametrize("sha,made", [(SHA, 0), ("6" * 40, 1)])
def test_a_job_without_named_tests_is_the_same_only_on_the_same_commit(
    proj, role, actions, started, sha, made
):
    actions.add(70, "ci", ["lint"], "lint\ts\t2026Z error: unused import")
    actions.add(71, "ci", ["lint"], "lint\ts\t2026Z error: expected one of", sha=sha)
    tickets.create(proj, "Lint is red", "agent:x", fields={"note": f"{URL}70"})
    expert(proj, role, actions, ("nightly", "ci", 71))
    assert len(opened(proj)) == made


def test_the_ticket_of_a_late_nightly_is_not_about_what_failed_in_it(proj, role, actions, started):
    late = {
        "key": "missed-e2e", "kind": "missed", "cause": "late", "workflow": "e2e", "run": NIGHTLY,
        "url": f"{URL}{NIGHTLY}", "at": "x", "why": "the nightly run started 7 h late",
    }  # fmt: skip
    st = {"branch": "develop"}
    de.handle_red(proj, role, [late], st, False, T)
    de._write_state(proj, st)
    keeper(proj, role, actions, NIGHTLY, "e2e")
    assert sorted(t["title"][:12] for t in opened(proj)) == ["Nightly runs", "e2e run is r"]
    (red,) = [t for t in opened(proj) if t["title"].startswith("e2e")]
    expert(proj, role, actions, ("nightly", "e2e", NIGHTLY), st=st)
    assert len(opened(proj)) == 2 and st["red"]["nightly-e2e"]["ticket"] == red["key"]


def test_a_dry_run_only_says_it(proj, role, actions, started):
    tid = tickets.create(proj, "Scenarios are red", "agent:x", fields={"note": f"{URL}{RELEASE}"})["id"]
    red = {"key": "nightly-e2e", "kind": "nightly", "workflow": "e2e", "run": NIGHTLY, "url": "u", "at": "x"}
    st: dict = {}
    (line,) = de.handle_red(proj, role, [red], st, True, T, gh=SimpleNamespace(repo=REPO, read=actions))
    assert line.startswith("would add") and links(proj, tid) == [] and st == {"red": {}}


def test_the_role_ticket_itself_is_never_the_one(proj, role, actions, started):
    tickets.ref_add(proj, role, f"{URL}{NIGHTLY}", "human:t")
    expert(proj, role, actions, ("nightly", "e2e", NIGHTLY))
    assert len(opened(proj)) == 1


@pytest.mark.parametrize(
    ("setting", "seen_by"),
    [("dev_expert", "keeper"), ("unblock", "keeper"), ("unblock", "expert"), ("release_keeper", "expert")],
)
def test_another_roles_ticket_that_names_a_run_is_never_the_one(
    proj, role, new_ticket, actions, started, setting, seen_by
):
    other = new_ticket("Another role's standing ticket")
    tickets.ref_add(proj, other, f"{URL}{NIGHTLY}", "human:t")
    ref = tickets.load(proj, other)["key"].lower()
    config.set_key(proj, "github", setting, ref)
    if seen_by == "keeper":
        keeper(proj, role, actions, NIGHTLY, "e2e")
    else:
        expert(proj, role, actions, ("nightly", "e2e", NIGHTLY))
    assert len(opened(proj)) == 1


# ---------------------------------------------------------------- the look-up


def test_run_ids_are_read_from_links_and_words_of_this_repository_only():
    t = {
        "title": "Red", "summary": None, "note": f"Run {RELEASE}, see {URL}7/job/{CLOCK} on 4fe315f1b2",
        "refs": [{"url": f"https://github.com/other/app/actions/runs/{NIGHTLY}"}, "odd"],
    }  # fmt: skip
    assert redrun.run_ids(t, REPO) == {str(RELEASE), "7"}


def test_failed_tests_of_every_kind_of_log():
    log = "\n".join(
        [
            f"clock\tstep\t2026-12-27T04:28:13.2Z FAILED {NODE}",
            "j\ts\t2026Z ERROR tests/test_x.py - ImportError",
            "j\ts\t2026Z ERROR the server did not answer",
            "j\ts\t2026Z not ok 12 - opens the menu",
            "j\ts\t2026Z ✖ closes the menu (12.5ms)",
            "j\ts\t2026Z test keys::rotate ... FAILED",
            e2e_log("A-MKT2"),
        ]
    )
    assert set().union(*redrun.failed_tests(log).values()) == {
        "tests/test_msgtrust.py::test_an_unlisted_forgery_is_refused", "tests/test_x.py", "opens the menu",
        "closes the menu", "keys::rotate", "A-MKT2",
    }  # fmt: skip


def test_github_is_not_asked_when_the_ticket_names_the_run_and_only_so_often_else(actions):
    row = {"id": "t_1", "status": "open", "note": f"run {RELEASE}", "refs": []}
    assert redrun.open_ticket([row], RELEASE, REPO, actions) is row and actions.read == []
    many = [{"id": f"t_{n}", "status": "open", "note": f"{URL}{n}"} for n in range(1, 60)]
    assert redrun.open_ticket(many, NIGHTLY, REPO, actions) is None
    assert len(actions.read) <= redrun.MAX_LOOK + 1
