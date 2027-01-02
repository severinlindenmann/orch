"""ORCH-7040: a person's words in the chat of a finished or closed ticket start its work again, and Undo
takes back exactly that. A closed ticket goes on on a new branch, never on the merged one."""

import subprocess

import pytest

from orch import addons, again, chat, runs, runs_live, tickets, worktrees
from orch.errors import Refused

ME = "human:lume"


@pytest.fixture(autouse=True)
def person(monkeypatch):
    monkeypatch.setattr(tickets, "agent_tool", lambda: None)
    monkeypatch.delenv("ORCH_RUN", raising=False)


def _in(root, tid, status, **more):
    def op(t):
        t.update(status=status, **more)

    tickets.apply_op(root, tid, op, by=ME)
    return tid


def _waiting(root, tid):
    return [i for i in runs._pending_read(root, tid) if not i.get("delivered_at")]


@pytest.mark.parametrize("status", ["review", "done", "dropped"])
def test_words_start_a_finished_ticket_again_and_undo_takes_back_exactly_that(proj, new_ticket, status):
    tid = _in(
        proj,
        new_ticket("Trip page"),
        status,
        **({"superseded_by": "t_zzzzzz"} if status == "dropped" else {}),
    )
    r = again.start(proj, tid, "And a hotel near the port, please", ME)
    t = tickets.load(proj, tid)
    assert t["status"] == "ready" and "superseded_by" not in t and t["again"]["from"] == status
    assert [h["text"] for h in t["history"] if h.get("chat_message")][
        -1
    ] == "And a hotel near the port, please"
    hint, words = _waiting(proj, tid)[-2:]
    assert words["id"] == chat.input_id(r["id"]) and words["human"] is True
    assert ("new pull request" in hint["text"]) is (status != "review")  # only a closed one is handed over

    back = again.undo(proj, tid, r["id"], ME)
    t = tickets.load(proj, tid)
    assert back["status"] == t["status"] == status and "again" not in t and back["read"] is False
    assert t.get("superseded_by") == ("t_zzzzzz" if status == "dropped" else None)
    assert not _waiting(proj, tid)  # neither the words nor orch's hint start a helper later
    assert any(h["text"].startswith("And a hotel") for h in t["history"])  # the line stays in the chat
    with pytest.raises(Refused, match="can't be undone"):
        again.undo(proj, tid, r["id"], ME)


def test_an_open_ticket_gets_a_plain_line(proj, new_ticket):
    tid = new_ticket("Trip page")
    r = again.start(proj, tid, "Hello", ME)
    assert "again" not in r and "again" not in tickets.load(proj, tid)


def test_undo_is_refused_once_the_helper_made_something(proj, new_ticket):
    for made, why in (
        (lambda t: t["refs"].append({"url": "https://example.com"}), "linked something"),
        (lambda t: t["checklist"].append({"id": "c9", "text": "x", "done": True}), "finished a step"),
        (lambda t: t["questions"].append({"id": "q9", "text": "x"}), "asked you"),
        (lambda t: t.update(status="review"), "something newer"),
    ):
        tid = _in(proj, new_ticket("Trip page"), "done")
        r = again.start(proj, tid, "Add a hotel", ME)
        tickets.apply_op(proj, tid, lambda t, made=made: made(t) and None, by=tickets.SYSTEM)
        with pytest.raises(Refused, match=why):
            again.undo(proj, tid, r["id"], ME)
        assert tickets.load(proj, tid)["status"] != "done"


def test_only_the_newest_start_is_undone(proj, new_ticket):
    tid = _in(proj, new_ticket("Trip page"), "done")
    first = again.start(proj, tid, "Add a hotel", ME)
    _in(proj, tid, "done")
    again.start(proj, tid, "And a bus", ME)
    with pytest.raises(Refused, match="something newer"):
        again.undo(proj, tid, first["id"], ME)


def test_a_helper_never_starts_or_undoes_one(proj, new_ticket, monkeypatch):
    tid = _in(proj, new_ticket("Trip page"), "done")
    r = again.start(proj, tid, "Add a hotel", ME)
    monkeypatch.setattr(tickets, "agent_tool", lambda: "claude")
    with pytest.raises(Refused, match="Only a person"):
        again.start(proj, tid, "x", ME)
    with pytest.raises(Refused, match="Only a person"):
        again.undo(proj, tid, r["id"], ME)


def test_undo_stops_the_helper_and_says_when_it_had_read_the_words(proj, new_ticket, monkeypatch):
    tid = _in(proj, new_ticket("Trip page"), "done")
    r = again.start(proj, tid, "Add a hotel", ME)
    with runs.locked(proj, tid):
        runs.mark_delivered_locked(proj, tid, [i["id"] for i in _waiting(proj, tid)])
    stopped = []
    monkeypatch.setattr(runs_live, "stop", lambda root, t, hold=False: stopped.append((t, hold)) or True)
    back = again.undo(proj, tid, r["id"], ME)
    assert stopped == [(tid, True)] and back["stopped"] and back["read"]
    again.start(proj, tid, "", ME, line=r["id"])  # the same message after all: a helper gets it again
    assert _waiting(proj, tid)[-1]["text"] == "Add a hotel"


def test_a_ticket_that_stays_open_for_good_goes_on_and_back(proj, new_ticket):
    tid = _in(proj, new_ticket("Keeper"), "review", kept_open=True)
    r = again.start(proj, tid, "Look at Monday too", ME)
    assert tickets.load(proj, tid)["status"] == "ready"
    assert again.undo(proj, tid, r["id"], ME)["status"] == "review"


