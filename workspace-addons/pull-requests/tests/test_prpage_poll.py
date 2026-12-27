"""The background job's pass: linked repositories read once each, tickets refreshed only on a change."""

import json
import subprocess

from prpage_util import FakeGitHub, add_ticket, calls, gql_pr

from orch_pull_requests import poll
from orch_pull_requests import prread as gh

PR = "https://github.com/acme/app/pull/{}"


def refreshes(root):
    return [c for c in calls(root) if c["args"][:3] == ["pull-requests", "act", "refresh"]]


def test_plan_reads_each_linked_repo_once(prws):
    ts = [
        add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}, {"url": PR.format(2), "status": "merged"}]),
        add_ticket(prws, "t_aaaaa2", [{"url": "https://github.com/acme/app/issues/7"}]),
        add_ticket(prws, "t_aaaaa3", [{"url": "https://github.com/acme/lib/pull/3"}], status="done"),
        add_ticket(prws, "t_aaaaa4", [{"url": "https://github.com/old/repo/issues/1"}], status="done"),
        add_ticket(prws, "t_aaaaa5", [{"url": "https://example.com/acme/app/pull/1"}]),
    ]
    # merged links are not asked about again; a finished ticket's repo only for its links still open
    assert poll.plan(ts) == {"acme/app": [1], "acme/lib": [3]}


def test_once_writes_state_and_refreshes_changed_tickets(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    add_ticket(prws, "t_aaaaa2", [{"url": "https://github.com/acme/app/issues/7"}])
    fake = FakeGitHub({"acme/app": [gql_pr(1), gql_pr(2, draft=True)]})
    res = poll.once(prws, fetch=fake)
    assert fake.calls == [("acme/app", [1])]
    assert res["refreshed"] == ["t_aaaaa1"] and res["errors"] == {}
    data = poll.load(prws)
    assert sorted(data["prs"]) == [PR.format(1), PR.format(2)]
    assert data["repos"]["acme/app"]["open"] == [1, 2]
    (r,) = refreshes(prws)
    assert r["args"][-1] == "t_aaaaa1" and r["cached"] == "1" and "--by" in r["args"]


def test_nothing_changed_means_no_refresh(prws):
    add_ticket(
        prws,
        "t_aaaaa1",
        [{"url": PR.format(1), "status": "ready to merge", "title": "Change 1"}],
        ext={"pull-requests": {"pr": "#1", "checks": "Passed", "merge": "Ready to merge"}},
    )
    poll.once(prws, fetch=FakeGitHub({"acme/app": [gql_pr(1)]}))
    assert refreshes(prws) == []


def test_answer_is_the_refresh_contract(prws):
    t = add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1) + "/", "title": "Mine"}, {"url": PR.format(4)}])
    data = poll.load(prws)
    poll.read(prws, {"acme/app": [1, 4]}, data, FakeGitHub({"acme/app": [gql_pr(1), gql_pr(4, "MERGED")]}))
    res = poll.answer(t, data)
    assert res["ticket"] == "t_aaaaa1"
    # the link is matched by the address the ticket holds; a title only where the ticket has none
    assert res["refs"] == [
        {"url": PR.format(1) + "/", "status": "ready to merge"},
        {"url": PR.format(4), "status": "merged", "title": "Change 4"},
    ]
    assert res["ext"] == {"pull-requests": {"pr": "#1", "checks": "Passed", "merge": "Ready to merge"}}
    for item in res["refs"]:
        assert len(item["status"]) <= 24


