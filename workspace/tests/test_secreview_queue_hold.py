"""ORCH-4287: the merge queue holds a pull request the release keeper sends to a security review until an
OK is recorded for the very head it would merge (PR #5081 and #5086 sat in the queue with a review of an
older head or a problems verdict). secreview.queue_hold is the rule; the queue asks it before every group
and merge."""

import json

import pytest
from fakes import helper_on

from orch import releasekeeper as rk
from orch import runs, secreview, tickets

REPO = "acme/app"
HEAD = "a" * 40
OLD = "b" * 40
SECRET = [{"path": "relay/src/auth.rs"}]
PLAIN = [{"path": "workspace/src/orch/ui.py"}]


@pytest.fixture
def keeper(proj):
    """A workspace with the release keeper on for acme/app."""
    (proj / ".orch").mkdir(exist_ok=True)
    toml = f'[github]\nrelease_keeper = "ORCH-79"\nrelease_repo = "{REPO}"\n'
    (proj / ".orch" / "config.toml").write_text(
        toml + f'release_clone = "{proj.as_posix()}"\n', encoding="utf-8"
    )
    return proj


def _entry(root, n, **e):
    cfg = rk.Cfg(root)
    st = rk.read_state(cfg)
    st.setdefault("security", {}).setdefault("prs", {})[str(n)] = e
    rk._write_state(cfg, st)


def _verdict(root, n, **v):
    p = runs.run_dir(root) / "security-verdicts.json"
    data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    data[str(n)] = v
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8")


def held(root, files=SECRET, head=HEAD, base="develop", repo=REPO, n=7):
    return secreview.queue_hold(root, repo, base, n, head, files)


def test_nothing_is_held_while_the_keeper_is_off(proj):
    assert held(proj) is None


def test_nothing_is_held_outside_what_the_keeper_reviews(keeper):
    assert held(keeper, files=PLAIN) is None  # no security file
    assert held(keeper, files=[{"path": "relay/tests/test_auth.rs"}]) is None  # tests never count
    assert held(keeper, repo="other/repo") is None  # another repository
    assert held(keeper, base="main") is None  # the keeper reviews pull requests into develop only


def test_a_security_change_with_no_review_yet_waits_and_says_who_starts_it(keeper):
    why = held(keeper)
    assert why.startswith(secreview.QUEUE_WAIT)
    assert "none has started for this commit yet" in why and "release keeper" in why


@pytest.mark.parametrize("name", ["secreview.py", "releasekeeper.py"])
def test_a_change_of_the_hold_itself_is_held_until_it_has_an_ok(keeper, name):
    files = [{"path": f"workspace/src/orch/{name}"}]
    assert held(keeper, files=files).startswith(secreview.QUEUE_WAIT)
    _entry(keeper, 7, sha=HEAD, tid=None)
    _verdict(keeper, 7, sha=HEAD, verdict="ok", line="nothing found")
    assert held(keeper, files=files) is None


def test_an_unknown_or_cut_file_list_counts_as_a_security_change(keeper):
    assert held(keeper, files=None).startswith(secreview.QUEUE_WAIT)
    many = [{"path": f"docs/page{i}.md"} for i in range(secreview.TRUNCATED)]
    assert held(keeper, files=many).startswith(secreview.QUEUE_WAIT)


MOVED_OUT = [{"path": "attic/auth.rs", "changeType": "RENAMED", "previousPath": "relay/src/auth.rs"}]
MOVED_BLIND = [{"path": "attic/auth.rs", "changeType": "RENAMED"}]
MOVED_PLAIN = [{"path": "docs/b.md", "changeType": "RENAMED", "previousPath": "docs/a.md"}]


def test_a_file_moved_out_of_a_security_path_is_held(keeper):
    """ORCH-5490: gh lists only the new path of a renamed file; the path it came from counts too."""
    pats = secreview.patterns(None)
    assert secreview.open_hits({"files": MOVED_OUT}, pats) == ["relay/src/auth.rs"]
    assert "none has started for this commit yet" in held(keeper, files=MOVED_OUT)
    _verdict(keeper, 7, sha=HEAD, verdict="ok")
    assert held(keeper, files=MOVED_OUT) is None  # like any security change: an OK for the head lets it in


def test_a_renamed_file_with_no_known_old_path_is_held(keeper):
    """It could have come from a security path: counted as matched, also when its new name is a test's."""
    pats = secreview.patterns(None)
    assert secreview.open_hits({"files": MOVED_BLIND}, pats) == [
        "attic/auth.rs (moved from a path GitHub did not say)"
    ]
    assert "none has started for this commit yet" in held(keeper, files=MOVED_BLIND)
    assert held(keeper, files=[{"path": "relay/tests/test_auth.rs", "changeType": "RENAMED"}])
    assert held(keeper, files=[{"path": "a.rs", "changeType": "RENAMED", "previousPath": ""}])


