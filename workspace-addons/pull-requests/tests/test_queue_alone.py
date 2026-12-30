"""ORCH-450: every merge is checked in a queue group; a change to CI or to the queue itself runs alone, and one a
person merges is only checked (proof run), then marked for the person's Merge card."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from test_queue import FakeGit, FakeGitHub, make, states, url

from orch_pull_requests import runner, settings, store
from orch_pull_requests.github import MARK, GitHub
from orch_pull_requests.store import Refused


def add(ws, *nums, ticket=None):
    for n in nums:
        store.add(ws, url(n), ticket, "agent:t", login="bot")


def members(gh, calls):
    return [gh.groups[c] for c in calls]


def test_a_ci_change_runs_in_a_group_of_its_own_and_the_others_go_on(ws):
    add(ws, 1, 2, 3)
    gh = FakeGitHub({1: {}, 2: {"files": [".github/pytest/orch_aside.py"]}, 3: {}})
    r, calls = make(ws, gh, FakeGit())
    r.run()  # a lone one is due at the start (ORCH-5215: also past #1, ahead of it in line)
    assert members(gh, calls) == [[2], [1, 3]] and set(states(ws).values()) == {"merged"}


def test_a_ci_change_whose_turn_has_not_come_waits_and_the_others_go_on(ws):
    add(ws, 1, 2, 3)
    gh = FakeGitHub({1: {}, 2: {"files": [".github/pytest/orch_aside.py"]}, 3: {}})
    r, calls = make(ws, gh, FakeGit())
    r._since_lone = 0  # one ran just now
    r.run()
    assert members(gh, calls) == [[1, 3], [2]] and set(states(ws).values()) == {"merged"}


def test_a_queue_change_first_in_line_runs_alone_before_the_others(ws):
    add(ws, 1, 2, 3)
    gh = FakeGitHub({1: {"files": ["workspace-addons/pull-requests/src/x.py"]}, 2: {}, 3: {}})
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1], [2, 3]] and set(states(ws).values()) == {"merged"}


def test_a_red_ci_change_alone_leaves_and_blames_nobody_else(ws):
    add(ws, 1, 2)
    gh = FakeGitHub({1: {"files": ["workspace/src/orch/prwait.py"]}, 2: {}})
    r, calls = make(ws, gh, FakeGit(), red_on_base={1})
    r.run()
    assert members(gh, calls) == [[1], [2]] and states(ws) == {1: "out", 2: "merged"}
    assert "queue group was red" in store.find(store.read(ws), url(1))["why"]


def test_too_many_files_to_see_all_runs_alone_and_a_person_merges_it(ws):
    add(ws, 1, 2)
    gh = FakeGitHub({1: {"files": [f"src/f{i}.py" for i in range(100)]}, 2: {}})
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1], [2]] and states(ws) == {1: "out", 2: "merged"}
    assert gh.prs[1].get("state", "OPEN") == "OPEN"  # a workflow could hide among the files GitHub left out


def test_the_alone_paths_can_be_set(ws):
    assert ".github/" in settings.alone_paths(ws)
    (ws / ".orch" / "config.toml").write_text(
        '[pull_requests]\nalone_paths = ["/infra/"]\n', encoding="utf-8"
    )
    assert settings.alone_paths(ws) == ["infra/"]


@pytest.mark.parametrize("ci", [".github/workflows/ci.yml", ".github/actions/setup/action.yml"])
def test_a_workflow_change_is_proved_alone_never_merged_and_gets_the_owners_card(ws, ci):
    add(ws, 1, 2, ticket="t_abc123")
    asked = []
    gh = FakeGitHub({1: {"files": [ci]}, 2: {}})
    r, calls = make(ws, gh, FakeGit(), ask=lambda root, tid, u: asked.append((tid, u)) or "ORCH-9")
    r.run()
    assert members(gh, calls) == [[1], [2]] and states(ws) == {1: "out", 2: "merged"}
    assert gh.prs[1].get("state", "OPEN") == "OPEN"  # the queue never merges what the owner merges
    assert asked == [("t_abc123", url(1))]
    assert (f"{1:040d}", "Checked green in a queue group on top of develop") in gh.marks  # its head is marked
    row = store.find(store.read(ws), url(1))
    assert "checked green in its own queue group" in row["why"] and "Merge card on ORCH-9" in row["why"]
    assert gh.closed == [calls[0]]  # the proof group itself is closed, its branch deleted
    assert calls[0].rsplit("/", 1)[0] and gh.deleted


def test_a_red_proof_run_leaves_without_a_mark_or_a_card(ws):
    add(ws, 1, ticket="t_abc123")
    asked = []
    gh = FakeGitHub({1: {"files": [".github/CODEOWNERS"]}})
    r, _ = make(ws, gh, FakeGit(), red_on_base={1}, ask=lambda *a: asked.append(a) or "X")
    r.run()
    assert states(ws) == {1: "out"} and not asked
    assert all(sha == "c" * 40 for sha, _ in gh.marks)  # only the group commit, never the pull request head


def test_a_proved_pull_request_without_a_ticket_says_a_person_merges_it_on_github(ws):
    add(ws, 1)
    gh = FakeGitHub({1: {"files": [".github/workflows/ci.yml"]}})
    r, _ = make(ws, gh, FakeGit())
    r.run()
    assert "a person merges it on GitHub" in store.find(store.read(ws), url(1))["why"]


def test_no_mark_on_the_group_commit_means_no_group_run(ws):
    add(ws, 1, 2)
    gh = FakeGitHub({1: {}, 2: {}})
    gh.set_status = lambda *a, **k: False
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert calls == [] and states(ws) == {1: "out", 2: "out"}
    assert "mark was not set" in store.find(store.read(ws), url(1))["why"]


def test_owner_change_reads_workflows_and_code_owners():
    assert runner.owner_change({"files": [{"path": ".github/workflows/ci.yml"}]})
    assert runner.owner_change({"files": [{"path": ".github/CODEOWNERS"}]})
    assert runner.owner_change({"files": [{"path": "docs/CODEOWNERS"}]})
    assert runner.owner_change({"files": [{"path": ".github/workflows/README.md"}]})
    # ORCH-5187: the actions the workflows run are the code owner's too, every file in their folder
    assert runner.owner_change({"files": [{"path": ".github/actions/setup-uv/action.yml"}]})
    assert runner.owner_change({"files": [{"path": ".github/actions/setup-uv/run.sh"}]})
    assert not runner.owner_change({"files": [{"path": ".github/pytest/orch_aside.py"}]})
    assert runner.owner_change({})  # GitHub listed no files: a person merges it (fails closed)


def test_the_queue_leaves_every_code_owned_path_of_this_repo_to_the_owner():
    """ORCH-5187: a folder only .github/CODEOWNERS knows would fail in the queue on GitHub's refusal."""
    text = (Path(__file__).parents[3] / ".github" / "CODEOWNERS").read_text(encoding="utf-8")
    owned = [x.split()[0].lstrip("/") for x in text.splitlines() if x.strip() and not x.startswith("#")]
    assert ".github/actions/" in owned and ".github/workflows/" in owned
    for path in owned:
        assert runner.owner_change({"files": [{"path": path + "x" if path.endswith("/") else path}]}), path


