"""ORCH-2772: `ticket status` and `ticket list --status` take the shown names (Working, Backlog), any case."""

import argparse
import json

import pytest

from orch import tickets


@pytest.mark.parametrize(
    "word",
    [
        "Working",
        "working",
        "WORKING",
        "Backlog",
        "backlog",
        "Ready",
        "To do",
        "to do",
        "Waiting",
        "Review",
        "Done",
        "Dropped",
    ],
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


def test_a_ready_ticket_says_to_do_in_list_and_show(proj, run, new_ticket):
    """ORCH-3407: the dashboard and the history say To do, so the terminal does too; --status ready stays."""
    tid = new_ticket("First one")
    code, _, err = run("ticket", "status", tid, "ready", "--by", "human:tester")
    assert code == 0, err
    code, out, err = run("ticket", "list", "--status", "ready")
    assert code == 0, err
    assert "To do" in out and "Ready" not in out
    code, out, err = run("ticket", "show", tid)
    assert code == 0, err
    assert "Status: To do" in out and "Status: Ready" not in out
