"""The contract examples and the add-on agree: every valid example reads, every invalid one is refused."""

import json

import jsonschema
import pytest
import yaml
from conftest import CONTRACTS, SAMPLE

from orch_fleet.fleetfile import Refused, parse

EXAMPLES = sorted((CONTRACTS / "examples" / "fleet-file").glob("*.json"))
SCHEMA = json.loads((CONTRACTS / "addons" / "fleet" / "fleet-file.schema.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.name)
def test_example(path):
    text = path.read_text(encoding="utf-8")
    errors = list(jsonschema.Draft202012Validator(SCHEMA).iter_errors(json.loads(text)))
    if path.name.startswith("valid-"):
        assert not errors
        parse(text)
    else:
        assert errors
        with pytest.raises(Refused):
            parse(text)


def test_sample_matches_schema():
    jsonschema.Draft202012Validator(SCHEMA).validate(yaml.safe_load(SAMPLE.read_text(encoding="utf-8")))


def test_examples_exist():
    names = [p.name for p in EXAMPLES]
    assert any(n.startswith("valid-") for n in names) and any(n.startswith("invalid-") for n in names)