def test_github_trouble_is_kept_per_repo(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    res = poll.once(prws, fetch=FakeGitHub({}, fail={"acme/app": gh.NOT_SIGNED_IN}))
    assert res["errors"] == {"acme/app": gh.NOT_SIGNED_IN}
    assert refreshes(prws) == []


def test_closed_unlinked_pull_requests_are_forgotten(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    poll.once(prws, fetch=FakeGitHub({"acme/app": [gql_pr(1), gql_pr(2)]}))
    poll.once(
        prws, fetch=FakeGitHub({"acme/app": [gql_pr(1)]})
    )  # 2 was merged by someone, no ticket links it
    assert sorted(poll.load(prws)["prs"]) == [PR.format(1)]


def test_refresh_one_live_and_cached(prws):
    t = add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    fake = FakeGitHub({"acme/app": [gql_pr(1, merge="BEHIND")]})
    assert poll.refresh_one(prws, t, cached=True, fetch=fake)["refs"] == []  # nothing read yet
    assert fake.calls == []
    res = poll.refresh_one(prws, t, cached=False, fetch=fake)
    assert fake.calls == [("acme/app", [1])] and res["refs"][0]["status"] == "behind"
    assert poll.refresh_one(prws, t, cached=True, fetch=fake)["refs"][0]["status"] == "behind"


def test_refresh_one_says_why_when_github_fails(prws):
    t = add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    res = poll.refresh_one(prws, t, cached=False, fetch=FakeGitHub({}, fail={"acme/app": gh.NO_GH}))
    assert res["refs"] == [] and res["say"] == gh.NO_GH


def test_a_broken_state_file_starts_fresh(prws):
    p = poll.state_file(prws)
    p.parent.mkdir(parents=True)
    p.write_text("{not json")
    assert poll.load(prws)["prs"] == {}
    p.write_text(json.dumps({"schema": "other/9", "prs": {"x": 1}}))
    assert poll.load(prws)["prs"] == {}


def test_gh_fetch_reads_one_query(monkeypatch):
    seen = []

    def run(args):
        seen.append(args)
        body = {
            "data": {
                "repository": {
                    "viewerPermission": "WRITE",
                    "open": {"nodes": [gql_pr(5)]},
                    "p3": gql_pr(3, state="MERGED"),
                }
            }
        }
        return subprocess.CompletedProcess(args, 0, json.dumps(body), "")

    got = gh.fetch("acme/app", [3], run=run)
    assert [r["number"] for r in got["open"]] == [5] and got["linked"][3]["merge"] == "merged"
    (args,) = seen
    assert args[:2] == ["api", "graphql"] and "p3: pullRequest(number: 3)" in args[3]
    assert "mutation" not in " ".join(args)  # read-only
    # ORCH-2633: the same call says whether this login may change the repository (its own, not another project's)
    assert got["own"] is True and "viewerPermission" in args[3]

    def read_only(args):
        body = {"data": {"repository": {"viewerPermission": "READ", "open": {"nodes": [gql_pr(5)]}}}}
        return subprocess.CompletedProcess(args, 0, json.dumps(body), "")

    assert gh.fetch("acme/app", run=read_only)["own"] is False


def test_gh_fetch_errors_are_plain():
    def fail(stderr):
        return lambda args: subprocess.CompletedProcess(args, 1, "", stderr)

    import pytest

    with pytest.raises(gh.GhError, match="gh auth login"):
        gh.fetch("acme/app", run=fail("To get started with GitHub CLI, please run:  gh auth login"))
    with pytest.raises(gh.GhError, match="does not exist"):
        gh.fetch("acme/app", run=fail("GraphQL: Could not resolve to a Repository"))
    with pytest.raises(gh.GhError, match="repository name"):
        gh.fetch("acme/app; rm -rf /")


def _partial_gh(tmp_path, monkeypatch, body: dict, code: int = 1):
    """A fake gh on PATH: prints `body` as GitHub's answer, exits `code` (gh exits 1 on any GraphQL error) and
    writes the arguments it got, one per line, to args.txt."""
    import os
    import sys

    (tmp_path / "answer.json").write_text(json.dumps(body))
    script = tmp_path / "gh"
    script.write_text(
        f"#!{sys.executable}\n"
        "import pathlib, sys\n"
        f"d = pathlib.Path({str(tmp_path)!r})\n"
        "(d / 'args.txt').write_text('\\n'.join(sys.argv[1:]))\n"
        "sys.stdout.write((d / 'answer.json').read_text())\n"
        "sys.stderr.write('gh: Could not resolve to a PullRequest with the number of 99999.\\n')\n"
        f"sys.exit({code})\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    return tmp_path / "args.txt"


def test_unknown_linked_number_keeps_the_rest(tmp_path, monkeypatch):
    """ORCH-3814: a linked number that is no pull request (deleted, a typo, an issue) is gone; the open list and
    the other linked ones are still read, though gh exits 1."""
    body = {
        "data": {"repository": {"viewerPermission": "WRITE", "open": {"nodes": [gql_pr(1)]}, "p99999": None,
                                "p4": gql_pr(4, "MERGED")}},
        "errors": [{"type": "NOT_FOUND", "path": ["repository", "p99999"],
                    "message": "Could not resolve to a PullRequest with the number of 99999."}],
    }  # fmt: skip
    _partial_gh(tmp_path, monkeypatch, body)
    got = gh.fetch("acme/app", [4, 99999])
    assert [r["number"] for r in got["open"]] == [1]
    assert sorted(got["linked"]) == [4]
    assert got["own"] is True


def test_an_error_outside_the_linked_numbers_still_fails(tmp_path, monkeypatch):
    """An error on the open list (or one without a path) is no partial answer orch may trust: the repository is
    marked unreadable as before, never shown with an empty open list."""
    import pytest

    body = {
        "data": {"repository": {"viewerPermission": "WRITE", "open": None, "p4": gql_pr(4)}},
        "errors": [{"type": "INTERNAL", "path": ["repository", "open"], "message": "Something went wrong"}],
    }
    _partial_gh(tmp_path, monkeypatch, body)
    with pytest.raises(gh.GhError, match="could not be read just now"):
        gh.fetch("acme/app", [4])
    body["errors"] = [{"message": "API rate limit exceeded"}]
    (tmp_path / "answer.json").write_text(json.dumps(body))
    with pytest.raises(gh.GhError):
        gh.fetch("acme/app", [4])
    (tmp_path / "answer.json").write_text(json.dumps({"data": None, "errors": body["errors"]}))
    with pytest.raises(gh.GhError):
        gh.fetch("acme/app", [4])
    gone = {"type": "NOT_FOUND", "path": ["repository", "p99999"], "message": "Could not resolve"}
    for other in (
        {
            "type": "INTERNAL",
            "path": ["repository", "p4"],
            "message": "timeout",
        },  # a pull request that exists
        {"type": "NOT_FOUND", "path": ["repository", "p4", "commits"], "message": "inside one"},
        {"type": "INTERNAL", "path": ["repository", "open"], "message": "open list"},
    ):
        body = {"data": {"repository": {"viewerPermission": "WRITE", "open": {"nodes": []}, "p4": None,
                                        "p99999": None}}, "errors": [gone, other]}  # fmt: skip
        (tmp_path / "answer.json").write_text(json.dumps(body))
        with pytest.raises(gh.GhError):
            gh.fetch("acme/app", [4, 99999])


def test_owner_and_name_go_to_github_as_text(tmp_path, monkeypatch):
    """-F would turn an owner or repository called true, null or 1234 into a JSON value: always -f."""
    body = {"data": {"repository": {"viewerPermission": "READ", "open": {"nodes": []}}}}
    args = _partial_gh(tmp_path, monkeypatch, body, code=0)
    gh.fetch("1234/true", [])
    sent = args.read_text().splitlines()
    assert "-F" not in sent
    assert sent[sent.index("owner=1234") - 1] == "-f"
    assert sent[sent.index("name=true") - 1] == "-f"


def test_closed_tickets_are_never_refreshed(prws):
    """The core refuses add-on writes to done/dropped tickets; asking every pass spams the refused-change check."""
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}], status="done")
    add_ticket(prws, "t_aaaaa2", [{"url": PR.format(1)}], status="dropped")
    add_ticket(prws, "t_aaaaa3", [{"url": PR.format(1)}])
    res = poll.once(prws, fetch=FakeGitHub({"acme/app": [gql_pr(1)]}))
    assert res["refreshed"] == ["t_aaaaa3"]
    assert [r["args"][-1] for r in refreshes(prws)] == ["t_aaaaa3"]


