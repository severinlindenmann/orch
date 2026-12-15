"""The item module replays the contract: contracts/vectors/context-item-v1.json and the item files in
contracts/addons/context/files (R9.4)."""

import json
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
from orch_context import item

CONTRACTS = HERE.parents[2] / "contracts"
FILES = CONTRACTS / "addons" / "context" / "files"
VEC = json.loads((CONTRACTS / "vectors" / "context-item-v1.json").read_text(encoding="utf-8"))
SCHEMA = Draft202012Validator(
    json.loads((CONTRACTS / "addons" / "context" / "item.schema.json").read_text(encoding="utf-8")),
    format_checker=FormatChecker(),
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")  # a Windows checkout may hold CRLF; the parse cases cover CRLF


@pytest.mark.parametrize("path", sorted(FILES.glob("cx_*.md")), ids=lambda p: p.name)
def test_every_item_file_reads_fits_the_schema_and_writes_back_the_same(path):
    got = item.parse(_read(path))
    assert got.header["id"] == path.stem
    assert [e.message for e in SCHEMA.iter_errors(got.header)] == []
    assert item.write(got) == _read(path)


@pytest.mark.parametrize("case", VEC["parse"], ids=lambda c: c["name"])
def test_parse(case):
    data = case["text"] + "x" * case.get("pad", 0)
    if "error" in case:
        with pytest.raises(item.Unreadable) as e:
            item.parse(data)
        assert e.value.reason == case["error"]
    else:
        got = item.parse(data)
        assert (got.header, got.text) == (case["header"], case["body"])


def test_an_item_sent_and_received_is_the_contract_file_byte_for_byte():
    t = VEC["travel"]
    out, message = item.to_send(_read(CONTRACTS / "addons" / "context" / t["source"]), **t["send"])
    assert out == t["sent_file"]
    assert message == t["message"]
    for name in item.LOCAL:
        assert f"\n{name}:" not in out
    assert item.received(message, out, **t["receive"]) == _read(
        CONTRACTS / "addons" / "context" / t["received"]
    )


@pytest.mark.parametrize("case", VEC["receive"], ids=lambda c: c["name"])
def test_receive(case):
    stored = [tuple(x) for x in case.get("stored", [])]
    got = item.received(case["message"], case["text"], stored=stored, **VEC["travel"]["receive"])
    assert got == case["want"]
