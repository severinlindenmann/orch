"""A Merge click while a group is checked never throws the green group away (ORCH-6770).

30 Dec: #7307 was merged by its Merge card while group #7375 (five pull requests) was checked, and #7295 and #7365 while
#7398 (three) was; develop then had new changes to one or two of the group's files, so both green groups ran again.
Real git, the real core waiter and the real rule for what develop changed (prwait.overlap)."""

from __future__ import annotations

import json
import time

import pytest
import test_queue_safety as qs
from orch import prwait, tickets
from test_queue_safety import Src, add, git, nothing_left_behind, out, states, url

from orch_pull_requests import cli, click, runner, store

world = qs.world


class World(qs.World):
    """Also takes the queue's review and its merge of a pull request, and knows what each one changes."""

    reviews: list
    authors: dict

    def approve(self, u, head, body):
        self.reviews.append(u)
        return "Can not approve your own pull request" if self.authors.get(u) == self.me else ""

    def merge_pr(self, u, head):
        return "" if self.merge(u, head) else "not mergeable"

    def set_status(self, repo, sha, text, target="", state="success"):
        return True

    def pr(self, u):
        v = super().pr(u)
        if v and u not in self.groups:
            v["headRefName"] = f"pr{v['number']}"
            v["author"] = {"login": self.authors.get(u, "someone")}
        return v

    def files(self, u):
        ref = self.groups[u]["head"] if u in self.groups else self.head(int(u.rsplit("/", 1)[1]))
        return out(self.bare, "diff", "--name-only", f"develop...{ref}").split()


class RealSrc(Src):
    """What develop changed since, and what this one changes, as git says it."""

    def landed(self, head, base):
        return out(self.w.bare, "diff", "--name-only", f"{head}...{base}").split()

    def changed_files(self):
        return self.w.files(self.url)


@pytest.fixture
def w(world, tmp_path, monkeypatch):
    world.__class__ = World
    world.reviews, world.authors = [], {}
    # 4 changes the test file of a module 1 changes: develop having it makes a group with 1 "behind"
    work = tmp_path / "work"
    git(work, "checkout", "-q", "pr4")
    (work / "test_f1.txt").write_text("t\n", encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "pr 4 more")
    git(work, "push", "-q", str(world.bare), "HEAD:refs/pull/4/head")
    monkeypatch.setattr(runner.settings, "max_group", lambda root: 2)
    return world


def make(ws, w, logs=None):
    def waiter(u, before_merge, merge=True, stop=None):
        return prwait.run_one(u, merge, src=RealSrc(w, u), before_merge=before_merge, queue=True, stop=stop)

    return qs.make(ws, w, waiter=waiter, logs=logs)


def card(ws, n, head):
    t = tickets.create(ws, f"Change {n}", by="human:p")
    t = tickets.load(ws, t["id"])
    t["questions"] = [{
        "id": "q1", "text": "Merge it?", "answer": None, "action": {"merge": url(n), "head": head},
        "card": {"kind": "link", "open": url(n), "ok_label": "Merge"},
    }]  # fmt: skip
    tickets.save(ws, t)
    tickets.ref_add(ws, t["id"], url(n), "human:p")
    return t["id"]


def say_merge(ws, tid):
    t = tickets.load(ws, tid)
    t["questions"][0].update(answer="Merge", answered_by="human:p", decision={"action": "approve"})
    tickets.save(ws, t)


def take(ws, w, n, tid=None, alive=True, head=None):
    return click.take(ws, w, url(n), tid, "human:p", head or w.head(n), alive, files=w.files)


def click_as_the_core_does(ws, w, n, tid, lines):
    """Asked first; taken: only the answer is written. Not taken: merged at once with the person's login."""
    line = take(ws, w, n, tid)
    lines.append(line)
    if not line:
        assert w.merge(url(n), w.head(n))
    say_merge(ws, tid)


def run_with_click(ws, w, n, tid, logs):
    """The person clicks Merge on #n while the first group's checks run."""
    lines: list[str] = []
    w.on_wait = lambda u: lines or click_as_the_core_does(ws, w, n, tid, lines)
    make(ws, w, logs).run()
    return lines[0]


def groups_run(w):
    return [g["members"] for g in w.groups.values()]


def test_a_click_that_shares_a_file_goes_right_after_the_group_and_the_group_merges_once(ws, w):
    logs: list[str] = []
    tid = card(ws, 4, w.head(4))
    add(ws, 1, 2)
    line = run_with_click(ws, w, 4, tid, logs)
    assert groups_run(w) == [[1, 2], [4]], logs  # the group ran once; the clicked one once on top of it
    assert states(ws) == {1: "merged", 2: "merged", 4: "merged"} and w.landed(4)
    assert "Your Merge is taken" in line and "test_f1.txt" in line and url(4) in line
    assert [r["status"] for r in tickets.load(ws, tid)["refs"]] == ["merged"]
    nothing_left_behind(ws, w)


def test_a_click_that_shares_no_file_merges_at_once_and_the_group_still_merges(ws, w):
    tid = card(ws, 3, w.head(3))
    add(ws, 1, 2)
    assert run_with_click(ws, w, 3, tid, []) == ""
    assert groups_run(w) == [[1, 2]] and states(ws) == {1: "merged", 2: "merged"} and w.landed(3)


def test_without_asking_first_the_green_group_runs_again(ws, w, monkeypatch):
    """The fault itself: the rule stays (develop changed a file of the group: never merged on the old check)."""
    monkeypatch.setattr(click, "shared_files", lambda *a: [])
    tid = card(ws, 4, w.head(4))
    add(ws, 1, 2)
    assert run_with_click(ws, w, 4, tid, []) == ""
    assert groups_run(w) == [[1, 2], [1, 2]]