def _dropped(prws, n, head):
    """The queue's entry of pull request n: dropped for a red group while its head was `head`."""
    from orch_pull_requests import store

    store.add(prws, PR.format(n), "t_aaaaa1", "test")
    store.set_state(prws, PR.format(n), store.OUT, "red group", red_head=head)


# -- ORCH-3982: the page's pass ends a waiting merge queue entry GitHub shows merged (#1458) ----------------
def _queued(root, *rows):
    from orch_pull_requests import store

    for n, state in rows:
        store.add(root, PR.format(n), None, "agent:t", login="bot")
        if state != store.WAITING:
            store.set_state(root, PR.format(n), state, "in the group", group=PR.format(500))
    return store


def test_a_merged_row_ends_only_the_waiting_entry_and_leaves_the_running_one_to_the_runner(prws):
    store = _queued(prws, (1, "waiting"), (2, "running"))
    data = {"prs": {PR.format(n): {"state": "MERGED", "head_sha": f"{n:040d}"} for n in (1, 2)}}
    assert poll.end_merged_in_queue(prws, data) == [PR.format(1)]
    rows = {r["number"]: r for r in store.read(prws)}
    assert rows[1]["state"] == "merged" and rows[1]["why"] == f"{PR.format(1)} is merged already."
    assert rows[2]["state"] == "running" and rows[2]["why"] == "in the group"