def _git(top, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=top,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.mark.parametrize("merged", [True, False])
def test_a_branch_of_a_merged_pull_request_is_set_aside_and_an_unmerged_one_stays(proj, new_ticket, merged):
    _git(proj, "init", "-q", "-b", "main")
    (proj / "a.txt").write_text("a\n")
    _git(proj, "add", "a.txt")
    _git(proj, "commit", "-qm", "a")
    tid = new_ticket("Trip page")
    _git(proj, "switch", "-qc", f"orch/{tid}")
    _git(
        proj, "commit", "-q", "--allow-empty", "-m", "work"
    )  # a squash merge leaves this commit on no other branch
    tip = _git(proj, "rev-parse", "HEAD")
    _git(proj, "switch", "-q", "main")
    ref = {"url": "https://github.com/o/r/pull/1", "status": "merged" if merged else "open"}
    _in(proj, tid, "dropped", refs=[ref])
    again.start(proj, tid, "Add a hotel", ME)
    names = _git(proj, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
    assert (f"orch/{tid}" in names) is not merged
    assert (
        _git(proj, "rev-parse", f"orch-before/{tid}-1" if merged else f"orch/{tid}") == tip
    )  # nothing is lost
    assert tid not in worktrees.registry(proj)


def test_talk_starts_nothing_until_the_person_says_so(proj, new_ticket):
    tid = _in(proj, new_ticket("Trip page"), "done")
    r = again.talk(proj, tid, "Maybe a hotel too?", ME)
    assert r["talk"] and tickets.load(proj, tid)["status"] == "done" and not _waiting(proj, tid)
    s = again.start(proj, tid, "", ME, line=r["id"])
    t = tickets.load(proj, tid)
    assert (
        s["id"] == r["id"]
        and t["status"] == "ready"
        and _waiting(proj, tid)[-1]["text"] == "Maybe a hotel too?"
    )
    assert sum(h.get("id") == r["id"] for h in t["history"]) == 1  # the same message, not a second one
    with pytest.raises(Refused, match="goes on already"):
        again.start(proj, tid, "", ME, line=r["id"])
    assert again.undo(proj, tid, r["id"], ME)["status"] == "done"
    with pytest.raises(Refused, match="Write it again"):
        again.start(proj, tid, "", ME, line="m_0000000000000000")


def test_a_start_that_was_finished_meanwhile_is_forgotten(proj, new_ticket):
    tid = _in(proj, new_ticket("Trip page"), "done")
    r = again.start(proj, tid, "Add a hotel", ME)
    _in(proj, tid, "review")
    _in(proj, tid, "ready")  # sent back from Review by hand: that is not what the Undo was for
    assert "again" not in tickets.load(proj, tid)
    with pytest.raises(Refused, match="something newer"):
        again.undo(proj, tid, r["id"], ME)


def test_only_the_persons_own_line_from_this_computer_starts_the_work(proj, new_ticket, monkeypatch):
    from orch import history

    tid = _in(proj, new_ticket("Trip page"), "done")
    r = again.talk(proj, tid, "Maybe a hotel too?", ME)
    with pytest.raises(Refused, match="Write it again"):
        again.start(proj, tid, "", "human:someone-else", line=r["id"])
    monkeypatch.setattr(history, "made_here", lambda root, t, lines: [False] * len(lines))
    with pytest.raises(Refused, match="Write it again"):
        again.start(proj, tid, "", ME, line=r["id"])
    assert tickets.load(proj, tid)["status"] == "done"


def test_undo_never_puts_files_nobody_looked_at_back_into_review(proj, new_ticket, monkeypatch):
    wid, base = addons.workspace_id(proj, create=True), worktrees._copies_base(addons.home(proj))
    (base / worktrees._ws8(wid)).mkdir(parents=True)
    worktrees._remember_copies(
        proj, base / worktrees._ws8(wid)
    )  # the signed store of the copies, as the first copy makes it
    _git(proj, "init", "-q", "-b", "main")
    _git(proj, "commit", "-q", "--allow-empty", "-m", "a")
    tid = new_ticket("Trip page")
    _git(proj, "branch", f"orch/{tid}")
    _in(proj, tid, "review")
    r = again.start(proj, tid, "Add a hotel", ME)
    assert again.undo(proj, tid, r["id"], ME)["status"] == "review"  # nothing changed: it goes back
    r = again.start(proj, tid, "Add a hotel", ME)
    tree = _git(proj, "rev-parse", "main^{tree}")
    new = _git(proj, "commit-tree", tree, "-p", "main", "-m", "the helper's work")
    _git(proj, "update-ref", f"refs/heads/orch/{tid}", new)
    with pytest.raises(Refused, match="the helper changed files"):
        again.undo(proj, tid, r["id"], ME)
    assert tickets.load(proj, tid)["status"] == "ready"
    # unsaved work from before the message, or git that gives no answer: orch does not claim to know
    worktrees._copy_authority(proj, tid, lambda a: a["again"].update(tip=new, clean=False))
    assert worktrees.made_since(proj, tid, r["id"]) == worktrees.NOT_KNOWN
    with monkeypatch.context() as m:
        m.setattr(worktrees, "_git", lambda *a, **k: (128, "", "no answer"))
        m.setattr(worktrees, "_top_of", lambda root: proj)
        assert worktrees.made_since(proj, tid, r["id"]) == worktrees.NOT_KNOWN
    # and when it happens while the helper is being stopped
    seen = iter(["", worktrees.CHANGED])
    monkeypatch.setattr(worktrees, "made_since", lambda *a: next(seen))
    with pytest.raises(Refused, match="The helper is stopped"):
        again.undo(proj, tid, r["id"], ME)
    assert _waiting(proj, tid)  # the words still wait for the next helper
