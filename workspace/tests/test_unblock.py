"""The Merge unblocker (`orch github unblock`, ORCH-180): a green pull request on a ticket that did not merge
within STUCK_MIN minutes is merged, or reported when the merge limit is full, or put to the owner when it
changes a workflow file; each said once per commit; off until the role ticket is set; nothing while paused."""

import json

import pytest

from orch import addons, brake, ghlimit, prwait, tickets
from orch import unblock as ub
from orch.errors import Refused

PR = "https://github.com/acme/app/pull/12"
PR2 = "https://github.com/acme/app/pull/13"
HEAD = "a" * 40
OK = {"status": "COMPLETED", "conclusion": "SUCCESS", "name": "test"}
T0 = 1_800_000_000.0
OWN = {"full_name": "acme/app"}
LATER = T0 + ub.STUCK_MIN * 60 + 1


def view(head=HEAD, base="develop", **kw):
    v = {
        "state": "OPEN",
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "reviewDecision": "",
        "baseRefName": base,
        "headRefOid": head,
        "statusCheckRollup": [OK],
    }
    v.update(kw)
    return v


class FakeGH:
    def __init__(self, views, files=None, outcome=None, holders=None):
        self.views, self.file_map, self.outcome = views, files or {}, outcome
        self.holders = holders or {}
        self.merged: list[tuple[str, str]] = []
        self.asked: list[str] = []

    def view(self, url):
        self.asked.append(url)
        return self.views.get(url)

    def files(self, url):
        got = self.file_map.get(url, ["workspace/src/orch/x.py"])
        return {"files": [{"path": p} for p in got]} if isinstance(got, list) else got

    def inside(self, url, head, base):
        return self.holders.get(url, [])

    def merge(self, url, head):
        self.merged.append((url, head))
        return self.outcome or prwait.Outcome(url, True, "merged", f"Merged {url} on green checks.")


@pytest.fixture
def role(proj, new_ticket, run):
    rid = new_ticket("Role: unblock stuck merges")
    ub.set_role(proj, rid)
    return rid


@pytest.fixture
def linked(proj, new_ticket, run):
    tid = new_ticket("Work with a pull request")
    assert run("ref", "add", tid, PR)[0] == 0
    return tid


@pytest.fixture(autouse=True)
def room(monkeypatch):
    """The merge limit has room unless a test says otherwise."""
    rows = [{"kind": "merge", "used": 0, "per_hour": 30, "last_secs_ago": None, "next_in_secs": 0}]
    monkeypatch.setattr(ghlimit, "status", lambda: rows)
    return rows


def history(proj, tid):
    return [h.get("text") or "" for h in tickets.load(proj, tid).get("history") or []]


def two_passes(proj, gh):
    first = ub.run(proj, now=T0, gh=gh)
    return first, ub.run(proj, now=LATER, gh=gh)


# ---------------------------------------------------------------- switch


def test_off_until_role_ticket_set(proj):
    assert ub.run(proj, gh=FakeGH({})) == {"off": True}
    assert "off here" in ub.text({"off": True})


def test_paused_does_nothing(proj, role, linked):
    brake.pause(proj, "human:tester")
    gh = FakeGH({PR: view()})
    assert ub.run(proj, now=LATER, gh=gh) == {"paused": True}
    assert gh.merged == []


def test_settings_refuse_main_and_release(proj):
    with pytest.raises(Refused):
        ub.set_bases(proj, "develop,main")
    with pytest.raises(Refused):
        ub.set_bases(proj, "release/1.2")
    assert ub.set_bases(proj, "develop,next") == ["develop", "next"]
    assert ub.bases(proj) == ["develop", "next"]
    assert ub.merge_on(proj) is False
    ub.set_merge(proj, "on")
    assert ub.merge_on(proj) is True


def test_config_cli(proj, role, run):
    assert run("config", "set", "github.unblock_merge", "on")[0] == 0
    code, out, _ = run("config", "get", "github.unblock_merge")
    assert code == 0 and "on" in out
    code, out, _ = run("github", "unblock", "--json")
    assert code == 0 and json.loads(out)["merge"] is True


