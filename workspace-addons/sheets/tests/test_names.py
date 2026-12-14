"""One way to find a sheet and to say who made a change, for every sheets command and the chart command
(ORCH-3872)."""

import json

import budget
import pytest

from orch_sheets import chart as c
from orch_sheets import names, store
from orch_sheets.chart_cmd import find_sheet


@pytest.fixture
def two(ws):
    """travel-budget.xlsx (no title) and Q3.xlsx registered with the title 'Quarter Plan'."""
    budget.make(ws / "sheets" / "Q3.xlsx")
    state = ws / ".orch" / "addons" / "sheets"
    state.mkdir(parents=True)
    (state / "sheets.json").write_text(
        json.dumps({"q3": {"path": "sheets/Q3.xlsx", "title": "Quarter Plan"}}), encoding="utf-8"
    )
    return ws


@pytest.mark.parametrize(
    "typed",
    ["travel-budget", "Travel Budget", "travel budget", "travel-budget.xlsx", "sheets/travel-budget.xlsx"],
)
def test_a_sheet_is_found_by_id_name_or_file(two, typed):
    assert names.sheet(two, typed)["id"] == "travel-budget"


@pytest.mark.parametrize("typed", ["q3", "Quarter Plan", "QUARTER PLAN", "Q3.xlsx"])
def test_a_registered_title_and_file_name_find_it_too(two, typed):
    assert names.sheet(two, typed)["id"] == "q3"


@pytest.mark.parametrize("typed", ["nope", "", "../etc/passwd"])
def test_an_unknown_name_lists_the_sheets(two, typed):
    with pytest.raises(names.NotFound, match="Sheets here: (q3, travel-budget|travel-budget, q3)"):
        names.sheet(two, typed)


def test_two_sheets_with_one_title_are_refused_by_name(two):
    reg = two / ".orch" / "addons" / "sheets" / "sheets.json"
    data = json.loads(reg.read_text(encoding="utf-8"))
    data["travel-budget"] = {"path": "sheets/travel-budget.xlsx", "title": "Quarter Plan"}
    reg.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(names.NotFound, match="More than one sheet is called Quarter Plan"):
        names.sheet(two, "Quarter Plan")
    assert names.sheet(two, "q3")["id"] == "q3"  # the id still works


def test_the_chart_command_and_the_sheet_commands_answer_the_same(two, capsys):
    """Every name one command takes, the other takes too; an unknown one gets the same words."""
    from orch_sheets.cli import main

    for typed in ("Quarter Plan", "Q3.xlsx", "Travel Budget"):
        assert find_sheet(two, typed)[1]["id"] == names.sheet(two, typed)["id"]
        assert main(["--dir", str(two), "range", typed, "A1:B2", "--json"]) == 0
        capsys.readouterr()
    with pytest.raises(c.ChartError) as chart_err:
        find_sheet(two, "nope")
    assert main(["--dir", str(two), "range", "nope", "A1", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == str(chart_err.value)


@pytest.mark.parametrize("by", ["human:mara", "agent:claude", "human:Jürg Müller", "link:Anna"])
def test_a_valid_author_is_kept(by):
    assert names.actor(by) == by


@pytest.mark.parametrize("by", ["somebody", "human:", "agent:x;rm -rf", "link:a/b"])
def test_a_wrong_author_is_refused(by):
    with pytest.raises(names.BadActor, match="not a valid name"):
        names.actor(by)


def test_without_by_a_helper_run_is_the_helper(monkeypatch):
    monkeypatch.setenv("ORCH_AGENT", "claude")
    assert names.actor(None) == "agent:claude"
    monkeypatch.delenv("ORCH_AGENT")
    monkeypatch.delenv("ORCH_RUN", raising=False)
    assert names.actor(None).startswith("human:")


def test_the_chart_command_uses_the_same_author_rule(two):
    """chart --by and set --by refuse the same names (one rule, not two copies)."""
    from orch_sheets import chart_cmd, commands

    assert chart_cmd.names is commands.names is names
    assert not hasattr(commands, "_ACTOR_RULE")
    assert store.get(two, "q3") is not None