def test_a_cached_row_of_another_head_that_is_not_merged_does_not_end_it(prws):
    """Waiting entries keep no head; GitHub's merged is final, so only a MERGED row ends one. A cached row of
    an older or a newer head that is still open (or closed) leaves the entry in line."""
    store = _queued(prws, (1, "waiting"), (2, "waiting"))
    data = {"prs": {
        PR.format(1): {"state": "OPEN", "head_sha": "e" * 40},
        PR.format(2): {"state": "CLOSED", "head_sha": "f" * 40},
        PR.format(3): {"state": "MERGED", "head_sha": "a" * 40},  # another pull request, not in line
    }}  # fmt: skip
    assert poll.end_merged_in_queue(prws, data) == []
    assert [r["state"] for r in store.read(prws)] == ["waiting", "waiting"]


def test_a_damaged_queue_file_never_stops_the_pass(prws):
    from orch_pull_requests import store

    store.folder(prws).mkdir(parents=True, exist_ok=True)
    store._file(prws).write_text("{not json", encoding="utf-8")
    assert poll.end_merged_in_queue(prws, {"prs": {PR.format(1): {"state": "MERGED"}}}) == []


def test_queue_dropped_pull_request_stays_failed_until_a_new_commit(prws):
    """ORCH-910: its own checks are green, but the queue's red-group verdict holds for that commit."""
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1), "status": "checks failed"}])
    _dropped(prws, 1, "a" * 40)
    data = poll.load(prws)
    poll.read(prws, {"acme/app": [1]}, data, FakeGitHub({"acme/app": [gql_pr(1, sha="a" * 40)]}))
    assert data["prs"][PR.format(1)]["status"] == "checks failed"
    poll.read(
        prws, {"acme/app": [1]}, data, FakeGitHub({"acme/app": [gql_pr(1, sha="b" * 40)]})
    )  # new commit
    assert data["prs"][PR.format(1)]["status"] == "ready to merge"


