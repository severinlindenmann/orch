"""ORCH-6726. No answer from GitHub is not a "no": on 30 Dec two groups, green after 20 minutes, were thrown away
because GitHub did not say which login gh uses. And `orch pause` holds the queue (R8.6). Real git and the real core waiter (orch.prwait), as in test_queue_safety."""

from __future__ import annotations

import json
import threading
import time

import pytest
import test_queue as tq
import test_queue_safety as qs
from orch import brake, prwait
from test_queue_alone import CI, SaidGitHub, _said_merge, _two_cards
from test_queue_safety import add, make, nothing_left_behind, states, url

from orch_pull_requests import cli, picture, runner, store, view

world = qs.world
EVER = 10**6


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(prwait.time, "sleep", lambda s: None)
    monkeypatch.setattr(runner.settings, "overlap", lambda root: False)


def once_green(w, do) -> None:
    """Run do() when the checks of the first group are looked at."""
    done = []
    w.on_wait = lambda u: None if done or u not in w.groups else (done.append(u), do())


def tries(ws) -> list:
    return [r.get("tries") for r in store.read(ws) if r.get("tries")]


# -- the login --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("silent", [1, 3, 4, 9, 30])
def test_a_green_group_is_merged_once_github_says_the_login_again(ws, world, silent):
    add(ws, 1, 2)
    once_green(world, lambda: world.hiccups.update(login=silent))
    logs: list[str] = []
    make(ws, world, logs=logs).run()
    assert [g["members"] for g in world.groups.values()] == [[1, 2]], logs  # no second group
    assert states(ws) == {1: "merged", 2: "merged"} and tries(ws) == []
    assert any(runner.NO_LOGIN in x for x in logs) is (silent > 3)  # asked again three times first
    nothing_left_behind(ws, world)


def test_nothing_is_merged_while_the_login_is_not_known(ws, world):
    add(ws, 1, 2)
    once_green(world, lambda: world.hiccups.update(login=EVER))
    r = make(ws, world)
    r.run()
    assert not world.landed(1) and not world.landed(2)
    assert states(ws) == {1: "waiting", 2: "waiting"} and tries(ws) == []
    assert r.clock() < 1000 + 3 * runner.SILENT_SECS  # kept for half an hour, not for ever


def test_another_login_refuses_at_once_as_before(ws, world):
    add(ws, 1, 2)
    once_green(world, lambda: setattr(world, "me", "someone"))
    logs: list[str] = []
    make(ws, world, logs=logs).run()
    assert not world.landed(1) and not world.landed(2) and len(world.groups) == 1
    assert any("no longer uses the login" in x for x in logs) and not any("is kept" in x for x in logs)


def test_a_member_that_changed_while_github_was_silent_is_not_merged(ws, world):
    add(ws, 1, 2, 3)

    def silent():
        world.hiccups.update(login=9)
        world.prs[2]["isDraft"] = True

    once_green(world, silent)
    make(ws, world).run()
    assert not world.landed(2) and states(ws) == {1: "merged", 2: "out", 3: "merged"}


# -- the other looks right before the merge ---------------------------------------------------------------------
@pytest.mark.parametrize("what", ["group", "member"])
@pytest.mark.parametrize("missed", [1, 2, 4, 8])
def test_a_pull_request_github_does_not_show_keeps_the_green_group(ws, world, what, missed):
    add(ws, 1, 2)
    once_green(
        world,
        lambda: world.hiccups.update(
            {f"view {url(1) if what == 'member' else next(iter(world.groups))}": missed}
        ),
    )
    make(ws, world).run()
    assert len(world.groups) == 1 and states(ws) == {1: "merged", 2: "merged"} and tries(ws) == []


def test_tickets_that_cannot_be_read_for_a_moment_keep_the_green_group(ws, world, monkeypatch):
    add(ws, 1, 2)
    left = [0]

    def cards(root):
        left[0] -= 1
        return None if left[0] >= 0 else {}

    monkeypatch.setattr(runner, "merge_cards", cards)
    once_green(world, lambda: left.__setitem__(0, 2))
    make(ws, world).run()
    assert len(world.groups) == 1 and states(ws) == {1: "merged", 2: "merged"}


def test_a_group_github_does_not_show_right_before_the_merge_is_no_closed_group(ws, world):
    r = make(ws, world)
    world.hiccups["view g"] = 1
    assert isinstance(r.why_not_group("g", "develop", "a" * 40), runner.Later)
    world.groups["g"] = {"state": "CLOSED", "base": "develop", "head": "a" * 40, "branch": "b"}
    why = r.why_not_group("g", "develop", "a" * 40)
    assert "was closed" in why and not isinstance(why, runner.Later)