# ---------------------------------------------------------------- the green clock


def test_green_is_not_stuck_before_its_time(proj, role, linked):
    ub.set_merge(proj, "on")
    gh = FakeGH({PR: view()})
    res = ub.run(proj, now=T0, gh=gh)
    assert res["watching"] == 1 and gh.merged == [] and res["note"] is None
    res = ub.run(proj, now=T0 + (ub.STUCK_MIN - 1) * 60, gh=gh)
    assert gh.merged == []


def test_new_commit_restarts_the_clock(proj, role, linked):
    ub.set_merge(proj, "on")
    ub.run(proj, now=T0, gh=FakeGH({PR: view()}))
    gh = FakeGH({PR: view(head="b" * 40)})
    ub.run(proj, now=LATER, gh=gh)
    assert gh.merged == []
    ub.run(proj, now=LATER + ub.STUCK_MIN * 60 + 1, gh=gh)
    assert gh.merged == [(PR, "b" * 40)]


@pytest.mark.parametrize(
    "kw",
    [
        {"isDraft": True},
        {"mergeable": "CONFLICTING"},
        {"reviewDecision": "CHANGES_REQUESTED"},
        {"statusCheckRollup": [{"status": "COMPLETED", "conclusion": "FAILURE", "name": "lint"}]},
        {"statusCheckRollup": [{"status": "IN_PROGRESS", "name": "test"}]},
        {"base": "main"},
        {"base": "release/1.0"},
        {"state": "MERGED"},
    ],
)
def test_not_green_or_not_ours_is_left_alone(proj, role, linked, kw):
    ub.set_merge(proj, "on")
    gh = FakeGH({PR: view(**kw)})
    two_passes(proj, gh)
    assert gh.merged == []


# ---------------------------------------------------------------- what it does


def test_stuck_green_is_merged_and_said_once(proj, role, linked):
    ub.set_merge(proj, "on")
    gh = FakeGH({PR: view()})
    _, res = two_passes(proj, gh)
    assert gh.merged == [(PR, HEAD)]
    assert res["merged"] and res["note"].startswith("Merge unblocker")
    assert any("Merge unblocker" in h for h in history(proj, linked))
    assert any("Merge unblocker" in h and "merged" in h for h in history(proj, role))
    ref = next(r for r in tickets.load(proj, linked)["refs"] if r.get("url") == PR)
    assert ref.get("status") == "merged"


def test_merge_off_only_reports_once(proj, role, linked):
    gh = FakeGH({PR: view()})
    _, res = two_passes(proj, gh)
    assert gh.merged == [] and res["reported"]
    before = history(proj, linked)
    assert sum("nothing merged it" in h for h in before) == 1
    ub.run(proj, now=LATER + 600, gh=gh)
    assert history(proj, linked) == before  # the same report is not said again


def test_never_merges_past_a_merge_queue_on_its_base_branch(proj, role, linked, queue_on):
    """#1809: green pull requests into develop were merged by the unblocker, past the merge queue."""
    ub.set_merge(proj, "on")
    gh = FakeGH({PR: view()})
    _, res = two_passes(proj, gh)
    assert gh.merged == [] and res["reported"]
    said = [h for h in history(proj, linked) if "nothing merged it" in h]
    assert len(said) == 1 and f"orch pull-requests queue add {PR} --ticket" in said[0]


def test_merge_limit_full_reports_with_next_place(proj, role, linked, room):
    ub.set_merge(proj, "on")
    room[0].update(used=30, next_in_secs=720)
    gh = FakeGH({PR: view()})
    _, res = two_passes(proj, gh)
    assert gh.merged == [] and res["limit"]
    said = [h for h in history(proj, linked) if "merge limit" in h]
    assert len(said) == 1 and "30 of 30" in said[0] and "12 minutes" in said[0]
    notes = [h for h in history(proj, role) if "waiting for the merge limit" in h]
    ub.run(proj, now=LATER + 600, gh=gh)
    assert [h for h in history(proj, role) if "waiting for the merge limit" in h] == notes  # no repeat