def test_added_again_after_a_drop_shows_github_state(prws):
    from orch_pull_requests import store

    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    _dropped(prws, 1, "a" * 40)
    store.add(prws, PR.format(1), "t_aaaaa1", "test")
    data = poll.load(prws)
    poll.read(prws, {"acme/app": [1]}, data, FakeGitHub({"acme/app": [gql_pr(1, sha="a" * 40)]}))
    assert data["prs"][PR.format(1)]["status"] == "ready to merge"


def test_queue_verdict_found_when_the_link_spells_the_repository_in_capitals(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    _dropped(prws, 1, "a" * 40)
    data = poll.load(prws)
    got = FakeGitHub({"Acme/App": [gql_pr(1, sha="a" * 40)]})
    got.prs["Acme/App"][0]["url"] = "https://github.com/Acme/App/pull/1"
    poll.read(prws, {"Acme/App": [1]}, data, got)
    (r,) = data["prs"].values()
    assert r["status"] == "checks failed"


OTHER = "https://github.com/else/tool"


def other_pr(n, **kw):
    return {**gql_pr(n, **kw), "url": f"{OTHER}/pull/{n}"}


def test_another_projects_repository_keeps_only_linked_pull_requests(prws):
    """ORCH-2633: a ticket names another project's repository (and links one of its pull requests). Its other open
    pull requests are not kept; this workspace's own repository keeps every open one."""
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    add_ticket(prws, "t_aaaaa2", [{"url": OTHER}, {"url": f"{OTHER}/pull/3"}])
    fake = FakeGitHub(
        {"acme/app": [gql_pr(1), gql_pr(2)], "else/tool": [other_pr(n) for n in (3, 4, 5, 6)]},
        others=["else/tool"],
    )
    poll.once(prws, fetch=fake)
    data = poll.load(prws)
    assert sorted(data["prs"]) == [PR.format(1), PR.format(2), f"{OTHER}/pull/3"]
    assert data["repos"]["acme/app"]["open"] == [1, 2] and data["repos"]["acme/app"]["own"] is True
    assert data["repos"]["else/tool"]["open"] == [3] and data["repos"]["else/tool"]["own"] is False


def test_a_repository_no_open_ticket_names_is_forgotten(prws):
    """ORCH-2633: the ticket that named a repository is done: the repository is no longer read, so the open pull
    requests kept from its last read leave too (they showed for days as if still open)."""
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    add_ticket(prws, "t_aaaaa2", [{"url": "https://github.com/acme/site"}])
    site = {**gql_pr(9), "url": "https://github.com/acme/site/pull/9"}
    fake = FakeGitHub({"acme/app": [gql_pr(1)], "acme/site": [site]})
    poll.once(prws, fetch=fake)
    assert "acme/site" in poll.load(prws)["repos"] and len(poll.load(prws)["prs"]) == 2
    add_ticket(prws, "t_aaaaa2", [{"url": "https://github.com/acme/site"}], status="done")
    poll.once(prws, fetch=fake)
    data = poll.load(prws)
    assert list(data["repos"]) == ["acme/app"] and sorted(data["prs"]) == [PR.format(1)]


def test_a_failed_ticket_list_keeps_the_last_read(prws):
    """ORCH-3813: `orch ticket list` timed out on a busy machine. The pass read that as "no tickets" and wrote an
    empty prs.json: the page went blank until the next good pass. Now the pass is skipped and the file kept."""
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}, {"url": PR.format(3)}])
    fake = FakeGitHub({"acme/app": [gql_pr(1), gql_pr(2), gql_pr(3, "MERGED")]})
    poll.once(prws, fetch=fake)
    before, asked = poll.state_file(prws).read_text(), len(refreshes(prws))
    assert sorted(poll.load(prws)["prs"]) == [PR.format(1), PR.format(2), PR.format(3)]
    (prws / "ticket-list-fails").write_text("")
    fake.calls.clear()
    res = poll.once(prws, fetch=fake)
    assert res["skipped"] and res["repos"] == [] and res["refreshed"] == [] and res["prs"] == 3
    assert fake.calls == [] and poll.state_file(prws).read_text() == before
    assert len(refreshes(prws)) == asked
    (prws / "ticket-list-fails").unlink()
    assert sorted(poll.once(prws, fetch=fake)["repos"]) == ["acme/app"]


