"""ORCH-6686: a helper in the sandbox writes ticket files. A pull request orch ever made a Merge card for, or one
that changes a workflow file, is merged by the queue only on the person's click orch recorded, whatever the
file says about the card: answered, taken back, taken out, or the whole ticket gone."""

import json

import pytest
from orch import history, sandbox, startnote, tickets
from orch import home as orch_home
from test_queue import FakeGit, make, states, url
from test_queue_alone import SaidGitHub, _said_merge, _two_cards, add, members

from orch_pull_requests import runner, store, switch
from orch_pull_requests.github import VIEW

HEAD = f"{1:040d}"
WORKFLOW = {"files": [".github/workflows/ci.yml"]}


def _on(ws, value="on"):
    sandbox.set_value(ws, "sandbox.mode", value, True)


def _card(ws, n=1):
    return _said_merge(ws, n, f"{n:040d}", answer=None, action=None, by=None)[0]


def _edit(ws, tid, change):
    """As a helper does: past orch, straight into the file."""
    p = tickets.ticket_path(ws, tid)
    t = json.loads(p.read_text(encoding="utf-8"))
    change(t)
    p.write_text(json.dumps(t), encoding="utf-8")


def answered(ws, tid):
    said = {"answer": "Merge", "answered_by": "human:severin", "via": "dashboard", "person": True}
    said |= {"answered_at": tickets.now(), "decision": {"action": "approve"}}
    _edit(ws, tid, lambda t: t["questions"][0].update(said))


def taken_out(ws, tid):
    _edit(ws, tid, lambda t: t.update(questions=[]))


def taken_back_in_the_file(ws, tid):
    back = {"at": tickets.now(), "by": "agent:c", "reason": "x"}
    _edit(ws, tid, lambda t: t["questions"][0].update(answer="Taken back: x", taken_back=back))


def taken_back_with_orch(ws, tid):
    tickets.take_back(ws, tid, "q9", "not needed", "agent:claude")


def another_address(ws, tid):
    _edit(ws, tid, lambda t: t["questions"][0]["card"].update(open="https://example.com/1"))


def hidden(ws, tid):
    _edit(ws, tid, lambda t: t.update(general=True, questions=[]))


def ticket_gone(ws, tid):
    tickets.ticket_path(ws, tid).unlink()


def left_open(ws, tid):
    pass


WAYS = [
    left_open, answered, taken_out, taken_back_in_the_file, taken_back_with_orch, another_address, hidden,
    ticket_gone,
]  # fmt: skip


def _runner(ws, gh):
    asked = []
    r, calls = make(ws, gh, FakeGit(), ask=lambda *a: asked.append(a) or "ORCH-9")
    return r, calls, asked


def _during_the_group(r, do):
    real, done = r.waiter, []

    def waiter(u, *a, **k):
        if not done:
            done.append(do())
        return real(u, *a, **k)

    r.waiter = waiter


@pytest.mark.parametrize("pr", [{}, WORKFLOW], ids=["ordinary", "workflow"])
@pytest.mark.parametrize("when", ["before the add", "in line", "during its group"])
@pytest.mark.parametrize("way", WAYS, ids=lambda f: f.__name__)
def test_a_card_that_looks_answered_or_gone_merges_nothing(ws, way, when, pr):
    _on(ws)
    tid = _card(ws)
    if when == "before the add":
        way(ws, tid)
    add(ws, 1)
    if when == "in line":
        way(ws, tid)
    gh = SaidGitHub({1: dict(pr)})
    r, _, _ = _runner(ws, gh)
    if when == "during its group":
        _during_the_group(r, lambda: way(ws, tid))
    r.run()
    assert gh.prs[1].get("state", "OPEN") == "OPEN" and not gh.reviews and not gh.merged
    assert states(ws) == {1: "out"} and "person merges it" in store.find(store.read(ws), url(1))["why"]


@pytest.mark.parametrize("way", WAYS, ids=lambda f: f.__name__)
def test_a_card_made_and_forged_while_the_group_runs_merges_nothing(ws, way):
    _on(ws)
    add(ws, 1, 2)
    gh = SaidGitHub({1: {}, 2: {}})
    r, _, _ = _runner(ws, gh)
    _during_the_group(r, lambda: way(ws, _card(ws)))
    r.run()
    assert gh.prs[1].get("state", "OPEN") == "OPEN" and not gh.reviews and not gh.merged
    assert states(ws) == {1: "out", 2: "merged"}  # the other one goes on without it


@pytest.mark.parametrize("way", [answered, taken_out, ticket_gone], ids=lambda f: f.__name__)
def test_the_person_gets_a_card_again_when_none_is_open(ws, way):
    _on(ws)
    tid = _card(ws)
    way(ws, tid)
    other = tickets.create(ws, "Its ticket now", by="human:p")["id"]
    add(ws, 1, ticket=other)
    r, _, asked = _runner(ws, SaidGitHub({1: {}}))
    r.run()
    assert [a[1:] for a in asked] == [(other, url(1))]


