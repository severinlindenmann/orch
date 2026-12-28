"""A repeated refusal report says which commands were refused, in orch's own words only (ORCH-6114)."""

import argparse
import json
import os
from datetime import UTC, datetime

import pytest

from orch import addons, cli, refusals, tickets
from orch.errors import Refused


@pytest.fixture
def home(proj):
    addons.home().mkdir(parents=True, exist_ok=True)
    return addons.home() / refusals.FILE


def _rows(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_a_refused_command_keeps_its_shape_and_nothing_private(run, new_ticket, home, monkeypatch):
    monkeypatch.setenv("ORCH_AGENT", "claude")
    tid = new_ticket()
    run("check", "add", tid, "Fix the page")
    run("wait", tid, "--on", "pr:https://example.com/anna-keller/pull/7")
    run("ticket", "summary", tid, "Anna Keller " * 30)
    run("check", "done", tid, "c1", "--file=private/divorce.pdf", "--json")
    assert [r["typed"] for r in _rows(home)] == [
        "orch wait … --on pr:…",
        "orch ticket summary …",
        "orch check done … --file --json",
    ]


def test_every_option_of_the_program_is_no_secret_in_a_shape(proj):
    parser = cli.build_parser(True, None, frozenset(), command=None)
    lines, todo = [], [(parser, [])]
    while todo:
        node, words = todo.pop()
        for a in node._actions:
            if isinstance(a, argparse._SubParsersAction):
                todo += [(p, [*words, name]) for name, p in a.choices.items()]
            else:
                head = [*words, *a.option_strings[:1]]
                for value in a.choices or ["hunter2Xy77Qq"]:
                    lines.append(refusals.shape(parser, [*head, str(value), "hunter2Xy77Qq"]))
    assert lines and not any("hunter2" in x for x in lines)
    tickets.no_secret(proj, {"more": "\\n".join(lines)}, "report")


def test_a_repeated_refusal_names_its_commands(home):
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = [
        {"at": now, "ws": "w", "cmd": "ask", "text": "Often.", "ticket": f"t{i % 3}", "typed": typed}
        for i, typed in enumerate(["orch wait … --on pr:…"] * 4 + ["orch ask …"] * 2)
    ]
    home.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    said = refusals.typed_said(refusals.due())
    # the last time too: the logs in the report may start after it (#6821)
    assert said == (
        f"Refused commands for: Often.\n4x orch wait … --on pr:… (last {now})\n2x orch ask … (last {now})"
    )
    assert refusals.typed_said([{"text": "Old.", "typed": []}]) is None


# --- an add-on's refusals (#6821) ------------------------------------
GUARD = "A helper stops only the services of its own ticket. Ask the person."


def _program(argv, *, hands=True):
    """What an add-on's own program does with a refusal; the core runs it as `orch services <argv>`."""
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    sub.add_parser("stop").add_argument("id", nargs="?")
    try:
        raise Refused(GUARD)
    except Refused as e:
        if hands:
            refusals.hand(e, parser, argv)
    return 2


@pytest.fixture
def services_on(monkeypatch):
    monkeypatch.setattr(cli.addons, "active", lambda root: {"services": {}})
    monkeypatch.setenv("ORCH_ADDON", "services")  # addons._child_env sets it for the real process
    monkeypatch.delenv(refusals.HAND, raising=False)


def test_a_refusal_an_addon_hands_over_has_its_words_and_its_subcommand(run, home, services_on, monkeypatch):
    seen = []

    def dispatch(root, name, argv):
        seen.append(os.environ[refusals.HAND])
        return _program(argv)

    monkeypatch.setattr(cli.addons, "dispatch", dispatch)
    assert run("services", "stop", "anna-keller-backup")[0] == 2
    (row,) = _rows(home)
    assert (row["cmd"], row["text"], row["typed"]) == ("services stop", GUARD, "orch services stop …")
    assert not os.path.exists(seen[0]) and refusals.HAND not in os.environ


def test_an_addon_that_hands_nothing_over_still_counts(run, home, services_on, monkeypatch):
    monkeypatch.setattr(cli.addons, "dispatch", lambda root, name, argv: _program(argv, hands=False))
    assert run("services", "stop", "x")[0] == 2
    assert [(r["cmd"], r["text"]) for r in _rows(home)] == [("services", None)]


def test_an_addon_from_elsewhere_is_never_asked_for_its_words(monkeypatch):
    monkeypatch.delenv(refusals.HAND, raising=False)
    with refusals.handed("annas-own-addon") as said:
        assert refusals.HAND not in os.environ and said() == {}
        _program(["stop"])  # nobody asked: nothing happens
        assert said() == {}


def test_a_refusal_before_the_addon_runs_names_the_subcommand(run, home, services_on, monkeypatch):
    def guard(root, name, argv):
        raise Refused(GUARD)

    monkeypatch.setattr(cli.addons, "dispatch", guard)
    monkeypatch.setattr(cli.addons, "discover", lambda: {"services": {"read_commands": ["log"], "acts": {}}})
    run("services", "--dir", "/Users/anna", "stop", "anna-keller-backup")
    run("services", "log", "anna-keller-backup")
    run("services", "anna-keller-backup")
    assert [(r["cmd"], r["typed"]) for r in _rows(home)] == [
        ("services stop", "orch services stop …"),
        ("services log", "orch services log …"),
        ("services", "orch services …"),
    ]


def test_a_repeated_addon_refusal_is_reported_with_its_subcommand(run, home, services_on, monkeypatch):
    monkeypatch.setattr(cli.addons, "dispatch", lambda root, name, argv: _program(argv))
    for n in range(6):
        monkeypatch.setenv("ORCH_TICKET", f"t_{n % 3}")
        run("services", "stop", "x")
    (row,) = refusals.due()
    assert row["text"] == GUARD and row["commands"] == ["services stop"]
    assert "6x orch services stop … (last 20" in refusals.typed_said([row])