def test_moving_a_workflow_or_queue_file_away_counts_its_old_path():
    """ORCH-3815: gh lists only the new path of a renamed file; the old one is a change too."""
    moved = {"path": "old/ci.yml", "changeType": "RENAMED", "previousPath": ".github/workflows/ci.yml"}
    assert runner.owner_change({"files": [moved]})
    away = {
        "path": "x/q.py",
        "changeType": "RENAMED",
        "previousPath": "workspace-addons/pull-requests/src/q.py",
    }
    assert not runner.owner_change({"files": [away]})
    inside = {"path": "src/b.py", "changeType": "RENAMED", "previousPath": "src/a.py"}
    assert not runner.owner_change({"files": [inside]})
    # a rename whose old path GitHub did not give: unknown, so a person merges it (fails closed)
    assert runner.owner_change({"files": [{"path": "src/b.py", "changeType": "RENAMED"}]})
    # a copy leaves its old file as it was: only the new path counts
    assert not runner.owner_change({"files": [{"path": "src/b.py", "changeType": "COPIED"}]})


def test_a_pull_request_that_moves_a_queue_file_away_runs_alone(ws):
    add(ws, 1, 2, 3)
    away = {
        "path": "attic/q.py",
        "changeType": "RENAMED",
        "previousPath": "workspace-addons/pull-requests/src/q.py",
    }
    gh = FakeGitHub({1: {"files": [away]}, 2: {}, 3: {}})
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1], [2, 3]] and set(states(ws).values()) == {"merged"}


def test_a_rename_without_its_old_path_runs_alone(ws):
    r, _ = make(ws, FakeGitHub({}), FakeGit())
    why = r.lone_reason({"files": [{"path": "src/b.py", "changeType": "RENAMED"}]}, False)
    assert "renames a file" in why
    assert r.lone_reason({"files": [{"path": "src/b.py", "changeType": "MODIFIED"}]}, False) == ""


def test_github_reads_the_old_path_of_a_renamed_file_only_when_one_was_renamed(monkeypatch):
    gh = GitHub.__new__(GitHub)
    ran = []
    view = (
        '{"headRefOid": "' + "a" * 40 + '", "files": [{"path": "old/ci.yml", "changeType": "RENAMED"},'
        ' {"path": "src/a.py", "changeType": "MODIFIED"}]}'
    )
    rest = '["old/ci.yml",".github/workflows/ci.yml"]\n'

    class Got:
        returncode = 0

        def __init__(self, out):
            self.stdout = out

    monkeypatch.setattr(gh, "_run", lambda *a, **k: ran.append(a) or Got(view if a[0] == "pr" else rest))
    v = gh.pr("https://github.com/acme/app/pull/5")
    assert v["files"][0]["previousPath"] == ".github/workflows/ci.yml" and "previousPath" not in v["files"][1]
    assert any("repos/acme/app/pulls/5/files?per_page=100" in a for a in ran)
    assert runner.owner_change(v)

    ran.clear()
    view = '{"headRefOid": "' + "a" * 40 + '", "files": [{"path": "src/a.py", "changeType": "MODIFIED"}]}'
    gh.pr("https://github.com/acme/app/pull/5")
    assert len(ran) == 1  # no rename: no second read


