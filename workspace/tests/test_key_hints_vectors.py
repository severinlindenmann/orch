"""ORCH-3550: the phone's key hints (mobile KeyHints.swift) are a subset of the workspace's one scanner.

contracts/vectors/key-hints-v1.json lists texts typed on the phone and the value the phone finds before
Send. Every such value must also be hidden by the workspace (phone_view.redact, the secretscan rules), so a
key the phone offers to keep is never one the workspace would have let through. The phone tests read a
byte-identical copy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orch import phone_view, secretscan

REPO = Path(__file__).resolve().parents[2]
VEC_PATH = REPO / "contracts" / "vectors" / "key-hints-v1.json"
VEC = json.loads(VEC_PATH.read_text(encoding="utf-8"))


def _value(v: dict) -> str:
    return v["prefix"] + v["fill"] * v["n"]


def _text(case: dict) -> str:
    text = case["text"].replace("{V}", _value(case["value"]))
    if "other" in case:
        text = text.replace("{W}", _value(case["other"]))
    return text


@pytest.mark.parametrize("case", VEC["cases"], ids=[c["name"] for c in VEC["cases"]])
def test_every_value_the_phone_finds_is_hidden_by_the_workspace(case):
    text = _text(case)
    shown = phone_view.redact(text)
    assert _value(case["value"]) not in shown
    if "other" in case:
        assert _value(case["other"]) not in shown


def test_the_phone_copy_is_byte_identical():
    copy = REPO / "mobile" / "OrchMobileTests" / "Fixtures" / "key-hints-v1.json"
    assert copy.read_bytes() == VEC_PATH.read_bytes()


def test_no_whole_token_stands_in_the_vector_file():
    raw = VEC_PATH.read_text(encoding="utf-8")
    assert not [rx.pattern for rx in secretscan._RX if rx.search(raw)]
