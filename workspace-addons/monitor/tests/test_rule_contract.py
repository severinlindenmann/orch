"""contracts/addons/monitor: every example rule is valid for the schema and for Monitor; every refused one is refused
with its plain words (ORCH-3577)."""

import json
from pathlib import Path

import jsonschema
import pytest

from orch_monitor import rules

HERE = Path(__file__).resolve().parents[3] / "contracts" / "addons" / "monitor"
SCHEMA = json.loads((HERE / "rule.schema.json").read_text(encoding="utf-8"))
GOOD = sorted((HERE / "examples").glob("*.json"))
BAD = sorted((HERE / "examples" / "refused").glob("*.json"))


def test_there_are_examples_of_both_kinds():
    assert len(GOOD) >= 4 and len(BAD) >= 4


@pytest.mark.parametrize("path", GOOD, ids=lambda p: p.name)
def test_an_example_is_valid_and_reads_back_unchanged(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    jsonschema.validate(raw, SCHEMA)
    r = rules.validate(raw)
    jsonschema.validate(r, SCHEMA)  # what Monitor writes back is valid too
    assert r["id"] == raw["id"] and r["state"] == raw.get("state", r["state"])
    if r["state"] == "on" and r["then"]["do"] in ("stop", "clean"):
        assert raw["allowed_hash"] == rules.content_hash(r)  # an on stop/clean rule carries the yes of its content


@pytest.mark.parametrize("path", BAD, ids=lambda p: p.name)
def test_a_refused_example_is_refused_in_plain_words(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    with pytest.raises(rules.RuleError) as e:
        rules.validate(raw)
    assert raw["_refused"] in str(e.value)


def test_the_card_kind_is_in_the_question_kinds_contract():
    from orch_monitor import trycard

    text = (HERE.parent / "question-kinds.md").read_text(encoding="utf-8")
    assert f"`{trycard.KIND}`" in text
    for option in (trycard.TURN_ON, trycard.KEEP, trycard.LATER):
        assert option in text