@pytest.mark.parametrize("ci", [".github/workflows/ci.yml", ".github/actions/setup-uv/action.yml"])
def test_workflow_file_asks_the_owner_once(proj, role, linked, ci):
    ub.set_merge(proj, "on")
    gh = FakeGH({PR: view()}, files={PR: [ci, "README.md"]})
    _, res = two_passes(proj, gh)
    assert gh.merged == [] and res["asked"]
    qs = tickets.load(proj, linked)["questions"]
    assert len(qs) == 1 and PR in qs[0]["text"] and "workflow" in qs[0]["text"]
    ub.run(proj, now=LATER + 600, gh=gh)
    assert len(tickets.load(proj, linked)["questions"]) == 1


def test_merge_refused_for_workflow_right_asks_the_owner(proj, role, linked):
    ub.set_merge(proj, "on")
    refused = prwait.Outcome(
        PR, False, "checks passed",
        f"Checks of {PR} passed but GitHub did not merge it: refusing to allow a GitHub App to create or "
        "update workflow without workflows permission",
    )  # fmt: skip
    gh = FakeGH({PR: view()}, outcome=refused)
    _, res = two_passes(proj, gh)
    assert res["asked"] and len(tickets.load(proj, linked)["questions"]) == 1


def test_held_merge_is_said_once(proj, role, linked):
    ub.set_merge(proj, "on")
    held = prwait.Outcome(PR, False, "behind", f"develop keeps changing files of {PR}; not merged.")
    gh = FakeGH({PR: view()}, outcome=held)
    _, res = two_passes(proj, gh)
    assert res["held"]
    ub.run(proj, now=LATER + 600, gh=gh)
    assert sum("keeps changing" in h for h in history(proj, linked)) == 1


def test_merge_card_and_queue_are_left_alone(proj, role, new_ticket, run, queue_on):
    ub.set_merge(proj, "on")
    a = new_ticket("Merged by a person")
    run("ref", "add", a, PR)
    tickets.apply_op(
        proj, a,
        lambda t: t["questions"].append(
            {"id": "q1", "text": "Merge?", "options": [], "answer": None,
             "action": {"merge": PR}, "card": {"kind": "link", "open": PR, "ok_label": "Merge"}}
        ),
        by="agent:x",
    )  # fmt: skip
    b = new_ticket("In the queue")
    run("ref", "add", b, PR2)
    qdir = proj / ".orch" / "addons" / "pull-requests"
    qdir.mkdir(parents=True)
    (qdir / "queue.json").write_text(json.dumps({"entries": [{"url": PR2, "state": "waiting"}]}))
    gh = FakeGH({PR: view(), PR2: view()})
    two_passes(proj, gh)
    assert gh.merged == []


def test_dry_run_writes_nothing(proj, role, linked):
    ub.set_merge(proj, "on")
    gh = FakeGH({PR: view()})
    ub.run(proj, now=T0, gh=gh)
    before = history(proj, linked)
    res = ub.run(proj, now=LATER, gh=gh, dry_run=True)
    assert gh.merged == [] and "would merge" in res["merged"][0]
    assert history(proj, linked) == before


def test_quiet_pass_writes_no_note(proj, role, linked):
    gh = FakeGH({PR: view(state="MERGED")})
    before = history(proj, role)
    res = ub.run(proj, now=LATER, gh=gh)
    assert res["note"] is None and history(proj, role) == before
    assert "Nothing stuck" in ub.text(res)


def test_unreadable_pull_request_keeps_its_clock(proj, role, linked):
    ub.set_merge(proj, "on")
    ub.run(proj, now=T0, gh=FakeGH({PR: view()}))
    res = ub.run(proj, now=T0 + 60, gh=FakeGH({}))
    assert res["errors"]
    gh = FakeGH({PR: view()})
    ub.run(proj, now=LATER, gh=gh)
    assert gh.merged == [(PR, HEAD)]  # green since T0, not since GitHub answered again


