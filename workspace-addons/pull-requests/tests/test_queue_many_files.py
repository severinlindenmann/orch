"""ORCH-6186: gh lists at most 100 files of a pull request. The queue reads the whole list of a larger one and asks a
person only when CI or the code owners file is really in it, or when the list could not be read whole."""

from __future__ import annotations

import json

import pytest
from test_queue import FakeGit, FakeGitHub, make, states, url
from test_queue_alone import add, members

from orch_pull_requests import runner
from orch_pull_requests.github import FILES_MOST, GitHub

HEAD = "a" * 40
PR = "https://github.com/acme/app/pull/5"
CI = ".github/workflows/ci.yml"


def plain(n: int) -> list[list]:
    return [[f"src/f{i}.py", "modified", None] for i in range(n)]


def with_row(n: int, at: int, row: list) -> list[list]:
    rows = plain(n)
    rows[at - 1] = row
    return rows


class Got:
    def __init__(self, code=0, out=""):
        self.returncode, self.stdout, self.stderr = code, out, ""


class Gh:
    """gh for one pull request: `rows` is GitHub's whole list [path, status, old path]; the view shows 100 of it."""

    def __init__(self, rows, count=None, listed=None, code=0, later=None, base="develop", moved=None):
        self.rows, self.count = rows, len(rows) if count is None else count
        self.listed = rows if listed is None else listed  # what the paginated read gives
        self.code, self.head, self.later, self.base = code, HEAD, later, base
        self.moved = moved  # the base branch it is pointed at while the list is read
        self.reads = 0

    def __call__(self, *a, **k):
        if a[0] == "api":
            assert "--paginate" in a and "/files?per_page=100" in a[2]
            self.reads += 1
            return Got(self.code, "".join(json.dumps(r) + "\n" for r in self.listed))
        if a[-1] == "headRefOid,baseRefName,changedFiles":
            now = {"headRefOid": self.later or self.head, "baseRefName": self.moved or self.base}
            return Got(0, json.dumps({**now, "changedFiles": self.count}))
        kind = {"renamed": "RENAMED"}
        files = [{"path": p, "changeType": kind.get(s, "MODIFIED")} for p, s, _ in self.rows[:100]]
        v = {"headRefOid": self.head, "baseRefName": self.base, "files": files, "changedFiles": self.count}
        return Got(0, json.dumps(v))


def github(fake) -> GitHub:
    gh = GitHub.__new__(GitHub)
    gh._run = fake
    return gh


def asks(fake) -> bool:
    return runner.owner_change(github(fake).pr(PR))


def test_149_files_without_ci_need_no_person(ws):
    v = github(Gh(plain(149))).pr(PR)
    assert len(v["files"]) == 149 and not runner.owner_change(v)
    r, _ = make(ws, FakeGitHub({}), FakeGit())
    assert r.lone_reason(v, False) == ""


@pytest.mark.parametrize(
    "row",
    [
        [CI, "modified", None],
        [CI, "removed", None],
        [".github/CODEOWNERS", "added", None],
        [".github/actions/setup/action.yml", "modified", None],
        ["tools/scan/action.yml", "modified", None],
        ["old/ci.yml", "renamed", CI],
        ["old/owners", "renamed", "docs/CODEOWNERS"],
        ["old/action.txt", "renamed", ".github/actions/setup/action.yml"],
        ["src/b.py", "renamed", None],  # GitHub did not say its old name
    ],
)
def test_ci_or_an_owner_file_as_number_120_asks_a_person(row):
    assert asks(Gh(with_row(149, 120, row)))


def test_a_plain_rename_as_number_120_asks_nobody():
    assert not asks(Gh(with_row(149, 120, ["src/b.py", "renamed", "src/a.py"])))


@pytest.mark.parametrize(
    "fake",
    [
        Gh(plain(149), code=1),  # GitHub gave no answer (gh prints the pages it had)
        Gh(plain(149), listed=plain(100)),  # cut off
        Gh(plain(149), listed=[*plain(148), ["src/f0.py", "modified", None]]),  # one twice, so one is missing
        Gh(plain(149), listed=[*plain(148), ["src/x.py"]]),  # a row that is no file
        Gh(plain(149), listed=[*plain(148), [None, "modified", None]]),
        Gh(plain(149), later="b" * 40),  # a push between the two reads: the list is of another commit
        Gh(plain(149), moved="main"),  # pointed at another base branch in between
        Gh(plain(149), listed=[["other/" + p, s, o] for p, s, o in plain(149)]),  # not the files gh showed
        Gh(plain(100), count="100"),  # GitHub did not say how many there are
    ],
)
def test_a_list_not_read_whole_asks_a_person(ws, fake):
    v = github(fake).pr(PR)
    assert runner.owner_change(v)
    r, _ = make(ws, FakeGitHub({}), FakeGit())
    assert "too many files" in r.lone_reason(v, False)


def test_more_files_than_github_lists_asks_a_person_without_reading_them():
    fake = Gh(plain(100), count=FILES_MOST, listed=plain(FILES_MOST))
    assert asks(fake) and fake.reads == 0


def test_the_whole_list_is_read_once_per_head():
    fake = Gh(plain(149))
    gh = github(fake)
    for _ in range(3):
        assert not runner.owner_change(gh.pr(PR))
    assert fake.reads == 1
    fake.head, fake.rows = "b" * 40, with_row(149, 120, [CI, "modified", None])
    fake.listed = fake.rows
    assert runner.owner_change(gh.pr(PR)) and fake.reads == 2
    fake.base = "main"  # another base branch: another list
    gh.pr(PR)
    assert fake.reads == 3


def test_a_failed_read_is_not_kept():
    fake = Gh(plain(149), code=1)
    gh = github(fake)
    assert runner.owner_change(gh.pr(PR))
    fake.code = 0
    assert not runner.owner_change(gh.pr(PR))


def test_a_small_pull_request_costs_no_second_read():
    fake = Gh(plain(99))
    assert not asks(fake) and fake.reads == 0


class ManyGitHub(FakeGitHub):
    """The queue's fake GitHub, with the real reading of #1's file list."""

    def __init__(self, rows, **more):
        super().__init__({1: {}, 2: {}})
        self.many = Gh(rows, **more)
        self.many.head = f"{1:040d}"
        self.real = github(self.many)

    def pr(self, u):
        v = super().pr(u)
        return {**v, **self.real.pr(u)} if u == url(1) else v


def test_the_queue_merges_149_files_without_ci_by_itself(ws):
    add(ws, 1, 2)
    gh = ManyGitHub(plain(149))
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1, 2]] and states(ws) == {1: "merged", 2: "merged"}
    assert gh.many.reads == 1


@pytest.mark.parametrize(
    ("rows", "more"),
    [
        (with_row(149, 120, [CI, "modified", None]), {}),
        (plain(149), {"code": 1}),
        (plain(149), {"listed": plain(100)}),
    ],
)
def test_the_queue_leaves_the_others_to_a_person(ws, rows, more):
    add(ws, 1, 2)
    gh = ManyGitHub(rows, **more)
    r, calls = make(ws, gh, FakeGit())
    r.run()
    assert members(gh, calls) == [[1], [2]] and states(ws) == {1: "out", 2: "merged"}
    assert gh.prs[1].get("state", "OPEN") == "OPEN"