def test_a_card_github_did_not_answer_for_is_made_although_a_forged_one_stands(ws):
    _on(ws)
    tid = _card(ws)
    assert runner._card_at(ws, url(1), HEAD)
    answered(ws, tid)
    assert runner._card_at(ws, url(1), HEAD) is None


@pytest.mark.parametrize("pr", [{}, WORKFLOW], ids=["ordinary", "workflow"])
def test_the_persons_recorded_click_still_merges(ws, pr):
    _on(ws)
    tid = _card(ws)
    add(ws, 1, ticket=tid)
    runner.merge_cards(ws)
    answered(ws, tid)
    startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])  # what core does when it records it
    gh = SaidGitHub({1: dict(pr)})
    r, _, asked = _runner(ws, gh)
    r.run()
    assert gh.merged == [(url(1), HEAD)] and states(ws) == {1: "merged"} and not asked


def test_a_card_from_before_the_sandbox_was_turned_on_is_known(ws):
    tid = _card(ws)
    startnote._file().with_name(startnote.MERGES).unlink()  # made by an orch that kept no note of cards
    _on(ws)
    taken_out(ws, tid)
    assert startnote.carded(ws) == {"acme/app#1"}


def test_a_card_only_the_file_shows_is_noted_when_the_queue_or_orch_sees_it(ws):
    """The card a limited helper asks for itself: inside, it cannot write the note."""
    _on(ws)
    tid = _card(ws)
    note = startnote._file().with_name(startnote.MERGES)
    note.unlink()
    add(ws, 1)
    runner.merge_cards(ws)
    assert store.find(store.read(ws), url(1))["check_only"] is True
    assert startnote.carded(ws) == {"acme/app#1"}
    note.unlink()
    tickets.note_history(ws, tid, "agent:x", "any write of orch")
    taken_out(ws, tid)
    assert startnote.carded(ws) == {"acme/app#1"}


def test_the_mark_leaves_an_entry_that_was_asked_out(ws):
    _on(ws)
    _card(ws)
    add(ws, 1)
    store.set_state(ws, url(1), store.RUNNING, "checked")
    store.remove(ws, url(1), "human:p")
    runner.merge_cards(ws)
    row = store.find(store.read(ws), url(1))
    assert row["leave"] == "human:p" and row["check_only"] is True


@pytest.mark.parametrize("on", [False, True])
def test_pull_requests_without_a_card_go_as_before(ws, on):
    """One group, no mark, no card, and not one more question to GitHub than with the sandbox off."""
    if on:
        _on(ws)
    _card(ws, 9)  # another pull request's card
    add(ws, 1, 2, 3)
    gh = SaidGitHub({1: {}, 2: {}, 3: {}})
    reads, real = [], gh.pr
    gh.pr = lambda u: reads.append(u) or real(u)
    r, calls, asked = _runner(ws, gh)
    r.run()
    assert members(gh, calls) == [[1, 2, 3]] and set(states(ws).values()) == {"merged"} and not asked
    assert not any(x.get("check_only") for x in store.read(ws))
    assert reads.count(url(1)) == READS


READS = 6  # how often the queue reads one ordinary pull request of a group, with the sandbox on or off


def test_with_the_sandbox_off_a_card_taken_back_leaves_it_an_ordinary_one(ws):
    tid = _card(ws)
    add(ws, 1)
    runner.merge_cards(ws)
    taken_back_with_orch(ws, tid)
    gh = SaidGitHub({1: {}})
    r, _, asked = _runner(ws, gh)
    r.run()
    assert states(ws) == {1: "merged"} and not asked


def test_a_note_nobody_can_read_merges_nothing_until_it_can(ws):
    _on(ws)
    _card(ws)
    startnote._file().with_name(startnote.MERGES).write_text("{", encoding="utf-8")
    assert runner.merge_cards(ws) is None


@pytest.mark.parametrize("pr", [{}, WORKFLOW], ids=["ordinary", "workflow"])
@pytest.mark.parametrize("way", WAYS, ids=lambda f: f.__name__)
def test_what_a_helper_did_to_a_card_in_the_sandbox_merges_nothing_when_it_is_off(ws, way, pr):
    _on(ws)
    way(ws, _card(ws))
    _on(ws, "off")
    assert runner.approved_merges(ws) == {}
    add(ws, 1, 2)
    gh = SaidGitHub({1: dict(pr), 2: {}})
    r, _, _ = _runner(ws, gh)
    r.run()
    assert not gh.reviews and not gh.merged and states(ws) == {1: "out", 2: "merged"}