def test_no_answer_what_is_new_is_not_a_new_commit(ws, world):
    add(ws, 1)
    r = make(ws, world)
    r.sign_in()
    world.newer = lambda *a: None
    e = dict(store.find(store.read(ws), url(1)), head="f" * 40, built=True)
    assert r.look(e, {}, ["develop"])[1] == runner.UNKNOWN
    assert isinstance(r.why_not([e], "develop"), runner.Later)
    world.newer = lambda *a: ("", None)
    assert r.look(e, {}, ["develop"])[1] == runner.AGAIN


def test_commits_not_compared_yet_is_no_answer_and_a_review_is_one(ws, world, monkeypatch):
    add(ws, 1)
    r = make(ws, world)
    r.sign_in()
    e = store.find(store.read(ws), url(1))
    monkeypatch.setattr(runner, "security_hold", lambda *a: None)
    r.carried = lambda e, v: runner.NOT_COMPARED
    assert isinstance(r.why_not([e], "develop"), runner.Later)
    r.carried = lambda e, v: "contains commits of #9, which waits for its security review"
    why = r.why_not([e], "develop")
    assert why and not isinstance(why, runner.Later)


# -- orch pause ---------------------------------------------------------------------------------------------------
def resume_after(r, ws, naps: int, seen) -> None:
    """`orch resume` after so many naps of the paused queue; seen() is noted right before it."""
    real, left = r.sleep, [naps]

    def sleep(secs):
        real(secs)
        if brake.paused(ws) is None:
            return
        left[0] -= 1
        if left[0] == 0:
            seen()
            brake.resume(ws, "human:p")

    r.sleep = sleep


def test_paused_while_a_group_is_checked_it_is_kept_and_merged_after_the_pause(ws, world, monkeypatch):
    monkeypatch.setattr(runner.settings, "overlap", lambda root: True)
    monkeypatch.setattr(runner.settings, "max_group", lambda root: 2)
    add(ws, 1, 2, 3, 4)
    once_green(world, lambda: brake.pause(ws, "human:p"))
    logs, then = [], []
    r = make(ws, world, logs=logs)
    resume_after(
        r, ws, 500, lambda: then.append((len(world.groups), [world.landed(n) for n in (1, 2, 3, 4)]))
    )
    r.run()
    [(groups, landed)] = then
    assert landed == [False] * 4, logs  # nothing merged in more than four hours of pause
    assert groups <= 2  # the group on top may have been opened in the same moment
    assert next(g["members"] for g in world.groups.values()) == [1, 2] and len(world.groups) == 2
    assert set(states(ws).values()) == {"merged"} and tries(ws) == []
    nothing_left_behind(ws, world)


def test_no_group_is_built_or_opened_while_paused(ws, world):
    add(ws, 1, 2)
    brake.pause(ws, "human:p")
    logs, then = [], []
    r = make(ws, world, logs=logs)
    resume_after(r, ws, 5, lambda: then.append((dict(world.groups), world.queue_branches(), states(ws))))
    r.run()
    assert then == [({}, [], {1: "waiting", 2: "waiting"})] and states(ws) == {1: "merged", 2: "merged"}
    assert sum(brake.PAUSED_REFUSAL in x for x in logs) == 1


def test_paused_between_the_push_and_the_pull_request_no_group_is_opened(ws, world, monkeypatch):
    add(ws, 1, 2)
    real = qs.Git.push
    monkeypatch.setattr(qs.Git, "push", lambda self, *a: (real(self, *a), brake.pause(ws, "human:p"))[0])
    then = []
    r = make(ws, world)
    resume_after(r, ws, 3, lambda: then.append(len(world.groups)))
    r.run()
    assert then == [0] and states(ws) == {1: "merged", 2: "merged"}


def test_a_paused_queue_with_an_empty_line_ends(ws, world):
    brake.pause(ws, "human:p")
    assert make(ws, world).run() == 0


def test_one_alone_is_not_merged_while_paused(ws, world):
    add(ws, 1)
    seen = []
    world.on_wait = lambda u: None if seen else (seen.append(u), brake.pause(ws, "human:p"))
    then = []
    r = make(ws, world)
    resume_after(r, ws, 9, lambda: then.append(world.landed(1)))
    r.run()
    assert then == [False] and world.landed(1) and tries(ws) == []


