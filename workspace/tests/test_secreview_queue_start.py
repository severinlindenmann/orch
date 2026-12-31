"""ORCH-4786: the merge queue starts the security review when a pull request joins the line
(secreview.queue_start), by the release keeper's own rules, and the two never start one twice or lose one."""

import pytest
from fakes import helper_on
from test_secreview_queue_hold import HEAD, OLD, PLAIN, REPO, SECRET, _entry, _verdict, held, keeper  # noqa: F401

from orch import brake, secreview, tickets
from orch import releasekeeper as rk


@pytest.fixture
def on(keeper, monkeypatch):  # noqa: F811
    role = tickets.create(keeper, "Release keeper", "human:t", ready=True)
    cfg = keeper / ".orch" / "config.toml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace("ORCH-79", role["id"]), encoding="utf-8")
    seen = []
    monkeypatch.setattr(secreview, "start_helper", lambda root, tid: seen.append(tid))
    monkeypatch.setattr(rk.World, "last_release", lambda self: 30)
    monkeypatch.setattr(secreview, "_reuse", lambda *a: (None, [], None))
    return keeper, seen


def pr(files=SECRET, head=HEAD, n=7):
    return {"number": n, "title": "Inbox", "url": f"https://github.com/{REPO}/pull/{n}", "headRefOid": head,
            "files": files}  # fmt: skip


def start(root, **kw):
    return secreview.queue_start(root, REPO, "develop", pr(**kw))


def test_it_starts_the_review_once_and_the_reason_names_it(on, monkeypatch):
    root, seen = on
    line = start(root)
    assert "security review" in line and "opened" in line and len(seen) == 1
    e = secreview.entries(root)["7"]
    assert e["sha"] == HEAD and e["tid"] == seen[0] and e["tries"] == 1
    assert held(root).endswith(f"({e['key']} is in line, no helper works on it right now)")
    helper_on(monkeypatch, lambda root, tid: tid == e["tid"])
    assert held(root).endswith(f"({e['key']} is on it)")
    assert start(root) is None and len(seen) == 1


def test_nothing_starts_that_the_keeper_would_not_start(on, monkeypatch):
    root, seen = on
    assert start(root, files=PLAIN) is None
    assert secreview.queue_start(root, REPO, "main", pr()) is None
    assert secreview.queue_start(root, "other/repo", "develop", pr()) is None
    _entry(root, 7, sha=HEAD)
    _verdict(root, 7, sha=HEAD, verdict="problems", line="High: x")
    assert start(root) is None  # reviewed: the fix comes with a new commit
    monkeypatch.setattr(secreview, "_allowed", lambda *a: 0)
    assert start(root, n=8) is None  # the limit per release is used up
    monkeypatch.undo()
    monkeypatch.setattr(brake, "paused", lambda root: {"by": "human:t"})
    assert start(root, n=8) is None and seen == []


def test_a_review_that_ended_without_a_verdict_starts_a_second_time_then_a_person_looks(on):
    root, seen = on
    start(root)
    tickets.set_status(root, seen[0], "done", "human:t")
    assert "opened" in start(root) and len(seen) == 2 and secreview.entries(root)["7"]["tries"] == 2
    tickets.set_status(root, seen[1], "done", "human:t")
    assert start(root) is None and "a person needs to look" in held(root)


def test_a_new_commit_ends_the_review_of_the_older_one(on):
    root, seen = on
    start(root, head=OLD)
    assert "opened" in start(root) and len(seen) == 2
    old = tickets.load(root, seen[0])
    assert old["status"] == "dropped" and secreview.entries(root)["7"]["sha"] == HEAD


def test_a_keeper_pass_that_began_before_takes_it_over_and_starts_no_second_one(on):
    root, seen = on
    w = rk.World(root, rk.Cfg(root))
    sec = {"prs": {}}  # the keeper read its state before the queue started the review
    start(root)
    line = secreview._start(w, sec, str(w.cfg.role), pr(), ["relay/src/auth.rs"], "after-release-30")
    assert "was started already" in line and len(seen) == 1
    assert sec["prs"]["7"]["tid"] == seen[0] and secreview._used(sec, "after-release-30") == 1
    rk._write_state(w.cfg, {"security": {"prs": {}}})  # a write that does not know it loses nothing
    assert secreview.entries(root)["7"]["tid"] == seen[0]
    fresh = {"prs": {}}
    secreview._take_started(w, fresh, "after-release-30")
    assert fresh["prs"]["7"]["tid"] == seen[0] and "window" not in fresh["prs"]["7"]
    assert secreview._used(fresh, "after-release-30") == 1
    fresh["prs"].clear()  # let go later: neither taken back nor counted again
    secreview._take_started(w, fresh, "after-release-30")
    assert fresh["prs"] == {} and secreview._used(fresh, "after-release-30") == 1