def test_one_pass_at_a_time(proj, role, linked):
    assert ub._take_lock(proj)
    assert ub.run(proj, now=T0, gh=FakeGH({PR: view()})) == {"busy": True}
    ub._drop_lock(proj)


def test_merges_per_pass_are_capped(proj, role, new_ticket, run):
    ub.set_merge(proj, "on")
    views = {}
    for n in range(ub.MAX_MERGES + 2):
        url = f"https://github.com/acme/app/pull/{100 + n}"
        tid = new_ticket(f"Work {n}")
        run("ref", "add", tid, url)
        views[url] = view()
    gh = FakeGH(views)
    two_passes(proj, gh)
    assert len(gh.merged) == ub.MAX_MERGES
    ub.run(proj, now=LATER + 600, gh=gh)
    assert len(gh.merged) == ub.MAX_MERGES + 2


# ---------------------------------------------------------------- which links a pass reads (ORCH-5044)


def pull(n):
    return f"https://github.com/acme/app/pull/{n}"


def with_pull(proj, new_ticket, n, status="review"):
    """A ticket with one pull request link still recorded as open, whatever the ticket's own status."""
    tid = new_ticket(f"Work {n}")
    tickets.ref_add(proj, tid, pull(n), "agent:x")

    def op(t):
        t["refs"][0]["status"] = "open"
        t["status"] = status
        t["created_at"] = f"2026-11-16T10:{n // 60:02d}:{n % 60:02d}Z"  # a higher number = a newer ticket

    tickets.apply_op(proj, tid, op, by="agent:x")
    return tid


def test_old_links_on_done_tickets_never_hide_a_live_pull_request(proj, role, new_ticket):
    for n in range(100, 140):
        with_pull(proj, new_ticket, n, "done")
    live = with_pull(proj, new_ticket, 500)
    gh = FakeGH({pull(n): view(state="MERGED") for n in range(100, 140)} | {pull(500): view()})
    first, second = two_passes(proj, gh)
    assert first["watching"] == 1 and second["reported"]
    assert any("nothing merged it" in h for h in history(proj, live))
    assert set(gh.asked) == {pull(500)}


def test_merged_link_is_not_asked_about_again_and_a_closed_one_after_a_day(proj, role, new_ticket):
    with_pull(proj, new_ticket, 1)
    with_pull(proj, new_ticket, 2)
    gh = FakeGH({pull(1): view(state="MERGED"), pull(2): view(state="CLOSED")})
    two_passes(proj, gh)
    assert sorted(gh.asked) == [pull(1), pull(2)]
    ub.run(proj, now=T0 + ub.CLOSED_AGAIN + 1, gh=gh)
    assert sorted(gh.asked) == [pull(1), pull(2), pull(2)]


def test_every_link_gets_its_turn_and_unread_ones_keep_their_clock(proj, role, new_ticket, monkeypatch):
    monkeypatch.setattr(ub, "MAX_PULLS", 2)
    for n in range(1, 6):
        with_pull(proj, new_ticket, n)
    gh = FakeGH({pull(n): view() for n in range(1, 6)})
    res = ub.run(proj, now=T0, gh=gh)
    assert gh.asked == [pull(5), pull(4)] and res["unread"] == 3
    assert "2 green pull request(s) watched, 2 read. 3 more not read in this pass" in ub.text(res)
    ub.run(proj, now=T0 + 600, gh=gh)
    ub.run(proj, now=T0 + 1200, gh=gh)
    assert set(gh.asked) == {pull(n) for n in range(1, 6)}
    pulls = ub.read_state(proj)["pulls"]
    assert pulls[pull(4)]["green_since"] == T0 and len(pulls) == 5