def test_a_persons_merge_of_a_proved_change_waits_for_the_end_of_the_pause(ws):
    tq.store.add(ws, url(3), None, "agent:t", login="bot", base="develop")
    _said_merge(ws, 3, f"{3:040d}")
    gh = SaidGitHub({3: dict(CI)})
    r, _ = tq.make(ws, gh, tq.FakeGit())
    real, then = r.waiter, []

    def waiter(u, *a, **k):
        if u in gh.groups and not then:
            then.append(None)
            brake.pause(ws, "human:p")
        return real(u, *a, **k)

    r.waiter = waiter
    resume_after(r, ws, 4, lambda: then.append(gh.prs[3].get("state", "OPEN")))
    r.run()
    assert then == [None, "OPEN"] and states(ws) == {3: "merged"} and tries(ws) == []


@pytest.mark.parametrize("paused", [True, False])
def test_a_group_on_top_waits_out_a_pause_but_not_a_group_that_never_ends(ws, world, monkeypatch, paused):
    monkeypatch.setattr(runner, "LEAD_WAIT_SECS", 0.02)
    monkeypatch.setattr(runner, "LEAD_STEP_SECS", 0.01)
    if paused:
        brake.pause(ws, "human:p")
    lead = runner.Lead(tq.REPO, "develop", "g", "a" * 40, threading.Event())
    why = make(ws, world)._after_lead(lead)
    assert isinstance(why, runner.Later) is paused and ("did not end in time" in why) is not paused


def test_a_pause_set_while_the_members_are_looked_at_stops_the_merge(ws, world, monkeypatch):
    add(ws, 1)
    r = make(ws, world)
    r.sign_in()
    real = r.look
    monkeypatch.setattr(r, "look", lambda *a: (brake.pause(ws, "human:p"), real(*a))[1])
    why = r.why_not([store.find(store.read(ws), url(1))], "develop")
    assert isinstance(why, runner.Later) and brake.PAUSED_REFUSAL in why


def test_a_proved_change_the_waiter_never_sees_gets_a_round_of_its_own_in_the_end(ws):
    store.add(ws, url(3), None, "agent:t", login="bot", base="develop")
    _said_merge(ws, 3, f"{3:040d}")
    gh = SaidGitHub({3: dict(CI)})
    r, _ = tq.make(ws, gh, tq.FakeGit())
    r.sign_in()
    head = f"{3:040d}"
    # the waiter's own look gets no answer, pass after pass, while the queue's looks and the login work
    r.waiter = lambda u, before, **k: prwait.Outcome(u, False, "held", "not shown", unanswered=True)

    def once():
        e = dict(store.find(store.read(ws), url(3)), head=head, clicked=head)
        e["proved"] = runner._proof_key("develop", head)
        return r.merge_proved(e, "develop")

    assert once() is True
    r.sleep(runner.SILENT_SECS)
    assert once() is False and states(ws) != {3: "merged"}


NOT_ANY_MORE = {
    "paused": lambda ws, r, gh: brake.pause(ws, "human:p"),
    "login not known": lambda ws, r, gh: setattr(gh, "me", None),
    "another login": lambda ws, r, gh: setattr(gh, "me", "someone"),
    "taken out": lambda ws, r, gh: store.set_state(
        ws, url(3), store.RUNNING, "x", leave="taken out by human:p"
    ),
    "a draft": lambda ws, r, gh: gh.prs[3].update(isDraft=True),
    "another base": lambda ws, r, gh: gh.prs[3].update(base="release"),
    "a security hold": lambda ws, r, gh: setattr(r, "carried", lambda e, v: "contains commits of #9"),
    "sent back": lambda ws, r, gh: _two_cards(
        ws, 3, f"{3:040d}", ("approve", "2026-12-25T08:00:00Z"), ("send_back", "2099-12-25T09:00:00Z")
    ),
}


@pytest.mark.parametrize("what", [None, *sorted(NOT_ANY_MORE)])
def test_the_wait_for_room_is_no_reason_to_merge_what_may_not_be_merged_any_more(ws, what):
    """The review of a person's Merge waits up to an hour for room in the write limit; what counts is read after it."""
    store.add(ws, url(3), None, "agent:t", login="bot", base="develop")
    _said_merge(ws, 3, f"{3:040d}")
    gh = SaidGitHub({3: dict(CI)})
    r, _ = tq.make(ws, gh, tq.FakeGit())
    if what:
        r._take = lambda kind, w: NOT_ANY_MORE[what](ws, r, gh) or True
    e = dict(store.find(store.read(ws), url(3)), head=f"{3:040d}")
    got = r.merge_said(e, runner.approved_merges(ws)[runner.pr_key(url(3))], "")
    assert isinstance(got, runner.Later) is bool(what)
    assert (gh.prs[3].get("state") == "MERGED") is (what is None)


