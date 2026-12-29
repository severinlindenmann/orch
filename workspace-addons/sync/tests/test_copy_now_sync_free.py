"""ORCH-5394: the encrypted copy never counts as use of sync, also while "Copy now" waits for the loop."""

import inspect
import os
import re

import pytest
from orch import history, tickets

from orch_sync import safecopy


@pytest.fixture
def work(tmp_path):
    root = tmp_path / "ws"
    (root / ".orch").mkdir(parents=True)
    place = tmp_path / "Cloud"
    place.mkdir()
    history._ENABLED.clear()
    yield root, place
    history._ENABLED.clear()


def _lines(root, tid):
    return [(h["by"], h["text"]) for h in history.shown_ticket(root, tickets.load(root, tid))["history"]]


def test_copy_now_keeps_the_workspace_sync_free(work):
    root, place = work
    t = tickets.create(root, "Buy bread", "human:pat")
    tickets.log(root, t["id"], "Two loaves", "human:pat")
    safecopy.turn_on(root, str(place))
    before = _lines(root, t["id"])
    assert history.sync_enabled(root) is False
    assert history.status_here(root, tickets.load(root, t["id"])) is True

    safecopy.ask_now(root)  # the page's button (orch sync act copy-now)
    assert safecopy.asked(root)
    assert history.sync_enabled(root) is False  # a program that asks while the flag waits
    assert _lines(root, t["id"]) == before  # the person's lines keep the person's name

    safecopy.run(root)  # the loop makes the copy and takes the flag away
    assert history.sync_enabled(root) is False  # the same program, afterwards
    assert history.status_here(root, tickets.load(root, t["id"])) is True
    assert _lines(root, t["id"]) == before
    history._ENABLED.clear()  # a program started afterwards
    assert history.sync_enabled(root) is False


def test_every_file_the_copy_keeps_in_run_sync_is_known_as_no_use_of_sync(work):
    """A new file of the encrypted copy in .orch/run/sync must be added to history.SYNC_CHOICE_ONLY: any
    other name there makes the whole workspace read as synced."""
    named = {
        value.removeprefix("run/sync/")
        for value in vars(safecopy).values()
        if isinstance(value, str) and value.startswith("run/sync/")
    }
    assert {"copy.json", "copy-asked"} <= named  # the scan itself still finds them
    assert named <= history.SYNC_CHOICE_ONLY, sorted(named - history.SYNC_CHOICE_ONLY)
    # every path under run/sync in the module is one of those named constants, none is built in place
    in_source = set(re.findall(r"run/sync/([\w.\-]+)", inspect.getsource(safecopy)))
    assert in_source <= named, sorted(in_source - named)

    # and what a real copy leaves there, with the Copy now flag set at each point
    root, place = work
    tickets.create(root, "Buy bread", "human:pat")
    safecopy.turn_on(root, str(place))
    safecopy.ask_now(root)
    seen = set(os.listdir(root / ".orch" / "run" / "sync"))
    safecopy.run(root)
    safecopy.ask_now(root)
    seen |= set(os.listdir(root / ".orch" / "run" / "sync"))
    assert "copy-asked" in seen
    assert seen <= history.SYNC_CHOICE_ONLY, sorted(seen - history.SYNC_CHOICE_ONLY)
