"""ORCH-4334: Monitor writes rule changes to the one rules log and answers `rules now` / `rules past`."""

import json

import pytest

from orch_monitor import cli, rulelines, store

from .test_cli import ADD, person, run  # noqa: F401  (the fixtures)


def _rows(root, did=False):
    from orch import rulelog

    return rulelog.read(root, area="computer", did=did)


def test_a_rule_added_and_switched_by_a_person_are_rows(capsys, person):  # noqa: F811
    root, _ = person
    capsys.readouterr()  # the fixtures' own output
    rc, out, _ = run(capsys, *ADD, "--by", "human:Anna", "--title", "Simulators at most 2")
    assert rc == 0
    rid = json.loads(out)["id"]
    assert run(capsys, "act", "off", "--by", "human:Anna", "--json", "--", rid)[0] == 0  # the dashboard's click
    rows = _rows(root)
    assert [r["what"] for r in rows][:2] == [
        "Rule \u201cSimulators at most 2\u201d turned off",
        "Rule \u201cSimulators at most 2\u201d added",
    ]
    assert all(r["by"] == "human:Anna" and r["kind"] == "change" for r in rows)


def test_a_removed_rule_keeps_its_name(capsys, person):  # noqa: F811
    root, _ = person
    capsys.readouterr()  # the fixtures' own output
    rid = json.loads(run(capsys, *ADD, "--by", "human:Anna", "--title", "Simulators at most 2")[1])["id"]
    assert run(capsys, "rule", "remove", rid, "--by", "human:Anna")[0] == 0
    assert _rows(root)[0]["what"] == "Rule \u201cSimulators at most 2\u201d removed"


def test_a_computer_added_is_not_a_rule_change(ws):
    root, _ = ws
    store.audit(root, {"do": "added", "computer": "box", "reach": "ssh", "by": "human:Anna"})
    assert _rows(root) == []


def test_loop_rows_are_one_did_line_per_rule_per_hour(ws):
    root, _ = ws
    row = {"rule": "b-disk-low", "target": "disk", "do": "hold_starts", "value": 3}
    for _ in range(5):
        store.audit(root, row)
    store.audit(root, {**row, "rule": "b-memory-high"})
    rows = _rows(root, did=True)
    assert len(rows) == 2 and all(r["kind"] == "did" and r["by"] == "orch:computer" for r in rows)
    assert _rows(root) == []  # a did line is not a person's change


def test_now_and_past_print_json(capsys, person):  # noqa: F811
    root, _ = person
    capsys.readouterr()  # the fixtures' own output
    rid = json.loads(run(capsys, *ADD, "--by", "human:Anna", "--title", "Simulators at most 2")[1])["id"]
    rc, out, _ = run(capsys, "rules", "now")
    assert rc == 0 and "rule" in json.loads(out)["line"]
    rc, out, _ = run(capsys, "rules", "past")
    rows = json.loads(out)
    assert rc == 0 and rows[0]["what"].endswith("added") and rows[0]["at"].endswith("Z")
    assert rows[0]["by"] == "human:Anna" and rows[0]["kind"] == "change"
    assert rulelines.past(root) == rows
    assert rid


def test_rules_view_is_hidden_from_help(capsys):
    with pytest.raises(SystemExit):
        cli.main(["rules", "--help"])
    assert "now,past" not in capsys.readouterr().out