def test_a_look_for_one_ticket_keeps_the_other_tickets_rows_of_another_project(prws):
    """ORCH-2633: two tickets link pull requests of another project's repository. A person's refresh of one ticket
    asks GitHub only about that ticket's link; the other ticket's row stays on the page until the next pass."""
    one = add_ticket(prws, "t_aaaaa1", [{"url": f"{OTHER}/pull/3"}])
    add_ticket(prws, "t_aaaaa2", [{"url": f"{OTHER}/pull/4"}])
    fake = FakeGitHub({"else/tool": [other_pr(n) for n in (3, 4, 5)]}, others=["else/tool"])
    poll.once(prws, fetch=fake)
    assert poll.load(prws)["repos"]["else/tool"]["open"] == [3, 4]
    poll.refresh_one(prws, one, cached=False, fetch=fake)
    data = poll.load(prws)
    assert sorted(data["repos"]["else/tool"]["open"]) == [3, 4]
    assert sorted(data["prs"]) == [f"{OTHER}/pull/3", f"{OTHER}/pull/4"]


def test_plan_skips_github_own_pages(prws):
    # ORCH-3387: a link to GitHub's own pages (account settings, an organization, a user) is no repository; reading
    # "settings/security" put "this repository does not exist" over the whole page
    ts = [
        add_ticket(
            prws,
            "t_aaaaa1",
            [
                {"url": "https://github.com/settings/security"},
                {"url": "https://github.com/orgs/acme/people"},
                {"url": "https://github.com/users/someone/projects/1"},
                {"url": "https://github.com/marketplace/actions/checkout"},
                {"url": "https://github.com/Settings/tokens"},
                # ORCH-5527: pasted pictures, advisories and Copilot are GitHub's own pages too
                {"url": "https://github.com/user-attachments/assets/0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0"},
                {"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc"},
                {"url": "https://github.com/copilot/c/123"},
                {"url": "https://github.com/github-copilot/pro"},
                {"url": "https://github.com/acme/app"},
            ],
        ),
    ]
    assert poll.plan(ts) == {"acme/app": []}


def test_a_failed_ticket_refresh_is_not_repeated_every_pass(prws, monkeypatch):
    """ORCH-3824: differs() stays true after a failed refresh; back off instead of one process per pass."""
    monkeypatch.setattr(poll, "_failed", {})
    ts = [add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])]
    data = poll.load(prws)
    poll.read(prws, {"acme/app": [1]}, data, FakeGitHub({"acme/app": [gql_pr(1)]}))
    tried = []
    monkeypatch.setattr(poll, "orch", lambda *a, **k: tried.append(a) or None)
    assert poll.apply(prws, ts, data) == [] and len(tried) == 1
    assert poll.apply(prws, ts, data) == [] and len(tried) == 1  # backed off
    poll._failed["t_aaaaa1"] -= poll.RETRY_SECS + 1
    assert poll.apply(prws, ts, data) == [] and len(tried) == 2  # tried again after the pause


def _lists(root):
    return [c["args"][2:] for c in calls(root) if c["args"][:2] == ["ticket", "list"]]