def test_a_taken_click_is_merged_also_when_the_group_is_red(ws, w):
    w.bad = {1}
    tid = card(ws, 4, w.head(4))
    add(ws, 1, 2)
    assert run_with_click(ws, w, 4, tid, [])
    assert states(ws) == {1: "out", 2: "merged", 4: "merged"} and w.landed(4)


def test_a_taken_click_nobody_wrote_down_is_only_checked(ws, w):
    """The answer could not be saved: the card is still open, so nothing merges it but the next click."""
    tid = card(ws, 4, w.head(4))
    add(ws, 1, 2)
    lines: list[str] = []
    w.on_wait = lambda u: lines or lines.append(take(ws, w, 4, tid))
    make(ws, w).run()
    assert lines[0] and states(ws) == {1: "merged", 2: "merged", 4: "out"} and not w.landed(4)


def test_the_queues_own_pull_request_is_merged_on_the_persons_review(ws, w):
    """#7365: a helper's pull request has the queue's login as its author, whose review GitHub never takes."""
    w.authors[url(4)] = "bot"
    tid = card(ws, 4, w.head(4))
    add(ws, 1, 2)
    assert run_with_click(ws, w, 4, tid, [])
    assert states(ws)[4] == "merged" and w.reviews == []


# -- not taken: the click merges at once, as before ---------------------------------------------------------
def running(ws, *numbers, **more):
    add(ws, *numbers)
    for n in numbers:
        store.set_state(ws, url(n), store.RUNNING, "in the group", held=f"pr{n}", taken=store.now(), **more)


def test_taken_before_the_group_has_its_pull_request_too(ws, w):
    running(ws, 1, 2)  # the local check runs before the group pull request is opened
    assert take(ws, w, 4)
    assert store.find(store.read(ws), url(4))["check_only"] is True


@pytest.mark.parametrize(
    "case",
    ["no runner", "paused", "other commit", "closed", "changes requested", "other login", "blocked", "no answer",
     "split", "only checked", "other base"],
)  # fmt: skip
def test_every_doubt_leaves_the_click_to_merge_now(ws, w, case, monkeypatch):
    running(ws, 1, 2, **{"split": {"split": True}, "only checked": {"only_checked": True}}.get(case, {}))
    kw = {}
    if case == "no runner":
        kw["alive"] = False
    elif case == "paused":
        monkeypatch.setattr(click.picture, "paused_words", lambda root: "Paused.")
    elif case == "other commit":
        kw["head"] = "e" * 40
    elif case == "closed":
        w.prs[4]["state"] = "CLOSED"
    elif case == "changes requested":
        w.prs[4]["review"] = "CHANGES_REQUESTED"
    elif case == "other login":
        monkeypatch.setattr(runner.settings, "login", lambda root: "someone-else")
    elif case == "blocked":
        block = {"repo": "acme/app", "base": "develop", "retry_at": time.time() + 600}
        monkeypatch.setattr(store, "blocks", lambda root: [block])
    elif case == "no answer":
        monkeypatch.setattr(w, "files", lambda u: None)
    elif case == "other base":
        w.prs[4]["base"] = "main"
    assert take(ws, w, 4, **kw) == ""
    assert store.find(store.read(ws), url(4)) is None


def test_one_in_line_already_keeps_its_one_entry_and_goes_to_the_ticket_of_the_card(ws, w):
    running(ws, 1)
    add(ws, 4)
    tid = card(ws, 4, w.head(4))
    assert take(ws, w, 4, tid)
    rows = [r for r in store.read(ws) if r["number"] == 4]
    assert len(rows) == 1 and rows[0]["ticket"] == tid and rows[0]["check_only"]
    assert [r["status"] for r in tickets.load(ws, tid)["refs"]] == ["next to merge"]


def test_a_click_being_carried_out_counts_as_a_group_that_merges(ws, w):
    running(ws, 1, only_checked=True, clicked=w.head(1))
    assert take(ws, w, 4)


def test_the_line_says_about_how_long(ws, w):
    for n in (2, 3):  # two groups of 30 minutes before
        store.add(ws, url(n), None, "agent:t", base="develop", login="bot")
        store.set_state(ws, url(n), store.MERGED, "Merged", taken=_ago(40), ended="")

    def ended(rows):
        for r in rows:
            r["ended"] = _ago(10)

    store.change(ws, ended)
    running(ws, 1)
    assert "(about 30 min left)" in take(ws, w, 4)


def _ago(mins):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - mins * 60))


def test_the_command_the_core_runs(ws, w, monkeypatch, capsys):
    running(ws, 1, 2)
    monkeypatch.setenv("ORCH_ROOT", str(ws))
    monkeypatch.setattr(cli, "_github", lambda: w)
    monkeypatch.setattr(cli, "runner_alive", lambda root: True)
    started = []
    monkeypatch.setattr(cli, "start_runner", lambda root: started.append(1))
    monkeypatch.setattr(click.prwait, "Live", lambda u: RealSrc(w, u))
    for n, taken in ((3, False), (4, True)):
        assert cli.main(["queue", "add", url(n), "--on-click", w.head(n), "--json"]) == 0
        got = json.loads(capsys.readouterr().out)
        assert got["taken"] is taken and bool(got["line"]) is taken
    assert started == [1] and set(states(ws)) == {1, 2, 4}