def test_turns_do_not_repeat_the_note_on_the_role_ticket(proj, role, new_ticket, monkeypatch):
    monkeypatch.setattr(ub, "MAX_PULLS", 1)
    with_pull(proj, new_ticket, 1)
    with_pull(proj, new_ticket, 2)
    gh = FakeGH({pull(1): view(), pull(2): view()})
    for i in range(8):
        ub.run(proj, now=T0 + i * 1000, gh=gh)
    assert sum("green and not merged" in h for h in history(proj, role)) == 2  # one per pull request


# ---------------------------------------------------------------- inside another open pull request

WORKFLOW = {PR: [".github/workflows/ci.yml"]}


def questions(proj, tid):
    return tickets.load(proj, tid).get("questions") or []


@pytest.mark.parametrize("merging,files", [(True, WORKFLOW), (True, None), (False, None)])
def test_inside_another_open_one_gets_no_card_no_note_no_merge(proj, role, linked, merging, files):
    ub.set_merge(proj, "on" if merging else "off")
    gh = FakeGH({PR: view()}, files=files, holders={PR: [99]})
    before = history(proj, linked), history(proj, role)
    _, res = two_passes(proj, gh)
    assert gh.merged == [] and res["note"] is None and res["inside"]
    assert questions(proj, linked) == []
    assert (history(proj, linked), history(proj, role)) == before


def test_card_comes_when_the_other_one_is_closed_without_merging(proj, role, linked):
    two_passes(proj, FakeGH({PR: view()}, files=WORKFLOW, holders={PR: [99]}))
    ub.run(proj, now=T0 + 899 * 60, gh=FakeGH({PR: view()}, files=WORKFLOW))
    (q,) = questions(proj, linked)
    assert "passed its checks 15 hours ago" in q["text"]


@pytest.mark.parametrize(
    "kw,holders,why",
    [
        ({"state": "MERGED"}, {}, "is merged"),
        ({"state": "CLOSED"}, {}, "is closed"),
        ({"isDraft": True}, {}, "is a draft"),
        ({}, {PR: [99]}, "inside #99"),
    ],
)
def test_open_card_closes_when_it_no_longer_applies(proj, role, linked, kw, holders, why):
    two_passes(proj, FakeGH({PR: view()}, files=WORKFLOW))
    res = ub.run(proj, now=LATER + 600, gh=FakeGH({PR: view(**kw)}, files=WORKFLOW, holders=holders))
    (q,) = questions(proj, linked)
    assert why in q["taken_back"]["reason"] and res["closed"] == ["#12"]
    assert "took back" in res["note"]
    if kw.get("state") != "MERGED":  # the reason gone again: asked again
        again = FakeGH({PR: view()}, files=WORKFLOW)
        ub.run(proj, now=LATER + 2 * ub.CLOSED_AGAIN, gh=again)  # green again: the clock starts
        ub.run(proj, now=LATER + 2 * ub.CLOSED_AGAIN + ub.STUCK_MIN * 60 + 1, gh=again)
        assert [x["answer"] is None for x in questions(proj, linked)] == [False, True]


def test_card_asked_again_is_noted_again(proj, role, linked):
    gh = FakeGH({PR: view()}, files=WORKFLOW)
    two_passes(proj, gh)
    ub.run(proj, now=LATER + 600, gh=FakeGH({PR: view()}, files=WORKFLOW, holders={PR: [99]}))
    res = ub.run(proj, now=LATER + 1200, gh=gh)
    assert res["asked"] and res["new"]


def test_open_card_stays_without_an_answer_from_github(proj, role, linked):
    two_passes(proj, FakeGH({PR: view()}, files=WORKFLOW))
    for gh in (FakeGH({}), FakeGH({PR: view()}, files=WORKFLOW, holders={PR: None})):
        ub.run(proj, now=LATER + 600, gh=gh)
        assert [q["answer"] for q in questions(proj, linked)] == [None]


def test_answered_card_is_not_repeated_after_the_checks_ran_again(proj, role, linked):
    gh = FakeGH({PR: view()}, files=WORKFLOW)
    two_passes(proj, gh)
    tickets.take_back(proj, linked, questions(proj, linked)[0]["id"], "leave it", ub.BY)
    ub.run(proj, now=LATER + 600, gh=FakeGH({PR: view(statusCheckRollup=[])}))
    ub.run(proj, now=LATER + 1200, gh=gh)
    ub.run(proj, now=LATER + 3000, gh=gh)
    assert len(questions(proj, linked)) == 1