def test_only_the_first_pass_reads_every_ticket(prws):
    """ORCH-5741: the pass every minute read every ticket with its whole history, 105 MB at 10,000 tickets."""
    for n in range(5):
        add_ticket(prws, f"t_old00{n}", status="done")
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    fake = FakeGitHub({"acme/app": [gql_pr(1)]})
    poll.once(prws, fetch=fake)
    assert _lists(prws) == [["--all"]]
    first = poll.load(prws)
    (prws / "calls.jsonl").unlink()
    poll.once(prws, fetch=fake)
    assert _lists(prws) == [[], ["--all", "--ext", "pull-requests"]]
    assert not [c for c in calls(prws) if c["args"][:2] == ["ticket", "show"]]
    second = poll.load(prws)
    assert (second["prs"], second["linked"], second["look"]) == (first["prs"], first["linked"], ["t_aaaaa1"])


def test_a_ticket_finished_right_after_its_link_keeps_its_pull_request(prws):
    """ORCH-5741: open and without a link in one pass, linked and done before the next one: no add-on data on it
    and in no list of open tickets, yet its pull request is still open on the page, with its ticket."""
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    add_ticket(prws, "t_aaaaa2")
    fake = FakeGitHub({"acme/app": [gql_pr(1), gql_pr(2)]})
    poll.once(prws, fetch=fake)
    add_ticket(prws, "t_aaaaa2", [{"url": PR.format(2)}], status="done")
    for _ in range(3):  # and it stays so on every later pass
        poll.once(prws, fetch=fake)
        assert poll.load(prws)["linked"][PR.format(2)]["id"] == "t_aaaaa2"
        assert fake.calls[-1] == ("acme/app", [1, 2])
    (prws / ".orch" / "tickets" / "t_aaaaa2.json").unlink()  # a ticket that is gone is forgotten
    poll.once(prws, fetch=fake)
    assert PR.format(2) not in poll.load(prws)["linked"] and poll.load(prws)["look"] == ["t_aaaaa1"]


def test_a_ticket_that_cannot_be_read_now_skips_the_pass(prws):
    add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    fake = FakeGitHub({"acme/app": [gql_pr(1)]})
    poll.once(prws, fetch=fake)
    data = poll.load(prws)
    data["look"].append("t_aaaaa7")
    poll.save(prws, data)
    (prws / ".orch" / "tickets" / "t_aaaaa7.json").mkdir()
    assert poll.once(prws, fetch=fake)["skipped"]


def test_a_pass_in_this_orch_reads_only_the_tickets_that_changed(prws, monkeypatch):
    """ORCH-5790: every pass parsed each open ticket with its history, also when nothing had changed."""
    from orch import tickets

    a = add_ticket(prws, "t_aaaaa1", [{"url": PR.format(1)}])
    add_ticket(prws, "t_aaaaa2")
    old = add_ticket(prws, "t_aaaaa3", [{"url": PR.format(3)}], status="done")
    fake = FakeGitHub({"acme/app": [gql_pr(1), gql_pr(2)]})
    poll.once(prws, fetch=fake)
    first = poll.load(prws)
    poll.state_file(prws).unlink()
    monkeypatch.setattr(poll, "_in_core", lambda root: True)
    monkeypatch.setattr(poll, "_kept", {})
    read, real = [], tickets.load
    monkeypatch.setattr(tickets, "load", lambda root, tid: read.append(tid) or real(root, tid))
    n = len(_lists(prws))
    poll.once(prws, fetch=fake)  # the first pass: every ticket
    assert sorted(set(read)) == [a["id"], "t_aaaaa2", old["id"]] and len(_lists(prws)) == n
    second = poll.load(prws)
    assert (second["prs"], second["linked"], second["look"]) == (first["prs"], first["linked"], first["look"])
    read.clear()
    poll.once(prws, fetch=fake)
    assert read == []
    add_ticket(
        prws, "t_aaaaa2", [{"url": PR.format(2)}], status="done"
    )  # linked and finished between two passes
    poll.once(prws, fetch=fake)
    assert set(read) == {"t_aaaaa2"}
    assert poll.load(prws)["linked"][PR.format(2)]["id"] == "t_aaaaa2"