def test_old_paths_read_after_a_push_do_not_count(monkeypatch):
    """A push between the file list and the old-path read: the old paths belong to another head (fails closed)."""
    gh = GitHub.__new__(GitHub)
    view = '{"headRefOid": "' + "a" * 40 + '", "files": [{"path": "old/ci.yml", "changeType": "RENAMED"}]}'
    heads = iter([view, '{"headRefOid": "' + "b" * 40 + '"}'])

    class Got:
        returncode = 0

        def __init__(self, out):
            self.stdout = out

    monkeypatch.setattr(
        gh, "_run", lambda *a, **k: Got(next(heads) if a[0] == "pr" else '["old/ci.yml","docs/x.yml"]\n')
    )
    v = gh.pr("https://github.com/acme/app/pull/5")
    assert "previousPath" not in v["files"][0] and runner.owner_change(v)


def test_a_rename_github_does_not_explain_stays_unknown(monkeypatch):
    gh = GitHub.__new__(GitHub)
    view = '{"headRefOid": "' + "a" * 40 + '", "files": [{"path": "old/ci.yml", "changeType": "RENAMED"}]}'

    class Got:
        def __init__(self, code, out):
            self.returncode, self.stdout = code, out

    for code, out in ((1, ""), (0, '"ab"\n[1, 2]\nnot json\n')):
        monkeypatch.setattr(
            gh, "_run", lambda *a, c=code, o=out, **k: Got(0, view) if a[0] == "pr" else Got(c, o)
        )
        v = gh.pr("https://github.com/acme/app/pull/5")
        assert "previousPath" not in v["files"][0] and runner.owner_change(v)


def test_github_sets_and_reads_the_mark(monkeypatch):
    gh = GitHub.__new__(GitHub)
    ran = []

    class Got:
        returncode = 0
        stdout = '{"statuses": [{"context": "orch/merge-queue", "state": "success"}]}'

    monkeypatch.setattr(gh, "_run", lambda *a, **k: ran.append(a) or Got())
    assert gh.set_status("acme/app", "a" * 40, "Built by the orch merge queue", "https://x/pull/5")
    args = ran[0]
    assert "repos/acme/app/statuses/" + "a" * 40 in args and f"context={MARK}" in args
    assert "state=success" in args and "target_url=https://x/pull/5" in args
    assert gh.has_mark("acme/app", "a" * 40) is True


def test_a_proved_pull_request_of_a_done_ticket_still_gets_its_merge_card(ws, monkeypatch):
    """ORCH-1377 (#1491, #1941 on 21 Nov): the ticket was Done, the card was refused silently and the line said
    'a person merges it on GitHub'; the pull request had to be queued again. Now the ticket opens (Waiting)."""
    from orch import tickets

    made = []  # the card itself is the core's (test_merge_card.py); here: that it is asked on the open ticket
    monkeypatch.setattr(
        runner, "_make_card",
        lambda root, tid, key, u: made.append((tickets.load(root, tid)["status"], key, u)),
    )  # fmt: skip
    t = tickets.create(ws, "CI change", by="human:p")
    tickets.ref_add(ws, t["id"], url(1), "human:p")
    tickets.set_status(ws, t["id"], "done", "human:p")
    add(ws, 1, ticket=t["id"])
    gh = FakeGitHub({1: {"files": [".github/workflows/ci.yml"]}})
    r, _ = make(ws, gh, FakeGit(), ask=runner._ask_merge)
    r.run()
    after = tickets.load(ws, t["id"])
    key = str(after.get("key") or after["id"])
    assert after["status"] == "waiting" and made == [("waiting", key, url(1))]
    assert f"Merge card on {key}" in store.find(store.read(ws), url(1))["why"]
    assert any("Status done -> waiting" in h["text"] for h in after["history"])


def test_a_merge_card_that_cannot_be_made_says_why(ws):
    add(ws, 1, ticket="t_abc123")
    gh = FakeGitHub({1: {"files": [".github/workflows/ci.yml"]}})

    def ask(root, tid, u):
        raise RuntimeError("the ticket file is locked")

    lines = []
    r, _ = make(ws, gh, FakeGit(), ask=ask, log=lines.append)
    r.run()
    why = store.find(store.read(ws), url(1))["why"]
    assert "a person merges it on GitHub (no Merge card: the ticket file is locked)." in why
    assert any("Merge card for" in x for x in lines)


def test_an_older_loaded_core_still_gets_the_merge_card_through_the_installed_orch(ws, monkeypatch):
    """Issue 2576: a long running queue had an older orch.tickets loaded (no PRIORITIES): no Merge card."""
    from orch import tickets

    monkeypatch.delattr(tickets, "PRIORITIES")
    ran = []
    monkeypatch.setattr(runner, "_ask_installed", lambda root, argv: ran.append(argv))
    runner._make_card(ws, "t_abc123", "QE-1", url(1))
    assert ran and ran[0][:2] == ["ask", "t_abc123"] and "--merge" in ran[0] and url(1) in ran[0]


def test_every_argument_the_card_passes_is_one_ask_takes():
    """ORCH-2422: cli_review.ask_card and tickets.ask of one core fit each other (read from the source, so it
    holds wherever these tests run)."""
    import ast
    import inspect
    from pathlib import Path

    from orch import tickets

    src = Path(inspect.getfile(tickets)).with_name("cli_review.py").read_text(encoding="utf-8")
    calls = [
        n
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.Call) and n.args and ast.unparse(n.args[0]) == "tickets.ask"
    ]
    assert calls, "cli_review no longer calls tickets.ask through _guard: look at _make_card again"
    spec = inspect.getfullargspec(tickets.ask)
    takes = {*spec.args, *spec.kwonlyargs}
    for c in calls:
        assert {k.arg for k in c.keywords} <= takes


