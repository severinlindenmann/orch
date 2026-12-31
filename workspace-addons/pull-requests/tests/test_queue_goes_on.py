"""A push to a pull request whose group is running ends the group only when it brings changes of a person:
one that only takes in the base branch, or one of the helpers' own, waits its turn (28 Dec 2026: a helper took
develop into a member and the group behind it was thrown away too)."""

import pytest
import test_queue_lost_group as lg
from orch import ghmerge, secreview
from test_queue_lost_group import add, make, members, once, push, states, url
from test_queue_safety import nothing_left_behind

from orch_pull_requests import github, runner, store

lost, world = lg.lost, lg.world  # the runner's own waiter; only GitHub is a stand-in


def newer(w, why):
    """GitHub's answer on what the new commits are; asked: (old head, new head) pairs."""
    asked = []

    def ask(repo, base, old, new, login):
        asked.append((old, new))
        return None if why is None else (why, [{"path": "a.txt"}])

    w.newer = ask
    return asked


@pytest.mark.parametrize("why", ["only takes in develop", "comes from a helper"])
def test_the_group_goes_on_and_the_newer_commit_waits_its_turn(ws, lost, why):
    newer(lost, why)
    lost.stuck = [[1, 2, 3]]
    checked = lost.head(2)
    once(lost, lambda: (push(lost, 2), lost.stuck.clear()))  # the checks end a moment later
    logs: list[str] = []
    add(ws, 1, 2, 3)
    make(ws, lost, logs).run()
    first = members(lost)[0]
    assert first == [1, 2, 3] and lost.cancelled == [], logs
    assert lost.landed(1) and lost.landed(3)
    assert states(ws)[1] == states(ws)[3] == "merged"
    assert states(ws)[2] == "merged" and lost.head(2) != checked and lost.landed(2), logs  # in its own turn
    assert any("#2" in x and why in x for x in logs), logs
    nothing_left_behind(ws, lost)


def test_other_changes_end_the_group_as_before(ws, lost):
    newer(lost, "")
    lost.stuck = [[1, 2, 3]]
    once(lost, lambda: push(lost, 2))
    add(ws, 1, 2, 3)
    make(ws, lost).run()
    assert members(lost) == [[1, 2, 3], [1, 3], [2]] and len(lost.cancelled) == 1


def test_a_running_group_holds_its_branches(ws, lost):
    seen = []
    real = lost.pr

    def pr(u):
        v = real(u)
        if v and u not in lost.groups:
            v["headRefName"] = "fix/" + u.rsplit("/", 1)[1]
        return v

    lost.pr = pr
    lost.stuck = [[1, 2]]
    once(lost, lambda: seen.extend(store.held_branches(ws)))
    add(ws, 1, 2)
    make(ws, lost).run()
    assert sorted(h["branch"] for h in seen) == ["fix/1", "fix/2"]
    assert {h["repo"] for h in seen} == {"acme/app"}
    why = next(h["why"] for h in seen if h["branch"] == "fix/1")
    assert url(1) in why
    assert "Do not take it out to add work: in a running group that cancels the whole group" in why
    assert store.held_branches(ws) == []  # merged: a push is welcome again


def test_a_pull_request_asked_out_is_not_held(ws, lost):
    store.add(ws, url(1), by="human:p", ticket=None, repo="acme/app", number=1, base="develop")
    store.set_state(ws, url(1), runner.RUNNING, "in a group", held="fix/1")
    assert [h["branch"] for h in store.held_branches(ws)] == ["fix/1"]
    store.remove(ws, url(1), "human:p")
    assert store.held_branches(ws) == []


# -- what GitHub's compare says -------------------------------------------------------------------------------
def commit(sha, who="person", parents=1):
    return {"sha": sha, "author": {"login": who}, "committer": {"login": who}, "parents": [{}] * parents}


def changed(name, patch="@@ -1 +1 @@\n-a\n+b"):
    return {"filename": name, "status": "modified", "patch": patch, "sha": "f" * 40}


class Compare(github.GitHub):
    def __init__(self, answers):
        self.answers = answers

    def _json(self, *args):
        return self.answers.get(args[-1].rsplit("/", 1)[1].split("?")[0])


def compare(fresh, before=None, after=None, status="ahead"):
    before = [changed("x.py")] if before is None else before
    after = before if after is None else after
    shas = [c["sha"] for c in fresh]
    theirs = [commit("base1", "other")]  # came in with the base branch
    return Compare({
        "old...new": {"status": status, "total_commits": len(fresh) + 1, "commits": fresh + theirs},
        "develop...old": {"files": before, "commits": [], "total_commits": 0},
        "develop...new": {"files": after, "commits": fresh, "total_commits": len(shas)},
    })  # fmt: skip


