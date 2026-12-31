"""ORCH-6107: a change a person merged with the Merge card, but whose own review GitHub never takes, goes to the
front of the merge queue: next, waiting at most once for the lone ones' turn, and without a second round when the
base branch changed none of its files since the green round of its own."""

from __future__ import annotations

import pytest
from test_queue import FakeGit, FakeGitHub, make, states, url
from test_queue_alone import CI, SaidGitHub, _said_merge, _two_cards, add, members

from orch_pull_requests import cli, runner, store


def head(n: int) -> str:
    return f"{n:040d}"


def line(ws):
    return [r["number"] for r in store.waiting(ws)]


def queue_add(ws, monkeypatch, gh, n, *more):
    monkeypatch.setattr(cli, "_github", lambda: gh)
    monkeypatch.setattr(cli, "start_runner", lambda root: None)
    monkeypatch.setenv("ORCH_ROOT", str(ws))
    assert cli.main(["queue", "add", url(n), *more]) == 0


def test_a_clicked_change_added_again_goes_to_the_front_and_its_ticket_says_it_is_next(
    ws, monkeypatch, capsys
):
    from orch import tickets

    add(ws, 1, 2)
    store.add(ws, url(3), None, "agent:t", login="bot", first=True)
    tid, key = _said_merge(ws, 4, head(4))
    tickets.ref_add(ws, tid, url(4), "human:p")
    queue_add(ws, monkeypatch, SaidGitHub({4: CI}), 4, "--ticket", tid)
    assert line(ws) == [3, 4, 1, 2]  # a fix of the base branch (--first) still goes first
    assert "(1 ahead of it)" in capsys.readouterr().out
    t = tickets.load(ws, tid)
    said = [h["text"] for h in t["history"] if "next in the merge queue" in h["text"]]
    assert len(said) == 1 and f"{key} q9" in said[0]
    assert [r["status"] for r in t["refs"] if r.get("url") == url(4)] == ["next to merge"]
    queue_add(ws, monkeypatch, SaidGitHub({4: CI}), 4, "--ticket", tid)  # added once more: said once
    assert sum("next in the merge queue" in h["text"] for h in tickets.load(ws, tid)["history"]) == 1


def test_a_change_already_in_line_moves_up_when_the_person_clicks(ws):
    add(ws, 1, 2, 3)
    gh = SaidGitHub({1: {}, 2: {}, 3: CI})
    r, _ = make(ws, gh, FakeGit())
    r._since_lone = 1
    _said_merge(ws, 3, head(3))
    assert [e["number"] for e in r.next_batch()] == [3]


@pytest.mark.parametrize(
    "at, action, by",
    [
        ("f" * 40, "approve", "human:severin"),
        (head(3), "send_back", "human:severin"),
        (head(3), "approve", "agent:x"),
    ],
)
def test_only_a_persons_merge_on_this_very_commit_moves_it_up(ws, at, action, by):
    add(ws, 1, 2, 3)
    _said_merge(ws, 3, at, action=action, by=by)
    runner.move_clicked_up(ws, SaidGitHub({1: {}, 2: {}, 3: CI}))
    assert line(ws) == [1, 2, 3] and not any(r.get("clicked") for r in store.read(ws))


def test_a_new_commit_after_the_click_loses_the_front_turn(ws):
    add(ws, 1, 2)
    _said_merge(ws, 2, head(2))
    gh = SaidGitHub({1: {}, 2: dict(CI)})
    runner.move_clicked_up(ws, gh)
    assert line(ws) == [2, 1]
    gh.prs[2]["head"] = "e" * 40
    r, _ = make(ws, gh, FakeGit())
    r._since_lone = 1
    assert [e["number"] for e in r.next_batch()] == [1]
    assert not store.find(store.read(ws), url(2)).get("clicked")


def test_a_merge_taken_back_later_loses_the_mark(ws):
    add(ws, 1, 2)
    _said_merge(ws, 2, head(2))
    gh = SaidGitHub({1: {}, 2: CI})
    runner.move_clicked_up(ws, gh)
    _two_cards(ws, 2, head(2), ("approve", "2026-12-25T08:00:00Z"), ("send_back", "2026-12-25T09:00:00Z"))
    runner.move_clicked_up(ws, gh)
    assert not store.find(store.read(ws), url(2)).get("clicked")


def test_the_one_round_in_three_rule_holds_a_clicked_change_back_at_most_once(ws):
    (ws / ".orch" / "config.toml").write_text(
        "[pull_requests]\nmax_group = 2\noverlap = false\n", encoding="utf-8"
    )
    add(ws, *range(1, 9))
    for n in (7, 8):
        _said_merge(ws, n, head(n))
    gh = SaidGitHub({n: (dict(CI) if n in (7, 8) else {}) for n in range(1, 9)})
    r, calls = make(ws, gh, FakeGit())
    r._since_lone = 0  # one ran just now
    r.run()
    # one group goes on, then both clicked ones; before: [1, 2], [3, 4], [7], [5, 6], [8]
    assert members(gh, calls) == [[1, 2], [7], [8], [3, 4], [5, 6]]
    assert set(states(ws).values()) == {"merged"}


