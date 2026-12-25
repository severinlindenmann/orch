"""A repeated refusal report says which commands were refused, in orch's own words only (ORCH-6114)."""

import argparse
import json
from datetime import UTC, datetime

import pytest

from orch import addons, cli, refusals, tickets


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
    assert said == "Refused commands for: Often.\n4x orch wait … --on pr:…\n2x orch ask …"
    assert refusals.typed_said([{"text": "Old.", "typed": []}]) is None
