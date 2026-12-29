"""ORCH-5834: what another computer removes is counted over a day, so a few files per pass do not go past the
question "Many files were removed"."""

import pytest
from test_step import at, save
from test_two_machines import both, machines  # noqa: F401 - a fixture

from orch_sync import pause, removals, repo, step

FOLDER = "tickets/t_abc123/artifacts"
FILES = [f"{FOLDER}/f{i:02}.txt" for i in range(40)]


def go(root, hour=12):
    return step.run_once(root, "test", now=at(hour))


def fine(root, hour=12):
    state = go(root, hour)
    assert state["last_error"] is None and not state.get("paused"), state
    return state


@pytest.fixture
def full(machines):  # noqa: F811
    a, b, _ = both(machines)
    for p in FILES:
        save(a, p, b"shared")
    fine(a)
    fine(b)
    return a, b


def remove(a, b, files, hour=12):
    for p in files:
        (a / ".orch" / p).unlink()
    fine(a, hour)
    return go(b, hour)


def test_a_few_files_per_pass_ask_above_the_limit_of_a_day(full):
    a, b = full
    assert not remove(a, b, FILES[:3])["paused"]
    assert not remove(a, b, FILES[3:5], 13)["paused"]
    state = remove(a, b, FILES[5:7], 14)
    assert state["paused"]["reason"] == "Many files were removed (2, and 5 more in the last day). Apply?"
    assert set(FILES[5:7]) <= set(state["paused"]["files"])
    assert all(repo.safe(b, p).exists() for p in FILES[5:])
    # Delete them: these go, and the person has looked, so the count starts again
    assert not pause.delete_them(b, FILES[5], now=at(14)).get("paused")
    assert not any(repo.safe(b, p).exists() for p in FILES[:7])
    fine(a, 14)
    assert not remove(a, b, FILES[7:10], 15)["paused"]


def test_a_day_later_the_count_starts_again(full):
    a, b = full
    assert not remove(a, b, FILES[:4])["paused"]
    assert not remove(a, b, FILES[4:8], 37)["paused"]


def test_removals_made_here_do_not_count(full):
    a, b = full
    for files in (FILES[:3], FILES[3:5]):  # two passes of the person's own clean-up
        for p in files:
            (b / ".orch" / p).unlink()
        fine(b)
    fine(a)
    assert removals.recent(b, at(12), {}) == []
    assert not remove(a, b, FILES[5:9])["paused"]


def test_a_file_that_came_back_does_not_count(full):
    a, b = full
    assert not remove(a, b, FILES[:5])["paused"]
    for p in FILES[:5]:
        save(a, p, b"shared")
    fine(a)
    fine(b)
    assert not remove(a, b, FILES[5:8])["paused"]


@pytest.mark.parametrize("junk", [b"{", b"[]", b'{"rows": 3}', b'{"rows": [[1], null, ["x", 2, 3]]}'])
def test_a_broken_count_never_stops_sync(full, junk):
    a, b = full
    save(b, removals.FILE, junk)
    assert not remove(a, b, FILES[:3])["paused"]
    assert len(removals.recent(b, at(12), {})) == 3
