"""Bugs found by reading the add-on, third round. Each test fails on develop without its fix."""

from __future__ import annotations

from test_queue import FakeGit, FakeGitHub, make, url

from orch_pull_requests import blame, store


def _bases(ws, *names: str) -> None:
    listed = ", ".join(f'"{n}"' for n in names)
    (ws / ".orch" / "config.toml").write_text(f"[pull_requests]\nbases = [{listed}]\n", encoding="utf-8")


def test_a_release_fix_runs_alone_also_when_another_base_stands_first_in_the_file(ws):
    """runner.next_batch read the repository and the base "seen at add time" from the first entry in the file,
    then sorted the fixes to the front. With an entry into develop first in the file and a fix for a release
    into another base, the fix's base differed from that guess, so the group size was set back to max_group and
    the next pull request into the same base rode along with the fix (ORCH-552: a release fix is checked alone)."""
    _bases(ws, "develop", "release")
    store.add(ws, url(1), None, "agent:t", login="bot", base="develop")
    store.add(ws, url(2), None, "agent:t", login="bot", base="release", fix_release=33)
    store.add(ws, url(3), None, "agent:t", login="bot", base="release")
    gh = FakeGitHub({1: {}, 2: {"base": "release"}, 3: {"base": "release"}})
    r, _ = make(ws, gh, FakeGit())
    assert r.sign_in()
    assert [e["number"] for e in r.next_batch()] == [2]


def test_a_fix_of_another_repository_is_not_held_behind_the_first_entrys_repository(ws):
    """The same early read: entries put back to the front stand before a --first fix in the file. When they are
    of another repository, the fix (sorted first) was skipped every round until that repository's line was empty."""
    other = "https://github.com/acme/site/pull/2"
    store.add(ws, url(1), None, "agent:t", login="bot", base="develop")
    store.add(ws, other, None, "agent:t", login="bot", base="develop", first=True)
    store.set_state(ws, url(1), store.RUNNING, "in the group being checked")
    store.back_to_front(ws, [url(1)], "waits again")  # before the fix in the file, as after any retry
    assert [r["number"] for r in store.waiting(ws)] == [1, 2]
    gh = FakeGitHub({1: {}, 2: {}})
    r, _ = make(ws, gh, FakeGit())
    assert r.sign_in()
    assert [e["url"] for e in r.next_batch()] == [other]


def test_an_import_with_as_counts_as_an_import():
    """blame.imports split each name at " as ", but its pattern never matched a line with "as": a failing test
    that says `import orch.reads as reads` named no module, so the member that changed reads.py was no suspect."""
    assert blame.imports("import orch.reads as reads\n") == ["orch/reads"]
    assert blame.imports("import json, orch.tickets as t  # the core\n") == ["json", "orch/tickets"]
    src = {"tests/test_views.py": "import orch.reads as reads\n\ndef test_x():\n    assert reads.one()\n"}
    members = [
        ("a", ["workspace/src/orch/reads.py"]),
        ("b", ["workspace-addons/dashboard/src/orch_dashboard/views.py"]),
    ]
    assert blame.suspects(["addons / dashboard"], members, ["test_views.py"], src) == ["a"]