def test_in_doubt_at_most_one_question_a_day_and_no_merge(proj, role, linked, new_ticket, run):
    ub.set_merge(proj, "on")
    other = new_ticket("Another workflow change")
    run("ref", "add", other, PR2)
    both = {PR: view(), PR2: view(head="b" * 40)}
    gh = FakeGH(both, files={**WORKFLOW, PR2: WORKFLOW[PR]}, holders={PR: None, PR2: None})
    two_passes(proj, gh)
    asked = questions(proj, linked) + questions(proj, other)
    assert len(asked) == 1 and "check that first" in asked[0]["text"]
    ub.run(proj, now=LATER + 600, gh=gh)
    assert len(questions(proj, linked) + questions(proj, other)) == 1
    ub.run(proj, now=LATER + ub.DOUBT_EVERY, gh=gh)
    assert len(questions(proj, linked)) == len(questions(proj, other)) == 1
    plain = FakeGH({PR: view()}, holders={PR: None})
    ub.run(proj, now=LATER + 3 * ub.DOUBT_EVERY, gh=plain)
    assert plain.merged == []


@pytest.mark.parametrize("fork", [{"full_name": "stranger/app"}, None])
def test_a_forks_pull_request_holds_nothing(monkeypatch, fork):
    row = {"number": 99, "state": "open", "base": {"ref": "develop"}, "head": {"sha": "c" * 40, "repo": fork}}
    out = json.dumps([row])
    monkeypatch.setattr(ub, "_gh", lambda: "/fake/gh")
    monkeypatch.setattr(ub.ghmerge, "_gh_plain", lambda *a: type("P", (), {"returncode": 0, "stdout": out})())
    assert ub.GitHub().inside(PR, HEAD, "develop") == []


def test_a_draft_twin_with_the_same_head_holds_nothing(monkeypatch):
    row = {
        "number": 7,
        "state": "open",
        "draft": True,
        "base": {"ref": "develop"},
        "head": {"sha": HEAD, "repo": OWN},
    }
    out = json.dumps([row])
    monkeypatch.setattr(ub, "_gh", lambda: "/fake/gh")
    monkeypatch.setattr(ub.ghmerge, "_gh_plain", lambda *a: type("P", (), {"returncode": 0, "stdout": out})())
    assert ub.GitHub().inside(PR, HEAD, "develop") == []


@pytest.mark.parametrize(
    "rows,expected",
    [
        ([(12, "open", "develop", HEAD)], []),  # itself
        ([(99, "open", "develop", "c" * 40)], [99]),
        ([(99, "closed", "develop", "c" * 40)], []),
        ([(99, "open", "next", "c" * 40)], []),
        ([(99, "open", "develop", HEAD)], []),  # the same head: the lower number is asked about
        ([(7, "open", "develop", HEAD)], [7]),
        (None, None),
    ],
)
def test_github_says_which_open_ones_hold_the_commit(monkeypatch, rows, expected):
    out = json.dumps(
        None if rows is None
        else [{"number": n, "state": s, "base": {"ref": b}, "head": {"sha": h, "repo": OWN}}
              for n, s, b, h in rows]
    )  # fmt: skip
    seen = []

    def fake(gh, args, timeout):
        seen.append(args)
        return type("P", (), {"returncode": 0, "stdout": out})()

    monkeypatch.setattr(ub, "_gh", lambda: "/fake/gh")
    monkeypatch.setattr(ub.ghmerge, "_gh_plain", fake)
    assert ub.GitHub().inside(PR, HEAD, "develop") == expected
    assert seen == [["api", f"repos/acme/app/commits/{HEAD}/pulls?per_page=100"]]


# ---------------------------------------------------------------- prwait: merged meanwhile