def test_a_clicked_change_is_not_passed_by_a_group_on_top_of_the_running_one(ws):
    import threading

    add(ws, 1, 2)
    _said_merge(ws, 2, head(2))
    r, _ = make(ws, SaidGitHub({1: {}, 2: CI}), FakeGit())
    r._since_lone = 1
    lead = runner.Lead("acme/app", "develop", url(9), "c" * 40, threading.Event())
    assert r.next_batch(follow=lead) == [] and line(ws) == [2, 1]


def test_a_clicked_change_never_goes_before_a_fix(ws):
    add(ws, 1)
    _said_merge(ws, 1, head(1))
    store.add(ws, url(2), None, "agent:t", login="bot", first=True)
    r, _ = make(ws, SaidGitHub({1: CI, 2: {}}), FakeGit())
    assert [e["number"] for e in r.next_batch()] == [2]


# -- no second round ---------------------------------------------------------------------------------------
def _proved_then_clicked(ws, **pr):
    """#1 ran green in a round of its own, got its Merge card and the person clicked it; it is in line again."""
    gh = SaidGitHub({1: {**CI, **pr}})
    add(ws, 1)
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1]] and states(ws) == {1: "out"} and not gh.merged
    _said_merge(ws, 1, head(1))
    add(ws, 1)
    return gh


def test_no_second_round_when_the_base_changed_none_of_its_files_since(ws):
    gh = _proved_then_clicked(ws, fresh=True)
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert calls == [] and gh.merged == [(url(1), head(1))] and len(gh.reviews) == 1
    row = store.find(store.read(ws), url(1))
    assert row["state"] == "merged" and "no second round" in row["why"]


def test_a_second_round_when_the_base_changed_its_files(ws):
    gh = _proved_then_clicked(ws)
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1]] and gh.merged == [(url(1), head(1))]


def test_a_second_round_when_merge_alone_is_off(ws):
    gh = _proved_then_clicked(ws, fresh=True)
    (ws / ".orch" / "config.toml").write_text("[pull_requests]\nmerge_alone = false\n", encoding="utf-8")
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1]] and states(ws)[1] == "merged"


def test_a_click_without_a_green_round_of_its_own_still_needs_one(ws):
    add(ws, 1)
    _said_merge(ws, 1, head(1))
    gh = SaidGitHub({1: {**CI, "fresh": True}})
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1]] and gh.merged == [(url(1), head(1))]


def test_a_round_that_went_red_after_the_green_one_ends_the_proof(ws):
    gh = _proved_then_clicked(ws)
    r, _ = make(ws, gh, FakeGit(), red_on_base={1})
    r.run()  # the base changed its files, and on top of it the change is red
    assert states(ws)[1] == "out" and not gh.merged
    gh.prs[1]["fresh"] = True
    add(ws, 1)
    r, calls = make(ws, gh, FakeGit(), red_on_base={1})
    r.run()
    assert members(gh, calls)[-1] == [1] and not gh.merged


def test_a_red_round_before_the_click_ends_an_older_green_proof(ws):
    """Green, added again without a click, red, then clicked: the old green round proves nothing any more."""
    add(ws, 1)
    gh = SaidGitHub({1: {**CI, "fresh": True}})
    make(ws, gh, FakeGit())[0].run()
    assert store.find(store.read(ws), url(1))["proved"]
    add(ws, 1)
    make(ws, gh, FakeGit(), red_on_base={1})[0].run()
    assert states(ws)[1] == "out" and not store.find(store.read(ws), url(1)).get("proved")
    _said_merge(ws, 1, head(1))
    add(ws, 1)
    r, calls = make(ws, gh, FakeGit(), red_on_base={1})
    r.run()
    assert members(gh, calls)[-1] == [1] and not gh.merged and not gh.reviews


def test_a_merge_taken_back_right_before_it_stops_the_direct_merge(ws):
    gh = _proved_then_clicked(ws, fresh=True)
    r, _ = make(ws, gh, FakeGit(), ask=lambda *a: "ORCH-9")
    inner = r.waiter

    def waiter(u, before_merge=None, merge=True):
        _two_cards(ws, 1, head(1), ("approve", "2026-12-25T08:00:00Z"), ("send_back", "2026-12-25T09:00:00Z"))
        return inner(u, before_merge, merge)

    r.waiter = waiter
    r.run()
    assert not gh.merged and not gh.reviews


def test_a_security_hold_stops_the_direct_merge(ws, monkeypatch):
    gh = _proved_then_clicked(ws, fresh=True)
    r, _ = make(ws, gh, FakeGit())
    batch = r.next_batch()
    monkeypatch.setattr(runner, "security_hold", lambda *a: "waits for its security review")
    r.process(batch)
    assert not gh.merged and not gh.reviews
    assert store.find(store.read(ws), url(1))["why"] == "waits for its security review"


def test_plain_fakes_without_a_click_are_untouched(ws):
    add(ws, 1, 2)
    runner.move_clicked_up(ws, FakeGitHub({1: {}, 2: {}}))
    assert line(ws) == [1, 2]