def ask(gh, login="bot"):
    got = gh.newer("acme/app", "develop", "old", "new", login)
    return got if got is None else got[0]


def test_a_merge_of_the_base_only_takes_it_in_whoever_made_it():
    # the lines moved (other hunk header, other blob), the change is the same
    moved = [dict(changed("x.py", "@@ -9 +9 @@\n-a\n+b"), sha="e" * 40)]
    assert ask(compare([commit("m", parents=2)], after=moved)) == "only takes in develop"


def test_a_merge_with_hand_changes_is_not_only_the_base():
    got = compare([commit("m", parents=2)], after=[changed("x.py", "@@ -1 +1 @@\n-a\n+c")])
    assert ask(got) == ""
    assert ask(compare([commit("m", parents=2)], after=[changed("x.py"), changed("y.py")])) == ""


def test_a_helpers_commits_wait_their_turn_and_a_persons_do_not():
    after = [changed("x.py"), changed("y.py")]
    assert ask(compare([commit("h", "Bot")], after=after)) == "comes from a helper"
    assert ask(compare([commit("h", "bot"), commit("p")], after=after)) == ""
    assert ask(compare([commit("h", "bot")], after=after), login=None) == ""


def test_the_files_of_the_checked_commit_come_back():
    got = compare([commit("h", "bot")], before=[changed("sec.py")], after=[])
    assert got.newer("acme/app", "develop", "old", "new", "bot")[1] == [
        {"path": "sec.py", "changeType": "MODIFIED"}
    ]


def test_a_moved_file_keeps_its_old_name_for_the_security_rule():
    """A guarded file moved elsewhere (ORCH-6622): the rule must still see where it came from, or see that GitHub
    did not say it."""
    moved = {**changed("else/where.py"), "status": "renamed", "previous_filename": "guarded/keys.py"}
    files = compare([commit("h", "bot")], before=[moved]).newer("acme/app", "develop", "old", "new", "bot")[1]
    assert secreview.open_hits({"files": files}, ("guarded/*",)) == ["guarded/keys.py"]
    assert ghmerge.changed_paths(files) == ["else/where.py", "guarded/keys.py"]
    del moved["previous_filename"]
    files = compare([commit("h", "bot")], before=[moved]).newer("acme/app", "develop", "old", "new", "bot")[1]
    assert secreview.open_hits({"files": files}, ("guarded/*",)) and ghmerge.changed_paths(files) is None


def test_a_rewritten_branch_ends_the_group_and_no_answer_is_no_answer():
    assert ask(compare([commit("h", "bot")], status="diverged")) == ""
    assert ask(Compare({})) is None


def test_a_red_group_of_one_with_a_newer_commit_is_not_thrown_out(ws, lost):
    """Its red verdict is about the older commit: the newer one (maybe the fix) is checked."""
    newer(lost, "comes from a helper")
    checked = lost.head(1)
    lost.bad, lost.stuck = {1}, [[1]]
    once(lost, lambda: (push(lost, 1), lost.bad.clear(), lost.stuck.clear()))
    logs: list[str] = []
    add(ws, 1)
    make(ws, lost, logs).run()
    assert states(ws) == {1: "merged"} and lost.head(1) != checked, logs


def test_a_hold_is_not_renewed_by_later_writes_and_ends_with_the_round(ws, lost, monkeypatch):
    store.add(ws, url(1), by="human:p", ticket=None, repo="acme/app", number=1, base="develop")
    store.set_state(ws, url(1), runner.RUNNING, "in a group", held="fix/1")
    until = store.held_branches(ws)[0]["until"]
    real = store.time.time
    monkeypatch.setattr(store.time, "time", lambda: real() + 3600)
    store.set_state(ws, url(1), runner.RUNNING, "still in it")
    assert store.held_branches(ws)[0]["until"] == until
    store.set_state(ws, url(1), store.WAITING, "waits again")
    store.set_state(ws, url(1), runner.RUNNING, "a new round")
    assert store.held_branches(ws) == []


def test_no_answer_on_what_is_new_does_not_end_the_group_by_itself(ws, lost):
    """The wait goes on; the look right before the merge asks again."""
    answers = [("comes from a helper", []), None]
    lost.newer = lambda *a: answers.pop()
    member = {"url": url(2), "repo": "acme/app", "number": 2, "base": "develop", "head": lost.head(2)}
    member["built"] = True
    push(lost, 2)
    run = make(ws, lost)
    assert run.changed_member([member], "develop") is None and "newer" not in member
    lost.now[0] += 3600
    assert run.changed_member([member], "develop") is None and member["newer"]


def test_a_cut_file_list_counts_as_not_given():
    got = compare([commit("h", "bot")], before=[changed(f"f{i}.py") for i in range(300)], after=[])
    assert got.newer("acme/app", "develop", "old", "new", "bot")[1] is None