def test_run_one_counts_a_merge_by_someone_else_as_merged(monkeypatch):
    """A helper's `orch ref wait --merge` whose merge GitHub refuses because the unblocker merged it first
    says merged, not 'GitHub did not merge it'."""
    states = iter(["OPEN", "OPEN"])

    class Src:
        gh = "/fake/gh"

        def view(self):
            return {"state": next(states, "MERGED"), "baseRefName": "develop", "headRefOid": HEAD}

        def landed(self, head, base):
            return []

        def changed_files(self):
            return ["a.py"]

        def take(self, kind, what):
            return True

    monkeypatch.setattr(prwait, "wait", lambda src, timeout=0, **_: prwait.Verdict(True, "all passed"))
    monkeypatch.setattr(
        prwait, "_run",
        lambda argv, timeout=30: type(
            "P", (), {"returncode": 1, "stderr": "Pull request is not open", "stdout": ""}
        )(),
    )  # fmt: skip
    monkeypatch.setattr(ghlimit, "give_back", lambda kind, what: True)
    o = prwait.run_one(PR, True, src=Src())
    assert o.ok and o.status == "merged" and "meanwhile" in o.line


# ---------------------------------------------------------------- the merge queue is the way in (ORCH-6343)


def in_queue(proj, *rows):
    qdir = proj / ".orch" / "addons" / "pull-requests"
    qdir.mkdir(parents=True, exist_ok=True)
    (qdir / "queue.json").write_text(json.dumps({"entries": list(rows)}))


@pytest.mark.parametrize("state", ["waiting", "running", "out", None])
@pytest.mark.parametrize("holders", [[], None])
def test_a_workflow_file_never_asks_to_merge_past_the_queue(proj, role, linked, queue_on, state, holders):
    """#6900 was taken out of the queue for eleven minutes to be put back: the card came in between."""
    in_queue(proj, *([{"url": PR, "state": state}] if state else []))
    gh = FakeGH({PR: view()}, files=WORKFLOW, holders={PR: holders})
    two_passes(proj, gh)
    ub.run(proj, now=LATER + 600, gh=gh)
    assert questions(proj, linked) == [] and gh.merged == []
    said = [h for h in history(proj, linked) if "nothing merged it" in h]
    out_of_line = state in ("out", None) and holders == []  # in doubt nothing is said
    assert len(said) == out_of_line
    assert not said or f"orch pull-requests queue add {PR} --ticket" in said[0]


def test_the_queue_is_the_next_step_also_while_the_merge_limit_is_full(proj, role, linked, queue_on, room):
    ub.set_merge(proj, "on")
    room[0].update(used=30, next_in_secs=720)
    _, res = two_passes(proj, FakeGH({PR: view()}, files=WORKFLOW))
    assert res["reported"] and not res["limit"]


@pytest.mark.parametrize("state", ["waiting", "running"])
def test_an_open_card_goes_away_once_the_queue_holds_it(proj, role, linked, queue_on, monkeypatch, state):
    gh = FakeGH({PR: view()}, files=WORKFLOW)
    with monkeypatch.context() as m:
        m.setattr(addons, "active", lambda root: {})  # asked before this workspace had a queue
        two_passes(proj, gh)
    assert [q["answer"] for q in questions(proj, linked)] == [None]
    in_queue(proj, {"url": PR, "state": state})
    res = ub.run(proj, now=LATER + 600, gh=gh)
    (q,) = questions(proj, linked)
    assert "merge queue" in q["taken_back"]["reason"] and res["closed"] == ["#12"]


def test_a_base_branch_without_a_queue_still_asks(proj, role, linked, queue_on):
    ub.set_bases(proj, "develop,next")
    two_passes(proj, FakeGH({PR: view(base="next")}, files=WORKFLOW))
    assert len(questions(proj, linked)) == 1


# ---------------------------------------------------------------- the merge queue's stricter check (#6948)