def test_a_core_loaded_half_old_half_new_still_gets_the_merge_card(ws, monkeypatch):
    """ORCH-2422 (28 Nov, PR 3453): the queue ran since before an update, so orch.tickets was the old one and
    cli_review, loaded on the first card, the new one: "ask() got an unexpected keyword argument 'if_wait'",
    no Merge card. The installed orch makes it instead."""
    import sys
    import types

    def old_ask(root, tid, text, options, recommended, by, *, action=None, card=None, shown=None):
        raise AssertionError("never reached: the call fails on its arguments")

    def ask_card(ns, root, tid, by):  # the new cli_review: one more argument than the old tickets.ask takes
        return old_ask(root, tid, "Merge?", [], None, by, if_wait=None)

    cli = types.SimpleNamespace(build_parser=lambda: types.SimpleNamespace(parse_args=lambda argv: argv))
    review = types.SimpleNamespace(ask_card=ask_card)
    monkeypatch.setitem(sys.modules, "orch.cli", cli)
    monkeypatch.setitem(sys.modules, "orch.cli_review", review)
    import orch

    monkeypatch.setattr(orch, "cli", cli, raising=False)
    monkeypatch.setattr(orch, "cli_review", review, raising=False)
    ran = []
    monkeypatch.setattr(runner, "_ask_installed", lambda root, argv: ran.append(argv))
    runner._make_card(ws, "t_abc123", "QE-1", url(1))
    assert ran and ran[0][:2] == ["ask", "t_abc123"] and "--merge" in ran[0] and url(1) in ran[0]
    # a card that was made in this process is not asked a second time
    ran.clear()
    monkeypatch.setattr(review, "ask_card", lambda *a: ({}, {}))
    runner._make_card(ws, "t_abc123", "QE-1", url(1))
    assert ran == []


def test_the_installed_orch_ask_refusing_says_what_to_do(ws, monkeypatch):
    import subprocess

    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 2, "", "No ticket t_x.\n")
    )
    with pytest.raises(Refused, match=r"orch ask said: No ticket t_x; make the Merge card by hand"):
        runner._ask_installed(ws, ["ask", "t_x"])


CI = {"files": [".github/workflows/ci.yml"]}


def test_a_lone_pull_request_takes_at_most_one_round_in_three_while_groups_wait(ws):
    """ORCH-1377: a lone one (CI change or Merge card) no longer stops every group behind it for its own run."""
    add(ws, 1, 2, 3, 4, 5, 6, 7)
    (ws / ".orch" / "config.toml").write_text(
        "[pull_requests]\nmax_group = 2\noverlap = false\n", encoding="utf-8"
    )
    gh = FakeGitHub({1: CI, 3: CI, 2: {}, 4: {}, 5: {}, 6: {}, 7: {}})
    r, calls = make(ws, gh, FakeGit())
    r.run()
    rounds = [gh.groups[c] for c in calls]
    assert rounds == [[1], [2, 4], [5, 6], [3], [7]]  # #1 due at the start, #3 waits two rounds for its turn
    assert all(len(g) == 1 for g in rounds if 1 in g or 3 in g)  # still checked alone on top of develop


def test_a_lone_pull_request_not_due_says_so_and_runs_when_nothing_else_waits(ws):
    add(ws, 1, 2)
    gh = FakeGitHub({1: CI, 2: CI})
    r, _ = make(ws, gh, FakeGit())
    r._since_lone = 0  # one ran just now
    batch = r.next_batch()
    assert [e["number"] for e in batch] == [1]  # nothing else can run: no empty round for a turn
    store.back_to_front(ws, [url(1)], "x")
    add(ws, 3)
    gh.prs[3] = {}
    assert [e["number"] for e in r.next_batch()] == [3]
    assert "waits for its turn" in store.find(store.read(ws), url(1))["why"]


def test_a_lone_fix_goes_first_whatever_the_turn(ws):
    add(ws, 2)
    store.add(ws, url(1), None, "agent:t", login="bot", first=True)
    gh = FakeGitHub({1: CI, 2: {}})
    r, _ = make(ws, gh, FakeGit())
    r._since_lone = 0
    assert [e["number"] for e in r.next_batch()] == [1]


QUEUE = {"files": ["workspace-addons/pull-requests/src/x.py"]}  # runs alone, and the queue merges it


def _two(ws):
    (ws / ".orch" / "config.toml").write_text(
        "[pull_requests]\nmax_group = 2\noverlap = false\n", encoding="utf-8"
    )


def _last_to_front(rows):
    row = rows.pop()
    at = next((i for i, x in enumerate(rows) if x.get("state") == "waiting"), len(rows))
    rows.insert(at, row)


def _keep_coming(ws, gh, r, first: int):
    """Every round two ordinary pull requests come back to the FRONT of the line (as the members of a group
    that was not merged do) and one new one is added at the end: there is always an ordinary one to take."""
    inner, n = r.waiter, [first]

    def waiter(u, before_merge=None, merge=True):
        if n[0] < first + 40:  # an end for the test
            for _ in range(2):
                gh.prs[n[0]] = {}
                add(ws, n[0])
                store.change(ws, _last_to_front)
                n[0] += 1
            gh.prs[n[0]] = {}
            add(ws, n[0])
            n[0] += 1
        return inner(u, before_merge, merge)

    r.waiter = waiter


