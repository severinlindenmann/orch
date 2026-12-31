"""ORCH-6751: Leave deleted with a second computer on the same backup: the ticket never comes apart from its files."""

import pytest
from test_step import TICKET, at, save, success, tracked
from test_two_machines import both, edit, load, machines, run  # noqa: F401 - fixture

from orch_sync import cli, pause, repo

FOLDER = "tickets/t_abc123/artifacts/"


@pytest.fixture
def left(machines):  # noqa: F811
    """A and B have the ticket with its files; on A it is left deleted. Not sent to B yet."""

    def make(files=("a.txt",)):
        a, b, _bare = both(machines)
        for name in files:
            save(a, FOLDER + name, f"text of {name}".encode())
        success(a)
        success(b)
        success(a)
        repo.safe(a, TICKET).unlink()
        success(a)
        assert cli.main(["--dir", str(a), "act", "leave-deleted", "--json", "--", "t_abc123"]) == 0
        return a, b

    return make


def files(root):
    return {p.name for p in (root / ".orch" / FOLDER).glob("*")}


@pytest.mark.parametrize("keep", ["mine", "theirs"])
@pytest.mark.parametrize("names", [("a.txt",), ("a.txt", "b.txt", "c.txt")])
def test_the_other_computer_keeps_the_ticket_with_its_files(left, names, keep):
    a, b = left(names)
    success(a)
    asked = run(b)["paused"]["files"]
    assert TICKET in asked
    for path in sorted(
        asked, key=lambda p: p != TICKET
    ):  # more than one file: each of them is asked about too
        pause.resolve(b, path, keep)
    success(b)
    assert repo.safe(b, TICKET).exists() and files(b) == set(names)
    success(a)
    assert repo.safe(a, TICKET).exists() and files(a) == set(names)  # it came back whole


def test_a_ticket_edited_on_the_other_computer_comes_back_whole(left):
    a, b = left()
    edit(b, title="from B", updated_at=at(13))
    success(b)
    success(a)
    assert load(a)["title"] == "from B" and files(a) == {"a.txt"}
    success(b)
    assert load(b)["title"] == "from B" and files(b) == {"a.txt"}


def test_a_new_file_on_the_other_computer_brings_its_ticket_back(left):
    a, b = left()
    save(b, FOLDER + "new.txt", b"made on B")
    success(b)
    success(a)
    assert load(a)["id"] == "t_abc123" and files(a) == files(b) == {"a.txt", "new.txt"}
    success(b)
    assert files(b) == {"a.txt", "new.txt"}


def test_one_file_removed_on_the_other_computer_stays_removed(left):
    a, b = left(("a.txt", "b.txt"))
    repo.safe(b, FOLDER + "b.txt").unlink()
    edit(b, title="from B", updated_at=at(13))
    success(b)
    success(a)
    assert files(a) == {"a.txt"} and FOLDER + "b.txt" not in tracked(a)
