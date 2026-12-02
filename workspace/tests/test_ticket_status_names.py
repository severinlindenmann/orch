"""ORCH-2772: `orch ticket status` and `ticket list --status` take the names the ticket shows (Working, Backlog), any case."""

import argparse
import json

import pytest

from orch import tickets


@pytest.mark.parametrize(
    "word",
    ["Working", "working", "WORKING", "Backlog", "backlog", "Ready", "Waiting", "Review", "Done", "Dropped"],
)
def test_status_accepts_shown_names(proj, run, new_ticket, word):
    tid = new_ticket("A")
    code, out, err = run("ticket", "status", tid, word, "--by", "human:tester", "--json")
    assert code == 0, err
    t = json.loads((proj / ".orch" / "tickets" / f"{tid}.json").read_text(encoding="utf-8"))
    assert t["status"] == tickets.status_name(word)


def test_every_shown_name_maps_back_and_old_words_work(proj, run, new_ticket):
    for internal, shown in tickets.STATUS_WORDS.items():
        assert tickets.status_name(shown) == internal
        assert tickets.status_name(shown.upper()) == internal
        assert tickets.status_name(internal) == internal
    tid = new_ticket("B")
    code, _, err = run("ticket", "status", tid, "active", "--by", "human:tester")
    assert code == 0, err
    code, out, _ = run("ticket", "list", "--status", "Working", "--json")
    assert code == 0 and tid in out


def test_unknown_status_still_refused(proj, run, new_ticket):
    tid = new_ticket("C")
    with pytest.raises((SystemExit, argparse.ArgumentError)):
        run("ticket", "status", tid, "nonsense", "--by", "human:tester")