def test_the_oldest_ready_lone_one_is_taken_within_three_rounds_while_ordinary_ones_keep_coming(ws):
    """ORCH-5215 (23 Dec): 21 lone pull requests waited about a day. Ordinary ones that came back to the front
    of the line took every round, also the one a lone one was due for. Now every third group is a lone one's,
    the oldest ready first, whatever stands ahead of it in line."""
    _two(ws)
    add(ws, 1, 2, 3, 4, 5, 6, 7, 8)
    lone = (3, 6, 7, 8)
    gh = FakeGitHub({n: (dict(QUEUE) if n in lone else {}) for n in range(1, 9)})
    r, calls = make(ws, gh, FakeGit())
    _keep_coming(ws, gh, r, 100)
    r.run()
    rounds = [gh.groups[c] for c in calls]
    turns = [i for i, g in enumerate(rounds) if g[0] in lone]
    assert [rounds[i] for i in turns] == [[3], [6], [7], [8]]  # the oldest first, each alone
    assert turns == [0, 3, 6, 9], rounds  # every third round, with ordinary ones ahead of it every time
    assert set(states(ws).values()) == {"merged"}


def test_a_lone_one_that_leaves_without_a_check_run_does_not_use_up_the_turn(ws):
    """ORCH-5215: #5708, #5711, #5712 and #5733 each took the lone turn and left in the same minute (a conflict
    with develop, no group, no checks); the next lone one then waited two more rounds, behind the next conflict."""
    _two(ws)
    add(ws, 1, 2, 3, 4, 5, 6, 7)
    gh = FakeGitHub({1: dict(QUEUE), 2: dict(QUEUE), 3: dict(QUEUE), 4: {}, 5: {}, 6: {}, 7: {}})
    r, calls = make(ws, gh, FakeGit(base_conflicts={1, 2}))
    r.run()
    assert [gh.groups[c] for c in calls] == [[3], [4, 5], [6, 7]]
    assert states(ws) == {1: "out", 2: "out", 3: "merged", 4: "merged", 5: "merged", 6: "merged", 7: "merged"}


def test_a_due_lone_one_goes_before_ordinary_ones_ahead_of_it_but_never_before_a_fix(ws):
    _two(ws)
    add(ws, 1, 2, 3, 4)
    gh = FakeGitHub({1: {}, 2: {}, 3: CI, 4: CI})
    r, _ = make(ws, gh, FakeGit())
    assert [e["number"] for e in r.next_batch()] == [3]  # due: #1 and #2 stay in line, untouched
    assert states(ws) == {1: "waiting", 2: "waiting", 3: "running", 4: "waiting"}
    assert store.find(store.read(ws), url(1))["why"] == "waiting in line"
    store.add(ws, url(5), None, "agent:t", login="bot", first=True)
    gh.prs[5] = {}
    assert [e["number"] for e in r.next_batch()] == [5, 1]  # a fix goes first whatever the turn


def test_a_lone_one_that_is_not_due_leaves_the_round_to_the_ordinary_ones_ahead_of_it(ws):
    _two(ws)
    add(ws, 1, 2, 3)
    gh = FakeGitHub({1: {}, 2: {}, 3: CI})
    r, _ = make(ws, gh, FakeGit())
    r._since_lone = 0
    assert [e["number"] for e in r.next_batch()] == [1, 2]


def test_looking_for_the_due_lone_one_costs_the_others_nothing(ws):
    """Entries read only to find the lone one whose turn it is keep their place and their tries: GitHub not
    showing one of them, or one that must leave, is dealt with in the round that would take it."""
    _two(ws)
    add(ws, 1, 2, 9, 5, 3)  # GitHub does not show #9
    gh = FakeGitHub({1: {}, 2: {}, 5: {"isDraft": True}, 3: CI})
    r, _ = make(ws, gh, FakeGit())
    assert [e["number"] for e in r.next_batch()] == [3]
    rows = {x["number"]: x for x in store.read(ws)}
    assert rows[9]["state"] == "waiting" and not rows[9].get("tries") and not rows[9].get("not_before")
    assert rows[5]["state"] == "waiting"


def test_a_done_ticket_that_does_not_link_the_pull_request_is_not_opened(ws, monkeypatch):
    """Only the ticket the pull request belongs to opens again; a wrong --ticket never reopens someone's work."""
    from orch import tickets

    monkeypatch.setattr(runner, "_make_card", lambda *a: None)
    t = tickets.create(ws, "Other work", by="human:p")
    tickets.set_status(ws, t["id"], "done", "human:p")
    add(ws, 1, ticket=t["id"])
    r, _ = make(ws, FakeGitHub({1: CI}), FakeGit(), ask=runner._ask_merge)
    r.run()
    assert tickets.load(ws, t["id"])["status"] == "done"
    assert "is Done and does not link" in store.find(store.read(ws), url(1))["why"]


def _said_merge(ws, n, head, answer="Merge", action="approve", by="human:severin"):
    """A ticket with the Merge card of pull request n, answered as given at commit head (ORCH-1118)."""
    from orch import tickets

    t = tickets.create(ws, "CI change", by="human:p")
    t = tickets.load(ws, t["id"])
    t["questions"] = [{
        "id": "q9", "text": "Merge the CI change?", "answer": answer, "answered_by": by,
        "decision": {"action": action}, "action": {"merge": url(n), "head": head},
        "card": {"kind": "link", "open": url(n), "ok_label": "Merge"},
    }]  # fmt: skip
    tickets.save(ws, t)
    return t["id"], str(t.get("key") or t["id"])


