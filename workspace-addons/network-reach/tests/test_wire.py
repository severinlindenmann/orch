"""The shapes, addresses and dates of contracts/reach.md, against the contract's own examples."""

import datetime
import json
from pathlib import Path

import pytest
from orch.errors import Refused

from orch_reach import wire

CONTRACTS = Path(__file__).resolve().parents[3] / "contracts"
KINDS = {
    "reach-request": "request",
    "reach-run-body": "run_body",
    "reach-end-body": "end_body",
    "reach-result": "result",
    "reach-result-body": "result_body",
}
EXAMPLES = [p for k in KINDS for p in sorted((CONTRACTS / "examples" / k).glob("*.json"))]


def test_the_schema_is_the_contracts_own():
    ours = Path(wire.__file__).with_name("reach.schema.json").read_text(encoding="utf-8")
    assert json.loads(ours) == json.loads((CONTRACTS / "reach.schema.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("p", EXAMPLES, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_every_example_reads_as_the_contract_says(p):
    doc = json.loads(p.read_text(encoding="utf-8"))
    good = (
        wire.run_body_ok(doc) if p.parent.name == "reach-run-body" else wire.fits(KINDS[p.parent.name], doc)
    )
    assert good is p.name.startswith("valid")


@pytest.mark.parametrize(
    "a",
    ["db.intern:5432", "10.1.2.3:443", "[fd00::1]:5432", "localhost:1", "a-b.c1:65535"],
)
def test_an_address_in_its_one_spelling(a):
    assert wire.address_ok(a) and wire.address(a) == a


@pytest.mark.parametrize(
    "a",
    [
        "010.1.2.3:443", "10.1.2:443", "1.2.3.4.5:1", "[fd00:0::1]:5432", "[FD00::1]:1", "[::ffff:1.2.3.4]:1",
        "db.intern.:1", "db..intern:1", "-a:1", "*.intern:1", "db.intern", "db.intern:0", "db.intern:70000", "a/b:1", 5,
    ],
)  # fmt: skip
def test_any_other_spelling_is_no_address(a):
    assert not wire.address_ok(a)


def test_what_a_person_types_is_brought_into_the_one_spelling():
    assert wire.address(" DB.Intern.:5432 ") == "db.intern:5432"
    assert wire.address("[FD00:0:0::1]:22") == "[fd00::1]:22"
    for bad in ("10.0.0.0/8:22", "*:22", "db.intern", "10.1.2.300:5"):
        with pytest.raises(Refused, match="is not an address"):
            wire.address(bad)


def test_a_date_is_at_most_twelve_months_and_counts_to_its_end():
    start, now = datetime.date(2028, 2, 29), 1835395200000  # 29 Feb 2028, 00:00 UTC
    assert wire.today(now) == start
    assert wire.end_date("2029-02-28", start, now) == "2029-02-28"
    for bad in ("2029-03-01", "2028-02-28", "soon"):
        with pytest.raises(Refused):
            wire.end_date(bad, start, now)
    assert not wire.over("2028-02-29", now + wire.DAY_MS - 1) and wire.over("2028-02-29", now + wire.DAY_MS)