@pytest.mark.parametrize("what", ["paused", "a security hold"])
def test_one_alone_that_changed_while_its_mark_waited_for_room_is_not_merged(ws, what):
    store.add(ws, url(1), None, "agent:t", login="bot", base="develop")
    gh = tq.FakeGitHub({1: {"fresh": True}})
    r, _ = tq.make(ws, gh, tq.FakeGit())
    r._take = lambda kind, w: (" mark " in w and NOT_ANY_MORE[what](ws, r, gh)) or True
    r.process(r.next_batch())
    assert states(ws) == {1: "waiting"} and gh.marks == [] and gh.unmarked == [f"{1:040d}"]


def test_the_list_and_the_page_say_that_it_is_paused(ws, monkeypatch, capsys):
    monkeypatch.setattr(cli, "runner_alive", lambda root: True)
    store.add(ws, url(1), None, "agent:t", login="bot", base="develop")
    brake.pause(ws, "human:p", "Disk almost full")
    words = "Automation is paused in this workspace: Disk almost full. Turn it back on with: orch resume."
    [p] = picture.picture(ws, True)
    assert (p["state"], p["why"], p["again_at"]) == (picture.PAUSED, words, None)
    assert cli.main(["queue", "list"]) == 0 and words in capsys.readouterr().out
    assert view._queue_state(ws, store.read(ws), True, time.time())[url(1)]["note"] == f"1st in line. {words}"
    page = json.dumps(view.queue_blocks(ws, {"prs": {}}, True, time.time()))
    assert words in page and "The next group starts by itself." not in page


# -- orch stop ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("line, alive, restart, said", [
    (True, True, False, True), (False, True, False, False), (True, False, False, False), (True, True, True, False),
])  # fmt: skip
def test_stop_says_that_the_queue_goes_on(ws, monkeypatch, capsys, line, alive, restart, said):
    monkeypatch.setattr(cli, "runner_alive", lambda root: alive)
    if line:
        store.add(ws, url(1), None, "agent:t", login="bot", base="develop")
    if restart:
        monkeypatch.setenv("ORCH_SERVICE_RESTART", "1")
    assert cli.main(["stop", "--json"]) == 0
    assert (json.loads(capsys.readouterr().out).get("warning") == cli.QUEUE_GOES_ON) is said


@pytest.mark.parametrize("fails, landed, writes, waits", [
    (0, False, 1, ()), (1, False, 2, (5,)), (2, False, 3, (5, 15)), (1, True, 1, (5,))])  # fmt: skip
def test_the_mark_is_set_again_before_a_group_is_given_up(ws, fails, landed, writes, waits):
    """30 Dec 15:21: one failed write of the mark sent #7294 back in line before any check had run."""
    for n in (1, 2):
        store.add(ws, url(n), None, "agent:t", login="bot", base="develop")
    gh, tried, slept = tq.FakeGitHub({1: {}, 2: {}}), [], []
    gh.set_status = lambda repo, sha, *a, **k: tried.append(sha) or len(tried) > fails
    gh.has_mark = lambda repo, sha: landed
    r, calls = tq.make(ws, gh, tq.FakeGit())
    plain = r.sleep
    r.sleep = lambda secs: slept.append(secs) or plain(secs)
    r.run()
    assert tried == ["c" * 40] * writes and len(calls) == 1
    assert tuple(x for x in slept if x in runner.MARK_WAITS) == waits


def test_a_mark_github_never_takes_is_given_up_after_three_writes(ws):
    tried = []
    gh = tq.FakeGitHub({1: {}})
    gh.set_status = lambda *a, **k: tried.append(a) and False
    gh.has_mark = lambda repo, sha: None  # no answer is not a mark
    r, _ = tq.make(ws, gh, tq.FakeGit())
    assert r.mark(tq.REPO, "c" * 40, "text") is False and len(tried) == 3


def test_the_mark_is_not_tried_again_without_room(ws):
    took = []
    r, _ = tq.make(ws, tq.FakeGitHub({1: {}}), tq.FakeGit())
    r._take = lambda kind, what: took.append(what) and False
    assert r.mark(tq.REPO, "c" * 40, "text") is False and len(took) == 1