class SaidGitHub(FakeGitHub):
    """Also takes the queue's review and its merge of the pull request itself."""

    def __init__(self, prs, review_err="", merge_err=""):
        super().__init__(prs)
        self.review_err, self.merge_err, self.reviews, self.merged = review_err, merge_err, [], []

    def approve(self, u, head, body):
        self.reviews.append((u, head, body))
        return self.review_err

    def merge_pr(self, u, head):
        if self.merge_err:
            return self.merge_err
        self.merged.append((u, head))
        self.prs[int(u.rsplit("/", 1)[1])]["state"] = "MERGED"
        return ""


def test_the_persons_merge_on_their_own_workflow_change_is_approved_and_merged_by_the_queue(ws):
    """ORCH-1118 (#2829 q9): the owner wrote the pull request, so GitHub refused his own review and nobody could
    land it. Their Merge on the card at this commit lets the queue approve it with its login and merge it."""
    tid, key = _said_merge(ws, 1, f"{1:040d}")
    add(ws, 1, ticket=tid)
    asked = []
    gh = SaidGitHub({1: {"files": [".github/workflows/ci.yml"]}})
    r, calls = make(ws, gh, FakeGit(), ask=lambda *a: asked.append(a) or "X")
    r.run()
    assert members(gh, calls) == [[1]] and states(ws) == {1: "merged"} and not asked
    assert gh.merged == [(url(1), f"{1:040d}")]
    assert gh.reviews[0][:2] == (url(1), f"{1:040d}") and f"Merge card {key} q9" in gh.reviews[0][2]
    assert f"as the Merge on {key} q9 said" in store.find(store.read(ws), url(1))["why"]


def test_a_review_github_does_not_count_says_what_the_owner_changes(ws):
    tid, _ = _said_merge(ws, 1, f"{1:040d}")
    add(ws, 1, ticket=tid)
    gh = SaidGitHub(
        {1: {"files": [".github/workflows/ci.yml"]}}, merge_err="the base branch policy prohibits the merge"
    )
    r, _ = make(ws, gh, FakeGit())
    r.run()
    why = store.find(store.read(ws), url(1))["why"]
    assert states(ws) == {1: "out"} and gh.prs[1].get("state", "OPEN") == "OPEN"
    assert "base branch policy prohibits" in why and "code owner of these files in .github/CODEOWNERS" in why


# -- ORCH-3982: the failure paths of the queue's merge on a person's Merge card (runner.merge_said) ----------
def _said_run(ws, gh):
    tid, _ = _said_merge(ws, 1, f"{1:040d}")
    add(ws, 1, ticket=tid)
    asked = []
    r, _ = make(ws, gh, FakeGit(), ask=lambda *a: asked.append(a) or "X")
    r.run()
    return r, asked


def test_a_review_github_refuses_ends_out_and_never_tries_the_merge(ws):
    gh = SaidGitHub(
        {1: {"files": [".github/workflows/ci.yml"]}}, review_err="Can not approve this pull request"
    )
    _, asked = _said_run(ws, gh)
    why = store.find(store.read(ws), url(1))["why"]
    assert states(ws) == {1: "out"} and len(gh.reviews) == 1 and not gh.merged and not asked
    assert "GitHub did not take the queue's review (Can not approve" in why and "CODEOWNERS" in why
    assert gh.prs[1].get("state", "OPEN") == "OPEN"


def test_an_approved_pull_request_github_does_not_merge_ends_out_with_one_review(ws):
    """The queue's review stays on the head (GitHub has it); the entry ends out, the person merges, and the
    queue approves only once."""
    gh = SaidGitHub(
        {1: {"files": [".github/workflows/ci.yml"]}}, merge_err="Required status check is expected"
    )
    _, asked = _said_run(ws, gh)
    why = store.find(store.read(ws), url(1))["why"]
    assert states(ws) == {1: "out"} and len(gh.reviews) == 1 and not gh.merged and not asked
    assert "GitHub did not merge it (Required status check is expected)" in why


class MergedAnywayGitHub(SaidGitHub):
    """The merge call fails (a timeout, a 502), yet GitHub merged the pull request."""

    def merge_pr(self, u, head):
        self.prs[int(u.rsplit("/", 1)[1])]["state"] = "MERGED"
        return "HTTP 502: Bad Gateway"


def test_a_merge_that_failed_but_github_shows_merged_counts_as_merged(ws):
    gh = MergedAnywayGitHub({1: {"files": [".github/workflows/ci.yml"]}})
    _said_run(ws, gh)
    assert states(ws) == {1: "merged"} and len(gh.reviews) == 1
    assert "the merge queue merged it as bot" in store.find(store.read(ws), url(1))["why"]


def test_no_room_for_the_review_waits_again_uses_no_try_and_approves_only_once(ws):
    """No room in the write limit is no fault of the pull request (like NO_ROOM for a group): before ORCH-3982
    each refusal used a try and the third left it out of the queue. The review is written only once."""
    gh = SaidGitHub({1: {"files": [".github/workflows/ci.yml"]}})
    refused = []

    def take(kind, what):
        if what.endswith(" review") and len(refused) < runner.MAX_TRIES:
            refused.append(what)
            return False
        return True

    logs = []
    tid, _ = _said_merge(ws, 1, f"{1:040d}")
    add(ws, 1, ticket=tid)
    r, _ = make(ws, gh, FakeGit(), log=logs.append)
    r._take = take
    r.run()
    row = store.find(store.read(ws), url(1))
    assert len(refused) == runner.MAX_TRIES and row["state"] == "merged" and not row.get("tries")
    assert len(gh.reviews) == 1 and gh.merged == [(url(1), f"{1:040d}")]
    assert any("no room for the review" in line for line in logs)