def test_a_rename_between_two_plain_folders_is_not_held(keeper):
    assert secreview.open_hits({"files": MOVED_PLAIN}, secreview.patterns(None)) == []
    assert held(keeper, files=MOVED_PLAIN) is None
    assert held(keeper, files=[{"path": "docs/b.md", "changeType": "COPIED"}]) is None  # a copy moves nothing
    # a test file moved between test folders stays a test
    moved_test = {"path": "relay/tests/b.rs", "changeType": "RENAMED", "previousPath": "relay/tests/a.rs"}
    assert held(keeper, files=[moved_test]) is None


def test_an_ok_for_the_head_lets_it_in(keeper):
    _entry(keeper, 7, sha=HEAD, tid=None)
    _verdict(keeper, 7, sha=HEAD, verdict="ok", line="nothing found")
    assert held(keeper) is None
    assert held(keeper, head=HEAD.upper()) is None  # the same commit, written in capitals


def test_an_ok_for_an_older_head_does_not_count(keeper):
    """#5086: the review was of an older head; the head it would merge has none."""
    _entry(keeper, 7, sha=OLD, tid=None)
    _verdict(keeper, 7, sha=OLD, verdict="ok", line="nothing found")
    assert "none has started for this commit yet" in held(keeper)


def test_the_owners_release_anyway_for_the_head_counts(keeper):
    _entry(keeper, 7, sha=HEAD, owner_ok=HEAD)
    _verdict(keeper, 7, sha=HEAD, verdict="problems", line="token in a log")
    assert held(keeper) is None


def test_problems_on_the_head_wait_and_name_the_finding(keeper):
    _entry(keeper, 7, sha=HEAD)
    line = "High: the webhook takes files without sign-in"
    _verdict(keeper, 7, sha=HEAD, verdict="problems", line=line)
    assert held(keeper) == f"{secreview.QUEUE_WAIT}: it found problems in this commit ({line})"


def test_problems_found_under_another_number_in_the_same_commit_wait_too(keeper):
    """#5832 and #6160 ended in one commit: the OK of one let in what the review of the other found."""
    _entry(keeper, 7, sha=HEAD)
    _verdict(keeper, 7, sha=HEAD, verdict="ok", line="fine")
    assert held(keeper) is None
    _verdict(keeper, 6, sha=OLD, verdict="problems", line="Medium: another commit")
    assert held(keeper) is None
    _verdict(keeper, 6, sha=HEAD, verdict="problems", line="Medium: x")
    assert (
        held(keeper)
        == f"{secreview.QUEUE_WAIT}: it found problems in this commit (reviewed as #6: Medium: x)"
    )
    _entry(keeper, 6, sha=HEAD, owner_ok=HEAD)
    assert held(keeper) is None
    _entry(keeper, 6, sha=HEAD)
    _verdict(keeper, 6, sha=HEAD, verdict="problems", line="Medium: x", fixed_by=9)
    assert held(keeper) is None


def _records(root, n, sha, word, line, **e):
    """The keeper moved on to `sha` and the review of it records its verdict, as the command line does."""
    _entry(root, n, sha=sha, **e)
    return secreview.verdict(root, n, word, line, "agent:claude", sha=sha)


def test_a_finding_stays_with_its_commit_when_its_pull_request_moves_on(keeper):
    """ORCH-5890: only the newest verdict of #6 was kept, so its OK for a new commit let #7 in."""
    _entry(keeper, 7, sha=HEAD)
    _verdict(keeper, 7, sha=HEAD, verdict="ok", line="fine")
    _records(keeper, 6, HEAD, "problems", "Medium: x")
    assert "reviewed as #6: Medium: x" in held(keeper)
    _records(keeper, 6, OLD, "ok", "fixed")
    assert "reviewed as #6: Medium: x" in held(keeper)
    assert held(keeper, n=6, head=OLD) is None  # its own new commit has an OK
    _records(keeper, 6, "c" * 40, "ok", "fine too")
    assert "reviewed as #6: Medium: x" in held(keeper)