MOVED_AWAY = {"path": "docs/old-ci.yml", "changeType": "RENAMED", "previousPath": ".github/workflows/ci.yml"}
MANY = [{"path": f"docs/{n}.md"} for n in range(100)]


@pytest.mark.parametrize(
    "seen, named",
    [
        ({"files": [MOVED_AWAY]}, True),
        ({"files": [{"path": "docs/a.md", "changeType": "RENAMED"}]}, False),  # its old path is not known
        ({"files": MANY}, False),  # GitHub's list ends here: a workflow could be in the rest
        ({"files": [{"path": "CODEOWNERS"}]}, False),
        ({"files": [{"path": ".github/CODEOWNERS"}]}, False),
        ({"files": [{"path": "docs/CODEOWNERS"}]}, False),
    ],
)
def test_what_the_code_owner_merges_is_asked_never_merged(proj, role, linked, seen, named):
    ub.set_merge(proj, "on")
    gh = FakeGH({PR: view()}, files={PR: seen})
    _, res = two_passes(proj, gh)
    assert gh.merged == [] and res["asked"]
    (q,) = tickets.load(proj, linked)["questions"]
    assert PR in q["text"] and ("workflow file" in q["text"]) is named  # says so only when it is one


def test_a_long_list_that_was_read_whole_is_merged(proj, role, linked):
    ub.set_merge(proj, "on")
    gh = FakeGH({PR: view()}, files={PR: {"files": [*MANY, {"path": "docs/x.md"}], "filesWhole": True}})
    two_passes(proj, gh)
    assert gh.merged


def test_files_of_another_commit_decide_nothing(proj, role, linked):
    ub.set_merge(proj, "on")
    gh = FakeGH({PR: view()}, files={PR: {"files": [{"path": "a.py"}], "headRefOid": "f" * 40}})
    _, res = two_passes(proj, gh)
    assert gh.merged == [] and not res["asked"] and "did not list the files" in " ".join(res["errors"])


def _files_read(monkeypatch, listed, whole, count=None):
    """GitHub.files with gh scripted: `listed` is gh's own list, `whole` the pull request's own one."""
    count = len(whole or listed) if count is None else count
    head = {"headRefOid": HEAD, "baseRefName": "develop", "changedFiles": count}

    def gh(exe, args, timeout):
        if args[0] == "api":
            out = "\n".join(json.dumps(f) for f in whole or [])
            return type("P", (), {"returncode": 0 if whole else 1, "stdout": out, "stderr": ""})()
        out = json.dumps({**head, "files": listed})
        return type("P", (), {"returncode": 0, "stdout": out, "stderr": ""})()

    monkeypatch.setattr(ub, "_gh", lambda: "/fake/gh")
    monkeypatch.setattr(ub.ghmerge, "_gh_plain", gh)
    return ub.GitHub().files(PR)


def test_the_old_path_of_a_renamed_file_and_the_rest_of_a_long_list_are_read(monkeypatch):
    old = ".github/workflows/ci.yml"
    row = {"filename": "docs/old-ci.yml", "previous_filename": old, "status": "renamed"}
    got = _files_read(monkeypatch, [{"path": "docs/old-ci.yml", "changeType": "RENAMED"}], [row])
    assert got["files"] == [MOVED_AWAY] and ub.ghmerge.owner_change(got)
    rows = [{"filename": f["path"], "previous_filename": None, "status": "modified"} for f in MANY]
    more = _files_read(monkeypatch, MANY, [*rows, {**rows[0], "filename": ".github/workflows/x.yml"}])
    assert len(more["files"]) == 101 and ub.ghmerge.owner_change(more)
    plain = _files_read(monkeypatch, MANY, [*rows, {**rows[0], "filename": "docs/y.md"}])
    assert not ub.ghmerge.owner_change(plain)


def test_a_list_github_did_not_give_is_read_again_and_one_too_long_asks_a_person(monkeypatch):
    assert _files_read(monkeypatch, MANY, None, count=150) is None  # the next pass reads it again
    assert ub.ghmerge.owner_change(_files_read(monkeypatch, MANY, None, count=5000))