@pytest.mark.parametrize(
    "head, action, by",
    [
        ("f" * 40, "approve", "human:severin"),
        (f"{1:040d}", "send_back", "human:severin"),
        (f"{1:040d}", "approve", "agent:x"),
    ],
)
def test_only_a_persons_merge_on_this_very_commit_lets_the_queue_merge_it(ws, head, action, by):
    tid, _ = _said_merge(ws, 1, head, action=action, by=by)
    add(ws, 1, ticket=tid)
    asked = []
    gh = SaidGitHub({1: {"files": [".github/workflows/ci.yml"]}})
    r, _ = make(ws, gh, FakeGit(), ask=lambda root, t, u: asked.append(u) or "ORCH-9")
    r.run()
    assert not gh.reviews and not gh.merged and asked == [url(1)]  # a new card for the person, as before


def _two_cards(ws, n, head, first, second):
    """One ticket with two answered Merge cards of pull request n at commit head: (decision, answered_at) each."""
    from orch import tickets

    t = tickets.load(ws, tickets.create(ws, "CI change", by="human:p")["id"])
    t["questions"] = [
        {
            "id": qid, "text": "Merge the CI change?", "answer": "x", "answered_by": "human:severin",
            "answered_at": at, "decision": {"action": action}, "action": {"merge": url(n), "head": head},
            "card": {"kind": "link", "open": url(n), "ok_label": "Merge"},
        }
        for qid, (action, at) in (("q9", first), ("q10", second))
    ]  # fmt: skip
    tickets.save(ws, t)
    return t["id"]


def test_a_later_send_back_on_the_same_pull_request_ends_an_earlier_merge(ws):
    """Security review of the 27 Nov train: the person said Merge, then sent the same commit back on a newer
    card. The queue's own review and merge must not go by the older answer."""
    tid = _two_cards(
        ws, 1, f"{1:040d}", ("approve", "2026-11-27T08:00:00Z"), ("send_back", "2026-11-27T09:00:00Z")
    )
    assert runner.approved_merges(ws) == {}
    add(ws, 1, ticket=tid)
    gh = SaidGitHub({1: {"files": [".github/workflows/ci.yml"]}})
    r, _ = make(ws, gh, FakeGit(), ask=lambda *a: "ORCH-9")
    r.run()
    assert not gh.reviews and not gh.merged and states(ws) == {1: "out"}


def test_a_merge_said_after_an_earlier_send_back_still_counts(ws):
    _two_cards(ws, 1, f"{1:040d}", ("send_back", "2026-11-27T08:00:00Z"), ("approve", "2026-11-27T09:00:00Z"))
    said = runner.approved_merges(ws)[runner.pr_key(url(1))]
    assert said["head"] == f"{1:040d}" and said["card"].endswith("q10")


def test_with_the_sandbox_on_a_merge_a_helper_wrote_merges_nothing(ws):
    """ORCH-6679: a limited helper writes ticket files; only an answer orch recorded lets the queue merge."""
    from orch import sandbox, startnote, tickets

    sandbox.set_value(ws, "sandbox.mode", "on", True)
    tid = _two_cards(
        ws, 1, f"{1:040d}", ("send_back", "2026-11-27T08:00:00Z"), ("approve", "2026-11-27T09:00:00Z")
    )
    assert runner.approved_merges(ws) == {}
    startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])  # what core does when it records them
    assert list(runner.approved_merges(ws)) == [runner.pr_key(url(1))]
    # a later "send back" a helper took out of the file does not bring the Merge back
    tid = _two_cards(
        ws, 2, f"{2:040d}", ("approve", "2026-11-27T08:00:00Z"), ("send_back", "2026-11-27T09:00:00Z")
    )
    t = tickets.load(ws, tid)
    startnote.answered(ws, tid, t["questions"])
    t["questions"].pop()
    tickets.save(ws, t)
    assert runner.pr_key(url(2)) not in runner.approved_merges(ws)
    other = _two_cards(
        ws, 3, f"{3:040d}", ("send_back", "2026-11-27T09:00:00Z"), ("dont", "2026-11-27T09:01:00Z")
    )
    startnote.answered(ws, other, tickets.load(ws, other)["questions"])
    tid = _two_cards(
        ws, 3, f"{3:040d}", ("send_back", "2026-11-27T07:00:00Z"), ("approve", "2026-11-27T08:00:00Z")
    )
    startnote.answered(ws, tid, tickets.load(ws, tid)["questions"])
    t = tickets.load(ws, other)
    tickets.save(ws, {**t, "general": True})  # out of every list
    assert runner.pr_key(url(3)) not in runner.approved_merges(ws)
    tickets.ticket_path(ws, other).unlink()
    assert runner.pr_key(url(3)) not in runner.approved_merges(ws)
    assert runner.pr_key(url(2)) not in runner.approved_merges(ws)