def test_every_way_to_record_a_verdict_keeps_the_older_findings(keeper):
    _records(keeper, 6, HEAD, "problems", "Medium: x")
    _entry(keeper, 6, sha=OLD)
    assert secreview.store_call_verdict(keeper, 6, OLD, "fine", "agent:claude")
    kept = {"sha": "c" * 40, "verdict": "ok", "line": "kept", "by": "k", "at": "2", "kept_from": OLD}
    assert secreview.keep(keeper, 6, kept, OLD)
    assert "reviewed as #6: Medium: x" in held(keeper)
    assert secreview.withdraw(keeper, 6, "c" * 40)
    assert "reviewed as #6: Medium: x" in held(keeper)
    assert held(keeper, n=6, head="c" * 40).startswith(secreview.QUEUE_WAIT)  # the kept OK is gone


def test_a_kept_ok_or_a_first_look_never_clears_an_older_finding(keeper):
    """The branch is put back to the commit found bad: only the review helper or a person clears that."""
    _records(keeper, 6, HEAD, "problems", "Medium: x")
    _records(keeper, 6, OLD, "ok", "fixed")
    _entry(keeper, 6, sha=HEAD)
    assert secreview.store_call_verdict(keeper, 6, HEAD, "fine", "agent:claude") is None
    kept = {"sha": HEAD, "verdict": "ok", "line": "kept", "by": "k", "at": "2", "kept_from": OLD}
    assert not secreview.keep(keeper, 6, kept, OLD) and not secreview.keep(keeper, 6, kept, None)
    assert "reviewed as #6: Medium: x" in held(keeper)


def test_an_older_finding_ends_with_its_own_ok_a_linked_fix_or_the_owners_ok(keeper):
    _entry(keeper, 7, sha=HEAD)
    _verdict(keeper, 7, sha=HEAD, verdict="ok", line="fine")
    old = {"sha": HEAD, "verdict": "problems", "line": "Medium: x"}
    _entry(keeper, 6, sha=OLD)
    _verdict(keeper, 6, sha=OLD, verdict="ok", line="fixed", found=[old])
    assert held(keeper) is not None
    _entry(keeper, 6, sha=OLD, owner_ok=HEAD)  # Release anyway was for that very commit
    assert held(keeper) is None
    _entry(keeper, 6, sha=OLD)
    _verdict(keeper, 6, sha=OLD, verdict="ok", line="fixed", found=[{**old, "fixed_by": 9}])
    assert held(keeper) is None
    _verdict(keeper, 6, sha=OLD, verdict="ok", line="fixed", found=[old])
    _records(keeper, 6, HEAD, "ok", "looked again: nothing")  # the same commit: the newest counts
    assert held(keeper) is None


def test_problems_with_a_linked_fix_let_it_in_the_release_still_waits_for_the_fix(keeper):
    _entry(keeper, 7, sha=HEAD)
    _verdict(keeper, 7, sha=HEAD, verdict="problems", line="High: x", fixed_by=8)
    assert held(keeper) is None
    # the fix itself is held until it has its own OK, whatever files it changes
    assert held(keeper, n=8, files=PLAIN).startswith(secreview.QUEUE_WAIT)


def test_a_running_review_is_named(keeper, monkeypatch):
    tid = tickets.create(keeper, "Security review: pull request #7", "human:t", ready=True)["id"]
    key = tickets.load(keeper, tid)["key"]
    _entry(keeper, 7, sha=HEAD, tid=tid)
    # ORCH-4786: open, but nobody works on it (its helper was stopped): it no longer says "is on it"
    assert held(keeper) == f"{secreview.QUEUE_WAIT} ({key} is in line, no helper works on it right now)"
    helper_on(monkeypatch, lambda root, t: t == tid)
    assert held(keeper) == f"{secreview.QUEUE_WAIT} ({key} is on it)"


def test_a_review_that_ended_without_a_verdict(keeper):
    tid = tickets.create(keeper, "Security review: pull request #7", "human:t", ready=True)["id"]
    tickets.set_status(keeper, tid, "done", "human:t")
    _entry(keeper, 7, sha=HEAD, tid=tid)
    assert "ended without a verdict; the release keeper starts it again" in held(keeper)
    _entry(keeper, 7, sha=HEAD, tid=tid, tries=2)  # the keeper gives up after two: a person looks
    assert "ended twice without a verdict; a person needs to look" in held(keeper)


def test_no_commit_or_number_from_github_waits(keeper):
    assert "did not say which commit" in held(keeper, head="")
    assert "did not say its number" in held(keeper, n=0)


def test_the_hold_matches_what_the_keeper_reviews():
    """Parity: the hold uses the keeper's own matching, so they cannot drift apart."""
    pats = secreview.patterns(None)
    for files in (SECRET, PLAIN, [{"path": ".github/workflows/ci.yml"}], [{"path": "relay/tests/x.rs"}]):
        assert bool(secreview.open_hits({"files": files}, pats)) == bool(
            secreview.matched([f["path"] for f in files], pats)
        )