def test_a_send_back_taken_out_in_the_sandbox_still_ends_the_older_merge_when_it_is_off(ws):
    _on(ws)
    tid = _two_cards(ws, 1, HEAD, ("approve", "2026-11-27T08:00:00Z"), ("send_back", "2026-11-27T09:00:00Z"))
    startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])  # what core does when it records them
    _edit(ws, tid, lambda t: t["questions"].pop())
    assert runner.approved_merges(ws) == {}
    _on(ws, "off")
    assert runner.approved_merges(ws) == {}


def test_a_damaged_note_merges_nothing_with_the_sandbox_off_either_and_the_log_says_why(ws):
    _on(ws)
    answered(ws, _card(ws))
    _on(ws, "off")
    startnote._file().with_name(startnote.MERGES).write_text("{", encoding="utf-8")
    assert runner.merge_cards(ws) is None
    assert "helper-merges.json" in runner._unread(ws) and "delete it when it is damaged" in runner._unread(ws)


@pytest.mark.parametrize("on", [True, False])
def test_no_merge_counts_while_the_note_of_answers_is_damaged(ws, on):
    _on(ws)
    tid = _card(ws)
    answered(ws, tid)
    startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])
    if not on:
        _on(ws, "off")
    assert list(runner.approved_merges(ws)) == ["acme/app#1"]
    startnote._file().with_name(startnote.ANSWERS).write_text("{", encoding="utf-8")
    assert not runner.approved_merges(ws)


@pytest.mark.parametrize("on", [True, False])
def test_a_forged_answer_dated_far_ahead_does_not_keep_the_persons_merge_from_counting(ws, on):
    _on(ws)
    forged = _card(ws)
    answered(ws, forged)
    _edit(ws, forged, lambda t: t["questions"][0].update(answered_at="9999-01-01T00:00:00Z"))
    assert runner.approved_merges(ws) == {}
    if not on:
        _on(ws, "off")
    tid = _card(ws)
    answered(ws, tid)
    startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])  # what core does when it records it
    assert runner.approved_merges(ws)["acme/app#1"]["ticket"] == tid


def _older_merge(ws):
    """The person's Merge from some time ago, as orch recorded it."""
    tid = _card(ws)
    answered(ws, tid)
    at = "2026-11-27T08:00:00Z"
    line = {"at": at, "by": "human:severin", "text": "Answered q9: Merge", "via": "dashboard"}
    q = {"answered_at": at, "options": [], "recommended": None}  # as orch writes a question: whole
    _edit(ws, tid, lambda t: (t["questions"][0].update(q), t["history"].append(line)))
    startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])  # what core does when it records it
    assert list(runner.approved_merges(ws)) == ["acme/app#1"]


def _unrecorded(ws, at, **said):
    """An answer on a newer card that orch here did not record: from another computer, or a helper's."""
    tid = _card(ws)
    said = {"answer": "Send back", "answered_by": "human:severin", "answered_at": at, **said}
    _edit(ws, tid, lambda t: t["questions"][0].update({"decision": {"action": "send_back"}, **said}))


@pytest.mark.parametrize("on", [True, False])
def test_a_send_back_from_another_computer_ends_the_older_merge(ws, on, monkeypatch):
    home = ws.parent / "proof-home"  # what this computer keeps for sync: the test's own
    home.mkdir(mode=0o700)
    monkeypatch.setattr(orch_home, "guarded_home", lambda root: home)
    _on(ws)
    _older_merge(ws)
    history.enable_sync(ws, adopt=True)  # what stands here now was said here
    assert history.sync_enabled(ws) and list(runner.approved_merges(ws)) == ["acme/app#1"]
    _unrecorded(ws, "2026-11-27T09:00:00Z")
    if not on:
        _on(ws, "off")
    assert runner.approved_merges(ws) == {}
    add(ws, 1)
    gh = SaidGitHub({1: {}})
    r, _, _ = _runner(ws, gh)
    r.run()
    assert not gh.reviews and not gh.merged and states(ws) == {1: "out"}


@pytest.mark.parametrize("decision", [{"action": "dont"}, None, "approve", ["approve"]], ids=str)
def test_whatever_else_such_an_answer_says_it_ends_the_older_merge_too(ws, decision):
    _on(ws)
    _older_merge(ws)
    _unrecorded(ws, "2026-11-27T09:00:00Z", decision=decision)
    assert runner.approved_merges(ws) == {}


@pytest.mark.parametrize("at", ["2026-11-27T07:00:00Z", "9999-01-01T00:00:00Z", "x", None, 5], ids=str)
def test_a_forged_no_from_before_the_merge_or_ahead_of_now_ends_nothing(ws, at):
    _on(ws)
    _older_merge(ws)
    _unrecorded(ws, at)
    assert list(runner.approved_merges(ws)) == ["acme/app#1"]