def test_the_checks_are_read_only_for_pull_requests_that_can_be_taken_now(ws):
    """ORCH-3828: base branch, count and "runs alone" are cheap and come before the read of the own checks."""
    add(ws, 1, 2, 3, 4)
    gh = FakeGitHub({1: {}, 2: CI, 3: {}, 4: {"base": "release"}})
    reads: list[str] = []
    real = gh.own_checks_failed
    gh.own_checks_failed = lambda u: reads.append(u) or real(u)
    (ws / ".orch" / "config.toml").write_text(
        '[pull_requests]\nbases = ["develop", "release"]\n', encoding="utf-8"
    )
    r, _ = make(ws, gh, FakeGit())
    r._since_lone = 0  # no lone one's turn: #2 is not looked for past the others
    batch = r.next_batch()
    assert [e["number"] for e in batch] == [1, 3]
    assert reads == [url(1), url(3)]  # #2 runs alone later, #4 goes to another base: no check read for them


def test_a_pull_request_behind_a_running_group_has_its_checks_not_read(ws):
    add(ws, 1)
    gh = FakeGitHub({1: CI})
    reads: list[str] = []
    gh.own_checks_failed = lambda u: reads.append(u) or False
    r, _ = make(ws, gh, FakeGit())
    lead = runner.Lead("acme/app", "develop", url(9), "c" * 40, threading.Event())
    assert r.next_batch(follow=lead) == [] and reads == []


# -- ORCH-6658: a full check for a pull request with an open Merge card -------------------------------------
def _carded(ws, monkeypatch, gh):
    from orch_pull_requests import cli

    tid, key = _said_merge(ws, 1, f"{1:040d}", answer=None, action=None, by=None)
    monkeypatch.chdir(ws)
    monkeypatch.setattr(cli, "_github", lambda: gh)
    monkeypatch.setattr(cli, "start_runner", lambda root: None)
    return cli, tid, key


def test_a_full_check_can_be_asked_for_with_an_open_card_and_it_never_merges(ws, monkeypatch, capsys):
    from orch import tickets

    gh = FakeGitHub({1: {}})  # no CI file: without its card the queue would merge it
    cli, tid, _ = _carded(ws, monkeypatch, gh)
    assert cli.main(["queue", "add", url(1), "--ticket", tid]) == 0
    assert "only checked there" in capsys.readouterr().out
    assert store.find(store.read(ws), url(1))["check_only"] is True

    t = tickets.load(ws, tid)
    t["questions"] = []  # the card goes away while the entry waits
    tickets.save(ws, t)
    checked = []
    monkeypatch.setattr(runner, "_card_checked", lambda root, u, head, log: checked.append((u, head)))
    r, calls = make(ws, gh, FakeGit(), ask=lambda *a: "ORCH-9")
    r.run()
    assert members(gh, calls) == [[1]] and states(ws) == {1: "out"}
    assert gh.prs[1].get("state", "OPEN") == "OPEN" and checked == [(url(1), f"{1:040d}")]

    assert cli.main(["queue", "add", url(1)]) == 0  # added again without a card: still only checked
    assert store.find(store.read(ws), url(1))["check_only"] is True


def test_a_full_check_is_refused_for_the_version_that_has_one_and_taken_for_a_new_one(
    ws, monkeypatch, capsys
):
    from orch import mergecards

    gh = FakeGitHub({1: {}})
    cli, tid, key = _carded(ws, monkeypatch, gh)
    assert cli.main(["queue", "add", url(1), "--ticket", tid]) == 0
    monkeypatch.setattr(runner, "_card_checked", lambda *a: None)
    r, _ = make(ws, gh, FakeGit())
    r.run()
    capsys.readouterr()
    assert cli.main(["queue", "add", url(1), "--ticket", tid]) == 2
    err = capsys.readouterr().err
    assert mergecards.ALREADY in err and f"Merge card on {key}" in err
    gh.prs[1]["head"] = "f" * 40  # new commits
    assert cli.main(["queue", "add", url(1), "--ticket", tid]) == 0


def test_the_queues_own_card_words_are_the_ones_a_renewal_takes_back(ws, monkeypatch):
    from orch import cli_review, mergecards

    def no_core(*a):
        raise TypeError("mixed modules")  # the installed `orch ask` gets the same words

    asked = []
    monkeypatch.setattr(cli_review, "ask_card", no_core)
    monkeypatch.setattr(runner, "_ask_installed", lambda root, argv: asked.append(argv[2]))
    runner._make_card(ws, "t_abc123", "ORCH-9", url(1))
    assert asked[0].endswith(mergecards.CLAIM)


def test_a_check_only_add_never_merges_without_a_card_also_in_a_round_that_runs(ws, monkeypatch):
    """The card can be answered before the add is in line (a renewal), or the mark set while a group runs."""
    from orch_pull_requests import cli

    gh = FakeGitHub({1: {}, 2: {}})
    monkeypatch.chdir(ws)
    monkeypatch.setattr(cli, "_github", lambda: gh)
    monkeypatch.setattr(cli, "start_runner", lambda root: None)
    assert cli.main(["queue", "add", url(1), "--check-only"]) == 0  # no card at all
    r, _ = make(ws, gh, FakeGit(), ask=lambda *a: "ORCH-9")
    r.run()
    assert states(ws) == {1: "out"} and gh.prs[1].get("state", "OPEN") == "OPEN"

    add(ws, 2)
    wait = r.waiter

    def marked_meanwhile(u, *a, **kw):
        store.add(ws, url(2), None, "agent:t", check_only=True)
        return wait(u, *a, **kw)

    r.waiter = marked_meanwhile
    r.run()  # not merged by the round that took it as an ordinary one: back in line for a check-only round
    assert gh.prs[2].get("state", "OPEN") == "OPEN" and states(ws)[2] == "out"
    assert "checked green in its own queue group" in store.find(store.read(ws), url(2))["why"]