def test_a_forged_merge_neither_counts_nor_ends_the_persons(ws):
    _on(ws)
    _unrecorded(ws, "2026-11-27T07:00:00Z", answer="Merge", decision={"action": "approve"})
    assert runner.approved_merges(ws) == {}
    _older_merge(ws)
    mine = runner.approved_merges(ws)
    _unrecorded(ws, "2026-11-27T09:00:00Z", answer="Merge", decision={"action": "approve"})
    assert mine and runner.approved_merges(ws) == mine


def test_the_person_can_say_merge_again_after_a_forged_no(ws):
    _on(ws)
    _older_merge(ws)
    _unrecorded(ws, "2026-11-27T09:00:00Z")
    assert runner.approved_merges(ws) == {}
    tid = _card(ws)
    answered(ws, tid)
    startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])
    assert runner.approved_merges(ws)["acme/app#1"]["ticket"] == tid
    add(ws, 1, ticket=tid)
    gh = SaidGitHub({1: {}})
    r, _, _ = _runner(ws, gh)
    r.run()
    assert gh.merged == [(url(1), HEAD)] and states(ws) == {1: "merged"}


OLD = "https://github.com/acme/oldname/pull/1"  # GitHub leads the old name of a repository on to the new one


class Renamed(SaidGitHub):
    def pr(self, u):
        v = super().pr(u)
        return v and {**v, "url": u.replace("/acme/oldname/", "/Acme/App/")}


@pytest.mark.parametrize("pr", [{}, WORKFLOW], ids=["ordinary", "workflow"])
@pytest.mark.parametrize("on", [True, False])
def test_the_old_address_of_a_renamed_repository_does_not_get_past_the_card(ws, on, pr):
    if on:
        _on(ws)
    _card(ws)  # open and untouched, for the address it has now
    store.add(ws, OLD, None, "agent:t", login="bot")
    gh = Renamed({1: dict(pr)})
    r, calls, asked = _runner(ws, gh)
    r.run()
    assert gh.prs[1].get("state", "OPEN") == "OPEN" and not gh.merged and not calls and not asked
    row = store.find(store.read(ws), OLD)
    assert row["state"] == "out" and "https://github.com/Acme/App/pull/1" in row["why"]


def test_a_repository_renamed_while_its_group_runs_merges_nothing(ws):
    for u in (OLD, OLD.replace("/1", "/2")):
        store.add(ws, u, None, "agent:t", login="bot")
    gh = SaidGitHub({1: {}, 2: {}})
    r, calls, _ = _runner(ws, gh)
    _during_the_group(r, lambda: setattr(gh, "pr", Renamed(gh.prs).pr))
    r.run()
    assert len(calls) == 1 and states(ws) == {1: "out", 2: "out"} and not gh.merged
    assert {p.get("state", "OPEN") for p in gh.prs.values()} == {"OPEN"}


def test_the_old_address_is_not_put_in_line_and_the_new_one_is_named(ws):
    gh = Renamed({1: {}})
    with pytest.raises(store.Refused, match="https://github.com/Acme/App/pull/1"):
        runner.admit(ws, gh, OLD)
    # the same address in other letters is no other one
    assert runner.admit(ws, gh, url(1))["base"] == "develop"
    tid = tickets.create(ws, "Its ticket", by="human:p", ext={switch.ADDON: {switch.FIELD: switch.ON}})["id"]
    _edit(ws, tid, lambda t: t.update(refs=[{"id": "r1", "kind": "pr", "url": OLD, "status": "open"}]))
    got = switch.tend(ws, gh, log=lambda s: None)
    assert not got["added"] and "https://github.com/Acme/App/pull/1" in got["skipped"][0][1]
    assert store.read(ws) == []


def test_github_is_asked_for_the_address_itself():
    assert "url" in VIEW.split(",")


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("last", ["Merge", "Send back"])
def test_a_merge_and_a_send_back_in_the_same_second_are_a_no(ws, on, last):
    if on:
        _on(ws)
    at = "2026-11-27T08:00:00Z"
    both = {_card(ws), _card(ws)}
    order = [t["id"] for t in tickets.list_all(ws) if t["id"] in both]  # as approved_merges reads them
    for tid, what in zip(order, sorted(("Merge", "Send back"), key=lambda w: w == last), strict=True):
        answered(ws, tid)
        said = {"answered_at": at, "answer": what}
        said |= {"decision": {"action": "approve" if what == "Merge" else "send_back"}}
        _edit(ws, tid, lambda t, said=said: t["questions"][0].update(said))
        startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])
    assert runner.approved_merges(ws) == {}
    tid = _card(ws)
    answered(ws, tid)  # said later
    startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])
    assert runner.approved_merges(ws)["acme/app#1"]["ticket"] == tid
